"""
backend/spi_forecast_stitcher.py

Forecast-Augmented SPI Data Pipeline (Obs Dasarian + ECMWF .mat EnsMean Forecast):
1. Aggregates observed daily rainfall (`cews_rainfall_daily`, with 9999/8888 -> 0.0 mm
   strictly inside SPI) into canonical BMKG dasarian totals (`YYYY-MM-01`, `11`, `21`).
2. Loads ECMWF dasarian deterministic `ENSMEAN` forecasts from
   `cews_forecast_deterministic_snapshot` (preferring ADJUSTED over REGULAR per vintage).
3. Stitches complete observed dekads (`<= obs_cutoff_dekad`) with forecast dekads
   (`> obs_cutoff_dekad`) without ever overwriting complete observed dekads.
4. Aggregates stitched dasarian totals into complete monthly totals (`YYYY-MM-01`,
   strictly requiring all 3 dekads `das1 + das2 + das3` non-null) with transparent
   `OBS` vs `PREDIKSI` provenance tagging.
5. Manages sidecar `.provenance.json` persistence next to canonical SPI Parquet files
   and provides target-period `SPI-9D Prediksi (Obs+ECMWF)` lookup with lag-1 fallback.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SPEI_SRC = PROJECT_ROOT / "SPEI" / "src"
if str(SPEI_SRC) not in sys.path:
    sys.path.insert(0, str(SPEI_SRC))

from spei.utils import (
    is_valid_dasarian_labels,
    is_valid_monthly_labels,
    to_dasarian,
)

from backend.database import get_db

WIB_TZ = timezone(timedelta(hours=7))

MONTHS_ID_SHORT = (
    "Jan", "Feb", "Mar", "Apr", "Mei", "Jun",
    "Jul", "Agt", "Sep", "Okt", "Nov", "Des",
)

DASARIAN_DAY_MAP = {1: 1, 2: 11, 3: 21}


def dekad_anchor(year: int, month: int, dasarian: int) -> pd.Timestamp:
    """Returns tz-naive midnight Timestamp for BMKG dasarian (1->01, 2->11, 3->21)."""
    if dasarian not in DASARIAN_DAY_MAP:
        raise ValueError(f"Dasarian tidak valid: {dasarian} (harus 1, 2, atau 3).")
    return pd.Timestamp(year=int(year), month=int(month), day=DASARIAN_DAY_MAP[int(dasarian)])


def period_id_to_direct_dekad_anchor(period_id: str) -> Optional[str]:
    """
    Maps operational period_id (`YYYY-MM-dasD`) to its DIRECT dasarian anchor (`YYYY-MM-01/11/21`).
    Returns None if period_id is not a valid dasarian period.
    """
    try:
        parts = str(period_id or "").strip().split("-")
        if len(parts) != 3 or not parts[2].lower().startswith("das"):
            return None
        yr = int(parts[0])
        mo = int(parts[1])
        das = int(parts[2].lower().replace("das", ""))
        return dekad_anchor(yr, mo, das).strftime("%Y-%m-%d")
    except Exception:
        return None


def format_dekad_label_short(ts_or_str: Any) -> str:
    """Formats a canonical dasarian anchor ('2026-12-11') as 'Das II Des 2026'."""
    if not ts_or_str:
        return "-"
    try:
        ts = pd.Timestamp(ts_or_str)
        das = 1 if ts.day <= 10 else (2 if ts.day <= 20 else 3)
        roman = "I" if das == 1 else ("II" if das == 2 else "III")
        return f"Das {roman} {MONTHS_ID_SHORT[ts.month - 1]} {ts.year}"
    except Exception:
        return str(ts_or_str)


def format_month_label_short(ts_or_str: Any) -> str:
    """Formats a canonical month anchor ('2026-12-01') as 'Des 2026'."""
    if not ts_or_str:
        return "-"
    try:
        ts = pd.Timestamp(ts_or_str)
        return f"{MONTHS_ID_SHORT[ts.month - 1]} {ts.year}"
    except Exception:
        return str(ts_or_str)


def _normalize_spi_daily_values(raw_values: Sequence[Any]) -> List[float]:
    """Defensive SPI numeric normalization: 9999 / 9999.9 / 8888 -> 0.0 mm; invalid -> NaN."""
    out: List[float] = []
    for v in raw_values:
        if v is None:
            out.append(np.nan)
            continue
        try:
            fval = float(v)
        except (TypeError, ValueError):
            out.append(np.nan)
            continue
        if np.isnan(fval) or np.isinf(fval):
            out.append(np.nan)
        elif abs(fval - 9999.0) < 1e-6 or abs(fval - 9999.9) < 1e-6 or abs(fval - 8888.0) < 1e-6:
            out.append(0.0)
        elif fval < 0.0:
            out.append(np.nan)
        else:
            out.append(fval)
    return out


def build_station_dasarian_obs_series(
    series_dict: Dict[str, Any],
    station_id: str = "",
) -> Tuple[pd.Series, Optional[pd.Timestamp]]:
    """
    Aggregates a station's SPI-normalized daily rainfall series into canonical BMKG dasarian
    totals (`YYYY-MM-01`, `YYYY-MM-11`, `YYYY-MM-21`, tz-naive midnight).

    - Preserves 9999 -> 0.0 mm and 8888/TTU -> 0.0 mm strictly inside the SPI pipeline.
    - Uses strict operational completeness (`min_valid_fraction=1.0`) via `spei.utils.to_dasarian`,
      so incomplete trailing dekads (e.g., only 4 of 10 days recorded) become NaN and are trimmed
      off the tail, allowing ECMWF forecast to fill the target dekad cleanly.
    - Internal historical missing dekads remain NaN so rolling windows never bridge gaps.

    Returns `(obs_dasarian_series, obs_last_complete_dekad)`.
    """
    dates_raw = series_dict.get("dates") or []
    vals_raw = series_dict.get("values") or []
    if not dates_raw:
        return pd.Series(dtype=float, name=station_id), None

    idx = pd.to_datetime(dates_raw)
    if getattr(idx, "tz", None) is not None:
        idx = idx.tz_localize(None)
    idx = idx.normalize()

    vals = _normalize_spi_daily_values(vals_raw)
    daily_s = pd.Series(vals, index=idx, name=station_id, dtype=float)
    daily_s = daily_s.sort_index()
    daily_s = daily_s[~daily_s.index.duplicated(keep="last")]

    if daily_s.dropna().empty:
        return pd.Series(dtype=float, name=station_id), None

    # Aggregate daily observations into canonical BMKG 10-day dekads (strict 100% day coverage)
    das_s = to_dasarian(daily_s, min_valid_fraction=1.0, agg_func="sum")
    das_s.name = station_id

    valid_idx = das_s.dropna().index
    if valid_idx.empty:
        return pd.Series(dtype=float, name=station_id), None

    obs_last_dekad = pd.Timestamp(valid_idx.max())
    # Exclude incomplete trailing dekads (> obs_last_dekad) while preserving internal NaNs
    das_trimmed = das_s.loc[das_s.index <= obs_last_dekad].copy()
    return das_trimmed, obs_last_dekad


def get_available_dasarian_forecast_vintages() -> List[Dict[str, Any]]:
    """
    Lists available ECMWF dasarian deterministic (`ENSMEAN`) vintages in MariaDB,
    ordered newest `issue_date` first, with their target dasarian anchors and station counts.
    """
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT issue_date, target_year, target_month, target_dasarian,
                           COUNT(DISTINCT station_id) AS station_count
                    FROM cews_forecast_deterministic_snapshot
                    WHERE forecast_resolution = 'DASARIAN'
                      AND forecast_variable = 'ENSMEAN'
                      AND is_voided = 0
                      AND value_mm IS NOT NULL
                    GROUP BY issue_date, target_year, target_month, target_dasarian
                    ORDER BY issue_date DESC, target_year ASC, target_month ASC, target_dasarian ASC
                    """
                )
                rows = cur.fetchall()
    except Exception:
        return []

    by_vintage: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        iss = r["issue_date"]
        iss_str = iss.strftime("%Y-%m-%d") if hasattr(iss, "strftime") else str(iss)[:10]
        yr, mo, das = int(r["target_year"]), int(r["target_month"]), int(r["target_dasarian"])
        if das not in (1, 2, 3):
            continue
        anchor_str = dekad_anchor(yr, mo, das).strftime("%Y-%m-%d")
        period_id = f"{yr:04d}-{mo:02d}-das{das}"
        if iss_str not in by_vintage:
            by_vintage[iss_str] = {
                "issue_date": iss_str,
                "target_dekads": [],
                "target_periods": [],
                "target_labels": [],
                "min_station_count": int(r["station_count"] or 0),
                "max_station_count": int(r["station_count"] or 0),
            }
        entry = by_vintage[iss_str]
        if anchor_str not in entry["target_dekads"]:
            entry["target_dekads"].append(anchor_str)
            entry["target_periods"].append(period_id)
            entry["target_labels"].append(format_dekad_label_short(anchor_str))
            cnt = int(r["station_count"] or 0)
            entry["min_station_count"] = min(entry["min_station_count"], cnt)
            entry["max_station_count"] = max(entry["max_station_count"], cnt)

    return list(by_vintage.values())


def load_station_dasarian_forecast_series(
    target_sids: Sequence[str],
    vintage_date: Optional[str] = None,
) -> Tuple[Dict[str, pd.Series], Dict[str, Any]]:
    """
    Loads ECMWF dasarian `ENSMEAN` forecast rainfall (mm) per station from
    `cews_forecast_deterministic_snapshot`.

    Selection priority per `(station_id, target_year, target_month, target_dasarian)`:
    - If `vintage_date` is specified: strictly filters `issue_date = vintage_date`.
    - Otherwise: selects latest `issue_date` per target dekad.
    - On the same `issue_date`: prefers `adjustment_status = 'ADJUSTED'` over `'REGULAR'`.

    Returns `(forecast_map_by_sid, meta_info)`.
    """
    clean_sids = [str(s).strip().upper() for s in target_sids if str(s).strip()]
    if not clean_sids:
        return {}, {"vintage_date": vintage_date, "target_dekads_available": []}

    v_filter = str(vintage_date).strip()[:10] if vintage_date and str(vintage_date).strip() else None

    rows: List[Dict[str, Any]] = []
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                fmt = ",".join(["%s"] * len(clean_sids))
                params: List[Any] = list(clean_sids)
                vintage_clause = ""
                if v_filter:
                    vintage_clause = " AND issue_date = %s"
                    params.append(v_filter)

                cur.execute(
                    f"""
                    SELECT station_id, issue_date, target_year, target_month, target_dasarian,
                           value_mm, adjustment_status
                    FROM cews_forecast_deterministic_snapshot
                    WHERE forecast_resolution = 'DASARIAN'
                      AND forecast_variable = 'ENSMEAN'
                      AND is_voided = 0
                      AND value_mm IS NOT NULL
                      AND station_id IN ({fmt})
                      {vintage_clause}
                    ORDER BY issue_date DESC,
                             CASE WHEN UPPER(COALESCE(adjustment_status, 'REGULAR')) = 'ADJUSTED' THEN 0 ELSE 1 END ASC
                    """,
                    tuple(params),
                )
                rows = cur.fetchall()
    except Exception:
        return {}, {"vintage_date": v_filter, "target_dekads_available": []}

    # Overlay non-destructive forecaster inline adjustments (Sprint 2.14)
    try:
        from backend.forecast_adjustment_service import get_deterministic_overrides_bulk

        bulk_ov = get_deterministic_overrides_bulk(resolution="DASARIAN", vintage=v_filter)
    except Exception:
        bulk_ov = {}

    # Pick winning record per (station_id, anchor_ts)
    selected_by_stn: Dict[str, Dict[pd.Timestamp, float]] = {sid: {} for sid in clean_sids}
    selected_vintages: set[str] = set()
    all_anchors: set[str] = set()

    for r in rows:
        sid = str(r["station_id"]).strip().upper()
        if sid not in selected_by_stn:
            continue
        das = int(r["target_dasarian"])
        if das not in (1, 2, 3):
            continue
        val = r.get("value_mm")
        if val is None:
            continue
        try:
            fval = float(val)
        except (TypeError, ValueError):
            continue
        yr_i, mo_i = int(r["target_year"]), int(r["target_month"])
        iss_raw = r.get("issue_date")
        iss_str = iss_raw.strftime("%Y-%m-%d") if hasattr(iss_raw, "strftime") else str(iss_raw or "")[:10]
        tp_key = f"{yr_i:04d}-{mo_i:02d}-das{das}"
        if (tp_key, iss_str, sid) in bulk_ov:
            fval = float(bulk_ov[(tp_key, iss_str, sid)])
        if np.isnan(fval) or np.isinf(fval) or fval < 0.0:
            continue

        anchor = dekad_anchor(int(r["target_year"]), int(r["target_month"]), das)
        if anchor not in selected_by_stn[sid]:
            selected_by_stn[sid][anchor] = fval
            iss = r["issue_date"]
            iss_str = iss.strftime("%Y-%m-%d") if hasattr(iss, "strftime") else str(iss)[:10]
            selected_vintages.add(iss_str)
            all_anchors.add(anchor.strftime("%Y-%m-%d"))

    series_map: Dict[str, pd.Series] = {}
    for sid, kv in selected_by_stn.items():
        if kv:
            s = pd.Series(kv, name=sid, dtype=float).sort_index()
            series_map[sid] = s

    eff_vintage = v_filter or (max(selected_vintages) if selected_vintages else None)
    return series_map, {
        "vintage_date": eff_vintage,
        "vintages_used": sorted(selected_vintages),
        "target_dekads_available": sorted(all_anchors),
    }


def stitch_obs_and_forecast_dasarian(
    obs_series: pd.Series,
    forecast_series: Optional[pd.Series],
    obs_cutoff_dekad: Optional[pd.Timestamp] = None,
    vintage_date: Optional[str] = None,
) -> Tuple[pd.Series, Dict[str, Any]]:
    """
    Stitches complete observed dasarian rainfall (`<= obs_cutoff_dekad`) with ECMWF
    dasarian forecast rainfall (`> obs_cutoff_dekad`) into one continuous tz-naive
    `pandas.Series` indexed by `{01, 11, 21}`.

    Guarantees:
    - Complete observed dekads (`<= obs_cutoff_dekad`) are NEVER overwritten by forecast.
    - Forecast dekads strictly `> obs_cutoff_dekad` are appended cleanly.
    - Output index passes `spei.utils.is_valid_dasarian_labels(...)`.
    """
    obs_clean = obs_series.copy() if obs_series is not None else pd.Series(dtype=float)
    if not obs_clean.empty:
        idx = pd.to_datetime(obs_clean.index)
        if getattr(idx, "tz", None) is not None:
            idx = idx.tz_localize(None)
        obs_clean.index = idx.normalize()
        obs_clean = obs_clean.sort_index()
        obs_clean = obs_clean[~obs_clean.index.duplicated(keep="last")]

    eff_cutoff: Optional[pd.Timestamp] = None
    if obs_cutoff_dekad is not None:
        eff_cutoff = pd.Timestamp(obs_cutoff_dekad)
        if eff_cutoff.tzinfo is not None:
            eff_cutoff = eff_cutoff.tz_localize(None)
        eff_cutoff = eff_cutoff.normalize()
    elif not obs_clean.dropna().empty:
        eff_cutoff = pd.Timestamp(obs_clean.dropna().index.max())

    if eff_cutoff is not None and not obs_clean.empty:
        obs_part = obs_clean.loc[obs_clean.index <= eff_cutoff].copy()
    else:
        obs_part = obs_clean.copy()

    fc_dekads_used: List[str] = []
    fc_part = pd.Series(dtype=float)

    if forecast_series is not None and not forecast_series.empty:
        fc_clean = forecast_series.copy()
        fc_idx = pd.to_datetime(fc_clean.index)
        if getattr(fc_idx, "tz", None) is not None:
            fc_idx = fc_idx.tz_localize(None)
        fc_clean.index = fc_idx.normalize()
        fc_clean = fc_clean.sort_index()
        fc_clean = fc_clean[~fc_clean.index.duplicated(keep="last")]
        fc_clean = fc_clean.dropna()

        if eff_cutoff is not None:
            fc_part = fc_clean.loc[fc_clean.index > eff_cutoff].copy()
        else:
            fc_part = fc_clean.copy()

        # Defensive guard: never overwrite any non-null observed dekad
        if not obs_part.empty and not fc_part.empty:
            non_null_obs_idx = obs_part.dropna().index
            fc_part = fc_part.loc[~fc_part.index.isin(non_null_obs_idx)]

        fc_dekads_used = [ts.strftime("%Y-%m-%d") for ts in fc_part.index]

    if obs_part.empty and fc_part.empty:
        stitched = pd.Series(dtype=float, name=obs_series.name if obs_series is not None else None)
    elif fc_part.empty:
        stitched = obs_part.copy()
    elif obs_part.empty:
        stitched = fc_part.copy()
    else:
        stitched = pd.concat([obs_part, fc_part]).sort_index()
        stitched = stitched[~stitched.index.duplicated(keep="first")]

    stitched.name = obs_series.name if obs_series is not None else None

    if not stitched.empty:
        assert is_valid_dasarian_labels(stitched.index), (
            f"Stitched dasarian index gagal validasi is_valid_dasarian_labels: {stitched.index[:5]}"
        )

    provenance = {
        "obs_last_dekad": eff_cutoff.strftime("%Y-%m-%d") if eff_cutoff is not None else None,
        "forecast_dekads_used": fc_dekads_used,
        "vintage_date": vintage_date if fc_dekads_used else None,
        "has_forecast": bool(fc_dekads_used),
    }
    return stitched, provenance


def aggregate_stitched_dasarian_to_monthly(
    stitched_dasarian: pd.Series,
    forecast_dekads_used: Optional[Sequence[str]] = None,
) -> Tuple[pd.Series, Dict[str, Any]]:
    """
    Aggregates a stitched dasarian series (`{01, 11, 21}`) into canonical monthly totals
    (`YYYY-MM-01`, tz-naive midnight) strictly for months where ALL 3 dekads
    (`das1=01`, `das2=11`, `das3=21`) are present and non-null.

    Tags each complete month as:
    - `PREDIKSI` if >= 1 of its 3 dekads came from `forecast_dekads_used`
    - `OBS` if all 3 dekads came from observed rainfall.
    """
    fc_set = set(str(d)[:10] for d in (forecast_dekads_used or []))
    if stitched_dasarian is None or stitched_dasarian.empty:
        return pd.Series(dtype=float), {"obs_months": [], "forecast_months_used": []}

    s = stitched_dasarian.copy()
    idx = pd.to_datetime(s.index)
    if getattr(idx, "tz", None) is not None:
        idx = idx.tz_localize(None)
    s.index = idx.normalize()
    s = s.sort_index()

    month_anchors = pd.to_datetime(s.index.strftime("%Y-%m-01"))
    all_months = pd.date_range(month_anchors.min(), month_anchors.max(), freq="MS")

    monthly_vals: Dict[pd.Timestamp, float] = {}
    obs_months: List[str] = []
    forecast_months_used: List[str] = []

    for m_ts in all_months:
        d1 = pd.Timestamp(year=m_ts.year, month=m_ts.month, day=1)
        d2 = pd.Timestamp(year=m_ts.year, month=m_ts.month, day=11)
        d3 = pd.Timestamp(year=m_ts.year, month=m_ts.month, day=21)
        if d1 in s.index and d2 in s.index and d3 in s.index:
            v1, v2, v3 = s.loc[d1], s.loc[d2], s.loc[d3]
            if pd.notna(v1) and pd.notna(v2) and pd.notna(v3):
                monthly_vals[m_ts] = float(v1) + float(v2) + float(v3)
                d_strs = (d1.strftime("%Y-%m-%d"), d2.strftime("%Y-%m-%d"), d3.strftime("%Y-%m-%d"))
                m_str = m_ts.strftime("%Y-%m-%d")
                if any(ds in fc_set for ds in d_strs):
                    forecast_months_used.append(m_str)
                else:
                    obs_months.append(m_str)
                continue
        monthly_vals[m_ts] = np.nan

    monthly_s = pd.Series(monthly_vals, name=s.name, dtype=float).sort_index()
    # Trim leading/trailing all-NaN months so monthly index stays tight while preserving internal gaps
    valid_m = monthly_s.dropna().index
    if valid_m.empty:
        monthly_s = pd.Series(dtype=float, name=s.name)
    else:
        monthly_s = monthly_s.loc[(monthly_s.index >= valid_m.min()) & (monthly_s.index <= valid_m.max())].copy()
        assert is_valid_monthly_labels(monthly_s.index), (
            f"Aggregated monthly index gagal validasi is_valid_monthly_labels: {monthly_s.index[:5]}"
        )

    return monthly_s, {
        "obs_months": obs_months,
        "forecast_months_used": forecast_months_used,
    }


# ==============================================================================
# PROVENANCE SIDECAR STORAGE & PDKM TARGET-PERIOD LOOKUP
# ==============================================================================
def get_spi_provenance_path(parquet_path: Path) -> Path:
    """Returns canonical sidecar provenance JSON path alongside an SPI Parquet file."""
    return Path(parquet_path).with_suffix(".provenance.json")


def read_spi_provenance(parquet_path: Path) -> Dict[str, Any]:
    """Reads SPI provenance sidecar JSON if present, else returns safe OBS_ONLY default."""
    p = get_spi_provenance_path(parquet_path)
    default = {
        "mode": "OBS_ONLY",
        "include_forecast": False,
        "obs_cutoff_dekad": None,
        "forecast_vintage_date": None,
        "forecast_dekads_used": [],
        "forecast_months_used": [],
        "forecast_dates": [],
        "updated_at": None,
    }
    if not p.exists():
        return default
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return default
        merged = {**default, **data}
        merged["forecast_dates"] = sorted(
            set(str(d)[:10] for d in (merged.get("forecast_dates") or []))
        )
        return merged
    except Exception:
        return default


def write_spi_provenance(
    parquet_path: Path,
    provenance: Dict[str, Any],
    committed_dates: Optional[Sequence[str]] = None,
) -> Path:
    """
    Atomically updates the sidecar `.provenance.json` alongside a canonical SPI Parquet file.
    - When `include_forecast=True`, merges newly generated forecast dates and removes any dates
      that were newly overwritten as pure `OBS`.
    - When `include_forecast=False`, removes newly committed pure-`OBS` dates from `forecast_dates`
      (so once real observation arrives for a previously forecast dekad, it automatically flips to `OBS`).
    """
    existing = read_spi_provenance(parquet_path)
    existing_fc = set(existing.get("forecast_dates") or [])

    new_fc = set(str(d)[:10] for d in (provenance.get("forecast_dates") or []))
    all_committed = set(str(d)[:10] for d in (committed_dates or []))
    obs_committed = all_committed - new_fc

    # Any date newly committed as pure OBS is no longer PREDIKSI
    merged_fc = (existing_fc - obs_committed) | new_fc
    # Also prune any stale forecast dates <= obs_cutoff_dekad if obs_cutoff advanced
    obs_cut = provenance.get("obs_cutoff_dekad")
    if obs_cut:
        merged_fc = {d for d in merged_fc if d > str(obs_cut)[:10] or d in new_fc}

    payload = {
        "resolution": provenance.get("resolution") or existing.get("resolution"),
        "timescale": provenance.get("timescale") or existing.get("timescale"),
        "mode": "OBS_PLUS_FORECAST" if merged_fc else "OBS_ONLY",
        "include_forecast": bool(provenance.get("include_forecast")) and bool(merged_fc),
        "obs_cutoff_dekad": obs_cut or existing.get("obs_cutoff_dekad"),
        "forecast_vintage_date": (
            provenance.get("forecast_vintage_date")
            if new_fc
            else (existing.get("forecast_vintage_date") if merged_fc else None)
        ),
        "forecast_dekads_used": sorted(
            set(str(d)[:10] for d in (provenance.get("forecast_dekads_used") or []))
        ) if new_fc else (existing.get("forecast_dekads_used") if merged_fc else []),
        "forecast_months_used": sorted(
            set(str(d)[:10] for d in (provenance.get("forecast_months_used") or []))
        ) if new_fc else (existing.get("forecast_months_used") if merged_fc else []),
        "forecast_dates": sorted(merged_fc),
        "updated_at": datetime.now(WIB_TZ).isoformat(timespec="seconds"),
    }

    p = get_spi_provenance_path(parquet_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".provenance.json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)
    return p


def resolve_pdkm_spi_row_for_period(
    spi_df: Optional[pd.DataFrame],
    period_id: str,
    lag1_target_date: Optional[str],
    provenance: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Resolves the authoritative SPI-9D (or SPI-30D) row for a target dasarian `period_id`:
    1. If a Forecast-Augmented SPI exists DIRECTLY for the target dasarian anchor
       (`YYYY-MM-01/11/21` is in `spi_df.index` AND tagged in `provenance['forecast_dates']`
       with >= 1 non-null value), returns it with:
         - `data_source_type = "PREDIKSI"`
         - `basis_label = "SPI-9D Prediksi (Obs+ECMWF)"`
         - `forecast_vintage = provenance["forecast_vintage_date"]`
    2. Otherwise, seamlessly falls back to existing lag-1 observation SPI
       (`lag1_target_date` or latest date <= `lag1_target_date`), with:
         - `data_source_type = "OBS"`
         - `basis_label = "SPI-9D Observasi (Lag-1)"`
         - `forecast_vintage = None`
    """
    empty_res = {
        "row": None,
        "actual_date": lag1_target_date,
        "data_source_type": "OBS",
        "basis_label": "SPI-9D Observasi (Lag-1)",
        "forecast_vintage": None,
    }
    if spi_df is None or spi_df.empty:
        return empty_res

    prov = provenance or {}
    fc_dates = set(str(d)[:10] for d in (prov.get("forecast_dates") or []))

    # Normalize index lookup helper (supports both DatetimeIndex and YYYY-MM-DD string index)
    is_dt_index = isinstance(spi_df.index, pd.DatetimeIndex)

    def _lookup_exact(date_str: str) -> Optional[pd.Series]:
        key = pd.to_datetime(date_str) if is_dt_index else date_str
        if key in spi_df.index:
            row = spi_df.loc[key]
            if isinstance(row, pd.DataFrame):
                row = row.iloc[-1]
            if row.notna().any():
                return row
        return None

    # 1. Direct target dasarian Forecast-Augmented SPI check
    direct_anchor = period_id_to_direct_dekad_anchor(period_id)
    if direct_anchor and direct_anchor in fc_dates:
        direct_row = _lookup_exact(direct_anchor)
        if direct_row is not None:
            return {
                "row": direct_row,
                "actual_date": direct_anchor,
                "data_source_type": "PREDIKSI",
                "basis_label": "SPI-9D Prediksi (Obs+ECMWF)",
                "forecast_vintage": prov.get("forecast_vintage_date"),
            }

    # 2. Fallback to mandated Lag-1 Observation SPI
    if not lag1_target_date:
        return empty_res

    lag1_row = _lookup_exact(lag1_target_date)
    if lag1_row is not None:
        return {
            "row": lag1_row,
            "actual_date": lag1_target_date,
            "data_source_type": "OBS",
            "basis_label": "SPI-9D Observasi (Lag-1)",
            "forecast_vintage": None,
        }

    # Latest available prior date <= lag1_target_date
    if is_dt_index:
        lag1_dt = pd.to_datetime(lag1_target_date)
        prior_dates = [d for d in spi_df.index if d <= lag1_dt]
        if prior_dates:
            best_d = max(prior_dates)
            row = spi_df.loc[best_d]
            if isinstance(row, pd.DataFrame):
                row = row.iloc[-1]
            best_str = best_d.strftime("%Y-%m-%d") if hasattr(best_d, "strftime") else str(best_d)[:10]
            return {
                "row": row,
                "actual_date": best_str,
                "data_source_type": "OBS",
                "basis_label": "SPI-9D Observasi (Lag-1)",
                "forecast_vintage": None,
            }
    else:
        prior_dates = [d for d in spi_df.index if str(d)[:10] <= lag1_target_date]
        if prior_dates:
            best_d = max(prior_dates)
            row = spi_df.loc[best_d]
            if isinstance(row, pd.DataFrame):
                row = row.iloc[-1]
            return {
                "row": row,
                "actual_date": str(best_d)[:10],
                "data_source_type": "OBS",
                "basis_label": "SPI-9D Observasi (Lag-1)",
                "forecast_vintage": None,
            }

    return empty_res
