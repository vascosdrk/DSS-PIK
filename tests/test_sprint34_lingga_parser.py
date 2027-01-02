"""
Sprint 3.4 Test Suite — Kabupaten Lingga (Dabo Singkep) Cumulative Multi-Sheet Rainfall Parser
Verifies:
1. Auto-detection of new cumulative multi-sheet Google Sheets export (`RAW_LINGGA_CUMULATIVE`)
   strictly extracting ONLY 3-column station sheets (`Tanggal | Pos Hujan | Curah Hujan (mm)` /
   `Curah Hujan`) while strictly ignoring `Log_Anomali_Harian` (with deliberate duplicate rows)
   and all 12 other analytical/reference sheets (`Verifikasi_Dasarian`, `Korelasi_ENSO`,
   `Index_Nino34`, `MJO_JMA`, `Ref_*`, `Lag_Cor_*`).
2. Case-insensitive station resolution to canonical Lingga master `station_id`s (all 7 sheets
   + graceful handling & calm info note when 8th station `ARG Singkep` 21040101B is absent, plus
   automatic support if added in future exports).
3. Canonical Sprint 3.3 normalization: `0`/`0.0` -> `OBSERVED_ZERO`, `8888`/`8888.0` -> `TTU`,
   `9999`/`9999.0` -> `MISSING`.
4. Period/date-range & dasarian slicing on cumulative workbooks with uneven station end dates
   (no fabricated missing rows for trailing dates) and within-sheet deduplication (keep last
   non-empty value + preview warning).
5. End-to-end MariaDB commit + identical re-upload idempotency (zero false diff overwrites).
6. Legacy Lingga horizontal format (`RAW_LINGGA`) backward compatibility via auto-detection.
"""

from __future__ import annotations

import io
from datetime import date, datetime
from pathlib import Path
import sys

import openpyxl
import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.database import get_db
from backend.rainfall_ingestion_v2 import (
    commit_batch_session,
    create_detect_batch_session,
    detect_rainfall_template,
    get_regency_stations,
    parse_lingga_cumulative_multisheet,
    preview_batch_session,
)

EXPECTED_7_LINGGA_MAP = {
    "Dinas Pertanian": "21040203A",
    "Bukit Langkap": "21040201A",
    "Resun": "21040202A",
    "Duara": "21040501A",
    "Sungai Buluh": "21040401A",
    "Raya": "21040402A",
    "Stamet Dabo": "21040101A",
}

IGNORED_13_SHEETS = [
    "Log_Anomali_Harian",
    "Verifikasi_Dasarian",
    "Korelasi_ENSO",
    "Index_Nino34",
    "MJO_JMA",
    "Ref_Normal_Harian",
    "Ref_Normal_Dasarian",
    "Ref_Normal_Bulanan",
    "Ref_Klasifikasi",
    "Lag_Cor_ENSO_1",
    "Lag_Cor_ENSO_2",
    "Lag_Cor_IOD_1",
    "Lag_Cor_MJO_1",
]


def _wb_to_bytes(wb: openpyxl.Workbook) -> bytes:
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _make_lingga_cumulative_wb(
    include_arg_singkep: bool = False,
    add_within_sheet_dup: bool = False,
) -> bytes:
    """
    Mirrors the exact structure of Google Sheets `pos hujan.xlsx` for Kabupaten Lingga:
      - 7 station sheets with mixed lowercase/Title Case `Pos Hujan` values
      - Cumulative rows spanning 2096-10-21 .. 2097-01-02
      - Uneven end dates:
          * Resun ends 2096-12-31
          * Dinas Pertanian, Bukit Langkap, Duara, Sungai Buluh end 2097-01-01
          * Raya and Stamet Dabo end 2097-01-02
      - Contains 0, 0.0, decimal rain, 8888, 8888.0, 9999, 9999.0, and blank trailing rows
      - Includes 13 ignored analytical/reference sheets including `Log_Anomali_Harian` (5 cols + duplicate poison rows)
    """
    wb = openpyxl.Workbook()
    # Remove default sheet after adding our sheets
    default_ws = wb.active

    station_rows = {
        "Dinas Pertanian": [
            (datetime(2096, 10, 21), "Dinas Pertanian", 5.4),
            (datetime(2096, 12, 30), "dinas pertanian", 0),
            (datetime(2096, 12, 31), "Dinas Pertanian", 8888),
            (datetime(2097, 1, 1), "Dinas Pertanian", 12.6),
            (None, None, None),  # trailing empty row
        ],
        "Bukit Langkap": [
            (date(2096, 10, 21), "bukit langkap", 0.0),
            (date(2096, 12, 30), "Bukit Langkap", 8888.0),
            (date(2096, 12, 31), "bukit langkap", 9999),
            (date(2097, 1, 1), "bukit langkap", 18.2),
        ],
        "Resun": [
            ("2096-10-21", "resun", 3.1),
            ("2096-12-30", "Resun", 0.0),
            ("2096-12-31", "resun", 24.5),
            # Ends 2096-12-31 (no 2097-01-01 or 2097-01-02 rows!)
        ],
        "Duara": [
            (datetime(2096, 10, 21), "duara", 1.5),
            (datetime(2096, 12, 30), "Duara", "9999.0"),
            (datetime(2096, 12, 31), "duara", 0),
            (datetime(2097, 1, 1), "Duara", 7.8),
        ],
        "Sungai Buluh": [
            (date(2096, 10, 21), "sungai buluh", 0),
            (date(2096, 12, 30), "Sungai Buluh", 4.0),
            (date(2096, 12, 31), "sungai buluh", "8888"),
            (date(2097, 1, 1), "sungai buluh", 0.0),
        ],
        "Raya": [
            (datetime(2096, 10, 21), "Raya", 9.0),
            (datetime(2096, 12, 30), "raya", 0),
            (datetime(2096, 12, 31), "Raya", 11.2),
            (datetime(2097, 1, 1), "raya", 8888),
            (datetime(2097, 1, 2), "Raya", 31.4),
        ],
        "Stamet Dabo": [
            (datetime(2096, 10, 21), "stamet dabo", 2.2),
            (datetime(2096, 12, 30), "Stamet Dabo", 0.0),
            (datetime(2096, 12, 31), "stamet dabo", 6.5),
            (datetime(2097, 1, 1), "Stamet Dabo", 9999.0),
            (datetime(2097, 1, 2), "stamet dabo", 15.0),
        ],
    }

    if add_within_sheet_dup:
        # Deliberate duplicate date in Stamet Dabo -> must keep last non-empty (22.5, not 15.0)
        station_rows["Stamet Dabo"].append((datetime(2097, 1, 2), "Stamet Dabo", 22.5))

    if include_arg_singkep:
        station_rows["ARG Singkep"] = [
            (datetime(2096, 12, 31), "ARG Singkep", 3.3),
            (datetime(2097, 1, 1), "arg singkep", 0.0),
        ]

    for idx, (sheet_name, rows) in enumerate(station_rows.items()):
        ws = wb.create_sheet(title=sheet_name)
        # Alternate between 'Curah Hujan (mm)' and 'Curah Hujan' to verify both accepted
        ch_hdr = "Curah Hujan (mm)" if idx % 2 == 0 else "Curah Hujan"
        ws.append(["Tanggal", "Pos Hujan", ch_hdr])
        for r in rows:
            ws.append(list(r))

    # Add 13 analytical/reference sheets that MUST be ignored
    ws_anom = wb.create_sheet(title="Log_Anomali_Harian")
    ws_anom.append(["Tanggal", "Pos Hujan", "Curah Hujan (mm)", "Status_Anomali", "Catatan"])
    # Poison duplicate rows that would corrupt data if ever parsed
    ws_anom.append([datetime(2097, 1, 2), "Stamet Dabo", 777.0, "EKSTREM", "Dup poison 1"])
    ws_anom.append([datetime(2097, 1, 2), "Stamet Dabo", 888.0, "EKSTREM", "Dup poison 2"])

    for sn in IGNORED_13_SHEETS[1:]:
        ws_ign = wb.create_sheet(title=sn)
        # Even if a Ref_ or Verifikasi sheet happened to have 3 columns with identical headers,
        # the explicit ignored-sheet guard MUST skip it!
        if sn in ("Verifikasi_Dasarian", "Ref_Normal_Harian", "Lag_Cor_ENSO_1"):
            ws_ign.append(["Tanggal", "Pos Hujan", "Curah Hujan (mm)"])
            ws_ign.append([datetime(2097, 1, 2), "Resun", 999.0])
        else:
            ws_ign.append(["Periode", "Index", "Nilai", "Keterangan"])
            ws_ign.append(["2096-12", sn, 1.23, "Analitik"])

    wb.remove(default_ws)
    return _wb_to_bytes(wb)


def _make_legacy_lingga_horizontal_wb() -> bytes:
    """Legacy horizontal Lingga format (`RAW_LINGGA`) for backward-compatibility check."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "DES"
    ws.append(["", "DATA CURAH HUJAN KABUPATEN LINGGA DESEMBER 2096"])
    ws.append(["No", "Tgl", "Dabo Singkep", "Dinas Pertanian", "Bukit Langkap", "Resun", "Dasarian"])
    ws.append([1, 1, 0, 8888, 12.5, 9999, "I"])
    ws.append([2, 2, 4.2, "-", 0, 3.0, "I"])
    ws.append(["Jumlah", "", 4.2, 0, 12.5, 3.0, ""])
    return _wb_to_bytes(wb)


def _cleanup_lingga_test_dates(test_dates: list[str], station_ids: list[str]) -> None:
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
# 1. AUTO-DETECTION & STRICT IGNORING OF 13 ANALYTICAL SHEETS
# ==============================================================================
def test_lingga_cumulative_autodetect_and_ignore_13_analytical_sheets():
    fbytes = _make_lingga_cumulative_wb()

    det = detect_rainfall_template(fbytes, "pos hujan.xlsx", "LINGGA")
    assert det["status"] == "DETECTED"
    assert det["template_kind"] == "RAW_LINGGA_CUMULATIVE"
    assert det["is_cumulative_lingga"] is True
    assert det["detected_station_sheets"] == list(EXPECTED_7_LINGGA_MAP.keys())
    assert set(det["ignored_sheets"]) == set(IGNORED_13_SHEETS)
    assert "Log_Anomali_Harian" not in det["detected_station_sheets"]
    assert det["detected_date_range"] == {"start": "2096-10-21", "end": "2097-01-02"}
    assert det["suggested_year"] == 2097
    assert det["suggested_month"] == 1
    assert det["suggested_dasarian"] == 1

    # Cross-regency guard: uploading under KARIMUN must flag mismatch
    det_wrong = detect_rainfall_template(fbytes, "pos hujan.xlsx", "KARIMUN")
    assert det_wrong["status"] == "REGENCY_TEMPLATE_MISMATCH"
    assert det_wrong["template_kind"] == "RAW_LINGGA_CUMULATIVE"


# ==============================================================================
# 2. CASE-INSENSITIVE MAPPING, 8888->TTU, 9999->MISSING & 8TH STATION SUPPORT
# ==============================================================================
def test_lingga_cumulative_case_insensitive_mapping_8888_9999_and_8th_station_note():
    fbytes = _make_lingga_cumulative_wb(include_arg_singkep=False)
    lingga_stations = get_regency_stations("LINGGA")
    assert len(lingga_stations) == 8

    parsed = parse_lingga_cumulative_multisheet(
        fbytes, "pos hujan.xlsx", lingga_stations, {}, filter_mode="ALL"
    )
    assert set(parsed["recognized_stations"]) == set(EXPECTED_7_LINGGA_MAP.values())
    assert parsed["unmapped_stations"] == []
    assert set(parsed["ignored_sheets"]) == set(IGNORED_13_SHEETS)

    # 8th master station (`ARG Singkep`, 21040101B) cleanly reported as absent without error
    assert len(parsed["missing_master_stations"]) == 1
    assert parsed["missing_master_stations"][0]["station_id"] == "21040101B"
    assert parsed["missing_master_stations"][0]["station_name"] == "ARG Singkep"

    by_key = {(e["station_id"], e["observation_date"]): e for e in parsed["entries"]}

    # Poison rows from Log_Anomali_Harian (777.0 / 888.0) and Verifikasi_Dasarian (999.0) MUST NOT exist
    assert by_key[("21040101A", "2097-01-02")]["rainfall_mm"] == 15.0
    assert ("21040202A", "2097-01-02") not in by_key

    # Canonical 0 / 0.0 -> OBSERVED_ZERO (0.0 mm)
    assert by_key[("21040203A", "2096-12-30")]["rainfall_mm"] == 0.0
    assert by_key[("21040203A", "2096-12-30")]["obs_status"] == "OBSERVED_ZERO"

    # Canonical 8888 / 8888.0 / "8888" -> TTU (0.0 mm, symbol 'TTU', NEVER 8888 mm)
    for sid, d_str in [
        ("21040203A", "2096-12-31"),
        ("21040201A", "2096-12-30"),
        ("21040401A", "2096-12-31"),
        ("21040402A", "2097-01-01"),
    ]:
        rec = by_key[(sid, d_str)]
        assert rec["rainfall_mm"] == 0.0
        assert rec["obs_status"] == "TTU"
        assert rec["original_symbol"] == "TTU"

    # Canonical 9999 / 9999.0 / "9999.0" -> MISSING (None, symbol '9999')
    for sid, d_str in [
        ("21040201A", "2096-12-31"),
        ("21040501A", "2096-12-30"),
        ("21040101A", "2097-01-01"),
    ]:
        rec = by_key[(sid, d_str)]
        assert rec["rainfall_mm"] is None
        assert rec["obs_status"] == "MISSING"
        assert rec["original_symbol"] == "9999"

    # Future-proof: if 8th master station (`ARG Singkep`) is added as a sheet, maps automatically
    fbytes_8 = _make_lingga_cumulative_wb(include_arg_singkep=True)
    parsed_8 = parse_lingga_cumulative_multisheet(
        fbytes_8, "pos hujan_8.xlsx", lingga_stations, {}, filter_mode="ALL"
    )
    assert len(parsed_8["recognized_stations"]) == 8
    assert "21040101B" in parsed_8["recognized_stations"]
    assert parsed_8["missing_master_stations"] == []


# ==============================================================================
# 3. PERIOD SLICING, UNEVEN END DATES & WITHIN-SHEET DEDUPLICATION
# ==============================================================================
def test_lingga_cumulative_period_slicing_uneven_end_dates_and_within_sheet_dedup():
    fbytes = _make_lingga_cumulative_wb(add_within_sheet_dup=True)
    lingga_stations = get_regency_stations("LINGGA")

    # A. Explicit date-range slice for Dasarian III Des 2096 (2096-12-21..2096-12-31)
    p_dec = parse_lingga_cumulative_multisheet(
        fbytes,
        "pos hujan.xlsx",
        lingga_stations,
        {},
        start_date="2096-12-21",
        end_date="2096-12-31",
    )
    dec_dates = {e["observation_date"] for e in p_dec["entries"]}
    assert dec_dates == {"2096-12-30", "2096-12-31"}
    assert len(p_dec["entries"]) == 14  # 7 stations x 2 dates (Dec 30 & Dec 31)
    assert p_dec["out_of_range_count"] > 0

    # B. Dasarian I Jan 2097 slice (2097-01-01..2097-01-10) -> uneven end dates!
    #    - Resun: 0 rows (ended 2096-12-31 — MUST NOT fabricate missing rows!)
    #    - Dinas Pertanian, Bukit Langkap, Duara, Sungai Buluh: 1 row each (2097-01-01)
    #    - Raya, Stamet Dabo: 2 rows each (2097-01-01, 2097-01-02)
    #    Total = 0 + 4 + 4 = 8 entries
    p_jan = parse_lingga_cumulative_multisheet(
        fbytes,
        "pos hujan.xlsx",
        lingga_stations,
        {},
        year=2097,
        month=1,
        dasarian=1,
        filter_mode="DASARIAN",
    )
    jan_dates = {e["observation_date"] for e in p_jan["entries"]}
    assert jan_dates == {"2097-01-01", "2097-01-02"}
    assert len(p_jan["entries"]) == 8
    by_jan_key = {(e["station_id"], e["observation_date"]): e for e in p_jan["entries"]}
    # Resun not fabricated in Jan 2097
    assert ("21040202A", "2097-01-01") not in by_jan_key
    # Within-sheet duplicate on Stamet Dabo 2097-01-02 kept LAST non-empty value (22.5, not 15.0)
    assert by_jan_key[("21040101A", "2097-01-02")]["rainfall_mm"] == 22.5
    assert len(p_jan["duplicate_warnings"]) == 1
    assert "Stamet Dabo" in p_jan["duplicate_warnings"][0]
    assert "2097-01-02" in p_jan["duplicate_warnings"][0]


# ==============================================================================
# 4. E2E DETECT -> PREVIEW -> COMMIT & IDENTICAL RE-UPLOAD IDEMPOTENCY
# ==============================================================================
def test_lingga_cumulative_commit_and_idempotent_reupload_no_false_diffs():
    test_dates = ["2096-12-30", "2096-12-31", "2097-01-01", "2097-01-02"]
    test_sids = list(EXPECTED_7_LINGGA_MAP.values())
    _cleanup_lingga_test_dates(test_dates, test_sids)

    fbytes = _make_lingga_cumulative_wb()
    try:
        # Step 1: Detect & Preview for 2096-12-30 .. 2097-01-02
        sess = create_detect_batch_session("LINGGA", [("pos hujan.xlsx", fbytes)])
        fid = sess["files"][0]["file_id"]
        assert sess["files"][0]["template_kind"] == "RAW_LINGGA_CUMULATIVE"

        prev = preview_batch_session(
            sess["batch_session_id"],
            [
                {
                    "file_id": fid,
                    "include": True,
                    "start_date": "2096-12-30",
                    "end_date": "2097-01-02",
                    "filter_mode": "RANGE",
                }
            ],
        )
        # 14 rows (Dec 30..31) + 8 rows (Jan 1..2 uneven) = 22 new rows
        assert prev["counts"]["new"] == 22
        assert prev["counts"]["conflict"] == 0
        assert prev["counts"]["invalid"] == 0
        assert prev["counts"]["ttu"] == 4
        assert prev["counts"]["missing"] == 3
        # Calm info notes mention missing 8th station ARG Singkep & 13 ignored sheets
        assert any("ARG Singkep" in n and "7/8" in n for n in prev["info_notes"])
        assert any("13 sheet non-pos" in n for n in prev["info_notes"])

        # Step 2: Commit atomically to MariaDB
        committed = commit_batch_session(
            sess["batch_session_id"],
            confirm_conflicts=False,
            correction_reason="",
            operator="TEST_SPRINT34_LINGGA",
        )
        assert committed["success"] is True
        assert committed["records_added"] == 22
        assert committed["records_updated"] == 0

        # Verify MariaDB persisted canonical TTU & MISSING cleanly
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT station_id, observation_date, rainfall_mm, obs_status, original_symbol
                    FROM cews_rainfall_daily
                    WHERE observation_date IN ('2096-12-30', '2096-12-31', '2097-01-01', '2097-01-02')
                      AND UPPER(station_id) IN (%s,%s,%s,%s,%s,%s,%s)
                    """,
                    tuple(test_sids),
                )
                db_rows = cur.fetchall()
        assert len(db_rows) == 22
        db_map = {(r["station_id"].upper(), str(r["observation_date"])): r for r in db_rows}
        assert db_map[("21040203A", "2096-12-31")]["obs_status"] == "TTU"
        assert float(db_map[("21040203A", "2096-12-31")]["rainfall_mm"]) == 0.0
        assert db_map[("21040203A", "2096-12-31")]["original_symbol"] == "TTU"
        assert db_map[("21040201A", "2096-12-31")]["obs_status"] == "MISSING"
        assert db_map[("21040201A", "2096-12-31")]["rainfall_mm"] is None

        # Step 3: Identical re-upload -> 0 new, 22 identical, 0 conflict (no false overwrites!)
        sess2 = create_detect_batch_session("LINGGA", [("pos hujan.xlsx", fbytes)])
        fid2 = sess2["files"][0]["file_id"]
        prev2 = preview_batch_session(
            sess2["batch_session_id"],
            [
                {
                    "file_id": fid2,
                    "include": True,
                    "start_date": "2096-12-30",
                    "end_date": "2097-01-02",
                    "filter_mode": "RANGE",
                }
            ],
        )
        assert prev2["counts"]["new"] == 0
        assert prev2["counts"]["identical"] == 22
        assert prev2["counts"]["conflict"] == 0
    finally:
        _cleanup_lingga_test_dates(test_dates, test_sids)


# ==============================================================================
# 5. LEGACY LINGGA HORIZONTAL FORMAT BACKWARD COMPATIBILITY
# ==============================================================================
def test_lingga_legacy_horizontal_fallback_preserved():
    legacy_bytes = _make_legacy_lingga_horizontal_wb()
    det = detect_rainfall_template(legacy_bytes, "Lingga_Des2096.xlsx", "LINGGA")
    assert det["status"] == "DETECTED"
    assert det["template_kind"] == "RAW_LINGGA"

    sess = create_detect_batch_session("LINGGA", [("Lingga_Des2096.xlsx", legacy_bytes)])
    fid = sess["files"][0]["file_id"]
    prev = preview_batch_session(
        sess["batch_session_id"],
        [{"file_id": fid, "include": True, "year": 2096, "month": 12, "dasarian": 1}],
    )
    by_key = {(r["station_id"], r["observation_date"]): r for r in prev["preview_rows"]}
    assert by_key[("21040101A", "2096-12-01")]["obs_status"] == "OBSERVED_ZERO"
    assert by_key[("21040203A", "2096-12-01")]["obs_status"] == "TTU"
    assert by_key[("21040201A", "2096-12-01")]["rainfall_mm"] == 12.5
    assert by_key[("21040202A", "2096-12-01")]["obs_status"] == "MISSING"


# ==============================================================================
# 6. FRONTEND STEP-2 GUIDANCE CONTRACT CHECK
# ==============================================================================
def test_rainfall_input_modal_lingga_step2_guidance_contract():
    jsx = (ROOT / "frontend" / "src" / "components" / "RainfallInputModal.jsx").read_text(encoding="utf-8")
    assert "RAW_LINGGA_CUMULATIVE" in jsx
    assert "Spreadsheet kumulatif multi-sheet" in jsx
    assert "Tanggal | Pos Hujan | Curah Hujan (mm)" in jsx
    assert "Verifikasi_Dasarian" in jsx
    assert "Log_Anomali_Harian" in jsx
    assert "8888" in jsx and "TTU" in jsx
    assert "9999" in jsx and "Missing" in jsx
    assert "previewData.info_notes" in jsx
