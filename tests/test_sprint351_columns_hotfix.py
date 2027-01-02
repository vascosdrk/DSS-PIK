"""
Sprint 3.5.1 (Hotfix) Regression Suite — /api/v1/rainfall/columns ASGI HTTP Contract,
ZoneInfo Fallback Hardening, & DailyRainfallTable Empty-Column Guard.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal
import json
from pathlib import Path
import sys
import types

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.auth import create_session_token
import backend.data_service as data_service
import backend.main as main_mod


async def _asgi_get(app, path: str, cookie_header: str = "") -> tuple[int, dict]:
    """Execute a genuine full-stack ASGI HTTP GET against the FastAPI app (router + middleware + response_model)."""
    headers = [(b"host", b"testserver")]
    if cookie_header:
        headers.append((b"cookie", cookie_header.encode("utf-8")))

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": headers,
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    }

    status_code = 500
    body_chunks: list[bytes] = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        nonlocal status_code
        if message["type"] == "http.response.start":
            status_code = int(message["status"])
        elif message["type"] == "http.response.body":
            body_chunks.append(message.get("body", b""))

    await app(scope, receive, send)
    raw = b"".join(body_chunks).decode("utf-8")
    return status_code, json.loads(raw) if raw else {}


def test_rainfall_columns_route_binding_and_asgi_http_cold_and_cached():
    # 1. Verify route binding directly on app.routes (catches misplaced decorator regressions)
    matched = [
        r
        for r in main_mod.app.routes
        if getattr(r, "path", None) == "/api/v1/rainfall/columns"
    ]
    assert len(matched) == 1
    assert matched[0].endpoint is main_mod.get_rainfall_columns

    # 2. Authenticate via genuine signed session cookie
    token = create_session_token("klimatkepri")
    cookie_hdr = f"dss_pik_session={token}"

    # 3. Cold call (clear columns cache first) -> HTTP 200 + all 57 master stations + 2027+ years
    main_mod._HARIAN_COLUMNS_CACHE = None
    status_cold, data_cold = asyncio.run(_asgi_get(main_mod.app, "/api/v1/rainfall/columns", cookie_hdr))
    assert status_cold == 200
    assert data_cold["date_columns"] == ["Tahun", "Bulan", "Tanggal", "Dasarian"]
    station_cols = data_cold["station_columns"]
    assert isinstance(station_cols, list) and len(station_cols) >= 57
    master_57_cols = [c for c in station_cols if c.get("in_master_57") is True]
    assert len(master_57_cols) == 57
    assert len({c["region"] for c in master_57_cols if c.get("region")}) >= 5
    avail_years = data_cold["available_years"]
    assert isinstance(avail_years, list) and len(avail_years) >= 40
    assert avail_years == sorted(avail_years, reverse=True)
    assert data_cold["current_year_wib"] >= 2027
    assert data_cold["current_year_wib"] in avail_years

    # 4. Warm cached call -> identical HTTP 200 contract
    status_warm, data_warm = asyncio.run(_asgi_get(main_mod.app, "/api/v1/rainfall/columns", cookie_hdr))
    assert status_warm == 200
    assert len(data_warm["station_columns"]) == len(station_cols)
    assert data_warm["available_years"] == avail_years
    assert data_warm["current_year_wib"] == data_cold["current_year_wib"]


def test_wib_zoneinfo_fallback_and_safe_year_parsing(monkeypatch):
    # Simulate slim Docker container missing tzdata (ZoneInfo raises KeyError/ZoneInfoNotFoundError)
    fake_zoneinfo = types.ModuleType("zoneinfo")

    def _boom(_tz):
        raise RuntimeError("No time zone found with key Asia/Jakarta")

    fake_zoneinfo.ZoneInfo = _boom
    monkeypatch.setitem(sys.modules, "zoneinfo", fake_zoneinfo)

    y_main = main_mod._get_current_year_wib()
    y_ds = data_service._get_current_year_wib()
    assert y_main >= 2027
    assert y_ds >= 2027

    # Safe year parser handles None, Decimal, strings, and invalid inputs without crashing
    assert main_mod._safe_parse_year_int(None) is None
    assert main_mod._safe_parse_year_int(Decimal("2026")) == 2026
    assert main_mod._safe_parse_year_int(" 2027 ") == 2027
    assert main_mod._safe_parse_year_int("bad") is None
    assert main_mod._safe_parse_year_int(999) is None


def test_daily_rainfall_table_frontend_error_recovery_and_empty_column_guard():
    jsx = (ROOT / "frontend" / "src" / "components" / "DailyRainfallTable.jsx").read_text(encoding="utf-8")
    assert "columnsError" in jsx
    assert "tableError" in jsx
    assert "fetchColumnsData" in jsx
    assert "handleRetryAll" in jsx
    assert "columnsData.length === 0" in jsx
    assert "ds-btn-primary" in jsx
    assert "Coba Muat Ulang" in jsx
