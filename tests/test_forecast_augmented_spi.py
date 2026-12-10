"""
tests/test_forecast_augmented_spi.py

Comprehensive unit & integration tests for the Forecast-Augmented SPI pipeline:
1. Daily-to-dasarian aggregation (das1 1-10 -> 01, das2 11-20 -> 11, das3 21-end -> 21,
   leap year Feb 21-29 -> YYYY-02-21, incomplete trailing dekad trimmed, 9999 -> 0.0)
2. Obs + ECMWF dasarian EnsMean forecast stitching (complete obs never overwritten,
   future dekads appended, MariaDB ADJUSTED beats REGULAR)
3. SPEI computation on stitched dasarian series (`fit_freq="dekad"`) for 3-Dasarian (30d)
   and 9-Dasarian (90d) + pure OBS reproducibility + ARG exemption
4. Monthly aggregation from stitched dasarian series (strict 3-dekad completeness guard,
   OBS vs PREDIKSI month tagging) + `fit_freq="monthly"` for SPI-1 (30d) and SPI-3 (90d)
5. PDKM target-period `SPI-9D Prediksi (Obs+ECMWF)` lookup & lag-1 observation fallback
   + sidecar `.provenance.json` lifecycle (PREDIKSI -> OBS flip on new obs commit)
6. Frontend UI contracts (`SpiGeneratorModal.jsx`, `SpiDataTable.jsx`)
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

os.environ.setdefault("CEWS_DB_NAME", "cews_db_migration_test")

REPO_ROOT = Path(__file__).resolve().parent.parent
SPEI_SRC = REPO_ROOT / "SPEI" / "src"
if str(SPEI_SRC) not in sys.path:
    sys.path.insert(0, str(SPEI_SRC))

from spei.utils import is_valid_dasarian_labels, is_valid_monthly_labels

from backend.config import ARG_STATION_IDS
from backend.database import get_db
from backend.spi_calculation_service import prepare_spi_preview_summary
from backend.spi_calculation_worker import calculate_station_spi_worker
from backend.spi_forecast_stitcher import (
    aggregate_stitched_dasarian_to_monthly,
    build_station_dasarian_obs_series,
    dekad_anchor,
    load_station_dasarian_forecast_series,
    read_spi_provenance,
    resolve_pdkm_spi_row_for_period,
    stitch_obs_and_forecast_dasarian,
    write_spi_provenance,
)


def _make_synthetic_daily_history(
    start_date: str = "2005-01-01",
    end_date: str = "2026-11-30",
    seed: int = 42,
) -> dict:
    rng = np.random.default_rng(seed)
    idx = pd.date_range(start_date, end_date, freq="D")
    # Seasonal tropical rainfall (mm/day) with realistic wet/dry days
    seasonal = 6.0 + 4.0 * np.sin(2.0 * np.pi * idx.day_of_year / 365.25)
    vals = np.where(rng.random(len(idx)) < 0.35, 0.0, rng.gamma(shape=1.6, scale=seasonal))
    return {
        "dates": [d.strftime("%Y-%m-%d") for d in idx],
        "values": [round(float(v), 2) for v in vals],
    }


# ------------------------------------------------------------------------------
# 1. Daily -> Dasarian Aggregation (01/11/21, Leap Year Feb 21-29, 9999 -> 0.0)
# ------------------------------------------------------------------------------
def test_daily_to_dasarian_anchors_leap_year_9999_and_incomplete_tail():
    # Cover Jan 2024 + Feb 2024 (leap year: 29 days -> das3 = 9 days) + partial Mar 2024 das1 (only 4 days)
    idx = pd.date_range("2024-01-01", "2024-03-04", freq="D")
    vals = []
    for d in idx:
        if d.strftime("%Y-%m-%d") == "2024-01-05":
            vals.append(9999.0)  # BMKG 9999 sentinel -> 0.0 mm strictly inside SPI
        elif d.strftime("%Y-%m-%d") == "2024-01-15":
            vals.append(8888.0)  # TTU sentinel -> 0.0 mm strictly inside SPI
        elif d.month == 2 and d.day >= 21:
            vals.append(10.0)    # 9 days (Feb 21..29) -> 90.0 mm
        else:
            vals.append(5.0)

    obs_das, obs_last = build_station_dasarian_obs_series(
        {"dates": [d.strftime("%Y-%m-%d") for d in idx], "values": vals},
        station_id="21720201A",
    )

    assert is_valid_dasarian_labels(obs_das.index)
    assert obs_das.index.tz is None
    # Incomplete trailing Mar 1..4 (only 4/10 days) MUST be trimmed; last complete dekad is 2024-02-21
    assert obs_last == pd.Timestamp("2024-02-21")
    assert pd.Timestamp("2024-03-01") not in obs_das.index

    # Verify exact BMKG sums & 9999/8888 -> 0.0 mapping
    # Jan das1 (10 days, 1 day is 9999->0, 9 days are 5.0) = 45.0
    assert pytest.approx(obs_das.loc[pd.Timestamp("2024-01-01")], abs=1e-6) == 45.0
    # Jan das2 (10 days, 1 day is 8888->0, 9 days are 5.0) = 45.0
    assert pytest.approx(obs_das.loc[pd.Timestamp("2024-01-11")], abs=1e-6) == 45.0
    # Jan das3 (11 days: 21..31 * 5.0) = 55.0
    assert pytest.approx(obs_das.loc[pd.Timestamp("2024-01-21")], abs=1e-6) == 55.0
    # Leap year Feb das3 (9 days: 21..29 * 10.0) = 90.0
    assert pytest.approx(obs_das.loc[pd.Timestamp("2024-02-21")], abs=1e-6) == 90.0


# ------------------------------------------------------------------------------
# 2. Obs + ECMWF Forecast Stitching (No Overwrite + ADJUSTED > REGULAR in DB)
# ------------------------------------------------------------------------------
def test_stitch_obs_and_forecast_preserves_complete_obs_and_appends_future():
    obs = pd.Series(
        [100.0, 120.0, 80.0],
        index=pd.to_datetime(["2026-11-01", "2026-11-11", "2026-11-21"]),
        name="21720201A",
    )
    # Forecast overlaps 2026-11-21 (MUST NOT overwrite obs 80.0!) and provides Dec das1/2/3
    fc = pd.Series(
        [999.0, 140.0, 165.0, 110.0],
        index=pd.to_datetime(["2026-11-21", "2026-12-01", "2026-12-11", "2026-12-21"]),
        name="21720201A",
    )

    stitched, prov = stitch_obs_and_forecast_dasarian(
        obs_series=obs,
        forecast_series=fc,
        obs_cutoff_dekad=pd.Timestamp("2026-11-21"),
        vintage_date="2026-12-07",
    )

    assert is_valid_dasarian_labels(stitched.index)
    assert stitched.loc[pd.Timestamp("2026-11-21")] == 80.0  # Complete obs untouched!
    assert stitched.loc[pd.Timestamp("2026-12-01")] == 140.0
    assert stitched.loc[pd.Timestamp("2026-12-11")] == 165.0
    assert stitched.loc[pd.Timestamp("2026-12-21")] == 110.0
    assert prov["obs_last_dekad"] == "2026-11-21"
    assert prov["forecast_dekads_used"] == ["2026-12-01", "2026-12-11", "2026-12-21"]
    assert prov["vintage_date"] == "2026-12-07"
    assert prov["has_forecast"] is True


def test_load_station_dasarian_forecast_prefers_latest_vintage_and_adjusted_priority():
    sid = "21720201A"
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                # Insert older REGULAR vintage (2097-12-01) and newer ADJUSTED vintage (2097-12-07)
                cur.execute(
                    """
                    INSERT INTO cews_forecast_deterministic_snapshot
                    (station_id, forecast_resolution, issue_date, target_year, target_month, target_dasarian,
                     forecast_variable, value_mm, unit, adjustment_status, source_file, source_sheet,
                     source_column, release_group_id, ingestion_batch_id, is_voided)
                    VALUES
                    (%s, 'DASARIAN', '2097-12-01', 2097, 12, 1, 'ENSMEAN', 123.45, 'mm', 'REGULAR', 'test_reg.mat', 'tpGrid', 'ECMWF-COR', 'TEST-GRP1', 'TEST-B1', 0),
                    (%s, 'DASARIAN', '2097-12-07', 2097, 12, 1, 'ENSMEAN', 188.88, 'mm', 'ADJUSTED', 'test_adj.xlsx', 'EnsMean', 'DesI_adj', 'TEST-GRP2', 'TEST-B2', 0),
                    (%s, 'DASARIAN', '2097-12-07', 2097, 12, 2, 'ENSMEAN', 150.00, 'mm', 'REGULAR', 'test_reg.mat', 'tpGrid', 'ECMWF-COR', 'TEST-GRP2', 'TEST-B2', 0)
                    """,
                    (sid, sid, sid),
                )
            conn.commit()

        # 1. Default (vintage_date=None) picks latest issue_date (2097-12-07 ADJUSTED = 188.88)
        fc_latest, meta_latest = load_station_dasarian_forecast_series([sid], vintage_date=None)
        assert sid in fc_latest
        assert pytest.approx(fc_latest[sid].loc[dekad_anchor(2097, 12, 1)], abs=1e-4) == 188.88
        assert pytest.approx(fc_latest[sid].loc[dekad_anchor(2097, 12, 2)], abs=1e-4) == 150.00
        assert meta_latest["vintage_date"] == "2097-12-07"

        # 2. Explicit vintage_date='2097-12-01' isolates older vintage (123.45)
        fc_old, meta_old = load_station_dasarian_forecast_series([sid], vintage_date="2097-12-01")
        assert pytest.approx(fc_old[sid].loc[dekad_anchor(2097, 12, 1)], abs=1e-4) == 123.45
        assert dekad_anchor(2097, 12, 2) not in fc_old[sid].index
        assert meta_old["vintage_date"] == "2097-12-01"

        # 3. Verify SQL query strictly orders ADJUSTED ahead of REGULAR on equal issue_date
        stitcher_src = (REPO_ROOT / "backend" / "spi_forecast_stitcher.py").read_text(encoding="utf-8")
        assert "UPPER(COALESCE(adjustment_status, 'REGULAR')) = 'ADJUSTED' THEN 0 ELSE 1 END ASC" in stitcher_src
    finally:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM cews_forecast_deterministic_snapshot WHERE target_year = 2097")
            conn.commit()


# ------------------------------------------------------------------------------
# 3. SPEI Dasarian (3-Dasarian/30d & 9-Dasarian/90d) + Pure OBS & ARG Guard
# ------------------------------------------------------------------------------
def test_spei_dasarian_3d_and_9d_on_stitched_series_and_obs_parity():
    daily_dict = _make_synthetic_daily_history("2005-01-01", "2026-11-30", seed=7)
    obs_das, obs_last = build_station_dasarian_obs_series(daily_dict, station_id="21720201A")
    assert obs_last == pd.Timestamp("2026-11-21")

    # 1. Pure OBS worker path (daily -> to_dasarian inside SPEI)
    pure_30 = calculate_station_spi_worker("21720201A", daily_dict, "DASARIAN", 30, "gam")
    pure_90 = calculate_station_spi_worker("21720201A", daily_dict, "DASARIAN", 90, "gam")
    assert pure_30["status"] == "SUCCESS"
    assert pure_90["status"] == "SUCCESS"

    # 2. Pre-aggregated OBS-only dasarian (zero forecast) MUST match pure daily path identically
    obs_only_dict = {
        "dates": [d.strftime("%Y-%m-%d") for d in obs_das.index],
        "values": [None if pd.isna(v) else float(v) for v in obs_das.values],
    }
    pre_30 = calculate_station_spi_worker("21720201A", obs_only_dict, "DASARIAN", 30, "gam", preaggregated_mode="DEKAD")
    assert pre_30["status"] == "SUCCESS"
    assert pre_30["series_data"]["dates"] == pure_30["series_data"]["dates"]
    for v1, v2 in zip(pre_30["series_data"]["values"][-12:], pure_30["series_data"]["values"][-12:]):
        assert pytest.approx(v1, abs=1e-4) == v2

    # 3. Stitched Obs + ECMWF Forecast (Dec 2026 das1, das2, das3) -> finite SPI-3D & SPI-9D at target dekads
    fc = pd.Series(
        [15.0, 12.0, 10.0],  # dry forecast dekads -> negative SPI
        index=pd.to_datetime(["2026-12-01", "2026-12-11", "2026-12-21"]),
        name="21720201A",
    )
    stitched, prov = stitch_obs_and_forecast_dasarian(obs_das, fc, obs_cutoff_dekad=obs_last, vintage_date="2026-12-07")
    stitched_dict = {
        "dates": [d.strftime("%Y-%m-%d") for d in stitched.index],
        "values": [None if pd.isna(v) else float(v) for v in stitched.values],
    }

    res_30 = calculate_station_spi_worker("21720201A", stitched_dict, "DASARIAN", 30, "gam", preaggregated_mode="DEKAD")
    res_90 = calculate_station_spi_worker("21720201A", stitched_dict, "DASARIAN", 90, "gam", preaggregated_mode="DEKAD")
    assert res_30["status"] == "SUCCESS"
    assert res_90["status"] == "SUCCESS"

    map_30 = dict(zip(res_30["series_data"]["dates"], res_30["series_data"]["values"]))
    map_90 = dict(zip(res_90["series_data"]["dates"], res_90["series_data"]["values"]))
    for target_dt in ("2026-12-01", "2026-12-11", "2026-12-21"):
        assert target_dt in map_30 and map_30[target_dt] is not None and np.isfinite(map_30[target_dt])
        assert target_dt in map_90 and map_90[target_dt] is not None and np.isfinite(map_90[target_dt])
    # Dry forecast on Dec das1+2+3 (37 mm total vs ~250 mm climatology) must yield dry SPI-3D < -1.0
    assert map_30["2026-12-21"] < -1.0

    # 4. ARG stations remain strictly excluded from SPI preview/generation
    prev = prepare_spi_preview_summary("DASARIAN", 90, selected_stations=list(ARG_STATION_IDS), include_forecast=True)
    assert prev["summary"]["eligible_stations_count"] == 0
    assert prev["summary"]["ineligible_stations_count"] == len(ARG_STATION_IDS)


# ------------------------------------------------------------------------------
# 4. Monthly Accumulation (Strict 3-Dekad Guard) + SPI-1 (30d) & SPI-3 (90d)
# ------------------------------------------------------------------------------
def test_monthly_from_stitched_dasarian_completeness_guard_and_spi1_spi3():
    daily_dict = _make_synthetic_daily_history("2005-01-01", "2026-11-30", seed=11)
    obs_das, obs_last = build_station_dasarian_obs_series(daily_dict, station_id="21720201A")

    # Append complete Dec 2026 (all 3 dekads) + INCOMPLETE Jan 2027 (only das1 & das2, missing das3!)
    fc = pd.Series(
        [40.0, 35.0, 25.0, 90.0, 80.0],
        index=pd.to_datetime(["2026-12-01", "2026-12-11", "2026-12-21", "2027-01-01", "2027-01-11"]),
        name="21720201A",
    )
    stitched, prov = stitch_obs_and_forecast_dasarian(obs_das, fc, obs_cutoff_dekad=obs_last, vintage_date="2026-12-07")
    monthly_s, m_prov = aggregate_stitched_dasarian_to_monthly(stitched, forecast_dekads_used=prov["forecast_dekads_used"])

    assert is_valid_monthly_labels(monthly_s.index)
    # Dec 2026 has all 3 dekads (40+35+25=100) -> included & tagged PREDIKSI
    assert pd.Timestamp("2026-12-01") in monthly_s.index
    assert pytest.approx(monthly_s.loc[pd.Timestamp("2026-12-01")], abs=1e-6) == 100.0
    assert "2026-12-01" in m_prov["forecast_months_used"]
    assert "2026-11-01" in m_prov["obs_months"]
    # Incomplete Jan 2027 (missing 2027-01-21) MUST NOT be emitted as a valid monthly total
    assert pd.Timestamp("2027-01-01") not in monthly_s.index or pd.isna(monthly_s.loc[pd.Timestamp("2027-01-01")])
    assert "2027-01-01" not in m_prov["forecast_months_used"]

    # Compute Monthly SPI-1 (30d / 1M) & SPI-3 (90d / 3M) via fit_freq="monthly"
    monthly_dict = {
        "dates": [d.strftime("%Y-%m-%d") for d in monthly_s.index],
        "values": [None if pd.isna(v) else float(v) for v in monthly_s.values],
    }
    spi1 = calculate_station_spi_worker("21720201A", monthly_dict, "BULANAN", "1M", "gam", preaggregated_mode="MONTHLY")
    spi3 = calculate_station_spi_worker("21720201A", monthly_dict, "BULANAN", "3M", "gam", preaggregated_mode="MONTHLY")
    assert spi1["status"] == "SUCCESS"
    assert spi3["status"] == "SUCCESS"

    m1 = dict(zip(spi1["series_data"]["dates"], spi1["series_data"]["values"]))
    m3 = dict(zip(spi3["series_data"]["dates"], spi3["series_data"]["values"]))
    assert m1["2026-12-01"] is not None and np.isfinite(m1["2026-12-01"])
    assert m3["2026-12-01"] is not None and np.isfinite(m3["2026-12-01"])


# ------------------------------------------------------------------------------
# 5. PDKM Target-Period SPI-9D Prediksi Lookup & Lag-1 Observation Fallback
# ------------------------------------------------------------------------------
def test_pdkm_spi9d_target_prediksi_lookup_lag1_fallback_and_provenance_flip(tmp_path):
    spi_df = pd.DataFrame(
        {
            "21720201A": [-0.35, -1.65, -1.85],
            "21010401A": [-0.10, -0.80, -1.25],
        },
        index=pd.Index(["2026-11-21", "2026-12-01", "2026-12-11"], name="date"),
    )

    # Case A: Forecast-Augmented SPI-9D exists for target period 2026-12-das2 (2026-12-11 in forecast_dates)
    prov_pred = {
        "mode": "OBS_PLUS_FORECAST",
        "include_forecast": True,
        "obs_cutoff_dekad": "2026-11-21",
        "forecast_vintage_date": "2026-12-07",
        "forecast_dates": ["2026-12-01", "2026-12-11"],
    }
    res_pred = resolve_pdkm_spi_row_for_period(
        spi_df,
        period_id="2026-12-das2",
        lag1_target_date="2026-12-01",
        provenance=prov_pred,
    )
    assert res_pred["actual_date"] == "2026-12-11"
    assert res_pred["data_source_type"] == "PREDIKSI"
    assert res_pred["basis_label"] == "SPI-9D Prediksi (Obs+ECMWF)"
    assert res_pred["forecast_vintage"] == "2026-12-07"
    assert pytest.approx(float(res_pred["row"]["21720201A"]), abs=1e-6) == -1.85

    # Case B: Pure OBS (no forecast_dates) -> seamlessly falls back to Lag-1 Observation (2026-12-01)
    res_obs = resolve_pdkm_spi_row_for_period(
        spi_df,
        period_id="2026-12-das2",
        lag1_target_date="2026-12-01",
        provenance={"mode": "OBS_ONLY", "forecast_dates": []},
    )
    assert res_obs["actual_date"] == "2026-12-01"
    assert res_obs["data_source_type"] == "OBS"
    assert res_obs["basis_label"] == "SPI-9D Observasi (Lag-1)"
    assert res_obs["forecast_vintage"] is None
    assert pytest.approx(float(res_obs["row"]["21720201A"]), abs=1e-6) == -1.65

    # Case C: Sidecar provenance persistence & automatic PREDIKSI -> OBS flip when real obs arrives
    fake_parquet = tmp_path / "SPI_all_90d.parquet"
    write_spi_provenance(
        fake_parquet,
        {
            "resolution": "DASARIAN",
            "timescale": 90,
            "include_forecast": True,
            "obs_cutoff_dekad": "2026-11-21",
            "forecast_vintage_date": "2026-12-07",
            "forecast_dekads_used": ["2026-12-01", "2026-12-11"],
            "forecast_dates": ["2026-12-01", "2026-12-11"],
        },
        committed_dates=["2026-11-21", "2026-12-01", "2026-12-11"],
    )
    loaded1 = read_spi_provenance(fake_parquet)
    assert loaded1["mode"] == "OBS_PLUS_FORECAST"
    assert loaded1["forecast_dates"] == ["2026-12-01", "2026-12-11"]

    # Later pure OBS commit covering 2026-12-01 flips 2026-12-01 back to OBS while keeping 2026-12-11 PREDIKSI
    write_spi_provenance(
        fake_parquet,
        {
            "resolution": "DASARIAN",
            "timescale": 90,
            "include_forecast": False,
            "obs_cutoff_dekad": "2026-12-01",
            "forecast_dates": [],
        },
        committed_dates=["2026-11-21", "2026-12-01"],
    )
    loaded2 = read_spi_provenance(fake_parquet)
    assert loaded2["forecast_dates"] == ["2026-12-11"]


# ------------------------------------------------------------------------------
# 6. Frontend UI Provenance & Generator Contracts
# ------------------------------------------------------------------------------
def test_frontend_spi_generator_and_table_forecast_provenance_contracts():
    gen_src = (REPO_ROOT / "frontend" / "src" / "components" / "SpiGeneratorModal.jsx").read_text(encoding="utf-8")
    tbl_src = (REPO_ROOT / "frontend" / "src" / "components" / "SpiDataTable.jsx").read_text(encoding="utf-8")

    # SpiGeneratorModal mode controls, vintage dropdown, stitch preview & explicit scale labels
    assert "Prediksi SPI (Obs + Forecast ECMWF)" in gen_src
    assert "SPI Observasi Murni" in gen_src
    assert "Vintage Forecast ECMWF" in gen_src
    assert "include_forecast" in gen_src
    assert "forecast_vintage_date" in gen_src
    assert "3 Dasarian (30d)" in gen_src
    assert "9 Dasarian (90d)" in gen_src
    assert "SPI-1 · SPI Bulanan 30 Hari (30d)" in gen_src
    assert "SPI-3 · SPI Bulanan 90 Hari (90d)" in gen_src

    # SpiDataTable provenance pill badge for forecast-augmented rows
    assert "data_source_type === 'PREDIKSI'" in tbl_src
    assert "Prediksi (Obs+ECMWF)" in tbl_src
