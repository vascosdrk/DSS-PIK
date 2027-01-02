"""
Sprint 3.5.2 regression test suite:
1. Pos ARG Error 1264 prevention (pre-commit range/sanity guard flagging spikes > 999.9 mm as INVALID
   in Preview with station/date/value detail, while valid rows commit cleanly without Error 1264).
2. Pos ARG year-boundary Dec 1..31 handling (mixed ISO/Excel timestamps across 2096->2097 keep all
   31 days including Dec 31, and incomplete trailing exports ending Dec 30 23:50 UTC surface a clear
   info_notes explanation).
3. Kabupaten Natuna wide-matrix YYMM parser (sheet '2612', blank Row 1, header Row 2
   'Lokasi Pos | 1..31 | Akumulasi | Hari Hujan | Terakhir hujan', all 15 master stations Rows 3..17,
   blank Rows 18..32, '-' = HTH / 0 = TTU convention, Full Month = 465 rows, Dasarian III = 165 rows,
   and clean MariaDB commit).
"""

from __future__ import annotations

import io
from datetime import datetime, timedelta
from typing import Any, List, Tuple

import openpyxl
import pytest

from backend.database import get_db
from backend.rainfall_ingestion_v2 import (
    MAX_DAILY_RAINFALL_MM,
    _compare_entries_against_db,
    commit_batch_session,
    create_detect_batch_session,
    detect_rainfall_template,
    get_regency_stations,
    parse_arg_bmkgsoft_10min,
    preview_batch_session,
)
from backend.rainfall_normalization import CONVENTION_DASH_HTH_ZERO_TTU


EXPECTED_NATUNA_15_MAP = [
    ("Stamet Ranai Natuna", "21030701A"),
    ("Bunguran Barat (Kampung Balau)", "21030501A"),
    ("Bunguran Barat (Mekar Jaya)", "21030502A"),
    ("Bunguran Batubi (Gunung Putri)", "21032001A"),
    ("Bunguran Selatan (Padang Meliso)", "21031801A"),
    ("Bunguran Selatan (Selemut)", "21031802A"),
    ("Bunguran Tengah (Harapan Jaya)", "21031601A"),
    ("Bunguran Timur Laut (Tanjung)", "21031501A"),
    ("Bunguran Utara (Kelarik)", "21030801A"),
    ("Bunguran Utara (Teluk Buton)", "21030802A"),
    ("Midai (Sabang Barat)", "21030401A"),
    ("Serasan (Hilir)", "21030601A"),
    ("Subi (Melia)", "21030901A"),
    ("Pulau Laut (Air Payang)", "21031001A"),
    ("Pulau Tiga (Pulau Tiga Barat)", "21031101A"),
]


def _make_arg_wb(station_id: Any, station_name: str, rows: List[Tuple[Any, Any, Any]]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Worksheet"
    ws.append(["ID Stasiun", "Nama Stasiun", "Lattitude", "Longitude", "Tanggal", "rr", "rr_flag"])
    for ts, rr, flg in rows:
        ws.append([station_id, station_name, 0.91, 104.53, ts, rr, flg])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _make_natuna_2612_wb(sheet_name: str = "2612") -> bytes:
    """
    Reproduces exact real-world 'Pos Hujan - Maritim Natuna Dasarian III Desember 2026.xlsx':
    - Single sheet named '2612' (YYMM)
    - Row 1: completely blank
    - Row 2: Lokasi Pos | 1 | 2 | ... | 31 | Akumulasi | Hari Hujan | Terakhir hujan
    - Rows 3..17: 15 Natuna stations with mixed '-', 0, decimal mm, 9999, blank
    - Rows 18..32: empty trailing rows
    """
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_name

    # Row 1 blank
    ws.append([None] * 35)
    # Row 2 header
    ws.append(["Lokasi Pos", *list(range(1, 32)), "Akumulasi", "Hari Hujan", "Terakhir hujan"])

    for idx, (label, _sid) in enumerate(EXPECTED_NATUNA_15_MAP):
        day_vals: List[Any] = []
        for day in range(1, 32):
            if day == 21:
                day_vals.append("-")        # HTH -> OBSERVED_ZERO
            elif day == 22:
                day_vals.append(0)          # 0 -> TTU (since '-' is HTH)
            elif day == 23:
                day_vals.append(round(5.2 + idx * 0.5, 1))
            elif day == 24 and idx == 0:
                day_vals.append(9999)       # Explicit MISSING
            elif day == 25 and idx == 1:
                day_vals.append(None)       # Blank on active day -> MISSING
            elif day == 31:
                day_vals.append(12.4 if idx % 2 == 0 else "-")
            else:
                day_vals.append("-" if (day + idx) % 3 == 0 else round(1.5 + (day % 7), 1))
        # Trailing summary columns MUST be ignored by parser
        ws.append([label, *day_vals, 250.5, 18, "31 Desember 2026"])

    # Empty trailing rows 18..32
    for _ in range(15):
        ws.append([None] * 35)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _cleanup_test_rows(station_ids: List[str], date_start: str, date_end: str) -> None:
    if not station_ids:
        return
    with get_db() as conn:
        with conn.cursor() as cur:
            fmt = ",".join(["%s"] * len(station_ids))
            params = tuple(station_ids) + (date_start, date_end)
            cur.execute(
                f"DELETE FROM cews_rainfall_daily WHERE station_id IN ({fmt}) AND observation_date BETWEEN %s AND %s",
                params,
            )
            cur.execute(
                f"DELETE FROM staging_rainfall_import WHERE station_id IN ({fmt}) AND observation_date BETWEEN %s AND %s",
                params,
            )
            cur.execute(
                f"DELETE FROM cews_rainfall_correction_log WHERE station_id IN ({fmt}) AND observation_date BETWEEN %s AND %s",
                params,
            )
            cur.execute(
                "DELETE FROM cews_ingestion_history WHERE date_range_start >= %s AND date_range_end <= %s",
                (date_start, date_end),
            )
        conn.commit()


# ==============================================================================
# 1. ARG ERROR 1264 OVERFLOW GUARD (PREVIEW INVALID + SAFE COMMIT)
# ==============================================================================
def test_arg_overflow_spike_flagged_invalid_in_preview_and_commits_valid_rows_cleanly():
    sid = "21010603B"  # ARG Bintan Timur (150151)
    _cleanup_test_rows([sid], "2096-12-01", "2096-12-10")
    try:
        fbytes = _make_arg_wb(
            150151,
            "ARG Bintan Timur",
            rows=[
                ("2096-12-01 00:00:00+00", 12.4, 0),       # Valid -> 2096-12-01 = 12.4
                ("2096-12-01 12:00:00+00", 1250.4, 0),     # Spike > 999.9 -> 2096-12-02 INVALID
                ("2096-12-02 00:00:00+00", 1250.4, 0),
                ("2096-12-02 12:00:00+00", 99999.0, 0),    # DECIMAL(6,2) 1264 overflow spike -> 2096-12-03 INVALID
                ("2096-12-03 00:00:00+00", 99999.0, 0),
                ("2096-12-03 12:00:00+00", 0.0, 0),        # Valid -> 2096-12-04 = 0.0 (OBSERVED_ZERO)
                ("2096-12-04 00:00:00+00", 0.0, 0),
                ("2096-12-04 12:00:00+00", 245.6, 0),      # Extreme but valid -> 2096-12-05 = 245.6
                ("2096-12-05 00:00:00+00", 245.6, 0),
            ],
        )
        sess = create_detect_batch_session("ARG", [("access_data_150151_spike.xlsx", fbytes)])
        fid = sess["files"][0]["file_id"]
        prev = preview_batch_session(
            sess["batch_session_id"],
            [{"file_id": fid, "include": True}],
        )

        assert prev["counts"]["invalid"] == 2
        assert prev["counts"]["new"] == 3

        by_date = {r["observation_date"]: r for r in prev["preview_rows"]}
        assert by_date["2096-12-02"]["change_type"] == "INVALID"
        assert by_date["2096-12-02"]["obs_status"] == "INVALID"
        assert by_date["2096-12-02"]["rainfall_mm"] is None
        assert "1250.4" in by_date["2096-12-02"]["validation_note"]
        assert "2096-12-02" in by_date["2096-12-02"]["validation_note"]

        assert by_date["2096-12-03"]["change_type"] == "INVALID"
        assert by_date["2096-12-03"]["rainfall_mm"] is None
        assert "99999" in by_date["2096-12-03"]["validation_note"]
        assert any("99999" in w for w in prev["completeness_warnings"])

        # Commit MUST succeed cleanly without MariaDB Error 1264, saving the 3 valid rows & rejecting 2 INVALID
        res = commit_batch_session(sess["batch_session_id"], operator="TEST_SPRINT352")
        assert res["success"] is True
        assert res["records_added"] == 3
        assert res["records_rejected"] == 2
    finally:
        _cleanup_test_rows([sid], "2096-12-01", "2096-12-10")


# ==============================================================================
# 2. ARG DEC 1..31 YEAR-BOUNDARY HANDLING + CARRYOVER EXPLANATION NOTE
# ==============================================================================
def test_arg_full_december_including_dec31_year_boundary_and_carryover_note():
    sid = "21020402B"  # ARG Tanjung Balai Karimun (150152)
    _cleanup_test_rows([sid], "2096-12-01", "2097-01-02")
    try:
        rows_full: List[Tuple[Any, Any, Any]] = []
        # Build Dec 1..31 with closing 00:00 UTC ticks including mixed native datetime & ISO strings
        # across 2096-12-31 -> 2097-01-01 00:00:00+00
        start_dt = datetime(2096, 12, 1, 0, 0, 0)
        for day_offset in range(0, 31):
            d_close = start_dt + timedelta(days=day_offset)
            # Alternate native datetime (Excel cell) and ISO UTC string to test mixed timestamp parsing
            ts_close: Any = d_close if day_offset % 2 == 0 else d_close.strftime("%Y-%m-%d %H:%M:%S+00")
            rows_full.append((ts_close, round(day_offset * 1.1, 1), 0))
            if day_offset < 30:
                rows_full.append(((d_close + timedelta(hours=12)).strftime("%Y-%m-%d %H:%M:%S+00"), 0.4, 0))
        # Also include 2096-12-31 12:00 UTC + 2097-01-01 00:00 UTC to verify year crossing & end_date filter
        rows_full.append(("2096-12-31 12:00:00+00", 5.0, 0))
        rows_full.append(("2097-01-01 00:00:00+00", 7.5, 0))

        fbytes_full = _make_arg_wb(150152, "ARG Tanjung Balai Karimun", rows_full)
        sess = create_detect_batch_session("ARG", [("access_data_150152_dec_full.xlsx", fbytes_full)])
        fid = sess["files"][0]["file_id"]
        prev = preview_batch_session(
            sess["batch_session_id"],
            [{"file_id": fid, "include": True, "start_date": "2096-12-01", "end_date": "2096-12-31"}],
        )

        dates = sorted(r["observation_date"] for r in prev["preview_rows"])
        assert len(dates) == 31
        assert dates[0] == "2096-12-01"
        assert dates[-1] == "2096-12-31"
        assert prev["counts"]["invalid"] == 0

        res = commit_batch_session(sess["batch_session_id"], operator="TEST_SPRINT352")
        assert res["records_added"] == 31

        # Now test an export stopping at 2096-12-30 23:50+00 (missing 2096-12-31 00:00+00) ->
        # excluded_carryover_dates includes 2096-12-31 AND preview info_notes explains why clearly.
        fbytes_cutoff = _make_arg_wb(
            150152,
            "ARG Tanjung Balai Karimun",
            rows=[
                ("2096-12-30 00:00:00+00", 4.0, 0),
                ("2096-12-30 12:00:00+00", 2.0, 0),
                ("2096-12-30 23:50:00+00", 3.5, 0),
            ],
        )
        sess2 = create_detect_batch_session("ARG", [("access_data_150152_cutoff.xlsx", fbytes_cutoff)])
        fid2 = sess2["files"][0]["file_id"]
        prev2 = preview_batch_session(
            sess2["batch_session_id"],
            [{"file_id": fid2, "include": True}],
        )
        assert prev2["file_summaries"][0]["excluded_carryover_dates"] == ["2096-12-31"]
        assert any("2096-12-31" in note and "00:00 UTC" in note for note in prev2["info_notes"])
    finally:
        _cleanup_test_rows([sid], "2096-12-01", "2097-01-02")


def test_universal_precommit_range_guard_flags_extreme_values():
    entries = [
        {
            "station_id": "21030701A",
            "station_name": "Stamet Ranai Natuna",
            "kabupaten": "Kab. Natuna",
            "observation_date": "2096-12-01",
            "rainfall_mm": 12000.0,
            "obs_status": "OBSERVED_VALID",
            "original_symbol": "12000",
        },
        {
            "station_id": "21030701A",
            "station_name": "Stamet Ranai Natuna",
            "kabupaten": "Kab. Natuna",
            "observation_date": "2096-12-02",
            "rainfall_mm": MAX_DAILY_RAINFALL_MM,
            "obs_status": "OBSERVED_VALID",
            "original_symbol": str(MAX_DAILY_RAINFALL_MM),
        },
    ]
    enriched, counts, _ = _compare_entries_against_db(entries)
    assert counts["invalid"] == 1
    assert enriched[0]["change_type"] == "INVALID"
    assert enriched[0]["rainfall_mm"] is None
    assert "12000" in enriched[0]["validation_note"]
    assert enriched[1]["change_type"] != "INVALID"


# ==============================================================================
# 3. NATUNA WIDE-MATRIX YYMM ('2612') PARSER: 15 STATIONS, FULL MONTH & DASARIAN III
# ==============================================================================
def test_natuna_yymm_2612_detect_15_stations_symbols_and_commit():
    natuna_sids = [sid for _label, sid in EXPECTED_NATUNA_15_MAP]
    _cleanup_test_rows(natuna_sids, "2096-12-01", "2096-12-31")
    try:
        wb_bytes = _make_natuna_2612_wb("2612")
        fname = "Pos Hujan - Maritim Natuna Dasarian III Desember 2026.xlsx"

        det = detect_rainfall_template(wb_bytes, fname, "NATUNA")
        assert det["status"] == "DETECTED"
        assert det["template_kind"] == "RAW_NATUNA"
        assert det["target_sheet"] == "2612"
        assert det["suggested_year"] == 2026
        assert det["suggested_month"] == 12
        assert det["period_confirmation_required"] is True

        # A. Full Month (31 days x 15 stations = 465 rows)
        sess_full = create_detect_batch_session("NATUNA", [(fname, wb_bytes)])
        fid_full = sess_full["files"][0]["file_id"]
        prev_full = preview_batch_session(
            sess_full["batch_session_id"],
            [{"file_id": fid_full, "include": True, "year": 2096, "month": 12, "dasarian": None}],
        )
        assert prev_full["counts"]["total"] == 465
        assert prev_full["counts"]["invalid"] == 0
        assert prev_full["file_summaries"][0]["recognized_stations_count"] == 15
        assert prev_full["file_summaries"][0]["unmapped_stations"] == []
        assert prev_full["value_convention_label"] == CONVENTION_DASH_HTH_ZERO_TTU

        # Verify exact 15 canonical station IDs present (regency_breakdown covers full 465-row set)
        found_sids = sorted(prev_full["regency_breakdown"][0]["recognized_station_ids"])
        assert found_sids == sorted(natuna_sids)

        # B. Dasarian III (Dec 21..31 = 11 days x 15 stations = 165 rows) + symbol verification + commit
        sess_d3 = create_detect_batch_session("NATUNA", [(fname, wb_bytes)])
        fid_d3 = sess_d3["files"][0]["file_id"]
        prev_d3 = preview_batch_session(
            sess_d3["batch_session_id"],
            [{"file_id": fid_d3, "include": True, "year": 2096, "month": 12, "dasarian": 3}],
        )
        assert prev_d3["counts"]["total"] == 165
        assert prev_d3["counts"]["new"] == 165
        assert prev_d3["counts"]["invalid"] == 0
        assert prev_d3["date_range"] == {"start": "2096-12-21", "end": "2096-12-31"}

        by_key = {(r["station_id"], r["observation_date"]): r for r in prev_d3["preview_rows"]}
        # Day 21: '-' -> OBSERVED_ZERO (HTH)
        assert by_key[("21030701A", "2096-12-21")]["obs_status"] == "OBSERVED_ZERO"
        assert by_key[("21030701A", "2096-12-21")]["rainfall_mm"] == 0.0
        assert by_key[("21030701A", "2096-12-21")]["display_value"] == "-"
        # Day 22: 0 -> TTU (because '-' is HTH)
        assert by_key[("21030701A", "2096-12-22")]["obs_status"] == "TTU"
        assert by_key[("21030701A", "2096-12-22")]["rainfall_mm"] == 0.0
        assert by_key[("21030701A", "2096-12-22")]["display_value"] == "TTU"
        # Day 23: numeric rain -> OBSERVED_VALID
        assert by_key[("21030701A", "2096-12-23")]["obs_status"] == "OBSERVED_VALID"
        assert by_key[("21030701A", "2096-12-23")]["rainfall_mm"] == 5.2
        # Day 24 (Ranai): 9999 -> MISSING
        assert by_key[("21030701A", "2096-12-24")]["obs_status"] == "MISSING"
        assert by_key[("21030701A", "2096-12-24")]["rainfall_mm"] is None
        # Day 25 (Kampung Balau): blank on active day -> MISSING
        assert by_key[("21030501A", "2096-12-25")]["obs_status"] == "MISSING"
        # Day 31 included
        assert by_key[("21031101A", "2096-12-31")]["obs_status"] == "OBSERVED_VALID"
        assert by_key[("21031101A", "2096-12-31")]["rainfall_mm"] == 12.4

        # Commit Dasarian III cleanly to MariaDB
        commit_res = commit_batch_session(sess_d3["batch_session_id"], operator="TEST_SPRINT352")
        assert commit_res["success"] is True
        assert commit_res["records_added"] == 165

        # C. Optional explicit date range filter (Dec 28..31 = 4 days x 15 stations = 60 rows)
        sess_rng = create_detect_batch_session("NATUNA", [(fname, wb_bytes)])
        fid_rng = sess_rng["files"][0]["file_id"]
        prev_rng = preview_batch_session(
            sess_rng["batch_session_id"],
            [{
                "file_id": fid_rng,
                "include": True,
                "year": 2096,
                "month": 12,
                "dasarian": None,
                "start_date": "2096-12-28",
                "end_date": "2096-12-31",
            }],
        )
        assert prev_rng["counts"]["total"] == 60
        assert prev_rng["date_range"] == {"start": "2096-12-28", "end": "2096-12-31"}
    finally:
        _cleanup_test_rows(natuna_sids, "2096-12-01", "2096-12-31")
