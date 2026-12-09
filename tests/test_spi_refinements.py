"""
tests/test_spi_refinements.py

Dedicated verification suite for:
1. Task 1: Unified 2-tab `Input Data ECMWF` button & modal (`.mat` default + `.xlsx` legacy)
2. Task 2: Removal of `Input Data SPI` button from SPI toolbar (keeping `Generator SPI`)
3. Task 3: BMKG rainfall code `9999` treated as `0.0 mm` strictly inside SPI calculation
   (producing finite SPI without NaN or 9999 sum distortion while leaving raw DB/HTH untouched)
4. Task 4: End-to-end Monthly (`BULANAN`) SPI generation & API retrieval for BOTH `30d` and `90d`
   (including `1M`/`30D`/`SPI1` & `3M`/`90D`/`SPI3` alias harmonization and mid-month start_date alignment)
"""

from __future__ import annotations

import datetime
import math
import os
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

os.environ.setdefault("CEWS_DB_NAME", "cews_db_migration_test")

from backend.rainfall_normalization import (
    build_station_spi_series,
    is_bmkg_9999_sentinel,
    normalize_rainfall_for_numeric,
    normalize_rainfall_for_spi,
)
from backend.spi_calculation_worker import (
    calculate_station_spi_worker,
    normalize_spi_timescale,
)
from backend.rainfall_ingestion_v2 import format_standard_display

REPO_ROOT = Path(__file__).resolve().parent.parent


# ------------------------------------------------------------------------------
# 1. Task 3 — Rainfall `9999` -> `0.0` Strictly Inside SPI Calculation
# ------------------------------------------------------------------------------
def test_9999_maps_to_zero_in_spi_without_altering_general_or_raw_display():
    # Sentinel detection covers numeric 9999, 9999.9, and original_symbol '9999' / '(9999)'
    assert is_bmkg_9999_sentinel(9999) is True
    assert is_bmkg_9999_sentinel(9999.0) is True
    assert is_bmkg_9999_sentinel(9999.9) is True
    assert is_bmkg_9999_sentinel(None, "9999") is True
    assert is_bmkg_9999_sentinel(None, "ALAT RUSAK (9999)") is True
    assert is_bmkg_9999_sentinel(12.5, "12.5") is False

    # SPI normalizer treats 9999 (numeric or symbol) strictly as valid 0.0 mm
    assert normalize_rainfall_for_spi(9999.0, "OBSERVED_VALID") == 0.0
    assert normalize_rainfall_for_spi(9999.9, "OBSERVED_VALID") == 0.0
    assert normalize_rainfall_for_spi(None, "MISSING", "9999") == 0.0
    assert normalize_rainfall_for_spi(None, "DAMAGED", "ALAT RUSAK (9999)") == 0.0
    # Trace (8888 / TTU) and OBSERVED_ZERO still map to 0.0 mm
    assert normalize_rainfall_for_spi(8888.0, "OBSERVED_VALID") == 0.0
    assert normalize_rainfall_for_spi(0.0, "TTU") == 0.0
    assert normalize_rainfall_for_spi(0.0, "OBSERVED_ZERO") == 0.0
    # VOID remains excluded (NaN)
    assert math.isnan(normalize_rainfall_for_spi(9999.0, "VOID", "9999"))

    # Guardrail: general normalize_rainfall_for_numeric & raw CH display remain untouched!
    assert math.isnan(normalize_rainfall_for_numeric(9999.0, "OBSERVED_VALID"))
    assert math.isnan(normalize_rainfall_for_numeric(None, "MISSING"))
    assert format_standard_display(None, "MISSING") == "9999"


def test_spi_calculation_treats_9999_as_zero_and_matches_zero_series_exactly():
    # Build 6 years of synthetic daily rainfall (2020-01-01 .. 2025-12-31)
    dates = pd.date_range("2020-01-01", "2025-12-31", freq="D")
    rng = np.random.default_rng(42)
    base_rain = np.round(rng.gamma(shape=1.6, scale=5.0, size=len(dates)), 2)

    # Set 5 days in 2025-10 to 0.0 mm vs BMKG code 9999
    oct_mask = (dates >= "2025-10-05") & (dates <= "2025-10-09")
    rain_with_zero = base_rain.copy()
    rain_with_zero[oct_mask] = 0.0

    rain_with_9999 = base_rain.copy()
    rain_with_9999[oct_mask] = 9999.0

    date_strs = [d.strftime("%Y-%m-%d") for d in dates]

    # Test both BULANAN 30d (1M) and BULANAN 90d (3M) plus DASARIAN 30d
    for res_mode, ts in [("BULANAN", 30), ("BULANAN", 90), ("DASARIAN", 30)]:
        r_zero = calculate_station_spi_worker(
            station_id="21010401A",
            series_dict={"dates": date_strs, "values": rain_with_zero.tolist()},
            resolution=res_mode,
            timescale=ts,
            dist_code="gam",
        )
        r_9999 = calculate_station_spi_worker(
            station_id="21010401A",
            series_dict={"dates": date_strs, "values": rain_with_9999.tolist()},
            resolution=res_mode,
            timescale=ts,
            dist_code="gam",
        )
        assert r_zero["status"] == "SUCCESS"
        assert r_9999["status"] == "SUCCESS"

        s_zero = dict(zip(r_zero["series_data"]["dates"], r_zero["series_data"]["values"]))
        s_9999 = dict(zip(r_9999["series_data"]["dates"], r_9999["series_data"]["values"]))

        target_dt = "2025-10-01" if res_mode == "BULANAN" else "2025-10-11"
        assert s_9999[target_dt] is not None, f"{res_mode} {ts} produced None despite 9999->0 mapping"
        assert math.isfinite(s_9999[target_dt])
        # Must match the 0.0 mm series identically (no NaN dropout, no +9999 sum distortion!)
        assert pytest.approx(s_9999[target_dt], abs=1e-4) == s_zero[target_dt]


def test_build_station_spi_series_maps_9999_rows_and_preserves_void_exclusion():
    rows = [
        {"station_id": "21010401A", "observation_date": datetime.date(2026, 10, 1), "rainfall_mm": Decimal("10.00"), "obs_status": "OBSERVED_VALID", "original_symbol": "10"},
        {"station_id": "21010401A", "observation_date": datetime.date(2026, 10, 2), "rainfall_mm": None, "obs_status": "MISSING", "original_symbol": "9999"},
        {"station_id": "21010401A", "observation_date": datetime.date(2026, 10, 3), "rainfall_mm": Decimal("9999.00"), "obs_status": "OBSERVED_VALID", "original_symbol": "9999"},
        {"station_id": "21010401A", "observation_date": datetime.date(2026, 10, 4), "rainfall_mm": None, "obs_status": "VOID", "original_symbol": "9999"},
    ]
    grouped = build_station_spi_series(rows, ["21010401A"])
    s = grouped["21010401A"]
    assert s["dates"] == ["2026-10-01", "2026-10-02", "2026-10-03"]
    assert s["values"] == [10.0, 0.0, 0.0]


# ------------------------------------------------------------------------------
# 2. Task 4 — Monthly (`BULANAN`) SPI `30d` & `90d` Generation & Retrieval
# ------------------------------------------------------------------------------
def test_monthly_spi_30d_and_90d_timescale_aliases_and_api_retrieval():
    from backend.data_service import (
        clear_spi_cache,
        get_export_availability_metadata,
        get_export_preview_summary,
        get_spi_data,
    )

    # Alias normalization in worker
    for alias_30 in ("1", "1M", "SPI1", "30", "30D", "SPI30"):
        assert normalize_spi_timescale("BULANAN", alias_30) == 30
    for alias_90 in ("3", "3M", "SPI3", "90", "90D", "SPI90"):
        assert normalize_spi_timescale("BULANAN", alias_90) == 90

    clear_spi_cache()

    # Verify BOTH BULANAN 30d (1M/30D) and BULANAN 90d (3M/90D) return populated numeric rows
    for ts in ("1M", "30D", "3M", "90D"):
        res = get_spi_data(period_type="BULANAN", timescale=ts, page=1, page_size=10, order="desc")
        assert res.get("status") != "NOT_GENERATED", f"BULANAN {ts} unexpectedly NOT_GENERATED"
        assert res["meta"]["total_records"] > 0
        assert len(res["data"]) > 0
        first_row = res["data"][0]
        numeric_vals = [v for v in first_row["stations"].values() if v is not None]
        assert len(numeric_vals) >= 40, f"Expected populated stations for BULANAN {ts}, got {len(numeric_vals)}"
        assert all(math.isfinite(v) for v in numeric_vals)

    # Verify mid-month start_date filter still includes that month's YYYY-MM-01 row
    res_mid = get_spi_data(
        period_type="BULANAN",
        timescale="3M",
        start_date="2026-10-15",
        end_date="2026-10-31",
        page=1,
        page_size=10,
    )
    assert res_mid["meta"]["total_records"] >= 1
    assert any(r["date"] == "2026-10-01" for r in res_mid["data"])

    # Verify Pusat Unduh Data availability & preview report BULANAN 30D and 90D ready
    avail = get_export_availability_metadata()
    assert avail["spi"]["BULANAN_30D"]["available"] is True
    assert avail["spi"]["BULANAN_90D"]["available"] is True

    prev_90 = get_export_preview_summary(
        dataset="SPI",
        resolution="BULANAN",
        timescale="90D",
        start_date="2026-01-15",
        end_date="2026-10-31",
    )
    assert prev_90["ready"] is True
    assert prev_90["row_count"] >= 10
    assert prev_90["station_count"] >= 45


# ------------------------------------------------------------------------------
# 3. Tasks 1 & 2 — Frontend UI Contracts (Unified 2-Tab ECMWF + No Input Data SPI)
# ------------------------------------------------------------------------------
def test_frontend_unified_ecmwf_modal_and_removed_input_data_spi():
    dc_src = (REPO_ROOT / "frontend" / "src" / "components" / "DataCenter.jsx").read_text(encoding="utf-8")
    spi_src = (REPO_ROOT / "frontend" / "src" / "components" / "SpiDataTable.jsx").read_text(encoding="utf-8")
    mat_modal_src = (REPO_ROOT / "frontend" / "src" / "components" / "EcmwfMatUploadModal.jsx").read_text(encoding="utf-8")
    xlsx_modal_src = (REPO_ROOT / "frontend" / "src" / "components" / "EcmwfForecastInputModal.jsx").read_text(encoding="utf-8")

    # Task 1: Single primary Input Data ECMWF button in DataCenter opening 2-tab modal
    assert "<span>Input Data ECMWF</span>" in dc_src
    assert "Upload File .mat (ECMWF)" not in dc_src
    assert "File .mat (Utama)" in mat_modal_src
    assert "Excel .xlsx (Arsip Lama)" in mat_modal_src
    assert "useState('MAT')" in mat_modal_src
    assert "embedded = false" in xlsx_modal_src

    # Task 2: Input Data SPI removed from SpiDataTable toolbar; Generator SPI retained
    assert "Input Data SPI" not in spi_src
    assert "<span>Generator SPI</span>" in spi_src

    # Task 4 UI trigger fix: handleOpenGenerator maps '3M' -> 90 for BULANAN 90d
    assert "rawTs === '3M'" in dc_src
