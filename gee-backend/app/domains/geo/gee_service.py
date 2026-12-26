"""Google Earth Engine service entrypoints and compatibility wrappers."""

import asyncio
import hashlib
import json
import logging as _logging
import threading
import time
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List

import ee

from app.config import settings
from app.core.metrics import observe_gee_call
from app.domains.geo.gee_service_layers_support import (
    CONSORCIO_COLORS,
    ensure_consorcio_bucket,
    fetch_caminos_by_consorcio,
    fetch_caminos_by_consorcio_nombre,
    fetch_layer_geojson,
    fetch_red_vial_features,
    get_available_layers_payload,
    update_breakdown,
)
from app.domains.geo.gee_service_support import (
    CHIRPS_NORMAL_END_YEAR,
    CHIRPS_NORMAL_START_YEAR,
    VIS_PRESETS,
    available_visualizations_payload,
    build_available_dates_payload,
    build_dem_download_payload,
    build_flood_comparison_payload,
    build_colored_roads,
    build_consorcio_stats,
    build_consorcios_camineros,
    build_sar_time_series_payload,
    build_landsat_collection,
    build_landsat_payload,
    build_landsat_scenes_payload,
    build_nisar_sme2_collection,
    build_nisar_sme2_payload,
    build_sentinel1_collection,
    build_sentinel1_payload,
    build_sentinel2_collection,
    build_sentinel2_payload,
    build_sentinel2_tiles_payload,
    collection_dates,
    compute_ndwi_baselines_payload,
    export_chirps_monthly_normals_payload,
    get_landcover_c_payload,
    mask_clouds_s2,
    mask_s2_cloudscore,
)


_gee_initialized = False
_gee_init_error: str | None = None
_gee_init_retry_at = 0.0
_gee_init_failures = 0
_gee_init_permanent_error = False
_gee_credential_fingerprint: tuple[str, str] | None = None
GEE_INIT_RETRY_BASE_SECONDS = 5.0
GEE_INIT_RETRY_MAX_SECONDS = 300.0
_monotonic = time.monotonic
# Guard against the thundering-herd cold-start: N concurrent requests
# entering _ensure_initialized at once would all call ee.Initialize()
# (a 2-5 s blocking OAuth handshake) in parallel and stall the event loop.
_gee_init_lock = threading.Lock()


def _assets_base() -> str:
    """Build the Earth Engine asset prefix from current settings."""
    return f"projects/{settings.gee_project_id}/assets"


def _asset_path(asset_name: str) -> str:
    """Build a fully qualified Earth Engine asset path."""
    return f"{_assets_base()}/{asset_name}"


def _safe_float(value: Any, default: float = 0.0) -> float:
    """Convert a numeric-ish value to float, returning default on failure."""
    try:
        return float(value)
    except (ValueError, TypeError):
        return default


def _distinct_collection_dates(collection) -> list[str]:
    """Extract distinct YYYY-MM-dd strings from an EE image collection."""
    return (
        collection.aggregate_array("system:time_start")
        .map(lambda d: ee.Date(d).format("YYYY-MM-dd"))
        .distinct()
        .getInfo()
    )


def _empty_feature_collection() -> Any:
    """Return an empty EE FeatureCollection fallback."""
    return ee.FeatureCollection(ee.List([]))


def credential_fingerprint() -> tuple[str, str]:
    """Identity of the credentials the next init would use.

    A mounted key file wins over the environment JSON. The fingerprint is a
    hash or mtime, never the key itself, so logs and metrics stay clean.
    Replacing the file (new mtime or size) is how an operator rotates it
    without restarting the process.
    """
    path_value = settings.gee_key_file_path
    if path_value:
        key_path = Path(path_value)
        if key_path.is_file():
            stat = key_path.stat()
            return ("file", f"{key_path}:{stat.st_mtime_ns}:{stat.st_size}")
    key = settings.gee_service_account_key
    if key:
        digest = hashlib.sha256(key.encode()).hexdigest()
        return ("env", digest)
    return ("adc", settings.gee_project_id or "")


def _credentials_changed(current: tuple[str, str]) -> bool:
    return _gee_credential_fingerprint is not None and _gee_credential_fingerprint != current


def _reset_gee_runtime() -> None:
    """Drop a live Earth Engine session so a rotated key can initialize again."""
    global _gee_initialized, _gee_init_error, _gee_init_retry_at
    global _gee_init_failures, _gee_init_permanent_error, _gee_credential_fingerprint
    reset = getattr(ee, "Reset", None)
    if reset is not None:
        try:
            reset()
        except Exception:
            _logging.getLogger(__name__).warning("GEE reset during credential rotation failed")
    _gee_initialized = False
    _gee_init_error = None
    _gee_init_retry_at = 0.0
    _gee_init_failures = 0
    _gee_init_permanent_error = False
    _gee_credential_fingerprint = None


def _is_permanent_init_error(exc: Exception) -> bool:
    """Return True for credential/configuration failures that need operator action."""
    if isinstance(exc, (json.JSONDecodeError, KeyError)):
        return True
    message = str(exc).lower()
    return any(
        marker in message
        for marker in (
            "invalid credential",
            "invalid_grant",
            "unauthorized_client",
            "malformed credential",
            "private key",
        )
    )


def _refuse_if_init_is_latched() -> None:
    if not _gee_init_error:
        return
    if _gee_init_permanent_error:
        raise RuntimeError(f"GEE no disponible: {_gee_init_error}")
    if _monotonic() < _gee_init_retry_at:
        raise RuntimeError(f"GEE no disponible temporalmente: {_gee_init_error}")


def _ensure_initialized() -> None:
    """Lazy-init GEE, retrying transient failures after bounded backoff.

    A change in the mounted key file or the environment JSON drops the
    cached session and initializes again (GEE-01). The attempt itself is
    timed for the ``initialize`` histogram (GEE-02).
    """
    global _gee_initialized, _gee_init_error, _gee_init_retry_at
    global _gee_init_failures, _gee_init_permanent_error, _gee_credential_fingerprint

    current = credential_fingerprint()
    if not _credentials_changed(current):
        if _gee_initialized:
            return
        _refuse_if_init_is_latched()

    with _gee_init_lock:
        current = credential_fingerprint()
        if _credentials_changed(current):
            _reset_gee_runtime()
        elif _gee_initialized:
            return
        else:
            _refuse_if_init_is_latched()

        started = time.perf_counter()
        try:
            if settings.gee_key_file_path:
                key_path = Path(settings.gee_key_file_path)
                if key_path.exists():
                    credentials = ee.ServiceAccountCredentials(email=None, key_file=str(key_path))
                    ee.Initialize(credentials, project=settings.gee_project_id)
                    _gee_initialized = True

            if not _gee_initialized and settings.gee_service_account_key:
                key_json = settings.gee_service_account_key.strip()
                try:
                    key_data = json.loads(key_json)
                except json.JSONDecodeError:
                    import re

                    fixed = re.sub(r"(?<=\{|,)\s*(\w+)\s*:", r' "\1":', key_json)
                    fixed = re.sub(
                        r':\s*([^",\{\}\[\]\d][^,\}\]]*?)(?=[,\}])',
                        lambda m: f': "{m.group(1).strip()}"',
                        fixed,
                    )
                    key_data = json.loads(fixed)
                    key_json = fixed
                credentials = ee.ServiceAccountCredentials(
                    email=key_data["client_email"],
                    key_data=key_json,
                )
                ee.Initialize(credentials, project=settings.gee_project_id)
                _gee_initialized = True

            if not _gee_initialized:
                ee.Initialize(project=settings.gee_project_id)
                _gee_initialized = True

            _gee_init_error = None
            _gee_init_retry_at = 0.0
            _gee_init_failures = 0
            _gee_init_permanent_error = False
            _gee_credential_fingerprint = current
        except Exception as exc:
            _gee_credential_fingerprint = current
            _gee_init_error = str(exc)
            _gee_init_permanent_error = _is_permanent_init_error(exc)
            if not _gee_init_permanent_error:
                _gee_init_failures += 1
                delay = min(
                    GEE_INIT_RETRY_BASE_SECONDS * (2 ** (_gee_init_failures - 1)),
                    GEE_INIT_RETRY_MAX_SECONDS,
                )
                _gee_init_retry_at = _monotonic() + delay
            raise ValueError(
                "No se pudo inicializar GEE. Verifica credenciales o conectividad del servicio"
            ) from exc
        finally:
            observe_gee_call("initialize", time.perf_counter() - started)


def _install_gee_call_metrics() -> None:
    """Time ``ComputedObject.getInfo``, the RPC every GEE read goes through."""
    computed = getattr(ee, "ComputedObject", None)
    if computed is None:
        return
    original = getattr(computed, "getInfo", None)
    if original is None or getattr(original, "_observes_gee_latency", False):
        return

    def timed_getinfo(self, *args, **kwargs):
        started = time.perf_counter()
        try:
            return original(self, *args, **kwargs)
        finally:
            observe_gee_call("getInfo", time.perf_counter() - started)

    timed_getinfo._observes_gee_latency = True  # type: ignore[attr-defined]
    computed.getInfo = timed_getinfo


_install_gee_call_metrics()


async def ensure_initialized_async() -> None:
    """Async wrapper for _ensure_initialized — runs the blocking init in a
    thread executor so the event loop stays responsive while the OAuth
    handshake completes."""
    if _gee_initialized and not _credentials_changed(credential_fingerprint()):
        return
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, _ensure_initialized)


def is_initialized() -> bool:
    """Check whether GEE has been successfully initialized."""
    return _gee_initialized


class GEEService:
    """Servicio principal para interactuar con GEE."""

    ASSETS_BASE = _assets_base()

    def __init__(self):
        _ensure_initialized()

        self.zona = ee.FeatureCollection(f"{self.ASSETS_BASE}/zona_cc_ampliada")
        self.caminos = ee.FeatureCollection(f"{self.ASSETS_BASE}/red_vial")

        try:
            self.canales = ee.FeatureCollection(f"{self.ASSETS_BASE}/canales")
        except Exception:
            self.canales = _empty_feature_collection()

        self.cuencas = {
            "candil": ee.FeatureCollection(f"{self.ASSETS_BASE}/candil"),
            "ml": ee.FeatureCollection(f"{self.ASSETS_BASE}/ml"),
            "noroeste": ee.FeatureCollection(f"{self.ASSETS_BASE}/noroeste"),
            "norte": ee.FeatureCollection(f"{self.ASSETS_BASE}/norte"),
        }

    def _sentinel2_collection(
        self,
        start_date: date,
        end_date: date,
        max_cloud: int,
        *,
        use_toa: bool,
    ):
        return build_sentinel2_collection(
            ee, self.zona, start_date, end_date, max_cloud, use_toa=use_toa
        )

    def _sentinel1_collection(self, start_date: date, end_date: date):
        return build_sentinel1_collection(ee, self.zona, start_date, end_date)

    def get_dem_download_url(
        self,
        geometry: ee.Geometry | None = None,
        scale: int = 30,
    ) -> Dict[str, Any]:
        return build_dem_download_payload(ee, self.zona, geometry=geometry, scale=scale)

    def get_sentinel2_tiles(
        self,
        start_date: date,
        end_date: date,
        max_cloud: int = 40,
    ) -> Dict[str, Any]:
        return build_sentinel2_tiles_payload(
            ee,
            self.zona,
            start_date=start_date,
            end_date=end_date,
            max_cloud=max_cloud,
        )


@lru_cache(maxsize=1)
def get_gee_service() -> GEEService:
    return GEEService()


def get_layer_geojson(layer_name: str) -> Dict[str, Any]:
    return fetch_layer_geojson(
        layer_name,
        ensure_initialized=_ensure_initialized,
        asset_path=_asset_path,
        ee_module=ee,
    )


def get_available_layers() -> List[Dict[str, str]]:
    return get_available_layers_payload()


def _get_red_vial_features() -> list[dict[str, Any]]:
    return fetch_red_vial_features(
        ensure_initialized=_ensure_initialized,
        asset_path=_asset_path,
        ee_module=ee,
    )


def _ensure_consorcio_bucket(
    stats_map: Dict[str, Dict[str, Any]],
    *,
    nombre: str,
    codigo: str,
) -> Dict[str, Any]:
    return ensure_consorcio_bucket(stats_map, nombre=nombre, codigo=codigo)


def _update_breakdown(
    breakdown: Dict[str, Dict[str, float | int]],
    key: str,
    length_km: float,
) -> None:
    update_breakdown(breakdown, key, length_km)


def get_consorcios_camineros() -> List[Dict[str, Any]]:
    features = _get_red_vial_features()
    return build_consorcios_camineros(features, _safe_float)


def get_caminos_by_consorcio(consorcio_codigo: str) -> Dict[str, Any]:
    return fetch_caminos_by_consorcio(
        consorcio_codigo,
        ensure_initialized=_ensure_initialized,
        asset_path=_asset_path,
        ee_module=ee,
    )


def get_caminos_by_consorcio_nombre(consorcio_nombre: str) -> Dict[str, Any]:
    return fetch_caminos_by_consorcio_nombre(
        consorcio_nombre,
        ensure_initialized=_ensure_initialized,
        asset_path=_asset_path,
        ee_module=ee,
    )


def get_caminos_con_colores() -> Dict[str, Any]:
    features = _get_red_vial_features()
    return build_colored_roads(
        features,
        colors=CONSORCIO_COLORS,
        safe_float=_safe_float,
    )


def get_estadisticas_consorcios() -> Dict[str, Any]:
    features = _get_red_vial_features()
    return build_consorcio_stats(
        features,
        ensure_bucket=_ensure_consorcio_bucket,
        update_breakdown=_update_breakdown,
        safe_float=_safe_float,
    )


class ImageExplorer:
    """Explorador de imágenes satelitales."""

    VIS_PRESETS = VIS_PRESETS

    def __init__(self):
        _ensure_initialized()
        self.assets_base = _assets_base()
        self.zona = ee.FeatureCollection(f"{self.assets_base}/zona_cc_ampliada")

    def _mask_clouds_s2(self, image: ee.Image) -> ee.Image:
        return mask_clouds_s2(image)

    def _mask_s2_cloudscore(self, collection):
        return mask_s2_cloudscore(ee, collection)

    def _collection_dates(self, collection) -> list[str]:
        return collection_dates(collection, _distinct_collection_dates)

    def _sentinel2_collection(
        self,
        start_date: date,
        end_date: date,
        max_cloud: int,
        *,
        use_toa: bool,
    ):
        return build_sentinel2_collection(
            ee, self.zona, start_date, end_date, max_cloud, use_toa=use_toa
        )

    def _sentinel1_collection(self, start_date: date, end_date: date):
        return build_sentinel1_collection(ee, self.zona, start_date, end_date)

    def _nisar_sme2_collection(self, start_date: date, end_date: date):
        return build_nisar_sme2_collection(ee, self.zona, start_date, end_date)

    def _landsat_collection(self, sensor: str, start_date: date, end_date: date, max_cloud: int):
        return build_landsat_collection(ee, self.zona, sensor, start_date, end_date, max_cloud)

    def get_sentinel2_image(
        self,
        target_date: date,
        days_buffer: int = 10,
        max_cloud: int = 40,
        visualization: str = "rgb",
        use_median: bool = False,
    ) -> Dict[str, Any]:
        return build_sentinel2_payload(
            self,
            target_date=target_date,
            days_buffer=days_buffer,
            max_cloud=max_cloud,
            visualization=visualization,
            use_median=use_median,
        )

    def get_sentinel1_image(
        self,
        target_date: date,
        days_buffer: int = 10,
        visualization: str = "vv",
    ) -> Dict[str, Any]:
        return build_sentinel1_payload(
            self,
            target_date=target_date,
            days_buffer=days_buffer,
            visualization=visualization,
        )

    def get_nisar_sme2_image(
        self,
        target_date: date,
        days_buffer: int = 12,
        visualization: str = "soil_moisture",
    ) -> Dict[str, Any]:
        return build_nisar_sme2_payload(
            self,
            target_date=target_date,
            days_buffer=days_buffer,
            visualization=visualization,
        )

    def get_landsat_image(
        self,
        sensor: str,
        target_date: date,
        days_buffer: int = 10,
        max_cloud: int = 80,
        visualization: str = "rgb",
        use_median: bool = False,
        mode: str = "scene",
    ) -> Dict[str, Any]:
        return build_landsat_payload(
            self,
            ee,
            sensor=sensor,
            target_date=target_date,
            days_buffer=days_buffer,
            max_cloud=max_cloud,
            visualization=visualization,
            use_median=use_median or mode == "composite",
        )

    def get_image(
        self,
        sensor: str,
        target_date: date,
        days_buffer: int = 10,
        max_cloud: int = 80,
        visualization: str = "rgb",
        mode: str = "scene",
    ) -> Dict[str, Any]:
        if sensor == "sentinel2":
            # composite mode → temporal median (rejects clouds); scene → mosaic.
            return self.get_sentinel2_image(
                target_date,
                days_buffer,
                max_cloud,
                visualization,
                use_median=mode == "composite",
            )
        if sensor == "sentinel1":
            return self.get_sentinel1_image(target_date, days_buffer, visualization)
        if sensor in {"nisar", "nisar_sme2"}:
            return self.get_nisar_sme2_image(target_date, days_buffer, visualization)
        if sensor in {"landsat9", "landsat8", "landsat7", "landsat5"}:
            return self.get_landsat_image(
                sensor, target_date, days_buffer, max_cloud, visualization, mode=mode
            )
        return {"error": f"Sensor no soportado: {sensor}", "target_date": target_date.isoformat()}

    def get_image_scenes(
        self,
        sensor: str,
        target_date: date,
        days_buffer: int = 1,
        max_cloud: int = 80,
        visualization: str = "rgb",
    ) -> Dict[str, Any]:
        if sensor in {"landsat9", "landsat8", "landsat7", "landsat5"}:
            return build_landsat_scenes_payload(
                self,
                ee,
                sensor=sensor,
                target_date=target_date,
                days_buffer=days_buffer,
                max_cloud=max_cloud,
                visualization=visualization,
            )
        return {"error": f"Listado de escenas no soportado para {sensor}"}

    def get_available_dates(
        self,
        year: int,
        month: int,
        sensor: str = "sentinel2",
        max_cloud: int = 60,
    ) -> Dict[str, Any]:
        return build_available_dates_payload(
            self,
            year=year,
            month=month,
            sensor=sensor,
            max_cloud=max_cloud,
        )

    def get_flood_comparison(
        self,
        flood_date: date,
        normal_date: date,
        days_buffer: int = 10,
        max_cloud: int = 40,
    ) -> Dict[str, Any]:
        return build_flood_comparison_payload(
            self,
            flood_date=flood_date,
            normal_date=normal_date,
            days_buffer=days_buffer,
            max_cloud=max_cloud,
        )

    def get_sar_time_series(
        self,
        start_date: date,
        end_date: date,
        scale: int = 100,
    ) -> Dict[str, Any]:
        return build_sar_time_series_payload(
            self,
            ee,
            start_date=start_date,
            end_date=end_date,
            scale=scale,
        )

    def get_available_visualizations(self) -> List[Dict[str, str]]:
        return available_visualizations_payload(self.VIS_PRESETS)


@lru_cache(maxsize=1)
def get_image_explorer() -> ImageExplorer:
    return ImageExplorer()


_baseline_logger = _logging.getLogger(__name__)


def compute_ndwi_baselines_gee(
    zones: list[dict],
    dry_season_months: list[int] | None = None,
    years_back: int = 3,
) -> list[dict]:
    _ensure_initialized()

    if dry_season_months is None:
        dry_season_months = [6, 7, 8]
    return compute_ndwi_baselines_payload(
        ee,
        _baseline_logger,
        zones=zones,
        dry_season_months=dry_season_months,
        years_back=years_back,
    )


def export_chirps_monthly_normals(
    region: dict,
    *,
    start_year: int = CHIRPS_NORMAL_START_YEAR,
    end_year: int = CHIRPS_NORMAL_END_YEAR,
) -> list[dict]:
    """Resolve GEE download URLs for the CHIRPS monthly precipitation normals.

    Twelve monthly normals + one annual total for ``region``, computed from
    ``UCSB-CHG/CHIRPS/DAILY`` as mean accumulated millimetres over the
    ``start_year``-``end_year`` normals period. This is the GEE-side export
    step only; the ETL runner downloads, warps to EPSG:32720 and registers the
    rasters as ``geo_layers`` rows.
    """
    _ensure_initialized()
    return export_chirps_monthly_normals_payload(
        ee,
        _baseline_logger,
        region=region,
        start_year=start_year,
        end_year=end_year,
    )


def get_landcover_c_coefficient(zone_geometry: ee.Geometry) -> float | None:
    _ensure_initialized()
    return get_landcover_c_payload(ee, _baseline_logger, zone_geometry=zone_geometry)
