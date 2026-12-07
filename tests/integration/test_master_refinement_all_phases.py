"""
tests/integration/test_master_refinement_all_phases.py

Comprehensive Phase 7 Regression Suite covering:
A. Decoupled Generate (JPG PDKM only, JPG PDCHT only, JSON PDKM only, JSON PDCHT only;
   NO automatic DB save, NO automatic version creation, NO cross-format generation).
B. Explicit Save (`Simpan Hasil`): persists exact approved `generation_id` without recalculating,
   creates sequential versions (v1 -> v2) without overwriting v1, auth 401 & traversal defense,
   unsaved outputs NEVER appear on historical maps.
C. Historical Warning Map (`Peta Peringatan Dini`): both PDKM+PDCHT, PDKM only, PDCHT only,
   empty state, strict period_id isolation, ZERO recalculation on lookup, latest FINAL only,
   80-kecamatan polygon-fill-only GeoJSON.
D. UI Contract Audit (banner removed, single Generator Output button, Riwayat Output removed,
   long operational text removed, 3 primary actions + Simpan Hasil, Titik Pos Hujan & Peta Peringatan Dini).
E. Non-Regression (80 official GDB kecamatan, 57/57 stations, 0-bleed JPG, PDCHT multi-select &
   cache isolation, PDKM invariance, SIH3 JSON Schema).
"""

import json
import shutil
from pathlib import Path

import geopandas as gpd
import numpy as np
import pytest
from fastapi import HTTPException
from PIL import Image, ImageDraw

from backend import forecaster_persistence_service as fps
from backend import map_generator as mg
from backend import regional_warning_service as rws
from backend.database import get_db
from backend.decision_engine import (
    VALID_PDCHT_RESOLUTION_MODES,
    evaluate_pdcht_full,
    normalize_pdcht_resolution_mode,
    parse_pdcht_selected_resolutions,
)
from backend.forecaster_persistence_service import (
    ARCHIVE_ROOT,
    EMPTY_HISTORICAL_MAP_MESSAGE,
    STAGING_ROOT,
    _safe_resolve_staging_dir,
    _safe_resolve_under_archive,
    build_webgis_kecamatan_geojson,
    generate_staged_jpg_output,
    generate_webgis_json_output,
    get_historical_warning_maps_for_period,
    resolve_archive_artifact_path,
    resolve_staged_jpg_path,
    save_forecaster_snapshot,
    save_generated_output,
)
from backend.main import (
    _SNAPSHOTS_CACHE,
    GeneratorJpgRequest,
    GeneratorJsonRequest,
    GeneratorSaveRequest,
    download_staged_jpg_endpoint,
    generate_jpg_only_endpoint,
    generate_json_only_endpoint,
    get_historical_warning_maps_endpoint,
    get_hth_table,
    save_generated_output_endpoint,
)
from backend.map_generator import (
    OFFICIAL_CONTACT_LINE1,
    OFFICIAL_CONTACT_LINE2,
)
from backend.regional_warning_service import (
    build_sih3_publication_json,
    compute_kecamatan_recommendations,
    get_canonical_kecamatan_list,
    validate_sih3_json_payload,
)


def _count_db_snapshots(period_id: str, hazard_type: str | None = None) -> int:
    with get_db() as conn:
        with conn.cursor() as cur:
            if hazard_type:
                cur.execute(
                    "SELECT COUNT(*) AS cnt FROM cews_forecaster_warning_snapshots WHERE period_id = %s AND hazard_type = %s",
                    (period_id, hazard_type),
                )
            else:
                cur.execute(
                    "SELECT COUNT(*) AS cnt FROM cews_forecaster_warning_snapshots WHERE period_id = %s",
                    (period_id,),
                )
            return int(cur.fetchone()["cnt"] or 0)


# ==============================================================================
# A & B & C. DECOUPLED GENERATE, EXPLICIT SAVE (`SIMPAN HASIL`) & HISTORICAL MAP
# ==============================================================================
def test_abc_decoupled_generate_explicit_save_and_historical_warning_maps(monkeypatch):
    pid_both = "2020-03-das1"
    pid_pdkm_only = "2020-03-das2"
    pid_pdcht_only = "2020-03-das3"
    pid_empty = "2020-04-das1"
    all_pids = (pid_both, pid_pdkm_only, pid_pdcht_only, pid_empty)
    created_stage_ids = []

    # Auth 401 strictly enforced on all decoupled Generator Output & Historical Map endpoints
    with pytest.raises(HTTPException) as e1:
        generate_jpg_only_endpoint(GeneratorJpgRequest(period_id=pid_both, hazard_type="PDKM"), current_user=None)
    assert e1.value.status_code == 401
    with pytest.raises(HTTPException) as e2:
        generate_json_only_endpoint(GeneratorJsonRequest(period_id=pid_both, hazard_type="PDKM"), current_user=None)
    assert e2.value.status_code == 401
    with pytest.raises(HTTPException) as e3:
        save_generated_output_endpoint(GeneratorSaveRequest(generation_id="GEN_FAKE_123456"), current_user=None)
    assert e3.value.status_code == 401
    with pytest.raises(HTTPException) as e4:
        get_historical_warning_maps_endpoint(period_id=pid_both, current_user=None)
    assert e4.value.status_code == 401
    with pytest.raises(HTTPException) as e5:
        download_staged_jpg_endpoint(generation_id="GEN_FAKE_123456", current_user=None)
    assert e5.value.status_code == 401

    # Path traversal strictly blocked on both staging and archive roots
    with pytest.raises(ValueError):
        _safe_resolve_staging_dir("../../.env")
    with pytest.raises(ValueError):
        _safe_resolve_under_archive("../../.env")

    try:
        # --- A1 & A2: Generate PDKM & PDCHT produce JPG ONLY, NO JSON, NO DB save ---
        gen_pdkm = generate_staged_jpg_output(
            period_id=pid_both,
            hazard_type="PDKM",
            period_title="Dasarian I Maret 2020",
            kecamatan_decisions={
                "BATAM_NONGSA": {"warning_type": "PDKM", "classification": "SIAGA", "override_reason": "Uji PDKM v1"},
            },
            saved_by="forecaster_1",
        )
        created_stage_ids.append(gen_pdkm["generation_id"])
        assert gen_pdkm["success"] is True and gen_pdkm["saved"] is False
        assert gen_pdkm["hazard_type"] == "PDKM"
        staged_jpg_pdkm, _, mime = resolve_staged_jpg_path(gen_pdkm["generation_id"])
        assert mime == "image/jpeg" and staged_jpg_pdkm.is_file() and staged_jpg_pdkm.stat().st_size > 10000
        # Confirm NO archive/DB row created and NO output JSON file written in archive
        assert _count_db_snapshots(pid_both) == 0
        assert not (ARCHIVE_ROOT / pid_both).exists()

        gen_pdcht = generate_staged_jpg_output(
            period_id=pid_both,
            hazard_type="PDCHT",
            period_title="Dasarian I Maret 2020",
            kecamatan_decisions={
                "BINTAN_BINTAN_TIMUR": {"warning_type": "PDCHT", "classification": "AWAS", "override_reason": "Uji PDCHT v1"},
            },
            saved_by="forecaster_1",
        )
        created_stage_ids.append(gen_pdcht["generation_id"])
        assert gen_pdcht["success"] is True and gen_pdcht["saved"] is False
        assert gen_pdcht["hazard_type"] == "PDCHT"
        assert gen_pdcht["pdcht_resolution_mode"] == "DASARIAN"
        assert _count_db_snapshots(pid_both) == 0

        # Unsaved generated outputs MUST NOT appear on historical map!
        unsaved_hist = get_historical_warning_maps_for_period(pid_both)
        assert unsaved_hist["has_saved_maps"] is False
        assert unsaved_hist["available_hazards"] == []
        assert unsaved_hist["empty_message"] == EMPTY_HISTORICAL_MAP_MESSAGE

        # --- A3 & A4: Context-Aware Generate JSON (PDKM, PDCHT Dasarian, PDCHT Bulanan, PDCHT Dasarian+Bulanan) ---
        for hz, res_mode, exp_res_mode, exp_selected in (
            ("PDKM", "DASARIAN", None, None),
            ("PDCHT", "DASARIAN", "DASARIAN", ["DASARIAN"]),
            ("PDCHT", "BULANAN", "BULANAN", ["BULANAN"]),
            ("PDCHT", "DASARIAN+BULANAN", "DASARIAN+BULANAN", ["DASARIAN", "BULANAN"]),
        ):
            jres = generate_webgis_json_output(
                period_id=pid_both,
                hazard_type=hz,
                period_title="Dasarian I Maret 2020",
                pdcht_resolution=res_mode,
            )
            assert jres["success"] is True and jres["saved"] is False
            assert jres["hazard_type"] == hz
            assert jres["pdcht_resolution_mode"] == exp_res_mode
            assert jres["pdcht_selected_resolutions"] == exp_selected
            assert jres["total_kecamatan"] == 80
            geo = jres["geojson"]
            assert geo["metadata"]["pdcht_resolution_mode"] == exp_res_mode
            assert geo["metadata"]["render_mode"] == "POLYGON_FILL_ONLY"
            assert geo["metadata"]["duplicate_boundary_overlay"] is False
            assert len(geo["features"]) == 80
            assert all(f["properties"]["stroke"] is False and f["properties"]["weight"] == 0 for f in geo["features"])
            assert "jpg_filename" not in jres
        assert _count_db_snapshots(pid_both) == 0

        # --- B1, B2, B3: Simpan Hasil saves exact generation_id WITHOUT recalculating! ---
        def _forbid_recalc(*args, **kwargs):
            raise AssertionError("DSS recalculation MUST NOT be called during Simpan Hasil or Historical Map lookup!")

        with monkeypatch.context() as mp:
            mp.setattr(rws, "compute_kecamatan_recommendations", _forbid_recalc)

            save_pdkm_v1 = save_generated_output(
                generation_id=gen_pdkm["generation_id"],
                final_narrative="Final PDKM v1",
                saved_by="forecaster_1",
            )
            assert save_pdkm_v1["success"] is True
            snap_pdkm_v1 = save_pdkm_v1["snapshot"]
            assert snap_pdkm_v1["version_number"] == 1
            assert snap_pdkm_v1["snapshot_status"] == "FINAL"
            assert snap_pdkm_v1["jpg_available"] is True
            jpg_v1_path, _, _ = resolve_archive_artifact_path(snap_pdkm_v1["id"], "jpg")
            assert jpg_v1_path.is_file()

            save_pdcht_v1 = save_generated_output(
                generation_id=gen_pdcht["generation_id"],
                final_narrative="Final PDCHT v1",
                saved_by="forecaster_1",
            )
            assert save_pdcht_v1["snapshot"]["version_number"] == 1
            assert save_pdcht_v1["snapshot"]["snapshot_status"] == "FINAL"

        # --- B4 & B5: Saving a second time creates v2 WITHOUT overwriting/deleting v1 ---
        gen_pdkm_v2 = generate_staged_jpg_output(
            period_id=pid_both,
            hazard_type="PDKM",
            period_title="Dasarian I Maret 2020",
            kecamatan_decisions={
                "BATAM_NONGSA": {"warning_type": "PDKM", "classification": "AWAS", "override_reason": "Upgrade AWAS v2"},
            },
            saved_by="forecaster_2",
        )
        created_stage_ids.append(gen_pdkm_v2["generation_id"])
        save_pdkm_v2 = save_generated_output(
            generation_id=gen_pdkm_v2["generation_id"],
            final_narrative="Final PDKM v2",
            saved_by="forecaster_2",
        )
        assert save_pdkm_v2["snapshot"]["version_number"] == 2
        assert save_pdkm_v2["snapshot"]["is_active_version"] is True
        # v1 JPG file & DB row MUST remain intact!
        assert jpg_v1_path.is_file()
        assert _count_db_snapshots(pid_both, "PDKM") == 2

        # Create PDKM-only period and PDCHT-only period (plus a DRAFT row on empty period to confirm DRAFT is ignored)
        gen_only_pdkm = generate_staged_jpg_output(period_id=pid_pdkm_only, hazard_type="PDKM", saved_by="forecaster_1")
        created_stage_ids.append(gen_only_pdkm["generation_id"])
        save_generated_output(gen_only_pdkm["generation_id"], saved_by="forecaster_1")

        gen_only_pdcht = generate_staged_jpg_output(period_id=pid_pdcht_only, hazard_type="PDCHT", saved_by="forecaster_1")
        created_stage_ids.append(gen_only_pdcht["generation_id"])
        save_generated_output(gen_only_pdcht["generation_id"], saved_by="forecaster_1")

        # Insert a DRAFT snapshot on pid_empty -> Historical Map MUST ignore DRAFT and show empty state!
        save_forecaster_snapshot(
            period_id=pid_empty,
            hazard_type="PDKM",
            snapshot_status="DRAFT",
            station_statuses=[],
            forecaster_interventions={},
            saved_by="forecaster_1",
        )

        # --- C1–C8: Historical Map lookups (strictly NO recalculation!) ---
        with monkeypatch.context() as mp:
            mp.setattr(rws, "compute_kecamatan_recommendations", _forbid_recalc)

            # C1 + C8: Period with BOTH PDKM (v2) and PDCHT (v1)
            h_both = get_historical_warning_maps_for_period(pid_both)
            assert h_both["period_id"] == pid_both
            assert h_both["available_hazards"] == ["PDKM", "PDCHT"]
            assert h_both["has_saved_maps"] is True
            assert h_both["empty_message"] is None
            # Latest active FINAL version (v2) returned for PDKM with exact saved classification (AWAS)
            pdkm_geo = h_both["maps"]["PDKM"]["geojson"]
            pdkm_panel_list = h_both["maps"]["PDKM"]["kecamatan_statuses"]
            pdkm_counts = h_both["maps"]["PDKM"]["category_counts"]
            assert pdkm_geo["metadata"]["version_number"] == 2
            assert pdkm_geo["metadata"]["recalculated"] is False
            assert pdkm_geo["metadata"]["render_mode"] == "POLYGON_FILL_ONLY"
            assert len(pdkm_geo["features"]) == 80
            assert len(pdkm_panel_list) == 80
            assert sum(pdkm_counts.values()) == 80

            # Left map GeoJSON & Right panel Daftar Status Kecamatan MUST be 100% identical per kecamatan_id & kdcpum
            geo_by_id = {f["properties"]["kecamatan_id"]: f["properties"] for f in pdkm_geo["features"]}
            panel_by_id = {k["kecamatan_id"]: k for k in pdkm_panel_list}
            assert set(geo_by_id.keys()) == set(panel_by_id.keys())
            for kid, gprops in geo_by_id.items():
                pitem = panel_by_id[kid]
                assert pitem["kdcpum"] == gprops["kdcpum"]
                assert pitem["warning_level"] == gprops["warning_level"]
                assert pitem["fillColor"] == gprops["fillColor"]
            assert panel_by_id["BATAM_NONGSA"]["warning_level"] == "AWAS"

            nongsa = next(f for f in pdkm_geo["features"] if f["properties"]["kecamatan_id"] == "BATAM_NONGSA")
            assert nongsa["properties"]["warning_level"] == "AWAS"
            assert nongsa["properties"]["stroke"] is False and nongsa["properties"]["weight"] == 0

            # C2: PDKM-only period
            h_pdkm = get_historical_warning_maps_for_period(pid_pdkm_only)
            assert h_pdkm["available_hazards"] == ["PDKM"]
            assert "PDCHT" not in h_pdkm["maps"]

            # C3: PDCHT-only period
            h_pdcht = get_historical_warning_maps_for_period(pid_pdcht_only)
            assert h_pdcht["available_hazards"] == ["PDCHT"]
            assert "PDKM" not in h_pdcht["maps"]

            # C4 + C6: Empty period (or DRAFT-only) returns exact empty states for both left map & right panel
            h_empty = get_historical_warning_maps_for_period(pid_empty)
            assert h_empty["has_saved_maps"] is False
            assert h_empty["available_hazards"] == []
            assert h_empty["empty_message"] == "Belum ada peta peringatan dini yang disimpan untuk periode ini."
            assert h_empty["empty_panel_message"] == "Belum ada status kecamatan tersimpan untuk periode ini."

            # Section 5: Generate JSON MUST return saved FINAL snapshot without recalculating when FINAL matches!
            json_final_pdkm = generate_webgis_json_output(period_id=pid_both, hazard_type="PDKM")
            assert json_final_pdkm["is_final"] is True
            assert json_final_pdkm["recalculated"] is False
            assert json_final_pdkm["decision_source"] == "FORECASTER_FINAL_v2"
            nongsa_j = next(f for f in json_final_pdkm["geojson"]["features"] if f["properties"]["kecamatan_id"] == "BATAM_NONGSA")
            assert nongsa_j["properties"]["warning_level"] == "AWAS"

            json_final_pdcht = generate_webgis_json_output(period_id=pid_both, hazard_type="PDCHT", pdcht_resolution="DASARIAN")
            assert json_final_pdcht["is_final"] is True
            assert json_final_pdcht["recalculated"] is False
            assert json_final_pdcht["decision_source"] == "FORECASTER_FINAL_v1"

        # When non-Dasarian PDCHT filter (BULANAN) is requested, JSON returns active preview with is_final=False
        json_preview_bul = generate_webgis_json_output(period_id=pid_both, hazard_type="PDCHT", pdcht_resolution="BULANAN")
        assert json_preview_bul["is_final"] is False
        assert json_preview_bul["decision_source"] == "ACTIVE_EVALUATION_PREVIEW"
        assert json_preview_bul["pdcht_resolution_mode"] == "BULANAN"
    finally:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM cews_forecaster_warning_snapshots WHERE period_id IN (%s, %s, %s, %s)",
                    all_pids,
                )
            conn.commit()
        for pid in all_pids:
            d = ARCHIVE_ROOT / pid
            if d.exists():
                shutil.rmtree(d, ignore_errors=True)
        for gid in created_stage_ids:
            sd = STAGING_ROOT / gid
            if sd.exists():
                shutil.rmtree(sd, ignore_errors=True)


# ==============================================================================
# D. UI CONTRACT AUDIT (PHASE 1, 2, 3)
# ==============================================================================
def test_d_ui_contract_cleanup_and_controls():
    app_src = Path("frontend/src/App.jsx").read_text(encoding="utf-8")
    banner_src = Path("frontend/src/components/SimulationBanner.jsx").read_text(encoding="utf-8")
    modal_src = Path("frontend/src/components/OfficialMapModal.jsx").read_text(encoding="utf-8")
    map_src = Path("frontend/src/components/MapLeaflet.jsx").read_text(encoding="utf-8")
    panel_src = Path("frontend/src/components/SavedKecamatanStatusPanel.jsx").read_text(encoding="utf-8")
    mg_src = Path("backend/map_generator.py").read_text(encoding="utf-8")

    # 1. Banner Hasil Tersimpan & Riwayat Output removed from App.jsx; right panel wired to SavedKecamatanStatusPanel
    assert "Hasil Tersimpan Forecaster" not in app_src
    assert "Riwayat Output" not in app_src
    assert "SavedKecamatanStatusPanel" in app_src
    assert "mapViewMode === 'warning_map'" in app_src

    # 2. SimulationBanner replaced Peta PDKM & Peta PDCHT with single Generator Output
    assert "Generator Output" in banner_src
    assert "Peta PDKM" not in banner_src
    assert "Peta PDCHT" not in banner_src

    # 3. OfficialMapModal: no Riwayat Output, no Generate & Arsipkan, no JSON PDKM/PDCHT dropdown
    assert "Riwayat Output" not in modal_src
    assert "Generate & Arsipkan" not in modal_src
    assert "Ketentuan Operasional:" not in modal_src
    assert "Jenis Output JSON" not in modal_src
    assert "jsonHazardType" not in modal_src
    assert "Generate PDKM" in modal_src
    assert "Generate PDCHT" in modal_src
    assert "Generate JSON" in modal_src
    assert "Simpan Hasil" in modal_src

    # 4. MapLeaflet & SavedKecamatanStatusPanel contracts (standardized TASK 07 button names)
    assert "Pos Hujan" in map_src
    assert "Peta Final" in map_src
    assert "Belum ada peta peringatan dini yang disimpan untuk periode ini." in map_src
    assert "Daftar Status Kecamatan" in panel_src
    assert "Belum ada status kecamatan tersimpan untuk periode ini." in panel_src
    assert "Data Tidak Cukup" in panel_src

    # 5. Map JPG typography: unified bold identity block & legend has NO parenthetical threshold notes
    assert "Peluang >50%" not in mg_src
    assert "Indikasi Kekeringan Awal" not in mg_src
    assert "IDENTITY_BLOCK_LINES" in mg_src
    assert "OFFICIAL_STATION_LINE1" in mg_src
    assert "OFFICIAL_CONTACT_LINE2" in mg_src


# ==============================================================================
# E. NON-REGRESSION: 80-KECAMATAN GDB, ZERO-BLEED JPG, PDCHT MULTI-SELECT & SIH3
# ==============================================================================
def test_e1_official_gdb_80_kecamatan_57_stations_and_no_shp_fallback():
    geojson_path = Path("data/reference/boundaries/kepri_kecamatan.geojson")
    gpkg_path = Path("data/reference/boundaries/kepri_kecamatan.gpkg")
    kabkot_path = Path("data/reference/boundaries/kepri_kabkot.geojson")
    stn_map_path = Path("data/reference/stations/station_kecamatan_mapping.json")

    assert geojson_path.exists() and gpkg_path.exists() and kabkot_path.exists() and stn_map_path.exists()

    gdf_geo = gpd.read_file(geojson_path)
    assert len(gdf_geo) == 80
    assert str(gdf_geo.crs).upper() in ("EPSG:4326", "OGC:CRS84")
    assert int(gdf_geo.geometry.is_valid.sum()) == 80
    assert gdf_geo["KDCPUM"].nunique() == 80
    assert gdf_geo["kecamatan_id"].nunique() == 80

    assert len(gpd.read_file(kabkot_path)) == 7
    assert len(get_canonical_kecamatan_list()) == 80

    stn_map = json.loads(stn_map_path.read_text(encoding="utf-8"))
    assert len(stn_map) == 57

    mg_src = Path("backend/map_generator.py").read_text(encoding="utf-8")
    assert "KEPRI.shp" not in mg_src
    assert "Telp. (0771) 4444005" in OFFICIAL_CONTACT_LINE1
    assert "Hp. 08117786091" in OFFICIAL_CONTACT_LINE1
    assert OFFICIAL_CONTACT_LINE2 == "Email: stamet.tanjungpinang@bmkg.go.id"


def test_e2_jpg_zero_color_bleed_outside_80_official_kecamatan():
    geom_data = mg._load_official_kecamatan_geometries()
    feats = geom_data["features"]
    assert geom_data["count"] == 80

    levels = ["AWAS", "SIAGA", "WASPADA", "AMAN", "INSUFFICIENT_DATA"]
    pdkm_dec = {
        f["kecamatan_id"]: {
            "level": levels[i % len(levels)],
            "warning_type": "PDKM" if levels[i % len(levels)] in ("AWAS", "SIAGA", "WASPADA") else None,
        }
        for i, f in enumerate(feats)
    }
    pdkm_res = mg.generate_official_warning_map(
        map_type="PDKM", period_title="Dasarian II Agustus 2026", period_id="2026-08-das2", kecamatan_decisions=pdkm_dec
    )

    try:
        h, w = geom_data["shape"]
        mask = Image.new("L", (w, h), 0)
        draw = ImageDraw.Draw(mask)
        for f in feats:
            for poly in f["polygons"]:
                coords = [(float(x), float(y)) for x, y in poly.exterior.coords]
                if len(coords) >= 3:
                    draw.polygon(coords, fill=255, outline=255)
                    draw.line(coords + [coords[0]], fill=255, width=4)
                c = poly.centroid
                draw.rectangle([c.x - 3, c.y - 3, c.x + 3, c.y + 3], fill=255)

        in_main = np.zeros((h, w), dtype=bool); in_main[46:739, 67:1586] = True
        in_anam = np.zeros((h, w), dtype=bool); in_anam[65:314, 967:1221] = True
        in_nat = np.zeros((h, w), dtype=bool); in_nat[66:398, 1310:1564] = True
        anam_border = np.zeros((h, w), dtype=bool); anam_border[54:326, 955:1233] = True; anam_border &= (~in_anam)
        nat_border = np.zeros((h, w), dtype=bool); nat_border[56:409, 1300:1575] = True; nat_border &= (~in_nat)
        outside = (in_main | in_anam | in_nat) & (~anam_border) & (~nat_border) & (~(np.array(mask) > 0))

        arr = np.array(Image.open(mg.OUTPUT_DIR / pdkm_res["jpg_filename"]).convert("RGB"))
        for rgb in ((255, 0, 0), (230, 145, 56), (255, 255, 0), (51, 255, 0)):
            dist = np.sqrt(np.sum((arr.astype(float) - np.array(rgb, dtype=float)) ** 2, axis=2))
            assert int(np.sum(outside & (dist < 40.0))) == 0
    finally:
        for k in ("jpg_filename", "png_filename", "pdf_filename", "metadata_filename"):
            p = mg.OUTPUT_DIR / pdkm_res[k]
            if p.exists():
                p.unlink()


def test_e3_pdcht_multiselect_cache_isolation_and_sih3_schema():
    assert normalize_pdcht_resolution_mode(None) == "DASARIAN"
    assert normalize_pdcht_resolution_mode("DASARIAN,BULANAN") == "DASARIAN+BULANAN"
    assert parse_pdcht_selected_resolutions("DASARIAN+BULANAN") == ["DASARIAN", "BULANAN"]
    assert VALID_PDCHT_RESOLUTION_MODES == ("DASARIAN", "BULANAN", "DASARIAN+BULANAN")

    assert evaluate_pdcht_full(pa150=50.0, pa200=50.0, pa300=50.0)["status"] == "NORMAL"
    assert evaluate_pdcht_full(pa150=50.01, pa200=10.0, pa300=0.0)["status"] == "WASPADA"

    _SNAPSHOTS_CACHE.clear()
    t_das = get_hth_table(period_id=None, kabupaten=None, warning_level=None, pdcht_resolution="DASARIAN")
    t_bul = get_hth_table(period_id=None, kabupaten=None, warning_level=None, pdcht_resolution="BULANAN")
    t_both = get_hth_table(period_id=None, kabupaten=None, warning_level=None, pdcht_resolution="DASARIAN,BULANAN")
    assert t_das.meta.pdcht_resolution_mode == "DASARIAN"
    assert t_bul.meta.pdcht_resolution_mode == "BULANAN"
    assert t_both.meta.pdcht_resolution_mode == "DASARIAN+BULANAN"
    assert {r.station_id: r.pdkm_status for r in t_das.data} == {r.station_id: r.pdkm_status for r in t_both.data}

    geo = build_webgis_kecamatan_geojson(hazard_type="PDCHT")
    assert len(geo["features"]) == 80
    assert geo["metadata"]["render_mode"] == "POLYGON_FILL_ONLY"

    sih3_doc = build_sih3_publication_json(pdcht_resolution="DASARIAN")
    val = validate_sih3_json_payload(sih3_doc)
    assert val["valid"] is True, f"SIH3 schema validation failed: {val}"
