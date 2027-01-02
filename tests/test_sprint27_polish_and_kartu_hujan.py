"""
Comprehensive Automated Tests for Sprint 2.7:
1. Map font & centering parity (`Arial` / `Liberation Sans` in both `gis_map_renderer.py`
   and `map_generator.py`, `fonts-liberation` in `backend/Dockerfile`, Bintan ArcMap extent).
2. Multi-Region "Kartu Hujan" Manual Daily Input (`GET` & `POST /api/v1/sop/kartu-hujan`):
   - Exact canonical region counts (18, 7, 7, 15, 2, 3, 5, 57) & canonical 57-station order
   - Robust parsing ('-' -> 0.0, 'TTU'/'8888' -> 8888.0, '12,5' -> 12.5, blank skipped,
     negative/invalid rejected)
   - Extreme rainfall > 150 mm auto-alert & strict cleanup of synthetic test rows
3. Strict Official BMKG Kepri Excel styling for `00. Kepulauan Riau HTH KEPRI.xlsx`:
   - 3-row title block, 2-row merged month/day headers (Rows 4-5, JANUARI..DESEMBER over 1..31)
   - Exact 7 locked regional hex fills on `NAMA POS` (`FFFF00`, `92D050`, `ED7D31`, `9BC2E6`,
     `00B0F0`, `FFC000`, `E07CB8`) and `#C6E0B4` on `HTH` column
   - `Arial` font, `HTH`/`KRITERIA`/`KETERANGAN`/`HH` headers, `freeze_panes == "I6"`
4. Strict Official styling for `Pos Hujan Tanjungpinang [Bulan] [Dasarian] [Tahun].xlsx`:
   - 2-row merged header (`A1:A2` `Lokasi Pos`, `B1:AF1` `<BULAN> <TAHUN>`, `B2..AF2` `1..31`,
     `AG1:AG2` `Total`)
   - Yellow `#FFFF00` fill + `Arial` Bold on all 18 Bintan stations, `=SUM(B{r}:AF{r})`,
     `freeze_panes == "B3"`.
"""

from __future__ import annotations

import calendar
import io
import os
from pathlib import Path

import openpyxl
import pytest
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(REPO_ROOT / ".env", override=False)
os.environ.setdefault("CEWS_DB_NAME", "cews_db_migration_test")

from backend.database import get_db
from backend.sop_export_service import (
    BINTAN_18_STATION_IDS,
    export_hth_pusat_excel,
    export_pos_hujan_bintan_excel,
    get_kartu_hujan_form_data,
    parse_kartu_hujan_raw_value,
    save_kartu_hujan_entries,
)
from backend.station_order import CANONICAL_STATION_ORDER, get_canonical_rank


def _rgb6(cell) -> str:
    """Extract uppercase 6-char hex RGB from an openpyxl cell fill."""
    fg = getattr(cell.fill, "fgColor", None)
    rgb = str(getattr(fg, "rgb", "") or "").upper()
    if len(rgb) == 8:
        return rgb[2:]
    return rgb


# ==============================================================================
# 1. MAP FONT PARITY & BINTAN CENTERING EXTENT
# ==============================================================================

def test_map_font_parity_dockerfile_and_bintan_extent():
    import matplotlib
    import backend.gis_map_renderer as gis_rend
    import backend.map_generator as warn_gen

    # Both modules must configure Arial -> Liberation Sans priority
    sans = list(matplotlib.rcParams["font.sans-serif"])
    assert sans[0] == "Arial"
    assert "Liberation Sans" in sans[:3]

    gis_src = (REPO_ROOT / "backend" / "gis_map_renderer.py").read_text(encoding="utf-8")
    warn_src = (REPO_ROOT / "backend" / "map_generator.py").read_text(encoding="utf-8")
    assert '"Arial", "Liberation Sans"' in gis_src
    assert '"Arial", "Liberation Sans"' in warn_src

    # Verify Liberation Sans is prioritized before DejaVu Sans in map_generator TrueType loader
    assert warn_src.index("LiberationSans-Bold.ttf") < warn_src.index("DejaVuSans-Bold.ttf")

    # Verify Bintan ArcMap extent ensures left & top breathing room (zero border clipping)
    assert "xlim = (104.195, 104.930)" in gis_src
    assert "ylim = (0.575, 1.335)" in gis_src

    # Verify Linux Docker image installs fonts-liberation for metric-identical Arial rendering
    dockerfile_src = (REPO_ROOT / "backend" / "Dockerfile").read_text(encoding="utf-8")
    assert "fonts-liberation" in dockerfile_src


# ==============================================================================
# 2. MULTI-REGION "KARTU HUJAN" BACKEND & FRONTEND WIRING
# ==============================================================================

def test_kartu_hujan_parser_and_region_counts():
    assert parse_kartu_hujan_raw_value("") is None
    assert parse_kartu_hujan_raw_value("   ") is None
    assert parse_kartu_hujan_raw_value(None) is None
    assert parse_kartu_hujan_raw_value("-") == (0.0, "OBSERVED_ZERO", "-")
    assert parse_kartu_hujan_raw_value("0") == (0.0, "TTU", "TTU")
    assert parse_kartu_hujan_raw_value("TTU") == (0.0, "TTU", "TTU")
    assert parse_kartu_hujan_raw_value("ttu") == (0.0, "TTU", "TTU")
    assert parse_kartu_hujan_raw_value("8888") == (0.0, "TTU", "TTU")
    assert parse_kartu_hujan_raw_value("9999") == (None, "MISSING", "9999")
    assert parse_kartu_hujan_raw_value("12,5") == (12.5, "OBSERVED_VALID", "12.5")
    assert parse_kartu_hujan_raw_value("42.75") == (42.75, "OBSERVED_VALID", "42.75")

    with pytest.raises(ValueError):
        parse_kartu_hujan_raw_value("-3.2")
    with pytest.raises(ValueError):
        parse_kartu_hujan_raw_value("hujan")
    with pytest.raises(ValueError):
        parse_kartu_hujan_raw_value("99999")

    expected_counts = {
        "BINTAN": 18,
        "KARIMUN": 7,
        "LINGGA": 7,
        "NATUNA": 15,
        "BATAM": 2,
        "ANAMBAS": 3,
        "ARG": 5,
        "ALL": 57,
    }
    for reg_key, exp_cnt in expected_counts.items():
        data = get_kartu_hujan_form_data(target_date_str="2099-07-15", region=reg_key)
        assert data["region"] == reg_key
        assert data["station_count"] == exp_cnt
        assert len(data["stations"]) == exp_cnt
        sids = [s["station_id"] for s in data["stations"]]
        assert [get_canonical_rank(sid) for sid in sids] == sorted(get_canonical_rank(sid) for sid in sids)
        if reg_key == "ALL":
            assert sids == CANONICAL_STATION_ORDER


def test_kartu_hujan_save_roundtrip_extreme_alert_and_cleanup():
    test_date = "2099-07-15"
    try:
        # 1. Invalid entry must fail atomically without writing anything
        with pytest.raises(ValueError):
            save_kartu_hujan_entries(
                test_date,
                [
                    {"station_id": "21720201A", "raw_value": "10.0"},
                    {"station_id": "21010701A", "raw_value": "-5"},
                ],
            )

        # 2. Save mixed valid values: '-', 'TTU', '12,5', blank (skipped), and >150 mm extreme
        res = save_kartu_hujan_entries(
            test_date,
            [
                {"station_id": "21720201A", "raw_value": "-"},
                {"station_id": "21010701A", "raw_value": "TTU"},
                {"station_id": "21011001A", "raw_value": "12,5"},
                {"station_id": "21011002A", "raw_value": "168.4"},
                {"station_id": "21010801A", "raw_value": ""},
            ],
        )
        assert res["success"] is True
        assert res["saved_count"] == 4
        assert res["skipped_blank_count"] == 1
        assert res["extreme_alert"] is True
        assert any(s["station_id"] == "21011002A" for s in res["extreme_stations"])

        # 3. Verify round-trip via GET Kartu Hujan
        loaded = get_kartu_hujan_form_data(target_date_str=test_date, region="BINTAN")
        by_sid = {s["station_id"]: s for s in loaded["stations"]}
        assert by_sid["21720201A"]["raw_value"] == "-"
        assert by_sid["21010701A"]["raw_value"] == "TTU"
        assert by_sid["21011001A"]["raw_value"] == "12.5"
        assert by_sid["21011002A"]["raw_value"] == "168.4"
        assert by_sid["21010801A"]["raw_value"] == ""
        assert loaded["extreme_alert"] is True

        # 4. Verify blank entry on subsequent save does NOT wipe previously saved station
        res2 = save_kartu_hujan_entries(
            test_date,
            [
                {"station_id": "21720201A", "raw_value": ""},
                {"station_id": "21020302A", "raw_value": "5,0"},  # Karimun station
            ],
        )
        assert res2["saved_count"] == 1
        loaded2 = get_kartu_hujan_form_data(target_date_str=test_date, region="ALL")
        by_sid2 = {s["station_id"]: s for s in loaded2["stations"]}
        assert by_sid2["21720201A"]["raw_value"] == "-"
        assert by_sid2["21020302A"]["raw_value"] == "5"
    finally:
        # Strict cleanup so synthetic test date never pollutes MariaDB
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM cews_rainfall_daily WHERE observation_date = %s", (test_date,))
            conn.commit()


def test_kartu_hujan_routes_and_frontend_wiring():
    from backend.main import app

    route_paths = {r.path for r in app.routes}
    assert "/api/v1/sop/kartu-hujan" in route_paths

    kh_comp = REPO_ROOT / "frontend" / "src" / "components" / "KartuHujanForm.jsx"
    kh_modal = REPO_ROOT / "frontend" / "src" / "components" / "KartuHujanModal.jsx"
    dc_src = (REPO_ROOT / "frontend" / "src" / "components" / "DataCenter.jsx").read_text(encoding="utf-8")
    drt_src = (REPO_ROOT / "frontend" / "src" / "components" / "DailyRainfallTable.jsx").read_text(encoding="utf-8")
    sop_ws = (REPO_ROOT / "frontend" / "src" / "components" / "SopVerificationWorkspace.jsx").read_text(encoding="utf-8")
    cfg_src = (REPO_ROOT / "frontend" / "src" / "config.js").read_text(encoding="utf-8")

    assert kh_comp.is_file()
    assert kh_modal.is_file()
    assert "KartuHujanModal" in dc_src
    assert "Kartu Hujan (Input Manual)" in drt_src
    assert "KartuHujanForm" not in sop_ws
    assert "SOP_KARTU_HUJAN" in cfg_src


def test_sprint28_uniform_titles_compact_framing_and_80_kecamatan_parity():
    from collections import Counter
    from backend import gis_map_renderer, gis_raster_engine, map_generator, regional_warning_service

    # 1. Uniform title AND station identity/email font size across ALL map outputs
    gis_src = (REPO_ROOT / "backend" / "gis_map_renderer.py").read_text(encoding="utf-8")
    warn_src = (REPO_ROOT / "backend" / "map_generator.py").read_text(encoding="utf-8")
    assert "fontsize=fs_title_identity" in gis_src
    assert gis_src.count("fontsize=fs_title_identity") >= 9
    assert "font_title_uniform" in warn_src
    assert 'draw_centered(spec["y_top"], spec["text"], font_title_uniform' in warn_src

    # 2. Compact Per-Pulau framing + exact TAMBELAN (42.1%x43.9%) & SUBI/SERASAN (56.1%x54.4%) insets + enlarged KEPRI insets + solid #000000 borders
    assert "anb_xlim, anb_ylim = (105.58, 106.50), (2.62, 3.50)" in gis_src
    assert "ntx_xlim, ntx_ylim = (107.66, 109.18), (2.36, 4.34)" in gis_src
    assert '(\"Kabupaten Anambas\", (\"KEPULAUAN ANAMBAS\",), (105.54, 106.54), (2.64, 3.455)' in gis_src
    assert '("TAMBELAN", (107.350, 107.645), (0.892, 1.140), 0.421, 0.439)' in gis_src
    assert '("SUBI & SERASAN", (108.46, 109.28), (2.42, 3.11), 0.561, 0.544)' in gis_src
    assert 'edgecolor="#000000", linewidth=0.58' in gis_src
    assert 'edgecolor="#000000", linewidth=0.68' in gis_src

    # 3. Canonical 80-kecamatan boundary parity across ALL 4 modules
    expected_counts = {
        "BATAM": 12,
        "BINTAN": 10,
        "KARIMUN": 14,
        "KEPULAUAN ANAMBAS": 10,
        "LINGGA": 13,
        "NATUNA": 17,
        "TANJUNGPINANG": 4,
    }
    rws_list = regional_warning_service.get_canonical_kecamatan_list()
    assert len(rws_list) == 80
    assert dict(Counter(str(k.get("kabkot", "")).upper() for k in rws_list)) == expected_counts

    mg_geoms = map_generator._load_official_kecamatan_geometries()
    assert mg_geoms["count"] == 80
    assert dict(Counter(str(f.get("kabkot", "")).upper() for f in mg_geoms["features"])) == expected_counts

    gis_feats = gis_raster_engine.load_geojson_features("kecamatan")
    assert len(gis_feats) == 80
    assert dict(Counter(str((f.get("properties") or {}).get("KABKOT", "")).upper() for f in gis_feats)) == expected_counts

    rend_geoms = gis_map_renderer._cached_kecamatan_geoms()
    assert len(rend_geoms) == 80
    assert dict(Counter(g["kabkot"] for g in rend_geoms)) == expected_counts


# ==============================================================================
# 3. STRICT OFFICIAL STYLING — `00. Kepulauan Riau HTH KEPRI.xlsx`
# ==============================================================================

def test_hth_pusat_excel_official_styling_and_7_regional_hex_colors():
    xlsx_bytes, fname, _ = export_hth_pusat_excel(2026, 9, 2)
    assert fname == "00. Kepulauan Riau HTH KEPRI.xlsx"

    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=False)
    ws = wb["2026"]

    # Rows 1-3 title block (Arial Bold)
    assert ws["A1"].value == "DATA CURAH HUJAN STASIUN METEOROLOGI DAN POS HUJAN KEPULAUAN RIAU"
    assert ws["A2"].value == "BULAN : JAN - DES 2026"
    assert ws["A3"].value == "PROVINSI KEPULAUAN RIAU"
    assert ws["A1"].font.name == "Arial" and ws["A1"].font.bold is True

    # Freeze panes at I6
    assert ws.freeze_panes == "I6"

    # Merged month headers (Row 4) above 1..days_in_month (Row 5) starting at col 9 (I)
    expected_months = [
        "JANUARI", "FEBRUARI", "MARET", "APRIL", "MEI", "JUNI",
        "JULI", "AGUSTUS", "SEPTEMBER", "OKTOBER", "NOVEMBER", "DESEMBER",
    ]
    merged_strs = {str(r) for r in ws.merged_cells.ranges}
    assert "A4:A5" in merged_strs
    assert "F4:F5" in merged_strs
    assert "G4:H4" in merged_strs

    cur_col = 9
    for m_idx, m_name in enumerate(expected_months, 1):
        dim = calendar.monthrange(2026, m_idx)[1]
        assert ws.cell(row=4, column=cur_col).value == m_name
        assert ws.cell(row=4, column=cur_col).font.name == "Arial"
        assert ws.cell(row=5, column=cur_col).value == 1
        assert ws.cell(row=5, column=cur_col + dim - 1).value == dim
        cur_col += dim

    sum_col = 9 + 365
    assert [ws.cell(row=4, column=sum_col + i).value for i in range(4)] == [
        "HTH", "KRITERIA", "KETERANGAN", "HH"
    ]
    assert _rgb6(ws.cell(row=4, column=sum_col)) == "C6E0B4"

    # Verify exact 7 locked regional hex colors across all 57 data rows (rows 6..62)
    expected_color_blocks = [
        (6, 23, "FFFF00"),   # 18 Bintan & Tanjungpinang
        (24, 30, "92D050"),  # 7 Karimun
        (31, 37, "ED7D31"),  # 7 Lingga
        (38, 52, "9BC2E6"),  # 15 Natuna
        (53, 54, "00B0F0"),  # 2 Kota Batam
        (55, 57, "FFC000"),  # 3 Anambas
        (58, 62, "E07CB8"),  # 5 ARG at bottom
    ]
    for r_start, r_end, exp_hex in expected_color_blocks:
        for r in range(r_start, r_end + 1):
            c_name = ws.cell(row=r, column=6)
            assert _rgb6(c_name) == exp_hex, f"Row {r} ({c_name.value}) expected {exp_hex}, got {_rgb6(c_name)}"
            assert c_name.font.name == "Arial"
            assert c_name.font.bold is True
            # HTH column must be #C6E0B4 on every data row
            c_hth = ws.cell(row=r, column=sum_col)
            assert _rgb6(c_hth) == "C6E0B4"
            assert c_hth.font.name == "Arial"
            assert c_hth.font.bold is True

    wb.close()


# ==============================================================================
# 4. STRICT OFFICIAL STYLING — `Pos Hujan Tanjungpinang ...xlsx`
# ==============================================================================

def test_pos_hujan_bintan_excel_official_styling():
    xlsx_bytes, fname = export_pos_hujan_bintan_excel(2026, 12, 1)
    assert fname == "Pos Hujan Tanjungpinang Desember I 2026.xlsx"

    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=False)
    ws = wb.active

    merged_strs = {str(r) for r in ws.merged_cells.ranges}
    assert "A1:A2" in merged_strs
    assert "B1:AF1" in merged_strs
    assert "AG1:AG2" in merged_strs

    assert ws["A1"].value == "Lokasi Pos"
    assert ws["B1"].value == "DESEMBER 2026"
    assert ws["AG1"].value == "Total"
    assert [ws.cell(row=2, column=1 + d).value for d in range(1, 32)] == list(range(1, 32))
    assert ws["A1"].font.name == "Arial" and ws["A1"].font.bold is True
    assert ws.freeze_panes == "B3"

    # All 18 Bintan stations in rows 3..20 filled with yellow #FFFF00 + =SUM(B{r}:AF{r})
    assert len(BINTAN_18_STATION_IDS) == 18
    for r in range(3, 21):
        c_pos = ws.cell(row=r, column=1)
        assert c_pos.value
        assert _rgb6(c_pos) == "FFFF00"
        assert c_pos.font.name == "Arial" and c_pos.font.bold is True
        c_tot = ws.cell(row=r, column=33)
        assert c_tot.value == f"=SUM(B{r}:AF{r})"
        assert c_tot.font.name == "Arial" and c_tot.font.bold is True

    wb.close()


# ==============================================================================
# 5. SPRINT 2.11 — INSTITUTIONAL UI COPY HYGIENE (OPERASIONAL, GIS & KARTU HUJAN)
# ==============================================================================

def test_sprint211_institutional_ui_copy_hygiene():
    sop_src = (REPO_ROOT / "frontend" / "src" / "components" / "SopVerificationWorkspace.jsx").read_text(encoding="utf-8")
    gis_src = (REPO_ROOT / "frontend" / "src" / "components" / "GisMapGeneratorPanel.jsx").read_text(encoding="utf-8")
    kh_form_src = (REPO_ROOT / "frontend" / "src" / "components" / "KartuHujanForm.jsx").read_text(encoding="utf-8")
    kh_modal_src = (REPO_ROOT / "frontend" / "src" / "components" / "KartuHujanModal.jsx").read_text(encoding="utf-8")
    kamus_src = (REPO_ROOT / "frontend" / "src" / "components" / "KamusPage.jsx").read_text(encoding="utf-8")

    # Operasional workspace clean institutional labels & zero tutorial/dev jargon
    assert "Kelengkapan &amp; Rekap CH" in sop_src
    assert "Pemetaan Otomatis (GIS)" in sop_src
    assert "Ringkasan Curah Hujan Harian Pulau Bintan" in sop_src
    assert "Kelengkapan Data Pos Hujan &amp; Ekspor Laporan Excel" in sop_src
    assert "Verifikasi Prakiraan Curah Hujan &amp; Sifat Hujan" in sop_src
    for forbidden in (
        "Operasional Harian &amp; Dasarian",
        "Rekapitulasi Harian &amp; Dasarian 57 Pos Kanonis",
        "sebagai pemicu",
        "batas kelas presisi",
        "ekspor SKP",
        "1-klik",
        "1-Klik",
    ):
        assert forbidden not in sop_src, f"Forbidden copy found in SopVerificationWorkspace.jsx: {forbidden}"

    # GIS mapping panel clean header & title-only product cards
    assert "<h3>Pemetaan Otomatis (GIS)</h3>" in gis_src
    for title in (
        "CH Harian Bintan",
        "CH Kumulatif Bintan",
        "CH & SH Dasarian",
        "Monitoring HTH",
        "Peta Bulanan (CH/SH/HH/SPI)",
    ):
        assert f"label: '{title}'" in gis_src
    for forbidden in (
        "Pure Python",
        "ArcPy",
        "DEFLATE",
        "18 Pos Manual Bintan",
        "gis-engine-badges",
        "gis-pill-sub",
    ):
        assert forbidden not in gis_src, f"Forbidden copy found in GisMapGeneratorPanel.jsx: {forbidden}"

    # Kartu Hujan form & modal clean institutional copy
    assert "MariaDB" not in kh_form_src
    assert "MariaDB" not in kh_modal_src
    assert "Angka (mm)" in kh_form_src

    # Kamus synchronized with renamed Operasional tab
    assert "Kelengkapan & Rekap CH" in kamus_src
    assert "Operasional Harian & Dasarian" not in kamus_src
    assert "ArcPy" not in kamus_src
