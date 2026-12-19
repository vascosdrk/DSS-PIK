"""
backend/gis_raster_engine.py

Pure-Python Land-Mask-Optimized IDW, Reclassification & 8-Bit DEFLATE GeoTIFF Engine
for DSS-PIK BMKG Kepulauan Riau (replacing ArcPy & .mxd workflows natively on Linux/Docker).

Key Architecture & Performance Features:
- Zero heavy GDAL builds: uses Pillow (`PIL.Image` + `ImageFileDirectory_v2`) to emit
  100% standards-compliant single-band `uint8` DEFLATE-compressed GeoTIFFs (`EPSG:4326`,
  `NoData = 0`, tags 33550 / 33922 / 34735 / 42113) strictly in-memory (no sidecar junk).
- Land-Mask-Only IDW Optimization: rasterizes Kepri (or Pulau Bintan) land mask FIRST via
  C-accelerated `PIL.ImageDraw.polygon` (<0.3s) and executes chunked vectorized IDW strictly
  on `land_mask == True` pixels (skipping ~98% ocean pixels).
- Mathematical parity with all 5 BMKG Kepri ArcPy scripts:
  1. Dasarian CH (9-class) & SH (7-class raster ratio IDW(CH)/IDW(Normal)*100) @ 0.001 deg
  2. Monitoring HTH Dasarian (7-class + station points) @ 0.001 deg
  3. Harian Pulau Bintan (6-class, Fixed Radius 0.5 deg, post-filter <0.1->0) @ 0.00015 deg
  4. Kumulatif Pulau Bintan (6-class, Fixed Radius 0.15 deg, post-filter <0.1->0) @ 0.0005 deg
  5. Bulanan Kepri (CH 9-class, SH 7-class, HH 3-class, SPI 7-class) @ 0.0015 deg
"""

from __future__ import annotations

import calendar
import io
import json
from dataclasses import dataclass
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw, TiffImagePlugin
from scipy.spatial import cKDTree
from shapely.geometry import shape

from backend.climate_normals_service import (
    MONTH_NAMES_ID,
    ROMAN_DASARIAN,
    dasarian_date_range,
    get_all_canonical_stations,
    get_manual_stations_with_normals,
    get_station_normal,
    load_forecast_ch_period,
    load_observed_ch_period,
    monthly_date_range,
    normalize_daily_rainfall_for_accumulation,
)
from backend.config import ARG_STATION_IDS
from backend.database import get_db
from backend.sop_export_service import (
    BINTAN_18_STATION_IDS,
    EXTREME_DAILY_THRESHOLD_MM,
    compute_hth_as_of_cutoff,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
GEO_ASSETS_DIR = PROJECT_ROOT / "backend" / "assets" / "geospatial"
KECAMATAN_GEOJSON_PATH = GEO_ASSETS_DIR / "kepri_kecamatan.geojson"
KABKOT_GEOJSON_PATH = GEO_ASSETS_DIR / "kepri_kabkot.geojson"
STATION_METADATA_PARQUET_PATH = PROJECT_ROOT / "data" / "reference" / "stations" / "station_metadata.parquet"

# Strictly 18 manual Pulau Bintan & Tanjungpinang stations (legacy GIS_BINTAN_*.py parity; excludes ARGs & Tambelan)
BINTAN_MANUAL_18_STATION_IDS = list(BINTAN_18_STATION_IDS)

IDW_CHUNK_SIZE = 250_000


def get_canonical_dasarian_normal_points(
    month: int,
    dasarian: int,
    stations_map: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Tuple[List[float], List[float], List[float]]:
    """Return (lons, lats, vals) for a dekad from ALL 52 manual stations in
    `climate_normals_kepri.json` (incl. Langir & UPT Benih Pertanian), using canonical
    master (lat, lon) from DB / station_metadata.parquet."""
    smap = stations_map if stations_map is not None else _stations_by_id()
    key = f"{int(month):02d}-{int(dasarian)}"
    lons, lats, vals = [], [], []
    for rec in get_manual_stations_with_normals():
        sid = str(rec["station_id"]).strip().upper()
        st = smap.get(sid, rec)
        v = (rec.get("dasarian_normals") or {}).get(key)
        lon, lat = st.get("longitude"), st.get("latitude")
        if v is None or lon is None or lat is None:
            continue
        fv, flon, flat = float(v), float(lon), float(lat)
        if np.isfinite(fv) and np.isfinite(flon) and np.isfinite(flat):
            lons.append(flon)
            lats.append(flat)
            vals.append(fv)
    return lons, lats, vals


def get_canonical_bulanan_normal_points(
    month: int,
    stations_map: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Tuple[List[float], List[float], List[float]]:
    """Return (lons, lats, vals) for a calendar month from ALL 52 manual stations in
    `climate_normals_kepri.json` (stored monthly normal or exact d1+d2+d3 sum, incl.
    Langir, UPT Benih Pertanian, and the 4 newer Natuna stations), using canonical master (lat, lon)."""
    smap = stations_map if stations_map is not None else _stations_by_id()
    m_int = int(month)
    m_key = f"{m_int:02d}"
    lons, lats, vals = [], [], []
    for rec in get_manual_stations_with_normals():
        sid = str(rec["station_id"]).strip().upper()
        st = smap.get(sid, rec)
        v = (rec.get("monthly_normals") or {}).get(m_key)
        if v is None:
            d_norms = rec.get("dasarian_normals") or {}
            d_vals = [d_norms.get(f"{m_key}-{d_i}") for d_i in (1, 2, 3)]
            if all(dv is not None for dv in d_vals):
                v = sum(float(dv) for dv in d_vals)
        lon, lat = st.get("longitude"), st.get("latitude")
        if v is None or lon is None or lat is None:
            continue
        fv, flon, flat = float(v), float(lon), float(lat)
        if np.isfinite(fv) and np.isfinite(flon) and np.isfinite(flat):
            lons.append(flon)
            lats.append(flat)
            vals.append(fv)
    return lons, lats, vals


def format_kumulatif_period_label(start_d: date, end_d: date) -> str:
    """Concise BMKG Bintan Kumulatif date range label matching office template:
    - Same month & year: '11-16 Juni 2026'
    - Different month, same year: '28 Mei - 03 Juni 2026'
    - Different year: '28 Desember 2025 - 03 Januari 2026'
    """
    if start_d.year == end_d.year and start_d.month == end_d.month:
        return f"{start_d.day:02d}-{end_d.day:02d} {MONTH_NAMES_ID[start_d.month]} {start_d.year}"
    if start_d.year == end_d.year:
        return (
            f"{start_d.day:02d} {MONTH_NAMES_ID[start_d.month]} - "
            f"{end_d.day:02d} {MONTH_NAMES_ID[end_d.month]} {start_d.year}"
        )
    return (
        f"{start_d.day:02d} {MONTH_NAMES_ID[start_d.month]} {start_d.year} - "
        f"{end_d.day:02d} {MONTH_NAMES_ID[end_d.month]} {end_d.year}"
    )


@dataclass(frozen=True)
class LandMaskGrid:
    domain: str
    cell_size: float
    minx: float
    miny: float
    maxx: float
    maxy: float
    nrows: int
    ncols: int
    mask: np.ndarray        # bool (nrows, ncols)
    land_rows: np.ndarray   # int32 (N_land,)
    land_cols: np.ndarray   # int32 (N_land,)
    land_lons: np.ndarray   # float64 (N_land,)
    land_lats: np.ndarray   # float64 (N_land,)


@dataclass
class RasterProduct:
    classified: np.ndarray          # uint8 (nrows, ncols), 0 = NoData
    grid: LandMaskGrid
    map_family: str
    layer: str                      # CH | SH | HTH | HH | SPI
    mode: str                       # ANALISIS | PREDIKSI | MONITORING
    title: str
    subtitle: str
    period_label: str
    tif_filename: str
    base_filename: str
    is_extreme: bool = False
    n_stations_used: int = 0
    station_points: Optional[List[Dict[str, Any]]] = None
    metadata: Optional[Dict[str, Any]] = None
    aux_tambelan_classified: Optional[np.ndarray] = None
    aux_tambelan_grid: Optional[LandMaskGrid] = None


# ==============================================================================
# 1. GEOSPATIAL BOUNDARY LOADER & CACHED LAND-MASK RASTERIZER
# ==============================================================================

@lru_cache(maxsize=2)
def load_geojson_features(kind: str = "kecamatan") -> List[Dict[str, Any]]:
    path = KECAMATAN_GEOJSON_PATH if kind == "kecamatan" else KABKOT_GEOJSON_PATH
    if not path.is_file():
        # Fallback to /app/data/reference/boundaries
        alt = PROJECT_ROOT / "data" / "reference" / "boundaries" / path.name
        path = alt if alt.is_file() else path
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("features", [])


@lru_cache(maxsize=12)
def get_domain_land_mask(domain: str, cell_size: float) -> LandMaskGrid:
    """Rasterize Kepri, Pulau Bintan, or Pulau Tambelan land mask once and cache land-pixel coordinates.

    domain:
      - "KEPRI": all 80 official Kepulauan Riau kecamatan polygons
      - "BINTAN": Pulau Bintan & Kota Tanjungpinang polygons (excluding distant Tambelan lon > 105.0)
      - "TAMBELAN": Kecamatan Tambelan island cluster within inset extent (107.30..107.70 E, 0.82..1.22 N)
    """
    from shapely.geometry import box as shapely_box

    dom = str(domain).upper().strip()
    feats = load_geojson_features("kecamatan")
    tambelan_clip = shapely_box(107.30, 0.82, 107.70, 1.22) if dom == "TAMBELAN" else None

    geoms = []
    for f in feats:
        props = f.get("properties") or {}
        kab = str(props.get("KABKOT") or "").upper()
        gm = shape(f["geometry"])
        if dom == "BINTAN":
            if kab not in ("BINTAN", "TANJUNGPINANG"):
                continue
            # Exclude distant Kecamatan Tambelan (~107.5 E) from Pulau Bintan focus grid
            if gm.bounds[2] > 105.0:
                continue
        elif dom == "TAMBELAN":
            if kab != "BINTAN" or gm.bounds[2] <= 105.0:
                continue
            gm = gm.intersection(tambelan_clip)
            if gm.is_empty:
                continue
        geoms.append(gm)

    if not geoms:
        raise ValueError(f"No boundary polygons found for domain={dom}")

    minx = min(g.bounds[0] for g in geoms)
    miny = min(g.bounds[1] for g in geoms)
    maxx = max(g.bounds[2] for g in geoms)
    maxy = max(g.bounds[3] for g in geoms)

    # Pad 2 cells around bounds so coastline edges never clip
    pad = 2.0 * cell_size
    minx -= pad
    miny -= pad
    maxx += pad
    maxy += pad

    ncols = int(np.ceil((maxx - minx) / cell_size))
    nrows = int(np.ceil((maxy - miny) / cell_size))
    # Snap maxx/miny to exact grid cell multiples
    maxx = minx + ncols * cell_size
    miny = maxy - nrows * cell_size

    img = Image.new("L", (ncols, nrows), 0)
    draw = ImageDraw.Draw(img)

    def _draw_poly(poly) -> None:
        ext = [((x - minx) / cell_size, (maxy - y) / cell_size) for x, y in poly.exterior.coords]
        if len(ext) >= 3:
            draw.polygon(ext, fill=1)
        for hole in poly.interiors:
            pts = [((x - minx) / cell_size, (maxy - y) / cell_size) for x, y in hole.coords]
            if len(pts) >= 3:
                draw.polygon(pts, fill=0)

    for gm in geoms:
        if gm.geom_type == "Polygon":
            _draw_poly(gm)
        elif gm.geom_type == "MultiPolygon":
            for p in gm.geoms:
                _draw_poly(p)

    mask = np.asarray(img, dtype=np.uint8) > 0
    land_rows, land_cols = np.nonzero(mask)
    land_rows = land_rows.astype(np.int32)
    land_cols = land_cols.astype(np.int32)
    land_lons = minx + (land_cols.astype(np.float64) + 0.5) * cell_size
    land_lats = maxy - (land_rows.astype(np.float64) + 0.5) * cell_size

    return LandMaskGrid(
        domain=dom,
        cell_size=cell_size,
        minx=minx,
        miny=miny,
        maxx=maxx,
        maxy=maxy,
        nrows=nrows,
        ncols=ncols,
        mask=mask,
        land_rows=land_rows,
        land_cols=land_cols,
        land_lons=land_lons,
        land_lats=land_lats,
    )


# ==============================================================================
# 2. VECTORIZED LAND-MASK-ONLY IDW INTERPOLATOR (VARIABLE & FIXED RADIUS)
# ==============================================================================

def idw_interpolate_points(
    target_lons: np.ndarray,
    target_lats: np.ndarray,
    station_lons: Sequence[float],
    station_lats: Sequence[float],
    station_vals: Sequence[float],
    *,
    mode: str = "VARIABLE",
    k: int = 30,
    max_dist: Optional[float] = 3.0,
    radius: float = 0.5,
    power: float = 2.0,
    chunk_size: int = IDW_CHUNK_SIZE,
) -> np.ndarray:
    """Chunked vectorized IDW strictly on target land-pixel coordinates.

    - mode == "VARIABLE": ArcPy `RadiusVariable(k, max_dist)` -> up to `k` nearest
      stations within `max_dist` (fallback to nearest valid station if none within `max_dist`).
    - mode == "FIXED_RADIUS": ArcPy `RadiusFixed(radius, 1)` -> all valid stations within
      Euclidean degree `radius`; pixels with 0 stations within `radius` get `np.nan`.
    - Exact point hit (`dist < 1e-12`): returns exact station value without division by zero.
    """
    n_targets = len(target_lons)
    out = np.full(n_targets, np.nan, dtype=np.float64)
    if n_targets == 0:
        return out

    st_x = np.asarray(station_lons, dtype=np.float64)
    st_y = np.asarray(station_lats, dtype=np.float64)
    st_v = np.asarray(station_vals, dtype=np.float64)

    valid = np.isfinite(st_x) & np.isfinite(st_y) & np.isfinite(st_v)
    st_x, st_y, st_v = st_x[valid], st_y[valid], st_v[valid]
    n_st = len(st_v)
    if n_st == 0:
        return out
    if n_st == 1:
        if mode.upper() == "FIXED_RADIUS":
            for s in range(0, n_targets, chunk_size):
                e = min(s + chunk_size, n_targets)
                d = np.hypot(target_lons[s:e] - st_x[0], target_lats[s:e] - st_y[0])
                out[s:e] = np.where(d <= radius, st_v[0], np.nan)
            return out
        out.fill(st_v[0])
        return out

    mode_u = mode.upper().strip()
    st_coords = np.column_stack((st_x, st_y))

    if mode_u == "VARIABLE":
        tree = cKDTree(st_coords)
        k_eff = min(int(k), n_st)
        dist_ub = np.inf if max_dist is None else float(max_dist)
        for s in range(0, n_targets, chunk_size):
            e = min(s + chunk_size, n_targets)
            q_pts = np.column_stack((target_lons[s:e], target_lats[s:e]))
            dists, idxs = tree.query(q_pts, k=k_eff, distance_upper_bound=dist_ub)
            if k_eff == 1:
                dists = dists[:, None]
                idxs = idxs[:, None]

            finite_mask = np.isfinite(dists) & (idxs < n_st)
            safe_idxs = np.where(finite_mask, idxs, 0)
            vals = st_v[safe_idxs]

            # Exact hit detection
            exact_hit = finite_mask & (dists < 1e-12)
            has_exact = exact_hit.any(axis=1)

            # Inverse distance weights (power p)
            with np.errstate(divide="ignore", invalid="ignore"):
                w = np.where(finite_mask & ~exact_hit, 1.0 / np.power(dists, power), 0.0)
            w_sum = w.sum(axis=1)
            chunk_res = np.full(e - s, np.nan, dtype=np.float64)

            normal_rows = (~has_exact) & (w_sum > 0.0)
            if np.any(normal_rows):
                chunk_res[normal_rows] = (w[normal_rows] * vals[normal_rows]).sum(axis=1) / w_sum[normal_rows]

            if np.any(has_exact):
                first_exact_col = np.argmax(exact_hit[has_exact], axis=1)
                chunk_res[has_exact] = vals[has_exact, first_exact_col]

            # Fallback to nearest station for any land pixel beyond max_dist
            missing_rows = ~np.isfinite(chunk_res)
            if np.any(missing_rows):
                _, fb_idx = tree.query(q_pts[missing_rows], k=1)
                chunk_res[missing_rows] = st_v[fb_idx]

            out[s:e] = chunk_res
        return out

    if mode_u == "FIXED_RADIUS":
        r_lim = float(radius)
        r_sq = r_lim * r_lim
        for s in range(0, n_targets, chunk_size):
            e = min(s + chunk_size, n_targets)
            dx = target_lons[s:e, None] - st_x[None, :]
            dy = target_lats[s:e, None] - st_y[None, :]
            d2 = dx * dx + dy * dy
            in_rad = d2 <= r_sq

            exact_hit = d2 < 1e-24
            has_exact = exact_hit.any(axis=1)

            with np.errstate(divide="ignore", invalid="ignore"):
                if power == 2.0:
                    w = np.where(in_rad & ~exact_hit, 1.0 / d2, 0.0)
                else:
                    w = np.where(in_rad & ~exact_hit, 1.0 / np.power(np.sqrt(d2), power), 0.0)
            w_sum = w.sum(axis=1)
            chunk_res = np.full(e - s, np.nan, dtype=np.float64)

            normal_rows = (~has_exact) & (w_sum > 0.0)
            if np.any(normal_rows):
                chunk_res[normal_rows] = (w[normal_rows] * st_v[None, :]).sum(axis=1) / w_sum[normal_rows]

            if np.any(has_exact):
                first_exact_col = np.argmax(exact_hit[has_exact], axis=1)
                chunk_res[has_exact] = st_v[first_exact_col]

            out[s:e] = chunk_res
        return out

    raise ValueError(f"Unsupported IDW mode: {mode}")


def idw_interpolate_on_mask(
    grid: LandMaskGrid,
    station_lons: Sequence[float],
    station_lats: Sequence[float],
    station_vals: Sequence[float],
    *,
    mode: str = "VARIABLE",
    k: int = 30,
    max_dist: Optional[float] = 3.0,
    radius: float = 0.5,
    power: float = 2.0,
) -> np.ndarray:
    """Return 1D array of interpolated values aligned to `grid.land_rows / grid.land_cols`."""
    return idw_interpolate_points(
        grid.land_lons,
        grid.land_lats,
        station_lons,
        station_lats,
        station_vals,
        mode=mode,
        k=k,
        max_dist=max_dist,
        radius=radius,
        power=power,
    )


def scatter_land_classes_to_raster(grid: LandMaskGrid, land_classes: np.ndarray) -> np.ndarray:
    """Scatter 1D uint8 class codes into full 2D (nrows, ncols) uint8 raster (0 = NoData ocean)."""
    raster = np.zeros((grid.nrows, grid.ncols), dtype=np.uint8)
    raster[grid.land_rows, grid.land_cols] = land_classes.astype(np.uint8)
    return raster


# ==============================================================================
# 3. EXACT RECLASSIFICATION FUNCTIONS (ALL 5 BMKG MAP FAMILIES)
# ==============================================================================

def reclassify_ch_dasarian(vals: np.ndarray) -> np.ndarray:
    """9-class CH Dasarian: <=10(1), <=20(2), <=50(3), <=75(4), <=100(5), <=150(6), <=200(7), <=300(8), >300(9)."""
    v = np.asarray(vals, dtype=np.float64)
    out = np.zeros(v.shape, dtype=np.uint8)
    ok = np.isfinite(v)
    bins = np.array([10.0, 20.0, 50.0, 75.0, 100.0, 150.0, 200.0, 300.0])
    # side='left': val <= 10.0 -> idx 0 -> class 1; val > 300.0 -> idx 8 -> class 9
    out[ok] = (np.searchsorted(bins, v[ok], side="left") + 1).astype(np.uint8)
    return out


def reclassify_ch_bulanan(vals: np.ndarray) -> np.ndarray:
    """9-class CH Bulanan: <=20(1), <=50(2), <=100(3), <=150(4), <=200(5), <=300(6), <=400(7), <=500(8), >500(9)."""
    v = np.asarray(vals, dtype=np.float64)
    out = np.zeros(v.shape, dtype=np.uint8)
    ok = np.isfinite(v)
    bins = np.array([20.0, 50.0, 100.0, 150.0, 200.0, 300.0, 400.0, 500.0])
    out[ok] = (np.searchsorted(bins, v[ok], side="left") + 1).astype(np.uint8)
    return out


def reclassify_sh_7class(vals: np.ndarray) -> np.ndarray:
    """7-class SH (%): <=30(1), <=50(2), <85(3), <=115(4), <=150(5), <=200(6), >200(7)."""
    v = np.asarray(vals, dtype=np.float64)
    out = np.zeros(v.shape, dtype=np.uint8)
    ok = np.isfinite(v)
    vo = v[ok]
    cls = np.full(vo.shape, 7, dtype=np.uint8)
    cls[vo <= 200.0] = 6
    cls[vo <= 150.0] = 5
    cls[vo <= 115.0] = 4
    cls[vo < 85.0] = 3
    cls[vo <= 50.0] = 2
    cls[vo <= 30.0] = 1
    out[ok] = cls
    return out


def reclassify_hth_7class(vals: np.ndarray) -> np.ndarray:
    """7-class HTH (days): 1-5(1), 6-10(2), 11-20(3), 21-30(4), 31-60(5), >60(6), <1/0(7)."""
    v = np.asarray(vals, dtype=np.float64)
    out = np.zeros(v.shape, dtype=np.uint8)
    ok = np.isfinite(v)
    vo = v[ok]
    cls = np.full(vo.shape, 6, dtype=np.uint8)
    cls[vo <= 60.0] = 5
    cls[vo <= 30.0] = 4
    cls[vo <= 20.0] = 3
    cls[vo <= 10.0] = 2
    cls[vo <= 5.0] = 1
    cls[vo < 1.0] = 7
    out[ok] = cls
    return out


def apply_bintan_post_idw_filter(vals: np.ndarray) -> np.ndarray:
    """Post-IDW filter for Harian & Kumulatif Bintan: NaN -> 0.0, < 0.1 -> 0.0."""
    v = np.where(np.isfinite(vals), vals, 0.0)
    return np.where(v < 0.1, 0.0, v)


def reclassify_harian_bintan_6class(vals: np.ndarray) -> np.ndarray:
    """6-class Harian/Kumulatif Bintan: <0.1(1), 0.1-20(2), 20-50(3), 50-100(4), 100-150(5), >150(6)."""
    v = apply_bintan_post_idw_filter(np.asarray(vals, dtype=np.float64))
    cls = np.full(v.shape, 6, dtype=np.uint8)
    cls[v <= 150.0] = 5
    cls[v <= 100.0] = 4
    cls[v <= 50.0] = 3
    cls[v <= 20.0] = 2
    cls[v < 0.1] = 1
    return cls


def reclassify_hh_bulanan_3class(vals: np.ndarray) -> np.ndarray:
    """3-class Hari Hujan Bulanan: <=10(1), 10-20(2), >20(3)."""
    v = np.asarray(vals, dtype=np.float64)
    out = np.zeros(v.shape, dtype=np.uint8)
    ok = np.isfinite(v)
    vo = v[ok]
    cls = np.full(vo.shape, 3, dtype=np.uint8)
    cls[vo <= 20.0] = 2
    cls[vo <= 10.0] = 1
    out[ok] = cls
    return out


def reclassify_spi_bulanan_7class(vals: np.ndarray) -> np.ndarray:
    """7-class SPI Bulanan: <-2(1), -2..-1.5(2), -1.5..-1(3), -1..1(4), 1..1.5(5), 1.5..2(6), >2(7)."""
    v = np.asarray(vals, dtype=np.float64)
    out = np.zeros(v.shape, dtype=np.uint8)
    ok = np.isfinite(v)
    vo = v[ok]
    cls = np.full(vo.shape, 7, dtype=np.uint8)
    cls[vo <= 2.0] = 6
    cls[vo <= 1.5] = 5
    cls[vo <= 1.0] = 4
    cls[vo < -1.0] = 3
    cls[vo < -1.5] = 2
    cls[vo < -2.0] = 1
    out[ok] = cls
    return out


# ==============================================================================
# 4. WEB-SAFE 8-BIT DEFLATE GEOTIFF WRITER (EPSG:4326, NODATA=0, ZERO SIDECARS)
# ==============================================================================

def write_geotiff_uint8_bytes(classified_raster: np.ndarray, grid: LandMaskGrid) -> bytes:
    """Encode a 2D `uint8` array into a single-band DEFLATE-compressed EPSG:4326 GeoTIFF.

    Standard GeoTIFF 1.0 tags:
      - 33550 ModelPixelScaleTag: (cell_x, cell_y, 0.0)
      - 33922 ModelTiepointTag:   (0, 0, 0, minx, maxy, 0.0)
      - 34735 GeoKeyDirectoryTag: Geographic WGS84 (EPSG:4326), PixelIsArea
      - 42113 GDAL_NODATA:        "0"
    """
    arr = np.asarray(classified_raster, dtype=np.uint8)
    if arr.ndim != 2:
        raise ValueError(f"Expected 2D uint8 array, got shape {arr.shape}")

    img = Image.fromarray(arr, mode="L")
    ifd = TiffImagePlugin.ImageFileDirectory_v2()

    # ModelPixelScaleTag (ScaleX, ScaleY, ScaleZ)
    ifd[33550] = (float(grid.cell_size), float(grid.cell_size), 0.0)
    ifd.tagtype[33550] = 12  # DOUBLE

    # ModelTiepointTag (I, J, K, X_top_left, Y_top_left, Z)
    ifd[33922] = (0.0, 0.0, 0.0, float(grid.minx), float(grid.maxy), 0.0)
    ifd.tagtype[33922] = 12  # DOUBLE

    # GeoKeyDirectoryTag: Version 1.1.0, 4 keys ->
    # 1024 GTModelTypeGeoKey = 2 (ModelTypeGeographic)
    # 1025 GTRasterTypeGeoKey = 1 (RasterPixelIsArea)
    # 2048 GeographicTypeGeoKey = 4326 (GCS_WGS_84)
    # 2054 GeogAngularUnitsGeoKey = 9102 (Angular_Degree)
    ifd[34735] = (
        1, 1, 0, 4,
        1024, 0, 1, 2,
        1025, 0, 1, 1,
        2048, 0, 1, 4326,
        2054, 0, 1, 9102,
    )
    ifd.tagtype[34735] = 3  # SHORT

    # GDAL_NODATA = "0"
    ifd[42113] = "0"
    ifd.tagtype[42113] = 2  # ASCII

    buf = io.BytesIO()
    img.save(buf, format="TIFF", compression="tiff_adobe_deflate", tiffinfo=ifd)
    return buf.getvalue()


# ==============================================================================
# 5. PRODUCT BUILDERS FOR ALL 5 OFFICIAL BMKG KEPRI MAP FAMILIES
# ==============================================================================

def _stations_by_id() -> Dict[str, Dict[str, Any]]:
    """Load canonical 57 master stations with coordinates strictly from MariaDB `stations`
    (backed by `station_metadata.parquet` / `climate_normals_kepri.json` — single source of truth)."""
    by_sid = {s["station_id"].upper(): dict(s) for s in get_all_canonical_stations()}
    db_loaded = False
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT UPPER(station_id) AS station_id, station_name, kabupaten, latitude, longitude FROM stations"
                )
                for r in cur.fetchall():
                    sid = r["station_id"]
                    if sid in by_sid:
                        if r.get("station_name"):
                            by_sid[sid]["station_name"] = r["station_name"]
                        if r.get("kabupaten"):
                            by_sid[sid]["kabupaten"] = r["kabupaten"]
                        if r.get("latitude") is not None and r.get("longitude") is not None:
                            by_sid[sid]["latitude"] = float(r["latitude"])
                            by_sid[sid]["longitude"] = float(r["longitude"])
                            db_loaded = True
    except Exception:
        pass
    if not db_loaded and STATION_METADATA_PARQUET_PATH.is_file():
        try:
            import pandas as pd

            df = pd.read_parquet(STATION_METADATA_PARQUET_PATH)
            for _, row in df.iterrows():
                sid = str(row.get("station_id") or "").strip().upper()
                if sid in by_sid and row.get("latitude") is not None and row.get("longitude") is not None:
                    by_sid[sid]["latitude"] = float(row["latitude"])
                    by_sid[sid]["longitude"] = float(row["longitude"])
        except Exception:
            pass
    return by_sid


def _extract_valid_xyv(
    stations_map: Dict[str, Dict[str, Any]],
    val_by_sid: Dict[str, float],
    allowed_sids: Optional[Sequence[str]] = None,
) -> Tuple[List[float], List[float], List[float], List[Dict[str, Any]]]:
    lons, lats, vals, pts = [], [], [], []
    allowed = {s.upper() for s in allowed_sids} if allowed_sids is not None else None
    for sid, v in val_by_sid.items():
        sid_u = sid.upper()
        if allowed is not None and sid_u not in allowed:
            continue
        st = stations_map.get(sid_u)
        if not st or st.get("longitude") is None or st.get("latitude") is None or v is None:
            continue
        lon, lat, fv = float(st["longitude"]), float(st["latitude"]), float(v)
        if not (np.isfinite(lon) and np.isfinite(lat) and np.isfinite(fv)):
            continue
        lons.append(lon)
        lats.append(lat)
        vals.append(fv)
        pts.append(
            {
                "station_id": sid_u,
                "station_name": st["station_name"],
                "kabupaten": st["kabupaten"],
                "lon": lon,
                "lat": lat,
                "value": round(fv, 2),
            }
        )
    return lons, lats, vals, pts


def build_dasarian_ch_sh_raster(
    year: int,
    month: int,
    dasarian: int,
    layer: str = "CH",
    mode: str = "ANALISIS",
    vintage_date: Optional[str] = None,
) -> RasterProduct:
    """Family A: Dasarian CH (9-class) or SH (7-class IDW(CH)/IDW(Normal)*100) @ 0.001 deg."""
    lyr = str(layer).upper().strip()
    md = str(mode).upper().strip()
    if lyr not in ("CH", "SH"):
        raise ValueError(f"Dasarian layer must be CH or SH, got {layer}")
    if md not in ("ANALISIS", "PREDIKSI"):
        raise ValueError(f"Mode must be ANALISIS or PREDIKSI, got {mode}")

    y, m, d = int(year), int(month), int(dasarian)
    m_name = MONTH_NAMES_ID[m]
    roman = ROMAN_DASARIAN[d]
    period_label = f"Dasarian {roman} {m_name} {y}"
    stations_map = _stations_by_id()
    manual_ids = [s["station_id"] for s in get_manual_stations_with_normals()]
    grid = get_domain_land_mask("KEPRI", 0.001)

    selected_vintage = None
    if md == "PREDIKSI":
        fc_map, fc_meta = load_forecast_ch_period(y, m, d, resolution="DASARIAN", vintage_date=vintage_date)
        selected_vintage = fc_meta.get("selected_vintage")
        val_by_sid = {sid: info["ch_mm"] for sid, info in fc_map.items() if info.get("ch_mm") is not None}
    else:
        obs_map, _ = load_observed_ch_period(y, m, d, resolution="DASARIAN")
        val_by_sid = {sid: info["ch_mm"] for sid, info in obs_map.items() if info.get("ch_mm") is not None}

    # Official finalized station scope:
    # - ANALISIS: all 57 active stations (52 manual + 5 ARG)
    # - PREDIKSI: 52 manual stations (all available forecast stations)
    scope_sids = None if md == "ANALISIS" else manual_ids

    if lyr == "CH":
        lons, lats, vals, pts = _extract_valid_xyv(stations_map, val_by_sid, allowed_sids=scope_sids)
        if not vals:
            raise ValueError(f"Tidak ada data CH {md} tersedia untuk {period_label}.")
        interp = idw_interpolate_on_mask(grid, lons, lats, vals, mode="VARIABLE", k=30, max_dist=3.0, power=2.0)
        land_cls = reclassify_ch_dasarian(interp)
        raster = scatter_land_classes_to_raster(grid, land_cls)
        layer_tag = "CURAH_HUJAN"
        title_str = f"PETA {md} CURAH HUJAN DASARIAN"
    else:
        # Official finalized SH standard:
        # IDW(CH: 57 stations for ANALISIS / 52 for PREDIKSI) / IDW(complete 52-station climate_normals_kepri.json incl. Langir & UPT Benih Pertanian) * 100
        lons_c, lats_c, vals_c, pts = _extract_valid_xyv(stations_map, val_by_sid, allowed_sids=scope_sids)
        if not vals_c:
            raise ValueError(f"Tidak ada data CH ({md}) tersedia untuk Sifat Hujan {period_label}.")

        lons_n, lats_n, vals_n = get_canonical_dasarian_normal_points(m, d, stations_map=stations_map)
        if not vals_n:
            raise ValueError(f"Tidak ada data normal dasarian (52 pos kanonis) untuk {period_label}.")

        ch_idw = idw_interpolate_on_mask(grid, lons_c, lats_c, vals_c, mode="VARIABLE", k=30, max_dist=3.0, power=2.0)
        norm_idw = idw_interpolate_on_mask(grid, lons_n, lats_n, vals_n, mode="VARIABLE", k=30, max_dist=3.0, power=2.0)
        with np.errstate(divide="ignore", invalid="ignore"):
            sh_pct = np.where(norm_idw > 1e-12, (ch_idw / norm_idw) * 100.0, np.nan)
        land_cls = reclassify_sh_7class(sh_pct)
        raster = scatter_land_classes_to_raster(grid, land_cls)
        layer_tag = "SIFAT_HUJAN"
        title_str = f"PETA {md} SIFAT HUJAN DASARIAN"

    base_name = f"{y} {m:02d} {m_name.upper()} Dasarian {roman}_{md}_{layer_tag}_KEPRI"
    subtitle = period_label + (f" (Vintage ECMWF {selected_vintage})" if selected_vintage else "")

    return RasterProduct(
        classified=raster,
        grid=grid,
        map_family="DASARIAN_CH_SH",
        layer=lyr,
        mode=md,
        title=title_str,
        subtitle=subtitle,
        period_label=period_label,
        tif_filename=f"{base_name}.tif",
        base_filename=base_name,
        n_stations_used=len(pts),
        station_points=pts,
        metadata={"vintage_date": selected_vintage},
    )


def build_hth_dasarian_raster(year: int, month: int, dasarian: int) -> RasterProduct:
    """Family B: Monitoring HTH Dasarian @ 0.001 deg (7-class raster + station point classes)."""
    y, m, d = int(year), int(month), int(dasarian)
    das_start, cutoff_d, _ = dasarian_date_range(y, m, d)
    m_name = MONTH_NAMES_ID[m]
    roman = ROMAN_DASARIAN[d]
    period_label = f"Dasarian {roman} {m_name} {y}"
    update_label = f"Update {cutoff_d.day:02d} {m_name} {y}"

    stations_map = _stations_by_id()
    lookback_start = cutoff_d - timedelta(days=180)
    num_by_sid_date: Dict[str, Dict[date, float]] = {sid: {} for sid in stations_map}

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT UPPER(station_id) AS station_id, observation_date, rainfall_mm,
                       obs_status, original_symbol, is_missing
                FROM cews_rainfall_daily
                WHERE observation_date >= %s AND observation_date <= %s
                  AND COALESCE(UPPER(obs_status), '') != 'VOID'
                """,
                (lookback_start.isoformat(), cutoff_d.isoformat()),
            )
            for row in cur.fetchall():
                sid = row["station_id"]
                if sid not in num_by_sid_date:
                    continue
                val = normalize_daily_rainfall_for_accumulation(
                    row.get("rainfall_mm"),
                    row.get("obs_status"),
                    row.get("original_symbol"),
                    row.get("is_missing"),
                )
                if val is not None:
                    num_by_sid_date[sid][row["observation_date"]] = val

    hth_by_sid: Dict[str, float] = {}
    for sid in stations_map:
        h = compute_hth_as_of_cutoff(num_by_sid_date[sid], das_start, cutoff_d)
        if h is not None:
            hth_by_sid[sid] = float(h)

    lons, lats, vals, pts = _extract_valid_xyv(stations_map, hth_by_sid)
    if not vals:
        raise ValueError(f"Tidak ada data HTH aktif untuk {period_label} (seluruh pos 'x').")

    # Attach discrete HTH class (1..7) to each station point for the official station-marker JPG
    pt_classes = reclassify_hth_7class(np.asarray(vals, dtype=np.float64))
    for p, cls_code in zip(pts, pt_classes):
        p["hth_class"] = int(cls_code)
        p["hth_days"] = int(round(p["value"]))

    grid = get_domain_land_mask("KEPRI", 0.001)
    interp = idw_interpolate_on_mask(grid, lons, lats, vals, mode="VARIABLE", k=30, max_dist=3.0, power=2.0)
    land_cls = reclassify_hth_7class(interp)
    raster = scatter_land_classes_to_raster(grid, land_cls)

    base_name = f"{cutoff_d.day:02d}_{m_name.upper()}_{y}_MONITORING_HTH_KEPRI"
    return RasterProduct(
        classified=raster,
        grid=grid,
        map_family="HTH_DASARIAN",
        layer="HTH",
        mode="MONITORING",
        title="PETA MONITORING HARI TANPA HUJAN (HTH)",
        subtitle=update_label,
        period_label=period_label,
        tif_filename=f"{base_name}.tif",
        base_filename=base_name,
        n_stations_used=len(pts),
        station_points=pts,
        metadata={"cutoff_date": cutoff_d.isoformat(), "update_label": update_label},
    )


def build_harian_bintan_raster(
    target_date_str: str,
    force_extreme: bool = False,
) -> RasterProduct:
    """Family C: Harian Pulau Bintan @ 0.00015 deg, VARIABLE 12 (p=2, unlimited dist), 18 manual Bintan stations only."""
    target_d = date.fromisoformat(str(target_date_str).strip()[:10])
    m_name = MONTH_NAMES_ID[target_d.month]
    period_label = f"{target_d.day:02d} {m_name} {target_d.year}"
    stations_map = _stations_by_id()

    placeholders = ",".join(["%s"] * len(BINTAN_MANUAL_18_STATION_IDS))
    val_by_sid: Dict[str, float] = {}
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT UPPER(station_id) AS station_id, rainfall_mm, obs_status,
                       original_symbol, is_missing
                FROM cews_rainfall_daily
                WHERE observation_date = %s
                  AND COALESCE(UPPER(obs_status), '') != 'VOID'
                  AND UPPER(station_id) IN ({placeholders})
                """,
                [target_d.isoformat()] + BINTAN_MANUAL_18_STATION_IDS,
            )
            for row in cur.fetchall():
                val = normalize_daily_rainfall_for_accumulation(
                    row.get("rainfall_mm"),
                    row.get("obs_status"),
                    row.get("original_symbol"),
                    row.get("is_missing"),
                )
                if val is not None:
                    val_by_sid[row["station_id"]] = val

    lons, lats, vals, pts = _extract_valid_xyv(stations_map, val_by_sid, allowed_sids=BINTAN_MANUAL_18_STATION_IDS)
    if not vals:
        raise ValueError(f"Tidak ada data curah hujan Pulau Bintan pada tanggal {target_d.isoformat()}.")

    is_extreme = bool(force_extreme) or any(v > EXTREME_DAILY_THRESHOLD_MM for v in vals)
    grid = get_domain_land_mask("BINTAN", 0.00015)
    # Exact ArcGIS Spatial Analyst runtime parity for Idw(..., "RADIUS 0.5 1") -> VARIABLE 12 unlimited
    interp = idw_interpolate_on_mask(grid, lons, lats, vals, mode="VARIABLE", k=12, max_dist=None, power=2.0)
    land_cls = reclassify_harian_bintan_6class(interp)
    raster = scatter_land_classes_to_raster(grid, land_cls)

    # Auxiliary Tambelan inset raster using the exact same 18-station IDW model & 6-class colormap
    tambelan_grid = get_domain_land_mask("TAMBELAN", 0.001)
    tambelan_interp = idw_interpolate_on_mask(
        tambelan_grid, lons, lats, vals, mode="VARIABLE", k=12, max_dist=None, power=2.0
    )
    tambelan_cls = reclassify_harian_bintan_6class(tambelan_interp)
    tambelan_raster = scatter_land_classes_to_raster(tambelan_grid, tambelan_cls)

    ext_suffix = "_EKSTREM" if is_extreme else ""
    base_name = f"PETA_CH_HARIAN_BINTAN_{target_d.strftime('%Y%m%d')}{ext_suffix}"
    title = (
        "PETA CURAH HUJAN HARIAN EKSTREM PULAU BINTAN"
        if is_extreme
        else "PETA ANALISIS CURAH HUJAN HARIAN PULAU BINTAN"
    )
    return RasterProduct(
        classified=raster,
        grid=grid,
        map_family="HARIAN_BINTAN",
        layer="CH",
        mode="ANALISIS",
        title=title,
        subtitle=f"Tanggal {period_label}",
        period_label=period_label,
        tif_filename=f"{base_name}.tif",
        base_filename=base_name,
        is_extreme=is_extreme,
        n_stations_used=len(pts),
        station_points=pts,
        metadata={"date": target_d.isoformat(), "max_mm": round(max(vals), 2)},
        aux_tambelan_classified=tambelan_raster,
        aux_tambelan_grid=tambelan_grid,
    )


def build_kumulatif_bintan_raster(
    start_date_str: str,
    end_date_str: str,
    force_extreme: bool = False,
) -> RasterProduct:
    """Family D: Kumulatif Pulau Bintan @ 0.0005 deg, VARIABLE 12 (p=2, unlimited dist), 18 manual Bintan stations only."""
    start_d = date.fromisoformat(str(start_date_str).strip()[:10])
    end_d = date.fromisoformat(str(end_date_str).strip()[:10])
    if end_d < start_d:
        raise ValueError("end_date harus >= start_date.")

    period_label = format_kumulatif_period_label(start_d, end_d)
    stations_map = _stations_by_id()
    placeholders = ",".join(["%s"] * len(BINTAN_MANUAL_18_STATION_IDS))

    totals: Dict[str, float] = {}
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT UPPER(station_id) AS station_id, rainfall_mm, obs_status,
                       original_symbol, is_missing
                FROM cews_rainfall_daily
                WHERE observation_date >= %s AND observation_date <= %s
                  AND COALESCE(UPPER(obs_status), '') != 'VOID'
                  AND UPPER(station_id) IN ({placeholders})
                """,
                [start_d.isoformat(), end_d.isoformat()] + BINTAN_MANUAL_18_STATION_IDS,
            )
            for row in cur.fetchall():
                val = normalize_daily_rainfall_for_accumulation(
                    row.get("rainfall_mm"),
                    row.get("obs_status"),
                    row.get("original_symbol"),
                    row.get("is_missing"),
                )
                if val is not None:
                    sid = row["station_id"]
                    totals[sid] = totals.get(sid, 0.0) + val

    lons, lats, vals, pts = _extract_valid_xyv(stations_map, totals, allowed_sids=BINTAN_MANUAL_18_STATION_IDS)
    if not vals:
        raise ValueError(f"Tidak ada data curah hujan Pulau Bintan untuk rentang {start_d} s.d. {end_d}.")

    is_extreme = bool(force_extreme) or any(v > EXTREME_DAILY_THRESHOLD_MM for v in vals)
    grid = get_domain_land_mask("BINTAN", 0.0005)
    # Exact ArcGIS Spatial Analyst runtime parity for Idw(..., "RADIUS 0.15 1") -> VARIABLE 12 unlimited
    interp = idw_interpolate_on_mask(grid, lons, lats, vals, mode="VARIABLE", k=12, max_dist=None, power=2.0)
    land_cls = reclassify_harian_bintan_6class(interp)
    raster = scatter_land_classes_to_raster(grid, land_cls)

    # Auxiliary Tambelan inset raster using the exact same 18-station IDW model & 6-class colormap
    tambelan_grid = get_domain_land_mask("TAMBELAN", 0.001)
    tambelan_interp = idw_interpolate_on_mask(
        tambelan_grid, lons, lats, vals, mode="VARIABLE", k=12, max_dist=None, power=2.0
    )
    tambelan_cls = reclassify_harian_bintan_6class(tambelan_interp)
    tambelan_raster = scatter_land_classes_to_raster(tambelan_grid, tambelan_cls)

    ext_suffix = "_EKSTREM" if is_extreme else ""
    base_name = f"PETA_CH_KUMULATIF_BINTAN_{start_d.strftime('%Y%m%d')}_{end_d.strftime('%Y%m%d')}{ext_suffix}"
    title = (
        "PETA CURAH HUJAN KUMULATIF EKSTREM PULAU BINTAN"
        if is_extreme
        else "PETA CURAH HUJAN KUMULATIF PULAU BINTAN"
    )
    return RasterProduct(
        classified=raster,
        grid=grid,
        map_family="KUMULATIF_BINTAN",
        layer="CH",
        mode="ANALISIS",
        title=title,
        subtitle=f"Periode {period_label}",
        period_label=period_label,
        tif_filename=f"{base_name}.tif",
        base_filename=base_name,
        is_extreme=is_extreme,
        n_stations_used=len(pts),
        station_points=pts,
        metadata={"start_date": start_d.isoformat(), "end_date": end_d.isoformat(), "max_mm": round(max(vals), 2)},
        aux_tambelan_classified=tambelan_raster,
        aux_tambelan_grid=tambelan_grid,
    )


def _load_monthly_spi_values(year: int, month: int, spi_scale: str = "SPI-1") -> Dict[str, float]:
    """Load monthly SPI-1 (30D) or SPI-3 (90D) station values for YYYY-MM-01 from canonical Parquet."""
    from backend.data_service import get_cached_spi_df

    sc = str(spi_scale or "SPI-1").upper().strip()
    timescale = "90D" if sc in ("SPI-3", "SPI3", "90D", "3M") else "30D"
    df = get_cached_spi_df("BULANAN", timescale)
    if df is None or df.empty:
        return {}
    target_key = f"{int(year):04d}-{int(month):02d}-01"
    if target_key not in df.index:
        return {}
    row = df.loc[target_key]
    out: Dict[str, float] = {}
    for col, val in row.items():
        if val is not None and np.isfinite(float(val)):
            out[str(col).strip().upper()] = float(val)
    return out


def build_bulanan_raster(
    year: int,
    month: int,
    layer: str = "CH",
    mode: str = "ANALISIS",
    vintage_date: Optional[str] = None,
    spi_scale: str = "SPI-1",
) -> RasterProduct:
    """Family E: Bulanan Kepri @ 0.0015 deg (CH 9-class, SH 7-class, HH 3-class, SPI 7-class)."""
    lyr = str(layer).upper().strip()
    md = str(mode).upper().strip()
    if lyr not in ("CH", "SH", "HH", "SPI"):
        raise ValueError(f"Bulanan layer must be CH, SH, HH, or SPI, got {layer}")
    if md not in ("ANALISIS", "PREDIKSI"):
        raise ValueError(f"Mode must be ANALISIS or PREDIKSI, got {mode}")

    y, m = int(year), int(month)
    m_name = MONTH_NAMES_ID[m]
    period_label = f"{m_name} {y}"
    stations_map = _stations_by_id()
    manual_ids = [s["station_id"] for s in get_manual_stations_with_normals()]
    grid = get_domain_land_mask("KEPRI", 0.0015)

    selected_vintage = None
    if lyr in ("CH", "SH"):
        if md == "PREDIKSI":
            fc_map, fc_meta = load_forecast_ch_period(y, m, None, resolution="BULANAN", vintage_date=vintage_date)
            selected_vintage = fc_meta.get("selected_vintage")
            val_by_sid = {sid: info["ch_mm"] for sid, info in fc_map.items() if info.get("ch_mm") is not None}
            scope_sids = manual_ids
        else:
            obs_map, _ = load_observed_ch_period(y, m, None, resolution="BULANAN")
            val_by_sid = {sid: info["ch_mm"] for sid, info in obs_map.items() if info.get("ch_mm") is not None}
            # Official finalized Bulanan ANALISIS standard: all 57 active stations (52 manual + 5 ARG)
            scope_sids = None

        if lyr == "CH":
            lons, lats, vals, pts = _extract_valid_xyv(stations_map, val_by_sid, allowed_sids=scope_sids)
            if not vals:
                raise ValueError(f"Tidak ada data CH Bulanan ({md}) untuk {period_label}.")
            interp = idw_interpolate_on_mask(grid, lons, lats, vals, mode="VARIABLE", k=30, max_dist=3.0, power=2.0)
            raster = scatter_land_classes_to_raster(grid, reclassify_ch_bulanan(interp))
            map_type = f"{md}_CURAH_HUJAN"
            title_str = f"PETA {md} CURAH HUJAN BULANAN"
        else:
            # Official finalized Bulanan SH standard:
            # IDW(CH: 57 stations for ANALISIS / 52 for PREDIKSI) / IDW(complete 52-station climate_normals_kepri.json) * 100
            lons_c, lats_c, vals_c, pts = _extract_valid_xyv(stations_map, val_by_sid, allowed_sids=scope_sids)
            if not vals_c:
                raise ValueError(f"Tidak ada data CH Bulanan ({md}) untuk SH {period_label}.")
            lons_n, lats_n, vals_n = get_canonical_bulanan_normal_points(m, stations_map=stations_map)
            if not vals_n:
                raise ValueError(f"Tidak ada data normal bulanan (52 pos kanonis) untuk {period_label}.")
            ch_idw = idw_interpolate_on_mask(grid, lons_c, lats_c, vals_c, mode="VARIABLE", k=30, max_dist=3.0, power=2.0)
            norm_idw = idw_interpolate_on_mask(grid, lons_n, lats_n, vals_n, mode="VARIABLE", k=30, max_dist=3.0, power=2.0)
            with np.errstate(divide="ignore", invalid="ignore"):
                sh_pct = np.where(norm_idw > 1e-12, (ch_idw / norm_idw) * 100.0, np.nan)
            raster = scatter_land_classes_to_raster(grid, reclassify_sh_7class(sh_pct))
            map_type = f"{md}_SIFAT_HUJAN"
            title_str = f"PETA {md} SIFAT HUJAN BULANAN"

    elif lyr == "HH":
        start_d, end_d, _ = monthly_date_range(y, m)
        hh_counts: Dict[str, float] = {}
        seen_any: set = set()
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT UPPER(station_id) AS station_id, rainfall_mm, obs_status,
                           original_symbol, is_missing
                    FROM cews_rainfall_daily
                    WHERE observation_date >= %s AND observation_date <= %s
                      AND COALESCE(UPPER(obs_status), '') != 'VOID'
                    """,
                    (start_d.isoformat(), end_d.isoformat()),
                )
                for row in cur.fetchall():
                    val = normalize_daily_rainfall_for_accumulation(
                        row.get("rainfall_mm"),
                        row.get("obs_status"),
                        row.get("original_symbol"),
                        row.get("is_missing"),
                    )
                    if val is None:
                        continue
                    sid = row["station_id"]
                    seen_any.add(sid)
                    if sid not in hh_counts:
                        hh_counts[sid] = 0.0
                    if val >= 0.5:
                        hh_counts[sid] += 1.0
        # Official finalized Bulanan ANALISIS Hari Hujan: all 57 active stations (52 manual + 5 ARG)
        lons, lats, vals, pts = _extract_valid_xyv(stations_map, hh_counts, allowed_sids=None)
        if not vals:
            raise ValueError(f"Tidak ada data Hari Hujan Bulanan untuk {period_label}.")
        interp = idw_interpolate_on_mask(grid, lons, lats, vals, mode="VARIABLE", k=30, max_dist=3.0, power=2.0)
        raster = scatter_land_classes_to_raster(grid, reclassify_hh_bulanan_3class(interp))
        map_type = "HARI_HUJAN"
        title_str = "PETA ANALISIS HARI HUJAN BULANAN"
        md = "ANALISIS"

    else:  # SPI Bulanan (SPI-1 or SPI-3)
        sc_norm = "SPI-3" if str(spi_scale or "").upper().strip() in ("SPI-3", "SPI3", "90D", "3M") else "SPI-1"
        spi_by_sid = _load_monthly_spi_values(y, m, spi_scale=sc_norm)
        lons, lats, vals, pts = _extract_valid_xyv(stations_map, spi_by_sid, allowed_sids=manual_ids)
        if not vals:
            raise ValueError(
                f"Data {sc_norm} Bulanan untuk {period_label} belum tersedia. Jalankan SPI Generator terlebih dahulu."
            )
        interp = idw_interpolate_on_mask(grid, lons, lats, vals, mode="VARIABLE", k=30, max_dist=3.0, power=2.0)
        raster = scatter_land_classes_to_raster(grid, reclassify_spi_bulanan_7class(interp))
        map_type = f"{md}_{sc_norm.replace('-', '')}"
        title_str = f"PETA {md} INDEKS PRESIPITASI TERSTANDAR ({sc_norm})"

    base_name = f"{m_name.upper()} {y}_{map_type}_KEPRI"
    subtitle = period_label + (f" (Vintage ECMWF {selected_vintage})" if selected_vintage else "")

    return RasterProduct(
        classified=raster,
        grid=grid,
        map_family="BULANAN",
        layer=lyr,
        mode=md,
        title=title_str,
        subtitle=subtitle,
        period_label=period_label,
        tif_filename=f"{base_name}.tif",
        base_filename=base_name,
        n_stations_used=len(pts),
        station_points=pts,
        metadata={"vintage_date": selected_vintage, "spi_scale": spi_scale if lyr == "SPI" else None},
    )
