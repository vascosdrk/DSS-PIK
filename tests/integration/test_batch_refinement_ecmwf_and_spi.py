"""
tests/integration/test_batch_refinement_ecmwf_and_spi.py

Regression test suite for Batch Refinement:
1. ECMWF Dasarian 3-file upload preview via FastAPI handler + Pydantic IngestionPreviewResponse (no HTTP 500).
2. ECMWF Dasarian invalid bundle returns HTTP 400 with actionable error (not HTTP 500).
3. ECMWF Monthly preview preserves BOTH Probabilitas (%) and Deterministik (mm) after Pydantic serialization.
4. ECMWF Monthly non-forecast column filtering (anlis/analisis ignored) & Adjust priority.
5. ECMWF CommitResponse preserves prob_written, det_written, det_reactivated, release_group_id.
6. SPI Generator scale normalization & readiness options (1M, 3M, 30D, 90D clearly separated).
7. SPI mathematical & structural comparison across 1M, 3M, 30D, 90D (proving 3M != 90D) + insufficient data & missing gaps.
8. SPI async MariaDB job lifecycle + atomic Parquet commit on isolated temp path (zero canonical mutation).
"""

import asyncio
import io
from pathlib import Path
import pandas as pd
import pytest
from fastapi import HTTPException, UploadFile

from backend.database import get_db
from backend.ingestion_service import _STAGING_SESSIONS
from backend.main import preview_ingestion_file
from backend.rainfall_normalization import build_station_numeric_series
from backend.schemas import IngestionCommitResponse, IngestionPreviewResponse
from backend.spi_calculation_service import (
    commit_spi_generation_session,
    get_generator_readiness_options,
    prepare_spi_preview_summary,
)
from backend.spi_calculation_worker import (
    RESOLUTION_CONFIG,
    calculate_station_spi_worker,
    format_spi_scale_label,
    normalize_spi_timescale,
)
from backend.spi_job_service import get_spi_job_status, submit_spi_generation_job

DAS_TRIO_FILES = [
    Path("tambahan/02_EKSTRAK_POS/DASARIAN/KEPRI_pch_ecmwf_perpos_ver_2026.10.19_das3okt.xlsx"),
    Path("tambahan/02_EKSTRAK_POS/DASARIAN/KEPRI_pch_ecmwf_perpos_ver_2026.10.19_das 1 nov.xlsx"),
    Path("tambahan/02_EKSTRAK_POS/DASARIAN/KEPRI_pch_ecmwf_perpos_ver_2026.10.19_das 2 nov.xlsx"),
]
MONTHLY_ADJUST_FILE = Path("tambahan/02_EKSTRAK_POS/BULANAN/KEPRI_pch_ecmwf_perpos_ver_2026.10.01.xlsx")
MONTHLY_ANLIS_FILE = Path("tambahan/02_EKSTRAK_POS/BULANAN/KEPRI_pch_ecmwf_perpos_ver_2026.06.01.xlsx")


def test_01_ecmwf_dasarian_3file_preview_passes_pydantic_and_preserves_periods():
    for p in DAS_TRIO_FILES:
        assert p.exists(), f"Missing real Dasarian file: {p}"

    uploads = [UploadFile(filename=p.name, file=io.BytesIO(p.read_bytes())) for p in DAS_TRIO_FILES]
    first = UploadFile(filename=DAS_TRIO_FILES[0].name, file=io.BytesIO(DAS_TRIO_FILES[0].read_bytes()))

    raw = asyncio.run(
        preview_ingestion_file(
            file=first,
            files=uploads,
            data_type="PROBABILITAS_DASARIAN",
            dataset_type="PROBABILITAS_DASARIAN",
            timescale="30D",
        )
    )
    try:
        validated = IngestionPreviewResponse.model_validate(raw).model_dump()
        assert validated["status"] == "SUCCESS"
        assert validated["forecast_resolution"] == "DASARIAN"
        assert validated["forecast_issue_date"] == "2026-10-19"
        assert validated["release_group_id"] == "ECMWF_DAS_2026-10-19"

        s = validated["summary"]
        assert s["files_count"] == 3
        assert s["total_stations_recognized"] == 52
        assert s["total_rows"] == 624

        # Verify all 3 target periods are distinct and properly aligned (no period swapping)
        period_ids = [p["period_id"] for p in s["periods_detected"]]
        assert sorted(period_ids) == ["2026-10-das3", "2026-11-das1", "2026-11-das2"]

        # Verify deterministic summary & samples survive Pydantic serialization
        det = s["deterministic_summary"]
        assert det is not None
        assert det["sheet_found"] is True
        assert det["total_records"] == 156
        assert len(validated["deterministic_diff_samples"]) > 0
    finally:
        _STAGING_SESSIONS.pop(raw.get("staging_token"), None)


def test_02_ecmwf_dasarian_duplicate_period_returns_http_400_not_500():
    p0 = DAS_TRIO_FILES[0]
    assert p0.exists()
    uploads = [
        UploadFile(filename=p0.name, file=io.BytesIO(p0.read_bytes())),
        UploadFile(filename="dup_" + p0.name, file=io.BytesIO(p0.read_bytes())),
    ]
    first = UploadFile(filename=p0.name, file=io.BytesIO(p0.read_bytes()))

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(
            preview_ingestion_file(
                file=first,
                files=uploads,
                data_type="PROBABILITAS_DASARIAN",
                dataset_type="PROBABILITAS_DASARIAN",
                timescale="30D",
            )
        )
    assert exc_info.value.status_code == 400
    assert "duplikat" in exc_info.value.detail.lower() or "target" in exc_info.value.detail.lower()


def test_03_ecmwf_monthly_preview_preserves_prob_and_deterministic_after_pydantic():
    assert MONTHLY_ADJUST_FILE.exists()
    raw = asyncio.run(
        preview_ingestion_file(
            file=UploadFile(filename=MONTHLY_ADJUST_FILE.name, file=io.BytesIO(MONTHLY_ADJUST_FILE.read_bytes())),
            files=[UploadFile(filename=MONTHLY_ADJUST_FILE.name, file=io.BytesIO(MONTHLY_ADJUST_FILE.read_bytes()))],
            data_type="PROBABILITAS_BULANAN",
            dataset_type="PROBABILITAS_BULANAN",
            timescale="30D",
        )
    )
    try:
        validated = IngestionPreviewResponse.model_validate(raw).model_dump()
        assert validated["forecast_resolution"] == "BULANAN"
        assert validated["forecast_issue_date"] == "2026-10-01"
        assert validated["release_group_id"] == "ECMWF_BLN_2026-10-01"

        s = validated["summary"]
        assert s["total_rows"] > 0
        assert s["total_stations_recognized"] == 52

        det = s["deterministic_summary"]
        assert det is not None
        assert det["sheet_found"] is True
        assert det["total_records"] == 364
        assert det["adjusted_columns_used"] == ["Nov Adjust", "Des Adjust", "Jan Adjust"]
        assert len(validated["deterministic_diff_samples"]) > 0
        assert any(
            str(item.get("source_column", "")).endswith("Adjust")
            for item in validated["deterministic_diff_samples"]
        )
    finally:
        _STAGING_SESSIONS.pop(raw.get("staging_token"), None)


def test_04_ecmwf_monthly_anlis_columns_ignored_and_commit_schema_fields():
    assert MONTHLY_ANLIS_FILE.exists()
    raw = asyncio.run(
        preview_ingestion_file(
            file=UploadFile(filename=MONTHLY_ANLIS_FILE.name, file=io.BytesIO(MONTHLY_ANLIS_FILE.read_bytes())),
            files=[UploadFile(filename=MONTHLY_ANLIS_FILE.name, file=io.BytesIO(MONTHLY_ANLIS_FILE.read_bytes()))],
            data_type="PROBABILITAS_BULANAN",
            dataset_type="PROBABILITAS_BULANAN",
            timescale="30D",
        )
    )
    try:
        validated = IngestionPreviewResponse.model_validate(raw).model_dump()
        det = validated["summary"]["deterministic_summary"]
        assert det["sheet_found"] is True
        ignored = [str(c).lower() for c in det.get("ignored_non_forecast_columns", [])]
        assert any("anlis" in c for c in ignored)
    finally:
        _STAGING_SESSIONS.pop(raw.get("staging_token"), None)

    # Verify IngestionCommitResponse preserves ECMWF unified counts
    commit_model = IngestionCommitResponse.model_validate(
        {
            "batch_id": "BATCH_TEST",
            "data_type": "PROBABILITAS_BULANAN",
            "filename": "test.xlsx",
            "status": "COMMITTED",
            "operator": "OPERATOR_BMKG",
            "timestamp": "2026-11-28 18:00:00",
            "total_records": 1000,
            "records_added": 600,
            "prob_written": 400,
            "det_written": 200,
            "det_reactivated": 5,
            "release_group_id": "ECMWF_BLN_2026-10-01",
        }
    ).model_dump()
    assert commit_model["prob_written"] == 400
    assert commit_model["det_written"] == 200
    assert commit_model["det_reactivated"] == 5
    assert commit_model["release_group_id"] == "ECMWF_BLN_2026-10-01"


def test_05_spi_scale_normalization_and_readiness_options():
    assert normalize_spi_timescale("BULANAN", "1M") == 30
    assert normalize_spi_timescale("BULANAN", "3M") == 90
    assert normalize_spi_timescale("DASARIAN", "30D") == 30
    assert normalize_spi_timescale("DASARIAN", "90D") == 90
    assert normalize_spi_timescale("HARIAN", "90D") == 90

    assert format_spi_scale_label("BULANAN", 30) == "1M"
    assert format_spi_scale_label("BULANAN", 90) == "3M"
    assert format_spi_scale_label("DASARIAN", 30) == "30D"
    assert format_spi_scale_label("HARIAN", 90) == "90D"

    with pytest.raises(ValueError):
        normalize_spi_timescale("HARIAN", "1M")
    with pytest.raises(ValueError):
        normalize_spi_timescale("BULANAN", "60D")

    opts = get_generator_readiness_options()
    codes = {(p["resolution"], p["scale_code"]) for p in opts["available_products"]}
    assert ("BULANAN", "1M") in codes
    assert ("BULANAN", "3M") in codes
    assert ("DASARIAN", "30D") in codes
    assert ("DASARIAN", "90D") in codes
    assert ("HARIAN", "30D") in codes
    assert ("HARIAN", "90D") in codes


def _get_active_manual_station_id() -> str:
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT station_id
                FROM cews_rainfall_daily
                WHERE RIGHT(station_id, 1) != 'B'
                  AND (obs_status IS NULL OR UPPER(obs_status) != 'VOID')
                GROUP BY station_id
                HAVING COUNT(*) > 1000
                ORDER BY station_id ASC
                LIMIT 1
                """
            )
            row = cur.fetchone()
    assert row, "No manual station with >1000 rainfall rows found in local DB"
    return str(row["station_id"]).strip().upper()


def test_06_spi_1m_3m_30d_90d_computation_separation_and_edge_cases():
    sid = _get_active_manual_station_id()
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT station_id, observation_date, rainfall_mm, obs_status
                FROM cews_rainfall_daily
                WHERE station_id = %s
                  AND (obs_status IS NULL OR UPPER(obs_status) != 'VOID')
                """,
                (sid,),
            )
            rows = cur.fetchall()
    series_map = build_station_numeric_series(rows, [sid])
    s_dict = series_map[sid]

    res_1m = calculate_station_spi_worker(sid, s_dict, "BULANAN", "1M", "gam")
    res_3m = calculate_station_spi_worker(sid, s_dict, "BULANAN", "3M", "gam")
    res_30d = calculate_station_spi_worker(sid, s_dict, "DASARIAN", "30D", "gam")
    res_90d_das = calculate_station_spi_worker(sid, s_dict, "DASARIAN", "90D", "gam")
    res_90d_day = calculate_station_spi_worker(sid, s_dict, "HARIAN", "90D", "gam")

    for r, expected_code in [
        (res_1m, "1M"),
        (res_3m, "3M"),
        (res_30d, "30D"),
        (res_90d_das, "90D"),
        (res_90d_day, "90D"),
    ]:
        assert r["status"] == "SUCCESS", f"Failed {expected_code}: {r.get('message')}"
        assert r["scale_code"] == expected_code
        assert r["total_computed"] > 10

    # Verify 3M (calendar 3-month monthly dates) != 90D (rolling 90-day daily/dasarian)
    assert res_3m["fit_freq"] == "monthly"
    assert res_90d_day["fit_freq"] == "D"
    assert res_3m["total_computed"] < res_90d_das["total_computed"] < res_90d_day["total_computed"]

    # Compare overlapping month-end date between 3M and 90D daily: must not be identically conflated
    s_3m = pd.Series(res_3m["series_data"]["values"], index=res_3m["series_data"]["dates"]).dropna()
    s_90d = pd.Series(res_90d_day["series_data"]["values"], index=res_90d_day["series_data"]["dates"]).dropna()
    common_dates = s_3m.index.intersection(s_90d.index)
    assert len(common_dates) > 0
    max_abs_diff = float((s_3m.loc[common_dates] - s_90d.loc[common_dates]).abs().max())
    assert max_abs_diff > 0.001, "3M calendar accumulation and 90D rolling accumulation should differ"

    # Edge case 1: Insufficient data (< 180 valid days for 3M/90D)
    short_series = {"dates": s_dict["dates"][:40], "values": s_dict["values"][:40]}
    res_short = calculate_station_spi_worker(sid, short_series, "BULANAN", "3M", "gam")
    assert res_short["status"] == "SKIPPED"
    assert "tidak mencukupi" in res_short["message"].lower()

    # Edge case 2: Missing station data (all None)
    empty_series = {"dates": s_dict["dates"][:250], "values": [None] * 250}
    res_empty = calculate_station_spi_worker(sid, empty_series, "DASARIAN", "90D", "gam")
    assert res_empty["status"] == "SKIPPED"


def test_07_spi_3m_async_job_polling_and_atomic_parquet_commit_isolated(monkeypatch):
    sid = _get_active_manual_station_id()
    isolated_target = Path(__file__).resolve().parents[2] / "data" / "raw" / "spi" / "_staging" / "pytest_spi_monthly_3m_isolated.parquet"
    isolated_target.parent.mkdir(parents=True, exist_ok=True)
    if isolated_target.exists():
        isolated_target.unlink()
    monkeypatch.setitem(RESOLUTION_CONFIG["BULANAN"]["output_parquet"], 90, isolated_target)

    # Preview accepts '3M'
    prev = prepare_spi_preview_summary("BULANAN", "3M", selected_stations=[sid])
    assert prev["scale_code"] == "3M"
    assert prev["timescale"] == 90
    assert prev["summary"]["eligible_stations_count"] == 1

    # Submit async job (run_sync=True for deterministic test completion)
    job = submit_spi_generation_job(
        resolution="BULANAN",
        timescale="3M",
        selected_stations=[sid],
        n_workers=1,
        operator="PYTEST_SPI_3M",
        run_sync=True,
    )
    job_id = job["job_id"]
    try:
        st = get_spi_job_status(job_id)
        assert st["status"] == "SUCCEEDED"
        assert st["scale_code"] == "3M"
        assert st["session_token"]
        assert st["success_count"] == 1

        # Atomic commit to isolated Parquet
        commit_res = commit_spi_generation_session(st["session_token"], operator_notes="Pytest isolated 3M commit")
        assert commit_res["status"] == "SUCCESS"
        assert commit_res["scale_code"] == "3M"
        assert isolated_target.exists()

        df_out = pd.read_parquet(isolated_target)
        assert isinstance(df_out.index, pd.DatetimeIndex)
        assert sid in df_out.columns
        assert int(df_out[sid].notna().sum()) > 10
    finally:
        if isolated_target.exists():
            isolated_target.unlink()
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM cews_spi_generation_jobs WHERE job_id = %s", (job_id,))
            conn.commit()


def test_08_standard_dasarian_filename_parser_all_12_months_and_juni_disambiguation():
    """Verifies robust JAN-DES filename parsing and JunI/JunII/JunIII vs Juni disambiguation."""
    from backend.ecmwf_forecast_service import (
        parse_dasarian_filename_metadata,
        parse_ecmwf_workbook_unified,
        parse_period_token,
    )
    from datetime import date

    expected_months = [
        ("JAN", 1), ("FEB", 2), ("MAR", 3), ("APR", 4), ("MEI", 5), ("JUN", 6),
        ("JUL", 7), ("AGU", 8), ("SEP", 9), ("OKT", 10), ("NOV", 11), ("DES", 12),
    ]
    for code, m_num in expected_months:
        for d_num in (1, 2, 3):
            for variant in (
                f"KEPRI_pch_ecmwf_perpos_ver_2026.05.11_DAS {d_num} {code}.xlsx",
                f"KEPRI_pch_ecmwf_perpos_ver_2026.05.11_das{d_num}{code.lower()}.xlsx",
                f"KEPRI_pch_ecmwf_perpos_ver_2026.05.11_das_{d_num}_{code}.xlsx",
            ):
                meta = parse_dasarian_filename_metadata(variant)
                assert meta is not None, f"Failed to parse {variant}"
                assert meta["is_dasarian"] is True
                assert meta["target_dasarian"] == d_num
                assert meta["target_month"] == m_num

    # Case-sensitive Roman numeral vs Monthly disambiguation
    iss = date(2026, 5, 11)
    assert parse_period_token("JunI", iss, is_monthly=False)["period_id"] == "2026-06-das1"
    assert parse_period_token("JunII", iss, is_monthly=False)["period_id"] == "2026-06-das2"
    assert parse_period_token("JunIII", iss, is_monthly=False)["period_id"] == "2026-06-das3"
    assert parse_period_token("Juni", iss, is_monthly=True)["period_id"] == "2026-06"

    # Real problematic workbook: ver_2026.05.11_das1jun.xlsx (header JunI must NOT become BULANAN!)
    p_jun1 = Path("tambahan/02_EKSTRAK_POS/DASARIAN/KEPRI_pch_ecmwf_perpos_ver_2026.05.11_das1jun.xlsx")
    assert p_jun1.exists()
    res_jun1 = parse_ecmwf_workbook_unified(
        file_bytes=p_jun1.read_bytes(),
        filename="KEPRI_pch_ecmwf_perpos_ver_2026.05.11_DAS 1 JUN.xlsx",
        forecast_type="PROBABILITAS_DASARIAN",
        register_session=False,
    )
    assert res_jun1["forecast_resolution"] == "DASARIAN"
    assert res_jun1["forecast_issue_date"] == "2026-05-11"
    assert [p["period_id"] for p in res_jun1["periods_detected"]] == ["2026-06-das1"]
    assert res_jun1["summary"]["deterministic_summary"]["total_records"] == 52

    # Real 3-file June Dasarian batch (JunI, JunII, JunIII) with standard DAS 1/2/3 JUN filenames
    jun_trio = [
        ("KEPRI_pch_ecmwf_perpos_ver_2026.06.01_DAS 1 JUN.xlsx", Path("tambahan/02_EKSTRAK_POS/DASARIAN/KEPRI_pch_ecmwf_perpos_ver_2026.06.01_das 1 jun.xlsx")),
        ("KEPRI_pch_ecmwf_perpos_ver_2026.06.01_DAS 2 JUN.xlsx", Path("tambahan/02_EKSTRAK_POS/DASARIAN/KEPRI_pch_ecmwf_perpos_ver_2026.06.01_das 2 jun.xlsx")),
        ("KEPRI_pch_ecmwf_perpos_ver_2026.06.01_DAS 3 JUN.xlsx", Path("tambahan/02_EKSTRAK_POS/DASARIAN/KEPRI_pch_ecmwf_perpos_ver_2026.06.01_das 3 jun.xlsx")),
    ]
    uploads = [UploadFile(filename=name, file=io.BytesIO(path.read_bytes())) for name, path in jun_trio]
    first = UploadFile(filename=jun_trio[0][0], file=io.BytesIO(jun_trio[0][1].read_bytes()))
    raw_jun = asyncio.run(
        preview_ingestion_file(
            file=first,
            files=uploads,
            data_type="PROBABILITAS_DASARIAN",
            dataset_type="PROBABILITAS_DASARIAN",
            timescale="30D",
        )
    )
    try:
        val_jun = IngestionPreviewResponse.model_validate(raw_jun).model_dump()
        assert val_jun["forecast_resolution"] == "DASARIAN"
        assert sorted(p["period_id"] for p in val_jun["summary"]["periods_detected"]) == [
            "2026-06-das1",
            "2026-06-das2",
            "2026-06-das3",
        ]
        assert val_jun["summary"]["deterministic_summary"]["sheet_found"] is True
        assert val_jun["summary"]["deterministic_summary"]["total_records"] == 156
    finally:
        _STAGING_SESSIONS.pop(raw_jun.get("staging_token"), None)

    # Filename vs workbook header conflict must raise HTTP 400 (DAS 2 JUN filename on JunI workbook)
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(
            preview_ingestion_file(
                file=UploadFile(
                    filename="KEPRI_pch_ecmwf_perpos_ver_2026.05.11_DAS 2 JUN.xlsx",
                    file=io.BytesIO(p_jun1.read_bytes()),
                ),
                files=[
                    UploadFile(
                        filename="KEPRI_pch_ecmwf_perpos_ver_2026.05.11_DAS 2 JUN.xlsx",
                        file=io.BytesIO(p_jun1.read_bytes()),
                    )
                ],
                data_type="PROBABILITAS_DASARIAN",
                dataset_type="PROBABILITAS_DASARIAN",
                timescale="30D",
            )
        )
    assert exc_info.value.status_code == 400
    assert "konflik periode" in exc_info.value.detail.lower()


def test_09_deterministic_full_precision_roundtrip_excel_db_api_export():
    """
    End-to-end precision round-trip test proving 360.7304, 299.7652, and 360.7000
    survive Excel -> Parser -> DB DECIMAL(12,4) -> API -> CSV/XLSX Export without rounding!
    """
    import openpyxl
    from backend.ecmwf_forecast_service import (
        commit_ecmwf_unified_session,
        export_deterministic_forecast_data,
        get_deterministic_forecast_data,
        parse_ecmwf_workbook_unified,
    )

    # Build minimal valid workbook cloning station rows from real JunI workbook with exact precision values
    src_path = Path("tambahan/02_EKSTRAK_POS/DASARIAN/KEPRI_pch_ecmwf_perpos_ver_2026.05.11_das1jun.xlsx")
    wb_src = openpyxl.load_workbook(src_path, data_only=True)
    ws_src = wb_src["EnsMean"]
    rows_src = list(ws_src.iter_rows(min_row=1, max_row=4, values_only=True))
    wb_src.close()

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "EnsMean"
    ws.append(list(rows_src[0][:7]) + ["JunI"])
    test_values = [360.7304, 299.7652, 360.7000]
    for idx, val in enumerate(test_values, start=1):
        ws.append(list(rows_src[idx][:7]) + [val])
    buf = io.BytesIO()
    wb.save(buf)
    wb_bytes = buf.getvalue()

    test_issue = "2099-05-11"
    test_fname = "KEPRI_pch_ecmwf_perpos_ver_2099.05.11_DAS 1 JUN.xlsx"
    test_batch = "PYTEST_PRECISION_ROUNDTRIP_B1"
    test_rg = "ECMWF_DAS_2099-05-11"

    parsed = parse_ecmwf_workbook_unified(
        file_bytes=wb_bytes,
        filename=test_fname,
        forecast_type="PROBABILITAS_DASARIAN",
        release_group_id=test_rg,
        register_session=False,
    )
    sess = parsed["_session_obj"]
    det_entries = sess["deterministic_entries"]
    assert len(det_entries) == 3
    displays = [e["value_mm_display"] for e in det_entries]
    assert displays == ["360.7304", "299.7652", "360.7000"]

    try:
        commit_ecmwf_unified_session(
            session=sess,
            prob_entries_to_commit=[],
            det_entries_to_commit=det_entries,
            selected_periods_list=["2099-06-das1"],
            batch_id=test_batch,
            operator="PYTEST_PRECISION",
            rejected_count=0,
            allow_update_existing=True,
        )

        # Read back via API service
        api_res = get_deterministic_forecast_data(
            period_id="2099-06-das1",
            resolution="DASARIAN",
            issue_date=test_issue,
            page=1,
            page_size=100,
        )
        returned_displays = {
            r["value_mm_display"]
            for r in api_res["data"]
            if r.get("value_mm_display") is not None
        }
        assert {"360.7304", "299.7652", "360.7000"}.issubset(returned_displays)

        # Verify CSV export preserves exact 4-decimal strings including trailing zeros
        csv_bytes, _, _ = export_deterministic_forecast_data(
            period_id="2099-06-das1",
            file_format="csv",
            resolution="DASARIAN",
            issue_date=test_issue,
        )
        csv_text = csv_bytes.decode("utf-8-sig")
        assert "360.7304" in csv_text
        assert "299.7652" in csv_text
        assert "360.7000" in csv_text

        # Verify XLSX export preserves exact values and 0.0000 number_format
        xlsx_bytes, _, _ = export_deterministic_forecast_data(
            period_id="2099-06-das1",
            file_format="xlsx",
            resolution="DASARIAN",
            issue_date=test_issue,
        )
        wb_exp = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=True)
        ws_exp = wb_exp.active
        hdr_exp = [c.value for c in ws_exp[1]]
        v_col = hdr_exp.index("value_mm") + 1
        xlsx_vals = set()
        xlsx_fmts = set()
        for row_idx in range(2, ws_exp.max_row + 1):
            cell = ws_exp.cell(row=row_idx, column=v_col)
            if cell.value is not None:
                xlsx_vals.add(round(float(cell.value), 4))
                xlsx_fmts.add(cell.number_format)
        wb_exp.close()
        assert {360.7304, 299.7652, 360.7}.issubset(xlsx_vals)
        assert "0.0000" in xlsx_fmts
    finally:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM cews_forecast_deterministic_snapshot WHERE ingestion_batch_id = %s", (test_batch,))
                cur.execute("DELETE FROM cews_ingestion_history WHERE batch_id = %s", (test_batch,))
            conn.commit()
