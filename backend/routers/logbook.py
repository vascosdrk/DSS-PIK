"""
FastAPI Router for Operational Logbook, Monthly Duty Schedule & Timeliness Scoring
Sprint 3.1 (Phase 1)
"""

from __future__ import annotations

from datetime import datetime
import io
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from backend.auth import get_current_user
from backend.services.logbook_phase2_service import (
    build_logbook_excel_workbook,
    create_data_service,
    create_external_activity,
    create_inspection,
    delete_data_service,
    delete_external_activity,
    delete_inspection,
    get_dsspik_suggestions,
    get_logbook_dashboard,
    get_logbook_skp,
    list_bulletins,
    list_data_services,
    list_external_activities,
    list_inspections,
    paraf_data_service,
    paraf_external_activity,
    paraf_inspection,
    sync_bulletin_to_matrix,
    update_bulletin,
    update_data_service,
    update_external_activity,
    update_inspection,
)
from backend.services.logbook_service import (
    WIB_TZ,
    bulk_upsert_duty_schedule,
    bulk_upsert_logbook_entries,
    delete_logbook_entry,
    get_duty_schedule,
    get_logbook_matrix,
    get_logbook_meta,
    paraf_logbook_entries_batch,
    paraf_logbook_entry,
    upsert_duty_schedule_cell,
    upsert_logbook_entry,
)

router = APIRouter(prefix="/api/logbook", tags=["Operational Logbook"])


class LogbookEntryUpsertRequest(BaseModel):
    activity_id: int
    entry_date: str = Field(..., description="Tanggal entri (YYYY-MM-DD)")
    status: str = Field("SELESAI", description="SELESAI atau KENDALA")
    personnel_ids: List[int] = Field(default_factory=list)
    reference_date: Optional[str] = Field(None, description="Tanggal acuan H0 (YYYY-MM-DD)")
    exclude_from_kpi: bool = False
    kendala_category: Optional[str] = None
    kendala_note: Optional[str] = None
    evidence_note: Optional[str] = None


class LogbookEntryBulkRequest(BaseModel):
    entry_date: str = Field(..., description="Tanggal entri massal (YYYY-MM-DD)")
    activity_ids: List[int] = Field(default_factory=list)
    status: str = Field("SELESAI", description="SELESAI atau KENDALA")
    personnel_ids: List[int] = Field(default_factory=list)
    reference_date: Optional[str] = Field(None, description="Tanggal acuan H0 opsional (YYYY-MM-DD)")
    evidence_note: Optional[str] = None
    kendala_category: Optional[str] = None
    kendala_note: Optional[str] = None
    exclude_from_kpi: bool = False
    overwrite_existing: bool = False


class LogbookParafRequest(BaseModel):
    paraf_status: str = Field("APPROVED", description="APPROVED atau PENDING")
    paraf_by_id: Optional[int] = None
    exclude_from_kpi: Optional[bool] = None


class LogbookParafBatchRequest(BaseModel):
    entry_ids: List[int] = Field(default_factory=list)
    paraf_status: str = Field("APPROVED", description="APPROVED atau PENDING")
    paraf_by_id: Optional[int] = None


class DutyScheduleCellRequest(BaseModel):
    personnel_id: int
    duty_date: str = Field(..., description="Tanggal dinas (YYYY-MM-DD)")
    shift_code: str = Field(..., description="R, AK, OBS, L, C, LN, atau CB")
    notes: Optional[str] = None


class DutySchedulePattern(BaseModel):
    personnel_id: int
    year: int
    month: int
    mode: str = Field("FILL_ALL", description="FILL_ALL, CYCLE_4AK_2L, atau WEEKDAYS_R")
    shift_code: Optional[str] = "OBS"
    cycle_offset: int = 0


class DutyScheduleBulkRequest(BaseModel):
    items: Optional[List[DutyScheduleCellRequest]] = None
    pattern: Optional[DutySchedulePattern] = None


def _default_year_month() -> tuple[int, int]:
    now = datetime.now(WIB_TZ)
    return now.year, now.month


@router.get("/meta")
def api_get_logbook_meta(current_user: Dict[str, Any] = Depends(get_current_user)):
    try:
        return get_logbook_meta()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Gagal memuat metadata logbook: {exc}")


@router.get("/matrix")
def api_get_logbook_matrix(
    year: Optional[int] = Query(None, ge=2020, le=2100),
    month: Optional[int] = Query(None, ge=1, le=12),
    category: str = Query("ALL"),
    kpi_only: bool = Query(False),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    def_y, def_m = _default_year_month()
    y = year if year is not None else def_y
    m = month if month is not None else def_m
    try:
        return get_logbook_matrix(year=y, month=m, category=category, kpi_only=kpi_only)
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Gagal memuat matriks logbook: {exc}")


@router.post("/entries")
def api_upsert_logbook_entry(
    payload: LogbookEntryUpsertRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    try:
        return upsert_logbook_entry(
            activity_id=payload.activity_id,
            entry_date=payload.entry_date,
            status=payload.status,
            personnel_ids=payload.personnel_ids,
            reference_date=payload.reference_date,
            exclude_from_kpi=payload.exclude_from_kpi,
            kendala_category=payload.kendala_category,
            kendala_note=payload.kendala_note,
            evidence_note=payload.evidence_note,
        )
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Gagal menyimpan entri logbook: {exc}")


@router.post("/entries/bulk")
def api_bulk_upsert_logbook_entries(
    payload: LogbookEntryBulkRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    try:
        return bulk_upsert_logbook_entries(
            entry_date=payload.entry_date,
            activity_ids=payload.activity_ids,
            status=payload.status,
            personnel_ids=payload.personnel_ids,
            reference_date=payload.reference_date,
            evidence_note=payload.evidence_note,
            kendala_category=payload.kendala_category,
            kendala_note=payload.kendala_note,
            exclude_from_kpi=payload.exclude_from_kpi,
            overwrite_existing=payload.overwrite_existing,
        )
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Gagal menyimpan entri logbook massal: {exc}")


@router.delete("/entries/{entry_id}")
def api_delete_logbook_entry(
    entry_id: int,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    try:
        deleted = delete_logbook_entry(entry_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Entri logbook tidak ditemukan.")
        return {"deleted": True, "entry_id": entry_id}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Gagal menghapus entri logbook: {exc}")


@router.post("/entries/{entry_id}/paraf")
def api_paraf_logbook_entry(
    entry_id: int,
    payload: LogbookParafRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    try:
        entry = paraf_logbook_entry(
            entry_id=entry_id,
            paraf_status=payload.paraf_status,
            paraf_by_id=payload.paraf_by_id,
            exclude_from_kpi=payload.exclude_from_kpi,
        )
        return {"entry": entry}
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Gagal memproses paraf entri: {exc}")


@router.post("/entries/paraf-batch")
def api_paraf_logbook_entries_batch(
    payload: LogbookParafBatchRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    try:
        return paraf_logbook_entries_batch(
            entry_ids=payload.entry_ids,
            paraf_by_id=payload.paraf_by_id,
            paraf_status=payload.paraf_status,
        )
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Gagal memproses paraf massal: {exc}")


@router.get("/schedule")
def api_get_duty_schedule(
    year: Optional[int] = Query(None, ge=2020, le=2100),
    month: Optional[int] = Query(None, ge=1, le=12),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    def_y, def_m = _default_year_month()
    y = year if year is not None else def_y
    m = month if month is not None else def_m
    try:
        return get_duty_schedule(year=y, month=m)
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Gagal memuat jadwal dinas: {exc}")


@router.put("/schedule/cell")
def api_upsert_duty_schedule_cell(
    payload: DutyScheduleCellRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    try:
        return upsert_duty_schedule_cell(
            personnel_id=payload.personnel_id,
            duty_date=payload.duty_date,
            shift_code=payload.shift_code,
            notes=payload.notes,
        )
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Gagal memperbarui sel jadwal dinas: {exc}")


@router.post("/schedule/bulk")
def api_bulk_upsert_duty_schedule(
    payload: DutyScheduleBulkRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    try:
        items_dicts = [it.model_dump() for it in payload.items] if payload.items else None
        pattern_dict = payload.pattern.model_dump() if payload.pattern else None
        return bulk_upsert_duty_schedule(items=items_dicts, pattern=pattern_dict)
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Gagal memperbarui jadwal dinas massal: {exc}")


def register_logbook_routes(app) -> None:
    """Register all logbook APIRoutes directly on the FastAPI app so app.routes stays flat."""
    for route in router.routes:
        app.add_api_route(
            path=route.path,
            endpoint=route.endpoint,
            methods=list(route.methods or ["GET"]),
            tags=list(route.tags or ["Operational Logbook"]),
            name=route.name,
            response_model=route.response_model,
            status_code=route.status_code,
        )


# ==============================================================================
# SPRINT 3.2 (PHASE 2) PYDANTIC SCHEMAS & ENDPOINTS
# ==============================================================================
class DataServicePayload(BaseModel):
    agency_name: str
    request_date: str
    data_description: str
    completed_date: Optional[str] = None
    chk_surat_balasan: bool = False
    chk_identitas_pemohon: bool = False
    chk_skm: bool = False
    chk_logbook_ptsp: bool = False
    personnel_ids: List[int] = Field(default_factory=list)
    notes: Optional[str] = None


class ExternalActivityPayload(BaseModel):
    activity_type: str
    activity_date: str
    end_date: Optional[str] = None
    title: str
    topic: str = ""
    organizer: str = ""
    checklist: Dict[str, bool] = Field(default_factory=dict)
    personnel_ids: List[int] = Field(default_factory=list)
    evidence_note: Optional[str] = None


class InspectionPayload(BaseModel):
    year: Optional[int] = 2027
    month: Optional[int] = 1
    inspection_type: Optional[str] = "ADHOC"
    title: Optional[str] = None
    scheduled_date: Optional[str] = None
    completed_date: Optional[str] = None
    locations: Optional[List[str]] = None
    work_items: Optional[List[Dict[str, Any]]] = None
    assigned_team_text: Optional[str] = None
    tim_api_personnel_ids: Optional[List[int]] = None
    chk_surat_tugas: Optional[bool] = None
    chk_laporan_inspeksi: Optional[bool] = None
    status: Optional[str] = None
    notes: Optional[str] = None


class BulletinUpdatePayload(BaseModel):
    pic_api_id: Optional[int] = None
    pic_api_name: Optional[str] = None
    pic_ppac_name: Optional[str] = None
    redaktur_1: Optional[str] = None
    redaktur_2: Optional[str] = None
    stage_draft_done: Optional[bool] = None
    stage_draft_date: Optional[str] = None
    stage_qc_done: Optional[bool] = None
    stage_qc_date: Optional[str] = None
    stage_dissem_done: Optional[bool] = None
    stage_dissem_date: Optional[str] = None
    dissem_channels: Optional[Dict[str, bool]] = None
    notes: Optional[str] = None


class SimpleParafPayload(BaseModel):
    paraf_status: str = Field("APPROVED", description="APPROVED atau PENDING")
    paraf_by_id: Optional[int] = None


@router.get("/dashboard")
def api_get_logbook_dashboard(
    year: Optional[int] = Query(None, ge=2020, le=2100),
    month: Optional[int] = Query(None, ge=1, le=12),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    def_y, def_m = _default_year_month()
    y = year if year is not None else def_y
    m = month if month is not None else def_m
    try:
        return get_logbook_dashboard(year=y, month=m)
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Gagal memuat ringkasan dashboard logbook: {exc}")


# --- Pelayanan Data ---
@router.get("/data-services")
def api_list_data_services(
    year: Optional[int] = Query(None, ge=2020, le=2100),
    month: Optional[int] = Query(None, ge=1, le=12),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    try:
        return list_data_services(year=year, month=month)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Gagal memuat pelayanan data: {exc}")


@router.post("/data-services")
def api_create_data_service(
    payload: DataServicePayload,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    try:
        return {"item": create_data_service(payload.model_dump())}
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Gagal menyimpan pelayanan data: {exc}")


@router.put("/data-services/{item_id}")
def api_update_data_service(
    item_id: int,
    payload: DataServicePayload,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    try:
        return {"item": update_data_service(item_id, payload.model_dump())}
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Gagal memperbarui pelayanan data: {exc}")


@router.delete("/data-services/{item_id}")
def api_delete_data_service(
    item_id: int,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    deleted = delete_data_service(item_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Pelayanan data tidak ditemukan.")
    return {"deleted": True, "id": item_id}


@router.post("/data-services/{item_id}/paraf")
def api_paraf_data_service(
    item_id: int,
    payload: SimpleParafPayload,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    try:
        return {"item": paraf_data_service(item_id, payload.paraf_status, payload.paraf_by_id)}
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))


# --- External Activities (Koordinasi / Narasumber / Kompetensi / Literasi / Dialog / eKinerja) ---
@router.get("/external-activities")
def api_list_external_activities(
    activity_type: Optional[str] = Query(None),
    year: Optional[int] = Query(None, ge=2020, le=2100),
    month: Optional[int] = Query(None, ge=1, le=12),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    try:
        return list_external_activities(activity_type=activity_type, year=year, month=month)
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Gagal memuat kegiatan eksternal: {exc}")


@router.post("/external-activities")
def api_create_external_activity(
    payload: ExternalActivityPayload,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    try:
        return {"item": create_external_activity(payload.model_dump())}
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))


@router.put("/external-activities/{item_id}")
def api_update_external_activity(
    item_id: int,
    payload: ExternalActivityPayload,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    try:
        return {"item": update_external_activity(item_id, payload.model_dump())}
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))


@router.delete("/external-activities/{item_id}")
def api_delete_external_activity(
    item_id: int,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    deleted = delete_external_activity(item_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Kegiatan eksternal tidak ditemukan.")
    return {"deleted": True, "id": item_id}


@router.post("/external-activities/{item_id}/paraf")
def api_paraf_external_activity(
    item_id: int,
    payload: SimpleParafPayload,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    try:
        return {"item": paraf_external_activity(item_id, payload.paraf_status, payload.paraf_by_id)}
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))


# --- Inspeksi PHK 2027 & Ad-Hoc ---
@router.get("/inspections")
def api_list_inspections(
    year: Optional[int] = Query(2027, ge=2020, le=2100),
    inspection_type: Optional[str] = Query(None),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    try:
        return list_inspections(year=year, inspection_type=inspection_type)
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))


@router.post("/inspections")
def api_create_inspection(
    payload: InspectionPayload,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    try:
        return {"item": create_inspection(payload.model_dump(exclude_none=True))}
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))


@router.put("/inspections/{item_id}")
def api_update_inspection(
    item_id: int,
    payload: InspectionPayload,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    try:
        return {"item": update_inspection(item_id, payload.model_dump(exclude_unset=True))}
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))


@router.delete("/inspections/{item_id}")
def api_delete_inspection(
    item_id: int,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    deleted = delete_inspection(item_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Inspeksi PHK tidak ditemukan.")
    return {"deleted": True, "id": item_id}


@router.post("/inspections/{item_id}/paraf")
def api_paraf_inspection(
    item_id: int,
    payload: SimpleParafPayload,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    try:
        return {"item": paraf_inspection(item_id, payload.paraf_status, payload.paraf_by_id)}
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))


# --- PIC Buletin 2027 ---
@router.get("/bulletins")
def api_list_bulletins(
    year: int = Query(2027, ge=2020, le=2100),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return list_bulletins(year=year)


@router.put("/bulletins/{bulletin_id}")
def api_update_bulletin(
    bulletin_id: int,
    payload: BulletinUpdatePayload,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    try:
        return {"item": update_bulletin(bulletin_id, payload.model_dump(exclude_unset=True))}
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))


@router.post("/bulletins/{bulletin_id}/sync-matrix")
def api_sync_bulletin_to_matrix(
    bulletin_id: int,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    try:
        return sync_bulletin_to_matrix(bulletin_id)
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))


# --- Read-Only DSS-PIK Activity Suggestions ---
@router.get("/dsspik-suggestions")
def api_get_dsspik_suggestions(
    date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    try:
        return get_dsspik_suggestions(target_date=date)
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))


# --- SKP 35-Row Recap & Multi-Sheet Excel Export ---
@router.get("/skp")
def api_get_logbook_skp(
    year: int = Query(2027, ge=2020, le=2100),
    personnel_id: str = Query("ALL"),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    try:
        return get_logbook_skp(year=year, personnel_id=personnel_id)
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))


@router.get("/export-excel")
def api_export_logbook_excel(
    year: Optional[int] = Query(None, ge=2020, le=2100),
    month: Optional[int] = Query(None, ge=1, le=12),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    def_y, def_m = _default_year_month()
    y = year if year is not None else def_y
    m = month if month is not None else def_m
    try:
        xlsx_bytes, filename = build_logbook_excel_workbook(year=y, month=m)
        return StreamingResponse(
            io.BytesIO(xlsx_bytes),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Access-Control-Expose-Headers": "Content-Disposition",
            },
        )
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Gagal mengekspor Excel Logbook & SKP: {exc}")
