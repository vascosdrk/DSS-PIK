"""
backend/backup_service.py
Automated Scheduled & On-Demand Backup Service for DSS-PIK BMKG Kepulauan Riau.

Creates self-contained compressed `.zip` archives (`dss_pik_backup_YYYYMMDD_HHMMSS.zip`) containing:
1. Complete pure-Python logical snapshot (DDL + JSON table dumps) of all MariaDB operational tables
   (zero dependency on external `mysqldump` binaries; works identically on Windows & Linux/Docker).
2. Canonical reference & SPI archives (`station_metadata.parquet`, `climate_normals_kepri.json`,
   canonical SPI Parquet + sidecar provenance files, and forecast snapshot files when present).
3. `backup_manifest.json` recording WIB/UTC timestamps, DB row counts per table, included file list,
   and SHA-256 checksums.

Also manages retention pruning (`CEWS_BACKUP_RETENTION_DAYS`, default 14) and a lightweight
daily background scheduler (default 02:00 WIB) safely disabled during pytest runs.
"""

from __future__ import annotations

import asyncio
import base64
import datetime as dt
import decimal
import hashlib
import json
import os
import re
import time
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from backend.database import DB_NAME, get_db

ROOT_DIR = Path(__file__).resolve().parent.parent
WIB_TZ = dt.timezone(dt.timedelta(hours=7))
BACKUP_FILENAME_RE = re.compile(r"^dss_pik_backup_\d{8}_\d{6}\.zip$")

DEFAULT_RETENTION_DAYS = 14
DEFAULT_SCHEDULE_HOUR_WIB = 2
DEFAULT_SCHEDULE_MINUTE_WIB = 0


def get_backup_dir(override_dir: Optional[Path] = None) -> Path:
    if override_dir is not None:
        p = Path(override_dir)
    else:
        env_dir = os.environ.get("CEWS_BACKUP_DIR", "").strip()
        p = Path(env_dir) if env_dir else (ROOT_DIR / "backups")
    p.mkdir(parents=True, exist_ok=True)
    return p


def get_retention_days(override: Optional[int] = None) -> int:
    if override is not None:
        return max(1, int(override))
    raw = os.environ.get("CEWS_BACKUP_RETENTION_DAYS", str(DEFAULT_RETENTION_DAYS)).strip()
    try:
        return max(1, int(raw))
    except ValueError:
        return DEFAULT_RETENTION_DAYS


def is_auto_backup_enabled() -> bool:
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    raw = os.environ.get("CEWS_AUTO_BACKUP_ENABLED", "true").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def get_schedule_time_wib() -> Tuple[int, int]:
    try:
        hour = int(os.environ.get("CEWS_AUTO_BACKUP_HOUR_WIB", str(DEFAULT_SCHEDULE_HOUR_WIB)))
        minute = int(os.environ.get("CEWS_AUTO_BACKUP_MINUTE_WIB", str(DEFAULT_SCHEDULE_MINUTE_WIB)))
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return hour, minute
    except ValueError:
        pass
    return DEFAULT_SCHEDULE_HOUR_WIB, DEFAULT_SCHEDULE_MINUTE_WIB


def _json_default(obj: Any) -> Any:
    if isinstance(obj, (dt.datetime, dt.date)):
        return obj.isoformat()
    if isinstance(obj, dt.timedelta):
        return str(obj)
    if isinstance(obj, decimal.Decimal):
        return float(obj)
    if isinstance(obj, (bytes, bytearray)):
        return base64.b64encode(bytes(obj)).decode("ascii")
    return str(obj)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _format_wib_display(iso_str: Optional[str]) -> str:
    if not iso_str:
        return "-"
    try:
        parsed = dt.datetime.fromisoformat(iso_str)
        wib_dt = parsed.astimezone(WIB_TZ)
        months = [
            "Jan", "Feb", "Mar", "Apr", "Mei", "Jun",
            "Jul", "Agu", "Sep", "Okt", "Nov", "Des",
        ]
        m_lbl = months[wib_dt.month - 1]
        return f"{wib_dt.day:02d} {m_lbl} {wib_dt.year} {wib_dt.strftime('%H:%M:%S')} WIB"
    except Exception:
        return str(iso_str)


def _collect_canonical_asset_paths(project_root: Path = ROOT_DIR) -> List[Tuple[Path, str]]:
    """Return list of (local_path, archive_arcname) for canonical reference & SPI assets."""
    candidates: List[Tuple[Path, str]] = []
    seen: set[str] = set()

    def _add(local_path: Path, arcname: str) -> None:
        if local_path.is_file() and arcname not in seen:
            seen.add(arcname)
            candidates.append((local_path, arcname))

    # 1. Canonical station metadata & climate normals
    _add(
        project_root / "data" / "reference" / "stations" / "station_metadata.parquet",
        "assets/reference/station_metadata.parquet",
    )
    _add(
        project_root / "backend" / "assets" / "climate_normals_kepri.json",
        "assets/reference/climate_normals_kepri.json",
    )
    _add(
        project_root / "backend" / "assets" / "canonical_station_order.json",
        "assets/reference/canonical_station_order.json",
    )
    _add(
        project_root / "data" / "operational" / "period_config.json",
        "assets/operational/period_config.json",
    )

    # 2. Canonical SPI Parquet archives + sidecar provenance snapshots
    spi_root = project_root / "data" / "raw" / "spi"
    if spi_root.exists():
        for fpath in sorted(spi_root.rglob("*")):
            if not fpath.is_file():
                continue
            if "_staging" in fpath.parts:
                continue
            if fpath.suffix.lower() == ".parquet" or fpath.name.endswith(".provenance.json"):
                rel = fpath.relative_to(spi_root).as_posix()
                _add(fpath, f"assets/spi/{rel}")

    # 3. Forecast / operational snapshots
    for sub_dir, prefix in [
        (project_root / "data" / "operational" / "snapshot", "assets/operational/snapshot"),
        (project_root / "data" / "processed" / "forecast", "assets/forecast"),
    ]:
        if sub_dir.exists():
            for fpath in sorted(sub_dir.glob("*.parquet")):
                _add(fpath, f"{prefix}/{fpath.name}")

    return candidates


def _dump_database_tables(
    zf: zipfile.ZipFile,
    db_context_factory: Callable = get_db,
) -> Tuple[str, Dict[str, int], List[Dict[str, Any]]]:
    """
    Logical pure-Python dump of all base tables in the active MariaDB database.
    Writes `database/schema_ddl.sql` and `database/<table_name>.json` into `zf`.
    """
    table_counts: Dict[str, int] = {}
    included: List[Dict[str, Any]] = []
    ddl_chunks: List[str] = [
        f"-- DSS-PIK Logical Database Snapshot ({DB_NAME})",
        f"-- Generated at {dt.datetime.now(WIB_TZ).isoformat()}",
        "",
    ]

    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute("SHOW FULL TABLES WHERE Table_type = 'BASE TABLE'")
            table_rows = cur.fetchall() or []
            table_names: List[str] = []
            for row in table_rows:
                if isinstance(row, dict):
                    first_val = next(iter(row.values()))
                else:
                    first_val = row[0]
                if first_val:
                    table_names.append(str(first_val))
            table_names.sort()

            for tbl in table_names:
                safe_tbl = tbl.replace("`", "``")
                # Capture DDL if supported
                try:
                    cur.execute(f"SHOW CREATE TABLE `{safe_tbl}`")
                    ddl_row = cur.fetchone()
                    if ddl_row:
                        if isinstance(ddl_row, dict):
                            create_sql = ddl_row.get("Create Table") or list(ddl_row.values())[-1]
                        else:
                            create_sql = ddl_row[-1]
                        ddl_chunks.append(f"DROP TABLE IF EXISTS `{safe_tbl}`;")
                        ddl_chunks.append(f"{create_sql};")
                        ddl_chunks.append("")
                except Exception:
                    pass

                # Stream table rows in batches
                cur.execute(f"SELECT * FROM `{safe_tbl}`")
                rows_all: List[Dict[str, Any]] = []
                while True:
                    batch = cur.fetchmany(5000)
                    if not batch:
                        break
                    rows_all.extend(batch)

                columns = list(rows_all[0].keys()) if rows_all else (
                    [desc[0] for desc in (cur.description or [])]
                )
                payload = {
                    "table": tbl,
                    "row_count": len(rows_all),
                    "columns": columns,
                    "rows": rows_all,
                }
                raw_bytes = json.dumps(
                    payload,
                    ensure_ascii=False,
                    separators=(",", ":"),
                    default=_json_default,
                ).encode("utf-8")
                arcname = f"database/{tbl}.json"
                zf.writestr(arcname, raw_bytes)
                table_counts[tbl] = len(rows_all)
                included.append(
                    {
                        "path": arcname,
                        "category": "database",
                        "size_bytes": len(raw_bytes),
                        "sha256": _sha256_bytes(raw_bytes),
                    }
                )

    ddl_bytes = "\n".join(ddl_chunks).encode("utf-8")
    zf.writestr("database/schema_ddl.sql", ddl_bytes)
    included.append(
        {
            "path": "database/schema_ddl.sql",
            "category": "database_ddl",
            "size_bytes": len(ddl_bytes),
            "sha256": _sha256_bytes(ddl_bytes),
        }
    )
    return "OK", table_counts, included


def _unique_backup_filename(backup_dir: Path, now_wib: dt.datetime) -> str:
    candidate_dt = now_wib
    for _ in range(120):
        fname = f"dss_pik_backup_{candidate_dt.strftime('%Y%m%d_%H%M%S')}.zip"
        if not (backup_dir / fname).exists():
            return fname
        candidate_dt = candidate_dt + dt.timedelta(seconds=1)
    return f"dss_pik_backup_{dt.datetime.now(WIB_TZ).strftime('%Y%m%d_%H%M%S')}.zip"


def _read_zip_manifest(zip_path: Path) -> Dict[str, Any]:
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            if "backup_manifest.json" in zf.namelist():
                return json.loads(zf.read("backup_manifest.json").decode("utf-8"))
    except Exception:
        pass
    return {}


def _build_human_summary(table_count: int, total_rows: int, asset_count: int) -> str:
    rows_fmt = f"{total_rows:,}".replace(",", ".")
    parts = []
    if table_count > 0:
        parts.append(f"{table_count} tabel data ({rows_fmt} catatan)")
    if asset_count > 0:
        parts.append(f"{asset_count} berkas arsip referensi")
    return " · ".join(parts) if parts else "Arsip cadangan sistem"


def prune_old_backups(
    backup_dir: Optional[Path] = None,
    retention_days: Optional[int] = None,
    include_manual: bool = False,
) -> List[str]:
    """
    Remove old automated backups exceeding `retention_days` (both count and age).
    Manual operator backups are preserved unless `include_manual=True`.
    """
    bdir = get_backup_dir(backup_dir)
    keep_limit = get_retention_days(retention_days)
    cutoff = dt.datetime.now(WIB_TZ) - dt.timedelta(days=keep_limit)

    candidates: List[Tuple[str, Path, dt.datetime]] = []
    for p in bdir.iterdir():
        if not p.is_file() or not BACKUP_FILENAME_RE.match(p.name):
            continue
        manifest = _read_zip_manifest(p)
        btype = str(manifest.get("backup_type") or "OTOMATIS").upper()
        if not include_manual and btype != "OTOMATIS":
            continue
        # Parse timestamp from filename dss_pik_backup_YYYYMMDD_HHMMSS.zip
        ts_str = p.stem.replace("dss_pik_backup_", "")
        try:
            file_dt = dt.datetime.strptime(ts_str, "%Y%m%d_%H%M%S").replace(tzinfo=WIB_TZ)
        except ValueError:
            file_dt = dt.datetime.fromtimestamp(p.stat().st_mtime, tz=WIB_TZ)
        candidates.append((p.name, p, file_dt))

    # Sort newest first
    candidates.sort(key=lambda item: (item[2], item[0]), reverse=True)

    removed: List[str] = []
    for idx, (fname, fpath, file_dt) in enumerate(candidates):
        exceeds_count = idx >= keep_limit
        exceeds_age = file_dt < cutoff
        if exceeds_count or exceeds_age:
            try:
                fpath.unlink(missing_ok=True)
                removed.append(fname)
            except OSError:
                pass
    return removed


def create_backup(
    backup_type: str = "MANUAL",
    created_by: str = "OPERATOR_BMKG",
    backup_dir: Optional[Path] = None,
    retention_days: Optional[int] = None,
    project_root: Path = ROOT_DIR,
    db_context_factory: Callable = get_db,
) -> Dict[str, Any]:
    """
    Create a compressed backup `.zip` archive atomically and enforce retention policy
    for automated backups.
    """
    btype = "OTOMATIS" if str(backup_type).strip().upper() == "OTOMATIS" else "MANUAL"
    bdir = get_backup_dir(backup_dir)
    now_wib = dt.datetime.now(WIB_TZ)
    now_utc = now_wib.astimezone(dt.timezone.utc)
    filename = _unique_backup_filename(bdir, now_wib)
    final_path = bdir / filename
    tmp_path = bdir / f".{filename}.{os.getpid()}.{time.time_ns()}.tmp"

    included_files: List[Dict[str, Any]] = []
    table_counts: Dict[str, int] = {}
    db_status = "OK"
    db_error: Optional[str] = None

    try:
        with zipfile.ZipFile(tmp_path, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            # 1. MariaDB logical snapshot
            try:
                db_status, table_counts, db_included = _dump_database_tables(
                    zf, db_context_factory=db_context_factory
                )
                included_files.extend(db_included)
            except Exception as exc:
                db_status = "UNAVAILABLE"
                db_error = str(exc)

            # 2. Canonical reference & SPI archives
            asset_pairs = _collect_canonical_asset_paths(project_root=project_root)
            asset_count = 0
            for local_path, arcname in asset_pairs:
                zf.write(local_path, arcname=arcname)
                included_files.append(
                    {
                        "path": arcname,
                        "category": "asset",
                        "size_bytes": local_path.stat().st_size,
                        "sha256": _sha256_file(local_path),
                    }
                )
                asset_count += 1

            total_db_rows = sum(table_counts.values())
            manifest: Dict[str, Any] = {
                "backup_version": "1.0",
                "filename": filename,
                "backup_type": btype,
                "created_at_wib": now_wib.isoformat(),
                "created_at_utc": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "created_by": created_by,
                "database_name": DB_NAME,
                "database_status": db_status,
                "database_error": db_error,
                "database_tables": table_counts,
                "table_count": len(table_counts),
                "total_db_rows": total_db_rows,
                "asset_file_count": asset_count,
                "included_files": included_files,
            }
            manifest_bytes = json.dumps(manifest, indent=2, ensure_ascii=False).encode("utf-8")
            zf.writestr("backup_manifest.json", manifest_bytes)

        os.replace(tmp_path, final_path)
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise

    pruned: List[str] = []
    if btype == "OTOMATIS":
        pruned = prune_old_backups(backup_dir=bdir, retention_days=retention_days)

    size_bytes = final_path.stat().st_size
    return {
        "filename": filename,
        "backup_type": btype,
        "created_at_wib": manifest["created_at_wib"],
        "created_at_wib_display": _format_wib_display(manifest["created_at_wib"]),
        "created_at_utc": manifest["created_at_utc"],
        "created_by": created_by,
        "size_bytes": size_bytes,
        "size_mb": round(size_bytes / (1024 * 1024), 2),
        "database_status": db_status,
        "table_count": len(table_counts),
        "total_db_rows": sum(table_counts.values()),
        "asset_file_count": manifest["asset_file_count"],
        "summary": _build_human_summary(
            len(table_counts), sum(table_counts.values()), manifest["asset_file_count"]
        ),
        "pruned_backups": pruned,
        "manifest": manifest,
    }


def list_backups(backup_dir: Optional[Path] = None) -> Dict[str, Any]:
    """List available backup `.zip` archives sorted newest first, plus scheduler status."""
    bdir = get_backup_dir(backup_dir)
    items: List[Dict[str, Any]] = []

    for p in bdir.iterdir():
        if not p.is_file() or not BACKUP_FILENAME_RE.match(p.name):
            continue
        stat = p.stat()
        manifest = _read_zip_manifest(p)
        btype = str(manifest.get("backup_type") or "MANUAL").upper()
        created_wib = manifest.get("created_at_wib")
        if not created_wib:
            ts_str = p.stem.replace("dss_pik_backup_", "")
            try:
                parsed = dt.datetime.strptime(ts_str, "%Y%m%d_%H%M%S").replace(tzinfo=WIB_TZ)
                created_wib = parsed.isoformat()
            except ValueError:
                created_wib = dt.datetime.fromtimestamp(stat.st_mtime, tz=WIB_TZ).isoformat()
        created_utc = manifest.get("created_at_utc") or ""
        table_count = int(manifest.get("table_count") or len(manifest.get("database_tables") or {}))
        total_rows = int(manifest.get("total_db_rows") or sum((manifest.get("database_tables") or {}).values()))
        asset_count = int(manifest.get("asset_file_count") or 0)

        items.append(
            {
                "filename": p.name,
                "backup_type": btype,
                "created_at_wib": created_wib,
                "created_at_wib_display": _format_wib_display(created_wib),
                "created_at_utc": created_utc,
                "created_by": manifest.get("created_by") or "SISTEM",
                "size_bytes": stat.st_size,
                "size_mb": round(stat.st_size / (1024 * 1024), 2),
                "database_status": manifest.get("database_status") or "OK",
                "table_count": table_count,
                "total_db_rows": total_rows,
                "asset_file_count": asset_count,
                "summary": _build_human_summary(table_count, total_rows, asset_count),
            }
        )

    items.sort(key=lambda x: (x["created_at_wib"], x["filename"]), reverse=True)

    hour_wib, minute_wib = get_schedule_time_wib()
    retention_days = get_retention_days()
    now_wib = dt.datetime.now(WIB_TZ)
    next_run = now_wib.replace(hour=hour_wib, minute=minute_wib, second=0, microsecond=0)
    if next_run <= now_wib:
        next_run = next_run + dt.timedelta(days=1)

    last_backup_wib = items[0]["created_at_wib_display"] if items else None
    enabled = os.environ.get("CEWS_AUTO_BACKUP_ENABLED", "true").strip().lower() in {
        "1", "true", "yes", "on"
    }

    return {
        "status": "OK",
        "total_backups": len(items),
        "backups": items,
        "scheduler": {
            "enabled": enabled,
            "schedule_label": f"Setiap pukul {hour_wib:02d}.{minute_wib:02d} WIB",
            "hour_wib": hour_wib,
            "minute_wib": minute_wib,
            "retention_days": retention_days,
            "last_backup_wib": last_backup_wib,
            "next_scheduled_wib": _format_wib_display(next_run.isoformat()),
        },
    }


def resolve_backup_download_path(filename: str, backup_dir: Optional[Path] = None) -> Path:
    """
    Strictly validate requested backup filename against regex and prevent path traversal.
    Raises ValueError for invalid filenames and FileNotFoundError if missing.
    """
    raw = str(filename or "")
    if "/" in raw or "\\" in raw or ".." in raw or not BACKUP_FILENAME_RE.match(raw):
        raise ValueError("Nama berkas cadangan tidak valid.")

    bdir = get_backup_dir(backup_dir).resolve()
    target = (bdir / raw).resolve()
    if target.parent != bdir:
        raise ValueError("Akses path berkas cadangan ditolak.")
    if not target.is_file():
        raise FileNotFoundError(f"Berkas cadangan '{raw}' tidak ditemukan.")
    return target


async def run_daily_backup_scheduler(stop_event: asyncio.Event) -> None:
    """Lightweight daily background scheduler running at configured WIB time (default 02:00 WIB)."""
    if not is_auto_backup_enabled():
        return

    hour_wib, minute_wib = get_schedule_time_wib()
    while not stop_event.is_set():
        now_wib = dt.datetime.now(WIB_TZ)
        next_run = now_wib.replace(hour=hour_wib, minute=minute_wib, second=0, microsecond=0)
        if next_run <= now_wib:
            next_run = next_run + dt.timedelta(days=1)
        wait_seconds = max(5.0, (next_run - now_wib).total_seconds())

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=wait_seconds)
            break
        except asyncio.TimeoutError:
            pass

        if stop_event.is_set():
            break

        try:
            await asyncio.to_thread(
                create_backup,
                "OTOMATIS",
                "SYSTEM_SCHEDULER",
            )
        except Exception as exc:
            print(f"[BACKUP SCHEDULER WARNING] Automated backup failed: {exc}")
