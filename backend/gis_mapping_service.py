"""
backend/gis_mapping_service.py

High-level Orchestrator for Pure-Python Automated Cartography & 8-Bit GeoTIFF Mapping
(replacing all 5 ArcPy / .mxd scripts with 1-click JPG, 8-bit DEFLATE GeoTIFF, and ZIP bundles).
"""

from __future__ import annotations

import io
import zipfile
from typing import Any, Dict, List, Optional, Tuple

from backend.gis_map_renderer import render_product_jpg
from backend.gis_raster_engine import (
    RasterProduct,
    build_bulanan_raster,
    build_dasarian_ch_sh_raster,
    build_harian_bintan_raster,
    build_hth_dasarian_raster,
    build_kumulatif_bintan_raster,
    write_geotiff_uint8_bytes,
)


def get_gis_map_catalog() -> Dict[str, Any]:
    """Return supported pure-Python GIS map products, layouts, and output formats."""
    return {
        "engine": "Pure-Python Vectorized Land-Mask IDW + 150 DPI Matplotlib + 8-Bit DEFLATE GeoTIFF",
        "crs": "EPSG:4326",
        "dpi": 150,
        "geotiff_compression": "DEFLATE",
        "products": [
            {
                "map_family": "HARIAN_BINTAN",
                "label": "CH Harian Pulau Bintan",
                "cell_size_deg": 0.00015,
                "idw_mode": "VARIABLE 12 (p=2, 18 pos manual Bintan)",
                "layers": ["CH"],
                "modes": ["ANALISIS"],
                "layouts": ["BINTAN"],
                "formats": ["JPG", "TIF", "ZIP"],
                "replaces_script": "GIS_BINTAN_HARIAN_fixidw.py",
            },
            {
                "map_family": "KUMULATIF_BINTAN",
                "label": "CH Kumulatif Pulau Bintan",
                "cell_size_deg": 0.0005,
                "idw_mode": "VARIABLE 12 (p=2, 18 pos manual Bintan)",
                "layers": ["CH"],
                "modes": ["ANALISIS"],
                "layouts": ["BINTAN"],
                "formats": ["JPG", "TIF", "ZIP"],
                "replaces_script": "GIS_BINTAN_KUMULATIF.py",
            },
            {
                "map_family": "DASARIAN_CH_SH",
                "label": "CH & SH Dasarian Kepri",
                "cell_size_deg": 0.001,
                "idw_mode": "VARIABLE 30 / 3.0 deg (p=2, Analisis 57 Pos / Normal SH 52 Pos Lengkap)",
                "layers": ["CH", "SH"],
                "modes": ["ANALISIS", "PREDIKSI"],
                "layouts": ["KEPRI", "PULAU", "BINTAN"],
                "formats": ["JPG", "TIF", "ZIP"],
                "replaces_script": "GIS_KEPRI_DASARIAN_output_tif.py",
            },
            {
                "map_family": "HTH_DASARIAN",
                "label": "Monitoring HTH Dasarian",
                "cell_size_deg": 0.001,
                "idw_mode": "VARIABLE 30 / 3.0 deg (p=2, 57 Pos Aktif)",
                "layers": ["HTH"],
                "modes": ["MONITORING"],
                "layouts": ["KEPRI", "PULAU", "BINTAN"],
                "formats": ["JPG", "TIF", "ZIP"],
                "replaces_script": "GIS_KEPRI_HTH_DASARIAN_outputtif.py",
            },
            {
                "map_family": "BULANAN",
                "label": "Peta Bulanan Kepri (CH / SH / HH / SPI)",
                "cell_size_deg": 0.0015,
                "idw_mode": "VARIABLE 30 / 3.0 deg (p=2, Analisis CH/SH/HH 57 Pos / Normal SH & Prediksi/SPI 52 Pos)",
                "layers": ["CH", "SH", "HH", "SPI"],
                "modes": ["ANALISIS", "PREDIKSI"],
                "layouts": ["KEPRI", "PULAU", "BINTAN"],
                "formats": ["JPG", "TIF", "ZIP"],
                "replaces_script": "GIS_KEPRI_BULANAN_output_tif.py",
            },
        ],
    }


def _build_single_product(
    map_family: str,
    *,
    layer: str = "CH",
    mode: str = "ANALISIS",
    year: Optional[int] = None,
    month: Optional[int] = None,
    dasarian: Optional[int] = None,
    date_str: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    vintage_date: Optional[str] = None,
    spi_scale: str = "SPI-1",
    force_extreme: bool = False,
) -> RasterProduct:
    fam = str(map_family or "").upper().strip()
    if fam == "HARIAN_BINTAN":
        if not date_str:
            raise ValueError("Parameter `date` (YYYY-MM-DD) wajib diisi untuk HARIAN_BINTAN.")
        return build_harian_bintan_raster(date_str, force_extreme=force_extreme)
    if fam == "KUMULATIF_BINTAN":
        if not start_date or not end_date:
            raise ValueError("Parameter `start_date` dan `end_date` wajib diisi untuk KUMULATIF_BINTAN.")
        return build_kumulatif_bintan_raster(start_date, end_date, force_extreme=force_extreme)
    if fam == "DASARIAN_CH_SH":
        if year is None or month is None or dasarian is None:
            raise ValueError("Parameter `year`, `month`, dan `dasarian` wajib diisi untuk DASARIAN_CH_SH.")
        return build_dasarian_ch_sh_raster(
            year=year, month=month, dasarian=dasarian, layer=layer, mode=mode, vintage_date=vintage_date
        )
    if fam == "HTH_DASARIAN":
        if year is None or month is None or dasarian is None:
            raise ValueError("Parameter `year`, `month`, dan `dasarian` wajib diisi untuk HTH_DASARIAN.")
        return build_hth_dasarian_raster(year=year, month=month, dasarian=dasarian)
    if fam == "BULANAN":
        if year is None or month is None:
            raise ValueError("Parameter `year` dan `month` wajib diisi untuk BULANAN.")
        return build_bulanan_raster(
            year=year, month=month, layer=layer, mode=mode, vintage_date=vintage_date, spi_scale=spi_scale
        )
    raise ValueError(f"Unsupported map_family: {map_family}")


def generate_gis_map_artifact(
    map_family: str,
    *,
    output_format: str = "JPG",
    layout: str = "KEPRI",
    layer: str = "CH",
    mode: str = "ANALISIS",
    year: Optional[int] = None,
    month: Optional[int] = None,
    dasarian: Optional[int] = None,
    date_str: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    vintage_date: Optional[str] = None,
    spi_scale: str = "SPI-1",
    force_extreme: bool = False,
) -> Tuple[bytes, str, str, Dict[str, Any]]:
    """Generate a single JPG, 8-bit DEFLATE GeoTIFF, or complete bundled ZIP archive.

    Returns: (content_bytes, media_type, filename, meta_dict)
    """
    fam = str(map_family or "").upper().strip()
    fmt = str(output_format or "JPG").upper().strip()
    if fmt not in ("JPG", "TIF", "ZIP"):
        raise ValueError(f"Unsupported output_format: {output_format} (expected JPG, TIF, or ZIP)")

    if fmt in ("JPG", "TIF"):
        prod = _build_single_product(
            fam,
            layer=layer,
            mode=mode,
            year=year,
            month=month,
            dasarian=dasarian,
            date_str=date_str,
            start_date=start_date,
            end_date=end_date,
            vintage_date=vintage_date,
            spi_scale=spi_scale,
            force_extreme=force_extreme,
        )
        meta = {
            "map_family": prod.map_family,
            "layer": prod.layer,
            "mode": prod.mode,
            "is_extreme": prod.is_extreme,
            "n_stations_used": prod.n_stations_used,
            "period_label": prod.period_label,
        }
        if fmt == "TIF":
            tif_bytes = write_geotiff_uint8_bytes(prod.classified, prod.grid)
            return tif_bytes, "image/tiff", prod.tif_filename, meta

        jpg_bytes, jpg_name = render_product_jpg(prod, layout=layout, dpi=150)
        return jpg_bytes, "image/jpeg", jpg_name, meta

    # ZIP bundle mode: pack ALL official JPG layouts + 8-bit GeoTIFFs in 1 click
    zbuf = io.BytesIO()
    members: List[str] = []
    bundle_products: List[Tuple[RasterProduct, List[str]]] = []

    if fam == "DASARIAN_CH_SH":
        # 6 JPGs (3 CH + 3 SH) + 2 GeoTIFFs (CH + SH) = 8 official files
        for lyr in ("CH", "SH"):
            p = _build_single_product(
                fam, layer=lyr, mode=mode, year=year, month=month, dasarian=dasarian, vintage_date=vintage_date
            )
            bundle_products.append((p, ["KEPRI", "PULAU", "BINTAN"]))
        zip_name = f"PAKET_PETA_DASARIAN_{mode.upper()}_{year}_{int(month):02d}_D{dasarian}_KEPRI.zip"
    elif fam == "HTH_DASARIAN":
        p = _build_single_product(fam, layer="HTH", year=year, month=month, dasarian=dasarian)
        bundle_products.append((p, ["KEPRI", "PULAU", "BINTAN"]))
        zip_name = f"{p.base_filename}_PAKET.zip"
    elif fam in ("HARIAN_BINTAN", "KUMULATIF_BINTAN"):
        p = _build_single_product(
            fam,
            date_str=date_str,
            start_date=start_date,
            end_date=end_date,
            force_extreme=force_extreme,
        )
        bundle_products.append((p, ["BINTAN"]))
        zip_name = f"{p.base_filename}_PAKET.zip"
    elif fam == "BULANAN":
        p = _build_single_product(
            fam,
            layer=layer,
            mode=mode,
            year=year,
            month=month,
            vintage_date=vintage_date,
            spi_scale=spi_scale,
        )
        bundle_products.append((p, ["KEPRI", "PULAU", "BINTAN"]))
        zip_name = f"{p.base_filename}_PAKET.zip"
    else:
        raise ValueError(f"Unsupported map_family for ZIP: {map_family}")

    with zipfile.ZipFile(zbuf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for prod, layouts in bundle_products:
            tif_bytes = write_geotiff_uint8_bytes(prod.classified, prod.grid)
            zf.writestr(prod.tif_filename, tif_bytes)
            members.append(prod.tif_filename)
            for lay in layouts:
                jpg_bytes, jpg_name = render_product_jpg(prod, layout=lay, dpi=150)
                zf.writestr(jpg_name, jpg_bytes)
                members.append(jpg_name)

    meta = {
        "map_family": fam,
        "files_count": len(members),
        "members": members,
    }
    return zbuf.getvalue(), "application/zip", zip_name, meta


MAX_BATCH_GIS_ITEMS = 31


def generate_gis_batch_zip(
    items: List[Dict[str, Any]],
    output_format: str = "jpg",
) -> Tuple[bytes, str, str, Dict[str, Any]]:
    """Generate a single ZIP archive containing multiple GIS map outputs (JPG, GeoTIFF, or both).

    Supports multi-parameter Dasarian/Bulanan selections and multi-date CH Harian Bintan ranges
    while keeping each inner file's exact official BMKG filename.
    """
    if not items:
        raise ValueError("Daftar permintaan peta batch tidak boleh kosong.")
    if len(items) > MAX_BATCH_GIS_ITEMS:
        raise ValueError(f"Maksimal {MAX_BATCH_GIS_ITEMS} peta per unduhan batch.")

    raw_fmt = str(output_format or "jpg").strip().lower()
    if raw_fmt in ("jpg", "jpeg"):
        fmt = "JPG"
    elif raw_fmt in ("geotiff", "tif", "tiff"):
        fmt = "TIF"
    elif raw_fmt in ("zip", "all", "both", "paket"):
        fmt = "ZIP"
    else:
        raise ValueError(f"Format batch tidak didukung: {output_format} (gunakan jpg, geotiff, atau zip).")

    zbuf = io.BytesIO()
    members: List[str] = []
    used_names: set = set()

    def _unique_name(fname: str) -> str:
        if fname not in used_names:
            used_names.add(fname)
            return fname
        stem, dot, ext = fname.rpartition(".")
        idx = 2
        while True:
            cand = f"{stem}_{idx}.{ext}" if dot else f"{fname}_{idx}"
            if cand not in used_names:
                used_names.add(cand)
                return cand
            idx += 1

    families_seen: List[str] = []
    dates_seen: List[str] = []
    with zipfile.ZipFile(zbuf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for req in items:
            fam = str(req.get("map_family") or "").upper().strip()
            lay = str(req.get("layout") or "KEPRI").upper().strip()
            lyr = str(req.get("layer") or "CH").upper().strip()
            mode = str(req.get("mode") or "ANALISIS").upper().strip()
            families_seen.append(fam)
            if req.get("date"):
                dates_seen.append(str(req["date"])[:10])

            prod = _build_single_product(
                fam,
                layer=lyr,
                mode=mode,
                year=req.get("year"),
                month=req.get("month"),
                dasarian=req.get("dasarian"),
                date_str=req.get("date"),
                start_date=req.get("start_date"),
                end_date=req.get("end_date"),
                vintage_date=req.get("vintage_date"),
                spi_scale=req.get("spi_scale") or "SPI-1",
                force_extreme=bool(req.get("force_extreme", False)),
            )

            if fmt in ("TIF", "ZIP"):
                tif_bytes = write_geotiff_uint8_bytes(prod.classified, prod.grid)
                tif_name = _unique_name(prod.tif_filename)
                zf.writestr(tif_name, tif_bytes)
                members.append(tif_name)

            if fmt in ("JPG", "ZIP"):
                jpg_bytes, jpg_name = render_product_jpg(prod, layout=lay, dpi=150)
                jpg_u = _unique_name(jpg_name)
                zf.writestr(jpg_u, jpg_bytes)
                members.append(jpg_u)

    fmt_tag = "JPG" if fmt == "JPG" else ("GEOTIFF" if fmt == "TIF" else "PAKET")
    uniq_fams = set(families_seen)
    if uniq_fams == {"HARIAN_BINTAN"} and dates_seen:
        d_sorted = sorted(dates_seen)
        d0 = d_sorted[0].replace("-", "")
        d1 = d_sorted[-1].replace("-", "")
        zip_name = f"BATCH_PETA_CH_HARIAN_BINTAN_{d0}_{d1}_{fmt_tag}.zip"
    elif uniq_fams == {"DASARIAN_CH_SH"}:
        first = items[0]
        yr = first.get("year") or ""
        mo = f"{int(first['month']):02d}" if first.get("month") else ""
        das = first.get("dasarian") or ""
        md = str(first.get("mode") or "ANALISIS").upper()
        zip_name = f"BATCH_PETA_DASARIAN_{md}_{yr}{mo}_D{das}_{fmt_tag}.zip"
    elif uniq_fams == {"BULANAN"}:
        first = items[0]
        yr = first.get("year") or ""
        mo = f"{int(first['month']):02d}" if first.get("month") else ""
        md = str(first.get("mode") or "ANALISIS").upper()
        zip_name = f"BATCH_PETA_BULANAN_{md}_{yr}{mo}_{fmt_tag}.zip"
    else:
        zip_name = f"BATCH_PETA_GIS_KEPRI_{len(items)}ITEM_{fmt_tag}.zip"

    meta = {
        "batch_items": len(items),
        "format": fmt,
        "files_count": len(members),
        "members": members,
    }
    return zbuf.getvalue(), "application/zip", zip_name, meta
