"""Public-map allowlist accepts operator-published NISAR SME2 params."""

from app.domains.geo.public_map import _validated_current_image


def test_public_map_accepts_nisar_sme2_scene_params() -> None:
    validated = _validated_current_image(
        {
            "sensor": "NISAR SME2",
            "target_date": "2026-06-05",
            "visualization": "soil_moisture",
            "max_cloud": None,
            "days_buffer": 12,
            "mode": "scene",
        }
    )

    assert validated is not None
    params, sensor_endpoint, target_date, mode = validated
    assert params.sensor == "NISAR SME2"
    assert sensor_endpoint == "nisar"
    assert target_date.isoformat() == "2026-06-05"
    assert mode == "scene"


def test_public_map_rejects_nisar_composite_mode() -> None:
    validated = _validated_current_image(
        {
            "sensor": "NISAR SME2",
            "target_date": "2026-06-05",
            "visualization": "soil_moisture",
            "days_buffer": 12,
            "mode": "composite",
        }
    )

    assert validated is None
