"""
backend/gis_map_renderer.py

Headless 150 DPI Publication-Ready BMKG Kepulauan Riau Cartographic Renderer
using Matplotlib OO Figure API (`Agg` backend, thread-safe, zero GUI / ArcPy / .mxd).

Calibrated visually 1:1 against official BMKG Stasiun Meteorologi RHF Tanjungpinang templates:
  1. KEPRI Penuh (Landscape 10.24 x 7.24 in @ 150 DPI):
     - Smooth blue ocean gradient, public-domain Johor & Singapore grey land (#D9D9D9),
       red dashed provincial maritime border, 4-sided DMS coordinate grid, geographic labels,
       yellow-framed KEP. ANAMBAS inset & red-framed P. NATUNA inset.
     - 3 separate black-framed footer boxes:
       (Left) Centered Title / Period / Update + BMKG Logo + Stamet RHF contact block
       (Center) KETERANGAN (Batas Provinsi & Batas Kecamatan) + 3-col CH / vertical-bar SH / circle HTH legend
       (Right) Sharp 8-point compass rose + 0..200 Km scale bar + Sumber Peta (BIG & BMKG)
     - HTH special mode: warm ivory land (#EFECE4) + crisp black-outlined colored station circles.
  2. PULAU / Per Pulau (Portrait 7.24 x 10.23 in @ 150 DPI):
     - Clean WHITE background (#FFFFFF) 3x2 panel grid (Karimun, Batam, Tanjungpinang & Bintan + Tambelan inset,
       Lingga, Anambas, Natuna + Subi/Serasan inset) with uppercase kecamatan labels & bottom-right regency titles.
     - Unified 2-column black-framed footer (Title/Logo/Stamet RHF | KETERANGAN + CH/SH/HTH legend).
  3. BINTAN Fokus (Landscape 10.23 x 7.24 in @ 150 DPI):
     - Left ~65% Pulau Bintan map with ocean gradient, dashed DMS grid (104°20'E..104°50'E, 0°40'N..1°10'N),
       bold italic Laut Natuna / Selat Riau / Selat Karimata, crisp black kecamatan borders & de-overlapped labels.
     - Right ~31% 3 vertically stacked separate black-framed boxes:
       (Top) Title + BMKG Logo + STASIUN METEOROLOGI RAJA HAJI FISABILILLAH TANJUNGPINANG
       (Middle) KETERANGAN + Batas Kecamatan + 6-class Harian/Kumulatif or 9-class CH / 7-class SH legend
       (Bottom) Sharp 8-point compass rose + 0..30 KM scale bar + Sumber Data (Stamet RHF & BIG).
"""

from __future__ import annotations

import io
import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import matplotlib
matplotlib.use("Agg")
# Unified Arial / Liberation Sans font parity across Windows & Linux Docker
matplotlib.rcParams["font.family"] = "sans-serif"
matplotlib.rcParams["font.sans-serif"] = ["Arial", "Liberation Sans", "Helvetica", "DejaVu Sans"]
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.collections import PatchCollection
from matplotlib.colors import BoundaryNorm, LinearSegmentedColormap, ListedColormap
from matplotlib.figure import Figure
from matplotlib.offsetbox import AnnotationBbox, OffsetImage
from matplotlib.patches import Polygon as MplPolygon, Rectangle
import matplotlib.patheffects as path_effects
import numpy as np
from PIL import Image
from shapely.geometry import shape

from backend.gis_raster_engine import LandMaskGrid, RasterProduct, load_geojson_features

PROJECT_ROOT = Path(__file__).resolve().parent.parent
GEO_ASSETS_DIR = PROJECT_ROOT / "backend" / "assets" / "geospatial"
NEIGHBOR_LAND_PATH = GEO_ASSETS_DIR / "neighbor_land_kepri.geojson"
LOGO_CANDIDATES = (
    PROJECT_ROOT / "backend" / "assets" / "bmkg-logo.png",
    PROJECT_ROOT / "frontend" / "public" / "bmkg-logo.png",
)

# ==============================================================================
# LOCKED OFFICIAL BMKG KEPRI HEX COLOR PALETTES & LEGEND DEFINITIONS
# ==============================================================================

PALETTE_CH_HEX = [
    "#330900",  # 1
    "#8E2800",  # 2
    "#DB6100",  # 3
    "#EEA800",  # 4
    "#EAE001",  # 5
    "#E0FD7C",  # 6
    "#8AD48A",  # 7
    "#359033",  # 8
    "#01440C",  # 9
]

PALETTE_SH_HEX = [
    "#491601",  # 1: 0-30%
    "#A75B03",  # 2: 31-50%
    "#F0C313",  # 3: 51-84%
    "#FEFD04",  # 4: 85-115%
    "#8CB505",  # 5: 116-150%
    "#257F2B",  # 6: 151-200%
    "#02440E",  # 7: >200%
]

PALETTE_HTH_HEX = [
    "#A5FC9F",  # 1: 1-5 Sangat Pendek
    "#FDFD0C",  # 2: 6-10 Pendek
    "#E19808",  # 3: 11-20 Menengah
    "#734C02",  # 4: 21-30 Panjang
    "#FDBFBE",  # 5: 31-60 Sangat Panjang
    "#FA0203",  # 6: >60 Kekeringan Ekstrem
    "#2C6A0D",  # 7: Masih Ada Hujan
]

PALETTE_HARIAN_HEX = [
    "#949494",  # 1: <0.1 Tidak Ada Hujan
    "#4AE505",  # 2: 0.1-20 Ringan
    "#FFFE4D",  # 3: 20-50 Sedang
    "#D3A09D",  # 4: 50-100 Lebat
    "#CB6467",  # 5: 100-150 Sangat Lebat
    "#E338BC",  # 6: >150 Ekstrem
]

PALETTE_HH_HEX = [
    "#F0C313",  # 1: <=10 hari
    "#8AD48A",  # 2: 11-20 hari
    "#01440C",  # 3: >20 hari
]

PALETTE_SPI_HEX = [
    "#730000",  # 1: <-2 Sangat Kering
    "#E60000",  # 2: -2 s.d -1.5 Kering
    "#FFAA00",  # 3: -1.5 s.d -1 Agak Kering
    "#FEFD04",  # 4: -1 s.d 1 Normal
    "#A3FF73",  # 5: 1 s.d 1.5 Agak Basah
    "#38A800",  # 6: 1.5 s.d 2 Basah
    "#01440C",  # 7: >2 Sangat Basah
]

LEGEND_SPECS: Dict[str, Tuple[str, List[Tuple[int, str, str]]]] = {
    "CH_DASARIAN": (
        "CURAH HUJAN (mm)",
        [
            (1, PALETTE_CH_HEX[0], "0 - 10"),
            (2, PALETTE_CH_HEX[1], "10 - 20"),
            (3, PALETTE_CH_HEX[2], "20 - 50"),
            (4, PALETTE_CH_HEX[3], "50 - 75"),
            (5, PALETTE_CH_HEX[4], "75 - 100"),
            (6, PALETTE_CH_HEX[5], "100 - 150"),
            (7, PALETTE_CH_HEX[6], "150 - 200"),
            (8, PALETTE_CH_HEX[7], "200 - 300"),
            (9, PALETTE_CH_HEX[8], "> 300"),
        ],
    ),
    "CH_BULANAN": (
        "CURAH HUJAN (mm)",
        [
            (1, PALETTE_CH_HEX[0], "< 20"),
            (2, PALETTE_CH_HEX[1], "20 - 50"),
            (3, PALETTE_CH_HEX[2], "50 - 100"),
            (4, PALETTE_CH_HEX[3], "100 - 150"),
            (5, PALETTE_CH_HEX[4], "150 - 200"),
            (6, PALETTE_CH_HEX[5], "200 - 300"),
            (7, PALETTE_CH_HEX[6], "300 - 400"),
            (8, PALETTE_CH_HEX[7], "400 - 500"),
            (9, PALETTE_CH_HEX[8], "> 500"),
        ],
    ),
    "SH": (
        "SIFAT HUJAN",
        [
            (1, PALETTE_SH_HEX[0], "0 - 30 %"),
            (2, PALETTE_SH_HEX[1], "31 - 50 %"),
            (3, PALETTE_SH_HEX[2], "51 - 84 %"),
            (4, PALETTE_SH_HEX[3], "85 - 115 %"),
            (5, PALETTE_SH_HEX[4], "116 - 150 %"),
            (6, PALETTE_SH_HEX[5], "151 - 200 %"),
            (7, PALETTE_SH_HEX[6], "> 200 %"),
        ],
    ),
    "HTH": (
        "KLASIFIKASI JUMLAH HARI (Days)",
        [
            (1, PALETTE_HTH_HEX[0], "1 - 5    Sangat Pendek (Very Short)"),
            (2, PALETTE_HTH_HEX[1], "6 - 10   Pendek (Short)"),
            (3, PALETTE_HTH_HEX[2], "11 - 20  Menengah (Moderate)"),
            (4, PALETTE_HTH_HEX[3], "21 - 30  Panjang (Long)"),
            (5, PALETTE_HTH_HEX[4], "31 - 60  Sangat Panjang (Very Long)"),
            (6, PALETTE_HTH_HEX[5], "> 60     Kekeringan Ekstrim (Extreme Drought)"),
            (7, PALETTE_HTH_HEX[6], "Masih Ada Hujan (No Drought)"),
        ],
    ),
    "HARIAN_BINTAN": (
        "CURAH HUJAN (mm) :",
        [
            (1, PALETTE_HARIAN_HEX[0], "Tidak Ada Hujan"),
            (2, PALETTE_HARIAN_HEX[1], "Hujan Ringan (0.1 - 20)"),
            (3, PALETTE_HARIAN_HEX[2], "Hujan Sedang (20 - 50)"),
            (4, PALETTE_HARIAN_HEX[3], "Hujan Lebat (50 - 100)"),
            (5, PALETTE_HARIAN_HEX[4], "Hujan Sangat Lebat (100 - 150)"),
            (6, PALETTE_HARIAN_HEX[5], "Hujan Ekstrem (>150)"),
        ],
    ),
    "HH_BULANAN": (
        "JUMLAH HARI HUJAN (Hari)",
        [
            (1, PALETTE_HH_HEX[0], "<= 10 Hari"),
            (2, PALETTE_HH_HEX[1], "11 - 20 Hari"),
            (3, PALETTE_HH_HEX[2], "> 20 Hari"),
        ],
    ),
    "SPI_BULANAN": (
        "INDEKS SPI BULANAN",
        [
            (1, PALETTE_SPI_HEX[0], "< -2.0 (Sangat Kering)"),
            (2, PALETTE_SPI_HEX[1], "-2.0 s.d -1.5 (Kering)"),
            (3, PALETTE_SPI_HEX[2], "-1.5 s.d -1.0 (Agak Kering)"),
            (4, PALETTE_SPI_HEX[3], "-1.0 s.d 1.0 (Normal)"),
            (5, PALETTE_SPI_HEX[4], "1.0 s.d 1.5 (Agak Basah)"),
            (6, PALETTE_SPI_HEX[5], "1.5 s.d 2.0 (Basah)"),
            (7, PALETTE_SPI_HEX[6], "> 2.0 (Sangat Basah)"),
        ],
    ),
}

# Approximate official Kepri maritime provincial border segments (dashed red lines in template)
KEPRI_PROVINCE_BORDER_LINES: List[List[Tuple[float, float]]] = [
    # West of Karimun -> Selat Berhala -> South of Singkep
    [
        (103.14, 1.25), (103.22, 0.90), (103.40, 0.62), (103.65, 0.35),
        (103.80, -0.05), (103.90, -0.45), (104.22, -0.78),
    ],
    # South-west Selat Berhala line
    [(103.10, -0.82), (103.55, -0.78), (103.88, -0.70), (104.22, -0.78)],
    # East of Singkep/Lingga toward Selat Karimata
    [(105.02, -0.58), (105.60, -0.42), (106.05, -0.15), (106.38, 0.18)],
    # West of Tambelan / South of Anambas
    [(107.02, 0.80), (107.28, 1.15)],
    # North of Batam / Singapore Strait maritime line
    [(103.48, 1.24), (103.78, 1.20), (104.12, 1.26), (104.45, 1.32)],
]

# De-overlapping label offsets for dense Tanjungpinang & Bintan kecamatans in BINTAN layout
BINTAN_LABEL_OVERRIDES: Dict[str, Tuple[float, float]] = {
    "TELUK SEBONG": (104.415, 1.135),
    "BINTAN UTARA": (104.245, 1.080),
    "SERI KUALA LOBAM": (104.285, 1.032),
    "TELUK BINTAN": (104.435, 1.072),
    "TOAPAYA": (104.510, 1.022),
    "GUNUNG KIJANG": (104.585, 1.034),
    "BINTAN PESISIR": (104.775, 0.995),
    "TANJUNGPINANG KOTA": (104.435, 0.955),
    "TANJUNGPINANG TIMUR": (104.492, 0.922),
    "TANJUNGPINANG BARAT": (104.418, 0.908),
    "BUKIT BESTARI": (104.462, 0.862),
    "BINTAN TIMUR": (104.542, 0.858),
    "MANTANG": (104.535, 0.775),
}


def get_palette_key(product: RasterProduct) -> str:
    if product.map_family in ("HARIAN_BINTAN", "KUMULATIF_BINTAN"):
        return "HARIAN_BINTAN"
    if product.layer == "HTH":
        return "HTH"
    if product.layer == "SH":
        return "SH"
    if product.layer == "HH":
        return "HH_BULANAN"
    if product.layer == "SPI":
        return "SPI_BULANAN"
    if product.map_family == "BULANAN":
        return "CH_BULANAN"
    return "CH_DASARIAN"


def _build_cmap_and_norm(palette_key: str) -> Tuple[ListedColormap, BoundaryNorm]:
    _, entries = LEGEND_SPECS[palette_key]
    by_code = {code: hx for code, hx, _ in entries}
    max_code = max(by_code.keys())
    colors = [(0.0, 0.0, 0.0, 0.0)]  # code 0 = transparent NoData
    for c in range(1, max_code + 1):
        colors.append(by_code.get(c, "#cccccc"))
    cmap = ListedColormap(colors)
    bounds = np.arange(-0.5, max_code + 1.5, 1.0)
    norm = BoundaryNorm(bounds, cmap.N)
    return cmap, norm


# ==============================================================================
# CACHED GEOMETRY EXTRACTION, NEIGHBOR LAND & LOGO LOADER
# ==============================================================================

@lru_cache(maxsize=1)
def _load_logo_array() -> Optional[np.ndarray]:
    for p in LOGO_CANDIDATES:
        if p.is_file():
            try:
                im = Image.open(p).convert("RGBA")
                return np.asarray(im)
            except Exception:
                continue
    return None


@lru_cache(maxsize=1)
def _cached_neighbor_land_rings() -> List[np.ndarray]:
    """Load public-domain Johor & Singapore neighbor land polygons (Natural Earth 10m CC0)."""
    if not NEIGHBOR_LAND_PATH.is_file():
        return []
    try:
        data = json.loads(NEIGHBOR_LAND_PATH.read_text(encoding="utf-8"))
        rings: List[np.ndarray] = []
        for f in data.get("features", []):
            gm = shape(f["geometry"])
            polys = [gm] if gm.geom_type == "Polygon" else list(gm.geoms)
            for p in polys:
                if len(p.exterior.coords) >= 3:
                    rings.append(np.asarray(p.exterior.coords, dtype=np.float64))
        return rings
    except Exception:
        return []


@lru_cache(maxsize=1)
def _cached_kecamatan_geoms() -> List[Dict[str, Any]]:
    """Pre-parse all 80 kecamatan exterior rings and representative label points once."""
    feats = load_geojson_features("kecamatan")
    out = []
    for f in feats:
        props = f.get("properties") or {}
        gm = shape(f["geometry"])
        polys = [gm] if gm.geom_type == "Polygon" else list(gm.geoms)
        rings = [np.asarray(p.exterior.coords, dtype=np.float64) for p in polys if len(p.exterior.coords) >= 3]
        largest = max(polys, key=lambda p: p.area)
        rp = largest.representative_point()
        out.append(
            {
                "kabkot": str(props.get("KABKOT") or "").upper(),
                "kecamatan": str(props.get("WADMKC") or props.get("KECAMATAN") or "").upper(),
                "bounds": gm.bounds,
                "rings": rings,
                "label_xy": (rp.x, rp.y),
                "area": gm.area,
            }
        )
    return out


def _draw_ocean_gradient(
    ax,
    xlim: Tuple[float, float],
    ylim: Tuple[float, float],
    *,
    c_top: str = "#5FA3E6",
    c_mid: str = "#539AE2",
    c_bot: str = "#68ACEB",
) -> None:
    """Render subtle bathymetry-like blue ocean gradient matching BMKG ArcGIS template."""
    gx = np.linspace(0.0, 1.0, 120)
    gy = np.linspace(0.0, 1.0, 90)
    xx, yy = np.meshgrid(gx, gy)
    field = 0.55 * yy + 0.25 * (1.0 - np.abs(xx - 0.55)) + 0.12 * np.sin(xx * 6.0) * np.cos(yy * 4.0)
    ocean_cmap = LinearSegmentedColormap.from_list("bmkg_ocean", [c_bot, c_mid, c_top])
    ax.imshow(
        field,
        extent=(xlim[0], xlim[1], ylim[0], ylim[1]),
        origin="lower",
        cmap=ocean_cmap,
        aspect="auto",
        zorder=0,
    )


def _draw_neighbor_land(ax) -> None:
    rings = _cached_neighbor_land_rings()
    if not rings:
        return
    patches = [MplPolygon(r, closed=True) for r in rings]
    pc = PatchCollection(
        patches,
        facecolor="#D9D9D9",
        edgecolor="#222222",
        linewidths=0.45,
        zorder=2,
    )
    ax.add_collection(pc)


def _draw_province_border_lines(ax) -> None:
    for line in KEPRI_PROVINCE_BORDER_LINES:
        xs = [pt[0] for pt in line]
        ys = [pt[1] for pt in line]
        ax.plot(xs, ys, linestyle="--", color="#D62828", linewidth=0.85, dashes=(4, 3), zorder=5)


def _draw_kecamatan_boundaries(
    ax,
    geoms: Sequence[Dict[str, Any]],
    *,
    facecolor: str = "none",
    edgecolor: str = "#111111",
    linewidth: float = 0.45,
    zorder: int = 4,
) -> None:
    patches = []
    for g in geoms:
        for ring in g["rings"]:
            patches.append(MplPolygon(ring, closed=True))
    if patches:
        pc = PatchCollection(
            patches,
            facecolor=facecolor,
            edgecolor=edgecolor,
            linewidths=linewidth,
            zorder=zorder,
        )
        ax.add_collection(pc)


def _imshow_grid_window(
    ax,
    arr: np.ndarray,
    g,
    xlim: Tuple[float, float],
    ylim: Tuple[float, float],
    cmap: ListedColormap,
    norm: BoundaryNorm,
    max_dim: int = 1600,
) -> None:
    """Slice any classified raster + LandMaskGrid to axes viewport with nearest-neighbor stride."""
    c0 = max(0, int(np.floor((xlim[0] - g.minx) / g.cell_size)) - 1)
    c1 = min(g.ncols, int(np.ceil((xlim[1] - g.minx) / g.cell_size)) + 1)
    r0 = max(0, int(np.floor((g.maxy - ylim[1]) / g.cell_size)) - 1)
    r1 = min(g.nrows, int(np.ceil((g.maxy - ylim[0]) / g.cell_size)) + 1)
    if r1 <= r0 or c1 <= c0:
        return

    sub = arr[r0:r1, c0:c1]
    step = max(1, max(sub.shape[0], sub.shape[1]) // max_dim)
    sub_ds = sub[::step, ::step]

    ext_left = g.minx + c0 * g.cell_size
    ext_right = g.minx + c1 * g.cell_size
    ext_top = g.maxy - r0 * g.cell_size
    ext_bottom = g.maxy - r1 * g.cell_size

    ax.imshow(
        sub_ds,
        extent=(ext_left, ext_right, ext_bottom, ext_top),
        origin="upper",
        cmap=cmap,
        norm=norm,
        interpolation="nearest",
        aspect="auto",
        zorder=3,
    )


def _imshow_raster_window(
    ax,
    product: RasterProduct,
    xlim: Tuple[float, float],
    ylim: Tuple[float, float],
    cmap: ListedColormap,
    norm: BoundaryNorm,
    max_dim: int = 1600,
) -> None:
    """Slice raster to axes viewport and downsample with nearest-neighbor stride for fast rendering."""
    _imshow_grid_window(ax, product.classified, product.grid, xlim, ylim, cmap, norm, max_dim=max_dim)


def _fmt_dms_template(val: float, is_lat: bool, include_zero_min: bool = True) -> str:
    if is_lat and abs(val) < 1e-6:
        return "0°0'"
    hemi = ("N" if val >= 0 else "S") if is_lat else ("E" if val >= 0 else "W")
    av = abs(val)
    deg = int(av)
    mins = int(round((av - deg) * 60))
    if mins == 60:
        deg += 1
        mins = 0
    if mins == 0 and not include_zero_min:
        return f"{deg}° {hemi}"
    return f"{deg}°{mins}'{hemi}"


def _draw_8point_compass_rose(ax, cx: float, cy: float, r: float, fontsize: float = 7.5) -> None:
    """Draw sharp 8-point black-and-white official BMKG/ArcGIS compass rose."""
    # Minor diagonal points (NE, SE, SW, NW)
    r_diag = r * 0.68
    r_inner = r * 0.21
    for deg_angle in (45, 135, 225, 315):
        rad = np.deg2rad(deg_angle)
        rad_l = np.deg2rad(deg_angle - 22.5)
        rad_r = np.deg2rad(deg_angle + 22.5)
        tip = (cx + r_diag * np.sin(rad), cy + r_diag * np.cos(rad))
        mid_l = (cx + r_inner * np.sin(rad_l), cy + r_inner * np.cos(rad_l))
        mid_r = (cx + r_inner * np.sin(rad_r), cy + r_inner * np.cos(rad_r))
        ax.add_patch(MplPolygon([(cx, cy), tip, mid_l], closed=True, facecolor="#111111", edgecolor="#111111", lw=0.4))
        ax.add_patch(MplPolygon([(cx, cy), tip, mid_r], closed=True, facecolor="#ffffff", edgecolor="#111111", lw=0.4))

    # Cardinal points (N, E, S, W) — crisp split black/white triangles
    for deg_angle in (0, 90, 180, 270):
        rad = np.deg2rad(deg_angle)
        rad_l = np.deg2rad(deg_angle - 45)
        rad_r = np.deg2rad(deg_angle + 45)
        tip = (cx + r * np.sin(rad), cy + r * np.cos(rad))
        mid_l = (cx + r_inner * np.sin(rad_l), cy + r_inner * np.cos(rad_l))
        mid_r = (cx + r_inner * np.sin(rad_r), cy + r_inner * np.cos(rad_r))
        ax.add_patch(MplPolygon([(cx, cy), tip, mid_r], closed=True, facecolor="#111111", edgecolor="#111111", lw=0.45))
        ax.add_patch(MplPolygon([(cx, cy), tip, mid_l], closed=True, facecolor="#ffffff", edgecolor="#111111", lw=0.45))

    ax.text(cx, cy + r * 1.12, "N", ha="center", va="bottom", fontsize=fontsize, fontweight="bold", color="#000000")
    ax.text(cx, cy - r * 1.12, "S", ha="center", va="top", fontsize=fontsize * 0.9, color="#000000")
    ax.text(cx + r * 1.14, cy, "E", ha="left", va="center", fontsize=fontsize * 0.9, color="#000000")
    ax.text(cx - r * 1.14, cy, "W", ha="right", va="center", fontsize=fontsize * 0.9, color="#000000")


def _draw_bmkg_scalebar(
    ax,
    x0: float,
    y0: float,
    width: float,
    height: float,
    ticks: Sequence[Tuple[float, str]],
    unit: str = "Km",
    fontsize: float = 6.2,
) -> None:
    """Draw classic ArcGIS alternating black-and-white scalebar matching BMKG templates."""
    # Alternating segments: [0..0.125, 0.125..0.25, 0.25..0.5, 0.5..0.75, 0.75..1.0]
    segs = [(0.0, 0.125, True), (0.125, 0.25, False), (0.25, 0.50, True), (0.50, 0.75, False), (0.75, 1.0, True)]
    for s0, s1, is_black in segs:
        ax.add_patch(
            Rectangle(
                (x0 + s0 * width, y0),
                (s1 - s0) * width,
                height,
                facecolor="#000000" if is_black else "#ffffff",
                edgecolor="#000000",
                linewidth=0.65,
            )
        )
    for frac, lbl in ticks:
        tx = x0 + frac * width
        ax.plot([tx, tx], [y0, y0 - height * 0.45], color="#000000", lw=0.6)
        ax.text(tx, y0 - height * 0.65, lbl, ha="center", va="top", fontsize=fontsize, fontweight="bold", color="#000000")
    ax.text(x0 + width + 0.015, y0 + height * 0.2, unit, ha="left", va="center", fontsize=fontsize, fontweight="bold", color="#000000")


def _draw_kepri_footer_title_box(ax, product: RasterProduct, *, compact: bool = False) -> None:
    """Centered official BMKG Stamet RHF footer box matching KEPRI & PULAU templates."""
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")

    is_hth = product.layer == "HTH"
    is_pred = product.mode == "PREDIKSI"
    vintage = (product.metadata or {}).get("vintage_date")

    # Build exact uppercase header lines matching template
    if is_hth:
        l1 = "MONITORING HARI TANPA HUJAN"
        l2 = "BERTURUT-TURUT"
        l3 = "PROVINSI KEPULAUAN RIAU"
    else:
        layer_lbl = {
            "CH": "CURAH HUJAN",
            "SH": "SIFAT HUJAN",
            "HH": "HARI HUJAN",
            "SPI": f"SPI ({(product.metadata or {}).get('spi_scale') or 'SPI-1'})",
        }.get(product.layer, product.layer)
        mode_lbl = "PREDIKSI" if is_pred else "ANALISIS"
        l1 = f"PETA {mode_lbl} {layer_lbl}"
        raw_p = str(product.period_label or "").strip().upper()
        parts_p = raw_p.split()
        # Official template format: "DESEMBER I 2026" (Month Roman Year) instead of "II SEPTEMBER 2026"
        if len(parts_p) == 4 and parts_p[0] == "DASARIAN":
            l2 = f"{parts_p[2]} {parts_p[1]} {parts_p[3]}"
        else:
            l2 = raw_p.replace("DASARIAN ", "")
            if product.map_family == "BULANAN" and not l2.startswith("BULAN "):
                l2 = f"BULAN {l2}" if not is_pred else l2
        l3 = "PROVINSI KEPULAUAN RIAU"

    # Enforce ONE identical uniform font size across primary title AND station identity/contact block (through Email)
    fs_title_identity = 8.4 if not compact else 7.6
    ax.text(0.50, 0.96 if not is_hth else 0.97, l1, ha="center", va="top", fontsize=fs_title_identity, fontweight="bold", color="#000000")
    ax.text(0.50, 0.86 if not is_hth else 0.88, l2, ha="center", va="top", fontsize=fs_title_identity, fontweight="bold", color="#000000")
    ax.text(0.50, 0.76 if not is_hth else 0.79, l3, ha="center", va="top", fontsize=fs_title_identity, fontweight="bold", color="#000000")

    if is_hth:
        ax.text(
            0.50, 0.70, "MONITORING OF CONSECUTIVE NO RAIN DAYS",
            ha="center", va="top", fontsize=6.4 if not compact else 5.8, style="italic", fontweight="bold", color="#000000",
        )
        upd = (product.metadata or {}).get("update_label") or product.subtitle
        ax.text(
            0.50, 0.625, upd,
            ha="center", va="top", fontsize=7.6 if not compact else 6.8, fontweight="bold", color="#1565C0",
        )
        logo_y = 0.455
        logo_zoom = 0.100 if not compact else 0.080
    elif is_pred and vintage:
        v_fmt = str(vintage).replace("-", ".")
        ax.text(
            0.50, 0.675, f"Update : {v_fmt}",
            ha="center", va="top", fontsize=7.0 if not compact else 6.2, fontweight="bold", color="#1565C0",
        )
        logo_y = 0.495
        logo_zoom = 0.105 if not compact else 0.082
    else:
        logo_y = 0.535
        logo_zoom = 0.115 if not compact else 0.088

    logo = _load_logo_array()
    if logo is not None:
        ab = AnnotationBbox(
            OffsetImage(logo, zoom=logo_zoom),
            (0.50, logo_y),
            frameon=False,
        )
        ax.add_artist(ab)

    ax.text(
        0.50, 0.345 if not is_hth else 0.325,
        "STASIUN METEOROLOGI RHF TANJUNGPINANG",
        ha="center", va="top", fontsize=fs_title_identity, fontweight="bold", color="#000000",
    )
    ax.text(
        0.50, 0.255 if not is_hth else 0.240,
        "Area Perkantoran Bandara RHF Tanjungpinang\n"
        "Telp. (0771) 4444005   HP. 08117786091\n"
        "Email: stamet.tanjungpinang@bmkg.go.id",
        ha="center", va="top", fontsize=fs_title_identity, fontweight="bold", color="#000000", linespacing=1.24,
    )


def _draw_kepri_footer_legend_box(ax, palette_key: str, *, compact: bool = False) -> None:
    """Official KETERANGAN footer box matching exact 3-col CH, vertical-bar SH, and circle HTH templates."""
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")

    fs_hdr = 7.4 if not compact else 6.8
    fs_lbl = 6.4 if not compact else 5.8

    # Top strip: KETERANGAN + Batas Provinsi (red dashed) + Batas Kecamatan (solid black)
    ax.text(0.03, 0.96, "KETERANGAN", ha="left", va="top", fontsize=fs_hdr, fontweight="bold", color="#000000")
    ax.plot([0.03, 0.14], [0.85, 0.85], linestyle="--", color="#D62828", linewidth=1.1, dashes=(3.5, 2.5))
    ax.text(0.17, 0.85, "Batas Provinsi", ha="left", va="center", fontsize=fs_lbl, fontweight="bold", color="#000000")
    ax.plot([0.03, 0.14], [0.76, 0.76], linestyle="-", color="#000000", linewidth=0.9)
    ax.text(0.17, 0.76, "Batas Kecamatan", ha="left", va="center", fontsize=fs_lbl, fontweight="bold", color="#000000")
    # Horizontal black divider line
    ax.plot([0.0, 1.0], [0.69, 0.69], color="#000000", linewidth=1.0)

    if palette_key in ("CH_DASARIAN", "CH_BULANAN"):
        _, entries = LEGEND_SPECS[palette_key]
        ax.text(0.03, 0.65, "CURAH HUJAN (mm)", ha="left", va="top", fontsize=fs_hdr, fontweight="bold", color="#000000")

        # 3-Column exact layout: Col 1 RENDAH (1..3), Col 2 MENENGAH (4..6), Col 3 TINGGI (7..8) + SANGAT TINGGI (9)
        cols = [
            (0.03, "RENDAH", entries[0:3]),
            (0.34, "MENENGAH", entries[3:6]),
            (0.67, "TINGGI", entries[6:8]),
        ]
        sw_w, sw_h = 0.105, 0.088
        for cx, grp_lbl, grp_items in cols:
            ax.text(cx, 0.54, grp_lbl, ha="left", va="top", fontsize=fs_lbl, fontweight="bold", color="#000000")
            for idx, (_c, hx, lbl) in enumerate(grp_items):
                y = 0.37 - idx * 0.125
                ax.add_patch(Rectangle((cx, y), sw_w, sw_h, facecolor=hx, edgecolor="#111111", linewidth=0.55))
                ax.text(cx + sw_w + 0.025, y + sw_h / 2, lbl, ha="left", va="center", fontsize=fs_lbl, fontweight="bold", color="#000000")

        # SANGAT TINGGI in bottom of col 3
        cx3 = 0.67
        ax.text(cx3, 0.19, "SANGAT TINGGI", ha="left", va="top", fontsize=fs_lbl * 0.92, fontweight="bold", color="#000000")
        _c9, hx9, lbl9 = entries[8]
        ax.add_patch(Rectangle((cx3, 0.045), sw_w, sw_h, facecolor=hx9, edgecolor="#111111", linewidth=0.55))
        ax.text(cx3 + sw_w + 0.025, 0.045 + sw_h / 2, lbl9, ha="left", va="center", fontsize=fs_lbl, fontweight="bold", color="#000000")

    elif palette_key == "SH":
        _, entries = LEGEND_SPECS["SH"]
        # Vertical divider & 90-deg rotated "SIFAT HUJAN" strip on left
        ax.plot([0.115, 0.115], [0.0, 0.69], color="#000000", linewidth=0.9)
        ax.text(0.058, 0.345, "SIFAT HUJAN", ha="center", va="center", rotation=90, fontsize=fs_hdr, fontweight="bold", color="#000000")

        sw_w, sw_h = 0.11, 0.085
        # Col 1: BAWAH NORMAL (1..3) + NORMAL (4)
        c1 = 0.145
        ax.text(c1, 0.65, "BAWAH NORMAL", ha="left", va="top", fontsize=fs_lbl, fontweight="bold", color="#000000")
        for idx, (_c, hx, lbl) in enumerate(entries[0:3]):
            y = 0.48 - idx * 0.112
            ax.add_patch(Rectangle((c1, y), sw_w, sw_h, facecolor=hx, edgecolor="#111111", linewidth=0.55))
            ax.text(c1 + sw_w + 0.03, y + sw_h / 2, lbl, ha="left", va="center", fontsize=fs_lbl, fontweight="bold", color="#000000")
        ax.text(c1, 0.21, "NORMAL", ha="left", va="top", fontsize=fs_lbl, fontweight="bold", color="#000000")
        _c4, hx4, lbl4 = entries[3]
        ax.add_patch(Rectangle((c1, 0.045), sw_w, sw_h, facecolor=hx4, edgecolor="#111111", linewidth=0.55))
        ax.text(c1 + sw_w + 0.03, 0.045 + sw_h / 2, lbl4, ha="left", va="center", fontsize=fs_lbl, fontweight="bold", color="#000000")

        # Col 2: ATAS NORMAL (5..7)
        c2 = 0.58
        ax.text(c2, 0.54, "ATAS NORMAL", ha="left", va="top", fontsize=fs_lbl, fontweight="bold", color="#000000")
        for idx, (_c, hx, lbl) in enumerate(entries[4:7]):
            y = 0.37 - idx * 0.115
            ax.add_patch(Rectangle((c2, y), sw_w, sw_h, facecolor=hx, edgecolor="#111111", linewidth=0.55))
            ax.text(c2 + sw_w + 0.03, y + sw_h / 2, lbl, ha="left", va="center", fontsize=fs_lbl, fontweight="bold", color="#000000")

    elif palette_key == "HTH":
        _, entries = LEGEND_SPECS["HTH"]
        ax.text(0.03, 0.65, "KLASIFIKASI JUMLAH HARI (Days)", ha="left", va="top", fontsize=fs_hdr * 0.94, fontweight="bold", color="#000000")
        for idx, (code, hx, lbl) in enumerate(entries):
            y = 0.525 - idx * 0.078
            msize = 16 if code == 7 else 44
            ax.scatter([0.06], [y], s=msize, c=[hx], edgecolors="#000000", linewidths=0.65)
            ax.text(0.115, y, lbl, ha="left", va="center", fontsize=fs_lbl * 0.94, fontweight="bold", color="#000000")

    else:
        legend_title, entries = LEGEND_SPECS[palette_key]
        ax.text(0.03, 0.65, legend_title, ha="left", va="top", fontsize=fs_hdr, fontweight="bold", color="#000000")
        cols_n = 2 if len(entries) > 4 else 1
        rows_per = int(np.ceil(len(entries) / cols_n))
        for idx, (_c, hx, lbl) in enumerate(entries):
            ci = idx // rows_per
            ri = idx % rows_per
            x = 0.03 + ci * 0.48
            y = 0.48 - ri * 0.125
            ax.add_patch(Rectangle((x, y), 0.09, 0.085, facecolor=hx, edgecolor="#111111", linewidth=0.55))
            ax.text(x + 0.11, y + 0.042, lbl, ha="left", va="center", fontsize=fs_lbl * 0.92, fontweight="bold", color="#000000")


def _draw_kepri_footer_right_box(ax) -> None:
    """Right footer box: 8-point compass rose + 0..200 Km scale bar + Sumber Peta (BIG/BMKG)."""
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")

    _draw_8point_compass_rose(ax, 0.48, 0.70, 0.18, fontsize=7.6)
    _draw_bmkg_scalebar(
        ax,
        x0=0.04,
        y0=0.38,
        width=0.81,
        height=0.045,
        ticks=[(0.0, "0"), (0.125, "25"), (0.25, "50"), (0.50, "100"), (0.75, "150"), (1.0, "200")],
        unit="Km",
        fontsize=6.2,
    )
    ax.text(
        0.04,
        0.24,
        "Sumber Peta :\n1. Peta Rupa Bumi - BIG\n2. Data Curah Hujan - BMKG",
        ha="left",
        va="top",
        fontsize=7.2,
        fontweight="bold",
        color="#000000",
        linespacing=1.35,
    )


def _plot_hth_station_markers(
    ax,
    station_points: Sequence[Dict[str, Any]],
    xlim: Tuple[float, float],
    ylim: Tuple[float, float],
    marker_size: float = 44,
) -> None:
    hth_colors = {i + 1: PALETTE_HTH_HEX[i] for i in range(7)}
    xs_rain, ys_rain = [], []
    xs_dry, ys_dry, cs_dry = [], [], []
    for p in station_points or []:
        lon, lat = p.get("lon"), p.get("lat")
        cls = p.get("hth_class")
        if lon is None or lat is None or cls not in hth_colors:
            continue
        if xlim[0] <= lon <= xlim[1] and ylim[0] <= lat <= ylim[1]:
            if cls == 7:
                xs_rain.append(lon)
                ys_rain.append(lat)
            else:
                xs_dry.append(lon)
                ys_dry.append(lat)
                cs_dry.append(hth_colors[cls])
    if xs_rain:
        ax.scatter(xs_rain, ys_rain, s=marker_size * 0.55, c=hth_colors[7], edgecolors="#000000", linewidths=0.6, zorder=8)
    if xs_dry:
        ax.scatter(xs_dry, ys_dry, s=marker_size, c=cs_dry, edgecolors="#000000", linewidths=0.75, zorder=9)


def _fig_to_jpg_bytes(fig: Figure, dpi: int = 150) -> bytes:
    canvas = FigureCanvasAgg(fig)
    buf_png = io.BytesIO()
    canvas.print_png(buf_png)
    buf_png.seek(0)
    im = Image.open(buf_png).convert("RGB")
    buf_jpg = io.BytesIO()
    im.save(buf_jpg, format="JPEG", quality=92, dpi=(dpi, dpi))
    return buf_jpg.getvalue()


# ==============================================================================
# LAYOUT 1: KEPRI PENUH (LANDSCAPE 10.24 x 7.24 in @ 150 DPI)
# ==============================================================================

def render_layout_kepri_jpg(product: RasterProduct, dpi: int = 150) -> bytes:
    fig = Figure(figsize=(10.24, 7.24), dpi=dpi, facecolor="#ffffff")
    geoms = _cached_kecamatan_geoms()
    palette_key = get_palette_key(product)
    cmap, norm = _build_cmap_and_norm(palette_key)
    is_hth = product.layer == "HTH"

    # Outer black page frame
    fig.patches.append(
        Rectangle((0.015, 0.012), 0.970, 0.976, fill=False, edgecolor="#000000", linewidth=1.2, transform=fig.transFigure)
    )

    # Main Map Frame (upper ~63%)
    ax_main = fig.add_axes([0.036, 0.335, 0.928, 0.628])
    xlim = (103.05, 109.95)
    ylim = (-0.88, 2.38)
    ax_main.set_xlim(xlim)
    ax_main.set_ylim(ylim)
    _draw_ocean_gradient(ax_main, xlim, ylim)
    _draw_neighbor_land(ax_main)

    if is_hth:
        _draw_kecamatan_boundaries(ax_main, geoms, facecolor="#EFECE4", edgecolor="#000000", linewidth=0.60, zorder=3)
        _plot_hth_station_markers(ax_main, product.station_points or [], xlim, ylim, marker_size=44)
    else:
        _imshow_raster_window(ax_main, product, xlim, ylim, cmap, norm)
        _draw_kecamatan_boundaries(ax_main, geoms, facecolor="none", edgecolor="#000000", linewidth=0.58, zorder=4)

    _draw_province_border_lines(ax_main)

    # Exact 4-sided DMS ticks matching official template
    xticks = [103.5, 104.25, 105.0, 105.75, 106.5, 107.25, 108.0, 108.75, 109.5]
    yticks = [-0.75, 0.0, 0.75, 1.5, 2.25]
    ax_main.set_xticks(xticks)
    ax_main.set_yticks(yticks)
    ax_main.set_xticklabels([_fmt_dms_template(x, False) for x in xticks], fontsize=6.6, color="#000000")
    ax_main.set_yticklabels([_fmt_dms_template(y, True) for y in yticks], fontsize=6.6, color="#000000", rotation=90, va="center")
    ax_main.tick_params(axis="x", top=True, bottom=True, labeltop=True, labelbottom=True, length=3.0, width=0.6, pad=2)
    ax_main.tick_params(axis="y", left=True, right=True, labelleft=True, labelright=True, length=3.0, width=0.6, pad=2)
    ax_main.grid(True, linestyle="-", linewidth=0.35, color="#1e293b", alpha=0.40, zorder=1)
    for spine in ax_main.spines.values():
        spine.set_edgecolor("#000000")
        spine.set_linewidth(1.1)

    # Geographic labels (exact positions & rotations matching template)
    geo_labels = [
        (103.58, 1.85, "Johor", 7.8, True, "#000000", 0),
        (103.75, 1.35, "Singapore", 7.6, True, "#000000", 0),
        (103.32, 0.62, "P. KARIMUN", 6.8, True, "#000000", -46),
        (103.98, 1.15, "P. BATAM", 6.8, True, "#000000", -22),
        (104.70, 1.14, "P. BINTAN", 6.8, True, "#000000", -48),
        (104.48, 0.62, "Selat Riau", 6.4, True, "#0B3D78", -46),
        (104.34, -0.05, "P. LINGGA", 6.6, True, "#000000", -46),
        (104.60, -0.58, "P. SINGKEP", 6.5, True, "#000000", 48),
        (104.08, -0.56, "Selat Berhala", 6.3, True, "#0B3D78", -38),
        (106.72, 0.15, "Selat Karimata", 8.0, True, "#0B3D78", -43),
        (107.48, 0.78, "P. TAMBELAN", 6.6, True, "#000000", 0),
    ]
    for lx, ly, txt, fs, bold, col, rot in geo_labels:
        ax_main.text(
            lx, ly, txt,
            fontsize=fs,
            fontweight="bold" if bold else "normal",
            color=col,
            rotation=rot,
            ha="center",
            va="center",
            zorder=10,
        )
    # Render LAUT NATUNA cleanly across the northern sea in figure coordinates (never hidden behind insets)
    fig.text(0.758, 0.772, "L A U T   N A T U N A", fontsize=8.4, fontweight="bold", color="#0B3D78", ha="center", va="center", zorder=15)

    # Inset 1 (Upper-Right Left): KEP. ANAMBAS (Thick Yellow Border #F4E842, ArcMap compact zoom)
    ax_anb = fig.add_axes([0.580, 0.728, 0.162, 0.220])
    anb_xlim, anb_ylim = (105.58, 106.50), (2.62, 3.50)
    ax_anb.set_xlim(anb_xlim)
    ax_anb.set_ylim(anb_ylim)
    _draw_ocean_gradient(ax_anb, anb_xlim, anb_ylim)
    anb_geoms = [g for g in geoms if "ANAMBAS" in g["kabkot"]]
    if is_hth:
        _draw_kecamatan_boundaries(ax_anb, anb_geoms, facecolor="#EFECE4", edgecolor="#000000", linewidth=0.55, zorder=3)
        _plot_hth_station_markers(ax_anb, product.station_points or [], anb_xlim, anb_ylim, marker_size=36)
    else:
        _imshow_raster_window(ax_anb, product, anb_xlim, anb_ylim, cmap, norm, max_dim=800)
        _draw_kecamatan_boundaries(ax_anb, anb_geoms, facecolor="none", edgecolor="#000000", linewidth=0.55, zorder=4)
    ax_anb.set_xticks([105.95, 106.45])
    ax_anb.set_yticks([2.95, 3.42])
    ax_anb.set_xticklabels(["106° E", "107° E"], fontsize=5.6, fontweight="bold", color="#000000")
    ax_anb.set_yticklabels(["3° N", "4° N"], fontsize=5.6, fontweight="bold", color="#000000", rotation=90, va="center")
    ax_anb.tick_params(axis="x", top=True, bottom=True, labeltop=True, labelbottom=True, length=2.0, width=0.5, pad=1.5)
    ax_anb.tick_params(axis="y", left=True, right=True, labelleft=True, labelright=True, length=2.0, width=0.5, pad=1.5)
    ax_anb.text(105.62, 3.38, "KEP. ANAMBAS", fontsize=7.2, fontweight="bold", color="#000000", ha="left", va="center", zorder=10)
    for spine in ax_anb.spines.values():
        spine.set_edgecolor("#F4E842")
        spine.set_linewidth(2.3)

    # Inset 2 (Upper-Right): P. NATUNA (Thick Red Border #D92027, ArcMap compact zoom)
    ax_ntx = fig.add_axes([0.788, 0.655, 0.162, 0.293])
    ntx_xlim, ntx_ylim = (107.66, 109.18), (2.36, 4.34)
    ax_ntx.set_xlim(ntx_xlim)
    ax_ntx.set_ylim(ntx_ylim)
    _draw_ocean_gradient(ax_ntx, ntx_xlim, ntx_ylim)
    ntx_geoms = [g for g in geoms if "NATUNA" in g["kabkot"]]
    if is_hth:
        _draw_kecamatan_boundaries(ax_ntx, ntx_geoms, facecolor="#EFECE4", edgecolor="#000000", linewidth=0.55, zorder=3)
        _plot_hth_station_markers(ax_ntx, product.station_points or [], ntx_xlim, ntx_ylim, marker_size=34)
    else:
        _imshow_raster_window(ax_ntx, product, ntx_xlim, ntx_ylim, cmap, norm, max_dim=800)
        _draw_kecamatan_boundaries(ax_ntx, ntx_geoms, facecolor="none", edgecolor="#000000", linewidth=0.55, zorder=4)
    ax_ntx.set_xticks([108.0, 108.95])
    ax_ntx.set_yticks([2.95, 3.95])
    ax_ntx.set_xticklabels(["108° E", "109° E"], fontsize=5.6, fontweight="bold", color="#000000")
    ax_ntx.set_yticklabels(["3° N", "4° N"], fontsize=5.6, fontweight="bold", color="#000000", rotation=90, va="center")
    ax_ntx.tick_params(axis="x", top=True, bottom=True, labeltop=True, labelbottom=True, length=2.0, width=0.5, pad=1.5)
    ax_ntx.tick_params(axis="y", left=True, right=True, labelleft=True, labelright=True, length=2.0, width=0.5, pad=1.5)
    ax_ntx.text(108.66, 4.22, "P. NATUNA", fontsize=7.2, fontweight="bold", color="#000000", ha="center", va="center", zorder=10)
    for spine in ax_ntx.spines.values():
        spine.set_edgecolor("#D92027")
        spine.set_linewidth(2.3)

    # 3 Separate Crisp Black-Framed Footer Boxes (widened left box to fit uniform title + identity/email cleanly)
    footer_boxes = [
        (0.036, 0.024, 0.342, 0.282),
        (0.388, 0.024, 0.312, 0.282),
        (0.710, 0.024, 0.254, 0.282),
    ]
    _draw_kepri_footer_title_box(fig.add_axes(list(footer_boxes[0])), product, compact=False)
    _draw_kepri_footer_legend_box(fig.add_axes(list(footer_boxes[1])), palette_key, compact=False)
    _draw_kepri_footer_right_box(fig.add_axes(list(footer_boxes[2])))

    for bx, by, bw, bh in footer_boxes:
        fig.patches.append(
            Rectangle((bx, by), bw, bh, fill=False, edgecolor="#000000", linewidth=1.3, transform=fig.transFigure)
        )

    return _fig_to_jpg_bytes(fig, dpi=dpi)


# ==============================================================================
# LAYOUT 2: PULAU / PER PULAU (PORTRAIT 7.24 x 10.23 in @ 150 DPI, WHITE BG 3x2)
# ==============================================================================

def _get_neighbor_context_geoms(
    geoms: Sequence[Dict[str, Any]],
    focal_kabs: Sequence[str],
    xlim: Tuple[float, float],
    ylim: Tuple[float, float],
) -> List[Dict[str, Any]]:
    """Return non-focal Kepri kecamatan polygons whose bounding box intersects the panel viewport."""
    focal_set = {str(k).upper() for k in focal_kabs}
    return [
        g
        for g in geoms
        if str(g.get("kabkot") or "").upper() not in focal_set
        and g["bounds"][2] >= xlim[0]
        and g["bounds"][0] <= xlim[1]
        and g["bounds"][3] >= ylim[0]
        and g["bounds"][1] <= ylim[1]
    ]


def render_layout_pulau_jpg(product: RasterProduct, dpi: int = 150) -> bytes:
    fig = Figure(figsize=(7.24, 10.23), dpi=dpi, facecolor="#ffffff")
    geoms = _cached_kecamatan_geoms()
    palette_key = get_palette_key(product)
    cmap, norm = _build_cmap_and_norm(palette_key)
    is_hth = product.layer == "HTH"

    # 6 panels (3 rows x 2 cols), clean WHITE background (#FFFFFF), compact ArcMap ~90-96% island fill
    # Mini-inset tuple: (label, xlim, ylim, width_frac, height_frac) matching exact ArcMap proportions:
    # - TAMBELAN: 42.1% width x 43.9% height of Panel 3
    # - SUBI & SERASAN: 56.1% width x 54.4% height of Panel 6
    panels = [
        ("Kabupaten Karimun", ("KARIMUN",), (103.24, 104.14), (0.46, 1.19), None, [("Kota Batam", 103.93, 1.10, 0)]),
        ("Kota Batam", ("BATAM",), (103.64, 104.38), (0.58, 1.195), None, [("Kabupaten Karimun", 103.78, 0.85, 0)]),
        (
            "Kota Tanjungpinang &\nKabupaten Bintan",
            ("BINTAN", "TANJUNGPINANG"),
            (104.19, 105.08),
            (0.62, 1.33),
            ("TAMBELAN", (107.350, 107.645), (0.892, 1.140), 0.421, 0.439),
            [("Kota Batam", 104.26, 0.69, -42)],
        ),
        ("Kabupaten Lingga", ("LINGGA",), (103.78, 105.33), (-0.72, 0.53), None, []),
        ("Kabupaten Anambas", ("KEPULAUAN ANAMBAS",), (105.54, 106.54), (2.64, 3.455), None, []),
        (
            "Kabupaten Natuna",
            ("NATUNA",),
            (107.60, 109.32),
            (3.52, 4.86),
            ("SUBI & SERASAN", (108.46, 109.28), (2.42, 3.11), 0.561, 0.544),
            [],
        ),
    ]

    left_xs = [0.045, 0.498]
    row_ys = [0.718, 0.455, 0.192]
    pw, ph = 0.453, 0.258

    for idx, (ptitle, kabs, xlim, ylim, mini_inset, neighbor_notes) in enumerate(panels):
        r_i = idx // 2
        c_i = idx % 2
        ax = fig.add_axes([left_xs[c_i], row_ys[r_i], pw, ph])
        ax.set_facecolor("#ffffff")
        ax.set_xlim(xlim)
        ax.set_ylim(ylim)

        # Render full raster within viewport + crisp solid-black 80-kecamatan boundaries (#000000)
        sub_geoms = [g for g in geoms if g["kabkot"] in kabs]
        if is_hth:
            # Draw uncolored neighboring Kepri land polygons intersecting viewport as clean coastline context
            neighbor_geoms = _get_neighbor_context_geoms(geoms, kabs, xlim, ylim)
            if neighbor_geoms:
                _draw_kecamatan_boundaries(
                    ax,
                    neighbor_geoms,
                    facecolor="none",
                    edgecolor="#94A3B8",
                    linewidth=0.55,
                    zorder=2,
                )
            _draw_kecamatan_boundaries(ax, sub_geoms, facecolor="#EFECE4", edgecolor="#000000", linewidth=0.68, zorder=3)
            _plot_hth_station_markers(ax, product.station_points or [], xlim, ylim, marker_size=32)
        else:
            _imshow_raster_window(ax, product, xlim, ylim, cmap, norm, max_dim=900)
            _draw_kecamatan_boundaries(ax, sub_geoms, facecolor="none", edgecolor="#000000", linewidth=0.68, zorder=4)

        # Uppercase kecamatan labels with tuned de-overlap spacing (denser allowance for Kota Batam)
        is_batam_panel = "BATAM" in kabs
        placed_pts: List[Tuple[float, float]] = []
        min_dx = (xlim[1] - xlim[0]) * (0.075 if is_batam_panel else 0.115)
        min_dy = (ylim[1] - ylim[0]) * (0.036 if is_batam_panel else 0.050)
        min_area = 0.0003 if is_batam_panel else 0.0008
        for g in sorted(sub_geoms, key=lambda item: item["area"], reverse=True):
            lx, ly = g["label_xy"]
            if not (xlim[0] + 0.015 <= lx <= xlim[1] - 0.015 and ylim[0] + 0.015 <= ly <= ylim[1] - 0.015 and g["area"] > min_area):
                continue
            # Avoid drawing labels underneath the upper-right mini-inset
            if mini_inset is not None:
                _in_lbl, _ix, _iy, _iw_frac, _ih_frac = mini_inset
                if lx > xlim[0] + (xlim[1] - xlim[0]) * (1.0 - _iw_frac) and ly > ylim[0] + (ylim[1] - ylim[0]) * (1.0 - _ih_frac):
                    continue
            if any(abs(lx - px) < min_dx and abs(ly - py) < min_dy for px, py in placed_pts):
                continue
            placed_pts.append((lx, ly))
            ax.text(
                lx, ly, g["kecamatan"],
                fontsize=4.3 if is_batam_panel else 4.6, fontweight="bold", color="#000000",
                ha="center", va="center", zorder=6,
                path_effects=[path_effects.withStroke(linewidth=1.0, foreground="#ffffff", alpha=0.78)],
            )

        # Optional adjacent regency context notes
        for n_txt, nx, ny, nrot in neighbor_notes:
            ax.text(nx, ny, n_txt, fontsize=7.5, fontweight="bold", color="#000000", rotation=nrot, ha="center", va="center", zorder=7)

        # Regency title placed cleanly in bottom-right corner matching template
        ax.text(
            0.975, 0.025, ptitle,
            transform=ax.transAxes, ha="right", va="bottom",
            fontsize=8.2, fontweight="bold", color="#000000",
            bbox=dict(facecolor="#ffffff", edgecolor="none", alpha=0.80, pad=1.2),
            zorder=9,
        )

        ax.set_xticks([])
        ax.set_yticks([])
        for spine in ax.spines.values():
            spine.set_edgecolor("#000000")
            spine.set_linewidth(1.0)

        # Optional crisp white-background upper-right mini inset (Tambelan 42.1%x43.9% / Subi-Serasan 56.1%x54.4%)
        if mini_inset is not None:
            in_lbl, ix, iy, iw_frac, ih_frac = mini_inset
            in_w, in_h = pw * iw_frac, ph * ih_frac
            ax_in = fig.add_axes([left_xs[c_i] + pw - in_w, row_ys[r_i] + ph - in_h, in_w, in_h], zorder=12)
            ax_in.set_facecolor("#ffffff")
            ax_in.patch.set_alpha(1.0)
            ax_in.set_xlim(ix)
            ax_in.set_ylim(iy)
            if is_hth:
                _draw_kecamatan_boundaries(ax_in, sub_geoms, facecolor="#EFECE4", edgecolor="#000000", linewidth=0.58, zorder=3)
                _plot_hth_station_markers(ax_in, product.station_points or [], ix, iy, marker_size=22)
            else:
                _imshow_raster_window(ax_in, product, ix, iy, cmap, norm, max_dim=400)
                _draw_kecamatan_boundaries(ax_in, sub_geoms, facecolor="none", edgecolor="#000000", linewidth=0.58, zorder=4)
            for g in sub_geoms:
                lx, ly = g["label_xy"]
                if ix[0] <= lx <= ix[1] and iy[0] <= ly <= iy[1]:
                    k_nm = g["kecamatan"]
                    # Prevent SERASAN and SERASAN TIMUR text overlap inside Subi/Serasan mini-inset
                    dy_off = 0.0
                    dx_off = 0.0
                    if k_nm == "TAMBELAN":
                        # Place TAMBELAN label cleanly above the main island cluster without overlapping islands
                        lx, ly = 107.495, 1.072
                    elif k_nm == "SERASAN":
                        dy_off = 0.042
                        dx_off = -0.038
                    elif k_nm == "SERASAN TIMUR":
                        dy_off = -0.048
                        dx_off = 0.028
                    ax_in.text(
                        lx + dx_off, ly + dy_off, k_nm,
                        fontsize=4.5, fontweight="bold", color="#000000",
                        ha="center", va="center", zorder=6,
                        path_effects=[path_effects.withStroke(linewidth=0.9, foreground="#ffffff", alpha=0.75)],
                    )
            ax_in.set_xticks([])
            ax_in.set_yticks([])
            for spine in ax_in.spines.values():
                spine.set_edgecolor("#000000")
                spine.set_linewidth(0.95)

    # Unified 2-Column Black-Framed Footer Box at bottom (left box widened slightly for uniform title + identity)
    f_box = (0.045, 0.022, 0.906, 0.156)
    _draw_kepri_footer_title_box(fig.add_axes([0.047, 0.024, 0.466, 0.152]), product, compact=True)
    _draw_kepri_footer_legend_box(fig.add_axes([0.518, 0.024, 0.431, 0.152]), palette_key, compact=True)

    fig.patches.append(
        Rectangle((f_box[0], f_box[1]), f_box[2], f_box[3], fill=False, edgecolor="#000000", linewidth=1.6, transform=fig.transFigure)
    )
    fig.patches.append(
        Rectangle((0.515, f_box[1]), 0.0008, f_box[3], facecolor="#000000", edgecolor="#000000", linewidth=0.8, transform=fig.transFigure)
    )

    return _fig_to_jpg_bytes(fig, dpi=dpi)


# ==============================================================================
# LAYOUT 3: BINTAN FOKUS (LANDSCAPE 10.23 x 7.24 in @ 150 DPI, 65% MAP + 3-BOX SIDEBAR)
# ==============================================================================

def _draw_bintan_sidebar_top_box(ax, product: RasterProduct) -> None:
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")

    is_pred = product.mode == "PREDIKSI"
    if product.map_family == "HARIAN_BINTAN":
        l1 = "PETA ANALISIS CURAH HUJAN HARIAN"
        l2 = "PULAU BINTAN"
        l3 = f"TANGGAL {str(product.period_label or '').upper()}"
    elif product.map_family == "KUMULATIF_BINTAN":
        l1 = "PETA ANALISIS CURAH HUJAN KUMULATIF"
        l2 = "PULAU BINTAN"
        l3 = f"TANGGAL {str(product.period_label or '').upper()}"
    else:
        layer_lbl = {"CH": "CURAH HUJAN", "SH": "SIFAT HUJAN", "HTH": "MONITORING HTH", "HH": "HARI HUJAN", "SPI": "SPI"}.get(product.layer, product.layer)
        mode_lbl = "PREDIKSI" if is_pred else "ANALISIS"
        l1 = f"PETA {mode_lbl} {layer_lbl}"
        l2 = "PULAU BINTAN"
        l3 = str(product.period_label or "").upper()

    # Enforce ONE identical uniform font size across ALL 3 primary title lines AND station identity lines
    longest_title_len = max(len(l1), len(l2), len(l3))
    fs_title_identity = 9.9 if longest_title_len >= 34 else 10.2
    ax.text(0.50, 0.95, l1, ha="center", va="top", fontsize=fs_title_identity, fontweight="bold", color="#000000")
    ax.text(0.50, 0.84, l2, ha="center", va="top", fontsize=fs_title_identity, fontweight="bold", color="#000000")
    ax.text(0.50, 0.73, l3, ha="center", va="top", fontsize=fs_title_identity, fontweight="bold", color="#000000")

    logo = _load_logo_array()
    if logo is not None:
        ab = AnnotationBbox(OffsetImage(logo, zoom=0.132), (0.50, 0.455), frameon=False)
        ax.add_artist(ab)

    ax.text(
        0.50, 0.215,
        "STASIUN METEOROLOGI RAJA HAJI\nFISABILILLAH TANJUNGPINANG",
        ha="center", va="top", fontsize=fs_title_identity, fontweight="bold", color="#000000", linespacing=1.20,
    )


def _draw_bintan_sidebar_legend_box(ax, palette_key: str) -> None:
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")

    ax.text(0.03, 0.96, "KETERANGAN :", ha="left", va="top", fontsize=10.2, fontweight="bold", color="#000000")
    # White bordered rectangle for Batas Kecamatan matching official Harian Bintan template
    ax.add_patch(Rectangle((0.03, 0.795), 0.125, 0.072, facecolor="#ffffff", edgecolor="#000000", linewidth=0.65))
    ax.text(0.18, 0.831, "Batas Kecamatan", ha="left", va="center", fontsize=9.0, fontweight="normal", color="#000000")

    if palette_key == "HARIAN_BINTAN":
        _, entries = LEGEND_SPECS["HARIAN_BINTAN"]
        ax.text(0.03, 0.730, "CURAH HUJAN (mm) :", ha="left", va="top", fontsize=10.0, fontweight="bold", color="#000000")
        for idx, (_c, hx, lbl) in enumerate(entries):
            y = 0.585 - idx * 0.108
            ax.add_patch(Rectangle((0.03, y), 0.13, 0.076, facecolor=hx, edgecolor="#333333", linewidth=0.55))
            ax.text(0.18, y + 0.038, lbl, ha="left", va="center", fontsize=9.5, fontweight="bold", color="#000000")

    elif palette_key in ("CH_DASARIAN", "CH_BULANAN"):
        _, entries = LEGEND_SPECS[palette_key]
        ax.text(0.03, 0.740, "CURAH HUJAN (mm) :", ha="left", va="top", fontsize=9.6, fontweight="bold", color="#000000")
        for idx, (_c, hx, lbl) in enumerate(entries):
            y = 0.610 - idx * 0.072
            ax.add_patch(Rectangle((0.03, y), 0.12, 0.052, facecolor=hx, edgecolor="#111111", linewidth=0.5))
            ax.text(0.175, y + 0.026, lbl, ha="left", va="center", fontsize=8.2, fontweight="bold", color="#000000")
        # Right-side group labels matching official Bintan Dasarian/Bulanan CH layout
        groups = [
            ("RENDAH", 0.540),
            ("MENENGAH", 0.325),
            ("TINGGI", 0.145),
            ("SANGAT\nTINGGI", 0.052),
        ]
        for glbl, gy in groups:
            ax.text(0.60, gy, glbl, ha="left", va="center", fontsize=7.6, fontweight="bold", color="#111111")

    elif palette_key == "SH":
        _, entries = LEGEND_SPECS["SH"]
        ax.plot([0.11, 0.11], [0.02, 0.74], color="#000000", linewidth=0.8)
        ax.text(0.055, 0.38, "SIFAT HUJAN", ha="center", va="center", rotation=90, fontsize=7.6, fontweight="bold", color="#000000")
        # BAWAH NORMAL (3) -> NORMAL (1) -> ATAS NORMAL (3)
        rows = [
            ("BAWAH NORMAL", 0.72, entries[0:3]),
            ("NORMAL", 0.41, entries[3:4]),
            ("ATAS NORMAL", 0.28, entries[4:7]),
        ]
        for grp_lbl, top_y, grp_items in rows:
            ax.text(0.14, top_y, grp_lbl, ha="left", va="top", fontsize=6.6, fontweight="bold", color="#000000")
            for idx, (_c, hx, lbl) in enumerate(grp_items):
                y = top_y - 0.095 - idx * 0.072
                ax.add_patch(Rectangle((0.14, y), 0.12, 0.052, facecolor=hx, edgecolor="#111111", linewidth=0.5))
                ax.text(0.285, y + 0.026, lbl, ha="left", va="center", fontsize=6.8, fontweight="bold", color="#000000")

    elif palette_key == "HTH":
        _, entries = LEGEND_SPECS["HTH"]
        ax.text(0.03, 0.74, "KLASIFIKASI HTH (Hari) :", ha="left", va="top", fontsize=7.6, fontweight="bold", color="#000000")
        for idx, (code, hx, lbl) in enumerate(entries):
            y = 0.62 - idx * 0.09
            msize = 18 if code == 7 else 44
            ax.scatter([0.07], [y], s=msize, c=[hx], edgecolors="#000000", linewidths=0.65)
            ax.text(0.14, y, lbl, ha="left", va="center", fontsize=6.2, fontweight="bold", color="#000000")

    else:
        legend_title, entries = LEGEND_SPECS[palette_key]
        ax.text(0.03, 0.74, f"{legend_title} :", ha="left", va="top", fontsize=7.8, fontweight="bold", color="#000000")
        for idx, (_c, hx, lbl) in enumerate(entries):
            y = 0.61 - idx * 0.088
            ax.add_patch(Rectangle((0.03, y), 0.12, 0.06, facecolor=hx, edgecolor="#111111", linewidth=0.5))
            ax.text(0.175, y + 0.03, lbl, ha="left", va="center", fontsize=6.9, fontweight="bold", color="#000000")


def _draw_bintan_sidebar_bottom_box(ax, product: RasterProduct) -> None:
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")

    _draw_8point_compass_rose(ax, 0.50, 0.72, 0.17, fontsize=7.4)
    _draw_bmkg_scalebar(
        ax,
        x0=0.07,
        y0=0.41,
        width=0.78,
        height=0.04,
        ticks=[(0.0, "0"), (0.125, "3,75"), (0.25, "7,5"), (0.50, "15"), (0.75, "22,5"), (1.0, "30")],
        unit="KM",
        fontsize=6.1,
    )
    ax.plot([0.0, 1.0], [0.33, 0.33], color="#000000", linewidth=0.8)

    data_lbl = (
        "Data Curah Hujan Harian Stasiun Meteorologi RHF"
        if product.map_family in ("HARIAN_BINTAN", "KUMULATIF_BINTAN")
        else "Data Curah Hujan Stasiun Meteorologi RHF"
    )
    ax.text(
        0.03,
        0.295,
        f"Sumber Data :\n1. {data_lbl}\n    Tanjungpinang\n2. Peta Rupa Bumi Indonesia : BIG",
        ha="left",
        va="top",
        fontsize=7.4,
        fontweight="normal",
        color="#000000",
        linespacing=1.28,
    )


def render_layout_bintan_jpg(product: RasterProduct, dpi: int = 150) -> bytes:
    fig = Figure(figsize=(10.23, 7.24), dpi=dpi, facecolor="#ffffff")
    geoms = _cached_kecamatan_geoms()
    palette_key = get_palette_key(product)
    cmap, norm = _build_cmap_and_norm(palette_key)
    is_hth = product.layer == "HTH"

    # Outer black border frame
    fig.patches.append(
        Rectangle((0.008, 0.012), 0.984, 0.976, fill=False, edgecolor="#000000", linewidth=1.2, transform=fig.transFigure)
    )

    # Left ~64% Map Frame focused on Pulau Bintan & Kota Tanjungpinang (exact measured ArcMap BINTAN_Day.mxd framing)
    ax_map = fig.add_axes([0.036, 0.048, 0.630, 0.922])
    xlim = (104.195, 104.930)
    ylim = (0.575, 1.335)
    ax_map.set_xlim(xlim)
    ax_map.set_ylim(ylim)

    if product.map_family in ("HARIAN_BINTAN", "KUMULATIF_BINTAN"):
        _draw_ocean_gradient(ax_map, xlim, ylim, c_top="#78B8EC", c_mid="#67ABE6", c_bot="#8EC6F2")
    else:
        _draw_ocean_gradient(ax_map, xlim, ylim, c_top="#89C4EE", c_mid="#79BAE9", c_bot="#9AD0F4")

    bintan_geoms = [
        g for g in geoms
        if g["kabkot"] in ("BINTAN", "TANJUNGPINANG") and g["bounds"][2] <= 105.0
    ]

    if is_hth:
        _draw_kecamatan_boundaries(ax_map, bintan_geoms, facecolor="#EFECE4", edgecolor="#000000", linewidth=0.80, zorder=3)
        _plot_hth_station_markers(ax_map, product.station_points or [], xlim, ylim, marker_size=55)
    else:
        _imshow_raster_window(ax_map, product, xlim, ylim, cmap, norm, max_dim=1400)
        _draw_kecamatan_boundaries(ax_map, bintan_geoms, facecolor="none", edgecolor="#000000", linewidth=0.80, zorder=4)

    # Kecamatan labels with de-overlapping positions + subtle crisp 0.7pt white halo (ArcMap parity)
    for g in bintan_geoms:
        kname = g["kecamatan"]
        lx, ly = BINTAN_LABEL_OVERRIDES.get(kname, g["label_xy"])
        if xlim[0] + 0.01 <= lx <= xlim[1] - 0.01 and ylim[0] + 0.01 <= ly <= ylim[1] - 0.01:
            ax_map.text(
                lx, ly, kname,
                fontsize=5.8,
                fontweight="bold",
                color="#000000",
                ha="center",
                va="center",
                zorder=7,
                path_effects=[path_effects.withStroke(linewidth=0.75, foreground="#ffffff", alpha=0.65)],
            )

    # Bold italic waterbody labels matching official ArcMap proportions;
    # Laut Natuna shifted left of top-right Tambelan inset for clean breathing room
    ax_map.text(104.455, 1.288, "Laut Natuna", fontsize=17.0, fontweight="bold", style="italic", color="#000000", ha="center", va="center", zorder=8)
    ax_map.text(104.30, 0.715, "Selat Riau", fontsize=16.0, fontweight="bold", style="italic", color="#000000", rotation=-40, ha="center", va="center", zorder=8)
    ax_map.text(104.79, 0.665, "Selat Karimata", fontsize=16.0, fontweight="bold", style="italic", color="#000000", rotation=40, ha="center", va="center", zorder=8)

    # Fixed DMS ticks matching official template (7.8 pt Bold)
    xticks = [104 + 20 / 60, 104 + 30 / 60, 104 + 40 / 60, 104 + 50 / 60]
    yticks = [40 / 60, 50 / 60, 1.0, 1 + 10 / 60]
    ax_map.set_xticks(xticks)
    ax_map.set_yticks(yticks)
    ax_map.set_xticklabels(["104°20'E", "104°30'E", "104°40'E", "104°50'E"], fontsize=7.8, fontweight="bold", color="#000000")
    ax_map.set_yticklabels(["0°40'N", "0°50'N", "1°0'N", "1°10'N"], fontsize=7.8, fontweight="bold", color="#000000", rotation=90, va="center")
    ax_map.tick_params(axis="x", top=True, bottom=True, labeltop=False, labelbottom=True, length=3.5, width=0.8, pad=3)
    ax_map.tick_params(axis="y", left=True, right=True, labelleft=True, labelright=False, length=3.5, width=0.8, pad=3)
    ax_map.grid(True, linestyle="--", linewidth=0.45, color="#1e293b", alpha=0.45, zorder=1)
    for spine in ax_map.spines.values():
        spine.set_edgecolor("#000000")
        spine.set_linewidth(1.2)

    # Top-right framed TAMBELAN inset box flush with ax_map corner (27.0% W x 28.5% H of ax_map)
    map_x0, map_y0, map_w, map_h = 0.036, 0.048, 0.630, 0.922
    in_w_frac, in_h_frac = 0.270, 0.285
    in_w, in_h = map_w * in_w_frac, map_h * in_h_frac
    ax_tambelan = fig.add_axes([map_x0 + map_w - in_w, map_y0 + map_h - in_h, in_w, in_h], zorder=12)
    ax_tambelan.set_facecolor("#88C4F4")

    # Aspect-matched Tambelan extent enclosing validated tight Sprint 2.10 bounds (107.350..107.645, 0.892..1.140)
    t_ix = (107.350, 107.645)
    t_base_iy = (0.892, 1.140)
    phys_ratio = (in_w * 10.23) / (in_h * 7.24)
    t_dx = t_ix[1] - t_ix[0]
    t_dy = max(t_base_iy[1] - t_base_iy[0], t_dx / phys_ratio)
    t_yc = 0.5 * (t_base_iy[0] + t_base_iy[1])
    t_iy = (t_yc - 0.5 * t_dy, t_yc + 0.5 * t_dy)
    ax_tambelan.set_xlim(t_ix)
    ax_tambelan.set_ylim(t_iy)

    tambelan_geoms = [
        g for g in geoms
        if g["kabkot"] == "BINTAN" and g["bounds"][2] > 105.0
    ]
    if is_hth:
        _draw_kecamatan_boundaries(ax_tambelan, tambelan_geoms, facecolor="#EFECE4", edgecolor="#000000", linewidth=0.68, zorder=3)
        _plot_hth_station_markers(ax_tambelan, product.station_points or [], t_ix, t_iy, marker_size=36)
    else:
        if product.aux_tambelan_classified is not None and product.aux_tambelan_grid is not None:
            _imshow_grid_window(
                ax_tambelan,
                product.aux_tambelan_classified,
                product.aux_tambelan_grid,
                t_ix,
                t_iy,
                cmap,
                norm,
                max_dim=500,
            )
        else:
            _imshow_raster_window(ax_tambelan, product, t_ix, t_iy, cmap, norm, max_dim=500)
        _draw_kecamatan_boundaries(ax_tambelan, tambelan_geoms, facecolor="none", edgecolor="#000000", linewidth=0.68, zorder=4)

    ax_tambelan.text(
        107.498,
        1.122,
        "TAMBELAN",
        fontsize=6.6,
        fontweight="bold",
        color="#000000",
        ha="center",
        va="center",
        zorder=7,
        path_effects=[path_effects.withStroke(linewidth=1.1, foreground="#ffffff", alpha=0.80)],
    )
    ax_tambelan.set_xticks([])
    ax_tambelan.set_yticks([])
    for spine in ax_tambelan.spines.values():
        spine.set_edgecolor("#000000")
        spine.set_linewidth(1.15)

    # Right ~31%: 3 Separate Vertically Stacked Black-Framed Boxes (widened slightly so uniform title fits cleanly)
    sb_boxes = [
        (0.678, 0.682, 0.307, 0.288),  # Top: Title + Logo + Stamet RHF
        (0.678, 0.318, 0.307, 0.354),  # Middle: KETERANGAN + Legend
        (0.678, 0.048, 0.307, 0.260),  # Bottom: Compass + Scalebar + Sumber Data
    ]
    _draw_bintan_sidebar_top_box(fig.add_axes(list(sb_boxes[0])), product)
    _draw_bintan_sidebar_legend_box(fig.add_axes(list(sb_boxes[1])), palette_key)
    _draw_bintan_sidebar_bottom_box(fig.add_axes(list(sb_boxes[2])), product)

    for bx, by, bw, bh in sb_boxes:
        fig.patches.append(
            Rectangle((bx, by), bw, bh, fill=False, edgecolor="#000000", linewidth=1.3, transform=fig.transFigure)
        )

    return _fig_to_jpg_bytes(fig, dpi=dpi)


def render_product_jpg(product: RasterProduct, layout: str = "KEPRI", dpi: int = 150) -> Tuple[bytes, str]:
    """Render any RasterProduct into one of the 3 official 150 DPI JPG layouts."""
    lay = str(layout or "KEPRI").upper().strip()
    if product.map_family in ("HARIAN_BINTAN", "KUMULATIF_BINTAN"):
        lay = "BINTAN"

    if lay == "KEPRI":
        jpg_bytes = render_layout_kepri_jpg(product, dpi=dpi)
        fname = f"{product.base_filename}.jpg"
    elif lay == "PULAU":
        jpg_bytes = render_layout_pulau_jpg(product, dpi=dpi)
        fname = f"{product.base_filename}_PER_PULAU.jpg"
    elif lay == "BINTAN":
        jpg_bytes = render_layout_bintan_jpg(product, dpi=dpi)
        fname = (
            f"{product.base_filename}.jpg"
            if product.map_family in ("HARIAN_BINTAN", "KUMULATIF_BINTAN")
            else f"{product.base_filename}_BINTAN.jpg"
        )
    else:
        raise ValueError(f"Unsupported layout: {layout} (expected KEPRI, PULAU, or BINTAN)")

    return jpg_bytes, fname
