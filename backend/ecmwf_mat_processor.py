"""
backend/ecmwf_mat_processor.py

Direct ECMWF `.mat` 100-Ensemble Ingestion & AIITools MATLAB-Compatible Spatial Extraction Engine.

Capabilities:
1. Filename auto-detection for standard AII TOOLS / BMKG `.mat` exports:
   - Dasarian: tpOriDas.YYYY.MM.das.D_ver_YYYY.MM.DD.mat / tpDas.YYYY.MM.das.D_ver_YYYY.MM.DD.mat
   - Bulanan:  tpOriMon.YYYY.MM_ver_YYYY.MM.DD.mat / tpOriMon.YYYY.MM.mon.1_ver_YYYY.MM.DD.mat / tpMon.YYYY.MM_ver_YYYY.MM.DD.mat
   - Supports optional manual overrides for vintage_date, target_period, resolution, and model_source.
2. Pure-Python MATLAB v5 reader (`scipy.io.loadmat`) with graceful `h5py` fallback for v7.3:
   - Auto-detects `tpOriGrid` or primary 3D numeric array of shape `(N_members, 62, 176)`.
   - Integer scaling: divides by 100.0 if integer dtype and max > 1000 (mm); float used directly.
   - Verified 0.40° x 0.40° native ECMWF / AIITools geographic grid (North -> South):
       lons = 90.0 + np.arange(176) * 0.4   (90.0°E .. 160.0°E, col 0 zero-padded)
       lats = 10.0 - np.arange(62) * 0.4    (+10.0°N .. -14.4°S, step -0.4°)
   - Masks zero-padded border columns/nodes where ALL ensemble members equal 0 before KD-Tree construction.
3. Dual-Level Spatial Extraction (N->S):
   - Level A: 57 Master Stations via AIITools MATLAB-exact Nearest Neighbor on 0.40° grid
     (`r = round((10.0 - lat)/0.4)`, `c = clamp(round((lon - 90.0)/0.4), 1, 175)`),
     computing exact `EnsMean` (0.0001 mm) and `pbX (< T)` / `paX (>= T)` percentages (`pbX + paX == 100`)
     -> persisted to `cews_forecast_snapshot` + `cews_forecast_deterministic_snapshot`.
   - Level B: 80 Kepri Kecamatan polygons (`kepri_kecamatan.geojson`) using process-cached 0.005° sampling mesh
     (`shapely.prepared.prep` + guaranteed `representative_point()` fallback, IDW power=2, k=12 on N->S grid)
     -> zonal `max` for probability risk fields and zonal `mean` / `max` for `ens_mean`
     -> persisted to `cews_forecast_kecamatan_snapshot`.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import math
import re
import threading
import uuid
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
from scipy.io import loadmat
from scipy.spatial import cKDTree
import shapely
from shapely.geometry import Point, shape
from shapely.prepared import prep

from backend.database import get_db, get_raw_connection
from config.paths import PATH_STATION_METADATA

logger = logging.getLogger(__name__)

MAT_PARSER_VERSION = "2.1.0-mat-mgrid"

STATION_EXTRACTION_METHOD = "Nearest Neighbor (AIITools v1.5 Multi-Grid)"
KECAMATAN_EXTRACTION_METHOD = "IDW 0.005° (AIITools v1.5 Multi-Grid)"

# Official BMKG AIITools v1.5 `.mat` Grid Profile Registry (verified against AIITOOLS/mapping_files.zip)
# Keyed by canonical (n_lat, n_lon) spatial shape.
MAT_GRID_PROFILES: Dict[Tuple[int, int], Dict[str, Any]] = {
    (62, 176): {
        "profile_id": "SEAS5_DASARIAN_040",
        "label": "SEAS5 Dasarian 0.4° (62×176, N→S)",
        "nlat": 62,
        "nlon": 176,
        "lat_start": 10.0,
        "lat_step": -0.4,
        "lon_start": 90.0,
        "lon_step": 0.4,
        "resolution_deg": 0.4,
        "lat_orientation": "N->S",
        "orientation_label": "N->S (10.0..-14.4)",
        "zero_pad_col0": True,
        "uses_sea_mask": False,
    },
    (64, 176): {
        "profile_id": "SEAS5_BULANAN_040",
        "label": "SEAS5 Bulanan 0.4° (64×176, N→S)",
        "nlat": 64,
        "nlon": 176,
        "lat_start": 10.0,
        "lat_step": -0.4,
        "lon_start": 90.0,
        "lon_step": 0.4,
        "resolution_deg": 0.4,
        "lat_orientation": "N->S",
        "orientation_label": "N->S (10.0..-15.2)",
        "zero_pad_col0": True,
        "uses_sea_mask": False,
    },
    (101, 281): {
        "profile_id": "S2S_DASARIAN_025",
        "label": "S2S Dasarian 0.25° (101×281, S→N)",
        "nlat": 101,
        "nlon": 281,
        "lat_start": -15.0,
        "lat_step": 0.25,
        "lon_start": 90.0,
        "lon_step": 0.25,
        "resolution_deg": 0.25,
        "lat_orientation": "S->N",
        "orientation_label": "S->N (-15.0..+10.0)",
        "zero_pad_col0": False,
        "uses_sea_mask": False,
    },
    (336, 920): {
        "profile_id": "BLENDING_5KM_005",
        "label": "Blending / InaMME 5 km 0.05° (336×920, S→N)",
        "nlat": 336,
        "nlon": 920,
        "lat_start": -10.9,
        "lat_step": 0.05,
        "lon_start": 95.05,
        "lon_step": 0.05,
        "resolution_deg": 0.05,
        "lat_orientation": "S->N",
        "orientation_label": "S->N (-10.9..+5.85)",
        "zero_pad_col0": False,
        "uses_sea_mask": True,
    },
}

# Backwards-compatible default SEAS5 Dasarian 0.4° constants (N->S)
GRID_NLAT = 62
GRID_NLON = 176
GRID_LONS = 90.0 + np.arange(GRID_NLON, dtype=np.float64) * 0.4
GRID_LATS = 10.0 - np.arange(GRID_NLAT, dtype=np.float64) * 0.4

# Generous Kepulauan Riau buffer (superset of AIITools BATAS_PROV KEPRI LON 102..110, LAT -1..5)
# ensuring full k=12 nearest valid grid nodes around all outer islands
KEPRI_LON_MIN = 101.0
KEPRI_LON_MAX = 111.5
KEPRI_LAT_MIN = -3.0
KEPRI_LAT_MAX = 7.0

# Tight coastal fallback radius (deg) for 5 km sea-masked pixels (~16.7 km; all 11 coastal Kepri stations <= 0.087 deg)
COASTAL_FALLBACK_MAX_DEG = 0.15

IDW_POWER = 2.0
IDW_K_NEIGHBORS = 12
KECAMATAN_MESH_STEP_DEG = 0.005


def get_grid_profile(shape_2d: Tuple[int, int]) -> Dict[str, Any]:
    """Resolves official AIITools v1.5 grid profile metadata by `(n_lat, n_lon)` shape."""
    key = (int(shape_2d[0]), int(shape_2d[1]))
    if key not in MAT_GRID_PROFILES:
        supported = ", ".join(f"{k[0]}x{k[1]} ({v['profile_id']})" for k, v in MAT_GRID_PROFILES.items())
        raise ValueError(
            f"Ukuran grid spasial {key[0]}x{key[1]} belum didukung. "
            f"Profil resmi AIITools v1.5 yang didukung: {supported}."
        )
    return MAT_GRID_PROFILES[key]


def build_grid_axes(profile: Dict[str, Any]) -> Tuple[np.ndarray, np.ndarray]:
    """Builds exact 1D `(lats, lons)` coordinate vectors matching AIITools `mapping_files/*.mat`."""
    lats = np.round(
        profile["lat_start"] + np.arange(profile["nlat"], dtype=np.float64) * profile["lat_step"],
        6,
    )
    lons = np.round(
        profile["lon_start"] + np.arange(profile["nlon"], dtype=np.float64) * profile["lon_step"],
        6,
    )
    return lats, lons


@lru_cache(maxsize=1)
def load_blending_5km_land_mask() -> Optional[np.ndarray]:
    """
    Loads the compact 6 KB bit-packed `(336, 920)` boolean land mask derived from
    AIITools `fullpchbox.mat` (`True` = land, `False` = sea / `-999`).
    """
    asset_path = (
        Path(__file__).resolve().parent
        / "assets"
        / "geospatial"
        / "aiitools_land_mask_5km.npz"
    )
    if not asset_path.exists():
        logger.warning("5 km land mask asset not found at %s", asset_path)
        return None
    data = np.load(asset_path)
    shape_2d = tuple(int(x) for x in data["shape"])
    unpacked = np.unpackbits(data["packed_land_mask"])[: shape_2d[0] * shape_2d[1]]
    return unpacked.reshape(shape_2d).astype(bool)

ALLOWED_MODEL_SOURCES = ("ECMWF-COR", "ECMWF-RAW", "InaMME", "ECMWF-MAT")

# Probability fields computed from the 100-member ensemble
DASARIAN_PROB_FIELDS: Tuple[str, ...] = (
    "pb20", "pb50", "pb100", "pb150",
    "pa50", "pa100", "pa150", "pa200", "pa250", "pa300",
)

BULANAN_PROB_FIELDS: Tuple[str, ...] = (
    "pb20", "pb50", "pb100", "pb150", "pb200",
    "pa50", "pa100", "pa150", "pa200", "pa300", "pa400", "pa500",
)

ALL_PROB_FIELDS: Tuple[str, ...] = (
    "pb20", "pb50", "pb100", "pb150", "pb200",
    "pa50", "pa100", "pa150", "pa200", "pa250", "pa300", "pa400", "pa500",
)

ALL_FIELD_KEYS: Tuple[str, ...] = ("ens_mean",) + ALL_PROB_FIELDS

# Filename auto-detection patterns
# Dasarian: tpOriDas.2026.12.das.1_ver_2026.11.27.mat | tpDas.2026.12.das.2_ver_2026.11.27.mat
_DAS_MAT_RE = re.compile(
    r"(?:tpOriDas|tpDas)[._-](\d{4})[._-](\d{2})[._-]das[._-]?([123])(?:[._-]ver[._-](\d{4})[._-](\d{2})[._-](\d{2}))?",
    re.IGNORECASE,
)

# Bulanan: tpOriMon.2026.12_ver_2026.11.27.mat | tpOriMon.2026.12.mon.1_ver_2026.11.27.mat | tpMon.2026.12_ver_2026.11.27.mat
_MON_MAT_RE = re.compile(
    r"(?:tpOriMon|tpMon)[._-](\d{4})[._-](\d{2})(?:[._-]mon[._-]?\d+)?(?:[._-]ver[._-](\d{4})[._-](\d{2})[._-](\d{2}))?",
    re.IGNORECASE,
)

# Generic fallback for ver_YYYY.MM.DD anywhere in filename
_VER_DATE_RE = re.compile(r"ver[._-](\d{4})[._-](\d{2})[._-](\d{2})", re.IGNORECASE)

_KECAMATAN_TABLE_READY = False
_KECAMATAN_TABLE_LOCK = threading.Lock()


# ==============================================================================
# 1. FILENAME AUTO-DETECTION & METADATA RESOLUTION
# ==============================================================================
def parse_mat_filename(filename: str) -> Dict[str, Any]:
    """
    Parses AII TOOLS / BMKG `.mat` filenames for both DASARIAN and BULANAN forecasts.
    Returns a dict with:
      matched: bool
      resolution: 'DASARIAN' | 'BULANAN' | None
      target_year: int | None
      target_month: int | None
      target_dasarian: int | None (1..3 for DASARIAN, 0 for BULANAN)
      target_period: str | None ('YYYY-MM-dasD' or 'YYYY-MM')
      vintage_date: str | None ('YYYY-MM-DD')
    """
    base = Path(str(filename or "")).name.strip()
    result: Dict[str, Any] = {
        "matched": False,
        "filename": base,
        "resolution": None,
        "target_year": None,
        "target_month": None,
        "target_dasarian": None,
        "target_period": None,
        "vintage_date": None,
    }
    if not base:
        return result

    m_das = _DAS_MAT_RE.search(base)
    if m_das:
        yr = int(m_das.group(1))
        mo = int(m_das.group(2))
        das = int(m_das.group(3))
        if 1 <= mo <= 12 and das in (1, 2, 3):
            result.update({
                "matched": True,
                "resolution": "DASARIAN",
                "target_year": yr,
                "target_month": mo,
                "target_dasarian": das,
                "target_period": f"{yr:04d}-{mo:02d}-das{das}",
            })
        if m_das.group(4):
            v_str = f"{int(m_das.group(4)):04d}-{int(m_das.group(5)):02d}-{int(m_das.group(6)):02d}"
            date.fromisoformat(v_str)
            result["vintage_date"] = v_str
    else:
        m_mon = _MON_MAT_RE.search(base)
        if m_mon:
            yr = int(m_mon.group(1))
            mo = int(m_mon.group(2))
            if 1 <= mo <= 12:
                result.update({
                    "matched": True,
                    "resolution": "BULANAN",
                    "target_year": yr,
                    "target_month": mo,
                    "target_dasarian": 0,
                    "target_period": f"{yr:04d}-{mo:02d}",
                })
            if m_mon.group(3):
                v_str = f"{int(m_mon.group(3)):04d}-{int(m_mon.group(4)):02d}-{int(m_mon.group(5)):02d}"
                date.fromisoformat(v_str)
                result["vintage_date"] = v_str

    if result["vintage_date"] is None:
        m_ver = _VER_DATE_RE.search(base)
        if m_ver:
            v_str = f"{int(m_ver.group(1)):04d}-{int(m_ver.group(2)):02d}-{int(m_ver.group(3)):02d}"
            date.fromisoformat(v_str)
            result["vintage_date"] = v_str

    return result


def resolve_mat_metadata(
    filename: str,
    resolution: Optional[str] = None,
    target_period: Optional[str] = None,
    vintage_date: Optional[str] = None,
    model_source: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Combines filename auto-detection with optional manual overrides and strictly validates
    resolution, target_period, vintage_date, and model_source.
    """
    detected = parse_mat_filename(filename)

    res_val = (resolution or detected.get("resolution") or "").strip().upper()
    if res_val not in ("DASARIAN", "BULANAN"):
        raise ValueError(
            f"Resolusi prakiraan tidak dapat dideteksi dari nama file '{filename}'. "
            f"Gunakan format tpOriDas/tpOriMon atau isi override resolusi (DASARIAN/BULANAN)."
        )

    tp_val = (target_period or detected.get("target_period") or "").strip()
    if not tp_val:
        raise ValueError(
            f"Periode target tidak ditemukan pada nama file '{filename}'. "
            f"Isi manual target_period (YYYY-MM-dasD untuk Dasarian atau YYYY-MM untuk Bulanan)."
        )

    if res_val == "DASARIAN":
        m_tp = re.fullmatch(r"(\d{4})-(\d{2})-das([123])", tp_val, re.IGNORECASE)
        if not m_tp:
            raise ValueError(
                f"Format periode target Dasarian '{tp_val}' tidak valid. Gunakan format YYYY-MM-das1/das2/das3."
            )
        t_year, t_month, t_das = int(m_tp.group(1)), int(m_tp.group(2)), int(m_tp.group(3))
        if not (1 <= t_month <= 12):
            raise ValueError(f"Bulan target tidak valid: {t_month}")
        canonical_tp = f"{t_year:04d}-{t_month:02d}-das{t_das}"
    else:
        m_tp = re.fullmatch(r"(\d{4})-(\d{2})(?:-das\d)?", tp_val, re.IGNORECASE)
        if not m_tp:
            raise ValueError(
                f"Format periode target Bulanan '{tp_val}' tidak valid. Gunakan format YYYY-MM."
            )
        t_year, t_month, t_das = int(m_tp.group(1)), int(m_tp.group(2)), 0
        if not (1 <= t_month <= 12):
            raise ValueError(f"Bulan target tidak valid: {t_month}")
        canonical_tp = f"{t_year:04d}-{t_month:02d}"

    v_val = (vintage_date or detected.get("vintage_date") or "").strip()
    if not v_val:
        raise ValueError(
            f"Tanggal vintage (ver_YYYY.MM.DD) tidak ditemukan pada nama file '{filename}'. "
            f"Harap isi override tanggal vintage (YYYY-MM-DD)."
        )
    try:
        v_dt = date.fromisoformat(v_val[:10])
        canonical_vintage = v_dt.isoformat()
    except ValueError as exc:
        raise ValueError(f"Format tanggal vintage tidak valid: '{v_val}'. Gunakan YYYY-MM-DD.") from exc

    src_val = (model_source or "ECMWF-COR").strip() or "ECMWF-COR"
    if len(src_val) > 40:
        src_val = src_val[:40]

    return {
        "filename": Path(str(filename or "uploaded.mat")).name,
        "resolution": res_val,
        "target_year": t_year,
        "target_month": t_month,
        "target_dasarian": t_das,
        "target_period": canonical_tp,
        "vintage_date": canonical_vintage,
        "model_source": src_val,
        "auto_detected": bool(detected.get("matched")),
    }


# ==============================================================================
# 2. `.mat` MATRIX READING & MULTI-GRID ENSEMBLE COMPUTATION
# ==============================================================================
def _extract_3d_grid_from_dict(mat_dict: Dict[str, Any]) -> Tuple[np.ndarray, str, Dict[str, Any]]:
    """
    Selects primary 3D ensemble numeric array (`tpOriGrid`/`tpGrid`/`tpDas`/`tpMon` first,
    otherwise first matching 3D numeric array) matching any of the 4 official BMKG AIITools v1.5
    `(n_lat, n_lon)` grid profiles: `(62, 176)`, `(64, 176)`, `(101, 281)`, `(336, 920)`.
    Normalizes axis order to `(N_members, n_lat, n_lon)`.
    """
    priority_keys = ("tpOriGrid", "tpGrid", "tpDas", "tpMon")
    candidates: List[Tuple[str, np.ndarray]] = []
    seen: set[str] = set()

    for pk in priority_keys:
        if pk in mat_dict and isinstance(mat_dict[pk], np.ndarray):
            v = mat_dict[pk]
            if v.ndim == 3 and np.issubdtype(v.dtype, np.number):
                candidates.append((pk, v))
                seen.add(pk)

    for k, v in mat_dict.items():
        if k.startswith("__") or k in seen:
            continue
        if isinstance(v, np.ndarray) and v.ndim == 3 and np.issubdtype(v.dtype, np.number):
            candidates.append((k, v))

    for var_name, arr in candidates:
        if arr.ndim != 3:
            continue
        s0, s1, s2 = arr.shape
        # Standard AIITools layout: (N_members, n_lat, n_lon)
        if (s1, s2) in MAT_GRID_PROFILES:
            return arr, var_name, MAT_GRID_PROFILES[(s1, s2)]
        # Transposed (N_members, n_lon, n_lat)
        if (s2, s1) in MAT_GRID_PROFILES:
            return np.transpose(arr, (0, 2, 1)), var_name, MAT_GRID_PROFILES[(s2, s1)]
        # Transposed (n_lat, n_lon, N_members)
        if (s0, s1) in MAT_GRID_PROFILES:
            return np.transpose(arr, (2, 0, 1)), var_name, MAT_GRID_PROFILES[(s0, s1)]
        # Transposed (n_lon, n_lat, N_members)
        if (s1, s0) in MAT_GRID_PROFILES:
            return np.transpose(arr, (2, 1, 0)), var_name, MAT_GRID_PROFILES[(s1, s0)]

    supported = ", ".join(f"(N, {k[0]}, {k[1]})" for k in MAT_GRID_PROFILES)
    raise ValueError(
        f"Variabel ensemble 3D berukuran resmi AIITools [{supported}] seperti 'tpOriGrid' / 'tpGrid' "
        f"tidak ditemukan di dalam berkas .mat."
    )


def load_mat_ensemble_grid(
    content_bytes: bytes,
    apply_default_sea_mask: Optional[bool] = None,
) -> Tuple[np.ndarray, Dict[str, Any]]:
    """
    Loads a MATLAB `.mat` ensemble rainfall matrix for any of the 4 official AIITools v1.5
    grid profiles (`62x176`, `64x176`, `101x281`, `336x920`), applies integer scaling
    (`/100.0` when integer dtype & max > 1000), handles `-999`/`NaN` sea masking on 5 km
    blending grids, and returns `(rain_mm, grid_info)` of shape `(N_members, n_lat, n_lon)`.
    """
    if not content_bytes:
        raise ValueError("Berkas .mat kosong (0 byte).")

    raw_arr: Optional[np.ndarray] = None
    var_name = ""
    profile: Optional[Dict[str, Any]] = None

    try:
        mat_data = loadmat(io.BytesIO(content_bytes))
        raw_arr, var_name, profile = _extract_3d_grid_from_dict(mat_data)
    except NotImplementedError:
        # MATLAB v7.3 (HDF5) fallback
        try:
            import h5py  # type: ignore
        except ImportError as exc:
            raise ValueError(
                "Berkas .mat menggunakan format MATLAB v7.3 (HDF5), namun modul h5py belum terpasang "
                "pada server. Harap ekspor berkas dalam format MATLAB v5 standar AII TOOLS."
            ) from exc

        try:
            with h5py.File(io.BytesIO(content_bytes), "r") as hf:
                h5_dict: Dict[str, np.ndarray] = {}
                for key in hf.keys():
                    obj = hf[key]
                    if hasattr(obj, "shape") and len(obj.shape) == 3:
                        h5_dict[key] = np.array(obj)
                raw_arr, var_name, profile = _extract_3d_grid_from_dict(h5_dict)
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"Gagal membaca berkas .mat v7.3 (HDF5): {exc}") from exc
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"Berkas .mat tidak dapat dibaca atau rusak: {exc}") from exc

    if raw_arr is None or profile is None or raw_arr.shape[0] < 1:
        raise ValueError("Jumlah anggota ensemble pada berkas .mat tidak valid (0 anggota).")

    orig_dtype = str(raw_arr.dtype)
    raw_f64 = raw_arr.astype(np.float64)

    # Mask explicit -999 / -99900 sea/missing sentinels to NaN BEFORE scaling & clamping
    sentinel_mask = np.isfinite(raw_f64) & (raw_f64 <= -900.0)
    if np.any(sentinel_mask):
        raw_f64 = np.where(sentinel_mask, np.nan, raw_f64)

    finite_vals = raw_f64[np.isfinite(raw_f64)]
    max_raw = float(np.max(finite_vals)) if finite_vals.size else 0.0
    if np.issubdtype(raw_arr.dtype, np.integer) and max_raw > 1000.0:
        rain_mm = raw_f64 / 100.0
        scale_applied = 0.01
    else:
        rain_mm = raw_f64
        scale_applied = 1.0

    # Also guard post-scale negative sentinels (e.g. -9.99 from scaled -999)
    post_sentinel = np.isfinite(rain_mm) & (rain_mm <= -9.0)
    if np.any(post_sentinel):
        rain_mm = np.where(post_sentinel, np.nan, rain_mm)

    # Clamp tiny floating artifacts in (-9.0, 0.0) to 0.0 while keeping NaN intact
    rain_mm = np.where(np.isfinite(rain_mm) & (rain_mm < 0.0), 0.0, rain_mm)

    # 5 km Blending / InaMME sea-masking (`fullpchbox == -999` -> NaN)
    has_explicit_sea_mask = bool(np.any(~np.isfinite(rain_mm)))
    sea_mask_applied = has_explicit_sea_mask
    if profile["uses_sea_mask"]:
        should_apply_default = (
            apply_default_sea_mask
            if apply_default_sea_mask is not None
            else (not has_explicit_sea_mask)
        )
        if should_apply_default:
            land_mask_5km = load_blending_5km_land_mask()
            if land_mask_5km is not None and land_mask_5km.shape == (profile["nlat"], profile["nlon"]):
                rain_mm[:, ~land_mask_5km] = np.nan
                sea_mask_applied = True

    return rain_mm, {
        "variable_name": var_name,
        "ensemble_members": int(rain_mm.shape[0]),
        "nlat": int(rain_mm.shape[1]),
        "nlon": int(rain_mm.shape[2]),
        "grid_profile": profile["profile_id"],
        "grid_label": profile["label"],
        "resolution_deg": profile["resolution_deg"],
        "lat_orientation": profile["lat_orientation"],
        "orientation": profile["orientation_label"],
        "sea_mask_applied": sea_mask_applied,
        "original_dtype": orig_dtype,
        "scale_applied": scale_applied,
        "station_extraction_method": f"Nearest Neighbor ({profile['resolution_deg']}° {profile['profile_id']}, {profile['lat_orientation']})",
        "kecamatan_extraction_method": f"IDW 0.005° ({profile['lat_orientation']})",
    }


def compute_ensemble_fields(
    rain_mm: np.ndarray,
    grid_profile: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, np.ndarray], np.ndarray]:
    """
    Computes deterministic `ens_mean` (mm) and all Dasarian & Bulanan exceedance/non-exceedance
    probability fields (%) from `(N_members, n_lat, n_lon)` rainfall array across any of the
    4 official AIITools v1.5 grid profiles.
    Returns `(fields, valid_mask)` where `valid_mask` excludes NaN/sea pixels and zero-padded
    border columns (e.g. col 0 at 90.0°E on SEAS5 0.4° grids).
    """
    if rain_mm.ndim != 3:
        raise ValueError(f"Array ensemble harus 3D (N, n_lat, n_lon), ditemukan shape {rain_mm.shape}.")

    profile = grid_profile or get_grid_profile((rain_mm.shape[1], rain_mm.shape[2]))
    lats, lons = build_grid_axes(profile)
    nlat, nlon = profile["nlat"], profile["nlon"]

    finite_mask = np.all(np.isfinite(rain_mm), axis=0)
    lon_grid, lat_grid = np.meshgrid(lons, lats)
    in_kepri = (
        (lon_grid >= KEPRI_LON_MIN) & (lon_grid <= KEPRI_LON_MAX)
        & (lat_grid >= KEPRI_LAT_MIN) & (lat_grid <= KEPRI_LAT_MAX)
    )

    if profile["zero_pad_col0"]:
        nonzero_mask = np.any(rain_mm > 0.0, axis=0)
        valid_mask = finite_mask & nonzero_mask
        # Guard against degenerate all-zero synthetic test grids in Kepri buffer:
        if int(np.sum(valid_mask & in_kepri)) < IDW_K_NEIGHBORS:
            zero_cols = np.all(rain_mm == 0.0, axis=(0, 1))
            col_mask = np.broadcast_to(~zero_cols[np.newaxis, :], (nlat, nlon))
            valid_mask = finite_mask & col_mask
            if int(np.sum(valid_mask & in_kepri)) < IDW_K_NEIGHBORS:
                valid_mask = finite_mask
    else:
        valid_mask = finite_mask

    with np.errstate(invalid="ignore"):
        ens_mean = np.where(finite_mask, np.mean(rain_mm, axis=0), np.nan)
        fields: Dict[str, np.ndarray] = {
            "ens_mean": ens_mean,
            "pb20": np.where(finite_mask, (rain_mm < 20.0).mean(axis=0) * 100.0, np.nan),
            "pb50": np.where(finite_mask, (rain_mm < 50.0).mean(axis=0) * 100.0, np.nan),
            "pb100": np.where(finite_mask, (rain_mm < 100.0).mean(axis=0) * 100.0, np.nan),
            "pb150": np.where(finite_mask, (rain_mm < 150.0).mean(axis=0) * 100.0, np.nan),
            "pb200": np.where(finite_mask, (rain_mm < 200.0).mean(axis=0) * 100.0, np.nan),
            "pa50": np.where(finite_mask, (rain_mm >= 50.0).mean(axis=0) * 100.0, np.nan),
            "pa100": np.where(finite_mask, (rain_mm >= 100.0).mean(axis=0) * 100.0, np.nan),
            "pa150": np.where(finite_mask, (rain_mm >= 150.0).mean(axis=0) * 100.0, np.nan),
            "pa200": np.where(finite_mask, (rain_mm >= 200.0).mean(axis=0) * 100.0, np.nan),
            "pa250": np.where(finite_mask, (rain_mm >= 250.0).mean(axis=0) * 100.0, np.nan),
            "pa300": np.where(finite_mask, (rain_mm >= 300.0).mean(axis=0) * 100.0, np.nan),
            "pa400": np.where(finite_mask, (rain_mm >= 400.0).mean(axis=0) * 100.0, np.nan),
            "pa500": np.where(finite_mask, (rain_mm >= 500.0).mean(axis=0) * 100.0, np.nan),
        }
    return fields, valid_mask


# ==============================================================================
# 3. DUAL-LEVEL SPATIAL EXTRACTION (IDW POWER=2, K=12, 0.005° KECAMATAN MESH)
# ==============================================================================
def _resolve_kecamatan_geojson_path() -> Path:
    root = Path(__file__).resolve().parent.parent
    candidates = [
        root / "data" / "reference" / "boundaries" / "kepri_kecamatan.geojson",
        root / "backend" / "assets" / "geospatial" / "kepri_kecamatan.geojson",
    ]
    for p in candidates:
        if p.exists():
            return p
    raise FileNotFoundError("kepri_kecamatan.geojson tidak ditemukan pada direktori referensi/geospatial.")


@lru_cache(maxsize=1)
def get_kecamatan_sampling_mesh() -> Dict[str, Any]:
    """
    Process-cached 0.005° (~550 m, WGS 1984) sampling mesh inside all 80 Kepulauan Riau
    kecamatan polygons (`kepri_kecamatan.geojson`) using `shapely.prepared.prep(geom)`.
    Always includes `geom.representative_point()` as a guaranteed fallback so every
    kecamatan (including tiny outer islands) has >= 1 sample point.
    """
    geojson_path = _resolve_kecamatan_geojson_path()
    with open(geojson_path, "r", encoding="utf-8") as f:
        gj = json.load(f)

    all_lons: List[float] = []
    all_lats: List[float] = []
    kec_entries: List[Dict[str, Any]] = []
    seen_ids = set()

    step = KECAMATAN_MESH_STEP_DEG
    for feat in gj.get("features", []):
        props = feat.get("properties") or {}
        geom_raw = feat.get("geometry")
        if not geom_raw:
            continue

        kabkot = str(props.get("KABKOT", "")).strip().upper()
        kec_name = str(props.get("KECAMATAN", "")).strip().upper()
        region_name = str(props.get("region_name", "")).strip() or kabkot
        kec_id = f"{kabkot}_{kec_name}".replace(" ", "_")
        if kec_id in seen_ids:
            continue
        seen_ids.add(kec_id)

        geom = shape(geom_raw)
        if geom.is_empty:
            continue

        start_idx = len(all_lons)
        pts_x: List[np.ndarray] = []
        pts_y: List[np.ndarray] = []

        # Iterate over individual Polygon parts for MultiPolygons (avoids scanning open sea between islands)
        sub_polys = list(geom.geoms) if hasattr(geom, "geoms") else [geom]
        use_contains_xy = hasattr(shapely, "contains_xy")

        for poly in sub_polys:
            if poly.is_empty:
                continue
            minx, miny, maxx, maxy = poly.bounds
            x0 = math.floor(minx / step) * step
            y0 = math.floor(miny / step) * step
            xs = np.arange(x0, maxx + 1e-9, step, dtype=np.float64)
            ys = np.arange(y0, maxy + 1e-9, step, dtype=np.float64)
            if xs.size == 0 or ys.size == 0:
                continue
            xx, yy = np.meshgrid(xs, ys)
            xf = xx.ravel()
            yf = yy.ravel()
            if use_contains_xy:
                inside = shapely.contains_xy(poly, xf, yf)
                if np.any(inside):
                    pts_x.append(xf[inside])
                    pts_y.append(yf[inside])
            else:
                prepared = prep(poly)
                mask = np.fromiter(
                    (prepared.contains(Point(float(px), float(py))) for px, py in zip(xf, yf)),
                    dtype=bool,
                    count=xf.size,
                )
                if np.any(mask):
                    pts_x.append(xf[mask])
                    pts_y.append(yf[mask])

        # Guaranteed representative_point fallback for tiny islands smaller than 0.005°
        if not pts_x:
            rp = geom.representative_point()
            all_lons.append(float(rp.x))
            all_lats.append(float(rp.y))
        else:
            cx = np.concatenate(pts_x)
            cy = np.concatenate(pts_y)
            all_lons.extend(cx.tolist())
            all_lats.extend(cy.tolist())

        end_idx = len(all_lons)

        kec_entries.append({
            "kecamatan_id": kec_id,
            "kab_kota": kabkot,
            "kecamatan": kec_name,
            "region_name": region_name,
            "start_idx": start_idx,
            "end_idx": end_idx,
            "sample_points_count": end_idx - start_idx,
        })

    kec_entries.sort(key=lambda item: (item["kab_kota"], item["kecamatan"]))
    coords = np.column_stack([
        np.asarray(all_lons, dtype=np.float64),
        np.asarray(all_lats, dtype=np.float64),
    ]) if all_lons else np.empty((0, 2), dtype=np.float64)

    logger.info(
        "Built process-cached 0.005° sampling mesh: %d kecamatan, %d total sample points",
        len(kec_entries),
        coords.shape[0],
    )
    return {
        "coords": coords,
        "kecamatan": kec_entries,
    }


def _compute_idw_weights(
    src_coords: np.ndarray,
    target_coords: np.ndarray,
    k: int = IDW_K_NEIGHBORS,
    power: float = IDW_POWER,
) -> Tuple[np.ndarray, np.ndarray]:
    """
    Computes vectorized IDW (power=2, k=12) neighbor indices and normalized weights
    with exact-node distance guard (dist < 1e-9 -> weight 1.0 on exact node).
    """
    if src_coords.shape[0] == 0 or target_coords.shape[0] == 0:
        return np.empty((0, 0), dtype=np.int64), np.empty((0, 0), dtype=np.float64)

    k_eff = min(int(k), int(src_coords.shape[0]))
    tree = cKDTree(src_coords)
    dists, idxs = tree.query(target_coords, k=k_eff)

    if k_eff == 1:
        dists = dists[:, np.newaxis]
        idxs = idxs[:, np.newaxis]

    exact_mask = dists < 1e-9
    has_exact = np.any(exact_mask, axis=1)

    with np.errstate(divide="ignore", invalid="ignore"):
        raw_w = np.where(dists > 0.0, 1.0 / np.power(dists, power), 0.0)

    weights = np.zeros_like(raw_w, dtype=np.float64)
    non_exact = ~has_exact
    if np.any(non_exact):
        w_sum = np.sum(raw_w[non_exact], axis=1, keepdims=True)
        weights[non_exact] = np.where(w_sum > 0.0, raw_w[non_exact] / w_sum, 1.0 / k_eff)

    if np.any(has_exact):
        exact_rows = exact_mask[has_exact].astype(np.float64)
        weights[has_exact] = exact_rows / np.sum(exact_rows, axis=1, keepdims=True)

    return idxs.astype(np.int64), weights


@lru_cache(maxsize=8)
def _get_cached_kecamatan_idw_weights(
    mask_hash: str,
    src_coords_bytes: bytes,
    n_src: int,
) -> Tuple[np.ndarray, np.ndarray]:
    """Caches vectorized IDW weights for all ~20k Kepri 0.005° mesh points per valid grid mask."""
    mesh = get_kecamatan_sampling_mesh()
    src_coords = np.frombuffer(src_coords_bytes, dtype=np.float64).reshape((n_src, 2))
    return _compute_idw_weights(src_coords, mesh["coords"], k=IDW_K_NEIGHBORS, power=IDW_POWER)


def load_master_stations_with_coords() -> List[Dict[str, Any]]:
    """
    Loads all 57 canonical master stations with `(longitude, latitude)` from MariaDB `stations`,
    falling back cleanly to `station_metadata.parquet` if DB is unavailable (e.g. isolated unit tests).
    """
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT station_id, station_name, kabupaten, latitude, longitude
                    FROM stations
                    WHERE latitude IS NOT NULL AND longitude IS NOT NULL
                    ORDER BY station_id ASC
                    """
                )
                rows = cur.fetchall()
                if rows:
                    return [
                        {
                            "station_id": str(r["station_id"]).strip().upper(),
                            "station_name": str(r["station_name"]).strip(),
                            "kabupaten": str(r["kabupaten"]).strip(),
                            "latitude": float(r["latitude"]),
                            "longitude": float(r["longitude"]),
                        }
                        for r in rows
                    ]
    except Exception as exc:
        logger.warning("Fallback to station_metadata.parquet for station coords: %s", exc)

    df = pd.read_parquet(PATH_STATION_METADATA)
    out: List[Dict[str, Any]] = []
    for _, row in df.iterrows():
        lat_val = row.get("latitude", row.get("lat"))
        lon_val = row.get("longitude", row.get("lon"))
        if pd.isna(lat_val) or pd.isna(lon_val):
            continue
        out.append({
            "station_id": str(row["station_id"]).strip().upper(),
            "station_name": str(row["station_name"]).strip(),
            "kabupaten": str(row.get("regency", row.get("kabupaten", ""))).strip(),
            "latitude": float(lat_val),
            "longitude": float(lon_val),
        })
    return out


def extract_mat_to_stations_and_kecamatan(
    content_bytes: bytes,
    filename: str,
    resolution: Optional[str] = None,
    target_period: Optional[str] = None,
    vintage_date: Optional[str] = None,
    model_source: Optional[str] = None,
    stations_override: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Full pure-Python extraction pipeline:
    1. Auto-detects/validates filename metadata.
    2. Reads 3D ensemble `.mat` grid (N, 62, 176), scales to mm, computes ens_mean + probability fields.
    3. Crops valid 0.40° nodes to Kepulauan Riau buffer [101.0..111.5E, -3.0..7.0N].
    4. Runs vectorized IDW (power=2, k=12) for:
       - Level A: 57 master stations
       - Level B: 80 Kepri kecamatan (0.005° sampling mesh, zonal max for probs & zonal mean/max for ens_mean)
    """
    meta = resolve_mat_metadata(
        filename=filename,
        resolution=resolution,
        target_period=target_period,
        vintage_date=vintage_date,
        model_source=model_source,
    )
    rain_mm, grid_info = load_mat_ensemble_grid(content_bytes)
    profile = get_grid_profile((grid_info["nlat"], grid_info["nlon"]))
    lats, lons = build_grid_axes(profile)
    fields, valid_mask = compute_ensemble_fields(rain_mm, grid_profile=profile)

    lon_grid, lat_grid = np.meshgrid(lons, lats)
    kepri_mask = (
        valid_mask
        & (lon_grid >= KEPRI_LON_MIN) & (lon_grid <= KEPRI_LON_MAX)
        & (lat_grid >= KEPRI_LAT_MIN) & (lat_grid <= KEPRI_LAT_MAX)
    )
    src_r, src_c = np.where(kepri_mask)
    if len(src_r) < 1:
        raise ValueError("Tidak ada titik grid valid dalam cakupan wilayah Kepulauan Riau pada berkas .mat.")

    src_coords = np.column_stack([lons[src_c], lats[src_r]]).astype(np.float64)
    # Stack all 14 fields into matrix (N_src, N_fields) for a single vectorized pass
    src_field_matrix = np.column_stack([
        fields[k][src_r, src_c] for k in ALL_FIELD_KEYS
    ]).astype(np.float64)

    # --- LEVEL A: 57 MASTER STATIONS (AIITools v1.5 Multi-Grid Nearest Neighbor + Coastal Sea Fallback) ---
    stations = stations_override if stations_override is not None else load_master_stations_with_coords()
    prob_thresholds_lt: Tuple[Tuple[str, float], ...] = (
        ("pb20", 20.0),
        ("pb50", 50.0),
        ("pb100", 100.0),
        ("pb150", 150.0),
        ("pb200", 200.0),
    )
    prob_thresholds_ge: Tuple[Tuple[str, float], ...] = (
        ("pa50", 50.0),
        ("pa100", 100.0),
        ("pa150", 150.0),
        ("pa200", 200.0),
        ("pa250", 250.0),
        ("pa300", 300.0),
        ("pa400", 400.0),
        ("pa500", 500.0),
    )

    nlat, nlon = profile["nlat"], profile["nlon"]
    lat_start, lat_step = profile["lat_start"], profile["lat_step"]
    lon_start, lon_step = profile["lon_start"], profile["lon_step"]
    c_min = 1 if profile["zero_pad_col0"] else 0

    valid_kepri_tree: Optional[cKDTree] = None
    coastal_fallback_count = 0

    station_records: List[Dict[str, Any]] = []
    for stn in stations:
        lat = float(stn["latitude"])
        lon = float(stn["longitude"])
        r = int(np.clip(np.rint((lat - lat_start) / lat_step), 0, nlat - 1))
        c = int(np.clip(np.rint((lon - lon_start) / lon_step), c_min, nlon - 1))

        sea_fallback = False
        sea_fallback_dist_deg = 0.0
        members = rain_mm[:, r, c]

        # Graceful nearest-valid-land fallback when a coastal station lands on a NaN/sea pixel (e.g. 5 km blending)
        if (not bool(valid_mask[r, c])) or (not bool(np.all(np.isfinite(members)))):
            if valid_kepri_tree is None:
                valid_kepri_tree = cKDTree(src_coords)
            dist_deg, nearest_idx = valid_kepri_tree.query([lon, lat], k=1)
            fb_r = int(src_r[int(nearest_idx)])
            fb_c = int(src_c[int(nearest_idx)])
            sea_fallback = True
            sea_fallback_dist_deg = round(float(dist_deg), 5)
            coastal_fallback_count += 1
            if sea_fallback_dist_deg > COASTAL_FALLBACK_MAX_DEG:
                logger.warning(
                    "Coastal sea-mask fallback for %s (%s) exceeded %.2f deg (used nearest valid land %.4f deg away at cell (%d,%d))",
                    stn["station_id"],
                    stn["station_name"],
                    COASTAL_FALLBACK_MAX_DEG,
                    sea_fallback_dist_deg,
                    fb_r,
                    fb_c,
                )
            r, c = fb_r, fb_c
            members = rain_mm[:, r, c]

        rec: Dict[str, Any] = {
            "station_id": stn["station_id"],
            "station_name": stn["station_name"],
            "kabupaten": stn["kabupaten"],
            "latitude": lat,
            "longitude": lon,
            "grid_row": r,
            "grid_col": c,
            "grid_lat": round(float(lats[r]), 4),
            "grid_lon": round(float(lons[c]), 4),
            "sea_fallback": sea_fallback,
            "sea_fallback_dist_deg": sea_fallback_dist_deg,
            "ens_mean": round(max(0.0, float(np.mean(members))), 4),
        }
        for f_name, thresh in prob_thresholds_lt:
            rec[f_name] = round(min(100.0, max(0.0, float(np.mean(members < thresh) * 100.0))), 2)
        for f_name, thresh in prob_thresholds_ge:
            rec[f_name] = round(min(100.0, max(0.0, float(np.mean(members >= thresh) * 100.0))), 2)
        station_records.append(rec)

    if coastal_fallback_count > 0:
        logger.info(
            "ECMWF .mat [%s] applied nearest-valid-land coastal fallback for %d/%d stations",
            profile["profile_id"],
            coastal_fallback_count,
            len(station_records),
        )

    # --- LEVEL B: 80 KECAMATAN (0.005° ZONAL IDW) ---
    mesh = get_kecamatan_sampling_mesh()
    mask_hash = hashlib.md5(
        f"{profile['profile_id']}:".encode("ascii") + kepri_mask.tobytes()
    ).hexdigest()
    kec_idxs, kec_weights = _get_cached_kecamatan_idw_weights(
        mask_hash,
        src_coords.tobytes(),
        int(src_coords.shape[0]),
    )
    mesh_vals = np.sum(
        kec_weights[:, :, np.newaxis] * src_field_matrix[kec_idxs],
        axis=1,
    )

    kecamatan_records: List[Dict[str, Any]] = []
    for k_meta in mesh["kecamatan"]:
        s_i = k_meta["start_idx"]
        e_i = k_meta["end_idx"]
        sub = mesh_vals[s_i:e_i]
        ens_slice = sub[:, 0]
        rec_k: Dict[str, Any] = {
            "kecamatan_id": k_meta["kecamatan_id"],
            "kab_kota": k_meta["kab_kota"],
            "kecamatan": k_meta["kecamatan"],
            "region_name": k_meta["region_name"],
            "sample_points_count": k_meta["sample_points_count"],
            "ens_mean": round(max(0.0, float(np.mean(ens_slice))), 4),
            "ens_max": round(max(0.0, float(np.max(ens_slice))), 4),
        }
        for f_idx, f_name in enumerate(ALL_PROB_FIELDS, start=1):
            # Conservative peak-hazard zonal maximum matching ArcGIS IDW early-warning maps
            rec_k[f_name] = round(min(100.0, max(0.0, float(np.max(sub[:, f_idx])))), 2)
        kecamatan_records.append(rec_k)

    # Preview summary statistics
    ens_means = [r["ens_mean"] for r in kecamatan_records] or [0.0]
    preview_stats = {
        "grid_profile": profile["profile_id"],
        "grid_label": profile["label"],
        "resolution_deg": profile["resolution_deg"],
        "lat_orientation": profile["lat_orientation"],
        "ens_mean_min_mm": round(min(ens_means), 2),
        "ens_mean_max_mm": round(max(ens_means), 2),
        "max_pb20_pct": round(max((r["pb20"] for r in kecamatan_records), default=0.0), 2),
        "max_pa50_pct": round(max((r["pa50"] for r in kecamatan_records), default=0.0), 2),
        "max_pa100_pct": round(max((r["pa100"] for r in kecamatan_records), default=0.0), 2),
        "max_pa150_pct": round(max((r["pa150"] for r in kecamatan_records), default=0.0), 2),
        "max_pa200_pct": round(max((r["pa200"] for r in kecamatan_records), default=0.0), 2),
        "max_pa300_pct": round(max((r["pa300"] for r in kecamatan_records), default=0.0), 2),
        "max_pa400_pct": round(max((r["pa400"] for r in kecamatan_records), default=0.0), 2),
        "max_pa500_pct": round(max((r["pa500"] for r in kecamatan_records), default=0.0), 2),
        "kecamatan_pb20_gt70": sum(1 for r in kecamatan_records if r["pb20"] > 70.0),
        "kecamatan_pa150_gt50": sum(1 for r in kecamatan_records if r["pa150"] > 50.0),
        "kecamatan_pa200_gt50": sum(1 for r in kecamatan_records if r["pa200"] > 50.0),
        "kecamatan_pa300_gt50": sum(1 for r in kecamatan_records if r["pa300"] > 50.0),
        "kepri_valid_grid_nodes": int(src_coords.shape[0]),
        "coastal_sea_fallback_count": coastal_fallback_count,
    }

    return {
        "meta": meta,
        "grid_info": grid_info,
        "stations": station_records,
        "kecamatan": kecamatan_records,
        "preview_stats": preview_stats,
    }


# ==============================================================================
# 4. DATABASE SCHEMA & ATOMIC PERSISTENCE
# ==============================================================================
def ensure_kecamatan_forecast_table() -> None:
    """Idempotently creates `cews_forecast_kecamatan_snapshot` in MariaDB."""
    global _KECAMATAN_TABLE_READY
    if _KECAMATAN_TABLE_READY:
        return
    with _KECAMATAN_TABLE_LOCK:
        if _KECAMATAN_TABLE_READY:
            return
        ddl = """
        CREATE TABLE IF NOT EXISTS cews_forecast_kecamatan_snapshot (
            id                  BIGINT UNSIGNED   NOT NULL AUTO_INCREMENT,
            vintage_date        DATE              NOT NULL,
            target_period       VARCHAR(32)       NOT NULL,
            resolution          VARCHAR(20)       NOT NULL DEFAULT 'DASARIAN',
            model_source        VARCHAR(40)       NOT NULL DEFAULT 'ECMWF-COR',
            kab_kota            VARCHAR(64)       NOT NULL,
            kecamatan           VARCHAR(100)      NOT NULL,
            kecamatan_id        VARCHAR(128)      NOT NULL,
            ens_mean            DECIMAL(10,4)     NOT NULL DEFAULT 0.0000,
            ens_max             DECIMAL(10,4)     NOT NULL DEFAULT 0.0000,
            pb20                DECIMAL(5,2)      NOT NULL DEFAULT 0.00,
            pb50                DECIMAL(5,2)      NOT NULL DEFAULT 0.00,
            pb100               DECIMAL(5,2)      NOT NULL DEFAULT 0.00,
            pb150               DECIMAL(5,2)      NOT NULL DEFAULT 0.00,
            pb200               DECIMAL(5,2)      NOT NULL DEFAULT 0.00,
            pa50                DECIMAL(5,2)      NOT NULL DEFAULT 0.00,
            pa100               DECIMAL(5,2)      NOT NULL DEFAULT 0.00,
            pa150               DECIMAL(5,2)      NOT NULL DEFAULT 0.00,
            pa200               DECIMAL(5,2)      NOT NULL DEFAULT 0.00,
            pa250               DECIMAL(5,2)      NOT NULL DEFAULT 0.00,
            pa300               DECIMAL(5,2)      NOT NULL DEFAULT 0.00,
            pa400               DECIMAL(5,2)      NOT NULL DEFAULT 0.00,
            pa500               DECIMAL(5,2)      NOT NULL DEFAULT 0.00,
            sample_points_count INT UNSIGNED      NOT NULL DEFAULT 1,
            source_filename     VARCHAR(255)      NOT NULL,
            uploaded_by         VARCHAR(100)      NOT NULL DEFAULT 'klimatkepri',
            created_at          DATETIME          NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at          DATETIME          NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            UNIQUE KEY uq_fc_kec_vintage_target (vintage_date, target_period, resolution, kab_kota, kecamatan),
            INDEX idx_fc_kec_target_res_vintage (target_period, resolution, vintage_date),
            INDEX idx_fc_kec_id_target (kecamatan_id, target_period, resolution)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
        """
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(ddl)
            conn.commit()
        _KECAMATAN_TABLE_READY = True


def ingest_ecmwf_mat_files(
    files_payload: Sequence[Tuple[str, bytes]],
    model_source: Optional[str] = None,
    resolution_override: Optional[str] = None,
    target_period_override: Optional[str] = None,
    vintage_date_override: Optional[str] = None,
    uploaded_by: str = "klimatkepri",
) -> Dict[str, Any]:
    """
    Extracts and atomically persists one or more ECMWF `.mat` files into:
      1. `cews_forecast_snapshot` (57 stations, all resolution-appropriate probabilities)
      2. `cews_forecast_deterministic_snapshot` (57 stations, ENSMEAN in mm)
      3. `cews_forecast_kecamatan_snapshot` (80 kecamatan, zonal max probs + zonal mean/max ENSMEAN)
      4. `cews_ingestion_history` (audit record per batch)
    Fully idempotent on `(vintage_date, target_period, resolution)`.
    """
    if not files_payload:
        raise ValueError("Minimal satu berkas .mat harus diunggah.")

    from backend.ecmwf_forecast_service import ensure_deterministic_forecast_table

    ensure_deterministic_forecast_table()
    ensure_kecamatan_forecast_table()

    # Single-file overrides apply only when 1 file is uploaded or when user explicitly provides them
    extracted_batches: List[Tuple[Dict[str, Any], bytes]] = []
    for fname, fbytes in files_payload:
        if not str(fname).lower().endswith(".mat"):
            raise ValueError(f"Berkas '{fname}' bukan file MATLAB (.mat).")
        extracted = extract_mat_to_stations_and_kecamatan(
            content_bytes=fbytes,
            filename=fname,
            resolution=resolution_override if len(files_payload) == 1 else (resolution_override or None),
            target_period=target_period_override if len(files_payload) == 1 else None,
            vintage_date=vintage_date_override or None,
            model_source=model_source or "ECMWF-COR",
        )
        extracted_batches.append((extracted, fbytes))

    release_group_id = f"MATREL-{uuid.uuid4().hex[:12].upper()}"
    batch_id = f"MAT-{uuid.uuid4().hex[:12].upper()}"
    results_per_file: List[Dict[str, Any]] = []

    conn = get_raw_connection()
    conn.autocommit(False)
    conn.begin()
    try:
        with conn.cursor() as cur:
            total_prob_rows = 0
            total_det_rows = 0
            total_kec_rows = 0

            for extracted, fbytes in extracted_batches:
                meta = extracted["meta"]
                res = meta["resolution"]
                t_year = meta["target_year"]
                t_month = meta["target_month"]
                t_das = meta["target_dasarian"]
                tp = meta["target_period"]
                v_date = meta["vintage_date"]
                src_model = meta["model_source"]
                fname = meta["filename"][:255]

                prob_fields = DASARIAN_PROB_FIELDS if res == "DASARIAN" else BULANAN_PROB_FIELDS

                # 1. Upsert 57 stations -> cews_forecast_snapshot
                prob_params_batch = []
                for stn in extracted["stations"]:
                    sid = stn["station_id"]
                    for p_key in prob_fields:
                        prob_params_batch.append((
                            sid, res, t_year, t_month, t_das,
                            v_date, p_key, stn[p_key], fname,
                            release_group_id, batch_id,
                        ))

                cur.executemany(
                    """
                    INSERT INTO cews_forecast_snapshot
                    (station_id, forecast_resolution, target_year, target_month, target_dasarian,
                     issue_date, forecast_parameter, probability_value, source_file,
                     release_group_id, ingestion_batch_id, snapshot_timestamp)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
                    ON DUPLICATE KEY UPDATE
                        probability_value = VALUES(probability_value),
                        source_file = VALUES(source_file),
                        release_group_id = VALUES(release_group_id),
                        ingestion_batch_id = VALUES(ingestion_batch_id),
                        snapshot_timestamp = CURRENT_TIMESTAMP;
                    """,
                    prob_params_batch,
                )
                total_prob_rows += len(prob_params_batch)

                # 2. Upsert 57 stations -> cews_forecast_deterministic_snapshot (ENSMEAN)
                grid_var_name = str(
                    (extracted.get("grid_info") or {}).get("variable_name") or "tpOriGrid"
                )[:100]
                det_params_batch = [
                    (
                        stn["station_id"], res, v_date, t_year, t_month, t_das,
                        stn["ens_mean"], "REGULAR", fname, grid_var_name,
                        src_model, release_group_id, batch_id,
                    )
                    for stn in extracted["stations"]
                ]
                cur.executemany(
                    """
                    INSERT INTO cews_forecast_deterministic_snapshot
                    (station_id, forecast_resolution, issue_date, target_year, target_month, target_dasarian,
                     forecast_variable, value_mm, unit, adjustment_status, source_file, source_sheet,
                     source_column, release_group_id, ingestion_batch_id, is_voided)
                    VALUES (%s, %s, %s, %s, %s, %s, 'ENSMEAN', %s, 'mm', %s, %s, %s, %s, %s, %s, 0)
                    ON DUPLICATE KEY UPDATE
                        value_mm = VALUES(value_mm),
                        adjustment_status = VALUES(adjustment_status),
                        source_file = VALUES(source_file),
                        source_sheet = VALUES(source_sheet),
                        source_column = VALUES(source_column),
                        release_group_id = VALUES(release_group_id),
                        ingestion_batch_id = VALUES(ingestion_batch_id),
                        is_voided = 0,
                        void_reason = NULL,
                        voided_by = NULL,
                        voided_at = NULL;
                    """,
                    det_params_batch,
                )
                total_det_rows += len(det_params_batch)

                # 3. Upsert 80 kecamatan -> cews_forecast_kecamatan_snapshot
                kec_params_batch = [
                    (
                        v_date, tp, res, src_model,
                        k["kab_kota"], k["kecamatan"], k["kecamatan_id"],
                        k["ens_mean"], k["ens_max"],
                        k["pb20"], k["pb50"], k["pb100"], k["pb150"], k["pb200"],
                        k["pa50"], k["pa100"], k["pa150"], k["pa200"], k["pa250"],
                        k["pa300"], k["pa400"], k["pa500"],
                        k["sample_points_count"], fname, uploaded_by,
                    )
                    for k in extracted["kecamatan"]
                ]
                cur.executemany(
                    """
                    INSERT INTO cews_forecast_kecamatan_snapshot
                    (vintage_date, target_period, resolution, model_source,
                     kab_kota, kecamatan, kecamatan_id,
                     ens_mean, ens_max,
                     pb20, pb50, pb100, pb150, pb200,
                     pa50, pa100, pa150, pa200, pa250, pa300, pa400, pa500,
                     sample_points_count, source_filename, uploaded_by)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON DUPLICATE KEY UPDATE
                        model_source = VALUES(model_source),
                        kecamatan_id = VALUES(kecamatan_id),
                        ens_mean = VALUES(ens_mean),
                        ens_max = VALUES(ens_max),
                        pb20 = VALUES(pb20),
                        pb50 = VALUES(pb50),
                        pb100 = VALUES(pb100),
                        pb150 = VALUES(pb150),
                        pb200 = VALUES(pb200),
                        pa50 = VALUES(pa50),
                        pa100 = VALUES(pa100),
                        pa150 = VALUES(pa150),
                        pa200 = VALUES(pa200),
                        pa250 = VALUES(pa250),
                        pa300 = VALUES(pa300),
                        pa400 = VALUES(pa400),
                        pa500 = VALUES(pa500),
                        sample_points_count = VALUES(sample_points_count),
                        source_filename = VALUES(source_filename),
                        uploaded_by = VALUES(uploaded_by),
                        updated_at = CURRENT_TIMESTAMP;
                    """,
                    kec_params_batch,
                )
                total_kec_rows += len(kec_params_batch)

                # 4. Audit entry in cews_ingestion_history
                sha256_hex = hashlib.sha256(fbytes).hexdigest()
                cur.execute(
                    """
                    INSERT INTO cews_ingestion_history
                    (batch_id, data_type, file_name, file_size_bytes, file_sha256,
                     date_range_start, date_range_end, target_period,
                     total_records, new_records, updated_records, identical_records,
                     rejected_records, status, parser_version, approval_scope, operator, notes)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 0, 0, 0, 'COMMITTED', %s, %s, %s, %s);
                    """,
                    (
                        f"{batch_id}-{len(results_per_file)+1}",
                        f"ECMWF_MAT_{res}",
                        fname,
                        len(fbytes),
                        sha256_hex,
                        v_date,
                        v_date,
                        tp,
                        len(prob_params_batch) + len(det_params_batch) + len(kec_params_batch),
                        len(extracted["stations"]) + len(extracted["kecamatan"]),
                        MAT_PARSER_VERSION,
                        f"{src_model} | {STATION_EXTRACTION_METHOD} ({len(extracted['stations'])} Pos) & {KECAMATAN_EXTRACTION_METHOD} ({len(extracted['kecamatan'])} Kec)",
                        uploaded_by,
                        json.dumps({
                            "release_group_id": release_group_id,
                            "model_source": src_model,
                            "grid_profile": extracted["grid_info"]["grid_profile"],
                            "resolution_deg": extracted["grid_info"]["resolution_deg"],
                            "lat_orientation": extracted["grid_info"]["lat_orientation"],
                            "ensemble_members": extracted["grid_info"]["ensemble_members"],
                            "orientation": extracted["grid_info"]["orientation"],
                            "station_extraction_method": extracted["grid_info"]["station_extraction_method"],
                            "kecamatan_extraction_method": extracted["grid_info"]["kecamatan_extraction_method"],
                            "preview_stats": extracted["preview_stats"],
                        }, ensure_ascii=False),
                    ),
                )

                results_per_file.append({
                    "filename": meta["filename"],
                    "resolution": res,
                    "target_period": tp,
                    "vintage_date": v_date,
                    "model_source": src_model,
                    "grid_profile": extracted["grid_info"]["grid_profile"],
                    "grid_label": extracted["grid_info"]["grid_label"],
                    "resolution_deg": extracted["grid_info"]["resolution_deg"],
                    "lat_orientation": extracted["grid_info"]["lat_orientation"],
                    "ensemble_members": extracted["grid_info"]["ensemble_members"],
                    "orientation": extracted["grid_info"]["orientation"],
                    "station_extraction_method": STATION_EXTRACTION_METHOD,
                    "kecamatan_extraction_method": KECAMATAN_EXTRACTION_METHOD,
                    "stations_saved": len(extracted["stations"]),
                    "kecamatan_saved": len(extracted["kecamatan"]),
                    "prob_records_written": len(prob_params_batch),
                    "det_records_written": len(det_params_batch),
                    "preview_stats": extracted["preview_stats"],
                })

        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return {
        "status": "SUCCESS",
        "batch_id": batch_id,
        "release_group_id": release_group_id,
        "files_processed": len(results_per_file),
        "total_prob_records": total_prob_rows,
        "total_det_records": total_det_rows,
        "total_kecamatan_records": total_kec_rows,
        "files": results_per_file,
    }


# ==============================================================================
# 5. KECAMATAN GRID FORECAST QUERIES
# ==============================================================================
def get_kecamatan_forecast_snapshot(
    target_period: str,
    vintage_date: Optional[str] = None,
    resolution: str = "DASARIAN",
    cutoff_date: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Retrieves the 80-kecamatan `.mat` IDW grid forecast rows for `(target_period, resolution)`
    using the requested `vintage_date` or the latest eligible vintage (<= cutoff_date when available,
    otherwise latest available vintage).
    """
    ensure_kecamatan_forecast_table()
    res = str(resolution or "DASARIAN").strip().upper()
    tp = str(target_period or "").strip()
    if not tp:
        return {"available": False, "target_period": "", "resolution": res, "vintage_date": None, "available_vintages": [], "items": []}

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT DISTINCT DATE_FORMAT(vintage_date, '%%Y-%%m-%%d') AS vdate
                FROM cews_forecast_kecamatan_snapshot
                WHERE target_period = %s AND resolution = %s
                ORDER BY vintage_date DESC
                """,
                (tp, res),
            )
            vintages = [str(r["vdate"]) for r in cur.fetchall()]
            if not vintages:
                return {
                    "available": False,
                    "target_period": tp,
                    "resolution": res,
                    "vintage_date": None,
                    "available_vintages": [],
                    "items": [],
                }

            selected_v: Optional[str] = None
            if vintage_date:
                req_v = str(vintage_date).strip()[:10]
                if req_v in vintages:
                    selected_v = req_v
            if selected_v is None and cutoff_date:
                c_str = str(cutoff_date).strip()[:10]
                eligible = [v for v in vintages if v <= c_str]
                selected_v = eligible[0] if eligible else vintages[0]
            if selected_v is None:
                selected_v = vintages[0]

            cur.execute(
                """
                SELECT
                    DATE_FORMAT(vintage_date, '%%Y-%%m-%%d') AS vintage_date,
                    target_period, resolution, model_source,
                    kab_kota, kecamatan, kecamatan_id,
                    ens_mean, ens_max,
                    pb20, pb50, pb100, pb150, pb200,
                    pa50, pa100, pa150, pa200, pa250, pa300, pa400, pa500,
                    sample_points_count, source_filename, uploaded_by,
                    DATE_FORMAT(updated_at, '%%Y-%%m-%%d %%H:%%i:%%s') AS updated_at
                FROM cews_forecast_kecamatan_snapshot
                WHERE target_period = %s AND resolution = %s AND vintage_date = %s
                ORDER BY kab_kota ASC, kecamatan ASC
                """,
                (tp, res, selected_v),
            )
            rows = cur.fetchall()

    items: List[Dict[str, Any]] = []
    for r in rows:
        items.append({
            "vintage_date": str(r["vintage_date"]),
            "target_period": str(r["target_period"]),
            "resolution": str(r["resolution"]),
            "model_source": str(r["model_source"]),
            "kab_kota": str(r["kab_kota"]),
            "kecamatan": str(r["kecamatan"]),
            "kecamatan_id": str(r["kecamatan_id"]),
            "ens_mean": float(r["ens_mean"]),
            "ens_max": float(r["ens_max"]),
            "pb20": float(r["pb20"]),
            "pb50": float(r["pb50"]),
            "pb100": float(r["pb100"]),
            "pb150": float(r["pb150"]),
            "pb200": float(r["pb200"]),
            "pa50": float(r["pa50"]),
            "pa100": float(r["pa100"]),
            "pa150": float(r["pa150"]),
            "pa200": float(r["pa200"]),
            "pa250": float(r["pa250"]),
            "pa300": float(r["pa300"]),
            "pa400": float(r["pa400"]),
            "pa500": float(r["pa500"]),
            "sample_points_count": int(r["sample_points_count"] or 1),
            "source_filename": str(r["source_filename"]),
            "uploaded_by": str(r["uploaded_by"]),
            "updated_at": str(r["updated_at"]) if r.get("updated_at") else None,
        })

    return {
        "available": len(items) > 0,
        "target_period": tp,
        "resolution": res,
        "vintage_date": selected_v,
        "available_vintages": vintages,
        "total_kecamatan": len(items),
        "model_source": items[0]["model_source"] if items else None,
        "source_filename": items[0]["source_filename"] if items else None,
        "items": items,
    }


def get_kecamatan_forecast_map(
    target_period: str,
    vintage_date: Optional[str] = None,
    resolution: str = "DASARIAN",
    cutoff_date: Optional[str] = None,
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """
    Returns `(by_kecamatan_id, meta_dict)` for fast O(1) lookup during 80-kecamatan
    PDCHT and PDKM recommendation computation.
    """
    bundle = get_kecamatan_forecast_snapshot(
        target_period=target_period,
        vintage_date=vintage_date,
        resolution=resolution,
        cutoff_date=cutoff_date,
    )
    by_id: Dict[str, Dict[str, Any]] = {}
    for item in bundle.get("items", []):
        kid = str(item["kecamatan_id"]).strip().upper()
        by_id[kid] = item
    meta = {
        "available": bundle.get("available", False),
        "vintage_date": bundle.get("vintage_date"),
        "model_source": bundle.get("model_source"),
        "source_filename": bundle.get("source_filename"),
        "total_kecamatan": bundle.get("total_kecamatan", 0),
        "available_vintages": bundle.get("available_vintages", []),
    }
    return by_id, meta
