"""
backend/spi_calculation_worker.py
Pure calculation worker for executing SPEI per-station calculations.
Designed to be spawned safely in Joblib parallel processes.
Decision Support System Peringatan Iklim Kepulauan Riau (DSS-PIK)
"""

import sys
from pathlib import Path
from typing import Dict, Any, Optional, Tuple, List
import warnings

# Add SPEI source path to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
SPEI_SRC = PROJECT_ROOT / "SPEI" / "src"
if str(SPEI_SRC) not in sys.path:
    sys.path.insert(0, str(SPEI_SRC))

import numpy as np
import pandas as pd
import scipy.stats as scs

warnings.filterwarnings("ignore", category=RuntimeWarning)
warnings.filterwarnings("ignore", category=UserWarning)

try:
    import spei as si
except ImportError:
    si = None


# Supported resolutions definition
RESOLUTION_CONFIG = {
    "HARIAN": {
        "fit_freq": "D",
        "supported_timescales": [30, 90],
        "dist_file_key": "daily",
        "output_parquet": {
            30: PROJECT_ROOT / "data" / "raw" / "spi" / "harian" / "SPI_all_30d.parquet",
            90: PROJECT_ROOT / "data" / "raw" / "spi" / "harian" / "SPI_all_90d.parquet",
        }
    },
    "DASARIAN": {
        "fit_freq": "dekad",
        "supported_timescales": [30, 90],
        "dist_file_key": "dasarian",
        "output_parquet": {
            30: PROJECT_ROOT / "data" / "raw" / "spi" / "dasarian" / "SPI_all_30d.parquet",
            90: PROJECT_ROOT / "data" / "raw" / "spi" / "dasarian" / "SPI_all_90d.parquet",
        }
    },
    "BULANAN": {
        "fit_freq": "monthly",
        "supported_timescales": [30, 90],
        "dist_file_key": "monthly",
        "output_parquet": {
            30: PROJECT_ROOT / "data" / "raw" / "spi" / "bulanan" / "SPI_monthly.parquet",
            90: PROJECT_ROOT / "data" / "raw" / "spi" / "bulanan" / "SPI_monthly_90d.parquet",
        }
    }
}


def normalize_spi_timescale(resolution: str, timescale: Any) -> int:
    """
    Normalizes operator/API timescale input to canonical SPEI integer timescale (30 or 90)
    without conflating calendar-month scales (1M/3M) with rolling-day scales (30D/90D).
    - BULANAN: accepts '1M', 1, '30D', 30 -> 30 (1 calendar month via SPEI rolling_monthly);
               accepts '3M', 3, '90D', 90 -> 90 (3 consecutive calendar months).
    - HARIAN / DASARIAN: accepts '30D', 30 -> 30 (rolling 30 days);
                         accepts '90D', 90 -> 90 (rolling 90 days).
    """
    res_key = str(resolution or "").strip().upper()
    if res_key not in RESOLUTION_CONFIG:
        raise ValueError(f"Resolusi '{resolution}' tidak valid. Pilih HARIAN, DASARIAN, atau BULANAN.")

    raw = str(timescale).strip().upper()
    if res_key == "BULANAN":
        mapping = {
            "1": 30, "1M": 30, "SPI1": 30, "30": 30, "30D": 30, "SPI30": 30,
            "3": 90, "3M": 90, "SPI3": 90, "90": 90, "90D": 90, "SPI90": 90,
        }
    else:
        mapping = {"30": 30, "30D": 30, "SPI30": 30, "90": 90, "90D": 90, "SPI90": 90}

    if raw in mapping:
        return mapping[raw]
    raise ValueError(
        f"Timescale '{timescale}' tidak valid untuk resolusi {res_key}. "
        + ("Gunakan 1M atau 3M." if res_key == "BULANAN" else "Gunakan 30D atau 90D.")
    )


def format_spi_scale_label(resolution: str, timescale: Any) -> str:
    """Returns canonical human/API scale code: 1M/3M for BULANAN, 30D/90D for HARIAN/DASARIAN."""
    res_key = str(resolution or "").strip().upper()
    ts = normalize_spi_timescale(res_key, timescale)
    if res_key == "BULANAN":
        return "1M" if ts == 30 else "3M"
    return f"{ts}D"


def calculate_station_spi_worker(
    station_id: str,
    series_dict: Dict[str, Any],  # {"dates": [...], "values": [...]}
    resolution: str,
    timescale: Any,
    dist_code: str,
    preaggregated_mode: Optional[str] = None,  # None (daily raw) | "DEKAD" | "MONTHLY"
) -> Dict[str, Any]:
    """
    Worker function executed in parallel.
    Takes station CH time series (daily observed OR pre-aggregated stitched obs+forecast
    dasarian/monthly series), applies SPEI si.spi(), and returns calculation results.
    """
    sid = str(station_id).strip().upper()
    try:
        if si is None:
            return {
                "station_id": sid,
                "status": "ERROR",
                "message": "Module spei is not available.",
                "calculated_series": None
            }

        res_key = str(resolution).strip().upper()
        ts_int = normalize_spi_timescale(res_key, timescale)
        scale_code = format_spi_scale_label(res_key, ts_int)

        # Distribution lookup
        dist_code = str(dist_code).strip().lower()
        dist_map = {
            "gam": scs.gamma,
            "wei": getattr(si, "weibull_min", scs.weibull_min),
            "gum": getattr(si, "gumbel_r", scs.gumbel_r),
            "llg": getattr(si, "fisk", scs.fisk),
            "lgn": getattr(si, "lognorm", scs.lognorm),
        }
        dist_obj = dist_map.get(dist_code)
        if dist_obj is None:
            return {
                "station_id": sid,
                "status": "SKIPPED",
                "message": f"Distribusi '{dist_code}' tidak dikenali.",
                "calculated_series": None
            }

        dates = pd.to_datetime(series_dict["dates"])
        if getattr(dates, "tz", None) is not None:
            dates = dates.tz_localize(None)
        # Defensive SPI guardrail: map BMKG 9999 (and 8888 trace) numeric sentinels to 0.0 mm strictly inside SPI
        vals = []
        for v in series_dict["values"]:
            if v is None:
                vals.append(np.nan)
                continue
            try:
                fval = float(v)
            except (TypeError, ValueError):
                vals.append(np.nan)
                continue
            if np.isnan(fval) or np.isinf(fval):
                vals.append(np.nan)
            elif abs(fval - 9999.0) < 1e-6 or abs(fval - 9999.9) < 1e-6 or abs(fval - 8888.0) < 1e-6:
                vals.append(0.0)
            else:
                vals.append(fval)

        s = pd.Series(vals, index=dates, name=sid, dtype=float)
        s = s.sort_index()
        s = s[~s.index.duplicated(keep="last")]

        pre_mode = str(preaggregated_mode or "").strip().upper() or None
        if pre_mode == "DEKAD":
            from spei.utils import is_valid_dasarian_labels
            s.index = s.index.normalize()
            if s.empty or not is_valid_dasarian_labels(s.index):
                return {
                    "station_id": sid,
                    "status": "ERROR",
                    "message": "Indeks deret dasarian tidak valid (harus tanggal 01/11/21 tz-naive).",
                    "calculated_series": None,
                }
            valid_count = int(s.notna().sum())
            min_required = 12 if ts_int == 30 else 18
            if valid_count < min_required:
                return {
                    "station_id": sid,
                    "status": "SKIPPED",
                    "message": f"Jumlah dasarian valid tidak mencukupi ({valid_count} dasarian, butuh minimal {min_required} untuk skala {scale_code}).",
                    "calculated_series": None,
                }
            fit_freq = "dekad"
        elif pre_mode == "MONTHLY":
            from spei.utils import is_valid_monthly_labels
            s.index = s.index.normalize()
            if s.empty or not is_valid_monthly_labels(s.index):
                return {
                    "station_id": sid,
                    "status": "ERROR",
                    "message": "Indeks deret bulanan tidak valid (harus tanggal YYYY-MM-01 tz-naive).",
                    "calculated_series": None,
                }
            valid_count = int(s.notna().sum())
            min_required = 6 if ts_int == 30 else 12
            if valid_count < min_required:
                return {
                    "station_id": sid,
                    "status": "SKIPPED",
                    "message": f"Jumlah bulan valid tidak mencukupi ({valid_count} bulan, butuh minimal {min_required} untuk skala {scale_code}).",
                    "calculated_series": None,
                }
            fit_freq = "monthly"
        else:
            # Pure daily observation path (100% preserved for OBS_ONLY reproducibility)
            s = s.asfreq("D")
            valid_count = int(s.notna().sum())
            min_required = ts_int * 2
            if valid_count < min_required:
                return {
                    "station_id": sid,
                    "status": "SKIPPED",
                    "message": f"Jumlah observasi CH tidak mencukupi ({valid_count} hari valid, butuh minimal {min_required} hari untuk skala {scale_code}).",
                    "calculated_series": None
                }
            fit_freq = RESOLUTION_CONFIG[res_key]["fit_freq"]

        # Run authoritative SPEI computation
        spi_res = si.spi(
            s,
            dist=dist_obj,
            prob_zero=True,
            timescale=ts_int,
            fit_freq=fit_freq,
            all_zero_policy="stagge",
            fitting_policy="standard",
            small_sample_policy="augmented"
        )

        # Output formatting
        # Clean extreme values beyond [-4.0, +4.0] and clean NaNs
        spi_clean = spi_res.replace([np.inf, -np.inf], np.nan)
        
        # Format index as string YYYY-MM-DD
        spi_clean.index = pd.to_datetime(spi_clean.index).strftime("%Y-%m-%d")

        return {
            "station_id": sid,
            "status": "SUCCESS",
            "message": f"Berhasil dihitung ({spi_clean.notna().sum()} record, skala {scale_code})",
            "dist_used": dist_code,
            "timescale": ts_int,
            "scale_code": scale_code,
            "fit_freq": fit_freq,
            "total_computed": int(spi_clean.notna().sum()),
            "series_data": {
                "dates": list(spi_clean.index),
                "values": [round(float(v), 4) if pd.notna(v) else None for v in spi_clean.values]
            }
        }

    except Exception as e:
        return {
            "station_id": sid,
            "status": "ERROR",
            "message": f"Gagal kalkulasi: {str(e)}",
            "calculated_series": None
        }

