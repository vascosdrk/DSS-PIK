"""
backend/forecaster_persistence_service.py

Decoupled Generator Output, Forecaster Save & Historical Warning Map Service:
  1. Generate JPG (PDKM / PDCHT) -> staged JPG only (NO JSON, NO DB write, NO version).
  2. Generate JSON (PDKM / PDCHT) -> WebGIS 80-kecamatan polygon-fill-only JSON only
     (NO JPG, NO DB write, NO version).
  3. Simpan Hasil (Save) -> persists exact approved staged `generation_id` snapshot & JPG
     as FINAL versioned record (v1, v2, ...) in `cews_forecaster_warning_snapshots` without
     recalculating DSS-PIK and without overwriting prior versions.
  4. Historical Warning Map lookup -> retrieves latest active FINAL saved snapshot(s) strictly
     by `period_id` combined with official 80-kecamatan GDB geometry (polygon-fill-only,
     NEVER recalculates DSS-PIK).

Security & Persistence:
- Reuses `cews_forecaster_warning_snapshots` (NO duplicate table, NO base64 JPG in DB).
- Staged (unsaved) JPGs live in `data/operational/maps/staging/{generation_id}/` and NEVER
  appear in historical maps until explicitly saved via `Simpan Hasil`.
- Saved JPGs live in persistent `data/operational/maps/archive/{period_id}/{hazard_type}/v{N}/`.
- Strict path traversal protection on both staging and archive roots.
- Operational PDCHT output strictly uses `DASARIAN`.
"""

from __future__ import annotations

import json
import re
import shutil
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.database import get_db, get_raw_connection
from backend.period_service import get_active_period

WIB = timezone(timedelta(hours=7))
ROOT_DIR = Path(__file__).resolve().parent.parent
_DATA_KEC_GEOJSON = ROOT_DIR / "data" / "reference" / "boundaries" / "kepri_kecamatan.geojson"
_BUNDLED_KEC_GEOJSON = ROOT_DIR / "backend" / "assets" / "geospatial" / "kepri_kecamatan.geojson"
KECAMATAN_GEOJSON_PATH = _DATA_KEC_GEOJSON if _DATA_KEC_GEOJSON.exists() else _BUNDLED_KEC_GEOJSON
ARCHIVE_ROOT = ROOT_DIR / "data" / "operational" / "maps" / "archive"
STAGING_ROOT = ROOT_DIR / "data" / "operational" / "maps" / "staging"

EVALUATION_RULE_VERSION = "DSS-PIK-BMKG-2026.12"
GEOMETRY_VERSION = "BATASWILAYAH_KECAMATAN.gdb::BATAS_KECAMATAN_AR::80_KECAMATAN_EPSG4326"
PDCHT_GENERATOR_NOTICE = "Output PDCHT menggunakan evaluasi probabilitas curah hujan Dasarian."

EMPTY_HISTORICAL_MESSAGE = (
    "Belum ada hasil peringatan dini yang disimpan untuk periode ini."
)
EMPTY_HISTORICAL_MAP_MESSAGE = (
    "Belum ada peta peringatan dini yang disimpan untuk periode ini."
)

LEVEL_FILL_HEX = {
    "AMAN": "#33FF00",
    "NORMAL": "#33FF00",
    "WASPADA": "#FFFF00",
    "SIAGA": "#E69138",
    "AWAS": "#FF0000",
    "INSUFFICIENT_DATA": "#94A3B8",
    "INCOMPLETE": "#94A3B8",
}

_TABLE_READY = False
_GEN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")


def ensure_archive_root() -> Path:
    ARCHIVE_ROOT.mkdir(parents=True, exist_ok=True)
    return ARCHIVE_ROOT


def ensure_staging_root() -> Path:
    STAGING_ROOT.mkdir(parents=True, exist_ok=True)
    return STAGING_ROOT


def ensure_forecaster_archive_table() -> None:
    global _TABLE_READY
    if _TABLE_READY:
        return
    create_sql = """
    CREATE TABLE IF NOT EXISTS cews_forecaster_warning_snapshots (
        id                              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        archive_uid                     VARCHAR(64)     NULL,
        period_id                       VARCHAR(30)     NOT NULL,
        period_label                    VARCHAR(120)    NULL,
        hazard_type                     ENUM('PDKM', 'PDCHT', 'AMAN') NOT NULL,
        pdcht_resolution_mode           VARCHAR(20)     NOT NULL DEFAULT 'DASARIAN',
        version_number                  INT UNSIGNED    NOT NULL DEFAULT 1,
        snapshot_status                 ENUM('DRAFT', 'FINAL') NOT NULL DEFAULT 'FINAL',
        is_active_version               TINYINT(1)      NOT NULL DEFAULT 1,
        station_statuses_json           LONGTEXT        NOT NULL,
        forecaster_interventions_json   LONGTEXT        NOT NULL,
        dss_initial_recommendation_json LONGTEXT        NULL,
        final_recommendation_json       LONGTEXT        NULL,
        final_narrative                 TEXT            NULL,
        change_notes                    TEXT            NULL,
        jpg_filename                    VARCHAR(255)    NULL,
        jpg_file_path                   VARCHAR(512)    NULL,
        json_filename                   VARCHAR(255)    NULL,
        json_file_path                  VARCHAR(512)    NULL,
        forecast_issue_date             VARCHAR(32)     NULL,
        evaluation_rule_version         VARCHAR(64)     NULL DEFAULT 'DSS-PIK-BMKG-2026.12',
        geometry_version                VARCHAR(128)    NULL DEFAULT 'BATASWILAYAH_KECAMATAN.gdb::BATAS_KECAMATAN_AR::80_KECAMATAN_EPSG4326',
        source_snapshot_id              VARCHAR(64)     NULL,
        saved_by                        VARCHAR(80)     NOT NULL,
        saved_at                        DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (id),
        UNIQUE KEY uq_fc_snap_period_hazard_ver (period_id, hazard_type, version_number),
        KEY idx_fc_snap_lookup (period_id, hazard_type, is_active_version, snapshot_status),
        KEY idx_fc_snap_history (period_id, hazard_type, version_number),
        KEY idx_fc_snap_saved_at (saved_at),
        KEY idx_fc_snap_archive_uid (archive_uid)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """
    alter_sql = """
    ALTER TABLE cews_forecaster_warning_snapshots
        ADD COLUMN IF NOT EXISTS archive_uid                     VARCHAR(64)  NULL AFTER id,
        ADD COLUMN IF NOT EXISTS period_label                    VARCHAR(120) NULL AFTER period_id,
        ADD COLUMN IF NOT EXISTS dss_initial_recommendation_json LONGTEXT     NULL AFTER forecaster_interventions_json,
        ADD COLUMN IF NOT EXISTS jpg_filename                    VARCHAR(255) NULL AFTER change_notes,
        ADD COLUMN IF NOT EXISTS jpg_file_path                   VARCHAR(512) NULL AFTER jpg_filename,
        ADD COLUMN IF NOT EXISTS json_filename                   VARCHAR(255) NULL AFTER jpg_file_path,
        ADD COLUMN IF NOT EXISTS json_file_path                  VARCHAR(512) NULL AFTER json_filename,
        ADD COLUMN IF NOT EXISTS forecast_issue_date             VARCHAR(32)  NULL AFTER json_file_path,
        ADD COLUMN IF NOT EXISTS evaluation_rule_version         VARCHAR(64)  NULL DEFAULT 'DSS-PIK-BMKG-2026.12' AFTER forecast_issue_date,
        ADD COLUMN IF NOT EXISTS geometry_version                VARCHAR(128) NULL DEFAULT 'BATASWILAYAH_KECAMATAN.gdb::BATAS_KECAMATAN_AR::80_KECAMATAN_EPSG4326' AFTER evaluation_rule_version,
        ADD COLUMN IF NOT EXISTS source_snapshot_id              VARCHAR(64)  NULL AFTER geometry_version;
    """
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(create_sql)
            cur.execute(alter_sql)
            try:
                cur.execute(
                    """
                    SELECT COLUMN_TYPE
                    FROM information_schema.COLUMNS
                    WHERE TABLE_SCHEMA = DATABASE()
                      AND TABLE_NAME = 'cews_forecaster_warning_snapshots'
                      AND COLUMN_NAME = 'hazard_type'
                    LIMIT 1
                    """
                )
                col_meta = cur.fetchone()
                col_type = str((col_meta or {}).get("COLUMN_TYPE") or "").upper()
                if "AMAN" not in col_type:
                    cur.execute(
                        "ALTER TABLE cews_forecaster_warning_snapshots "
                        "MODIFY COLUMN hazard_type ENUM('PDKM', 'PDCHT', 'AMAN') NOT NULL"
                    )
            except Exception:
                pass
            try:
                cur.execute("CREATE INDEX IF NOT EXISTS idx_fc_snap_saved_at ON cews_forecaster_warning_snapshots (saved_at)")
                cur.execute("CREATE INDEX IF NOT EXISTS idx_fc_snap_archive_uid ON cews_forecaster_warning_snapshots (archive_uid)")
            except Exception:
                pass
        conn.commit()
    _TABLE_READY = True


def _normalize_hazard(hazard_type: str, allow_aman: bool = True) -> str:
    h = str(hazard_type or "").strip().upper()
    allowed = ("PDKM", "PDCHT", "AMAN") if allow_aman else ("PDKM", "PDCHT")
    if h not in allowed:
        opts = "'PDKM', 'PDCHT', atau 'AMAN'" if allow_aman else "'PDKM' atau 'PDCHT'"
        raise ValueError(f"Jenis peringatan '{hazard_type}' tidak valid. Gunakan {opts}.")
    return h


def _normalize_status(snapshot_status: str) -> str:
    st = str(snapshot_status or "").strip().upper()
    if st not in ("DRAFT", "FINAL"):
        raise ValueError(f"Status penyimpanan '{snapshot_status}' tidak valid. Gunakan 'DRAFT' atau 'FINAL'.")
    return st


def _sanitize_path_segment(seg: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", str(seg or "").strip())
    cleaned = cleaned.strip("._-")
    if not cleaned or ".." in cleaned:
        raise ValueError(f"Segmen path tidak valid: '{seg}'")
    return cleaned


def _safe_resolve_under_root(root: Path, rel_path: Optional[str]) -> Optional[Path]:
    if not rel_path:
        return None
    raw = str(rel_path).replace("\\", "/").strip()
    if not raw or raw.startswith("/") or ".." in raw.split("/"):
        raise ValueError("Path file tidak valid (terdeteksi traversal).")
    root_resolved = root.resolve()
    candidate = (root_resolved / raw).resolve()
    try:
        candidate.relative_to(root_resolved)
    except ValueError:
        raise ValueError("Akses file di luar direktori resmi ditolak.")
    return candidate


def _safe_resolve_under_archive(rel_path: Optional[str]) -> Optional[Path]:
    return _safe_resolve_under_root(ensure_archive_root(), rel_path)


def _safe_resolve_staging_dir(generation_id: str) -> Path:
    gid = str(generation_id or "").strip()
    if not _GEN_ID_RE.match(gid):
        raise ValueError("generation_id tidak valid.")
    root_resolved = ensure_staging_root().resolve()
    candidate = (root_resolved / gid).resolve()
    try:
        candidate.relative_to(root_resolved)
    except ValueError:
        raise ValueError("Akses staging di luar direktori resmi ditolak.")
    return candidate


def _compute_interventions_diff(
    dss_initial: Optional[Dict[str, Any]],
    final_decisions: Optional[Dict[str, Any]],
    hazard_type: str,
) -> List[Dict[str, Any]]:
    if not isinstance(dss_initial, dict) or not isinstance(final_decisions, dict):
        return []
    hz = _normalize_hazard(hazard_type)
    diffs: List[Dict[str, Any]] = []
    all_keys = sorted(set(dss_initial.keys()) | set(final_decisions.keys()))
    for kid in all_keys:
        init_entry = dss_initial.get(kid) or {}
        fin_entry = final_decisions.get(kid) or {}
        init_lvl = str(init_entry.get("level") or init_entry.get("recommended_level") or "INSUFFICIENT_DATA").upper()
        fin_w = str(fin_entry.get("warning_type") or fin_entry.get("warningType") or "").strip().upper()
        fin_lvl = str(fin_entry.get("classification") or fin_entry.get("level") or "AMAN").strip().upper()
        if fin_lvl in ("INSUFFICIENT_DATA", "TIDAK_ADA_DATA"):
            eff_fin = "INSUFFICIENT_DATA"
        elif fin_w == hz and fin_lvl in ("WASPADA", "SIAGA", "AWAS"):
            eff_fin = fin_lvl
        else:
            eff_fin = "AMAN"
        if init_lvl != eff_fin:
            diffs.append({
                "kecamatan_id": kid,
                "kecamatan_name": init_entry.get("kecamatan_name") or kid,
                "kabkot": init_entry.get("kabkot") or "",
                "dss_initial_level": init_lvl,
                "forecaster_final_level": eff_fin,
                "override_reason": str(fin_entry.get("override_reason") or fin_entry.get("overrideReason") or "").strip(),
            })
    return diffs


def _normalize_80_kecamatan_decisions(
    period_id: str,
    hazard_type: str,
    kecamatan_decisions: Optional[Dict[str, Any]] = None,
    pdcht_resolution: str = "DASARIAN",
) -> Tuple[str, str, Optional[str], Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Captures DSS initial recommendations for all 80 official kecamatan using the requested
    pdcht_resolution (strictly DASARIAN for official JPG PDCHT; context-aware for Generate JSON)
    and normalizes forecaster decisions for the requested hazard_type.
    """
    from backend.decision_engine import normalize_pdcht_resolution_mode
    from backend.regional_warning_service import compute_kecamatan_recommendations

    hz = _normalize_hazard(hazard_type)
    eff_mode = normalize_pdcht_resolution_mode(pdcht_resolution) if hz == "PDCHT" else "DASARIAN"
    kec_bundle = compute_kecamatan_recommendations(
        period_id=period_id,
        pdcht_resolution=eff_mode,
    )
    resolved_pid = str(kec_bundle.get("period_id") or period_id).strip()
    resolved_label = str(kec_bundle.get("period_label") or resolved_pid).strip()
    obs_cutoff = kec_bundle.get("observation_cutoff")
    hz_key = "pdcht" if hz == "PDCHT" else "pdkm"

    dss_initial_map: Dict[str, Dict[str, Any]] = {}
    for k in kec_bundle.get("kecamatan", []):
        kid = str(k["kecamatan_id"]).upper()
        rec_lvl = str(k.get(hz_key, {}).get("recommended_level") or "INSUFFICIENT_DATA").upper()
        dss_initial_map[kid] = {
            "kecamatan_id": kid,
            "kecamatan_name": k.get("kecamatan_name") or kid,
            "kabkot": k.get("kabkot") or "",
            "level": rec_lvl,
            "stations_count": int(k.get("stations_count") or 0),
        }

    final_kec_decisions: Dict[str, Dict[str, Any]] = {}
    raw_in = kecamatan_decisions or {}
    for kid, init_info in dss_initial_map.items():
        inc = raw_in.get(kid) or raw_in.get(kid.lower())
        if isinstance(inc, dict):
            w_type = str(inc.get("warning_type") or inc.get("warningType") or "").strip().upper()
            cls = str(inc.get("classification") or inc.get("level") or inc.get("status") or "AMAN").strip().upper()
            reason = str(inc.get("override_reason") or inc.get("overrideReason") or "").strip()
            if cls in ("INSUFFICIENT_DATA", "TIDAK_ADA_DATA"):
                eff_w = None
                eff_lvl = "INSUFFICIENT_DATA"
            elif w_type == hz and cls in ("WASPADA", "SIAGA", "AWAS"):
                eff_w = hz
                eff_lvl = cls
            elif w_type in ("", "NONE") and cls in ("WASPADA", "SIAGA", "AWAS") and not raw_in:
                eff_w = hz
                eff_lvl = cls
            else:
                eff_w = None
                eff_lvl = "AMAN"
            final_kec_decisions[kid] = {
                "warning_type": eff_w,
                "classification": eff_lvl,
                "level": eff_lvl,
                "override_reason": reason,
            }
        else:
            init_lvl = init_info["level"]
            final_kec_decisions[kid] = {
                "warning_type": hz if init_lvl in ("WASPADA", "SIAGA", "AWAS") else None,
                "classification": init_lvl,
                "level": init_lvl,
                "override_reason": "",
            }

    interventions_diff = _compute_interventions_diff(dss_initial_map, final_kec_decisions, hz)
    return resolved_pid, resolved_label, obs_cutoff, dss_initial_map, final_kec_decisions, interventions_diff


def _format_row(row: Dict[str, Any], include_heavy_payloads: bool = True) -> Dict[str, Any]:
    saved_at = row.get("saved_at")
    saved_at_str = (
        saved_at.strftime("%Y-%m-%d %H:%M:%S")
        if hasattr(saved_at, "strftime")
        else str(saved_at or "")
    )
    status = str(row["snapshot_status"]).upper()
    row_id = int(row["id"])
    ver = int(row["version_number"])
    hz = str(row["hazard_type"]).upper()

    jpg_rel = row.get("jpg_file_path")
    json_rel = row.get("json_file_path")
    jpg_exists = False
    json_exists = False
    try:
        p_jpg = _safe_resolve_under_archive(jpg_rel)
        jpg_exists = bool(p_jpg and p_jpg.is_file())
    except Exception:
        jpg_exists = False
    try:
        p_json = _safe_resolve_under_archive(json_rel)
        json_exists = bool(p_json and p_json.is_file())
    except Exception:
        json_exists = False

    interventions_obj = json.loads(row["forecaster_interventions_json"] or "{}")
    dss_init_obj = (
        json.loads(row["dss_initial_recommendation_json"])
        if row.get("dss_initial_recommendation_json")
        else None
    )
    final_rec_obj = (
        json.loads(row["final_recommendation_json"])
        if row.get("final_recommendation_json")
        else None
    )

    interventions_diff: List[Dict[str, Any]] = []
    if isinstance(interventions_obj, dict) and isinstance(interventions_obj.get("diff"), list):
        interventions_diff = interventions_obj["diff"]
    elif dss_init_obj and isinstance(interventions_obj, dict):
        interventions_diff = _compute_interventions_diff(dss_init_obj, interventions_obj, hz)

    out: Dict[str, Any] = {
        "id": row_id,
        "archive_uid": row.get("archive_uid") or f"OUT-{row['period_id']}-{hz}-v{ver}",
        "period_id": str(row["period_id"]),
        "period_label": row.get("period_label") or str(row["period_id"]),
        "hazard_type": hz,
        "pdcht_resolution_mode": str(row.get("pdcht_resolution_mode") or "DASARIAN").upper(),
        "version_number": ver,
        "snapshot_status": status,
        "is_active_version": bool(row.get("is_active_version")),
        "source_type": "FORECASTER_FINAL" if status == "FINAL" else "FORECASTER_DRAFT",
        "source_label": (
            f"Hasil Tersimpan Forecaster ({hz} · Final · v{ver})"
            if status == "FINAL"
            else f"Hasil Tersimpan Forecaster ({hz} · Draft · v{ver})"
        ),
        "final_narrative": row.get("final_narrative") or "",
        "change_notes": row.get("change_notes") or "",
        "jpg_filename": row.get("jpg_filename"),
        "jpg_file_path": jpg_rel,
        "jpg_available": jpg_exists,
        "jpg_download_url": f"/api/v1/generator-output/archives/{row_id}/download/jpg" if jpg_exists else None,
        "json_filename": row.get("json_filename"),
        "json_available": json_exists,
        "json_download_url": f"/api/v1/generator-output/archives/{row_id}/download/json" if json_exists else None,
        "forecast_issue_date": row.get("forecast_issue_date"),
        "evaluation_rule_version": row.get("evaluation_rule_version") or EVALUATION_RULE_VERSION,
        "geometry_version": row.get("geometry_version") or GEOMETRY_VERSION,
        "source_snapshot_id": row.get("source_snapshot_id"),
        "interventions_count": len(interventions_diff),
        "interventions_diff": interventions_diff,
        "saved_by": str(row["saved_by"]),
        "saved_at": saved_at_str,
    }

    if include_heavy_payloads:
        out["station_statuses"] = json.loads(row["station_statuses_json"] or "[]")
        out["forecaster_interventions"] = interventions_obj
        out["dss_initial_recommendation"] = dss_init_obj
        out["final_recommendation"] = final_rec_obj

    return out


# ==============================================================================
# 1. GENERATE JPG ONLY (STAGED — NO JSON, NO DB WRITE, NO VERSION)
# ==============================================================================
def generate_staged_jpg_output(
    period_id: str,
    hazard_type: str,
    period_title: Optional[str] = None,
    kecamatan_decisions: Optional[Dict[str, Any]] = None,
    regency_decisions: Optional[Dict[str, Any]] = None,
    final_narrative: Optional[str] = None,
    change_notes: Optional[str] = None,
    saved_by: str = "forecaster",
    forecast_issue_date: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Generates ONLY an official BMKG 1653x1170 JPG map (PDKM or PDCHT-Dasarian) into temporary
    staging (`data/operational/maps/staging/{generation_id}/`).
    - Does NOT generate JSON.
    - Does NOT write to MariaDB or create any version/archive.
    - Freezes the exact 80-kecamatan decisions + DSS initial snapshot + JPG in staging so
      subsequent `Simpan Hasil` saves the exact approved output without recalculating.
    """
    from backend.map_generator import OUTPUT_DIR as MAPS_OUTPUT_DIR, generate_official_warning_map

    pid = str(period_id or "").strip()
    if not pid:
        raise ValueError("period_id wajib diisi.")
    hz = _normalize_hazard(hazard_type, allow_aman=False)
    operator = str(saved_by or "forecaster").strip() or "forecaster"

    resolved_pid, default_label, obs_cutoff, dss_initial_map, final_kec_decisions, interventions_diff = (
        _normalize_80_kecamatan_decisions(pid, hz, kecamatan_decisions)
    )
    resolved_label = str(period_title or default_label).strip()

    now_dt = datetime.now(WIB)
    safe_pid = _sanitize_path_segment(resolved_pid)
    generation_id = f"GEN_{hz}_{safe_pid}_{now_dt.strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:8]}"
    stage_dir = _safe_resolve_staging_dir(generation_id)
    stage_dir.mkdir(parents=True, exist_ok=True)

    # Render official 80-kecamatan zero-bleed JPG
    map_res = generate_official_warning_map(
        map_type=hz,
        period_title=resolved_label,
        period_id=resolved_pid,
        regency_decisions=regency_decisions,
        kecamatan_decisions=final_kec_decisions,
        operator_name=operator,
        notes=final_narrative,
    )
    src_jpg = Path(MAPS_OUTPUT_DIR) / map_res["jpg_filename"]
    if not src_jpg.is_file() or src_jpg.stat().st_size < 1024:
        raise RuntimeError("Gagal menghasilkan file JPG peta resmi yang valid.")

    jpg_filename = f"Peta_{hz}_{safe_pid}.jpg"
    staged_jpg_path = stage_dir / jpg_filename
    shutil.copy2(src_jpg, staged_jpg_path)

    level_counts: Dict[str, int] = {
        "AWAS": 0, "SIAGA": 0, "WASPADA": 0, "AMAN": 0, "INSUFFICIENT_DATA": 0
    }
    for dec in final_kec_decisions.values():
        lv = dec["level"]
        level_counts[lv] = level_counts.get(lv, 0) + 1

    # Freeze exact staging metadata for Simpan Hasil (NEVER recalculate on Save!)
    staging_meta = {
        "generation_id": generation_id,
        "period_id": resolved_pid,
        "period_label": resolved_label,
        "hazard_type": hz,
        "pdcht_resolution_mode": "DASARIAN",
        "jpg_filename": jpg_filename,
        "dss_initial_recommendation": dss_initial_map,
        "kecamatan_decisions": final_kec_decisions,
        "interventions_diff": interventions_diff,
        "level_counts": level_counts,
        "final_narrative": final_narrative or "",
        "change_notes": change_notes or "",
        "forecast_issue_date": forecast_issue_date or obs_cutoff,
        "evaluation_rule_version": EVALUATION_RULE_VERSION,
        "geometry_version": GEOMETRY_VERSION,
        "generated_by": operator,
        "generated_at": now_dt.strftime("%Y-%m-%d %H:%M:%S"),
    }
    with open(stage_dir / "generation_meta.json", "w", encoding="utf-8") as mf:
        json.dump(staging_meta, mf, ensure_ascii=False, indent=2)

    preview_url = f"/api/v1/generator-output/staging/{generation_id}/jpg"
    return {
        "success": True,
        "saved": False,
        "generation_id": generation_id,
        "period_id": resolved_pid,
        "period_label": resolved_label,
        "hazard_type": hz,
        "pdcht_resolution_mode": "DASARIAN" if hz == "PDCHT" else None,
        "jpg_filename": jpg_filename,
        "preview_url": preview_url,
        "download_url": preview_url,
        "total_kecamatan": len(final_kec_decisions),
        "level_counts": level_counts,
        "interventions_count": len(interventions_diff),
        "generated_at": staging_meta["generated_at"],
        "message": f"Peta resmi {hz} (JPG) berhasil dibuat. Periksa pratinjau lalu tekan Simpan Hasil apabila sudah sesuai.",
    }


def resolve_staged_jpg_path(generation_id: str) -> Tuple[Path, str, str]:
    stage_dir = _safe_resolve_staging_dir(generation_id)
    meta_path = stage_dir / "generation_meta.json"
    if not meta_path.is_file():
        raise FileNotFoundError(f"Hasil generate '{generation_id}' tidak ditemukan atau sudah kedaluwarsa.")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    jpg_filename = _sanitize_path_segment(meta.get("jpg_filename") or "peta.jpg")
    jpg_path = _safe_resolve_under_root(stage_dir, jpg_filename)
    if not jpg_path or not jpg_path.is_file():
        raise FileNotFoundError(f"File JPG untuk '{generation_id}' tidak ditemukan.")
    return jpg_path, jpg_filename, "image/jpeg"


# ==============================================================================
# 2. GENERATE JSON ONLY (CONTEXT-AWARE WEBGIS POLYGON-FILL-ONLY — NO JPG, NO DB WRITE)
# ==============================================================================
def generate_webgis_json_output(
    period_id: str,
    hazard_type: str,
    period_title: Optional[str] = None,
    kecamatan_decisions: Optional[Dict[str, Any]] = None,
    pdcht_resolution: Optional[str] = "DASARIAN",
) -> Dict[str, Any]:
    """
    Generates ONLY WebGIS polygon-fill-only JSON (80 official GDB kecamatan, stroke=False,
    weight=0, border_overlay=False) strictly matching the active Peringatan Dini filter context:
      - If an active FINAL forecaster snapshot exists for `(period_id, hazard_type)` matching
        the active evaluation config (`PDKM`, or `PDCHT` with `DASARIAN`) and no manual unsaved
        override is supplied -> returns the EXACT saved FINAL snapshot (is_final=True,
        recalculated=False) so JSON NEVER contradicts saved FINAL decisions!
      - Otherwise -> evaluates active filter (`PDKM`, `PDCHT DASARIAN`, `PDCHT BULANAN`, or
        `PDCHT DASARIAN+BULANAN`) and marks `is_final=False`, `decision_source="ACTIVE_EVALUATION_PREVIEW"`.
    - Does NOT produce JPG.
    - Does NOT write to MariaDB or create an archive/version.
    """
    from backend.decision_engine import normalize_pdcht_resolution_mode, parse_pdcht_selected_resolutions

    ensure_forecaster_archive_table()
    pid = str(period_id or "").strip()
    if not pid:
        raise ValueError("period_id wajib diisi.")
    hz = _normalize_hazard(hazard_type)
    eff_pdcht_mode = normalize_pdcht_resolution_mode(pdcht_resolution) if hz == "PDCHT" else None
    selected_res = parse_pdcht_selected_resolutions(eff_pdcht_mode) if hz == "PDCHT" else None
    has_manual_override = bool(kecamatan_decisions and len(kecamatan_decisions) > 0)

    # Check whether a matching FINAL forecaster snapshot already exists (never recalculate FINAL!)
    config_matches_final = (hz in ("PDKM", "AMAN")) or (hz == "PDCHT" and eff_pdcht_mode == "DASARIAN")
    if config_matches_final and not has_manual_override:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT *
                    FROM cews_forecaster_warning_snapshots
                    WHERE period_id = %s
                      AND hazard_type = %s
                      AND snapshot_status = 'FINAL'
                      AND is_active_version = 1
                    ORDER BY version_number DESC
                    LIMIT 1
                    """,
                    (pid, hz),
                )
                saved_final_row = cur.fetchone()
        if saved_final_row:
            ver = int(saved_final_row["version_number"])
            decision_src = f"FORECASTER_FINAL_v{ver}"
            geojson = _build_geojson_from_saved_snapshot(saved_final_row)
            resolved_label = str(period_title or saved_final_row.get("period_label") or pid).strip()
            geojson["metadata"].update({
                "system": "DSS-PIK",
                "institution": "BMKG Stasiun Meteorologi Kelas II Raja Haji Fisabilillah Tanjungpinang",
                "period_label": resolved_label,
                "pdcht_resolution_mode": eff_pdcht_mode,
                "pdcht_selected_resolutions": selected_res,
                "decision_source": decision_src,
                "is_final": True,
                "recalculated": False,
                "source_gdb": "BATASWILAYAH_KECAMATAN.gdb",
                "source_layer": "BATAS_KECAMATAN_AR",
                "crs": "EPSG:4326",
            })
            safe_pid = _sanitize_path_segment(pid)
            res_tag = f"_{eff_pdcht_mode.replace('+', '_')}" if eff_pdcht_mode else ""
            filename = f"Output_{hz}{res_tag}_{safe_pid}_FINAL_v{ver}.json"
            compact_size_bytes = len(serialize_compact_geojson(geojson).encode("utf-8"))
            return {
                "success": True,
                "saved": False,
                "is_final": True,
                "recalculated": False,
                "decision_source": decision_src,
                "period_id": pid,
                "period_label": resolved_label,
                "observation_cutoff": saved_final_row.get("forecast_issue_date"),
                "hazard_type": hz,
                "pdcht_resolution_mode": eff_pdcht_mode,
                "pdcht_selected_resolutions": selected_res,
                "filename": filename,
                "total_kecamatan": len(geojson.get("features", [])),
                "compact_size_bytes": compact_size_bytes,
                "geojson": geojson,
                "message": f"JSON WebGIS {hz} (Hasil FINAL Tersimpan v{ver}, 80 kecamatan) berhasil dibuat.",
            }

    if hz == "AMAN":
        resolved_pid = pid
        resolved_label = str(period_title or pid).strip()
        obs_cutoff = None
        if not KECAMATAN_GEOJSON_PATH.exists():
            raise FileNotFoundError(f"Official Kecamatan GeoJSON not found at: {KECAMATAN_GEOJSON_PATH}")
        raw_geo = json.loads(KECAMATAN_GEOJSON_PATH.read_text(encoding="utf-8"))
        final_kec_decisions = {}
        for feat in raw_geo.get("features", []):
            props = feat.get("properties") or {}
            kid = str(props.get("kecamatan_id") or f"{props.get('KABKOT','')}_{props.get('KECAMATAN','')}".replace(" ", "_")).upper()
            if kid:
                final_kec_decisions[kid] = {
                    "warning_type": None,
                    "classification": "AMAN",
                    "level": "AMAN",
                    "override_reason": "",
                }
    else:
        resolved_pid, default_label, obs_cutoff, _, final_kec_decisions, _ = (
            _normalize_80_kecamatan_decisions(
                pid,
                hz,
                kecamatan_decisions=kecamatan_decisions,
                pdcht_resolution=eff_pdcht_mode or "DASARIAN",
            )
        )
        resolved_label = str(period_title or default_label).strip()

    geojson = build_webgis_kecamatan_geojson(
        period_id=resolved_pid,
        hazard_type=hz,
        kecamatan_decisions_override=final_kec_decisions,
        decision_source_label="ACTIVE_EVALUATION_PREVIEW",
        pdcht_resolution=eff_pdcht_mode or "DASARIAN",
    )
    geojson["metadata"]["period_label"] = resolved_label
    geojson["metadata"]["observation_cutoff"] = obs_cutoff
    geojson["metadata"]["pdcht_resolution_mode"] = eff_pdcht_mode
    geojson["metadata"]["pdcht_selected_resolutions"] = selected_res
    geojson["metadata"]["decision_source"] = "ACTIVE_EVALUATION_PREVIEW"
    geojson["metadata"]["is_final"] = False
    geojson["metadata"]["evaluation_rule_version"] = EVALUATION_RULE_VERSION
    geojson["metadata"]["geometry_version"] = GEOMETRY_VERSION

    safe_pid = _sanitize_path_segment(resolved_pid)
    res_tag = f"_{eff_pdcht_mode.replace('+', '_')}" if eff_pdcht_mode else ""
    filename = f"Output_{hz}{res_tag}_{safe_pid}.json"
    compact_size_bytes = len(serialize_compact_geojson(geojson).encode("utf-8"))
    return {
        "success": True,
        "saved": False,
        "is_final": False,
        "recalculated": True,
        "decision_source": "ACTIVE_EVALUATION_PREVIEW",
        "period_id": resolved_pid,
        "period_label": resolved_label,
        "observation_cutoff": obs_cutoff,
        "hazard_type": hz,
        "pdcht_resolution_mode": eff_pdcht_mode,
        "pdcht_selected_resolutions": selected_res,
        "filename": filename,
        "total_kecamatan": len(geojson.get("features", [])),
        "compact_size_bytes": compact_size_bytes,
        "geojson": geojson,
        "message": f"JSON WebGIS {hz} ({eff_pdcht_mode or 'PDKM'}, Preview Evaluasi Aktif — Belum Final, 80 kecamatan) berhasil dibuat.",
    }


# ==============================================================================
# 3. SIMPAN HASIL (EXPLICIT SAVE OF APPROVED `generation_id` — NO RECALCULATION)
# ==============================================================================
def _save_direct_aman_output(
    period_id: str,
    period_title: Optional[str] = None,
    final_narrative: Optional[str] = None,
    change_notes: Optional[str] = None,
    saved_by: str = "forecaster",
) -> Dict[str, Any]:
    """
    Directly persists a FINAL AMAN snapshot (all 80 official kecamatans set to AMAN,
    no JPG map file required: jpg_filename=None, jpg_file_path=None).
    """
    ensure_forecaster_archive_table()

    pid = str(period_id or "").strip()
    if not pid:
        raise ValueError("period_id wajib diisi untuk menyimpan status AMAN.")
    operator = str(saved_by or "").strip()
    if not operator:
        raise ValueError("Identitas forecaster (saved_by) wajib diisi.")

    if not KECAMATAN_GEOJSON_PATH.exists():
        raise FileNotFoundError(f"Official Kecamatan GeoJSON not found at: {KECAMATAN_GEOJSON_PATH}")

    raw_geo = json.loads(KECAMATAN_GEOJSON_PATH.read_text(encoding="utf-8"))
    final_kec_decisions: Dict[str, Dict[str, Any]] = {}
    for feat in raw_geo.get("features", []):
        props = feat.get("properties") or {}
        kid = str(
            props.get("kecamatan_id")
            or f"{props.get('KABKOT','')}_{props.get('KECAMATAN','')}".replace(" ", "_")
        ).strip().upper()
        if not kid:
            continue
        final_kec_decisions[kid] = {
            "warning_type": None,
            "classification": "AMAN",
            "level": "AMAN",
            "override_reason": "",
        }

    resolved_label = str(period_title or pid).strip()
    level_counts = {
        "AWAS": 0,
        "SIAGA": 0,
        "WASPADA": 0,
        "AMAN": len(final_kec_decisions),
        "INSUFFICIENT_DATA": 0,
    }
    eff_narrative = (
        (final_narrative or "").strip()
        or f"Seluruh {len(final_kec_decisions)} kecamatan di Provinsi Kepulauan Riau berstatus AMAN untuk periode {resolved_label}."
    )
    eff_notes = (change_notes or "").strip()

    conn = get_raw_connection()
    conn.autocommit(False)
    conn.begin()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT COALESCE(MAX(version_number), 0) AS max_ver
                FROM cews_forecaster_warning_snapshots
                WHERE period_id = %s AND hazard_type = 'AMAN'
                FOR UPDATE
                """,
                (pid,),
            )
            max_ver = int(cur.fetchone()["max_ver"] or 0)
            next_ver = max_ver + 1

            safe_pid = _sanitize_path_segment(pid)
            now_dt = datetime.now(WIB)
            now_wib = now_dt.strftime("%Y-%m-%d %H:%M:%S")
            archive_uid = f"OUT-{safe_pid}-AMAN-v{next_ver}-{now_dt.strftime('%Y%m%d%H%M%S')}"

            interventions_payload = {
                "generation_id": None,
                "mode": "DIRECT_AMAN",
                "kecamatan_decisions": final_kec_decisions,
                "diff": [],
                "interventions_count": 0,
            }
            final_rec_payload = {
                "hazard_type": "AMAN",
                "pdcht_resolution_mode": "DASARIAN",
                "total_kecamatan": len(final_kec_decisions),
                "kecamatan_level_counts": level_counts,
                "geometry_version": GEOMETRY_VERSION,
                "generation_id": None,
                "jpg_required": False,
            }

            cur.execute(
                """
                UPDATE cews_forecaster_warning_snapshots
                SET is_active_version = 0
                WHERE period_id = %s AND hazard_type = 'AMAN' AND is_active_version = 1
                """,
                (pid,),
            )

            cur.execute(
                """
                INSERT INTO cews_forecaster_warning_snapshots (
                    archive_uid, period_id, period_label, hazard_type, pdcht_resolution_mode,
                    version_number, snapshot_status, is_active_version,
                    station_statuses_json, forecaster_interventions_json,
                    dss_initial_recommendation_json, final_recommendation_json,
                    final_narrative, change_notes,
                    jpg_filename, jpg_file_path, json_filename, json_file_path,
                    forecast_issue_date, evaluation_rule_version, geometry_version,
                    source_snapshot_id, saved_by, saved_at
                ) VALUES (
                    %s, %s, %s, 'AMAN', 'DASARIAN',
                    %s, 'FINAL', 1,
                    %s, %s,
                    %s, %s,
                    %s, %s,
                    NULL, NULL, NULL, NULL,
                    NULL, %s, %s,
                    NULL, %s, %s
                )
                """,
                (
                    archive_uid,
                    pid,
                    resolved_label,
                    next_ver,
                    json.dumps([], ensure_ascii=False),
                    json.dumps(interventions_payload, ensure_ascii=False, default=str),
                    json.dumps({}, ensure_ascii=False),
                    json.dumps(final_rec_payload, ensure_ascii=False, default=str),
                    eff_narrative,
                    eff_notes or f"Disimpan langsung sebagai status AMAN (80 kecamatan) v{next_ver} oleh {operator}.",
                    EVALUATION_RULE_VERSION,
                    GEOMETRY_VERSION,
                    operator,
                    now_wib,
                ),
            )
            new_id = cur.lastrowid
            cur.execute("SELECT * FROM cews_forecaster_warning_snapshots WHERE id = %s", (new_id,))
            saved_row = cur.fetchone()
        conn.commit()
        formatted = _format_row(saved_row)
        return {
            "success": True,
            "status": "SUCCESS",
            "message": f"Status AMAN (80 kecamatan) versi v{next_ver} berhasil disimpan sebagai hasil final untuk periode {resolved_label}.",
            "snapshot": formatted,
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def save_generated_output(
    generation_id: Optional[str] = None,
    final_narrative: Optional[str] = None,
    change_notes: Optional[str] = None,
    saved_by: str = "forecaster",
    hazard_type: Optional[str] = None,
    period_id: Optional[str] = None,
    period_title: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Explicitly persists a previously generated & reviewed `generation_id` snapshot + JPG
    OR a direct AMAN confirmation (`hazard_type='AMAN'`, `generation_id=None`)
    as a FINAL versioned forecaster warning result in `cews_forecaster_warning_snapshots`.
    - Strictly uses the frozen staging snapshot & JPG (NEVER recalculates DSS-PIK).
    - Never overwrites prior versions: increments version_number (v1, v2, ...) and sets latest active.
    - Copies JPG from temporary staging into persistent archive directory (NO base64 in DB).
    """
    if hazard_type and str(hazard_type).strip().upper() == "AMAN" and not generation_id:
        return _save_direct_aman_output(
            period_id=period_id or "",
            period_title=period_title,
            final_narrative=final_narrative,
            change_notes=change_notes,
            saved_by=saved_by,
        )

    if not generation_id:
        raise ValueError("generation_id wajib diisi untuk penyimpanan PDKM/PDCHT (atau gunakan hazard_type='AMAN').")

    ensure_forecaster_archive_table()
    ensure_archive_root()

    operator = str(saved_by or "").strip()
    if not operator:
        raise ValueError("Identitas forecaster (saved_by) wajib diisi.")

    stage_dir = _safe_resolve_staging_dir(generation_id)
    meta_path = stage_dir / "generation_meta.json"
    if not meta_path.is_file():
        raise FileNotFoundError(
            f"Hasil generate '{generation_id}' tidak ditemukan. Silakan tekan Generate PDKM atau Generate PDCHT terlebih dahulu."
        )

    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    resolved_pid = str(meta["period_id"]).strip()
    resolved_label = str(meta.get("period_label") or resolved_pid).strip()
    hz = _normalize_hazard(meta["hazard_type"])
    staged_jpg_name = _sanitize_path_segment(meta["jpg_filename"])
    staged_jpg = _safe_resolve_under_root(stage_dir, staged_jpg_name)
    if not staged_jpg or not staged_jpg.is_file():
        raise FileNotFoundError("File JPG hasil generate tidak ditemukan pada staging.")

    dss_initial_map = meta.get("dss_initial_recommendation") or {}
    final_kec_decisions = meta.get("kecamatan_decisions") or {}
    interventions_diff = meta.get("interventions_diff") or []
    level_counts = meta.get("level_counts") or {}
    eff_narrative = (final_narrative if final_narrative is not None else meta.get("final_narrative")) or ""
    eff_notes = (change_notes if change_notes is not None else meta.get("change_notes")) or ""

    conn = get_raw_connection()
    conn.autocommit(False)
    conn.begin()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT COALESCE(MAX(version_number), 0) AS max_ver
                FROM cews_forecaster_warning_snapshots
                WHERE period_id = %s AND hazard_type = %s
                FOR UPDATE
                """,
                (resolved_pid, hz),
            )
            max_ver = int(cur.fetchone()["max_ver"] or 0)
            next_ver = max_ver + 1

            safe_pid = _sanitize_path_segment(resolved_pid)
            ver_dir = ARCHIVE_ROOT / safe_pid / hz / f"v{next_ver}"
            ver_dir.mkdir(parents=True, exist_ok=True)

            persisted_jpg_filename = f"Peta_{hz}_{safe_pid}_v{next_ver}.jpg"
            dst_jpg = ver_dir / persisted_jpg_filename
            shutil.copy2(staged_jpg, dst_jpg)
            if not dst_jpg.is_file() or dst_jpg.stat().st_size < 1024:
                raise RuntimeError("Gagal menyalin file JPG ke penyimpanan persisten.")

            jpg_rel_path = f"{safe_pid}/{hz}/v{next_ver}/{persisted_jpg_filename}"
            now_dt = datetime.now(WIB)
            now_wib = now_dt.strftime("%Y-%m-%d %H:%M:%S")
            archive_uid = f"OUT-{safe_pid}-{hz}-v{next_ver}-{now_dt.strftime('%Y%m%d%H%M%S')}"

            interventions_payload = {
                "generation_id": generation_id,
                "kecamatan_decisions": final_kec_decisions,
                "diff": interventions_diff,
                "interventions_count": len(interventions_diff),
            }
            final_rec_payload = {
                "hazard_type": hz,
                "pdcht_resolution_mode": "DASARIAN",
                "total_kecamatan": len(final_kec_decisions),
                "kecamatan_level_counts": level_counts,
                "geometry_version": meta.get("geometry_version") or GEOMETRY_VERSION,
                "generation_id": generation_id,
            }

            # Mark prior versions inactive (NEVER overwrite or delete!)
            cur.execute(
                """
                UPDATE cews_forecaster_warning_snapshots
                SET is_active_version = 0
                WHERE period_id = %s AND hazard_type = %s AND is_active_version = 1
                """,
                (resolved_pid, hz),
            )

            cur.execute(
                """
                INSERT INTO cews_forecaster_warning_snapshots (
                    archive_uid, period_id, period_label, hazard_type, pdcht_resolution_mode,
                    version_number, snapshot_status, is_active_version,
                    station_statuses_json, forecaster_interventions_json,
                    dss_initial_recommendation_json, final_recommendation_json,
                    final_narrative, change_notes,
                    jpg_filename, jpg_file_path, json_filename, json_file_path,
                    forecast_issue_date, evaluation_rule_version, geometry_version,
                    source_snapshot_id, saved_by, saved_at
                ) VALUES (
                    %s, %s, %s, %s, 'DASARIAN',
                    %s, 'FINAL', 1,
                    %s, %s,
                    %s, %s,
                    %s, %s,
                    %s, %s, NULL, NULL,
                    %s, %s, %s,
                    %s, %s, %s
                )
                """,
                (
                    archive_uid,
                    resolved_pid,
                    resolved_label,
                    hz,
                    next_ver,
                    json.dumps([], ensure_ascii=False),
                    json.dumps(interventions_payload, ensure_ascii=False, default=str),
                    json.dumps(dss_initial_map, ensure_ascii=False, default=str),
                    json.dumps(final_rec_payload, ensure_ascii=False, default=str),
                    eff_narrative,
                    eff_notes or f"Disimpan sebagai hasil final {hz} v{next_ver} oleh {operator}.",
                    persisted_jpg_filename,
                    jpg_rel_path,
                    meta.get("forecast_issue_date"),
                    meta.get("evaluation_rule_version") or EVALUATION_RULE_VERSION,
                    meta.get("geometry_version") or GEOMETRY_VERSION,
                    generation_id,
                    operator,
                    now_wib,
                ),
            )
            new_id = cur.lastrowid
            cur.execute("SELECT * FROM cews_forecaster_warning_snapshots WHERE id = %s", (new_id,))
            saved_row = cur.fetchone()
        conn.commit()
        formatted = _format_row(saved_row)
        return {
            "success": True,
            "status": "SUCCESS",
            "message": f"Hasil {hz} versi v{next_ver} berhasil disimpan sebagai hasil final untuk periode {resolved_label}.",
            "snapshot": formatted,
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ==============================================================================
# 4. HISTORICAL WARNING MAP (SAVED FINAL SNAPSHOTS ONLY — ZERO RECALCULATION)
# ==============================================================================
def _round_geojson_coordinates(coords: Any, ndigits: int = 5) -> Any:
    """Recursively round GeoJSON coordinate pairs to 5 decimals (~1.1 m accuracy)."""
    if isinstance(coords, list):
        if coords and isinstance(coords[0], (int, float)):
            return [round(float(v), ndigits) for v in coords]
        return [_round_geojson_coordinates(c, ndigits) for c in coords]
    return coords


def _sanitize_geojson_geometry(geom: Optional[Dict[str, Any]], ndigits: int = 5) -> Optional[Dict[str, Any]]:
    if not isinstance(geom, dict):
        return geom
    out = dict(geom)
    if "coordinates" in out:
        out["coordinates"] = _round_geojson_coordinates(out["coordinates"], ndigits=ndigits)
    elif "geometries" in out and isinstance(out["geometries"], list):
        out["geometries"] = [_sanitize_geojson_geometry(g, ndigits=ndigits) for g in out["geometries"]]
    return out


def serialize_compact_geojson(
    geojson_obj: Dict[str, Any],
    max_bytes: int = 1_800_000,
    coord_ndigits: int = 5,
) -> str:
    """
    Serialize an official 80-kecamatan GeoJSON payload as compact, minified JSON
    (no pretty-print indentation bloat, 5-decimal coordinate precision).

    Only if the compact 5-decimal UTF-8 payload STILL exceeds `max_bytes` (1.8 MB),
    applies a gentle topology-preserving Shapely simplification (tolerance=0.0001 deg,
    ~11 m) to an exported copy so downstream BMKG portals' 2 MB ceiling is never breached.
    """
    raw_str = json.dumps(geojson_obj, ensure_ascii=False, separators=(",", ":"))
    if len(raw_str.encode("utf-8")) < max_bytes:
        return raw_str

    # Gentle topology-preserving fallback only when compact output still exceeds max_bytes
    try:
        from shapely.geometry import mapping, shape

        simplified = dict(geojson_obj)
        new_features = []
        for feat in geojson_obj.get("features", []):
            f_copy = dict(feat)
            geom = feat.get("geometry")
            if isinstance(geom, dict):
                simp_geom = shape(geom).simplify(0.0001, preserve_topology=True)
                f_copy["geometry"] = _sanitize_geojson_geometry(mapping(simp_geom), ndigits=coord_ndigits)
            new_features.append(f_copy)
        simplified["features"] = new_features
        return json.dumps(simplified, ensure_ascii=False, separators=(",", ":"))
    except Exception:
        return raw_str


def _build_geojson_from_saved_snapshot(row: Dict[str, Any]) -> Dict[str, Any]:
    """
    Combines a saved FINAL `cews_forecaster_warning_snapshots` row with the official
    80-kecamatan GDB geometry (polygon-fill-only). NEVER recalculates DSS-PIK!
    """
    if not KECAMATAN_GEOJSON_PATH.exists():
        raise FileNotFoundError(f"Official Kecamatan GeoJSON not found at: {KECAMATAN_GEOJSON_PATH}")

    with open(KECAMATAN_GEOJSON_PATH, "r", encoding="utf-8") as f:
        raw_geo = json.load(f)

    hz = str(row["hazard_type"]).upper()
    pid = str(row["period_id"])
    ver = int(row["version_number"])
    saved_at = row.get("saved_at")
    saved_at_str = saved_at.strftime("%Y-%m-%d %H:%M:%S") if hasattr(saved_at, "strftime") else str(saved_at or "")

    interventions_obj = json.loads(row.get("forecaster_interventions_json") or "{}")
    if isinstance(interventions_obj, dict) and isinstance(interventions_obj.get("kecamatan_decisions"), dict):
        saved_kec_map = interventions_obj["kecamatan_decisions"]
    elif isinstance(interventions_obj, dict):
        saved_kec_map = interventions_obj
    else:
        saved_kec_map = {}

    norm_saved_map: Dict[str, Dict[str, Any]] = {}
    for k_id, val in saved_kec_map.items():
        if isinstance(val, dict):
            lvl = str(val.get("classification") or val.get("level") or "INSUFFICIENT_DATA").strip().upper()
            norm_saved_map[str(k_id).upper()] = {
                "level": lvl,
                "override_reason": val.get("override_reason") or "",
            }
        elif isinstance(val, str):
            norm_saved_map[str(k_id).upper()] = {
                "level": val.strip().upper(),
                "override_reason": "",
            }

    from backend.zom_service import get_kecamatan_zom_lookup
    zom_lookup = get_kecamatan_zom_lookup()

    out_features = []
    for feat in raw_geo.get("features", []):
        props = dict(feat.get("properties") or {})
        kid = str(props.get("kecamatan_id") or f"{props.get('KABKOT','')}_{props.get('KECAMATAN','')}".replace(" ", "_")).upper()
        saved_entry = norm_saved_map.get(kid)
        level = saved_entry["level"] if saved_entry else "INSUFFICIENT_DATA"
        fill_color = LEVEL_FILL_HEX.get(level, "#94A3B8")
        zom_info = zom_lookup.get(kid) or {}

        out_features.append({
            "type": "Feature",
            "properties": {
                "kecamatan_id": kid,
                "kecamatan_name": props.get("WADMKC") or props.get("KECAMATAN") or "",
                "kabkot": props.get("WADMKK") or props.get("KABKOT") or "",
                "region_name": props.get("region_name") or "",
                "kdcpum": props.get("KDCPUM") or "",
                "kdpkab": props.get("KDPKAB") or "",
                "zom_label": zom_info.get("zom_label") or "Non-ZOM",
                "zom_codes": zom_info.get("zom_codes") or [],
                "period_id": pid,
                "hazard_type": hz,
                "warning_level": level,
                "override_reason": saved_entry["override_reason"] if saved_entry else "",
                "version_number": ver,
                "saved_by": str(row.get("saved_by") or ""),
                "saved_at": saved_at_str,
                "decision_source": f"FORECASTER_FINAL_v{ver}",
                "fill": True,
                "fillColor": fill_color,
                "fillOpacity": 0.58,
                "stroke": False,
                "weight": 0,
                "strokeOpacity": 0,
                "strokeWidth": 0,
                "stroke-opacity": 0,
                "stroke-width": 0,
                "border_overlay": False,
            },
            "geometry": _sanitize_geojson_geometry(feat["geometry"], ndigits=5),
        })

    return {
        "type": "FeatureCollection",
        "metadata": {
            "period_id": pid,
            "period_label": row.get("period_label") or pid,
            "hazard_type": hz,
            "version_number": ver,
            "snapshot_status": "FINAL",
            "saved_by": str(row.get("saved_by") or ""),
            "saved_at": saved_at_str,
            "final_narrative": row.get("final_narrative") or "",
            "evaluation_rule_version": row.get("evaluation_rule_version") or EVALUATION_RULE_VERSION,
            "geometry_version": row.get("geometry_version") or GEOMETRY_VERSION,
            "total_kecamatan": len(out_features),
            "render_mode": "POLYGON_FILL_ONLY",
            "duplicate_boundary_overlay": False,
            "recalculated": False,
        },
        "features": out_features,
    }


def get_historical_warning_maps_for_period(
    period_id: str,
    hazard_type: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Returns saved FINAL forecaster warning maps strictly for `period_id` (PDKM and/or PDCHT).
    - Strictly matches `period_id` (never period name, never another period).
    - Strictly returns active `FINAL` snapshots (ignores unsaved/staged outputs and DRAFTs).
    - NEVER recalculates DSS-PIK recommendations.
    - Identifies `latest_hazard` (most recently saved active FINAL across PDKM & PDCHT, ordered
      by saved_at DESC, created_at DESC, id DESC) so the frontend can auto-open the latest
      saved FINAL map on login & period switch.
    - Optional `hazard_type` ("AUTO" | None | "PDKM" | "PDCHT"):
      - None / "AUTO": top-level `hazard_type`, `geojson`, `kecamatan_list` reflect `latest_hazard`.
      - "PDKM" / "PDCHT": top-level `hazard_type`, `geojson`, `kecamatan_list` reflect that specific hazard.
    - Returns explicit empty state message when neither PDKM nor PDCHT has been saved.
    """
    ensure_forecaster_archive_table()
    pid = str(period_id or "").strip()
    if not pid:
        raise ValueError("period_id wajib diisi.")

    requested_hz: Optional[str] = None
    if hazard_type is not None and str(hazard_type).strip():
        hz_raw = str(hazard_type).strip().upper()
        if hz_raw != "AUTO":
            requested_hz = _normalize_hazard(hz_raw)

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT *
                FROM cews_forecaster_warning_snapshots
                WHERE period_id = %s
                  AND snapshot_status = 'FINAL'
                  AND is_active_version = 1
                ORDER BY saved_at DESC, version_number DESC, id DESC
                """,
                (pid,),
            )
            rows = cur.fetchall()

    latest_by_hazard: Dict[str, Dict[str, Any]] = {}
    latest_hazard: Optional[str] = None
    for r in rows:
        hz = str(r["hazard_type"]).upper()
        if hz in ("PDKM", "PDCHT", "AMAN") and hz not in latest_by_hazard:
            latest_by_hazard[hz] = r
            if latest_hazard is None:
                latest_hazard = hz

    available_hazards = [hz for hz in ("PDKM", "PDCHT", "AMAN") if hz in latest_by_hazard]
    maps_payload: Dict[str, Any] = {}
    for hz in available_hazards:
        r = latest_by_hazard[hz]
        formatted = _format_row(r, include_heavy_payloads=False)
        geojson = _build_geojson_from_saved_snapshot(r)

        # Build Daftar Status Kecamatan strictly from the EXACT SAME saved FINAL GeoJSON features
        # (guaranteed 100% identical kecamatan_id, kdcpum, status, and color as left Leaflet map)
        category_counts: Dict[str, int] = {
            "AWAS": 0, "SIAGA": 0, "WASPADA": 0, "AMAN": 0, "INSUFFICIENT_DATA": 0
        }
        kecamatan_statuses: List[Dict[str, Any]] = []
        for feat in geojson.get("features", []):
            p = feat.get("properties") or {}
            lvl = str(p.get("warning_level") or "INSUFFICIENT_DATA").upper()
            if lvl not in category_counts:
                lvl = "INSUFFICIENT_DATA"
            category_counts[lvl] += 1
            kecamatan_statuses.append({
                "kecamatan_id": p.get("kecamatan_id") or "",
                "kdcpum": p.get("kdcpum") or "",
                "kecamatan_name": p.get("kecamatan_name") or "",
                "kabkot": p.get("kabkot") or "",
                "region_name": p.get("region_name") or p.get("kabkot") or "",
                "zom_label": p.get("zom_label") or "Non-ZOM",
                "warning_level": lvl,
                "fillColor": p.get("fillColor") or LEVEL_FILL_HEX.get(lvl, "#94A3B8"),
                "override_reason": p.get("override_reason") or "",
                "hazard_type": hz,
                "version_number": p.get("version_number") or formatted["version_number"],
            })

        kecamatan_statuses.sort(key=lambda x: (str(x["kabkot"]).upper(), str(x["kecamatan_name"]).upper()))

        maps_payload[hz] = {
            "snapshot": formatted,
            "geojson": geojson,
            "kecamatan_statuses": kecamatan_statuses,
            "category_counts": category_counts,
        }

    resolved_hz = requested_hz if requested_hz else latest_hazard
    active_entry = maps_payload.get(resolved_hz) if resolved_hz else None

    return {
        "period_id": pid,
        "available_hazards": available_hazards,
        "latest_hazard": latest_hazard,
        "hazard_type": resolved_hz if active_entry else None,
        "has_saved_maps": len(available_hazards) > 0,
        "empty_message": None if active_entry else EMPTY_HISTORICAL_MAP_MESSAGE,
        "empty_panel_message": None if active_entry else "Belum ada status kecamatan tersimpan untuk periode ini.",
        "latest_snapshot": active_entry["snapshot"] if active_entry else None,
        "geojson": active_entry["geojson"] if active_entry else None,
        "kecamatan_list": active_entry["kecamatan_statuses"] if active_entry else [],
        "maps": maps_payload,
    }


# ==============================================================================
# LEGACY / BACKWARD-COMPATIBLE HELPERS (PRESERVED FOR EXISTING API COMPATIBILITY)
# ==============================================================================
def save_forecaster_snapshot(
    period_id: str,
    hazard_type: str,
    snapshot_status: str,
    station_statuses: List[Dict[str, Any]],
    forecaster_interventions: Dict[str, Any],
    final_recommendation: Optional[Dict[str, Any]] = None,
    final_narrative: Optional[str] = None,
    change_notes: Optional[str] = None,
    saved_by: str = "forecaster",
    period_label: Optional[str] = None,
    dss_initial_recommendation: Optional[Dict[str, Any]] = None,
    jpg_filename: Optional[str] = None,
    jpg_file_path: Optional[str] = None,
    json_filename: Optional[str] = None,
    json_file_path: Optional[str] = None,
    forecast_issue_date: Optional[str] = None,
    source_snapshot_id: Optional[str] = None,
) -> Dict[str, Any]:
    ensure_forecaster_archive_table()
    pid = str(period_id or "").strip()
    if not pid:
        raise ValueError("period_id wajib diisi.")
    hz = _normalize_hazard(hazard_type)
    st = _normalize_status(snapshot_status)
    operator = str(saved_by or "").strip()
    if not operator:
        raise ValueError("Identitas pengguna (saved_by) wajib diisi.")

    conn = get_raw_connection()
    conn.autocommit(False)
    conn.begin()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT COALESCE(MAX(version_number), 0) AS max_ver
                FROM cews_forecaster_warning_snapshots
                WHERE period_id = %s AND hazard_type = %s
                FOR UPDATE
                """,
                (pid, hz),
            )
            max_ver = int(cur.fetchone()["max_ver"] or 0)
            next_ver = max_ver + 1

            cur.execute(
                """
                UPDATE cews_forecaster_warning_snapshots
                SET is_active_version = 0
                WHERE period_id = %s AND hazard_type = %s AND is_active_version = 1
                """,
                (pid, hz),
            )

            now_dt = datetime.now(WIB)
            now_wib = now_dt.strftime("%Y-%m-%d %H:%M:%S")
            archive_uid = f"OUT-{_sanitize_path_segment(pid)}-{hz}-v{next_ver}-{now_dt.strftime('%Y%m%d%H%M%S')}"

            cur.execute(
                """
                INSERT INTO cews_forecaster_warning_snapshots (
                    archive_uid, period_id, period_label, hazard_type, pdcht_resolution_mode,
                    version_number, snapshot_status, is_active_version,
                    station_statuses_json, forecaster_interventions_json,
                    dss_initial_recommendation_json, final_recommendation_json,
                    final_narrative, change_notes,
                    jpg_filename, jpg_file_path, json_filename, json_file_path,
                    forecast_issue_date, evaluation_rule_version, geometry_version,
                    source_snapshot_id, saved_by, saved_at
                ) VALUES (
                    %s, %s, %s, %s, 'DASARIAN',
                    %s, %s, 1,
                    %s, %s,
                    %s, %s,
                    %s, %s,
                    %s, %s, %s, %s,
                    %s, %s, %s,
                    %s, %s, %s
                )
                """,
                (
                    archive_uid,
                    pid,
                    period_label or pid,
                    hz,
                    next_ver,
                    st,
                    json.dumps(station_statuses or [], ensure_ascii=False, default=str),
                    json.dumps(forecaster_interventions or {}, ensure_ascii=False, default=str),
                    json.dumps(dss_initial_recommendation, ensure_ascii=False, default=str) if dss_initial_recommendation is not None else None,
                    json.dumps(final_recommendation, ensure_ascii=False, default=str) if final_recommendation is not None else None,
                    final_narrative or "",
                    change_notes or "",
                    jpg_filename,
                    jpg_file_path,
                    json_filename,
                    json_file_path,
                    forecast_issue_date,
                    EVALUATION_RULE_VERSION,
                    GEOMETRY_VERSION,
                    source_snapshot_id,
                    operator,
                    now_wib,
                ),
            )
            new_id = cur.lastrowid
            cur.execute("SELECT * FROM cews_forecaster_warning_snapshots WHERE id = %s", (new_id,))
            saved_row = cur.fetchone()
        conn.commit()
        return {
            "status": "SUCCESS",
            "message": f"Hasil {hz} versi v{next_ver} ({st}) berhasil disimpan oleh {operator}.",
            "snapshot": _format_row(saved_row),
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_forecaster_snapshot(
    period_id: str,
    hazard_type: str,
    version_number: Optional[int] = None,
) -> Dict[str, Any]:
    ensure_forecaster_archive_table()
    pid = str(period_id or "").strip()
    hz = _normalize_hazard(hazard_type)

    active_info = get_active_period()
    active_pid = str(active_info.get("period_id") or "").strip()
    is_historical_period = bool(active_pid and pid and pid != active_pid)

    with get_db() as conn:
        with conn.cursor() as cur:
            if version_number is not None:
                cur.execute(
                    """
                    SELECT * FROM cews_forecaster_warning_snapshots
                    WHERE period_id = %s AND hazard_type = %s AND version_number = %s
                    LIMIT 1
                    """,
                    (pid, hz, int(version_number)),
                )
            else:
                cur.execute(
                    """
                    SELECT * FROM cews_forecaster_warning_snapshots
                    WHERE period_id = %s AND hazard_type = %s AND is_active_version = 1
                    ORDER BY version_number DESC
                    LIMIT 1
                    """,
                    (pid, hz),
                )
            row = cur.fetchone()

            cur.execute(
                """
                SELECT COUNT(*) AS cnt FROM cews_forecaster_warning_snapshots
                WHERE period_id = %s AND hazard_type = %s
                """,
                (pid, hz),
            )
            total_versions = int(cur.fetchone()["cnt"] or 0)

    if row:
        formatted = _format_row(row)
        return {
            "period_id": pid,
            "hazard_type": hz,
            "active_period_id": active_pid,
            "is_historical_period": is_historical_period,
            "has_saved_result": True,
            "total_versions": total_versions,
            "source_type": formatted["source_type"],
            "source_label": formatted["source_label"],
            "empty_state_message": None,
            "snapshot": formatted,
        }

    if is_historical_period:
        return {
            "period_id": pid,
            "hazard_type": hz,
            "active_period_id": active_pid,
            "is_historical_period": True,
            "has_saved_result": False,
            "total_versions": 0,
            "source_type": "EMPTY_HISTORICAL",
            "source_label": "Belum Ada Output Tersimpan",
            "empty_state_message": EMPTY_HISTORICAL_MESSAGE,
            "snapshot": None,
        }

    return {
        "period_id": pid,
        "hazard_type": hz,
        "active_period_id": active_pid,
        "is_historical_period": False,
        "has_saved_result": False,
        "total_versions": 0,
        "source_type": "DSS_RECOMMENDATION",
        "source_label": "Rekomendasi Awal DSS-PIK (Belum Ada Output Tersimpan)",
        "empty_state_message": None,
        "snapshot": None,
    }


def list_forecaster_snapshot_history(
    period_id: str,
    hazard_type: str,
) -> Dict[str, Any]:
    ensure_forecaster_archive_table()
    pid = str(period_id or "").strip()
    hz = _normalize_hazard(hazard_type)
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT *
                FROM cews_forecaster_warning_snapshots
                WHERE period_id = %s AND hazard_type = %s
                ORDER BY version_number DESC
                """,
                (pid, hz),
            )
            rows = cur.fetchall()
    items = [_format_row(r, include_heavy_payloads=False) for r in rows]
    return {
        "period_id": pid,
        "hazard_type": hz,
        "total_versions": len(items),
        "history": items,
    }


def resolve_archive_artifact_path(archive_id: int, artifact_type: str) -> Tuple[Path, str, str]:
    ensure_forecaster_archive_table()
    atype = str(artifact_type or "").strip().lower()
    if atype not in ("jpg", "json"):
        raise ValueError("Tipe artefak tidak valid. Hanya 'jpg' atau 'json' yang diizinkan.")

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT jpg_filename, jpg_file_path, json_filename, json_file_path
                FROM cews_forecaster_warning_snapshots
                WHERE id = %s
                LIMIT 1
                """,
                (int(archive_id),),
            )
            row = cur.fetchone()

    if not row:
        raise FileNotFoundError(f"Arsip dengan ID {archive_id} tidak ditemukan.")

    if atype == "jpg":
        rel = row.get("jpg_file_path")
        fname = row.get("jpg_filename") or f"archive_{archive_id}.jpg"
        media_type = "image/jpeg"
    else:
        rel = row.get("json_file_path")
        fname = row.get("json_filename") or f"archive_{archive_id}.json"
        media_type = "application/json"

    if not rel:
        raise FileNotFoundError(
            f"Arsip ini tidak memiliki file {atype.upper()} (misalnya status AMAN tidak memerlukan peta JPG)."
        )

    resolved = _safe_resolve_under_archive(rel)
    if not resolved or not resolved.is_file():
        raise FileNotFoundError(f"File arsip {atype.upper()} tidak ditemukan pada penyimpanan persisten.")

    return resolved, str(fname), media_type


def build_webgis_kecamatan_geojson(
    period_id: Optional[str] = None,
    hazard_type: str = "PDCHT",
    kecamatan_decisions_override: Optional[Dict[str, Any]] = None,
    decision_source_label: Optional[str] = None,
    pdcht_resolution: str = "DASARIAN",
) -> Dict[str, Any]:
    """
    WebGIS-ready Kecamatan Polygon-Fill-Only GeoJSON for Web Stasiun Meteorologi & SIH3.
    - Uses official 80-kecamatan GDB-derived geometry (EPSG:4326).
    - Honors explicit `pdcht_resolution` when specified (default 'DASARIAN').
    - Strictly omits boundary strokes/borders (`stroke: False`, `weight: 0`, `border_overlay: False`).
    """
    from backend.decision_engine import normalize_pdcht_resolution_mode
    from backend.regional_warning_service import compute_kecamatan_recommendations

    hz = _normalize_hazard(hazard_type)
    eff_mode = normalize_pdcht_resolution_mode(pdcht_resolution) if hz == "PDCHT" else "DASARIAN"
    if hz == "AMAN":
        resolved_pid = str(period_id or "").strip() or str(get_active_period().get("period_id") or "")
        kec_bundle = {"period_id": resolved_pid, "kecamatan": []}
    else:
        kec_bundle = compute_kecamatan_recommendations(
            period_id=period_id,
            pdcht_resolution=eff_mode,
        )
        resolved_pid = kec_bundle["period_id"]

    fc_final_map: Dict[str, str] = {}
    decision_source = decision_source_label or "DSS_RECOMMENDATION"

    if isinstance(kecamatan_decisions_override, dict) and kecamatan_decisions_override:
        for k_id, val in kecamatan_decisions_override.items():
            if isinstance(val, dict):
                fc_final_map[str(k_id).upper()] = str(val.get("classification") or val.get("level") or "AMAN").upper()
            elif isinstance(val, str):
                fc_final_map[str(k_id).upper()] = val.upper()
    else:
        fc_res = get_forecaster_snapshot(resolved_pid, hz)
        if fc_res.get("has_saved_result") and fc_res["snapshot"]["snapshot_status"] == "FINAL":
            decision_source = f"FORECASTER_FINAL_v{fc_res['snapshot']['version_number']}"
            interventions = fc_res["snapshot"].get("forecaster_interventions") or {}
            k_source = interventions.get("kecamatan_decisions") if isinstance(interventions, dict) and isinstance(interventions.get("kecamatan_decisions"), dict) else interventions
            if isinstance(k_source, dict):
                for k_id, val in k_source.items():
                    if isinstance(val, dict):
                        fc_final_map[str(k_id).upper()] = str(val.get("classification") or val.get("level") or "AMAN").upper()
                    elif isinstance(val, str):
                        fc_final_map[str(k_id).upper()] = val.upper()

    kec_by_id = {str(k["kecamatan_id"]).upper(): k for k in kec_bundle.get("kecamatan", [])}

    if not KECAMATAN_GEOJSON_PATH.exists():
        raise FileNotFoundError(f"Official Kecamatan GeoJSON not found at: {KECAMATAN_GEOJSON_PATH}")

    with open(KECAMATAN_GEOJSON_PATH, "r", encoding="utf-8") as f:
        raw_geo = json.load(f)

    from backend.zom_service import get_kecamatan_zom_lookup
    zom_lookup = get_kecamatan_zom_lookup()

    out_features = []
    for feat in raw_geo.get("features", []):
        props = dict(feat.get("properties") or {})
        kid = str(props.get("kecamatan_id") or f"{props.get('KABKOT','')}_{props.get('KECAMATAN','')}".replace(" ", "_")).upper()
        k_rec = kec_by_id.get(kid)
        zom_info = zom_lookup.get(kid) or {}

        if kid in fc_final_map:
            level = fc_final_map[kid]
        elif hz == "AMAN":
            level = "AMAN"
        elif k_rec:
            hz_key = "pdcht" if hz == "PDCHT" else "pdkm"
            level = str(k_rec.get(hz_key, {}).get("recommended_level") or "INSUFFICIENT_DATA").upper()
        else:
            level = "INSUFFICIENT_DATA"

        fill_color = LEVEL_FILL_HEX.get(level, "#94A3B8")
        out_features.append({
            "type": "Feature",
            "properties": {
                "kecamatan_id": kid,
                "kecamatan_name": props.get("WADMKC") or props.get("KECAMATAN") or "",
                "kabkot": props.get("WADMKK") or props.get("KABKOT") or "",
                "region_name": props.get("region_name") or "",
                "kdcpum": props.get("KDCPUM") or "",
                "kdpkab": props.get("KDPKAB") or "",
                "zom_label": zom_info.get("zom_label") or "Non-ZOM",
                "zom_codes": zom_info.get("zom_codes") or [],
                "period_id": resolved_pid,
                "hazard_type": hz,
                "pdcht_resolution_mode": eff_mode if hz == "PDCHT" else None,
                "warning_level": level,
                "decision_source": decision_source,
                "fill": True,
                "fillColor": fill_color,
                "fillOpacity": 0.55,
                "stroke": False,
                "weight": 0,
                "strokeOpacity": 0,
                "strokeWidth": 0,
                "stroke-opacity": 0,
                "stroke-width": 0,
                "border_overlay": False,
            },
            "geometry": _sanitize_geojson_geometry(feat["geometry"], ndigits=5),
        })

    return {
        "type": "FeatureCollection",
        "metadata": {
            "system": "DSS-PIK",
            "institution": "BMKG Stasiun Meteorologi Kelas II Raja Haji Fisabilillah Tanjungpinang",
            "period_id": resolved_pid,
            "hazard_type": hz,
            "pdcht_resolution_mode": eff_mode if hz == "PDCHT" else None,
            "decision_source": decision_source,
            "source_gdb": "BATASWILAYAH_KECAMATAN.gdb",
            "source_layer": "BATAS_KECAMATAN_AR",
            "crs": "EPSG:4326",
            "total_kecamatan": len(out_features),
            "render_mode": "POLYGON_FILL_ONLY",
            "duplicate_boundary_overlay": False,
        },
        "features": out_features,
    }
