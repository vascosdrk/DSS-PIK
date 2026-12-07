"""
Targeted Verification Suite — 5 Isolated Audit Fixes
Covers:
- TASK 1: SPI 90D aligned as authoritative PDKM indicator in config & UI (30D decoupled cleanly)
- TASK 2: WIB timezone double-shift fixed in format_wib_iso()
- TASK 3: Canonical 5-station ARG_STATION_IDS standardized in backend/config.py
- TASK 4: SPI Bulanan 30d/90d UI labels & HTTP 200 NOT_GENERATED graceful empty state
- TASK 5: Isolated security (/api/v1/maps/download/* auth guard) & hardcode cleanup
"""

import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
from typing import Dict, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _asgi_get(
    app,
    path: str,
    query_string: str = "",
    headers: Optional[Dict[str, str]] = None,
) -> Tuple[int, Dict[str, str], bytes]:
    """Dependency-free ASGI GET helper exercising FastAPI middleware & routing."""
    raw_headers = [
        (k.lower().encode("latin-1"), v.encode("latin-1"))
        for k, v in (headers or {}).items()
    ]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": query_string.encode("ascii"),
        "root_path": "",
        "headers": raw_headers,
        "client": ("127.0.0.1", 50000),
        "server": ("testserver", 80),
    }

    status_code = 0
    resp_headers: Dict[str, str] = {}
    body_chunks = []
    done_event = asyncio.Event()
    sent_request = False

    async def receive():
        nonlocal sent_request
        if not sent_request:
            sent_request = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await done_event.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        nonlocal status_code
        if message["type"] == "http.response.start":
            status_code = int(message["status"])
            for k, v in message.get("headers", []):
                resp_headers[k.decode("latin-1").lower()] = v.decode("latin-1")
        elif message["type"] == "http.response.body":
            body_chunks.append(message.get("body", b""))
            if not message.get("more_body", False):
                done_event.set()

    asyncio.run(app(scope, receive, send))
    return status_code, resp_headers, b"".join(body_chunks)


# ==============================================================================
# TASK 1 — SPI 90D AUTHORITATIVE ALIGNMENT (CONFIG / UI)
# ==============================================================================
def test_task1_spi_authoritative_points_to_90d_and_30d_decoupled():
    from config.paths import (
        PATH_SPI_30D,
        PATH_SPI_AUTHORITATIVE,
        PATH_SPI_PARQUET_DASARIAN_30D,
        PATH_SPI_PARQUET_DASARIAN_90D,
    )

    assert PATH_SPI_AUTHORITATIVE == PATH_SPI_PARQUET_DASARIAN_90D
    assert PATH_SPI_AUTHORITATIVE.name == "SPI_all_90d.parquet"
    assert PATH_SPI_30D == PATH_SPI_PARQUET_DASARIAN_30D
    assert PATH_SPI_30D.name == "SPI_all_30d.parquet"
    assert PATH_SPI_AUTHORITATIVE != PATH_SPI_30D

    # Verify backend 30D loaders use PATH_SPI_PARQUET_DASARIAN_30D (not PATH_SPI_AUTHORITATIVE)
    period_src = (ROOT / "backend" / "period_service.py").read_text(encoding="utf-8")
    main_src = (ROOT / "backend" / "main.py").read_text(encoding="utf-8")
    assert "PATH_SPI_PARQUET_DASARIAN_30D" in period_src
    assert "PATH_SPI_PARQUET_DASARIAN_30D" in main_src

    # Verify frontend UI copy aligns SPI 90D as authoritative PDKM indicator
    spi_table = (ROOT / "frontend" / "src" / "components" / "SpiDataTable.jsx").read_text(encoding="utf-8")
    kamus = (ROOT / "frontend" / "src" / "components" / "KamusPage.jsx").read_text(encoding="utf-8")
    hth = (ROOT / "frontend" / "src" / "components" / "HthTable.jsx").read_text(encoding="utf-8")
    trend = (ROOT / "frontend" / "src" / "components" / "StationSpiTrendChart.jsx").read_text(encoding="utf-8")

    assert "SPI Dasarian 90d" in spi_table
    assert "SPI Dasarian 90D" in kamus
    assert "SPI 90D Dasarian (Acuan Otoritatif)" in kamus
    assert "SPI Dasarian 90D sebagai acuan otoritatif PDKM" in kamus
    assert "SPI Dasarian 90D" in hth
    assert "SPI Dasarian 90D (Acuan Utama PDKM)" in trend
    assert "SPI Dasarian 30D (Pendamping)" in trend


# ==============================================================================
# TASK 2 — WIB TIMEZONE DOUBLE-SHIFT FIX IN format_wib_iso()
# ==============================================================================
def test_task2_format_wib_iso_no_double_shift():
    from backend.main import WIB, format_wib_iso

    assert WIB == timezone(timedelta(hours=7))

    # 1. None -> None
    assert format_wib_iso(None) is None

    # 2. String -> preserved as-is
    raw_str = "2026-12-07T09:15:00+07:00"
    assert format_wib_iso(raw_str) == raw_str

    # 3. Naive datetime (already WIB from MariaDB) -> attaches +07:00 WITHOUT adding +7h
    naive_dt = datetime(2026, 12, 7, 9, 30, 0)
    assert format_wib_iso(naive_dt) == "2026-12-07T09:30:00+07:00"

    # 4. UTC-aware datetime -> converted cleanly to WIB (+7h)
    utc_dt = datetime(2026, 12, 7, 2, 30, 0, tzinfo=timezone.utc)
    assert format_wib_iso(utc_dt) == "2026-12-07T09:30:00+07:00"

    # 5. WIB-aware datetime -> preserved without shifting
    wib_dt = datetime(2026, 12, 7, 9, 30, 0, tzinfo=WIB)
    assert format_wib_iso(wib_dt) == "2026-12-07T09:30:00+07:00"


# ==============================================================================
# TASK 3 — CANONICAL 5-STATION ARG_STATION_IDS STANDARDIZATION
# ==============================================================================
def test_task3_arg_station_ids_canonical_5_stations():
    from backend.config import ARG_STATION_IDS as CONFIG_ARG
    from backend.main import ARG_STATION_IDS as MAIN_ARG
    from backend.spi_calculation_service import ARG_STATION_IDS as SPI_CALC_ARG

    expected = frozenset({
        "21010603B",
        "21010802B",
        "21020402B",
        "21040101B",
        "21710501B",
    })

    assert isinstance(CONFIG_ARG, frozenset)
    assert CONFIG_ARG == expected
    assert len(CONFIG_ARG) == 5

    # Single source of truth imported across backend modules
    assert MAIN_ARG is CONFIG_ARG
    assert SPI_CALC_ARG is CONFIG_ARG

    # Extraneous 3 station IDs strictly removed from ARG classification
    for non_arg_id in ("21020202B", "21030403B", "21050201B"):
        assert non_arg_id not in CONFIG_ARG
        assert non_arg_id not in SPI_CALC_ARG


# ==============================================================================
# TASK 4 — SPI BULANAN 30d/90d UI LABELS & GRACEFUL NOT_GENERATED EMPTY STATE
# ==============================================================================
def test_task4_spi_bulanan_ui_labels_and_not_generated_empty_state(monkeypatch):
    from backend import data_service
    from backend.auth import create_session_token
    from backend.main import app
    from backend.schemas import SpiTableResponse

    # 1. UI labels standardized to 30d/90d while preserving backend params (1M/3M & 30/90)
    spi_table = (ROOT / "frontend" / "src" / "components" / "SpiDataTable.jsx").read_text(encoding="utf-8")
    spi_modal = (ROOT / "frontend" / "src" / "components" / "SpiGeneratorModal.jsx").read_text(encoding="utf-8")

    assert "30 Hari (30d)" in spi_table
    assert "90 Hari (90d)" in spi_table
    assert "NOT_GENERATED" in spi_table
    assert "SPI Bulanan 30 Hari (30d)" in spi_modal
    assert "SPI Bulanan 90 Hari (90d)" in spi_modal

    # 2. Simulate missing SPI_monthly_90d.parquet -> HTTP 200 graceful NOT_GENERATED payload
    orig_get_cached = data_service.get_cached_spi_df

    def _mock_get_cached(period_type: str, timescale: str):
        if "BULAN" in period_type.upper() and timescale.upper() in ("3M", "90", "90D"):
            raise FileNotFoundError("Dataset SPI belum tersedia: SPI_monthly_90d.parquet")
        return orig_get_cached(period_type, timescale)

    monkeypatch.setattr(data_service, "get_cached_spi_df", _mock_get_cached)

    # Direct service call + Pydantic validation
    res = data_service.get_spi_data(period_type="BULANAN", timescale="3M")
    parsed = SpiTableResponse(**res)
    assert parsed.status == "NOT_GENERATED"
    assert parsed.message == "Data SPI Bulanan 90d belum digenerate. Silakan jalankan SPI Generator."
    assert parsed.data == []
    assert parsed.meta.total_records == 0
    assert parsed.meta.status == "NOT_GENERATED"
    assert parsed.meta.message == parsed.message

    # End-to-end FastAPI ASGI route check (HTTP 200, NOT 404/500)
    token = create_session_token("admin")
    status_code, _, raw_body = _asgi_get(
        app,
        "/api/v1/spi/data",
        query_string="period_type=BULANAN&timescale=3M",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert status_code == 200
    body = json.loads(raw_body.decode("utf-8"))
    assert body["status"] == "NOT_GENERATED"
    assert body["data"] == []
    assert body["meta"]["total_records"] == 0
    assert body["message"] == "Data SPI Bulanan 90d belum digenerate. Silakan jalankan SPI Generator."

    # Non-missing SPI series (DASARIAN 30D) continues returning normal rows
    status_ok, _, ok_raw = _asgi_get(
        app,
        "/api/v1/spi/data",
        query_string="period_type=DASARIAN&timescale=30D&page=1&page_size=5",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert status_ok == 200
    ok_body = json.loads(ok_raw.decode("utf-8"))
    assert ok_body["meta"]["total_records"] > 0
    assert len(ok_body["data"]) > 0


# ==============================================================================
# TASK 5 — ISOLATED SECURITY (/api/v1/maps/download/*) & HARDCODE CLEANUP
# ==============================================================================
def test_task5_maps_download_requires_auth_and_public_exemptions_preserved():
    from backend.main import app

    # 1. Legacy /api/v1/maps/download/* MUST reject unauthenticated requests with 401
    status_maps, _, _ = _asgi_get(app, "/api/v1/maps/download/test.jpg")
    assert status_maps == 401

    # 2. Public SIH3 feed exemption MUST remain intact (NOT 401)
    status_sih3, _, _ = _asgi_get(app, "/api/v1/publications/sih3/latest.json")
    assert status_sih3 != 401

    # 3. Public GeoJSON layers exemption MUST remain intact (NOT 401)
    status_geo, _, _ = _asgi_get(app, "/api/v1/geo/layers/kabkot")
    assert status_geo != 401


def test_task5_hardcoded_unverified_dates_and_rainfall_count_removed():
    main_src = (ROOT / "backend" / "main.py").read_text(encoding="utf-8")
    assert "is_unverified_date" not in main_src
    assert '("2026-09-21", "2026-10-01")' not in main_src

    rf_table = (ROOT / "frontend" / "src" / "components" / "DailyRainfallTable.jsx").read_text(encoding="utf-8")
    assert "16.720 Hari (1981" not in rf_table
    assert "meta?.total_records" in rf_table
    assert "toLocaleString('id-ID')" in rf_table
