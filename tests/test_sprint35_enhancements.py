"""
Sprint 3.5 Test Suite — Context-Aware 0/-/8888 Rainfall Rules, Dynamic WIB Year Filters,
Flexible Inspeksi PHK & PIC Buletin Editing (Seed Non-Overwrite), and Logbook Opsi B Initials + Bulk Fill.
"""

from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path
import sys

import openpyxl
import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.database import get_db
from backend.data_service import get_export_availability_metadata
from backend.main import _compute_dynamic_rainfall_years, get_rainfall_columns
from backend.rainfall_ingestion_v2 import (
    get_regency_stations,
    normalize_rainfall_value,
    parse_lingga_cumulative_multisheet,
    preview_manual_input_v2,
)
from backend.rainfall_normalization import (
    CONVENTION_DASH_HTH_ZERO_TTU,
    CONVENTION_ZERO_HTH_8888_TTU,
    detect_rainfall_symbol_convention,
    parse_contextual_rainfall_value,
)
from backend.services.logbook_phase2_service import (
    list_bulletins,
    list_inspections,
    update_bulletin,
    update_inspection,
)
from backend.services.logbook_service import (
    bulk_upsert_logbook_entries,
    ensure_logbook_tables_and_seed,
    get_logbook_matrix,
    get_logbook_meta,
)
from backend.sop_export_service import parse_kartu_hujan_raw_value


def _wb_to_bytes(wb: openpyxl.Workbook) -> bytes:
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ==============================================================================
# 1. CONTEXT-AWARE 0 / - / 8888 / 9999 RAINFALL NORMALIZATION
# ==============================================================================
def test_context_aware_manual_kartu_hujan_and_file_convention_detection():
    # Rule A: Manual / Kartu Hujan (`zero_means_ttu=True`)
    assert parse_contextual_rainfall_value("-", zero_means_ttu=True) == (0.0, "OBSERVED_ZERO", "-")
    assert parse_contextual_rainfall_value("0", zero_means_ttu=True) == (0.0, "TTU", "TTU")
    assert parse_contextual_rainfall_value(0, zero_means_ttu=True) == (0.0, "TTU", "TTU")
    assert parse_contextual_rainfall_value("0.0", zero_means_ttu=True) == (0.0, "TTU", "TTU")
    assert parse_contextual_rainfall_value("TTU", zero_means_ttu=True) == (0.0, "TTU", "TTU")
    assert parse_contextual_rainfall_value(8888, zero_means_ttu=True) == (0.0, "TTU", "TTU")
    assert parse_contextual_rainfall_value(9999, zero_means_ttu=True) == (None, "MISSING", "9999")
    assert parse_contextual_rainfall_value("12.4", zero_means_ttu=True) == (12.4, "OBSERVED_VALID", "12.4")

    # Kartu Hujan parser follows Rule A strictly
    assert parse_kartu_hujan_raw_value("-") == (0.0, "OBSERVED_ZERO", "-")
    assert parse_kartu_hujan_raw_value("0") == (0.0, "TTU", "TTU")
    assert parse_kartu_hujan_raw_value("0.0") == (0.0, "TTU", "TTU")
    assert parse_kartu_hujan_raw_value("8888") == (0.0, "TTU", "TTU")
    assert parse_kartu_hujan_raw_value("9999") == (None, "MISSING", "9999")

    # Manual v2 preview follows Rule A (`-` -> OBSERVED_ZERO, `0` & `8888` -> TTU, `9999` -> MISSING)
    prev_man = preview_manual_input_v2(
        "LINGGA",
        "21040101A",
        [
            {"observation_date": "2095-01-01", "raw_value": "-"},
            {"observation_date": "2095-01-02", "raw_value": "0"},
            {"observation_date": "2095-01-03", "raw_value": "8888"},
            {"observation_date": "2095-01-04", "raw_value": "9999"},
        ],
    )
    by_d = {it["observation_date"]: it for it in prev_man["items"]}
    assert by_d["2095-01-01"]["obs_status"] == "OBSERVED_ZERO"
    assert by_d["2095-01-02"]["obs_status"] == "TTU"
    assert by_d["2095-01-03"]["obs_status"] == "TTU"
    assert by_d["2095-01-04"]["obs_status"] == "MISSING"

    # Rule B: Auto-detection on uploaded datasets
    z_dash, lbl_dash, flags_dash = detect_rainfall_symbol_convention(["-", "0", "5.2", "TTU"])
    assert z_dash is True
    assert lbl_dash == CONVENTION_DASH_HTH_ZERO_TTU
    assert flags_dash["has_dash"] is True

    z_8888, lbl_8888, flags_8888 = detect_rainfall_symbol_convention([0, 0.0, 8888, 12.5, 9999])
    assert z_8888 is False
    assert lbl_8888 == CONVENTION_ZERO_HTH_8888_TTU
    assert flags_8888["has_8888"] is True and flags_8888["has_dash"] is False

    # Lingga cumulative multi-sheet: Case 2 (8888 & 0, no '-') -> 0 = HTH, 8888 = TTU
    lingga_stns = get_regency_stations("LINGGA")
    wb_8888 = openpyxl.Workbook()
    ws1 = wb_8888.active
    ws1.title = "Resun"
    ws1.append(["Tanggal", "Pos Hujan", "Curah Hujan (mm)"])
    ws1.append([datetime(2095, 2, 1), "Resun", 0])
    ws1.append([datetime(2095, 2, 2), "Resun", 8888])
    ws1.append([datetime(2095, 2, 3), "Resun", 9999])
    parsed_8888 = parse_lingga_cumulative_multisheet(
        _wb_to_bytes(wb_8888), "lingga_8888.xlsx", lingga_stns, {}, filter_mode="ALL"
    )
    assert parsed_8888["zero_means_ttu"] is False
    assert parsed_8888["value_convention_label"] == CONVENTION_ZERO_HTH_8888_TTU
    m1 = {e["observation_date"]: e["obs_status"] for e in parsed_8888["entries"]}
    assert m1 == {"2095-02-01": "OBSERVED_ZERO", "2095-02-02": "TTU", "2095-02-03": "MISSING"}

    # Lingga cumulative multi-sheet: Case 1 ('-' & '0') -> '-' = HTH, '0' = TTU
    wb_dash = openpyxl.Workbook()
    ws2 = wb_dash.active
    ws2.title = "Resun"
    ws2.append(["Tanggal", "Pos Hujan", "Curah Hujan (mm)"])
    ws2.append([datetime(2095, 2, 1), "Resun", "-"])
    ws2.append([datetime(2095, 2, 2), "Resun", 0])
    ws2.append([datetime(2095, 2, 3), "Resun", 14.5])
    parsed_dash = parse_lingga_cumulative_multisheet(
        _wb_to_bytes(wb_dash), "lingga_dash.xlsx", lingga_stns, {}, filter_mode="ALL"
    )
    assert parsed_dash["zero_means_ttu"] is True
    assert parsed_dash["value_convention_label"] == CONVENTION_DASH_HTH_ZERO_TTU
    m2 = {e["observation_date"]: e["obs_status"] for e in parsed_dash["entries"]}
    assert m2 == {"2095-02-01": "OBSERVED_ZERO", "2095-02-02": "TTU", "2095-02-03": "OBSERVED_VALID"}

    # Explicit zero_means_ttu override on normalize_rainfall_value
    assert normalize_rainfall_value(0, "LEGACY_STANDARD", zero_means_ttu=True)[:2] == (0.0, "TTU")
    assert normalize_rainfall_value(0, "LEGACY_STANDARD", zero_means_ttu=False)[:2] == (0.0, "OBSERVED_ZERO")


# ==============================================================================
# 2. DYNAMIC CURRENT-YEAR WIB FILTERS (2027+)
# ==============================================================================
def test_dynamic_current_year_wib_present_in_pusat_data_endpoints():
    cur_y_wib, avail_years = _compute_dynamic_rainfall_years()
    assert cur_y_wib >= 2027
    assert cur_y_wib in avail_years
    assert avail_years[0] >= cur_y_wib
    assert avail_years == sorted(avail_years, reverse=True)

    cols_resp = get_rainfall_columns()
    assert cols_resp.current_year_wib >= 2027
    assert cols_resp.current_year_wib in cols_resp.available_years

    avail_meta = get_export_availability_metadata()
    assert avail_meta["current_year_wib"] >= 2027
    assert avail_meta["current_year_wib"] in avail_meta["available_years"]
    assert avail_meta["current_year_wib"] in avail_meta["rainfall"]["available_years"]

    # Verify frontend wibTime helper & DailyRainfallTable no longer cap at 2026
    wib_js = (ROOT / "frontend" / "src" / "utils" / "wibTime.js").read_text(encoding="utf-8")
    assert "Asia/Jakarta" in wib_js and "getCurrentYearWib" in wib_js
    daily_jsx = (ROOT / "frontend" / "src" / "components" / "DailyRainfallTable.jsx").read_text(encoding="utf-8")
    assert "getCurrentYearWib" in daily_jsx
    assert "for (let y = 2026" not in daily_jsx


# ==============================================================================
# 3. FLEXIBLE INSPEKSI PHK & PIC BULETIN EDITING + SEED NON-OVERWRITE PROTECTION
# ==============================================================================
def test_flexible_inspection_and_bulletin_editing_survives_startup_seed():
    ensure_logbook_tables_and_seed()
    meta = get_logbook_meta()
    p_by_short = {p["short_name"]: p["id"] for p in meta["personnel"]}

    # A. Edit seeded Inspeksi PHK (Feb 2027) -> change month, personnel, stations & work items
    insp_list = list_inspections(year=2027)["items"]
    feb_insp = next(i for i in insp_list if i.get("seed_key") == "PHK_2027_RUTIN_02")
    orig_insp = dict(feb_insp)

    # B. Edit seeded PIC Buletin (March 2027) -> reassign PIC API, PIC PPAC, Redaktur 1 & 2
    bul_list = list_bulletins(year=2027)["items"]
    mar_bul = next(b for b in bul_list if b["month"] == 3)
    orig_bul = dict(mar_bul)

    try:
        updated_insp = update_inspection(
            feb_insp["id"],
            {
                "month": 3,
                "assigned_team_text": "Vasco Yehezkiel Sidauruk, Robbi Akbar Anugrah",
                "tim_api_personnel_ids": [p_by_short["Vasco"], p_by_short["Sandi"]],
                "work_items": [
                    {"station": "Dompak", "task": "Penggantian penakar hujan darurat", "done": True},
                    {"station": "Lagoi", "task": "Pemeriksaan obstacle", "done": False},
                ],
                "notes": "Perubahan rute uji Sprint 3.5",
            },
        )
        assert updated_insp["month"] == 3
        assert updated_insp["locations"] == ["Dompak", "Lagoi"]
        assert len(updated_insp["work_items"]) == 2
        assert updated_insp["tim_api_personnel_ids"] == sorted(
            [p_by_short["Vasco"], p_by_short["Sandi"]]
        )

        updated_bul = update_bulletin(
            mar_bul["id"],
            {
                "pic_api_id": p_by_short["Vasco"],
                "pic_ppac_name": "Staf PPAC Pengganti",
                "redaktur_1": "Atikah Rozanah Niri (Plt)",
                "redaktur_2": "Redaktur Pengganti",
                "notes": "Tukar jadwal PIC uji Sprint 3.5",
            },
        )
        assert updated_bul["pic_api_id"] == p_by_short["Vasco"]
        assert updated_bul["pic_api_name"] == "Vasco Yehezkiel Sidauruk"
        assert updated_bul["pic_ppac_name"] == "Staf PPAC Pengganti"
        assert updated_bul["redaktur_1"] == "Atikah Rozanah Niri (Plt)"
        assert updated_bul["redaktur_2"] == "Redaktur Pengganti"
        assert updated_bul["is_customized"] is True

        # Re-run startup seed -> MUST NOT overwrite user edits!
        ensure_logbook_tables_and_seed()

        reloaded_insp = next(
            i for i in list_inspections(year=2027)["items"] if i["id"] == feb_insp["id"]
        )
        assert reloaded_insp["month"] == 3
        assert reloaded_insp["locations"] == ["Dompak", "Lagoi"]
        assert reloaded_insp["assigned_team_text"] == "Vasco Yehezkiel Sidauruk, Robbi Akbar Anugrah"

        reloaded_bul = next(
            b for b in list_bulletins(year=2027)["items"] if b["id"] == mar_bul["id"]
        )
        assert reloaded_bul["pic_api_id"] == p_by_short["Vasco"]
        assert reloaded_bul["pic_ppac_name"] == "Staf PPAC Pengganti"
        assert reloaded_bul["redaktur_2"] == "Redaktur Pengganti"
    finally:
        # Restore original seeded rows cleanly
        update_inspection(
            orig_insp["id"],
            {
                "year": orig_insp["year"],
                "month": orig_insp["month"],
                "inspection_type": orig_insp["inspection_type"],
                "title": orig_insp["title"],
                "scheduled_date": orig_insp["scheduled_date"],
                "completed_date": orig_insp["completed_date"],
                "locations": orig_insp["locations"],
                "work_items": orig_insp["work_items"],
                "assigned_team_text": orig_insp["assigned_team_text"],
                "tim_api_personnel_ids": orig_insp["tim_api_personnel_ids"],
                "chk_surat_tugas": orig_insp["chk_surat_tugas"],
                "chk_laporan_inspeksi": orig_insp["chk_laporan_inspeksi"],
                "status": orig_insp["status"],
                "notes": orig_insp["notes"],
            },
        )
        update_bulletin(
            orig_bul["id"],
            {
                "pic_api_id": orig_bul["pic_api_id"],
                "pic_api_name": orig_bul["pic_api_name"],
                "pic_ppac_name": orig_bul["pic_ppac_name"],
                "redaktur_1": orig_bul["redaktur_1"],
                "redaktur_2": orig_bul["redaktur_2"],
                "notes": orig_bul["notes"],
            },
        )


# ==============================================================================
# 4. OPSI B 2-LETTER INITIALS & BULK FILL BY DATE/DEADLINE
# ==============================================================================
def test_logbook_opsi_b_initials_and_bulk_fill_entries():
    meta = get_logbook_meta()
    expected_initials = {
        "Atikah": "AT",
        "Ade": "AD",
        "Vasco": "VS",
        "Yazid": "YZ",
        "Fauzan": "FZ",
        "Wulung": "WL",
        "Sandi": "SN",
    }
    actual_initials = {p["short_name"]: p["initials"] for p in meta["personnel"]}
    for short_name, code in expected_initials.items():
        assert actual_initials[short_name] == code

    p_by_short = {p["short_name"]: p["id"] for p in meta["personnel"]}
    act_by_code = {a["code"]: a["id"] for a in meta["activities"]}

    test_date = "2094-03-02"  # Isolated far-future date for clean DB test
    target_aids = [act_by_code["HARIAN_01"], act_by_code["DAS_01"], act_by_code["DAS_02"]]

    try:
        # 1. Bulk insert 3 activities on 2094-03-02 with ref_date=2094-03-01 (delta=1 day):
        #    - HARIAN_01 (STRICT DL=H0) -> 0%
        #    - DAS_01 (TIERED H+1=50%) -> 50%
        #    - DAS_02 (STRICT DL=H+2)  -> 100%
        res1 = bulk_upsert_logbook_entries(
            entry_date=test_date,
            activity_ids=target_aids,
            status="SELESAI",
            personnel_ids=[p_by_short["Atikah"], p_by_short["Ade"]],
            reference_date="2094-03-01",
            evidence_note="Uji bulk fill 1",
            overwrite_existing=False,
        )
        assert res1["created_count"] == 3
        assert res1["updated_count"] == 0
        assert res1["skipped_count"] == 0
        by_aid = {e["activity_id"]: e for e in res1["entries"]}
        assert by_aid[act_by_code["HARIAN_01"]]["score_pct"] == 0.0
        assert by_aid[act_by_code["DAS_01"]]["score_pct"] == 50.0
        assert by_aid[act_by_code["DAS_02"]]["score_pct"] == 100.0
        assert by_aid[act_by_code["DAS_02"]]["personnel_initials_cache"] == "AT, AD"

        # Verify /api/logbook/matrix exposes personnel_initials_cache & personnel initials
        mat = get_logbook_matrix(year=2094, month=3)
        mat_p = {p["short_name"]: p["initials"] for p in mat["personnel"]}
        assert mat_p["Vasco"] == "VS"
        mat_entries = {e["activity_id"]: e for e in mat["entries"] if e["entry_date"] == test_date}
        assert mat_entries[act_by_code["DAS_02"]]["personnel_initials_cache"] == "AT, AD"

        # 2. Re-run bulk fill with overwrite_existing=False (plus 1 new activity HARIAN_02)
        res2 = bulk_upsert_logbook_entries(
            entry_date=test_date,
            activity_ids=target_aids + [act_by_code["HARIAN_02"]],
            status="SELESAI",
            personnel_ids=[p_by_short["Vasco"]],
            overwrite_existing=False,
        )
        assert res2["created_count"] == 1
        assert res2["updated_count"] == 0
        assert res2["skipped_count"] == 3
        assert res2["entries"][0]["personnel_initials_cache"] == "VS"

        # 3. Re-run bulk fill with overwrite_existing=True -> updates existing rows
        res3 = bulk_upsert_logbook_entries(
            entry_date=test_date,
            activity_ids=[act_by_code["HARIAN_01"], act_by_code["DAS_01"]],
            status="SELESAI",
            personnel_ids=[p_by_short["Fauzan"], p_by_short["Sandi"]],
            reference_date="2094-03-02",
            overwrite_existing=True,
        )
        assert res3["created_count"] == 0
        assert res3["updated_count"] == 2
        assert res3["skipped_count"] == 0
        by_aid3 = {e["activity_id"]: e for e in res3["entries"]}
        assert by_aid3[act_by_code["HARIAN_01"]]["score_pct"] == 100.0
        assert by_aid3[act_by_code["HARIAN_01"]]["personnel_initials_cache"] == "FZ, SN"
    finally:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM logbook_entries WHERE entry_date = %s", (test_date,))
            conn.commit()
