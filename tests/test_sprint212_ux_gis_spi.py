"""
tests/test_sprint212_ux_gis_spi.py
Sprint 2.12 Operational UX & GIS Productivity Upgrades Test Suite:
  1. Gmail HTH draft compose link + official uppercase subject + WA reminder removal
  2. Pulau Tambelan inset on ALL layout=='BINTAN' maps (HARIAN_BINTAN, DASARIAN_CH_SH, BULANAN)
  3. POST /api/gis/batch-download multi-param (Dasarian CH+SH, Bulanan) & multi-date (CH Harian Bintan) ZIP bundling
  4. Prediksi SPI forecast table persistence & GET /api/spi/forecast endpoint
  5. Streamlined 4-step Excel modal (RainfallInputModal) & DataCenter UI copy hygiene
"""

import io
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi import HTTPException
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent


# ==============================================================================
# 1. TASK 2 — BINTAN LAYOUT TAMBELAN INSET ACROSS HARIAN / DASARIAN / BULANAN
# ==============================================================================

def test_bintan_layout_tambelan_inset_rendering():
    from backend.gis_map_renderer import render_product_jpg
    from backend.gis_raster_engine import (
        build_bulanan_raster,
        build_dasarian_ch_sh_raster,
        build_harian_bintan_raster,
        build_kumulatif_bintan_raster,
        write_geotiff_uint8_bytes,
    )

    # A. HARIAN_BINTAN: strictly 18 stations + populated auxiliary Tambelan raster; primary GeoTIFF stays BINTAN
    prod_har = build_harian_bintan_raster("2026-03-03")
    assert prod_har.n_stations_used <= 18
    assert prod_har.grid.domain == "BINTAN"
    assert prod_har.aux_tambelan_grid is not None
    assert prod_har.aux_tambelan_grid.domain == "TAMBELAN"
    assert prod_har.aux_tambelan_classified is not None
    assert int(np.count_nonzero(prod_har.aux_tambelan_classified > 0)) > 0

    tif_bytes = write_geotiff_uint8_bytes(prod_har.classified, prod_har.grid)
    assert len(tif_bytes) > 500

    jpg_har, fn_har = render_product_jpg(prod_har, layout="BINTAN", dpi=150)
    assert fn_har == "PETA_CH_HARIAN_BINTAN_20260303.jpg"
    with Image.open(io.BytesIO(jpg_har)) as im:
        assert im.size[0] > 1200 and im.size[1] > 900

    # B. KUMULATIF_BINTAN: auxiliary Tambelan raster populated cleanly
    prod_kum = build_kumulatif_bintan_raster("2026-06-11", "2026-06-16")
    assert prod_kum.aux_tambelan_classified is not None
    assert int(np.count_nonzero(prod_kum.aux_tambelan_classified > 0)) > 0

    # C. DASARIAN_CH_SH (layout BINTAN): renders full Kepri raster into Tambelan inset
    prod_das = build_dasarian_ch_sh_raster(2026, 9, 2, layer="CH", mode="ANALISIS")
    jpg_das, fn_das = render_product_jpg(prod_das, layout="BINTAN", dpi=150)
    assert fn_das.endswith("_BINTAN.jpg")
    with Image.open(io.BytesIO(jpg_das)) as im:
        assert im.size[0] > 1200 and im.size[1] > 900

    # D. BULANAN SH (layout BINTAN): renders full Kepri raster into Tambelan inset
    prod_bul = build_bulanan_raster(2026, 9, layer="SH", mode="ANALISIS")
    jpg_bul, fn_bul = render_product_jpg(prod_bul, layout="BINTAN", dpi=150)
    assert fn_bul.endswith("_BINTAN.jpg")
    with Image.open(io.BytesIO(jpg_bul)) as im:
        assert im.size[0] > 1200 and im.size[1] > 900


# ==============================================================================
# 2. TASKS 3, 4 & 5 — POST /api/gis/batch-download ENDPOINT
# ==============================================================================

def test_gis_batch_download_endpoint_multi_param_and_date_range():
    from backend.main import (
        GisBatchDownloadRequest,
        GisMapGenerateRequest,
        app,
        gis_batch_download_endpoint,
    )

    # Verify FastAPI route registration for /api/gis/batch-download
    route_methods = {}
    for r in app.routes:
        if hasattr(r, "path") and hasattr(r, "methods"):
            route_methods.setdefault(r.path, set()).update(r.methods or set())
    assert "POST" in route_methods.get("/api/gis/batch-download", set())
    assert "POST" in route_methods.get("/api/v1/gis-maps/batch-download", set())

    # A. Dasarian CH + SH batch JPG
    r_das = gis_batch_download_endpoint(
        GisBatchDownloadRequest(
            format="jpg",
            items=[
                GisMapGenerateRequest(map_family="DASARIAN_CH_SH", layout="KEPRI", layer="CH", mode="ANALISIS", year=2026, month=9, dasarian=2),
                GisMapGenerateRequest(map_family="DASARIAN_CH_SH", layout="KEPRI", layer="SH", mode="ANALISIS", year=2026, month=9, dasarian=2),
            ],
        )
    )
    assert r_das.media_type == "application/zip"
    with zipfile.ZipFile(io.BytesIO(r_das.body), "r") as zf:
        names = zf.namelist()
        assert len(names) == 2
        assert all(n.endswith(".jpg") for n in names)
        assert any("CURAH_HUJAN" in n for n in names)
        assert any("SIFAT_HUJAN" in n for n in names)

    # B. Bulanan multi-param (CH + SH) batch GeoTIFF
    r_bul = gis_batch_download_endpoint(
        GisBatchDownloadRequest(
            format="geotiff",
            items=[
                GisMapGenerateRequest(map_family="BULANAN", layout="KEPRI", layer="CH", mode="ANALISIS", year=2026, month=9),
                GisMapGenerateRequest(map_family="BULANAN", layout="KEPRI", layer="SH", mode="ANALISIS", year=2026, month=9),
            ],
        )
    )
    assert r_bul.media_type == "application/zip"
    with zipfile.ZipFile(io.BytesIO(r_bul.body), "r") as zf:
        names = zf.namelist()
        assert len(names) == 2
        assert all(n.endswith(".tif") for n in names)

    # C. Multi-date CH Harian Bintan batch ZIP (both JPG + GeoTIFF)
    r_har = gis_batch_download_endpoint(
        GisBatchDownloadRequest(
            format="zip",
            items=[
                GisMapGenerateRequest(map_family="HARIAN_BINTAN", layout="BINTAN", layer="CH", mode="ANALISIS", date="2026-03-02", force_extreme=False),
                GisMapGenerateRequest(map_family="HARIAN_BINTAN", layout="BINTAN", layer="CH", mode="ANALISIS", date="2026-03-03", force_extreme=True),
            ],
        )
    )
    assert r_har.media_type == "application/zip"
    with zipfile.ZipFile(io.BytesIO(r_har.body), "r") as zf:
        names = zf.namelist()
        assert len(names) == 4  # 2 JPGs + 2 GeoTIFFs
        assert "PETA_CH_HARIAN_BINTAN_20260302.jpg" in names
        assert "PETA_CH_HARIAN_BINTAN_20260302.tif" in names
        assert "PETA_CH_HARIAN_BINTAN_20260303_EKSTREM.jpg" in names
        assert "PETA_CH_HARIAN_BINTAN_20260303_EKSTREM.tif" in names

    # D. Validation guard: >31 items rejected with 400
    with pytest.raises(HTTPException) as exc_info:
        gis_batch_download_endpoint(
            GisBatchDownloadRequest(
                format="jpg",
                items=[
                    GisMapGenerateRequest(map_family="HARIAN_BINTAN", layout="BINTAN", layer="CH", mode="ANALISIS", date="2026-03-03")
                    for _ in range(32)
                ],
            )
        )
    assert exc_info.value.status_code == 400


# ==============================================================================
# 3. TASK 6 — PREDIKSI SPI FORECAST ENDPOINT & PERSISTENT SNAPSHOT QUERY
# ==============================================================================

def test_spi_forecast_table_endpoint_and_snapshot(monkeypatch, tmp_path):
    import backend.data_service as ds
    from backend.main import app, get_spi_data_endpoint, get_spi_forecast_endpoint
    from backend.schemas import SpiTableResponse
    from backend.spi_forecast_stitcher import write_spi_provenance

    # Verify FastAPI route registration for /api/spi/forecast
    route_methods = {}
    for r in app.routes:
        if hasattr(r, "path") and hasattr(r, "methods"):
            route_methods.setdefault(r.path, set()).update(r.methods or set())
    assert "GET" in route_methods.get("/api/spi/forecast", set())
    assert "GET" in route_methods.get("/api/v1/spi/forecast", set())

    # Point SPI_RAW_DIR to isolated temp dir with a synthetic forecast snapshot
    fake_spi_dir = tmp_path / "spi"
    fc_dir = fake_spi_dir / "forecast"
    fc_dir.mkdir(parents=True, exist_ok=True)

    fc_path = fc_dir / "SPI_forecast_DASARIAN_30D_2026-10-15.parquet"
    df_fc = pd.DataFrame(
        {"21720201A": [-1.42, -0.85], "21010701A": [-1.88, -1.10]},
        index=pd.to_datetime(["2026-10-20", "2026-10-31"]),
    )
    df_fc.index.name = "date"
    df_fc.to_parquet(fc_path)
    write_spi_provenance(
        fc_path,
        {
            "resolution": "DASARIAN",
            "timescale": 30,
            "mode": "OBS_PLUS_FORECAST",
            "include_forecast": True,
            "obs_cutoff_dekad": "2026-10-das1",
            "forecast_vintage_date": "2026-10-15",
            "forecast_dekads_used": ["2026-10-das2", "2026-10-das3"],
            "forecast_dates": ["2026-10-20", "2026-10-31"],
        },
        committed_dates=["2026-10-20", "2026-10-31"],
    )

    monkeypatch.setattr(ds, "SPI_RAW_DIR", fake_spi_dir)
    ds.clear_spi_cache()

    # 1. Populated forecast snapshot returns structured matrix + vintage metadata validated by SpiTableResponse
    raw_ok = get_spi_forecast_endpoint(
        period_type="DASARIAN",
        timescale="30D",
        page=1,
        page_size=30,
        order="desc",
        start_date=None,
        end_date=None,
        station_id=None,
        vintage=None,
    )
    body = SpiTableResponse.model_validate(raw_ok).model_dump()
    assert body["meta"]["source"] == "FORECAST"
    assert body["meta"]["total_records"] == 2
    assert body["meta"]["available_vintages"] == ["2026-10-15"]
    assert body["meta"]["selected_vintage"] == "2026-10-15"
    assert len(body["columns"]) == 57
    assert len(body["data"]) == 2
    assert body["data"][0]["date"] == "2026-10-31"
    assert body["data"][0]["data_source_type"] == "PREDIKSI"
    assert body["data"][0]["forecast_vintage"] == "2026-10-15"
    assert abs(body["data"][0]["stations"]["21720201A"] - (-0.85)) < 1e-6

    # 2. Same works via source=FORECAST on /api/v1/spi/data
    raw_v1 = get_spi_data_endpoint(
        period_type="DASARIAN",
        timescale="30D",
        page=1,
        page_size=30,
        order="desc",
        start_date=None,
        end_date=None,
        station_id=None,
        source="FORECAST",
        vintage=None,
    )
    v1_body = SpiTableResponse.model_validate(raw_v1).model_dump()
    assert v1_body["meta"]["total_records"] == 2

    # 3. Missing forecast resolution returns clean NOT_GENERATED empty state (never 500)
    raw_empty = get_spi_forecast_endpoint(
        period_type="BULANAN",
        timescale="90D",
        page=1,
        page_size=30,
        order="desc",
        start_date=None,
        end_date=None,
        station_id=None,
        vintage=None,
    )
    eb = SpiTableResponse.model_validate(raw_empty).model_dump()
    assert eb["status"] == "NOT_GENERATED"
    assert eb["data"] == []
    assert len(eb["columns"]) == 57

    ds.clear_spi_cache()


# ==============================================================================
# 4. TASKS 1, 3, 4, 5, 6 & 7 — FRONTEND UI HYGIENE & FEATURE CONTRACT CHECKS
# ==============================================================================

def test_sprint212_frontend_ux_contracts():
    sop_src = (REPO_ROOT / "frontend" / "src" / "components" / "SopVerificationWorkspace.jsx").read_text(encoding="utf-8")
    kamus_src = (REPO_ROOT / "frontend" / "src" / "components" / "KamusPage.jsx").read_text(encoding="utf-8")
    gis_src = (REPO_ROOT / "frontend" / "src" / "components" / "GisMapGeneratorPanel.jsx").read_text(encoding="utf-8")
    drcp_src = (REPO_ROOT / "frontend" / "src" / "components" / "DateRangeCalendarPicker.jsx").read_text(encoding="utf-8")
    spi_src = (REPO_ROOT / "frontend" / "src" / "components" / "SpiDataTable.jsx").read_text(encoding="utf-8")
    dc_src = (REPO_ROOT / "frontend" / "src" / "components" / "DataCenter.jsx").read_text(encoding="utf-8")
    rain_src = (REPO_ROOT / "frontend" / "src" / "components" / "RainfallInputModal.jsx").read_text(encoding="utf-8")

    # Task 1: Gmail Web Compose link + no WA reminder + no legacy copy-subject button
    assert "https://mail.google.com/mail/?view=cm&fs=1&to=" in sop_src
    assert "Kirim Email HTH (" in sop_src
    assert "Pengingat WA Grup Data Pos Hujan Kepri" not in sop_src
    assert "Salin Teks WA Grup" not in sop_src
    assert "Salin Subjek Email" not in sop_src
    assert "salin pengingat WA Grup" not in kamus_src

    # Tasks 3, 4, 5: Multi-select GIS controls + DateRangeCalendarPicker + batch endpoint
    assert "selectedDasarianParams" in gis_src
    assert "selectedBulananParams" in gis_src
    assert "DateRangeCalendarPicker" in gis_src
    assert "GIS_MAPS_BATCH_DOWNLOAD" in gis_src
    assert "maxDays = 31" in drcp_src

    # Task 6: Prediksi SPI source switcher + jargon-free DataCenter subtitle
    assert "Prediksi SPI (ECMWF)" in spi_src
    assert "Analisis (Observasi)" in spi_src
    assert "SPI_FORECAST" in spi_src
    assert "MariaDB" not in dc_src
    assert "Parquet" not in dc_src

    # Task 7: Streamlined 4-step Excel modal without Step 2 Metode or Input Manual
    assert "Tahap {step} / 4" in rain_src
    assert "['1. Wilayah', '2. Data & Periode', '3. Pratinjau', '4. Selesai']" in rain_src
    assert "2. Metode" not in rain_src
    assert "Input Manual" not in rain_src
