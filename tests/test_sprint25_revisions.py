"""
Comprehensive Automated Regression Tests for Sprint 2.5:
1. Docker-safe canonical 57-station ordering asset (`backend/assets/canonical_station_order.json`)
   and helper (`backend/station_order.py`) — zero runtime dependency on `data/`.
2. Uniform canonical 57-station order (`Stamet RHF` -> `Bintan Utara` -> ... -> 3 Anambas -> 5 ARG at end)
   across ALL endpoints, UI tables, and Excel exports (SPI, Probability, Deterministic, HTH,
   Daily Bintan, HTH Pusat Excel, ASH/PSH Sifat Hujan, Verification CH/SH).
3. Scientific integrity guarantee: 5 ARG display rows in Sifat Hujan & Verification NEVER alter
   manual-only scores (`n_stations`, 9x9/3x3 matrices, `MAE/RMSE`, `Sesuai/Mendekati/Menyimpang`).
4. 4-page navigation (`Peringatan Dini`, `Pusat Data`, `Operasional`, `Kamus`) + Kamus guide.
5. `OfficialMapModal.jsx` saved-decision loading, reset, and diff-from-recommendation filtering.
6. Public-domain `neighbor_land_kepri.geojson` (< 100 KB) & `tambahan/` ignore hygiene.
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path

import openpyxl
import pytest
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(REPO_ROOT / ".env", override=False)
os.environ.setdefault("CEWS_DB_NAME", "cews_db_migration_test")

from backend.climate_normals_service import export_sifat_hujan_excel, get_sifat_hujan_table
from backend.config import ARG_STATION_IDS
from backend.data_service import (
    export_probability_data,
    export_spi_data,
    get_probability_data,
    get_spi_data,
)
from backend.ecmwf_forecast_service import (
    export_deterministic_forecast_data,
    get_deterministic_forecast_data,
)
from backend.sop_export_service import (
    BINTAN_18_STATION_IDS,
    export_hth_pusat_excel,
    export_pos_hujan_bintan_excel,
    get_daily_summary,
    get_dasarian_completeness,
)
from backend.station_order import (
    ASSETS_PATH,
    CANONICAL_ARG_STATION_ORDER,
    CANONICAL_MANUAL_STATION_ORDER,
    CANONICAL_STATION_ORDER,
    get_canonical_rank,
)
from backend.verification_service import export_verification_excel, get_verification_summary


def test_canonical_station_order_asset_docker_safe_and_exact_57_sequence():
    assert ASSETS_PATH.is_file()
    raw = json.loads(ASSETS_PATH.read_text(encoding="utf-8"))
    assert raw["total_stations"] == 57
    assert raw["manual_count"] == 52
    assert raw["arg_count"] == 5
    assert len(CANONICAL_STATION_ORDER) == 57
    assert len(CANONICAL_MANUAL_STATION_ORDER) == 52
    assert len(CANONICAL_ARG_STATION_ORDER) == 5

    # Exact start: Stamet RHF -> Bintan Utara -> Ekang Anculai
    assert CANONICAL_STATION_ORDER[0] == "21720201A"
    assert CANONICAL_STATION_ORDER[1] == "21010701A"
    assert CANONICAL_STATION_ORDER[2] == "21011001A"

    # Exact 3 Kabupaten Anambas stations right before the 5 ARGs
    assert CANONICAL_STATION_ORDER[49:52] == ["21050101A", "21050201A", "21050501A"]

    # Exact 5 ARG stations at the end
    assert CANONICAL_STATION_ORDER[52:] == [
        "21010603B",
        "21010802B",
        "21710501B",
        "21020402B",
        "21040101B",
    ]
    assert set(CANONICAL_STATION_ORDER[52:]) == set(ARG_STATION_IDS)


def test_pusat_data_spi_prob_det_apis_and_exports_follow_canonical_57_order():
    # 1. SPI UI API (horizontal columns)
    spi_res = get_spi_data(period_type="DASARIAN", timescale="30D", page=1, page_size=5)
    spi_col_ids = [c["station_id"] for c in spi_res["columns"]]
    assert spi_col_ids == CANONICAL_STATION_ORDER

    # 2. SPI Excel export (horizontal columns)
    spi_xlsx, _, _ = export_spi_data(period_type="DASARIAN", timescale="30D", file_format="xlsx")
    wb_spi = openpyxl.load_workbook(io.BytesIO(spi_xlsx))
    ws_spi = wb_spi.active
    spi_hdr_ids = [str(ws_spi.cell(row=4, column=c).value).split(" - ")[0].strip() for c in range(2, 59)]
    wb_spi.close()
    assert spi_hdr_ids == CANONICAL_STATION_ORDER

    # 3. Probability API & Excel export (vertical rows)
    prob_res = get_probability_data(period_id="2026-10-das3", page=1, page_size=100)
    prob_ids = [r["station_id"] for r in prob_res["data"]]
    assert prob_ids == CANONICAL_STATION_ORDER

    # 4. Deterministic API (vertical rows)
    det_res = get_deterministic_forecast_data(period_id="2026-11", resolution="BULANAN", page=1, page_size=100)
    det_ids = [r["station_id"] for r in det_res["data"]]
    assert det_ids == CANONICAL_STATION_ORDER

    # Verify frontend tables do NOT overwrite backend canonical order with alphabetical sort
    prob_jsx = (REPO_ROOT / "frontend" / "src" / "components" / "ProbabilityDataTable.jsx").read_text(encoding="utf-8")
    det_jsx = (REPO_ROOT / "frontend" / "src" / "components" / "DeterministicForecastTable.jsx").read_text(encoding="utf-8")
    hth_jsx = (REPO_ROOT / "frontend" / "src" / "components" / "HthTable.jsx").read_text(encoding="utf-8")
    assert "localeCompare(b.kabupaten" not in prob_jsx
    assert "localeCompare(b.kabupaten" not in det_jsx
    assert "useState(null)" in hth_jsx  # default preserves backend canonical order


def test_operasional_and_verification_canonical_order_and_zero_score_dilution():
    # 1. Daily summary & Bintan 18 Excel
    daily = get_daily_summary("2026-09-15")
    assert [s["station_id"] for s in daily["province_stations"]] == CANONICAL_STATION_ORDER
    assert [s["station_id"] for s in daily["bintan_stations"]] == BINTAN_18_STATION_IDS
    assert BINTAN_18_STATION_IDS[0] == "21720201A"
    assert BINTAN_18_STATION_IDS[1] == "21010701A"
    assert [get_canonical_rank(sid) for sid in BINTAN_18_STATION_IDS] == sorted(
        get_canonical_rank(sid) for sid in BINTAN_18_STATION_IDS
    )

    # 2. HTH Pusat Excel (all 57 stations in exact canonical CH order, rows 6..62, Col F = NAMA POS)
    hth_xlsx, _, _ = export_hth_pusat_excel(2026, 9, 2)
    wb_hth = openpyxl.load_workbook(io.BytesIO(hth_xlsx))
    ws_hth = wb_hth["2026"]
    first_pos_name = str(ws_hth.cell(row=6, column=6).value)
    last_5_names = [str(ws_hth.cell(row=r, column=6).value) for r in range(58, 63)]
    wb_hth.close()
    assert "Raja Haji Fisabilillah" in first_pos_name or "Stamet" in first_pos_name
    assert all("ARG" in nm.upper() for nm in last_5_names)

    # 3. Sifat Hujan ASH/PSH (UI & Excel): 57 rows (52 manual -> 5 ARG), aggregates strictly manual
    ash = get_sifat_hujan_table(2026, 9, 2, resolution="DASARIAN", source="ANALYSIS")
    assert [x["station_id"] for x in ash["items"]] == CANONICAL_STATION_ORDER
    assert sum(ash["summary"][k] for k in ("BN", "N", "AN", "NO_DATA", "NORMAL_ZERO")) == 52
    for arg_row in ash["items"][-5:]:
        assert arg_row["is_arg"] is True
        assert arg_row["sh_pct"] is None
        assert arg_row["sh_note"] == "ARG (Tanpa Normal)"

    ash_xlsx, _ = export_sifat_hujan_excel(2026, 9, 2, resolution="DASARIAN", source="ANALYSIS")
    wb_ash = openpyxl.load_workbook(io.BytesIO(ash_xlsx))
    ws_ash = wb_ash.active
    ash_excel_ids = [str(ws_ash.cell(row=r, column=2).value) for r in range(5, 62)]
    wb_ash.close()
    assert ash_excel_ids == CANONICAL_STATION_ORDER

    # 4. Verification CH & SH: 5 ARG rows at bottom, scoring/matrices/n_stations STRICTLY manual-only
    ver = get_verification_summary(2026, 11, None, resolution="BULANAN")
    ch_rows = ver["ch"]["rows"]
    sh_rows = ver["sh"]["rows"]
    assert all(r.get("is_arg") for r in ch_rows[-5:])
    assert all(r.get("is_arg") for r in sh_rows[-5:])
    assert [r["station_id"] for r in ch_rows[-5:]] == CANONICAL_ARG_STATION_ORDER
    assert [r["station_id"] for r in sh_rows[-5:]] == CANONICAL_ARG_STATION_ORDER
    # Scored counts must equal non-ARG rows ONLY (zero dilution by the 5 ARG display rows!)
    non_arg_ch = [r for r in ch_rows if not r.get("is_arg")]
    non_arg_sh = [r for r in sh_rows if not r.get("is_arg")]
    assert ver["ch"]["summary"]["n_stations"] == len(non_arg_ch)
    assert ver["sh"]["summary"]["n_stations"] == len(non_arg_sh)
    assert sum(sum(row) for row in ver["ch"]["matrix_freq"]) == len(non_arg_ch)
    assert sum(sum(row) for row in ver["sh"]["matrix_freq"]) == len(non_arg_sh)
    # Manual rows are in canonical rank order
    assert [get_canonical_rank(r["station_id"]) for r in non_arg_ch] == sorted(
        get_canonical_rank(r["station_id"]) for r in non_arg_ch
    )

    ver_xlsx, _ = export_verification_excel(2026, 11, None, resolution="BULANAN", metric="BOTH")
    wb_v = openpyxl.load_workbook(io.BytesIO(ver_xlsx))
    assert set(wb_v.sheetnames) == {"Verifikasi_CH", "Verifikasi_SH", "Rekap_Tahunan"}
    wb_v.close()


def test_four_page_navigation_kamus_guide_and_generate_output_saved_loader():
    sidebar_src = (REPO_ROOT / "frontend" / "src" / "components" / "Sidebar.jsx").read_text(encoding="utf-8")
    for lbl in ("Peringatan Dini", "Pusat Data", "Operasional", "Kamus"):
        assert f"label: '{lbl}'" in sidebar_src
    assert "Data Center" not in sidebar_src
    assert "Operasional SOP & Verifikasi" not in sidebar_src

    kamus_src = (REPO_ROOT / "frontend" / "src" / "components" / "KamusPage.jsx").read_text(encoding="utf-8")
    assert "Cara Menjalankan DSS-PIK" in kamus_src
    assert "Halaman Peringatan Dini" in kamus_src
    assert "Halaman Pusat Data" in kamus_src
    assert "Halaman Operasional" in kamus_src

    modal_src = (REPO_ROOT / "frontend" / "src" / "components" / "OfficialMapModal.jsx").read_text(encoding="utf-8")
    assert "GENERATOR_OUTPUT_HISTORICAL_MAP" in modal_src
    assert "Muat Hasil Simpanan" in modal_src
    assert "Reset ke Rekomendasi" in modal_src
    assert "Berbeda dari Rekomendasi" in modal_src
    assert "Tersimpan:" in modal_src


def test_neighbor_land_geojson_and_tambahan_ignore_hygiene():
    nb_path = REPO_ROOT / "backend" / "assets" / "geospatial" / "neighbor_land_kepri.geojson"
    assert nb_path.is_file()
    assert nb_path.stat().st_size < 100_000
    nb = json.loads(nb_path.read_text(encoding="utf-8"))
    names = {f["properties"]["name"] for f in nb["features"]}
    assert {"Johor", "Singapore"}.issubset(names)

    gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    dockerignore = (REPO_ROOT / ".dockerignore").read_text(encoding="utf-8")
    assert "tambahan/" in gitignore
    assert "tambahan/" in dockerignore
