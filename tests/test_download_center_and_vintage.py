"""
Verification Suite — Pusat Unduh Data Excel Exports, Pre-Download Preview,
ECMWF Multi-Vintage Cascading Catalog, and Kecamatan ZOM Popup Enrichment.
"""

import asyncio
import io
import json
from pathlib import Path
import sys
from typing import Dict, Optional, Tuple

import openpyxl

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _asgi_get(
    app,
    path: str,
    query_string: str = "",
    headers: Optional[Dict[str, str]] = None,
) -> Tuple[int, Dict[str, str], bytes]:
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
        "client": ("127.0.0.1", 50002),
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


def _auth_headers() -> Dict[str, str]:
    from backend.auth import create_session_token

    token = create_session_token("admin")
    return {"Authorization": f"Bearer {token}"}


def _read_xlsx_rows(raw_bytes: bytes):
    wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), data_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    return ws.title, rows


# ==============================================================================
# 1. ZOM KECAMATAN LOOKUP & PETA FINAL POPUP ENRICHMENT (TASK 4)
# ==============================================================================
def test_zom_kecamatan_lookup_covers_80_kecamatan():
    from backend.zom_service import get_kecamatan_zom_lookup

    lookup = get_kecamatan_zom_lookup()
    assert len(lookup) >= 80
    assert "BINTAN_TOAPAYA" in lookup
    toapaya = lookup["BINTAN_TOAPAYA"]
    assert "KEPRI_03" in toapaya["zom_label"]
    assert len(toapaya["zom_codes"]) >= 1

    # Verify every kecamatan resolves to a non-empty ZOM label
    for kid, entry in lookup.items():
        assert entry["zom_label"], f"Empty zom_label for {kid}"


# ==============================================================================
# 2. RAINFALL EXCEL EXPORT — HARIAN, DASARIAN, BULANAN + EMPTY-FILTER 404
# ==============================================================================
def test_rainfall_excel_exports_non_empty_across_resolutions():
    from backend.main import app

    hdrs = _auth_headers()

    for res, qs in [
        ("HARIAN", "resolution=HARIAN&format=xlsx&start_date=2026-10-01&end_date=2026-10-15"),
        ("DASARIAN", "resolution=DASARIAN&format=xlsx&start_date=2026-09-01&end_date=2026-10-31"),
        ("BULANAN", "resolution=BULANAN&format=xlsx&start_date=2026-01-01&end_date=2026-10-31"),
    ]:
        st, rh, body = _asgi_get(app, "/api/v1/rainfall/download", qs, hdrs)
        assert st == 200, f"Rainfall {res} export failed with HTTP {st}: {body[:200]}"
        assert "spreadsheetml" in rh.get("content-type", "")
        _, rows = _read_xlsx_rows(body)
        assert len(rows) >= 2, f"Rainfall {res} workbook has no data rows"
        header = [str(c) for c in rows[0]]
        assert len(header) >= 4
        # Ensure at least one numeric rainfall value exists in data rows
        numeric_cells = sum(
            1
            for r in rows[1:]
            for v in r[1:]
            if isinstance(v, (int, float))
        )
        assert numeric_cells > 0, f"Rainfall {res} workbook has 0 numeric values"

    # Empty far-future window must fail gracefully with HTTP 404 (never silent empty Excel)
    st_empty, _, _ = _asgi_get(
        app,
        "/api/v1/rainfall/download",
        "resolution=HARIAN&format=xlsx&start_date=2099-01-01&end_date=2099-01-05",
        hdrs,
    )
    assert st_empty == 404


# ==============================================================================
# 3. SPI EXCEL EXPORT — NUMERIC VALUES PRESENT (NO 100% BLANK "—" BUG)
# ==============================================================================
def test_spi_excel_exports_contain_real_numeric_values():
    from backend.main import app

    hdrs = _auth_headers()
    st_avail, _, body_avail = _asgi_get(app, "/api/v1/export/availability", "", hdrs)
    assert st_avail == 200
    avail = json.loads(body_avail.decode("utf-8"))
    spi_avail = avail["spi"]

    tested_count = 0
    for pt, ts in [("DASARIAN", "30D"), ("DASARIAN", "90D"), ("DAILY", "30D"), ("BULANAN", "30D")]:
        meta = spi_avail.get(f"{pt}_{ts}") or {}
        if not meta.get("available"):
            continue
        tested_count += 1
        end_d = meta["max_date"]
        start_d = meta["min_date"] if pt == "BULANAN" else f"{end_d[:4]}-01-01"
        if start_d < meta["min_date"]:
            start_d = meta["min_date"]
        qs = f"period_type={pt}&timescale={ts}&format=xlsx&start_date={start_d}&end_date={end_d}"
        st, rh, body = _asgi_get(app, "/api/v1/spi/download", qs, hdrs)
        assert st == 200, f"SPI {pt} {ts} export failed: HTTP {st}"
        assert "spreadsheetml" in rh.get("content-type", "")
        _, rows = _read_xlsx_rows(body)
        assert len(rows) >= 2, f"SPI {pt} {ts} workbook has no data rows"
        numeric_cells = sum(
            1
            for r in rows[1:]
            for v in r[1:]
            if isinstance(v, (int, float))
        )
        assert numeric_cells > 0, f"SPI {pt} {ts} workbook had 0 numeric values (blank '—' regression!)"

    assert tested_count >= 2, "Expected at least 2 SPI datasets to be available and tested"


# ==============================================================================
# 4. ECMWF VINTAGE CATALOG, STRICT ISOLATION & MULTI-PERIOD EXCEL EXPORT
# ==============================================================================
def test_ecmwf_vintage_catalog_no_cross_leakage_and_excel_exports():
    from backend.data_service import get_probability_data
    from backend.main import app

    hdrs = _auth_headers()

    st_cat, _, body_cat = _asgi_get(app, "/api/v1/forecast/vintage-catalog", "data_type=ALL", hdrs)
    assert st_cat == 200
    cat = json.loads(body_cat.decode("utf-8"))
    prob_bul = cat["probability"]["BULANAN"]
    prob_das = cat["probability"]["DASARIAN"]
    det_bul = cat["deterministic"]["BULANAN"]

    assert len(prob_bul) >= 1
    assert len(prob_das) >= 1
    assert len(det_bul) >= 1

    # Verify ordering: issue_date DESC, target_periods ASC
    for group in (prob_bul, prob_das, det_bul):
        issue_dates = [v["issue_date"] for v in group]
        assert issue_dates == sorted(issue_dates, reverse=True)
        for v in group:
            tp_ids = [tp["period_id"] for tp in v["target_periods"]]
            assert tp_ids == sorted(tp_ids)

    # Strict zero cross-vintage leakage: requesting a non-existent issue_date must NOT fall back to another vintage
    first_pid = prob_bul[0]["target_periods"][0]["period_id"]
    mismatch = get_probability_data(period_id=first_pid, issue_date="1999-01-01", page_size=100)
    assert mismatch["meta"]["active_vintage_issue"] is None
    assert mismatch["meta"]["available_stations_count"] == 0
    assert all(
        r.get("prob_month_above300") is None
        and r.get("prob_month_above400") is None
        and r.get("prob_month_above500") is None
        for r in mismatch["data"]
    )
    st_mis_dl, _, _ = _asgi_get(
        app,
        "/api/v1/probability/download",
        f"period_id={first_pid}&resolution=BULANAN&issue_date=1999-01-01&format=xlsx",
        hdrs,
    )
    assert st_mis_dl == 404

    # Export ECMWF Probabilistik BULANAN with period_id=ALL for newest vintage
    latest_prob_v = prob_bul[0]
    st_pb, _, body_pb = _asgi_get(
        app,
        "/api/v1/probability/download",
        f"period_id=ALL&resolution=BULANAN&issue_date={latest_prob_v['issue_date']}&format=xlsx",
        hdrs,
    )
    assert st_pb == 200
    _, pb_rows = _read_xlsx_rows(body_pb)
    assert len(pb_rows) >= len(latest_prob_v["target_periods"]) * 10
    pb_nums = sum(1 for r in pb_rows[1:] for v in r if isinstance(v, (int, float)))
    assert pb_nums > 0

    # Export ECMWF Deterministik BULANAN with period_id=ALL for newest vintage
    latest_det_v = det_bul[0]
    st_db, _, body_db = _asgi_get(
        app,
        "/api/v1/forecast/deterministic/download",
        f"period_id=ALL&resolution=BULANAN&issue_date={latest_det_v['issue_date']}&format=xlsx",
        hdrs,
    )
    assert st_db == 200
    _, db_rows = _read_xlsx_rows(body_db)
    assert len(db_rows) >= len(latest_det_v["target_periods"]) * 10
    db_nums = sum(1 for r in db_rows[1:] for v in r if isinstance(v, (int, float)))
    assert db_nums > 0


# ==============================================================================
# 5. PRE-DOWNLOAD PREVIEW ENDPOINT & FRONTEND CASCADING CONTRACTS
# ==============================================================================
def test_export_preview_endpoint_and_frontend_contracts():
    from backend.main import app

    hdrs = _auth_headers()

    # Valid rainfall preview -> ready=True, row_count > 0
    st_ok, _, body_ok = _asgi_get(
        app,
        "/api/v1/export/preview",
        "dataset=RAINFALL&resolution=DASARIAN&start_date=2026-09-01&end_date=2026-10-31",
        hdrs,
    )
    assert st_ok == 200
    ok_data = json.loads(body_ok.decode("utf-8"))
    assert ok_data["ready"] is True
    assert ok_data["row_count"] > 0
    assert ok_data["station_count"] > 0

    # Empty far-future preview -> ready=False, row_count == 0
    st_empty, _, body_empty = _asgi_get(
        app,
        "/api/v1/export/preview",
        "dataset=RAINFALL&resolution=HARIAN&start_date=2099-01-01&end_date=2099-01-05",
        hdrs,
    )
    assert st_empty == 200
    empty_data = json.loads(body_empty.decode("utf-8"))
    assert empty_data["ready"] is False
    assert empty_data["row_count"] == 0

    # Frontend contracts
    dl_src = (ROOT / "frontend" / "src" / "components" / "DataDownloadModal.jsx").read_text(encoding="utf-8")
    assert "API_ENDPOINTS.EXPORT_PREVIEW" in dl_src
    assert "Siap unduh:" in dl_src
    assert "1. Periode Vintage (Rilis)" in dl_src
    assert "2. Periode Target (Sesuai Vintage)" in dl_src
    assert "Semua Periode Target di Vintage Ini" in dl_src
    assert "rainfallResolution" in dl_src
    assert "BULANAN" in dl_src

    prob_src = (ROOT / "frontend" / "src" / "components" / "ProbabilityDataTable.jsx").read_text(encoding="utf-8")
    assert "Periode Vintage (Rilis)" in prob_src
    assert "vintage_catalog" in prob_src
    assert prob_src.index('id="prob-vintage-select"') < prob_src.index('id="prob-period-select"')

    det_src = (ROOT / "frontend" / "src" / "components" / "DeterministicForecastTable.jsx").read_text(encoding="utf-8")
    assert "Periode Vintage (Rilis)" in det_src
    assert "vintage_catalog" in det_src
    assert det_src.index('id="det-vintage-select"') < det_src.index('id="det-period-select"')
