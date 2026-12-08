"""
Focused Unit & Integration Test Suite — Routine ARG Multi-File Input (access_data_*.xlsx)
Tests:
1. Canonical 5-station ARG registry & BMKGSoft ID mapping (150150, 150151, 150152, 150268, 150269)
2. ARG Tembeling (150269) -1 min clock-drift ticks (:09, :19, 23:59) + rr_flag=9 NaN aggregation
3. Initial boundary carryover exclusion (first_ts == 00:00:00+00) & D+1 00:00:00+00 -> D attribution
4. Full-day NaN / rr_flag=9 yielding MISSING (NULL, original_symbol='ARG_NO_DATA'), NEVER 0.0
5. STG1016 (ARG Lingga) safely skipped with non-blocking warning and zero DB rows
6. Multi-file duplicate ARG station with overlapping dates rejected cleanly in preview
7. End-to-end v2 detect -> preview -> commit -> idempotency check (isolated & cleaned up in MariaDB)
"""

import io
from pathlib import Path
import sys
import openpyxl
import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.config import ARG_STATION_IDS
from backend.database import get_db
from backend.rainfall_ingestion_v2 import (
    ARG_BMKGSOFT_ID_MAP,
    commit_batch_session,
    create_detect_batch_session,
    detect_rainfall_template,
    get_regencies_metadata,
    get_regency_stations,
    parse_arg_bmkgsoft_10min,
    preview_batch_session,
)


def _make_bmkgsoft_xlsx(
    station_id_raw,
    station_name: str,
    rows: list[tuple[str, object, object]],
    lat: float = 1.0,
    lon: float = 104.5,
    lat_header: str = "Lattitude",
    sheet_name: str = "Worksheet",
) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_name
    ws.append(["ID Stasiun", "Nama Stasiun", lat_header, "Longitude", "Tanggal", "rr", "rr_flag"])
    for ts_str, rr_val, rr_flag in rows:
        ws.append([station_id_raw, station_name, lat, lon, ts_str, rr_val, rr_flag])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _cleanup_arg_test_dates(test_dates: list[str], station_ids: list[str]) -> None:
    d_fmt = ",".join(["%s"] * len(test_dates))
    s_fmt = ",".join(["%s"] * len(station_ids))
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"DELETE FROM cews_rainfall_daily WHERE observation_date IN ({d_fmt}) AND UPPER(station_id) IN ({s_fmt})",
                tuple(test_dates) + tuple(station_ids),
            )
            cur.execute(
                f"DELETE FROM staging_rainfall_import WHERE observation_date IN ({d_fmt}) AND UPPER(station_id) IN ({s_fmt})",
                tuple(test_dates) + tuple(station_ids),
            )
            cur.execute(
                f"DELETE FROM cews_rainfall_correction_log WHERE observation_date IN ({d_fmt}) AND UPPER(station_id) IN ({s_fmt})",
                tuple(test_dates) + tuple(station_ids),
            )
            cur.execute(
                f"DELETE FROM cews_ingestion_history WHERE date_range_start IN ({d_fmt}) OR date_range_end IN ({d_fmt})",
                tuple(test_dates) + tuple(test_dates),
            )
        conn.commit()


# ==============================================================================
# 1. REGISTRY & CANONICAL 5-STATION MAPPING + DETECTOR
# ==============================================================================
def test_arg_registry_and_all_five_canonical_stations_mapping():
    regs = get_regencies_metadata()
    arg_meta = next((r for r in regs if r["code"] == "ARG"), None)
    assert arg_meta is not None
    assert arg_meta["label"] == "Pos ARG"
    assert arg_meta["is_arg_group"] is True
    assert arg_meta["stations_count"] == 5
    assert {s["station_id"].upper() for s in arg_meta["stations"]} == set(ARG_STATION_IDS)
    assert not arg_meta.get("helper_text")

    arg_stations = get_regency_stations("ARG")
    assert len(arg_stations) == 5

    canonical_cases = [
        (150150, "ARG Singkep", "21040101B", "Kab. Lingga", 0.0, "OBSERVED_ZERO", "0"),
        (150151, "ARG Bintan Timur", "21010603B", "Kab. Bintan", 12.4, "OBSERVED_VALID", "12.4"),
        (150152, "ARG Tanjung Balai Karimun", "21020402B", "Kab. Karimun", 5.2, "OBSERVED_VALID", "5.2"),
        (150268, "ARG Pulau Setotok", "21710501B", "Kota Batam", 18.6, "OBSERVED_VALID", "18.6"),
        (150269, "ARG Tembeling", "21010802B", "Kab. Bintan", 3.0, "OBSERVED_VALID", "3"),
    ]

    assert set(ARG_BMKGSOFT_ID_MAP.values()) == set(ARG_STATION_IDS)

    for raw_id, raw_name, expected_sid, expected_kab, rr_max, expected_status, expected_sym in canonical_cases:
        fbytes = _make_bmkgsoft_xlsx(
            raw_id,
            raw_name,
            rows=[
                ("2097-11-01 00:10:00+00", 0.0, 0),
                ("2097-11-01 12:00:00+00", rr_max, 0),
                ("2097-11-02 00:00:00+00", rr_max, 0),
            ],
        )
        fname = f"access_data_{raw_id}_20971101.xlsx"
        det = detect_rainfall_template(fbytes, fname, "ARG")
        assert det["status"] == "DETECTED"
        assert det["template_kind"] == "ARG_BMKGSOFT_10MIN"
        assert det["is_canonical_arg"] is True
        assert det["mapped_station_id"] == expected_sid

        # Cross-regency check: uploading ARG file under KARIMUN detects ARG format & flags mismatch
        det_wrong = detect_rainfall_template(fbytes, fname, "KARIMUN")
        assert det_wrong["status"] == "REGENCY_TEMPLATE_MISMATCH"
        assert det_wrong["template_kind"] == "ARG_BMKGSOFT_10MIN"

        parsed = parse_arg_bmkgsoft_10min(fbytes, fname, arg_stations)
        assert len(parsed["entries"]) == 1
        entry = parsed["entries"][0]
        assert entry["station_id"] == expected_sid
        assert entry["kabupaten"] == expected_kab
        # 00:00 UTC reading-date rule: (2097-11-01 00:10 .. 2097-11-02 00:00] -> 2097-11-02
        assert entry["observation_date"] == "2097-11-02"
        assert entry["rainfall_mm"] == rr_max
        assert entry["obs_status"] == expected_status
        assert entry["original_symbol"] == expected_sym


# ==============================================================================
# 2. TEMBELING CLOCK-DRIFT, 00:00 UTC READING DATE, TRAILING TAIL EXCLUSION & MISSING
# ==============================================================================
def test_arg_tembeling_clock_drift_reading_date_and_missing_day():
    arg_stations = get_regency_stations("ARG")
    # Simulate ARG Tembeling (150269) under 00:00 UTC reading-date rule:
    # - Initial 2097-11-01 00:00:00+00 -> KEPT as closing reading for 2097-11-01 (14.6 mm)
    # - 2097-11-01 00:09..23:59 + 2097-11-02 00:00:00+00 -> observation_date = 2097-11-02 (22.8 mm)
    # - 2097-11-02 00:09..23:59 + 2097-11-03 00:00:00+00 (all NaN/rr_flag=9) -> 2097-11-03 MISSING (NULL)
    # - 2097-11-03 00:09..23:59 + 2097-11-04 00:00:00+00 (all 0.0) -> 2097-11-04 OBSERVED_ZERO ('0')
    # - 2097-11-04 00:09..23:50 (trailing next-day tail without 2097-11-05 00:00:00+00) -> 2097-11-05 EXCLUDED!
    fbytes = _make_bmkgsoft_xlsx(
        "150269",
        "ARG Tembeling",
        lat_header="Latitude",
        rows=[
            ("2097-11-01 00:00:00+00", 14.6, 0),   # Initial 00:00 UTC -> KEPT as 2097-11-01
            ("2097-11-01 00:09:00+00", None, 9),   # Blank/flag 9 drift tick -> ignored
            ("2097-11-01 00:19:00+00", 0.2, 0),
            ("2097-11-01 14:29:00+00", None, 9),   # Mid-day NaN tick -> ignored, not zero-filled
            ("2097-11-01 23:59:00+00", 19.4, 0),
            ("2097-11-02 00:00:00+00", 22.8, 0),   # Closing reading -> 2097-11-02
            ("2097-11-02 00:09:00+00", None, 9),   # Full-day missing -> 2097-11-03
            ("2097-11-02 12:09:00+00", None, 9),
            ("2097-11-02 23:59:00+00", "", 9),
            ("2097-11-03 00:00:00+00", None, 9),
            ("2097-11-03 00:09:00+00", 0.0, 0),    # True zero day -> 2097-11-04
            ("2097-11-03 23:59:00+00", 0.0, 0),
            ("2097-11-04 00:00:00+00", 0.0, 0),
            ("2097-11-04 00:09:00+00", 5.0, 0),    # Incomplete trailing tail for 2097-11-05 -> EXCLUDED
            ("2097-11-04 23:50:00+00", 9.0, 0),
        ],
    )
    parsed = parse_arg_bmkgsoft_10min(fbytes, "access_data_150269_209711.xlsx", arg_stations)

    assert parsed["excluded_carryover_dates"] == ["2097-11-05"]
    by_date = {e["observation_date"]: e for e in parsed["entries"]}
    assert sorted(by_date.keys()) == ["2097-11-01", "2097-11-02", "2097-11-03", "2097-11-04"]
    assert "2097-11-05" not in by_date

    # Initial 00:00 UTC row KEPT on 2097-11-01 -> 14.6 mm
    d1 = by_date["2097-11-01"]
    assert d1["rainfall_mm"] == 14.6
    assert d1["obs_status"] == "OBSERVED_VALID"
    assert d1["original_symbol"] == "14.6"

    # (2097-11-01 00:09 .. 2097-11-02 00:00] -> 2097-11-02 = 22.8 mm
    d2 = by_date["2097-11-02"]
    assert d2["rainfall_mm"] == 22.8
    assert d2["obs_status"] == "OBSERVED_VALID"
    assert d2["original_symbol"] == "22.8"

    # Full-day NaN/flag=9 -> 2097-11-03 MISSING (NULL, NOT 0.0)
    d3 = by_date["2097-11-03"]
    assert d3["rainfall_mm"] is None
    assert d3["obs_status"] == "MISSING"
    assert d3["original_symbol"] == "ARG_NO_DATA"

    # 2097-11-04 -> OBSERVED_ZERO
    d4 = by_date["2097-11-04"]
    assert d4["rainfall_mm"] == 0.0
    assert d4["obs_status"] == "OBSERVED_ZERO"
    assert d4["original_symbol"] == "0"


def test_arg_negative_rainfall_raises_validation_error():
    arg_stations = get_regency_stations("ARG")
    fbytes = _make_bmkgsoft_xlsx(
        150151,
        "ARG Bintan Timur",
        rows=[
            ("2097-11-01 00:10:00+00", -1.2, 0),
            ("2097-11-02 00:00:00+00", 0.0, 0),
        ],
    )
    with pytest.raises(ValueError, match="negatif"):
        parse_arg_bmkgsoft_10min(fbytes, "access_data_150151_bad.xlsx", arg_stations)


# ==============================================================================
# 3. STG1016 (ARG LINGGA) IGNORED + DUPLICATE OVERLAP REJECTION + E2E COMMIT
# ==============================================================================
def test_arg_multi_file_stg1016_ignored_duplicate_rejected_and_e2e_commit_idempotent():
    test_dates = ["2097-11-01", "2097-11-02", "2097-11-03", "2097-11-04"]
    test_sids = sorted(ARG_STATION_IDS)
    _cleanup_arg_test_dates(test_dates, test_sids)

    bt_bytes = _make_bmkgsoft_xlsx(
        150151,
        "ARG Bintan Timur",
        rows=[
            ("2097-11-01 00:00:00+00", 9.8, 0),   # Initial 00:00 UTC -> KEPT as 2097-11-01 (9.8 mm)
            ("2097-11-01 00:10:00+00", 0.0, 0),
            ("2097-11-01 18:00:00+00", 15.6, 0),
            ("2097-11-02 00:00:00+00", 21.0, 0),  # Closing reading -> 2097-11-02 (21.0 mm)
            ("2097-11-02 06:00:00+00", None, 9),  # Full-day missing -> 2097-11-03 (MISSING)
            ("2097-11-03 00:00:00+00", None, 9),
            ("2097-11-03 06:00:00+00", 4.0, 0),   # Incomplete trailing tail for 2097-11-04 -> EXCLUDED
        ],
    )
    tmb_bytes = _make_bmkgsoft_xlsx(
        150269,
        "ARG Tembeling",
        rows=[
            ("2097-11-01 00:09:00+00", 0.0, 0),
            ("2097-11-01 23:59:00+00", 0.0, 0),
            ("2097-11-02 00:00:00+00", 0.0, 0),   # -> 2097-11-02 (0.0 mm)
            ("2097-11-02 00:09:00+00", 4.2, 0),
            ("2097-11-02 23:59:00+00", 8.4, 0),
            ("2097-11-03 00:00:00+00", 8.4, 0),   # -> 2097-11-03 (8.4 mm)
        ],
    )
    lingga_stg_bytes = _make_bmkgsoft_xlsx(
        "STG1016",
        "ARG Lingga",
        rows=[
            ("2097-11-01 00:10:00+00", 10.0, 0),
            ("2097-11-02 00:00:00+00", 25.0, 0),
        ],
    )

    try:
        # A. Multi-file upload with 2 canonical + 1 non-canonical STG1016 (ARG Lingga)
        det = create_detect_batch_session(
            "ARG",
            [
                ("access_data_150151_209711.xlsx", bt_bytes),
                ("access_data_150269_209711.xlsx", tmb_bytes),
                ("access_data_STG1016_209711.xlsx", lingga_stg_bytes),
            ],
        )
        assert len(det["files"]) == 3
        stg_det = next(f for f in det["files"] if "STG1016" in f["filename"])
        assert stg_det["status"] == "DETECTED"
        assert stg_det["is_canonical_arg"] is False
        assert any("STG1016" in m for m in stg_det["metadata_conflicts"])

        file_cfgs = [{"file_id": f["file_id"], "include": True} for f in det["files"]]
        prev = preview_batch_session(det["batch_session_id"], file_cfgs)

        assert prev["is_arg_group"] is True
        assert prev["counts"]["new"] == 5  # 3 days Bintan Timur (Nov 1..3) + 2 days Tembeling (Nov 2..3)
        assert prev["counts"]["missing"] == 1
        assert prev["counts"]["conflict"] == 0
        assert any("STG1016" in w and "diabaikan" in w for w in prev["completeness_warnings"])
        assert any("2/5 pos kanonikal" in w for w in prev["completeness_warnings"])

        stg_sum = next(fs for fs in prev["file_summaries"] if "STG1016" in fs["filename"])
        assert stg_sum["status"] == "IGNORED"
        assert stg_sum["records_count"] == 0

        # B. Commit atomically to MariaDB
        committed = commit_batch_session(
            det["batch_session_id"],
            confirm_conflicts=False,
            correction_reason="",
            operator="TEST_ARG_V2",
        )
        assert committed["success"] is True
        assert committed["records_added"] == 5
        assert committed["records_updated"] == 0

        # Verify MariaDB rows (STG1016 NOT written; trailing partial 2097-11-04 NOT written; MISSING stored as NULL)
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT station_id, observation_date, rainfall_mm, obs_status, original_symbol, is_gap_filled, rainfall_source "
                    "FROM cews_rainfall_daily WHERE observation_date IN ('2097-11-01', '2097-11-02', '2097-11-03', '2097-11-04')"
                )
                db_rows = cur.fetchall()

        assert len(db_rows) == 5
        assert all(r["station_id"].upper() in ("21010603B", "21010802B") for r in db_rows)
        assert all(str(r["observation_date"]) != "2097-11-04" for r in db_rows)
        assert all(r["is_gap_filled"] == 0 and r["rainfall_source"] == "FILE_UPLOAD_V2" for r in db_rows)

        bt_day1 = next(
            r for r in db_rows if r["station_id"].upper() == "21010603B" and str(r["observation_date"]) == "2097-11-01"
        )
        assert float(bt_day1["rainfall_mm"]) == 9.8
        bt_day2 = next(
            r for r in db_rows if r["station_id"].upper() == "21010603B" and str(r["observation_date"]) == "2097-11-02"
        )
        assert float(bt_day2["rainfall_mm"]) == 21.0
        bt_day3 = next(
            r for r in db_rows if r["station_id"].upper() == "21010603B" and str(r["observation_date"]) == "2097-11-03"
        )
        assert bt_day3["rainfall_mm"] is None
        assert bt_day3["obs_status"] == "MISSING"
        assert bt_day3["original_symbol"] == "ARG_NO_DATA"

        # C. Idempotency check: re-previewing identical files yields 0 new, 5 identical, 0 conflict
        det2 = create_detect_batch_session(
            "ARG",
            [
                ("access_data_150151_209711.xlsx", bt_bytes),
                ("access_data_150269_209711.xlsx", tmb_bytes),
            ],
        )
        prev2 = preview_batch_session(
            det2["batch_session_id"],
            [{"file_id": f["file_id"], "include": True} for f in det2["files"]],
        )
        assert prev2["counts"]["new"] == 0
        assert prev2["counts"]["identical"] == 5
        assert prev2["counts"]["conflict"] == 0

        # D. Duplicate ARG station with overlapping dates MUST raise clean ValueError in preview
        det_dup = create_detect_batch_session(
            "ARG",
            [
                ("access_data_150151_copyA.xlsx", bt_bytes),
                ("access_data_150151_copyB.xlsx", bt_bytes),
            ],
        )
        with pytest.raises(ValueError, match="Duplikasi stasiun ARG"):
            preview_batch_session(
                det_dup["batch_session_id"],
                [{"file_id": f["file_id"], "include": True} for f in det_dup["files"]],
            )
    finally:
        _cleanup_arg_test_dates(test_dates, test_sids)
