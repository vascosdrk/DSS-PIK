"""
backend/data_service.py
Service layer for DSS-PIK Data Center:
1. Station Information & Metadata (Informasi Pos)
2. SPI Data Center (Dasarian 30d/90d, Harian 30d/90d)
3. Forecast Probability Data Center
4. Unified Data Download & Export Engine (CSV & XLSX)
"""

import io
import csv
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional, List, Dict, Any, Tuple
import pandas as pd
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

from backend.database import get_db
from backend.station_order import get_canonical_rank
from config.paths import PATH_STATION_METADATA

WIB_TZ = timezone(timedelta(hours=7))

ROOT_DIR = Path(__file__).resolve().parent.parent
SPI_RAW_DIR = ROOT_DIR / "data" / "raw" / "spi"
SNAPSHOTS_DIR = ROOT_DIR / "data" / "processed" / "evaluation" / "snapshots"

# In-memory cache for Parquet files to avoid re-reading on every request
_SPI_PARQUET_CACHE: Dict[str, pd.DataFrame] = {}
_STATION_META_DF_CACHE: Optional[pd.DataFrame] = None


def get_station_metadata_df() -> pd.DataFrame:
    global _STATION_META_DF_CACHE
    if _STATION_META_DF_CACHE is None:
        if PATH_STATION_METADATA.exists():
            df = pd.read_parquet(PATH_STATION_METADATA).copy()
            df["_canonical_rank"] = df["station_id"].astype(str).map(get_canonical_rank)
            df = df.sort_values(by=["_canonical_rank", "station_id"]).drop(columns=["_canonical_rank"]).reset_index(drop=True)
            _STATION_META_DF_CACHE = df
        else:
            raise FileNotFoundError("station_metadata.parquet not found")
    return _STATION_META_DF_CACHE


# ==============================================================================
# 1. STATION INFORMATION & DETAILED OBSERVATION STATS (INFORMASI POS)
# ==============================================================================
def get_station_detailed_info(station_id: str) -> Dict[str, Any]:
    """
    Retrieves station metadata and computed observation metrics from MariaDB.
    Only computes operating metrics within the station's actual active window
    (from first available observation date to last available observation date).
    """
    sid = station_id.strip().upper()
    meta_df = get_station_metadata_df()

    match_meta = meta_df[meta_df["station_id"].astype(str).str.strip().str.upper() == sid]
    if match_meta.empty:
        raise ValueError(f"Station ID '{sid}' not found in canonical metadata.")

    meta_row = match_meta.iloc[0]
    sname = str(meta_row["station_name"]).strip()
    kab = str(meta_row["regency"]).strip() if pd.notnull(meta_row["regency"]) else ""
    prov = str(meta_row["province"]).strip() if pd.notnull(meta_row["province"]) else "Kepulauan Riau"
    lat = float(meta_row["latitude"])
    lon = float(meta_row["longitude"])
    elev = float(meta_row["elevation_m"]) if pd.notnull(meta_row["elevation_m"]) else None
    nozom = str(meta_row["NOZOM_PROV"]).strip() if ("NOZOM_PROV" in meta_row and pd.notnull(meta_row["NOZOM_PROV"])) else None

    is_arg = sid.endswith("B") or "ARG" in sname.upper()
    station_type = "Stasiun ARG" if is_arg else "Pos Hujan Manual"

    # Real-time operational anchor in WIB (Asia/Jakarta)
    today_wib = datetime.now(WIB_TZ).date()

    # Mutually exclusive Paket 3 / Sprint 3.3 classification using COALESCE so NULL
    # original_symbol NEVER drops 0.0 mm dry observations from valid_count.
    # Valid observations include: >= 1.0 mm, 0.1-0.9 mm, 0.0 mm / '-', and TTU / 8888.
    # Incomplete / Missing includes ONLY: 9999 / MISSING / DAMAGED + unrecorded dates up to today WIB.
    query_sql = """
        SELECT
            MIN(observation_date) AS first_obs_date,
            MAX(observation_date) AS last_obs_date,
            COUNT(DISTINCT observation_date) AS total_records,
            SUM(CASE
                WHEN UPPER(TRIM(COALESCE(obs_status, ''))) LIKE 'MISSING%%'
                  OR UPPER(TRIM(COALESCE(obs_status, ''))) IN ('DAMAGED', 'AMBIGUOUS')
                  OR UPPER(TRIM(COALESCE(original_symbol, ''))) IN ('9999', '9999.0', '9999.9', 'X', 'M')
                  OR UPPER(TRIM(COALESCE(original_symbol, ''))) LIKE '%%(9999)%%'
                  OR (rainfall_mm IS NOT NULL AND rainfall_mm >= 9999.0)
                  OR (rainfall_mm IS NULL AND UPPER(TRIM(COALESCE(obs_status, ''))) NOT IN ('OBSERVED_ZERO', 'TTU'))
                THEN 1 ELSE 0
            END) AS explicit_missing_days,
            SUM(CASE
                WHEN NOT (
                    UPPER(TRIM(COALESCE(obs_status, ''))) LIKE 'MISSING%%'
                    OR UPPER(TRIM(COALESCE(obs_status, ''))) IN ('DAMAGED', 'AMBIGUOUS')
                    OR UPPER(TRIM(COALESCE(original_symbol, ''))) IN ('9999', '9999.0', '9999.9', 'X', 'M')
                    OR UPPER(TRIM(COALESCE(original_symbol, ''))) LIKE '%%(9999)%%'
                    OR (rainfall_mm IS NOT NULL AND rainfall_mm >= 9999.0)
                    OR (rainfall_mm IS NULL AND UPPER(TRIM(COALESCE(obs_status, ''))) NOT IN ('OBSERVED_ZERO', 'TTU'))
                )
                AND (
                    UPPER(TRIM(COALESCE(obs_status, ''))) = 'TTU'
                    OR UPPER(TRIM(COALESCE(original_symbol, ''))) IN ('TTU', 'T.T.U', '8888', '8888.0', '8888,0')
                    OR (rainfall_mm IS NOT NULL AND ABS(rainfall_mm - 8888.0) < 0.001)
                )
                THEN 1 ELSE 0
            END) AS ttu_days,
            SUM(CASE
                WHEN NOT (
                    UPPER(TRIM(COALESCE(obs_status, ''))) LIKE 'MISSING%%'
                    OR UPPER(TRIM(COALESCE(obs_status, ''))) IN ('DAMAGED', 'AMBIGUOUS')
                    OR UPPER(TRIM(COALESCE(original_symbol, ''))) IN ('9999', '9999.0', '9999.9', 'X', 'M')
                    OR UPPER(TRIM(COALESCE(original_symbol, ''))) LIKE '%%(9999)%%'
                    OR (rainfall_mm IS NOT NULL AND rainfall_mm >= 9999.0)
                    OR (rainfall_mm IS NULL AND UPPER(TRIM(COALESCE(obs_status, ''))) NOT IN ('OBSERVED_ZERO', 'TTU'))
                    OR UPPER(TRIM(COALESCE(obs_status, ''))) = 'TTU'
                    OR UPPER(TRIM(COALESCE(original_symbol, ''))) IN ('TTU', 'T.T.U', '8888', '8888.0', '8888,0')
                    OR (rainfall_mm IS NOT NULL AND ABS(rainfall_mm - 8888.0) < 0.001)
                )
                AND rainfall_mm >= 1.0
                THEN 1 ELSE 0
            END) AS rain_days_count,
            SUM(CASE
                WHEN NOT (
                    UPPER(TRIM(COALESCE(obs_status, ''))) LIKE 'MISSING%%'
                    OR UPPER(TRIM(COALESCE(obs_status, ''))) IN ('DAMAGED', 'AMBIGUOUS')
                    OR UPPER(TRIM(COALESCE(original_symbol, ''))) IN ('9999', '9999.0', '9999.9', 'X', 'M')
                    OR UPPER(TRIM(COALESCE(original_symbol, ''))) LIKE '%%(9999)%%'
                    OR (rainfall_mm IS NOT NULL AND rainfall_mm >= 9999.0)
                    OR (rainfall_mm IS NULL AND UPPER(TRIM(COALESCE(obs_status, ''))) NOT IN ('OBSERVED_ZERO', 'TTU'))
                    OR UPPER(TRIM(COALESCE(obs_status, ''))) = 'TTU'
                    OR UPPER(TRIM(COALESCE(original_symbol, ''))) IN ('TTU', 'T.T.U', '8888', '8888.0', '8888,0')
                    OR (rainfall_mm IS NOT NULL AND ABS(rainfall_mm - 8888.0) < 0.001)
                )
                AND rainfall_mm > 0.0 AND rainfall_mm < 1.0
                THEN 1 ELSE 0
            END) AS dry_sub1mm_days,
            SUM(CASE
                WHEN NOT (
                    UPPER(TRIM(COALESCE(obs_status, ''))) LIKE 'MISSING%%'
                    OR UPPER(TRIM(COALESCE(obs_status, ''))) IN ('DAMAGED', 'AMBIGUOUS')
                    OR UPPER(TRIM(COALESCE(original_symbol, ''))) IN ('9999', '9999.0', '9999.9', 'X', 'M')
                    OR UPPER(TRIM(COALESCE(original_symbol, ''))) LIKE '%%(9999)%%'
                    OR (rainfall_mm IS NOT NULL AND rainfall_mm >= 9999.0)
                    OR (rainfall_mm IS NULL AND UPPER(TRIM(COALESCE(obs_status, ''))) NOT IN ('OBSERVED_ZERO', 'TTU'))
                    OR UPPER(TRIM(COALESCE(obs_status, ''))) = 'TTU'
                    OR UPPER(TRIM(COALESCE(original_symbol, ''))) IN ('TTU', 'T.T.U', '8888', '8888.0', '8888,0')
                    OR (rainfall_mm IS NOT NULL AND ABS(rainfall_mm - 8888.0) < 0.001)
                )
                AND (rainfall_mm = 0.0 OR UPPER(TRIM(COALESCE(obs_status, ''))) = 'OBSERVED_ZERO')
                THEN 1 ELSE 0
            END) AS dry_zero_days
        FROM cews_rainfall_daily
        WHERE station_id = %s
          AND observation_date <= %s
          AND UPPER(TRIM(COALESCE(obs_status, ''))) NOT IN ('VOID', 'CANCELLED', 'DELETED');
    """

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(query_sql, (sid, today_wib))
            obs_row = cur.fetchone()

    first_date_val = obs_row["first_obs_date"]
    last_date_val = obs_row["last_obs_date"]
    first_str = first_date_val.strftime("%Y-%m-%d") if hasattr(first_date_val, "strftime") else (str(first_date_val) if first_date_val else None)
    last_str = last_date_val.strftime("%Y-%m-%d") if hasattr(last_date_val, "strftime") else (str(last_date_val) if last_date_val else None)

    total_records = int(obs_row["total_records"] or 0)
    rain_days = int(obs_row["rain_days_count"] or 0)
    dry_zero = int(obs_row["dry_zero_days"] or 0)
    dry_sub1mm = int(obs_row["dry_sub1mm_days"] or 0)
    ttu_count = int(obs_row["ttu_days"] or 0)
    explicit_missing = int(obs_row["explicit_missing_days"] or 0)

    # Strict calendar conservation from first_obs_date up to real-time today WIB:
    #   valid_count = rain_days + dry_sub1mm + dry_zero + ttu_count
    #   missing_count = explicit_missing + unrecorded_days
    #   operating_calendar_days === valid_count + missing_count (exact 100.0%)
    calendar_days = 0
    completeness_pct = 0.0
    missing_pct = 0.0
    unrecorded_days = 0
    total_missing = 0
    valid_count = rain_days + dry_zero + dry_sub1mm + ttu_count
    total_dry_days = dry_zero + dry_sub1mm + ttu_count

    if first_date_val:
        end_anchor = today_wib if today_wib >= first_date_val else first_date_val
        calendar_days = (end_anchor - first_date_val).days + 1
        unrecorded_days = max(0, calendar_days - (valid_count + explicit_missing))
        total_missing = explicit_missing + unrecorded_days
        if calendar_days > 0:
            completeness_pct = round((valid_count / calendar_days) * 100.0, 2)
            missing_pct = round(100.0 - completeness_pct, 2)

    rain_pct_of_valid = round((rain_days / valid_count) * 100.0, 1) if valid_count > 0 else 0.0
    dry_zero_pct_of_valid = round((dry_zero / valid_count) * 100.0, 1) if valid_count > 0 else 0.0
    dry_sub1mm_pct_of_valid = round((dry_sub1mm / valid_count) * 100.0, 1) if valid_count > 0 else 0.0
    ttu_pct_of_valid = round((ttu_count / valid_count) * 100.0, 1) if valid_count > 0 else 0.0

    # Compute running HTH backwards from last_date_val with uncertainty
    running_hth = 0
    hth_uncertain = False
    last_rain_date = None

    if last_date_val:
        cutoff_history = last_date_val - timedelta(days=120)
        sql_recent = """
            SELECT observation_date, rainfall_mm, obs_status, original_symbol
            FROM cews_rainfall_daily
            WHERE station_id = %s AND observation_date >= %s AND observation_date <= %s
              AND UPPER(TRIM(COALESCE(obs_status, ''))) NOT IN ('VOID', 'CANCELLED', 'DELETED')
            ORDER BY observation_date DESC;
        """
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(sql_recent, (sid, cutoff_history, last_date_val))
                recent_rows = {r["observation_date"]: r for r in cur.fetchall()}

        curr_date = last_date_val
        while curr_date >= cutoff_history:
            row = recent_rows.get(curr_date)
            if not row:
                hth_uncertain = True
            else:
                st = str(row.get("obs_status") or "").strip().upper()
                sym = str(row.get("original_symbol") or "").strip().upper()
                rf = float(row.get("rainfall_mm", 0.0)) if row.get("rainfall_mm") is not None else None

                if "MISSING" in st or st in ("DAMAGED", "AMBIGUOUS") or sym in ("X", "M", "9999", "9999.0") or (rf is not None and rf >= 9999.0):
                    hth_uncertain = True
                elif st == "TTU" or sym in ("TTU", "8888", "8888.0") or (rf is not None and abs(rf - 8888.0) < 1e-6):
                    running_hth += 1
                elif rf is not None and rf >= 1.0:
                    last_rain_date = curr_date.strftime("%Y-%m-%d")
                    break
                elif rf is not None and rf < 1.0:
                    running_hth += 1
            curr_date -= timedelta(days=1)

    return {
        "station_id": sid,
        "station_name": sname,
        "station_type": station_type,
        "is_arg": is_arg,
        "kabupaten": kab,
        "province": prov,
        "latitude": lat,
        "longitude": lon,
        "elevation_m": elev,
        "nozom_prov": nozom,
        "first_observation_date": first_str,
        "last_observation_date": last_str,
        "reference_today_wib": today_wib.isoformat(),
        "operating_calendar_days": calendar_days,
        "total_records": total_records,
        "valid_count": valid_count,
        "rain_days_count": rain_days,
        "dry_days_count": total_dry_days,
        "dry_zero_days_count": dry_zero,
        "dry_sub1mm_days_count": dry_sub1mm,
        "ttu_count": ttu_count,
        "explicit_missing_count": explicit_missing,
        "unrecorded_days_count": unrecorded_days,
        "missing_count": total_missing,
        "completeness_pct": completeness_pct,
        "missing_pct": missing_pct,
        "rain_pct_of_valid": rain_pct_of_valid,
        "dry_zero_pct_of_valid": dry_zero_pct_of_valid,
        "dry_sub1mm_pct_of_valid": dry_sub1mm_pct_of_valid,
        "ttu_pct_of_valid": ttu_pct_of_valid,
        "running_hth": running_hth,
        "hth_uncertain": hth_uncertain,
        "last_rain_date": last_rain_date,
    }


# ==============================================================================
# 2. SPI DATA CENTER
# ==============================================================================
_SPI_PROVENANCE_CACHE: Dict[str, Dict[str, Any]] = {}


def clear_spi_cache():
    """Clears the in-memory SPI cache and sidecar provenance cache upon data update."""
    global _SPI_PARQUET_CACHE, _SPI_PROVENANCE_CACHE
    _SPI_PARQUET_CACHE.clear()
    _SPI_PROVENANCE_CACHE.clear()


def get_cached_spi_provenance(period_type: str, timescale: str) -> Dict[str, Any]:
    """Returns cached sidecar provenance metadata (OBS vs PREDIKSI) for an SPI Parquet."""
    from backend.spi_forecast_stitcher import read_spi_provenance

    key = _canonical_spi_cache_key(period_type, timescale)
    if key not in _SPI_PROVENANCE_CACHE:
        try:
            parquet_path = _resolve_spi_parquet_path(period_type, timescale)
            _SPI_PROVENANCE_CACHE[key] = read_spi_provenance(parquet_path)
        except FileNotFoundError:
            _SPI_PROVENANCE_CACHE[key] = {
                "mode": "OBS_ONLY",
                "include_forecast": False,
                "obs_cutoff_dekad": None,
                "forecast_vintage_date": None,
                "forecast_dekads_used": [],
                "forecast_months_used": [],
                "forecast_dates": [],
            }
    return _SPI_PROVENANCE_CACHE[key]


def _canonical_spi_cache_key(period_type: str, timescale: str) -> str:
    pt = period_type.strip().upper()
    ts = timescale.strip().upper()
    if "BULAN" in pt:
        is_90 = (
            ts in ("3", "3M", "SPI3", "90", "90D", "SPI90")
            or "3M" in ts
            or "90" in ts
            or ("3" in ts and "BULAN" in ts and "1" not in ts)
        )
        return "BULANAN_90D" if is_90 else "BULANAN_30D"
    res_norm = "DASARIAN" if "DAS" in pt else "DAILY"
    scale_norm = "30D" if "30" in ts else "90D"
    return f"{res_norm}_{scale_norm}"


def _resolve_spi_parquet_path(period_type: str, timescale: str) -> Path:
    pt = period_type.strip().upper()
    ts = timescale.strip().upper()

    if "BULAN" in pt:
        is_3m = (
            ts in ("3", "3M", "SPI3", "90", "90D", "SPI90")
            or "3M" in ts
            or "90" in ts
            or ("3" in ts and "BULAN" in ts and "1" not in ts)
        )
        filename = "SPI_monthly_90d.parquet" if is_3m else "SPI_monthly.parquet"
        target = SPI_RAW_DIR / "bulanan" / filename
    elif "DAS" in pt:
        filename = "SPI_all_30d.parquet" if "30" in ts else "SPI_all_90d.parquet"
        target = SPI_RAW_DIR / "dasarian" / filename
    else:
        filename = "SPI_all_30d.parquet" if "30" in ts else "SPI_all_90d.parquet"
        target = SPI_RAW_DIR / "harian" / filename

    if not target.exists():
        raise FileNotFoundError(f"SPI dataset not found: {target.as_posix()}")
    return target


def _normalize_spi_df(df: pd.DataFrame, source_label: str = "SPI") -> pd.DataFrame:
    if isinstance(df.index, pd.RangeIndex):
        if "date" in df.columns:
            df.index = pd.to_datetime(df["date"])
            df = df.drop(columns=["date"])
        else:
            logger.error(f"SPI Parquet {source_label} has RangeIndex and no date column! Rejecting.")
            raise ValueError(f"Corrupted SPI dataset at {source_label}: Missing date index.")
    elif not isinstance(df.index, pd.DatetimeIndex):
        df.index = pd.to_datetime(df.index)

    meta_cols_to_drop = [c for c in df.columns if str(c).strip().lower() in {
        "station_id", "station_name", "date", "ref_date", "period_id", "target_period",
        "year", "month", "scale", "indicator", "spi_value", "new_value", "old_value",
        "diff", "source_sheet", "change_type"
    }]
    if meta_cols_to_drop:
        df = df.drop(columns=meta_cols_to_drop)

    df.columns = [str(c).strip().upper() for c in df.columns]
    valid_mask = df.index.year > 1970
    df = df[valid_mask]
    df.index = df.index.strftime("%Y-%m-%d")
    df.index.name = "date"
    return df


def _list_forecast_spi_snapshots(period_type: str, timescale: str) -> List[Tuple[str, Path]]:
    """Return [(vintage_date, parquet_path), ...] sorted newest vintage first for DASARIAN/BULANAN."""
    key = _canonical_spi_cache_key(period_type, timescale)
    if key.startswith("DAILY"):
        return []
    fc_dir = SPI_RAW_DIR / "forecast"
    if not fc_dir.exists():
        return []
    prefix = f"SPI_forecast_{key}_"
    found: List[Tuple[str, Path]] = []
    for p in fc_dir.glob(f"{prefix}*.parquet"):
        stem = p.stem
        v = stem[len(prefix):] if stem.startswith(prefix) else stem
        found.append((v, p))
    found.sort(key=lambda item: item[0], reverse=True)
    return found


def get_cached_spi_df(period_type: str, timescale: str) -> pd.DataFrame:
    key = _canonical_spi_cache_key(period_type, timescale)
    if key not in _SPI_PARQUET_CACHE:
        parquet_path = _resolve_spi_parquet_path(period_type, timescale)
        df = pd.read_parquet(parquet_path)
        _SPI_PARQUET_CACHE[key] = _normalize_spi_df(df, str(parquet_path))
    return _SPI_PARQUET_CACHE[key]


def _build_empty_spi_response(
    *,
    meta_df: pd.DataFrame,
    period_type: str,
    timescale: str,
    page_size: int,
    order: str,
    start_date: Optional[str],
    end_date: Optional[str],
    station_id: Optional[str],
    source: str,
    empty_msg: str,
    available_vintages: Optional[List[str]] = None,
    selected_vintage: Optional[str] = None,
) -> Dict[str, Any]:
    empty_cols = []
    for _, mr in meta_df.iterrows():
        sid = str(mr["station_id"]).strip().upper()
        sname = str(mr["station_name"]).strip()
        kab = str(mr["regency"]).strip() if pd.notnull(mr["regency"]) else ""
        is_arg = sid.endswith("B") or "ARG" in sname.upper()
        if station_id and station_id.strip().upper() != sid:
            continue
        empty_cols.append({
            "station_id": sid,
            "station_name": sname,
            "kabupaten": kab,
            "is_arg": is_arg,
            "has_spi": False,
            "status": "ARG_UNAVAILABLE" if is_arg else "NOT_GENERATED",
        })
    return {
        "status": "NOT_GENERATED",
        "message": empty_msg,
        "meta": {
            "period_type": period_type.upper(),
            "timescale": timescale.upper(),
            "total_records": 0,
            "page": 1,
            "page_size": max(5, min(page_size, 100)),
            "total_pages": 1,
            "order": order.lower(),
            "start_date": start_date,
            "end_date": end_date,
            "station_id": station_id,
            "status": "NOT_GENERATED",
            "message": empty_msg,
            "source": source,
            "available_vintages": available_vintages or [],
            "selected_vintage": selected_vintage,
        },
        "columns": empty_cols,
        "data": [],
    }


def get_spi_data(
    period_type: str = "DASARIAN",
    timescale: str = "30D",
    page: int = 1,
    page_size: int = 30,
    order: str = "desc",
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    station_id: Optional[str] = None,
    source: str = "ALL",
    vintage: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Returns wide-format SPI table rows matching raw workbook structure,
    properly mapping station metadata and keeping missing values as None.

    source:
      - "ALL" (default): returns full canonical SPI series (OBS + stitched PREDIKSI)
      - "OBS": returns only observational SPI rows
      - "FORECAST": returns Prediksi SPI (ECMWF) rows from dedicated vintage store or stitched canonical provenance
    """
    from backend.spi_forecast_stitcher import read_spi_provenance

    meta_df = get_station_metadata_df()
    src_norm = str(source or "ALL").strip().upper()
    if src_norm in ("PREDIKSI", "ECMWF"):
        src_norm = "FORECAST"
    elif src_norm in ("ANALISIS", "OBSERVASI"):
        src_norm = "OBS"
    elif src_norm not in ("ALL", "OBS", "FORECAST"):
        src_norm = "ALL"

    available_vintages: List[str] = []
    selected_vintage: Optional[str] = None
    provenance: Dict[str, Any] = {}

    if src_norm == "FORECAST":
        snapshots = _list_forecast_spi_snapshots(period_type, timescale)
        snap_by_v = {v: p for v, p in snapshots}
        available_vintages = [v for v, _ in snapshots]

        # Also inspect canonical provenance sidecar in case forecast dates were stitched directly
        canon_prov = get_cached_spi_provenance(period_type, timescale)
        canon_fc_dates = set(str(d)[:10] for d in (canon_prov.get("forecast_dates") or []))
        canon_v = str(canon_prov.get("forecast_vintage_date") or "").strip()
        if canon_fc_dates and canon_v and canon_v not in available_vintages:
            available_vintages.append(canon_v)
            available_vintages.sort(reverse=True)

        req_v = str(vintage or "").strip()
        chosen_v = req_v if (req_v and req_v in available_vintages) else (available_vintages[0] if available_vintages else None)
        selected_vintage = chosen_v

        spi_df: Optional[pd.DataFrame] = None
        if chosen_v and chosen_v in snap_by_v:
            snap_path = snap_by_v[chosen_v]
            spi_df = _normalize_spi_df(pd.read_parquet(snap_path), str(snap_path))
            provenance = read_spi_provenance(snap_path)
            if not provenance.get("forecast_vintage_date"):
                provenance["forecast_vintage_date"] = chosen_v
            if not provenance.get("forecast_dates"):
                provenance["forecast_dates"] = list(spi_df.index)
            provenance["mode"] = "OBS_PLUS_FORECAST"
        elif canon_fc_dates:
            try:
                base_df = get_cached_spi_df(period_type, timescale)
                spi_df = base_df[base_df.index.isin(canon_fc_dates)].copy()
                provenance = dict(canon_prov)
                selected_vintage = canon_v or None
            except FileNotFoundError:
                spi_df = None

        if spi_df is None or spi_df.empty:
            res_lbl = "Bulanan" if "BULAN" in period_type.upper() else "Dasarian"
            ts_up = timescale.strip().upper()
            scale_lbl = "90d" if ("90" in ts_up or "3M" in ts_up or ts_up == "3") else "30d"
            empty_msg = (
                f"Prediksi SPI {res_lbl} {scale_lbl} (ECMWF) belum tersedia. "
                "Jalankan Generator SPI dengan opsi Gabungkan Prakiraan ECMWF terlebih dahulu."
            )
            return _build_empty_spi_response(
                meta_df=meta_df,
                period_type=period_type,
                timescale=timescale,
                page_size=page_size,
                order=order,
                start_date=start_date,
                end_date=end_date,
                station_id=station_id,
                source="FORECAST",
                empty_msg=empty_msg,
                available_vintages=available_vintages,
                selected_vintage=selected_vintage,
            )
        fc_dates_set = set(spi_df.index.astype(str))
        fc_vintage = selected_vintage or provenance.get("forecast_vintage_date")
    else:
        try:
            spi_df = get_cached_spi_df(period_type, timescale)
        except FileNotFoundError:
            if "BULAN" not in period_type.strip().upper():
                raise
            ts_up = timescale.strip().upper()
            is_90d = (
                ts_up in ("3", "3M", "90", "90D")
                or "3M" in ts_up
                or "90" in ts_up
                or ("3" in ts_up and "BULAN" in ts_up and "1" not in ts_up)
            )
            scale_lbl = "90d" if is_90d else "30d"
            empty_msg = f"Data SPI Bulanan {scale_lbl} belum digenerate. Silakan jalankan SPI Generator."
            return _build_empty_spi_response(
                meta_df=meta_df,
                period_type=period_type,
                timescale=timescale,
                page_size=page_size,
                order=order,
                start_date=start_date,
                end_date=end_date,
                station_id=station_id,
                source=src_norm,
                empty_msg=empty_msg,
            )
        provenance = get_cached_spi_provenance(period_type, timescale)
        fc_dates_set = set(str(d)[:10] for d in (provenance.get("forecast_dates") or []))
        fc_vintage = provenance.get("forecast_vintage_date")
        if src_norm == "OBS" and fc_dates_set:
            spi_df = spi_df[~spi_df.index.isin(fc_dates_set)]

    # Filter by dates (align start_date to YYYY-MM-01 for BULANAN month-start indices)
    date_mask = pd.Series(True, index=spi_df.index)
    if start_date:
        eff_start = f"{start_date[:7]}-01" if ("BULAN" in period_type.upper() and len(start_date) >= 7) else start_date
        date_mask &= (spi_df.index >= eff_start)
    if end_date:
        date_mask &= (spi_df.index <= end_date)

    filtered_df = spi_df[date_mask]

    # Sort
    ascending = (order.lower() == "asc")
    filtered_df = filtered_df.sort_index(ascending=ascending)

    total_records = len(filtered_df)
    page_size = max(5, min(page_size, 100))
    total_pages = max(1, (total_records + page_size - 1) // page_size) if total_records > 0 else 1
    page = max(1, min(page, total_pages))

    start_idx = (page - 1) * page_size
    end_idx = start_idx + page_size
    page_df = filtered_df.iloc[start_idx:end_idx]

    # Build column list (52 manual stations that have SPI + 5 ARG stations marked as unavailable)
    columns_info = []
    station_cols_in_parquet = set(spi_df.columns.astype(str).str.strip().str.upper())

    # Order columns by metadata order
    for _, mr in meta_df.iterrows():
        sid = str(mr["station_id"]).strip().upper()
        sname = str(mr["station_name"]).strip()
        kab = str(mr["regency"]).strip() if pd.notnull(mr["regency"]) else ""
        is_arg = sid.endswith("B") or "ARG" in sname.upper()
        has_spi = sid in station_cols_in_parquet

        # If filtered by single station, check match
        if station_id and station_id.strip().upper() != sid:
            continue

        columns_info.append({
            "station_id": sid,
            "station_name": sname,
            "kabupaten": kab,
            "is_arg": is_arg,
            "has_spi": has_spi,
            "status": "AVAILABLE" if has_spi else ("ARG_UNAVAILABLE" if is_arg else "NOT_IN_SPI_SOURCE"),
        })

    # Build row items
    rows = []
    months_id = [
        "Januari", "Februari", "Maret", "April", "Mei", "Juni",
        "Juli", "Agustus", "September", "Oktober", "November", "Desember"
    ]
    for dt_str, r_series in page_df.iterrows():
        stn_vals = {}
        for col_info in columns_info:
            sid = col_info["station_id"]
            if col_info["has_spi"] and sid in r_series.index:
                val = r_series[sid]
                stn_vals[sid] = float(val) if pd.notnull(val) else None
            else:
                stn_vals[sid] = None

        # Build Indonesian period label
        try:
            dt_obj = datetime.strptime(str(dt_str), "%Y-%m-%d")
            if "BULAN" in period_type.upper():
                period_label = f"{months_id[dt_obj.month - 1]} {dt_obj.year}"
            elif "DAS" in period_type.upper():
                das_num = 1 if dt_obj.day <= 10 else (2 if dt_obj.day <= 20 else 3)
                das_roman = "I" if das_num == 1 else ("II" if das_num == 2 else "III")
                period_label = f"Dasarian {das_roman} {months_id[dt_obj.month - 1]} {dt_obj.year}"
            else:
                period_label = f"{dt_obj.day} {months_id[dt_obj.month - 1]} {dt_obj.year}"
        except Exception:
            period_label = str(dt_str)

        is_prediksi = (src_norm == "FORECAST") or (str(dt_str)[:10] in fc_dates_set)
        rows.append({
            "date": dt_str,
            "period_label": period_label,
            "data_source_type": "PREDIKSI" if is_prediksi else "OBS",
            "forecast_vintage": fc_vintage if is_prediksi else None,
            "stations": stn_vals,
        })

    return {
        "meta": {
            "period_type": period_type.upper(),
            "timescale": timescale.upper(),
            "total_records": total_records,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
            "order": order.lower(),
            "start_date": start_date,
            "end_date": end_date,
            "station_id": station_id,
            "source": src_norm,
            "provenance": provenance,
            "available_vintages": available_vintages,
            "selected_vintage": selected_vintage,
        },
        "columns": columns_info,
        "data": rows,
    }


def get_station_spi_trend(station_id: str, months: int = 12) -> Dict[str, Any]:
    """
    Returns SPI time-series for a given station across Harian, Dasarian, and Bulanan.
    Never interpolates across missing values.
    For ARG stations, returns null arrays and is_arg=True.
    """
    sid = station_id.strip().upper()
    meta_df = get_station_metadata_df()
    match = meta_df[meta_df["station_id"].astype(str).str.strip().str.upper() == sid]
    if match.empty:
        raise ValueError(f"Station ID '{sid}' not found in canonical metadata.")

    sname = str(match.iloc[0]["station_name"]).strip()
    is_arg = sid.endswith("B") or "ARG" in sname.upper() or sid in {"21010802B", "21010603B", "21020402B", "21710501B", "21040101B"}

    thresholds = {
        "kering": -1.00,
        "sangat_kering": -1.50,
        "ekstrem_kering": -2.00,
    }

    if is_arg:
        return {
            "station_id": sid,
            "station_name": sname,
            "is_arg": True,
            "message": "Data SPI tidak tersedia untuk stasiun ARG (Automatic Rain Gauge).",
            "harian": {"dates": [], "spi_30d": [], "spi_90d": []},
            "dasarian": {"dates": [], "spi_30d": [], "spi_90d": []},
            "bulanan": {"dates": [], "spi": []},
            "thresholds": thresholds,
        }

    cutoff_start = (datetime.now() - timedelta(days=months * 31)).strftime("%Y-%m-%d")

    # 1. Harian SPI
    try:
        df_h_30 = get_cached_spi_df("HARIAN", "30D")
        df_h_90 = get_cached_spi_df("HARIAN", "90D")
        common_h_dates = sorted(list(set(df_h_30.index).intersection(df_h_90.index)))
        h_dates = [d for d in common_h_dates if d >= cutoff_start]
        h_spi_30 = [float(df_h_30.loc[d, sid]) if (sid in df_h_30.columns and pd.notnull(df_h_30.loc[d, sid])) else None for d in h_dates]
        h_spi_90 = [float(df_h_90.loc[d, sid]) if (sid in df_h_90.columns and pd.notnull(df_h_90.loc[d, sid])) else None for d in h_dates]
    except Exception as e:
        h_dates, h_spi_30, h_spi_90 = [], [], []

    # 2. Dasarian SPI
    try:
        df_d_30 = get_cached_spi_df("DASARIAN", "30D")
        df_d_90 = get_cached_spi_df("DASARIAN", "90D")
        common_d_dates = sorted(list(set(df_d_30.index).intersection(df_d_90.index)))
        d_dates = [d for d in common_d_dates if d >= cutoff_start]
        d_spi_30 = [float(df_d_30.loc[d, sid]) if (sid in df_d_30.columns and pd.notnull(df_d_30.loc[d, sid])) else None for d in d_dates]
        d_spi_90 = [float(df_d_90.loc[d, sid]) if (sid in df_d_90.columns and pd.notnull(df_d_90.loc[d, sid])) else None for d in d_dates]
    except Exception as e:
        d_dates, d_spi_30, d_spi_90 = [], [], []

    # 3. Bulanan SPI
    try:
        df_m = get_cached_spi_df("BULANAN", "30D")
        m_dates = sorted([d for d in df_m.index if d >= cutoff_start or d >= "2021-01-01"])
        m_spi = [float(df_m.loc[d, sid]) if (sid in df_m.columns and pd.notnull(df_m.loc[d, sid])) else None for d in m_dates]
    except Exception as e:
        m_dates, m_spi = [], []

    return {
        "station_id": sid,
        "station_name": sname,
        "is_arg": False,
        "harian": {"dates": h_dates, "spi_30d": h_spi_30, "spi_90d": h_spi_90},
        "dasarian": {"dates": d_dates, "spi_30d": d_spi_30, "spi_90d": d_spi_90},
        "bulanan": {"dates": m_dates, "spi": m_spi},
        "thresholds": thresholds,
    }


# ==============================================================================
# 3. PROBABILITY DATA CENTER
# ==============================================================================
def select_eligible_vintage(
    available_vintages: List[str],
    requested_issue_date: Optional[str] = None,
    evaluation_cutoff_date: Optional[str] = None,
) -> Optional[str]:
    """
    Selects the active forecast vintage strictly without cross-vintage leakage:
    - If requested_issue_date is explicitly given, return it ONLY if present in available_vintages
      (and <= evaluation_cutoff_date when set); NEVER silently fall back to a different vintage.
    - Otherwise select MAX(issue_date) WHERE issue_date <= evaluation_cutoff_date (or newest).
    Expects available_vintages sorted in descending order (newest first).
    """
    if not available_vintages:
        return None
    if evaluation_cutoff_date:
        eligible = [v for v in available_vintages if v <= evaluation_cutoff_date]
    else:
        eligible = list(available_vintages)

    if not eligible:
        return None
    if requested_issue_date:
        req = str(requested_issue_date).strip()
        return req if req in eligible else None
    return eligible[0]


def get_probability_data(
    period_id: Optional[str] = None,
    station_id: Optional[str] = None,
    issue_date: Optional[str] = None,
    cutoff_date: Optional[str] = None,
    page: int = 1,
    page_size: int = 60,
) -> Dict[str, Any]:
    """
    Returns probability data across 57 master stations for the target evaluation period
    (pb20, pa150, pa200, pa300 for dasarian; pa300, pa400, pa500 for monthly),
    queried authoritatively from cews_forecast_snapshot (with fallback to cews_period_snapshot).
    Supports multi-vintage selection (latest eligible vintage selected by default).
    Exempts 5 ARG stations strictly with NULL.
    """
    from backend.period_service import get_dasarian_dates

    pid = (period_id or "2026-10-das3").strip()
    
    # 1. Parse resolution & target parameters
    if "-das" in pid:
        parts = pid.split("-")
        t_year = int(parts[0])
        t_month = int(parts[1])
        t_das = int(parts[2].replace("das", ""))
        resolution = "DASARIAN"
        t_start_dt, t_end_dt = get_dasarian_dates(t_year, t_month, f"das{t_das}")
    else:
        parts = pid.split("-")
        t_year = int(parts[0])
        t_month = int(parts[1])
        t_das = 1
        resolution = "BULANAN"
        t_start_dt = date(t_year, t_month, 1)
        next_m = t_month + 1 if t_month < 12 else 1
        next_y = t_year if t_month < 12 else t_year + 1
        t_end_dt = date(next_y, next_m, 1) - timedelta(days=1)

    t_start = t_start_dt.strftime("%Y-%m-%d")
    t_end = t_end_dt.strftime("%Y-%m-%d")

    available_vintages: List[str] = []
    selected_issue: Optional[str] = None
    station_param_map: Dict[str, Dict[str, Optional[float]]] = {}
    found_in_forecast_snapshot = False

    # 2. Query cews_forecast_snapshot for available vintages isolated by forecast_resolution
    with get_db() as conn:
        with conn.cursor() as cur:
            if resolution == "DASARIAN":
                cur.execute("""
                    SELECT DISTINCT issue_date 
                    FROM cews_forecast_snapshot 
                    WHERE target_year = %s AND target_month = %s AND target_dasarian = %s
                      AND forecast_resolution = 'DASARIAN'
                    ORDER BY issue_date DESC
                """, (t_year, t_month, t_das))
            else:
                cur.execute("""
                    SELECT DISTINCT issue_date 
                    FROM cews_forecast_snapshot 
                    WHERE target_year = %s AND target_month = %s AND (target_dasarian = 1 OR target_dasarian = 0)
                      AND forecast_resolution = 'BULANAN'
                    ORDER BY issue_date DESC
                """, (t_year, t_month))
            
            rows = cur.fetchall()
            if rows:
                found_in_forecast_snapshot = True
                available_vintages = [
                    r["issue_date"].strftime("%Y-%m-%d") if hasattr(r["issue_date"], "strftime") else str(r["issue_date"])
                    for r in rows
                ]
                selected_issue = select_eligible_vintage(
                    available_vintages,
                    requested_issue_date=issue_date,
                    evaluation_cutoff_date=cutoff_date,
                )

                if selected_issue:
                    # Query parameters for selected vintage strictly scoped by forecast_resolution
                    if resolution == "DASARIAN":
                        cur.execute("""
                            SELECT station_id, forecast_parameter, probability_value
                            FROM cews_forecast_snapshot
                            WHERE target_year = %s AND target_month = %s AND target_dasarian = %s
                              AND issue_date = %s AND forecast_resolution = 'DASARIAN'
                        """, (t_year, t_month, t_das, selected_issue))
                    else:
                        cur.execute("""
                            SELECT station_id, forecast_parameter, probability_value
                            FROM cews_forecast_snapshot
                            WHERE target_year = %s AND target_month = %s AND (target_dasarian = 0 OR target_dasarian = 1)
                              AND issue_date = %s AND forecast_resolution = 'BULANAN'
                        """, (t_year, t_month, selected_issue))

                    for r in cur.fetchall():
                        sid = str(r["station_id"]).strip().upper()
                        if sid not in station_param_map:
                            station_param_map[sid] = {}
                        val = float(r["probability_value"]) if r["probability_value"] is not None else None
                        station_param_map[sid][r["forecast_parameter"]] = val

    # 3. Fallback to cews_period_snapshot if not found in cews_forecast_snapshot
    if not found_in_forecast_snapshot:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT station_id, forecast_issue, target_start, target_end,
                           forecast_pb20, forecast_pa150, forecast_pa200, forecast_pa300,
                           monthly_pa300, monthly_pa400, monthly_pa500
                    FROM cews_period_snapshot
                    WHERE period_id = %s
                """, (pid,))
                p_rows = cur.fetchall()
                if p_rows:
                    first_r = p_rows[0]
                    if first_r.get("forecast_issue"):
                        f_iss = first_r["forecast_issue"]
                        selected_issue = f_iss.strftime("%Y-%m-%d") if hasattr(f_iss, "strftime") else str(f_iss)
                        available_vintages = [selected_issue]
                    if first_r.get("target_start"):
                        t_start = first_r["target_start"].strftime("%Y-%m-%d") if hasattr(first_r["target_start"], "strftime") else str(first_r["target_start"])
                    if first_r.get("target_end"):
                        t_end = first_r["target_end"].strftime("%Y-%m-%d") if hasattr(first_r["target_end"], "strftime") else str(first_r["target_end"])

                    for r in p_rows:
                        sid = str(r["station_id"]).strip().upper()
                        station_param_map[sid] = {
                            "pb20": float(r["forecast_pb20"]) if r.get("forecast_pb20") is not None else None,
                            "pa150": float(r["forecast_pa150"]) if r.get("forecast_pa150") is not None else None,
                            "pa200": float(r["forecast_pa200"]) if r.get("forecast_pa200") is not None else None,
                            "pa300": float(r["forecast_pa300"]) if r.get("forecast_pa300") is not None else None,
                            "monthly_pa300": float(r["monthly_pa300"]) if r.get("monthly_pa300") is not None else None,
                            "monthly_pa400": float(r["monthly_pa400"]) if r.get("monthly_pa400") is not None else None,
                            "monthly_pa500": float(r["monthly_pa500"]) if r.get("monthly_pa500") is not None else None,
                        }

    # 4. Canonical station master mapping (57 stations) + non-destructive forecaster adjustments
    from backend.ingestion_service import ARG_STATION_IDS
    from backend.forecast_adjustment_service import get_adjustments_map

    prob_adj_map = get_adjustments_map(
        forecast_type="PROBABILITY",
        resolution=resolution,
        target_period=pid,
        vintage=selected_issue,
    )
    adjusted_overrides_count = 0

    meta_df = get_station_metadata_df().copy()
    if "kabupaten" not in meta_df.columns and "regency" in meta_df.columns:
        meta_df["kabupaten"] = meta_df["regency"]

    items = []
    
    # Filter station_id if provided
    single_sid = station_id.strip().upper() if (station_id and station_id.strip().upper() != "ALL") else None

    # Preserve canonical 57-station CH order already sorted by get_station_metadata_df()
    sorted_meta = meta_df
    
    for _, row in sorted_meta.iterrows():
        sid = str(row["station_id"]).strip().upper()
        if single_sid and sid != single_sid:
            continue

        is_arg = (sid in ARG_STATION_IDS) or bool(row.get("is_arg", False))
        sname = str(row["station_name"]).strip()
        kab = str(row.get("kabupaten", row.get("regency", ""))).strip()

        p_dict = station_param_map.get(sid, {})

        if resolution == "DASARIAN":
            pb20 = p_dict.get("pb20", p_dict.get("prob_below20"))
            pa150 = p_dict.get("pa150", p_dict.get("prob_above150"))
            pa200 = p_dict.get("pa200", p_dict.get("prob_above200"))
            pa300 = p_dict.get("pa300", p_dict.get("prob_above300"))
            pm300 = pm400 = pm500 = None
        else:
            pb20 = pa150 = pa200 = pa300 = None
            pm300 = p_dict.get("pa300", p_dict.get("monthly_pa300", p_dict.get("prob_month_above300")))
            pm400 = p_dict.get("pa400", p_dict.get("monthly_pa400", p_dict.get("prob_month_above400")))
            pm500 = p_dict.get("pa500", p_dict.get("monthly_pa500", p_dict.get("prob_month_above500")))

        prob_bn = p_dict.get("bn", p_dict.get("BN", p_dict.get("prob_bn")))
        prob_n = p_dict.get("n", p_dict.get("N", p_dict.get("prob_n")))
        prob_an = p_dict.get("an", p_dict.get("AN", p_dict.get("prob_an")))

        raw_snapshot = {
            "bn": prob_bn,
            "n": prob_n,
            "an": prob_an,
            "pb20": pb20,
            "pa150": pa150,
            "pa200": pa200,
            "pa300": pa300,
            "pm300": pm300,
            "pm400": pm400,
            "pm500": pm500,
        }
        is_adjusted = False
        adj_note = None
        adj_by = None
        adj_at = None

        ov = prob_adj_map.get(sid)
        if ov and ov.get("adjusted_payload"):
            ap = ov["adjusted_payload"]
            if ap.get("bn") is not None:
                prob_bn = float(ap["bn"])
            if ap.get("n") is not None:
                prob_n = float(ap["n"])
            if ap.get("an") is not None:
                prob_an = float(ap["an"])
            if resolution == "DASARIAN":
                if ap.get("pb20") is not None:
                    pb20 = float(ap["pb20"])
                if ap.get("pa150") is not None:
                    pa150 = float(ap["pa150"])
                if ap.get("pa200") is not None:
                    pa200 = float(ap["pa200"])
                if ap.get("pa300") is not None:
                    pa300 = float(ap["pa300"])
            else:
                if ap.get("pm300") is not None:
                    pm300 = float(ap["pm300"])
                if ap.get("pm400") is not None:
                    pm400 = float(ap["pm400"])
                if ap.get("pm500") is not None:
                    pm500 = float(ap["pm500"])
            is_adjusted = True
            adj_note = ov.get("note")
            adj_by = ov.get("updated_by")
            adj_at = ov.get("updated_at")
            adjusted_overrides_count += 1

        items.append({
            "period_id": pid,
            "station_id": sid,
            "station_name": sname,
            "kabupaten": kab,
            "is_arg": is_arg,
            "forecast_issue": selected_issue or "TIDAK_TERSEDIA",
            "target_start": t_start,
            "target_end": t_end,
            "prob_below20": pb20,
            "prob_above150": pa150,
            "prob_above200": pa200,
            "prob_above300": pa300,
            "prob_month_above300": pm300,
            "prob_month_above400": pm400,
            "prob_month_above500": pm500,
            "prob_bn": prob_bn,
            "prob_n": prob_n,
            "prob_an": prob_an,
            "is_adjusted": is_adjusted,
            "raw_value": raw_snapshot if is_adjusted else None,
            "adjustment_note": adj_note,
            "adjusted_by": adj_by,
            "adjusted_at": adj_at,
            "source": "ECMWF Ensemble Probability",
        })

    total_records = len(items)
    page_size = max(5, min(page_size, 100))
    total_pages = max(1, (total_records + page_size - 1) // page_size) if total_records > 0 else 1
    page = max(1, min(page, total_pages))
    offset = (page - 1) * page_size
    paginated_items = items[offset:offset + page_size]

    active_stations_with_data = sum(
        1 for sid, m in station_param_map.items()
        if any(v is not None for v in m.values())
    )

    return {
        "meta": {
            "period_id": pid,
            "station_id": station_id,
            "resolution": resolution,
            "active_vintage_issue": selected_issue,
            "available_vintages": available_vintages,
            "available_stations_count": active_stations_with_data,
            "adjusted_overrides_count": adjusted_overrides_count,
            "total_records": total_records,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
        },
        "data": paginated_items,
    }


# ==============================================================================
# 4. UNIFIED DATA DOWNLOAD ENGINE (CSV & XLSX)
# ==============================================================================
def _autosize_worksheet(ws: Any, header_row: int = 4, min_width: int = 11, max_width: int = 34) -> None:
    from openpyxl.utils import get_column_letter

    max_col = ws.max_column or 0
    sample_end = min(ws.max_row or header_row, header_row + 150)
    for col_idx in range(1, max_col + 1):
        best = min_width
        for r_idx in range(header_row, sample_end + 1):
            val = ws.cell(row=r_idx, column=col_idx).value
            if val is not None:
                best = max(best, len(str(val)) + 3)
        ws.column_dimensions[get_column_letter(col_idx)].width = min(best, max_width)


def _resolve_target_stations_for_export(
    meta_df: pd.DataFrame,
    station_ids: Optional[List[str]] = None,
    kabupaten: Optional[str] = None,
) -> List[Dict[str, str]]:
    """
    Resolves canonical uppercase station metadata rows filtered by optional
    `station_ids` and/or `kabupaten`, sorted strictly by canonical 57-station order
    (Stamet RHF -> ... -> 3 Anambas -> 5 ARG at the end).
    """
    kab_col = "kabupaten" if "kabupaten" in meta_df.columns else "regency"
    df_sorted = meta_df.copy()
    if kab_col not in df_sorted.columns:
        df_sorted[kab_col] = ""
    df_sorted["_canonical_rank"] = df_sorted["station_id"].astype(str).map(get_canonical_rank)
    df_sorted = df_sorted.sort_values(by=["_canonical_rank", "station_id"]).drop(columns=["_canonical_rank"])

    sid_set = {str(s).strip().upper() for s in (station_ids or []) if str(s).strip()}
    kab_filter = str(kabupaten or "").strip().lower()
    if kab_filter in ("", "all", "semua"):
        kab_filter = ""

    out: List[Dict[str, str]] = []
    for _, mr in df_sorted.iterrows():
        sid_u = str(mr["station_id"]).strip().upper()
        sname = str(mr["station_name"]).strip()
        kab = str(mr[kab_col]).strip() if pd.notnull(mr[kab_col]) else ""
        if sid_set and sid_u not in sid_set:
            continue
        if kab_filter and kab_filter not in kab.lower():
            continue
        out.append({"station_id": sid_u, "station_name": sname, "kabupaten": kab})
    return out


def export_rainfall_data(
    file_format: str = "csv",
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    station_ids: Optional[List[str]] = None,
    resolution: str = "HARIAN",
    kabupaten: Optional[str] = None,
) -> Tuple[bytes, str, str]:
    """
    Exports rainfall observations in HARIAN (wide daily matrix), DASARIAN, or BULANAN
    resolution to styled XLSX or UTF-8 CSV.
    - Strictly excludes VOID records.
    - For DASARIAN & BULANAN aggregation, treats OBSERVED_ZERO & TTU as 0.0 mm and
      transparently reports `Hari Valid`, `Hari Kosong`, and `Kelengkapan (%)`.
    - Raises ValueError if 0 data rows match the selected filters (never returns an empty workbook).
    """
    import calendar as _cal
    from backend.rainfall_normalization import normalize_rainfall_for_numeric

    res_mode = str(resolution or "HARIAN").strip().upper()
    if res_mode not in ("HARIAN", "DASARIAN", "BULANAN"):
        raise ValueError("Resolusi curah hujan tidak valid. Gunakan HARIAN, DASARIAN, atau BULANAN.")

    meta_df = get_station_metadata_df()
    target_meta = _resolve_target_stations_for_export(meta_df, station_ids=station_ids, kabupaten=kabupaten)
    if not target_meta:
        raise ValueError("Tidak ada pos pengamatan yang cocok dengan filter wilayah/stasiun yang dipilih.")

    target_sids = [m["station_id"] for m in target_meta]
    station_info_map = {m["station_id"]: m for m in target_meta}

    where_parts = ["(obs_status IS NULL OR UPPER(obs_status) != 'VOID')"]
    params: List[Any] = []
    if start_date:
        where_parts.append("observation_date >= %s")
        params.append(start_date)
    if end_date:
        where_parts.append("observation_date <= %s")
        params.append(end_date)
    if station_ids or (kabupaten and str(kabupaten).strip().upper() not in ("", "ALL", "SEMUA")):
        ph = ",".join(["%s"] * len(target_sids))
        where_parts.append(f"UPPER(station_id) IN ({ph})")
        params.extend(target_sids)

    where_sql = "WHERE " + " AND ".join(where_parts)

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT station_id, observation_date, year, month, day,
                       rainfall_mm, obs_status, original_symbol
                FROM cews_rainfall_daily
                {where_sql}
                ORDER BY observation_date ASC, station_id ASC
                """,
                tuple(params),
            )
            obs_rows = cur.fetchall()

    if not obs_rows:
        raise ValueError("Tidak ada data curah hujan yang sesuai dengan rentang tanggal dan filter yang dipilih.")

    fmt = (file_format or "csv").lower().strip()
    timestamp_str = datetime.now().strftime("%Y%m%d_%H%M")
    from backend.config import INSTITUTION_NAME

    if res_mode == "HARIAN":
        # Collect unique sorted dates
        date_meta_map: Dict[str, Tuple[int, int, int]] = {}
        obs_map: Dict[Tuple[str, str], Any] = {}
        for r in obs_rows:
            dt = r["observation_date"]
            d_str = dt.strftime("%Y-%m-%d") if hasattr(dt, "strftime") else str(dt)[:10]
            if d_str not in date_meta_map:
                date_meta_map[d_str] = (int(r["year"]), int(r["month"]), int(r["day"]))
            sid_u = str(r["station_id"]).strip().upper()
            val_str: Any
            obs_st = (r.get("obs_status") or "").strip().upper()
            orig_sym_u = str(r.get("original_symbol") or "").strip().upper()
            if obs_st == "TTU" or orig_sym_u in ("TTU", "8888", "8888.0", "8888,0"):
                val_str = "TTU"
            elif obs_st in ("MISSING", "MISSING_INTERNAL", "DAMAGED", "AMBIGUOUS", "VOID") or obs_st.startswith("MISSING") or r.get("rainfall_mm") is None:
                val_str = "9999"
            elif obs_st == "OBSERVED_ZERO" or float(r["rainfall_mm"]) == 0.0:
                val_str = "-"
            else:
                num_v = float(r["rainfall_mm"])
                if abs(num_v - 8888.0) < 1e-6:
                    val_str = "TTU"
                else:
                    val_str = "9999" if num_v >= 9999.0 else round(num_v, 1)
            obs_map[(d_str, sid_u)] = val_str

        sorted_dates = sorted(date_meta_map.keys())
        header = ["Tanggal", "Tahun", "Bulan", "Hari", "Dasarian"] + [
            f"{m['station_id']} - {m['station_name']}" for m in target_meta
        ]
        rows_data = []
        for d_str in sorted_dates:
            y, m_num, d_num = date_meta_map[d_str]
            das = 1 if d_num <= 10 else (2 if d_num <= 20 else 3)
            row = [d_str, y, m_num, d_num, das]
            for sid_u in target_sids:
                row.append(obs_map.get((d_str, sid_u), "9999"))
            rows_data.append(row)

        sheet_title = "Curah Hujan Harian"
        title_text = f"DATA CURAH HUJAN HARIAN — DSS-PIK {INSTITUTION_NAME.upper()}"
        filename = f"dss_pik_curah_hujan_harian_{timestamp_str}.{fmt}"
    else:
        # Aggregate to DASARIAN or BULANAN with transparent valid/missing day counts
        agg_buckets: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
        for r in obs_rows:
            sid_u = str(r["station_id"]).strip().upper()
            if sid_u not in station_info_map:
                continue
            y = int(r["year"])
            m_num = int(r["month"])
            d_num = int(r["day"])
            das = 1 if d_num <= 10 else (2 if d_num <= 20 else 3)
            if res_mode == "DASARIAN":
                bucket_key = (y, m_num, das, sid_u)
                exp_days = 10 if das in (1, 2) else (_cal.monthrange(y, m_num)[1] - 20)
                period_str = f"{y}-{m_num:02d}-das{das}"
            else:
                bucket_key = (y, m_num, 0, sid_u)
                exp_days = _cal.monthrange(y, m_num)[1]
                period_str = f"{y}-{m_num:02d}"

            b = agg_buckets.setdefault(bucket_key, {
                "period": period_str,
                "year": y,
                "month": m_num,
                "das": das if res_mode == "DASARIAN" else None,
                "station_id": sid_u,
                "exp_days": exp_days,
                "total_mm": 0.0,
                "valid_days": 0,
                "rain_days": 0,
            })
            num_val = normalize_rainfall_for_numeric(r.get("rainfall_mm"), r.get("obs_status"))
            if not pd.isna(num_val):
                b["valid_days"] += 1
                b["total_mm"] += float(num_val)
                if float(num_val) >= 1.0:
                    b["rain_days"] += 1

        if not agg_buckets:
            raise ValueError("Tidak ada data curah hujan teragregasi yang sesuai dengan filter yang dipilih.")

        if res_mode == "DASARIAN":
            header = [
                "Periode", "Tahun", "Bulan", "Dasarian", "ID Stasiun", "Nama Stasiun", "Kabupaten/Kota",
                "Total CH (mm)", "Hari Hujan (>=1mm)", "Hari Valid", "Hari Kosong", "Kelengkapan (%)",
            ]
        else:
            header = [
                "Periode", "Tahun", "Bulan", "ID Stasiun", "Nama Stasiun", "Kabupaten/Kota",
                "Total CH (mm)", "Hari Hujan (>=1mm)", "Hari Valid", "Hari Kosong", "Kelengkapan (%)",
            ]

        rows_data = []
        for bkey in sorted(agg_buckets.keys()):
            b = agg_buckets[bkey]
            sinfo = station_info_map[b["station_id"]]
            valid_d = b["valid_days"]
            exp_d = b["exp_days"]
            miss_d = max(0, exp_d - valid_d)
            comp_pct = round((valid_d / exp_d) * 100.0, 1) if exp_d > 0 else 0.0
            total_val: Any = round(b["total_mm"], 1) if valid_d > 0 else None
            if res_mode == "DASARIAN":
                rows_data.append([
                    b["period"], b["year"], b["month"], b["das"],
                    sinfo["station_id"], sinfo["station_name"], sinfo["kabupaten"],
                    total_val, b["rain_days"], valid_d, miss_d, comp_pct,
                ])
            else:
                rows_data.append([
                    b["period"], b["year"], b["month"],
                    sinfo["station_id"], sinfo["station_name"], sinfo["kabupaten"],
                    total_val, b["rain_days"], valid_d, miss_d, comp_pct,
                ])

        sheet_title = f"Curah Hujan {res_mode.title()}"
        title_text = f"DATA CURAH HUJAN {res_mode} — DSS-PIK {INSTITUTION_NAME.upper()}"
        filename = f"dss_pik_curah_hujan_{res_mode.lower()}_{timestamp_str}.{fmt}"

    if fmt == "xlsx":
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = sheet_title
        ws.append([title_text])
        ws.append([f"Rentang: {start_date or 'Awal'} s.d. {end_date or 'Akhir'} | Pos: {len(target_meta)} | Baris: {len(rows_data)} | Diekspor: {datetime.now().strftime('%Y-%m-%d %H:%M:%S WIB')}"])
        ws.append([])
        ws.append(header)

        header_fill = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
        header_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
        for col_idx in range(1, len(header) + 1):
            cell = ws.cell(row=4, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")

        for r in rows_data:
            ws.append(r)

        _autosize_worksheet(ws, header_row=4)
        output = io.BytesIO()
        wb.save(output)
        return output.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename
    else:
        output_str = io.StringIO()
        writer = csv.writer(output_str)
        writer.writerow(header)
        for r in rows_data:
            writer.writerow(["" if v is None else v for v in r])
        return output_str.getvalue().encode("utf-8-sig"), "text/csv; charset=utf-8", filename


def export_spi_data(
    period_type: str = "DASARIAN",
    timescale: str = "30D",
    file_format: str = "csv",
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    station_ids: Optional[List[str]] = None,
    kabupaten: Optional[str] = None,
) -> Tuple[bytes, str, str]:
    """
    Exports SPI data in wide format for all or selected stations to CSV or XLSX.
    Fixes station_id case-sensitivity mismatch between Parquet columns (UPPERCASE)
    and station_metadata.parquet (lowercase).
    """
    spi_df = get_cached_spi_df(period_type, timescale)
    meta_df = get_station_metadata_df()

    date_mask = pd.Series(True, index=spi_df.index)
    if start_date:
        eff_start = f"{start_date[:7]}-01" if ("BULAN" in period_type.upper() and len(start_date) >= 7) else start_date
        date_mask &= (spi_df.index >= eff_start)
    if end_date:
        date_mask &= (spi_df.index <= end_date)

    filtered_df = spi_df[date_mask].sort_index(ascending=True)
    if filtered_df.empty:
        raise ValueError(
            f"Tidak ada data SPI {period_type.upper()} ({timescale.upper()}) pada rentang tanggal yang dipilih."
        )

    # Case-insensitive column map: UPPERCASE station_id -> actual Parquet column name
    col_upper_map = {str(c).strip().upper(): c for c in filtered_df.columns}

    target_meta = _resolve_target_stations_for_export(meta_df, station_ids=station_ids, kabupaten=kabupaten)
    if not target_meta:
        raise ValueError("Tidak ada pos pengamatan yang cocok dengan filter wilayah/stasiun yang dipilih.")

    header = ["Tanggal"] + [f"{m['station_id']} - {m['station_name']}" for m in target_meta]

    rows_data = []
    non_null_cells = 0
    for dt_str, r_series in filtered_df.iterrows():
        row: List[Any] = [dt_str]
        for m in target_meta:
            actual_col = col_upper_map.get(m["station_id"])
            if actual_col is not None and actual_col in r_series.index:
                val = r_series[actual_col]
                if pd.notnull(val):
                    row.append(round(float(val), 2))
                    non_null_cells += 1
                else:
                    row.append("—")
            else:
                row.append("—")
        rows_data.append(row)

    if non_null_cells == 0:
        raise ValueError(
            f"Tidak ditemukan nilai SPI {period_type.upper()} ({timescale.upper()}) untuk pos dan rentang tanggal yang dipilih."
        )

    fmt = (file_format or "csv").lower().strip()
    timestamp_str = datetime.now().strftime("%Y%m%d_%H%M")
    filename = f"dss_pik_spi_{period_type.lower()}_{timescale.lower()}_{timestamp_str}.{fmt}"

    if fmt == "xlsx":
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = f"SPI_{period_type.upper()}_{timescale.upper()}"[:31]

        from backend.config import INSTITUTION_NAME
        ws.append([f"DATA SPI {period_type.upper()} ({timescale.upper()}) — DSS-PIK {INSTITUTION_NAME.upper()}"])
        ws.append([f"Rentang: {filtered_df.index.min()} s.d. {filtered_df.index.max()} | Baris: {len(rows_data)} | Pos: {len(target_meta)} | Diekspor: {datetime.now().strftime('%Y-%m-%d %H:%M:%S WIB')}"])
        ws.append([])
        ws.append(header)

        header_fill = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
        header_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
        for col_idx in range(1, len(header) + 1):
            cell = ws.cell(row=4, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")

        for r in rows_data:
            ws.append(r)

        _autosize_worksheet(ws, header_row=4)
        output = io.BytesIO()
        wb.save(output)
        return output.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename
    else:
        output_str = io.StringIO()
        writer = csv.writer(output_str)
        writer.writerow(header)
        for r in rows_data:
            writer.writerow(r)
        return output_str.getvalue().encode("utf-8-sig"), "text/csv; charset=utf-8", filename


def export_probability_data(
    period_id: str = "2026-10-das3",
    file_format: str = "csv",
    station_ids: Optional[List[str]] = None,
    parameters: Optional[List[str]] = None,
    issue_date: Optional[str] = None,
    resolution: Optional[str] = None,
    kabupaten: Optional[str] = None,
) -> Tuple[bytes, str, str]:
    """
    Exports forecast probability data across stations to CSV or XLSX.
    Supports `period_id='ALL'` to export all target periods stored inside a chosen `issue_date` vintage.
    """
    pid_norm = str(period_id or "").strip()
    is_all_periods = pid_norm.upper() == "ALL" or not pid_norm
    res_up = str(resolution or ("DASARIAN" if "-das" in pid_norm.lower() else "BULANAN")).strip().upper()
    if res_up not in ("DASARIAN", "BULANAN"):
        res_up = "DASARIAN"

    items: List[Dict[str, Any]] = []
    eff_issue = str(issue_date or "").strip() or None

    if is_all_periods:
        catalog = get_probability_vintage_catalog(resolution=res_up).get(res_up, [])
        if not catalog:
            raise ValueError(f"Tidak ada data probabilitas ECMWF {res_up} yang tersedia untuk diekspor.")
        target_v = next((v for v in catalog if v["issue_date"] == eff_issue), None) if eff_issue else catalog[0]
        if not target_v or not target_v.get("target_periods"):
            raise ValueError(f"Tidak ditemukan periode target probabilitas {res_up} untuk vintage {eff_issue or 'terbaru'}.")
        eff_issue = target_v["issue_date"]
        for tp in target_v["target_periods"]:
            prob_res = get_probability_data(period_id=tp["period_id"], issue_date=eff_issue, page=1, page_size=100)
            items.extend(prob_res["data"])
        period_slug = "semua_periode"
    else:
        prob_res = get_probability_data(period_id=pid_norm, issue_date=eff_issue, page=1, page_size=100)
        items = list(prob_res["data"])
        res_up = prob_res["meta"]["resolution"]
        eff_issue = prob_res["meta"].get("active_vintage_issue") or eff_issue
        period_slug = pid_norm

    sid_filter = {s.strip().upper() for s in (station_ids or []) if s.strip()}
    if sid_filter:
        items = [it for it in items if str(it["station_id"]).strip().upper() in sid_filter]
    kab_filter = str(kabupaten or "").strip().lower()
    if kab_filter and kab_filter not in ("all", "semua"):
        items = [it for it in items if kab_filter in str(it.get("kabupaten") or "").lower()]

    if res_up == "DASARIAN":
        has_any_val = any(
            it.get("prob_below20") is not None
            or it.get("prob_above150") is not None
            or it.get("prob_above200") is not None
            or it.get("prob_above300") is not None
            for it in items
        )
        header = [
            "Periode Target", "ID Stasiun", "Nama Stasiun", "Kabupaten/Kota", "Jenis",
            "Vintage (Issue Date)", "pb20 (<20mm) [%]", "pa150 (>150mm) [%]",
            "pa200 (>200mm) [%]", "pa300 (>300mm) [%]", "Sumber",
        ]
    else:
        has_any_val = any(
            it.get("prob_month_above300") is not None
            or it.get("prob_month_above400") is not None
            or it.get("prob_month_above500") is not None
            for it in items
        )
        header = [
            "Periode Target", "ID Stasiun", "Nama Stasiun", "Kabupaten/Kota", "Jenis",
            "Vintage (Issue Date)", "Bulanan >300mm [%]", "Bulanan >400mm [%]",
            "Bulanan >500mm [%]", "Sumber",
        ]

    if not items or not has_any_val:
        raise ValueError(
            "Tidak ada data probabilitas ECMWF yang tersedia untuk kombinasi vintage, periode target, dan filter yang dipilih."
        )

    rows_data = []
    for it in items:
        if res_up == "DASARIAN":
            row = [
                it["period_id"], it["station_id"], it["station_name"], it["kabupaten"],
                "ARG" if it.get("is_arg") else "Manual", it["forecast_issue"],
                round(float(it["prob_below20"]), 1) if it.get("prob_below20") is not None else "—",
                round(float(it["prob_above150"]), 1) if it.get("prob_above150") is not None else "—",
                round(float(it["prob_above200"]), 1) if it.get("prob_above200") is not None else "—",
                round(float(it["prob_above300"]), 1) if it.get("prob_above300") is not None else "—",
                it["source"],
            ]
        else:
            row = [
                it["period_id"], it["station_id"], it["station_name"], it["kabupaten"],
                "ARG" if it.get("is_arg") else "Manual", it["forecast_issue"],
                round(float(it["prob_month_above300"]), 1) if it.get("prob_month_above300") is not None else "—",
                round(float(it["prob_month_above400"]), 1) if it.get("prob_month_above400") is not None else "—",
                round(float(it["prob_month_above500"]), 1) if it.get("prob_month_above500") is not None else "—",
                it["source"],
            ]
        rows_data.append(row)

    fmt = (file_format or "csv").lower().strip()
    timestamp_str = datetime.now().strftime("%Y%m%d_%H%M")
    filename = f"dss_pik_probabilitas_{res_up.lower()}_{period_slug}_ver_{eff_issue or 'latest'}_{timestamp_str}.{fmt}"

    if fmt == "xlsx":
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = f"Probabilitas_{res_up}"[:31]

        from backend.config import INSTITUTION_NAME
        ws.append([f"DATA PROBABILITAS PRAKIRAAN ECMWF ({res_up}) — DSS-PIK {INSTITUTION_NAME.upper()}"])
        ws.append([f"Vintage: {eff_issue or '-'} | Periode: {period_slug} | Baris: {len(rows_data)} | Diekspor: {datetime.now().strftime('%Y-%m-%d %H:%M:%S WIB')}"])
        ws.append([])
        ws.append(header)

        header_fill = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
        header_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
        for col_idx in range(1, len(header) + 1):
            cell = ws.cell(row=4, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")

        for r in rows_data:
            ws.append(r)

        _autosize_worksheet(ws, header_row=4)
        output = io.BytesIO()
        wb.save(output)
        return output.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename
    else:
        output_str = io.StringIO()
        writer = csv.writer(output_str)
        writer.writerow(header)
        for r in rows_data:
            writer.writerow(r)
        return output_str.getvalue().encode("utf-8-sig"), "text/csv; charset=utf-8", filename


def get_probability_vintage_catalog(
    resolution: Optional[str] = None,
) -> Dict[str, List[Dict[str, Any]]]:
    """
    Returns cascading Vintage (issue_date DESC) -> Target Periods (chronological ASC)
    from `cews_forecast_snapshot` grouped cleanly per forecast_resolution ('DASARIAN' | 'BULANAN').
    """
    months_id = [
        "Januari", "Februari", "Maret", "April", "Mei", "Juni",
        "Juli", "Agustus", "September", "Oktober", "November", "Desember",
    ]
    short_m = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"]

    def _fmt_issue(iss: str) -> str:
        try:
            dt = date.fromisoformat(str(iss)[:10])
            return f"{dt.day:02d} {short_m[dt.month - 1]} {dt.year}"
        except Exception:
            return str(iss)

    res_filter = str(resolution or "").strip().upper() or None
    by_res: Dict[str, Dict[str, Dict[str, Any]]] = {"DASARIAN": {}, "BULANAN": {}}

    with get_db() as conn:
        with conn.cursor() as cur:
            sql = """
                SELECT forecast_resolution,
                       DATE_FORMAT(issue_date, '%%Y-%%m-%%d') AS issue_date,
                       target_year, target_month, target_dasarian,
                       COUNT(DISTINCT station_id) AS stations_count
                FROM cews_forecast_snapshot
            """
            params: List[Any] = []
            if res_filter in ("DASARIAN", "BULANAN"):
                sql += " WHERE forecast_resolution = %s"
                params.append(res_filter)
            sql += """
                GROUP BY forecast_resolution, issue_date, target_year, target_month, target_dasarian
                ORDER BY issue_date DESC, target_year ASC, target_month ASC, target_dasarian ASC
            """
            cur.execute(sql, tuple(params))
            for r in cur.fetchall():
                rk = str(r["forecast_resolution"]).upper()
                if rk not in by_res:
                    continue
                iss = str(r["issue_date"])
                yr = int(r["target_year"])
                mo = int(r["target_month"])
                das = int(r["target_dasarian"])
                stns = int(r["stations_count"] or 0)
                if rk == "DASARIAN":
                    pid = f"{yr}-{mo:02d}-das{das}"
                    das_roman = "I" if das == 1 else ("II" if das == 2 else "III")
                    label = f"Dasarian {das_roman} {months_id[mo - 1]} {yr}"
                else:
                    pid = f"{yr}-{mo:02d}"
                    label = f"{months_id[mo - 1]} {yr}"

                v_entry = by_res[rk].setdefault(iss, {
                    "issue_date": iss,
                    "issue_label": _fmt_issue(iss),
                    "resolution": rk,
                    "stations_count": 0,
                    "periods_count": 0,
                    "target_periods": [],
                })
                if not any(tp["period_id"] == pid for tp in v_entry["target_periods"]):
                    v_entry["target_periods"].append({
                        "period_id": pid,
                        "label": label,
                        "year": yr,
                        "month": mo,
                        "dasarian": das if rk == "DASARIAN" else 0,
                        "stations_count": stns,
                    })
                v_entry["stations_count"] = max(v_entry["stations_count"], stns)

    out: Dict[str, List[Dict[str, Any]]] = {"DASARIAN": [], "BULANAN": []}
    for rk in ("DASARIAN", "BULANAN"):
        v_sorted = sorted(by_res[rk].values(), key=lambda x: x["issue_date"], reverse=True)
        for v in v_sorted:
            v["periods_count"] = len(v["target_periods"])
        out[rk] = v_sorted
    return out


def get_probability_periods_list() -> Dict[str, Any]:
    """
    Returns available distinct target forecast periods from cews_forecast_snapshot,
    categorized by DASARIAN and BULANAN, with available vintages AND cascading vintage_catalog.
    """
    months_id = [
        "Januari", "Februari", "Maret", "April", "Mei", "Juni",
        "Juli", "Agustus", "September", "Oktober", "November", "Desember"
    ]
    dasarian_periods = []
    bulanan_periods = []

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT forecast_resolution, target_year, target_month, target_dasarian, 
                       GROUP_CONCAT(DISTINCT DATE_FORMAT(issue_date, '%Y-%m-%d') ORDER BY issue_date DESC) as vintages,
                       COUNT(*) as record_count
                FROM cews_forecast_snapshot
                GROUP BY forecast_resolution, target_year, target_month, target_dasarian
                ORDER BY target_year DESC, target_month DESC, target_dasarian DESC
            """)
            rows = cur.fetchall()
            for r in rows:
                res = str(r["forecast_resolution"]).upper()
                yr = int(r["target_year"])
                mo = int(r["target_month"])
                das = int(r["target_dasarian"])
                v_list = str(r["vintages"]).split(",") if r["vintages"] else []

                if res == "DASARIAN":
                    pid = f"{yr}-{mo:02d}-das{das}"
                    das_roman = "I" if das == 1 else ("II" if das == 2 else "III")
                    label = f"Dasarian {das_roman} {months_id[mo - 1]} {yr}"
                    dasarian_periods.append({
                        "period_id": pid,
                        "label": label,
                        "resolution": "DASARIAN",
                        "year": yr,
                        "month": mo,
                        "dasarian": das,
                        "available_vintages": v_list,
                        "latest_vintage": v_list[0] if v_list else None,
                        "record_count": r["record_count"],
                    })
                else:
                    pid = f"{yr}-{mo:02d}"
                    label = f"{months_id[mo - 1]} {yr}"
                    bulanan_periods.append({
                        "period_id": pid,
                        "label": label,
                        "resolution": "BULANAN",
                        "year": yr,
                        "month": mo,
                        "available_vintages": v_list,
                        "latest_vintage": v_list[0] if v_list else None,
                        "record_count": r["record_count"],
                    })

    return {
        "status": "success",
        "dasarian": dasarian_periods,
        "bulanan": bulanan_periods,
        "all": dasarian_periods + bulanan_periods,
        "vintage_catalog": get_probability_vintage_catalog(),
    }


def get_export_preview_summary(
    dataset: str,
    resolution: Optional[str] = None,
    timescale: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    period_id: Optional[str] = None,
    issue_date: Optional[str] = None,
    station_ids: Optional[List[str]] = None,
    kabupaten: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Lightweight pre-download count & readiness check for Pusat Unduh Data so users
    always see exact matching row & station counts before clicking Unduh.
    """
    from backend.ecmwf_forecast_service import get_deterministic_vintage_catalog

    ds = str(dataset or "").strip().upper()
    meta_df = get_station_metadata_df()
    target_meta = _resolve_target_stations_for_export(meta_df, station_ids=station_ids, kabupaten=kabupaten)
    target_sids = [m["station_id"] for m in target_meta]

    if not target_sids:
        return {"ready": False, "row_count": 0, "station_count": 0, "range_label": "-", "message": "Tidak ada pos cocok dengan filter."}

    if ds == "RAINFALL":
        res_mode = str(resolution or "HARIAN").strip().upper()
        where_parts = ["(obs_status IS NULL OR UPPER(obs_status) != 'VOID')"]
        params: List[Any] = []
        if start_date:
            where_parts.append("observation_date >= %s")
            params.append(start_date)
        if end_date:
            where_parts.append("observation_date <= %s")
            params.append(end_date)
        if station_ids or (kabupaten and str(kabupaten).strip().upper() not in ("", "ALL", "SEMUA")):
            ph = ",".join(["%s"] * len(target_sids))
            where_parts.append(f"UPPER(station_id) IN ({ph})")
            params.extend(target_sids)
        where_sql = "WHERE " + " AND ".join(where_parts)

        with get_db() as conn:
            with conn.cursor() as cur:
                if res_mode == "HARIAN":
                    cur.execute(
                        f"""
                        SELECT COUNT(DISTINCT observation_date) AS rows_cnt,
                               COUNT(DISTINCT station_id) AS stn_cnt,
                               MIN(observation_date) AS min_d,
                               MAX(observation_date) AS max_d
                        FROM cews_rainfall_daily
                        {where_sql}
                        """,
                        tuple(params),
                    )
                elif res_mode == "DASARIAN":
                    cur.execute(
                        f"""
                        SELECT COUNT(DISTINCT CONCAT(year, '-', LPAD(month,2,'0'), '-', IF(day<=10,1,IF(day<=20,2,3)), '|', UPPER(station_id))) AS rows_cnt,
                               COUNT(DISTINCT station_id) AS stn_cnt,
                               MIN(observation_date) AS min_d,
                               MAX(observation_date) AS max_d
                        FROM cews_rainfall_daily
                        {where_sql}
                        """,
                        tuple(params),
                    )
                else:
                    cur.execute(
                        f"""
                        SELECT COUNT(DISTINCT CONCAT(year, '-', LPAD(month,2,'0'), '|', UPPER(station_id))) AS rows_cnt,
                               COUNT(DISTINCT station_id) AS stn_cnt,
                               MIN(observation_date) AS min_d,
                               MAX(observation_date) AS max_d
                        FROM cews_rainfall_daily
                        {where_sql}
                        """,
                        tuple(params),
                    )
                r = cur.fetchone() or {}
        row_cnt = int(r.get("rows_cnt") or 0)
        stn_cnt = int(r.get("stn_cnt") or 0)
        min_d = r["min_d"].strftime("%Y-%m-%d") if hasattr(r.get("min_d"), "strftime") else (str(r.get("min_d")) if r.get("min_d") else None)
        max_d = r["max_d"].strftime("%Y-%m-%d") if hasattr(r.get("max_d"), "strftime") else (str(r.get("max_d")) if r.get("max_d") else None)
        return {
            "ready": row_cnt > 0,
            "row_count": row_cnt,
            "station_count": stn_cnt,
            "range_label": f"{min_d} s/d {max_d}" if (min_d and max_d) else "-",
            "message": None if row_cnt > 0 else "Tidak ada data curah hujan pada rentang & filter yang dipilih.",
        }

    if ds == "SPI":
        pt = str(resolution or "DASARIAN").strip().upper()
        ts = str(timescale or "30D").strip().upper()
        try:
            spi_df = get_cached_spi_df(pt, ts)
        except Exception:
            return {"ready": False, "row_count": 0, "station_count": 0, "range_label": "-", "message": f"Dataset SPI {pt} {ts} belum tersedia."}
        mask = pd.Series(True, index=spi_df.index)
        if start_date:
            eff_start = f"{start_date[:7]}-01" if ("BULAN" in pt and len(start_date) >= 7) else start_date
            mask &= (spi_df.index >= eff_start)
        if end_date:
            mask &= (spi_df.index <= end_date)
        sub = spi_df[mask]
        col_upper_map = {str(c).strip().upper(): c for c in sub.columns}
        matched_cols = [col_upper_map[s] for s in target_sids if s in col_upper_map]
        if sub.empty or not matched_cols:
            return {"ready": False, "row_count": 0, "station_count": 0, "range_label": "-", "message": "Tidak ada baris SPI yang cocok dengan filter."}
        non_empty_stns = int(sum(1 for c in matched_cols if sub[c].notna().any()))
        row_cnt = int(len(sub)) if non_empty_stns > 0 else 0
        return {
            "ready": row_cnt > 0,
            "row_count": row_cnt,
            "station_count": non_empty_stns,
            "range_label": f"{sub.index.min()} s/d {sub.index.max()}",
            "message": None if row_cnt > 0 else "Seluruh pos terpilih tidak memiliki nilai SPI pada rentang ini.",
        }

    if ds in ("PROBABILITY", "PROBABILITAS", "DETERMINISTIC", "DETERMINISTIK"):
        is_det = ds in ("DETERMINISTIC", "DETERMINISTIK")
        res_up = str(resolution or "DASARIAN").strip().upper()
        cat = (
            get_deterministic_vintage_catalog(resolution=res_up).get(res_up, [])
            if is_det
            else get_probability_vintage_catalog(resolution=res_up).get(res_up, [])
        )
        target_v = next((v for v in cat if v["issue_date"] == str(issue_date or "").strip()), None) if issue_date else (cat[0] if cat else None)
        if not target_v:
            return {"ready": False, "row_count": 0, "station_count": 0, "range_label": "-", "message": "Vintage prakiraan belum tersedia."}
        tps = target_v.get("target_periods") or []
        pid_norm = str(period_id or "ALL").strip()
        if pid_norm.upper() == "ALL" or not pid_norm:
            selected_tps = tps
            range_lbl = f"Vintage {target_v['issue_label']} ({len(selected_tps)} periode target)"
        else:
            selected_tps = [tp for tp in tps if tp["period_id"] == pid_norm]
            range_lbl = f"Vintage {target_v['issue_label']} • {selected_tps[0]['label']}" if selected_tps else "-"
        if not selected_tps:
            return {"ready": False, "row_count": 0, "station_count": 0, "range_label": "-", "message": "Periode target tidak ditemukan pada vintage terpilih."}
        row_cnt = len(selected_tps) * len(target_sids)
        return {
            "ready": row_cnt > 0,
            "row_count": row_cnt,
            "station_count": len(target_sids),
            "range_label": range_lbl,
            "message": None,
        }

    raise ValueError(f"Kategori dataset tidak dikenal: '{dataset}'")


def _get_current_year_wib() -> int:
    """Return current calendar year in Asia/Jakarta (WIB), safely falling back to UTC+7 without tzdata."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Asia/Jakarta")).year
    except Exception:
        return datetime.now(timezone(timedelta(hours=7))).year


def get_export_availability_metadata() -> Dict[str, Any]:
    """
    Returns live actual data availability across all 4 operational datasets
    (Rainfall, SPI, ECMWF Probability, ECMWF Deterministic) directly from
    MariaDB and canonical Parquet files. Zero hardcoded dates or fake periods.
    """
    from backend.ecmwf_forecast_service import (
        get_deterministic_periods_list,
        get_deterministic_vintages,
        get_deterministic_vintage_catalog,
    )
    from backend.config import ARG_STATION_IDS

    # 1. Rainfall (cews_rainfall_daily, excluding VOID)
    rainfall_meta: Dict[str, Any] = {
        "available": False,
        "min_date": None,
        "max_date": None,
        "manual_max_date": None,
        "stations_with_data": 0,
        "total_records": 0,
    }
    try:
        arg_ph = ",".join(["%s"] * len(ARG_STATION_IDS))
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT
                        MIN(observation_date) AS min_date,
                        MAX(observation_date) AS max_date,
                        COUNT(DISTINCT station_id) AS stations_with_data,
                        COUNT(*) AS total_records
                    FROM cews_rainfall_daily
                    WHERE obs_status IS NULL OR UPPER(obs_status) != 'VOID'
                """)
                rr = cur.fetchone()
                cur.execute(
                    f"""
                    SELECT MAX(observation_date) AS manual_max_date
                    FROM cews_rainfall_daily
                    WHERE (obs_status IS NULL OR UPPER(obs_status) != 'VOID')
                      AND UPPER(station_id) NOT IN ({arg_ph})
                    """,
                    tuple(ARG_STATION_IDS),
                )
                mm_row = cur.fetchone() or {}
                m_max = mm_row.get("manual_max_date")
                m_max_str = m_max.strftime("%Y-%m-%d") if hasattr(m_max, "strftime") else (str(m_max) if m_max else None)
                if rr and rr["total_records"] and int(rr["total_records"]) > 0:
                    rainfall_meta = {
                        "available": True,
                        "min_date": rr["min_date"].strftime("%Y-%m-%d") if hasattr(rr["min_date"], "strftime") else str(rr["min_date"]),
                        "max_date": rr["max_date"].strftime("%Y-%m-%d") if hasattr(rr["max_date"], "strftime") else str(rr["max_date"]),
                        "manual_max_date": m_max_str,
                        "stations_with_data": int(rr["stations_with_data"] or 0),
                        "total_records": int(rr["total_records"] or 0),
                    }
    except Exception as exc:
        rainfall_meta["error"] = str(exc)

    # 2. SPI (Parquet canonical series by resolution & timescale: DASARIAN, DAILY, BULANAN)
    spi_matrix: Dict[str, Dict[str, Any]] = {}
    for pt in ("DASARIAN", "DAILY", "BULANAN"):
        for ts in ("30D", "90D"):
            key = f"{pt}_{ts}"
            try:
                df = get_cached_spi_df(pt, ts)
                if df is not None and not df.empty:
                    idx_vals = df["date"] if "date" in df.columns else df.index
                    valid_dates = pd.to_datetime(idx_vals, errors="coerce").dropna()
                    stn_cols = [c for c in df.columns if c not in ("date", "period_id", "year", "month", "day", "dasarian")]
                    stations_with_data = int(sum(1 for c in stn_cols if df[c].notna().any()))
                    spi_matrix[key] = {
                        "period_type": pt,
                        "timescale": ts,
                        "available": len(valid_dates) > 0 and stations_with_data > 0,
                        "min_date": valid_dates.min().strftime("%Y-%m-%d") if len(valid_dates) > 0 else None,
                        "max_date": valid_dates.max().strftime("%Y-%m-%d") if len(valid_dates) > 0 else None,
                        "stations_with_data": stations_with_data,
                        "total_rows": int(len(df)),
                    }
                else:
                    spi_matrix[key] = {
                        "period_type": pt,
                        "timescale": ts,
                        "available": False,
                        "min_date": None,
                        "max_date": None,
                        "stations_with_data": 0,
                        "total_rows": 0,
                    }
            except Exception:
                spi_matrix[key] = {
                    "period_type": pt,
                    "timescale": ts,
                    "available": False,
                    "min_date": None,
                    "max_date": None,
                    "stations_with_data": 0,
                    "total_rows": 0,
                }

    # 3. ECMWF Probability (cews_forecast_snapshot)
    prob_periods = get_probability_periods_list()
    prob_catalog = prob_periods.get("vintage_catalog") or get_probability_vintage_catalog()
    prob_vintages_by_res: Dict[str, List[Dict[str, Any]]] = {"DASARIAN": [], "BULANAN": []}
    for rk in ("DASARIAN", "BULANAN"):
        prob_vintages_by_res[rk] = [
            {
                "issue_date": v["issue_date"],
                "issue_label": v["issue_label"],
                "stations_count": v["stations_count"],
                "periods_count": v["periods_count"],
            }
            for v in prob_catalog.get(rk, [])
        ]

    # 4. ECMWF Deterministic (cews_forecast_deterministic_snapshot, active is_voided = 0 only)
    det_periods = get_deterministic_periods_list()
    det_catalog = det_periods.get("vintage_catalog") or get_deterministic_vintage_catalog()
    det_vintages_das = get_deterministic_vintages(resolution="DASARIAN", include_voided=False).get("vintages", [])
    det_vintages_bul = get_deterministic_vintages(resolution="BULANAN", include_voided=False).get("vintages", [])

    det_period_vintages: Dict[str, List[str]] = {}
    for rk in ("DASARIAN", "BULANAN"):
        for v in det_catalog.get(rk, []):
            for tp in v.get("target_periods", []):
                det_period_vintages.setdefault(f"{rk}:{tp['period_id']}", []).append(v["issue_date"])

    for p in det_periods.get("dasarian", []):
        p["available_vintages"] = det_period_vintages.get(f"DASARIAN:{p['period_id']}", [])
    for p in det_periods.get("bulanan", []):
        p["available_vintages"] = det_period_vintages.get(f"BULANAN:{p['period_id']}", [])

    # Canonical Kabupaten/Kota list from station metadata
    meta_df = get_station_metadata_df()
    kab_col = "kabupaten" if "kabupaten" in meta_df.columns else "regency"
    kabupaten_list = sorted(
        {str(v).strip() for v in meta_df[kab_col].dropna().tolist() if str(v).strip()}
    ) if kab_col in meta_df.columns else []

    # Dynamic WIB current-year availability (Sprint 3.5 / 3.5.1 hardened)
    current_year_wib = _get_current_year_wib()

    max_db_year = current_year_wib
    min_db_year = 1981
    if rainfall_meta.get("max_date"):
        try:
            max_db_year = max(max_db_year, int(str(rainfall_meta["max_date"])[:4]))
        except ValueError:
            pass
    if rainfall_meta.get("min_date"):
        try:
            min_db_year = min(min_db_year, int(str(rainfall_meta["min_date"])[:4]))
        except ValueError:
            pass
    available_years = list(range(max_db_year, min_db_year - 1, -1))
    rainfall_meta["available_years"] = available_years
    rainfall_meta["current_year_wib"] = current_year_wib

    return {
        "current_year_wib": current_year_wib,
        "available_years": available_years,
        "rainfall": rainfall_meta,
        "spi": spi_matrix,
        "kabupaten_list": kabupaten_list,
        "ecmwf": {
            "probability": {
                "DASARIAN": {
                    "available": len(prob_catalog.get("DASARIAN", [])) > 0,
                    "periods": prob_periods.get("dasarian", []),
                    "vintages": prob_vintages_by_res["DASARIAN"],
                    "vintage_catalog": prob_catalog.get("DASARIAN", []),
                },
                "BULANAN": {
                    "available": len(prob_catalog.get("BULANAN", [])) > 0,
                    "periods": prob_periods.get("bulanan", []),
                    "vintages": prob_vintages_by_res["BULANAN"],
                    "vintage_catalog": prob_catalog.get("BULANAN", []),
                },
            },
            "deterministic": {
                "DASARIAN": {
                    "available": len(det_catalog.get("DASARIAN", [])) > 0,
                    "periods": det_periods.get("dasarian", []),
                    "vintages": det_vintages_das,
                    "vintage_catalog": det_catalog.get("DASARIAN", []),
                },
                "BULANAN": {
                    "available": len(det_catalog.get("BULANAN", [])) > 0,
                    "periods": det_periods.get("bulanan", []),
                    "vintages": det_vintages_bul,
                    "vintage_catalog": det_catalog.get("BULANAN", []),
                },
            },
        },
    }
