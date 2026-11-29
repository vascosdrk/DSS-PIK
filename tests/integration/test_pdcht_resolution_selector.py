"""
tests/integration/test_pdcht_resolution_selector.py

Regression test suite for DSS-PIK PDCHT Evaluation Resolution Selector:
1. Authoritative Decision Engine evaluation across DASARIAN, BULANAN, and GABUNGAN.
2. Strict NULL / unpublished data handling (NEVER treated as 0), specifically testing
   the operational scenario where Bulanan data is unavailable while Dasarian IS available.
3. Cache isolation in `_SNAPSHOTS_CACHE` (zero cross-resolution contamination when switching modes).
4. End-to-end consistency across station table (/api/v1/hth), map (/api/v1/current-warning),
   station detail (/api/v1/stations/{id}/detail), regional recommendations, kecamatan
   recommendations, and SIH3 map preview payload.
5. Zero impact on PDKM statuses across all 3 PDCHT resolution modes.
"""

import copy
import pytest
from fastapi import HTTPException

from backend.decision_engine import (
    evaluate_pdcht_full,
    normalize_pdcht_resolution_mode,
)
from backend.main import (
    _SNAPSHOTS_CACHE,
    get_current_warning_map,
    get_hth_table,
    get_period_snapshot,
    get_station_detail,
)
from backend.regional_warning_service import (
    build_sih3_publication_json,
    compute_kecamatan_recommendations,
    compute_regional_recommendations,
)


def test_01_decision_engine_three_modes_and_null_handling():
    """Verifies DASARIAN, BULANAN, GABUNGAN rules and strict NULL != 0 handling."""
    # Case A: Both Dasarian (WASPADA: pa150=65) and Bulanan (AWAS: pm500=72) present
    res_das = evaluate_pdcht_full(
        pa150=65.0, pa200=20.0, pa300=5.0,
        pm300=85.0, pm400=78.0, pm500=72.0,
        resolution_mode="DASARIAN",
    )
    res_bul = evaluate_pdcht_full(
        pa150=65.0, pa200=20.0, pa300=5.0,
        pm300=85.0, pm400=78.0, pm500=72.0,
        resolution_mode="BULANAN",
    )
    res_gab = evaluate_pdcht_full(
        pa150=65.0, pa200=20.0, pa300=5.0,
        pm300=85.0, pm400=78.0, pm500=72.0,
        resolution_mode="GABUNGAN",
    )
    assert res_das["status"] == "WASPADA" and res_das["level"] == 1
    assert res_das["evaluation_complete"] is True
    assert res_das["pdcht_resolution_mode"] == "DASARIAN"

    assert res_bul["status"] == "AWAS" and res_bul["level"] == 3
    assert res_bul["evaluation_complete"] is True
    assert res_bul["pdcht_resolution_mode"] == "BULANAN"

    assert res_gab["status"] == "AWAS" and res_gab["level"] == 3
    assert res_gab["evaluation_complete"] is True
    assert res_gab["pdcht_resolution_mode"] == "GABUNGAN"

    # Case B (MANDATORY): Bulanan NOT available (None), Dasarian IS available and AMAN (<= 50%)
    res_das_ok = evaluate_pdcht_full(
        pa150=15.0, pa200=5.0, pa300=0.0,
        pm300=None, pm400=None, pm500=None,
        resolution_mode="DASARIAN",
    )
    res_bul_missing = evaluate_pdcht_full(
        pa150=15.0, pa200=5.0, pa300=0.0,
        pm300=None, pm400=None, pm500=None,
        resolution_mode="BULANAN",
    )
    res_gab_partial = evaluate_pdcht_full(
        pa150=15.0, pa200=5.0, pa300=0.0,
        pm300=None, pm400=None, pm500=None,
        resolution_mode="GABUNGAN",
    )
    # DASARIAN must be COMPLETE & NORMAL (not penalized by missing Bulanan)
    assert res_das_ok["status"] == "NORMAL"
    assert res_das_ok["evaluation_complete"] is True
    assert res_das_ok["missing_inputs"] == []

    # BULANAN must be INCOMPLETE (NEVER treated as 0 / NORMAL!)
    assert res_bul_missing["status"] == "INCOMPLETE"
    assert res_bul_missing["level"] == 0
    assert res_bul_missing["evaluation_complete"] is False
    assert res_bul_missing["missing_inputs"] == ["Prob_Bulanan"]

    # GABUNGAN preserves existing behavior: INCOMPLETE when no trigger and Bulanan missing
    assert res_gab_partial["status"] == "INCOMPLETE"
    assert res_gab_partial["evaluation_complete"] is False
    assert "Prob_Bulanan" in res_gab_partial["missing_inputs"]

    # Case C: Bulanan NOT available (None), Dasarian triggers SIAGA (pa200=62%)
    res_das_siaga = evaluate_pdcht_full(
        pa150=80.0, pa200=62.0, pa300=10.0,
        pm300=None, pm400=None, pm500=None,
        resolution_mode="DASARIAN",
    )
    res_bul_still_missing = evaluate_pdcht_full(
        pa150=80.0, pa200=62.0, pa300=10.0,
        pm300=None, pm400=None, pm500=None,
        resolution_mode="BULANAN",
    )
    res_gab_siaga = evaluate_pdcht_full(
        pa150=80.0, pa200=62.0, pa300=10.0,
        pm300=None, pm400=None, pm500=None,
        resolution_mode="GABUNGAN",
    )
    assert res_das_siaga["status"] == "SIAGA" and res_das_siaga["evaluation_complete"] is True
    assert res_bul_still_missing["status"] == "INCOMPLETE" and res_bul_still_missing["evaluation_complete"] is False
    assert res_gab_siaga["status"] == "SIAGA" and res_gab_siaga["evaluation_complete"] is False

    # Invalid mode rejected cleanly
    with pytest.raises(ValueError):
        normalize_pdcht_resolution_mode("HARIAN")


def test_02_snapshot_cache_isolation_and_pdkm_invariance():
    """Verifies isolated cache keys per resolution mode and zero PDKM mutation."""
    _SNAPSHOTS_CACHE.clear()

    snap_das = get_period_snapshot(None, pdcht_resolution="DASARIAN")
    pid = snap_das["period_id"]
    snap_bul = get_period_snapshot(pid, pdcht_resolution="BULANAN")
    snap_gab = get_period_snapshot(pid, pdcht_resolution="GABUNGAN")
    snap_das_again = get_period_snapshot(pid, pdcht_resolution="DASARIAN")

    assert f"{pid}::DASARIAN" in _SNAPSHOTS_CACHE
    assert f"{pid}::BULANAN" in _SNAPSHOTS_CACHE
    assert f"{pid}::GABUNGAN" in _SNAPSHOTS_CACHE

    assert snap_das["pdcht_resolution_mode"] == "DASARIAN"
    assert snap_bul["pdcht_resolution_mode"] == "BULANAN"
    assert snap_gab["pdcht_resolution_mode"] == "GABUNGAN"
    assert snap_das_again is snap_das

    # Every station item carries matching pdcht_resolution_mode and identical PDKM status across all 3 modes
    das_by_sid = {it["station_id"]: it for it in snap_das["items"]}
    bul_by_sid = {it["station_id"]: it for it in snap_bul["items"]}
    gab_by_sid = {it["station_id"]: it for it in snap_gab["items"]}

    for sid, d_it in das_by_sid.items():
        assert d_it["pdcht_resolution_mode"] == "DASARIAN"
        assert bul_by_sid[sid]["pdcht_resolution_mode"] == "BULANAN"
        assert gab_by_sid[sid]["pdcht_resolution_mode"] == "GABUNGAN"
        # PDKM MUST NEVER change when switching PDCHT resolution!
        assert d_it["pdkm_status"] == bul_by_sid[sid]["pdkm_status"] == gab_by_sid[sid]["pdkm_status"]
        assert d_it["pdkm_level"] == bul_by_sid[sid]["pdkm_level"] == gab_by_sid[sid]["pdkm_level"]

    # Invalid mode via API raises HTTP 400
    with pytest.raises(HTTPException) as exc_info:
        get_period_snapshot(pid, pdcht_resolution="INVALID_MODE")
    assert exc_info.value.status_code == 400


def test_03_end_to_end_api_and_regional_kecamatan_consistency():
    """
    Verifies station table, current-warning map, station detail, regional aggregation,
    kecamatan aggregation, and SIH3 preview payload all reflect the selected PDCHT mode,
    including when Bulanan is unavailable (None) while Dasarian is available.
    """
    base_snap = get_period_snapshot(None, pdcht_resolution="GABUNGAN")
    pid = base_snap["period_id"]

    # API endpoints propagate metadata cleanly
    hth_das = get_hth_table(period_id=pid, kabupaten=None, warning_level=None, pdcht_resolution="DASARIAN")
    hth_bul = get_hth_table(period_id=pid, kabupaten=None, warning_level=None, pdcht_resolution="BULANAN")
    hth_gab = get_hth_table(period_id=pid, kabupaten=None, warning_level=None, pdcht_resolution="GABUNGAN")
    assert hth_das.meta.pdcht_resolution_mode == "DASARIAN"
    assert hth_bul.meta.pdcht_resolution_mode == "BULANAN"
    assert hth_gab.meta.pdcht_resolution_mode == "GABUNGAN"

    cw_das = get_current_warning_map(period_id=pid, kabupaten=None, warning_level=None, hazard_type=None, pdcht_resolution="DASARIAN")
    assert cw_das.meta.pdcht_resolution_mode == "DASARIAN"

    sample_sid = hth_das.data[0].station_id
    det_bul = get_station_detail(station_id=sample_sid, period_id=pid, pdcht_resolution="BULANAN")
    assert det_bul.pdcht_resolution_mode == "BULANAN"

    # Controlled scenario on deep copy of real snapshot:
    # - Bintan stations: Dasarian WASPADA (pa150=65), Bulanan UNAVAILABLE (None)
    # - Natuna stations: Dasarian AMAN (pa150=10), Bulanan AWAS (pm500=75)
    test_snap = copy.deepcopy(base_snap)
    for it in test_snap["items"]:
        if it.get("is_arg"):
            continue
        kab = str(it.get("kabupaten", "")).upper()
        if "BINTAN" in kab:
            it["forecast_pa150"] = 65.0
            it["forecast_pa200"] = 10.0
            it["forecast_pa300"] = 0.0
            it["monthly_pa300"] = None
            it["monthly_pa400"] = None
            it["monthly_pa500"] = None
        elif "NATUNA" in kab:
            it["forecast_pa150"] = 10.0
            it["forecast_pa200"] = 0.0
            it["forecast_pa300"] = 0.0
            it["monthly_pa300"] = 90.0
            it["monthly_pa400"] = 85.0
            it["monthly_pa500"] = 75.0

    reg_das = compute_regional_recommendations(period_id=pid, snap_override=test_snap, pdcht_resolution="DASARIAN")
    reg_bul = compute_regional_recommendations(period_id=pid, snap_override=test_snap, pdcht_resolution="BULANAN")
    reg_gab = compute_regional_recommendations(period_id=pid, snap_override=test_snap, pdcht_resolution="GABUNGAN")

    assert reg_das["pdcht_resolution_mode"] == "DASARIAN"
    assert reg_bul["pdcht_resolution_mode"] == "BULANAN"
    assert reg_gab["pdcht_resolution_mode"] == "GABUNGAN"

    def _rec_level(bundle, code):
        for r in bundle["regions"]:
            if r["region_code"] == code:
                return r["pdcht"]["recommended_level"]
        raise AssertionError(f"Region {code} not found")

    # Bintan (21.01): Dasarian=WASPADA, Bulanan=INSUFFICIENT_DATA (NOT AMAN!), Gabungan=WASPADA
    assert _rec_level(reg_das, "21.01") == "WASPADA"
    assert _rec_level(reg_bul, "21.01") == "INSUFFICIENT_DATA"
    assert _rec_level(reg_gab, "21.01") == "WASPADA"

    # Natuna (21.03): Dasarian=AMAN, Bulanan=AWAS, Gabungan=AWAS
    assert _rec_level(reg_das, "21.03") == "AMAN"
    assert _rec_level(reg_bul, "21.03") == "AWAS"
    assert _rec_level(reg_gab, "21.03") == "AWAS"

    # Kecamatan & SIH3 map preview payload reflect exact same resolution mode
    kec_bul = compute_kecamatan_recommendations(period_id=pid, snap_override=test_snap, pdcht_resolution="BULANAN")
    assert kec_bul["pdcht_resolution_mode"] == "BULANAN"
    sih3_bul = build_sih3_publication_json(period_id=pid, snap_override=test_snap, pdcht_resolution="BULANAN")
    bintan_sih3 = next(r for r in sih3_bul["regions"] if r["region_code"] == "21.01")
    natuna_sih3 = next(r for r in sih3_bul["regions"] if r["region_code"] == "21.03")
    assert bintan_sih3["hazard_assessments"]["PDCHT"]["recommended_level"] == "INSUFFICIENT_DATA"
    assert natuna_sih3["hazard_assessments"]["PDCHT"]["recommended_level"] == "AWAS"
