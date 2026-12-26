from __future__ import annotations

import asyncio
import contextvars
import functools
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Literal

from fastapi import Depends, Query
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy.orm import Session

from app.core.cache import get_cache
from app.core.exceptions import AppException, NotFoundError, get_safe_error_detail
from app.core.logging import get_logger
from app.core.singleflight import SingleFlight
from app.db.session import get_db
from app.domains.geo.rainfall import catalog_view
from app.domains.geo.rainfall.repository import read_events

logger = get_logger(__name__)


# Cache TTLs (seconds) — see README for justification.
GEE_LAYER_TTL = 24 * 60 * 60  # 24 h — vector layers rarely change
GEE_CAMINOS_TTL = 6 * 60 * 60  # 6 h — road status updated occasionally
GEE_SENTINEL2_TTL = 60 * 60  # 1 h — image-by-date tiles


_GEE_EXECUTOR_LOCK = threading.Lock()
_GEE_EXECUTOR: ThreadPoolExecutor | None = None


def _get_gee_executor() -> ThreadPoolExecutor:
    """Return a bounded threadpool dedicated to blocking Earth Engine RPCs."""
    global _GEE_EXECUTOR
    with _GEE_EXECUTOR_LOCK:
        if _GEE_EXECUTOR is None:
            _GEE_EXECUTOR = ThreadPoolExecutor(
                max_workers=4,
                thread_name_prefix="gee-io",
            )
        return _GEE_EXECUTOR


def shutdown_gee_executor() -> None:
    """Release the dedicated GEE threadpool on shutdown without blocking indefinitely."""
    global _GEE_EXECUTOR
    with _GEE_EXECUTOR_LOCK:
        executor = _GEE_EXECUTOR
        _GEE_EXECUTOR = None
    if executor is not None:
        executor.shutdown(wait=False, cancel_futures=True)


async def _submit_to_gee_executor(func, *args, **kwargs):
    """Run synchronous I/O in ``_GEE_EXECUTOR`` while preserving contextvars."""
    loop = asyncio.get_running_loop()
    ctx = contextvars.copy_context()
    return await loop.run_in_executor(
        _get_gee_executor(),
        functools.partial(ctx.run, func, *args, **kwargs),
    )


async def _run_blocking(func, *args, **kwargs):
    """Run a synchronous, potentially-slow function in the dedicated GEE worker
    pool so it does NOT block the uvicorn event loop or starve AnyIO's shared
    threadpool.
    """
    return await _submit_to_gee_executor(func, *args, **kwargs)


async def _ensure_gee_async(ensure_gee):
    """Initialize/resolve Earth Engine dependencies on ``_GEE_EXECUTOR``."""
    return await _submit_to_gee_executor(ensure_gee)


def satellite_image_flight_key(
    *,
    sensor: str,
    target_date: date,
    days_buffer: int,
    max_cloud: int,
    visualization: str,
    mode: str,
) -> str:
    """Identity of one Earth Engine image product.

    Public callers cannot send a bbox. The composite is clipped to the
    server-side zona, so the key is every argument that changes the tile:
    sensor, date, day buffer, cloud threshold, visualization and scene versus
    composite. The same string is the JSON cache key.
    """
    return (
        f"gee:image:{sensor}:{target_date.isoformat()}:{days_buffer}:"
        f"{max_cloud}:{visualization}:{mode}"
    )


def gee_layer_flight_key(layer_name: str) -> str:
    """Identity of one Earth Engine vector layer. Same string as the cache key."""
    return f"gee:layer:{layer_name}"


# One map for every public GEE product. Two uvicorn workers share the Redis
# lock inside ``SingleFlight``; callers on the same loop share the task.
_gee_flights = SingleFlight()


async def _coalesce_gee_miss(cache, key: str, compute):
    """Run ``compute`` once for an in-flight cache miss and share its result.

    The caller already saw a miss. The leader checks again so a peer that
    finished while this task waited for the flight does not call Earth Engine.
    """

    async def _load():
        again = await cache.get(key)
        if again is not None:
            return again
        return await compute()

    return await _gee_flights.do(key, _load, cache=cache)


# The three `HISTORIC_FLOODS` anchors that used to live here are gone as of
# B2b. They are rows now: migration `lluvia_ext_002` seeds them verbatim into
# `rainfall_extreme_event` as curated events, and BOTH handlers below read that
# table. The symbol survived exactly one merge window (B2a made the list
# catalog-backed, B2b the bridge) so that the deletion and every reader bound
# to it could land in one commit rather than leaving `main` red in between.


async def list_gee_layers_impl(lazy_gee_service) -> JSONResponse:
    svc = lazy_gee_service()
    return JSONResponse(
        content=svc["get_available_layers"](),
        headers={"Cache-Control": "private, max-age=86400"},
    )


async def get_sentinel2_tiles_impl(
    *,
    start_date: date,
    end_date: date,
    max_cloud: int = 80,
    ensure_gee=None,
):
    svc = await _ensure_gee_async(ensure_gee)
    try:
        gee_service = svc["get_gee_service"]()
        result = await _run_blocking(
            gee_service.get_sentinel2_tiles, start_date, end_date, max_cloud
        )
        if "error" in result:
            raise NotFoundError(message=result["error"], code="SENTINEL2_NOT_FOUND")
        return result
    except AppException:
        raise
    except Exception as e:
        logger.error("Error obteniendo tiles Sentinel-2", error=str(e))
        raise AppException(
            message=get_safe_error_detail(e, "tiles Sentinel-2"),
            code="GEE_TILES_ERROR",
            status_code=500,
        )


async def list_consorcios_camineros_impl(*, ensure_gee) -> JSONResponse:
    svc = await _ensure_gee_async(ensure_gee)
    try:
        consorcios = await _run_blocking(svc["get_consorcios_camineros"])
        return JSONResponse(
            content={"consorcios": consorcios, "total": len(consorcios)},
            headers={"Cache-Control": "private, max-age=3600"},
        )
    except Exception as e:
        logger.error("Error obteniendo consorcios camineros", error=str(e))
        raise AppException(
            message=get_safe_error_detail(e, "consorcios camineros"),
            code="GEE_CONSORCIOS_ERROR",
            status_code=500,
        )


async def get_caminos_consorcio_impl(*, codigo: str, ensure_gee) -> JSONResponse:
    svc = await _ensure_gee_async(ensure_gee)
    try:
        geojson = await _run_blocking(svc["get_caminos_by_consorcio"], codigo)
        if not geojson.get("features"):
            raise NotFoundError(
                message=f"No se encontraron caminos para el consorcio '{codigo}'",
                code="CONSORCIO_NOT_FOUND",
                resource_type="consorcio",
                resource_id=codigo,
            )
        return JSONResponse(
            content=geojson,
            headers={"Cache-Control": "private, max-age=3600"},
        )
    except AppException:
        raise
    except Exception as e:
        logger.error("Error obteniendo caminos por consorcio", codigo=codigo, error=str(e))
        raise AppException(
            message=get_safe_error_detail(e, "caminos del consorcio"),
            code="GEE_CAMINOS_ERROR",
            status_code=500,
        )


async def get_caminos_por_nombre_consorcio_impl(*, nombre: str, ensure_gee) -> JSONResponse:
    svc = await _ensure_gee_async(ensure_gee)
    try:
        geojson = await _run_blocking(svc["get_caminos_by_consorcio_nombre"], nombre)
        if not geojson.get("features"):
            raise NotFoundError(
                message=f"No se encontraron caminos para el consorcio '{nombre}'",
                code="CONSORCIO_NOT_FOUND",
                resource_type="consorcio",
            )
        return JSONResponse(
            content=geojson,
            headers={"Cache-Control": "private, max-age=3600"},
        )
    except AppException:
        raise
    except Exception as e:
        logger.error("Error obteniendo caminos por nombre", nombre=nombre, error=str(e))
        raise AppException(
            message=get_safe_error_detail(e, "caminos del consorcio"),
            code="GEE_CAMINOS_ERROR",
            status_code=500,
        )


async def get_caminos_coloreados_impl(*, ensure_gee) -> JSONResponse:
    cache = get_cache()
    cache_key = "gee:caminos:coloreados"
    cached = await cache.get(cache_key)
    if cached is not None:
        return JSONResponse(
            content=cached,
            headers={"Cache-Control": "private, max-age=3600", "X-Cache": "HIT"},
        )
    svc = await _ensure_gee_async(ensure_gee)
    try:
        result = await _run_blocking(svc["get_caminos_con_colores"])
        await cache.set(cache_key, result, ttl_seconds=GEE_CAMINOS_TTL)
        return JSONResponse(
            content=result,
            headers={"Cache-Control": "private, max-age=3600", "X-Cache": "MISS"},
        )
    except Exception as e:
        logger.error("Error obteniendo caminos coloreados", error=str(e))
        raise AppException(
            message=get_safe_error_detail(e, "caminos coloreados"),
            code="GEE_CAMINOS_ERROR",
            status_code=500,
        )


async def get_estadisticas_caminos_impl(*, ensure_gee) -> JSONResponse:
    cache = get_cache()
    cache_key = "gee:caminos:estadisticas"
    cached = await cache.get(cache_key)
    if cached is not None:
        return JSONResponse(
            content=cached,
            headers={"Cache-Control": "private, max-age=3600", "X-Cache": "HIT"},
        )
    svc = await _ensure_gee_async(ensure_gee)
    try:
        result = await _run_blocking(svc["get_estadisticas_consorcios"])
        await cache.set(cache_key, result, ttl_seconds=GEE_CAMINOS_TTL)
        return JSONResponse(
            content=result,
            headers={"Cache-Control": "private, max-age=3600", "X-Cache": "MISS"},
        )
    except Exception as e:
        logger.error("Error obteniendo estadisticas de consorcios", error=str(e))
        raise AppException(
            message=get_safe_error_detail(e, "estadisticas de consorcios"),
            code="GEE_STATS_ERROR",
            status_code=500,
        )


async def get_gee_layer_impl(*, layer_name: str, ensure_gee) -> JSONResponse:
    cache = get_cache()
    cache_key = gee_layer_flight_key(layer_name)
    cached = await cache.get(cache_key)
    if cached is not None:
        return JSONResponse(
            content=cached,
            headers={"Cache-Control": "private, max-age=3600", "X-Cache": "HIT"},
        )

    async def _compute():
        svc = await _ensure_gee_async(ensure_gee)
        geojson = await _run_blocking(svc["get_layer_geojson"], layer_name)
        await cache.set(cache_key, geojson, ttl_seconds=GEE_LAYER_TTL)
        return geojson

    try:
        geojson = await _coalesce_gee_miss(cache, cache_key, _compute)
    except ValueError as e:
        raise NotFoundError(
            message=get_safe_error_detail(e, "capa"),
            code="LAYER_NOT_FOUND",
            resource_type="layer",
            resource_id=layer_name,
        )
    except AppException:
        raise
    except Exception as e:
        logger.error("Error obteniendo capa GEE", layer=layer_name, error=str(e))
        raise AppException(
            message=get_safe_error_detail(e, "capa GEE"),
            code="GEE_LAYER_ERROR",
            status_code=500,
        )
    return JSONResponse(
        content=geojson,
        headers={"Cache-Control": "private, max-age=3600", "X-Cache": "MISS"},
    )


async def get_available_image_dates_impl(
    *,
    year: int,
    month: int,
    sensor: str,
    max_cloud: int = 80,
    ensure_gee=None,
):
    svc = await _ensure_gee_async(ensure_gee)
    try:
        explorer = svc["get_image_explorer"]()
        result = await _run_blocking(
            explorer.get_available_dates,
            year=year,
            month=month,
            sensor=sensor,
            max_cloud=max_cloud,
        )
        return JSONResponse(
            content=result,
            headers={"Cache-Control": "private, max-age=86400"},
        )
    except AppException:
        raise
    except Exception as e:
        raise AppException(
            message=get_safe_error_detail(e, "fechas disponibles"),
            code="AVAILABLE_DATES_ERROR",
            status_code=500,
        )


async def get_sentinel2_image_impl(
    *,
    target_date: date,
    days_buffer: int,
    max_cloud: int = 80,
    visualization: str = "rgb",
    ensure_gee=None,
):
    cache = get_cache()
    cache_key = f"gee:s2:{target_date.isoformat()}:{days_buffer}:{max_cloud}:{visualization}"
    cached = await cache.get(cache_key)
    if cached is not None:
        return cached
    svc = await _ensure_gee_async(ensure_gee)
    try:
        explorer = svc["get_image_explorer"]()
        result = await _run_blocking(
            explorer.get_sentinel2_image,
            target_date=target_date,
            days_buffer=days_buffer,
            max_cloud=max_cloud,
            visualization=visualization,
        )
        if "error" in result:
            raise NotFoundError(
                message=result.get("error", "Imagen no encontrada"),
                code="SENTINEL2_NOT_FOUND",
            )
        await cache.set(cache_key, result, ttl_seconds=GEE_SENTINEL2_TTL)
        return result
    except AppException:
        raise
    except Exception as e:
        raise AppException(
            message=get_safe_error_detail(e, "imagen Sentinel-2"),
            code="IMAGE_EXPLORER_ERROR",
            status_code=500,
        )


async def get_sentinel2_monthly_impl(*, year: int, month: int, ensure_gee=None):
    """Median composite of one Sentinel-2 calendar month."""
    from app.domains.geo.time_layers import TimeLayerError, monthly_composite_request

    try:
        target, buffer, max_cloud = monthly_composite_request(year, month, date.today())
    except TimeLayerError as exc:
        raise AppException(message=str(exc), code="TIME_LAYER_MONTH", status_code=422) from exc

    cache = get_cache()
    cache_key = f"gee:s2-monthly:{target.isoformat()}:{buffer}:{max_cloud}"
    cached = await cache.get(cache_key)
    if cached is not None:
        return cached
    svc = await _ensure_gee_async(ensure_gee)
    try:
        explorer = svc["get_image_explorer"]()
        result = await _run_blocking(
            explorer.get_sentinel2_image,
            target_date=target,
            days_buffer=buffer,
            max_cloud=max_cloud,
            visualization="rgb",
            use_median=True,
        )
        if "error" in result:
            raise NotFoundError(
                message=result.get("error", "Imagen no encontrada"),
                code="SENTINEL2_MONTHLY_NOT_FOUND",
            )
        payload = {**result, "mode": "composite"}
        await cache.set(cache_key, payload, ttl_seconds=GEE_SENTINEL2_TTL)
        return payload
    except AppException:
        raise
    except Exception as e:
        raise AppException(
            message=get_safe_error_detail(e, "compuesto mensual Sentinel-2"),
            code="IMAGE_EXPLORER_ERROR",
            status_code=500,
        )


async def get_sentinel2_annual_impl(*, year: int, ensure_gee=None):
    """Median composite of one Sentinel-2 calendar year (approx.)."""
    from app.domains.geo.time_layers import TimeLayerError, annual_composite_request

    try:
        target, buffer, max_cloud = annual_composite_request(year, date.today())
    except TimeLayerError as exc:
        raise AppException(message=str(exc), code="TIME_LAYER_YEAR", status_code=422) from exc

    cache = get_cache()
    cache_key = f"gee:s2-annual:{target.isoformat()}:{buffer}:{max_cloud}"
    cached = await cache.get(cache_key)
    if cached is not None:
        return cached
    svc = await _ensure_gee_async(ensure_gee)
    try:
        explorer = svc["get_image_explorer"]()
        result = await _run_blocking(
            explorer.get_sentinel2_image,
            target_date=target,
            days_buffer=buffer,
            max_cloud=max_cloud,
            visualization="rgb",
            use_median=True,
        )
        if "error" in result:
            raise NotFoundError(
                message=result.get("error", "Imagen no encontrada"),
                code="SENTINEL2_ANNUAL_NOT_FOUND",
            )
        payload = {**result, "mode": "composite"}
        await cache.set(cache_key, payload, ttl_seconds=GEE_SENTINEL2_TTL)
        return payload
    except AppException:
        raise
    except Exception as e:
        raise AppException(
            message=get_safe_error_detail(e, "compuesto anual Sentinel-2"),
            code="IMAGE_EXPLORER_ERROR",
            status_code=500,
        )


async def _jrc_surface_water_impl(*, kind: str, year: int | None, ensure_gee=None):
    from app.domains.geo.time_layers import TimeLayerError, jrc_tile_payload

    cache = get_cache()
    cache_key = f"gee:jrc:{kind}:{year if year is not None else 'occurrence'}"
    cached = await cache.get(cache_key)
    if cached is not None:
        return cached
    svc = await _ensure_gee_async(ensure_gee)
    try:
        import ee

        explorer = svc["get_image_explorer"]()
        result = await _run_blocking(
            jrc_tile_payload,
            ee,
            explorer.zona,
            kind=kind,
            year=year,
        )
        await cache.set(cache_key, result, ttl_seconds=GEE_SENTINEL2_TTL)
        return result
    except TimeLayerError as exc:
        raise AppException(message=str(exc), code="TIME_LAYER_YEAR", status_code=422) from exc
    except AppException:
        raise
    except Exception as e:
        raise AppException(
            message=get_safe_error_detail(e, "agua superficial JRC"),
            code="JRC_LAYER_ERROR",
            status_code=500,
        )


async def get_jrc_occurrence_impl(*, ensure_gee=None):
    return await _jrc_surface_water_impl(kind="occurrence", year=None, ensure_gee=ensure_gee)


async def get_jrc_year_impl(*, year: int, ensure_gee=None):
    return await _jrc_surface_water_impl(kind="year", year=year, ensure_gee=ensure_gee)


async def get_sentinel1_image_impl(
    *,
    target_date: date,
    days_buffer: int,
    visualization: str,
    ensure_gee,
):
    return await get_satellite_image_impl(
        sensor="sentinel1",
        target_date=target_date,
        days_buffer=days_buffer,
        max_cloud=100,
        visualization=visualization,
        ensure_gee=ensure_gee,
    )


async def get_nisar_sme2_image_impl(
    *,
    target_date: date,
    days_buffer: int = 12,
    visualization: str = "soil_moisture",
    ensure_gee,
):
    return await get_satellite_image_impl(
        sensor="nisar",
        target_date=target_date,
        days_buffer=days_buffer,
        max_cloud=100,
        visualization=visualization,
        ensure_gee=ensure_gee,
    )


async def get_satellite_image_impl(
    *,
    sensor: str,
    target_date: date,
    days_buffer: int,
    max_cloud: int = 80,
    visualization: str = "rgb",
    # Literal, not str: `get_image` compares `mode == "composite"` exactly, so
    # any other value (a typo, "Composite") degraded SILENTLY to a cloudy
    # mosaic — the same class of regression that put clouds back on the
    # historic floods. FastAPI now rejects it with 422, like the public map
    # route already did (public_map.py:84).
    mode: Literal["scene", "composite"] = "scene",
    ensure_gee=None,
):
    cache = get_cache()
    cache_key = satellite_image_flight_key(
        sensor=sensor,
        target_date=target_date,
        days_buffer=days_buffer,
        max_cloud=max_cloud,
        visualization=visualization,
        mode=mode,
    )
    cached = await cache.get(cache_key)
    if cached is not None:
        return cached

    async def _compute():
        svc = await _ensure_gee_async(ensure_gee)
        explorer = svc["get_image_explorer"]()
        result = await _run_blocking(
            explorer.get_image,
            sensor=sensor,
            target_date=target_date,
            days_buffer=days_buffer,
            max_cloud=max_cloud,
            visualization=visualization,
            mode=mode,
        )
        if "error" in result:
            raise NotFoundError(
                message=result.get("error", "Imagen no encontrada"),
                code="SATELLITE_IMAGE_NOT_FOUND",
            )
        await cache.set(cache_key, result, ttl_seconds=GEE_SENTINEL2_TTL)
        return result

    try:
        return await _coalesce_gee_miss(cache, cache_key, _compute)
    except AppException:
        raise
    except Exception as e:
        raise AppException(
            message=get_safe_error_detail(e, f"imagen {sensor}"),
            code="IMAGE_EXPLORER_ERROR",
            status_code=500,
        )


async def get_image_scenes_impl(
    *,
    sensor: str,
    target_date: date,
    days_buffer: int = 1,
    max_cloud: int = 80,
    visualization: str = "rgb",
    ensure_gee=None,
):
    cache = get_cache()
    cache_key = f"gee:image-scenes:{sensor}:{target_date.isoformat()}:{days_buffer}:{max_cloud}:{visualization}"
    cached = await cache.get(cache_key)
    if cached is not None:
        return cached
    svc = await _ensure_gee_async(ensure_gee)
    try:
        explorer = svc["get_image_explorer"]()
        result = await _run_blocking(
            explorer.get_image_scenes,
            sensor=sensor,
            target_date=target_date,
            days_buffer=days_buffer,
            max_cloud=max_cloud,
            visualization=visualization,
        )
        if "error" in result:
            raise NotFoundError(
                message=result.get("error", "Escenas no encontradas"),
                code="SATELLITE_SCENES_NOT_FOUND",
            )
        await cache.set(cache_key, result, ttl_seconds=GEE_SENTINEL2_TTL)
        return result
    except AppException:
        raise
    except Exception as e:
        raise AppException(
            message=get_safe_error_detail(e, f"escenas {sensor}"),
            code="IMAGE_SCENES_ERROR",
            status_code=500,
        )


async def compare_flood_dates_impl(
    *,
    flood_date: date,
    normal_date: date,
    days_buffer: int,
    max_cloud: int,
    ensure_gee,
):
    svc = await _ensure_gee_async(ensure_gee)
    try:
        explorer = svc["get_image_explorer"]()
        return await _run_blocking(
            explorer.get_flood_comparison,
            flood_date=flood_date,
            normal_date=normal_date,
            days_buffer=days_buffer,
            max_cloud=max_cloud,
        )
    except Exception as e:
        raise AppException(
            message=get_safe_error_detail(e, "comparacion de fechas"),
            code="IMAGE_COMPARE_ERROR",
            status_code=500,
        )


async def get_available_visualizations_impl():
    from app.domains.geo.gee_service import ImageExplorer

    visualizations = [
        {"id": key, "description": value["description"]}
        for key, value in ImageExplorer.VIS_PRESETS.items()
    ]
    return JSONResponse(
        content=visualizations,
        headers={"Cache-Control": "private, max-age=86400"},
    )


#: The catalog key every served read resolves against: the same
#: `(source_id, scope_kind, scope_id, scope_version)` the persisted baseline
#: and the curated seed (`lluvia_ext_002`) use. Spelled out here rather than
#: imported from the runbook CLI, which owns the WRITE side and takes both as
#: command-line arguments -- a served read that followed an operator's flag
#: would answer a different question on every box.
CATALOG_SCOPE = {
    "source_id": "chirps-v3-final",
    "scope_kind": "provider_asset",
    "scope_id": "zona_cc_ampliada",
    "scope_version": "v1",
}


async def get_historic_floods_impl(
    *,
    tier: Literal["extrema", "alta"] = catalog_view.DEFAULT_TIER,
    year: int | None = None,
    limit: int = Query(catalog_view.DEFAULT_LIMIT, ge=1, le=catalog_view.MAX_LIMIT),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    """The catalog-backed historic-flood list (D8-D12).

    The read is offloaded through :func:`_run_blocking` for the reason this
    module's own docstring records: both historic-flood handlers are
    ``async def``, and blocking work on the event loop inside exactly these
    handlers is what produced the 21-161 s tail latency on an unrelated PostGIS
    endpoint. Detection NEVER happens here -- the catalog is written by the
    hand-run runbook (D6) and this handler only reads it.
    """
    generation = await _run_blocking(read_events, db, **CATALOG_SCOPE)
    payload = catalog_view.build_catalog_response(
        generation, tier=tier, year=year, limit=limit, offset=offset
    )
    return JSONResponse(
        content=payload,
        # `private`, and five minutes rather than a day (D12). Over three
        # module constants `public, max-age=86400` was harmless; over a
        # DB-backed, filtered response on a router gated by
        # `Depends(_require_operator())` it is both a shared-cache leak and a
        # day-long staleness window after a detector run.
        headers={"Cache-Control": "private, max-age=300"},
    )


async def get_historic_flood_candidates_impl(
    *,
    flood_id: str,
    db: Session = Depends(get_db),
):
    """Persisted GEE shortlist for one catalog event. No Earth Engine."""
    from app.domains.geo.rainfall.imagery_shortlist import load_candidates, payload_from_rows

    generation = await _run_blocking(read_events, db, **CATALOG_SCOPE)
    flood = catalog_view.resolve_event(generation, flood_id)
    if not flood:
        raise NotFoundError(
            message=f"Inundacion '{flood_id}' no encontrada",
            code="FLOOD_NOT_FOUND",
            resource_type="historic_flood",
            resource_id=flood_id,
        )
    rows = await _run_blocking(load_candidates, db, flood_id)
    return JSONResponse(
        content=payload_from_rows(flood_id, rows),
        headers={"Cache-Control": "private, max-age=300"},
    )


async def get_historic_flood_water_delta_impl(
    *,
    flood_id: str,
    pre_scene_id: str | None = Query(default=None),
    post_scene_id: str | None = Query(default=None),
    db: Session = Depends(get_db),
):
    """MNDWI water hectares on zona_cc_ampliada for two operator-picked scenes."""
    from app.domains.geo.rainfall.imagery_shortlist import load_event_imagery
    from app.domains.geo.rainfall.water_delta import delta_for_event, resolve_pair_rows

    generation = await _run_blocking(read_events, db, **CATALOG_SCOPE)
    flood = catalog_view.resolve_event(generation, flood_id)
    if not flood:
        raise NotFoundError(
            message=f"Inundacion '{flood_id}' no encontrada",
            code="FLOOD_NOT_FOUND",
            resource_type="historic_flood",
            resource_id=flood_id,
        )
    rows = await _run_blocking(load_event_imagery, db, flood_id)
    pre, post = resolve_pair_rows(rows, pre_scene_id, post_scene_id)
    payload = await _run_blocking(delta_for_event, pre, post)
    return JSONResponse(
        content=payload,
        headers={"Cache-Control": "private, no-store"},
    )


async def get_all_imagery_shortlists_impl(
    *,
    db: Session = Depends(get_db),
):
    """One payload for every persisted shortlist. Avoids N+1 on the explorer."""
    from app.domains.geo.rainfall.imagery_shortlist import (
        all_shortlists_payload,
        load_all_pairs,
        load_all_shortlists,
    )

    grouped = await _run_blocking(load_all_shortlists, db)
    pairs = await _run_blocking(load_all_pairs, db)
    return JSONResponse(
        content=all_shortlists_payload(grouped, pairs),
        headers={"Cache-Control": "private, max-age=300"},
    )


async def get_historic_flood_tiles_impl(
    *,
    flood_id: str,
    visualization: str,
    ensure_gee,
    db: Session = Depends(get_db),
):
    """The imagery bridge, resolved against the catalog (D12, BLOCKER-1).

    It used to scan a module literal, which meant every id the catalog-backed
    list serves would 404 on the exact click this feature exists for. It now
    resolves through :func:`catalog_view.resolve_event` -- the SAME derivation
    the list renders with, against the SAME generation -- so the two surfaces
    cannot disagree about which events exist.

    Nor about WHICH RECORD an id names. ``resolve_event`` applies the list's own
    D8 precedence: a detected id the list suppressed behind a confirmed curated
    card resolves to that card, so the tiles are searched around the date, at
    the buffer and with the sensor the picker actually rendered. Serving the
    suppressed detected row instead would centre the search on a different day
    for a card the user never saw.

    ``db`` reaches here through ``_gee_async`` (`router.py:142-154`), which
    rebuilds the signature filtering out only ``ensure_gee``; no new wrapper.
    The read is offloaded through :func:`_run_blocking` for the reason this
    module's docstring records.
    """
    generation = await _run_blocking(read_events, db, **CATALOG_SCOPE)
    flood = catalog_view.resolve_event(generation, flood_id)
    if not flood:
        raise NotFoundError(
            message=f"Inundacion '{flood_id}' no encontrada",
            code="FLOOD_NOT_FOUND",
            resource_type="historic_flood",
            resource_id=flood_id,
        )

    svc = await _ensure_gee_async(ensure_gee)
    try:
        explorer = svc["get_image_explorer"]()
        flood_date = date.fromisoformat(flood["date"])
        days_buffer = int(flood.get("days_buffer") or (30 if flood_date.year < 2020 else 15))
        sensor = str(flood.get("sensor") or "sentinel2")
        max_cloud = int(flood.get("max_cloud") or 60)

        # Historic floods always composite (temporal median) for optical sensors
        # so transient clouds are rejected — this is the original use_median=True
        # behavior. SAR (Sentinel-1) has no optical clouds, so it stays scene.
        result = await _run_blocking(
            explorer.get_image,
            sensor=sensor,
            target_date=flood_date,
            days_buffer=days_buffer,
            max_cloud=max_cloud,
            visualization=visualization,
            mode="scene" if sensor == "sentinel1" else "composite",
        )

        if "error" in result:
            result = await _run_blocking(
                explorer.get_sentinel1_image,
                target_date=flood_date,
                days_buffer=days_buffer,
                visualization="vv_flood",
            )

        # An error dict used to be returned as HTTP 200, so monitors never
        # saw the miss (R1-004). Both the optical lookup and the SAR
        # fallback failed: this is not a tile payload.
        if "error" in result:
            raise NotFoundError(
                message="No se encontró una imagen para esta inundación",
                code="HISTORIC_FLOOD_IMAGE_NOT_FOUND",
                resource_type="historic_flood",
                resource_id=flood_id,
            )

        # Tag composite so a persisted flood selection regenerates with the
        # median (cloud-free) path on reload instead of drifting back to mosaic.
        # Check the RESULT sensor, not the requested one, so the SAR fallback
        # (which is scene/mosaic, no optical clouds) is never mislabeled.
        if "error" not in result and result.get("sensor") != "Sentinel-1":
            result.setdefault("composition_mode", "composite")
        result["flood_info"] = flood
        return result
    except AppException:
        raise
    except Exception as e:
        raise AppException(
            message=get_safe_error_detail(e, "inundacion historica"),
            code="HISTORIC_FLOOD_ERROR",
            status_code=500,
        )


async def export_qgis_project_impl():
    from app.config import settings
    from app.domains.geo.qgis_export import QGISProjectGenerator, fetch_vt_layers

    if not settings.martin_public_url:
        raise AppException(
            message="Martin tile server URL not configured (MARTIN_PUBLIC_URL)",
            code="MARTIN_URL_MISSING",
            status_code=503,
        )

    from starlette.concurrency import run_in_threadpool

    layers = await fetch_vt_layers(settings.martin_internal_url)
    zip_bytes = await run_in_threadpool(
        QGISProjectGenerator.build, layers, settings.martin_public_url
    )
    return StreamingResponse(
        iter([zip_bytes]),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="consorcio-canalero.qgz"'},
    )
