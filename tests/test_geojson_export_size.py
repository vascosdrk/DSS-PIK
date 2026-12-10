"""
Automated GeoJSON export byte-size & serialization hygiene regression tests.

Ensures official 80-kecamatan PDCHT & PDKM GeoJSON exports stay well under
downstream BMKG portal upload limits (< 2 MB, target < 1.8 MB) without losing
features, metadata, properties, or 5-decimal coordinate precision.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=False)
if not os.getenv("CEWS_DB_NAME") and os.getenv("DB_NAME"):
    os.environ["CEWS_DB_NAME"] = os.environ["DB_NAME"]

from backend.forecaster_persistence_service import (
    build_webgis_kecamatan_geojson,
    generate_webgis_json_output,
    serialize_compact_geojson,
    _round_geojson_coordinates,
)
from backend.main import (
    GeneratorJsonRequest,
    generate_json_only_endpoint,
    get_sih3_webgis_geojson_endpoint,
)


PROJECT_ROOT = Path(__file__).resolve().parent.parent
OFFICIAL_MAP_MODAL = PROJECT_ROOT / "frontend" / "src" / "components" / "OfficialMapModal.jsx"

REQUIRED_METADATA_KEYS = {
    "system",
    "institution",
    "period_id",
    "hazard_type",
    "crs",
    "total_kecamatan",
    "render_mode",
}

REQUIRED_FEATURE_PROP_KEYS = {
    "kecamatan_id",
    "kecamatan_name",
    "kabkot",
    "kdcpum",
    "kdpkab",
    "zom_label",
    "zom_codes",
    "warning_level",
    "fillColor",
    "stroke",
    "weight",
    "border_overlay",
}


def _assert_max_decimal_places(coords: Any, max_decimals: int = 5) -> None:
    if isinstance(coords, list):
        if coords and isinstance(coords[0], (int, float)):
            for val in coords:
                s = f"{val:.10f}".rstrip("0").rstrip(".")
                if "." in s:
                    assert len(s.split(".")[1]) <= max_decimals, f"Coordinate {val} exceeds {max_decimals} decimals"
        else:
            for child in coords:
                _assert_max_decimal_places(child, max_decimals=max_decimals)


def test_official_80_kecamatan_pdcht_and_pdkm_geojson_compact_under_2mb():
    for hazard_type in ("PDCHT", "PDKM"):
        res = generate_webgis_json_output(
            period_id="2026-12-das1",
            hazard_type=hazard_type,
            pdcht_resolution="DASARIAN",
        )
        geojson = res["geojson"]
        assert geojson["type"] == "FeatureCollection"
        assert len(geojson["features"]) == 80
        assert REQUIRED_METADATA_KEYS.issubset(set(geojson["metadata"].keys()))

        for feat in geojson["features"]:
            assert feat["type"] == "Feature"
            props = feat["properties"]
            assert REQUIRED_FEATURE_PROP_KEYS.issubset(set(props.keys()))
            assert props["stroke"] is False
            assert props["weight"] == 0
            assert props["border_overlay"] is False
            assert feat["geometry"] is not None

        # Verify coordinate precision hygiene (<= 5 decimals) on sampled features
        for feat in geojson["features"][:5]:
            _assert_max_decimal_places(feat["geometry"]["coordinates"], max_decimals=5)

        compact_str = serialize_compact_geojson(geojson)
        compact_bytes = len(compact_str.encode("utf-8"))
        pretty_bytes = len(json.dumps(geojson, ensure_ascii=False, indent=2).encode("utf-8"))

        print(
            f"[GEOJSON SIZE] {res['filename']}: "
            f"compact={compact_bytes:,} B ({compact_bytes / 1024:.1f} KB / {compact_bytes / 1048576:.2f} MB) "
            f"vs pretty={pretty_bytes:,} B ({pretty_bytes / 1048576:.2f} MB)"
        )

        # Compact format checks (no pretty-print indentation bloat)
        assert "\n  " not in compact_str
        assert compact_bytes == res["compact_size_bytes"]
        assert compact_bytes < 1_800_000, f"{hazard_type} GeoJSON exceeded 1.8 MB safety target: {compact_bytes:,} B"
        assert compact_bytes < 2_000_000, f"{hazard_type} GeoJSON exceeded 2 MB ceiling: {compact_bytes:,} B"

        # Confirm round-trip valid JSON with identical 80 features
        parsed = json.loads(compact_str)
        assert parsed["type"] == "FeatureCollection"
        assert len(parsed["features"]) == 80


def test_coordinate_rounding_trims_floating_point_noise():
    noisy = [[[104.52889123456789, 0.9227028123456789], [104.52889, 0.92270]]]
    cleaned = _round_geojson_coordinates(noisy, ndigits=5)
    assert cleaned == [[[104.52889, 0.9227], [104.52889, 0.9227]]]


def test_sih3_webgis_and_generator_json_endpoints_return_compact_under_2mb():
    # 1. GET /api/v1/publications/sih3/geojson
    resp = get_sih3_webgis_geojson_endpoint(period_id="2026-12-das1", hazard_type="PDCHT")
    assert "geo+json" in str(resp.media_type).lower()
    raw_bytes = resp.body
    assert len(raw_bytes) < 1_800_000
    assert b"\n  " not in raw_bytes
    parsed = json.loads(raw_bytes.decode("utf-8"))
    assert parsed["type"] == "FeatureCollection"
    assert len(parsed["features"]) == 80

    # 2. POST /api/v1/generator-output/generate-json
    req = GeneratorJsonRequest(
        period_id="2026-12-das1",
        hazard_type="PDCHT",
        pdcht_resolution="DASARIAN",
        kecamatan_decisions={},
    )
    gen_resp = generate_json_only_endpoint(
        payload=req,
        current_user={"authenticated": True, "username": "forecaster"},
    )
    assert "application/json" in str(gen_resp.media_type).lower()
    assert len(gen_resp.body) < 1_800_000
    assert b"\n  " not in gen_resp.body
    gen_data = json.loads(gen_resp.body.decode("utf-8"))
    assert gen_data["success"] is True
    assert gen_data["total_kecamatan"] == 80
    assert gen_data["compact_size_bytes"] < 1_800_000


def test_frontend_official_map_modal_downloads_compact_geojson_no_pretty_print():
    src = OFFICIAL_MAP_MODAL.read_text(encoding="utf-8")
    # Must NOT use JSON.stringify(..., null, 2) for GeoJSON download/copy
    assert not re.search(r"JSON\.stringify\s*\(\s*geojsonObj\s*,\s*null\s*,\s*2\s*\)", src)
    assert not re.search(r"JSON\.stringify\s*\(\s*jsonResult\.geojson\s*,\s*null\s*,\s*2\s*\)", src)
    assert "JSON.stringify(geojsonObj)" in src
