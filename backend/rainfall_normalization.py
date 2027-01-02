"""
backend/rainfall_normalization.py
Single source of truth for converting MariaDB cews_rainfall_daily observations
into deterministic numeric rainfall values for downstream hydrometeorological
processing (SPI Daily, SPI Dasarian, SPI Bulanan, and related numeric analyses).

Operational Policy (DSS-PIK):
- TTU (Hujan Tidak Terukur / trace) remains stored as obs_status='TTU' /
  original_symbol='TTU' in MariaDB and displayed/exported as 'TTU' in the
  Rainfall Table, but is treated as 0.0 mm in all numeric processing.
- OBSERVED_ZERO ('-') -> 0.0 mm.
- OBSERVED_VALID / CORRECTED -> actual numeric rainfall_mm.
- MISSING, MISSING_INTERNAL, DAMAGED, AMBIGUOUS -> np.nan (never coerced to 0.0,
  even if legacy rows carry a numeric rainfall_mm value).
- VOID -> excluded from numeric calculations (returns np.nan if passed directly;
  also filtered via is_excluded_obs_status / SQL WHERE clause).
- Unknown or NULL obs_status -> fail-safe validation (never blindly accepted).
"""

from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Optional, Tuple

import numpy as np

# Context-aware rainfall convention labels (Sprint 3.5)
CONVENTION_DASH_HTH_ZERO_TTU = (
    "Konvensi Terdeteksi: '-' = Tidak Hujan (HTH) • 0 / TTU / 8888 = TTU"
)
CONVENTION_ZERO_HTH_8888_TTU = (
    "Konvensi Terdeteksi: 0 = Tidak Hujan (HTH) • 8888 / TTU = TTU"
)

# Statuses that must always map to NaN regardless of legacy numeric rainfall_mm
NON_NUMERIC_STATUSES = frozenset({
    "MISSING",
    "MISSING_INTERNAL",
    "DAMAGED",
    "AMBIGUOUS",
    "VOID",
})

# Statuses representing valid zero rainfall in numeric calculations
ZERO_NUMERIC_STATUSES = frozenset({
    "TTU",
    "OBSERVED_ZERO",
})

# Statuses whose numeric rainfall_mm column carries an observed measurement
MEASURED_NUMERIC_STATUSES = frozenset({
    "OBSERVED_VALID",
    "CORRECTED",
})

# Legacy sentinel values (e.g., 8888 = TTU, 9999 = MISSING) that are never valid mm
_LEGACY_SENTINEL_THRESHOLD = 8888.0


def is_excluded_obs_status(obs_status: Optional[str]) -> bool:
    """Returns True if the observation status must be completely excluded (VOID)."""
    return (obs_status or "").strip().upper() == "VOID"


def normalize_rainfall_for_numeric(
    rainfall_mm: Any,
    obs_status: Optional[str],
) -> float:
    """
    Deterministically converts a single cews_rainfall_daily record into a float
    (mm) or np.nan for numeric processing without mutating source DB records.
    """
    st = (obs_status or "").strip().upper()

    # 1. Explicit non-numeric / excluded statuses (including any MISSING* variant)
    if st in NON_NUMERIC_STATUSES or st.startswith("MISSING"):
        return float("nan")

    # 2. Operational zero-equivalent statuses (TTU and OBSERVED_ZERO)
    if st in ZERO_NUMERIC_STATUSES:
        return 0.0

    # 3. Measured numeric statuses
    if st in MEASURED_NUMERIC_STATUSES:
        return _parse_valid_numeric_mm(rainfall_mm)

    # 4. NULL / empty status: do NOT blindly accept; reject NULL/negative/sentinel values
    if not st:
        return float("nan")

    # 5. Any unrecognized status: fail-safe to NaN
    return float("nan")


def _parse_valid_numeric_mm(rainfall_mm: Any) -> float:
    if rainfall_mm is None:
        return float("nan")
    try:
        val = float(rainfall_mm)
    except (TypeError, ValueError):
        return float("nan")
    if math.isnan(val) or math.isinf(val):
        return float("nan")
    if abs(val - 8888.0) < 1e-6:
        return 0.0
    if val < 0.0 or val >= _LEGACY_SENTINEL_THRESHOLD:
        return float("nan")
    return val


def is_bmkg_8888_sentinel(
    rainfall_mm: Any,
    original_symbol: Optional[str] = None,
) -> bool:
    """
    Returns True if a daily rainfall record carries BMKG trace code `8888`
    (either as numeric 8888 / 8888.0 or string '8888' / '8888.0' / '8888,0').
    """
    if rainfall_mm is not None:
        try:
            fval = float(rainfall_mm)
            if not (math.isnan(fval) or math.isinf(fval)) and abs(fval - 8888.0) < 1e-6:
                return True
        except (TypeError, ValueError):
            pass

    if original_symbol is not None:
        sym = str(original_symbol).strip().upper()
        if sym in ("8888", "8888.0", "8888,0"):
            return True
    return False


def detect_rainfall_symbol_convention(
    raw_values: Iterable[Any],
    default_zero_means_ttu: bool = False,
) -> Tuple[bool, str, Dict[str, bool]]:
    """
    Context-aware BMKG rainfall symbol convention detector (Sprint 3.5):
      - Case 1 (`has_dash` is True, i.e., '-' appears in raw cells):
          zero_means_ttu = True  -> '-' = HTH (OBSERVED_ZERO), '0'/'0.0'/'TTU'/'8888' = TTU
      - Case 2 (`has_8888` is True and `has_dash` is False):
          zero_means_ttu = False -> '0'/'0.0' = HTH (OBSERVED_ZERO), '8888'/'TTU' = TTU
      - Case 3 (neither '-' nor '8888' appears):
          uses `default_zero_means_ttu` (False for ARG / RAW_LINGGA_CUMULATIVE, True for manual BMKG profiles).
    Returns `(zero_means_ttu, value_convention_label, {"has_dash": bool, "has_8888": bool})`.
    """
    has_dash = False
    has_8888 = False
    for raw_v in raw_values:
        if raw_v is None or isinstance(raw_v, bool):
            continue
        if isinstance(raw_v, (int, float)):
            try:
                fv = float(raw_v)
                if not (math.isnan(fv) or math.isinf(fv)) and abs(fv - 8888.0) < 1e-6:
                    has_8888 = True
            except (TypeError, ValueError):
                pass
            continue
        s = str(raw_v).strip()
        if not s:
            continue
        if s in ("-", "—", "–"):
            has_dash = True
        elif is_bmkg_8888_sentinel(None, s):
            has_8888 = True

    if has_dash:
        zero_means_ttu = True
    elif has_8888:
        zero_means_ttu = False
    else:
        zero_means_ttu = bool(default_zero_means_ttu)

    label = (
        CONVENTION_DASH_HTH_ZERO_TTU
        if zero_means_ttu
        else CONVENTION_ZERO_HTH_8888_TTU
    )
    return zero_means_ttu, label, {"has_dash": has_dash, "has_8888": has_8888}


def parse_contextual_rainfall_value(
    raw_val: Any,
    zero_means_ttu: bool = True,
    blank_as_missing: bool = False,
) -> Tuple[Optional[float], str, str]:
    """
    Explicit context-aware rainfall value parser (`zero_means_ttu: bool`):
      - `zero_means_ttu=True` (Manual / Kartu Hujan / Operational Correction / files with '-'):
          * '-' -> (0.0, 'OBSERVED_ZERO', '-')
          * '0', '0.0', 0, 0.0, 'TTU', '8888', 8888 -> (0.0, 'TTU', 'TTU')
          * '9999', 9999 -> (None, 'MISSING', '9999')
          * > 0 (excl. 8888, 9999) -> (val, 'OBSERVED_VALID', str)
      - `zero_means_ttu=False` (ARG / Lingga cumulative / files with 8888 & 0, no '-'):
          * '0', '0.0', 0, 0.0, '-' -> (0.0, 'OBSERVED_ZERO', '-')
          * 'TTU', '8888', 8888 -> (0.0, 'TTU', 'TTU')
          * '9999', 9999 -> (None, 'MISSING', '9999')
          * > 0 (excl. 8888, 9999) -> (val, 'OBSERVED_VALID', str)
    """
    if raw_val is None or (isinstance(raw_val, str) and raw_val.strip() == ""):
        if blank_as_missing:
            return None, "MISSING", "9999"
        return None, "NOT_PROVIDED", ""

    if isinstance(raw_val, (int, float)) and not isinstance(raw_val, bool):
        fv = float(raw_val)
        if math.isnan(fv) or math.isinf(fv):
            return None, "NOT_PROVIDED", ""
        if fv < 0.0:
            return fv, "INVALID", str(raw_val)
        if abs(fv - 8888.0) < 1e-6:
            return 0.0, "TTU", "TTU"
        if abs(fv - 9999.0) < 1e-6 or abs(fv - 9999.9) < 1e-6:
            return None, "MISSING", "9999"
        val = round(fv, 2)
        if val == 0.0:
            return (0.0, "TTU", "TTU") if zero_means_ttu else (0.0, "OBSERVED_ZERO", "-")
        orig = str(int(val)) if val.is_integer() else f"{val:.2f}".rstrip("0").rstrip(".")
        return val, "OBSERVED_VALID", orig

    s = str(raw_val).strip()
    su = s.upper()

    if s in ("-", "—", "–") or su == "NIHIL":
        return 0.0, "OBSERVED_ZERO", "-"
    if su in ("TTU", "T", "T.T.U", "8888", "8888.0", "8888,0"):
        return 0.0, "TTU", "TTU"
    if su in ("9999", "9999.0", "9999,0", "9999.9", "X", "MISSING", "NO DATA"):
        return None, "MISSING", "9999"
    if su in ("R", "ALAT RUSAK"):
        return None, "DAMAGED", "9999"

    try:
        fv = float(s.replace(",", "."))
    except ValueError:
        return None, "UNRECOGNIZED", s

    if math.isnan(fv) or math.isinf(fv):
        return None, "NOT_PROVIDED", ""
    if fv < 0.0:
        return fv, "INVALID", s
    if abs(fv - 8888.0) < 1e-6:
        return 0.0, "TTU", "TTU"
    if abs(fv - 9999.0) < 1e-6 or abs(fv - 9999.9) < 1e-6:
        return None, "MISSING", "9999"
    val = round(fv, 2)
    if val == 0.0:
        return (0.0, "TTU", "TTU") if zero_means_ttu else (0.0, "OBSERVED_ZERO", "-")
    orig = str(int(val)) if val.is_integer() else f"{val:.2f}".rstrip("0").rstrip(".")
    return val, "OBSERVED_VALID", orig


def normalize_existing_8888_rows_to_ttu(db_context_factory=None) -> int:
    """
    Idempotent startup migration/cleanup that converts any existing `cews_rainfall_daily`
    rows containing BMKG trace code 8888 / 8888.0 into canonical TTU representation:
      rainfall_mm = 0.0, obs_status = 'TTU', original_symbol = 'TTU',
      data_quality = 'OBSERVED', is_observed = 1, is_missing = 0.
    Returns the number of normalized rows.
    """
    if db_context_factory is None:
        from backend.database import get_db as db_context_factory

    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE cews_rainfall_daily
                SET rainfall_mm = 0.0,
                    obs_status = 'TTU',
                    original_symbol = 'TTU',
                    data_quality = 'OBSERVED',
                    is_observed = 1,
                    is_missing = 0,
                    updated_at = CURRENT_TIMESTAMP
                WHERE (
                    (rainfall_mm IS NOT NULL AND ABS(rainfall_mm - 8888.0) < 0.001)
                    OR UPPER(TRIM(COALESCE(original_symbol, ''))) IN ('8888', '8888.0', '8888,0')
                )
                  AND NOT (
                    rainfall_mm = 0.0
                    AND UPPER(TRIM(COALESCE(obs_status, ''))) = 'TTU'
                    AND UPPER(TRIM(COALESCE(original_symbol, ''))) = 'TTU'
                  )
                """
            )
            affected = int(cur.rowcount or 0)
    return affected


def is_bmkg_9999_sentinel(
    rainfall_mm: Any,
    original_symbol: Optional[str] = None,
) -> bool:
    """
    Returns True if a daily rainfall record carries the BMKG missing-data code `9999`
    (either as numeric 9999 / 9999.0 / 9999.9 in rainfall_mm or as original_symbol '9999' / '(9999)').
    """
    if rainfall_mm is not None:
        try:
            fval = float(rainfall_mm)
            if not (math.isnan(fval) or math.isinf(fval)):
                if abs(fval - 9999.0) < 1e-6 or abs(fval - 9999.9) < 1e-6:
                    return True
        except (TypeError, ValueError):
            pass

    if original_symbol is not None:
        sym = str(original_symbol).strip().upper()
        if sym in ("9999", "9999.0", "9999.9") or "(9999)" in sym:
            return True
    return False


def normalize_rainfall_for_spi(
    rainfall_mm: Any,
    obs_status: Optional[str],
    original_symbol: Optional[str] = None,
) -> float:
    """
    SPI-specific rainfall normalizer (used strictly inside SPI calculation / generation;
    NEVER mutates raw MariaDB observations and NEVER alters HTH calculation):
      - VOID -> NaN (excluded)
      - BMKG code 9999 (numeric 9999 / 9999.9 OR original_symbol '9999' / 'ALAT RUSAK (9999)') -> 0.0 mm
        so days coded 9999 count as valid 0.0 mm observations in SPI rolling windows & fitting.
      - Trace (TTU / 8888) and OBSERVED_ZERO -> 0.0 mm
      - OBSERVED_VALID / CORRECTED -> actual numeric rainfall_mm
      - Other non-9999 MISSING / DAMAGED / AMBIGUOUS -> NaN
    """
    if is_excluded_obs_status(obs_status):
        return float("nan")

    if is_bmkg_9999_sentinel(rainfall_mm, original_symbol):
        return 0.0

    # Handle legacy numeric 8888 trace sentinel strictly as 0.0 mm
    if rainfall_mm is not None:
        try:
            fval = float(rainfall_mm)
            if not (math.isnan(fval) or math.isinf(fval)) and abs(fval - 8888.0) < 1e-6:
                return 0.0
        except (TypeError, ValueError):
            pass

    return normalize_rainfall_for_numeric(rainfall_mm, obs_status)


def build_station_spi_series(
    rows: Iterable[Dict[str, Any]],
    target_station_ids: Iterable[str],
) -> Dict[str, Dict[str, List[Any]]]:
    """
    Groups MariaDB cews_rainfall_daily rows into per-station date/value lists
    strictly for SPI calculation using `normalize_rainfall_for_spi()` (mapping 9999 -> 0.0 mm
    without altering source DB rows). VOID records are excluded entirely.
    """
    station_series: Dict[str, Dict[str, List[Any]]] = {
        str(sid).strip().upper(): {"dates": [], "values": []}
        for sid in target_station_ids
    }
    for r in rows:
        sid = str(r.get("station_id") or "").strip().upper()
        if sid not in station_series:
            continue
        obs_st = r.get("obs_status")
        if is_excluded_obs_status(obs_st):
            continue
        obs_date = r["observation_date"]
        d_str = obs_date.strftime("%Y-%m-%d") if hasattr(obs_date, "strftime") else str(obs_date)[:10]
        val = normalize_rainfall_for_spi(
            r.get("rainfall_mm"),
            obs_st,
            r.get("original_symbol"),
        )
        station_series[sid]["dates"].append(d_str)
        station_series[sid]["values"].append(val if not math.isnan(val) else np.nan)
    return station_series


def build_station_numeric_series(
    rows: Iterable[Dict[str, Any]],
    target_station_ids: Iterable[str],
) -> Dict[str, Dict[str, List[Any]]]:
    """
    Groups MariaDB cews_rainfall_daily rows into per-station date/value lists
    using normalize_rainfall_for_numeric(). VOID records are excluded entirely.
    """
    station_series: Dict[str, Dict[str, List[Any]]] = {
        str(sid).strip().upper(): {"dates": [], "values": []}
        for sid in target_station_ids
    }
    for r in rows:
        sid = str(r.get("station_id") or "").strip().upper()
        if sid not in station_series:
            continue
        obs_st = r.get("obs_status")
        if is_excluded_obs_status(obs_st):
            continue
        obs_date = r["observation_date"]
        d_str = obs_date.strftime("%Y-%m-%d") if hasattr(obs_date, "strftime") else str(obs_date)[:10]
        val = normalize_rainfall_for_numeric(r.get("rainfall_mm"), obs_st)
        station_series[sid]["dates"].append(d_str)
        station_series[sid]["values"].append(val if not math.isnan(val) else np.nan)
    return station_series


def evaluate_output_date_range_compliance(
    actual_start: Optional[str],
    actual_end: Optional[str],
    requested_start: Optional[str],
    requested_end: Optional[str],
    output_rows: int,
    resolution: str = "HARIAN",
) -> Dict[str, Any]:
    """
    Evaluates whether the generated SPI output covers the requested date range.
    Returns structured metadata and a clear warning message when truncated/incomplete.
    """
    req_start = (requested_start or "").strip() or None
    req_end = (requested_end or "").strip() or None
    act_start = actual_start if (actual_start and actual_start != "-") else None
    act_end = actual_end if (actual_end and actual_end != "-") else None
    res_key = (resolution or "HARIAN").strip().upper()

    warnings_list: List[str] = []
    if output_rows <= 0 or not act_start or not act_end:
        warnings_list.append(
            "Tidak ada baris output SPI yang terbentuk pada rentang tanggal yang diminta."
        )
    else:
        if req_end and act_end < req_end:
            if res_key == "HARIAN":
                warnings_list.append(
                    f"Tanggal akhir output aktual ({act_end}) lebih awal daripada tanggal akhir yang diminta ({req_end}). "
                    f"Periksa kelengkapan data curah hujan harian MariaDB pada rentang {act_end} s.d. {req_end}."
                )
            else:
                warnings_list.append(
                    f"Tanggal akhir output aktual ({act_end}) lebih awal daripada batas akhir filter ({req_end}) "
                    f"untuk resolusi {res_key}."
                )
        if req_start and act_start > req_start and res_key == "HARIAN":
            warnings_list.append(
                f"Tanggal awal output aktual ({act_start}) lebih lambat daripada tanggal awal yang diminta ({req_start})."
            )

    compliant = len(warnings_list) == 0
    return {
        "requested_start_date": req_start,
        "requested_end_date": req_end,
        "output_date_count": int(output_rows),
        "date_range_compliant": compliant,
        "date_range_status": "MATCH" if compliant else "INCOMPLETE",
        "date_range_warning": " ".join(warnings_list) if warnings_list else None,
    }
