"""
tests/test_ecmwf_mat_ingestion.py

Comprehensive unit & integration test suite for:
1. ECMWF `.mat` filename auto-detection (Dasarian & Bulanan) + manual overrides
2. MATLAB v5 `tpOriGrid` (100, 62, 176) uint32 x100 parsing, zero-padded col 0 masking,
   verified native ECMWF N->S latitude orientation (+10.0..-14.4), EnsMean & probability fields
3. AIITools MATLAB-exact Nearest Neighbor (0.4 deg N->S) extraction to all 57 master stations
   & vectorized IDW 0.005 deg (N->S) extraction to all 80 kecamatan
4. 80-kecamatan PDCHT grid recommendation (43 0-Pos kecamatan resolve to AMAN/WASPADA/SIAGA/AWAS)
5. 80-kecamatan PDKM 3-factor rule (HTH + SPI + PB20 > 70% -> WASPADA, never SIAGA/AWAS)
6. FastAPI upload endpoint (`POST /api/v1/forecast/upload-mat`), `GET /api/v1/forecast/kecamatan`,
   and idempotent re-upload on `(vintage_date, target_period, resolution)`
7. Frontend `.mat` upload UI & `OfficialMapModal` header/footer layout contracts
"""

from __future__ import annotations

import asyncio
import io
import os
from pathlib import Path

import numpy as np
import pytest
from fastapi import UploadFile
from scipy.io import savemat

os.environ.setdefault("CEWS_DB_NAME", "cews_db_migration_test")

from backend.database import get_db
from backend.ecmwf_mat_processor import (
    GRID_LATS,
    GRID_LONS,
    compute_ensemble_fields,
    ensure_kecamatan_forecast_table,
    extract_mat_to_stations_and_kecamatan,
    get_kecamatan_sampling_mesh,
    load_mat_ensemble_grid,
    parse_mat_filename,
    resolve_mat_metadata,
)
from backend.regional_warning_service import (
    compute_kecamatan_recommendations,
    get_canonical_kecamatan_list,
    get_station_kecamatan_mapping,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def _make_synthetic_mat_bytes(rain_mm_3d: np.ndarray, scale_uint32: bool = True) -> bytes:
    """Serializes a (N, 62, 176) rainfall matrix into MATLAB v5 `.mat` bytes."""
    arr = np.round(rain_mm_3d * 100.0).astype(np.uint32) if scale_uint32 else rain_mm_3d.astype(np.float64)
    buf = io.BytesIO()
    savemat(buf, {"tpOriGrid": arr})
    return buf.getvalue()


def _build_dummy_snapshot(period_id: str = "2099-12-das1", hth_override_by_sid=None, spi_override_by_sid=None):
    """Builds a minimal 57-station snapshot dict for deterministic recommendation unit tests."""
    from backend.ecmwf_mat_processor import load_master_stations_with_coords

    hth_map = hth_override_by_sid or {}
    spi_map = spi_override_by_sid or {}
    stations = load_master_stations_with_coords()
    items = []
    for s in stations:
        sid = s["station_id"].upper()
        items.append({
            "station_id": sid,
            "station_name": s["station_name"],
            "kabupaten": s["kabupaten"],
            "latitude": s["latitude"],
            "longitude": s["longitude"],
            "hth_days": hth_map.get(sid, 5),
            "hth_uncertain": False,
            "spi_value": spi_map.get(sid, 0.2),
            "spi_value_90d": spi_map.get(sid, 0.2),
            "forecast_pb20": 10.0,
            "forecast_pa150": 5.0,
            "forecast_pa200": 0.0,
            "forecast_pa300": 0.0,
            "monthly_pa300": 5.0,
            "monthly_pa400": 0.0,
            "monthly_pa500": 0.0,
        })
    return {
        "period_id": period_id,
        "evaluation_period": "Dasarian I Desember 2099",
        "observation_cutoff_date": "2099-11-30",
        "forecast_issue_date": "2099-11-27",
        "items": items,
    }


# ------------------------------------------------------------------------------
# 1. Filename Auto-Detection (DASARIAN & BULANAN + Overrides)
# ------------------------------------------------------------------------------
def test_mat_filename_autodetection_dasarian_and_bulanan():
    d1 = parse_mat_filename("tpOriDas.2026.12.das.1_ver_2026.11.27.mat")
    assert d1["matched"] is True
    assert d1["resolution"] == "DASARIAN"
    assert d1["target_period"] == "2026-12-das1"
    assert d1["target_year"] == 2026
    assert d1["target_month"] == 12
    assert d1["target_dasarian"] == 1
    assert d1["vintage_date"] == "2026-11-27"

    d2 = parse_mat_filename("tpDas.2026.12.das.3_ver_2026.11.27.mat")
    assert d2["matched"] is True
    assert d2["resolution"] == "DASARIAN"
    assert d2["target_period"] == "2026-12-das3"
    assert d2["vintage_date"] == "2026-11-27"

    m1 = parse_mat_filename("tpOriMon.2026.12_ver_2026.11.27.mat")
    assert m1["matched"] is True
    assert m1["resolution"] == "BULANAN"
    assert m1["target_period"] == "2026-12"
    assert m1["target_dasarian"] == 0
    assert m1["vintage_date"] == "2026-11-27"

    m2 = parse_mat_filename("tpOriMon.2026.12.mon.1_ver_2026.11.27.mat")
    assert m2["matched"] is True
    assert m2["resolution"] == "BULANAN"
    assert m2["target_period"] == "2026-12"
    assert m2["vintage_date"] == "2026-11-27"

    # Manual override for non-standard filename
    ov = resolve_mat_metadata(
        filename="custom_forecast_grid.mat",
        resolution="DASARIAN",
        target_period="2026-12-das2",
        vintage_date="2026-11-27",
        model_source="InaMME",
    )
    assert ov["resolution"] == "DASARIAN"
    assert ov["target_period"] == "2026-12-das2"
    assert ov["vintage_date"] == "2026-11-27"
    assert ov["model_source"] == "InaMME"


# ------------------------------------------------------------------------------
# 2. Synthetic .mat Parsing, Scaling, Zero-Padded Col 0, N->S Grid & Probabilities
# ------------------------------------------------------------------------------
def test_mat_grid_parsing_scaling_north_to_south_and_probabilities():
    # Construct (100, 62, 176):
    # - Col 0 (90.0E) zero-padded across all 62 rows
    # - South band (lat < 1.8°N, e.g. Lingga/Bintan): 80 members = 10 mm, 20 members = 60 mm
    #   -> EnsMean = 20.0 mm, pb20 = 80.0%, pb50 = 80.0%, pa50 = 20.0%, pa150 = 0.0%
    # - North band (lat >= 1.8°N, e.g. Natuna/Anambas): 70 members = 220 mm, 30 members = 100 mm
    #   -> EnsMean = 184.0 mm, pb20 = 0.0%, pb100 = 0.0%, pa100 = 100.0% (members >= 100!),
    #      pa150 = 70.0%, pa200 = 70.0%, pa300 = 0.0%
    rain = np.zeros((100, 62, 176), dtype=np.float64)
    south_rows = GRID_LATS < 1.8
    north_rows = ~south_rows

    rain[:80, south_rows, 1:] = 10.0
    rain[80:, south_rows, 1:] = 60.0

    rain[:70, north_rows, 1:] = 220.0
    rain[70:, north_rows, 1:] = 100.0

    # Zero-padded col 0 (90.0E)
    rain[:, :, 0] = 0.0

    mat_bytes = _make_synthetic_mat_bytes(rain, scale_uint32=True)
    loaded, info = load_mat_ensemble_grid(mat_bytes)
    assert info["variable_name"] == "tpOriGrid"
    assert info["ensemble_members"] == 100
    assert info["scale_applied"] == 0.01
    assert info["orientation"] == "N->S (10.0..-14.4)"
    assert loaded.shape == (100, 62, 176)

    fields, valid_mask = compute_ensemble_fields(loaded)
    # Col 0 MUST be masked out
    assert not np.any(valid_mask[:, 0])
    assert np.all(valid_mask[:, 1:])

    # Verify North -> South mapping (row 0 = +10.0°N, row 61 = -14.4°S)
    assert pytest.approx(GRID_LATS[0], abs=1e-6) == 10.0
    assert pytest.approx(GRID_LATS[-1], abs=1e-6) == -14.4
    assert pytest.approx(GRID_LONS[0], abs=1e-6) == 90.0
    assert pytest.approx(GRID_LONS[-1], abs=1e-6) == 160.0

    # Row 0 is North (+10.0°N -> 184.0 mm), Row 61 is South (-14.4°S -> 20.0 mm)
    assert pytest.approx(fields["ens_mean"][0, 10], abs=1e-4) == 184.0
    assert pytest.approx(fields["pb100"][0, 10], abs=1e-4) == 0.0
    assert pytest.approx(fields["pa100"][0, 10], abs=1e-4) == 100.0
    assert pytest.approx(fields["pa150"][0, 10], abs=1e-4) == 70.0
    assert pytest.approx(fields["pa200"][0, 10], abs=1e-4) == 70.0
    assert pytest.approx(fields["pa300"][0, 10], abs=1e-4) == 0.0

    assert pytest.approx(fields["ens_mean"][-1, 10], abs=1e-4) == 20.0
    assert pytest.approx(fields["pb20"][-1, 10], abs=1e-4) == 80.0
    assert pytest.approx(fields["pb50"][-1, 10], abs=1e-4) == 80.0
    assert pytest.approx(fields["pa50"][-1, 10], abs=1e-4) == 20.0

    # Run full extraction -> verify Northern Natuna vs Southern Lingga reflect N->S orientation!
    extracted = extract_mat_to_stations_and_kecamatan(
        mat_bytes,
        "tpOriDas.2026.12.das.1_ver_2026.11.27.mat",
    )
    assert len(extracted["stations"]) == 57
    assert len(extracted["kecamatan"]) == 80

    # Check Natuna (lat ~3.9°N) vs Lingga (lat ~-0.2°S)
    natuna_kecs = [k for k in extracted["kecamatan"] if k["kab_kota"] == "NATUNA"]
    lingga_kecs = [k for k in extracted["kecamatan"] if k["kab_kota"] == "LINGGA"]
    assert len(natuna_kecs) > 0 and len(lingga_kecs) > 0
    assert natuna_kecs[0]["ens_mean"] > 150.0
    assert natuna_kecs[0]["pa200"] > 50.0
    assert lingga_kecs[0]["ens_mean"] < 40.0
    assert lingga_kecs[0]["pb20"] > 70.0


def test_aiitools_nearest_neighbor_exact_cell_shared_cell_and_north_south_anomaly():
    # Build (100, 62, 176) baseline = 50.0 mm everywhere (col 0 = 0.0)
    # Place distinct signatures on explicit N->S rows:
    # - Wet anomaly at lat=+0.8° (r=23), lon=104.4° (c=36) [Tanjungpinang / RHF + Toapaya Asri]:
    #   63 members = 200.01 mm, 32 members = 120.00 mm, 5 members = 50.00 mm
    #   -> exact EnsMean = (63*200.01 + 32*120.00 + 5*50.00)/100 = 166.9063 mm
    #   -> pb20=0, pb50=0, pa50=100, pb100=5, pa100=95, pb150=37, pa150=63, pa200=63
    # - Dry anomaly at lat=+4.8° (r=13), lon=108.0° (c=45) [Pulau Laut, northern Natuna]:
    #   85 members = 12.00 mm, 15 members = 25.00 mm -> EnsMean = 13.9500 mm, pb20 = 85
    # - Decoy values at inverted S->N rows (-5.2°S -> r=38; -9.2°S -> r=48) = 400.0 mm
    rain = np.full((100, 62, 176), 50.0, dtype=np.float64)
    rain[:, :, 0] = 0.0

    # Decoy southern hemisphere rows (would be erroneously sampled if S->N inverted!)
    rain[:, 38, :] = 400.0
    rain[:, 48, :] = 400.0

    # Exact wet anomaly at r=23 (+0.8°N), c=36 (104.4°E) — shared by RHF & Toapaya Asri
    rain[:63, 23, 36] = 200.01
    rain[63:95, 23, 36] = 120.00
    rain[95:, 23, 36] = 50.00

    # Exact dry anomaly at r=13 (+4.8°N), c=44..46 (107.6..108.4°E) — Pulau Laut area
    rain[:85, 13, 44:47] = 12.00
    rain[85:, 13, 44:47] = 25.00

    mat_bytes = _make_synthetic_mat_bytes(rain, scale_uint32=True)
    res = extract_mat_to_stations_and_kecamatan(
        mat_bytes,
        "tpOriDas.2026.12.das.2_ver_2026.12.07.mat",
    )

    by_sid = {s["station_id"]: s for s in res["stations"]}
    rhf = by_sid["21720201A"]      # (0.9227, 104.5289) -> r=23, c=36
    toapaya = by_sid["21011201A"]  # (0.9830, 104.5547) -> r=23, c=36

    # 1. Exact cell extraction (1e-4 precision) & NOT polluted by neighbor IDW or southern decoy
    assert (rhf["grid_row"], rhf["grid_col"]) == (23, 36)
    assert (toapaya["grid_row"], toapaya["grid_col"]) == (23, 36)
    assert pytest.approx(rhf["ens_mean"], abs=1e-4) == 166.9063
    assert rhf["pb20"] == 0.0
    assert rhf["pb50"] == 0.0
    assert rhf["pa50"] == 100.0
    assert rhf["pb100"] == 5.0
    assert rhf["pa100"] == 95.0
    assert rhf["pb150"] == 37.0
    assert rhf["pa150"] == 63.0
    assert rhf["pa200"] == 63.0

    # 2. Stations sharing the same 0.4° cell MUST match identically (AIITools parity)
    for k in ("ens_mean", "pb20", "pb50", "pb100", "pb150", "pa50", "pa100", "pa150", "pa200", "pa250", "pa300"):
        assert rhf[k] == toapaya[k], f"Shared cell mismatch for {k}: RHF={rhf[k]} vs Toapaya={toapaya[k]}"

    # 3. pbX + paX == 100 and exact integer percentages across ALL 57 stations
    for s in res["stations"]:
        for t in (50, 100, 150, 200):
            assert pytest.approx(s[f"pb{t}"] + s[f"pa{t}"], abs=1e-6) == 100.0
        for p_key in ("pb20", "pb50", "pb100", "pb150", "pa50", "pa100", "pa150", "pa200", "pa250", "pa300"):
            assert float(s[p_key]).is_integer()

    # 4. 80-kecamatan N->S check: Pulau Laut (northern Natuna, ~4.7°N) gets dry anomaly (< 40 mm),
    #    NOT the 400 mm southern-hemisphere decoy; Tanjungpinang gets wet anomaly (> 80 mm)
    kec_by_id = {k["kecamatan_id"]: k for k in res["kecamatan"]}
    pulau_laut = kec_by_id["NATUNA_PULAU_LAUT"]
    tpi_kecs = [k for kid, k in kec_by_id.items() if "TANJUNGPINANG" in kid or "TANJUNG_PINANG" in kid]
    assert len(tpi_kecs) > 0
    assert pulau_laut["ens_mean"] < 40.0
    assert pulau_laut["pb20"] > 50.0
    assert max(k["ens_mean"] for k in tpi_kecs) > 100.0
    assert max(k["ens_mean"] for k in res["kecamatan"]) < 250.0  # never samples r=38/48 400 mm decoy


# ------------------------------------------------------------------------------
# 3. IDW 0.005° Coverage Across All 57 Stations & All 80 Kecamatan Polygons
# ------------------------------------------------------------------------------
def test_idw_extraction_all_57_stations_and_80_kecamatan():
    mesh = get_kecamatan_sampling_mesh()
    assert len(mesh["kecamatan"]) == 80
    assert all(k["sample_points_count"] >= 1 for k in mesh["kecamatan"])

    rain = np.full((100, 62, 176), 160.0, dtype=np.float64)
    rain[:, :, 0] = 0.0
    mat_bytes = _make_synthetic_mat_bytes(rain, scale_uint32=True)

    res = extract_mat_to_stations_and_kecamatan(
        mat_bytes,
        "tpOriDas.2026.12.das.1_ver_2026.11.27.mat",
    )
    assert len(res["stations"]) == 57
    assert len(res["kecamatan"]) == 80
    for stn in res["stations"]:
        assert pytest.approx(stn["ens_mean"], abs=0.05) == 160.0
        assert pytest.approx(stn["pa150"], abs=0.05) == 100.0
        assert pytest.approx(stn["pa200"], abs=0.05) == 0.0
    for kec in res["kecamatan"]:
        assert pytest.approx(kec["ens_mean"], abs=0.05) == 160.0
        assert pytest.approx(kec["pa150"], abs=0.05) == 100.0
        assert pytest.approx(kec["pa200"], abs=0.05) == 0.0
        assert kec["sample_points_count"] >= 1


# ------------------------------------------------------------------------------
# 4 & 5. 80-Kecamatan PDCHT Grid & PDKM 3-Factor Rule (HTH + SPI + PB20 > 70%)
# ------------------------------------------------------------------------------
def test_80_kecamatan_pdcht_and_pdkm_three_factor_rules():
    canonical_kec = get_canonical_kecamatan_list()
    assert len(canonical_kec) == 80

    stn_map = get_station_kecamatan_mapping()
    kec_ids_with_stations = {
        f"{str(v['kabkot']).strip().upper()}_{str(v['kecamatan']).strip().upper()}".replace(" ", "_")
        for v in stn_map.values()
    }
    zero_pos_kecs = [k["kecamatan_id"] for k in canonical_kec if k["kecamatan_id"] not in kec_ids_with_stations]
    pos_kecs = [k["kecamatan_id"] for k in canonical_kec if k["kecamatan_id"] in kec_ids_with_stations]
    assert len(zero_pos_kecs) >= 40
    assert len(pos_kecs) >= 30

    # Pick specific test kecamatans:
    # - 0-Pos A: dry grid pb20=78% (>70 -> PDKM WASPADA), low rain -> PDCHT AMAN
    # - 0-Pos B: pb20=100% (MUST still be PDKM WASPADA, NEVER SIAGA/AWAS!), pa300=65% -> PDCHT AWAS
    # - 0-Pos C: pb20=15% (<=70 -> PDKM AMAN), pa200=55% -> PDCHT SIAGA
    # - >=1-Pos D: station HTH=45 days (SIAGA) + grid pb20=85% (WASPADA) -> highest severity = SIAGA
    # - >=1-Pos E: station HTH=5, SPI=0.2 (AMAN) + grid pb20=76% (>70) -> escalates to WASPADA
    z_a, z_b, z_c = zero_pos_kecs[0], zero_pos_kecs[1], zero_pos_kecs[2]
    p_d, p_e = pos_kecs[0], pos_kecs[1]

    # Find a manual station inside p_d so we can set its HTH=45 (SIAGA)
    sid_in_pd = next(
        sid.upper()
        for sid, m in stn_map.items()
        if f"{str(m['kabkot']).strip().upper()}_{str(m['kecamatan']).strip().upper()}".replace(" ", "_") == p_d
    )

    grid_override = {}
    for k in canonical_kec:
        kid = k["kecamatan_id"]
        grid_override[kid] = {
            "kecamatan_id": kid,
            "vintage_date": "2099-11-27",
            "model_source": "ECMWF-COR",
            "source_filename": "tpOriDas.2099.12.das.1_ver_2099.11.27.mat",
            "sample_points_count": 50,
            "ens_mean": 45.0,
            "ens_max": 52.0,
            "pb20": 12.0,
            "pa50": 35.0,
            "pa100": 10.0,
            "pa150": 5.0,
            "pa200": 0.0,
            "pa250": 0.0,
            "pa300": 0.0,
            "pa400": 0.0,
            "pa500": 0.0,
        }

    grid_override[z_a].update({"pb20": 78.0, "pa150": 0.0})
    grid_override[z_b].update({"pb20": 100.0, "pa150": 80.0, "pa200": 70.0, "pa300": 65.0})
    grid_override[z_c].update({"pb20": 15.0, "pa150": 60.0, "pa200": 55.0, "pa300": 10.0})
    grid_override[p_d].update({"pb20": 85.0, "pa150": 52.0, "pa200": 10.0, "pa300": 0.0})
    grid_override[p_e].update({"pb20": 76.0, "pa150": 5.0})

    snap = _build_dummy_snapshot(
        period_id="2099-12-das1",
        hth_override_by_sid={sid_in_pd: 45},  # 31-60 days -> SIAGA
    )

    rec = compute_kecamatan_recommendations(
        period_id="2099-12-das1",
        snap_override=snap,
        pdcht_resolution="DASARIAN",
        kecamatan_grid_override=grid_override,
    )
    assert rec["total_kecamatan"] == 80
    by_id = {item["kecamatan_id"]: item for item in rec["kecamatan"]}

    # ALL 43 0-Pos kecamatan resolve to valid statuses (ZERO INSUFFICIENT_DATA!)
    for zid in zero_pos_kecs:
        assert by_id[zid]["pdcht"]["recommended_level"] in ("AMAN", "WASPADA", "SIAGA", "AWAS")
        assert by_id[zid]["pdkm"]["recommended_level"] in ("AMAN", "WASPADA")
        assert "Grid ECMWF (.mat)" in by_id[zid]["pdcht"]["basis_label"]
        assert "0 Pos (Tanpa Obs HTH/SPI)" in by_id[zid]["pdkm"]["basis_label"]

    # Check exact cases:
    assert by_id[z_a]["pdkm"]["recommended_level"] == "WASPADA"
    assert by_id[z_a]["pdcht"]["recommended_level"] == "AMAN"

    # PB20=100% MUST NEVER exceed WASPADA!
    assert by_id[z_b]["pdkm"]["recommended_level"] == "WASPADA"
    assert by_id[z_b]["pdcht"]["recommended_level"] == "AWAS"

    assert by_id[z_c]["pdkm"]["recommended_level"] == "AMAN"
    assert by_id[z_c]["pdcht"]["recommended_level"] == "SIAGA"

    # >=1 Pos: HTH SIAGA + PB20 85% -> SIAGA wins; PDCHT pa150=52% -> WASPADA
    assert by_id[p_d]["pdkm"]["recommended_level"] == "SIAGA"
    assert by_id[p_d]["pdcht"]["recommended_level"] == "WASPADA"

    # >=1 Pos: HTH/SPI AMAN + PB20 76% -> escalates to WASPADA
    assert by_id[p_e]["pdkm"]["recommended_level"] == "WASPADA"

    # Backwards-compatibility fallback when NO .mat grid exists -> 0-Pos stays INSUFFICIENT_DATA
    rec_fallback = compute_kecamatan_recommendations(
        period_id="2099-12-das1",
        snap_override=snap,
        pdcht_resolution="DASARIAN",
        kecamatan_grid_override={},
    )
    fb_by_id = {item["kecamatan_id"]: item for item in rec_fallback["kecamatan"]}
    assert fb_by_id[z_a]["pdcht"]["recommended_level"] == "INSUFFICIENT_DATA"
    assert fb_by_id[z_a]["pdkm"]["recommended_level"] == "INSUFFICIENT_DATA"


# ------------------------------------------------------------------------------
# 6. Upload Endpoint Integration + Idempotent Re-Upload (Isolated Year 2099)
# ------------------------------------------------------------------------------
def test_upload_mat_api_and_idempotent_reupload():
    from backend.main import get_kecamatan_forecast_endpoint, upload_ecmwf_mat_endpoint

    ensure_kecamatan_forecast_table()
    mock_user = {"username": "test_mat_operator", "role": "forecaster"}

    rain_das = np.full((100, 62, 176), 175.0, dtype=np.float64)
    rain_das[:, :, 0] = 0.0
    mat_das_bytes = _make_synthetic_mat_bytes(rain_das, scale_uint32=True)

    rain_mon = np.full((100, 62, 176), 350.0, dtype=np.float64)
    rain_mon[:, :, 0] = 0.0
    mat_mon_bytes = _make_synthetic_mat_bytes(rain_mon, scale_uint32=True)

    try:
        # 1st upload (multi-file: 1 Dasarian + 1 Bulanan)
        body1 = asyncio.run(
            upload_ecmwf_mat_endpoint(
                files=[
                    UploadFile(
                        file=io.BytesIO(mat_das_bytes),
                        filename="tpOriDas.2099.12.das.1_ver_2099.11.27.mat",
                    ),
                    UploadFile(
                        file=io.BytesIO(mat_mon_bytes),
                        filename="tpOriMon.2099.12_ver_2099.11.27.mat",
                    ),
                ],
                model_source="ECMWF-COR",
                resolution=None,
                target_period=None,
                vintage_date=None,
                current_user=mock_user,
            )
        )
        assert body1["status"] == "SUCCESS"
        assert body1["files_processed"] == 2
        assert body1["files"][0]["stations_saved"] == 57
        assert body1["files"][0]["kecamatan_saved"] == 80
        assert body1["files"][0]["resolution"] == "DASARIAN"
        assert body1["files"][1]["resolution"] == "BULANAN"
        assert body1["files"][1]["stations_saved"] == 57
        assert body1["files"][1]["kecamatan_saved"] == 80

        # 2nd identical re-upload (idempotent upsert — no duplicate key error, exact same 80 rows in DB)
        body2 = asyncio.run(
            upload_ecmwf_mat_endpoint(
                files=[
                    UploadFile(
                        file=io.BytesIO(mat_das_bytes),
                        filename="tpOriDas.2099.12.das.1_ver_2099.11.27.mat",
                    ),
                ],
                model_source="ECMWF-COR",
                resolution=None,
                target_period=None,
                vintage_date=None,
                current_user=mock_user,
            )
        )
        assert body2["status"] == "SUCCESS"
        assert body2["files_processed"] == 1

        # Query GET /api/v1/forecast/kecamatan handler
        kdata = get_kecamatan_forecast_endpoint(
            target_period="2099-12-das1",
            vintage_date=None,
            resolution="DASARIAN",
            cutoff_date=None,
            current_user=mock_user,
        )
        assert kdata["available"] is True
        assert kdata["total_kecamatan"] == 80
        assert kdata["vintage_date"] == "2099-11-27"
        assert len(kdata["items"]) == 80
        assert pytest.approx(kdata["items"][0]["pa150"], abs=0.1) == 100.0

        # Verify MariaDB uniqueness (strictly 80 rows for 2099-12-das1, not 160)
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT COUNT(*) AS cnt FROM cews_forecast_kecamatan_snapshot WHERE target_period = '2099-12-das1' AND vintage_date = '2099-11-27'"
                )
                assert cur.fetchone()["cnt"] == 80
                cur.execute(
                    "SELECT COUNT(DISTINCT station_id) AS cnt FROM cews_forecast_snapshot WHERE target_year = 2099 AND target_month = 12 AND target_dasarian = 1 AND issue_date = '2099-11-27'"
                )
                assert cur.fetchone()["cnt"] == 57
                cur.execute(
                    "SELECT COUNT(DISTINCT station_id) AS cnt FROM cews_forecast_deterministic_snapshot WHERE target_year = 2099 AND target_month = 12 AND target_dasarian = 1 AND issue_date = '2099-11-27'"
                )
                assert cur.fetchone()["cnt"] == 57
    finally:
        # Clean up synthetic 2099 test rows so local dev DB remains clean
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM cews_forecast_kecamatan_snapshot WHERE target_period IN ('2099-12-das1', '2099-12')")
                cur.execute("DELETE FROM cews_forecast_snapshot WHERE target_year = 2099")
                cur.execute("DELETE FROM cews_forecast_deterministic_snapshot WHERE target_year = 2099")
                cur.execute("DELETE FROM cews_ingestion_history WHERE file_name LIKE '%2099%' AND operator = 'test_mat_operator'")
            conn.commit()


# ------------------------------------------------------------------------------
# 7. Frontend UI & OfficialMapModal Layout Contracts
# ------------------------------------------------------------------------------
def test_frontend_mat_upload_and_official_map_modal_contracts():
    dc_src = (REPO_ROOT / "frontend" / "src" / "components" / "DataCenter.jsx").read_text(encoding="utf-8")
    mat_modal_src = (REPO_ROOT / "frontend" / "src" / "components" / "EcmwfMatUploadModal.jsx").read_text(encoding="utf-8")
    map_modal_src = (REPO_ROOT / "frontend" / "src" / "components" / "OfficialMapModal.jsx").read_text(encoding="utf-8")
    css_src = (REPO_ROOT / "frontend" / "src" / "cobalt-theme.css").read_text(encoding="utf-8")

    # DataCenter unifies .mat and legacy .xlsx into 1 primary Input Data ECMWF button opening 2-tab modal
    assert "<span>Input Data ECMWF</span>" in dc_src
    assert "Upload File .mat (ECMWF)" not in dc_src
    assert "EcmwfMatUploadModal" in dc_src

    # Unified 2-tab modal has File .mat (Utama) default + Excel .xlsx (Arsip Lama) + multi-file .mat picker
    assert "File .mat (Utama)" in mat_modal_src
    assert "Excel .xlsx (Arsip Lama)" in mat_modal_src
    assert "EcmwfForecastInputModal" in mat_modal_src
    assert 'accept=".mat"' in mat_modal_src
    assert "SEAS5 0.4°" in mat_modal_src
    assert "S2S 0.25°" in mat_modal_src
    assert "Blending/InaMME 0.05°" in mat_modal_src
    assert "Nearest Neighbor" in mat_modal_src
    assert "IDW 0.005°" in mat_modal_src
    assert "ECMWF-COR" in mat_modal_src
    assert "InaMME" in mat_modal_src

    # OfficialMapModal displays transparent grid basis & keeps header actions single-row
    assert "official-map-header-actions" in map_modal_src
    assert "kecamatan-grid-basis-line" in map_modal_src
    assert "flex-wrap: nowrap !important" in css_src
    assert ".dual-output-action-strip" in css_src

    # ProbabilityDataTable must NOT hardcode-mask ARG rows as '—' (formatProb handles null cleanly)
    prob_table_src = (
        REPO_ROOT / "frontend" / "src" / "components" / "ProbabilityDataTable.jsx"
    ).read_text(encoding="utf-8")
    assert "r.is_arg ? <span" not in prob_table_src
    assert "formatProb(r.prob_below20" in prob_table_src
    assert "formatProb(r.prob_above150" in prob_table_src
    assert "formatProb(r.prob_month_above300" in prob_table_src


# ------------------------------------------------------------------------------
# 8. ARG .mat Forecast Display, Processor Hygiene & Sabang Mawang Coordinates
# ------------------------------------------------------------------------------
def test_sabang_mawang_pulau_tiga_cell_and_uppercase_parquet_hygiene(monkeypatch):
    import backend.ecmwf_mat_processor as mp

    # 1. Verify Parquet fallback normalizes lowercase IDs to uppercase & resolves 21031101A to (16, 45)
    def _fail_db():
        raise RuntimeError("Simulated DB offline to force Parquet fallback")

    monkeypatch.setattr(mp, "get_db", _fail_db)
    stations_pq = mp.load_master_stations_with_coords()
    assert len(stations_pq) == 57
    assert all(s["station_id"] == s["station_id"].upper() for s in stations_pq)

    by_sid_pq = {s["station_id"]: s for s in stations_pq}
    sm = by_sid_pq["21031101A"]
    assert pytest.approx(sm["latitude"], abs=1e-5) == 3.63827
    assert pytest.approx(sm["longitude"], abs=1e-5) == 108.084
    # Confirm Bukti Padi, Langir, and Melia were NOT altered
    assert pytest.approx(by_sid_pq["21050501A"]["latitude"], abs=1e-5) == 2.95485
    assert pytest.approx(by_sid_pq["21050201A"]["latitude"], abs=1e-5) == 3.30285
    assert pytest.approx(by_sid_pq["21030901A"]["latitude"], abs=1e-5) == 2.91000

    # 2. Extract synthetic .mat with non-tpOriGrid variable name ('tpGrid') and verify cell (16, 45)
    rain = np.full((51, 62, 176), 45.0, dtype=np.float64)
    rain[:, :, 0] = 0.0
    rain[:, 16, 45] = 175.5  # Pulau Tiga cell: lat=3.6°N (r=16), lon=108.0°E (c=45)
    buf = io.BytesIO()
    savemat(buf, {"tpGrid": np.round(rain * 100.0).astype(np.uint32)})
    extracted = extract_mat_to_stations_and_kecamatan(
        buf.getvalue(),
        "tpDas.2099.12.das.2_ver_2099.12.07.mat",
    )
    assert extracted["grid_info"]["variable_name"] == "tpGrid"
    assert extracted["grid_info"]["ensemble_members"] == 51
    sm_ext = next(s for s in extracted["stations"] if s["station_id"] == "21031101A")
    assert (sm_ext["grid_row"], sm_ext["grid_col"]) == (16, 45)
    assert pytest.approx(sm_ext["ens_mean"], abs=1e-4) == 175.5


def test_arg_stations_display_mat_prob_and_det_while_keeping_spi_none():
    from backend.config import ARG_STATION_IDS
    from backend.data_service import get_probability_data
    from backend.ecmwf_forecast_service import get_deterministic_forecast_data
    from backend.ecmwf_mat_processor import ingest_ecmwf_mat_files

    rain = np.full((100, 62, 176), 165.0, dtype=np.float64)
    rain[:, :, 0] = 0.0
    buf = io.BytesIO()
    savemat(buf, {"tpGrid": np.round(rain * 100.0).astype(np.uint32)})
    mat_bytes = buf.getvalue()

    try:
        ingest_ecmwf_mat_files(
            files_payload=[("tpDas.2098.12.das.2_ver_2098.12.07.mat", mat_bytes)],
            model_source="ECMWF-COR",
            uploaded_by="test_arg_mat_display",
        )

        # 1. Probabilistic API returns non-null values for ALL 5 ARG stations
        prob_res = get_probability_data(
            period_id="2098-12-das2",
            issue_date="2098-12-07",
            page=1,
            page_size=60,
        )
        assert prob_res["meta"]["available_stations_count"] == 57
        prob_by_sid = {r["station_id"]: r for r in prob_res["data"]}
        for arg_sid in ARG_STATION_IDS:
            row = prob_by_sid[arg_sid]
            assert row["is_arg"] is True
            assert row["prob_below20"] == 0.0
            assert row["prob_above150"] == 100.0
            assert row["prob_above200"] == 0.0
            assert row["prob_above300"] == 0.0

        # 2. Deterministic API returns non-null ENSMEAN for ALL 5 ARG stations + updated coverage
        det_res = get_deterministic_forecast_data(
            period_id="2098-12-das2",
            resolution="DASARIAN",
            issue_date="2098-12-07",
            page=1,
            page_size=60,
        )
        comp = det_res["meta"]["completeness"]
        assert comp["manual_stations_available"] == 52
        assert comp["arg_stations_available"] == 5
        assert comp["total_stations_available"] == 57
        assert comp["total_stations"] == 57
        assert comp["total_completeness_pct"] == 100.0

        det_by_sid = {r["station_id"]: r for r in det_res["data"]}
        for arg_sid in ARG_STATION_IDS:
            row = det_by_sid[arg_sid]
            assert row["is_arg"] is True
            assert pytest.approx(row["value_mm"], abs=1e-4) == 165.0

        # 3. Verify dynamic source_sheet recorded 'tpGrid' (not hardcoded 'tpOriGrid')
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT DISTINCT source_sheet
                    FROM cews_forecast_deterministic_snapshot
                    WHERE target_year = 2098 AND target_month = 12 AND target_dasarian = 2
                      AND issue_date = '2098-12-07'
                    """
                )
                sheets = {r["source_sheet"] for r in cur.fetchall()}
                assert sheets == {"tpGrid"}

        # 4. Verify backend/main.py & backend/period_service.py keep ARG SPI strictly None
        main_src = (REPO_ROOT / "backend" / "main.py").read_text(encoding="utf-8")
        assert 'spi_value=None if is_arg else' in main_src
        assert 'spi_value_90d=None if is_arg else' in main_src
        assert 'prob_below20=None if is_arg else' not in main_src
        assert 'prob_above150=None if is_arg else' not in main_src
    finally:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM cews_forecast_kecamatan_snapshot WHERE target_period = '2098-12-das2'")
                cur.execute("DELETE FROM cews_forecast_snapshot WHERE target_year = 2098")
                cur.execute("DELETE FROM cews_forecast_deterministic_snapshot WHERE target_year = 2098")
                cur.execute("DELETE FROM cews_ingestion_history WHERE file_name LIKE '%2098%' AND operator = 'test_arg_mat_display'")
            conn.commit()


# ------------------------------------------------------------------------------
# 9. Official AIITools v1.5 Multi-Grid Profiles (62x176, 64x176, 101x281, 336x920)
# ------------------------------------------------------------------------------
def test_multigrid_seas5_bulanan_64x176_north_to_south():
    # Profile B: SEAS5 Bulanan (51, 64, 176), N->S (10.0..-15.2), lon 90.0..160.0
    rain = np.full((51, 64, 176), 120.0, dtype=np.float64)
    rain[:, :, 0] = 0.0  # col 0 zero-padded border

    # Wet monthly anomaly at RHF Tanjungpinang cell: lat=+0.8°N -> r=23, lon=104.4°E -> c=36
    # 41 members = 520 mm, 10 members = 350 mm -> pa300=100%, pa400=80.39%, pa500=80.39%
    rain[:41, 23, 36] = 520.0
    rain[41:, 23, 36] = 350.0
    # Decoy at inverted S->N row (64 - 1 - 23 = 40) = 10.0 mm
    rain[:, 40, :] = 10.0

    buf = io.BytesIO()
    savemat(buf, {"tpOriGrid": np.round(rain * 100.0).astype(np.uint32)})
    res = extract_mat_to_stations_and_kecamatan(
        buf.getvalue(),
        "tpOriMon.2026.12_ver_2026.12.01.mat",
    )

    gi = res["grid_info"]
    assert gi["grid_profile"] == "SEAS5_BULANAN_040"
    assert gi["resolution_deg"] == 0.4
    assert gi["lat_orientation"] == "N->S"
    assert gi["ensemble_members"] == 51
    assert res["meta"]["resolution"] == "BULANAN"
    assert res["meta"]["target_period"] == "2026-12"
    assert len(res["stations"]) == 57
    assert len(res["kecamatan"]) == 80

    by_sid = {s["station_id"]: s for s in res["stations"]}
    rhf = by_sid["21720201A"]
    assert (rhf["grid_row"], rhf["grid_col"]) == (23, 36)
    assert pytest.approx(rhf["grid_lat"], abs=1e-4) == 0.8
    assert pytest.approx(rhf["grid_lon"], abs=1e-4) == 104.4
    assert rhf["pa300"] == 100.0
    assert pytest.approx(rhf["pa400"], abs=0.05) == round(41 / 51 * 100.0, 2)
    assert pytest.approx(rhf["pa500"], abs=0.05) == round(41 / 51 * 100.0, 2)


def test_multigrid_s2s_dasarian_101x281_south_to_north_orientation():
    # Profile C: S2S Dasarian (100, 101, 281), S->N (-15.0..+10.0, step +0.25), lon 90.0..160.0 (step +0.25)
    rain = np.full((100, 101, 281), 40.0, dtype=np.float64)

    # RHF Tanjungpinang (0.9227°N, 104.5289°E) -> nearest 0.25° node is (+1.00°N, 104.50°E)
    # In S->N (-15.0..+10.0): r = round((1.00 - (-15.0)) / 0.25) = 64; c = round((104.50 - 90.0) / 0.25) = 58
    rain[:80, 64, 58] = 210.0
    rain[80:, 64, 58] = 160.0  # EnsMean = 200.0 mm, pa150=100%, pa200=80%

    # Decoy at inverted N->S row: round((10.0 - 1.00) / 0.25) = 36 (which is -6.0°S in S->N!)
    rain[:, 36, :] = 5.0  # pb20 = 100% decoy if orientation were mistakenly N->S!

    buf = io.BytesIO()
    savemat(buf, {"tpGrid": np.round(rain * 100.0).astype(np.uint32)})
    res = extract_mat_to_stations_and_kecamatan(
        buf.getvalue(),
        "tpDas.2026.12.das.2_ver_2026.12.07.mat",
    )

    gi = res["grid_info"]
    assert gi["grid_profile"] == "S2S_DASARIAN_025"
    assert gi["resolution_deg"] == 0.25
    assert gi["lat_orientation"] == "S->N"
    assert gi["ensemble_members"] == 100
    assert len(res["stations"]) == 57
    assert len(res["kecamatan"]) == 80

    by_sid = {s["station_id"]: s for s in res["stations"]}
    rhf = by_sid["21720201A"]
    assert (rhf["grid_row"], rhf["grid_col"]) == (64, 58)
    assert pytest.approx(rhf["grid_lat"], abs=1e-4) == 1.0
    assert pytest.approx(rhf["grid_lon"], abs=1e-4) == 104.5
    assert pytest.approx(rhf["ens_mean"], abs=1e-4) == 200.0
    assert rhf["pa150"] == 100.0
    assert rhf["pa200"] == 80.0
    assert rhf["pb20"] == 0.0  # Proves S->N was NOT inverted to southern decoy row 36!


def test_multigrid_blending_5km_336x920_south_to_north_and_coastal_sea_fallback():
    # Profile D: Blending / InaMME 5 km (51, 336, 920), S->N (-10.9..+5.85, step 0.05), lon 95.05..141.0 (step 0.05)
    # 1. Test unmasked BMKG-style uint32 array -> auto-applies fullpchbox 5km land mask + coastal fallback
    rain_unmasked = np.full((51, 336, 920), 130.0, dtype=np.float32)
    # Mark northern Natuna land (lat >= 3.0°N -> r >= 278) wetter than southern Lingga/Bintan (r < 278)
    rain_unmasked[:, 278:, :] = 240.0

    buf1 = io.BytesIO()
    savemat(buf1, {"tpDas": np.round(rain_unmasked * 100.0).astype(np.uint32)})
    res1 = extract_mat_to_stations_and_kecamatan(
        buf1.getvalue(),
        "tpDas.2026.12.das.2_ver_2026.12.07.mat",
        model_source="InaMME",
    )

    gi1 = res1["grid_info"]
    assert gi1["grid_profile"] == "BLENDING_5KM_005"
    assert gi1["resolution_deg"] == 0.05
    assert gi1["lat_orientation"] == "S->N"
    assert gi1["sea_mask_applied"] is True
    assert len(res1["stations"]) == 57
    assert len(res1["kecamatan"]) == 80

    # Zero NaN failures across all 57 stations (coastal stations fall back to nearest valid land <= 0.15 deg)
    assert res1["preview_stats"]["coastal_sea_fallback_count"] > 0
    for stn in res1["stations"]:
        assert np.isfinite(stn["ens_mean"])
        assert np.isfinite(stn["pa150"])
        if stn["sea_fallback"]:
            assert stn["sea_fallback_dist_deg"] <= 0.15

    # Verify S->N orientation: Natuna (lat ~3.9°N) gets 240 mm, Bintan (lat ~0.9°N) gets 130 mm
    by_sid1 = {s["station_id"]: s for s in res1["stations"]}
    assert pytest.approx(by_sid1["21030701A"]["ens_mean"], abs=1e-2) == 240.0  # Stamet Ranai Natuna (coastal fallback!)
    assert by_sid1["21030701A"]["sea_fallback"] is True
    assert pytest.approx(by_sid1["21720201A"]["ens_mean"], abs=1e-2) == 130.0  # Stamet RHF Tanjungpinang (land)
    assert by_sid1["21720201A"]["sea_fallback"] is False

    # 2. Test explicit -999 / NaN sea sentinels in float .mat (e.g. Bulanan tpMon)
    rain_masked = np.full((51, 336, 920), -999.0, dtype=np.float32)
    # Put valid land patch around Kepri stations (lat -0.6..+4.8, lon 103.2..109.1)
    # EXCEPT explicitly mask RHF's exact nearest pixel (0.90°N -> r=236, 104.55°E -> c=190) as NaN sea!
    rain_masked[:, 206:315, 163:282] = 360.0
    rain_masked[:, 236, 190] = np.nan

    buf2 = io.BytesIO()
    savemat(buf2, {"tpMon": rain_masked})
    res2 = extract_mat_to_stations_and_kecamatan(
        buf2.getvalue(),
        "tpMon.2026.12_ver_2026.12.01.mat",
        model_source="InaMME",
    )
    assert res2["grid_info"]["grid_profile"] == "BLENDING_5KM_005"
    assert res2["meta"]["resolution"] == "BULANAN"
    by_sid2 = {s["station_id"]: s for s in res2["stations"]}
    rhf2 = by_sid2["21720201A"]
    assert rhf2["sea_fallback"] is True
    assert rhf2["sea_fallback_dist_deg"] <= 0.15
    assert pytest.approx(rhf2["ens_mean"], abs=1e-2) == 360.0
    assert rhf2["pa300"] == 100.0
    assert all(np.isfinite(k["ens_mean"]) for k in res2["kecamatan"])
