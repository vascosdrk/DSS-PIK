"""
Comprehensive Unit, Raster/GeoTIFF, Cartographic Rendering & API Tests for Sprint 2:
Pure-Python Automated Cartography & 8-Bit GeoTIFF Mapping Engine
(Replacing all 5 ArcPy / .mxd scripts).
"""

from __future__ import annotations

import io
import os
import zipfile
from pathlib import Path

import numpy as np
import pytest
from dotenv import load_dotenv
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(REPO_ROOT / ".env", override=False)
os.environ.setdefault("CEWS_DB_NAME", "cews_db_migration_test")

from backend.gis_map_renderer import (
    PALETTE_CH_HEX,
    PALETTE_HARIAN_HEX,
    PALETTE_HH_HEX,
    PALETTE_HTH_HEX,
    PALETTE_SH_HEX,
    PALETTE_SPI_HEX,
    render_product_jpg,
)
from backend.gis_mapping_service import generate_gis_map_artifact, get_gis_map_catalog
from backend.gis_raster_engine import (
    apply_bintan_post_idw_filter,
    build_bulanan_raster,
    build_dasarian_ch_sh_raster,
    build_harian_bintan_raster,
    build_hth_dasarian_raster,
    build_kumulatif_bintan_raster,
    get_domain_land_mask,
    idw_interpolate_on_mask,
    idw_interpolate_points,
    reclassify_ch_bulanan,
    reclassify_ch_dasarian,
    reclassify_harian_bintan_6class,
    reclassify_hh_bulanan_3class,
    reclassify_hth_7class,
    reclassify_sh_7class,
    reclassify_spi_bulanan_7class,
    scatter_land_classes_to_raster,
    write_geotiff_uint8_bytes,
)


# ==============================================================================
# 1. IDW INTERPOLATOR ACCURACY (EXACT HIT, VARIABLE 30/3, FIXED RADIUS, FILTER)
# ==============================================================================

def test_idw_exact_hit_variable_and_fixed_radius():
    st_lons = np.array([104.5, 104.7, 108.0], dtype=np.float64)
    st_lats = np.array([1.0, 1.0, 4.0], dtype=np.float64)
    st_vals = np.array([10.0, 90.0, 200.0], dtype=np.float64)

    q_lons = np.array([104.5, 104.6, 104.7, 100.0], dtype=np.float64)
    q_lats = np.array([1.0, 1.0, 1.0, 0.0], dtype=np.float64)

    # Variable 30 / 3.0 deg: exact point hits, midpoint average, and nearest fallback beyond 3.0 deg
    var_res = idw_interpolate_points(
        q_lons, q_lats, st_lons, st_lats, st_vals, mode="VARIABLE", k=30, max_dist=3.0, power=2.0
    )
    assert var_res[0] == pytest.approx(10.0, abs=1e-6)
    assert var_res[2] == pytest.approx(90.0, abs=1e-6)
    assert var_res[1] == pytest.approx(50.0, abs=1e-4)
    assert var_res[3] == pytest.approx(10.0, abs=1e-6)

    # Fixed Radius 0.15 deg (Kumulatif Bintan): exact hits + midpoint + NaN beyond 0.15 deg
    fix_res = idw_interpolate_points(
        q_lons, q_lats, st_lons, st_lats, st_vals, mode="FIXED_RADIUS", radius=0.15, power=2.0
    )
    assert fix_res[0] == pytest.approx(10.0, abs=1e-6)
    assert fix_res[1] == pytest.approx(50.0, abs=1e-4)
    assert fix_res[2] == pytest.approx(90.0, abs=1e-6)
    assert np.isnan(fix_res[3])

    # Fixed Radius 0.5 deg (Harian Bintan): exact hit & NaN outside 0.5 deg
    fix_05 = idw_interpolate_points(
        np.array([104.5, 106.0]),
        np.array([1.0, 1.0]),
        st_lons,
        st_lats,
        st_vals,
        mode="FIXED_RADIUS",
        radius=0.5,
    )
    assert fix_05[0] == pytest.approx(10.0, abs=1e-6)
    assert np.isnan(fix_05[1])

    # Post-IDW Bintan filter: NaN -> 0.0 and < 0.1 -> 0.0
    raw = np.array([np.nan, 0.05, 0.09, 0.1, 25.0, 150.5], dtype=np.float64)
    filtered = apply_bintan_post_idw_filter(raw)
    assert filtered.tolist() == pytest.approx([0.0, 0.0, 0.0, 0.1, 25.0, 150.5], abs=1e-6)


def test_land_mask_only_idw_keeps_ocean_zero():
    grid = get_domain_land_mask("KEPRI", 0.01)
    assert grid.mask.dtype == bool
    assert grid.mask.sum() > 0
    # Kepri is mostly ocean (>85% False)
    ocean_ratio = 1.0 - (grid.mask.sum() / grid.mask.size)
    assert ocean_ratio > 0.85

    land_vals = idw_interpolate_on_mask(
        grid,
        np.array([104.5, 108.3]),
        np.array([1.0, 3.9]),
        np.array([45.0, 120.0]),
        mode="VARIABLE",
    )
    assert len(land_vals) == int(grid.mask.sum())
    assert np.all(np.isfinite(land_vals))

    cls_1d = reclassify_ch_dasarian(land_vals)
    raster_2d = scatter_land_classes_to_raster(grid, cls_1d)
    assert raster_2d.dtype == np.uint8
    assert np.all(raster_2d[~grid.mask] == 0)
    assert np.all((raster_2d[grid.mask] >= 1) & (raster_2d[grid.mask] <= 9))


# ==============================================================================
# 2. RECLASSIFICATION BOUNDARY TESTS FOR ALL 5 FAMILIES
# ==============================================================================

def test_reclassification_boundaries_all_5_families():
    # A. Dasarian CH 9-class (upper-inclusive clean boundaries)
    ch_das_vals = np.array([0.0, 10.0, 10.5, 20.0, 50.0, 75.0, 100.0, 150.0, 200.0, 300.0, 301.0])
    assert reclassify_ch_dasarian(ch_das_vals).tolist() == [1, 1, 2, 2, 3, 4, 5, 6, 7, 8, 9]

    # B. SH 7-class (<=30, 30-50, 50-85, 85-115, 115-150, 150-200, >200)
    sh_vals = np.array([0.0, 30.0, 30.1, 50.0, 84.9, 85.0, 115.0, 150.0, 200.0, 200.5])
    assert reclassify_sh_7class(sh_vals).tolist() == [1, 1, 2, 2, 3, 4, 4, 5, 6, 7]

    # C. HTH 7-class (<1 -> 7, 1-5 -> 1, 6-10 -> 2, 11-20 -> 3, 21-30 -> 4, 31-60 -> 5, >60 -> 6)
    hth_vals = np.array([0.0, 0.9, 1.0, 5.0, 6.0, 10.0, 15.0, 25.0, 45.0, 60.0, 61.0])
    assert reclassify_hth_7class(hth_vals).tolist() == [7, 7, 1, 1, 2, 2, 3, 4, 5, 5, 6]

    # D. Harian / Kumulatif Bintan 6-class (<0.1->1, 0.1-20->2, 20-50->3, 50-100->4, 100-150->5, >150->6)
    har_vals = np.array([np.nan, 0.0, 0.05, 0.1, 20.0, 20.1, 50.0, 100.0, 150.0, 150.1])
    assert reclassify_harian_bintan_6class(har_vals).tolist() == [1, 1, 1, 2, 2, 3, 3, 4, 5, 6]

    # E. Bulanan CH 9-class (<=20, <=50, <=100, <=150, <=200, <=300, <=400, <=500, >500)
    ch_bul_vals = np.array([0.0, 20.0, 20.5, 50.0, 100.0, 150.0, 200.0, 300.0, 400.0, 500.0, 501.0])
    assert reclassify_ch_bulanan(ch_bul_vals).tolist() == [1, 1, 2, 2, 3, 4, 5, 6, 7, 8, 9]

    # F. Bulanan Hari Hujan 3-class (<=10 -> 1, 10-20 -> 2, >20 -> 3)
    hh_vals = np.array([0.0, 10.0, 10.5, 20.0, 21.0])
    assert reclassify_hh_bulanan_3class(hh_vals).tolist() == [1, 1, 2, 2, 3]

    # G. Bulanan SPI 7-class (<-2, -2..-1.5, -1.5..-1, -1..1, 1..1.5, 1.5..2, >2)
    spi_vals = np.array([-2.5, -2.0, -1.5, -1.0, 0.0, 1.0, 1.5, 2.0, 2.2])
    assert reclassify_spi_bulanan_7class(spi_vals).tolist() == [1, 2, 3, 4, 4, 4, 5, 6, 7]

    # Non-finite values map to uint8 NoData = 0
    nan_cls = reclassify_ch_dasarian(np.array([np.nan, 250.0]))
    assert nan_cls.dtype == np.uint8
    assert nan_cls.tolist() == [0, 8]


# ==============================================================================
# 3. 8-BIT DEFLATE GEOTIFF INTEGRITY & ZERO-NORMAL SH GUARD
# ==============================================================================

def test_geotiff_uint8_deflate_epsg4326_and_zero_normal_sh(tmp_path):
    # April Dasarian II includes Teluk Buton normal == 0.0 -> must safely exclude zero-normal without ZeroDivisionError
    prod_sh = build_dasarian_ch_sh_raster(year=2026, month=4, dasarian=2, layer="SH", mode="ANALISIS")
    assert prod_sh.classified.dtype == np.uint8
    assert prod_sh.n_stations_used >= 1
    assert prod_sh.tif_filename == "2026 04 APRIL Dasarian II_ANALISIS_SIFAT_HUJAN_KEPRI.tif"

    land_vals = prod_sh.classified[prod_sh.grid.mask]
    ocean_vals = prod_sh.classified[~prod_sh.grid.mask]
    assert np.all(ocean_vals == 0)
    assert np.any((land_vals >= 1) & (land_vals <= 7))

    # Write 8-bit GeoTIFF in memory and verify TIFF/GeoTIFF tags with Pillow
    before_files = set(os.listdir(tmp_path))
    tif_bytes = write_geotiff_uint8_bytes(prod_sh.classified, prod_sh.grid)
    assert len(tif_bytes) > 1000
    after_files = set(os.listdir(tmp_path))
    assert before_files == after_files  # zero sidecar files written to disk

    with Image.open(io.BytesIO(tif_bytes)) as im:
        assert im.format == "TIFF"
        assert im.mode == "L"  # single-band 8-bit uint8
        assert im.info.get("compression") == "tiff_adobe_deflate"
        tags = im.tag_v2
        assert 33550 in tags  # ModelPixelScaleTag
        assert 33922 in tags  # ModelTiepointTag
        assert 34735 in tags  # GeoKeyDirectoryTag
        assert 42113 in tags  # GDAL_NODATA
        assert str(tags[42113]).strip("\x00") == "0"
        assert 4326 in tags[34735]  # EPSG:4326
        arr = np.array(im)
        assert arr.dtype == np.uint8
        assert arr.shape == prod_sh.classified.shape
        assert np.array_equal(arr, prod_sh.classified)


# ==============================================================================
# 4. HEADLESS 150 DPI JPG RENDERING (3 LAYOUTS + HTH POINTS + _EKSTREM SUFFIX)
# ==============================================================================

def test_headless_jpg_rendering_all_layouts_hth_and_extreme():
    # A. Dasarian CH: all 3 layouts (KEPRI landscape, PULAU portrait 3x2, BINTAN landscape)
    prod_ch = build_dasarian_ch_sh_raster(year=2026, month=9, dasarian=2, layer="CH", mode="ANALISIS")
    assert prod_ch.tif_filename == "2026 09 SEPTEMBER Dasarian II_ANALISIS_CURAH_HUJAN_KEPRI.tif"

    jpg_kepri, fn_kepri = render_product_jpg(prod_ch, layout="KEPRI", dpi=150)
    assert fn_kepri.endswith("_KEPRI.jpg")
    with Image.open(io.BytesIO(jpg_kepri)) as im:
        assert im.format == "JPEG"
        assert im.width > im.height  # Landscape ~1536x1086
        assert im.width >= 1400

    jpg_pulau, fn_pulau = render_product_jpg(prod_ch, layout="PULAU", dpi=150)
    assert fn_pulau.endswith("_PULAU.jpg")
    with Image.open(io.BytesIO(jpg_pulau)) as im:
        assert im.format == "JPEG"
        assert im.height > im.width  # Portrait ~1086x1534
        assert im.height >= 1400

    jpg_bintan, fn_bintan = render_product_jpg(prod_ch, layout="BINTAN", dpi=150)
    assert fn_bintan.endswith("_BINTAN.jpg")
    with Image.open(io.BytesIO(jpg_bintan)) as im:
        assert im.format == "JPEG"
        assert im.width > im.height  # Landscape

    # B. Monitoring HTH station-point map
    prod_hth = build_hth_dasarian_raster(year=2026, month=9, dasarian=2)
    assert prod_hth.tif_filename == "20_SEPTEMBER_2026_MONITORING_HTH_KEPRI.tif"
    assert prod_hth.station_points and len(prod_hth.station_points) > 0
    jpg_hth, fn_hth = render_product_jpg(prod_hth, layout="KEPRI", dpi=150)
    assert fn_hth == "20_SEPTEMBER_2026_MONITORING_HTH_KEPRI.jpg"
    with Image.open(io.BytesIO(jpg_hth)) as im:
        assert im.format == "JPEG"
        assert im.width > im.height

    # C. Harian Pulau Bintan with force_extreme=True -> _EKSTREM suffix
    prod_har = build_harian_bintan_raster("2026-09-15", force_extreme=True)
    assert prod_har.is_extreme is True
    assert prod_har.tif_filename.endswith("_EKSTREM.tif")
    jpg_har, fn_har = render_product_jpg(prod_har, layout="BINTAN", dpi=150)
    assert fn_har.endswith("_EKSTREM.jpg")
    with Image.open(io.BytesIO(jpg_har)) as im:
        assert im.format == "JPEG"
        assert im.width > im.height

    # D. Kumulatif Pulau Bintan + Bulanan (CH, HH, SPI)
    prod_kum = build_kumulatif_bintan_raster("2026-09-10", "2026-09-12")
    assert prod_kum.classified.dtype == np.uint8
    assert prod_kum.tif_filename.endswith(".tif")

    prod_bul_hh = build_bulanan_raster(year=2026, month=9, layer="HH", mode="ANALISIS")
    assert prod_bul_hh.tif_filename == "SEPTEMBER 2026_HARI_HUJAN_KEPRI.tif"
    prod_bul_spi = build_bulanan_raster(year=2026, month=9, layer="SPI", mode="ANALISIS", spi_scale="SPI-1")
    assert prod_bul_spi.tif_filename == "SEPTEMBER 2026_ANALISIS_SPI1_KEPRI.tif"


# ==============================================================================
# 5. FASTAPI ENDPOINTS (/api/v1/gis-maps/catalog & /generate -> JPG / TIF / ZIP)
# ==============================================================================

def test_gis_maps_fastapi_endpoints_jpg_tif_zip_and_frontend_wiring():
    from backend.main import (
        GisMapGenerateRequest,
        app,
        gis_maps_catalog_endpoint,
        gis_maps_generate_get_endpoint,
        gis_maps_generate_post_endpoint,
    )

    # 1. Verify FastAPI route registration (GET catalog, GET+POST generate)
    route_methods = {}
    for r in app.routes:
        if hasattr(r, "path") and hasattr(r, "methods"):
            route_methods.setdefault(r.path, set()).update(r.methods or set())
    assert "GET" in route_methods.get("/api/v1/gis-maps/catalog", set())
    assert {"GET", "POST"}.issubset(route_methods.get("/api/v1/gis-maps/generate", set()))

    # 2. Catalog endpoint response
    cat = gis_maps_catalog_endpoint()
    assert cat["crs"] == "EPSG:4326"
    assert cat["dpi"] == 150
    families = {p["map_family"] for p in cat["products"]}
    assert families == {"HARIAN_BINTAN", "KUMULATIF_BINTAN", "DASARIAN_CH_SH", "HTH_DASARIAN", "BULANAN"}

    # 3. GET JPG (HTH)
    res_jpg = gis_maps_generate_get_endpoint(
        map_family="HTH_DASARIAN",
        output_format="JPG",
        layout="KEPRI",
        layer="HTH",
        mode="ANALISIS",
        year=2026,
        month=9,
        dasarian=2,
        date=None,
        start_date=None,
        end_date=None,
        vintage_date=None,
        spi_scale="SPI-1",
        force_extreme=False,
    )
    assert res_jpg.media_type == "image/jpeg"
    assert "MONITORING_HTH_KEPRI.jpg" in res_jpg.headers["Content-Disposition"]
    with Image.open(io.BytesIO(res_jpg.body)) as im:
        assert im.format == "JPEG"

    # 4. POST TIF (Harian Bintan with force_extreme)
    res_tif = gis_maps_generate_post_endpoint(
        GisMapGenerateRequest(
            map_family="HARIAN_BINTAN",
            output_format="TIF",
            layout="BINTAN",
            date="2026-09-15",
            force_extreme=True,
        )
    )
    assert res_tif.media_type == "image/tiff"
    assert "_EKSTREM.tif" in res_tif.headers["Content-Disposition"]
    assert res_tif.headers.get("X-GIS-Is-Extreme") == "true"

    # 5. GET ZIP (Dasarian CH+SH -> MUST bundle 6 JPGs + 2 GeoTIFFs = 8 files)
    res_zip = gis_maps_generate_get_endpoint(
        map_family="DASARIAN_CH_SH",
        output_format="ZIP",
        layout="KEPRI",
        layer="CH",
        mode="ANALISIS",
        year=2026,
        month=9,
        dasarian=2,
        date=None,
        start_date=None,
        end_date=None,
        vintage_date=None,
        spi_scale="SPI-1",
        force_extreme=False,
    )
    assert res_zip.media_type == "application/zip"
    with zipfile.ZipFile(io.BytesIO(res_zip.body), "r") as zf:
        names = zf.namelist()
        assert len(names) == 8
        tif_names = [n for n in names if n.endswith(".tif")]
        jpg_names = [n for n in names if n.endswith(".jpg")]
        assert len(tif_names) == 2
        assert len(jpg_names) == 6
        assert any("CURAH_HUJAN_KEPRI.tif" in n for n in tif_names)
        assert any("SIFAT_HUJAN_KEPRI.tif" in n for n in tif_names)

    # 6. Frontend contract checks
    sop_src = (REPO_ROOT / "frontend" / "src" / "components" / "SopVerificationWorkspace.jsx").read_text(encoding="utf-8")
    gis_panel = REPO_ROOT / "frontend" / "src" / "components" / "GisMapGeneratorPanel.jsx"
    assert gis_panel.is_file()
    assert "Pemetaan Otomatis (GIS)" in sop_src
    assert "Buat Peta Ekstrem Sekarang" in sop_src
    assert (
        len(PALETTE_CH_HEX) == 9
        and len(PALETTE_SH_HEX) == 7
        and len(PALETTE_HTH_HEX) == 7
        and len(PALETTE_HARIAN_HEX) == 6
        and len(PALETTE_HH_HEX) == 3
        and len(PALETTE_SPI_HEX) == 7
    )
