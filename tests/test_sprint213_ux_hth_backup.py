"""
Sprint 2.13 Regression & Feature Tests:
1. HTH Per-Pulau uncolored neighboring island outlines & inset preservation
2. Automated Backup Service (logical DB dump, canonical assets, manifest/SHA-256,
   strict path-traversal rejection, retention pruning, authenticated API endpoints)
3. Static UI hygiene checks (GIS stale preview & clean extreme label, Data SPI
   responsive overflow containment, Kartu Hujan >150 mm confirmation guard,
   Cadangan Data (Backup) UI integration without developer jargon)
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import re
import time
import zipfile
from pathlib import Path

import numpy as np
import pytest
from fastapi import HTTPException
from PIL import Image

from backend import backup_service
from backend.auth import get_current_user
from backend.gis_map_renderer import (
    _cached_kecamatan_geoms,
    _get_neighbor_context_geoms,
    render_layout_pulau_jpg,
)
from backend.gis_raster_engine import LandMaskGrid, RasterProduct
from backend.main import (
    app,
    create_system_backup_endpoint,
    download_system_backup_endpoint,
    get_system_backups_endpoint,
)

ROOT_DIR = Path(__file__).resolve().parent.parent


# ==============================================================================
# 1. HTH PER-PULAU NEIGHBORING ISLAND OUTLINES
# ==============================================================================
def test_hth_pulau_neighbor_context_geoms_intersect_key_panels():
    geoms = _cached_kecamatan_geoms()
    assert len(geoms) >= 70

    # Panel 1: Karimun viewport should include Batam neighbor polygons (uncolored context)
    karimun_neighbors = _get_neighbor_context_geoms(
        geoms, ("KARIMUN",), (103.24, 104.14), (0.46, 1.19)
    )
    karimun_neighbor_kabs = {g["kabkot"] for g in karimun_neighbors}
    assert "BATAM" in karimun_neighbor_kabs
    assert "KARIMUN" not in karimun_neighbor_kabs

    # Panel 2: Batam viewport should include Karimun and Bintan neighbor polygons
    batam_neighbors = _get_neighbor_context_geoms(
        geoms, ("BATAM",), (103.64, 104.38), (0.58, 1.195)
    )
    batam_neighbor_kabs = {g["kabkot"] for g in batam_neighbors}
    assert "KARIMUN" in batam_neighbor_kabs
    assert "BINTAN" in batam_neighbor_kabs
    assert "BATAM" not in batam_neighbor_kabs

    # Panel 3: Bintan viewport should include Batam neighbor polygons
    bintan_neighbors = _get_neighbor_context_geoms(
        geoms, ("BINTAN", "TANJUNGPINANG"), (104.19, 105.08), (0.62, 1.33)
    )
    bintan_neighbor_kabs = {g["kabkot"] for g in bintan_neighbors}
    assert "BATAM" in bintan_neighbor_kabs
    assert "BINTAN" not in bintan_neighbor_kabs
    assert "TANJUNGPINANG" not in bintan_neighbor_kabs


def test_hth_pulau_renders_valid_jpg_with_neighboring_outlines():
    grid = LandMaskGrid(
        domain="KEPRI",
        cell_size=0.1,
        minx=103.0,
        miny=-1.0,
        maxx=109.5,
        maxy=5.0,
        nrows=60,
        ncols=65,
        mask=np.ones((60, 65), dtype=bool),
        land_rows=np.array([0], dtype=np.int32),
        land_cols=np.array([0], dtype=np.int32),
        land_lons=np.array([104.5], dtype=np.float64),
        land_lats=np.array([1.0], dtype=np.float64),
    )
    sample_points = [
        {"station_id": "21020101A", "lon": 103.42, "lat": 1.02, "hth_class": 2},
        {"station_id": "21710101A", "lon": 104.02, "lat": 1.11, "hth_class": 3},  # Batam dot visible in Karimun & Batam panels
        {"station_id": "21010401A", "lon": 104.52, "lat": 0.92, "hth_class": 7},  # Bintan dot
        {"station_id": "21010901A", "lon": 107.56, "lat": 1.00, "hth_class": 1},  # Tambelan dot
        {"station_id": "21030601A", "lon": 109.02, "lat": 2.52, "hth_class": 4},  # Serasan dot
    ]
    product = RasterProduct(
        classified=np.zeros((60, 65), dtype=np.uint8),
        grid=grid,
        map_family="HTH_DASARIAN",
        layer="HTH",
        mode="MONITORING",
        title="MONITORING HTH",
        subtitle="Update : 20 September 2026",
        period_label="DASARIAN II SEPTEMBER 2026",
        tif_filename="MONITORING_HTH_KEPRI_2026_09_DAS2.tif",
        base_filename="MONITORING_HTH_KEPRI_2026_09_DAS2",
        n_stations_used=len(sample_points),
        station_points=sample_points,
        metadata={"update_label": "Update 20 September 2026"},
    )

    jpg_bytes = render_layout_pulau_jpg(product, dpi=100)
    assert len(jpg_bytes) > 30_000
    im = Image.open(io.BytesIO(jpg_bytes))
    assert im.format == "JPEG"
    assert im.size[0] >= 700 and im.size[1] >= 1000


# ==============================================================================
# 2. AUTOMATED BACKUP SERVICE & ENDPOINTS
# ==============================================================================
class _FakeCursor:
    def __init__(self, tables: dict):
        self._tables = tables
        self._rows = []
        self.description = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql: str):
        s = sql.strip()
        if s.upper().startswith("SHOW FULL TABLES"):
            self._rows = [{"Tables_in_cews": t, "Table_type": "BASE TABLE"} for t in self._tables]
            self.description = [("Tables_in_cews",), ("Table_type",)]
        elif s.upper().startswith("SHOW CREATE TABLE"):
            m = re.search(r"`([^`]+)`", s)
            tname = m.group(1) if m else "unknown"
            self._rows = [{"Table": tname, "Create Table": f"CREATE TABLE `{tname}` (id INT PRIMARY KEY)"}]
            self.description = [("Table",), ("Create Table",)]
        elif s.upper().startswith("SELECT * FROM"):
            m = re.search(r"`([^`]+)`", s)
            tname = m.group(1) if m else ""
            rows = list(self._tables.get(tname, []))
            self._rows = rows
            self.description = [(k,) for k in (rows[0].keys() if rows else [])]
        else:
            self._rows = []

    def fetchall(self):
        out = list(self._rows)
        self._rows = []
        return out

    def fetchone(self):
        return self._rows.pop(0) if self._rows else None

    def fetchmany(self, n: int):
        chunk = self._rows[:n]
        self._rows = self._rows[n:]
        return chunk


class _FakeConn:
    def __init__(self, tables: dict):
        self._tables = tables

    def cursor(self):
        return _FakeCursor(self._tables)


@contextlib.contextmanager
def _fake_db_factory():
    sample_tables = {
        "stations": [
            {"station_id": "21010401A", "station_name": "Stamet RHF Tanjungpinang", "kabupaten": "Kota Tanjungpinang"},
        ],
        "cews_rainfall_daily": [
            {"station_id": "21010401A", "observation_date": "2026-12-10", "rainfall_mm": 12.5},
        ],
    }
    yield _FakeConn(sample_tables)


def test_backup_service_creates_valid_zip_manifest_and_prunes_retention(tmp_path):
    # Create synthetic project asset subset alongside real repo assets
    res = backup_service.create_backup(
        backup_type="MANUAL",
        created_by="TEST_OPERATOR",
        backup_dir=tmp_path,
        project_root=ROOT_DIR,
        db_context_factory=_fake_db_factory,
    )

    fname = res["filename"]
    assert backup_service.BACKUP_FILENAME_RE.match(fname)
    zip_path = tmp_path / fname
    assert zip_path.is_file()
    assert res["database_status"] == "OK"
    assert res["table_count"] == 2
    assert res["total_db_rows"] == 2

    with zipfile.ZipFile(zip_path, "r") as zf:
        names = set(zf.namelist())
        assert "backup_manifest.json" in names
        assert "database/schema_ddl.sql" in names
        assert "database/stations.json" in names
        assert "database/cews_rainfall_daily.json" in names
        assert "assets/reference/climate_normals_kepri.json" in names

        manifest = json.loads(zf.read("backup_manifest.json").decode("utf-8"))
        assert manifest["backup_type"] == "MANUAL"
        assert manifest["database_tables"]["stations"] == 1
        assert manifest["database_tables"]["cews_rainfall_daily"] == 1

        # Verify SHA-256 checksums for included files
        for entry in manifest["included_files"][:6]:
            raw = zf.read(entry["path"])
            assert hashlib.sha256(raw).hexdigest() == entry["sha256"]

    # Retention pruning test: create 3 automated backups with retention_days=2
    auto_names = []
    for _ in range(3):
        ares = backup_service.create_backup(
            backup_type="OTOMATIS",
            created_by="SYSTEM_SCHEDULER",
            backup_dir=tmp_path,
            retention_days=2,
            project_root=ROOT_DIR,
            db_context_factory=_fake_db_factory,
        )
        auto_names.append(ares["filename"])
        time.sleep(0.02)

    listed = backup_service.list_backups(backup_dir=tmp_path)
    remaining_names = {b["filename"] for b in listed["backups"]}
    # Manual backup must remain intact; only the 2 newest automated backups remain
    assert fname in remaining_names
    assert auto_names[0] not in remaining_names
    assert auto_names[1] in remaining_names
    assert auto_names[2] in remaining_names


def test_backup_download_path_traversal_rejection(tmp_path):
    bad_inputs = [
        "../secret.zip",
        "..\\secret.zip",
        "subdir/dss_pik_backup_20261221_020000.zip",
        "dss_pik_backup_20261221_020000.zip.bak",
        "arbitrary.zip",
        "../../.env",
    ]
    for bad in bad_inputs:
        with pytest.raises(ValueError):
            backup_service.resolve_backup_download_path(bad, backup_dir=tmp_path)

    with pytest.raises(FileNotFoundError):
        backup_service.resolve_backup_download_path(
            "dss_pik_backup_20261221_020000.zip", backup_dir=tmp_path
        )


def test_backup_api_endpoints_auth_and_download(tmp_path, monkeypatch):
    monkeypatch.setenv("CEWS_BACKUP_DIR", str(tmp_path))
    monkeypatch.setattr(backup_service, "get_db", _fake_db_factory)

    # Verify all 3 backup routes are registered and require get_current_user authentication
    expected_routes = {
        "/api/system/backups": "GET",
        "/api/system/backups/create": "POST",
        "/api/system/backups/{filename}/download": "GET",
    }
    found = {}
    for route in app.routes:
        path = getattr(route, "path", "")
        methods = getattr(route, "methods", set())
        if path in expected_routes and expected_routes[path] in methods:
            dep_calls = [d.call for d in route.dependant.dependencies]
            assert get_current_user in dep_calls, f"Route {path} must enforce get_current_user"
            found[path] = route
    assert set(found.keys()) == set(expected_routes.keys())

    # Create backup via endpoint handler
    fake_user = {"username": "admin_bmkg", "sub": "admin_bmkg"}
    created = create_system_backup_endpoint(current_user=fake_user)
    assert created["status"] == "OK"
    created_name = created["backup"]["filename"]
    assert backup_service.BACKUP_FILENAME_RE.match(created_name)

    # List backups via endpoint handler
    listed = get_system_backups_endpoint(current_user=fake_user)
    assert listed["total_backups"] >= 1
    assert any(b["filename"] == created_name for b in listed["backups"])
    assert "scheduler" in listed

    # Download valid backup archive
    dl_resp = download_system_backup_endpoint(filename=created_name, current_user=fake_user)
    assert dl_resp.media_type == "application/zip"
    assert Path(dl_resp.path).is_file()
    with zipfile.ZipFile(dl_resp.path, "r") as zf:
        assert "backup_manifest.json" in zf.namelist()

    # Path traversal / invalid filename must raise HTTP 400
    with pytest.raises(HTTPException) as exc_bad:
        download_system_backup_endpoint(filename="not_a_valid_backup.zip", current_user=fake_user)
    assert exc_bad.value.status_code == 400

    # Valid pattern but nonexistent archive must raise HTTP 404
    with pytest.raises(HTTPException) as exc_404:
        download_system_backup_endpoint(
            filename="dss_pik_backup_20250101_020000.zip", current_user=fake_user
        )
    assert exc_404.value.status_code == 404


# ==============================================================================
# 3. STATIC UI HYGIENE & INTEGRATION CHECKS
# ==============================================================================
def test_static_ui_hygiene_sprint213():
    gis_jsx = (ROOT_DIR / "frontend" / "src" / "components" / "GisMapGeneratorPanel.jsx").read_text(encoding="utf-8")
    assert "renderedSignature" in gis_jsx
    assert "isPreviewStale" in gis_jsx
    assert "Parameter telah berubah" in gis_jsx
    assert "Mode Hujan Ekstrem" in gis_jsx
    assert "Suffix _EKSTREM" not in gis_jsx
    assert "(_EKSTREM)" not in gis_jsx

    kh_jsx = (ROOT_DIR / "frontend" / "src" / "components" / "KartuHujanForm.jsx").read_text(encoding="utf-8")
    assert "Nilai > 150 mm — pastikan bukan salah tanda desimal" in kh_jsx
    assert "Periksa Ulang" in kh_jsx
    assert "Ya, Nilai Sudah Benar — Simpan" in kh_jsx
    assert "<dialog" in kh_jsx
    assert "showModal" in kh_jsx

    spi_jsx = (ROOT_DIR / "frontend" / "src" / "components" / "SpiDataTable.jsx").read_text(encoding="utf-8")
    assert "table-scroll-container" in spi_jsx

    css_text = (ROOT_DIR / "frontend" / "src" / "cobalt-theme.css").read_text(encoding="utf-8")
    assert ".data-center-wrapper" in css_text
    assert ".spi-table-wrapper.table-scroll-container" in css_text
    assert "overflow-x: hidden" in css_text
    assert ".gis-stale-banner" in css_text
    assert ".kh-confirm-dialog" in css_text

    config_js = (ROOT_DIR / "frontend" / "src" / "config.js").read_text(encoding="utf-8")
    assert "/api/system/backups" in config_js
    assert "/api/system/backups/create" in config_js

    odm_jsx = (ROOT_DIR / "frontend" / "src" / "components" / "OperationalDataManager.jsx").read_text(encoding="utf-8")
    assert "Cadangan Data (Backup)" in odm_jsx
    assert "Buat Cadangan Sekarang" in odm_jsx
    assert "Unduh (.ZIP)" in odm_jsx

    # Ensure the Backup tab section is 100% free of developer jargon
    backup_section_start = odm_jsx.index("TAB 5: CADANGAN DATA (BACKUP)")
    backup_section = odm_jsx[backup_section_start : odm_jsx.index("MODAL: DETAIL BATCH INGESTION")]
    for forbidden in ("MariaDB", "Parquet", "SHA-256", "JSON"):
        assert forbidden not in backup_section, f"Developer jargon '{forbidden}' leaked into Backup UI"
