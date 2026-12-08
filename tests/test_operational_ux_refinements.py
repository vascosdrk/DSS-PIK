"""
Focused Verification Suite — 5 Operational & UX Refinements (Tasks A–E)
Covers:
- TASK A: DailyRainfallTable default page size = 31 (Aug 1 on Page 1) & Nov 30 API completeness
- TASK B: MapLeaflet boundary overlays (Kab/Kota, Kecamatan, ZOM) active & non-interactive in Peta Final mode
- TASK C: Cleaned Pos ARG copy ("Pos ARG", "5 pos ARG", zero tutorial blurbs)
- TASK D: GET /api/v1/system/time schema, BMKG sync + graceful offline server_fallback, Header WIB/UTC clock
- TASK E: GET /api/v1/generator-output/historical-map/{period_id} auto-selecting latest saved FINAL snapshot
          across PDKM/PDCHT & clean empty state for unsaved periods + App.jsx smart default view
"""

import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from typing import Dict, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _asgi_get(
    app,
    path: str,
    query_string: str = "",
    headers: Optional[Dict[str, str]] = None,
) -> Tuple[int, Dict[str, str], bytes]:
    raw_headers = [
        (k.lower().encode("latin-1"), v.encode("latin-1"))
        for k, v in (headers or {}).items()
    ]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": query_string.encode("ascii"),
        "root_path": "",
        "headers": raw_headers,
        "client": ("127.0.0.1", 50001),
        "server": ("testserver", 80),
    }
    status_code = 0
    resp_headers: Dict[str, str] = {}
    body_chunks = []
    done_event = asyncio.Event()
    sent_request = False

    async def receive():
        nonlocal sent_request
        if not sent_request:
            sent_request = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await done_event.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        nonlocal status_code
        if message["type"] == "http.response.start":
            status_code = int(message["status"])
            for k, v in message.get("headers", []):
                resp_headers[k.decode("latin-1").lower()] = v.decode("latin-1")
        elif message["type"] == "http.response.body":
            body_chunks.append(message.get("body", b""))
            if not message.get("more_body", False):
                done_event.set()

    asyncio.run(app(scope, receive, send))
    return status_code, resp_headers, b"".join(body_chunks)


# ==============================================================================
# TASK A — DAILY RAINFALL TABLE PAGINATION (31) & AUG 1 / NOV 30 COMPLETENESS
# ==============================================================================
def test_task_a_daily_rainfall_table_pagination_and_dates():
    from backend.auth import create_session_token
    from backend.main import app

    jsx = (ROOT / "frontend" / "src" / "components" / "DailyRainfallTable.jsx").read_text(encoding="utf-8")
    assert "useState(31)" in jsx
    assert "<option value={31}>31 baris</option>" in jsx

    token = create_session_token("admin")
    hdrs = {"Authorization": f"Bearer {token}"}

    # Default page_size=31 renders all 31 days of August 2026 including 2026-08-01 on Page 1
    st_aug, _, body_aug = _asgi_get(app, "/api/v1/rainfall/daily-table", "year=2026&month=8&page=1", hdrs)
    assert st_aug == 200
    aug = json.loads(body_aug.decode("utf-8"))
    assert aug["meta"]["page_size"] == 31
    assert aug["meta"]["total_pages"] == 1
    aug_dates = [r["date"] for r in aug["data"]]
    assert "2026-08-01" in aug_dates
    assert "2026-08-31" in aug_dates
    assert len(aug_dates) == 31

    # November 2026 returns all 30 dates including 2026-11-30 on Page 1 (no SQL/pivot date drop)
    st_nov, _, body_nov = _asgi_get(app, "/api/v1/rainfall/daily-table", "year=2026&month=11&page=1", hdrs)
    assert st_nov == 200
    nov = json.loads(body_nov.decode("utf-8"))
    assert nov["meta"]["total_records"] == 30
    assert nov["meta"]["total_pages"] == 1
    nov_dates = [r["date"] for r in nov["data"]]
    assert "2026-11-30" in nov_dates
    assert "2026-11-01" in nov_dates


# ==============================================================================
# TASK B — BOUNDARY OVERLAYS ACTIVE IN PETA FINAL MODE
# ==============================================================================
def test_task_b_map_leaflet_boundary_toggles_in_peta_final_mode():
    src = (ROOT / "frontend" / "src" / "components" / "MapLeaflet.jsx").read_text(encoding="utf-8")
    assert "boundaryOverlayPane" in src
    assert "interactive: false" in src
    assert "fillOpacity: 0" in src
    # Boundary toggles block must NOT be gated exclusively behind mapViewMode === 'stations'
    assert "mapViewMode === 'stations' ? (" not in src
    assert "<span>Kab/Kota</span>" in src
    assert "<span>Kecamatan</span>" in src
    assert "<span>Zona Musim (ZOM)</span>" in src


# ==============================================================================
# TASK C — CLEANED POS ARG CARD COPY
# ==============================================================================
def test_task_c_pos_arg_copy_clean_no_tutorial():
    from backend.rainfall_ingestion_v2 import get_regencies_metadata

    regs = get_regencies_metadata()
    arg = next(r for r in regs if r["code"] == "ARG")
    assert arg["label"] == "Pos ARG"
    assert arg["stations_count"] == 5
    assert not arg.get("helper_text")

    modal_src = (ROOT / "frontend" / "src" / "components" / "RainfallInputModal.jsx").read_text(encoding="utf-8")
    assert "pos ARG" in modal_src
    assert "Pos ARG (5 Stasiun Otomatis)" not in modal_src
    assert "Unggah 1–5 file Excel BMKGSoft" not in modal_src
    assert "Agregasi 10-menitan ke harian" not in modal_src


# ==============================================================================
# TASK D — BMKG SYNCED /api/v1/system/time & HEADER LIVE CLOCK
# ==============================================================================
def test_task_d_system_time_endpoint_bmkg_and_offline_fallback(monkeypatch):
    import backend.main as main_mod
    from backend.auth import create_session_token

    # Unauthenticated request must return 401
    st_unauth, _, _ = _asgi_get(main_mod.app, "/api/v1/system/time")
    assert st_unauth == 401

    token = create_session_token("admin")
    hdrs = {"Authorization": f"Bearer {token}"}

    # 1. Offline fallback (BMKG unreachable -> graceful server_fallback, zero errors)
    monkeypatch.setattr(main_mod, "_fetch_bmkg_utc_ms", lambda timeout_sec=2.0: None)
    main_mod._BMKG_TIME_SYNC_CACHE["synced_monotonic"] = 0.0

    st_off, _, body_off = _asgi_get(main_mod.app, "/api/v1/system/time", headers=hdrs)
    assert st_off == 200
    off_data = json.loads(body_off.decode("utf-8"))
    assert off_data["source"] == "server_fallback"
    assert off_data["offset_ms"] == 0
    assert isinstance(off_data["epoch_ms"], int) and off_data["epoch_ms"] > 1_700_000_000_000
    assert off_data["utc_iso"].endswith("+00:00")
    assert off_data["wib_iso"].endswith("+07:00")

    # 2. Online BMKG sync (mocked ntp.bmkg.go.id offset)
    fixed_bmkg_ms = int(datetime(2026, 12, 7, 10, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)
    monkeypatch.setattr(main_mod, "_fetch_bmkg_utc_ms", lambda timeout_sec=2.0: fixed_bmkg_ms)
    main_mod._BMKG_TIME_SYNC_CACHE["synced_monotonic"] = 0.0

    st_on, _, body_on = _asgi_get(main_mod.app, "/api/v1/system/time", headers=hdrs)
    assert st_on == 200
    on_data = json.loads(body_on.decode("utf-8"))
    assert on_data["source"] == "ntp.bmkg.go.id"
    assert isinstance(on_data["offset_ms"], int)
    assert on_data["wib_iso"].endswith("+07:00")
    assert on_data["utc_iso"].endswith("+00:00")

    # Reset cache so later tests aren't pinned to mocked offset
    main_mod._BMKG_TIME_SYNC_CACHE["synced_monotonic"] = 0.0

    # Verify Header.jsx & config.js wire up SYSTEM_TIME with WIB & UTC tabular-nums clock
    cfg_src = (ROOT / "frontend" / "src" / "config.js").read_text(encoding="utf-8")
    hdr_src = (ROOT / "frontend" / "src" / "components" / "Header.jsx").read_text(encoding="utf-8")
    assert "SYSTEM_TIME:" in cfg_src
    assert "/api/v1/system/time" in cfg_src
    assert "API_ENDPOINTS.SYSTEM_TIME" in hdr_src
    assert "ntp.bmkg.go.id" in hdr_src
    assert "tabular-nums" in hdr_src
    assert " WIB" in hdr_src
    assert " UTC" in hdr_src


# ==============================================================================
# TASK E — HISTORICAL MAP AUTO-SELECT LATEST FINAL SNAPSHOT & SMART DEFAULT VIEW
# ==============================================================================
def test_task_e_historical_map_auto_latest_final_and_empty_state():
    from backend.auth import create_session_token
    from backend.database import get_db
    from backend.forecaster_persistence_service import (
        _normalize_80_kecamatan_decisions,
        ensure_forecaster_archive_table,
        get_historical_warning_maps_for_period,
    )
    from backend.main import app

    ensure_forecaster_archive_table()
    test_pid_saved = "2097-12-das1"
    test_pid_empty = "2097-12-das3"

    # Build minimal valid 80-kecamatan JSON decisions payload from official GDB metadata
    _, _, _, dss_initial_map, final_map, _ = _normalize_80_kecamatan_decisions("2026-09-das2", "PDKM")
    rec_json = json.dumps(dss_initial_map)
    fin_json = json.dumps(final_map)

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM cews_forecaster_warning_snapshots WHERE period_id IN (%s, %s)",
                (test_pid_saved, test_pid_empty),
            )
            # Insert PDKM FINAL saved earlier (10:00:00) and PDCHT FINAL saved later (11:30:00)
            cur.execute(
                """
                INSERT INTO cews_forecaster_warning_snapshots
                (archive_uid, period_id, period_label, hazard_type, pdcht_resolution_mode,
                 version_number, snapshot_status, is_active_version,
                 station_statuses_json, forecaster_interventions_json,
                 dss_initial_recommendation_json, final_recommendation_json,
                 saved_by, saved_at)
                VALUES
                ('TEST_UID_PDKM_2097', %s, 'Dasarian I Desember 2097', 'PDKM', 'DASARIAN',
                 1, 'FINAL', 1,
                 %s, '[]', %s, %s, 'TEST_FC', '2097-12-01 10:00:00'),
                ('TEST_UID_PDCHT_2097', %s, 'Dasarian I Desember 2097', 'PDCHT', 'DASARIAN',
                 1, 'FINAL', 1,
                 %s, '[]', %s, %s, 'TEST_FC', '2097-12-01 11:30:00')
                """,
                (test_pid_saved, fin_json, rec_json, fin_json, test_pid_saved, fin_json, rec_json, fin_json),
            )
        conn.commit()

    try:
        token = create_session_token("admin")
        hdrs = {"Authorization": f"Bearer {token}"}

        # 1. Default / AUTO selects the MOST RECENTLY saved FINAL snapshot (PDCHT)
        st_auto, _, body_auto = _asgi_get(
            app, f"/api/v1/generator-output/historical-map/{test_pid_saved}", "hazard_type=AUTO", hdrs
        )
        assert st_auto == 200
        auto_data = json.loads(body_auto.decode("utf-8"))
        assert auto_data["has_saved_maps"] is True
        assert auto_data["latest_hazard"] == "PDCHT"
        assert auto_data["hazard_type"] == "PDCHT"
        assert auto_data["available_hazards"] == ["PDKM", "PDCHT"]
        assert auto_data["geojson"]["type"] == "FeatureCollection"
        assert len(auto_data["geojson"]["features"]) == 80
        assert len(auto_data["kecamatan_list"]) == 80

        # 2. Explicit hazard_type=PDKM preserves targeted hazard selection
        st_pdkm, _, body_pdkm = _asgi_get(
            app, f"/api/v1/generator-output/historical-map/{test_pid_saved}", "hazard_type=PDKM", hdrs
        )
        assert st_pdkm == 200
        pdkm_data = json.loads(body_pdkm.decode("utf-8"))
        assert pdkm_data["hazard_type"] == "PDKM"
        assert pdkm_data["latest_hazard"] == "PDCHT"
        assert len(pdkm_data["kecamatan_list"]) == 80

        # 3. Unsaved period returns clean empty state
        empty_data = get_historical_warning_maps_for_period(test_pid_empty)
        assert empty_data["has_saved_maps"] is False
        assert empty_data["latest_hazard"] is None
        assert empty_data["hazard_type"] is None
        assert empty_data["available_hazards"] == []
        assert empty_data["kecamatan_list"] == []
        assert empty_data["geojson"] is None
        assert empty_data["empty_message"] is not None

        # 4. Verify App.jsx implements smart auto-switch without overriding manual clicks
        app_src = (ROOT / "frontend" / "src" / "App.jsx").read_text(encoding="utf-8")
        assert "applySmartDefault" in app_src
        assert "data.latest_hazard" in app_src
        assert "setActiveHazardTab(latestHz)" in app_src
        assert "setMapViewMode('warning_map')" in app_src
        assert "setMapViewMode('stations')" in app_src
    finally:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM cews_forecaster_warning_snapshots WHERE period_id IN (%s, %s)",
                    (test_pid_saved, test_pid_empty),
                )
            conn.commit()


# ==============================================================================
# TASK 2 & 3 (FOLLOW-UP) — BINTAN 14/14 COMPLETENESS & DATA_POS_HUJAN HELPER COLS
# ==============================================================================
def test_bintan_xlsm_manual_completeness_14_of_14_and_zero_false_unmapped():
    import io
    import openpyxl
    from backend.rainfall_ingestion_v2 import create_detect_batch_session, preview_batch_session

    # 1. Real Entry Data Pos Hujan Bintan.xlsm -> Kab. Bintan 14/14, Kota Tanjung Pinang 4/4, 0 unmapped
    xlsm_path = ROOT / "tambahan" / "baru" / "Entry Data Pos Hujan Bintan.xlsm"
    if xlsm_path.is_file():
        det = create_detect_batch_session("BINTAN_TANJUNGPINANG", [(xlsm_path.name, xlsm_path.read_bytes())])
        fid = det["files"][0]["file_id"]
        prev = preview_batch_session(
            det["batch_session_id"],
            [{"file_id": fid, "include": True, "start_date": "2026-10-01", "end_date": "2026-10-10"}],
        )
        bd = {b["kabupaten"]: b for b in prev["regency_breakdown"]}
        assert bd["Kab. Bintan"]["expected_stations_count"] == 14
        assert bd["Kab. Bintan"]["recognized_stations_count"] == 14
        assert bd["Kab. Bintan"]["missing_stations_count"] == 0
        assert bd["Kota Tanjung Pinang"]["expected_stations_count"] == 4
        assert bd["Kota Tanjung Pinang"]["recognized_stations_count"] == 4
        assert bd["Kota Tanjung Pinang"]["missing_stations_count"] == 0
        assert prev["file_summaries"][0]["unmapped_stations"] == []
        assert prev["completeness_warnings"] == []

    # 2. Synthetic Data_Pos_Hujan with trailing blank cols + Tanggal Sinkron helper col -> 0 unmapped
    def _build_wb(extra_cols, extra_row_vals):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Data_Pos_Hujan"
        wb.create_sheet("Entry")
        wb.create_sheet("Paste GIS")
        wb.create_sheet("Sheet1")
        ws.append(["", "", "", "", "", ""])
        ws.append(["Tanggal Input", "Tanggal", "08_Kawal", "16_Dompak"] + extra_cols)
        ws.append(["2098-11-01", "2098-11-01", 12.0, 5.5] + extra_row_vals)
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    clean_bytes = _build_wb(
        [None, "Unnamed: 21", "   ", "Status"],
        ["Tanggal Sinkron", None, None, "Tanggal Sinkron"],
    )
    det_clean = create_detect_batch_session("BINTAN_TANJUNGPINANG", [("bintan_clean.xlsx", clean_bytes)])
    prev_clean = preview_batch_session(
        det_clean["batch_session_id"],
        [{"file_id": det_clean["files"][0]["file_id"], "include": True}],
    )
    assert prev_clean["file_summaries"][0]["unmapped_stations"] == []

    # 3. Genuine unknown station column MUST STILL trigger unmapped_stations (1 warning)
    unknown_bytes = _build_wb(
        ["18_Pos_Tidak_Dikenal", None, None],
        [4.2, "Tanggal Sinkron", None],
    )
    det_unk = create_detect_batch_session("BINTAN_TANJUNGPINANG", [("bintan_unknown.xlsx", unknown_bytes)])
    prev_unk = preview_batch_session(
        det_unk["batch_session_id"],
        [{"file_id": det_unk["files"][0]["file_id"], "include": True}],
    )
    unmapped = prev_unk["file_summaries"][0]["unmapped_stations"]
    assert len(unmapped) == 1
    assert "18_Pos_Tidak_Dikenal" in unmapped[0]["source_name"]


# ==============================================================================
# TASK 1–3 — ICON-ONLY RAIL SIDEBAR, PDKM ORANGE / PDCHT BLUE & CLEAN HEADER
# ==============================================================================
def test_collapsible_navigation_sidebar_and_leaflet_resize_observer_contract():
    # Unused black logo asset must remain absent
    logo_asset = ROOT / "frontend" / "src" / "assets" / "dss-pik-logo-hitam.png"
    assert not logo_asset.exists()

    sidebar_path = ROOT / "frontend" / "src" / "components" / "Sidebar.jsx"
    assert sidebar_path.is_file()
    sidebar_src = sidebar_path.read_text(encoding="utf-8")
    assert "export const NAV_ITEMS" in sidebar_src
    assert "'dashboard'" in sidebar_src and "Peringatan Dini" in sidebar_src
    assert "'data'" in sidebar_src and "Data Center" in sidebar_src
    assert "'kamus'" in sidebar_src and "Kamus" in sidebar_src
    # Pure icon-only vertical rail: NO visible text labels or footer text inside sidebar
    assert "sidebar-icon-rail" in sidebar_src
    assert "data-tooltip={item.label}" in sidebar_src
    assert "aria-label={item.label}" in sidebar_src
    assert "MENU UTAMA" not in sidebar_src
    assert "BMKG Kepulauan Riau" not in sidebar_src
    assert "sidebar-overlay-drawer" not in sidebar_src
    assert "sidebar-overlay-backdrop" not in sidebar_src
    assert "nav-floating-popover" not in sidebar_src

    header_src = (ROOT / "frontend" / "src" / "components" / "Header.jsx").read_text(encoding="utf-8")
    assert "onToggleSidebar" in header_src
    assert "header-logo-slot" in header_src
    assert "header-logo-trigger" in header_src
    assert "header-brand-trigger" not in header_src
    assert "ChevronDown" not in header_src
    assert "btn-sidebar-toggle" not in header_src
    assert "header-nav-tabs" not in header_src
    # Task 1: PEMBARUAN SISTEM, Waktu Standar BMKG, Cakupan Wilayah, (57 Titik) removed; live clock preserved
    assert "Pembaruan Sistem" not in header_src
    assert "Waktu Standar BMKG" not in header_src
    assert "Cakupan Wilayah" not in header_src
    assert "Titik)" not in header_src
    assert "Kepulauan Riau" in header_src
    assert "API_ENDPOINTS.SYSTEM_TIME" in header_src

    app_src = (ROOT / "frontend" / "src" / "App.jsx").read_text(encoding="utf-8")
    assert "import Sidebar from './components/Sidebar'" in app_src
    assert "useState(true)" in app_src
    assert "dss_pik_sidebar_open" not in app_src
    assert "<Sidebar" in app_src

    kpi_src = (ROOT / "frontend" / "src" / "components" / "KpiCards.jsx").read_text(encoding="utf-8")
    # Task 2: Distinct PDKM (orange #b45309) vs PDCHT (blue #1d4ed8) switcher
    assert "#b45309" in kpi_src
    assert "#1d4ed8" in kpi_src

    map_src = (ROOT / "frontend" / "src" / "components" / "MapLeaflet.jsx").read_text(encoding="utf-8")
    assert "ResizeObserver" in map_src
    assert "invalidateSize" in map_src


def test_ui_ux_generator_aman_table_labels_zoom_responsive_and_popup_contracts():
    modal_src = (ROOT / "frontend" / "src" / "components" / "OfficialMapModal.jsx").read_text(encoding="utf-8")
    assert "Generate AMAN" in modal_src
    assert "Generate Tabel" in modal_src
    assert "Rekomendasi PDKM" in modal_src
    assert "Rekomendasi PDCHT" in modal_src
    assert "Set Semua AMAN" not in modal_src
    assert "Reset Rekomendasi DSS" not in modal_src
    assert "Unduh Tabel (.docx)" in modal_src
    assert "Salin Tabel (untuk Word)" in modal_src
    assert "GENERATOR_OUTPUT_GENERATE_TABLE" in modal_src

    panel_src = (ROOT / "frontend" / "src" / "components" / "SavedKecamatanStatusPanel.jsx").read_text(encoding="utf-8")
    assert "FINAL v{savedSnapshot.version_number}" not in panel_src
    assert "({allKecamatan.length} Kec.)" not in panel_src
    assert "Disimpan oleh" not in panel_src

    filter_src = (ROOT / "frontend" / "src" / "components" / "FilterBar.jsx").read_text(encoding="utf-8")
    assert "Menampilkan <strong>{filteredCount}</strong> dari <strong>{totalCount}</strong> stasiun" not in filter_src

    map_src = (ROOT / "frontend" / "src" / "components" / "MapLeaflet.jsx").read_text(encoding="utf-8")
    assert "L.control.zoom({ position: 'bottomleft' })" in map_src
    assert "final-kec-popup-card" in map_src
    assert "Periode Berlaku" in map_src
    assert "Zona Musim (ZOM)" in map_src
    assert "p.zom_label" in map_src
    assert "Keterangan" in map_src
    assert "Pembaruan:" in map_src
    assert "<strong>Forecaster:</strong>" not in map_src
    assert "<strong>Versi Tersimpan:</strong>" not in map_src

    css_src = (ROOT / "frontend" / "src" / "cobalt-theme.css").read_text(encoding="utf-8")
    assert ".sidebar-icon-rail" in css_src
    assert "--sidebar-rail-width: 64px" in css_src
    assert ".header-logo-slot" in css_src
    assert "border-radius: 11px" in css_src
    assert "#0f2137" in css_src
    assert ".header-logo-trigger" in css_src
    assert ".sidebar-overlay-backdrop" not in css_src
    assert "position: sticky" in css_src
    # Flipped ~42% compact map / ~58% right status panel preserved
    assert "minmax(340px, 42fr) minmax(0, 58fr)" in css_src
    assert "minmax(300px, 42fr) minmax(0, 58fr)" in css_src
    assert ".kabkot-nav-tabs" in css_src
    assert "min-height: 36px" in css_src
    assert "repeat(auto-fit, minmax(160px, 1fr))" in css_src
    assert "overflow-x: clip" in css_src
    assert ".leaflet-bottom.leaflet-left .leaflet-control-zoom" in css_src

