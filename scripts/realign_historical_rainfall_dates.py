#!/usr/bin/env python3
"""
Reusable, atomic, idempotent historical rainfall date realignment script (+1 day fix).

Official DSS-PIK Date Convention (Locked):
  lag = 0 (observation_date = Excel / 07:00 WIB Reading Date / ARG 00:00 UTC closing date)

Background:
  Historical records loaded from pre-repo Parquets (observation_daily.parquet /
  final_rainfall_daily*.parquet) were shifted -1 day across all 57 stations
  (1981-01-01..2026-07-31 for stations overwritten on 2026-08-01+, and
  2023-02-28..2026-08-25 for un-overwritten ARG stations), creating a 1-day
  duplication seam at 2026-07-31/2026-08-01 and clipping real 1981-01-01 values
  (21720201A = 60.0 mm, 21040101A = 0.0 mm).

Usage:
  # Dry-run diagnostic (default, read-only — safe on local dev and production):
  python scripts/realign_historical_rainfall_dates.py --dry-run

  # Execute atomic MariaDB realignment (idempotent — safe to re-run):
  python scripts/realign_historical_rainfall_dates.py --execute

  # Also realign local canonical rainfall Parquets:
  python scripts/realign_historical_rainfall_dates.py --execute --realign-parquets
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import pandas as pd
import pymysql
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

try:
    from backend.config import ARG_STATION_IDS
except Exception:
    ARG_STATION_IDS = frozenset({
        "21010603B",
        "21010802B",
        "21020402B",
        "21040101B",
        "21710501B",
    })

MIGRATION_BATCH_ID = "MIGRATION_CH_REALIGN_PLUS1D_V1"
DEFAULT_MANUAL_SEAM = date(2026, 7, 31)
DEFAULT_ARG_SEAM = date(2026, 8, 25)

# Verified directly from Timeseries_Kepri.xlsx [HARIAN] Row 3 (1981-01-01)
RESTORED_1981_01_01_ROWS: Dict[str, Dict[str, Any]] = {
    "21720201A": {
        "station_id": "21720201A",
        "observation_date": date(1981, 1, 1),
        "rainfall_mm": 60.00,
        "obs_status": "OBSERVED_VALID",
        "original_symbol": "60",
        "is_observed": 1,
        "is_gap_filled": 0,
        "is_missing": 0,
        "data_quality": "OBSERVED",
        "operational_source": "RAW",
        "rainfall_source": "FILE_UPLOAD",
    },
    "21040101A": {
        "station_id": "21040101A",
        "observation_date": date(1981, 1, 1),
        "rainfall_mm": 0.00,
        "obs_status": "OBSERVED_ZERO",
        "original_symbol": "-",
        "is_observed": 1,
        "is_gap_filled": 0,
        "is_missing": 0,
        "data_quality": "OBSERVED",
        "operational_source": "RAW",
        "rainfall_source": "FILE_UPLOAD",
    },
}

# Canonical post-alignment invariants (start-of-record verified from Timeseries_Kepri.xlsx)
START_SENTINELS: Dict[str, Tuple[date, float]] = {
    "21720201A": (date(1981, 1, 1), 60.0),
    "21040101A": (date(1981, 1, 1), 0.0),
    "21050101A": (date(1991, 1, 1), 7.5),
    "21010401A": (date(2011, 10, 1), 17.5),
    "21020201A": (date(2011, 1, 1), 0.0),
    "21010603B": (date(2023, 3, 1), 249.0),
}

# Additional spot-checks verifying the shift moved values to exact ground-truth dates
VALUE_SENTINELS: List[Tuple[str, date, float]] = [
    ("21720201A", date(1981, 1, 1), 60.0),
    ("21720201A", date(1981, 1, 2), 0.0),
    ("21720201A", date(1981, 1, 3), 5.0),
    ("21720201A", date(1981, 1, 5), 1.0),
    ("21720201A", date(1981, 1, 6), 7.0),
    ("21040101A", date(1981, 1, 2), 8.3),
    ("21040101A", date(1981, 1, 4), 3.1),
    ("21050101A", date(1991, 1, 4), 2.0),
    ("21010401A", date(2011, 10, 4), 111.0),
    ("21050101A", date(2026, 7, 30), 15.4),
    ("21050101A", date(2026, 7, 31), 8.8),
    ("21010401A", date(2026, 7, 30), 1.0),
]


def parse_iso_date(val: Optional[str]) -> Optional[date]:
    if not val:
        return None
    return datetime.strptime(val.strip(), "%Y-%m-%d").date()


def resolve_db_config() -> Dict[str, Any]:
    """Resolve MariaDB connection settings from DATABASE_URL, CEWS_DB_*, or DB_* env vars."""
    env_file = PROJECT_ROOT / ".env"
    if env_file.exists():
        load_dotenv(env_file, override=False)

    db_url = os.getenv("DATABASE_URL") or os.getenv("CEWS_DATABASE_URL")
    if db_url:
        parsed = urlparse(db_url)
        return {
            "host": parsed.hostname or "127.0.0.1",
            "port": int(parsed.port or 3306),
            "user": parsed.username or "root",
            "password": parsed.password or "",
            "database": (parsed.path or "").lstrip("/") or "cews_db",
        }

    return {
        "host": os.getenv("CEWS_DB_HOST") or os.getenv("DB_HOST") or "127.0.0.1",
        "port": int(os.getenv("CEWS_DB_PORT") or os.getenv("DB_PORT") or 3306),
        "user": os.getenv("CEWS_DB_USER") or os.getenv("DB_USER") or "root",
        "password": (
            os.getenv("CEWS_DB_PASSWORD")
            if os.getenv("CEWS_DB_PASSWORD") is not None
            else (os.getenv("DB_PASSWORD") or "")
        ),
        "database": os.getenv("CEWS_DB_NAME") or os.getenv("DB_NAME") or "cews_db",
    }


def open_connection(cfg: Dict[str, Any]):
    return pymysql.connect(
        host=cfg["host"],
        port=int(cfg["port"]),
        user=cfg["user"],
        password=cfg["password"],
        database=cfg["database"],
        charset="utf8mb4",
        autocommit=False,
        cursorclass=pymysql.cursors.DictCursor,
    )


def check_alignment_state(cur) -> Dict[str, Any]:
    """
    Inspect current database alignment state to guarantee strict idempotency.
    Returns state in {"ALREADY_ALIGNED", "NEEDS_REALIGNMENT", "INCONSISTENT"}.
    """
    marker_exists = False
    try:
        cur.execute(
            """
            SELECT id, batch_id, status, created_at
            FROM cews_ingestion_history
            WHERE batch_id = %s AND UPPER(COALESCE(status, '')) = 'COMMITTED'
            ORDER BY id DESC LIMIT 1
            """,
            (MIGRATION_BATCH_ID,),
        )
        marker_row = cur.fetchone()
        marker_exists = marker_row is not None
    except Exception:
        marker_row = None

    cur.execute(
        """
        SELECT station_id, MIN(observation_date) AS min_date, MAX(observation_date) AS max_date, COUNT(*) AS cnt
        FROM cews_rainfall_daily
        GROUP BY station_id
        ORDER BY station_id
        """
    )
    station_bounds = cur.fetchall()
    total_stations = len(station_bounds)
    misaligned = [r for r in station_bounds if r["min_date"] and r["min_date"].day != 1]

    cur.execute(
        """
        SELECT station_id, rainfall_mm, obs_status
        FROM cews_rainfall_daily
        WHERE station_id IN ('21720201A', '21040101A') AND observation_date = '1981-01-01'
        """
    )
    jan1_map = {r["station_id"]: r for r in cur.fetchall()}
    rhf_jan1 = float(jan1_map["21720201A"]["rainfall_mm"]) if "21720201A" in jan1_map and jan1_map["21720201A"]["rainfall_mm"] is not None else None
    dabo_jan1 = float(jan1_map["21040101A"]["rainfall_mm"]) if "21040101A" in jan1_map and jan1_map["21040101A"]["rainfall_mm"] is not None else None

    tarempa_min = next((r["min_date"] for r in station_bounds if r["station_id"] == "21050101A"), None)

    if marker_exists:
        state = "ALREADY_ALIGNED"
    elif total_stations > 0 and len(misaligned) == 0 and rhf_jan1 is not None and abs(rhf_jan1 - 60.0) < 0.01:
        state = "ALREADY_ALIGNED"
    elif tarempa_min == date(1990, 12, 31) and (rhf_jan1 is None or abs(rhf_jan1 - 60.0) >= 0.01):
        state = "NEEDS_REALIGNMENT"
    elif len(misaligned) > 0 and (rhf_jan1 is None or abs(rhf_jan1 - 60.0) >= 0.01):
        state = "NEEDS_REALIGNMENT"
    else:
        state = "INCONSISTENT"

    return {
        "state": state,
        "marker_exists": marker_exists,
        "marker_row": marker_row,
        "total_stations": total_stations,
        "misaligned_count": len(misaligned),
        "misaligned_sample": [(r["station_id"], str(r["min_date"])) for r in misaligned[:10]],
        "tarempa_min": str(tarempa_min) if tarempa_min else None,
        "rhf_1981_01_01": rhf_jan1,
        "dabo_1981_01_01": dabo_jan1,
        "station_bounds": station_bounds,
    }


def detect_station_seams(
    cur,
    manual_seam_override: Optional[date] = None,
    arg_seam_override: Optional[date] = None,
) -> Dict[str, Any]:
    """
    Auto-detect the exact historical-to-operational seam date per station.

    For each station:
      - If rows in 2026-08-01..2026-08-25 show post-seed unshifted Excel overwrite evidence
        (e.g. obs_status = 'OBSERVED_ZERO', which the Parquet seed never emitted, OR
        updated_at strictly later than the 2026-07-31 seed timestamp while 2026-07-31 still
        carries Parquet operational_source IN ('RAW','CALIBRATED')), the shifted range ends at
        manual_seam (default 2026-07-31).
      - Otherwise (un-overwritten in 2026-08-01..2026-08-25, e.g. 4 ARG stations whose
        unshifted Oct-extension begins on 2026-08-26), the shifted range ends at
        arg_seam (default 2026-08-25).
    """
    manual_seam = manual_seam_override or DEFAULT_MANUAL_SEAM
    arg_seam = arg_seam_override or DEFAULT_ARG_SEAM

    cur.execute(
        """
        SELECT station_id,
               MIN(observation_date) AS min_date,
               MAX(observation_date) AS max_date
        FROM cews_rainfall_daily
        GROUP BY station_id
        ORDER BY station_id
        """
    )
    stations = cur.fetchall()

    cur.execute(
        """
        SELECT station_id,
               MAX(CASE WHEN observation_date = %s THEN operational_source END) AS seam_m_op,
               MAX(CASE WHEN observation_date = %s THEN updated_at END) AS seam_m_upd,
               SUM(CASE WHEN observation_date BETWEEN %s AND %s AND obs_status = 'OBSERVED_ZERO' THEN 1 ELSE 0 END) AS aug_zero_cnt,
               MAX(CASE WHEN observation_date BETWEEN %s AND %s THEN updated_at END) AS aug_max_upd,
               SUM(CASE WHEN observation_date = %s THEN 1 ELSE 0 END) AS has_m_seam,
               SUM(CASE WHEN observation_date = %s THEN 1 ELSE 0 END) AS has_a_seam
        FROM cews_rainfall_daily
        WHERE observation_date BETWEEN %s AND %s
        GROUP BY station_id
        """,
        (
            manual_seam,
            manual_seam,
            manual_seam + timedelta(days=1),
            arg_seam,
            manual_seam + timedelta(days=1),
            arg_seam,
            manual_seam,
            arg_seam,
            manual_seam,
            arg_seam + timedelta(days=1),
        ),
    )
    probe_map = {r["station_id"]: r for r in cur.fetchall()}

    # Count 07-31 / 08-01 identical rainy/TTU duplicates (key seam confirmation signal)
    cur.execute(
        """
        SELECT a.station_id, a.rainfall_mm AS d_seam, a.obs_status AS s_seam,
               b.rainfall_mm AS d_next, b.obs_status AS s_next
        FROM cews_rainfall_daily a
        JOIN cews_rainfall_daily b ON a.station_id = b.station_id
        WHERE a.observation_date = %s AND b.observation_date = %s
          AND ((a.rainfall_mm > 0 AND a.rainfall_mm = b.rainfall_mm)
               OR (a.obs_status = 'TTU' AND b.obs_status = 'TTU'))
        ORDER BY a.station_id
        """,
        (manual_seam, manual_seam + timedelta(days=1)),
    )
    seam_duplicates = cur.fetchall()

    plan: List[Dict[str, Any]] = []
    for st in stations:
        sid = st["station_id"]
        is_arg = sid in ARG_STATION_IDS
        pr = probe_map.get(sid) or {}

        aug_zero_cnt = int(pr.get("aug_zero_cnt") or 0)
        seam_m_upd = pr.get("seam_m_upd")
        aug_max_upd = pr.get("aug_max_upd")
        seam_m_op = pr.get("seam_m_op")

        overwritten_aug = (
            aug_zero_cnt > 0
            or (
                seam_m_upd is not None
                and aug_max_upd is not None
                and aug_max_upd > seam_m_upd
                and seam_m_op in ("RAW", "CALIBRATED")
            )
        )

        if manual_seam_override and not is_arg:
            chosen_seam = manual_seam
            reason = "manual_override"
        elif arg_seam_override and is_arg and not overwritten_aug:
            chosen_seam = arg_seam
            reason = "arg_override"
        elif overwritten_aug:
            chosen_seam = manual_seam
            reason = "auto_overwritten_post_seam"
        else:
            chosen_seam = arg_seam
            reason = "auto_parquet_seed_through_arg_seam"

        cur.execute(
            """
            SELECT COUNT(*) AS shift_cnt,
                   SUM(CASE WHEN observation_date = %s THEN 1 ELSE 0 END) AS seam_row_cnt
            FROM cews_rainfall_daily
            WHERE station_id = %s
              AND observation_date >= '1981-01-01'
              AND observation_date <= %s
            """,
            (chosen_seam, sid, chosen_seam),
        )
        cnts = cur.fetchone()
        seam_row_cnt = int(cnts["seam_row_cnt"] or 0)
        shift_cnt = int(cnts["shift_cnt"] or 0) - seam_row_cnt

        plan.append({
            "station_id": sid,
            "is_arg": is_arg,
            "min_date": st["min_date"],
            "max_date": st["max_date"],
            "seam_date": chosen_seam,
            "reason": reason,
            "seam_row_exists": seam_row_cnt > 0,
            "rows_to_shift": shift_cnt,
        })

    return {
        "manual_seam": manual_seam,
        "arg_seam": arg_seam,
        "seam_duplicates_count": len(seam_duplicates),
        "seam_duplicates": [
            {
                "station_id": r["station_id"],
                "d_seam": float(r["d_seam"]) if r["d_seam"] is not None else None,
                "s_seam": r["s_seam"],
                "d_next": float(r["d_next"]) if r["d_next"] is not None else None,
                "s_next": r["s_next"],
            }
            for r in seam_duplicates
        ],
        "plan": plan,
    }


def verify_post_alignment(cur, check_manual_seam: bool = True) -> Dict[str, Any]:
    """
    Verify all mathematical and scientific invariants after realignment.
    Raises RuntimeError on any failure so the caller rolls back atomically.
    """
    errors: List[str] = []

    # 1. Every station must start on day == 1
    cur.execute(
        """
        SELECT station_id, MIN(observation_date) AS min_date
        FROM cews_rainfall_daily
        GROUP BY station_id
        ORDER BY station_id
        """
    )
    bounds = cur.fetchall()
    if len(bounds) == 0:
        errors.append("No rows found in cews_rainfall_daily after realignment.")
    bad_starts = [(r["station_id"], str(r["min_date"])) for r in bounds if r["min_date"].day != 1]
    if bad_starts:
        errors.append(f"{len(bad_starts)} stations do not start on day 01: {bad_starts[:10]}")

    # 2. Verify generated year/month/day columns match observation_date 100%
    cur.execute(
        """
        SELECT COUNT(*) AS bad_ymd
        FROM cews_rainfall_daily
        WHERE year != YEAR(observation_date)
           OR month != MONTH(observation_date)
           OR day != DAY(observation_date)
        """
    )
    bad_ymd = int(cur.fetchone()["bad_ymd"] or 0)
    if bad_ymd > 0:
        errors.append(f"{bad_ymd} rows have year/month/day mismatch against observation_date.")

    # 3. Verify start-of-record sentinels
    bound_map = {r["station_id"]: r["min_date"] for r in bounds}
    for sid, (exp_min, exp_val) in START_SENTINELS.items():
        if sid not in bound_map:
            continue
        if bound_map[sid] != exp_min:
            errors.append(f"Sentinel {sid}: expected MIN(observation_date)={exp_min}, got {bound_map[sid]}")
        cur.execute(
            "SELECT rainfall_mm FROM cews_rainfall_daily WHERE station_id=%s AND observation_date=%s",
            (sid, exp_min),
        )
        row = cur.fetchone()
        got_val = float(row["rainfall_mm"]) if row and row["rainfall_mm"] is not None else None
        if got_val is None or abs(got_val - exp_val) > 0.01:
            errors.append(f"Sentinel {sid} on {exp_min}: expected {exp_val}, got {got_val}")

    # 4. Verify ground-truth spot-check values
    for sid, dt, exp_val in VALUE_SENTINELS:
        if sid not in bound_map:
            continue
        cur.execute(
            "SELECT rainfall_mm FROM cews_rainfall_daily WHERE station_id=%s AND observation_date=%s",
            (sid, dt),
        )
        row = cur.fetchone()
        got_val = float(row["rainfall_mm"]) if row and row["rainfall_mm"] is not None else None
        if got_val is None or abs(got_val - exp_val) > 0.01:
            errors.append(f"Spot-check {sid} on {dt}: expected {exp_val}, got {got_val}")

    # 5. Verify 21050101A seam deduplication (2026-07-31=8.8, 2026-08-01=2.0, 2026-08-02=45.2)
    if check_manual_seam and "21050101A" in bound_map:
        for dt, exp_val in [(date(2026, 8, 1), 2.0), (date(2026, 8, 2), 45.2)]:
            cur.execute(
                "SELECT rainfall_mm FROM cews_rainfall_daily WHERE station_id='21050101A' AND observation_date=%s",
                (dt,),
            )
            row = cur.fetchone()
            if row is not None:
                got_val = float(row["rainfall_mm"]) if row["rainfall_mm"] is not None else None
                if got_val is None or abs(got_val - exp_val) > 0.01:
                    errors.append(f"Seam check 21050101A on {dt}: expected {exp_val}, got {got_val}")

    if errors:
        raise RuntimeError("Post-alignment verification FAILED:\n  - " + "\n  - ".join(errors))

    return {
        "total_stations": len(bounds),
        "day_01_starts": len(bounds) - len(bad_starts),
        "bad_ymd": bad_ymd,
        "sentinels_checked": len(START_SENTINELS) + len(VALUE_SENTINELS),
        "passed": True,
    }


def run_realignment(
    conn,
    dry_run: bool = True,
    manual_seam_override: Optional[date] = None,
    arg_seam_override: Optional[date] = None,
    backup_reference: Optional[str] = None,
) -> Dict[str, Any]:
    """Execute dry-run diagnostic or atomic +1 day historical realignment on MariaDB."""
    with conn.cursor() as cur:
        state_info = check_alignment_state(cur)

        if state_info["state"] == "ALREADY_ALIGNED":
            return {
                "status": "ALREADY_ALIGNED",
                "dry_run": dry_run,
                "changed_rows": 0,
                "state_info": state_info,
            }

        if state_info["state"] == "INCONSISTENT":
            raise RuntimeError(
                f"Refusing to mutate inconsistent DB state (misaligned={state_info['misaligned_count']}, "
                f"tarempa_min={state_info['tarempa_min']}, rhf_1981_01_01={state_info['rhf_1981_01_01']})."
            )

        seam_info = detect_station_seams(
            cur,
            manual_seam_override=manual_seam_override,
            arg_seam_override=arg_seam_override,
        )
        plan = seam_info["plan"]

        seam_groups: Dict[str, List[str]] = {}
        total_delete = 0
        total_shift = 0
        for item in plan:
            sk = str(item["seam_date"])
            seam_groups.setdefault(sk, []).append(item["station_id"])
            if item["seam_row_exists"]:
                total_delete += 1
            total_shift += item["rows_to_shift"]

        summary = {
            "status": "DRY_RUN_READY" if dry_run else "EXECUTING",
            "dry_run": dry_run,
            "total_stations": len(plan),
            "seam_groups": {k: len(v) for k, v in sorted(seam_groups.items())},
            "seam_group_members": seam_groups,
            "seam_duplicates_detected": seam_info["seam_duplicates_count"],
            "seam_duplicates": seam_info["seam_duplicates"],
            "planned_deleted_seam_rows": total_delete,
            "planned_shifted_rows": total_shift,
            "planned_restored_1981_01_01": len(RESTORED_1981_01_01_ROWS),
        }

        if dry_run:
            return summary

        # Execute atomically inside a single transaction
        deleted_rows = 0
        shifted_rows = 0
        restored_rows = 0
        try:
            for item in plan:
                sid = item["station_id"]
                seam_d = item["seam_date"]

                # Step A: Delete duplicated/shifted seam row so seam_d - 1 can move into seam_d
                if item["seam_row_exists"]:
                    cur.execute(
                        "DELETE FROM cews_rainfall_daily WHERE station_id = %s AND observation_date = %s",
                        (sid, seam_d),
                    )
                    deleted_rows += cur.rowcount

                # Step B: Shift historical rows forward by +1 day in strictly descending order
                cur.execute(
                    """
                    UPDATE cews_rainfall_daily
                    SET observation_date = DATE_ADD(observation_date, INTERVAL 1 DAY)
                    WHERE station_id = %s
                      AND observation_date >= '1981-01-01'
                      AND observation_date < %s
                    ORDER BY observation_date DESC
                    """,
                    (sid, seam_d),
                )
                shifted_rows += cur.rowcount

            # Step C: Restore the 2 clipped 1981-01-01 rows from Timeseries_Kepri.xlsx
            insert_sql = """
                INSERT INTO cews_rainfall_daily (
                    station_id, observation_date, rainfall_mm, obs_status, original_symbol,
                    is_observed, is_gap_filled, is_missing, data_quality,
                    operational_source, rainfall_source
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """
            existing_stations = {item["station_id"] for item in plan}
            for sid, r in RESTORED_1981_01_01_ROWS.items():
                if sid not in existing_stations:
                    continue
                cur.execute(
                    insert_sql,
                    (
                        r["station_id"],
                        r["observation_date"],
                        r["rainfall_mm"],
                        r["obs_status"],
                        r["original_symbol"],
                        r["is_observed"],
                        r["is_gap_filled"],
                        r["is_missing"],
                        r["data_quality"],
                        r["operational_source"],
                        r["rainfall_source"],
                    ),
                )
                restored_rows += cur.rowcount

            # Step D: Self-verify BEFORE committing (rolls back cleanly on any failure)
            verification = verify_post_alignment(cur)

            # Step E: Record permanent audit marker in cews_ingestion_history
            max_seam = max(item["seam_date"] for item in plan)
            audit_notes = json.dumps(
                {
                    "migration": MIGRATION_BATCH_ID,
                    "convention": "lag=0 (Excel / 07:00 WIB Reading Date)",
                    "seam_groups": {k: len(v) for k, v in sorted(seam_groups.items())},
                    "deleted_seam_rows": deleted_rows,
                    "shifted_rows": shifted_rows,
                    "restored_1981_01_01_rows": restored_rows,
                    "verification": verification,
                },
                ensure_ascii=False,
            )
            cur.execute(
                """
                INSERT INTO cews_ingestion_history (
                    batch_id, data_type, file_name, date_range_start, date_range_end,
                    total_records, new_records, updated_records, identical_records,
                    status, parser_version, backup_reference, operator, notes
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    MIGRATION_BATCH_ID,
                    "CURAH_HUJAN_MIGRATION",
                    "scripts/realign_historical_rainfall_dates.py",
                    date(1981, 1, 1),
                    max_seam,
                    shifted_rows + restored_rows,
                    restored_rows,
                    shifted_rows,
                    0,
                    "COMMITTED",
                    "1.0.0",
                    backup_reference,
                    "SYSTEM_MIGRATION",
                    audit_notes,
                ),
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise

        summary.update({
            "status": "EXECUTED_AND_VERIFIED",
            "deleted_seam_rows": deleted_rows,
            "shifted_rows": shifted_rows,
            "restored_1981_01_01_rows": restored_rows,
            "verification": verification,
        })
        return summary


def realign_canonical_parquets(project_root: Path = PROJECT_ROOT, dry_run: bool = True) -> Dict[str, Any]:
    """
    Idempotently realign the 3 canonical rainfall Parquet files on disk so they match
    the aligned lag=0 MariaDB table (1981-01-01 restored, all 57 stations starting on day 01).
    """
    targets = [
        ("observation_daily", project_root / "data" / "raw" / "rainfall" / "observation_daily.parquet"),
        ("final_rainfall_daily", project_root / "data" / "raw" / "rainfall" / "final_rainfall_daily.parquet"),
        (
            "final_rainfall_extended",
            project_root / "data" / "processed" / "rainfall" / "final_rainfall_daily_period_extended_review_symbols_fixed_20261022.parquet",
        ),
    ]
    results: Dict[str, Any] = {}

    for key, path in targets:
        if not path.exists():
            results[key] = {"status": "MISSING_FILE", "path": str(path)}
            continue

        df = pd.read_parquet(path)
        df["date"] = pd.to_datetime(df["date"])

        # Idempotency check per Parquet file
        if key == "observation_daily":
            t_min = df.loc[(df["station_id"] == "21050101A") & (df["rain_raw"].notna()), "date"].min()
            rhf_val = df.loc[(df["station_id"] == "21720201A") & (df["date"] == "1981-01-01"), "rain_obs"]
            already = (
                pd.notna(t_min)
                and t_min == pd.Timestamp("1991-01-01")
                and len(rhf_val) == 1
                and pd.notna(rhf_val.iloc[0])
                and abs(float(rhf_val.iloc[0]) - 60.0) < 0.01
            )
        else:
            t_min = df.loc[df["station_id"] == "21050101A", "date"].min()
            rhf_val = df.loc[(df["station_id"] == "21720201A") & (df["date"] == "1981-01-01"), "rainfall_mm"]
            already = (
                pd.notna(t_min)
                and t_min == pd.Timestamp("1991-01-01")
                and len(rhf_val) == 1
                and pd.notna(rhf_val.iloc[0])
                and abs(float(rhf_val.iloc[0]) - 60.0) < 0.01
            )

        if already:
            results[key] = {"status": "ALREADY_ALIGNED", "path": str(path), "rows": len(df)}
            continue

        if dry_run:
            results[key] = {
                "status": "DRY_RUN_NEEDS_REALIGNMENT",
                "path": str(path),
                "rows": len(df),
                "tarempa_min_before": str(t_min)[:10] if pd.notna(t_min) else None,
            }
            continue

        if key == "observation_daily":
            # Full 57-station grid 1981-01-01..2026-08-25 (all shifted -1 day)
            df_shifted = df.copy()
            df_shifted["date"] = df_shifted["date"] + pd.Timedelta(days=1)
            df_shifted["record_start"] = pd.to_datetime(df_shifted["record_start"]) + pd.Timedelta(days=1)
            df_shifted.loc[df_shifted["station_id"].isin(["21720201A", "21040101A"]), "record_start"] = pd.Timestamp("1981-01-01")
            if "record_end" in df_shifted.columns:
                df_shifted["record_end"] = pd.to_datetime(df_shifted["record_end"]) + pd.Timedelta(days=1)

            # Build restored 1981-01-01 rows for all 57 stations (only RHF & Dabo observed; rest PRE_STATION)
            template_1981 = df[df["date"] == pd.Timestamp("1981-01-01")].copy()
            template_1981["record_start"] = pd.to_datetime(template_1981["record_start"]) + pd.Timedelta(days=1)
            template_1981.loc[template_1981["station_id"].isin(["21720201A", "21040101A"]), "record_start"] = pd.Timestamp("1981-01-01")
            if "record_end" in template_1981.columns:
                template_1981["record_end"] = pd.to_datetime(template_1981["record_end"]) + pd.Timedelta(days=1)

            # Update 21720201A & 21040101A 1981-01-01 values
            m_rhf = template_1981["station_id"] == "21720201A"
            template_1981.loc[m_rhf, "rain_raw"] = "60"
            template_1981.loc[m_rhf, "rain_obs"] = 60.0
            template_1981.loc[m_rhf, "rain_obs_proxy"] = 60.0
            template_1981.loc[m_rhf, "obs_status"] = "OBSERVED_VALID"
            if "initial_status" in template_1981.columns:
                template_1981.loc[m_rhf, "initial_status"] = "OBSERVED_VALID"

            m_dabo = template_1981["station_id"] == "21040101A"
            template_1981.loc[m_dabo, "rain_raw"] = "-"
            template_1981.loc[m_dabo, "rain_obs"] = 0.0
            template_1981.loc[m_dabo, "rain_obs_proxy"] = 0.0
            template_1981.loc[m_dabo, "obs_status"] = "OBSERVED_VALID"
            if "initial_status" in template_1981.columns:
                template_1981.loc[m_dabo, "initial_status"] = "OBSERVED_VALID"

            df_out = pd.concat([template_1981, df_shifted], ignore_index=True)
            df_out = df_out.sort_values(["station_id", "date"]).reset_index(drop=True)

        elif key == "final_rainfall_daily":
            # 1981-01-01..2026-08-25 (all shifted -1 day)
            df_shifted = df.copy()
            df_shifted["date"] = df_shifted["date"] + pd.Timedelta(days=1)
            df_shifted["station_record_start"] = pd.to_datetime(df_shifted["station_record_start"]) + pd.Timedelta(days=1)
            df_shifted.loc[df_shifted["station_id"].isin(["21720201A", "21040101A"]), "station_record_start"] = pd.Timestamp("1981-01-01")

            restored = df[
                (df["station_id"].isin(["21720201A", "21040101A"]))
                & (df["date"] == pd.Timestamp("1981-01-01"))
            ].copy()
            restored.loc[restored["station_id"] == "21720201A", "rainfall_mm"] = 60.0
            restored.loc[restored["station_id"] == "21720201A", "obs_status"] = "OBSERVED_VALID"
            restored.loc[restored["station_id"] == "21040101A", "rainfall_mm"] = 0.0
            restored.loc[restored["station_id"] == "21040101A", "obs_status"] = "OBSERVED_VALID"

            df_out = pd.concat([restored, df_shifted], ignore_index=True)
            df_out["year"] = df_out["date"].dt.year
            df_out["month"] = df_out["date"].dt.month
            df_out["day"] = df_out["date"].dt.day
            df_out = df_out.sort_values(["station_id", "date"]).reset_index(drop=True)

        else:
            # final_rainfall_daily_period_extended_review_symbols_fixed_20261022.parquet:
            # 1981-01-01..2026-08-25 was shifted -1 day; 2026-08-26..2026-10-11 was already unshifted!
            seam_ts = pd.Timestamp("2026-08-25")
            df_hist = df[df["date"] < seam_ts].copy()
            df_post = df[df["date"] > seam_ts].copy()

            df_hist["date"] = df_hist["date"] + pd.Timedelta(days=1)
            restored = df[
                (df["station_id"].isin(["21720201A", "21040101A"]))
                & (df["date"] == pd.Timestamp("1981-01-01"))
            ].copy()
            restored.loc[restored["station_id"] == "21720201A", "rainfall_mm"] = 60.0
            restored.loc[restored["station_id"] == "21720201A", "obs_status"] = "OBSERVED_VALID"
            restored.loc[restored["station_id"] == "21040101A", "rainfall_mm"] = 0.0
            restored.loc[restored["station_id"] == "21040101A", "obs_status"] = "OBSERVED_VALID"

            df_out = pd.concat([restored, df_hist, df_post], ignore_index=True)
            df_out["station_record_start"] = pd.to_datetime(df_out["station_record_start"]) + pd.Timedelta(days=1)
            df_out.loc[df_out["station_id"].isin(["21720201A", "21040101A"]), "station_record_start"] = pd.Timestamp("1981-01-01")
            df_out["year"] = df_out["date"].dt.year
            df_out["month"] = df_out["date"].dt.month
            df_out["day"] = df_out["date"].dt.day
            df_out = df_out.sort_values(["station_id", "date"]).reset_index(drop=True)

        # Verify all 57 stations start on day == 1 before atomic write
        if key == "observation_daily":
            mins = df_out[df_out["rain_raw"].notna()].groupby("station_id")["date"].min()
        else:
            mins = df_out.groupby("station_id")["date"].min()
        bad = mins[mins.dt.day != 1]
        if len(bad) > 0:
            raise RuntimeError(f"Parquet {key} verification failed: non-day-01 starts: {bad.to_dict()}")

        tmp_path = path.with_suffix(".parquet.realign_tmp")
        df_out.to_parquet(tmp_path, index=False)
        os.replace(tmp_path, path)
        results[key] = {
            "status": "REALIGNED",
            "path": str(path),
            "rows": len(df_out),
            "min_date": str(df_out["date"].min())[:10],
            "max_date": str(df_out["date"].max())[:10],
            "stations_day_01": int((mins.dt.day == 1).sum()),
        }

    return results


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Idempotent +1 day historical rainfall date realignment for DSS-PIK MariaDB & Parquets."
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--dry-run",
        action="store_true",
        help="Read-only diagnostic (default if --execute is not passed).",
    )
    mode_group.add_argument(
        "--execute",
        action="store_true",
        help="Execute atomic MariaDB realignment inside a single transaction.",
    )
    parser.add_argument(
        "--manual-seam-date",
        type=str,
        default=None,
        help="Optional override YYYY-MM-DD for stations overwritten on Aug 1+ (default: 2026-07-31).",
    )
    parser.add_argument(
        "--arg-seam-date",
        type=str,
        default=None,
        help="Optional override YYYY-MM-DD for stations still on Parquet seed through Aug 25 (default: 2026-08-25).",
    )
    parser.add_argument(
        "--backup-reference",
        type=str,
        default=None,
        help="Optional backup path/label recorded in cews_ingestion_history.",
    )
    parser.add_argument(
        "--realign-parquets",
        action="store_true",
        help="Also realign the 3 canonical rainfall Parquet files under data/.",
    )

    args = parser.parse_args()
    dry_run = not args.execute

    cfg = resolve_db_config()
    print(f"[DB] Connecting to {cfg['user']}@{cfg['host']}:{cfg['port']}/{cfg['database']} (mode={'DRY-RUN' if dry_run else 'EXECUTE'})")

    conn = open_connection(cfg)
    try:
        db_res = run_realignment(
            conn,
            dry_run=dry_run,
            manual_seam_override=parse_iso_date(args.manual_seam_date),
            arg_seam_override=parse_iso_date(args.arg_seam_date),
            backup_reference=args.backup_reference,
        )
    finally:
        conn.close()

    print("\n=== MARIADB REALIGNMENT SUMMARY ===")
    print(json.dumps(db_res, indent=2, default=str))

    if args.realign_parquets:
        pq_res = realign_canonical_parquets(PROJECT_ROOT, dry_run=dry_run)
        print("\n=== PARQUET REALIGNMENT SUMMARY ===")
        print(json.dumps(pq_res, indent=2, default=str))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
