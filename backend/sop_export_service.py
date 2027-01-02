"""
backend/sop_export_service.py

1-Click SOP Harian & Dasarian Operational Engine for DSS-PIK BMKG Kepulauan Riau:
- SOP H2 & H3: Daily Bintan 18-station recap + Province-wide >150.0 mm Extreme Rainfall Alert
- SOP D1 & D2: 6-Region / 57-Station Dasarian Completeness Tracker + WA Grup Reminder Generator
- SOP D1: 1-Click Excel `Pos Hujan Tanjungpinang [Bulan] [Dasarian] [Tahun].xlsx`
- SOP D4: 1-Click Excel `00. Kepulauan Riau HTH KEPRI.xlsx` (all 57 stations with accurate ARG
  kabupaten, auto HTH + 'x' cutoff rule, official BMKG KRITERIA/KETERANGAN, HH >= 0.5 mm,
  and email helper metadata for `pdi.piper@gmail.com`).
"""

from __future__ import annotations

import calendar
import io
import json
import math
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from backend.climate_normals_service import (
    MONTH_NAMES_ID,
    ROMAN_DASARIAN,
    dasarian_date_range,
    get_all_canonical_stations,
    load_climate_normals_asset,
    normalize_daily_rainfall_for_accumulation,
)
from backend.config import ARG_STATION_IDS, INSTITUTION_NAME, PROVINCE_NAME, SYSTEM_NAME
from backend.database import get_db
from backend.station_order import get_canonical_rank, order_station_columns

WIB = timezone(timedelta(hours=7))

EXTREME_DAILY_THRESHOLD_MM = 150.0

# Canonical 18 Pulau Bintan & Tanjungpinang manual stations (TNJ000..TNJ017 order)
BINTAN_18_STATION_IDS: List[str] = [
    "21720201A",  # Stamet Raja Haji Fisabilillah
    "21010701A",  # Bintan Utara
    "21011001A",  # Ekang Anculai
    "21011002A",  # Poyotomo
    "21010801A",  # Bintan Buyu
    "21010601A",  # Batu 18 Kijang
    "21010602A",  # Sungai Enam
    "21011201A",  # Toapaya Asri
    "21010401A",  # Kawal
    "21010402A",  # Malang Rapat
    "21011003A",  # Berakit
    "21011501A",  # Teluk Sasa
    "21011004A",  # Sebung Pereh
    "21720301A",  # Senggarang
    "21720302A",  # Bukit Bestari
    "21010403A",  # Galang Batang
    "21720401A",  # Dompak
    "21010702A",  # Ria Bintan Lagoi
]
BINTAN_18_STATION_IDS = order_station_columns(BINTAN_18_STATION_IDS)

REGION_GROUPS: List[Tuple[str, str, Tuple[str, ...]]] = [
    ("BINTAN_TPI", "Bintan & Tanjungpinang", ("Kab. Bintan", "Kota Tanjung Pinang")),
    ("KARIMUN", "Karimun", ("Kab. Karimun",)),
    ("LINGGA", "Lingga", ("Kab. Lingga",)),
    ("NATUNA", "Natuna", ("Kab. Natuna",)),
    ("BATAM", "Batam", ("Kota Batam",)),
    ("ANAMBAS", "Anambas", ("Kab. Kepulauan Anambas",)),
]

HTH_EMAIL_TO = "pdi.piper@gmail.com"

_ASSETS_DIR = Path(__file__).resolve().parent / "assets"
_CANONICAL_ORDER_ASSET = _ASSETS_DIR / "canonical_station_order.json"
_STATION_KECAMATAN_ASSET = _ASSETS_DIR / "geospatial" / "station_kecamatan_mapping.json"

# Locked official BMKG Kepri regional hex fills for HTH Pusat & Pos Hujan Bintan Excel
HTH_REGION_FILL_HEX: Dict[str, str] = {
    "PULAU BINTAN": "FFFF00",          # Kuning (18 pos Bintan & Tanjungpinang)
    "PULAU KARIMUN": "92D050",         # Hijau (7 pos Karimun)
    "PULAU LINGGA-SINGKEP": "ED7D31",  # Oranye (7 pos Lingga)
    "PULAU NATUNA": "9BC2E6",          # Biru Muda (15 pos Natuna)
    "PULAU BATAM": "00B0F0",           # Biru Cyan (2 pos Kota Batam)
    "PULAU ANAMBAS": "FFC000",         # Kuning Emas (3 pos Anambas)
    "ARG KEPRI": "E07CB8",             # Pink (5 pos ARG di baris terbawah)
}
HTH_COL_FILL_HEX = "C6E0B4"            # Hijau Pastel untuk kolom HTH
BINTAN_YELLOW_FILL_HEX = "FFFF00"

# Multi-region Kartu Hujan selector definitions (ordered identically to canonical 57-station order)
KARTU_HUJAN_REGIONS: List[Dict[str, Any]] = [
    {
        "key": "BINTAN",
        "label": "Pulau Bintan",
        "title": "KARTU HUJAN PULAU BINTAN",
        "canonical_regions": ("PULAU BINTAN",),
    },
    {
        "key": "KARIMUN",
        "label": "Karimun",
        "title": "KARTU HUJAN KABUPATEN KARIMUN",
        "canonical_regions": ("PULAU KARIMUN",),
    },
    {
        "key": "LINGGA",
        "label": "Lingga",
        "title": "KARTU HUJAN KABUPATEN LINGGA",
        "canonical_regions": ("PULAU LINGGA-SINGKEP",),
    },
    {
        "key": "NATUNA",
        "label": "Natuna",
        "title": "KARTU HUJAN KABUPATEN NATUNA",
        "canonical_regions": ("PULAU NATUNA",),
    },
    {
        "key": "BATAM",
        "label": "Kota Batam",
        "title": "KARTU HUJAN KOTA BATAM",
        "canonical_regions": ("PULAU BATAM",),
    },
    {
        "key": "ANAMBAS",
        "label": "Anambas",
        "title": "KARTU HUJAN KABUPATEN KEPULAUAN ANAMBAS",
        "canonical_regions": ("PULAU ANAMBAS",),
    },
    {
        "key": "ARG",
        "label": "Pos ARG",
        "title": "KARTU HUJAN POS ARG",
        "canonical_regions": ("ARG KEPRI",),
    },
    {
        "key": "ALL",
        "label": "Semua Wilayah",
        "title": "KARTU HUJAN SEMUA WILAYAH KEPULAUAN RIAU",
        "canonical_regions": None,
    },
]
KARTU_HUJAN_REGION_BY_KEY: Dict[str, Dict[str, Any]] = {
    r["key"]: r for r in KARTU_HUJAN_REGIONS
}


@lru_cache(maxsize=1)
def _load_canonical_order_entries() -> List[Dict[str, Any]]:
    with open(_CANONICAL_ORDER_ASSET, "r", encoding="utf-8") as fh:
        payload = json.load(fh)
    return list(payload.get("stations", []))


@lru_cache(maxsize=1)
def _load_station_region_map() -> Dict[str, str]:
    return {
        str(entry["station_id"]).strip().upper(): str(entry.get("region") or "").strip().upper()
        for entry in _load_canonical_order_entries()
    }


@lru_cache(maxsize=1)
def _load_station_kecamatan_map() -> Dict[str, str]:
    if not _STATION_KECAMATAN_ASSET.exists():
        return {}
    with open(_STATION_KECAMATAN_ASSET, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    out: Dict[str, str] = {}
    for sid, info in raw.items():
        kec = str((info or {}).get("kecamatan") or "").strip()
        if kec:
            out[str(sid).strip().upper()] = kec.title()
    return out


def _get_station_region_fill_hex(station_id: str) -> str:
    sid = str(station_id).strip().upper()
    if sid in ARG_STATION_IDS:
        return HTH_REGION_FILL_HEX["ARG KEPRI"]
    reg = _load_station_region_map().get(sid, "")
    return HTH_REGION_FILL_HEX.get(reg, "FFFFFF")


# ==============================================================================
# 0. MULTI-REGION "KARTU HUJAN" MANUAL DAILY INPUT ENGINE
# ==============================================================================

def format_kartu_hujan_input_value(
    rainfall_mm: Any,
    obs_status: Optional[str] = None,
    original_symbol: Optional[str] = None,
    is_missing: Any = 0,
) -> str:
    """Format an existing cews_rainfall_daily row into the editable Kartu Hujan input string:
    - TTU / 8888 -> 'TTU'
    - 0.0 / '-' / OBSERVED_ZERO -> '-'
    - Missing / VOID / 9999 / blank -> ''
    - Valid > 0 -> clean decimal string (e.g. '12.5', '10')
    """
    status_u = str(obs_status or "").strip().upper()
    sym_u = str(original_symbol or "").strip().upper()

    if status_u in ("VOID", "MISSING", "MISSING_INTERNAL", "DAMAGED", "AMBIGUOUS"):
        return ""
    if sym_u in ("9999", "9999.0", "9999.9") or "(9999)" in sym_u:
        return ""
    if status_u == "TTU" or sym_u in ("TTU", "8888", "8888.0"):
        return "TTU"
    if rainfall_mm is None:
        if status_u == "OBSERVED_ZERO" or sym_u in ("-", "0", "0.0"):
            return "-"
        return ""
    try:
        val = float(rainfall_mm)
    except (TypeError, ValueError):
        return ""
    if math.isnan(val) or math.isinf(val) or val < 0.0:
        return ""
    if abs(val - 8888.0) < 1e-6:
        return "TTU"
    if abs(val - 9999.0) < 1e-6 or abs(val - 9999.9) < 1e-6:
        return ""
    if int(is_missing or 0) == 1 and status_u not in ("OBSERVED_VALID", "OBSERVED_ZERO", "CORRECTED", "TTU"):
        return ""
    if val == 0.0 or status_u == "OBSERVED_ZERO":
        return "-"
    rounded = round(val, 2)
    if rounded.is_integer():
        return str(int(rounded))
    return f"{rounded:.2f}".rstrip("0").rstrip(".")


def parse_kartu_hujan_raw_value(raw_value: Any) -> Optional[Tuple[Optional[float], str, str]]:
    """Parse a single Kartu Hujan raw text entry under Sprint 3.5 Rule A (`zero_means_ttu=True`).
    Returns:
      - None if blank/whitespace (skip without overwriting untouched stations)
      - (0.0, 'OBSERVED_ZERO', '-') for '-' (Hari Tanpa Hujan / HTH)
      - (0.0, 'TTU', 'TTU') for '0'/'0.0'/'TTU'/'ttu'/'8888' (canonical MariaDB TTU representation)
      - (None, 'MISSING', '9999') for '9999'/'9999.0' (Missing)
      - (val, 'OBSERVED_VALID', str(val)) for positive numeric (supports '.' or ',')
    Raises ValueError on negative numbers, extreme invalid sentinels, or non-numeric text.
    """
    if raw_value is None:
        return None
    text = str(raw_value).strip()
    if text == "":
        return None

    upper = text.upper()
    if upper in ("-", "—", "–"):
        return (0.0, "OBSERVED_ZERO", "-")
    if upper in ("0", "0.0", "0,0", "TTU", "T.T.U", "8888", "8888.0", "8888,0"):
        return (0.0, "TTU", "TTU")
    if upper in ("9999", "9999.0", "9999,0"):
        return (None, "MISSING", "9999")

    normalized_num = text.replace(",", ".")
    try:
        val = float(normalized_num)
    except ValueError as exc:
        raise ValueError(
            f"Nilai '{text}' tidak valid. Gunakan angka (mis. 12.5 atau 12,5), '-' untuk HTH (tidak hujan), '0' / 'TTU' / '8888' untuk TTU, atau '9999' untuk Missing."
        ) from exc

    if math.isnan(val) or math.isinf(val):
        raise ValueError(f"Nilai '{text}' tidak valid (bukan angka terbatas).")
    if val < 0.0:
        raise ValueError(f"Nilai curah hujan tidak boleh negatif ('{text}').")
    if abs(val - 8888.0) < 1e-6:
        return (0.0, "TTU", "TTU")
    if abs(val - 9999.0) < 1e-6:
        return (None, "MISSING", "9999")
    if val >= 8888.0:
        raise ValueError(
            f"Nilai '{text}' melebihi batas wajar curah hujan harian (gunakan 'TTU'/'8888' atau '9999' untuk Missing)."
        )
    if val == 0.0:
        return (0.0, "TTU", "TTU")

    rounded = round(val, 2)
    orig = str(int(rounded)) if rounded.is_integer() else f"{rounded:.2f}".rstrip("0").rstrip(".")
    return (rounded, "OBSERVED_VALID", orig)


def get_kartu_hujan_form_data(
    target_date_str: Optional[str] = None,
    region: str = "BINTAN",
) -> Dict[str, Any]:
    """Load stations for a Kartu Hujan region in exact canonical 57-station order
    along with existing cews_rainfall_daily entries for `target_date_str`."""
    if target_date_str:
        target_d = date.fromisoformat(str(target_date_str).strip()[:10])
    else:
        target_d = datetime.now(WIB).date()

    reg_key = str(region or "BINTAN").strip().upper()
    if reg_key not in KARTU_HUJAN_REGION_BY_KEY:
        valid_keys = ", ".join(KARTU_HUJAN_REGION_BY_KEY.keys())
        raise ValueError(f"Wilayah Kartu Hujan tidak dikenal: '{region}'. Pilihan valid: {valid_keys}")

    reg_meta = KARTU_HUJAN_REGION_BY_KEY[reg_key]
    stations_map = _load_canonical_stations_map()
    canonical_entries = _load_canonical_order_entries()
    region_by_sid = _load_station_region_map()

    raw_by_sid: Dict[str, Dict[str, Any]] = {}
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT UPPER(station_id) AS station_id, rainfall_mm, obs_status,
                       original_symbol, is_missing
                FROM cews_rainfall_daily
                WHERE observation_date = %s
                  AND COALESCE(UPPER(obs_status), '') != 'VOID'
                """,
                (target_d.isoformat(),),
            )
            for row in cur.fetchall():
                raw_by_sid[row["station_id"]] = row

    # Build region summary counts in canonical order
    regions_summary: List[Dict[str, Any]] = []
    for rm in KARTU_HUJAN_REGIONS:
        allowed_regs = rm["canonical_regions"]
        cnt = (
            len(canonical_entries)
            if allowed_regs is None
            else sum(1 for e in canonical_entries if str(e.get("region") or "").strip().upper() in allowed_regs)
        )
        regions_summary.append(
            {
                "key": rm["key"],
                "label": rm["label"],
                "title": rm["title"],
                "station_count": cnt,
            }
        )

    allowed_regs = reg_meta["canonical_regions"]
    stations_out: List[Dict[str, Any]] = []
    all_prov_for_alert: List[Dict[str, Any]] = []
    bintan_set = set(BINTAN_18_STATION_IDS)

    for entry in canonical_entries:
        sid = str(entry["station_id"]).strip().upper()
        st = stations_map.get(sid, {})
        st_reg = region_by_sid.get(sid, "")
        st_name = st.get("station_name") or entry.get("canonical_name") or sid
        kab = st.get("kabupaten") or ""
        r = raw_by_sid.get(sid)

        mm_val = (
            normalize_daily_rainfall_for_accumulation(
                r.get("rainfall_mm"), r.get("obs_status"), r.get("original_symbol"), r.get("is_missing")
            )
            if r
            else None
        )
        all_prov_for_alert.append(
            {
                "station_id": sid,
                "station_name": st_name,
                "kabupaten": kab,
                "rainfall_mm": round(mm_val, 2) if mm_val is not None else None,
                "is_bintan": sid in bintan_set,
            }
        )

        if allowed_regs is not None and st_reg not in allowed_regs:
            continue

        raw_val = (
            format_kartu_hujan_input_value(
                r.get("rainfall_mm"), r.get("obs_status"), r.get("original_symbol"), r.get("is_missing")
            )
            if r
            else ""
        )
        stations_out.append(
            {
                "rank": int(entry.get("rank", get_canonical_rank(sid))),
                "station_id": sid,
                "station_name": st_name,
                "kabupaten": kab,
                "canonical_region": st_reg,
                "is_arg": sid in ARG_STATION_IDS,
                "raw_value": raw_val,
                "rainfall_mm": round(mm_val, 2) if mm_val is not None else None,
                "obs_status": r.get("obs_status") if r else "UNREPORTED",
                "region_fill_hex": _get_station_region_fill_hex(sid),
            }
        )

    alert_info = detect_daily_extreme_alert(all_prov_for_alert, threshold_mm=EXTREME_DAILY_THRESHOLD_MM)

    return {
        "system": SYSTEM_NAME,
        "institution": INSTITUTION_NAME,
        "date": target_d.isoformat(),
        "region": reg_key,
        "region_label": reg_meta["label"],
        "form_title": reg_meta["title"],
        "station_count": len(stations_out),
        "filled_count": sum(1 for s in stations_out if s["raw_value"] != ""),
        "regions": regions_summary,
        "stations": stations_out,
        **alert_info,
    }


def save_kartu_hujan_entries(
    target_date_str: str,
    entries: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """Validate and atomically upsert Kartu Hujan manual daily rainfall entries into
    `cews_rainfall_daily` without touching stations omitted or left blank."""
    if not target_date_str:
        raise ValueError("Tanggal observasi (YYYY-MM-DD) wajib diisi.")
    target_d = date.fromisoformat(str(target_date_str).strip()[:10])
    d_iso = target_d.isoformat()

    stations_map = _load_canonical_stations_map()
    valid_sids = set(stations_map.keys())

    parsed_rows: List[Tuple[str, float, str, str]] = []
    skipped_blank = 0
    errors: List[Dict[str, str]] = []

    for item in entries:
        sid = str(item.get("station_id") or "").strip().upper()
        st_name = stations_map.get(sid, {}).get("station_name", sid or "(tanpa ID)")
        if sid not in valid_sids:
            errors.append({"station_id": sid, "station_name": st_name, "error": f"ID pos '{sid}' tidak terdaftar dalam 57 pos kanonis."})
            continue
        raw_val = item.get("raw_value")
        try:
            parsed = parse_kartu_hujan_raw_value(raw_val)
        except ValueError as ve:
            errors.append({"station_id": sid, "station_name": st_name, "error": str(ve)})
            continue
        if parsed is None:
            skipped_blank += 1
            continue
        rf_mm, obs_st, orig_sym = parsed
        parsed_rows.append((sid, rf_mm, obs_st, orig_sym))

    if errors:
        detail_lines = "; ".join(f"{e['station_name']}: {e['error']}" for e in errors[:5])
        if len(errors) > 5:
            detail_lines += f" (+{len(errors) - 5} galat lainnya)"
        raise ValueError(f"Validasi input Kartu Hujan gagal — {detail_lines}")

    saved_count = 0
    if parsed_rows:
        with get_db() as conn:
            try:
                with conn.cursor() as cur:
                    upsert_sql = """
                        INSERT INTO cews_rainfall_daily
                        (station_id, observation_date, rainfall_mm, obs_status, original_symbol,
                         data_quality, is_observed, is_missing, is_gap_filled, rainfall_source)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 0, 'MANUAL_INPUT')
                        ON DUPLICATE KEY UPDATE
                            rainfall_mm = VALUES(rainfall_mm),
                            obs_status = VALUES(obs_status),
                            original_symbol = VALUES(original_symbol),
                            data_quality = VALUES(data_quality),
                            is_observed = VALUES(is_observed),
                            is_missing = VALUES(is_missing),
                            is_gap_filled = 0,
                            rainfall_source = 'MANUAL_INPUT',
                            updated_at = NOW()
                    """
                    params = [
                        (
                            sid,
                            d_iso,
                            rf_mm,
                            obs_st,
                            orig_sym,
                            "MISSING" if obs_st == "MISSING" else "OBSERVED",
                            0 if obs_st == "MISSING" else 1,
                            1 if obs_st == "MISSING" else 0,
                        )
                        for sid, rf_mm, obs_st, orig_sym in parsed_rows
                    ]
                    cur.executemany(upsert_sql, params)
                    saved_count = len(params)
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    daily_summary = get_daily_summary(d_iso)
    return {
        "success": True,
        "date": d_iso,
        "saved_count": saved_count,
        "skipped_blank_count": skipped_blank,
        "extreme_alert": daily_summary["extreme_alert"],
        "extreme_threshold_mm": daily_summary["extreme_threshold_mm"],
        "extreme_count": daily_summary["extreme_count"],
        "extreme_stations": daily_summary["extreme_stations"],
        "extreme_message": daily_summary["extreme_message"],
        "message": (
            f"Tersimpan {saved_count} pos untuk tanggal {target_d.strftime('%d/%m/%Y')}."
            if saved_count > 0
            else f"Tidak ada nilai baru yang diisi untuk tanggal {target_d.strftime('%d/%m/%Y')}."
        ),
    }


# ==============================================================================
# PURE HELPERS (UNIT-TESTABLE)
# ==============================================================================

def classify_hth_pusat(hth_days: Optional[int]) -> Tuple[Any, str]:
    """Official BMKG HTH Pusat KRITERIA & KETERANGAN classification (SOP D4)."""
    if hth_days is None:
        return "x", "Tidak ada data / belum melapor"
    d = int(hth_days)
    if d <= 0:
        return "H", "Masih ada hujan s.d updating"
    if d <= 5:
        return 1, "(1-5 hari) sangat pendek"
    if d <= 10:
        return 2, "(6-10 hari) pendek"
    if d <= 20:
        return 3, "(11-20 hari) menengah"
    if d <= 30:
        return 4, "(21-30 hari) panjang"
    if d <= 60:
        return 5, "(31-60 hari) sangat panjang"
    return 6, "(>60 Hari) kekeringan ekstrem"


def format_sop_daily_cell(
    rainfall_mm: Any,
    obs_status: Optional[str] = None,
    original_symbol: Optional[str] = None,
    is_missing: Any = 0,
) -> Any:
    """Format daily rainfall cell per BMKG Kepri Excel SOP:
    - TTU / 8888 -> 'TTU'
    - 0.0 / OBSERVED_ZERO / 9999 -> '-'
    - Missing / VOID / DAMAGED / AMBIGUOUS -> None (blank)
    - Valid > 0 -> float rounded to 2 decimals
    """
    status_u = str(obs_status or "").strip().upper()
    sym_u = str(original_symbol or "").strip().upper()

    if status_u in ("VOID", "MISSING", "MISSING_INTERNAL", "DAMAGED", "AMBIGUOUS"):
        return None
    if status_u == "TTU" or sym_u in ("TTU", "8888"):
        return "TTU"
    if sym_u == "9999":
        return "-"
    if rainfall_mm is None:
        if sym_u in ("0", "0.0", "-"):
            return "-"
        return None
    try:
        val = float(rainfall_mm)
    except (TypeError, ValueError):
        return None
    if val == 8888.0:
        return "TTU"
    if val == 9999.0:
        return "-"
    if val < 0.0:
        return None
    if int(is_missing or 0) == 1 and status_u not in ("OBSERVED_VALID", "OBSERVED_ZERO", "CORRECTED", "TTU"):
        return None
    if val == 0.0:
        return "-"
    return round(val, 2)


def detect_daily_extreme_alert(
    station_rows: Sequence[Dict[str, Any]],
    threshold_mm: float = EXTREME_DAILY_THRESHOLD_MM,
) -> Dict[str, Any]:
    """Detect SOP H3 daily extreme rainfall (> 150.0 mm) across stations."""
    extreme: List[Dict[str, Any]] = []
    for r in station_rows:
        mm = r.get("rainfall_mm")
        if mm is None:
            continue
        val = float(mm)
        if val > threshold_mm:
            extreme.append(
                {
                    "station_id": r["station_id"],
                    "station_name": r["station_name"],
                    "kabupaten": r["kabupaten"],
                    "rainfall_mm": round(val, 2),
                    "is_bintan": bool(r.get("is_bintan", False)),
                }
            )
    extreme.sort(key=lambda x: x["rainfall_mm"], reverse=True)
    triggered = len(extreme) > 0
    msg = (
        f"PERINGATAN HUJAN EKSTREM HARIAN (> {threshold_mm:.0f} mm) terdeteksi pada "
        f"{len(extreme)} pos ("
        + ", ".join(f"{e['station_name']} {e['rainfall_mm']} mm" for e in extreme[:5])
        + "). Segera buat Peta Hujan Harian Ekstrem sesuai SOP H3."
        if triggered
        else f"Tidak terdeteksi hujan ekstrem harian (> {threshold_mm:.0f} mm)."
    )
    return {
        "extreme_alert": triggered,
        "extreme_threshold_mm": threshold_mm,
        "extreme_count": len(extreme),
        "extreme_stations": extreme,
        "extreme_message": msg,
    }


def compute_hth_as_of_cutoff(
    daily_numeric_by_date: Dict[date, float],
    dasarian_start: date,
    cutoff_date: date,
    lookback_days: int = 180,
) -> Optional[int]:
    """Compute consecutive dry days (< 1.0 mm) as of `cutoff_date`.
    SOP D4 cutoff rule: if the station has ZERO valid reports within the active
    dasarian `[dasarian_start .. cutoff_date]`, return `None` (which renders as `'x'`).
    """
    has_active_dasarian_report = any(
        dasarian_start <= d <= cutoff_date for d in daily_numeric_by_date
    )
    if not has_active_dasarian_report:
        return None

    # Find latest reported date <= cutoff_date
    latest_dates = [d for d in daily_numeric_by_date if d <= cutoff_date]
    if not latest_dates:
        return None
    anchor_date = max(latest_dates)

    # If latest reported date had rainfall >= 1.0 mm, HTH = 0
    if daily_numeric_by_date[anchor_date] >= 1.0:
        return 0

    streak = 0
    cur_d = anchor_date
    min_d = anchor_date - timedelta(days=lookback_days)
    while cur_d >= min_d:
        val = daily_numeric_by_date.get(cur_d)
        if val is None:
            # Stop streak on unreported gap older than anchor? Wait: in BMKG operational HTH,
            # consecutive dry days count back to the last day with rain >= 1.0 mm.
            # If a single historical day wasn't recorded, look back for last rain >= 1.0 mm
            # only within reported dates so missing gaps don't falsely reset HTH to 0,
            # while stopping cleanly if no earlier data exists.
            earlier = [d for d in daily_numeric_by_date if d < cur_d]
            if not earlier:
                break
            cur_d -= timedelta(days=1)
            continue
        if val >= 1.0:
            break
        streak += 1
        cur_d -= timedelta(days=1)
    return streak


def get_hth_pusat_email_meta(year: int, month: int, dasarian: int) -> Dict[str, Any]:
    """Return official SOP D4 email helper metadata for `pdi.piper@gmail.com`."""
    m_name = MONTH_NAMES_ID[int(month)].upper()
    roman = ROMAN_DASARIAN[int(dasarian)]
    return {
        "to": HTH_EMAIL_TO,
        "subject": f"HTH Kepri DAS {roman} {m_name} {int(year)}",
        "filename": "00. Kepulauan Riau HTH KEPRI.xlsx",
        "deadline_note": "Kirim ke pdi.piper@gmail.com sebelum pukul 10.00 WIB H+1 akhir dasarian.",
    }


def _load_canonical_stations_map() -> Dict[str, Dict[str, Any]]:
    """Load canonical 57 stations from asset, synchronized with live DB metadata when reachable."""
    asset = load_climate_normals_asset()
    by_sid = {sid.upper(): dict(st) for sid, st in asset.get("stations", {}).items()}
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT UPPER(station_id) AS station_id, station_name, kabupaten, latitude, longitude FROM stations"
                )
                for r in cur.fetchall():
                    sid = r["station_id"]
                    if sid in by_sid:
                        by_sid[sid]["station_name"] = r["station_name"] or by_sid[sid]["station_name"]
                        by_sid[sid]["kabupaten"] = r["kabupaten"] or by_sid[sid]["kabupaten"]
                        if r.get("latitude") is not None:
                            by_sid[sid]["latitude"] = float(r["latitude"])
                        if r.get("longitude") is not None:
                            by_sid[sid]["longitude"] = float(r["longitude"])
    except Exception:
        pass
    return by_sid


# ==============================================================================
# 1. SOP H2 & H3: DAILY BINTAN RECAP + PROVINCE EXTREME ALERT (> 150 mm)
# ==============================================================================

def get_daily_summary(target_date_str: Optional[str] = None) -> Dict[str, Any]:
    """Return daily rainfall for all 18 Pulau Bintan stations plus province-wide >150mm alert."""
    if target_date_str:
        target_d = date.fromisoformat(str(target_date_str).strip()[:10])
    else:
        target_d = datetime.now(WIB).date()

    stations_map = _load_canonical_stations_map()

    raw_by_sid: Dict[str, Dict[str, Any]] = {}
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT UPPER(station_id) AS station_id, rainfall_mm, obs_status,
                       original_symbol, is_missing
                FROM cews_rainfall_daily
                WHERE observation_date = %s
                  AND COALESCE(UPPER(obs_status), '') != 'VOID'
                """,
                (target_d.isoformat(),),
            )
            for row in cur.fetchall():
                raw_by_sid[row["station_id"]] = row

    all_province_rows: List[Dict[str, Any]] = []
    bintan_rows: List[Dict[str, Any]] = []
    bintan_set = set(BINTAN_18_STATION_IDS)

    # First build all 57 canonical stations in exact canonical CH order for province-wide extreme check
    for sid, st in sorted(stations_map.items(), key=lambda kv: (get_canonical_rank(kv[0]), kv[0])):
        r = raw_by_sid.get(sid)
        mm_val = (
            normalize_daily_rainfall_for_accumulation(
                r.get("rainfall_mm"), r.get("obs_status"), r.get("original_symbol"), r.get("is_missing")
            )
            if r
            else None
        )
        disp = (
            format_sop_daily_cell(
                r.get("rainfall_mm"), r.get("obs_status"), r.get("original_symbol"), r.get("is_missing")
            )
            if r
            else None
        )
        all_province_rows.append(
            {
                "station_id": sid,
                "station_name": st["station_name"],
                "kabupaten": st["kabupaten"],
                "is_arg": sid in ARG_STATION_IDS,
                "is_bintan": sid in bintan_set,
                "reported": mm_val is not None,
                "rainfall_mm": round(mm_val, 2) if mm_val is not None else None,
                "display_value": disp if disp is not None else "",
                "obs_status": r.get("obs_status") if r else "UNREPORTED",
            }
        )

    prov_by_sid = {x["station_id"]: x for x in all_province_rows}
    for sid in BINTAN_18_STATION_IDS:
        if sid in prov_by_sid:
            bintan_rows.append(prov_by_sid[sid])

    alert_info = detect_daily_extreme_alert(all_province_rows, threshold_mm=EXTREME_DAILY_THRESHOLD_MM)
    bintan_reported = sum(1 for x in bintan_rows if x["reported"])
    prov_reported = sum(1 for x in all_province_rows if x["reported"])

    return {
        "system": SYSTEM_NAME,
        "institution": INSTITUTION_NAME,
        "date": target_d.isoformat(),
        "bintan_total": len(bintan_rows),
        "bintan_reported": bintan_reported,
        "province_total": len(all_province_rows),
        "province_reported": prov_reported,
        **alert_info,
        "bintan_stations": bintan_rows,
        "province_stations": all_province_rows,
    }


# ==============================================================================
# 2. SOP D1 & D2: DASARIAN COMPLETENESS TRACKER & WA REMINDER GENERATOR
# ==============================================================================

def get_dasarian_completeness(year: int, month: int, dasarian: int) -> Dict[str, Any]:
    """Track dasarian rainfall completeness across all 57 stations (6 wilayah + ARG breakdown)
    and generate ready-to-copy WA Grup Data Pos Hujan Kepri reminder text."""
    start_d, end_d, expected_days = dasarian_date_range(year, month, dasarian)
    m_name = MONTH_NAMES_ID[int(month)]
    roman = ROMAN_DASARIAN[int(dasarian)]
    period_label = f"Dasarian {roman} {m_name} {int(year)}"

    all_dates = [start_d + timedelta(days=i) for i in range(expected_days)]
    all_date_strs = [d.isoformat() for d in all_dates]

    stations_map = _load_canonical_stations_map()
    reported_dates_by_sid: Dict[str, set] = {sid: set() for sid in stations_map}

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT UPPER(station_id) AS station_id, observation_date, rainfall_mm,
                       obs_status, original_symbol, is_missing
                FROM cews_rainfall_daily
                WHERE observation_date >= %s AND observation_date <= %s
                  AND COALESCE(UPPER(obs_status), '') != 'VOID'
                """,
                (start_d.isoformat(), end_d.isoformat()),
            )
            for row in cur.fetchall():
                sid = row["station_id"]
                if sid not in reported_dates_by_sid:
                    continue
                val = normalize_daily_rainfall_for_accumulation(
                    row.get("rainfall_mm"),
                    row.get("obs_status"),
                    row.get("original_symbol"),
                    row.get("is_missing"),
                )
                if val is not None:
                    reported_dates_by_sid[sid].add(str(row["observation_date"]))

    regions_out: List[Dict[str, Any]] = []
    incomplete_regions_for_wa: List[Dict[str, Any]] = []
    arg_stations_out: List[Dict[str, Any]] = []

    total_complete = 0
    total_reported_days = 0
    total_expected_days = len(stations_map) * expected_days

    for reg_code, reg_label, kab_tuple in REGION_GROUPS:
        reg_sids = [
            sid for sid, st in stations_map.items()
            if st.get("kabupaten") in kab_tuple
        ]
        # Order stations strictly by canonical 57-station CH order (manual first, 5 ARG last)
        reg_sids.sort(key=lambda sid: (get_canonical_rank(sid), sid))

        st_items: List[Dict[str, Any]] = []
        missing_stations: List[Dict[str, Any]] = []
        reg_reported_days = 0
        reg_complete_cnt = 0

        for sid in reg_sids:
            st = stations_map[sid]
            is_arg = sid in ARG_STATION_IDS
            rep_set = reported_dates_by_sid.get(sid, set())
            rep_days = len(rep_set)
            miss_dates = [ds for ds in all_date_strs if ds not in rep_set]
            is_complete = rep_days >= expected_days
            pct = round((rep_days / expected_days) * 100.0, 1) if expected_days > 0 else 0.0

            reg_reported_days += rep_days
            total_reported_days += rep_days
            if is_complete:
                reg_complete_cnt += 1
                total_complete += 1

            st_obj = {
                "station_id": sid,
                "station_name": st["station_name"],
                "kabupaten": st["kabupaten"],
                "is_arg": is_arg,
                "reported_days": rep_days,
                "expected_days": expected_days,
                "completeness_pct": pct,
                "is_complete": is_complete,
                "missing_dates": miss_dates,
            }
            st_items.append(st_obj)
            if is_arg:
                arg_stations_out.append(st_obj)
            if not is_complete:
                missing_stations.append(st_obj)

        reg_expected_days = len(reg_sids) * expected_days
        reg_pct = round((reg_reported_days / reg_expected_days) * 100.0, 1) if reg_expected_days > 0 else 0.0

        reg_dict = {
            "region_code": reg_code,
            "region_label": reg_label,
            "total_stations": len(reg_sids),
            "manual_stations": sum(1 for s in st_items if not s["is_arg"]),
            "arg_stations": sum(1 for s in st_items if s["is_arg"]),
            "complete_stations": reg_complete_cnt,
            "incomplete_stations": len(missing_stations),
            "reported_days": reg_reported_days,
            "expected_days": reg_expected_days,
            "completeness_pct": reg_pct,
            "is_complete": len(missing_stations) == 0,
            "missing_stations": missing_stations,
            "stations": st_items,
        }
        regions_out.append(reg_dict)
        if missing_stations:
            incomplete_regions_for_wa.append(reg_dict)

    arg_stations_out.sort(key=lambda s: (get_canonical_rank(s["station_id"]), s["station_id"]))

    # Build ready-to-copy WA Grup reminder text
    if not incomplete_regions_for_wa:
        wa_text = (
            f"Yth. Bapak/Ibu Pengamat & Koordinator Pos Hujan Kepulauan Riau,\n"
            f"Terima kasih, seluruh data curah hujan {period_label} "
            f"({start_d.strftime('%d/%m/%Y')}–{end_d.strftime('%d/%m/%Y')}) "
            f"pada 57 pos (6 wilayah) telah lengkap 100% di sistem DSS-PIK BMKG Tanjungpinang."
        )
    else:
        lines = [
            f"Yth. Bapak/Ibu Koordinator & Pengamat Pos Hujan Kepulauan Riau,",
            f"Mohon bantuannya untuk melengkapi laporan data curah hujan *{period_label}* "
            f"({start_d.strftime('%d/%m/%Y')}–{end_d.strftime('%d/%m/%Y')}) sebelum batas waktu rekap dasarian.",
            "",
            "Berikut wilayah/pos yang datanya masih belum lengkap:",
        ]
        for r in incomplete_regions_for_wa:
            manual_miss = [s for s in r["missing_stations"] if not s["is_arg"]]
            arg_miss = [s for s in r["missing_stations"] if s["is_arg"]]
            names_preview = ", ".join(
                f"{s['station_name']} ({s['reported_days']}/{expected_days} hr)"
                for s in (manual_miss + arg_miss)[:8]
            )
            extra = len(r["missing_stations"]) - 8
            if extra > 0:
                names_preview += f", +{extra} pos lainnya"
            lines.append(
                f"• *{r['region_label']}* ({r['complete_stations']}/{r['total_stations']} pos lengkap): {names_preview}"
            )
        lines.extend(
            [
                "",
                "Terima kasih atas kerja samanya. — Tim Iklim Stamet RHF Tanjungpinang (DSS-PIK)",
            ]
        )
        wa_text = "\n".join(lines)

    arg_complete = sum(1 for a in arg_stations_out if a["is_complete"])
    overall_pct = round((total_reported_days / total_expected_days) * 100.0, 1) if total_expected_days > 0 else 0.0

    return {
        "system": SYSTEM_NAME,
        "institution": INSTITUTION_NAME,
        "year": int(year),
        "month": int(month),
        "dasarian": int(dasarian),
        "period_label": period_label,
        "start_date": start_d.isoformat(),
        "end_date": end_d.isoformat(),
        "expected_days": expected_days,
        "total_stations": len(stations_map),
        "complete_stations": total_complete,
        "incomplete_stations": len(stations_map) - total_complete,
        "overall_completeness_pct": overall_pct,
        "regions": regions_out,
        "arg_breakdown": {
            "total": len(arg_stations_out),
            "complete": arg_complete,
            "incomplete": len(arg_stations_out) - arg_complete,
            "stations": arg_stations_out,
        },
        "wa_reminder_text": wa_text,
        "hth_email_meta": get_hth_pusat_email_meta(year, month, dasarian),
    }


# ==============================================================================
# 3. SOP D1: EXPORT EXCEL `Pos Hujan Tanjungpinang [Bulan] [Dasarian] [Tahun].xlsx`
# ==============================================================================

def export_pos_hujan_bintan_excel(
    year: int,
    month: int,
    dasarian: Optional[int] = None,
) -> Tuple[bytes, str]:
    """Generate `Pos Hujan Tanjungpinang [Bulan] [Dasarian] [Tahun].xlsx` (SOP D1).
    - Row 2 header: Lokasi Pos | 1..31 | Total
    - Rows 3..20: 18 Pulau Bintan & Tanjungpinang manual stations
    - 0.0 -> '-', 8888/TTU -> 'TTU', unreported/future -> blank
    - Column AG: =SUM(B{r}:AF{r})
    """
    y, m = int(year), int(month)
    days_in_month = calendar.monthrange(y, m)[1]
    if dasarian is not None:
        _, end_d, _ = dasarian_date_range(y, m, int(dasarian))
        cutoff_day = end_d.day
        roman = ROMAN_DASARIAN[int(dasarian)]
        fname = f"Pos Hujan Tanjungpinang {MONTH_NAMES_ID[m]} {roman} {y}.xlsx"
        subtitle = f"Periode: {MONTH_NAMES_ID[m]} Dasarian {roman} {y} (Tanggal 1–{cutoff_day})"
    else:
        cutoff_day = days_in_month
        fname = f"Pos Hujan Tanjungpinang {MONTH_NAMES_ID[m]} {y}.xlsx"
        subtitle = f"Periode: {MONTH_NAMES_ID[m]} {y} (Tanggal 1–{days_in_month})"

    stations_map = _load_canonical_stations_map()
    placeholders = ",".join(["%s"] * len(BINTAN_18_STATION_IDS))

    cells_by_sid_day: Dict[str, Dict[int, Any]] = {sid: {} for sid in BINTAN_18_STATION_IDS}
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT UPPER(station_id) AS station_id, observation_date, rainfall_mm,
                       obs_status, original_symbol, is_missing
                FROM cews_rainfall_daily
                WHERE observation_date >= %s AND observation_date <= %s
                  AND COALESCE(UPPER(obs_status), '') != 'VOID'
                  AND UPPER(station_id) IN ({placeholders})
                """,
                [date(y, m, 1).isoformat(), date(y, m, cutoff_day).isoformat()] + BINTAN_18_STATION_IDS,
            )
            for row in cur.fetchall():
                sid = row["station_id"]
                day_num = row["observation_date"].day
                val = format_sop_daily_cell(
                    row.get("rainfall_mm"),
                    row.get("obs_status"),
                    row.get("original_symbol"),
                    row.get("is_missing"),
                )
                if val is not None:
                    cells_by_sid_day[sid][day_num] = val

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"{MONTH_NAMES_ID[m]} {y}"[:31]

    hdr_fill = PatternFill("solid", fgColor="D9E1F2")
    bintan_fill = PatternFill("solid", fgColor=BINTAN_YELLOW_FILL_HEX)
    hdr_font = Font(name="Arial", size=10, bold=True, color="000000")
    station_font = Font(name="Arial", size=10, bold=True, color="000000")
    reg_font = Font(name="Arial", size=10, color="000000")
    bold_font = Font(name="Arial", size=10, bold=True, color="000000")
    thin_black = Side(border_style="thin", color="000000")
    border = Border(left=thin_black, right=thin_black, top=thin_black, bottom=thin_black)

    # Exact 2-Row Merged Header (Rows 1-2):
    # A1:A2 = Lokasi Pos | B1:AF1 = <BULAN> <TAHUN> | B2..AF2 = 1..31 | AG1:AG2 = Total
    ws.merge_cells("A1:A2")
    ws.merge_cells("B1:AF1")
    ws.merge_cells("AG1:AG2")

    ws["A1"] = "Lokasi Pos"
    ws["B1"] = f"{MONTH_NAMES_ID[m].upper()} {y}"
    ws["AG1"] = "Total"

    for r_hdr in (1, 2):
        for col_i in range(1, 34):
            c = ws.cell(row=r_hdr, column=col_i)
            c.fill = hdr_fill
            c.font = hdr_font
            c.alignment = Alignment(horizontal="center", vertical="center")
            c.border = border

    for d in range(1, 32):
        c = ws.cell(row=2, column=1 + d, value=d)
        c.fill = hdr_fill
        c.font = hdr_font
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.border = border

    ws.row_dimensions[1].height = 22
    ws.row_dimensions[2].height = 20

    # Rows 3..20: 18 Bintan stations in strict canonical order (Col A filled #FFFF00)
    for idx, sid in enumerate(BINTAN_18_STATION_IDS):
        r = 3 + idx
        st_name = stations_map.get(sid, {}).get("station_name", sid)
        c_name = ws.cell(row=r, column=1, value=st_name)
        c_name.font = station_font
        c_name.fill = bintan_fill
        c_name.alignment = Alignment(horizontal="left", vertical="center")
        c_name.border = border

        day_map = cells_by_sid_day.get(sid, {})
        for d in range(1, 32):
            val = day_map.get(d) if (d <= cutoff_day and d <= days_in_month) else None
            c = ws.cell(row=r, column=1 + d, value=val)
            c.font = reg_font
            c.border = border
            c.alignment = Alignment(horizontal="center", vertical="center")
            if isinstance(val, (int, float)):
                c.number_format = "0.0"

        c_sum = ws.cell(row=r, column=33, value=f"=SUM(B{r}:AF{r})")
        c_sum.font = bold_font
        c_sum.alignment = Alignment(horizontal="center", vertical="center")
        c_sum.number_format = "0.0"
        c_sum.border = border
        ws.row_dimensions[r].height = 19

    ws.column_dimensions["A"].width = 34
    for col_i in range(2, 33):
        ws.column_dimensions[get_column_letter(col_i)].width = 5.5
    ws.column_dimensions["AG"].width = 10
    ws.freeze_panes = "B3"

    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue(), fname


# ==============================================================================
# 4. SOP D4: EXPORT EXCEL `00. Kepulauan Riau HTH KEPRI.xlsx` (ALL 57 STATIONS)
# ==============================================================================

def export_hth_pusat_excel(
    year: int,
    month: int,
    dasarian: int,
) -> Tuple[bytes, str, Dict[str, Any]]:
    """Generate `00. Kepulauan Riau HTH KEPRI.xlsx` for BMKG Pusat (`pdi.piper@gmail.com`).
    - Sheet `<year>` with all 57 active DSS-PIK stations (52 manual + 5 ARG) and true kabupaten.
    - Daily columns Jan 1..Dec 31 populated up to dasarian cutoff_date.
    - Right summary columns: HTH (auto or 'x' if unreported in active dasarian),
      KRITERIA, KETERANGAN, HH (rainy days >= 0.5 mm in active month up to cutoff_date).
    """
    y, m, d_num = int(year), int(month), int(dasarian)
    das_start, cutoff_d, _ = dasarian_date_range(y, m, d_num)
    email_meta = get_hth_pusat_email_meta(y, m, d_num)

    # Full calendar year dates for sheet columns
    jan1 = date(y, 1, 1)
    dec31 = date(y, 12, 31)
    total_year_days = (dec31 - jan1).days + 1
    year_dates = [jan1 + timedelta(days=i) for i in range(total_year_days)]

    # Lookback start (180 days before jan1 so Jan I HTH streaks >10d compute accurately)
    lookback_start = min(jan1, cutoff_d - timedelta(days=180))

    stations_map = _load_canonical_stations_map()
    ordered_stations = sorted(
        stations_map.values(),
        key=lambda s: (get_canonical_rank(s["station_id"]), s["station_id"]),
    )

    disp_by_sid_date: Dict[str, Dict[date, Any]] = {s["station_id"]: {} for s in ordered_stations}
    num_by_sid_date: Dict[str, Dict[date, float]] = {s["station_id"]: {} for s in ordered_stations}

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT UPPER(station_id) AS station_id, observation_date, rainfall_mm,
                       obs_status, original_symbol, is_missing
                FROM cews_rainfall_daily
                WHERE observation_date >= %s AND observation_date <= %s
                  AND COALESCE(UPPER(obs_status), '') != 'VOID'
                """,
                (lookback_start.isoformat(), cutoff_d.isoformat()),
            )
            for row in cur.fetchall():
                sid = row["station_id"]
                if sid not in num_by_sid_date:
                    continue
                d_obj = row["observation_date"]
                num_val = normalize_daily_rainfall_for_accumulation(
                    row.get("rainfall_mm"),
                    row.get("obs_status"),
                    row.get("original_symbol"),
                    row.get("is_missing"),
                )
                if num_val is not None:
                    num_by_sid_date[sid][d_obj] = num_val
                if d_obj >= jan1:
                    cell_val = format_sop_daily_cell(
                        row.get("rainfall_mm"),
                        row.get("obs_status"),
                        row.get("original_symbol"),
                        row.get("is_missing"),
                    )
                    if cell_val is not None:
                        disp_by_sid_date[sid][d_obj] = cell_val

    kecamatan_by_sid = _load_station_kecamatan_map()

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = str(y)

    # Strict official BMKG Kepri Excel styling (Arial + black borders + locked hex fills)
    hdr_fill = PatternFill("solid", fgColor="D9E1F2")
    hth_fill = PatternFill("solid", fgColor=HTH_COL_FILL_HEX)
    title_font_12 = Font(name="Arial", size=12, bold=True, color="000000")
    title_font_11 = Font(name="Arial", size=11, bold=True, color="000000")
    hdr_font = Font(name="Arial", size=10, bold=True, color="000000")
    day_hdr_font = Font(name="Arial", size=9, bold=True, color="000000")
    reg_font = Font(name="Arial", size=10, color="000000")
    bold_font = Font(name="Arial", size=10, bold=True, color="000000")
    thin_black = Side(border_style="thin", color="000000")
    border = Border(left=thin_black, right=thin_black, top=thin_black, bottom=thin_black)

    # Rows 1-3: Official Title Block
    ws["A1"] = "DATA CURAH HUJAN STASIUN METEOROLOGI DAN POS HUJAN KEPULAUAN RIAU"
    ws["A1"].font = title_font_12
    ws["A2"] = f"BULAN : JAN - DES {y}"
    ws["A2"].font = title_font_11
    ws["A3"] = "PROVINSI KEPULAUAN RIAU"
    ws["A3"].font = title_font_11
    ws.row_dimensions[1].height = 20
    ws.row_dimensions[2].height = 18
    ws.row_dimensions[3].height = 18

    # Rows 4-5: Exact 2-Row Merged Header
    # A4:A5=NO, B4:B5=PROPINSI/NOMOR, C4:C5=PROPINSI, D4:D5=KABUPATEN,
    # E4:E5=Kecamatan, F4:F5=NAMA POS, G4:H4=KOORDINAT (G5=LINTANG, H5=BUJUR)
    fixed_single_cols = [
        (1, "NO"),
        (2, "PROPINSI/NOMOR"),
        (3, "PROPINSI"),
        (4, "KABUPATEN"),
        (5, "Kecamatan"),
        (6, "NAMA POS"),
    ]
    for col_i, label in fixed_single_cols:
        ws.merge_cells(start_row=4, start_column=col_i, end_row=5, end_column=col_i)
        c_top = ws.cell(row=4, column=col_i, value=label)
        c_top.fill = hdr_fill
        c_top.font = hdr_font
        c_top.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c_top.border = border
        c_bot = ws.cell(row=5, column=col_i)
        c_bot.fill = hdr_fill
        c_bot.border = border

    ws.merge_cells("G4:H4")
    ws["G4"] = "KOORDINAT"
    for col_i in (7, 8):
        c4 = ws.cell(row=4, column=col_i)
        c4.fill = hdr_fill
        c4.font = hdr_font
        c4.alignment = Alignment(horizontal="center", vertical="center")
        c4.border = border
    for col_i, sub_label in ((7, "LINTANG"), (8, "BUJUR")):
        c5 = ws.cell(row=5, column=col_i, value=sub_label)
        c5.fill = hdr_fill
        c5.font = hdr_font
        c5.alignment = Alignment(horizontal="center", vertical="center")
        c5.border = border

    # Daily columns starting at Column I (col 9): Row 4 merged Month Name, Row 5 day 1..31
    daily_start_col = 9
    cur_col = daily_start_col
    for cal_m in range(1, 13):
        dim = calendar.monthrange(y, cal_m)[1]
        m_start = cur_col
        m_end = cur_col + dim - 1
        ws.merge_cells(start_row=4, start_column=m_start, end_row=4, end_column=m_end)
        c_m = ws.cell(row=4, column=m_start, value=MONTH_NAMES_ID[cal_m].upper())
        c_m.fill = hdr_fill
        c_m.font = hdr_font
        c_m.alignment = Alignment(horizontal="center", vertical="center")
        for day_i in range(1, dim + 1):
            col_c = m_start + day_i - 1
            c4_d = ws.cell(row=4, column=col_c)
            c4_d.fill = hdr_fill
            c4_d.border = border
            c5_d = ws.cell(row=5, column=col_c, value=day_i)
            c5_d.fill = hdr_fill
            c5_d.font = day_hdr_font
            c5_d.alignment = Alignment(horizontal="center", vertical="center")
            c5_d.border = border
        cur_col = m_end + 1

    # Right summary columns immediately after Dec 31: HTH | KRITERIA | KETERANGAN | HH
    sum_start_col = daily_start_col + total_year_days
    summary_headers = ["HTH", "KRITERIA", "KETERANGAN", "HH"]
    for offset, h in enumerate(summary_headers):
        col_s = sum_start_col + offset
        ws.merge_cells(start_row=4, start_column=col_s, end_row=5, end_column=col_s)
        fill_use = hth_fill if offset == 0 else hdr_fill
        c_top = ws.cell(row=4, column=col_s, value=h)
        c_top.fill = fill_use
        c_top.font = hdr_font
        c_top.alignment = Alignment(horizontal="center", vertical="center")
        c_top.border = border
        c_bot = ws.cell(row=5, column=col_s)
        c_bot.fill = fill_use
        c_bot.border = border

    ws.row_dimensions[4].height = 22
    ws.row_dimensions[5].height = 20

    # Data Rows 6..62: all 57 canonical stations
    month_start = date(y, m, 1)
    for seq_no, st in enumerate(ordered_stations, 1):
        row_idx = 5 + seq_no
        sid = st["station_id"]
        kec_name = kecamatan_by_sid.get(sid, "")
        reg_hex = _get_station_region_fill_hex(sid)
        reg_fill = PatternFill("solid", fgColor=reg_hex)

        meta_vals = [
            seq_no,
            sid,
            PROVINCE_NAME.upper(),
            st["kabupaten"],
            kec_name,
            st["station_name"],
            st.get("latitude"),
            st.get("longitude"),
        ]
        for ci, val in enumerate(meta_vals, 1):
            c = ws.cell(row=row_idx, column=ci, value=val)
            c.border = border
            if ci == 6:
                # NAMA POS: exact locked regional hex color + Arial Bold
                c.font = bold_font
                c.fill = reg_fill
                c.alignment = Alignment(horizontal="left", vertical="center")
            elif ci in (1, 2):
                c.font = reg_font
                c.alignment = Alignment(horizontal="center", vertical="center")
            elif ci in (7, 8):
                c.font = reg_font
                c.alignment = Alignment(horizontal="right", vertical="center")
                if isinstance(val, (int, float)):
                    c.number_format = "0.0000"
            else:
                c.font = reg_font
                c.alignment = Alignment(horizontal="left", vertical="center")

        disp_map = disp_by_sid_date.get(sid, {})
        for idx, d_obj in enumerate(year_dates):
            col_d = daily_start_col + idx
            val = disp_map.get(d_obj) if d_obj <= cutoff_d else None
            c = ws.cell(row=row_idx, column=col_d, value=val)
            c.font = reg_font
            c.border = border
            c.alignment = Alignment(horizontal="center", vertical="center")
            if isinstance(val, (int, float)):
                c.number_format = "0.0"

        num_map = num_by_sid_date.get(sid, {})
        hth_val = compute_hth_as_of_cutoff(num_map, das_start, cutoff_d)
        krit, ket = classify_hth_pusat(hth_val)

        # HH: count of rainy days >= 0.5 mm in active month up to cutoff_d
        month_vals = [v for dt, v in num_map.items() if month_start <= dt <= cutoff_d]
        hh_val: Any = sum(1 for v in month_vals if v >= 0.5) if month_vals else "x"

        sum_vals = ["x" if hth_val is None else hth_val, krit, ket, hh_val]
        for offset, val in enumerate(sum_vals):
            c = ws.cell(row=row_idx, column=sum_start_col + offset, value=val)
            c.border = border
            if offset == 0:
                c.fill = hth_fill
                c.font = bold_font
                c.alignment = Alignment(horizontal="center", vertical="center")
            elif offset == 1:
                c.font = bold_font
                c.alignment = Alignment(horizontal="center", vertical="center")
            elif offset == 2:
                c.font = reg_font
                c.alignment = Alignment(horizontal="left", vertical="center")
            else:
                c.font = reg_font
                c.alignment = Alignment(horizontal="center", vertical="center")

        ws.row_dimensions[row_idx].height = 19

    ws.column_dimensions["A"].width = 5.5
    ws.column_dimensions["B"].width = 16
    ws.column_dimensions["C"].width = 18
    ws.column_dimensions["D"].width = 24
    ws.column_dimensions["E"].width = 22
    ws.column_dimensions["F"].width = 34
    ws.column_dimensions["G"].width = 11
    ws.column_dimensions["H"].width = 12
    for idx in range(total_year_days):
        ws.column_dimensions[get_column_letter(daily_start_col + idx)].width = 5.0
    ws.column_dimensions[get_column_letter(sum_start_col)].width = 8.5
    ws.column_dimensions[get_column_letter(sum_start_col + 1)].width = 11
    ws.column_dimensions[get_column_letter(sum_start_col + 2)].width = 32
    ws.column_dimensions[get_column_letter(sum_start_col + 3)].width = 8
    ws.freeze_panes = "I6"

    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue(), email_meta["filename"], email_meta
