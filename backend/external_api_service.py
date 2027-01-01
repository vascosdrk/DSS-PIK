"""
backend/external_api_service.py
Lightweight Read-Only External Rainfall API Service for DSS-PIK BMKG Kepulauan Riau (Sprint 2.14).

Provides:
1. Revocable read-only API keys stored hashed (SHA-256) in `external_api_keys`
   with constant-time verification via `hmac.compare_digest` and optional bootstrap
   fallback via `CEWS_EXTERNAL_API_KEY` env var.
2. Read-only canonical 57-station catalog (`GET /api/external/v1/stations`).
3. Read-only rainfall query engine (`GET /api/external/v1/rainfall`) supporting:
   - Station / region filters (`station_id`, `region`)
   - Period / full-series filters (`start_date`, `end_date`, `series=range|all`)
   - Safety guard rejecting unfiltered `series=all` + `agg=daily`
   - Aggregation modes (`daily`, `dekadal`, `monthly`, `sum`)
   - Output formats (`json`, `csv` with UTF-8 BOM for direct Excel import)
"""

from __future__ import annotations

import calendar
import csv
import datetime as dt
import hashlib
import hmac
import io
import os
import secrets
from typing import Any, Callable, Dict, List, Optional, Tuple

from backend.config import INSTITUTION_NAME
from backend.database import get_db

WIB_TZ = dt.timezone(dt.timedelta(hours=7))

VALID_AGG_MODES = frozenset({"daily", "dekadal", "monthly", "sum"})
VALID_SERIES_MODES = frozenset({"range", "all"})
VALID_FORMATS = frozenset({"json", "csv"})


def ensure_external_api_keys_table(db_context_factory: Callable = get_db) -> None:
    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS external_api_keys (
                    id            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
                    key_name      VARCHAR(120)    NOT NULL,
                    key_hash      CHAR(64)        NOT NULL,
                    key_prefix    VARCHAR(20)     NOT NULL,
                    is_active     TINYINT(1)      NOT NULL DEFAULT 1,
                    created_by    VARCHAR(100)    NOT NULL DEFAULT 'OPERATOR_BMKG',
                    created_at    DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    last_used_at  DATETIME        NULL,
                    revoked_at    DATETIME        NULL,
                    PRIMARY KEY (id),
                    UNIQUE KEY uq_external_api_key_hash (key_hash),
                    INDEX idx_external_api_key_active (is_active)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                """
            )


def _hash_api_key(plaintext: str) -> str:
    return hashlib.sha256(plaintext.encode("utf-8")).hexdigest()


def _format_dt_wib(val: Any) -> Optional[str]:
    if val is None:
        return None
    if isinstance(val, str):
        return val
    if isinstance(val, dt.datetime):
        aware = val.replace(tzinfo=WIB_TZ) if val.tzinfo is None else val.astimezone(WIB_TZ)
        return aware.isoformat()
    return str(val)


def create_external_api_key(
    key_name: str,
    created_by: str = "OPERATOR_BMKG",
    db_context_factory: Callable = get_db,
) -> Dict[str, Any]:
    clean_name = str(key_name or "").strip()[:120]
    if not clean_name:
        raise ValueError("Nama kunci akses API wajib diisi.")

    ensure_external_api_keys_table(db_context_factory=db_context_factory)
    plaintext = f"dsspik_{secrets.token_urlsafe(28)}"
    key_hash = _hash_api_key(plaintext)
    key_prefix = plaintext[:14]
    now_str = dt.datetime.now(WIB_TZ).strftime("%Y-%m-%d %H:%M:%S")

    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO external_api_keys (
                    key_name, key_hash, key_prefix, is_active, created_by, created_at
                ) VALUES (%s, %s, %s, 1, %s, %s)
                """,
                (clean_name, key_hash, key_prefix, created_by, now_str),
            )
            key_id = int(cur.lastrowid or 0)

    return {
        "id": key_id,
        "key_name": clean_name,
        "key_prefix": key_prefix,
        "api_key": plaintext,  # Shown ONCE upon creation
        "is_active": True,
        "created_by": created_by,
        "created_at": now_str,
    }


def list_external_api_keys(db_context_factory: Callable = get_db) -> Dict[str, Any]:
    ensure_external_api_keys_table(db_context_factory=db_context_factory)
    items: List[Dict[str, Any]] = []
    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, key_name, key_prefix, is_active, created_by,
                       created_at, last_used_at, revoked_at
                FROM external_api_keys
                ORDER BY is_active DESC, id DESC
                """
            )
            for r in cur.fetchall() or []:
                items.append(
                    {
                        "id": int(r["id"]),
                        "key_name": r["key_name"],
                        "key_prefix": r["key_prefix"],
                        "is_active": bool(r["is_active"]),
                        "created_by": r.get("created_by") or "OPERATOR_BMKG",
                        "created_at": _format_dt_wib(r.get("created_at")),
                        "last_used_at": _format_dt_wib(r.get("last_used_at")),
                        "revoked_at": _format_dt_wib(r.get("revoked_at")),
                    }
                )

    env_key_configured = bool(os.environ.get("CEWS_EXTERNAL_API_KEY", "").strip())
    return {
        "status": "OK",
        "total_keys": len(items),
        "active_keys": sum(1 for k in items if k["is_active"]),
        "env_bootstrap_key_configured": env_key_configured,
        "keys": items,
    }


def revoke_external_api_key(key_id: int, db_context_factory: Callable = get_db) -> Dict[str, Any]:
    ensure_external_api_keys_table(db_context_factory=db_context_factory)
    now_str = dt.datetime.now(WIB_TZ).strftime("%Y-%m-%d %H:%M:%S")
    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE external_api_keys
                SET is_active = 0, revoked_at = %s
                WHERE id = %s
                """,
                (now_str, int(key_id)),
            )
            affected = int(cur.rowcount or 0)
    if affected == 0:
        raise FileNotFoundError(f"Kunci akses API ID {key_id} tidak ditemukan.")
    return {"status": "OK", "revoked_id": int(key_id), "revoked_at": now_str}


def verify_external_api_key(
    provided_key: Optional[str],
    db_context_factory: Callable = get_db,
) -> Optional[Dict[str, Any]]:
    """
    Validate a read-only external API key using constant-time `hmac.compare_digest`.
    Supports both DB-managed active keys and optional `CEWS_EXTERNAL_API_KEY` env fallback.
    Returns key metadata dict if valid, or None if missing/invalid/revoked.
    """
    candidate = str(provided_key or "").strip()
    if not candidate:
        return None

    # 1. Optional bootstrap env fallback
    env_key = os.environ.get("CEWS_EXTERNAL_API_KEY", "").strip()
    if env_key and hmac.compare_digest(candidate, env_key):
        return {
            "id": 0,
            "key_name": "ENV_BOOTSTRAP_KEY",
            "key_prefix": candidate[:10],
            "source": "env",
        }

    # 2. DB-managed active keys (constant-time SHA-256 comparison)
    candidate_hash = _hash_api_key(candidate)
    try:
        ensure_external_api_keys_table(db_context_factory=db_context_factory)
        with db_context_factory() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, key_name, key_prefix, key_hash
                    FROM external_api_keys
                    WHERE is_active = 1
                    """
                )
                matched_row = None
                for row in cur.fetchall() or []:
                    stored_hash = str(row.get("key_hash") or "")
                    if stored_hash and hmac.compare_digest(candidate_hash, stored_hash):
                        matched_row = row
                        break

                if matched_row is not None:
                    now_str = dt.datetime.now(WIB_TZ).strftime("%Y-%m-%d %H:%M:%S")
                    try:
                        cur.execute(
                            "UPDATE external_api_keys SET last_used_at = %s WHERE id = %s",
                            (now_str, int(matched_row["id"])),
                        )
                    except Exception:
                        pass
                    return {
                        "id": int(matched_row["id"]),
                        "key_name": matched_row["key_name"],
                        "key_prefix": matched_row["key_prefix"],
                        "source": "db",
                    }
    except Exception:
        return None
    return None


def _load_canonical_stations_catalog() -> List[Dict[str, Any]]:
    from backend.config import ARG_STATION_IDS
    from backend.data_service import get_station_metadata_df

    df = get_station_metadata_df()
    out: List[Dict[str, Any]] = []
    for _, row in df.iterrows():
        sid = str(row["station_id"]).strip().upper()
        sname = str(row["station_name"]).strip()
        kab = str(row.get("regency") or row.get("kabupaten") or "").strip()
        is_arg = (sid in ARG_STATION_IDS) or sid.endswith("B") or ("ARG" in sname.upper())
        short_region = kab
        for prefix in ("Kabupaten ", "Kab. ", "Kota "):
            if short_region.startswith(prefix):
                short_region = short_region[len(prefix):].strip()
                break
        lat_val = float(row["latitude"]) if row.get("latitude") is not None else None
        lon_val = float(row["longitude"]) if row.get("longitude") is not None else None
        out.append(
            {
                "station_id": sid,
                "station_code": sid,
                "station_name": sname,
                "region": short_region or kab,
                "kabupaten_kota": kab,
                "lat": round(lat_val, 6) if lat_val is not None else None,
                "lon": round(lon_val, 6) if lon_val is not None else None,
                "station_type": "ARG" if is_arg else "MANUAL",
                "status": "AKTIF",
            }
        )
    return out


def _matches_region(station: Dict[str, Any], region_query: str) -> bool:
    q = region_query.strip().lower()
    if not q:
        return True
    reg = (station.get("region") or "").lower()
    kab = (station.get("kabupaten_kota") or "").lower()
    return q == reg or q == kab or (q in reg) or (q in kab)


def get_external_stations(
    region: Optional[str] = None,
    station_type: Optional[str] = None,
) -> Dict[str, Any]:
    stations = _load_canonical_stations_catalog()

    if region and region.strip():
        stations = [s for s in stations if _matches_region(s, region)]

    if station_type and station_type.strip():
        st_up = station_type.strip().upper()
        if st_up not in ("MANUAL", "ARG"):
            raise ValueError("Parameter station_type harus 'MANUAL' atau 'ARG'.")
        stations = [s for s in stations if s["station_type"] == st_up]

    return {
        "meta": {
            "source": f"DSS-PIK {INSTITUTION_NAME}",
            "query": {
                "region": region or None,
                "station_type": station_type.upper() if station_type else None,
            },
            "station_count": len(stations),
            "record_count": len(stations),
            "generated_at_wib": dt.datetime.now(WIB_TZ).isoformat(),
        },
        "data": stations,
    }


def _parse_iso_date(raw: Optional[str], param_name: str) -> Optional[dt.date]:
    if raw is None or not str(raw).strip():
        return None
    txt = str(raw).strip()[:10]
    try:
        return dt.date.fromisoformat(txt)
    except ValueError:
        raise ValueError(f"Format tanggal '{param_name}' tidak valid: '{raw}' (gunakan YYYY-MM-DD).")


def _classify_rainfall_row(row: Dict[str, Any]) -> Tuple[Optional[float], str]:
    status = str(row.get("obs_status") or "").strip().upper()
    sym = str(row.get("original_symbol") or "").strip().upper()
    val = row.get("rainfall_mm")

    if status == "TTU" or sym in ("TTU", "T.T.U", "8888", "8888.0", "8888,0"):
        return None, "TTU"
    if (
        status.startswith("MISSING")
        or status in ("DAMAGED", "AMBIGUOUS", "VOID", "DELETED")
        or sym in ("X", "M", "9999", "9999.0", "9999.9")
        or val is None
    ):
        return None, "KOSONG"

    fval = float(val)
    if abs(fval - 8888.0) < 1e-6:
        return None, "TTU"
    if fval >= 9999.0:
        return None, "KOSONG"
    if fval <= 0.0 or status == "OBSERVED_ZERO":
        return 0.0, "TIDAK_HUJAN"
    return round(fval, 2), "TERUKUR"


def _dasarian_expected_days(year: int, month: int, dasarian: int) -> int:
    if dasarian in (1, 2):
        return 10
    last_day = calendar.monthrange(year, month)[1]
    return max(1, last_day - 20)


def get_external_rainfall(
    station_id: Optional[str] = None,
    region: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    series: str = "range",
    agg: str = "daily",
    db_context_factory: Callable = get_db,
) -> Dict[str, Any]:
    series_norm = str(series or "range").strip().lower()
    agg_norm = str(agg or "daily").strip().lower()

    if series_norm not in VALID_SERIES_MODES:
        raise ValueError("Parameter 'series' harus 'range' atau 'all'.")
    if agg_norm not in VALID_AGG_MODES:
        raise ValueError("Parameter 'agg' harus salah satu dari: daily, dekadal, monthly, sum.")

    sd = _parse_iso_date(start_date, "start_date")
    ed = _parse_iso_date(end_date, "end_date")
    if sd is not None and ed is not None and ed < sd:
        raise ValueError("Parameter 'end_date' tidak boleh lebih awal dari 'start_date'.")

    has_station_filter = bool(station_id and station_id.strip())
    has_region_filter = bool(region and region.strip())

    # Safety guard against oversized unfiltered daily full-series payload
    if series_norm == "all" and agg_norm == "daily" and not has_station_filter and not has_region_filter:
        raise ValueError(
            "Permintaan series=all dengan agg=daily untuk seluruh 57 pos sekaligus dibatasi demi performa. "
            "Silakan tentukan filter station_id atau region, atau gunakan agg=dekadal/monthly, atau pilih rentang start_date dan end_date."
        )

    catalog = _load_canonical_stations_catalog()
    selected_stations = catalog

    if has_station_filter:
        req_ids = {tok.strip().upper() for tok in str(station_id).split(",") if tok.strip()}
        selected_stations = [
            s for s in selected_stations
            if s["station_id"] in req_ids or s["station_code"] in req_ids
        ]

    if has_region_filter:
        selected_stations = [s for s in selected_stations if _matches_region(s, str(region))]

    if not selected_stations:
        return {
            "meta": {
                "source": f"DSS-PIK {INSTITUTION_NAME}",
                "query": {
                    "station_id": station_id or None,
                    "region": region or None,
                    "start_date": sd.isoformat() if sd else None,
                    "end_date": ed.isoformat() if ed else None,
                    "series": series_norm,
                    "agg": agg_norm,
                },
                "station_count": 0,
                "record_count": 0,
                "generated_at_wib": dt.datetime.now(WIB_TZ).isoformat(),
            },
            "data": [],
        }

    station_by_id = {s["station_id"]: s for s in selected_stations}
    target_ids = list(station_by_id.keys())

    # If series == 'range' and no date bounds supplied, default to latest 30 days available
    if series_norm == "range" and sd is None and ed is None:
        with db_context_factory() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT MAX(observation_date) AS max_dt
                    FROM cews_rainfall_daily
                    WHERE COALESCE(obs_status, '') NOT IN ('VOID', 'DELETED')
                    """
                )
                r_max = cur.fetchone()
                raw_max = r_max.get("max_dt") if isinstance(r_max, dict) else (r_max[0] if r_max else None)
                if raw_max:
                    ed = dt.date.fromisoformat(str(raw_max)[:10])
                else:
                    ed = dt.datetime.now(WIB_TZ).date()
                sd = ed - dt.timedelta(days=29)

    placeholders = ",".join(["%s"] * len(target_ids))
    sql = f"""
        SELECT UPPER(station_id) AS station_id, observation_date, rainfall_mm, obs_status, original_symbol
        FROM cews_rainfall_daily
        WHERE UPPER(station_id) IN ({placeholders})
          AND COALESCE(obs_status, '') NOT IN ('VOID', 'DELETED')
    """
    params: List[Any] = list(target_ids)
    if series_norm == "range" or sd is not None:
        if sd is not None:
            sql += " AND observation_date >= %s"
            params.append(sd.isoformat())
    if series_norm == "range" or ed is not None:
        if ed is not None:
            sql += " AND observation_date <= %s"
            params.append(ed.isoformat())
    sql += " ORDER BY observation_date ASC, UPPER(station_id) ASC"

    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, tuple(params))
            raw_rows = cur.fetchall() or []

    # Transform to requested aggregation
    data_out: List[Dict[str, Any]] = []

    if agg_norm == "daily":
        for r in raw_rows:
            sid = str(r["station_id"]).strip().upper()
            st = station_by_id.get(sid)
            if not st:
                continue
            d_raw = r["observation_date"]
            d_str = d_raw.strftime("%Y-%m-%d") if hasattr(d_raw, "strftime") else str(d_raw)[:10]
            mm_val, flag = _classify_rainfall_row(r)
            data_out.append(
                {
                    "station_id": sid,
                    "station_name": st["station_name"],
                    "region": st["region"],
                    "date": d_str,
                    "rainfall_mm": mm_val,
                    "status_flag": flag,
                }
            )

    elif agg_norm in ("dekadal", "monthly"):
        buckets: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for r in raw_rows:
            sid = str(r["station_id"]).strip().upper()
            st = station_by_id.get(sid)
            if not st:
                continue
            d_raw = r["observation_date"]
            d_obj = d_raw if isinstance(d_raw, dt.date) and not isinstance(d_raw, dt.datetime) else dt.date.fromisoformat(str(d_raw)[:10])
            yr, mo = d_obj.year, d_obj.month
            if agg_norm == "dekadal":
                das = 1 if d_obj.day <= 10 else (2 if d_obj.day <= 20 else 3)
                period_key = f"{yr:04d}-{mo:02d}-das{das}"
                exp_days = _dasarian_expected_days(yr, mo, das)
            else:
                period_key = f"{yr:04d}-{mo:02d}"
                exp_days = calendar.monthrange(yr, mo)[1]

            bkey = (sid, period_key)
            if bkey not in buckets:
                buckets[bkey] = {
                    "station_id": sid,
                    "station_name": st["station_name"],
                    "region": st["region"],
                    "period": period_key,
                    "total_mm": 0.0,
                    "rain_days": 0,
                    "valid_days": 0,
                    "expected_days": exp_days,
                }
            mm_val, flag = _classify_rainfall_row(r)
            if flag in ("TERUKUR", "TIDAK_HUJAN", "TTU"):
                buckets[bkey]["valid_days"] += 1
                num_mm = mm_val if mm_val is not None else 0.0
                buckets[bkey]["total_mm"] += num_mm
                if num_mm >= 1.0:
                    buckets[bkey]["rain_days"] += 1

        for (_sid, _pkey), b in sorted(buckets.items(), key=lambda kv: (kv[0][1], kv[0][0])):
            comp = round(min(100.0, (b["valid_days"] / b["expected_days"]) * 100.0), 1) if b["expected_days"] > 0 else 0.0
            data_out.append(
                {
                    "station_id": b["station_id"],
                    "station_name": b["station_name"],
                    "region": b["region"],
                    "period": b["period"],
                    "rainfall_total_mm": round(b["total_mm"], 2),
                    "rain_days": b["rain_days"],
                    "valid_days": b["valid_days"],
                    "expected_days": b["expected_days"],
                    "completeness_pct": comp,
                }
            )

    else:  # agg_norm == "sum"
        by_stn: Dict[str, Dict[str, Any]] = {}
        min_seen: Optional[dt.date] = None
        max_seen: Optional[dt.date] = None

        for r in raw_rows:
            sid = str(r["station_id"]).strip().upper()
            st = station_by_id.get(sid)
            if not st:
                continue
            d_raw = r["observation_date"]
            d_obj = d_raw if isinstance(d_raw, dt.date) and not isinstance(d_raw, dt.datetime) else dt.date.fromisoformat(str(d_raw)[:10])
            if min_seen is None or d_obj < min_seen:
                min_seen = d_obj
            if max_seen is None or d_obj > max_seen:
                max_seen = d_obj

            if sid not in by_stn:
                by_stn[sid] = {
                    "station_id": sid,
                    "station_name": st["station_name"],
                    "region": st["region"],
                    "total_mm": 0.0,
                    "max_daily_mm": 0.0,
                    "rain_days": 0,
                    "valid_days": 0,
                    "first_date": d_obj,
                    "last_date": d_obj,
                }
            entry = by_stn[sid]
            if d_obj < entry["first_date"]:
                entry["first_date"] = d_obj
            if d_obj > entry["last_date"]:
                entry["last_date"] = d_obj
            mm_val, flag = _classify_rainfall_row(r)
            if flag in ("TERUKUR", "TIDAK_HUJAN", "TTU"):
                entry["valid_days"] += 1
                num_mm = mm_val if mm_val is not None else 0.0
                entry["total_mm"] += num_mm
                if num_mm > entry["max_daily_mm"]:
                    entry["max_daily_mm"] = num_mm
                if num_mm >= 1.0:
                    entry["rain_days"] += 1

        eff_start = sd or min_seen
        eff_end = ed or max_seen
        global_exp_days = ((eff_end - eff_start).days + 1) if (eff_start and eff_end and eff_end >= eff_start) else 0

        for st in selected_stations:
            sid = st["station_id"]
            b = by_stn.get(sid)
            if not b:
                data_out.append(
                    {
                        "station_id": sid,
                        "station_name": st["station_name"],
                        "region": st["region"],
                        "start_date": eff_start.isoformat() if eff_start else None,
                        "end_date": eff_end.isoformat() if eff_end else None,
                        "rainfall_total_mm": None,
                        "max_daily_mm": None,
                        "rain_days": 0,
                        "valid_days": 0,
                        "expected_days": global_exp_days,
                        "completeness_pct": 0.0,
                    }
                )
            else:
                st_start = sd or b["first_date"]
                st_end = ed or b["last_date"]
                exp_days = max(1, (st_end - st_start).days + 1) if (st_start and st_end and st_end >= st_start) else 1
                comp = round(min(100.0, (b["valid_days"] / exp_days) * 100.0), 1)
                data_out.append(
                    {
                        "station_id": sid,
                        "station_name": st["station_name"],
                        "region": st["region"],
                        "start_date": st_start.isoformat() if st_start else None,
                        "end_date": st_end.isoformat() if st_end else None,
                        "rainfall_total_mm": round(b["total_mm"], 2),
                        "max_daily_mm": round(b["max_daily_mm"], 2),
                        "rain_days": b["rain_days"],
                        "valid_days": b["valid_days"],
                        "expected_days": exp_days,
                        "completeness_pct": comp,
                    }
                )

    return {
        "meta": {
            "source": f"DSS-PIK {INSTITUTION_NAME}",
            "query": {
                "station_id": station_id or None,
                "region": region or None,
                "start_date": sd.isoformat() if sd else None,
                "end_date": ed.isoformat() if ed else None,
                "series": series_norm,
                "agg": agg_norm,
            },
            "station_count": len(selected_stations),
            "record_count": len(data_out),
            "generated_at_wib": dt.datetime.now(WIB_TZ).isoformat(),
        },
        "data": data_out,
    }


def rows_to_csv_bytes(rows: List[Dict[str, Any]], fallback_columns: Optional[List[str]] = None) -> bytes:
    """Serialize tabular records to UTF-8 with BOM CSV bytes for seamless Excel import."""
    buf = io.StringIO()
    cols = list(rows[0].keys()) if rows else list(fallback_columns or [])
    writer = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    if cols:
        writer.writeheader()
    for r in rows:
        writer.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in cols})
    return ("\ufeff" + buf.getvalue()).encode("utf-8")
