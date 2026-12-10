"""
Automated SIH3 Publication JSON Schema v1.0.0 contract tests.

Verifies that `POST /api/v1/generator-output/generate-json` and
`generate_official_sih3_json_output()` strictly match the official SIH3
publication schema (`PERINGATAN_DINI_KEPRI_<period_id>_<YYYYMMDD_HHMMSS>.json`):
- Exact 10 top-level keys (NO GeoJSON FeatureCollection / geometry / coordinates)
- schema_version == "1.0.0", province == {"code": "21", "name": "Kepulauan Riau"}
- Exactly 80 official Kepri kecamatan & 7 official kab/kota (21.01..21.72)
- Accurate reflection of active overrides & Generate AMAN mode across both kecamatan & regions
- Pretty UTF-8 size well under 500 KB (< 2 MB)
- OfficialMapModal.jsx wired to SIH3 JSON preview/download + secondary QGIS GeoJSON option
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=False)
if not os.getenv("CEWS_DB_NAME") and os.getenv("DB_NAME"):
    os.environ["CEWS_DB_NAME"] = os.environ["DB_NAME"]

from backend.main import GeneratorJsonRequest, generate_json_only_endpoint
from backend.regional_warning_service import (
    generate_official_sih3_json_output,
    serialize_sih3_publication_json,
    validate_sih3_json_payload,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OFFICIAL_MAP_MODAL = PROJECT_ROOT / "frontend" / "src" / "components" / "OfficialMapModal.jsx"

EXACT_TOP_LEVEL_KEYS = [
    "schema_version",
    "system",
    "institution",
    "publication",
    "source",
    "generated_at",
    "period",
    "province",
    "kecamatan",
    "regions",
]

REQUIRED_KECAMATAN_KEYS = {
    "kecamatan_id",
    "kecamatan_name",
    "kabkot",
    "parent_polygon_key",
    "stations_count",
    "inherited_from_parent",
    "overall_status",
    "warnings",
    "hazard_assessments",
    "recommendations",
    "final_decision",
}

REQUIRED_REGION_KEYS = {
    "region_code",
    "region_name",
    "sih3_polygon_key",
    "data_status",
    "overall_region_status",
    "station_coverage",
    "warnings",
    "hazard_assessments",
    "data_coverage",
    "recommendations",
    "final_decision",
    "operator_decision",
}

VALID_SHORT_KABKOT = {
    "BATAM",
    "BINTAN",
    "KARIMUN",
    "KEPULAUAN ANAMBAS",
    "LINGGA",
    "NATUNA",
    "TANJUNGPINANG",
}

VALID_POLYGON_KEYS = {
    "KOTA BATAM",
    "BINTAN",
    "KARIMUN",
    "KEPULAUAN ANAMBAS",
    "LINGGA",
    "NATUNA",
    "KOTA TANJUNGPINANG",
}

EXPECTED_REGION_CODES = {"21.01", "21.02", "21.03", "21.04", "21.05", "21.71", "21.72"}


def _assert_strict_sih3_v1_document(doc: dict) -> int:
    # Exact 10 top-level keys, zero GeoJSON keys
    assert list(doc.keys()) == EXACT_TOP_LEVEL_KEYS
    assert "type" not in doc
    assert "features" not in doc
    assert "geometry" not in doc
    assert "coordinates" not in doc

    assert doc["schema_version"] == "1.0.0"
    assert doc["system"] == "DSS-PIK"
    assert doc["institution"] == "BMKG Stasiun Meteorologi Kelas II Raja Haji Fisabilillah Tanjungpinang"
    assert doc["province"] == {"code": "21", "name": "Kepulauan Riau"}
    assert re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$", doc["generated_at"])

    # Source & Period populated
    assert re.match(r"^\d{4}-\d{2}-\d{2}$", str(doc["source"]["observation_cutoff_date"]))
    assert re.match(r"^\d{4}-\d{2}-\d{2}$", str(doc["period"]["valid_from"]))
    assert re.match(r"^\d{4}-\d{2}-\d{2}$", str(doc["period"]["valid_until"]))

    # 80 kecamatan
    kecs = doc["kecamatan"]
    assert isinstance(kecs, list) and len(kecs) == 80
    # Sorted by kecamatan_id
    kids = [k["kecamatan_id"] for k in kecs]
    assert kids == sorted(kids)
    for k in kecs:
        assert set(k.keys()) == REQUIRED_KECAMATAN_KEYS
        assert k["kabkot"] in VALID_SHORT_KABKOT
        assert k["parent_polygon_key"] in VALID_POLYGON_KEYS
        assert k["kecamatan_name"] == k["kecamatan_name"].upper()
        assert set(k["hazard_assessments"].keys()) == {"PDKM", "PDCHT"}
        assert set(k["recommendations"].keys()) == {"PDKM", "PDCHT"}
        assert "geometry" not in k and "coordinates" not in k

    # 7 regions
    regs = doc["regions"]
    assert isinstance(regs, list) and len(regs) == 7
    assert {r["region_code"] for r in regs} == EXPECTED_REGION_CODES
    for r in regs:
        assert set(r.keys()) == REQUIRED_REGION_KEYS
        assert r["sih3_polygon_key"] in VALID_POLYGON_KEYS
        assert set(r["hazard_assessments"].keys()) == {"PDKM", "PDCHT"}
        assert set(r["recommendations"].keys()) == {"PDKM", "PDCHT"}
        assert "geometry" not in r and "coordinates" not in r

    # Official Draft-2020-12 JSON Schema & 18-point QC validator
    val = validate_sih3_json_payload(doc)
    assert val["valid"] is True, f"SIH3 validation failed: {val['errors']}"

    raw_str = serialize_sih3_publication_json(doc)
    raw_bytes = len(raw_str.encode("utf-8"))
    assert '"FeatureCollection"' not in raw_str
    assert '"coordinates"' not in raw_str
    assert raw_bytes < 500_000, f"SIH3 JSON unexpectedly large: {raw_bytes:,} B"
    return raw_bytes


def test_generate_json_endpoint_returns_exact_sih3_v1_schema_and_filename():
    req = GeneratorJsonRequest(
        period_id="2026-12-das1",
        hazard_type="PDCHT",
        pdcht_resolution="DASARIAN",
        kecamatan_decisions={},
    )
    resp = generate_json_only_endpoint(
        payload=req,
        current_user={"authenticated": True, "username": "forecaster"},
    )
    data = json.loads(resp.body.decode("utf-8"))
    assert data["success"] is True
    assert data["format"] == "SIH3_PUBLICATION_V1"
    assert data["schema_version"] == "1.0.0"
    assert data["total_kecamatan"] == 80
    assert data["total_regions"] == 7
    assert re.fullmatch(r"PERINGATAN_DINI_KEPRI_2026-12-das1_\d{8}_\d{6}\.json", data["filename"])

    sih3_doc = data["sih3_json"]
    size_bytes = _assert_strict_sih3_v1_document(sih3_doc)
    assert size_bytes == data["file_size_bytes"]
    print(f"[SIH3 v1.0.0] {data['filename']}: {size_bytes:,} B ({size_bytes / 1024:.1f} KB)")


def test_sih3_json_reflects_forecaster_overrides_and_aman_mode():
    # 1. Explicit per-kecamatan PDCHT override propagates to both kecamatan and parent region
    res_ov = generate_official_sih3_json_output(
        period_id="2026-12-das1",
        hazard_type="PDCHT",
        pdcht_resolution="DASARIAN",
        kecamatan_decisions={
            "BINTAN_BINTAN_TIMUR": {
                "warning_type": "PDCHT",
                "classification": "SIAGA",
                "override_reason": "Verifikasi citra radar & model lokal",
            }
        },
        operator_name="forecaster_test",
    )
    doc_ov = res_ov["sih3_json"]
    _assert_strict_sih3_v1_document(doc_ov)
    bt = next(k for k in doc_ov["kecamatan"] if k["kecamatan_id"] == "BINTAN_BINTAN_TIMUR")
    assert bt["hazard_assessments"]["PDCHT"]["final_level"] == "SIAGA"
    assert any(w["hazard_code"] == "PDCHT" and w["final_level"] == "SIAGA" for w in bt["warnings"])
    bintan_reg = next(r for r in doc_ov["regions"] if r["region_code"] == "21.01")
    assert bintan_reg["hazard_assessments"]["PDCHT"]["final_level"] in ("SIAGA", "AWAS")

    # 2. Explicit AMAN mode sets all 80 kecamatan & all 7 regions to AMAN with zero active warnings
    res_aman = generate_official_sih3_json_output(
        period_id="2026-12-das1",
        hazard_type="AMAN",
        operator_name="forecaster_test",
    )
    doc_aman = res_aman["sih3_json"]
    _assert_strict_sih3_v1_document(doc_aman)
    assert all(k["overall_status"] == "AMAN" and k["warnings"] == [] for k in doc_aman["kecamatan"])
    assert all(r["overall_region_status"] == "AMAN" and r["warnings"] == [] for r in doc_aman["regions"])


def test_frontend_official_map_modal_wired_to_sih3_v1_and_secondary_gis_geojson():
    src = OFFICIAL_MAP_MODAL.read_text(encoding="utf-8")
    assert "jsonResult?.sih3_json" in src
    assert "Unduh JSON SIH3" in src
    assert "Unduh GeoJSON (QGIS)" in src
    assert "SIH3_WEBGIS_GEOJSON" in src
    assert "PERINGATAN_DINI_KEPRI.json" in src
