"""
Comprehensive Verification Suite for DSS-PIK Operational Refinement (Tasks 01-07):
- TASK 01: Unified JPG Identity Block Typography (PDKM & PDCHT)
- TASK 02: Kamus Page Actualization (DB-accurate 5 ARG stations + current features)
- TASK 03: WebGIS JSON Output Polygon-Fill-Only Verification (80 official kecamatan)
- TASK 04: SPI Filter Tab Order (Harian | Dasarian | Bulanan) + Calendar-Month Scientific Guardrail
- TASK 05 & 07: UI Copywriting Cleanup & Operational Button Naming Standardization
- TASK 06: Unified Rainfall Input (Kabupaten Bintan + Kota Tanjungpinang) — ALL 10 Scenarios
"""

from __future__ import annotations

import io
import os
from pathlib import Path

import numpy as np
import openpyxl
import pytest
from PIL import Image
from shapely.geometry import shape

os.environ.setdefault("CEWS_DB_NAME", "cews_db_migration_test")

ROOT = Path(__file__).resolve().parent.parent


# ==============================================================================
# HELPER: Synthetic Data_Pos_Hujan Excel Builder for Bintan + Tanjungpinang Tests
# ==============================================================================
def _build_bintan_tpi_workbook(
    station_columns: list[str],
    rows_by_date: dict[str, list],
) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Data_Pos_Hujan"
    ws.append(["REKAP DATA CURAH HUJAN POS HUJAN BINTAN & TANJUNGPINANG"])
    ws.append(["No", "Tanggal"] + station_columns)
    for idx, (d_str, vals) in enumerate(rows_by_date.items(), start=1):
        ws.append([idx, d_str] + vals)
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def _cleanup_synthetic_rainfall(test_dates: list[str], station_ids: list[str]) -> None:
    from backend.database import get_raw_connection

    conn = get_raw_connection()
    try:
        with conn.cursor() as cur:
            d_fmt = ",".join(["%s"] * len(test_dates))
            s_fmt = ",".join(["%s"] * len(station_ids))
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
    finally:
        conn.close()


# ==============================================================================
# TASK 01 — JPG IDENTITY BLOCK TYPOGRAPHY STANDARDIZATION
# ==============================================================================
def test_task01_jpg_identity_typography_pdkm_and_pdcht():
    from backend.map_generator import (
        IDENTITY_BLOCK_CLEAR_BOX,
        IDENTITY_BLOCK_LINES,
        OFFICIAL_CONTACT_LINE1,
        OFFICIAL_CONTACT_LINE2,
        OFFICIAL_STATION_LINE1,
        OFFICIAL_STATION_LINE2,
        OUTPUT_DIR,
        generate_official_warning_map,
    )

    assert len(IDENTITY_BLOCK_LINES) == 4
    texts = [item["text"] for item in IDENTITY_BLOCK_LINES]
    assert texts == [
        OFFICIAL_STATION_LINE1,
        OFFICIAL_STATION_LINE2,
        OFFICIAL_CONTACT_LINE1,
        OFFICIAL_CONTACT_LINE2,
    ]
    assert all(item["bold"] is True for item in IDENTITY_BLOCK_LINES)
    # Clear box must protect BMKG emblem + label (y <= 1028) and outer border (y >= 1141)
    assert IDENTITY_BLOCK_CLEAR_BOX[1] >= 1030
    assert IDENTITY_BLOCK_CLEAR_BOX[3] <= 1139

    for mtype in ("PDKM", "PDCHT"):
        res = generate_official_warning_map(
            map_type=mtype,
            period_title="Dasarian II September 2026",
            period_id="2026-09-das2",
        )
        jpg_path = Path(OUTPUT_DIR) / res["jpg_filename"]
        assert jpg_path.is_file()
        img = Image.open(jpg_path).convert("RGB")
        assert img.size == (1653, 1170)
        arr = np.array(img)
        # Verify BMKG logo band (y=935..1025) still contains non-white pixels (not erased)
        logo_band = arr[935:1028, 250:390, :]
        assert int((logo_band.min(axis=2) < 150).sum()) > 500
        # Verify all 4 identity text rows contain crisp dark text
        for spec in IDENTITY_BLOCK_LINES:
            y0 = spec["y_top"]
            band = arr[y0 : y0 + 22, 70:570, :]
            assert int((band.min(axis=2) < 80).sum()) > 120
        # Verify clean white margin between bottom of email text and outer border (y=1134..1138)
        margin_band = arr[1134:1138, 80:560, :]
        assert float(margin_band.mean()) > 245.0


# ==============================================================================
# TASK 02 — KAMUS PAGE ACTUALIZATION
# ==============================================================================
def test_task02_kamus_actualized_against_live_system():
    kamus = (ROOT / "frontend" / "src" / "components" / "KamusPage.jsx").read_text(encoding="utf-8")
    # Accurate 5 ARG stations from MariaDB (no stale names!)
    for arg_name in (
        "ARG Bintan Timur",
        "ARG Tembeling",
        "ARG Tanjung Balai Karimun",
        "ARG Singkep",
        "ARG Pulau Setokok",
    ):
        assert arg_name in kamus
    assert "ARG Daik Lingga" not in kamus
    assert "ARG Bandara Tambelan" not in kamus

    # Newly added / updated operational features present
    for term_fragment in (
        "Generator Output (Generate PDKM, Generate PDCHT, Generate JSON)",
        "Simpan Hasil & Status Final vs Pratinjau",
        "Mode Peta (Pos Hujan vs Peta Final) & Daftar Status Kecamatan",
        "Output JSON WebGIS (Polygon Fill Only)",
        "Geometri Resmi 80 Kecamatan & Pemetaan 57 Pos",
        "Input Curah Hujan Terpadu (Kabupaten Bintan + Kota Tanjungpinang)",
        "Ringkasan 7 Alur Operasional DSS-PIK",
        "Harian | Dasarian | Bulanan",
    ):
        assert term_fragment in kamus


# ==============================================================================
# TASK 03 — OUTPUT JSON WEBGIS POLYGON-FILL-ONLY VERIFICATION
# ==============================================================================
def test_task03_webgis_json_polygon_fill_only():
    from backend.forecaster_persistence_service import (
        build_webgis_kecamatan_geojson,
        generate_webgis_json_output,
    )

    payloads = [
        generate_webgis_json_output("2026-09-das2", "PDKM")["geojson"],
        generate_webgis_json_output("2026-09-das2", "PDCHT", pdcht_resolution="DASARIAN")["geojson"],
        generate_webgis_json_output("2026-09-das2", "PDCHT", pdcht_resolution="BULANAN")["geojson"],
        build_webgis_kecamatan_geojson("2026-09-das2", "PDCHT"),
    ]

    for gj in payloads:
        assert gj["type"] == "FeatureCollection"
        meta = gj["metadata"]
        assert meta["render_mode"] == "POLYGON_FILL_ONLY"
        assert meta["duplicate_boundary_overlay"] is False
        assert meta["total_kecamatan"] == 80
        feats = gj["features"]
        assert len(feats) == 80

        for f in feats:
            g = f["geometry"]
            assert g["type"] in ("Polygon", "MultiPolygon")
            assert shape(g).is_valid
            p = f["properties"]
            assert p["fill"] is True
            assert p["stroke"] is False
            assert p["weight"] == 0
            assert p["strokeWidth"] == 0
            assert p["strokeOpacity"] == 0
            assert p["stroke-width"] == 0
            assert p["stroke-opacity"] == 0
            assert p["border_overlay"] is False
            assert p["kecamatan_id"]
            assert p["kecamatan_name"]
            assert p["kabkot"]
            assert p["period_id"] == "2026-09-das2"
            assert p["warning_level"] in ("AMAN", "NORMAL", "WASPADA", "SIAGA", "AWAS", "INSUFFICIENT_DATA")
            assert str(p["fillColor"]).startswith("#")


# ==============================================================================
# TASK 04 — SPI TAB ORDER & SCIENTIFIC GUARDRAIL CHECK
# ==============================================================================
def test_task04_spi_tab_order_and_calendar_month_guardrail():
    spi_table = (ROOT / "frontend" / "src" / "components" / "SpiDataTable.jsx").read_text(encoding="utf-8")
    idx_harian = spi_table.index("handleSwitchPeriodType('DAILY')")
    idx_dasarian = spi_table.index("handleSwitchPeriodType('DASARIAN')")
    idx_bulanan = spi_table.index("handleSwitchPeriodType('BULANAN')")
    assert idx_harian < idx_dasarian < idx_bulanan
    assert "SPI Harian" in spi_table[idx_harian:idx_dasarian]
    assert "SPI Dasarian" in spi_table[idx_dasarian:idx_bulanan]
    assert "SPI Bulanan" in spi_table[idx_bulanan:]

    # Operator-approved UI labels for SPI Bulanan (30d / 90d), while backend calculation
    # remains calendar-month accumulation (fit_freq == "monthly", scale codes 1M / 3M)
    assert "30 Hari (30d)" in spi_table
    assert "90 Hari (90d)" in spi_table

    from backend.spi_calculation_service import get_generator_readiness_options
    from backend.spi_calculation_worker import RESOLUTION_CONFIG, format_spi_scale_label

    assert RESOLUTION_CONFIG["BULANAN"]["fit_freq"] == "monthly"
    assert format_spi_scale_label("BULANAN", 30) == "1M"
    assert format_spi_scale_label("BULANAN", 90) == "3M"
    opts = get_generator_readiness_options()
    monthly_prods = [p for p in opts["available_products"] if p["resolution"] == "BULANAN"]
    assert {p["scale_code"] for p in monthly_prods} == {"1M", "3M"}


# ==============================================================================
# TASK 05 & 07 — UI COPY CLEANUP & OPERATIONAL BUTTON NAMING
# ==============================================================================
def test_task05_and_07_ui_button_naming_and_critical_notices_preserved():
    map_jsx = (ROOT / "frontend" / "src" / "components" / "MapLeaflet.jsx").read_text(encoding="utf-8")
    filter_jsx = (ROOT / "frontend" / "src" / "components" / "FilterBar.jsx").read_text(encoding="utf-8")
    kpi_jsx = (ROOT / "frontend" / "src" / "components" / "KpiCards.jsx").read_text(encoding="utf-8")
    dc_jsx = (ROOT / "frontend" / "src" / "components" / "DataCenter.jsx").read_text(encoding="utf-8")
    rf_table_jsx = (ROOT / "frontend" / "src" / "components" / "DailyRainfallTable.jsx").read_text(encoding="utf-8")
    spi_jsx = (ROOT / "frontend" / "src" / "components" / "SpiDataTable.jsx").read_text(encoding="utf-8")
    app_jsx = (ROOT / "frontend" / "src" / "App.jsx").read_text(encoding="utf-8")
    modal_jsx = (ROOT / "frontend" / "src" / "components" / "OfficialMapModal.jsx").read_text(encoding="utf-8")

    # Standardized unambiguous button labels (Title Case since Sprint 2.17–2.19)
    assert "<span>Pos Hujan</span>" in map_jsx
    assert "<span>Peta Final</span>" in map_jsx
    assert "<span>tabel evaluasi</span>" in filter_jsx.lower()
    assert ("Evaluasi 57 Pos Hujan" in kpi_jsx) or ("Ringkasan Status Bahaya" in kpi_jsx)
    assert "<span>Input Data ECMWF</span>" in dc_jsx
    assert "<span>Input Data CH</span>" in rf_table_jsx
    assert "<span>Kelola Data CH</span>" in rf_table_jsx
    assert "<span>Generator SPI</span>" in spi_jsx
    assert "Input Data SPI" not in spi_jsx
    assert "Pos Perhatian Khusus" in app_jsx

    # Critical operational distinctions & notices strictly preserved
    assert "Preview Evaluasi Aktif (Belum Final)" in modal_jsx
    assert "Hasil FINAL Tersimpan" in modal_jsx
    assert "Simpan Hasil" in modal_jsx
    assert "Generate PDKM" in modal_jsx
    assert "Generate PDCHT" in modal_jsx
    assert "Generate JSON" in modal_jsx


# ==============================================================================
# TASK 06 — UNIFIED RAINFALL INPUT: KABUPATEN BINTAN + KOTA TANJUNGPINANG
# ALL 10 OPERATIONAL VALIDATION SCENARIOS
# ==============================================================================
def test_task06_unified_bintan_tanjungpinang_all_10_scenarios():
    from backend.database import get_db
    from backend.rainfall_ingestion_v2 import (
        commit_batch_session,
        create_detect_batch_session,
        get_regencies_metadata,
        get_regency_stations,
        preview_batch_session,
        query_rainfall_records_v2,
    )

    # Scenario 10a: Regency list exposes ONE unified entry for Bintan+Tanjungpinang & keeps other entries intact
    regs = get_regencies_metadata()
    reg_codes = [r["code"] for r in regs]
    assert reg_codes == ["KARIMUN", "LINGGA", "NATUNA", "ANAMBAS", "BATAM", "BINTAN_TANJUNGPINANG", "ARG"]
    assert "BINTAN" not in reg_codes
    assert "TANJUNGPINANG" not in reg_codes

    combined_meta = next(r for r in regs if r["code"] == "BINTAN_TANJUNGPINANG")
    assert combined_meta["label"] == "Kabupaten Bintan + Kota Tanjungpinang"
    assert combined_meta["is_combined"] is True
    assert combined_meta["stations_count"] == 20
    comp_map = {c["code"]: c["stations_count"] for c in combined_meta["component_breakdown"]}
    assert comp_map == {"BINTAN": 16, "TANJUNGPINANG": 4}

    # Backward compatibility for split legacy lookup
    assert len(get_regency_stations("BINTAN")) == 16
    assert len(get_regency_stations("TANJUNGPINANG")) == 4
    assert len(get_regency_stations("BINTAN_TANJUNGPINANG")) == 20

    # Synthetic far-future dates (isolated & cleaned in finally)
    test_dates = ["2099-01-01", "2099-01-02"]
    bintan_sids = ["21010401A", "21010601A"]  # Kawal, Batu 18 Kijang (Kab. Bintan)
    tpi_sids = ["21720201A", "21720401A"]     # Stamet RHF, Dompak (Kota Tanjung Pinang)
    other_sid = "21710401A"                   # Hang Nadim (Kota Batam — must be excluded!)
    all_test_sids = bintan_sids + tpi_sids + [other_sid]

    _cleanup_synthetic_rainfall(test_dates, all_test_sids)
    try:
        # ------------------------------------------------------------------
        # Scenario 1 + 6 + 10b: Valid combined file with Bintan + Tanjungpinang +
        #   1 unknown station column + 1 other-regency (Batam) station column
        # ------------------------------------------------------------------
        wb_combined = _build_bintan_tpi_workbook(
            station_columns=[
                "Kawal",
                "Batu 18 Kijang",
                "RHF Tanjungpinang",
                "Dompak",
                "Hang Nadim",          # Other regency (Batam) -> must NOT enter BINTAN_TANJUNGPINANG
                "Pos Fiktif Unknown",  # Unknown station -> must surface in unmapped_stations & warnings
            ],
            rows_by_date={
                "2099-01-01": [12.5, 0, "TTU", 24.0, 55.0, 99.0],
                "2099-01-02": [0, 8.2, 15.4, 0, 10.0, 42.0],
            },
        )
        det = create_detect_batch_session("BINTAN_TANJUNGPINANG", [("bintan_tpi_combined.xlsx", wb_combined)])
        assert det["regency_code"] == "BINTAN_TANJUNGPINANG"
        assert det["files"][0]["status"] == "DETECTED"
        fid = det["files"][0]["file_id"]

        prev = preview_batch_session(det["batch_session_id"], [{"file_id": fid, "include": True}])
        assert prev["is_combined"] is True
        assert prev["counts"]["new"] == 8  # 4 valid stations * 2 days (Batam + Unknown excluded!)
        assert prev["counts"]["conflict"] == 0
        assert prev["counts"]["identical"] == 0

        # Scenario 6: Unknown station surfaced cleanly, never silently dropped
        unmapped = prev["file_summaries"][0]["unmapped_stations"]
        assert any("Pos Fiktif Unknown" in u["source_name"] for u in unmapped)
        assert any("tidak dikenal" in w.lower() for w in prev["completeness_warnings"])

        # Breakdown preserves separate administrative identities (manual completeness excludes 2 Bintan ARG stations -> 14)
        bd = {b["kabupaten"]: b for b in prev["regency_breakdown"]}
        assert bd["Kab. Bintan"]["recognized_stations_count"] == 2
        assert bd["Kab. Bintan"]["expected_stations_count"] == 14
        assert bd["Kota Tanjung Pinang"]["recognized_stations_count"] == 2
        assert bd["Kota Tanjung Pinang"]["expected_stations_count"] == 4

        # Commit combined batch in ONE transaction
        c_res = commit_batch_session(det["batch_session_id"], operator="QA_TEST")
        assert c_res["success"] is True
        assert c_res["records_added"] == 8
        assert c_res["records_updated"] == 0

        # Scenario 7 + 9: Verify MariaDB records preserve separate Kab. Bintan vs Kota Tanjung Pinang
        # and Batam (Hang Nadim) was NOT written
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT r.station_id, s.kabupaten, r.observation_date, r.rainfall_mm, r.obs_status
                    FROM cews_rainfall_daily r
                    JOIN stations s ON UPPER(s.station_id) = UPPER(r.station_id)
                    WHERE r.observation_date IN ('2099-01-01', '2099-01-02')
                    ORDER BY r.station_id, r.observation_date
                    """
                )
                db_rows = cur.fetchall()
        assert len(db_rows) == 8
        db_kabs = {r["station_id"].upper(): r["kabupaten"] for r in db_rows}
        assert db_kabs["21010401A"] == "Kab. Bintan"
        assert db_kabs["21010601A"] == "Kab. Bintan"
        assert db_kabs["21720201A"] == "Kota Tanjung Pinang"
        assert db_kabs["21720401A"] == "Kota Tanjung Pinang"
        assert other_sid not in db_kabs

        # Scenario 8: Data Center query works for unified AND split regency filters
        rec_combined = query_rainfall_records_v2(
            regency_code="BINTAN_TANJUNGPINANG", start_date="2099-01-01", end_date="2099-01-02"
        )
        assert rec_combined["total"] == 8
        rec_bintan = query_rainfall_records_v2(
            regency_code="BINTAN", start_date="2099-01-01", end_date="2099-01-02"
        )
        assert rec_bintan["total"] == 4
        assert all(i["kabupaten"] == "Kab. Bintan" for i in rec_bintan["items"])
        rec_tpi = query_rainfall_records_v2(
            regency_code="TANJUNGPINANG", start_date="2099-01-01", end_date="2099-01-02"
        )
        assert rec_tpi["total"] == 4
        assert all(i["kabupaten"] == "Kota Tanjung Pinang" for i in rec_tpi["items"])

        # ------------------------------------------------------------------
        # Scenario 2: Re-uploading the EXACT SAME file -> idempotent (0 NEW, 8 IDENTICAL, 0 duplicates)
        # ------------------------------------------------------------------
        det2 = create_detect_batch_session("BINTAN_TANJUNGPINANG", [("bintan_tpi_combined.xlsx", wb_combined)])
        prev2 = preview_batch_session(det2["batch_session_id"], [{"file_id": det2["files"][0]["file_id"], "include": True}])
        assert prev2["counts"]["new"] == 0
        assert prev2["counts"]["conflict"] == 0
        assert prev2["counts"]["identical"] == 8
        with pytest.raises(ValueError, match="Tidak ada data baru"):
            commit_batch_session(det2["batch_session_id"], operator="QA_TEST")

        # ------------------------------------------------------------------
        # Scenario 3: Re-uploading with changed rainfall values -> CONFLICT gate + audited UPDATE
        # ------------------------------------------------------------------
        wb_updated = _build_bintan_tpi_workbook(
            station_columns=["Kawal", "Batu 18 Kijang", "RHF Tanjungpinang", "Dompak"],
            rows_by_date={
                "2099-01-01": [19.5, 0, "TTU", 31.0],  # 2 changed values (1 Bintan + 1 Tanjungpinang)
                "2099-01-02": [0, 8.2, 15.4, 0],
            },
        )
        det3 = create_detect_batch_session("BINTAN_TANJUNGPINANG", [("bintan_tpi_updated.xlsx", wb_updated)])
        prev3 = preview_batch_session(det3["batch_session_id"], [{"file_id": det3["files"][0]["file_id"], "include": True}])
        assert prev3["counts"]["new"] == 0
        assert prev3["counts"]["conflict"] == 2
        assert prev3["counts"]["identical"] == 6

        # Blocked without consent
        with pytest.raises(ValueError, match="konflik"):
            commit_batch_session(det3["batch_session_id"], confirm_conflicts=False, operator="QA_TEST")
        # Blocked with consent but empty reason
        with pytest.raises(ValueError, match="Alasan koreksi wajib"):
            commit_batch_session(det3["batch_session_id"], confirm_conflicts=True, correction_reason="", operator="QA_TEST")
        # Succeeds with explicit consent + reason
        c3 = commit_batch_session(
            det3["batch_session_id"],
            confirm_conflicts=True,
            correction_reason="Koreksi verifikasi pos hujan Bintan & Tanjungpinang",
            operator="QA_TEST",
        )
        assert c3["records_updated"] == 2
        assert c3["records_identical_skipped"] == 6

        # ------------------------------------------------------------------
        # Scenario 4: Incomplete station list (only Bintan stations, 0 Tanjungpinang stations)
        # ------------------------------------------------------------------
        wb_partial = _build_bintan_tpi_workbook(
            station_columns=["Kawal"],
            rows_by_date={"2099-01-01": [19.5]},
        )
        det4 = create_detect_batch_session("BINTAN_TANJUNGPINANG", [("bintan_only.xlsx", wb_partial)])
        prev4 = preview_batch_session(det4["batch_session_id"], [{"file_id": det4["files"][0]["file_id"], "include": True}])
        bd4 = {b["kabupaten"]: b for b in prev4["regency_breakdown"]}
        assert bd4["Kab. Bintan"]["recognized_stations_count"] == 1
        assert bd4["Kota Tanjung Pinang"]["recognized_stations_count"] == 0
        assert any("Kota Tanjung Pinang" in w and "0/4" in w for w in prev4["completeness_warnings"])

        # ------------------------------------------------------------------
        # Scenario 5: Corrupt / invalid non-Excel file handled cleanly
        # ------------------------------------------------------------------
        det5 = create_detect_batch_session("BINTAN_TANJUNGPINANG", [("rusak.xlsx", b"NOT_AN_EXCEL_FILE_12345")])
        assert det5["files"][0]["status"] == "CORRUPT_FILE"
        assert det5["files"][0]["error_reason"]
    finally:
        _cleanup_synthetic_rainfall(test_dates, all_test_sids)
