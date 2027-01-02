"""
Sprint 3.2 (Phase 2) — Logbook Summary Analytics, Pelayanan Data SLA, Additional Activities,
Inspeksi PHK 2027 & PIC Buletin 2027 Trackers, DSS-PIK Read-Only Activity Suggestions,
SKP 35-Row Aggregation Engine & Multi-Sheet Excel e-Kinerja Export.
"""

from __future__ import annotations

import calendar
import io
import json
from datetime import date, datetime
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from backend.database import get_db
from backend.services.logbook_service import (
    VALID_PARAF_STATUSES,
    WIB_TZ,
    _coerce_date,
    _serialize_date,
    _serialize_datetime,
    _validate_year_month,
    ensure_logbook_tables_and_seed,
    get_duty_schedule,
    get_logbook_matrix,
    upsert_logbook_entry,
)

MONTH_LABELS_SHORT_ID = [
    "Jan", "Feb", "Mar", "Apr", "Mei", "Jun",
    "Jul", "Agu", "Sep", "Okt", "Nov", "Des",
]

VALID_EXTERNAL_TYPES = (
    "KOORDINASI",
    "NARASUMBER",
    "KOMPETENSI",
    "LITERASI",
    "DIALOG_KINERJA",
    "EKINERJA",
)

VALID_INSPECTION_TYPES = ("KHUSUS", "RUTIN", "ADHOC")
VALID_INSPECTION_STATUSES = ("TERJADWAL", "PROSES", "SELESAI")

DEFAULT_CHECKLISTS: Dict[str, Dict[str, bool]] = {
    "KOORDINASI": {"surat_masuk": False, "surat_tugas": False, "laporan": False},
    "NARASUMBER": {"surat_masuk": False, "surat_tugas": False, "identitas_pemohon": False},
    "KOMPETENSI": {"arsip_registrasi": False, "materi": False, "laporan": False},
    "LITERASI": {"laporan": False, "bukti_dukung": False},
    "DIALOG_KINERJA": {"laporan": False, "bukti_dukung": False},
    "EKINERJA": {"laporan": False, "bukti_dukung": False},
}


# ==============================================================================
# HELPERS: SLA SCORING, PERSONNEL RESOLUTION & PARAF VERIFIER
# ==============================================================================
def compute_data_service_sla(
    request_date: date | str,
    completed_date: Optional[date | str],
) -> Tuple[Optional[int], Optional[float]]:
    """
    Deterministic Pelayanan Data SLA (Core KPI Utama #11):
    - Exact calendar delta `(TT - TP).days` (fixes cross-month DAY() bug).
    - If completed_date is None -> (None, None).
    - delta = max(0, (TT - TP).days): if delta <= 3 -> 100.0; else round((3.0 / delta) * 100.0, 2).
    """
    tp = _coerce_date(request_date)
    if completed_date is None or str(completed_date).strip() == "":
        return None, None
    tt = _coerce_date(completed_date)
    duration_days = (tt - tp).days
    delta = max(0, duration_days)
    if delta <= 3:
        return duration_days, 100.0
    return duration_days, round((3.0 / float(delta)) * 100.0, 2)


def _parse_json_list(raw: Any) -> List[Any]:
    if isinstance(raw, list):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            val = json.loads(raw)
            if isinstance(val, list):
                return val
        except Exception:
            return []
    return []


def _parse_json_dict(raw: Any, fallback: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    base = dict(fallback or {})
    if isinstance(raw, dict):
        base.update(raw)
        return base
    if isinstance(raw, str) and raw.strip():
        try:
            val = json.loads(raw)
            if isinstance(val, dict):
                base.update(val)
                return base
        except Exception:
            return base
    return base


def _resolve_personnel_ids_and_names(cur, personnel_ids: Optional[Sequence[int]]) -> Tuple[List[int], str]:
    clean_pids: List[int] = []
    seen = set()
    for raw_pid in personnel_ids or []:
        pid = int(raw_pid)
        if pid not in seen:
            seen.add(pid)
            clean_pids.append(pid)
    if not clean_pids:
        return [], ""
    placeholders = ",".join(["%s"] * len(clean_pids))
    cur.execute(
        f"""
        SELECT id, short_name FROM logbook_personnel
        WHERE id IN ({placeholders})
        ORDER BY sort_order ASC, id ASC
        """,
        tuple(clean_pids),
    )
    found = cur.fetchall()
    if len(found) != len(clean_pids):
        raise ValueError("Sebagian ID petugas tidak ditemukan di database.")
    ordered_ids = [int(r["id"]) for r in found]
    names_cache = ", ".join(r["short_name"] for r in found)
    return ordered_ids, names_cache


def _resolve_verifier(cur, paraf_status: str, paraf_by_id: Optional[int]) -> Tuple[Optional[int], Optional[str], Optional[datetime]]:
    ps = (paraf_status or "APPROVED").upper().strip()
    if ps not in VALID_PARAF_STATUSES:
        raise ValueError(f"Status paraf tidak valid: {paraf_status}")
    if ps != "APPROVED":
        return None, None, None
    if paraf_by_id is not None:
        cur.execute("SELECT id, full_name FROM logbook_personnel WHERE id = %s", (int(paraf_by_id),))
    else:
        cur.execute(
            "SELECT id, full_name FROM logbook_personnel WHERE role = 'ketua_tim' ORDER BY sort_order ASC LIMIT 1"
        )
    ver = cur.fetchone()
    if not ver:
        raise ValueError("Verifikator paraf tidak ditemukan.")
    return int(ver["id"]), ver["full_name"], datetime.now(WIB_TZ).replace(tzinfo=None)


# ==============================================================================
# 1. PELAYANAN DATA (CORE KPI UTAMA #11)
# ==============================================================================
def _serialize_data_service(row: Dict[str, Any]) -> Dict[str, Any]:
    pids = [int(x) for x in _parse_json_list(row.get("personnel_ids_json"))]
    chk_s = bool(row.get("chk_surat_balasan", False))
    chk_i = bool(row.get("chk_identitas_pemohon", False))
    chk_skm = bool(row.get("chk_skm", False))
    chk_ptsp = bool(row.get("chk_logbook_ptsp", False))
    return {
        "id": int(row["id"]),
        "agency_name": row["agency_name"],
        "request_date": _serialize_date(row["request_date"]),
        "data_description": row["data_description"],
        "completed_date": _serialize_date(row.get("completed_date")),
        "chk_surat_balasan": chk_s,
        "chk_identitas_pemohon": chk_i,
        "chk_skm": chk_skm,
        "chk_logbook_ptsp": chk_ptsp,
        "completeness_count": sum([chk_s, chk_i, chk_skm, chk_ptsp]),
        "personnel_ids": pids,
        "personnel_names": row.get("personnel_names_cache") or "",
        "duration_days": int(row["duration_days"]) if row.get("duration_days") is not None else None,
        "sla_score_pct": float(row["sla_score_pct"]) if row.get("sla_score_pct") is not None else None,
        "paraf_status": row.get("paraf_status") or "PENDING",
        "paraf_by_id": int(row["paraf_by_id"]) if row.get("paraf_by_id") is not None else None,
        "paraf_by_name": row.get("paraf_by_name"),
        "paraf_at": _serialize_datetime(row.get("paraf_at")),
        "notes": row.get("notes"),
        "created_at": _serialize_datetime(row.get("created_at")),
        "updated_at": _serialize_datetime(row.get("updated_at")),
    }


def list_data_services(
    year: Optional[int] = None,
    month: Optional[int] = None,
    db_context_factory: Callable = get_db,
) -> Dict[str, Any]:
    ensure_logbook_tables_and_seed(db_context_factory)
    where = []
    params: List[Any] = []
    if year is not None:
        where.append("YEAR(request_date) = %s")
        params.append(int(year))
    if month is not None:
        where.append("MONTH(request_date) = %s")
        params.append(int(month))
    where_sql = f"WHERE {' AND '.join(where)}" if where else ""

    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT * FROM logbook_data_services
                {where_sql}
                ORDER BY request_date DESC, id DESC
                """,
                tuple(params),
            )
            items = [_serialize_data_service(r) for r in cur.fetchall()]

    scored = [it["sla_score_pct"] for it in items if it["sla_score_pct"] is not None]
    complete_docs = sum(1 for it in items if it["completeness_count"] == 4)
    return {
        "items": items,
        "summary": {
            "total": len(items),
            "completed_count": len(scored),
            "avg_sla_score_pct": round(sum(scored) / len(scored), 2) if scored else None,
            "complete_docs_count": complete_docs,
            "complete_docs_pct": round((complete_docs / len(items)) * 100.0, 1) if items else 0.0,
        },
    }


def create_data_service(payload: Dict[str, Any], db_context_factory: Callable = get_db) -> Dict[str, Any]:
    ensure_logbook_tables_and_seed(db_context_factory)
    agency = (payload.get("agency_name") or "").strip()
    desc = (payload.get("data_description") or "").strip()
    if not agency:
        raise ValueError("Asal instansi/perusahaan wajib diisi.")
    if not desc:
        raise ValueError("Deskripsi jenis/lokasi/waktu data wajib diisi.")

    tp = _coerce_date(payload["request_date"])
    tt_raw = payload.get("completed_date")
    tt = _coerce_date(tt_raw) if tt_raw else None
    duration_days, sla_score_pct = compute_data_service_sla(tp, tt)

    with db_context_factory() as conn:
        with conn.cursor() as cur:
            pids, names_cache = _resolve_personnel_ids_and_names(cur, payload.get("personnel_ids"))
            cur.execute(
                """
                INSERT INTO logbook_data_services
                    (agency_name, request_date, data_description, completed_date,
                     chk_surat_balasan, chk_identitas_pemohon, chk_skm, chk_logbook_ptsp,
                     personnel_ids_json, personnel_names_cache, duration_days, sla_score_pct, notes)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    agency,
                    tp.isoformat(),
                    desc,
                    tt.isoformat() if tt else None,
                    1 if payload.get("chk_surat_balasan") else 0,
                    1 if payload.get("chk_identitas_pemohon") else 0,
                    1 if payload.get("chk_skm") else 0,
                    1 if payload.get("chk_logbook_ptsp") else 0,
                    json.dumps(pids),
                    names_cache,
                    duration_days,
                    sla_score_pct,
                    (payload.get("notes") or "").strip() or None,
                ),
            )
            new_id = cur.lastrowid
            cur.execute("SELECT * FROM logbook_data_services WHERE id = %s", (new_id,))
            row = cur.fetchone()
    return _serialize_data_service(row)


def update_data_service(item_id: int, payload: Dict[str, Any], db_context_factory: Callable = get_db) -> Dict[str, Any]:
    ensure_logbook_tables_and_seed(db_context_factory)
    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM logbook_data_services WHERE id = %s", (int(item_id),))
            existing = cur.fetchone()
            if not existing:
                raise ValueError(f"Pelayanan data id={item_id} tidak ditemukan.")

            agency = (payload.get("agency_name") if "agency_name" in payload else existing["agency_name"]).strip()
            desc = (payload.get("data_description") if "data_description" in payload else existing["data_description"]).strip()
            if not agency or not desc:
                raise ValueError("Asal instansi dan deskripsi data wajib diisi.")

            tp = _coerce_date(payload["request_date"]) if payload.get("request_date") else _coerce_date(existing["request_date"])
            if "completed_date" in payload:
                tt = _coerce_date(payload["completed_date"]) if payload["completed_date"] else None
            else:
                tt = _coerce_date(existing["completed_date"]) if existing.get("completed_date") else None
            duration_days, sla_score_pct = compute_data_service_sla(tp, tt)

            if "personnel_ids" in payload:
                pids, names_cache = _resolve_personnel_ids_and_names(cur, payload.get("personnel_ids"))
            else:
                pids = [int(x) for x in _parse_json_list(existing.get("personnel_ids_json"))]
                names_cache = existing.get("personnel_names_cache") or ""

            cur.execute(
                """
                UPDATE logbook_data_services
                SET agency_name = %s,
                    request_date = %s,
                    data_description = %s,
                    completed_date = %s,
                    chk_surat_balasan = %s,
                    chk_identitas_pemohon = %s,
                    chk_skm = %s,
                    chk_logbook_ptsp = %s,
                    personnel_ids_json = %s,
                    personnel_names_cache = %s,
                    duration_days = %s,
                    sla_score_pct = %s,
                    notes = %s,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = %s
                """,
                (
                    agency,
                    tp.isoformat(),
                    desc,
                    tt.isoformat() if tt else None,
                    1 if payload.get("chk_surat_balasan", existing["chk_surat_balasan"]) else 0,
                    1 if payload.get("chk_identitas_pemohon", existing["chk_identitas_pemohon"]) else 0,
                    1 if payload.get("chk_skm", existing["chk_skm"]) else 0,
                    1 if payload.get("chk_logbook_ptsp", existing["chk_logbook_ptsp"]) else 0,
                    json.dumps(pids),
                    names_cache,
                    duration_days,
                    sla_score_pct,
                    (payload.get("notes") if "notes" in payload else existing.get("notes")),
                    int(item_id),
                ),
            )
            cur.execute("SELECT * FROM logbook_data_services WHERE id = %s", (int(item_id),))
            updated = cur.fetchone()
    return _serialize_data_service(updated)


def delete_data_service(item_id: int, db_context_factory: Callable = get_db) -> bool:
    ensure_logbook_tables_and_seed(db_context_factory)
    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM logbook_data_services WHERE id = %s", (int(item_id),))
            return cur.rowcount > 0


def paraf_data_service(
    item_id: int,
    paraf_status: str = "APPROVED",
    paraf_by_id: Optional[int] = None,
    db_context_factory: Callable = get_db,
) -> Dict[str, Any]:
    ensure_logbook_tables_and_seed(db_context_factory)
    ps = (paraf_status or "APPROVED").upper().strip()
    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM logbook_data_services WHERE id = %s", (int(item_id),))
            if not cur.fetchone():
                raise ValueError(f"Pelayanan data id={item_id} tidak ditemukan.")
            vid, vname, vat = _resolve_verifier(cur, ps, paraf_by_id)
            cur.execute(
                """
                UPDATE logbook_data_services
                SET paraf_status = %s, paraf_by_id = %s, paraf_by_name = %s, paraf_at = %s,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = %s
                """,
                (ps, vid, vname, vat, int(item_id)),
            )
            cur.execute("SELECT * FROM logbook_data_services WHERE id = %s", (int(item_id),))
            row = cur.fetchone()
    return _serialize_data_service(row)


# ==============================================================================
# 2. EXTERNAL ACTIVITIES (KOORDINASI, NARASUMBER, KOMPETENSI, LITERASI, DLL)
# ==============================================================================
def _serialize_external_activity(row: Dict[str, Any]) -> Dict[str, Any]:
    atype = (row.get("activity_type") or "KOORDINASI").upper()
    checklist = _parse_json_dict(row.get("checklist_json"), DEFAULT_CHECKLISTS.get(atype, {}))
    pids = [int(x) for x in _parse_json_list(row.get("personnel_ids_json"))]
    return {
        "id": int(row["id"]),
        "activity_type": atype,
        "activity_date": _serialize_date(row["activity_date"]),
        "end_date": _serialize_date(row.get("end_date")),
        "title": row["title"],
        "topic": row["topic"],
        "organizer": row.get("organizer") or "",
        "checklist": checklist,
        "completeness_done": sum(1 for v in checklist.values() if bool(v)),
        "completeness_total": len(checklist),
        "personnel_ids": pids,
        "personnel_names": row.get("personnel_names_cache") or "",
        "evidence_note": row.get("evidence_note"),
        "paraf_status": row.get("paraf_status") or "PENDING",
        "paraf_by_id": int(row["paraf_by_id"]) if row.get("paraf_by_id") is not None else None,
        "paraf_by_name": row.get("paraf_by_name"),
        "paraf_at": _serialize_datetime(row.get("paraf_at")),
        "created_at": _serialize_datetime(row.get("created_at")),
        "updated_at": _serialize_datetime(row.get("updated_at")),
    }


def list_external_activities(
    activity_type: Optional[str] = None,
    year: Optional[int] = None,
    month: Optional[int] = None,
    db_context_factory: Callable = get_db,
) -> Dict[str, Any]:
    ensure_logbook_tables_and_seed(db_context_factory)
    where = []
    params: List[Any] = []
    if activity_type and activity_type.upper() != "ALL":
        at = activity_type.upper().strip()
        if at not in VALID_EXTERNAL_TYPES:
            raise ValueError(f"Jenis kegiatan eksternal tidak valid: {activity_type}")
        where.append("activity_type = %s")
        params.append(at)
    if year is not None:
        where.append("YEAR(activity_date) = %s")
        params.append(int(year))
    if month is not None:
        where.append("MONTH(activity_date) = %s")
        params.append(int(month))
    where_sql = f"WHERE {' AND '.join(where)}" if where else ""

    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT * FROM logbook_external_activities
                {where_sql}
                ORDER BY activity_date DESC, id DESC
                """,
                tuple(params),
            )
            items = [_serialize_external_activity(r) for r in cur.fetchall()]
    return {"items": items, "total": len(items)}


def create_external_activity(payload: Dict[str, Any], db_context_factory: Callable = get_db) -> Dict[str, Any]:
    ensure_logbook_tables_and_seed(db_context_factory)
    atype = (payload.get("activity_type") or "").upper().strip()
    if atype not in VALID_EXTERNAL_TYPES:
        raise ValueError(f"Jenis kegiatan tidak valid: {atype}")
    title = (payload.get("title") or "").strip()
    if not title:
        raise ValueError("Nama kegiatan wajib diisi.")
    adate = _coerce_date(payload["activity_date"])
    edate = _coerce_date(payload["end_date"]) if payload.get("end_date") else None
    topic = (payload.get("topic") or "").strip()
    organizer = (payload.get("organizer") or "").strip()
    checklist = _parse_json_dict(payload.get("checklist"), DEFAULT_CHECKLISTS.get(atype, {}))
    clean_chk = {k: bool(v) for k, v in checklist.items()}

    with db_context_factory() as conn:
        with conn.cursor() as cur:
            pids, names_cache = _resolve_personnel_ids_and_names(cur, payload.get("personnel_ids"))
            cur.execute(
                """
                INSERT INTO logbook_external_activities
                    (activity_type, activity_date, end_date, title, topic, organizer,
                     checklist_json, personnel_ids_json, personnel_names_cache, evidence_note)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    atype,
                    adate.isoformat(),
                    edate.isoformat() if edate else None,
                    title,
                    topic,
                    organizer,
                    json.dumps(clean_chk, ensure_ascii=False),
                    json.dumps(pids),
                    names_cache,
                    (payload.get("evidence_note") or "").strip() or None,
                ),
            )
            new_id = cur.lastrowid
            cur.execute("SELECT * FROM logbook_external_activities WHERE id = %s", (new_id,))
            row = cur.fetchone()
    return _serialize_external_activity(row)


def update_external_activity(item_id: int, payload: Dict[str, Any], db_context_factory: Callable = get_db) -> Dict[str, Any]:
    ensure_logbook_tables_and_seed(db_context_factory)
    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM logbook_external_activities WHERE id = %s", (int(item_id),))
            existing = cur.fetchone()
            if not existing:
                raise ValueError(f"Kegiatan eksternal id={item_id} tidak ditemukan.")

            atype = (payload.get("activity_type") or existing["activity_type"]).upper().strip()
            if atype not in VALID_EXTERNAL_TYPES:
                raise ValueError(f"Jenis kegiatan tidak valid: {atype}")
            title = (payload.get("title") if "title" in payload else existing["title"]).strip()
            if not title:
                raise ValueError("Nama kegiatan wajib diisi.")
            adate = _coerce_date(payload["activity_date"]) if payload.get("activity_date") else _coerce_date(existing["activity_date"])
            if "end_date" in payload:
                edate = _coerce_date(payload["end_date"]) if payload["end_date"] else None
            else:
                edate = _coerce_date(existing["end_date"]) if existing.get("end_date") else None
            topic = (payload.get("topic") if "topic" in payload else existing["topic"]).strip()
            organizer = (payload.get("organizer") if "organizer" in payload else existing.get("organizer") or "").strip()

            base_chk = _parse_json_dict(existing.get("checklist_json"), DEFAULT_CHECKLISTS.get(atype, {}))
            if "checklist" in payload and payload["checklist"] is not None:
                merged = _parse_json_dict(payload["checklist"], DEFAULT_CHECKLISTS.get(atype, {}))
                clean_chk = {k: bool(v) for k, v in merged.items()}
            else:
                clean_chk = {k: bool(v) for k, v in base_chk.items()}

            if "personnel_ids" in payload:
                pids, names_cache = _resolve_personnel_ids_and_names(cur, payload.get("personnel_ids"))
            else:
                pids = [int(x) for x in _parse_json_list(existing.get("personnel_ids_json"))]
                names_cache = existing.get("personnel_names_cache") or ""

            cur.execute(
                """
                UPDATE logbook_external_activities
                SET activity_type = %s,
                    activity_date = %s,
                    end_date = %s,
                    title = %s,
                    topic = %s,
                    organizer = %s,
                    checklist_json = %s,
                    personnel_ids_json = %s,
                    personnel_names_cache = %s,
                    evidence_note = %s,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = %s
                """,
                (
                    atype,
                    adate.isoformat(),
                    edate.isoformat() if edate else None,
                    title,
                    topic,
                    organizer,
                    json.dumps(clean_chk, ensure_ascii=False),
                    json.dumps(pids),
                    names_cache,
                    payload.get("evidence_note", existing.get("evidence_note")),
                    int(item_id),
                ),
            )
            cur.execute("SELECT * FROM logbook_external_activities WHERE id = %s", (int(item_id),))
            updated = cur.fetchone()
    return _serialize_external_activity(updated)


def delete_external_activity(item_id: int, db_context_factory: Callable = get_db) -> bool:
    ensure_logbook_tables_and_seed(db_context_factory)
    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM logbook_external_activities WHERE id = %s", (int(item_id),))
            return cur.rowcount > 0


def paraf_external_activity(
    item_id: int,
    paraf_status: str = "APPROVED",
    paraf_by_id: Optional[int] = None,
    db_context_factory: Callable = get_db,
) -> Dict[str, Any]:
    ensure_logbook_tables_and_seed(db_context_factory)
    ps = (paraf_status or "APPROVED").upper().strip()
    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM logbook_external_activities WHERE id = %s", (int(item_id),))
            if not cur.fetchone():
                raise ValueError(f"Kegiatan eksternal id={item_id} tidak ditemukan.")
            vid, vname, vat = _resolve_verifier(cur, ps, paraf_by_id)
            cur.execute(
                """
                UPDATE logbook_external_activities
                SET paraf_status = %s, paraf_by_id = %s, paraf_by_name = %s, paraf_at = %s,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = %s
                """,
                (ps, vid, vname, vat, int(item_id)),
            )
            cur.execute("SELECT * FROM logbook_external_activities WHERE id = %s", (int(item_id),))
            row = cur.fetchone()
    return _serialize_external_activity(row)


# ==============================================================================
# 3. INSPEKSI PHK 2027 & AD-HOC TRACKER
# ==============================================================================
def _serialize_inspection(row: Dict[str, Any]) -> Dict[str, Any]:
    locs = _parse_json_list(row.get("locations_json"))
    work_items = _parse_json_list(row.get("work_items_json"))
    pids = [int(x) for x in _parse_json_list(row.get("tim_api_personnel_ids_json"))]
    done_items = sum(1 for w in work_items if isinstance(w, dict) and w.get("done"))
    return {
        "id": int(row["id"]),
        "seed_key": row.get("seed_key"),
        "year": int(row["year"]),
        "month": int(row["month"]),
        "inspection_type": (row.get("inspection_type") or "RUTIN").upper(),
        "title": row["title"],
        "scheduled_date": _serialize_date(row.get("scheduled_date")),
        "completed_date": _serialize_date(row.get("completed_date")),
        "locations": locs,
        "work_items": work_items,
        "work_done_count": done_items,
        "work_total_count": len(work_items),
        "assigned_team_text": row.get("assigned_team_text") or "",
        "tim_api_personnel_ids": pids,
        "chk_surat_tugas": bool(row.get("chk_surat_tugas", False)),
        "chk_laporan_inspeksi": bool(row.get("chk_laporan_inspeksi", False)),
        "status": (row.get("status") or "TERJADWAL").upper(),
        "notes": row.get("notes"),
        "paraf_status": row.get("paraf_status") or "PENDING",
        "paraf_by_id": int(row["paraf_by_id"]) if row.get("paraf_by_id") is not None else None,
        "paraf_by_name": row.get("paraf_by_name"),
        "paraf_at": _serialize_datetime(row.get("paraf_at")),
        "created_at": _serialize_datetime(row.get("created_at")),
        "updated_at": _serialize_datetime(row.get("updated_at")),
    }


def list_inspections(
    year: Optional[int] = 2027,
    inspection_type: Optional[str] = None,
    db_context_factory: Callable = get_db,
) -> Dict[str, Any]:
    ensure_logbook_tables_and_seed(db_context_factory)
    where = []
    params: List[Any] = []
    if year is not None:
        where.append("year = %s")
        params.append(int(year))
    if inspection_type and inspection_type.upper() != "ALL":
        it = inspection_type.upper().strip()
        if it not in VALID_INSPECTION_TYPES:
            raise ValueError(f"Jenis inspeksi tidak valid: {inspection_type}")
        where.append("inspection_type = %s")
        params.append(it)
    where_sql = f"WHERE {' AND '.join(where)}" if where else ""

    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT * FROM logbook_inspections
                {where_sql}
                ORDER BY month ASC, FIELD(inspection_type, 'KHUSUS', 'RUTIN', 'ADHOC'), id ASC
                """,
                tuple(params),
            )
            items = [_serialize_inspection(r) for r in cur.fetchall()]

    khusus_items = [x for x in items if x["inspection_type"] == "KHUSUS"]
    rutin_items = [x for x in items if x["inspection_type"] == "RUTIN"]
    return {
        "items": items,
        "summary": {
            "total": len(items),
            "khusus_done_stations": sum(x["work_done_count"] for x in khusus_items),
            "khusus_total_stations": sum(x["work_total_count"] for x in khusus_items),
            "rutin_done_count": sum(1 for x in rutin_items if x["status"] == "SELESAI"),
            "rutin_total_count": len(rutin_items),
        },
    }


def create_inspection(payload: Dict[str, Any], db_context_factory: Callable = get_db) -> Dict[str, Any]:
    ensure_logbook_tables_and_seed(db_context_factory)
    year = int(payload.get("year") or 2027)
    month = int(payload.get("month") or 1)
    _validate_year_month(year, month)
    itype = (payload.get("inspection_type") or "ADHOC").upper().strip()
    if itype not in VALID_INSPECTION_TYPES:
        raise ValueError(f"Jenis inspeksi tidak valid: {itype}")
    title = (payload.get("title") or "").strip()
    if not title:
        raise ValueError("Judul inspeksi wajib diisi.")
    status = (payload.get("status") or "TERJADWAL").upper().strip()
    if status not in VALID_INSPECTION_STATUSES:
        raise ValueError(f"Status inspeksi tidak valid: {status}")

    sched_dt = _coerce_date(payload["scheduled_date"]).isoformat() if payload.get("scheduled_date") else None
    comp_dt = _coerce_date(payload["completed_date"]).isoformat() if payload.get("completed_date") else None
    locs = payload.get("locations") or []
    work_items = payload.get("work_items") or [
        {"station": str(loc), "task": "Pemeriksaan rutin pos hujan", "done": False} for loc in locs
    ]

    with db_context_factory() as conn:
        with conn.cursor() as cur:
            pids, _ = _resolve_personnel_ids_and_names(cur, payload.get("tim_api_personnel_ids"))
            cur.execute(
                """
                INSERT INTO logbook_inspections
                    (year, month, inspection_type, title, scheduled_date, completed_date,
                     locations_json, work_items_json, assigned_team_text,
                     tim_api_personnel_ids_json, chk_surat_tugas, chk_laporan_inspeksi,
                     status, notes)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    year,
                    month,
                    itype,
                    title,
                    sched_dt,
                    comp_dt,
                    json.dumps(locs, ensure_ascii=False),
                    json.dumps(work_items, ensure_ascii=False),
                    (payload.get("assigned_team_text") or "").strip(),
                    json.dumps(pids),
                    1 if payload.get("chk_surat_tugas") else 0,
                    1 if payload.get("chk_laporan_inspeksi") else 0,
                    status,
                    (payload.get("notes") or "").strip() or None,
                ),
            )
            new_id = cur.lastrowid
            cur.execute("SELECT * FROM logbook_inspections WHERE id = %s", (new_id,))
            row = cur.fetchone()
    return _serialize_inspection(row)


def update_inspection(item_id: int, payload: Dict[str, Any], db_context_factory: Callable = get_db) -> Dict[str, Any]:
    ensure_logbook_tables_and_seed(db_context_factory)
    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM logbook_inspections WHERE id = %s", (int(item_id),))
            existing = cur.fetchone()
            if not existing:
                raise ValueError(f"Inspeksi PHK id={item_id} tidak ditemukan.")

            year = int(payload["year"]) if "year" in payload and payload["year"] is not None else int(existing["year"])
            month = int(payload["month"]) if "month" in payload and payload["month"] is not None else int(existing["month"])
            _validate_year_month(year, month)

            itype = (
                (payload.get("inspection_type") or existing["inspection_type"]).upper().strip()
                if "inspection_type" in payload and payload["inspection_type"] is not None
                else (existing.get("inspection_type") or "RUTIN").upper()
            )
            if itype not in VALID_INSPECTION_TYPES:
                raise ValueError(f"Jenis inspeksi tidak valid: {itype}")

            title = (payload.get("title") if "title" in payload and payload["title"] is not None else existing["title"]).strip()
            if not title:
                raise ValueError("Judul inspeksi wajib diisi.")
            status = (payload.get("status") or existing["status"]).upper().strip()
            if status not in VALID_INSPECTION_STATUSES:
                raise ValueError(f"Status inspeksi tidak valid: {status}")

            work_items = payload.get("work_items") if "work_items" in payload and payload["work_items"] is not None else _parse_json_list(existing.get("work_items_json"))
            if "locations" in payload and payload["locations"] is not None:
                locs = [str(x).strip() for x in payload["locations"] if str(x).strip()]
            elif "work_items" in payload and payload["work_items"] is not None:
                seen_loc = set()
                locs = []
                for w in work_items:
                    if isinstance(w, dict):
                        st_name = str(w.get("station") or "").strip()
                        if st_name and st_name not in seen_loc:
                            seen_loc.add(st_name)
                            locs.append(st_name)
            else:
                locs = _parse_json_list(existing.get("locations_json"))

            if "tim_api_personnel_ids" in payload and payload["tim_api_personnel_ids"] is not None:
                pids, _ = _resolve_personnel_ids_and_names(cur, payload["tim_api_personnel_ids"])
            else:
                pids = [int(x) for x in _parse_json_list(existing.get("tim_api_personnel_ids_json"))]

            sched_dt = (
                (_coerce_date(payload["scheduled_date"]).isoformat() if payload["scheduled_date"] else None)
                if "scheduled_date" in payload
                else _serialize_date(existing.get("scheduled_date"))
            )
            comp_dt = (
                (_coerce_date(payload["completed_date"]).isoformat() if payload["completed_date"] else None)
                if "completed_date" in payload
                else _serialize_date(existing.get("completed_date"))
            )

            # Auto-promote status to PROSES if some work items ticked while still TERJADWAL
            done_cnt = sum(1 for w in work_items if isinstance(w, dict) and w.get("done"))
            if "status" not in payload:
                if work_items and done_cnt == len(work_items) and comp_dt:
                    status = "SELESAI"
                elif done_cnt > 0 and status == "TERJADWAL":
                    status = "PROSES"

            cur.execute(
                """
                UPDATE logbook_inspections
                SET year = %s,
                    month = %s,
                    inspection_type = %s,
                    title = %s,
                    scheduled_date = %s,
                    completed_date = %s,
                    locations_json = %s,
                    work_items_json = %s,
                    assigned_team_text = %s,
                    tim_api_personnel_ids_json = %s,
                    chk_surat_tugas = %s,
                    chk_laporan_inspeksi = %s,
                    status = %s,
                    notes = %s,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = %s
                """,
                (
                    year,
                    month,
                    itype,
                    title,
                    sched_dt,
                    comp_dt,
                    json.dumps(locs, ensure_ascii=False),
                    json.dumps(work_items, ensure_ascii=False),
                    payload.get("assigned_team_text", existing.get("assigned_team_text") or ""),
                    json.dumps(pids),
                    1 if payload.get("chk_surat_tugas", existing["chk_surat_tugas"]) else 0,
                    1 if payload.get("chk_laporan_inspeksi", existing["chk_laporan_inspeksi"]) else 0,
                    status,
                    payload.get("notes", existing.get("notes")),
                    int(item_id),
                ),
            )
            cur.execute("SELECT * FROM logbook_inspections WHERE id = %s", (int(item_id),))
            updated = cur.fetchone()
    return _serialize_inspection(updated)


def delete_inspection(item_id: int, db_context_factory: Callable = get_db) -> bool:
    ensure_logbook_tables_and_seed(db_context_factory)
    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM logbook_inspections WHERE id = %s", (int(item_id),))
            return cur.rowcount > 0


def paraf_inspection(
    item_id: int,
    paraf_status: str = "APPROVED",
    paraf_by_id: Optional[int] = None,
    db_context_factory: Callable = get_db,
) -> Dict[str, Any]:
    ensure_logbook_tables_and_seed(db_context_factory)
    ps = (paraf_status or "APPROVED").upper().strip()
    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM logbook_inspections WHERE id = %s", (int(item_id),))
            if not cur.fetchone():
                raise ValueError(f"Inspeksi PHK id={item_id} tidak ditemukan.")
            vid, vname, vat = _resolve_verifier(cur, ps, paraf_by_id)
            cur.execute(
                """
                UPDATE logbook_inspections
                SET paraf_status = %s, paraf_by_id = %s, paraf_by_name = %s, paraf_at = %s,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = %s
                """,
                (ps, vid, vname, vat, int(item_id)),
            )
            cur.execute("SELECT * FROM logbook_inspections WHERE id = %s", (int(item_id),))
            row = cur.fetchone()
    return _serialize_inspection(row)


# ==============================================================================
# 4. PIC BULETIN CUACA & IKLIM 2027 TRACKER + SYNC TO BUL_10
# ==============================================================================
DEFAULT_BULLETIN_2027_ASSIGNMENTS: Dict[int, Tuple[str, str]] = {
    1: ("Yazid Berlianul Abid", "Robbi Akbar Anugrah"),
    2: ("Ade Nova Fitrianto", "Arifah Dwi Yuliani"),
    3: ("Ahmad Fauzan Wicaksono", "Miranda Putri Permatasari"),
    4: ("Wulung Sanjaya", "M. Fadris Dwiandoko"),
    5: ("Sandi Yusuf Nurhuda", "Rizqi Nur Fitriani"),
    6: ("Vasco Yehezkiel Sidauruk", "Aurelia Ira Stevi Manabung"),
    7: ("Yazid Berlianul Abid", "Miranda Putri Permatasari"),
    8: ("Ahmad Fauzan Wicaksono", "M. Fadris Dwiandoko"),
    9: ("Sandi Yusuf Nurhuda", "Robbi Akbar Anugrah"),
    10: ("Ade Nova Fitrianto", "Aurelia Ira Stevi Manabung"),
    11: ("Vasco Yehezkiel Sidauruk", "Rizqi Nur Fitriani"),
    12: ("Wulung Sanjaya", "Arifah Dwi Yuliani"),
}


def _serialize_bulletin(row: Dict[str, Any], today_wib: Optional[date] = None) -> Dict[str, Any]:
    today = today_wib or datetime.now(WIB_TZ).date()
    yr = int(row["year"])
    mo = int(row["month"])
    channels = _parse_json_dict(
        row.get("dissem_channels_json"),
        {"wa": False, "email_40": False, "sih3_kepri": False, "web_stamet": False},
    )
    draft_done = bool(row.get("stage_draft_done", False))
    qc_done = bool(row.get("stage_qc_done", False))
    dissem_done = bool(row.get("stage_dissem_done", False))

    draft_overdue = (not draft_done) and (today > date(yr, mo, 15))
    qc_overdue = (not qc_done) and (today > date(yr, mo, 18))
    dissem_overdue = (not dissem_done) and (today > date(yr, mo, 20))

    r1 = row.get("redaktur_1") or "Atikah Rozanah Niri"
    r2 = row.get("redaktur_2") or "Hayu Nur Mahron"
    pic_api = row["pic_api_name"]
    pic_ppac = row["pic_ppac_name"]
    default_pair = DEFAULT_BULLETIN_2027_ASSIGNMENTS.get(mo) if yr == 2027 else None
    is_customized = bool(
        default_pair
        and (
            pic_api != default_pair[0]
            or pic_ppac != default_pair[1]
            or r1 != "Atikah Rozanah Niri"
            or r2 != "Hayu Nur Mahron"
        )
    )

    return {
        "id": int(row["id"]),
        "year": yr,
        "month": mo,
        "month_label": MONTH_LABELS_SHORT_ID[mo - 1],
        "redaktur_1": r1,
        "redaktur_2": r2,
        "pic_api_id": int(row["pic_api_id"]),
        "pic_api_name": pic_api,
        "pic_ppac_name": pic_ppac,
        "is_customized": is_customized,
        "stage_draft_done": draft_done,
        "stage_draft_date": _serialize_date(row.get("stage_draft_date")),
        "stage_draft_overdue": draft_overdue,
        "stage_qc_done": qc_done,
        "stage_qc_date": _serialize_date(row.get("stage_qc_date")),
        "stage_qc_overdue": qc_overdue,
        "stage_dissem_done": dissem_done,
        "stage_dissem_date": _serialize_date(row.get("stage_dissem_date")),
        "stage_dissem_overdue": dissem_overdue,
        "dissem_channels": {k: bool(v) for k, v in channels.items()},
        "synced_entry_id": int(row["synced_entry_id"]) if row.get("synced_entry_id") is not None else None,
        "notes": row.get("notes"),
        "updated_at": _serialize_datetime(row.get("updated_at")),
    }


def list_bulletins(year: int = 2027, db_context_factory: Callable = get_db) -> Dict[str, Any]:
    ensure_logbook_tables_and_seed(db_context_factory)
    today_wib = datetime.now(WIB_TZ).date()
    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT * FROM logbook_bulletins
                WHERE year = %s
                ORDER BY month ASC
                """,
                (int(year),),
            )
            items = [_serialize_bulletin(r, today_wib) for r in cur.fetchall()]
    done_count = sum(1 for b in items if b["stage_dissem_done"])
    return {
        "year": int(year),
        "redaktur_1": items[0]["redaktur_1"] if items else "Atikah Rozanah Niri",
        "redaktur_2": items[0]["redaktur_2"] if items else "Hayu Nur Mahron",
        "items": items,
        "summary": {
            "total": len(items),
            "draft_done_count": sum(1 for b in items if b["stage_draft_done"]),
            "qc_done_count": sum(1 for b in items if b["stage_qc_done"]),
            "dissem_done_count": done_count,
            "completion_pct": round((done_count / len(items)) * 100.0, 1) if items else 0.0,
        },
    }


def update_bulletin(bulletin_id: int, payload: Dict[str, Any], db_context_factory: Callable = get_db) -> Dict[str, Any]:
    ensure_logbook_tables_and_seed(db_context_factory)
    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM logbook_bulletins WHERE id = %s", (int(bulletin_id),))
            existing = cur.fetchone()
            if not existing:
                raise ValueError(f"Buletin id={bulletin_id} tidak ditemukan.")

            def _opt_date(field: str):
                if field in payload:
                    return _coerce_date(payload[field]).isoformat() if payload[field] else None
                return _serialize_date(existing.get(field))

            draft_done = bool(payload.get("stage_draft_done", existing["stage_draft_done"]))
            qc_done = bool(payload.get("stage_qc_done", existing["stage_qc_done"]))
            dissem_done = bool(payload.get("stage_dissem_done", existing["stage_dissem_done"]))

            draft_dt = _opt_date("stage_draft_date")
            qc_dt = _opt_date("stage_qc_date")
            dissem_dt = _opt_date("stage_dissem_date")

            today_iso = datetime.now(WIB_TZ).date().isoformat()
            if draft_done and not draft_dt:
                draft_dt = today_iso
            if qc_done and not qc_dt:
                qc_dt = today_iso
            if dissem_done and not dissem_dt:
                dissem_dt = today_iso

            base_ch = _parse_json_dict(
                existing.get("dissem_channels_json"),
                {"wa": False, "email_40": False, "sih3_kepri": False, "web_stamet": False},
            )
            if "dissem_channels" in payload and payload["dissem_channels"] is not None:
                merged_ch = _parse_json_dict(payload["dissem_channels"], base_ch)
                clean_ch = {k: bool(v) for k, v in merged_ch.items()}
            else:
                clean_ch = {k: bool(v) for k, v in base_ch.items()}

            # Flexible PIC Tim API, PIC Tim PPAC & Redaktur reassignment (Sprint 3.5)
            pic_api_id = int(existing["pic_api_id"])
            pic_api_name = existing["pic_api_name"]
            if "pic_api_id" in payload and payload["pic_api_id"] is not None:
                new_pid = int(payload["pic_api_id"])
                cur.execute(
                    "SELECT id, full_name, short_name FROM logbook_personnel WHERE id = %s",
                    (new_pid,),
                )
                p_row = cur.fetchone()
                if not p_row:
                    raise ValueError(f"Personel PIC Tim API id={new_pid} tidak ditemukan.")
                pic_api_id = int(p_row["id"])
                # Resolve canonical name without degree suffix unless explicitly supplied
                pic_api_name = (p_row["full_name"] or p_row["short_name"]).split(",")[0].strip()

            if "pic_api_name" in payload and payload["pic_api_name"] is not None and str(payload["pic_api_name"]).strip():
                pic_api_name = str(payload["pic_api_name"]).strip()

            pic_ppac_name = existing["pic_ppac_name"]
            if "pic_ppac_name" in payload and payload["pic_ppac_name"] is not None:
                cand_ppac = str(payload["pic_ppac_name"]).strip()
                if not cand_ppac:
                    raise ValueError("Nama PIC Tim PPAC tidak boleh kosong.")
                pic_ppac_name = cand_ppac

            redaktur_1 = existing.get("redaktur_1") or "Atikah Rozanah Niri"
            if "redaktur_1" in payload and payload["redaktur_1"] is not None:
                cand_r1 = str(payload["redaktur_1"]).strip()
                if not cand_r1:
                    raise ValueError("Nama Redaktur 1 tidak boleh kosong.")
                redaktur_1 = cand_r1

            redaktur_2 = existing.get("redaktur_2") or "Hayu Nur Mahron"
            if "redaktur_2" in payload and payload["redaktur_2"] is not None:
                cand_r2 = str(payload["redaktur_2"]).strip()
                if not cand_r2:
                    raise ValueError("Nama Redaktur 2 tidak boleh kosong.")
                redaktur_2 = cand_r2

            cur.execute(
                """
                UPDATE logbook_bulletins
                SET pic_api_id = %s,
                    pic_api_name = %s,
                    pic_ppac_name = %s,
                    redaktur_1 = %s,
                    redaktur_2 = %s,
                    stage_draft_done = %s,
                    stage_draft_date = %s,
                    stage_qc_done = %s,
                    stage_qc_date = %s,
                    stage_dissem_done = %s,
                    stage_dissem_date = %s,
                    dissem_channels_json = %s,
                    notes = %s,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = %s
                """,
                (
                    pic_api_id,
                    pic_api_name,
                    pic_ppac_name,
                    redaktur_1,
                    redaktur_2,
                    1 if draft_done else 0,
                    draft_dt,
                    1 if qc_done else 0,
                    qc_dt,
                    1 if dissem_done else 0,
                    dissem_dt,
                    json.dumps(clean_ch, ensure_ascii=False),
                    payload.get("notes", existing.get("notes")),
                    int(bulletin_id),
                ),
            )
            cur.execute("SELECT * FROM logbook_bulletins WHERE id = %s", (int(bulletin_id),))
            updated = cur.fetchone()
    return _serialize_bulletin(updated)


def sync_bulletin_to_matrix(bulletin_id: int, db_context_factory: Callable = get_db) -> Dict[str, Any]:
    """
    1-click syncs completed `stage_dissem_done` bulletin into `logbook_entries` for `BUL_10`
    on `stage_dissem_date` with all 7 active Tim API personnel + auto-computed timeliness score.
    """
    ensure_logbook_tables_and_seed(db_context_factory)
    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM logbook_bulletins WHERE id = %s", (int(bulletin_id),))
            bul = cur.fetchone()
            if not bul:
                raise ValueError(f"Buletin id={bulletin_id} tidak ditemukan.")
            if not bul["stage_dissem_done"]:
                raise ValueError("Tahap Diseminasi harus ditandai selesai sebelum dicatat ke Logbook (BUL_10).")

            dissem_date = _serialize_date(bul.get("stage_dissem_date")) or date(
                int(bul["year"]), int(bul["month"]), min(20, calendar.monthrange(int(bul["year"]), int(bul["month"]))[1])
            ).isoformat()

            cur.execute("SELECT id FROM logbook_activities WHERE code = 'BUL_10' LIMIT 1")
            act = cur.fetchone()
            if not act:
                raise ValueError("Kegiatan BUL_10 tidak ditemukan.")
            bul10_id = int(act["id"])

            cur.execute("SELECT id FROM logbook_personnel WHERE is_active = TRUE ORDER BY sort_order ASC")
            all_pids = [int(r["id"]) for r in cur.fetchall()]

    ref_date = date(int(bul["year"]), int(bul["month"]), 1).isoformat()
    evidence = f"Buletin {MONTH_LABELS_SHORT_ID[int(bul['month']) - 1]} {bul['year']} (PIC API: {bul['pic_api_name']}, PPAC: {bul['pic_ppac_name']})"
    saved = upsert_logbook_entry(
        activity_id=bul10_id,
        entry_date=dissem_date,
        status="SELESAI",
        personnel_ids=all_pids,
        reference_date=ref_date,
        evidence_note=evidence,
        db_context_factory=db_context_factory,
    )
    entry_id = int(saved["entry"]["id"])

    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE logbook_bulletins SET synced_entry_id = %s, updated_at = CURRENT_TIMESTAMP WHERE id = %s",
                (entry_id, int(bulletin_id)),
            )
            cur.execute("SELECT * FROM logbook_bulletins WHERE id = %s", (int(bulletin_id),))
            updated_bul = cur.fetchone()

    return {
        "bulletin": _serialize_bulletin(updated_bul),
        "entry": saved["entry"],
        "preview": saved["preview"],
    }


# ==============================================================================
# 5. DASHBOARD SUMMARY ANALYTICS (GET /api/logbook/dashboard)
# ==============================================================================
def get_logbook_dashboard(
    year: int = 2027,
    month: int = 1,
    db_context_factory: Callable = get_db,
) -> Dict[str, Any]:
    ensure_logbook_tables_and_seed(db_context_factory)
    year, month, _, start_dt, end_dt = _validate_year_month(year, month)

    quarter_index = ((month - 1) // 3) + 1
    q_start_month = (quarter_index - 1) * 3 + 1
    q_end_month = q_start_month + 2
    q_start_dt = date(year, q_start_month, 1)
    q_end_dt = date(year, q_end_month, calendar.monthrange(year, q_end_month)[1])

    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, full_name, short_name, role, sort_order FROM logbook_personnel WHERE is_active = TRUE ORDER BY sort_order ASC"
            )
            personnel = [
                {
                    "id": int(r["id"]),
                    "full_name": r["full_name"],
                    "short_name": r["short_name"],
                    "role": r["role"],
                }
                for r in cur.fetchall()
            ]

            cur.execute("SELECT id, code, category, description, is_kpi_utama FROM logbook_activities WHERE is_active = TRUE")
            act_map = {int(r["id"]): r for r in cur.fetchall()}

            # All year entries for 12-month trend + quarter + active month
            cur.execute(
                """
                SELECT id, activity_id, entry_date, status, personnel_ids_json,
                       score_pct, exclude_from_kpi, kendala_category, kendala_note, paraf_status
                FROM logbook_entries
                WHERE YEAR(entry_date) = %s
                ORDER BY entry_date ASC
                """,
                (year,),
            )
            year_entries = cur.fetchall()

            # Pelayanan Data for the year (for quarter KPI #11 + external totals)
            cur.execute(
                """
                SELECT id, request_date, completed_date, sla_score_pct, personnel_ids_json
                FROM logbook_data_services
                WHERE YEAR(request_date) = %s
                """,
                (year,),
            )
            year_ds = cur.fetchall()

            # External activities for the year
            cur.execute(
                """
                SELECT id, activity_type, activity_date, personnel_ids_json
                FROM logbook_external_activities
                WHERE YEAR(activity_date) = %s
                """,
                (year,),
            )
            year_ext = cur.fetchall()

    # Bulletins & Inspections for the year
    bul_data = list_bulletins(year=year, db_context_factory=db_context_factory)
    insp_data = list_inspections(year=year, db_context_factory=db_context_factory)
    sched_data = get_duty_schedule(year=year, month=month, db_context_factory=db_context_factory)

    # 1) 12-Month Trend
    trend_buckets = {m: {"month": m, "label": MONTH_LABELS_SHORT_ID[m - 1], "selesai": 0, "kendala": 0, "total": 0} for m in range(1, 13)}
    cat_counts = {"HARIAN": 0, "DASARIAN": 0, "BULANAN": 0, "MUSIMAN": 0}
    month_entries_total = 0
    month_kendala_count = 0
    kendala_list: List[Dict[str, Any]] = []

    quarter_kpi_scores: List[float] = []
    # Per-person quarter progress
    person_q_scores: Dict[int, List[float]] = {p["id"]: [] for p in personnel}
    person_q_dates: Dict[int, set] = {p["id"]: set() for p in personnel}
    person_q_parts: Dict[int, int] = {p["id"]: 0 for p in personnel}

    for row in year_entries:
        ed = _coerce_date(row["entry_date"])
        act = act_map.get(int(row["activity_id"]))
        if not act:
            continue
        st = (row["status"] or "SELESAI").upper()
        pids = [int(x) for x in _parse_json_list(row.get("personnel_ids_json"))]

        b = trend_buckets[ed.month]
        b["total"] += 1
        if st == "KENDALA":
            b["kendala"] += 1
        else:
            b["selesai"] += 1

        if ed.month == month:
            month_entries_total += 1
            cat = (act["category"] or "HARIAN").upper()
            if cat in cat_counts:
                cat_counts[cat] += 1
            if st == "KENDALA":
                month_kendala_count += 1
                kendala_list.append(
                    {
                        "id": int(row["id"]),
                        "activity_id": int(row["activity_id"]),
                        "activity_code": act["code"],
                        "entry_date": ed.isoformat(),
                        "category": act["category"],
                        "activity_description": act["description"],
                        "kendala_category": row.get("kendala_category") or "Kendala",
                        "kendala_note": row.get("kendala_note") or "",
                        "exclude_from_kpi": bool(row.get("exclude_from_kpi", False)),
                        "paraf_status": row.get("paraf_status") or "PENDING",
                    }
                )

        # Quarter KPI & participation
        if q_start_dt <= ed <= q_end_dt:
            is_fm_excluded = (
                st == "KENDALA"
                and bool(row.get("exclude_from_kpi", False))
                and (row.get("paraf_status") or "PENDING").upper() == "APPROVED"
            )
            eff_score: Optional[float] = None
            if not is_fm_excluded:
                eff_score = float(row["score_pct"]) if row.get("score_pct") is not None else 0.0

            if bool(act["is_kpi_utama"]) and not is_fm_excluded and eff_score is not None:
                quarter_kpi_scores.append(eff_score)

            for pid in pids:
                if pid in person_q_parts:
                    person_q_parts[pid] += 1
                    person_q_dates[pid].add(ed.isoformat())
                    if bool(act["is_kpi_utama"]) and not is_fm_excluded and eff_score is not None:
                        person_q_scores[pid].append(eff_score)

    # Include Pelayanan Data SLA (#11 KPI Utama) in Quarter KPI average & personnel progress
    ds_month_count = 0
    for ds in year_ds:
        req_d = _coerce_date(ds["request_date"])
        if req_d.month == month:
            ds_month_count += 1
        if q_start_dt <= req_d <= q_end_dt:
            pids = [int(x) for x in _parse_json_list(ds.get("personnel_ids_json"))]
            sla = ds.get("sla_score_pct")
            if sla is not None:
                quarter_kpi_scores.append(float(sla))
            for pid in pids:
                if pid in person_q_parts:
                    person_q_parts[pid] += 1
                    person_q_dates[pid].add(req_d.isoformat())
                    if sla is not None:
                        person_q_scores[pid].append(float(sla))

    ext_month_count = 0
    for ext in year_ext:
        ad = _coerce_date(ext["activity_date"])
        if ad.month == month:
            ext_month_count += 1
        if q_start_dt <= ad <= q_end_dt:
            for pid in [int(x) for x in _parse_json_list(ext.get("personnel_ids_json"))]:
                if pid in person_q_parts:
                    person_q_parts[pid] += 1
                    person_q_dates[pid].add(ad.isoformat())

    insp_done_year = sum(1 for x in insp_data["items"] if x["status"] == "SELESAI")
    insp_month_done = sum(1 for x in insp_data["items"] if x["month"] == month and x["status"] == "SELESAI")

    external_total_year = len(year_ds) + len(year_ext) + insp_done_year
    external_month_count = ds_month_count + ext_month_count + insp_month_done

    quarter_kpi_avg_pct = (
        round(sum(quarter_kpi_scores) / len(quarter_kpi_scores), 2) if quarter_kpi_scores else None
    )

    category_composition = [
        {
            "category": cat,
            "count": cat_counts[cat],
            "pct": round((cat_counts[cat] / month_entries_total) * 100.0, 1) if month_entries_total else 0.0,
        }
        for cat in ("HARIAN", "DASARIAN", "BULANAN", "MUSIMAN")
    ]

    personnel_skp_progress = [
        {
            "id": p["id"],
            "short_name": p["short_name"],
            "full_name": p["full_name"],
            "role": p["role"],
            "kpi_avg_pct": round(sum(person_q_scores[p["id"]]) / len(person_q_scores[p["id"]]), 1)
            if person_q_scores[p["id"]]
            else None,
            "active_days": len(person_q_dates[p["id"]]),
            "participations": person_q_parts[p["id"]],
        }
        for p in personnel
    ]

    bul_done = bul_data["summary"]["dissem_done_count"]
    bul_total = max(1, bul_data["summary"]["total"]) if bul_data["summary"]["total"] else 12
    khusus_done = insp_data["summary"]["khusus_done_stations"]
    khusus_total = max(1, insp_data["summary"]["khusus_total_stations"]) if insp_data["summary"]["khusus_total_stations"] else 17
    rutin_done = insp_data["summary"]["rutin_done_count"]
    rutin_total = max(1, insp_data["summary"]["rutin_total_count"]) if insp_data["summary"]["rutin_total_count"] else 6
    insp_pct = round(((khusus_done / khusus_total) * 0.5 + (rutin_done / rutin_total) * 0.5) * 100.0, 1)

    personnel_duty_hours = [
        {
            "id": r["id"],
            "short_name": r["short_name"],
            "full_name": r["full_name"],
            "climate_hours": r["summary"]["klimat_hours"],
            "climate_days": r["summary"]["klimat_days"],
            "obs_days": r["summary"]["obs_days"],
            "obs_hours": r["summary"]["obs_hours"],
            "total_work_hours": r["summary"]["total_work_hours"],
        }
        for r in sched_data["rows"]
    ]

    return {
        "year": year,
        "month": month,
        "quarter_index": quarter_index,
        "kpis": {
            "month_entries_total": month_entries_total,
            "month_kendala_count": month_kendala_count,
            "quarter_index": quarter_index,
            "quarter_kpi_avg_pct": quarter_kpi_avg_pct,
            "quarter_kpi_evaluated": len(quarter_kpi_scores),
            "bulletin_done_count": bul_done,
            "bulletin_total": bul_data["summary"]["total"] or 12,
            "bulletin_pct": bul_data["summary"]["completion_pct"],
            "inspection_khusus_done_stations": khusus_done,
            "inspection_khusus_total_stations": insp_data["summary"]["khusus_total_stations"] or 17,
            "inspection_rutin_done_count": rutin_done,
            "inspection_rutin_total_count": insp_data["summary"]["rutin_total_count"] or 6,
            "inspection_pct": insp_pct,
            "external_total_year": external_total_year,
            "external_month_count": external_month_count,
        },
        "monthly_trend": [trend_buckets[m] for m in range(1, 13)],
        "category_composition": category_composition,
        "personnel_skp_progress": personnel_skp_progress,
        "personnel_duty_hours": personnel_duty_hours,
        "kendala_list": kendala_list,
    }


# ==============================================================================
# 6. READ-ONLY DSS-PIK ACTIVITY SUGGESTION BRIDGE
# ==============================================================================
def get_dsspik_suggestions(
    target_date: Optional[date | str] = None,
    db_context_factory: Callable = get_db,
) -> Dict[str, Any]:
    """
    Strictly READ-ONLY bridge checking existing DSS-PIK tables for operational work
    completed on `target_date` and returning unlogged Logbook activity suggestions.
    """
    ensure_logbook_tables_and_seed(db_context_factory)
    td = _coerce_date(target_date) if target_date else datetime.now(WIB_TZ).date()
    td_iso = td.isoformat()

    detected: List[Dict[str, Any]] = []
    with db_context_factory() as conn:
        with conn.cursor() as cur:
            # 1) Daily rainfall ingestion/records on target_date -> HARIAN_02
            try:
                cur.execute(
                    "SELECT COUNT(*) AS c FROM cews_rainfall_daily WHERE obs_date = %s",
                    (td_iso,),
                )
                cnt = int(cur.fetchone()["c"])
                if cnt > 0:
                    detected.append(
                        {
                            "activity_code": "HARIAN_02",
                            "reason": f"{cnt} data curah hujan harian tersimpan di DSS-PIK untuk {td_iso}",
                            "evidence_note": f"Tercatat {cnt} pos pada Pusat Data DSS-PIK ({td_iso})",
                        }
                    )
            except Exception:
                pass

            # 2) SPI generation jobs created on target_date -> BUL_05
            try:
                cur.execute(
                    "SELECT COUNT(*) AS c FROM cews_spi_generation_jobs WHERE DATE(created_at) = %s",
                    (td_iso,),
                )
                cnt = int(cur.fetchone()["c"])
                if cnt > 0:
                    detected.append(
                        {
                            "activity_code": "BUL_05",
                            "reason": f"{cnt} proses Generator SPI dijalankan di DSS-PIK pada {td_iso}",
                            "evidence_note": f"Generator SPI DSS-PIK ({td_iso})",
                        }
                    )
            except Exception:
                pass

            # 3) Official 80-Kecamatan warning output saved on target_date -> DAS_06
            try:
                cur.execute(
                    "SELECT COUNT(*) AS c FROM cews_regional_warning_decisions WHERE DATE(updated_at) = %s",
                    (td_iso,),
                )
                cnt = int(cur.fetchone()["c"])
                if cnt > 0:
                    detected.append(
                        {
                            "activity_code": "DAS_06",
                            "reason": f"Keputusan Peringatan Dini 80 Kecamatan diperbarui di DSS-PIK ({td_iso})",
                            "evidence_note": f"Generator Output 80 Kecamatan DSS-PIK ({td_iso})",
                        }
                    )
            except Exception:
                pass

            # 4) SIH3 publication logged on target_date -> DAS_10D
            try:
                cur.execute(
                    "SELECT COUNT(*) AS c FROM cews_sih3_publications WHERE DATE(created_at) = %s",
                    (td_iso,),
                )
                cnt = int(cur.fetchone()["c"])
                if cnt > 0:
                    detected.append(
                        {
                            "activity_code": "DAS_10D",
                            "reason": f"Publikasi SIH3 tercatat di DSS-PIK pada {td_iso}",
                            "evidence_note": f"Ekspor SIH3 DSS-PIK ({td_iso})",
                        }
                    )
            except Exception:
                pass

            if not detected:
                return {"date": td_iso, "suggestions": []}

            codes = [d["activity_code"] for d in detected]
            placeholders = ",".join(["%s"] * len(codes))
            cur.execute(
                f"SELECT id, code, category, description, autofill_rule FROM logbook_activities WHERE code IN ({placeholders})",
                tuple(codes),
            )
            act_by_code = {r["code"]: r for r in cur.fetchall()}

            cur.execute(
                "SELECT activity_id FROM logbook_entries WHERE entry_date = %s",
                (td_iso,),
            )
            already_logged = {int(r["activity_id"]) for r in cur.fetchall()}

            cur.execute(
                """
                SELECT s.personnel_id
                FROM logbook_duty_schedules s
                JOIN logbook_personnel p ON p.id = s.personnel_id
                WHERE s.duty_date = %s AND s.shift_code IN ('R', 'AK')
                ORDER BY p.sort_order ASC
                """,
                (td_iso,),
            )
            on_duty_ids = [int(r["personnel_id"]) for r in cur.fetchall()]

    suggestions = []
    for d in detected:
        act = act_by_code.get(d["activity_code"])
        if not act:
            continue
        aid = int(act["id"])
        if aid in already_logged:
            continue
        suggestions.append(
            {
                "activity_id": aid,
                "activity_code": act["code"],
                "category": act["category"],
                "description": act["description"],
                "entry_date": td_iso,
                "reason": d["reason"],
                "prefill_payload": {
                    "activity_id": aid,
                    "entry_date": td_iso,
                    "status": "SELESAI",
                    "personnel_ids": on_duty_ids,
                    "evidence_note": d["evidence_note"],
                },
            }
        )

    return {"date": td_iso, "suggestions": suggestions}


# ==============================================================================
# 7. SKP 35-ROW AGGREGATION ENGINE (GET /api/logbook/skp)
# ==============================================================================
TAMBAHAN_SKP_SPECS: List[Dict[str, Any]] = [
    {
        "code": "TAMB_01",
        "category": "TAMBAHAN",
        "description": "Pelayanan Data Klimatologi (Permohonan Instansi/Masyarakat)",
        "target": "Sesuai permohonan",
        "evidence_hint": "Surat balasan, Identitas pemohon, SKM, Logbook PTSP",
        "is_kpi_utama": True,
        "skp_multiplier": 1,
    },
    {
        "code": "TAMB_02",
        "category": "TAMBAHAN",
        "description": "Rapat & Koordinasi Teknis / Lintas Instansi",
        "target": "Sesuai penugasan",
        "evidence_hint": "Surat masuk, Surat tugas, Laporan",
        "is_kpi_utama": False,
        "skp_multiplier": 1,
    },
    {
        "code": "TAMB_03",
        "category": "TAMBAHAN",
        "description": "Narasumber / Sosialisasi / Diseminasi Eksternal",
        "target": "Sesuai undangan",
        "evidence_hint": "Surat masuk, Surat tugas, Identitas pemohon",
        "is_kpi_utama": False,
        "skp_multiplier": 1,
    },
    {
        "code": "TAMB_04",
        "category": "TAMBAHAN",
        "description": "Inspeksi & Pemeliharaan Pos Hujan Kerjasama (PHK)",
        "target": "7 kegiatan/tahun",
        "evidence_hint": "Surat tugas, Laporan inspeksi",
        "is_kpi_utama": False,
        "skp_multiplier": 1,
    },
    {
        "code": "TAMB_05",
        "category": "TAMBAHAN",
        "description": "Pengembangan Kompetensi (Diklat / Bimtek / Webinar)",
        "target": "20 JP/tahun",
        "evidence_hint": "Arsip registrasi, Materi, Laporan",
        "is_kpi_utama": False,
        "skp_multiplier": 1,
    },
    {
        "code": "TAMB_06",
        "category": "TAMBAHAN",
        "description": "Literasi Iklim / Publikasi Ilmiah / Karya Tulis",
        "target": "1x1",
        "evidence_hint": "Laporan, Bukti dukung",
        "is_kpi_utama": False,
        "skp_multiplier": 1,
    },
    {
        "code": "TAMB_07",
        "category": "TAMBAHAN",
        "description": "Dialog Kinerja & Pelaporan e-Kinerja ASN",
        "target": "4x1 (Triwulanan)",
        "evidence_hint": "Laporan, Bukti dukung",
        "is_kpi_utama": False,
        "skp_multiplier": 1,
    },
]


def _finalize_skp_row(
    row_no: int,
    code: str,
    category: str,
    description: str,
    target: str,
    evidence_hint: str,
    is_kpi_utama: bool,
    skp_multiplier: int,
    month_counts: Dict[int, int],
) -> Dict[str, Any]:
    months = {str(m): int(month_counts.get(m, 0)) for m in range(1, 13)}
    tw1 = sum(month_counts.get(m, 0) for m in (1, 2, 3))
    tw2 = sum(month_counts.get(m, 0) for m in (4, 5, 6))
    tw3 = sum(month_counts.get(m, 0) for m in (7, 8, 9))
    tw4 = sum(month_counts.get(m, 0) for m in (10, 11, 12))
    thn = tw1 + tw2 + tw3 + tw4
    return {
        "no": row_no,
        "code": code,
        "category": category,
        "description": description,
        "target": target or "—",
        "evidence_hint": evidence_hint or "—",
        "is_kpi_utama": bool(is_kpi_utama),
        "skp_multiplier": int(skp_multiplier),
        "months": months,
        "tw1": int(tw1),
        "tw2": int(tw2),
        "tw3": int(tw3),
        "tw4": int(tw4),
        "thn": int(thn),
    }


def get_logbook_skp(
    year: int = 2027,
    personnel_id: str = "ALL",
    db_context_factory: Callable = get_db,
) -> Dict[str, Any]:
    ensure_logbook_tables_and_seed(db_context_factory)
    if not (2020 <= int(year) <= 2100):
        raise ValueError("Tahun harus antara 2020 dan 2100.")
    yr = int(year)

    pid_filter: Optional[int] = None
    if personnel_id and str(personnel_id).upper() != "ALL":
        pid_filter = int(personnel_id)

    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, full_name, short_name, role FROM logbook_personnel WHERE is_active = TRUE ORDER BY sort_order ASC"
            )
            personnel = [
                {"id": int(r["id"]), "full_name": r["full_name"], "short_name": r["short_name"], "role": r["role"]}
                for r in cur.fetchall()
            ]

            # 28 parent matrix activities (exclude a/b/c/d sub-items from SKP row count)
            cur.execute(
                """
                SELECT id, code, category, description, is_kpi_utama,
                       skp_target_label, skp_multiplier, evidence_hint
                FROM logbook_activities
                WHERE is_active = TRUE AND parent_code IS NULL
                ORDER BY sort_order ASC, id ASC
                """
            )
            parent_acts = cur.fetchall()

            cur.execute(
                """
                SELECT activity_id, entry_date, status, personnel_ids_json
                FROM logbook_entries
                WHERE YEAR(entry_date) = %s AND status = 'SELESAI'
                """,
                (yr,),
            )
            entries = cur.fetchall()

            cur.execute(
                """
                SELECT request_date, completed_date, personnel_ids_json
                FROM logbook_data_services
                WHERE YEAR(request_date) = %s
                """,
                (yr,),
            )
            ds_rows = cur.fetchall()

            cur.execute(
                """
                SELECT activity_type, activity_date, personnel_ids_json
                FROM logbook_external_activities
                WHERE YEAR(activity_date) = %s
                """,
                (yr,),
            )
            ext_rows = cur.fetchall()

            cur.execute(
                """
                SELECT month, completed_date, status, tim_api_personnel_ids_json
                FROM logbook_inspections
                WHERE year = %s AND (status = 'SELESAI' OR completed_date IS NOT NULL)
                """,
                (yr,),
            )
            insp_rows = cur.fetchall()

    # Aggregate matrix entries by activity_id & month
    act_month_counts: Dict[int, Dict[int, int]] = {int(a["id"]): {m: 0 for m in range(1, 13)} for a in parent_acts}
    for e in entries:
        aid = int(e["activity_id"])
        if aid not in act_month_counts:
            continue
        pids = [int(x) for x in _parse_json_list(e.get("personnel_ids_json"))]
        if pid_filter is not None and pid_filter not in pids:
            continue
        mo = _coerce_date(e["entry_date"]).month
        act_month_counts[aid][mo] += 1

    rows: List[Dict[str, Any]] = []
    row_no = 1
    for a in parent_acts:
        aid = int(a["id"])
        mult = max(1, int(a.get("skp_multiplier") or 1))
        scaled = {m: act_month_counts[aid][m] * mult for m in range(1, 13)}
        rows.append(
            _finalize_skp_row(
                row_no=row_no,
                code=a["code"],
                category=a["category"],
                description=a["description"],
                target=a.get("skp_target_label") or ("12x1" if a["category"] == "BULANAN" else "36x1" if a["category"] == "DASARIAN" else "—"),
                evidence_hint=a.get("evidence_hint") or "Logbook / Arsip Produk",
                is_kpi_utama=bool(a["is_kpi_utama"]),
                skp_multiplier=mult,
                month_counts=scaled,
            )
        )
        row_no += 1

    # Aggregate 7 TAMBAHAN rows
    tamb_counts: Dict[str, Dict[int, int]] = {spec["code"]: {m: 0 for m in range(1, 13)} for spec in TAMBAHAN_SKP_SPECS}

    for ds in ds_rows:
        pids = [int(x) for x in _parse_json_list(ds.get("personnel_ids_json"))]
        if pid_filter is not None and pid_filter not in pids:
            continue
        mo = _coerce_date(ds["request_date"]).month
        tamb_counts["TAMB_01"][mo] += 1

    ext_code_map = {
        "KOORDINASI": "TAMB_02",
        "NARASUMBER": "TAMB_03",
        "KOMPETENSI": "TAMB_05",
        "LITERASI": "TAMB_06",
        "DIALOG_KINERJA": "TAMB_07",
        "EKINERJA": "TAMB_07",
    }
    for ext in ext_rows:
        pids = [int(x) for x in _parse_json_list(ext.get("personnel_ids_json"))]
        if pid_filter is not None and pid_filter not in pids:
            continue
        tcode = ext_code_map.get((ext.get("activity_type") or "").upper())
        if tcode:
            mo = _coerce_date(ext["activity_date"]).month
            tamb_counts[tcode][mo] += 1

    for insp in insp_rows:
        pids = [int(x) for x in _parse_json_list(insp.get("tim_api_personnel_ids_json"))]
        if pid_filter is not None and pid_filter not in pids:
            continue
        mo = _coerce_date(insp["completed_date"]).month if insp.get("completed_date") else int(insp["month"])
        tamb_counts["TAMB_04"][mo] += 1

    for spec in TAMBAHAN_SKP_SPECS:
        rows.append(
            _finalize_skp_row(
                row_no=row_no,
                code=spec["code"],
                category=spec["category"],
                description=spec["description"],
                target=spec["target"],
                evidence_hint=spec["evidence_hint"],
                is_kpi_utama=spec["is_kpi_utama"],
                skp_multiplier=spec["skp_multiplier"],
                month_counts=tamb_counts[spec["code"]],
            )
        )
        row_no += 1

    totals_months = {str(m): sum(r["months"][str(m)] for r in rows) for m in range(1, 13)}
    totals = {
        "months": totals_months,
        "tw1": sum(r["tw1"] for r in rows),
        "tw2": sum(r["tw2"] for r in rows),
        "tw3": sum(r["tw3"] for r in rows),
        "tw4": sum(r["tw4"] for r in rows),
        "thn": sum(r["thn"] for r in rows),
    }

    return {
        "year": yr,
        "personnel_id": str(personnel_id or "ALL"),
        "personnel": personnel,
        "rows": rows,
        "row_count": len(rows),
        "totals": totals,
    }


# ==============================================================================
# 8. MULTI-SHEET EXCEL E-KINERJA EXPORT (GET /api/logbook/export-excel)
# ==============================================================================
def build_logbook_excel_workbook(
    year: int = 2027,
    month: int = 1,
    db_context_factory: Callable = get_db,
) -> Tuple[bytes, str]:
    ensure_logbook_tables_and_seed(db_context_factory)
    year, month, days_in_month, _, _ = _validate_year_month(year, month)

    dash = get_logbook_dashboard(year=year, month=month, db_context_factory=db_context_factory)
    matrix = get_logbook_matrix(year=year, month=month, category="ALL", kpi_only=False, db_context_factory=db_context_factory)
    ds_data = list_data_services(year=year, db_context_factory=db_context_factory)
    ext_koor = list_external_activities(activity_type="KOORDINASI", year=year, db_context_factory=db_context_factory)
    ext_nara = list_external_activities(activity_type="NARASUMBER", year=year, db_context_factory=db_context_factory)
    ext_komp = list_external_activities(activity_type="KOMPETENSI", year=year, db_context_factory=db_context_factory)
    insp_data = list_inspections(year=year, db_context_factory=db_context_factory)
    bul_data = list_bulletins(year=year, db_context_factory=db_context_factory)
    sched_data = get_duty_schedule(year=year, month=month, db_context_factory=db_context_factory)
    skp_data = get_logbook_skp(year=year, personnel_id="ALL", db_context_factory=db_context_factory)

    wb = openpyxl.Workbook()
    # Styles
    font_title = Font(name="Calibri", size=13, bold=True, color="0F172A")
    font_sub = Font(name="Calibri", size=10, italic=True, color="475569")
    font_head = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    font_bold = Font(name="Calibri", size=10, bold=True, color="0F172A")
    font_body = Font(name="Calibri", size=10, color="1E293B")
    fill_head = PatternFill("solid", fgColor="1E3A5F")
    fill_subhead = PatternFill("solid", fgColor="E2E8F0")
    fill_accent = PatternFill("solid", fgColor="EFF6FF")
    thin_side = Side(style="thin", color="CBD5E1")
    border_all = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)
    align_center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    align_left = Alignment(horizontal="left", vertical="center", wrap_text=True)

    def _style_header_row(ws, row_idx: int, col_count: int):
        for c in range(1, col_count + 1):
            cell = ws.cell(row=row_idx, column=c)
            cell.font = font_head
            cell.fill = fill_head
            cell.alignment = align_center
            cell.border = border_all
        ws.row_dimensions[row_idx].height = 24

    def _auto_fit(ws, max_width: int = 44, min_width: int = 8):
        for col in ws.columns:
            col_letter = get_column_letter(col[0].column)
            best = min_width
            for cell in col:
                val = str(cell.value or "")
                best = max(best, min(max_width, len(val) + 3))
            ws.column_dimensions[col_letter].width = best

    # ------------------------------------------------------------------
    # Sheet 1: RINGKASAN
    # ------------------------------------------------------------------
    ws1 = wb.active
    ws1.title = "RINGKASAN"
    ws1["A1"] = f"RINGKASAN LOGBOOK OPERASIONAL & SKP — {MONTH_LABELS_SHORT_ID[month - 1].upper()} {year}"
    ws1["A1"].font = font_title
    ws1["A2"] = "BMKG Stasiun Meteorologi Kelas II Raja Haji Fisabilillah Tanjungpinang (Tim API)"
    ws1["A2"].font = font_sub

    kpis = dash["kpis"]
    kpi_rows = [
        ("Entri Logbook Bulan Ini", kpis["month_entries_total"], f"{kpis['month_kendala_count']} kendala"),
        (f"Rata-rata Skor KPI Utama (TW {kpis['quarter_index']})", f"{kpis['quarter_kpi_avg_pct']}%" if kpis["quarter_kpi_avg_pct"] is not None else "—", f"{kpis['quarter_kpi_evaluated']} evaluasi"),
        ("Progres Buletin 2027", f"{kpis['bulletin_done_count']} / {kpis['bulletin_total']}", f"{kpis['bulletin_pct']}%"),
        ("Progres Inspeksi PHK 2027", f"Khusus {kpis['inspection_khusus_done_stations']}/{kpis['inspection_khusus_total_stations']} pos · Rutin {kpis['inspection_rutin_done_count']}/{kpis['inspection_rutin_total_count']}", f"{kpis['inspection_pct']}%"),
        ("Kegiatan Layanan & Eksternal (Tahun)", kpis["external_total_year"], f"{kpis['external_month_count']} pada bulan aktif"),
    ]
    ws1.append([])
    ws1.append(["Indikator Operasional", "Nilai", "Keterangan"])
    _style_header_row(ws1, 4, 3)
    for k_label, k_val, k_note in kpi_rows:
        ws1.append([k_label, k_val, k_note])
        for c in range(1, 4):
            cell = ws1.cell(row=ws1.max_row, column=c)
            cell.font = font_bold if c == 2 else font_body
            cell.alignment = align_left if c == 1 else align_center
            cell.border = border_all

    ws1.append([])
    p_start = ws1.max_row + 1
    ws1.append(["Personel Tim API", f"Skor KPI TW {kpis['quarter_index']} (%)", "Hari Aktif (TW)", "Jam Klimat (R/AK)", "Hari OBS"])
    _style_header_row(ws1, p_start, 5)
    duty_by_id = {d["id"]: d for d in dash["personnel_duty_hours"]}
    for p in dash["personnel_skp_progress"]:
        d = duty_by_id.get(p["id"], {})
        ws1.append([
            p["full_name"],
            p["kpi_avg_pct"] if p["kpi_avg_pct"] is not None else "—",
            p["active_days"],
            d.get("climate_hours", 0.0),
            d.get("obs_days", 0),
        ])
        for c in range(1, 6):
            cell = ws1.cell(row=ws1.max_row, column=c)
            cell.font = font_body
            cell.alignment = align_left if c == 1 else align_center
            cell.border = border_all

    ws1.append([])
    k_start = ws1.max_row + 1
    ws1.append(["Tanggal", "Kategori", "Uraian Kegiatan", "Jenis Kendala", "Catatan", "Force Majeure", "Paraf"])
    _style_header_row(ws1, k_start, 7)
    for k in dash["kendala_list"]:
        ws1.append([
            k["entry_date"], k["category"], k["activity_description"],
            k["kendala_category"], k["kendala_note"],
            "Ya" if k["exclude_from_kpi"] else "Tidak", k["paraf_status"],
        ])
        for c in range(1, 8):
            cell = ws1.cell(row=ws1.max_row, column=c)
            cell.font = font_body
            cell.alignment = align_left if c in (3, 5) else align_center
            cell.border = border_all
    _auto_fit(ws1)

    # ------------------------------------------------------------------
    # Sheet 2: LOGBOOK_MATRIKS
    # ------------------------------------------------------------------
    ws2 = wb.create_sheet("LOGBOOK_MATRIKS")
    ws2["A1"] = f"MATRIKS LOGBOOK OPERASIONAL — {MONTH_LABELS_SHORT_ID[month - 1].upper()} {year}"
    ws2["A1"].font = font_title
    headers_m = ["Kode", "Kategori", "Deskripsi Kegiatan", "KPI", "Deadline"] + [str(d) for d in range(1, days_in_month + 1)]
    ws2.append([])
    ws2.append(headers_m)
    _style_header_row(ws2, 3, len(headers_m))
    entry_lookup = {(e["activity_id"], e["entry_date"]): e for e in matrix["entries"]}
    for act in matrix["activities"]:
        row_vals = [act["code"], act["category"], act["description"], "KPI" if act["is_kpi_utama"] else "", act["deadline_label"]]
        for d in range(1, days_in_month + 1):
            d_iso = f"{year:04d}-{month:02d}-{d:02d}"
            ent = entry_lookup.get((act["id"], d_iso))
            if not ent:
                row_vals.append("")
            elif ent["status"] == "KENDALA":
                fm = " [FM]" if ent["exclude_from_kpi"] else ""
                row_vals.append(f"KENDALA: {ent['kendala_category'] or ''}{fm}")
            else:
                pf = " ✓" if ent["paraf_status"] == "APPROVED" else ""
                sc = f" ({ent['score_pct']:.0f}%)" if ent["score_pct"] is not None else ""
                row_vals.append(f"{ent['personnel_names']}{sc}{pf}")
        ws2.append(row_vals)
        for c in range(1, len(headers_m) + 1):
            cell = ws2.cell(row=ws2.max_row, column=c)
            cell.font = font_body
            cell.alignment = align_left if c == 3 else align_center
            cell.border = border_all
    _auto_fit(ws2, max_width=36, min_width=6)

    # ------------------------------------------------------------------
    # Sheet 3: PELAYANAN_DATA
    # ------------------------------------------------------------------
    ws3 = wb.create_sheet("PELAYANAN_DATA")
    ws3["A1"] = f"REKAP PELAYANAN DATA KLIMATOLOGI — {year}"
    ws3["A1"].font = font_title
    ws3.append([])
    h3 = ["No", "Asal Instansi", "Tgl Permohonan (TP)", "Deskripsi Data", "Tgl Terlaksana (TT)", "Durasi (Hari)", "Skor SLA (%)", "Surat Balasan", "Identitas", "SKM", "Logbook PTSP", "Pelaksana", "Paraf"]
    ws3.append(h3)
    _style_header_row(ws3, 3, len(h3))
    for idx, it in enumerate(ds_data["items"], start=1):
        ws3.append([
            idx, it["agency_name"], it["request_date"], it["data_description"],
            it["completed_date"] or "—", it["duration_days"] if it["duration_days"] is not None else "—",
            it["sla_score_pct"] if it["sla_score_pct"] is not None else "—",
            "✓" if it["chk_surat_balasan"] else "—",
            "✓" if it["chk_identitas_pemohon"] else "—",
            "✓" if it["chk_skm"] else "—",
            "✓" if it["chk_logbook_ptsp"] else "—",
            it["personnel_names"], it["paraf_status"],
        ])
        for c in range(1, len(h3) + 1):
            cell = ws3.cell(row=ws3.max_row, column=c)
            cell.font = font_body
            cell.alignment = align_left if c in (2, 4) else align_center
            cell.border = border_all
    _auto_fit(ws3)

    # ------------------------------------------------------------------
    # Sheets 4, 5, 8: KOORDINASI, NARASUMBER, KOMPETENSI
    # ------------------------------------------------------------------
    def _write_ext_sheet(sheet_name: str, heading: str, items: List[Dict[str, Any]]):
        ws = wb.create_sheet(sheet_name)
        ws["A1"] = f"{heading} — {year}"
        ws["A1"].font = font_title
        ws.append([])
        hdr = ["No", "Tanggal", "Selesai", "Nama Kegiatan", "Topik", "Penyelenggara", "Kelengkapan Berkas", "Pelaksana", "Paraf"]
        ws.append(hdr)
        _style_header_row(ws, 3, len(hdr))
        for idx, it in enumerate(items, start=1):
            ws.append([
                idx, it["activity_date"], it["end_date"] or "—", it["title"],
                it["topic"], it["organizer"],
                f"{it['completeness_done']}/{it['completeness_total']}",
                it["personnel_names"], it["paraf_status"],
            ])
            for c in range(1, len(hdr) + 1):
                cell = ws.cell(row=ws.max_row, column=c)
                cell.font = font_body
                cell.alignment = align_left if c in (4, 5, 6) else align_center
                cell.border = border_all
        _auto_fit(ws)

    _write_ext_sheet("KOORDINASI", "REKAP KOORDINASI & RAPAT TEKNIS", ext_koor["items"])
    _write_ext_sheet("NARASUMBER", "REKAP NARASUMBER & DISEMINASI EKSTERNAL", ext_nara["items"])

    # ------------------------------------------------------------------
    # Sheet 6: INSPEKSI_PHK
    # ------------------------------------------------------------------
    ws6 = wb.create_sheet("INSPEKSI_PHK")
    ws6["A1"] = f"TRACKER INSPEKSI POS HUJAN KERJASAMA (PHK) — {year}"
    ws6["A1"].font = font_title
    ws6.append([])
    h6 = ["No", "Bulan", "Jenis", "Judul Kegiatan", "Lokasi Pos", "Tim Petugas", "Progres Item", "Surat Tugas", "Laporan", "Status", "Tgl Selesai", "Paraf"]
    ws6.append(h6)
    _style_header_row(ws6, 3, len(h6))
    for idx, it in enumerate(insp_data["items"], start=1):
        ws6.append([
            idx, MONTH_LABELS_SHORT_ID[it["month"] - 1], it["inspection_type"], it["title"],
            ", ".join(it["locations"]), it["assigned_team_text"],
            f"{it['work_done_count']}/{it['work_total_count']}",
            "✓" if it["chk_surat_tugas"] else "—",
            "✓" if it["chk_laporan_inspeksi"] else "—",
            it["status"], it["completed_date"] or "—", it["paraf_status"],
        ])
        for c in range(1, len(h6) + 1):
            cell = ws6.cell(row=ws6.max_row, column=c)
            cell.font = font_body
            cell.alignment = align_left if c in (4, 5, 6) else align_center
            cell.border = border_all
    _auto_fit(ws6)

    # ------------------------------------------------------------------
    # Sheet 7: BULETIN_2027
    # ------------------------------------------------------------------
    ws7 = wb.create_sheet("BULETIN_2027")
    ws7["A1"] = f"TRACKER PIC BULETIN CUACA & IKLIM — {year}"
    ws7["A1"].font = font_title
    ws7["A2"] = f"Redaktur: {bul_data['redaktur_1']} & {bul_data['redaktur_2']}"
    ws7["A2"].font = font_sub
    ws7.append([])
    h7 = ["Bulan", "PIC Tim API", "PIC Tim PPAC", "Draft (≤15)", "QC (≤18)", "Diseminasi (≤20)", "WA", "Email 40", "SIH3", "Web", "Sync BUL_10"]
    ws7.append(h7)
    _style_header_row(ws7, 4, len(h7))
    for it in bul_data["items"]:
        ch = it["dissem_channels"]
        ws7.append([
            it["month_label"], it["pic_api_name"], it["pic_ppac_name"],
            it["stage_draft_date"] if it["stage_draft_done"] else "Belum",
            it["stage_qc_date"] if it["stage_qc_done"] else "Belum",
            it["stage_dissem_date"] if it["stage_dissem_done"] else "Belum",
            "✓" if ch.get("wa") else "—",
            "✓" if ch.get("email_40") else "—",
            "✓" if ch.get("sih3_kepri") else "—",
            "✓" if ch.get("web_stamet") else "—",
            "Tercatat" if it["synced_entry_id"] else "Belum",
        ])
        for c in range(1, len(h7) + 1):
            cell = ws7.cell(row=ws7.max_row, column=c)
            cell.font = font_body
            cell.alignment = align_left if c in (2, 3) else align_center
            cell.border = border_all
    _auto_fit(ws7)

    # Sheet 8: KOMPETENSI
    _write_ext_sheet("KOMPETENSI", "REKAP PENGEMBANGAN KOMPETENSI", ext_komp["items"])

    # ------------------------------------------------------------------
    # Sheet 9: JADWAL_DINAS
    # ------------------------------------------------------------------
    ws9 = wb.create_sheet("JADWAL_DINAS")
    ws9["A1"] = f"JADWAL DINAS TIM API — {MONTH_LABELS_SHORT_ID[month - 1].upper()} {year}"
    ws9["A1"].font = font_title
    ws9.append([])
    h9 = ["Personel"] + [str(d) for d in range(1, days_in_month + 1)] + ["R", "AK", "Jam R/AK", "OBS", "Total Jam"]
    ws9.append(h9)
    _style_header_row(ws9, 3, len(h9))
    for p in sched_data["rows"]:
        vals = [p["full_name"]]
        for d in range(1, days_in_month + 1):
            vals.append(p["shifts"].get(f"{year:04d}-{month:02d}-{d:02d}", ""))
        s = p["summary"]
        vals.extend([s["r_days"], s["ak_days"], s["klimat_hours"], s["obs_days"], s["total_work_hours"]])
        ws9.append(vals)
        for c in range(1, len(h9) + 1):
            cell = ws9.cell(row=ws9.max_row, column=c)
            cell.font = font_body
            cell.alignment = align_left if c == 1 else align_center
            cell.border = border_all
    _auto_fit(ws9, max_width=32, min_width=5)

    # ------------------------------------------------------------------
    # Sheet 10: REKAP_SKP
    # ------------------------------------------------------------------
    ws10 = wb.create_sheet("REKAP_SKP")
    ws10["A1"] = f"REKAP SKP & E-KINERJA TIM API — TAHUN {year}"
    ws10["A1"].font = font_title
    ws10["A2"] = "Catatan: Fklim Bulanan (BUL_02) menerapkan pengali ×6 per laporan bulanan sesuai target 6x12."
    ws10["A2"].font = font_sub
    ws10.append([])
    h10 = ["No", "Kategori", "Deskripsi Kegiatan", "Target", "Bukti Dukung"] + MONTH_LABELS_SHORT_ID + ["TW1", "TW2", "TW3", "TW4", "THN"]
    ws10.append(h10)
    _style_header_row(ws10, 4, len(h10))
    for r in skp_data["rows"]:
        vals = [r["no"], r["category"], r["description"], r["target"], r["evidence_hint"]]
        vals.extend([r["months"][str(m)] for m in range(1, 13)])
        vals.extend([r["tw1"], r["tw2"], r["tw3"], r["tw4"], r["thn"]])
        ws10.append(vals)
        for c in range(1, len(h10) + 1):
            cell = ws10.cell(row=ws10.max_row, column=c)
            cell.font = font_bold if c >= len(h10) - 4 else font_body
            if c >= len(h10) - 4:
                cell.fill = fill_accent
            cell.alignment = align_left if c in (3, 5) else align_center
            cell.border = border_all

    # Total Row
    t = skp_data["totals"]
    tot_vals = ["", "TOTAL", "Jumlah Keseluruhan Output SKP", "", ""]
    tot_vals.extend([t["months"][str(m)] for m in range(1, 13)])
    tot_vals.extend([t["tw1"], t["tw2"], t["tw3"], t["tw4"], t["thn"]])
    ws10.append(tot_vals)
    for c in range(1, len(h10) + 1):
        cell = ws10.cell(row=ws10.max_row, column=c)
        cell.font = font_bold
        cell.fill = fill_subhead
        cell.alignment = align_left if c == 3 else align_center
        cell.border = border_all
    _auto_fit(ws10, max_width=40, min_width=6)

    buf = io.BytesIO()
    wb.save(buf)
    filename = f"Logbook_SKP_BMKG_Kepri_{year}_{month:02d}.xlsx"
    return buf.getvalue(), filename
