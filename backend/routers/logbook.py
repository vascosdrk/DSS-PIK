"""
FastAPI Router for Operational Logbook, Monthly Duty Schedule & Timeliness Scoring
Sprint 3.1 (Phase 1)
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from backend.auth import get_current_user
from backend.services.logbook_service import (
    WIB_TZ,
    bulk_upsert_duty_schedule,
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
