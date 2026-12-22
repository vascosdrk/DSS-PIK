"""
backend/climate_normals_service.py

Canonical Climate Normals & Sifat Hujan Engine (ASH / PSH) for DSS-PIK BMKG Kepulauan Riau.
- Loads & caches `backend/assets/climate_normals_kepri.json` (52 active manual stations with
  36 dasarian normals + 12 monthly normals; 5 ARG stations cleanly excluded with has_normal=False).
- Computes Analisis Curah Hujan & Sifat Hujan (ACH / ASH) from `cews_rainfall_daily`
  (in-memory normalization: 9999 -> 0.0, 8888/TTU -> 0.0, without ever mutating DB).
- Computes Prakiraan Curah Hujan & Sifat Hujan (PCH / PSH) from
  `cews_forecast_deterministic_snapshot` (ENSMEAN, preferring ADJUSTED over REGULAR).
- Provides official BMKG classification helpers:
  * 3-class Operational SH: BN (<85%), N (85-115%), AN (>115%)
  * 7-class Cartographic SH (GIS): 1..7
  * 9-class CH Dasarian & 9-class CH Bulanan (strict clean upper-inclusive boundaries)
"""

from __future__ import annotations

import calendar
import io
import json
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from backend.config import ARG_STATION_IDS, INSTITUTION_NAME, SYSTEM_NAME
from backend.database import get_db
from backend.station_order import get_canonical_rank

PROJECT_ROOT = Path(__file__).resolve().parent.parent
NORMALS_ASSET_PATH = PROJECT_ROOT / "backend" / "assets" / "climate_normals_kepri.json"

MONTH_NAMES_ID: Dict[int, str] = {
    1: "Januari",
    2: "Februari",
    3: "Maret",
    4: "April",
    5: "Mei",
    6: "Juni",
    7: "Juli",
    8: "Agustus",
    9: "September",
    10: "Oktober",
    11: "November",
    12: "Desember",
}

ROMAN_DASARIAN: Dict[int, str] = {1: "I", 2: "II", 3: "III"}

CH_DASARIAN_CLASSES: List[Tuple[int, str, float]] = [
    (1, "0-10 mm", 10.0),
    (2, "11-20 mm", 20.0),
    (3, "21-50 mm", 50.0),
    (4, "51-75 mm", 75.0),
    (5, "76-100 mm", 100.0),
    (6, "101-150 mm", 150.0),
    (7, "151-200 mm", 200.0),
    (8, "201-300 mm", 300.0),
    (9, ">300 mm", float("inf")),
]

CH_BULANAN_CLASSES: List[Tuple[int, str, float]] = [
    (1, "0-20 mm", 20.0),
    (2, "21-50 mm", 50.0),
    (3, "51-100 mm", 100.0),
    (4, "101-150 mm", 150.0),
    (5, "151-200 mm", 200.0),
    (6, "201-300 mm", 300.0),
    (7, "301-400 mm", 400.0),
    (8, "401-500 mm", 500.0),
    (9, ">500 mm", float("inf")),
]

SH_7CLASS_LABELS: Dict[int, str] = {
    1: "0-30% (BN Sangat Rendah)",
    2: "31-50% (BN Rendah)",
    3: "51-84% (BN)",
    4: "85-115% (N)",
    5: "116-150% (AN)",
    6: "151-200% (AN Tinggi)",
    7: ">200% (AN Sangat Tinggi)",
}

_MISSING_STATUSES = frozenset({"MISSING", "MISSING_INTERNAL", "DAMAGED", "AMBIGUOUS", "VOID"})
_ZERO_SYMBOLS = frozenset({"8888", "TTU", "9999", "-", "0", "0.0"})


@lru_cache(maxsize=1)
def load_climate_normals_asset() -> Dict[str, Any]:
    """Load and cache canonical Kepri climate normals JSON asset."""
    if not NORMALS_ASSET_PATH.is_file():
        raise FileNotFoundError(f"Canonical climate normals asset not found: {NORMALS_ASSET_PATH}")
    return json.loads(NORMALS_ASSET_PATH.read_text(encoding="utf-8"))


def get_manual_stations_with_normals() -> List[Dict[str, Any]]:
    """Return canonical-ordered list of all 52 manual stations that have climate normals."""
    asset = load_climate_normals_asset()
    stations = asset.get("stations", {})
    manual = [
        st for st in stations.values()
        if not st.get("is_arg", False) and st.get("has_normal", False)
    ]
    manual.sort(key=lambda s: (get_canonical_rank(s.get("station_id")), str(s.get("station_id") or "")))
    return manual


def get_all_canonical_stations() -> List[Dict[str, Any]]:
    """Return all 57 canonical stations (52 manual + 5 ARG) in canonical CH order."""
    asset = load_climate_normals_asset()
    stations = list(asset.get("stations", {}).values())
    stations.sort(key=lambda s: (get_canonical_rank(s.get("station_id")), str(s.get("station_id") or "")))
    return stations


def get_station_normal(
    station_id: str,
    month: int,
    dasarian: Optional[int] = None,
    resolution: str = "DASARIAN",
) -> Tuple[Optional[float], Optional[str]]:
    """Return (normal_mm, normal_source) for a station & period. ARG returns (None, None)."""
    sid = str(station_id or "").strip().upper()
    if sid in ARG_STATION_IDS:
        return None, None
    asset = load_climate_normals_asset()
    st = asset.get("stations", {}).get(sid)
    if not st or not st.get("has_normal", False):
        return None, None

    res = str(resolution or "DASARIAN").upper().strip()
    if res == "BULANAN":
        val = st.get("monthly_normals", {}).get(f"{int(month):02d}")
        return (float(val) if val is not None else None), st.get("monthly_normal_source")
    if dasarian is None or int(dasarian) not in (1, 2, 3):
        raise ValueError(f"Invalid dasarian: {dasarian!r} (expected 1, 2, or 3)")
    key = f"{int(month):02d}-{int(dasarian)}"
    val = st.get("dasarian_normals", {}).get(key)
    return (float(val) if val is not None else None), "OFFICIAL_DASARIAN"


def dasarian_date_range(year: int, month: int, dasarian: int) -> Tuple[date, date, int]:
    """Return (start_date, end_date, expected_days) for a BMKG dasarian."""
    y, m, d = int(year), int(month), int(dasarian)
    if not (1 <= m <= 12):
        raise ValueError(f"Invalid month: {m}")
    if d not in (1, 2, 3):
        raise ValueError(f"Invalid dasarian: {d}")
    last_day = calendar.monthrange(y, m)[1]
    if d == 1:
        s, e = date(y, m, 1), date(y, m, 10)
    elif d == 2:
        s, e = date(y, m, 11), date(y, m, 20)
    else:
        s, e = date(y, m, 21), date(y, m, last_day)
    return s, e, (e - s).days + 1


def monthly_date_range(year: int, month: int) -> Tuple[date, date, int]:
    """Return (start_date, end_date, expected_days) for a calendar month."""
    y, m = int(year), int(month)
    if not (1 <= m <= 12):
        raise ValueError(f"Invalid month: {m}")
    last_day = calendar.monthrange(y, m)[1]
    s, e = date(y, m, 1), date(y, m, last_day)
    return s, e, last_day


def period_date_range(
    year: int,
    month: int,
    dasarian: Optional[int] = None,
    resolution: str = "DASARIAN",
) -> Tuple[date, date, int, str]:
    """Return (start_date, end_date, expected_days, period_label)."""
    res = str(resolution or "DASARIAN").upper().strip()
    m_name = MONTH_NAMES_ID.get(int(month), str(month))
    if res == "BULANAN":
        s, e, n = monthly_date_range(year, month)
        return s, e, n, f"{m_name} {int(year)}"
    if dasarian is None:
        raise ValueError("Parameter dasarian (1, 2, atau 3) wajib diisi untuk resolusi DASARIAN.")
    s, e, n = dasarian_date_range(year, month, int(dasarian))
    return s, e, n, f"Dasarian {ROMAN_DASARIAN[int(dasarian)]} {m_name} {int(year)}"


# ==============================================================================
# OFFICIAL BMKG CLASSIFICATION HELPERS
# ==============================================================================

def classify_sh_3class(sh_pct: Optional[float]) -> Optional[str]:
    """3-class operational BMKG Sifat Hujan: BN (<85%), N (85-115%), AN (>115%)."""
    if sh_pct is None:
        return None
    v = float(sh_pct)
    if v < 85.0:
        return "BN"
    if v <= 115.0:
        return "N"
    return "AN"


def classify_sh_7class(sh_pct: Optional[float]) -> Tuple[Optional[int], Optional[str]]:
    """7-class cartographic BMKG Sifat Hujan matching GIS color scale."""
    if sh_pct is None:
        return None, None
    v = float(sh_pct)
    if v <= 30.0:
        cls = 1
    elif v <= 50.0:
        cls = 2
    elif v < 85.0:
        cls = 3
    elif v <= 115.0:
        cls = 4
    elif v <= 150.0:
        cls = 5
    elif v <= 200.0:
        cls = 6
    else:
        cls = 7
    return cls, SH_7CLASS_LABELS[cls]


def compute_sh_metrics(
    ch_mm: Optional[float],
    normal_mm: Optional[float],
) -> Dict[str, Any]:
    """Safely compute % normal and 3-class / 7-class Sifat Hujan with zero-normal guard."""
    if ch_mm is None:
        return {
            "sh_pct": None,
            "sh_category": None,
            "sh_class_7": None,
            "sh_label_7": None,
            "sh_note": "NO_DATA",
        }
    if normal_mm is None:
        return {
            "sh_pct": None,
            "sh_category": None,
            "sh_class_7": None,
            "sh_label_7": None,
            "sh_note": "NO_NORMAL",
        }
    if float(normal_mm) <= 0.0:
        return {
            "sh_pct": None,
            "sh_category": None,
            "sh_class_7": None,
            "sh_label_7": None,
            "sh_note": "NORMAL_ZERO",
        }
    sh_pct = round((float(ch_mm) / float(normal_mm)) * 100.0, 2)
    cat3 = classify_sh_3class(sh_pct)
    cls7, lbl7 = classify_sh_7class(sh_pct)
    return {
        "sh_pct": sh_pct,
        "sh_category": cat3,
        "sh_class_7": cls7,
        "sh_label_7": lbl7,
        "sh_note": "OK",
    }


def classify_ch_dasarian_9class(ch_mm: Optional[float]) -> Tuple[Optional[int], Optional[str]]:
    """9-class CH Dasarian using strict clean upper-inclusive boundaries."""
    if ch_mm is None:
        return None, None
    v = float(ch_mm)
    for cls, label, upper in CH_DASARIAN_CLASSES:
        if v <= upper:
            return cls, label
    return 9, ">300 mm"


def classify_ch_bulanan_9class(ch_mm: Optional[float]) -> Tuple[Optional[int], Optional[str]]:
    """9-class CH Bulanan using strict clean upper-inclusive boundaries."""
    if ch_mm is None:
        return None, None
    v = float(ch_mm)
    for cls, label, upper in CH_BULANAN_CLASSES:
        if v <= upper:
            return cls, label
    return 9, ">500 mm"


def classify_ch_9class(ch_mm: Optional[float], resolution: str = "DASARIAN") -> Tuple[Optional[int], Optional[str]]:
    res = str(resolution or "DASARIAN").upper().strip()
    if res == "BULANAN":
        return classify_ch_bulanan_9class(ch_mm)
    return classify_ch_dasarian_9class(ch_mm)


def get_ch_class_defs(resolution: str = "DASARIAN") -> List[Dict[str, Any]]:
    res = str(resolution or "DASARIAN").upper().strip()
    defs = CH_BULANAN_CLASSES if res == "BULANAN" else CH_DASARIAN_CLASSES
    return [{"class": c, "label": lbl} for c, lbl, _ in defs]


# ==============================================================================
# IN-MEMORY DAILY RAINFALL NORMALIZATION (NO DB MUTATION)
# ==============================================================================

def normalize_daily_rainfall_for_accumulation(
    rainfall_mm: Any,
    obs_status: Optional[str] = None,
    original_symbol: Optional[str] = None,
    is_missing: Any = 0,
) -> Optional[float]:
    """Normalize a single daily DB row for CH accumulation / SH / verification.
    - VOID / MISSING / DAMAGED / AMBIGUOUS -> None (unreported / excluded)
    - 9999 -> 0.0 mm (in-memory only, never mutates raw DB)
    - 8888 / TTU -> 0.0 mm
    - Valid numeric >= 0 -> float(rainfall_mm)
    """
    status_u = str(obs_status or "").strip().upper()
    sym_u = str(original_symbol or "").strip().upper()

    if status_u in _MISSING_STATUSES:
        return None
    if status_u == "TTU" or sym_u in ("8888", "TTU", "9999"):
        return 0.0
    if rainfall_mm is None:
        if sym_u in _ZERO_SYMBOLS:
            return 0.0
        return None
    try:
        val = float(rainfall_mm)
    except (TypeError, ValueError):
        return None
    if val in (8888.0, 9999.0):
        return 0.0
    if val < 0.0:
        return None
    if int(is_missing or 0) == 1 and status_u not in ("OBSERVED_VALID", "OBSERVED_ZERO", "CORRECTED", "TTU"):
        return None
    return val


# ==============================================================================
# OBSERVED (ACH/ASH) & FORECAST (PCH/PSH) DATA LOADERS
# ==============================================================================

def load_observed_ch_period(
    year: int,
    month: int,
    dasarian: Optional[int] = None,
    resolution: str = "DASARIAN",
    station_ids: Optional[List[str]] = None,
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """Aggregate observed daily rainfall from `cews_rainfall_daily` for a Dasarian or Monthly period."""
    start_d, end_d, expected_days, period_label = period_date_range(year, month, dasarian, resolution)
    sid_filter = [str(s).strip().upper() for s in station_ids] if station_ids else None

    sql = """
        SELECT UPPER(station_id) AS station_id, observation_date, rainfall_mm,
               obs_status, original_symbol, is_missing
        FROM cews_rainfall_daily
        WHERE observation_date >= %s AND observation_date <= %s
          AND COALESCE(UPPER(obs_status), '') != 'VOID'
    """
    params: List[Any] = [start_d.isoformat(), end_d.isoformat()]
    if sid_filter:
        placeholders = ",".join(["%s"] * len(sid_filter))
        sql += f" AND UPPER(station_id) IN ({placeholders})"
        params.extend(sid_filter)

    by_sid_days: Dict[str, Dict[str, float]] = {}
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            for row in cur.fetchall():
                sid = row["station_id"]
                val = normalize_daily_rainfall_for_accumulation(
                    row.get("rainfall_mm"),
                    row.get("obs_status"),
                    row.get("original_symbol"),
                    row.get("is_missing"),
                )
                if val is None:
                    continue
                d_key = str(row["observation_date"])
                by_sid_days.setdefault(sid, {})[d_key] = val

    out: Dict[str, Dict[str, Any]] = {}
    for sid, day_map in by_sid_days.items():
        reported = len(day_map)
        is_complete = reported >= expected_days
        total_mm = round(sum(day_map.values()), 2)
        out[sid] = {
            "ch_mm": total_mm,
            "complete_ch_mm": total_mm if is_complete else None,
            "reported_days": reported,
            "expected_days": expected_days,
            "missing_days": max(0, expected_days - reported),
            "is_complete": is_complete,
        }

    meta = {
        "start_date": start_d.isoformat(),
        "end_date": end_d.isoformat(),
        "expected_days": expected_days,
        "period_label": period_label,
    }
    return out, meta


def load_forecast_ch_period(
    year: int,
    month: int,
    dasarian: Optional[int] = None,
    resolution: str = "DASARIAN",
    vintage_date: Optional[str] = None,
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """Load ECMWF deterministic ENSMEAN forecast from `cews_forecast_deterministic_snapshot`.
    Prefers ADJUSTED over REGULAR for a given issue_date; defaults to latest issue_date available
    for the target period if vintage_date is omitted.
    """
    res = str(resolution or "DASARIAN").upper().strip()
    target_das = int(dasarian) if (res == "DASARIAN" and dasarian is not None) else 0

    with get_db() as conn:
        with conn.cursor() as cur:
            # Discover all available vintages for this target period
            if res == "BULANAN":
                cur.execute(
                    """
                    SELECT DISTINCT issue_date
                    FROM cews_forecast_deterministic_snapshot
                    WHERE UPPER(forecast_resolution) = 'BULANAN'
                      AND target_year = %s AND target_month = %s
                      AND UPPER(forecast_variable) = 'ENSMEAN'
                      AND COALESCE(is_voided, 0) = 0
                    ORDER BY issue_date DESC
                    """,
                    (int(year), int(month)),
                )
            else:
                cur.execute(
                    """
                    SELECT DISTINCT issue_date
                    FROM cews_forecast_deterministic_snapshot
                    WHERE UPPER(forecast_resolution) = 'DASARIAN'
                      AND target_year = %s AND target_month = %s AND target_dasarian = %s
                      AND UPPER(forecast_variable) = 'ENSMEAN'
                      AND COALESCE(is_voided, 0) = 0
                    ORDER BY issue_date DESC
                    """,
                    (int(year), int(month), target_das),
                )
            avail_vintages = [str(r["issue_date"]) for r in cur.fetchall() if r.get("issue_date")]

            chosen_vintage = str(vintage_date).strip() if vintage_date else (avail_vintages[0] if avail_vintages else None)
            if not chosen_vintage:
                return {}, {
                    "selected_vintage": None,
                    "available_vintages": avail_vintages,
                }

            if res == "BULANAN":
                cur.execute(
                    """
                    SELECT UPPER(station_id) AS station_id, value_mm, adjustment_status,
                           issue_date, source_file
                    FROM cews_forecast_deterministic_snapshot
                    WHERE UPPER(forecast_resolution) = 'BULANAN'
                      AND target_year = %s AND target_month = %s
                      AND issue_date = %s
                      AND UPPER(forecast_variable) = 'ENSMEAN'
                      AND COALESCE(is_voided, 0) = 0
                    ORDER BY UPPER(station_id) ASC,
                             CASE WHEN UPPER(COALESCE(adjustment_status, 'REGULAR')) = 'ADJUSTED' THEN 0 ELSE 1 END ASC,
                             id DESC
                    """,
                    (int(year), int(month), chosen_vintage),
                )
            else:
                cur.execute(
                    """
                    SELECT UPPER(station_id) AS station_id, value_mm, adjustment_status,
                           issue_date, source_file
                    FROM cews_forecast_deterministic_snapshot
                    WHERE UPPER(forecast_resolution) = 'DASARIAN'
                      AND target_year = %s AND target_month = %s AND target_dasarian = %s
                      AND issue_date = %s
                      AND UPPER(forecast_variable) = 'ENSMEAN'
                      AND COALESCE(is_voided, 0) = 0
                    ORDER BY UPPER(station_id) ASC,
                             CASE WHEN UPPER(COALESCE(adjustment_status, 'REGULAR')) = 'ADJUSTED' THEN 0 ELSE 1 END ASC,
                             id DESC
                    """,
                    (int(year), int(month), target_das, chosen_vintage),
                )
            rows = cur.fetchall()

    out: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        sid = r["station_id"]
        if sid in out:
            continue  # First row wins (ADJUSTED > REGULAR, newest id)
        if r.get("value_mm") is None:
            continue
        out[sid] = {
            "ch_mm": round(float(r["value_mm"]), 2),
            "adjustment_status": str(r.get("adjustment_status") or "REGULAR").upper(),
            "issue_date": str(r.get("issue_date")),
            "source_file": r.get("source_file"),
        }

    # Overlay non-destructive forecaster inline adjustments so PSH, Verifikasi & GIS Prediksi use effective values
    try:
        from backend.forecast_adjustment_service import get_adjustments_map

        t_period = (
            f"{int(year):04d}-{int(month):02d}-das{target_das}"
            if res == "DASARIAN"
            else f"{int(year):04d}-{int(month):02d}"
        )
        adj_map = get_adjustments_map(
            forecast_type="DETERMINISTIC",
            resolution=res,
            target_period=t_period,
            vintage=chosen_vintage,
        )
        for sid, ov in adj_map.items():
            ov_mm = (ov.get("adjusted_payload") or {}).get("value_mm")
            if ov_mm is None:
                continue
            if sid in out:
                out[sid]["raw_ch_mm"] = out[sid]["ch_mm"]
                out[sid]["ch_mm"] = round(float(ov_mm), 2)
                out[sid]["is_adjusted"] = True
                out[sid]["adjustment_note"] = ov.get("note")
            else:
                out[sid] = {
                    "ch_mm": round(float(ov_mm), 2),
                    "adjustment_status": "ADJUSTED",
                    "issue_date": str(chosen_vintage),
                    "source_file": "FORECASTER_ADJUSTMENT",
                    "is_adjusted": True,
                    "adjustment_note": ov.get("note"),
                }
    except Exception:
        pass

    return out, {
        "selected_vintage": chosen_vintage,
        "available_vintages": avail_vintages,
    }


def get_sifat_hujan_table(
    year: int,
    month: int,
    dasarian: Optional[int] = None,
    resolution: str = "DASARIAN",
    source: str = "ANALYSIS",
    vintage_date: Optional[str] = None,
    require_complete_obs: bool = False,
) -> Dict[str, Any]:
    """Build complete ASH / PSH table for all 52 manual stations (5 ARG excluded)."""
    res = str(resolution or "DASARIAN").upper().strip()
    src = str(source or "ANALYSIS").upper().strip()
    if res not in ("DASARIAN", "BULANAN"):
        raise ValueError(f"Unsupported resolution: {resolution}")
    if src not in ("ANALYSIS", "FORECAST", "BOTH"):
        raise ValueError(f"Unsupported source: {source}")

    manual_stations = get_manual_stations_with_normals()
    manual_ids = [s["station_id"] for s in manual_stations]

    start_d, end_d, expected_days, period_label = period_date_range(year, month, dasarian, res)

    obs_map: Dict[str, Dict[str, Any]] = {}
    fc_map: Dict[str, Dict[str, Any]] = {}
    fc_meta: Dict[str, Any] = {"selected_vintage": None, "available_vintages": []}

    if src in ("ANALYSIS", "BOTH"):
        obs_map, _ = load_observed_ch_period(year, month, dasarian, res, station_ids=manual_ids)
    if src in ("FORECAST", "BOTH"):
        fc_map, fc_meta = load_forecast_ch_period(year, month, dasarian, res, vintage_date=vintage_date)

    items: List[Dict[str, Any]] = []
    counts = {"BN": 0, "N": 0, "AN": 0, "NO_DATA": 0, "NORMAL_ZERO": 0, "INCOMPLETE_OBS": 0}

    for st in manual_stations:
        sid = st["station_id"]
        normal_mm, normal_src = get_station_normal(sid, month, dasarian, res)

        obs_info = obs_map.get(sid)
        fc_info = fc_map.get(sid)

        if src == "FORECAST":
            active_ch = fc_info["ch_mm"] if fc_info else None
        else:
            if obs_info:
                active_ch = obs_info["complete_ch_mm"] if require_complete_obs else obs_info["ch_mm"]
            else:
                active_ch = None

        sh = compute_sh_metrics(active_ch, normal_mm)
        ch_cls9, ch_lbl9 = classify_ch_9class(active_ch, res)

        # Also attach counterpart metrics when BOTH
        fc_sh = compute_sh_metrics(fc_info["ch_mm"] if fc_info else None, normal_mm) if src == "BOTH" else None

        cat = sh["sh_category"]
        if cat in ("BN", "N", "AN"):
            counts[cat] += 1
        elif sh["sh_note"] == "NORMAL_ZERO":
            counts["NORMAL_ZERO"] += 1
        else:
            counts["NO_DATA"] += 1

        if src in ("ANALYSIS", "BOTH") and (not obs_info or not obs_info["is_complete"]):
            counts["INCOMPLETE_OBS"] += 1

        row_obj: Dict[str, Any] = {
            "station_id": sid,
            "excel_code": st.get("excel_code"),
            "station_name": st["station_name"],
            "kabupaten": st["kabupaten"],
            "latitude": st.get("latitude"),
            "longitude": st.get("longitude"),
            "is_arg": False,
            "has_normal": True,
            "normal_mm": normal_mm,
            "normal_source": normal_src,
            "metadata_period": st.get("metadata_period"),
            "ch_mm": active_ch,
            "ch_class_9": ch_cls9,
            "ch_label_9": ch_lbl9,
            "sh_pct": sh["sh_pct"],
            "sh_category": sh["sh_category"],
            "sh_class_7": sh["sh_class_7"],
            "sh_label_7": sh["sh_label_7"],
            "sh_note": sh["sh_note"],
            "reported_days": obs_info["reported_days"] if obs_info else 0,
            "expected_days": expected_days,
            "is_complete": obs_info["is_complete"] if obs_info else False,
            "forecast_adjustment": fc_info["adjustment_status"] if fc_info else None,
        }
        if src == "BOTH" and fc_sh is not None:
            row_obj["forecast_ch_mm"] = fc_info["ch_mm"] if fc_info else None
            row_obj["forecast_sh_pct"] = fc_sh["sh_pct"]
            row_obj["forecast_sh_category"] = fc_sh["sh_category"]
        items.append(row_obj)

    # Append the 5 ARG stations at the end in canonical order (excluded from summary aggregates)
    all_canonical = get_all_canonical_stations()
    arg_stations = [s for s in all_canonical if s.get("is_arg", False) or s.get("station_id") in ARG_STATION_IDS]
    for st in arg_stations:
        sid = st["station_id"]
        row_obj_arg: Dict[str, Any] = {
            "station_id": sid,
            "excel_code": st.get("excel_code"),
            "station_name": st["station_name"],
            "kabupaten": st["kabupaten"],
            "latitude": st.get("latitude"),
            "longitude": st.get("longitude"),
            "is_arg": True,
            "has_normal": False,
            "normal_mm": None,
            "normal_source": None,
            "metadata_period": None,
            "ch_mm": None,
            "ch_class_9": None,
            "ch_label_9": None,
            "sh_pct": None,
            "sh_category": None,
            "sh_class_7": None,
            "sh_label_7": None,
            "sh_note": "ARG (Tanpa Normal)",
            "reported_days": 0,
            "expected_days": expected_days,
            "is_complete": False,
            "forecast_adjustment": None,
        }
        if src == "BOTH":
            row_obj_arg["forecast_ch_mm"] = None
            row_obj_arg["forecast_sh_pct"] = None
            row_obj_arg["forecast_sh_category"] = None
        items.append(row_obj_arg)

    return {
        "system": SYSTEM_NAME,
        "institution": INSTITUTION_NAME,
        "resolution": res,
        "source": src,
        "year": int(year),
        "month": int(month),
        "dasarian": int(dasarian) if (res == "DASARIAN" and dasarian is not None) else None,
        "period_label": period_label,
        "start_date": start_d.isoformat(),
        "end_date": end_d.isoformat(),
        "expected_days": expected_days,
        "selected_vintage": fc_meta.get("selected_vintage"),
        "available_vintages": fc_meta.get("available_vintages", []),
        "total_stations": len(items),
        "manual_stations_count": len(manual_stations),
        "arg_excluded_count": len(ARG_STATION_IDS),
        "summary": counts,
        "items": items,
    }


def export_sifat_hujan_excel(
    year: int,
    month: int,
    dasarian: Optional[int] = None,
    resolution: str = "DASARIAN",
    source: str = "ANALYSIS",
    vintage_date: Optional[str] = None,
) -> Tuple[bytes, str]:
    """Generate formatted Excel (.xlsx) for ASH (Analisis) or PSH (Prakiraan) across 52 manual stations."""
    data = get_sifat_hujan_table(
        year=year,
        month=month,
        dasarian=dasarian,
        resolution=resolution,
        source=source,
        vintage_date=vintage_date,
    )
    wb = openpyxl.Workbook()
    ws = wb.active
    prefix = "PSH" if data["source"] == "FORECAST" else "ASH"
    res_tag = f"Dasarian_{ROMAN_DASARIAN[data['dasarian']]}" if data["resolution"] == "DASARIAN" else "Bulanan"
    ws.title = f"{prefix}_{res_tag}"[:31]

    hdr_fill = PatternFill("solid", fgColor="1E3A5F")
    hdr_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    title_font = Font(name="Calibri", size=12, bold=True, color="0F172A")
    sub_font = Font(name="Calibri", size=9, italic=True, color="475569")
    thin = Side(border_style="thin", color="CBD5E1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    cat_fills = {
        "BN": PatternFill("solid", fgColor="FEF3C7"),
        "N": PatternFill("solid", fgColor="DCFCE7"),
        "AN": PatternFill("solid", fgColor="DBEAFE"),
    }

    title_mode = "PRAKIRAAN (PCH / PSH - ECMWF ENSMEAN)" if data["source"] == "FORECAST" else "ANALISIS OBSERVASI (ACH / ASH)"
    ws["A1"] = f"REKAPITULASI CURAH HUJAN & SIFAT HUJAN — {title_mode}"
    ws["A1"].font = title_font
    ws["A2"] = (
        f"{INSTITUTION_NAME} | Periode: {data['period_label']} | "
        f"57 Pos Kanonis (52 Pos Manual dihitung + 5 Pos ARG di akhir dikecualikan dari normal)"
        + (f" | Vintage: {data['selected_vintage']}" if data.get("selected_vintage") else "")
    )
    ws["A2"].font = sub_font

    headers = [
        "No", "ID Stasiun", "Kode", "Nama Pos", "Kabupaten/Kota",
        "Lintang", "Bujur", "CH (mm)", "Kelas CH (1-9)", "Kategori CH",
        "Normal (mm)", "Sumber Normal", "% Normal", "Sifat Hujan (3-Kelas)",
        "Kelas SH GIS (1-7)", "Catatan / Hari Lapor",
    ]
    for col_idx, h in enumerate(headers, 1):
        cell = ws.cell(row=4, column=col_idx, value=h)
        cell.fill = hdr_fill
        cell.font = hdr_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border
    ws.row_dimensions[4].height = 26

    for idx, item in enumerate(data["items"], 1):
        r = 4 + idx
        note_str = (
            item["sh_note"]
            if item["sh_note"] != "OK"
            else (
                f"{item['reported_days']}/{item['expected_days']} hari"
                if data["source"] != "FORECAST"
                else (item.get("forecast_adjustment") or "REGULAR")
            )
        )
        vals = [
            idx,
            item["station_id"],
            item.get("excel_code") or "-",
            item["station_name"],
            item["kabupaten"],
            item.get("latitude"),
            item.get("longitude"),
            item["ch_mm"],
            item["ch_class_9"],
            item["ch_label_9"] or "-",
            item["normal_mm"],
            item.get("normal_source") or "-",
            item["sh_pct"],
            item["sh_category"] or "-",
            item["sh_class_7"],
            note_str,
        ]
        for c_idx, val in enumerate(vals, 1):
            c = ws.cell(row=r, column=c_idx, value=val)
            c.border = border
            c.font = Font(name="Calibri", size=10)
            if c_idx in (1, 2, 3, 9, 14, 15):
                c.alignment = Alignment(horizontal="center")
            elif c_idx in (6, 7, 8, 11, 13):
                c.alignment = Alignment(horizontal="right")
                if isinstance(val, (int, float)):
                    c.number_format = "0.00" if c_idx in (8, 11, 13) else "0.0000"
            if c_idx == 14 and item["sh_category"] in cat_fills:
                c.fill = cat_fills[item["sh_category"]]
                c.font = Font(name="Calibri", size=10, bold=True)

    widths = [5, 13, 9, 30, 22, 10, 11, 11, 12, 14, 12, 22, 11, 16, 14, 18]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A5"

    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    m_name = MONTH_NAMES_ID.get(int(month), f"{int(month):02d}")
    if data["resolution"] == "DASARIAN":
        fname = f"{prefix}_Kepri_{m_name}_{ROMAN_DASARIAN[int(dasarian)]}_{int(year)}.xlsx"
    else:
        fname = f"{prefix}_Kepri_Bulanan_{m_name}_{int(year)}.xlsx"
    return buf.getvalue(), fname
