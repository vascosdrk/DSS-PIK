"""
backend/gis_map_renderer.py

Headless 150 DPI Publication-Ready BMKG Kepulauan Riau Cartographic Renderer
using Matplotlib OO Figure API (`Agg` backend, thread-safe, zero GUI / ArcPy / .mxd).

Implements all 3 official BMKG Stamet RHF Tanjungpinang layout templates:
  1. KEPRI Penuh (Landscape 10.24 x 7.24 in @ 150 DPI) with Anambas (yellow) & Natuna (red) insets
     + 3-column official footer (Title/Logo/Stamet RHF | Legend | Compass/Scalebar/Sources)
     + Special HTH station-point overlay mode on neutral land fill (#EFECE4).
  2. PULAU / Per Pulau (Portrait 7.24 x 10.23 in @ 150 DPI) 3x2 zoomed regency panels
     (Karimun, Batam, Tanjungpinang & Bintan + Tambelan inset, Lingga, Anambas, Natuna + Subi/Serasan inset)
     + 2-column footer.
  3. BINTAN Fokus (Landscape 10.23 x 7.24 in @ 150 DPI) Left 67% Pulau Bintan map + Right 33% stacked sidebar.
"""

from __future__ import annotations

import io
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import matplotlib
matplotlib.use("Agg")
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.collections import PatchCollection
from matplotlib.colors import BoundaryNorm, ListedColormap
from matplotlib.figure import Figure
from matplotlib.offsetbox import AnnotationBbox, OffsetImage
from matplotlib.patches import Polygon as MplPolygon, Rectangle
import numpy as np
from PIL import Image
from shapely.geometry import shape

from backend.gis_raster_engine import LandMaskGrid, RasterProduct, load_geojson_features

PROJECT_ROOT = Path(__file__).resolve().parent.parent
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
        "Curah Hujan (mm/dasarian)",
        [
            (1, PALETTE_CH_HEX[0], "0 - 10 mm"),
            (2, PALETTE_CH_HEX[1], "10 - 20 mm"),
            (3, PALETTE_CH_HEX[2], "20 - 50 mm"),
            (4, PALETTE_CH_HEX[3], "50 - 75 mm"),
            (5, PALETTE_CH_HEX[4], "75 - 100 mm"),
            (6, PALETTE_CH_HEX[5], "100 - 150 mm"),
            (7, PALETTE_CH_HEX[6], "150 - 200 mm"),
            (8, PALETTE_CH_HEX[7], "200 - 300 mm"),
            (9, PALETTE_CH_HEX[8], "> 300 mm"),
        ],
    ),
    "CH_BULANAN": (
        "Curah Hujan (mm/bulan)",
        [
            (1, PALETTE_CH_HEX[0], "0 - 20 mm"),
            (2, PALETTE_CH_HEX[1], "20 - 50 mm"),
            (3, PALETTE_CH_HEX[2], "50 - 100 mm"),
            (4, PALETTE_CH_HEX[3], "100 - 150 mm"),
            (5, PALETTE_CH_HEX[4], "150 - 200 mm"),
            (6, PALETTE_CH_HEX[5], "200 - 300 mm"),
            (7, PALETTE_CH_HEX[6], "300 - 400 mm"),
            (8, PALETTE_CH_HEX[7], "400 - 500 mm"),
            (9, PALETTE_CH_HEX[8], "> 500 mm"),
        ],
    ),
    "SH": (
        "Sifat Hujan (% Normal)",
        [
            (1, PALETTE_SH_HEX[0], "0 - 30% (BN)"),
            (2, PALETTE_SH_HEX[1], "31 - 50% (BN)"),
            (3, PALETTE_SH_HEX[2], "51 - 84% (BN)"),
            (4, PALETTE_SH_HEX[3], "85 - 115% (N)"),
            (5, PALETTE_SH_HEX[4], "116 - 150% (AN)"),
            (6, PALETTE_SH_HEX[5], "151 - 200% (AN)"),
            (7, PALETTE_SH_HEX[6], "> 200% (AN)"),
        ],
    ),
    "HTH": (
        "Hari Tanpa Hujan (HTH)",
        [
            (7, PALETTE_HTH_HEX[6], "Masih Ada Hujan"),
            (1, PALETTE_HTH_HEX[0], "1 - 5 hr (Sangat Pendek)"),
            (2, PALETTE_HTH_HEX[1], "6 - 10 hr (Pendek)"),
            (3, PALETTE_HTH_HEX[2], "11 - 20 hr (Menengah)"),
            (4, PALETTE_HTH_HEX[3], "21 - 30 hr (Panjang)"),
            (5, PALETTE_HTH_HEX[4], "31 - 60 hr (Sangat Panjang)"),
            (6, PALETTE_HTH_HEX[5], "> 60 hr (Kekeringan Ekstrem)"),
        ],
    ),
    "HARIAN_BINTAN": (
        "Curah Hujan (mm)",
        [
            (1, PALETTE_HARIAN_HEX[0], "Tidak Ada Hujan (< 0.1)"),
            (2, PALETTE_HARIAN_HEX[1], "Hujan Ringan (0.1 - 20)"),
            (3, PALETTE_HARIAN_HEX[2], "Hujan Sedang (20 - 50)"),
            (4, PALETTE_HARIAN_HEX[3], "Hujan Lebat (50 - 100)"),
            (5, PALETTE_HARIAN_HEX[4], "Hujan Sangat Lebat (100 - 150)"),
            (6, PALETTE_HARIAN_HEX[5], "Hujan Ekstrem (> 150)"),
        ],
    ),
    "HH_BULANAN": (
        "Jumlah Hari Hujan (>= 0.5 mm)",
        [
            (1, PALETTE_HH_HEX[0], "<= 10 Hari"),
            (2, PALETTE_HH_HEX[1], "11 - 20 Hari"),
            (3, PALETTE_HH_HEX[2], "> 20 Hari"),
        ],
    ),
    "SPI_BULANAN": (
        "Indeks SPI Bulanan",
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
# CACHED GEOMETRY EXTRACTION & LOGO LOADER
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
def _cached_kecamatan_geoms() -> List[Dict[str, Any]]:
    """Pre-parse all 80 kecamatan exterior/interior rings and label points once."""
    feats = load_geojson_features("kecamatan")
    out = []
    for f in feats:
        props = f.get("properties") or {}
        gm = shape(f["geometry"])
        polys = [gm] if gm.geom_type == "Polygon" else list(gm.geoms)
        rings = [np.asarray(p.exterior.coords, dtype=np.float64) for p in polys if len(p.exterior.coords) >= 3]
        # Representative point on largest polygon for clean labels
        largest = max(polys, key=lambda p: p.area)
        rp = largest.representative_point()
        out.append(
            {
                "kabkot": str(props.get("KABKOT") or "").upper(),
                "kecamatan": str(props.get("WADMKC") or props.get("KECAMATAN") or ""),
                "bounds": gm.bounds,
                "rings": rings,
                "label_xy": (rp.x, rp.y),
                "area": gm.area,
            }
        )
    return out


def _draw_kecamatan_boundaries(
    ax,
    geoms: Sequence[Dict[str, Any]],
    *,
    facecolor: str = "none",
    edgecolor: str = "#1e293b",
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
    g = product.grid
    arr = product.classified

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
        zorder=2,
    )


def _fmt_dms(val: float, is_lat: bool) -> str:
    hemi = ("N" if val >= 0 else "S") if is_lat else ("E" if val >= 0 else "W")
    av = abs(val)
    deg = int(av)
    mins = int(round((av - deg) * 60))
    if mins == 60:
        deg += 1
        mins = 0
    return f"{deg}°{mins:02d}'{hemi}" if mins else f"{deg}°{hemi}"


def _format_coord_ticks(ax, xlim: Tuple[float, float], ylim: Tuple[float, float], n_x: int = 5, n_y: int = 4, fontsize: float = 6.5) -> None:
    xs = np.linspace(xlim[0], xlim[1], n_x + 2)[1:-1]
    ys = np.linspace(ylim[0], ylim[1], n_y + 2)[1:-1]
    ax.set_xticks(xs)
    ax.set_yticks(ys)
    ax.set_xticklabels([_fmt_dms(x, False) for x in xs], fontsize=fontsize, color="#1e293b")
    ax.set_yticklabels([_fmt_dms(y, True) for y in ys], fontsize=fontsize, color="#1e293b")
    ax.grid(True, linestyle="--", linewidth=0.35, color="#1e293b", alpha=0.32, zorder=1)
    ax.tick_params(length=2.5, width=0.5, pad=2)


def _draw_compass_and_scalebar(ax, km_total: int = 200, compact: bool = False) -> None:
    """Draw crisp N/E/S/W compass rose & graphic scale bar inside a dedicated footer/sidebar axis."""
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")

    # Compass rose (centered upper half)
    cx, cy = (0.24, 0.68) if not compact else (0.50, 0.72)
    r = 0.16 if not compact else 0.14
    ax.plot([cx, cx], [cy - r, cy + r], color="#0f172a", lw=1.0)
    ax.plot([cx - r, cx + r], [cy, cy], color="#0f172a", lw=1.0)
    # Filled north triangle
    north_tri = MplPolygon(
        [(cx, cy + r * 1.15), (cx - r * 0.34, cy), (cx + r * 0.34, cy)],
        closed=True, facecolor="#0f172a", edgecolor="#0f172a", lw=0.6,
    )
    south_tri = MplPolygon(
        [(cx, cy - r * 1.0), (cx - r * 0.30, cy), (cx + r * 0.30, cy)],
        closed=True, facecolor="#ffffff", edgecolor="#0f172a", lw=0.6,
    )
    ax.add_patch(north_tri)
    ax.add_patch(south_tri)
    ax.text(cx, cy + r * 1.38, "N", ha="center", va="bottom", fontsize=7.5, fontweight="bold", color="#0f172a")
    ax.text(cx, cy - r * 1.35, "S", ha="center", va="top", fontsize=6.0, color="#334155")
    ax.text(cx + r * 1.25, cy, "E", ha="left", va="center", fontsize=6.0, color="#334155")
    ax.text(cx - r * 1.25, cy, "W", ha="right", va="center", fontsize=6.0, color="#334155")

    # Scale bar
    sx0, sy0, sw, sh = (0.48, 0.62, 0.46, 0.08) if not compact else (0.12, 0.34, 0.76, 0.07)
    n_seg = 4
    seg_w = sw / n_seg
    for i in range(n_seg):
        ax.add_patch(
            Rectangle(
                (sx0 + i * seg_w, sy0),
                seg_w,
                sh,
                facecolor="#0f172a" if i % 2 == 0 else "#ffffff",
                edgecolor="#0f172a",
                linewidth=0.6,
            )
        )
    ax.text(sx0, sy0 - 0.04, "0", ha="center", va="top", fontsize=6.0, color="#0f172a")
    ax.text(sx0 + sw / 2, sy0 - 0.04, f"{km_total // 2}", ha="center", va="top", fontsize=6.0, color="#0f172a")
    ax.text(sx0 + sw, sy0 - 0.04, f"{km_total} Km", ha="center", va="top", fontsize=6.0, fontweight="bold", color="#0f172a")

    # Sources block
    src_y = 0.28 if not compact else 0.16
    ax.text(
        0.04 if not compact else 0.06,
        src_y,
        "Sumber Peta:\n1. Peta Rupa Bumi - BIG\n2. Data Curah Hujan - BMKG",
        ha="left",
        va="top",
        fontsize=6.2,
        color="#334155",
        linespacing=1.35,
    )


def _draw_legend_box(ax, palette_key: str, *, columns: int = 2, is_hth_points: bool = False) -> None:
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")

    legend_title, entries = LEGEND_SPECS[palette_key]
    ax.text(0.02, 0.96, "KETERANGAN", ha="left", va="top", fontsize=7.5, fontweight="bold", color="#0f172a")
    ax.text(0.02, 0.85, legend_title, ha="left", va="top", fontsize=6.5, fontweight="bold", color="#334155")

    n = len(entries)
    rows_per_col = int(np.ceil(n / columns))
    col_w = 0.96 / columns
    row_h = min(0.145, 0.72 / max(rows_per_col, 1))

    for idx, (_code, hx, lbl) in enumerate(entries):
        col_i = idx // rows_per_col
        row_i = idx % rows_per_col
        x = 0.02 + col_i * col_w
        y = 0.72 - row_i * row_h
        if is_hth_points:
            ax.scatter([x + 0.032], [y - 0.025], s=32, c=hx, edgecolors="#0f172a", linewidths=0.6)
        else:
            ax.add_patch(
                Rectangle((x, y - 0.065), 0.065, 0.075, facecolor=hx, edgecolor="#1e293b", linewidth=0.45)
            )
        ax.text(x + 0.085, y - 0.028, lbl, ha="left", va="center", fontsize=6.1, color="#0f172a")

    # Boundary line item at bottom
    ax.plot([0.02, 0.09], [0.07, 0.07], color="#1e293b", lw=0.7)
    ax.text(0.11, 0.07, "Batas Kecamatan / Wilayah Administrasi", ha="left", va="center", fontsize=5.8, color="#475569")


def _draw_title_logo_box(ax, product: RasterProduct, *, compact: bool = False) -> None:
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")

    logo = _load_logo_array()
    text_x = 0.24 if logo is not None else 0.03
    if logo is not None:
        ab = AnnotationBbox(
            OffsetImage(logo, zoom=0.14 if not compact else 0.12),
            (0.115, 0.52),
            frameon=False,
        )
        ax.add_artist(ab)

    ax.text(
        text_x,
        0.93,
        product.title,
        ha="left",
        va="top",
        fontsize=7.8 if not compact else 7.2,
        fontweight="bold",
        color="#0f172a",
        wrap=True,
    )
    sub_color = "#1d4ed8" if product.layer == "HTH" else "#334155"
    ax.text(
        text_x,
        0.64,
        product.subtitle,
        ha="left",
        va="top",
        fontsize=7.2 if not compact else 6.6,
        fontweight="bold",
        style="italic" if product.layer == "HTH" else "normal",
        color=sub_color,
    )
    ax.text(
        text_x,
        0.42,
        "STASIUN METEOROLOGI RHF TANJUNGPINANG\n"
        "Area Perkantoran Bandara RHF Tanjungpinang\n"
        "Telp. (0771) 4444005 • Email: stamet.tanjungpinang@bmkg.go.id",
        ha="left",
        va="top",
        fontsize=5.5,
        color="#475569",
        linespacing=1.32,
    )


def _plot_hth_station_markers(ax, station_points: Sequence[Dict[str, Any]], xlim: Tuple[float, float], ylim: Tuple[float, float], marker_size: float = 42) -> None:
    hth_colors = {i + 1: PALETTE_HTH_HEX[i] for i in range(7)}
    xs, ys, cs = [], [], []
    for p in station_points or []:
        lon, lat = p.get("lon"), p.get("lat")
        cls = p.get("hth_class")
        if lon is None or lat is None or cls not in hth_colors:
            continue
        if xlim[0] <= lon <= xlim[1] and ylim[0] <= lat <= ylim[1]:
            xs.append(lon)
            ys.append(lat)
            cs.append(hth_colors[cls])
    if xs:
        ax.scatter(xs, ys, s=marker_size, c=cs, edgecolors="#0f172a", linewidths=0.7, zorder=8)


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

    # Outer border frame
    fig.patches.append(
        Rectangle((0.01, 0.01), 0.98, 0.98, fill=False, edgecolor="#0f172a", linewidth=1.1, transform=fig.transFigure)
    )

    # Main map axes (upper 75%)
    ax_main = fig.add_axes([0.055, 0.255, 0.92, 0.715])
    xlim = (103.0, 109.9)
    ylim = (-0.85, 2.35)
    ax_main.set_facecolor("#4F9BE6")
    ax_main.set_xlim(xlim)
    ax_main.set_ylim(ylim)

    if is_hth:
        _draw_kecamatan_boundaries(ax_main, geoms, facecolor="#EFECE4", edgecolor="#1e293b", linewidth=0.45, zorder=2)
        _plot_hth_station_markers(ax_main, product.station_points or [], xlim, ylim, marker_size=44)
    else:
        _imshow_raster_window(ax_main, product, xlim, ylim, cmap, norm)
        _draw_kecamatan_boundaries(ax_main, geoms, facecolor="none", edgecolor="#1e293b", linewidth=0.38, zorder=4)

    _format_coord_ticks(ax_main, xlim, ylim, n_x=6, n_y=4, fontsize=6.5)

    # Island & waterbody geographic annotations
    geo_labels = [
        (103.35, 1.18, "P. KARIMUN", 6.5, True, "#0f172a"),
        (104.05, 1.24, "P. BATAM", 6.5, True, "#0f172a"),
        (104.65, 1.28, "P. BINTAN", 6.8, True, "#0f172a"),
        (104.65, -0.05, "P. LINGGA", 6.5, True, "#0f172a"),
        (104.45, -0.64, "P. SINGKEP", 6.2, True, "#0f172a"),
        (107.55, 1.15, "P. TAMBELAN", 6.2, True, "#0f172a"),
        (104.22, 0.65, "Selat Riau", 6.0, False, "#0c4a6e"),
        (105.75, -0.35, "Selat Karimata", 6.8, False, "#0c4a6e"),
        (106.40, 1.75, "LAUT NATUNA", 8.0, True, "#0c4a6e"),
    ]
    for lx, ly, txt, fs, bold, col in geo_labels:
        ax_main.text(
            lx, ly, txt,
            fontsize=fs,
            fontweight="bold" if bold else "normal",
            style="normal" if bold else "italic",
            color=col,
            ha="center",
            va="center",
            zorder=9,
        )

    # Inset 1 (Upper-Right Left): KEP. ANAMBAS (Yellow border #F4E842)
    ax_anb = fig.add_axes([0.555, 0.59, 0.185, 0.355])
    anb_xlim, anb_ylim = (105.4, 106.6), (2.2, 3.6)
    ax_anb.set_facecolor("#4F9BE6")
    ax_anb.set_xlim(anb_xlim)
    ax_anb.set_ylim(anb_ylim)
    anb_geoms = [g for g in geoms if "ANAMBAS" in g["kabkot"]]
    if is_hth:
        _draw_kecamatan_boundaries(ax_anb, anb_geoms, facecolor="#EFECE4", edgecolor="#1e293b", linewidth=0.45, zorder=2)
        _plot_hth_station_markers(ax_anb, product.station_points or [], anb_xlim, anb_ylim, marker_size=38)
    else:
        _imshow_raster_window(ax_anb, product, anb_xlim, anb_ylim, cmap, norm, max_dim=800)
        _draw_kecamatan_boundaries(ax_anb, anb_geoms, facecolor="none", edgecolor="#1e293b", linewidth=0.4, zorder=4)
    _format_coord_ticks(ax_anb, anb_xlim, anb_ylim, n_x=2, n_y=2, fontsize=5.2)
    ax_anb.set_title("KEP. ANAMBAS", fontsize=6.8, fontweight="bold", pad=2, color="#0f172a", backgroundcolor="#F4E842")
    for spine in ax_anb.spines.values():
        spine.set_edgecolor("#F4E842")
        spine.set_linewidth(2.0)

    # Inset 2 (Upper-Right): P. NATUNA (Red border #D93025)
    ax_ntx = fig.add_axes([0.765, 0.59, 0.195, 0.355])
    ntx_xlim, ntx_ylim = (107.6, 109.2), (2.4, 4.85)
    ax_ntx.set_facecolor("#4F9BE6")
    ax_ntx.set_xlim(ntx_xlim)
    ax_ntx.set_ylim(ntx_ylim)
    ntx_geoms = [g for g in geoms if "NATUNA" in g["kabkot"]]
    if is_hth:
        _draw_kecamatan_boundaries(ax_ntx, ntx_geoms, facecolor="#EFECE4", edgecolor="#1e293b", linewidth=0.45, zorder=2)
        _plot_hth_station_markers(ax_ntx, product.station_points or [], ntx_xlim, ntx_ylim, marker_size=36)
    else:
        _imshow_raster_window(ax_ntx, product, ntx_xlim, ntx_ylim, cmap, norm, max_dim=800)
        _draw_kecamatan_boundaries(ax_ntx, ntx_geoms, facecolor="none", edgecolor="#1e293b", linewidth=0.4, zorder=4)
    _format_coord_ticks(ax_ntx, ntx_xlim, ntx_ylim, n_x=2, n_y=3, fontsize=5.2)
    ax_ntx.set_title("P. NATUNA", fontsize=6.8, fontweight="bold", pad=2, color="#ffffff", backgroundcolor="#D93025")
    for spine in ax_ntx.spines.values():
        spine.set_edgecolor("#D93025")
        spine.set_linewidth(2.0)

    # 3-Column Official Footer Box (bottom 20%)
    footer_boxes = [
        (0.02, 0.02, 0.35, 0.195),
        (0.375, 0.02, 0.39, 0.195),
        (0.77, 0.02, 0.21, 0.195),
    ]
    for bx, by, bw, bh in footer_boxes:
        fig.patches.append(
            Rectangle((bx, by), bw, bh, facecolor="#ffffff", edgecolor="#334155", linewidth=0.75, transform=fig.transFigure)
        )

    ax_f1 = fig.add_axes(list(footer_boxes[0]))
    ax_f2 = fig.add_axes(list(footer_boxes[1]))
    ax_f3 = fig.add_axes(list(footer_boxes[2]))

    _draw_title_logo_box(ax_f1, product)
    _draw_legend_box(ax_f2, palette_key, columns=2, is_hth_points=is_hth)
    _draw_compass_and_scalebar(ax_f3, km_total=200, compact=False)

    return _fig_to_jpg_bytes(fig, dpi=dpi)


# ==============================================================================
# LAYOUT 2: PULAU / PER PULAU (PORTRAIT 7.24 x 10.23 in @ 150 DPI, 3x2 GRID)
# ==============================================================================

def render_layout_pulau_jpg(product: RasterProduct, dpi: int = 150) -> bytes:
    fig = Figure(figsize=(7.24, 10.23), dpi=dpi, facecolor="#ffffff")
    geoms = _cached_kecamatan_geoms()
    palette_key = get_palette_key(product)
    cmap, norm = _build_cmap_and_norm(palette_key)
    is_hth = product.layer == "HTH"

    fig.patches.append(
        Rectangle((0.012, 0.01), 0.976, 0.98, fill=False, edgecolor="#0f172a", linewidth=1.0, transform=fig.transFigure)
    )

    panels = [
        ("Kabupaten Karimun", ("KARIMUN",), (103.22, 103.85), (0.55, 1.22), None),
        ("Kota Batam", ("BATAM",), (103.75, 104.35), (0.55, 1.24), None),
        (
            "Kota Tanjungpinang & Kabupaten Bintan",
            ("BINTAN", "TANJUNGPINANG"),
            (104.18, 104.88),
            (0.68, 1.28),
            ("Tambelan", (107.30, 107.80), (0.85, 1.25)),
        ),
        ("Kabupaten Lingga", ("LINGGA",), (104.05, 105.05), (-0.75, 0.35), None),
        ("Kabupaten Kepulauan Anambas", ("KEPULAUAN ANAMBAS",), (105.50, 106.55), (2.25, 3.55), None),
        (
            "Kabupaten Natuna",
            ("NATUNA",),
            (107.65, 108.60),
            (3.40, 4.82),
            ("Subi / Serasan", (108.65, 109.25), (2.40, 3.15)),
        ),
    ]

    # 3 rows x 2 cols in upper 78% of portrait canvas
    left_xs = [0.055, 0.525]
    row_ys = [0.735, 0.485, 0.235]
    pw, ph = 0.435, 0.218

    for idx, (ptitle, kabs, xlim, ylim, mini_inset) in enumerate(panels):
        r_i = idx // 2
        c_i = idx % 2
        ax = fig.add_axes([left_xs[c_i], row_ys[r_i], pw, ph])
        ax.set_facecolor("#75B7EA")
        ax.set_xlim(xlim)
        ax.set_ylim(ylim)

        sub_geoms = [g for g in geoms if g["kabkot"] in kabs]
        if is_hth:
            _draw_kecamatan_boundaries(ax, sub_geoms, facecolor="#EFECE4", edgecolor="#1e293b", linewidth=0.45, zorder=2)
            _plot_hth_station_markers(ax, product.station_points or [], xlim, ylim, marker_size=34)
        else:
            _imshow_raster_window(ax, product, xlim, ylim, cmap, norm, max_dim=800)
            _draw_kecamatan_boundaries(ax, sub_geoms, facecolor="none", edgecolor="#1e293b", linewidth=0.38, zorder=4)

        # Label largest kecamatan cleanly inside panel
        for g in sub_geoms:
            lx, ly = g["label_xy"]
            if xlim[0] + 0.02 <= lx <= xlim[1] - 0.02 and ylim[0] + 0.02 <= ly <= ylim[1] - 0.02 and g["area"] > 0.0025:
                ax.text(lx, ly, g["kecamatan"], fontsize=4.6, color="#0f172a", ha="center", va="center", zorder=6)

        _format_coord_ticks(ax, xlim, ylim, n_x=3, n_y=3, fontsize=5.2)
        ax.set_title(ptitle, fontsize=7.2, fontweight="bold", pad=3, color="#0f172a")

        # Optional mini upper-right inset (Tambelan / Subi-Serasan)
        if mini_inset is not None:
            in_lbl, ix, iy = mini_inset
            ax_in = fig.add_axes([left_xs[c_i] + pw - 0.135, row_ys[r_i] + ph - 0.072, 0.128, 0.065])
            ax_in.set_facecolor("#75B7EA")
            ax_in.set_xlim(ix)
            ax_in.set_ylim(iy)
            if is_hth:
                _draw_kecamatan_boundaries(ax_in, sub_geoms, facecolor="#EFECE4", edgecolor="#1e293b", linewidth=0.35, zorder=2)
                _plot_hth_station_markers(ax_in, product.station_points or [], ix, iy, marker_size=22)
            else:
                _imshow_raster_window(ax_in, product, ix, iy, cmap, norm, max_dim=350)
                _draw_kecamatan_boundaries(ax_in, sub_geoms, facecolor="none", edgecolor="#1e293b", linewidth=0.35, zorder=4)
            ax_in.set_xticks([])
            ax_in.set_yticks([])
            ax_in.set_title(in_lbl, fontsize=5.0, fontweight="bold", pad=1, color="#0f172a", backgroundcolor="#fef9c3")

    # 2-Column Footer Box (bottom 19%)
    f_left = (0.025, 0.02, 0.46, 0.175)
    f_right = (0.495, 0.02, 0.48, 0.175)
    for bx, by, bw, bh in (f_left, f_right):
        fig.patches.append(
            Rectangle((bx, by), bw, bh, facecolor="#ffffff", edgecolor="#334155", linewidth=0.75, transform=fig.transFigure)
        )

    _draw_title_logo_box(fig.add_axes(list(f_left)), product, compact=True)
    _draw_legend_box(fig.add_axes(list(f_right)), palette_key, columns=2, is_hth_points=is_hth)

    return _fig_to_jpg_bytes(fig, dpi=dpi)


# ==============================================================================
# LAYOUT 3: BINTAN FOKUS (LANDSCAPE 10.23 x 7.24 in @ 150 DPI, 67% MAP + 33% SIDEBAR)
# ==============================================================================

def render_layout_bintan_jpg(product: RasterProduct, dpi: int = 150) -> bytes:
    fig = Figure(figsize=(10.23, 7.24), dpi=dpi, facecolor="#ffffff")
    geoms = _cached_kecamatan_geoms()
    palette_key = get_palette_key(product)
    cmap, norm = _build_cmap_and_norm(palette_key)
    is_hth = product.layer == "HTH"

    fig.patches.append(
        Rectangle((0.01, 0.01), 0.98, 0.98, fill=False, edgecolor="#0f172a", linewidth=1.1, transform=fig.transFigure)
    )

    # Left ~67% map frame focused on Pulau Bintan & Kota Tanjungpinang
    ax_map = fig.add_axes([0.055, 0.06, 0.61, 0.89])
    xlim = (104.18, 104.93)
    ylim = (0.58, 1.25)
    ocean_hex = "#60A5EA" if product.map_family in ("HARIAN_BINTAN", "KUMULATIF_BINTAN") else "#81C0EB"
    ax_map.set_facecolor(ocean_hex)
    ax_map.set_xlim(xlim)
    ax_map.set_ylim(ylim)

    bintan_geoms = [
        g for g in geoms
        if g["kabkot"] in ("BINTAN", "TANJUNGPINANG") and g["bounds"][2] <= 105.0
    ]

    if is_hth:
        _draw_kecamatan_boundaries(ax_map, bintan_geoms, facecolor="#EFECE4", edgecolor="#1e293b", linewidth=0.55, zorder=2)
        _plot_hth_station_markers(ax_map, product.station_points or [], xlim, ylim, marker_size=55)
    else:
        _imshow_raster_window(ax_map, product, xlim, ylim, cmap, norm, max_dim=1400)
        _draw_kecamatan_boundaries(ax_map, bintan_geoms, facecolor="none", edgecolor="#1e293b", linewidth=0.5, zorder=4)

    # Kecamatan labels
    for g in bintan_geoms:
        lx, ly = g["label_xy"]
        if xlim[0] + 0.01 <= lx <= xlim[1] - 0.01 and ylim[0] + 0.01 <= ly <= ylim[1] - 0.01:
            ax_map.text(
                lx, ly, g["kecamatan"],
                fontsize=5.6,
                fontweight="bold" if g["kabkot"] == "TANJUNGPINANG" else "normal",
                color="#0f172a",
                ha="center",
                va="center",
                zorder=7,
            )

    # Waterbody labels
    ax_map.text(104.78, 1.20, "Laut Natuna", fontsize=7.5, style="italic", color="#0c4a6e", ha="center")
    ax_map.text(104.26, 0.80, "Selat Riau", fontsize=7.5, style="italic", color="#0c4a6e", ha="center")
    ax_map.text(104.74, 0.65, "Selat Karimata", fontsize=7.5, style="italic", color="#0c4a6e", ha="center")

    _format_coord_ticks(ax_map, xlim, ylim, n_x=4, n_y=4, fontsize=6.5)

    # Right ~33% stacked sidebar box (Title/Logo -> Legend -> Compass/Scale/Sources)
    sb_boxes = [
        (0.68, 0.67, 0.30, 0.28),
        (0.68, 0.29, 0.30, 0.365),
        (0.68, 0.06, 0.30, 0.215),
    ]
    for bx, by, bw, bh in sb_boxes:
        fig.patches.append(
            Rectangle((bx, by), bw, bh, facecolor="#ffffff", edgecolor="#334155", linewidth=0.75, transform=fig.transFigure)
        )

    _draw_title_logo_box(fig.add_axes(list(sb_boxes[0])), product, compact=True)
    _draw_legend_box(fig.add_axes(list(sb_boxes[1])), palette_key, columns=1, is_hth_points=is_hth)
    _draw_compass_and_scalebar(fig.add_axes(list(sb_boxes[2])), km_total=30, compact=True)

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
