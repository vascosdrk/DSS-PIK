import json
from pathlib import Path
from typing import Dict, Any, List, Optional
import pandas as pd
import geopandas as gpd
from shapely.geometry import Point

from config.paths import PATH_STATION_METADATA, PROJECT_ROOT
from backend.period_service import get_active_period

ROOT_DIR = PROJECT_ROOT
_DATA_ZOM_GEOJSON_PATH = ROOT_DIR / "data" / "reference" / "boundaries" / "kepri_zom.geojson"
_BUNDLED_ZOM_GEOJSON_PATH = ROOT_DIR / "backend" / "assets" / "geospatial" / "kepri_zom.geojson"
_ZOM_GEOJSON_PATH = _DATA_ZOM_GEOJSON_PATH if _DATA_ZOM_GEOJSON_PATH.exists() else _BUNDLED_ZOM_GEOJSON_PATH
_DATA_KEC_GEOJSON_PATH = ROOT_DIR / "data" / "reference" / "boundaries" / "kepri_kecamatan.geojson"
_BUNDLED_KEC_GEOJSON_PATH = ROOT_DIR / "backend" / "assets" / "geospatial" / "kepri_kecamatan.geojson"
_KEC_GEOJSON_PATH = _DATA_KEC_GEOJSON_PATH if _DATA_KEC_GEOJSON_PATH.exists() else _BUNDLED_KEC_GEOJSON_PATH

_ZOM_ANALYSIS_CACHE: Optional[Dict[str, Any]] = None
_KECAMATAN_ZOM_CACHE: Optional[Dict[str, Dict[str, Any]]] = None


def _format_zom_type_title(raw_type: str) -> str:
    txt = str(raw_type or "").strip()
    if not txt:
        return ""
    if txt.upper().startswith("EKUATORIAL"):
        return "Ekuatorial" + txt[10:]
    if txt.upper().startswith("MONSUNAL"):
        return "Monsunal" + txt[8:]
    return txt.title()


def get_kecamatan_zom_lookup() -> Dict[str, Dict[str, Any]]:
    """
    Computes and caches the canonical Zona Musim (ZOM) mapping for all 80 official
    kecamatans of Kepulauan Riau via equal-area polygon intersection (EPSG:6933)
    against the official `kepri_zom.geojson` layer.

    Returns dict keyed by UPPERCASE `kecamatan_id`:
      {
        "zom_codes": ["KEPRI_03"],
        "zom_types": ["Ekuatorial-1"],
        "zom_label": "ZOM KEPRI_03 (Ekuatorial-1)"  # or "ZOM KEPRI_06, KEPRI_07" / "Non-ZOM"
      }
    """
    global _KECAMATAN_ZOM_CACHE
    if _KECAMATAN_ZOM_CACHE is not None:
        return _KECAMATAN_ZOM_CACHE

    result: Dict[str, Dict[str, Any]] = {}
    if not _KEC_GEOJSON_PATH.exists() or not _ZOM_GEOJSON_PATH.exists():
        _KECAMATAN_ZOM_CACHE = result
        return result

    try:
        from shapely import make_valid

        kec_gdf = gpd.read_file(_KEC_GEOJSON_PATH)
        zom_gdf = gpd.read_file(_ZOM_GEOJSON_PATH)
        kec_eq = kec_gdf.to_crs(epsg=6933)
        zom_eq = zom_gdf.to_crs(epsg=6933)
        kec_eq["geometry"] = kec_eq["geometry"].apply(make_valid)
        zom_eq["geometry"] = zom_eq["geometry"].apply(make_valid)

        zom_records = []
        for _, zrow in zom_eq.iterrows():
            z_geom = zrow.geometry
            if z_geom is None or z_geom.is_empty:
                continue
            no_zom = str(zrow.get("NO_ZOM") or "").strip()
            z_type = _format_zom_type_title(str(zrow.get("ZOM") or ""))
            if no_zom:
                zom_records.append((z_geom, no_zom, z_type))

        for _, krow in kec_eq.iterrows():
            raw_kid = krow.get("kecamatan_id") or f"{krow.get('KABKOT', '')}_{krow.get('KECAMATAN', '')}".replace(" ", "_")
            kid = str(raw_kid or "").strip().upper()
            if not kid:
                continue
            k_geom = krow.geometry
            if k_geom is None or k_geom.is_empty:
                result[kid] = {"zom_codes": [], "zom_types": [], "zom_label": "Non-ZOM"}
                continue

            total_area = float(k_geom.area) or 1.0
            overlaps = []
            for z_geom, no_zom, z_type in zom_records:
                if not k_geom.intersects(z_geom):
                    continue
                inter = k_geom.intersection(z_geom)
                area = float(inter.area)
                if area > 0:
                    overlaps.append((area, no_zom, z_type))

            overlaps.sort(key=lambda x: -x[0])
            # Ignore tiny boundary slivers (< 2% of kecamatan area) while always keeping the largest overlap
            significant = [o for o in overlaps if (o[0] / total_area) >= 0.02] or overlaps[:1]

            if not significant:
                result[kid] = {"zom_codes": [], "zom_types": [], "zom_label": "Non-ZOM"}
            elif len(significant) == 1:
                _, code, zt = significant[0]
                label = f"ZOM {code} ({zt})" if zt else f"ZOM {code}"
                result[kid] = {
                    "zom_codes": [code],
                    "zom_types": [zt] if zt else [],
                    "zom_label": label,
                }
            else:
                codes: List[str] = []
                types: List[str] = []
                for _, code, zt in significant:
                    if code not in codes:
                        codes.append(code)
                    if zt and zt not in types:
                        types.append(zt)
                label = f"ZOM {', '.join(codes)}"
                result[kid] = {
                    "zom_codes": codes,
                    "zom_types": types,
                    "zom_label": label,
                }
    except Exception:
        result = {}

    _KECAMATAN_ZOM_CACHE = result
    return _KECAMATAN_ZOM_CACHE


def get_zom_spatial_analysis(period_id: Optional[str] = None) -> Dict[str, Any]:
    """
    Performs spatial join and climate indicator aggregation of the 57 master stations
    across the 14 Zona Musim (ZOM) polygons of Kepulauan Riau.
    
    Principles:
    - 56 stations fall directly inside the 14 ZOM polygons.
    - Station Stamet Tarempa (21050101a / 21050101A) is located on a coastal island point
      outside the simplified ZOM boundary, and is explicitly classified as:
      'Belum terpetakan / Tidak masuk poligon ZOM'.
    - Aggregates station count, station list, HTH statistics, warning distribution,
      and seasonal characteristics (AMH, AMK, Puncak MH, Puncak MK) per ZOM.
    """
    if not _ZOM_GEOJSON_PATH.exists():
        raise FileNotFoundError(f"File layer Zona Musim tidak ditemukan di {_ZOM_GEOJSON_PATH}")

    # Load 57 master stations
    meta_df = pd.read_parquet(PATH_STATION_METADATA)
    meta_df["station_id_upper"] = meta_df["station_id"].astype(str).str.strip().str.upper()

    # Load current warning / snapshot data for current period to get real-time indicators
    from backend.main import get_period_snapshot
    snap = get_period_snapshot(period_id)
    period_label = snap.get("label") or period_id or "Dasarian Terpilih"

    stn_snap_map = {}
    for itm in snap.get("items", []):
        sid = str(itm.get("station_id", "")).strip().upper()
        stn_snap_map[sid] = itm

    # Load ZOM GeoJSON
    zom_gdf = gpd.read_file(_ZOM_GEOJSON_PATH)

    # Convert stations to GeoDataFrame
    points = [Point(float(r["longitude"]), float(r["latitude"])) for _, r in meta_df.iterrows()]
    stns_gdf = gpd.GeoDataFrame(meta_df.copy(), geometry=points, crs="EPSG:4326")

    # Spatial join (within)
    joined = gpd.sjoin(stns_gdf, zom_gdf[["NO_ZOM", "ZOM", "AMH", "AMK", "PUNCAK_MH", "PUNCAK_MK", "SIFAT_MH", "SIFAT_MK", "geometry"]], how="left", predicate="within")

    # Group stations by NO_ZOM
    zom_summary_list: List[Dict[str, Any]] = []

    for _, zom_row in zom_gdf.iterrows():
        nz = zom_row.get("NO_ZOM")
        zt = zom_row.get("ZOM") or "ZOM"
        amh = zom_row.get("AMH") or "—"
        amk = zom_row.get("AMK") or "—"
        pmh = zom_row.get("PUNCAK_MH") or "—"
        pmk = zom_row.get("PUNCAK_MK") or "—"
        smh = zom_row.get("SIFAT_MH") or "—"
        smk = zom_row.get("SIFAT_MK") or "—"

        stns_in_zom = joined[joined["NO_ZOM"] == nz]
        stn_items = []
        hth_vals = []
        warnings_count = {"WASPADA": 0, "SIAGA": 0, "AWAS": 0, "AMAN": 0, "INCOMPLETE": 0}

        for _, srow in stns_in_zom.iterrows():
            sid = srow["station_id_upper"]
            sname = srow["station_name"]
            kab = srow["regency"]
            snap_item = stn_snap_map.get(sid, {})

            hth = snap_item.get("hth_days_current") if "hth_days_current" in snap_item else snap_item.get("hth_days")
            w_lvl = str(snap_item.get("warning_level") or "NORMAL").upper()
            if "AWAS" in w_lvl:
                warnings_count["AWAS"] += 1
            elif "SIAGA" in w_lvl:
                warnings_count["SIAGA"] += 1
            elif "WASPADA" in w_lvl:
                warnings_count["WASPADA"] += 1
            elif "INCOMPLETE" in w_lvl or "PARSIAL" in w_lvl:
                warnings_count["INCOMPLETE"] += 1
            else:
                warnings_count["AMAN"] += 1

            if hth is not None:
                try:
                    hth_vals.append(int(hth))
                except Exception:
                    pass

            stn_items.append({
                "station_id": sid,
                "station_name": sname,
                "kabupaten": kab,
                "hth_days": hth,
                "warning_level": w_lvl,
                "is_arg": srow.get("is_arg", False),
            })

        avg_hth = round(sum(hth_vals) / len(hth_vals), 1) if hth_vals else None
        max_hth = max(hth_vals) if hth_vals else None

        zom_summary_list.append({
            "no_zom": nz,
            "zom_type": zt,
            "amh": amh,
            "amk": amk,
            "puncak_mh": pmh,
            "puncak_mk": pmk,
            "sifat_mh": smh,
            "sifat_mk": smk,
            "station_count": len(stn_items),
            "stations": stn_items,
            "hth_statistics": {
                "count": len(hth_vals),
                "avg_hth": avg_hth,
                "max_hth": max_hth,
            },
            "warning_distribution": warnings_count,
        })

    # Find unmapped stations (e.g. Stamet Tarempa 21050101a)
    unmapped_rows = joined[joined["NO_ZOM"].isnull()]
    unmapped_items = []
    for _, srow in unmapped_rows.iterrows():
        sid = srow["station_id_upper"]
        sname = srow["station_name"]
        kab = srow["regency"]
        snap_item = stn_snap_map.get(sid, {})
        hth = snap_item.get("hth_days_current") if "hth_days_current" in snap_item else snap_item.get("hth_days")
        w_lvl = str(snap_item.get("warning_level") or "NORMAL").upper()

        unmapped_items.append({
            "station_id": sid,
            "station_name": sname,
            "kabupaten": kab,
            "hth_days": hth,
            "warning_level": w_lvl,
            "is_arg": srow.get("is_arg", False),
            "status_note": "Belum terpetakan / Tidak masuk poligon ZOM (Lokasi pesisir kepulauan)",
            "official_nozom_ref": srow.get("NOZOM_PROV", "KEPRI_12"),
        })

    return {
        "status": "SUCCESS",
        "period_id": snap.get("period_id", period_id),
        "period_label": period_label,
        "total_zom_polygons": len(zom_gdf),
        "total_master_stations": len(meta_df),
        "mapped_stations_count": len(joined[joined["NO_ZOM"].notnull()]),
        "unmapped_stations_count": len(unmapped_items),
        "zom_polygons": zom_summary_list,
        "unmapped_stations": unmapped_items,
    }
