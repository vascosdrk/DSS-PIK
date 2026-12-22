"""
backend/forecast_adjustment_service.py
Non-Destructive Forecaster Inline Adjustment Layer for ECMWF Forecasts (Sprint 2.14).

Stores forecaster overrides in `ecmwf_forecast_adjustments` keyed uniquely by:
  (forecast_type, resolution, target_period, vintage, station_id)

NEVER modifies or overwrites raw ECMWF model records in `cews_forecast_deterministic_snapshot`
or `cews_forecast_snapshot`. Supports instant reset-to-raw by deleting the override row.

Downstream consumers automatically apply effective adjusted values when present:
- DeterministicForecastTable (`ecmwf_forecast_service.get_deterministic_forecast_data`)
- ProbabilityDataTable (`data_service.get_probability_data`)
- PSH, Verifikasi Summary, & GIS Prediksi (`climate_normals_service.load_forecast_ch_period`)
- Verifikasi Annual (`verification_service.get_annual_verification_summary`)
- Prediksi SPI (`spi_forecast_stitcher.load_station_dasarian_forecast_series`)
"""

from __future__ import annotations

import datetime as dt
import json
import math
from typing import Any, Callable, Dict, List, Optional, Tuple

from backend.database import get_db

WIB_TZ = dt.timezone(dt.timedelta(hours=7))
PROB_SUM_TOLERANCE = 0.1

_TABLE_ENSURED = False


def ensure_forecast_adjustments_table(db_context_factory: Callable = get_db) -> None:
    global _TABLE_ENSURED
    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS ecmwf_forecast_adjustments (
                    id                BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
                    forecast_type     VARCHAR(24)     NOT NULL,
                    resolution        VARCHAR(16)     NOT NULL,
                    target_period     VARCHAR(32)     NOT NULL,
                    vintage           VARCHAR(20)     NOT NULL DEFAULT '',
                    station_id        VARCHAR(32)     NOT NULL,
                    raw_payload       TEXT            NULL,
                    adjusted_payload  TEXT            NOT NULL,
                    note              VARCHAR(500)    NULL,
                    updated_by        VARCHAR(100)    NOT NULL DEFAULT 'OPERATOR_BMKG',
                    updated_at        DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                    PRIMARY KEY (id),
                    UNIQUE KEY uq_ecmwf_forecast_adj (forecast_type, resolution, target_period, vintage, station_id),
                    INDEX idx_ecmwf_adj_lookup (forecast_type, resolution, target_period, vintage)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                """
            )
    _TABLE_ENSURED = True


def _normalize_forecast_type(raw: str) -> str:
    val = str(raw or "").strip().upper()
    if val in ("DETERMINISTIC", "DETERMINISTIK", "ENSMEAN", "CH"):
        return "DETERMINISTIC"
    if val in ("PROBABILITY", "PROBABILITAS", "PROB"):
        return "PROBABILITY"
    raise ValueError(f"Tipe prakiraan tidak dikenal: '{raw}' (gunakan deterministic atau probability).")


def _normalize_resolution(raw: str) -> str:
    val = str(raw or "").strip().upper()
    if val in ("BULANAN", "MONTHLY", "MON"):
        return "BULANAN"
    return "DASARIAN"


def _normalize_target_period(period_id: str, resolution: str) -> str:
    pid = str(period_id or "").strip()
    if not pid:
        raise ValueError("target_period wajib diisi.")
    if resolution == "BULANAN":
        return pid[:7]
    return pid.lower()


def _normalize_vintage(vintage: Optional[str]) -> str:
    v = str(vintage or "").strip()
    if v.upper() in ("", "NONE", "NULL", "TIDAK_TERSEDIA"):
        return ""
    return v[:10]


def _validate_finite_float(val: Any, field_name: str) -> float:
    if val is None or isinstance(val, bool):
        raise ValueError(f"Nilai '{field_name}' wajib berupa angka yang valid.")
    try:
        f = float(val)
    except (TypeError, ValueError):
        raise ValueError(f"Nilai '{field_name}' harus berupa angka desimal yang valid.")
    if not math.isfinite(f):
        raise ValueError(f"Nilai '{field_name}' tidak boleh NaN atau tak terhingga.")
    return f


def validate_deterministic_value_mm(val: Any) -> float:
    f = _validate_finite_float(val, "value_mm")
    if f < 0.0:
        raise ValueError("Nilai curah hujan penyesuaian (value_mm) tidak boleh negatif (< 0).")
    return round(f, 4)


def validate_probability_terciles(bn: Any, n: Any, an: Any) -> Dict[str, float]:
    f_bn = _validate_finite_float(bn, "bn")
    f_n = _validate_finite_float(n, "n")
    f_an = _validate_finite_float(an, "an")
    for label, v in (("BN", f_bn), ("N", f_n), ("AN", f_an)):
        if v < 0.0 or v > 100.0:
            raise ValueError(f"Nilai probabilitas {label} harus berada dalam rentang 0–100% (diterima: {v}).")
    total = f_bn + f_n + f_an
    if abs(total - 100.0) > PROB_SUM_TOLERANCE:
        raise ValueError(
            f"Total probabilitas BN + N + AN harus 100% (toleransi ±{PROB_SUM_TOLERANCE}%). "
            f"Total saat ini: {total:.2f}%."
        )
    return {
        "bn": round(f_bn, 2),
        "n": round(f_n, 2),
        "an": round(f_an, 2),
    }


def _parse_json_safe(raw: Any) -> Any:
    if raw is None:
        return None
    if isinstance(raw, (dict, list, float, int)):
        return raw
    try:
        return json.loads(str(raw))
    except Exception:
        return None


def _lookup_raw_deterministic_value(
    cur,
    resolution: str,
    target_period: str,
    vintage: str,
    station_id: str,
) -> Optional[Dict[str, Any]]:
    try:
        parts = target_period.split("-")
        t_year = int(parts[0])
        t_month = int(parts[1])
        t_das = int(parts[2].replace("das", "")) if (resolution == "DASARIAN" and len(parts) >= 3) else 0
    except Exception:
        return None

    sql = """
        SELECT value_mm, adjustment_status, issue_date, source_column
        FROM cews_forecast_deterministic_snapshot
        WHERE UPPER(forecast_resolution) = %s
          AND target_year = %s AND target_month = %s AND target_dasarian = %s
          AND UPPER(station_id) = %s
          AND COALESCE(is_voided, 0) = 0
    """
    params: List[Any] = [resolution, t_year, t_month, t_das, station_id]
    if vintage:
        sql += " AND issue_date = %s"
        params.append(vintage)
    sql += (
        " ORDER BY issue_date DESC, "
        " CASE WHEN UPPER(COALESCE(adjustment_status, 'REGULAR')) = 'ADJUSTED' THEN 0 ELSE 1 END ASC, "
        " id DESC LIMIT 1"
    )
    try:
        cur.execute(sql, tuple(params))
        row = cur.fetchone()
        if row and row.get("value_mm") is not None:
            return {
                "value_mm": round(float(row["value_mm"]), 4),
                "adjustment_status": str(row.get("adjustment_status") or "REGULAR").upper(),
                "issue_date": str(row.get("issue_date") or vintage),
                "source_column": row.get("source_column"),
            }
    except Exception:
        pass
    return None


def _lookup_raw_probability_snapshot(
    cur,
    resolution: str,
    target_period: str,
    vintage: str,
    station_id: str,
) -> Optional[Dict[str, Any]]:
    try:
        parts = target_period.split("-")
        t_year = int(parts[0])
        t_month = int(parts[1])
        t_das = int(parts[2].replace("das", "")) if (resolution == "DASARIAN" and len(parts) >= 3) else 1
    except Exception:
        return None

    try:
        if resolution == "DASARIAN":
            sql = """
                SELECT forecast_parameter, probability_value
                FROM cews_forecast_snapshot
                WHERE UPPER(forecast_resolution) = 'DASARIAN'
                  AND target_year = %s AND target_month = %s AND target_dasarian = %s
                  AND UPPER(station_id) = %s
            """
            params: List[Any] = [t_year, t_month, t_das, station_id]
        else:
            sql = """
                SELECT forecast_parameter, probability_value
                FROM cews_forecast_snapshot
                WHERE UPPER(forecast_resolution) = 'BULANAN'
                  AND target_year = %s AND target_month = %s AND (target_dasarian = 0 OR target_dasarian = 1)
                  AND UPPER(station_id) = %s
            """
            params = [t_year, t_month, station_id]
        if vintage:
            sql += " AND issue_date = %s"
            params.append(vintage)
        cur.execute(sql, tuple(params))
        rows = cur.fetchall() or []
        if not rows:
            return None
        out: Dict[str, Any] = {}
        for r in rows:
            p = str(r.get("forecast_parameter") or "").strip()
            if p and r.get("probability_value") is not None:
                out[p] = float(r["probability_value"])
        return out or None
    except Exception:
        return None


def upsert_deterministic_adjustments(
    items: List[Dict[str, Any]],
    operator: str = "OPERATOR_BMKG",
    db_context_factory: Callable = get_db,
) -> Dict[str, Any]:
    """Save or update one or more deterministic CH (mm) forecaster overrides non-destructively."""
    if not items:
        raise ValueError("Minimal satu item penyesuaian deterministik diperlukan.")

    ensure_forecast_adjustments_table(db_context_factory=db_context_factory)
    saved_items: List[Dict[str, Any]] = []
    now_wib = dt.datetime.now(WIB_TZ).strftime("%Y-%m-%d %H:%M:%S")

    with db_context_factory() as conn:
        with conn.cursor() as cur:
            for item in items:
                res = _normalize_resolution(item.get("resolution") or "DASARIAN")
                t_period = _normalize_target_period(item.get("target_period") or "", res)
                vintage = _normalize_vintage(item.get("vintage") or item.get("issue_date"))
                sid = str(item.get("station_id") or "").strip().upper()
                if not sid:
                    raise ValueError("station_id wajib diisi.")
                adj_mm = validate_deterministic_value_mm(item.get("value_mm"))
                note = str(item.get("note") or "").strip()[:500] or None

                # Preserve existing raw_payload if already captured on an earlier adjustment
                cur.execute(
                    """
                    SELECT raw_payload
                    FROM ecmwf_forecast_adjustments
                    WHERE forecast_type = 'DETERMINISTIC'
                      AND resolution = %s AND target_period = %s
                      AND vintage = %s AND station_id = %s
                    LIMIT 1
                    """,
                    (res, t_period, vintage, sid),
                )
                existing_row = cur.fetchone()
                raw_payload = _parse_json_safe(existing_row.get("raw_payload")) if existing_row else None
                if raw_payload is None:
                    if item.get("raw_value_mm") is not None:
                        raw_payload = {"value_mm": round(float(item["raw_value_mm"]), 4)}
                    else:
                        raw_payload = _lookup_raw_deterministic_value(cur, res, t_period, vintage, sid)

                adj_payload = {"value_mm": adj_mm}
                cur.execute(
                    """
                    INSERT INTO ecmwf_forecast_adjustments (
                        forecast_type, resolution, target_period, vintage, station_id,
                        raw_payload, adjusted_payload, note, updated_by, updated_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON DUPLICATE KEY UPDATE
                        raw_payload = COALESCE(raw_payload, VALUES(raw_payload)),
                        adjusted_payload = VALUES(adjusted_payload),
                        note = VALUES(note),
                        updated_by = VALUES(updated_by),
                        updated_at = VALUES(updated_at)
                    """,
                    (
                        "DETERMINISTIC",
                        res,
                        t_period,
                        vintage,
                        sid,
                        json.dumps(raw_payload, ensure_ascii=False) if raw_payload is not None else None,
                        json.dumps(adj_payload, ensure_ascii=False),
                        note,
                        operator,
                        now_wib,
                    ),
                )
                saved_items.append(
                    {
                        "forecast_type": "DETERMINISTIC",
                        "resolution": res,
                        "target_period": t_period,
                        "vintage": vintage,
                        "station_id": sid,
                        "raw_value": raw_payload.get("value_mm") if isinstance(raw_payload, dict) else None,
                        "adjusted_value": adj_mm,
                        "note": note,
                        "updated_by": operator,
                        "updated_at": now_wib,
                    }
                )

    return {
        "status": "OK",
        "saved_count": len(saved_items),
        "items": saved_items,
    }


def upsert_probability_adjustments(
    items: List[Dict[str, Any]],
    operator: str = "OPERATOR_BMKG",
    db_context_factory: Callable = get_db,
) -> Dict[str, Any]:
    """
    Save or update probabilistic BN/N/AN (%) forecaster overrides non-destructively.
    Strictly validates each tercile in 0..100 and sum == 100% within ±0.1% tolerance.
    """
    if not items:
        raise ValueError("Minimal satu item penyesuaian probabilitas diperlukan.")

    ensure_forecast_adjustments_table(db_context_factory=db_context_factory)
    saved_items: List[Dict[str, Any]] = []
    now_wib = dt.datetime.now(WIB_TZ).strftime("%Y-%m-%d %H:%M:%S")

    with db_context_factory() as conn:
        with conn.cursor() as cur:
            for item in items:
                res = _normalize_resolution(item.get("resolution") or "DASARIAN")
                t_period = _normalize_target_period(item.get("target_period") or "", res)
                vintage = _normalize_vintage(item.get("vintage") or item.get("issue_date"))
                sid = str(item.get("station_id") or "").strip().upper()
                if not sid:
                    raise ValueError("station_id wajib diisi.")

                terciles = validate_probability_terciles(item.get("bn"), item.get("n"), item.get("an"))
                adj_payload: Dict[str, Any] = dict(terciles)

                # Optional threshold probability overrides (each validated in 0..100 if supplied)
                for opt_key in ("pb20", "pa150", "pa200", "pa300", "pm300", "pm400", "pm500"):
                    if item.get(opt_key) is not None:
                        v = _validate_finite_float(item[opt_key], opt_key)
                        if v < 0.0 or v > 100.0:
                            raise ValueError(f"Nilai {opt_key} harus dalam rentang 0–100%.")
                        adj_payload[opt_key] = round(v, 2)

                note = str(item.get("note") or "").strip()[:500] or None

                cur.execute(
                    """
                    SELECT raw_payload
                    FROM ecmwf_forecast_adjustments
                    WHERE forecast_type = 'PROBABILITY'
                      AND resolution = %s AND target_period = %s
                      AND vintage = %s AND station_id = %s
                    LIMIT 1
                    """,
                    (res, t_period, vintage, sid),
                )
                existing_row = cur.fetchone()
                raw_payload = _parse_json_safe(existing_row.get("raw_payload")) if existing_row else None
                if raw_payload is None:
                    raw_payload = item.get("raw_payload") or _lookup_raw_probability_snapshot(
                        cur, res, t_period, vintage, sid
                    )

                cur.execute(
                    """
                    INSERT INTO ecmwf_forecast_adjustments (
                        forecast_type, resolution, target_period, vintage, station_id,
                        raw_payload, adjusted_payload, note, updated_by, updated_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON DUPLICATE KEY UPDATE
                        raw_payload = COALESCE(raw_payload, VALUES(raw_payload)),
                        adjusted_payload = VALUES(adjusted_payload),
                        note = VALUES(note),
                        updated_by = VALUES(updated_by),
                        updated_at = VALUES(updated_at)
                    """,
                    (
                        "PROBABILITY",
                        res,
                        t_period,
                        vintage,
                        sid,
                        json.dumps(raw_payload, ensure_ascii=False) if raw_payload is not None else None,
                        json.dumps(adj_payload, ensure_ascii=False),
                        note,
                        operator,
                        now_wib,
                    ),
                )
                saved_items.append(
                    {
                        "forecast_type": "PROBABILITY",
                        "resolution": res,
                        "target_period": t_period,
                        "vintage": vintage,
                        "station_id": sid,
                        "raw_value": raw_payload,
                        "adjusted_value": adj_payload,
                        "note": note,
                        "updated_by": operator,
                        "updated_at": now_wib,
                    }
                )

    return {
        "status": "OK",
        "saved_count": len(saved_items),
        "items": saved_items,
    }


def delete_forecast_adjustment(
    forecast_type: str,
    resolution: str,
    target_period: str,
    station_id: str,
    vintage: Optional[str] = None,
    db_context_factory: Callable = get_db,
) -> Dict[str, Any]:
    """Reset an adjusted forecast cell/row back to its original raw ECMWF model value."""
    ftype = _normalize_forecast_type(forecast_type)
    res = _normalize_resolution(resolution)
    t_period = _normalize_target_period(target_period, res)
    v_norm = _normalize_vintage(vintage)
    sid = str(station_id or "").strip().upper()
    if not sid:
        raise ValueError("station_id wajib diisi untuk reset penyesuaian.")

    ensure_forecast_adjustments_table(db_context_factory=db_context_factory)
    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                DELETE FROM ecmwf_forecast_adjustments
                WHERE forecast_type = %s
                  AND resolution = %s
                  AND target_period = %s
                  AND vintage = %s
                  AND station_id = %s
                """,
                (ftype, res, t_period, v_norm, sid),
            )
            deleted = int(cur.rowcount or 0)

    return {
        "status": "OK",
        "deleted": deleted,
        "forecast_type": ftype,
        "resolution": res,
        "target_period": t_period,
        "vintage": v_norm,
        "station_id": sid,
    }


def get_adjustments_map(
    forecast_type: str,
    resolution: str,
    target_period: str,
    vintage: Optional[str] = None,
    db_context_factory: Callable = get_db,
) -> Dict[str, Dict[str, Any]]:
    """
    Fast lookup of active adjustments keyed by uppercase `station_id` for a given
    (forecast_type, resolution, target_period, vintage). Gracefully returns `{}` if
    the override table has not been created yet.
    """
    ftype = _normalize_forecast_type(forecast_type)
    res = _normalize_resolution(resolution)
    t_period = _normalize_target_period(target_period, res)
    v_norm = _normalize_vintage(vintage)

    out: Dict[str, Dict[str, Any]] = {}
    try:
        with db_context_factory() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT station_id, raw_payload, adjusted_payload, note, updated_by, updated_at
                    FROM ecmwf_forecast_adjustments
                    WHERE forecast_type = %s
                      AND resolution = %s
                      AND target_period = %s
                      AND vintage = %s
                    """,
                    (ftype, res, t_period, v_norm),
                )
                for r in cur.fetchall() or []:
                    sid = str(r["station_id"]).strip().upper()
                    upd_at = r.get("updated_at")
                    out[sid] = {
                        "raw_payload": _parse_json_safe(r.get("raw_payload")),
                        "adjusted_payload": _parse_json_safe(r.get("adjusted_payload")) or {},
                        "note": r.get("note"),
                        "updated_by": r.get("updated_by"),
                        "updated_at": upd_at.isoformat() if hasattr(upd_at, "isoformat") else (str(upd_at) if upd_at else None),
                    }
    except Exception:
        return {}
    return out


def get_deterministic_overrides_bulk(
    resolution: str,
    target_year: Optional[int] = None,
    vintage: Optional[str] = None,
    db_context_factory: Callable = get_db,
) -> Dict[Tuple[str, str, str], float]:
    """
    Bulk lookup returning `{(target_period, vintage, station_id): value_mm}` for
    annual verification and SPI forecast stitching.
    """
    res = _normalize_resolution(resolution)
    out: Dict[Tuple[str, str, str], float] = {}
    try:
        with db_context_factory() as conn:
            with conn.cursor() as cur:
                sql = """
                    SELECT target_period, vintage, station_id, adjusted_payload
                    FROM ecmwf_forecast_adjustments
                    WHERE forecast_type = 'DETERMINISTIC'
                      AND resolution = %s
                """
                params: List[Any] = [res]
                if target_year is not None:
                    sql += " AND target_period LIKE %s"
                    params.append(f"{int(target_year):04d}-%")
                if vintage:
                    sql += " AND vintage = %s"
                    params.append(_normalize_vintage(vintage))
                cur.execute(sql, tuple(params))
                for r in cur.fetchall() or []:
                    adj = _parse_json_safe(r.get("adjusted_payload")) or {}
                    if adj.get("value_mm") is not None:
                        key = (
                            str(r["target_period"]).strip().lower(),
                            str(r.get("vintage") or "").strip()[:10],
                            str(r["station_id"]).strip().upper(),
                        )
                        out[key] = float(adj["value_mm"])
    except Exception:
        return {}
    return out
