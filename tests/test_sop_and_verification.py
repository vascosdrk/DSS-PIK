"""
Comprehensive Regression & Unit Tests for Sprint 1:
- Canonical 52-station Climate Normals Asset (36 dasarian + 12 monthly, 5 ARG excluded, Teluk Buton 04-2=0 guard)
- BMKG Sifat Hujan 3-class (BN/N/AN) & 7-class GIS classification + ASH/PSH Excel export
- Automated CH Verification (9x9 contingency matrix, strict upper-inclusive boundary fix for 10.5 mm -> Class 2)
- Automated SH Verification (3x3 contingency matrix, all 52 manual stations counted, T32/T33 & 'BN & AN' label)
- SOP Harian/Dasarian Exports:
  * Daily >150.0 mm extreme rainfall alert (SOP H3)
  * 6-region / 57-station completeness & WA Grup reminder (SOP D1/D2)
  * Pos Hujan Tanjungpinang Excel (18 Bintan stations, 0->'-', TTU, =SUM formula)
  * 00. Kepulauan Riau HTH KEPRI.xlsx (57 stations, true ARG kabupaten, 'x' cutoff, official KRITERIA/KETERANGAN)
- FastAPI Route & Frontend Contract Verification
"""

from __future__ import annotations

import io
import os
from datetime import date
from pathlib import Path

import openpyxl
import pytest
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(REPO_ROOT / ".env", override=False)
os.environ.setdefault("CEWS_DB_NAME", "cews_db_migration_test")

from backend.climate_normals_service import (
    classify_ch_bulanan_9class,
    classify_ch_dasarian_9class,
    classify_sh_3class,
    classify_sh_7class,
    compute_sh_metrics,
    export_sifat_hujan_excel,
    get_manual_stations_with_normals,
    get_sifat_hujan_table,
    get_station_normal,
    load_climate_normals_asset,
)
from backend.config import ARG_STATION_IDS
from backend.sop_export_service import (
    BINTAN_18_STATION_IDS,
    classify_hth_pusat,
    compute_hth_as_of_cutoff,
    detect_daily_extreme_alert,
    export_hth_pusat_excel,
    export_pos_hujan_bintan_excel,
    format_sop_daily_cell,
    get_daily_summary,
    get_dasarian_completeness,
    get_hth_pusat_email_meta,
)
from backend.verification_service import (
    compute_ch_verification_from_pairs,
    compute_sh_verification_from_pairs,
    export_verification_excel,
    get_annual_verification_summary,
    get_verification_summary,
)


# ==============================================================================
# 1. CANONICAL CLIMATE NORMALS ASSET INTEGRITY (52 MANUAL + 5 ARG EXCLUDED)
# ==============================================================================

def test_canonical_normals_asset_integrity_and_zero_normal_guard():
    asset = load_climate_normals_asset()
    stations = asset["stations"]
    assert len(stations) == 57

    manual = get_manual_stations_with_normals()
    assert len(manual) == 52

    # Inactive BTH001 Tanjung Riau must NOT be present
    assert "21710502A" not in stations
    assert all(s.get("excel_code") != "BTH001" for s in manual)

    # All 5 ARG stations have is_arg=True, has_normal=False and return (None, None)
    arg_rows = [s for s in stations.values() if s["is_arg"]]
    assert len(arg_rows) == 5
    assert {s["station_id"] for s in arg_rows} == set(ARG_STATION_IDS)
    for arg_sid in ARG_STATION_IDS:
        assert stations[arg_sid]["has_normal"] is False
        assert get_station_normal(arg_sid, 1, 1, "DASARIAN") == (None, None)
        assert get_station_normal(arg_sid, 1, None, "BULANAN") == (None, None)

    # Every manual station has 36 dasarian normals and 12 monthly normals
    expected_dekads = {f"{m:02d}-{d}" for m in range(1, 13) for d in (1, 2, 3)}
    expected_months = {f"{m:02d}" for m in range(1, 13)}
    official_cnt = 0
    derived_cnt = 0
    for st in manual:
        assert set(st["dasarian_normals"].keys()) == expected_dekads
        assert set(st["monthly_normals"].keys()) == expected_months
        if st["monthly_normal_source"] == "OFFICIAL_NORMAL":
            official_cnt += 1
        elif st["monthly_normal_source"] == "DERIVED_FROM_DASARIAN":
            derived_cnt += 1
            for m in range(1, 13):
                expected_sum = round(
                    st["dasarian_normals"][f"{m:02d}-1"]
                    + st["dasarian_normals"][f"{m:02d}-2"]
                    + st["dasarian_normals"][f"{m:02d}-3"],
                    4,
                )
                assert st["monthly_normals"][f"{m:02d}"] == pytest.approx(expected_sum, abs=1e-3)
        else:
            pytest.fail(f"Unexpected monthly_normal_source for {st['station_id']}")

    assert official_cnt == 46
    assert derived_cnt == 6

    # Verify the 6 newer manual stations are mapped cleanly
    for sid in ("21032001A", "21030502A", "21031802A", "21030802A", "21050201A", "21050501A"):
        assert sid in stations
        assert stations[sid]["has_normal"] is True
        assert stations[sid]["monthly_normal_source"] == "DERIVED_FROM_DASARIAN"

    # Zero-normal edge case: Teluk Buton (21030802A) Apr II (04-2) == 0.0 -> division-by-zero safe
    tb_norm, _ = get_station_normal("21030802A", 4, 2, "DASARIAN")
    assert tb_norm == 0.0
    sh_zero = compute_sh_metrics(35.0, tb_norm)
    assert sh_zero["sh_pct"] is None
    assert sh_zero["sh_category"] is None
    assert sh_zero["sh_note"] == "NORMAL_ZERO"


# ==============================================================================
# 2. BMKG SIFAT HUJAN 3-CLASS & 7-CLASS GIS THRESHOLDS
# ==============================================================================

def test_sifat_hujan_3class_and_7class_gis_thresholds():
    # 3-class operational BMKG: <85 BN, 85..115 N, >115 AN
    assert classify_sh_3class(0.0) == "BN"
    assert classify_sh_3class(84.99) == "BN"
    assert classify_sh_3class(85.0) == "N"
    assert classify_sh_3class(100.0) == "N"
    assert classify_sh_3class(115.0) == "N"
    assert classify_sh_3class(115.01) == "AN"
    assert classify_sh_3class(250.0) == "AN"
    assert classify_sh_3class(None) is None

    # 7-class cartographic GIS boundaries
    assert classify_sh_7class(0.0)[0] == 1
    assert classify_sh_7class(30.0)[0] == 1
    assert classify_sh_7class(30.1)[0] == 2
    assert classify_sh_7class(50.0)[0] == 2
    assert classify_sh_7class(50.1)[0] == 3
    assert classify_sh_7class(84.9)[0] == 3
    assert classify_sh_7class(85.0)[0] == 4
    assert classify_sh_7class(115.0)[0] == 4
    assert classify_sh_7class(115.1)[0] == 5
    assert classify_sh_7class(150.0)[0] == 5
    assert classify_sh_7class(150.1)[0] == 6
    assert classify_sh_7class(200.0)[0] == 6
    assert classify_sh_7class(200.1)[0] == 7


# ==============================================================================
# 3. CH VERIFICATION 9x9 MATRIX & CLEAN DECIMAL BOUNDARY FIX
# ==============================================================================

def test_ch_verification_9x9_clean_upper_inclusive_boundaries_and_metrics():
    # Critical legacy Excel bug fix: 10.5 mm MUST map to class 2 (11-20 mm), NOT class 1!
    assert classify_ch_dasarian_9class(0.0)[0] == 1
    assert classify_ch_dasarian_9class(10.0)[0] == 1
    assert classify_ch_dasarian_9class(10.5) == (2, "11-20 mm")
    assert classify_ch_dasarian_9class(20.0)[0] == 2
    assert classify_ch_dasarian_9class(20.1)[0] == 3
    assert classify_ch_dasarian_9class(50.0)[0] == 3
    assert classify_ch_dasarian_9class(75.0)[0] == 4
    assert classify_ch_dasarian_9class(100.0)[0] == 5
    assert classify_ch_dasarian_9class(150.0)[0] == 6
    assert classify_ch_dasarian_9class(200.0)[0] == 7
    assert classify_ch_dasarian_9class(300.0)[0] == 8
    assert classify_ch_dasarian_9class(300.1)[0] == 9

    # Bulanan 9-class boundaries
    assert classify_ch_bulanan_9class(20.0)[0] == 1
    assert classify_ch_bulanan_9class(20.5)[0] == 2
    assert classify_ch_bulanan_9class(500.0)[0] == 8
    assert classify_ch_bulanan_9class(500.5)[0] == 9

    # Synthetic 4-station verification check (2 exact, 1 over-by-1, 1 under-by-2)
    pairs = [
        {"station_id": "S1", "station_name": "Pos 1", "kabupaten": "Kab. Bintan", "forecast_mm": 10.5, "obs_mm": 15.0},  # K2 vs K2 -> dev 0
        {"station_id": "S2", "station_name": "Pos 2", "kabupaten": "Kab. Bintan", "forecast_mm": 60.0, "obs_mm": 70.0},  # K4 vs K4 -> dev 0
        {"station_id": "S3", "station_name": "Pos 3", "kabupaten": "Kab. Karimun", "forecast_mm": 80.0, "obs_mm": 60.0}, # K5 vs K4 -> +1 (over1)
        {"station_id": "S4", "station_name": "Pos 4", "kabupaten": "Kab. Natuna", "forecast_mm": 30.0, "obs_mm": 90.0},  # K3 vs K5 -> -2 (under>=2)
    ]
    res = compute_ch_verification_from_pairs(pairs, resolution="DASARIAN")
    s = res["summary"]
    assert s["n_stations"] == 4
    assert s["sesuai_pct"] == 50.0
    assert s["menyimpang_1_pct"] == 25.0
    assert s["toleransi_1_interval_pct"] == 75.0
    assert s["menyimpang_ge2_pct"] == 25.0
    assert s["overestimate_1_pct"] == 25.0
    assert s["underestimate_1_pct"] == 0.0
    assert s["overestimate_ge2_pct"] == 0.0
    assert s["underestimate_ge2_pct"] == 25.0
    assert res["matrix_freq"][1][1] == 1  # K2-K2 (10.5 mm classified as K2!)
    assert res["matrix_freq"][3][3] == 1  # K4-K4
    assert res["matrix_freq"][4][3] == 1  # K5-K4
    assert res["matrix_freq"][2][4] == 1  # K3-K5
    # MAE = (4.5 + 10.0 + 20.0 + 60.0) / 4 = 23.625 -> 23.62 / 23.63
    assert s["mae"] == pytest.approx(23.63, abs=0.02)
    assert s["rmse"] > 0


# ==============================================================================
# 4. SH VERIFICATION 3x3 MATRIX — ALL 52 STATIONS (NO 18-STATION TRUNCATION)
# ==============================================================================

def test_sh_verification_3x3_all_52_stations_no_truncation_and_t32_t33():
    manual = get_manual_stations_with_normals()
    assert len(manual) == 52

    # Build 52 pairs with normal_mm=100.0 so percentages equal mm directly:
    # 20 exact (BN-BN / N-N / AN-AN), 20 near (BN-N / N-AN), 12 miss (BN-AN / AN-BN)
    pairs = []
    for idx, st in enumerate(manual):
        if idx < 10:
            fc, ob = 50.0, 60.0     # BN-BN (exact)
        elif idx < 15:
            fc, ob = 100.0, 105.0   # N-N (exact)
        elif idx < 20:
            fc, ob = 140.0, 160.0   # AN-AN (exact)
        elif idx < 30:
            fc, ob = 60.0, 100.0    # BN-N (mendekati)
        elif idx < 40:
            fc, ob = 100.0, 140.0   # N-AN (mendekati)
        elif idx < 46:
            fc, ob = 50.0, 150.0    # BN-AN (menyimpang)
        else:
            fc, ob = 150.0, 50.0    # AN-BN (menyimpang)
        pairs.append(
            {
                "station_id": st["station_id"],
                "station_name": st["station_name"],
                "kabupaten": st["kabupaten"],
                "normal_mm": 100.0,
                "forecast_mm": fc,
                "obs_mm": ob,
            }
        )

    res = compute_sh_verification_from_pairs(pairs)
    s = res["summary"]
    assert s["n_stations"] == 52  # Proves ZERO 18-station truncation!
    assert s["sesuai_tepat_count"] == 20
    assert s["mendekati_count"] == 20
    assert s["sesuai_total_count"] == 40
    assert s["menyimpang_count"] == 12
    assert s["sesuai_total_pct"] == pytest.approx(round(40 / 52 * 100, 2), abs=0.01)
    assert s["menyimpang_pct"] == pytest.approx(round(12 / 52 * 100, 2), abs=0.01)
    assert s["sesuai_total_pct"] + s["menyimpang_pct"] == pytest.approx(100.0, abs=0.02)
    assert s["pair_breakdown"]["BN-AN"]["count"] == 6
    assert s["pair_breakdown"]["AN-BN"]["count"] == 6
    assert any(g["label"] == "Menyimpang (BN & AN)" for g in s["group_breakdown"])

    # Also ensure zero-normal station is skipped safely without crashing
    zero_res = compute_sh_verification_from_pairs(
        [{"station_id": "21030802A", "station_name": "Teluk Buton", "kabupaten": "Kab. Natuna",
          "normal_mm": 0.0, "forecast_mm": 40.0, "obs_mm": 20.0}]
    )
    assert zero_res["summary"]["n_stations"] == 0
    assert zero_res["summary"]["skipped_zero_normal_count"] == 1


# ==============================================================================
# 5. SOP D1: POS HUJAN TANJUNGPINANG EXCEL EXPORT (18 BINTAN STATIONS)
# ==============================================================================

def test_sop_pos_hujan_bintan_excel_export_contract():
    # Unit-verify cell formatting helper first
    assert format_sop_daily_cell(0.0, "OBSERVED_ZERO", "0") == "-"
    assert format_sop_daily_cell(0.0, "TTU", "8888") == "TTU"
    assert format_sop_daily_cell(8888.0, "OBSERVED_VALID", "8888") == "TTU"
    assert format_sop_daily_cell(12.4, "OBSERVED_VALID", "12.4") == 12.4
    assert format_sop_daily_cell(None, "MISSING", None) is None

    xlsx_bytes, fname = export_pos_hujan_bintan_excel(2026, 9, 2)
    assert fname == "Pos Hujan Tanjungpinang September II 2026.xlsx"

    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=False)
    ws = wb.active
    assert ws.cell(row=1, column=1).value == "Lokasi Pos"
    assert ws.cell(row=1, column=2).value == "SEPTEMBER 2026"
    assert ws.cell(row=2, column=2).value == 1
    assert ws.cell(row=2, column=32).value == 31
    assert ws.cell(row=1, column=33).value == "Total"

    # Exactly 18 Bintan stations in rows 3..20 with =SUM(B{r}:AF{r}) formula in col AG (33)
    names = [ws.cell(row=r, column=1).value for r in range(3, 21)]
    assert len(names) == len(BINTAN_18_STATION_IDS) == 18
    assert all(bool(n) for n in names)
    assert ws.cell(row=21, column=1).value is None

    for r in range(3, 21):
        assert ws.cell(row=r, column=33).value == f"=SUM(B{r}:AF{r})"
        # Days after dasarian II cutoff (day 21..31 -> cols 22..32) must be blank
        assert ws.cell(row=r, column=22).value is None
    wb.close()


# ==============================================================================
# 6. SOP D4: 00. KEPULAUAN RIAU HTH KEPRI.XLSX (57 STATIONS + ARG KABUPATEN + 'x')
# ==============================================================================

def test_sop_hth_pusat_excel_57_stations_arg_kabupaten_and_x_cutoff():
    # Official KRITERIA & KETERANGAN mapping
    assert classify_hth_pusat(None) == ("x", "Tidak ada data / belum melapor")
    assert classify_hth_pusat(0) == ("H", "Masih ada hujan s.d updating")
    assert classify_hth_pusat(5) == (1, "(1-5 hari) sangat pendek")
    assert classify_hth_pusat(10) == (2, "(6-10 hari) pendek")
    assert classify_hth_pusat(20) == (3, "(11-20 hari) menengah")
    assert classify_hth_pusat(30) == (4, "(21-30 hari) panjang")
    assert classify_hth_pusat(60) == (5, "(31-60 hari) sangat panjang")
    assert classify_hth_pusat(65) == (6, "(>60 Hari) kekeringan ekstrem")

    # Cutoff 'x' rule: zero reports in active dasarian -> None (-> 'x')
    assert compute_hth_as_of_cutoff({date(2026, 9, 5): 0.0}, date(2026, 9, 11), date(2026, 9, 20)) is None
    # Active dasarian reported rain on cutoff -> 0
    assert compute_hth_as_of_cutoff({date(2026, 9, 20): 2.5}, date(2026, 9, 11), date(2026, 9, 20)) == 0
    # Active dasarian dry streak of 4 days
    dry_map = {
        date(2026, 9, 16): 5.0,
        date(2026, 9, 17): 0.0,
        date(2026, 9, 18): 0.5,
        date(2026, 9, 19): 0.0,
        date(2026, 9, 20): 0.0,
    }
    assert compute_hth_as_of_cutoff(dry_map, date(2026, 9, 11), date(2026, 9, 20)) == 4

    # Live Excel generation (57 stations)
    xlsx_bytes, fname, email_meta = export_hth_pusat_excel(2026, 9, 2)
    assert fname == "00. Kepulauan Riau HTH KEPRI.xlsx"
    assert email_meta["to"] == "pdi.piper@gmail.com"
    assert email_meta["subject"] == "Update HTH Kepri DAS II September 2026"

    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=True)
    assert "2026" in wb.sheetnames
    ws = wb["2026"]

    # Official 2-row merged header (Rows 4-5): A..H metadata + 365 daily cols + 4 summary cols
    assert [ws.cell(row=4, column=c).value for c in range(1, 8)] == [
        "NO", "PROPINSI/NOMOR", "PROPINSI", "KABUPATEN", "Kecamatan", "NAMA POS", "KOORDINAT"
    ]
    assert [ws.cell(row=5, column=7).value, ws.cell(row=5, column=8).value] == ["LINTANG", "BUJUR"]
    sum_col = 9 + 365
    assert [ws.cell(row=4, column=sum_col + i).value for i in range(4)] == [
        "HTH", "KRITERIA", "KETERANGAN", "HH"
    ]

    # Exact 57 stations (rows 6..62)
    st_rows = [
        (ws.cell(row=r, column=4).value, ws.cell(row=r, column=6).value, ws.cell(row=r, column=sum_col).value, ws.cell(row=r, column=sum_col + 1).value)
        for r in range(6, 63)
    ]
    assert len(st_rows) == 57
    assert ws.cell(row=63, column=6).value is None

    # Verify all 5 ARG stations have their TRUE kabupaten (fixing legacy 'Anambas' bug!)
    kab_by_name = {name: kab for kab, name, _, _ in st_rows}
    assert kab_by_name["ARG Bintan Timur"] == "Kab. Bintan"
    assert kab_by_name["ARG Tembeling"] == "Kab. Bintan"
    assert kab_by_name["ARG Tanjung Balai Karimun"] == "Kab. Karimun"
    assert kab_by_name["ARG Singkep"] == "Kab. Lingga"
    assert kab_by_name["ARG Pulau Setokok"] == "Kota Batam"
    wb.close()

    # Future year with zero reports must mark all stations 'x'
    future_bytes, _, _ = export_hth_pusat_excel(2098, 1, 1)
    wb_f = openpyxl.load_workbook(io.BytesIO(future_bytes), data_only=True)
    ws_f = wb_f["2098"]
    assert ws_f.cell(row=6, column=9 + 365).value == "x"
    assert ws_f.cell(row=6, column=9 + 366).value == "x"
    wb_f.close()


# ==============================================================================
# 7. SOP H3 DAILY EXTREME ALERT (> 150 mm) & D1/D2 COMPLETENESS + WA REMINDER
# ==============================================================================

def test_sop_daily_extreme_alert_over_150mm_and_completeness_wa_reminder():
    # Exactly 150.0 mm does NOT trigger; > 150.0 mm DOES trigger
    safe = detect_daily_extreme_alert(
        [{"station_id": "21720201A", "station_name": "Stamet RHF", "kabupaten": "Kota Tanjung Pinang", "rainfall_mm": 150.0, "is_bintan": True}]
    )
    assert safe["extreme_alert"] is False
    assert safe["extreme_count"] == 0

    alert = detect_daily_extreme_alert(
        [
            {"station_id": "21720201A", "station_name": "Stamet RHF", "kabupaten": "Kota Tanjung Pinang", "rainfall_mm": 150.1, "is_bintan": True},
            {"station_id": "21030701A", "station_name": "Stamet Ranai", "kabupaten": "Kab. Natuna", "rainfall_mm": 192.4, "is_bintan": False},
            {"station_id": "21010401A", "station_name": "Kawal", "kabupaten": "Kab. Bintan", "rainfall_mm": 40.0, "is_bintan": True},
        ]
    )
    assert alert["extreme_alert"] is True
    assert alert["extreme_count"] == 2
    assert alert["extreme_stations"][0]["station_id"] == "21030701A"
    assert alert["extreme_stations"][1]["station_id"] == "21720201A"
    assert "SOP H3" in alert["extreme_message"]

    # Live daily summary & dasarian completeness
    daily = get_daily_summary("2026-09-15")
    assert daily["bintan_total"] == 18
    assert daily["province_total"] == 57

    comp = get_dasarian_completeness(2026, 9, 2)
    assert comp["total_stations"] == 57
    assert len(comp["regions"]) == 6
    assert comp["arg_breakdown"]["total"] == 5
    assert len(comp["wa_reminder_text"]) > 40
    assert comp["hth_email_meta"]["to"] == "pdi.piper@gmail.com"


# ==============================================================================
# 8. LIVE ASH/PSH & VERIFICATION EXPORTS + API & FRONTEND CONTRACTS
# ==============================================================================

def test_verification_and_sifat_hujan_live_exports_and_frontend_contracts():
    ash = get_sifat_hujan_table(2026, 9, 2, resolution="DASARIAN", source="ANALYSIS")
    assert ash["manual_stations_count"] == 52
    assert ash["arg_excluded_count"] == 5
    assert ash["total_stations"] == 57
    assert len(ash["items"]) == 57
    assert sum(1 for x in ash["items"] if not x["is_arg"]) == 52
    assert sum(1 for x in ash["items"] if x["is_arg"]) == 5
    assert all(x["is_arg"] for x in ash["items"][-5:])

    sh_xlsx, sh_fname = export_sifat_hujan_excel(2026, 9, 2, resolution="DASARIAN", source="ANALYSIS")
    assert sh_fname.endswith(".xlsx")
    wb_sh = openpyxl.load_workbook(io.BytesIO(sh_xlsx))
    assert wb_sh.active.max_row >= 56
    wb_sh.close()

    ver_sum = get_verification_summary(2026, 11, None, resolution="BULANAN")
    assert ver_sum["manual_stations_total"] == 52
    assert len(ver_sum["ch"]["matrix_freq"]) == 9
    assert len(ver_sum["sh"]["matrix_freq"]) == 3

    ver_ann = get_annual_verification_summary(2026, resolution="DASARIAN")
    assert len(ver_ann["periods"]) == 36
    assert len(ver_ann["monthly_averages"]) == 12

    ver_xlsx, ver_fname = export_verification_excel(2026, 11, None, resolution="BULANAN", metric="BOTH")
    assert ver_fname.endswith(".xlsx")
    wb_v = openpyxl.load_workbook(io.BytesIO(ver_xlsx))
    assert set(wb_v.sheetnames) == {"Verifikasi_CH", "Verifikasi_SH", "Rekap_Tahunan"}
    wb_v.close()

    # Verify API routes registered in FastAPI app
    from backend.main import app
    route_paths = {r.path for r in app.routes}
    for ep in (
        "/api/v1/sop/daily-summary",
        "/api/v1/sop/dasarian-completeness",
        "/api/v1/sop/export/pos-hujan-bintan",
        "/api/v1/sop/export/hth-pusat",
        "/api/v1/sop/sifat-hujan",
        "/api/v1/sop/export/sifat-hujan",
        "/api/v1/verification/summary",
        "/api/v1/verification/annual",
        "/api/v1/verification/export",
    ):
        assert ep in route_paths, f"Missing FastAPI route: {ep}"

    # Verify Frontend wiring
    sidebar_src = (REPO_ROOT / "frontend" / "src" / "components" / "Sidebar.jsx").read_text(encoding="utf-8")
    app_src = (REPO_ROOT / "frontend" / "src" / "App.jsx").read_text(encoding="utf-8")
    ws_path = REPO_ROOT / "frontend" / "src" / "components" / "SopVerificationWorkspace.jsx"
    assert "'sop'" in sidebar_src
    assert "SopVerificationWorkspace" in app_src
    assert ws_path.is_file()
