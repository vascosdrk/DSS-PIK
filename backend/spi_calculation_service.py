"""
backend/spi_calculation_service.py
Service layer and execution orchestrator for Manual SPI Generator in DSS-PIK.
Handles staging, worker dispatching via Joblib, atomic Parquet commit,
and system-wide cache invalidation.
Decision Support System Peringatan Iklim Kepulauan Riau (DSS-PIK)
"""

import os
import shutil
import uuid
from datetime import datetime, date
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple

import pandas as pd
import numpy as np
from joblib import Parallel, delayed

from backend.database import get_db
from backend.rainfall_normalization import (
    build_station_numeric_series,
    build_station_spi_series,
    evaluate_output_date_range_compliance,
)
from backend.spi_distribution_registry import (
    get_station_scale_distribution,
    get_available_distributions_summary,
    DIST_PRETTY_NAME
)
from backend.spi_calculation_worker import (
    calculate_station_spi_worker,
    RESOLUTION_CONFIG,
    normalize_spi_timescale,
    format_spi_scale_label,
)
from backend.spi_forecast_stitcher import (
    aggregate_stitched_dasarian_to_monthly,
    build_station_dasarian_obs_series,
    format_dekad_label_short,
    format_month_label_short,
    get_available_dasarian_forecast_vintages,
    load_station_dasarian_forecast_series,
    stitch_obs_and_forecast_dasarian,
    write_spi_provenance,
)
from config.paths import (
    PATH_STATION_METADATA,
    PATH_SPI_PARQUET_DASARIAN_30D,
    PATH_SPI_PARQUET_DASARIAN_90D,
    SPI_RAW_DIR
)

# In-memory staging for generated sessions before commit
_GENERATOR_SESSIONS: Dict[str, Dict[str, Any]] = {}

# 5 ARG Stations strictly exempt from SPI fitting (canonical 5 ARG in Kepri — single source of truth)
from backend.config import ARG_STATION_IDS


def get_generator_readiness_options() -> Dict[str, Any]:
    """Returns available options, scales, and station counts for the SPI Generator modal."""
    # Query rainfall date range from MariaDB
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT MIN(observation_date) as min_date, MAX(observation_date) as max_date,
                       COUNT(DISTINCT station_id) as total_stations_reporting
                FROM cews_rainfall_daily
            """)
            rf_summary = cur.fetchone()
            
            cur.execute("""
                SELECT station_id, station_name, kabupaten
                FROM stations
                ORDER BY kabupaten, station_name
            """)
            stations = cur.fetchall()

    min_date_str = rf_summary["min_date"].strftime("%Y-%m-%d") if rf_summary and rf_summary["min_date"] else "-"
    max_date_str = rf_summary["max_date"].strftime("%Y-%m-%d") if rf_summary and rf_summary["max_date"] else "-"

    stn_list = []
    for s in stations:
        sid = s["station_id"].strip().upper()
        is_arg = sid in ARG_STATION_IDS or sid.endswith("B")
        stn_list.append({
            "station_id": sid,
            "station_name": s["station_name"],
            "kabupaten": s["kabupaten"],
            "is_arg": is_arg,
            "eligible_for_spi": not is_arg
        })

    # Detect latest complete observed dekad and available ECMWF dasarian forecast vintages
    obs_last_complete_dekad = None
    if rf_summary and rf_summary.get("max_date"):
        max_dt = pd.Timestamp(rf_summary["max_date"])
        from calendar import monthrange
        last_dom = monthrange(max_dt.year, max_dt.month)[1]
        if max_dt.day >= last_dom:
            obs_last_complete_dekad = f"{max_dt.year:04d}-{max_dt.month:02d}-21"
        elif max_dt.day >= 20:
            obs_last_complete_dekad = f"{max_dt.year:04d}-{max_dt.month:02d}-11"
        elif max_dt.day >= 10:
            obs_last_complete_dekad = f"{max_dt.year:04d}-{max_dt.month:02d}-01"
        else:
            prev_m = max_dt.month - 1 if max_dt.month > 1 else 12
            prev_y = max_dt.year if max_dt.month > 1 else max_dt.year - 1
            obs_last_complete_dekad = f"{prev_y:04d}-{prev_m:02d}-21"

    fc_vintages = get_available_dasarian_forecast_vintages()
    default_vintage = fc_vintages[0]["issue_date"] if fc_vintages else None
    preview_fc_dekads = []
    if fc_vintages:
        for anchor in fc_vintages[0]["target_dekads"]:
            if not obs_last_complete_dekad or anchor > obs_last_complete_dekad:
                preview_fc_dekads.append(anchor)

    return {
        "rainfall_data_range": {
            "start_date": min_date_str,
            "end_date": max_date_str,
            "stations_reporting": rf_summary["total_stations_reporting"] if rf_summary else 0
        },
        "forecast_augmentation": {
            "has_dasarian_forecast": len(fc_vintages) > 0,
            "default_include_forecast": len(preview_fc_dekads) > 0,
            "obs_last_complete_dekad": obs_last_complete_dekad,
            "obs_last_complete_dekad_label": format_dekad_label_short(obs_last_complete_dekad) if obs_last_complete_dekad else "-",
            "default_vintage_date": default_vintage,
            "available_vintages": fc_vintages,
            "preview_forecast_dekads": preview_fc_dekads,
            "preview_forecast_labels": [format_dekad_label_short(d) for d in preview_fc_dekads],
        },
        "available_products": [
            {"resolution": "HARIAN", "label": "SPI Harian (30D — Rolling 30 Hari)", "timescale": 30, "scale_code": "30D", "accumulation_desc": "Rolling 30 hari kalender", "fit_freq": "D"},
            {"resolution": "HARIAN", "label": "SPI Harian (90D — Rolling 90 Hari)", "timescale": 90, "scale_code": "90D", "accumulation_desc": "Rolling 90 hari kalender", "fit_freq": "D"},
            {"resolution": "DASARIAN", "label": "3 Dasarian (30d)", "timescale": 30, "scale_code": "30D", "accumulation_desc": "Akumulasi 3 dasarian (~30 hari)", "fit_freq": "dekad"},
            {"resolution": "DASARIAN", "label": "9 Dasarian (90d)", "timescale": 90, "scale_code": "90D", "accumulation_desc": "Akumulasi 9 dasarian (~90 hari)", "fit_freq": "dekad"},
            {"resolution": "BULANAN", "label": "SPI-1 (1 Bulan / 30d)", "timescale": 30, "scale_code": "1M", "accumulation_desc": "Akumulasi 1 bulan kalender (3 dasarian lengkap)", "fit_freq": "monthly"},
            {"resolution": "BULANAN", "label": "SPI-3 (3 Bulan / 90d)", "timescale": 90, "scale_code": "3M", "accumulation_desc": "Akumulasi 3 bulan kalender berturut-turut", "fit_freq": "monthly"},
        ],
        "stations": stn_list
    }


def prepare_station_worker_inputs(
    station_daily_series: Dict[str, Dict[str, Any]],
    target_sids: List[str],
    resolution: str,
    timescale: int,
    include_forecast: bool = False,
    forecast_vintage_date: Optional[str] = None,
) -> Tuple[Dict[str, Dict[str, Any]], Optional[str], Dict[str, Any]]:
    """
    Prepares per-station input dicts for `calculate_station_spi_worker` and provenance metadata.
    - When `include_forecast=False` or `resolution == 'HARIAN'`: returns the exact daily series
      with `preaggregated_mode=None` (100% preserving existing pure observation SPI).
    - When `include_forecast=True` and `resolution in ('DASARIAN', 'BULANAN')`:
      aggregates observed daily rainfall -> complete BMKG dasarian totals (`01/11/21`),
      stitches with ECMWF `.mat` dasarian `ENSMEAN` forecasts (`> obs_cutoff_dekad`),
      and (for `BULANAN`) aggregates complete 3-dekad months (`das1+das2+das3`).
    """
    res_key = str(resolution).strip().upper()
    if not include_forecast or res_key not in ("DASARIAN", "BULANAN"):
        return (
            station_daily_series,
            None,
            {
                "resolution": res_key,
                "timescale": int(timescale),
                "mode": "OBS_ONLY",
                "include_forecast": False,
                "obs_cutoff_dekad": None,
                "forecast_vintage_date": None,
                "forecast_dekads_used": [],
                "forecast_months_used": [],
                "forecast_dates": [],
            },
        )

    fc_map, fc_meta = load_station_dasarian_forecast_series(
        target_sids=target_sids,
        vintage_date=forecast_vintage_date,
    )
    eff_vintage = fc_meta.get("vintage_date")

    worker_inputs: Dict[str, Dict[str, Any]] = {}
    all_obs_cutoffs: List[str] = []
    all_fc_dekads: set[str] = set()
    all_fc_months: set[str] = set()

    for sid in target_sids:
        daily_dict = station_daily_series.get(sid) or {"dates": [], "values": []}
        obs_das, obs_last = build_station_dasarian_obs_series(daily_dict, station_id=sid)
        if obs_last is not None:
            all_obs_cutoffs.append(obs_last.strftime("%Y-%m-%d"))

        stitched_das, prov_stn = stitch_obs_and_forecast_dasarian(
            obs_series=obs_das,
            forecast_series=fc_map.get(sid),
            obs_cutoff_dekad=obs_last,
            vintage_date=eff_vintage,
        )
        all_fc_dekads.update(prov_stn.get("forecast_dekads_used") or [])

        if res_key == "DASARIAN":
            worker_inputs[sid] = {
                "dates": [ts.strftime("%Y-%m-%d") for ts in stitched_das.index],
                "values": [None if pd.isna(v) else float(v) for v in stitched_das.values],
            }
        else:
            monthly_s, m_prov = aggregate_stitched_dasarian_to_monthly(
                stitched_das,
                forecast_dekads_used=prov_stn.get("forecast_dekads_used") or [],
            )
            all_fc_months.update(m_prov.get("forecast_months_used") or [])
            worker_inputs[sid] = {
                "dates": [ts.strftime("%Y-%m-%d") for ts in monthly_s.index],
                "values": [None if pd.isna(v) else float(v) for v in monthly_s.values],
            }

    obs_cutoff_overall = max(all_obs_cutoffs) if all_obs_cutoffs else None
    sorted_fc_dekads = sorted(all_fc_dekads)
    sorted_fc_months = sorted(all_fc_months)
    fc_dates = sorted_fc_dekads if res_key == "DASARIAN" else sorted_fc_months
    has_fc = len(fc_dates) > 0

    provenance = {
        "resolution": res_key,
        "timescale": int(timescale),
        "mode": "OBS_PLUS_FORECAST" if has_fc else "OBS_ONLY",
        "include_forecast": bool(include_forecast),
        "obs_cutoff_dekad": obs_cutoff_overall,
        "obs_cutoff_dekad_label": format_dekad_label_short(obs_cutoff_overall) if obs_cutoff_overall else None,
        "forecast_vintage_date": eff_vintage if has_fc else None,
        "forecast_dekads_used": sorted_fc_dekads,
        "forecast_dekad_labels": [format_dekad_label_short(d) for d in sorted_fc_dekads],
        "forecast_months_used": sorted_fc_months,
        "forecast_month_labels": [format_month_label_short(m) for m in sorted_fc_months],
        "forecast_dates": fc_dates,
    }
    pre_mode = "DEKAD" if res_key == "DASARIAN" else "MONTHLY"
    return worker_inputs, pre_mode, provenance


def prepare_spi_preview_summary(
    resolution: str,
    timescale: Any,
    selected_stations: Optional[List[str]] = None,
    output_start_date: Optional[str] = None,
    output_end_date: Optional[str] = None,
    include_forecast: bool = False,
    forecast_vintage_date: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Validates input stations, checks distribution registry availability,
    and returns a preview summary before operator triggers calculation.
    """
    res_key = resolution.strip().upper()
    ts = normalize_spi_timescale(res_key, timescale)
    scale_code = format_spi_scale_label(res_key, ts)

    # Load distribution registry for this resolution and scale
    dist_info = get_available_distributions_summary(
        resolution=RESOLUTION_CONFIG[res_key]["dist_file_key"],
        timescale=ts
    )
    dist_station_map = dist_info["station_map"]

    # Load master stations
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT station_id, station_name, kabupaten FROM stations ORDER BY kabupaten, station_name")
            all_stns = cur.fetchall()

    if selected_stations:
        req_set = set(str(s).strip().upper() for s in selected_stations)
        eval_stns = [s for s in all_stns if s["station_id"].strip().upper() in req_set]
    else:
        # Default: all 52 manual stations (excluding 5 ARG)
        eval_stns = [s for s in all_stns if s["station_id"].strip().upper() not in ARG_STATION_IDS]

    eligible_stations = []
    ineligible_stations = []

    for s in eval_stns:
        sid = s["station_id"].strip().upper()
        if sid in ARG_STATION_IDS:
            ineligible_stations.append({
                "station_id": sid,
                "station_name": s["station_name"],
                "kabupaten": s["kabupaten"],
                "reason": "Pos Automatic Rain Gauge (ARG) — dikecualikan dari perhitungan SPI."
            })
            continue

        if sid not in dist_station_map:
            ineligible_stations.append({
                "station_id": sid,
                "station_name": s["station_name"],
                "kabupaten": s["kabupaten"],
                "reason": f"Tidak ditemukan distribusi konsensus BestDist untuk skala {ts} di CSV referensi."
            })
            continue

        d = dist_station_map[sid]
        eligible_stations.append({
            "station_id": sid,
            "station_name": s["station_name"],
            "kabupaten": s["kabupaten"],
            "dist_code": d["dist_code"],
            "dist_name": d["dist_name"],
            "zom": d["zom"]
        })

    target_parquet = RESOLUTION_CONFIG[res_key]["output_parquet"][ts]

    # Build lightweight forecast-stitch preview when include_forecast=True on DASARIAN/BULANAN
    forecast_stitch_preview = {
        "include_forecast": bool(include_forecast) and res_key in ("DASARIAN", "BULANAN"),
        "mode": "OBS_ONLY",
        "obs_cutoff_dekad": None,
        "obs_cutoff_dekad_label": None,
        "forecast_vintage_date": None,
        "forecast_dekads_used": [],
        "forecast_dekad_labels": [],
        "forecast_months_used": [],
        "forecast_month_labels": [],
    }
    if include_forecast and res_key in ("DASARIAN", "BULANAN") and eligible_stations:
        elig_sids = [e["station_id"] for e in eligible_stations]
        with get_db() as conn:
            with conn.cursor() as cur:
                fmt = ",".join(["%s"] * len(elig_sids))
                cur.execute(
                    f"""
                    SELECT MAX(observation_date) AS max_obs_date
                    FROM cews_rainfall_daily
                    WHERE station_id IN ({fmt})
                      AND (obs_status IS NULL OR UPPER(obs_status) != 'VOID')
                      AND (rainfall_mm IS NOT NULL OR UPPER(COALESCE(obs_status, '')) IN ('TTU', 'OBSERVED_ZERO'))
                    """,
                    tuple(elig_sids),
                )
                max_row = cur.fetchone()
        obs_cut = None
        if max_row and max_row.get("max_obs_date"):
            mdt = pd.Timestamp(max_row["max_obs_date"])
            from calendar import monthrange
            ldom = monthrange(mdt.year, mdt.month)[1]
            if mdt.day >= ldom:
                obs_cut = f"{mdt.year:04d}-{mdt.month:02d}-21"
            elif mdt.day >= 20:
                obs_cut = f"{mdt.year:04d}-{mdt.month:02d}-11"
            elif mdt.day >= 10:
                obs_cut = f"{mdt.year:04d}-{mdt.month:02d}-01"
            else:
                pm = mdt.month - 1 if mdt.month > 1 else 12
                py = mdt.year if mdt.month > 1 else mdt.year - 1
                obs_cut = f"{py:04d}-{pm:02d}-21"

        _, fc_meta = load_station_dasarian_forecast_series(elig_sids, vintage_date=forecast_vintage_date)
        fc_dekads = [
            d for d in (fc_meta.get("target_dekads_available") or [])
            if not obs_cut or d > obs_cut
        ]
        # Determine which months have complete 3 dekads after stitching
        fc_months = []
        if res_key == "BULANAN" and fc_dekads:
            fc_set = set(fc_dekads)
            months_touched = sorted({d[:7] for d in fc_dekads})
            for ym in months_touched:
                d1, d2, d3 = f"{ym}-01", f"{ym}-11", f"{ym}-21"
                all_three = all((dx in fc_set) or (obs_cut is not None and dx <= obs_cut) for dx in (d1, d2, d3))
                if all_three:
                    fc_months.append(d1)

        forecast_stitch_preview = {
            "include_forecast": True,
            "mode": "OBS_PLUS_FORECAST" if (fc_dekads if res_key == "DASARIAN" else fc_months) else "OBS_ONLY",
            "obs_cutoff_dekad": obs_cut,
            "obs_cutoff_dekad_label": format_dekad_label_short(obs_cut) if obs_cut else None,
            "forecast_vintage_date": fc_meta.get("vintage_date"),
            "forecast_dekads_used": fc_dekads,
            "forecast_dekad_labels": [format_dekad_label_short(d) for d in fc_dekads],
            "forecast_months_used": fc_months,
            "forecast_month_labels": [format_month_label_short(m) for m in fc_months],
        }

    return {
        "resolution": res_key,
        "timescale": ts,
        "scale_code": scale_code,
        "fit_freq": RESOLUTION_CONFIG[res_key]["fit_freq"],
        "target_parquet_path": str(target_parquet.relative_to(Path(SPI_RAW_DIR).parent.parent)),
        "forecast_augmentation": forecast_stitch_preview,
        "output_filter": {
            "start_date": output_start_date,
            "end_date": output_end_date
        },
        "summary": {
            "total_requested_stations": len(eval_stns),
            "eligible_stations_count": len(eligible_stations),
            "ineligible_stations_count": len(ineligible_stations)
        },
        "eligible_stations": eligible_stations,
        "ineligible_stations": ineligible_stations
    }


def execute_spi_generation(
    resolution: str,
    timescale: Any,
    selected_stations: Optional[List[str]] = None,
    output_start_date: Optional[str] = None,
    output_end_date: Optional[str] = None,
    n_workers: int = 4,
    include_forecast: bool = False,
    forecast_vintage_date: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Executes parallel calculation using Joblib and stores the result in a staging session.
    Does NOT modify the canonical Parquet files until explicit commit.
    """
    preview = prepare_spi_preview_summary(
        resolution=resolution,
        timescale=timescale,
        selected_stations=selected_stations,
        output_start_date=output_start_date,
        output_end_date=output_end_date,
        include_forecast=include_forecast,
        forecast_vintage_date=forecast_vintage_date,
    )

    eligible = preview["eligible_stations"]
    if not eligible:
        raise ValueError("Tidak ada stasiun yang memenuhi syarat untuk dihitung.")

    target_sids = [e["station_id"] for e in eligible]
    dist_map = {e["station_id"]: e["dist_code"] for e in eligible}

    # Fetch entire historical rainfall series for target stations from MariaDB
    # (Entire history is needed for valid rolling and statistical fitting)
    with get_db() as conn:
        with conn.cursor() as cur:
            format_strings = ','.join(['%s'] * len(target_sids))
            query = f"""
                SELECT station_id, observation_date, rainfall_mm, obs_status, original_symbol
                FROM cews_rainfall_daily
                WHERE station_id IN ({format_strings})
                  AND (obs_status IS NULL OR UPPER(obs_status) != 'VOID')
                ORDER BY station_id, observation_date ASC
            """
            cur.execute(query, tuple(target_sids))
            rows = cur.fetchall()

    # Group series by station using SPI-specific numeric normalization:
    # - BMKG code 9999 (numeric 9999 or original_symbol '9999') -> 0.0 mm strictly inside SPI
    # - TTU (8888) and OBSERVED_ZERO ('-') -> 0.0 mm
    # - VOID -> excluded
    daily_station_series = build_station_spi_series(rows, target_sids)
    station_series, preaggregated_mode, provenance = prepare_station_worker_inputs(
        station_daily_series=daily_station_series,
        target_sids=target_sids,
        resolution=preview["resolution"],
        timescale=int(preview["timescale"]),
        include_forecast=include_forecast,
        forecast_vintage_date=forecast_vintage_date,
    )

    # Parallel calculation via Joblib with automatic Sequential fallback
    # On Windows, adaptively cap workers to 4 to prevent OS handle exhaustion
    configured_workers = max(1, min(n_workers, 4, os.cpu_count() or 2))
    
    results = []
    used_fallback = False
    
    if configured_workers > 1:
        try:
            results = Parallel(
                n_jobs=configured_workers,
                backend="loky",
                verbose=0,
                max_nbytes="50M",
                timeout=120
            )(
                delayed(calculate_station_spi_worker)(
                    station_id=sid,
                    series_dict=station_series[sid],
                    resolution=preview["resolution"],
                    timescale=preview["timescale"],
                    dist_code=dist_map[sid],
                    preaggregated_mode=preaggregated_mode,
                )
                for sid in target_sids
            )
        except Exception as parallel_err:
            print(f"[Warning] Parallel calculation via loky failed ({parallel_err}). Executing serial fallback...")
            used_fallback = True
            results = []
    else:
        used_fallback = False

    # Check for any failed/unprocessed stations and calculate sequentially
    processed_sids = {r["station_id"] for r in results if r.get("status") in ("SUCCESS", "SKIPPED")}
    missing_sids = [sid for sid in target_sids if sid not in processed_sids]
    
    if missing_sids:
        if configured_workers > 1 and not used_fallback:
            print(f"[Info] Executing sequential fallback for {len(missing_sids)} unprocessed station(s)...")
        fallback_results = []
        for sid in missing_sids:
            try:
                res_single = calculate_station_spi_worker(
                    station_id=sid,
                    series_dict=station_series[sid],
                    resolution=preview["resolution"],
                    timescale=preview["timescale"],
                    dist_code=dist_map[sid],
                    preaggregated_mode=preaggregated_mode,
                )
                fallback_results.append(res_single)
            except Exception as single_err:
                fallback_results.append({
                    "station_id": sid,
                    "status": "ERROR",
                    "message": f"Fallback error: {single_err}",
                    "calculated_series": None
                })
        
        # Merge results, keeping existing successes
        results_map = {r["station_id"]: r for r in results if r.get("status") == "SUCCESS"}
        for fr in fallback_results:
            results_map[fr["station_id"]] = fr
        results = [results_map[sid] for sid in target_sids if sid in results_map]

    # Assemble into a wide format DataFrame
    station_series_map = {}
    success_count = 0
    error_count = 0
    results_detail = []

    for r in results:
        sid = r["station_id"]
        status = r["status"]
        if status == "SUCCESS" and r.get("series_data"):
            s_data = r["series_data"]
            s = pd.Series(s_data["values"], index=pd.to_datetime(s_data["dates"]), name=sid)
            station_series_map[sid] = s
            success_count += 1
        else:
            error_count += 1
        results_detail.append({
            "station_id": sid,
            "status": status,
            "message": r["message"],
            "total_computed": r.get("total_computed", 0)
        })

    if not station_series_map:
        raise RuntimeError("Semua stasiun gagal dihitung. Periksa detail error pada respon.")

    df_wide = pd.DataFrame(station_series_map)
    df_wide.index.name = "date"
    df_wide = df_wide.sort_index()

    # Filter output date range if specified (without affecting the historical calculation above)
    # For BULANAN, rows are indexed at month-start (YYYY-MM-01), so align start_date to month-start
    if output_start_date:
        start_ts = pd.to_datetime(output_start_date)
        if preview["resolution"] == "BULANAN":
            start_ts = start_ts.replace(day=1)
        df_wide = df_wide[df_wide.index >= start_ts]
    if output_end_date:
        df_wide = df_wide[df_wide.index <= pd.to_datetime(output_end_date)]

    actual_start = df_wide.index.min().strftime("%Y-%m-%d") if not df_wide.empty else "-"
    actual_end = df_wide.index.max().strftime("%Y-%m-%d") if not df_wide.empty else "-"
    range_check = evaluate_output_date_range_compliance(
        actual_start=actual_start,
        actual_end=actual_end,
        requested_start=output_start_date,
        requested_end=output_end_date,
        output_rows=len(df_wide),
        resolution=preview["resolution"],
    )

    session_token = f"SPI_GEN_{uuid.uuid4().hex[:12].upper()}"
    _GENERATOR_SESSIONS[session_token] = {
        "token": session_token,
        "created_at": datetime.now().isoformat(),
        "resolution": preview["resolution"],
        "timescale": preview["timescale"],
        "fit_freq": preview["fit_freq"],
        "target_parquet_path": RESOLUTION_CONFIG[preview["resolution"]]["output_parquet"][preview["timescale"]],
        "df_wide": df_wide,
        "provenance": provenance,
        "results_detail": results_detail,
        "summary": {
            "total_requested": len(target_sids),
            "success_count": success_count,
            "error_count": error_count,
            "computed_rows": len(df_wide),
            "date_range_start": actual_start,
            "date_range_end": actual_end,
            "mode": provenance["mode"],
            "include_forecast": provenance["include_forecast"],
            "obs_cutoff_dekad": provenance["obs_cutoff_dekad"],
            "forecast_vintage_date": provenance["forecast_vintage_date"],
            "forecast_dekads_used": provenance["forecast_dekads_used"],
            "forecast_months_used": provenance["forecast_months_used"],
            "provenance": provenance,
            **range_check,
        }
    }

    return {
        "session_token": session_token,
        "status": "COMPLETED",
        "summary": _GENERATOR_SESSIONS[session_token]["summary"],
        "results_detail": results_detail,
        "sample_preview": {
            "dates": [d.strftime("%Y-%m-%d") for d in df_wide.index[-5:]] if not df_wide.empty else [],
            "stations": list(df_wide.columns[:5]),
            "values": df_wide.iloc[-5:, :5].replace({np.nan: None}).to_dict(orient="records") if not df_wide.empty else []
        }
    }


import threading

_SPI_COMMIT_LOCK = threading.Lock()


def commit_spi_generation_session(session_token: str, operator_notes: Optional[str] = None) -> Dict[str, Any]:
    """
    Atomically merges generated SPI values into canonical Parquet storage,
    creates a timestamped backup, and invalidates all backend caches.
    Protected by _SPI_COMMIT_LOCK to prevent concurrent Parquet corruption.
    """
    if not _SPI_COMMIT_LOCK.acquire(blocking=False):
        raise RuntimeError("Proses commit SPI ke Parquet sedang berjalan oleh operator lain. Silakan tunggu sebentar.")
    try:
        return _commit_spi_generation_session_impl(session_token, operator_notes)
    finally:
        _SPI_COMMIT_LOCK.release()


def _commit_spi_generation_session_impl(session_token: str, operator_notes: Optional[str] = None) -> Dict[str, Any]:
    staged_file_to_cleanup: Optional[Path] = None
    if session_token in _GENERATOR_SESSIONS:
        session = _GENERATOR_SESSIONS[session_token]
        if session.get("staged_parquet_path"):
            staged_file_to_cleanup = Path(session["staged_parquet_path"])
    else:
        # Fallback: recover staged Parquet artifact from persistent MariaDB job table (survives restarts!)
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT resolution, timescale, staged_parquet_path, target_parquet_path, result_summary_json
                    FROM cews_spi_generation_jobs
                    WHERE session_token = %s AND status = 'SUCCEEDED'
                    LIMIT 1
                    """,
                    (session_token,),
                )
                job_row = cur.fetchone()
        if not job_row or not job_row.get("staged_parquet_path") or not Path(job_row["staged_parquet_path"]).exists():
            raise ValueError(f"Sesi generator '{session_token}' tidak ditemukan atau telah kedaluwarsa.")
        staged_file_to_cleanup = Path(job_row["staged_parquet_path"])
        df_staged = pd.read_parquet(staged_file_to_cleanup)
        import json as _json
        summary_recovered = _json.loads(job_row.get("result_summary_json") or "{}")
        session = {
            "token": session_token,
            "resolution": job_row["resolution"],
            "timescale": int(job_row["timescale"]),
            "target_parquet_path": Path(job_row["target_parquet_path"]),
            "df_wide": df_staged,
            "provenance": summary_recovered.get("provenance"),
        }

    target_path = Path(session["target_parquet_path"])
    df_new = session["df_wide"]

    # Ensure parent dir exists
    target_path.parent.mkdir(parents=True, exist_ok=True)

    # Create timestamped backup of existing canonical parquet
    backup_path = None
    if target_path.exists():
        backup_path = target_path.with_suffix(f".parquet.bak_gen_{datetime.now().strftime('%Y%m%d%H%M%S')}")
        shutil.copy2(target_path, backup_path)

    try:
        if target_path.exists():
            df_cur = pd.read_parquet(target_path)
            if not isinstance(df_cur.index, pd.DatetimeIndex):
                if "date" in df_cur.columns:
                    df_cur.index = pd.to_datetime(df_cur["date"])
                    df_cur = df_cur.drop(columns=["date"])
                else:
                    df_cur.index = pd.to_datetime(df_cur.index)

            # Drop metadata columns
            meta_cols = [c for c in df_cur.columns if str(c).strip().lower() in {
                "station_id", "station_name", "date", "ref_date", "period_id", "target_period",
                "year", "month", "scale", "indicator", "spi_value", "new_value", "old_value"
            }]
            if meta_cols:
                df_cur = df_cur.drop(columns=meta_cols)

            df_cur.columns = [str(c).strip().upper() for c in df_cur.columns]
            df_new.columns = [str(c).strip().upper() for c in df_new.columns]

            # Union of dates and columns, update values atomically
            all_dates = df_cur.index.union(df_new.index).sort_values()
            all_cols = sorted(list(set(df_cur.columns).union(set(df_new.columns))))

            df_merged = df_cur.reindex(index=all_dates, columns=all_cols)
            df_new_reindexed = df_new.reindex(index=all_dates, columns=all_cols)
            df_merged.update(df_new_reindexed)
        else:
            df_merged = df_new

        df_merged.index.name = "date"
        tmp_path = target_path.with_suffix(".parquet.tmp")
        df_merged.to_parquet(tmp_path)
        os.replace(tmp_path, target_path)

        # Persist sidecar provenance JSON atomically alongside canonical Parquet
        committed_date_strs = [pd.Timestamp(d).strftime("%Y-%m-%d") for d in df_new.index]
        prov_payload = session.get("provenance") or {
            "resolution": session["resolution"],
            "timescale": session["timescale"],
            "mode": "OBS_ONLY",
            "include_forecast": False,
            "forecast_dates": [],
        }
        write_spi_provenance(target_path, prov_payload, committed_dates=committed_date_strs)

        # Also persist dedicated Prediksi SPI forecast snapshot per ECMWF vintage (survives reloads & OBS re-commits)
        fc_dates_list = [str(d)[:10] for d in (prov_payload.get("forecast_dates") or [])]
        if prov_payload.get("include_forecast") and fc_dates_list:
            fc_idx_mask = df_merged.index.strftime("%Y-%m-%d").isin(set(fc_dates_list))
            df_fc_only = df_merged[fc_idx_mask].copy()
            if not df_fc_only.empty:
                res_tag = str(session["resolution"]).upper().strip()
                ts_tag = f"{int(session['timescale'])}D"
                v_raw = str(prov_payload.get("forecast_vintage_date") or datetime.now().strftime("%Y-%m-%d")).strip()
                v_clean = "".join(ch for ch in v_raw if ch.isalnum() or ch in ("-", "_")) or "latest"
                fc_dir = Path(SPI_RAW_DIR) / "forecast"
                fc_dir.mkdir(parents=True, exist_ok=True)
                fc_target = fc_dir / f"SPI_forecast_{res_tag}_{ts_tag}_{v_clean}.parquet"
                fc_tmp = fc_target.with_suffix(".parquet.tmp")
                df_fc_only.to_parquet(fc_tmp)
                os.replace(fc_tmp, fc_target)
                write_spi_provenance(fc_target, prov_payload, committed_dates=fc_dates_list)

    except Exception as e:
        if backup_path and backup_path.exists():
            shutil.copy2(backup_path, target_path)
        raise RuntimeError(f"Gagal commit file Parquet: {e}")

    # Remove staging session & disk staging artifact
    _GENERATOR_SESSIONS.pop(session_token, None)
    if staged_file_to_cleanup and staged_file_to_cleanup.exists():
        try:
            staged_file_to_cleanup.unlink()
        except Exception:
            pass

    # Invalidate caches (including main.py operational SPI Parquet & provenance caches)
    try:
        from backend.data_service import clear_spi_cache
        clear_spi_cache()
    except Exception:
        pass
    try:
        import backend.main as main_mod
        main_mod._SNAPSHOTS_CACHE.clear()
        main_mod._SPI_PARQUET_DF = None
        main_mod._SPI_90D_PARQUET_DF = None
    except Exception:
        pass
    try:
        import backend.evaluation as eval_mod
        eval_mod._META_DF = None
        eval_mod._HTH_DF = None
        eval_mod._CW_DF = None
        eval_mod._HTH_LATEST_MAP = {}
    except Exception:
        pass
    try:
        import backend.regional_warning_service as rws_mod
        if hasattr(rws_mod, '_CACHED_RECOMMENDATIONS'):
            rws_mod._CACHED_RECOMMENDATIONS.clear()
    except Exception:
        pass

    scale_label = format_spi_scale_label(session["resolution"], session["timescale"])
    return {
        "status": "SUCCESS",
        "message": f"Dataset {session['resolution']} {scale_label} berhasil disimpan ke storage kanonikal.",
        "scale_code": scale_label,
        "target_parquet": str(target_path.name),
        "backup_created": str(backup_path.name) if backup_path else None,
        "committed_records": len(df_new),
        "resolution": str(session["resolution"]).upper(),
        "timescale": int(session["timescale"]),
        "include_forecast": bool(prov_payload.get("include_forecast")),
        "mode": prov_payload.get("mode", "OBS_ONLY"),
        "forecast_vintage_date": prov_payload.get("forecast_vintage_date"),
        "forecast_dates_count": len(prov_payload.get("forecast_dates") or []),
    }

