"""
Sprint 3.1 Automated Verification Suite — Operational Logbook, Monthly Duty Schedule
& Timeliness Scoring Engine.
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from backend.auth import get_current_user
from backend.database import get_db
from backend.main import app
from backend.routers.logbook import (
    DutyScheduleBulkRequest,
    DutyScheduleCellRequest,
    DutySchedulePattern,
    LogbookEntryUpsertRequest,
    LogbookParafBatchRequest,
    LogbookParafRequest,
    api_bulk_upsert_duty_schedule,
    api_delete_logbook_entry,
    api_get_duty_schedule,
    api_get_logbook_matrix,
    api_get_logbook_meta,
    api_paraf_logbook_entries_batch,
    api_paraf_logbook_entry,
    api_upsert_duty_schedule_cell,
    api_upsert_logbook_entry,
)
from backend.services.logbook_service import (
    SEED_ACTIVITIES,
    compute_entry_score,
    ensure_logbook_tables_and_seed,
    get_duty_schedule,
    get_logbook_meta,
    get_shift_hours,
)

MOCK_USER = {"username": "klimatkepri", "role": "forecaster"}


def _activity_by_code(code: str) -> dict:
    for act in SEED_ACTIVITIES:
        if act["code"] == code:
            return act
    raise KeyError(code)


# ==============================================================================
# 1. PURE UNIT TESTS — DETERMINISTIC SCORING ENGINE & SHIFT HOURS
# ==============================================================================
def test_scoring_strict_rules():
    # HARIAN_01: H0 STRICT
    h1 = _activity_by_code("HARIAN_01")
    score, ref, metric = compute_entry_score(h1, date(2027, 1, 10), status="SELESAI")
    assert score == 100.0 and ref == date(2027, 1, 10) and metric == 0

    # Late completion logged with explicit earlier reference_date -> 0%
    score_late, _, metric_late = compute_entry_score(
        h1, date(2027, 1, 11), status="SELESAI", reference_date=date(2027, 1, 10)
    )
    assert score_late == 0.0 and metric_late == 1

    # DAS_07: H+2 STRICT (H0 = 11 Jan -> 13 Jan is H+2 = 100%, 14 Jan is H+3 = 0%)
    d7 = _activity_by_code("DAS_07")
    s_ok, ref_d7, m_ok = compute_entry_score(d7, date(2027, 1, 13), status="SELESAI")
    assert s_ok == 100.0 and ref_d7 == date(2027, 1, 11) and m_ok == 2

    s_fail, _, m_fail = compute_entry_score(d7, date(2027, 1, 14), status="SELESAI")
    assert s_fail == 0.0 and m_fail == 3

    # DAS_10: H+3 STRICT (H0 = 21 Jan -> 24 Jan = 100%, 25 Jan = 0%)
    d10 = _activity_by_code("DAS_10")
    assert compute_entry_score(d10, date(2027, 1, 24), status="SELESAI")[0] == 100.0
    assert compute_entry_score(d10, date(2027, 1, 25), status="SELESAI")[0] == 0.0

    # BUL_01: H+10 STRICT (day 10 = 100%, day 11 = 0%)
    b1 = _activity_by_code("BUL_01")
    assert compute_entry_score(b1, date(2027, 1, 10), status="SELESAI")[0] == 100.0
    assert compute_entry_score(b1, date(2027, 1, 11), status="SELESAI")[0] == 0.0


def test_scoring_tiered_rules():
    # DAS_01: H0=100%, H+1=50%, H+2=25%, >H+2=0%
    d1 = _activity_by_code("DAS_01")
    assert compute_entry_score(d1, date(2027, 1, 11), status="SELESAI")[0] == 100.0
    assert compute_entry_score(d1, date(2027, 1, 12), status="SELESAI")[0] == 50.0
    assert compute_entry_score(d1, date(2027, 1, 13), status="SELESAI")[0] == 25.0
    assert compute_entry_score(d1, date(2027, 1, 14), status="SELESAI")[0] == 0.0

    # DAS_09 (KPI Utama): H0=100%, H+1=50%, H+2=25%, H+3=25%, >H+3=0%
    d9 = _activity_by_code("DAS_09")
    assert compute_entry_score(d9, date(2027, 1, 21), status="SELESAI")[0] == 100.0
    assert compute_entry_score(d9, date(2027, 1, 22), status="SELESAI")[0] == 50.0
    assert compute_entry_score(d9, date(2027, 1, 23), status="SELESAI")[0] == 25.0
    assert compute_entry_score(d9, date(2027, 1, 24), status="SELESAI")[0] == 25.0
    assert compute_entry_score(d9, date(2027, 1, 25), status="SELESAI")[0] == 0.0


def test_scoring_progressive_ratio_rules():
    # BUL_03: DL=H+2, cutoff=10 -> (2/day)*100%, >10 = 0%
    b3 = _activity_by_code("BUL_03")
    assert compute_entry_score(b3, date(2027, 1, 2), status="SELESAI")[0] == 100.0
    assert compute_entry_score(b3, date(2027, 1, 4), status="SELESAI")[0] == 50.0
    assert compute_entry_score(b3, date(2027, 1, 5), status="SELESAI")[0] == 40.0
    assert compute_entry_score(b3, date(2027, 1, 10), status="SELESAI")[0] == 20.0
    assert compute_entry_score(b3, date(2027, 1, 11), status="SELESAI")[0] == 0.0

    # BUL_05: DL=H+8, cutoff=10 -> day 8=100%, day 10=80%, day 11=0%
    b5 = _activity_by_code("BUL_05")
    assert compute_entry_score(b5, date(2027, 1, 8), status="SELESAI")[0] == 100.0
    assert compute_entry_score(b5, date(2027, 1, 10), status="SELESAI")[0] == 80.0
    assert compute_entry_score(b5, date(2027, 1, 11), status="SELESAI")[0] == 0.0

    # BUL_10 (Buletin): DL=H+20, cutoff=31
    b10 = _activity_by_code("BUL_10")
    assert compute_entry_score(b10, date(2027, 1, 20), status="SELESAI")[0] == 100.0
    assert compute_entry_score(b10, date(2027, 1, 25), status="SELESAI")[0] == 80.0
    assert compute_entry_score(b10, date(2027, 1, 31), status="SELESAI")[0] == 64.52
    assert (
        compute_entry_score(
            b10, date(2027, 2, 1), status="SELESAI", reference_date=date(2027, 1, 1)
        )[0]
        == 0.0
    )

    # MUS_03 (Buletin Musim): DL=H+10 dari tanggal pusat, cutoff=31
    m3 = _activity_by_code("MUS_03")
    assert (
        compute_entry_score(
            m3, date(2027, 3, 15), status="SELESAI", reference_date=date(2027, 3, 5)
        )[0]
        == 100.0
    )
    assert (
        compute_entry_score(
            m3, date(2027, 3, 25), status="SELESAI", reference_date=date(2027, 3, 5)
        )[0]
        == 50.0
    )
    assert (
        compute_entry_score(
            m3, date(2027, 4, 6), status="SELESAI", reference_date=date(2027, 3, 5)
        )[0]
        == 0.0
    )


def test_scoring_kendala_and_shift_hours():
    h1 = _activity_by_code("HARIAN_01")
    assert compute_entry_score(h1, date(2027, 1, 5), status="KENDALA", exclude_from_kpi=False)[0] == 0.0
    assert compute_entry_score(h1, date(2027, 1, 5), status="KENDALA", exclude_from_kpi=True)[0] is None

    assert get_shift_hours("R") == 8.0
    assert get_shift_hours("AK") == 8.0
    assert get_shift_hours("OBS") == 8.0
    for off_code in ("L", "C", "LN", "CB"):
        assert get_shift_hours(off_code) == 0.0


# ==============================================================================
# 2. DATABASE SEEDING & INTEGRATION TESTS
# ==============================================================================
def test_idempotent_seeding_and_jan_2027_schedule():
    first = ensure_logbook_tables_and_seed()
    second = ensure_logbook_tables_and_seed()

    assert first["personnel_count"] == 7
    assert second["personnel_count"] == 7
    assert first["activities_count"] == 41
    assert second["activities_count"] == 41
    assert first["jan_2027_schedule_count"] == 217
    assert second["jan_2027_schedule_count"] == 217

    meta = get_logbook_meta()
    assert len(meta["personnel"]) == 7
    assert meta["personnel"][0]["short_name"] == "Atikah"
    assert meta["personnel"][0]["role"] == "ketua_tim"
    assert meta["kpi_utama_count"] == 10

    kpi_codes = {a["code"] for a in meta["activities"] if a["is_kpi_utama"]}
    assert kpi_codes == {
        "DAS_07",
        "DAS_08",
        "DAS_09",
        "DAS_10",
        "BUL_03",
        "BUL_04",
        "BUL_05",
        "BUL_06",
        "BUL_07",
        "BUL_08",
    }

    # Verify exact Jan 2027 schedule from 01. JANUARI 2027.pdf
    sched = get_duty_schedule(2027, 1)
    rows_by_short = {r["short_name"]: r for r in sched["rows"]}

    atikah = rows_by_short["Atikah"]
    assert atikah["shifts"]["2027-01-01"] == "C"
    assert atikah["shifts"]["2027-01-04"] == "R"
    assert atikah["shifts"]["2027-01-05"] == "LN"
    assert atikah["shifts"]["2027-01-09"] == "L"
    assert atikah["shifts"]["2027-01-17"] == "R"
    assert atikah["shifts"]["2027-01-29"] == "R"
    assert atikah["shifts"]["2027-01-31"] == "L"
    assert atikah["summary"]["r_days"] == 19
    assert atikah["summary"]["klimat_hours"] == 152.0

    ade = rows_by_short["Ade"]
    assert ade["shifts"]["2027-01-01"] == "L"
    assert ade["shifts"]["2027-01-03"] == "AK"
    assert ade["shifts"]["2027-01-30"] == "AK"
    assert ade["shifts"]["2027-01-31"] == "L"
    assert ade["summary"]["ak_days"] == 20
    assert ade["summary"]["klimat_hours"] == 160.0

    vasco = rows_by_short["Vasco"]
    assert vasco["shifts"]["2027-01-01"] == "AK"
    assert vasco["shifts"]["2027-01-05"] == "L"
    assert vasco["shifts"]["2027-01-31"] == "AK"
    assert vasco["summary"]["ak_days"] == 21
    assert vasco["summary"]["klimat_hours"] == 168.0

    for obs_name in ("Yazid", "Fauzan", "Wulung", "Sandi"):
        obs_row = rows_by_short[obs_name]
        assert obs_row["summary"]["obs_days"] == 31
        assert obs_row["summary"]["obs_hours"] == 248.0
        assert obs_row["summary"]["klimat_days"] == 0


# ==============================================================================
# 3. ROUTE REGISTRATION, AUTH GUARD & END-TO-END WORKFLOW TESTS
# ==============================================================================
def test_logbook_routes_registered_with_auth_guard():
    expected_paths = {
        "/api/logbook/meta",
        "/api/logbook/matrix",
        "/api/logbook/entries",
        "/api/logbook/entries/{entry_id}",
        "/api/logbook/entries/{entry_id}/paraf",
        "/api/logbook/entries/paraf-batch",
        "/api/logbook/schedule",
        "/api/logbook/schedule/cell",
        "/api/logbook/schedule/bulk",
    }

    def _iter_api_routes(routes):
        for route in routes:
            orig = getattr(route, "original_router", None)
            if orig is not None:
                yield from _iter_api_routes(orig.routes)
            else:
                yield route

    found = {}
    for route in _iter_api_routes(app.routes):
        path = getattr(route, "path", None)
        if path in expected_paths:
            dep_calls = [
                d.call
                for d in getattr(route, "dependant", SimpleNamespace(dependencies=[])).dependencies
            ]
            found[path] = dep_calls

    assert set(found.keys()) == expected_paths
    for path, dep_calls in found.items():
        assert get_current_user in dep_calls, f"Route {path} missing get_current_user auth guard"

    # Also verify OpenAPI schema exposes all 9 paths on the root FastAPI app
    openapi_paths = set(app.openapi().get("paths", {}).keys())
    assert expected_paths.issubset(openapi_paths)

    # Unauthenticated request MUST raise 401 via get_current_user
    empty_req = Request({"type": "http", "headers": [], "method": "GET", "path": "/api/logbook/meta"})
    with pytest.raises(HTTPException) as exc_info:
        get_current_user(empty_req)
    assert exc_info.value.status_code == 401


def test_logbook_api_end_to_end_workflows():
    meta = api_get_logbook_meta(current_user=MOCK_USER)
    p_by_short = {p["short_name"]: p["id"] for p in meta["personnel"]}
    a_by_code = {a["code"]: a["id"] for a in meta["activities"]}

    created_entry_ids: list[int] = []
    try:
        # 1) Create KPI Utama SELESAI entry (DAS_09 on 2027-06-12 -> H+1 = 50%)
        r1 = api_upsert_logbook_entry(
            LogbookEntryUpsertRequest(
                activity_id=a_by_code["DAS_09"],
                entry_date="2027-06-12",
                status="SELESAI",
                personnel_ids=[p_by_short["Atikah"], p_by_short["Ade"]],
                evidence_note="Prakiraan Dasarian II",
            ),
            current_user=MOCK_USER,
        )
        e1 = r1["entry"]
        created_entry_ids.append(e1["id"])
        assert e1["score_pct"] == 50.0
        assert e1["personnel_names"] == "Atikah, Ade"
        assert e1["paraf_status"] == "PENDING"

        # 2) Upsert same (activity_id, entry_date) -> updates without duplicating
        r1_upd = api_upsert_logbook_entry(
            LogbookEntryUpsertRequest(
                activity_id=a_by_code["DAS_09"],
                entry_date="2027-06-12",
                status="SELESAI",
                personnel_ids=[p_by_short["Vasco"]],
                reference_date="2027-06-12",
            ),
            current_user=MOCK_USER,
        )
        e1_upd = r1_upd["entry"]
        assert e1_upd["id"] == e1["id"]
        assert e1_upd["score_pct"] == 100.0
        assert e1_upd["personnel_names"] == "Vasco"

        # 3) Create KPI Utama KENDALA with Force Majeure (DAS_07 on 2027-06-13)
        r2 = api_upsert_logbook_entry(
            LogbookEntryUpsertRequest(
                activity_id=a_by_code["DAS_07"],
                entry_date="2027-06-13",
                status="KENDALA",
                personnel_ids=[p_by_short["Ade"]],
                exclude_from_kpi=True,
                kendala_category="Web Error",
                kendala_note="Server portal gangguan nasional",
            ),
            current_user=MOCK_USER,
        )
        e2 = r2["entry"]
        created_entry_ids.append(e2["id"])
        assert e2["score_pct"] is None
        assert e2["exclude_from_kpi"] is True

        # Before Paraf approval, pending FM kendala counts as 0 in KPI average -> (100 + 0) / 2 = 50.0
        mat_before = api_get_logbook_matrix(
            year=2027, month=6, category="ALL", kpi_only=False, current_user=MOCK_USER
        )
        assert mat_before["summary"]["total_entries"] >= 2
        assert mat_before["summary"]["avg_kpi_score"] == 50.0
        assert mat_before["summary"]["excluded_fm_count"] == 0

        # Approve e2 via single Paraf -> Force Majeure now excluded from KPI denominator -> avg becomes 100.0!
        r_paraf = api_paraf_logbook_entry(
            entry_id=e2["id"],
            payload=LogbookParafRequest(paraf_status="APPROVED", paraf_by_id=p_by_short["Atikah"]),
            current_user=MOCK_USER,
        )
        assert r_paraf["entry"]["paraf_status"] == "APPROVED"
        assert "Atikah" in r_paraf["entry"]["paraf_by_name"]

        mat_after = api_get_logbook_matrix(
            year=2027, month=6, category="ALL", kpi_only=False, current_user=MOCK_USER
        )
        assert mat_after["summary"]["avg_kpi_score"] == 100.0
        assert mat_after["summary"]["excluded_fm_count"] == 1

        # Batch Paraf remaining entry e1
        r_batch = api_paraf_logbook_entries_batch(
            payload=LogbookParafBatchRequest(
                entry_ids=[e1["id"]], paraf_status="APPROVED", paraf_by_id=p_by_short["Atikah"]
            ),
            current_user=MOCK_USER,
        )
        assert r_batch["updated_count"] == 1

        # Revert e1 paraf back to PENDING
        r_revert = api_paraf_logbook_entry(
            entry_id=e1["id"],
            payload=LogbookParafRequest(paraf_status="PENDING"),
            current_user=MOCK_USER,
        )
        assert r_revert["entry"]["paraf_status"] == "PENDING"

        # 4) Duty Schedule Cell Update & Bulk Pattern on June 2027
        r_cell = api_upsert_duty_schedule_cell(
            payload=DutyScheduleCellRequest(
                personnel_id=p_by_short["Atikah"],
                duty_date="2027-06-01",
                shift_code="R",
            ),
            current_user=MOCK_USER,
        )
        assert r_cell["hours"] == 8.0

        r_bulk = api_bulk_upsert_duty_schedule(
            payload=DutyScheduleBulkRequest(
                pattern=DutySchedulePattern(
                    personnel_id=p_by_short["Vasco"],
                    year=2027,
                    month=6,
                    mode="CYCLE_4AK_2L",
                    cycle_offset=0,
                )
            ),
            current_user=MOCK_USER,
        )
        assert r_bulk["updated_count"] == 30

        r_sched = api_get_duty_schedule(year=2027, month=6, current_user=MOCK_USER)
        vasco_jun = next(r for r in r_sched["rows"] if r["short_name"] == "Vasco")
        # 30 days = 5 complete cycles of (4 AK + 2 L) -> 20 AK days = 160.0h, 10 L days
        assert vasco_jun["summary"]["ak_days"] == 20
        assert vasco_jun["summary"]["klimat_hours"] == 160.0
        assert vasco_jun["summary"]["l_days"] == 10

        # 5) Delete entries cleanly via API
        for eid in list(created_entry_ids):
            r_del = api_delete_logbook_entry(entry_id=eid, current_user=MOCK_USER)
            assert r_del["deleted"] is True
            created_entry_ids.remove(eid)
    finally:
        # Guarantee spotless test DB cleanup even on assertion failure
        with get_db() as conn:
            with conn.cursor() as cur:
                for eid in created_entry_ids:
                    cur.execute("DELETE FROM logbook_entries WHERE id = %s", (eid,))
                cur.execute(
                    "DELETE FROM logbook_duty_schedules WHERE duty_date BETWEEN '2027-06-01' AND '2027-06-30'"
                )
