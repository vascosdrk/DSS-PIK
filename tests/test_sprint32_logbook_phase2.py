"""
Sprint 3.2 (Phase 2) Automated Verification Suite — Logbook Summary Analytics,
Pelayanan Data SLA, Additional Activities, 2027 Inspeksi PHK & PIC Buletin Trackers,
DSS-PIK Suggestions Bridge, 35-Row SKP Engine & Multi-Sheet Excel e-Kinerja Export.
"""

from __future__ import annotations

import asyncio
import io
from datetime import date
from types import SimpleNamespace

import openpyxl

from backend.auth import get_current_user
from backend.database import get_db
from backend.main import app
from backend.routers.logbook import (
    BulletinUpdatePayload,
    DataServicePayload,
    ExternalActivityPayload,
    InspectionPayload,
    LogbookEntryUpsertRequest,
    SimpleParafPayload,
    api_create_data_service,
    api_create_external_activity,
    api_create_inspection,
    api_delete_data_service,
    api_delete_external_activity,
    api_delete_inspection,
    api_delete_logbook_entry,
    api_export_logbook_excel,
    api_get_dsspik_suggestions,
    api_get_logbook_dashboard,
    api_get_logbook_meta,
    api_get_logbook_skp,
    api_list_bulletins,
    api_list_data_services,
    api_list_external_activities,
    api_list_inspections,
    api_paraf_data_service,
    api_paraf_external_activity,
    api_paraf_inspection,
    api_sync_bulletin_to_matrix,
    api_update_bulletin,
    api_update_data_service,
    api_update_external_activity,
    api_update_inspection,
    api_upsert_logbook_entry,
)
from backend.services.logbook_phase2_service import compute_data_service_sla
from backend.services.logbook_service import ensure_logbook_tables_and_seed

MOCK_USER = {"username": "klimatkepri", "role": "forecaster"}


# ==============================================================================
# 1. PURE UNIT TEST — PELAYANAN DATA CROSS-MONTH SLA ACCURACY
# ==============================================================================
def test_data_service_sla_cross_month_and_on_time():
    # On-time <= 3 calendar days -> 100%
    assert compute_data_service_sla(date(2027, 1, 10), date(2027, 1, 10)) == (0, 100.0)
    assert compute_data_service_sla(date(2027, 1, 10), date(2027, 1, 13)) == (3, 100.0)

    # Slightly late (4 days) -> (3/4)*100 = 75.0%
    assert compute_data_service_sla(date(2027, 1, 10), date(2027, 1, 14)) == (4, 75.0)

    # CRITICAL cross-month fix: 2027-01-04 -> 2027-02-04 = 31 calendar days -> 9.68% (NOT 100%!)
    dur, score = compute_data_service_sla("2027-01-04", "2027-02-04")
    assert dur == 31
    assert score == 9.68

    # Incomplete (TT is None) -> (None, None)
    assert compute_data_service_sla("2027-01-04", None) == (None, None)


# ==============================================================================
# 2. IDEMPOTENT 2027 SEEDING: INSPEKSI PHK (1+6) & PIC BULETIN (12 MONTHS)
# ==============================================================================
def test_idempotent_2027_inspections_and_bulletins_seeding():
    r1 = ensure_logbook_tables_and_seed()
    r2 = ensure_logbook_tables_and_seed()
    assert r1["inspections_2027_count"] >= 7
    assert r2["inspections_2027_count"] == r1["inspections_2027_count"]
    assert r1["bulletins_2027_count"] == 12
    assert r2["bulletins_2027_count"] == 12

    insp = api_list_inspections(year=2027, inspection_type=None, current_user=MOCK_USER)
    by_seed = {it["seed_key"]: it for it in insp["items"] if it.get("seed_key")}
    assert {
        "PHK_2027_KHUSUS_01",
        "PHK_2027_RUTIN_02",
        "PHK_2027_RUTIN_04",
        "PHK_2027_RUTIN_06",
        "PHK_2027_RUTIN_08",
        "PHK_2027_RUTIN_09",
        "PHK_2027_RUTIN_11",
    }.issubset(by_seed.keys())

    # Special Jan inspection has exact 17 Bintan PHK stations
    khusus = by_seed["PHK_2027_KHUSUS_01"]
    assert khusus["inspection_type"] == "KHUSUS"
    assert len(khusus["locations"]) == 17
    assert len(khusus["work_items"]) == 17
    assert "Bintan Utara" in khusus["locations"]
    assert "Lagoi" in khusus["locations"]

    # 12 Months of PIC Buletin 2027
    bul = api_list_bulletins(year=2027, current_user=MOCK_USER)
    assert len(bul["items"]) == 12
    assert bul["redaktur_1"] == "Atikah Rozanah Niri"
    assert bul["redaktur_2"] == "Hayu Nur Mahron"
    by_month = {b["month"]: b for b in bul["items"]}
    assert by_month[1]["pic_api_name"] == "Yazid Berlianul Abid"
    assert by_month[1]["pic_ppac_name"] == "Robbi Akbar Anugrah"
    assert by_month[6]["pic_api_name"] == "Vasco Yehezkiel Sidauruk"
    assert by_month[12]["pic_api_name"] == "Wulung Sanjaya"
    assert by_month[12]["pic_ppac_name"] == "Arifah Dwi Yuliani"


# ==============================================================================
# 3. FLAT ROUTE REGISTRATION & AUTH GUARD FOR ALL PHASE 2 ENDPOINTS
# ==============================================================================
def test_phase2_routes_flat_on_app_with_auth_guard():
    expected_paths = {
        "/api/logbook/dashboard",
        "/api/logbook/data-services",
        "/api/logbook/data-services/{item_id}",
        "/api/logbook/data-services/{item_id}/paraf",
        "/api/logbook/external-activities",
        "/api/logbook/external-activities/{item_id}",
        "/api/logbook/external-activities/{item_id}/paraf",
        "/api/logbook/inspections",
        "/api/logbook/inspections/{item_id}",
        "/api/logbook/inspections/{item_id}/paraf",
        "/api/logbook/bulletins",
        "/api/logbook/bulletins/{bulletin_id}",
        "/api/logbook/bulletins/{bulletin_id}/sync-matrix",
        "/api/logbook/dsspik-suggestions",
        "/api/logbook/skp",
        "/api/logbook/export-excel",
    }
    # Ensure flat app.routes (every route has .path!)
    route_paths = {r.path for r in app.routes}
    assert expected_paths.issubset(route_paths)

    for route in app.routes:
        if route.path in expected_paths:
            dep_calls = [
                d.call
                for d in getattr(route, "dependant", SimpleNamespace(dependencies=[])).dependencies
            ]
            assert get_current_user in dep_calls, f"Route {route.path} missing auth guard"


# ==============================================================================
# 4. END-TO-END WORKFLOW: CRUD, PARAF, SYNC, DASHBOARD, SKP (×6), EXCEL & SUGGESTIONS
# ==============================================================================
def test_phase2_end_to_end_analytics_skp_and_excel_export():
    meta = api_get_logbook_meta(current_user=MOCK_USER)
    p_by_short = {p["short_name"]: p["id"] for p in meta["personnel"]}
    a_by_code = {a["code"]: a["id"] for a in meta["activities"]}

    created_ds_ids: list[int] = []
    created_ext_ids: list[int] = []
    created_insp_ids: list[int] = []
    created_entry_ids: list[int] = []
    modified_bul_id: int | None = None

    try:
        # 1) Pelayanan Data CRUD + Cross-Month SLA + Paraf (using test year 2028 to isolate from 2027)
        ds_res = api_create_data_service(
            DataServicePayload(
                agency_name="Dinas PUPR Kepulauan Riau (Uji)",
                request_date="2028-01-04",
                data_description="Curah Hujan Harian Bintan 2024–2027",
                completed_date="2028-02-04",
                chk_surat_balasan=True,
                chk_identitas_pemohon=True,
                chk_skm=True,
                chk_logbook_ptsp=False,
                personnel_ids=[p_by_short["Ade"], p_by_short["Vasco"]],
            ),
            current_user=MOCK_USER,
        )
        ds_item = ds_res["item"]
        created_ds_ids.append(ds_item["id"])
        assert ds_item["duration_days"] == 31
        assert ds_item["sla_score_pct"] == 9.68
        assert ds_item["completeness_count"] == 3

        ds_upd = api_update_data_service(
            ds_item["id"],
            DataServicePayload(
                agency_name="Dinas PUPR Kepulauan Riau (Uji)",
                request_date="2028-01-04",
                data_description="Curah Hujan Harian Bintan 2024–2027",
                completed_date="2028-01-06",
                chk_surat_balasan=True,
                chk_identitas_pemohon=True,
                chk_skm=True,
                chk_logbook_ptsp=True,
                personnel_ids=[p_by_short["Ade"]],
            ),
            current_user=MOCK_USER,
        )["item"]
        assert ds_upd["duration_days"] == 2
        assert ds_upd["sla_score_pct"] == 100.0
        assert ds_upd["completeness_count"] == 4

        ds_paraf = api_paraf_data_service(
            ds_item["id"],
            SimpleParafPayload(paraf_status="APPROVED", paraf_by_id=p_by_short["Atikah"]),
            current_user=MOCK_USER,
        )["item"]
        assert ds_paraf["paraf_status"] == "APPROVED"

        # 2) External Activities CRUD + Paraf (Koordinasi, Narasumber, Kompetensi)
        for atype, chk in (
            ("KOORDINASI", {"surat_masuk": True, "surat_tugas": True, "laporan": False}),
            ("NARASUMBER", {"surat_masuk": True, "surat_tugas": True, "identitas_pemohon": True}),
            ("KOMPETENSI", {"arsip_registrasi": True, "materi": True, "laporan": True}),
        ):
            ext = api_create_external_activity(
                ExternalActivityPayload(
                    activity_type=atype,
                    activity_date="2028-01-12",
                    title=f"Uji {atype} 2028",
                    topic="Klimatologi Operasional",
                    organizer="BMKG",
                    checklist=chk,
                    personnel_ids=[p_by_short["Vasco"]],
                ),
                current_user=MOCK_USER,
            )["item"]
            created_ext_ids.append(ext["id"])
            assert ext["activity_type"] == atype
            ext_p = api_paraf_external_activity(
                ext["id"],
                SimpleParafPayload(paraf_status="APPROVED", paraf_by_id=p_by_short["Atikah"]),
                current_user=MOCK_USER,
            )["item"]
            assert ext_p["paraf_status"] == "APPROVED"

        # 3) Ad-hoc Inspeksi PHK CRUD + Work Item update + Paraf (year 2028)
        insp = api_create_inspection(
            InspectionPayload(
                year=2028,
                month=1,
                inspection_type="ADHOC",
                title="Inspeksi Ad-Hoc Uji 2028",
                scheduled_date="2028-01-18",
                locations=["Bintan Utara"],
                work_items=[{"station": "Bintan Utara", "task": "Cek penakar", "done": False}],
                assigned_team_text="Ade Nova Fitrianto",
                tim_api_personnel_ids=[p_by_short["Ade"]],
            ),
            current_user=MOCK_USER,
        )["item"]
        created_insp_ids.append(insp["id"])
        insp_upd = api_update_inspection(
            insp["id"],
            InspectionPayload(
                work_items=[{"station": "Bintan Utara", "task": "Cek penakar", "done": True}],
                completed_date="2028-01-19",
                chk_surat_tugas=True,
                chk_laporan_inspeksi=True,
                status="SELESAI",
            ),
            current_user=MOCK_USER,
        )["item"]
        assert insp_upd["work_done_count"] == 1
        assert insp_upd["status"] == "SELESAI"

        insp_p = api_paraf_inspection(
            insp["id"],
            SimpleParafPayload(paraf_status="APPROVED", paraf_by_id=p_by_short["Atikah"]),
            current_user=MOCK_USER,
        )["item"]
        assert insp_p["paraf_status"] == "APPROVED"

        # 4) Matrix entries in Jan 2028: BUL_02 (Fklim ×6 multiplier) + DAS_07 (KENDALA)
        e_fklim = api_upsert_logbook_entry(
            LogbookEntryUpsertRequest(
                activity_id=a_by_code["BUL_02"],
                entry_date="2028-01-05",
                status="SELESAI",
                personnel_ids=[p_by_short["Ade"], p_by_short["Vasco"]],
            ),
            current_user=MOCK_USER,
        )["entry"]
        created_entry_ids.append(e_fklim["id"])

        e_kendala = api_upsert_logbook_entry(
            LogbookEntryUpsertRequest(
                activity_id=a_by_code["DAS_07"],
                entry_date="2028-01-12",
                status="KENDALA",
                personnel_ids=[p_by_short["Ade"]],
                kendala_category="Jaringan/Server",
                kendala_note="Uji kendala dashboard",
            ),
            current_user=MOCK_USER,
        )["entry"]
        created_entry_ids.append(e_kendala["id"])

        # 5) PIC Buletin 2027 Month 12: 3-stage update + 1-click sync into BUL_10
        buls = api_list_bulletins(year=2027, current_user=MOCK_USER)["items"]
        bul_dec = next(b for b in buls if b["month"] == 12)
        modified_bul_id = bul_dec["id"]
        bul_upd = api_update_bulletin(
            bul_dec["id"],
            BulletinUpdatePayload(
                stage_draft_done=True,
                stage_draft_date="2027-12-14",
                stage_qc_done=True,
                stage_qc_date="2027-12-17",
                stage_dissem_done=True,
                stage_dissem_date="2027-12-20",
                dissem_channels={"wa": True, "email_40": True, "sih3_kepri": True, "web_stamet": True},
            ),
            current_user=MOCK_USER,
        )["item"]
        assert bul_upd["stage_dissem_done"] is True

        sync_res = api_sync_bulletin_to_matrix(bul_dec["id"], current_user=MOCK_USER)
        created_entry_ids.append(sync_res["entry"]["id"])
        assert sync_res["entry"]["score_pct"] == 100.0
        assert len(sync_res["entry"]["personnel_ids"]) == 7
        assert sync_res["bulletin"]["synced_entry_id"] == sync_res["entry"]["id"]

        # 6) Dashboard Summary Analytics (Jan 2028)
        dash = api_get_logbook_dashboard(year=2028, month=1, current_user=MOCK_USER)
        assert dash["kpis"]["month_entries_total"] == 2
        assert dash["kpis"]["month_kendala_count"] == 1
        # Quarter 1 KPI avg combines DAS_07 KENDALA (0.0) + Pelayanan Data SLA (100.0) -> 50.0%
        assert dash["kpis"]["quarter_kpi_avg_pct"] == 50.0
        assert len(dash["monthly_trend"]) == 12
        assert dash["monthly_trend"][0]["total"] == 2
        assert len(dash["kendala_list"]) == 1
        assert dash["kendala_list"][0]["kendala_category"] == "Jaringan/Server"

        # 7) SKP 35-Row Aggregation (2028): verify BUL_02 ×6 multiplier & Tambahan counts
        skp = api_get_logbook_skp(year=2028, personnel_id="ALL", current_user=MOCK_USER)
        assert skp["row_count"] == 35
        skp_by_code = {r["code"]: r for r in skp["rows"]}
        assert skp_by_code["BUL_02"]["months"]["1"] == 6
        assert skp_by_code["BUL_02"]["tw1"] == 6
        assert skp_by_code["BUL_02"]["thn"] == 6
        assert skp_by_code["TAMB_01"]["thn"] == 1  # Pelayanan Data
        assert skp_by_code["TAMB_02"]["thn"] == 1  # Koordinasi
        assert skp_by_code["TAMB_03"]["thn"] == 1  # Narasumber
        assert skp_by_code["TAMB_04"]["thn"] == 1  # Inspeksi PHK SELESAI
        assert skp_by_code["TAMB_05"]["thn"] == 1  # Kompetensi

        # 8) Multi-Sheet Excel e-Kinerja Export (parseable by openpyxl with all 10 sheets)
        resp = api_export_logbook_excel(year=2028, month=1, current_user=MOCK_USER)
        assert "Logbook_SKP_BMKG_Kepri_2028_01.xlsx" in resp.headers.get("Content-Disposition", "")

        async def _read_stream(stream_resp) -> bytes:
            chunks = []
            async for chunk in stream_resp.body_iterator:
                chunks.append(chunk)
            return b"".join(chunks)

        xlsx_bytes = asyncio.run(_read_stream(resp))
        wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
        expected_sheets = {
            "RINGKASAN",
            "LOGBOOK_MATRIKS",
            "PELAYANAN_DATA",
            "KOORDINASI",
            "NARASUMBER",
            "INSPEKSI_PHK",
            "BULETIN_2027",
            "KOMPETENSI",
            "JADWAL_DINAS",
            "REKAP_SKP",
        }
        assert set(wb.sheetnames) == expected_sheets
        wb.close()

        # 9) Read-only DSS-PIK Suggestions Bridge
        sugs = api_get_dsspik_suggestions(date="2027-01-01", current_user=MOCK_USER)
        assert sugs["date"] == "2027-01-01"
        assert isinstance(sugs["suggestions"], list)

    finally:
        # Clean up all temporary test records so seeded 2027 data remains spotless
        for eid in created_entry_ids:
            try:
                api_delete_logbook_entry(eid, current_user=MOCK_USER)
            except Exception:
                pass
        for did in created_ds_ids:
            try:
                api_delete_data_service(did, current_user=MOCK_USER)
            except Exception:
                pass
        for xid in created_ext_ids:
            try:
                api_delete_external_activity(xid, current_user=MOCK_USER)
            except Exception:
                pass
        for iid in created_insp_ids:
            try:
                api_delete_inspection(iid, current_user=MOCK_USER)
            except Exception:
                pass
        if modified_bul_id is not None:
            with get_db() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE logbook_bulletins
                        SET stage_draft_done = FALSE, stage_draft_date = NULL,
                            stage_qc_done = FALSE, stage_qc_date = NULL,
                            stage_dissem_done = FALSE, stage_dissem_date = NULL,
                            dissem_channels_json = '{"wa": false, "email_40": false, "sih3_kepri": false, "web_stamet": false}',
                            synced_entry_id = NULL
                        WHERE id = %s
                        """,
                        (modified_bul_id,),
                    )
