"""
backend/backup_service.py
Automated Dasarian Scheduled & On-Demand Backup Service for DSS-PIK BMKG Kepulauan Riau.

Creates self-contained compressed `.zip` archives (`dss_pik_backup_YYYYMMDD_HHMMSS.zip`) containing:
1. Complete pure-Python logical snapshot (DDL + JSON table dumps) of all MariaDB operational tables
   (zero dependency on external `mysqldump` binaries; works identically on Windows & Linux/Docker).
2. Canonical reference & SPI archives (`station_metadata.parquet`, `climate_normals_kepri.json`,
   canonical SPI Parquet + sidecar provenance files, and forecast snapshot files when present).
3. Fresh operational outputs under `operational_outputs/` (strictly excluding rendered map files
   `.jpg`/`.jpeg`/`.png`/`.tif`/`.tiff`):
   - `operational_outputs/excel_pos_hujan_bintan/`
   - `operational_outputs/excel_hth_pusat/`
   - `operational_outputs/sifat_hujan/`
   - `operational_outputs/verifikasi/`
   - `operational_outputs/peringatan_dini/`
4. `backup_manifest.json` recording WIB/UTC timestamps, DB row counts per table, included file list,
   operational output categories, and SHA-256 checksums.

Automated schedule: strictly days 2, 12, and 22 of each month at 02:00 WIB (configurable via
`CEWS_BACKUP_DAYS`, default `"2,12,22"`).
Retention: count-based via `CEWS_BACKUP_RETENTION_COUNT` (default `36` automated archives = 1 year);
manual backups (`MANUAL`) are always preserved regardless of automated rotation.
"""

from __future__ import annotations

import asyncio
import base64
import calendar
import datetime as dt
import decimal
import hashlib
import json
import os
import re
import time
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from backend.database import DB_NAME, get_db

ROOT_DIR = Path(__file__).resolve().parent.parent
WIB_TZ = dt.timezone(dt.timedelta(hours=7))
BACKUP_FILENAME_RE = re.compile(r"^dss_pik_backup_\d{8}_\d{6}\.zip$")

DEFAULT_BACKUP_DAYS = (7,)
DEFAULT_RETENTION_COUNT = 36
DEFAULT_SCHEDULE_HOUR_WIB = 2
DEFAULT_SCHEDULE_MINUTE_WIB = 0

# Strictly exclude rendered map artifacts from backup archives
FORBIDDEN_MAP_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".tif", ".tiff"})


def get_backup_dir(override_dir: Optional[Path] = None) -> Path:
    if override_dir is not None:
        p = Path(override_dir)
    else:
        env_dir = os.environ.get("CEWS_BACKUP_DIR", "").strip()
        p = Path(env_dir) if env_dir else (ROOT_DIR / "backups")
    p.mkdir(parents=True, exist_ok=True)
    return p


def get_backup_days(override_days: Optional[Sequence[int]] = None) -> List[int]:
    """Return sorted unique day-of-month schedule list (default [7] — monthly on the 7th)."""
    if override_days is not None:
        parsed = sorted({int(d) for d in override_days if 1 <= int(d) <= 31})
        return parsed if parsed else list(DEFAULT_BACKUP_DAYS)

    raw = os.environ.get("CEWS_BACKUP_DAYS", "7").strip()
    days: set[int] = set()
    for part in raw.split(","):
        tok = part.strip()
        if not tok:
            continue
        try:
            d = int(tok)
            if 1 <= d <= 31:
                days.add(d)
        except ValueError:
            continue
    return sorted(days) if days else list(DEFAULT_BACKUP_DAYS)


def get_retention_count(override: Optional[int] = None) -> int:
    """Return count-based retention limit for automated backups (default 36 = 12 months)."""
    if override is not None:
        return max(1, int(override))
    raw = os.environ.get("CEWS_BACKUP_RETENTION_COUNT", "").strip()
    if not raw:
        raw = os.environ.get("CEWS_BACKUP_RETENTION_DAYS", str(DEFAULT_RETENTION_COUNT)).strip()
    try:
        return max(1, int(raw))
    except ValueError:
        return DEFAULT_RETENTION_COUNT


# Backward-compatible alias
def get_retention_days(override: Optional[int] = None) -> int:
    return get_retention_count(override=override)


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


def compute_next_scheduled_run_wib(
    now_wib: Optional[dt.datetime] = None,
    backup_days: Optional[Sequence[int]] = None,
    hour_wib: Optional[int] = None,
    minute_wib: Optional[int] = None,
) -> dt.datetime:
    """
    Compute the next scheduled automated backup datetime strictly on configured
    days of month (default 2, 12, 22) at configured WIB hour/minute (default 02:00 WIB).
    """
    ref = now_wib.astimezone(WIB_TZ) if now_wib is not None else dt.datetime.now(WIB_TZ)
    days = get_backup_days(backup_days)
    def_h, def_m = get_schedule_time_wib()
    h = def_h if hour_wib is None else int(hour_wib)
    m = def_m if minute_wib is None else int(minute_wib)

    year, month = ref.year, ref.month
    for _ in range(14):  # Scan up to 14 months ahead
        max_day = calendar.monthrange(year, month)[1]
        for day in days:
            if day > max_day:
                continue
            cand = dt.datetime(year, month, day, h, m, 0, 0, tzinfo=WIB_TZ)
            if cand > ref:
                return cand
        month += 1
        if month > 12:
            month = 1
            year += 1

    # Fallback (should never be reached for valid day-of-month lists)
    return ref + dt.timedelta(days=10)


def format_backup_days_id(days: Sequence[int]) -> str:
    clean = [str(int(d)) for d in days]
    if not clean:
        return "7"
    if len(clean) == 1:
        return clean[0]
    if len(clean) == 2:
        return f"{clean[0]} dan {clean[1]}"
    return f"{', '.join(clean[:-1])}, dan {clean[-1]}"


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


def _assert_not_map_artifact(arcname: str) -> None:
    ext = Path(arcname).suffix.lower()
    if ext in FORBIDDEN_MAP_EXTENSIONS:
        raise ValueError(f"Map artifact '{arcname}' is strictly excluded from backup archives.")


def _write_zip_bytes(
    zf: zipfile.ZipFile,
    arcname: str,
    raw_bytes: bytes,
    category: str,
    included: List[Dict[str, Any]],
) -> None:
    _assert_not_map_artifact(arcname)
    zf.writestr(arcname, raw_bytes)
    included.append(
        {
            "path": arcname,
            "category": category,
            "size_bytes": len(raw_bytes),
            "sha256": _sha256_bytes(raw_bytes),
        }
    )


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
        if Path(arcname).suffix.lower() in FORBIDDEN_MAP_EXTENSIONS:
            return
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
                _write_zip_bytes(zf, f"database/{tbl}.json", raw_bytes, "database", included)
                table_counts[tbl] = len(rows_all)

    ddl_bytes = "\n".join(ddl_chunks).encode("utf-8")
    _write_zip_bytes(zf, "database/schema_ddl.sql", ddl_bytes, "database_ddl", included)
    return "OK", table_counts, included


def _detect_latest_operational_anchor(db_context_factory: Callable = get_db) -> Tuple[int, int, int]:
    """Return latest (year, month, dasarian) that has observed rainfall data, else current WIB date."""
    now_wib = dt.datetime.now(WIB_TZ)
    fallback_das = 1 if now_wib.day <= 10 else (2 if now_wib.day <= 20 else 3)
    try:
        with db_context_factory() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT MAX(observation_date) AS max_dt
                    FROM cews_rainfall_daily
                    WHERE COALESCE(obs_status, '') NOT IN ('VOID', 'DELETED')
                    """
                )
                row = cur.fetchone()
                max_dt = row.get("max_dt") if isinstance(row, dict) else (row[0] if row else None)
                if max_dt:
                    if isinstance(max_dt, str):
                        parsed = dt.date.fromisoformat(max_dt[:10])
                    elif isinstance(max_dt, dt.datetime):
                        parsed = max_dt.date()
                    else:
                        parsed = max_dt
                    das = 1 if parsed.day <= 10 else (2 if parsed.day <= 20 else 3)
                    return parsed.year, parsed.month, das
    except Exception:
        pass
    return now_wib.year, now_wib.month, fallback_das


def _export_operational_outputs(
    zf: zipfile.ZipFile,
    db_context_factory: Callable = get_db,
) -> Tuple[List[str], List[Dict[str, Any]]]:
    """
    Export fresh operational outputs (Excel & structured status snapshots) into
    `operational_outputs/` inside the backup archive.
    STRICTLY excludes map images/GeoTIFFs (.jpg/.jpeg/.png/.tif/.tiff).
    Gracefully skips any sub-category lacking data without failing the backup.
    """
    included: List[Dict[str, Any]] = []
    categories_exported: List[str] = []

    year, month, dasarian = _detect_latest_operational_anchor(db_context_factory=db_context_factory)

    # 1. Excel Pos Hujan Bintan (latest active month)
    try:
        from backend.sop_export_service import export_pos_hujan_bintan_excel

        xlsx_bytes, fname = export_pos_hujan_bintan_excel(year=year, month=month)
        if xlsx_bytes:
            safe_name = Path(fname).name
            _write_zip_bytes(
                zf,
                f"operational_outputs/excel_pos_hujan_bintan/{safe_name}",
                xlsx_bytes,
                "operational_output",
                included,
            )
            categories_exported.append("excel_pos_hujan_bintan")
    except Exception:
        pass

    # 2. Excel HTH Pusat (latest active dasarian — returns 3-tuple: bytes, filename, meta)
    try:
        from backend.sop_export_service import export_hth_pusat_excel

        hth_res = export_hth_pusat_excel(year=year, month=month, dasarian=dasarian)
        xlsx_bytes, fname = hth_res[0], hth_res[1]
        if xlsx_bytes:
            safe_name = Path(fname).name
            _write_zip_bytes(
                zf,
                f"operational_outputs/excel_hth_pusat/{safe_name}",
                xlsx_bytes,
                "operational_output",
                included,
            )
            categories_exported.append("excel_hth_pusat")
    except Exception:
        pass

    # 3. Sifat Hujan (ASH & PSH summary exports for latest dasarian & month)
    sh_added = False
    try:
        from backend.climate_normals_service import export_sifat_hujan_excel, get_sifat_hujan_table

        for res_mode, das_arg in (("DASARIAN", dasarian), ("BULANAN", None)):
            for src_mode in ("ANALYSIS", "FORECAST"):
                try:
                    tbl = get_sifat_hujan_table(
                        year=year, month=month, dasarian=das_arg, resolution=res_mode, source=src_mode
                    )
                    tag = (
                        f"{src_mode.lower()}_{year}_{month:02d}_das{dasarian}"
                        if res_mode == "DASARIAN"
                        else f"{src_mode.lower()}_{year}_{month:02d}_bulanan"
                    )
                    json_bytes = json.dumps(tbl, ensure_ascii=False, default=_json_default).encode("utf-8")
                    _write_zip_bytes(
                        zf,
                        f"operational_outputs/sifat_hujan/sifat_hujan_{tag}.json",
                        json_bytes,
                        "operational_output",
                        included,
                    )
                    sh_added = True
                except Exception:
                    pass
                try:
                    xlsx_bytes, fname = export_sifat_hujan_excel(
                        year=year, month=month, dasarian=das_arg, resolution=res_mode, source=src_mode
                    )
                    if xlsx_bytes:
                        safe_name = Path(fname).name
                        _write_zip_bytes(
                            zf,
                            f"operational_outputs/sifat_hujan/{safe_name}",
                            xlsx_bytes,
                            "operational_output",
                            included,
                        )
                        sh_added = True
                except Exception:
                    pass
    except Exception:
        pass
    if sh_added:
        categories_exported.append("sifat_hujan")

    # 4. Verifikasi Prakiraan (CH 9x9 & SH 3x3 summary for latest available period)
    ver_added = False
    try:
        from backend.verification_service import export_verification_excel, get_verification_summary

        for res_mode, das_arg in (("DASARIAN", dasarian), ("BULANAN", None)):
            try:
                summary = get_verification_summary(
                    year=year, month=month, dasarian=das_arg, resolution=res_mode
                )
                tag = f"{year}_{month:02d}_das{dasarian}" if res_mode == "DASARIAN" else f"{year}_{month:02d}_bulanan"
                json_bytes = json.dumps(summary, ensure_ascii=False, default=_json_default).encode("utf-8")
                _write_zip_bytes(
                    zf,
                    f"operational_outputs/verifikasi/verifikasi_{tag}.json",
                    json_bytes,
                    "operational_output",
                    included,
                )
                ver_added = True
            except Exception:
                pass
            try:
                xlsx_bytes, fname = export_verification_excel(
                    year=year, month=month, dasarian=das_arg, resolution=res_mode
                )
                if xlsx_bytes:
                    safe_name = Path(fname).name
                    _write_zip_bytes(
                        zf,
                        f"operational_outputs/verifikasi/{safe_name}",
                        xlsx_bytes,
                        "operational_output",
                        included,
                    )
                    ver_added = True
            except Exception:
                pass
    except Exception:
        pass
    if ver_added:
        categories_exported.append("verifikasi")

    # 5. Peringatan Dini (saved 80-kecamatan PDKM/PDCHT/AMAN statuses & metadata from DB, strictly no images)
    try:
        pd_snapshot: Dict[str, Any] = {
            "exported_at_wib": dt.datetime.now(WIB_TZ).isoformat(),
            "anchor_period": {"year": year, "month": month, "dasarian": dasarian},
            "forecaster_snapshots": [],
            "regional_warning_decisions": [],
            "output_archives_metadata": [],
        }
        with db_context_factory() as conn:
            with conn.cursor() as cur:
                for tbl_name, target_key, sql in [
                    (
                        "cews_forecaster_snapshot",
                        "forecaster_snapshots",
                        "SELECT * FROM cews_forecaster_snapshot ORDER BY id DESC LIMIT 200",
                    ),
                    (
                        "cews_regional_warning_decisions",
                        "regional_warning_decisions",
                        "SELECT * FROM cews_regional_warning_decisions ORDER BY updated_at DESC LIMIT 500",
                    ),
                    (
                        "cews_forecaster_output_archives",
                        "output_archives_metadata",
                        "SELECT id, period_id, hazard_type, version_number, snapshot_status, "
                        "forecaster_name, created_at, notes, kecamatan_decisions_json "
                        "FROM cews_forecaster_output_archives ORDER BY id DESC LIMIT 200",
                    ),
                ]:
                    try:
                        cur.execute(sql)
                        rows = cur.fetchall() or []
                        pd_snapshot[target_key] = rows
                    except Exception:
                        continue

        pd_bytes = json.dumps(pd_snapshot, ensure_ascii=False, indent=2, default=_json_default).encode("utf-8")
        _write_zip_bytes(
            zf,
            f"operational_outputs/peringatan_dini/peringatan_dini_80_kecamatan_{year}_{month:02d}_das{dasarian}.json",
            pd_bytes,
            "operational_output",
            included,
        )
        categories_exported.append("peringatan_dini")
    except Exception:
        pass

    return categories_exported, included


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


def _build_human_summary(
    table_count: int,
    total_rows: int,
    asset_count: int,
    operational_output_count: int = 0,
) -> str:
    rows_fmt = f"{total_rows:,}".replace(",", ".")
    parts = []
    if table_count > 0:
        parts.append(f"{table_count} tabel data ({rows_fmt} catatan)")
    if asset_count > 0:
        parts.append(f"{asset_count} arsip SPI & referensi")
    if operational_output_count > 0:
        parts.append(
            f"{operational_output_count} laporan operasional (Excel Bintan/HTH/ASH/PSH/Verifikasi/Peringatan Dini, tanpa peta)"
        )
    return " · ".join(parts) if parts else "Arsip cadangan sistem"


def prune_old_backups(
    backup_dir: Optional[Path] = None,
    retention_count: Optional[int] = None,
    retention_days: Optional[int] = None,
    include_manual: bool = False,
) -> List[str]:
    """
    Count-based retention pruning for automated backups (`CEWS_BACKUP_RETENTION_COUNT`, default 36).
    Preserves manual operator backups (`MANUAL`) regardless of automated rotation unless `include_manual=True`.
    """
    bdir = get_backup_dir(backup_dir)
    keep_limit = get_retention_count(retention_count if retention_count is not None else retention_days)

    candidates: List[Tuple[str, Path, dt.datetime]] = []
    for p in bdir.iterdir():
        if not p.is_file() or not BACKUP_FILENAME_RE.match(p.name):
            continue
        manifest = _read_zip_manifest(p)
        btype = str(manifest.get("backup_type") or "OTOMATIS").upper()
        if not include_manual and btype != "OTOMATIS":
            continue
        ts_str = p.stem.replace("dss_pik_backup_", "")
        try:
            file_dt = dt.datetime.strptime(ts_str, "%Y%m%d_%H%M%S").replace(tzinfo=WIB_TZ)
        except ValueError:
            file_dt = dt.datetime.fromtimestamp(p.stat().st_mtime, tz=WIB_TZ)
        candidates.append((p.name, p, file_dt))

    # Sort newest first; keep the newest `keep_limit` automated archives strictly by count
    candidates.sort(key=lambda item: (item[2], item[0]), reverse=True)

    removed: List[str] = []
    for idx, (fname, fpath, _file_dt) in enumerate(candidates):
        if idx >= keep_limit:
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
    retention_count: Optional[int] = None,
    retention_days: Optional[int] = None,
    project_root: Path = ROOT_DIR,
    db_context_factory: Callable = get_db,
    include_operational_outputs: bool = True,
) -> Dict[str, Any]:
    """
    Create a compressed backup `.zip` archive atomically and enforce count-based retention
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
    operational_categories: List[str] = []
    operational_output_count = 0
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
                _assert_not_map_artifact(arcname)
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

            # 3. Operational Outputs (Excel Bintan, HTH Pusat, Sifat Hujan, Verifikasi, Peringatan Dini; NO maps)
            if include_operational_outputs:
                operational_categories, op_included = _export_operational_outputs(
                    zf, db_context_factory=db_context_factory
                )
                included_files.extend(op_included)
                operational_output_count = len(op_included)

            total_db_rows = sum(table_counts.values())
            manifest: Dict[str, Any] = {
                "backup_version": "2.0",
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
                "operational_output_count": operational_output_count,
                "operational_categories": operational_categories,
                "maps_excluded": True,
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
        eff_ret = retention_count if retention_count is not None else retention_days
        pruned = prune_old_backups(backup_dir=bdir, retention_count=eff_ret)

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
        "operational_output_count": operational_output_count,
        "operational_categories": operational_categories,
        "summary": _build_human_summary(
            len(table_counts),
            sum(table_counts.values()),
            manifest["asset_file_count"],
            operational_output_count,
        ),
        "pruned_backups": pruned,
        "manifest": manifest,
    }


def list_backups(backup_dir: Optional[Path] = None) -> Dict[str, Any]:
    """List available backup `.zip` archives sorted newest first, plus dasarian scheduler status."""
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
        op_count = int(manifest.get("operational_output_count") or 0)
        op_cats = list(manifest.get("operational_categories") or [])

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
                "operational_output_count": op_count,
                "operational_categories": op_cats,
                "summary": _build_human_summary(table_count, total_rows, asset_count, op_count),
            }
        )

    items.sort(key=lambda x: (x["created_at_wib"], x["filename"]), reverse=True)

    backup_days = get_backup_days()
    hour_wib, minute_wib = get_schedule_time_wib()
    retention_count = get_retention_count()
    now_wib = dt.datetime.now(WIB_TZ)
    next_run = compute_next_scheduled_run_wib(
        now_wib=now_wib,
        backup_days=backup_days,
        hour_wib=hour_wib,
        minute_wib=minute_wib,
    )

    last_backup_wib = items[0]["created_at_wib_display"] if items else None
    enabled = os.environ.get("CEWS_AUTO_BACKUP_ENABLED", "true").strip().lower() in {
        "1", "true", "yes", "on"
    }
    days_label = format_backup_days_id(backup_days)
    schedule_label = (
        f"Otomatis Bulanan — Setiap Tanggal {days_label}, pukul {hour_wib:02d}.{minute_wib:02d} WIB"
        if len(backup_days) == 1
        else f"Setiap tanggal {days_label} pukul {hour_wib:02d}.{minute_wib:02d} WIB"
    )

    return {
        "status": "OK",
        "total_backups": len(items),
        "backups": items,
        "scheduler": {
            "enabled": enabled,
            "backup_days": backup_days,
            "schedule_label": schedule_label,
            "hour_wib": hour_wib,
            "minute_wib": minute_wib,
            "retention_count": retention_count,
            "retention_days": retention_count,  # Backward-compatible field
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
    """
    Lightweight dasarian background scheduler running strictly on configured days
    of month (default 2, 12, and 22) at configured WIB time (default 02:00 WIB).
    """
    if not is_auto_backup_enabled():
        return

    backup_days = get_backup_days()
    hour_wib, minute_wib = get_schedule_time_wib()
    while not stop_event.is_set():
        now_wib = dt.datetime.now(WIB_TZ)
        next_run = compute_next_scheduled_run_wib(
            now_wib=now_wib,
            backup_days=backup_days,
            hour_wib=hour_wib,
            minute_wib=minute_wib,
        )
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
            print(f"[BACKUP SCHEDULER WARNING] Automated dasarian backup failed: {exc}")
