"""
Verification Suite — Direct-Save AMAN & Official BMKG Bulletin Status Table (.docx)
Covers:
  - TASK 1A: POST /api/v1/generator-output/save with hazard_type='AMAN' and generation_id=None,
             historical-map/{period_id} returning AMAN cleanly, archive JPG download 404 handling,
             generate-json AMAN handling, and /api/v1/publications/sih3/latest.json non-regression.
  - TASK 2:  POST /api/v1/generator-output/generate-table returning valid .docx (inspected via python-docx)
             with exact 3-column colored header (Waspada #FFFF00, Siaga #FFA500, Awas #FF0000),
             numbered canonical Kab./Kota + Kecamatan lists, cleanly blank empty cells, and AMAN handling.
"""

import asyncio
import io
import json
from pathlib import Path
import sys
from typing import Any, Dict, Optional, Tuple

from docx import Document
from docx.oxml.ns import qn

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _asgi_request(
    app,
    method: str,
    path: str,
    query_string: str = "",
    headers: Optional[Dict[str, str]] = None,
    json_body: Optional[Dict[str, Any]] = None,
) -> Tuple[int, Dict[str, str], bytes]:
    body_bytes = json.dumps(json_body).encode("utf-8") if json_body is not None else b""
    hdr_map = dict(headers or {})
    if json_body is not None:
        hdr_map.setdefault("Content-Type", "application/json")
        hdr_map["Content-Length"] = str(len(body_bytes))

    raw_headers = [
        (k.lower().encode("latin-1"), v.encode("latin-1"))
        for k, v in hdr_map.items()
    ]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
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
            return {"type": "http.request", "body": body_bytes, "more_body": False}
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


def _get_cell_fill_hex(cell) -> Optional[str]:
    tcPr = cell._tc.tcPr
    if tcPr is None:
        return None
    shd = tcPr.find(qn("w:shd"))
    if shd is None:
        return None
    val = shd.get(qn("w:fill"))
    return str(val).upper() if val else None


def test_direct_aman_save_and_historical_map_and_sih3_compatibility():
    from backend.auth import create_session_token
    from backend.database import get_db
    from backend.forecaster_persistence_service import ensure_forecaster_archive_table
    from backend.main import app

    ensure_forecaster_archive_table()
    test_pid = "2096-12-das1"
    token = create_session_token("admin")
    hdrs = {"Authorization": f"Bearer {token}"}

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM cews_forecaster_warning_snapshots WHERE period_id = %s", (test_pid,))
        conn.commit()

    try:
        # 1. Direct save AMAN with generation_id = None (no JPG map required)
        st_save, _, body_save = _asgi_request(
            app,
            "POST",
            "/api/v1/generator-output/save",
            headers=hdrs,
            json_body={
                "generation_id": None,
                "hazard_type": "AMAN",
                "period_id": test_pid,
                "period_title": "Dasarian I Desember 2096",
                "final_narrative": "Seluruh 80 kecamatan Kepri aman.",
            },
        )
        assert st_save == 200, body_save.decode("utf-8", errors="ignore")
        save_data = json.loads(body_save.decode("utf-8"))
        assert save_data["success"] is True
        snap = save_data["snapshot"]
        assert snap["hazard_type"] == "AMAN"
        assert snap["snapshot_status"] == "FINAL"
        assert snap["jpg_file_path"] is None
        assert snap["jpg_available"] is False
        assert snap["jpg_download_url"] is None
        archive_id = snap["id"]

        # 2. Historical map endpoint returns all 80 kecamatans as AMAN cleanly
        st_hist, _, body_hist = _asgi_request(
            app,
            "GET",
            f"/api/v1/generator-output/historical-map/{test_pid}",
            query_string="hazard_type=AUTO",
            headers=hdrs,
        )
        assert st_hist == 200
        hist = json.loads(body_hist.decode("utf-8"))
        assert hist["has_saved_maps"] is True
        assert hist["latest_hazard"] == "AMAN"
        assert hist["hazard_type"] == "AMAN"
        assert "AMAN" in hist["available_hazards"]
        feats = hist["geojson"]["features"]
        assert len(feats) == 80
        assert all(f["properties"]["warning_level"] == "AMAN" for f in feats)
        assert all(f["properties"]["fillColor"] == "#33FF00" for f in feats)
        assert all(f["properties"]["hazard_type"] == "AMAN" for f in feats)
        assert len(hist["kecamatan_list"]) == 80
        assert all(k["warning_level"] == "AMAN" for k in hist["kecamatan_list"])

        # 3. Archive JPG download returns graceful 404 (not 500) since AMAN has no JPG
        st_dl, _, _ = _asgi_request(
            app,
            "GET",
            f"/api/v1/generator-output/archives/{archive_id}/download/jpg",
            headers=hdrs,
        )
        assert st_dl == 404

        # 4. Generate JSON with hazard_type='AMAN' succeeds cleanly
        st_json, _, body_json = _asgi_request(
            app,
            "POST",
            "/api/v1/generator-output/generate-json",
            headers=hdrs,
            json_body={
                "period_id": test_pid,
                "hazard_type": "AMAN",
                "period_title": "Dasarian I Desember 2096",
            },
        )
        assert st_json == 200
        jdata = json.loads(body_json.decode("utf-8"))
        assert jdata["hazard_type"] == "AMAN"
        assert jdata["total_kecamatan"] == 80

        # 5. Public SIH3 latest.json endpoint remains healthy (200 or 404 if unpublished, never 500)
        st_sih3, _, _ = _asgi_request(app, "GET", "/api/v1/publications/sih3/latest.json")
        assert st_sih3 in (200, 404)
    finally:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM cews_forecaster_warning_snapshots WHERE period_id = %s", (test_pid,))
            conn.commit()


def test_bulletin_table_docx_generation_pdcht_pdkm_and_aman():
    from backend.auth import create_session_token
    from backend.main import app

    token = create_session_token("admin")
    hdrs = {"Authorization": f"Bearer {token}"}

    sample_decisions = {
        "BINTAN_GUNUNG_KIJANG": {
            "warning_type": "PDCHT",
            "classification": "WASPADA",
            "kecamatan_name": "Gunung Kijang",
            "kabkot": "KABUPATEN BINTAN",
        },
        "BINTAN_BINTAN_TIMUR": {
            "warning_type": "PDCHT",
            "classification": "WASPADA",
            "kecamatan_name": "Bintan Timur",
            "kabkot": "BINTAN",
        },
        "TANJUNGPINANG_BUKIT_BESTARI": {
            "warning_type": "PDCHT",
            "classification": "WASPADA",
            "kecamatan_name": "Bukit Bestari",
            "kabkot": "KOTA TANJUNGPINANG",
        },
        "NATUNA_BUNGURAN_TIMUR": {
            "warning_type": "PDCHT",
            "classification": "SIAGA",
            "kecamatan_name": "Bunguran Timur",
            "kabkot": "NATUNA",
        },
        "BATAM_SEKUPANG": {
            "warning_type": None,
            "classification": "AMAN",
            "kecamatan_name": "Sekupang",
            "kabkot": "KOTA BATAM",
        },
    }

    # 1. PDCHT .docx export
    st_docx, resp_hdrs, body_docx = _asgi_request(
        app,
        "POST",
        "/api/v1/generator-output/generate-table",
        headers=hdrs,
        json_body={
            "period_id": "2026-11-das2",
            "hazard_type": "PDCHT",
            "period_title": "Dasarian II November 2026",
            "kecamatan_decisions": sample_decisions,
            "response_format": "docx",
        },
    )
    assert st_docx == 200
    assert (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        in resp_hdrs.get("content-type", "")
    )
    assert "Tabel_Status_PDCHT_2026-11-das2.docx" in resp_hdrs.get("content-disposition", "")

    doc = Document(io.BytesIO(body_docx))
    para_texts = [p.text for p in doc.paragraphs if p.text.strip()]
    assert para_texts[0] == "Peringatan Dini Curah Hujan Tinggi Dasarian II November 2026 (tanggal 11 s.d 20)"
    assert "Waspada, Siaga, dan Awas" in para_texts[1]
    assert para_texts[2] == "Tabel Status Peringatan Dini Curah Hujan Tinggi"

    assert len(doc.tables) == 1
    tbl = doc.tables[0]
    assert len(tbl.rows) == 2
    assert len(tbl.columns) == 3

    # Header row labels and exact BMKG fill colors
    assert [c.text.strip() for c in tbl.rows[0].cells] == ["Waspada", "Siaga", "Awas"]
    assert _get_cell_fill_hex(tbl.rows[0].cells[0]) == "FFFF00"
    assert _get_cell_fill_hex(tbl.rows[0].cells[1]) == "FFA500"
    assert _get_cell_fill_hex(tbl.rows[0].cells[2]) == "FF0000"

    # Body row numbered Kab./Kota + Kecamatan groupings & cleanly blank Awas cell
    waspada_lines = [p.text for p in tbl.rows[1].cells[0].paragraphs if p.text.strip()]
    assert waspada_lines == [
        "1. Kab. Bintan (Bintan Timur, Gunung Kijang)",
        "2. Kota Tanjungpinang (Bukit Bestari)",
    ]
    siaga_lines = [p.text for p in tbl.rows[1].cells[1].paragraphs if p.text.strip()]
    assert siaga_lines == ["1. Kab. Natuna (Bunguran Timur)"]
    assert tbl.rows[1].cells[2].text.strip() == ""

    # 2. JSON preview format returns identical grouped data + Word HTML snippet
    st_prev, _, body_prev = _asgi_request(
        app,
        "POST",
        "/api/v1/generator-output/generate-table",
        headers=hdrs,
        json_body={
            "period_id": "2026-11-das2",
            "hazard_type": "PDCHT",
            "period_title": "Dasarian II November 2026",
            "kecamatan_decisions": sample_decisions,
            "response_format": "json",
        },
    )
    assert st_prev == 200
    prev = json.loads(body_prev.decode("utf-8"))
    assert prev["counts"] == {"WASPADA": 3, "SIAGA": 1, "AWAS": 0}
    assert prev["columns"]["WASPADA"] == waspada_lines
    assert "#FFFF00" in prev["html_table"]
    assert "#FFA500" in prev["html_table"]
    assert "#FF0000" in prev["html_table"]

    # 3. AMAN .docx export
    st_aman, _, body_aman = _asgi_request(
        app,
        "POST",
        "/api/v1/generator-output/generate-table",
        headers=hdrs,
        json_body={
            "period_id": "2026-12-das1",
            "hazard_type": "AMAN",
            "period_title": "Dasarian I Desember 2026",
            "kecamatan_decisions": {},
            "response_format": "docx",
        },
    )
    assert st_aman == 200
    doc_aman = Document(io.BytesIO(body_aman))
    aman_paras = [p.text for p in doc_aman.paragraphs if p.text.strip()]
    assert aman_paras[0] == "Status Peringatan Dini Iklim Dasarian I Desember 2026 (tanggal 1 s.d 10)"
    assert "seluruh 80 kecamatan di Provinsi Kepulauan Riau berstatus AMAN" in aman_paras[1]
    assert all(c.text.strip() == "" for c in doc_aman.tables[0].rows[1].cells)
