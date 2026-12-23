"""
Sprint 2.14 Automated Verification Suite:
1. Dasarian Auto-Backup (02, 12, 22 at 02:00 WIB), count-based retention (36),
   operational_outputs/ inclusion, and strict zero-map-artifact guarantee.
2. Non-Destructive Inline Forecast Adjustments (Deterministik CH mm & Probabilitas BN/N/AN %),
   validation rules (value_mm >= 0; BN+N+AN == 100% ±0.1%), downstream propagation, and reset-to-raw.
3. Read-Only External Rainfall API (/api/external/v1/stations & /api/external/v1/rainfall),
   revocable API key auth (X-API-Key & ?api_key=, 401 on missing/bad/revoked),
   filters (station_id, region, start_date/end_date, series=all + 400 safety guard),
   aggregations (daily/dekadal/monthly/sum), and json/csv outputs.
4. Scope & UI Hygiene check (zero Config Snippets routes/files; clean institutional copy).
"""

from __future__ import annotations

import datetime as dt
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend import backup_service, external_api_service, forecast_adjustment_service
from backend.auth import get_current_user
from backend.climate_normals_service import load_forecast_ch_period
from backend.data_service import get_probability_data
from backend.database import get_db
from backend.ecmwf_forecast_service import get_deterministic_forecast_data
from backend.main import (
    ExternalApiKeyCreateRequest,
    ForecastDeterministicAdjustRequest,
    ForecastProbabilityAdjustRequest,
    adjust_deterministic_forecast_endpoint,
    adjust_probability_forecast_endpoint,
    app,
    create_external_api_key_endpoint,
    external_v1_rainfall_endpoint,
    external_v1_stations_endpoint,
    list_external_api_keys_endpoint,
    require_external_api_key,
    reset_forecast_adjustment_endpoint,
    revoke_external_api_key_endpoint,
)

ROOT_DIR = Path(__file__).resolve().parent.parent
WIB = dt.timezone(dt.timedelta(hours=7))


# ==============================================================================
# 1. DASARIAN AUTO-BACKUP (02 / 12 / 22) + OPERATIONAL OUTPUTS (ZERO MAPS)
# ==============================================================================
def test_backup_scheduler_strictly_computes_days_2_12_22_at_0200_wib():
    # Before day 2 -> same month day 2 02:00 WIB
    r1 = backup_service.compute_next_scheduled_run_wib(
        dt.datetime(2026, 11, 1, 23, 30, tzinfo=WIB), backup_days=[2, 12, 22], hour_wib=2, minute_wib=0
    )
    assert (r1.year, r1.month, r1.day, r1.hour, r1.minute) == (2026, 11, 2, 2, 0)

    # Just after day 2 02:00 -> day 12 02:00 WIB
    r2 = backup_service.compute_next_scheduled_run_wib(
        dt.datetime(2026, 11, 2, 2, 1, tzinfo=WIB), backup_days=[2, 12, 22], hour_wib=2, minute_wib=0
    )
    assert (r2.year, r2.month, r2.day, r2.hour, r2.minute) == (2026, 11, 12, 2, 0)

    # After day 12 02:00 -> day 22 02:00 WIB
    r3 = backup_service.compute_next_scheduled_run_wib(
        dt.datetime(2026, 11, 12, 3, 0, tzinfo=WIB), backup_days=[2, 12, 22], hour_wib=2, minute_wib=0
    )
    assert (r3.year, r3.month, r3.day, r3.hour, r3.minute) == (2026, 11, 22, 2, 0)

    # After Dec 22 -> Jan 2 next year at 02:00 WIB
    r4 = backup_service.compute_next_scheduled_run_wib(
        dt.datetime(2026, 12, 22, 2, 5, tzinfo=WIB), backup_days=[2, 12, 22], hour_wib=2, minute_wib=0
    )
    assert (r4.year, r4.month, r4.day, r4.hour, r4.minute) == (2027, 1, 2, 2, 0)


def test_backup_zip_includes_operational_outputs_zero_maps_and_count_retention(tmp_path):
    # Verify forbidden map extensions are strictly blocked
    for ext in (".jpg", ".jpeg", ".png", ".tif", ".tiff"):
        with pytest.raises(ValueError):
            backup_service._assert_not_map_artifact(f"operational_outputs/test_map{ext}")

    # Create a real manual backup against active test MariaDB including operational_outputs/
    manual_res = backup_service.create_backup(
        backup_type="MANUAL",
        created_by="TEST_OPERATOR",
        backup_dir=tmp_path,
        include_operational_outputs=True,
    )
    zip_path = tmp_path / manual_res["filename"]
    assert zip_path.is_file()
    assert manual_res["operational_output_count"] >= 1

    with zipfile.ZipFile(zip_path, "r") as zf:
        names = zf.namelist()
        assert "backup_manifest.json" in names
        assert any(n.startswith("operational_outputs/") for n in names)
        assert any(n.startswith("operational_outputs/excel_pos_hujan_bintan/") and n.endswith(".xlsx") for n in names)
        assert any(n.startswith("operational_outputs/excel_hth_pusat/") and n.endswith(".xlsx") for n in names)
        assert any(n.startswith("operational_outputs/peringatan_dini/") and n.endswith(".json") for n in names)
        # STRICTLY ZERO map outputs inside the archive
        forbidden_found = [
            n for n in names if Path(n).suffix.lower() in backup_service.FORBIDDEN_MAP_EXTENSIONS
        ]
        assert forbidden_found == [], f"Forbidden map files leaked into backup: {forbidden_found}"

        manifest = json.loads(zf.read("backup_manifest.json").decode("utf-8"))
        assert manifest["maps_excluded"] is True
        assert manifest["operational_output_count"] >= 1

    # Count-based retention: create 3 automated backups with retention_count=2
    from tests.test_sprint213_ux_hth_backup import _fake_db_factory

    auto_names = []
    for _ in range(3):
        ares = backup_service.create_backup(
            backup_type="OTOMATIS",
            created_by="SYSTEM_SCHEDULER",
            backup_dir=tmp_path,
            retention_count=2,
            include_operational_outputs=False,
            db_context_factory=_fake_db_factory,
        )
        auto_names.append(ares["filename"])

    listed = backup_service.list_backups(backup_dir=tmp_path)
    remaining = {b["filename"] for b in listed["backups"]}
    assert manual_res["filename"] in remaining  # Manual backup always preserved
    assert auto_names[0] not in remaining  # Oldest auto backup pruned
    assert auto_names[1] in remaining
    assert auto_names[2] in remaining
    assert listed["scheduler"]["backup_days"] == [2, 12, 22]
    assert listed["scheduler"]["retention_count"] == 36


# ==============================================================================
# 2. INLINE FORECAST ADJUSTMENTS (DETERMINISTIK & PROBABILITAS)
# ==============================================================================
def test_deterministic_inline_adjustment_non_destructive_propagation_and_reset():
    # Find an existing active deterministic period/vintage/station from cews_db_migration_test (DASARIAN or BULANAN)
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT UPPER(forecast_resolution) AS forecast_resolution,
                       target_year, target_month, target_dasarian,
                       issue_date, UPPER(station_id) AS station_id, value_mm
                FROM cews_forecast_deterministic_snapshot
                WHERE is_voided = 0 AND value_mm IS NOT NULL
                ORDER BY issue_date DESC
                LIMIT 1
                """
            )
            sample = cur.fetchone()
    assert sample is not None, "Expected at least one active deterministic forecast row in test DB"

    res_mode = str(sample["forecast_resolution"]).upper()
    t_year = int(sample["target_year"])
    t_month = int(sample["target_month"])
    t_das = int(sample["target_dasarian"] or 0)
    period_id = (
        f"{t_year:04d}-{t_month:02d}-das{t_das}" if res_mode == "DASARIAN" else f"{t_year:04d}-{t_month:02d}"
    )
    vintage = str(sample["issue_date"])[:10]
    sid = sample["station_id"]
    original_raw = round(float(sample["value_mm"]), 4)
    adjusted_val = round(original_raw + 27.5, 4)
    fake_user = {"username": "forecaster_test", "sub": "forecaster_test"}

    try:
        # Validation: reject negative CH mm
        with pytest.raises(HTTPException) as exc_neg:
            adjust_deterministic_forecast_endpoint(
                ForecastDeterministicAdjustRequest(
                    resolution=res_mode,
                    target_period=period_id,
                    vintage=vintage,
                    station_id=sid,
                    value_mm=-5.0,
                ),
                current_user=fake_user,
            )
        assert exc_neg.value.status_code == 400

        # Save non-destructive adjustment
        res_save = adjust_deterministic_forecast_endpoint(
            ForecastDeterministicAdjustRequest(
                resolution=res_mode,
                target_period=period_id,
                vintage=vintage,
                station_id=sid,
                value_mm=adjusted_val,
                note="Koreksi lokal uji Sprint 2.14",
            ),
            current_user=fake_user,
        )
        assert res_save["status"] == "OK"
        assert res_save["saved_count"] == 1

        # Verify raw table record is COMPLETELY untouched
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT value_mm
                    FROM cews_forecast_deterministic_snapshot
                    WHERE UPPER(forecast_resolution) = %s
                      AND target_year = %s AND target_month = %s AND target_dasarian = %s
                      AND issue_date = %s AND UPPER(station_id) = %s AND is_voided = 0
                    LIMIT 1
                    """,
                    (res_mode, t_year, t_month, t_das, vintage, sid),
                )
                still_raw = round(float(cur.fetchone()["value_mm"]), 4)
        assert still_raw == original_raw

        # Verify deterministic table query returns effective adjusted value + metadata
        det_data = get_deterministic_forecast_data(
            period_id=period_id, resolution=res_mode, issue_date=vintage, station_id=sid
        )
        row = det_data["data"][0]
        assert row["is_adjusted"] is True
        assert abs(row["value_mm"] - adjusted_val) < 1e-3
        assert abs(row["raw_value"] - original_raw) < 1e-3
        assert row["adjustment_note"] == "Koreksi lokal uji Sprint 2.14"

        # Verify downstream consumer (PSH / Verifikasi / GIS Prediksi via load_forecast_ch_period) sees adjusted value
        fc_map, _meta = load_forecast_ch_period(
            year=t_year,
            month=t_month,
            dasarian=(t_das if res_mode == "DASARIAN" else None),
            resolution=res_mode,
            vintage_date=vintage,
        )
        assert abs(fc_map[sid]["ch_mm"] - round(adjusted_val, 2)) < 0.02
        assert fc_map[sid].get("is_adjusted") is True
    finally:
        # Reset back to raw ECMWF model value
        reset_res = reset_forecast_adjustment_endpoint(
            forecast_type="deterministic",
            resolution=res_mode,
            target_period=period_id,
            station_id=sid,
            vintage=vintage,
            current_user=fake_user,
        )
        assert reset_res["status"] == "OK"

    # Confirm reset restored original raw value
    det_after = get_deterministic_forecast_data(
        period_id=period_id, resolution=res_mode, issue_date=vintage, station_id=sid
    )
    assert det_after["data"][0]["is_adjusted"] is False
    assert abs(det_after["data"][0]["value_mm"] - original_raw) < 1e-3


def test_probability_inline_adjustment_validates_sum_100_and_propagates():
    fake_user = {"username": "forecaster_test", "sub": "forecaster_test"}
    period_id = "2026-09-das2"
    sid = "21010401A"

    # Discover active vintage for this period (if any)
    before = get_probability_data(period_id=period_id, station_id=sid)
    vintage = before["meta"].get("active_vintage_issue") or ""

    # Sum != 100% must be rejected with 400
    with pytest.raises(HTTPException) as exc_sum:
        adjust_probability_forecast_endpoint(
            ForecastProbabilityAdjustRequest(
                resolution="DASARIAN",
                target_period=period_id,
                vintage=vintage,
                station_id=sid,
                bn=40.0,
                n=40.0,
                an=30.0,
            ),
            current_user=fake_user,
        )
    assert exc_sum.value.status_code == 400

    try:
        # Valid BN+N+AN == 100.0% (within ±0.1% tolerance)
        saved = adjust_probability_forecast_endpoint(
            ForecastProbabilityAdjustRequest(
                resolution="DASARIAN",
                target_period=period_id,
                vintage=vintage,
                station_id=sid,
                bn=20.0,
                n=50.0,
                an=30.0,
                note="Penyesuaian tersil lokal",
            ),
            current_user=fake_user,
        )
        assert saved["status"] == "OK"

        after = get_probability_data(period_id=period_id, issue_date=vintage or None, station_id=sid)
        row = after["data"][0]
        assert row["is_adjusted"] is True
        assert row["prob_bn"] == 20.0
        assert row["prob_n"] == 50.0
        assert row["prob_an"] == 30.0
        assert row["adjustment_note"] == "Penyesuaian tersil lokal"
    finally:
        reset_forecast_adjustment_endpoint(
            forecast_type="probability",
            resolution="DASARIAN",
            target_period=period_id,
            station_id=sid,
            vintage=vintage,
            current_user=fake_user,
        )

    restored = get_probability_data(period_id=period_id, issue_date=vintage or None, station_id=sid)
    assert restored["data"][0]["is_adjusted"] is False


# ==============================================================================
# 3. READ-ONLY EXTERNAL RAINFALL API & KEY AUTHENTICATION
# ==============================================================================
def _make_fake_request(headers: dict | None = None):
    return SimpleNamespace(headers=headers or {})


def test_external_api_key_auth_lifecycle_and_401_enforcement():
    fake_user = {"username": "admin_bmkg", "sub": "admin_bmkg"}

    # Missing or invalid key must raise 401
    with pytest.raises(HTTPException) as exc_missing:
        require_external_api_key(_make_fake_request(), api_key=None)
    assert exc_missing.value.status_code == 401

    with pytest.raises(HTTPException) as exc_bad:
        require_external_api_key(_make_fake_request({"X-API-Key": "mock_invalid_key"}), api_key=None)
    assert exc_bad.value.status_code == 401

    # Create a revocable read-only key
    created = create_external_api_key_endpoint(
        ExternalApiKeyCreateRequest(key_name="Sprint 2.14 Test Key"),
        current_user=fake_user,
    )
    key_obj = created["key"]
    key_id = key_obj["id"]
    plaintext = key_obj["api_key"]
    assert plaintext.startswith("dsspik_")

    try:
        # Valid via X-API-Key header
        meta_hdr = require_external_api_key(_make_fake_request({"X-API-Key": plaintext}), api_key=None)
        assert meta_hdr["id"] == key_id

        # Valid via ?api_key= query parameter
        meta_q = require_external_api_key(_make_fake_request(), api_key=plaintext)
        assert meta_q["id"] == key_id

        # Listed keys never leak plaintext
        listed = list_external_api_keys_endpoint(current_user=fake_user)
        match = next(k for k in listed["keys"] if k["id"] == key_id)
        assert "api_key" not in match
        assert match["is_active"] is True
    finally:
        revoke_external_api_key_endpoint(key_id=key_id, current_user=fake_user)

    # Revoked key must immediately return 401
    with pytest.raises(HTTPException) as exc_revoked:
        require_external_api_key(_make_fake_request({"X-API-Key": plaintext}), api_key=None)
    assert exc_revoked.value.status_code == 401


def test_external_v1_stations_and_rainfall_filters_aggregations_and_formats():
    fake_key_meta = {"id": 0, "key_name": "TEST_KEY", "source": "test"}

    # 1. Stations endpoint: all 57 canonical stations + region/type filtering + CSV
    st_json_resp = external_v1_stations_endpoint(
        region=None, station_type=None, format="json", _api_key_meta=fake_key_meta
    )
    st_body = json.loads(st_json_resp.body.decode("utf-8"))
    assert st_body["meta"]["station_count"] == 57
    assert len(st_body["data"]) == 57

    st_bintan = json.loads(
        external_v1_stations_endpoint(
            region="Bintan", station_type="MANUAL", format="json", _api_key_meta=fake_key_meta
        ).body.decode("utf-8")
    )
    assert st_bintan["meta"]["station_count"] >= 1
    assert all(s["station_type"] == "MANUAL" for s in st_bintan["data"])

    st_csv_resp = external_v1_stations_endpoint(
        region="Natuna", station_type=None, format="csv", _api_key_meta=fake_key_meta
    )
    assert st_csv_resp.media_type.startswith("text/csv")
    assert st_csv_resp.body.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM for Excel

    # 2. Rainfall endpoint: end_date < start_date rejected with 400
    with pytest.raises(HTTPException) as exc_dates:
        external_v1_rainfall_endpoint(
            station_id="21010401A",
            region=None,
            start_date="2026-09-20",
            end_date="2026-09-10",
            series="range",
            agg="daily",
            format="json",
            _api_key_meta=fake_key_meta,
        )
    assert exc_dates.value.status_code == 400

    # 3. Safety guard: series=all + agg=daily + NO station/region filter rejected with 400
    with pytest.raises(HTTPException) as exc_guard:
        external_v1_rainfall_endpoint(
            station_id=None,
            region=None,
            start_date=None,
            end_date=None,
            series="all",
            agg="daily",
            format="json",
            _api_key_meta=fake_key_meta,
        )
    assert exc_guard.value.status_code == 400

    # 4. Daily range for single station (JSON + CSV)
    r_daily = json.loads(
        external_v1_rainfall_endpoint(
            station_id="21010401A",
            region=None,
            start_date="2026-09-01",
            end_date="2026-09-20",
            series="range",
            agg="daily",
            format="json",
            _api_key_meta=fake_key_meta,
        ).body.decode("utf-8")
    )
    assert r_daily["meta"]["station_count"] == 1
    assert r_daily["meta"]["record_count"] >= 1
    assert r_daily["data"][0]["status_flag"] in ("TERUKUR", "TIDAK_HUJAN", "TTU", "KOSONG")

    # 5. Aggregations: dekadal, monthly, sum (plus series=all on filtered region)
    for agg_mode in ("dekadal", "monthly", "sum"):
        r_agg = json.loads(
            external_v1_rainfall_endpoint(
                station_id=None,
                region="Bintan",
                start_date="2026-08-01",
                end_date="2026-09-20",
                series="range",
                agg=agg_mode,
                format="json",
                _api_key_meta=fake_key_meta,
            ).body.decode("utf-8")
        )
        assert r_agg["meta"]["station_count"] >= 1
        assert r_agg["meta"]["record_count"] >= 1
        sample_row = r_agg["data"][0]
        assert "rain_days" in sample_row and "completeness_pct" in sample_row

    # 6. Full series for a region in CSV format
    r_csv = external_v1_rainfall_endpoint(
        station_id=None,
        region="Batam",
        start_date=None,
        end_date=None,
        series="all",
        agg="monthly",
        format="csv",
        _api_key_meta=fake_key_meta,
    )
    assert r_csv.media_type.startswith("text/csv")
    assert r_csv.body.startswith(b"\xef\xbb\xbf")
    assert r_csv.headers.get("Access-Control-Allow-Origin") == "*"


# ==============================================================================
# 4. SCOPE GUARD (NO CONFIG SNIPPETS) & STATIC UI HYGIENE
# ==============================================================================
def test_sprint214_scope_guard_and_ui_hygiene():
    # Confirm zero Config Snippets routes or files were added
    route_paths = {getattr(r, "path", "") for r in app.routes}
    assert not any("snippet" in p.lower() for p in route_paths)
    assert not list((ROOT_DIR / "backend").glob("*snippet*"))
    assert not list((ROOT_DIR / "frontend" / "src").rglob("*Snippet*"))

    # Confirm all Sprint 2.14 operator endpoints enforce get_current_user
    protected = {
        ("/api/forecasts/adjust/deterministic", "PUT"),
        ("/api/forecasts/adjust/probability", "PUT"),
        ("/api/forecasts/adjust/{forecast_type}", "DELETE"),
        ("/api/system/external-api-keys", "GET"),
        ("/api/system/external-api-keys", "POST"),
        ("/api/system/external-api-keys/{key_id}", "DELETE"),
    }
    found = set()
    for route in app.routes:
        p = getattr(route, "path", "")
        methods = getattr(route, "methods", set())
        for tp, tm in protected:
            if p == tp and tm in methods:
                dep_calls = [d.call for d in route.dependant.dependencies]
                assert get_current_user in dep_calls
                found.add((tp, tm))
    assert found == protected

    # UI copy checks
    odm = (ROOT_DIR / "frontend" / "src" / "components" / "OperationalDataManager.jsx").read_text(encoding="utf-8")
    assert "Setiap tanggal 2, 12, dan 22 pukul 02.00 WIB" in odm
    assert "arsip otomatis (1 tahun)" in odm
    assert "6. Akses API Data" in odm

    det_jsx = (ROOT_DIR / "frontend" / "src" / "components" / "DeterministicForecastTable.jsx").read_text(encoding="utf-8")
    assert "Edit / Sesuaikan" in det_jsx
    assert "Reset ke Asli" in det_jsx
    assert "nilai disesuaikan" in det_jsx

    prob_jsx = (ROOT_DIR / "frontend" / "src" / "components" / "ProbabilityDataTable.jsx").read_text(encoding="utf-8")
    assert "Edit / Sesuaikan" in prob_jsx
    assert "Normalisasi ke 100%" in prob_jsx
    assert "Reset ke Asli" in prob_jsx

    ext_jsx = (ROOT_DIR / "frontend" / "src" / "components" / "ExternalApiTab.jsx").read_text(encoding="utf-8")
    assert "Salin Kunci API" in ext_jsx
    assert "Salin Link API" in ext_jsx
    assert "Uji Link (Tab Baru)" in ext_jsx
    assert "IMPORTDATA" in ext_jsx

    env_ex = (ROOT_DIR / "deploy" / "env" / ".env.example").read_text(encoding="utf-8")
    assert "CEWS_EXTERNAL_API_KEY" in env_ex
    assert "CEWS_BACKUP_DAYS=2,12,22" in env_ex
    assert "CEWS_BACKUP_RETENTION_COUNT=36" in env_ex
