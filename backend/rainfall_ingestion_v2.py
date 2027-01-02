"""
backend/rainfall_ingestion_v2.py
Modular Rainfall Data Input Engine (v2):
- 7 Regency Registry & Template Support Matrix
- Automatic Template Detection Engine (structure-based, independent per file)
- 4 Raw Excel Parsers (Karimun, Lingga/Dabo Singkep, Natuna, Anambas)
- Legacy Compatibility Adapter (Batam, Bintan XLSM, Tanjungpinang, Multi-Sheet)
- Persistent Template Profiles & Station Aliases in MariaDB
- Region-Aware Canonical Symbol Normalization (OBSERVED_ZERO, TTU, MISSING, NOT_PROVIDED, UNRECOGNIZED)
- Partial-Period Import & Multi-File Batch Staging / Transactional Commit
- Multi-Date Manual Input (reusing canonical normalization & MariaDB audit pipeline)
"""

from __future__ import annotations

import calendar
import hashlib
import io
import json
import logging
import math
import re
import uuid
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Set, Tuple

import openpyxl
import pandas as pd

from backend.config import ARG_STATION_IDS
from backend.database import get_db, get_raw_connection
from backend.rainfall_normalization import (
    CONVENTION_DASH_HTH_ZERO_TTU,
    CONVENTION_ZERO_HTH_8888_TTU,
    detect_rainfall_symbol_convention,
    is_bmkg_8888_sentinel,
    is_bmkg_9999_sentinel,
)
from backend.ingestion_service import (
    INDONESIAN_MONTHS,
    MONTH_ABBR_MAP,
    PARSER_VERSION,
    SYMBOL_MAP as LEGACY_SYMBOL_MAP,
    date_to_dasarian_info,
    ensure_ingestion_history_table,
    get_master_station_lookup,
    parse_rainfall_excel,
)

logger = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB safety limit per file
SESSION_TTL_SECONDS = 3600  # 1 hour
MAX_DAILY_RAINFALL_MM = 999.9  # Physical & DB-safe daily rainfall upper bound (DECIMAL(6,2) safety guard)

# In-memory TTL store for multi-file detect/preview sessions
_BATCH_SESSIONS: Dict[str, Dict[str, Any]] = {}


def _cleanup_expired_sessions() -> None:
    now = datetime.now()
    expired = [
        sid
        for sid, s in _BATCH_SESSIONS.items()
        if (now - s.get("created_at", now)).total_seconds() > SESSION_TTL_SECONDS
    ]
    for sid in expired:
        _BATCH_SESSIONS.pop(sid, None)


# ==============================================================================
# 1. REGENCY REGISTRY & TEMPLATE SUPPORT MATRIX
# ==============================================================================
REGENCY_REGISTRY: Dict[str, Dict[str, Any]] = {
    "KARIMUN": {
        "code": "KARIMUN",
        "label": "Kabupaten Karimun",
        "master_regency": "Kab. Karimun",
        "supports_raw": True,
        "supports_legacy": True,
        "raw_template_kind": "RAW_KARIMUN",
    },
    "LINGGA": {
        "code": "LINGGA",
        "label": "Kabupaten Lingga (Dabo Singkep)",
        "master_regency": "Kab. Lingga",
        "supports_raw": True,
        "supports_legacy": True,
        "raw_template_kind": "RAW_LINGGA",
        "accepted_raw_template_kinds": ["RAW_LINGGA", "RAW_LINGGA_CUMULATIVE"],
    },
    "NATUNA": {
        "code": "NATUNA",
        "label": "Kabupaten Natuna",
        "master_regency": "Kab. Natuna",
        "supports_raw": True,
        "supports_legacy": True,
        "raw_template_kind": "RAW_NATUNA",
    },
    "ANAMBAS": {
        "code": "ANAMBAS",
        "label": "Kabupaten Kepulauan Anambas",
        "master_regency": "Kab. Kepulauan Anambas",
        "supports_raw": True,
        "supports_legacy": True,
        "raw_template_kind": "RAW_ANAMBAS",
    },
    "BATAM": {
        "code": "BATAM",
        "label": "Kota Batam",
        "master_regency": "Kota Batam",
        "master_regencies": ["Kota Batam"],
        "supports_raw": False,
        "supports_legacy": True,
        "raw_template_kind": None,
        "visible_in_input": True,
    },
    "BINTAN_TANJUNGPINANG": {
        "code": "BINTAN_TANJUNGPINANG",
        "label": "Kabupaten Bintan + Kota Tanjungpinang",
        "master_regency": "Kab. Bintan + Kota Tanjung Pinang",
        "master_regencies": ["Kab. Bintan", "Kota Tanjung Pinang"],
        "component_regencies": ["BINTAN", "TANJUNGPINANG"],
        "is_combined": True,
        "supports_raw": False,
        "supports_legacy": True,
        "raw_template_kind": None,
        "visible_in_input": True,
    },
    "ARG": {
        "code": "ARG",
        "label": "Pos ARG",
        "master_regency": "Pos ARG Kepulauan Riau",
        "master_regencies": ["Kab. Bintan", "Kab. Karimun", "Kab. Lingga", "Kota Batam"],
        "is_arg_group": True,
        "supports_raw": True,
        "supports_legacy": False,
        "raw_template_kind": "ARG_BMKGSOFT_10MIN",
        "visible_in_input": True,
    },
    # Backward-compatible administrative entries preserved for legacy API/query/VOID callers
    "BINTAN": {
        "code": "BINTAN",
        "label": "Kabupaten Bintan",
        "master_regency": "Kab. Bintan",
        "master_regencies": ["Kab. Bintan"],
        "supports_raw": False,
        "supports_legacy": True,
        "raw_template_kind": None,
        "visible_in_input": False,
    },
    "TANJUNGPINANG": {
        "code": "TANJUNGPINANG",
        "label": "Kota Tanjungpinang",
        "master_regency": "Kota Tanjung Pinang",
        "master_regencies": ["Kota Tanjung Pinang"],
        "supports_raw": False,
        "supports_legacy": True,
        "raw_template_kind": None,
        "visible_in_input": False,
    },
}

# Region-specific symbol normalization profiles (DSS-PIK Standardized Rules)
REGION_SYMBOL_PROFILES: Dict[str, Dict[str, Tuple[Optional[float], str]]] = {
    "RAW_KARIMUN": {
        "0": (0.0, "OBSERVED_ZERO"),
        "0.0": (0.0, "OBSERVED_ZERO"),
        "0,0": (0.0, "OBSERVED_ZERO"),
        "TTU": (0.0, "TTU"),
        "T.T.U": (0.0, "TTU"),
        "8888": (0.0, "TTU"),
        "8888.0": (0.0, "TTU"),
        "8888,0": (0.0, "TTU"),
        "9999": (None, "MISSING"),
        "ALAT RUSAK": (None, "DAMAGED"),
        "R": (None, "DAMAGED"),
    },
    "RAW_LINGGA": {
        "0": (0.0, "OBSERVED_ZERO"),
        "0.0": (0.0, "OBSERVED_ZERO"),
        "0,0": (0.0, "OBSERVED_ZERO"),
        "-": (None, "MISSING"),
        "TTU": (0.0, "TTU"),
        "T.T.U": (0.0, "TTU"),
        "8888": (0.0, "TTU"),
        "8888.0": (0.0, "TTU"),
        "8888,0": (0.0, "TTU"),
        "9999": (None, "MISSING"),
        "ALAT RUSAK": (None, "DAMAGED"),
        "R": (None, "DAMAGED"),
    },
    "RAW_NATUNA": {
        "0": (0.0, "TTU"),
        "0.0": (0.0, "TTU"),
        "0,0": (0.0, "TTU"),
        "-": (0.0, "OBSERVED_ZERO"),
        "TTU": (0.0, "TTU"),
        "T.T.U": (0.0, "TTU"),
        "8888": (0.0, "TTU"),
        "8888.0": (0.0, "TTU"),
        "8888,0": (0.0, "TTU"),
        "9999": (None, "MISSING"),
        "ALAT RUSAK": (None, "DAMAGED"),
        "R": (None, "DAMAGED"),
    },
    "RAW_ANAMBAS": {
        "-": (0.0, "OBSERVED_ZERO"),
        "0": (0.0, "TTU"),
        "0.0": (0.0, "TTU"),
        "0,0": (0.0, "TTU"),
        "TTU": (0.0, "TTU"),
        "T.T.U": (0.0, "TTU"),
        "8888": (0.0, "TTU"),
        "8888.0": (0.0, "TTU"),
        "8888,0": (0.0, "TTU"),
        "9999": (None, "MISSING"),
        "ALAT RUSAK": (None, "DAMAGED"),
        "R": (None, "DAMAGED"),
    },
    "LEGACY_STANDARD": {
        "-": (0.0, "OBSERVED_ZERO"),
        "0": (0.0, "OBSERVED_ZERO"),
        "0.0": (0.0, "OBSERVED_ZERO"),
        "0,0": (0.0, "OBSERVED_ZERO"),
        "TTU": (0.0, "TTU"),
        "T.T.U": (0.0, "TTU"),
        "8888": (0.0, "TTU"),
        "8888.0": (0.0, "TTU"),
        "8888,0": (0.0, "TTU"),
        "9999": (None, "MISSING"),
        "X": (None, "MISSING"),
        "NO DATA": (None, "MISSING"),
        "R": (None, "DAMAGED"),
        "ALAT RUSAK": (None, "DAMAGED"),
    },
    "MANUAL_CANONICAL": {
        "0": (0.0, "TTU"),
        "0.0": (0.0, "TTU"),
        "0,0": (0.0, "TTU"),
        "-": (0.0, "OBSERVED_ZERO"),
        "—": (0.0, "OBSERVED_ZERO"),
        "–": (0.0, "OBSERVED_ZERO"),
        "NIHIL": (0.0, "OBSERVED_ZERO"),
        "TTU": (0.0, "TTU"),
        "T": (0.0, "TTU"),
        "T.T.U": (0.0, "TTU"),
        "8888": (0.0, "TTU"),
        "8888.0": (0.0, "TTU"),
        "8888,0": (0.0, "TTU"),
        "X": (None, "MISSING"),
        "MISSING": (None, "MISSING"),
        "NO DATA": (None, "MISSING"),
        "9999": (None, "MISSING"),
        "R": (None, "DAMAGED"),
        "ALAT RUSAK": (None, "DAMAGED"),
    },
}


def format_standard_display(rainfall_mm: Optional[float], obs_status: str) -> str:
    """
    Official DSS-PIK Standardized Table Representation:
      - OBSERVED_ZERO (0 mm, tidak ada hujan) -> '-'
      - TTU (hujan tidak terukur)             -> 'TTU'
      - MISSING / DAMAGED / VOID              -> '9999'
      - OBSERVED_VALID                        -> numeric mm string (e.g. '12.5')
    """
    st = (obs_status or "").strip().upper()
    if st == "OBSERVED_ZERO":
        return "-"
    if st == "TTU":
        return "TTU"
    if st in ("MISSING", "DAMAGED", "VOID"):
        return "9999"
    if rainfall_mm is not None:
        if abs(float(rainfall_mm) - 8888.0) < 1e-6:
            return "TTU"
        if float(rainfall_mm) == 0.0 and st != "OBSERVED_VALID":
            return "-"
        return f"{float(rainfall_mm):.1f}" if float(rainfall_mm).is_integer() else str(round(float(rainfall_mm), 2))
    return "9999"

MONTH_NAME_TO_NUM = {
    "jan": 1, "januari": 1, "january": 1,
    "feb": 2, "februari": 2, "february": 2,
    "mar": 3, "maret": 3, "march": 3,
    "apr": 4, "april": 4,
    "mei": 5, "may": 5,
    "jun": 6, "juni": 6, "june": 6,
    "jul": 7, "juli": 7, "july": 7,
    "ags": 8, "agt": 8, "aug": 8, "agustus": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "okt": 10, "oct": 10, "oktober": 10, "october": 10,
    "nov": 11, "november": 11,
    "des": 12, "dec": 12, "desember": 12, "december": 12,
}

SUMMARY_ROW_KEYWORDS = (
    "jumlah", "total", "rata", "rata-rata", "average", "avg", "maks", "max",
    "min", "hari hujan", "hh", "akumulasi", "dasarian", "keterangan", "catatan",
)

# Built-in aliases per regency to match raw workbook names cleanly to master station_id
RAW_STATION_ALIASES: Dict[str, Dict[str, str]] = {
    "KARIMUN": {
        "96089": "21020302A",
        "stamet tbk": "21020302A",
        "stamet raja haji abdullah": "21020302A",
        "raja haji abdullah": "21020302A",
        "stasiun meteorologi raja haji abdullah": "21020302A",
        "stasiun meteorologi raja haji abdullah tanjung balai karimun": "21020302A",
        "kapling tebing": "21020301A",
        "kantor lurah kapling tebing": "21020301A",
        "bpp sememal": "21020401A",
        "sememal": "21020401A",
        "tanjung batu": "21020201A",
        "uptd bbi tanjung batu": "21020201A",
        "kundur utara": "21020701A",
        "kantor camat kundur utara": "21020701A",
        "pulau buru": "21020601A",
        "buru": "21020601A",
        "kantor bpp kecamatan buru": "21020601A",
        "moro": "21020101A",
        "kantor camat moro": "21020101A",
        "arg tanjung balai karimun": "21020402B",
    },
    "LINGGA": {
        "dabo singkep": "21040101A",
        "stamet dabo singkep": "21040101A",
        "stamet dabo": "21040101A",
        "dabo": "21040101A",
        "dinas pertanian lingga": "21040203A",
        "dinas pertanian kab. lingga": "21040203A",
        "dinas pertanian kab lingga": "21040203A",
        "dinas pertanian": "21040203A",
        "bukit langkap": "21040201A",
        "resun": "21040202A",
        "duara": "21040501A",
        "bukit belah raya": "21040402A",
        "bukit belah": "21040402A",
        "raya": "21040402A",
        "sungai buluh": "21040401A",
        "arg singkep": "21040101B",
        "pos arg singkep": "21040101B",
        "arg dabo singkep": "21040101B",
        "arg tj. harapan": "21040101B",
        "arg tanjung harapan": "21040101B",
    },
    "NATUNA": {
        "stamet ranai": "21030701A",
        "stamet ranai natuna": "21030701A",
        "ranai": "21030701A",
        "padang meliso": "21031801A",
        "bunguran selatan padang meliso": "21031801A",
        "bunguran timur laut": "21031501A",
        "bunguran timur laut tanjung": "21031501A",
        "tanjung": "21031501A",
        "bunguran utara kelarik": "21030801A",
        "kelarik": "21030801A",
        "bunguran tengah harapan jaya": "21031601A",
        "harapan jaya": "21031601A",
        "sabang mawang": "21031101A",
        "pulau tiga sabang mawang": "21031101A",
        "pulau tiga pulau tiga barat": "21031101A",
        "pulau tiga barat": "21031101A",
        "sabang barat": "21030401A",
        "midai sabang barat": "21030401A",
        "hilir": "21030601A",
        "serasan hilir": "21030601A",
        "melia": "21030901A",
        "subi melia": "21030901A",
        "sedanau": "21030501A",
        "sedanau kp balau": "21030501A",
        "bunguran barat kampung balau": "21030501A",
        "kampung balau": "21030501A",
        "air payang": "21031001A",
        "pulau laut air payang": "21031001A",
        "batubi": "21032001A",
        "gunung putri": "21032001A",
        "bunguran batubi gunung putri": "21032001A",
        "teluk buton": "21030802A",
        "bunguran utara teluk buton": "21030802A",
        "selemut": "21031802A",
        "selemut cemaga": "21031802A",
        "bunguran selatan selemut": "21031802A",
        "mekar jaya": "21030502A",
        "bunguran barat mekar jaya": "21030502A",
    },
    "ANAMBAS": {
        "stamet tarempa": "21050101A",
        "tarempa": "21050101A",
        "stasiun meteorologi tarempa": "21050101A",
        "bukit padi": "21050501A",
        "upt benih pertanian": "21050501A",
        "upt benih pertanian bukit padi": "21050501A",
        "langir": "21050201A",
        "pos hujan langir": "21050201A",
    },
}


# ==============================================================================
# 2. PERSISTENT PROFILE & ALIAS TABLES (SAFE ADDITIVE INIT)
# ==============================================================================
def ensure_v2_profile_tables() -> None:
    sql_profiles = """
    CREATE TABLE IF NOT EXISTS cews_rainfall_template_profiles (
        profile_id VARCHAR(64) NOT NULL,
        profile_name VARCHAR(150) NOT NULL,
        regency_code VARCHAR(32) NOT NULL,
        template_kind VARCHAR(50) NOT NULL DEFAULT 'CUSTOM_MAPPED',
        structure_fingerprint VARCHAR(64) NOT NULL,
        sheet_rules_json LONGTEXT NULL,
        header_config_json LONGTEXT NULL,
        date_config_json LONGTEXT NULL,
        value_config_json LONGTEXT NULL,
        station_config_json LONGTEXT NULL,
        ignored_columns_json LONGTEXT NULL,
        symbol_mapping_json LONGTEXT NULL,
        version VARCHAR(20) NOT NULL DEFAULT '1.0.0',
        created_by VARCHAR(100) NOT NULL DEFAULT 'OPERATOR_BMKG',
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        PRIMARY KEY (profile_id),
        INDEX idx_regency_fp (regency_code, structure_fingerprint),
        INDEX idx_fingerprint (structure_fingerprint)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """
    sql_aliases = """
    CREATE TABLE IF NOT EXISTS cews_rainfall_station_aliases (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        regency_code VARCHAR(32) NOT NULL,
        source_code VARCHAR(64) NULL,
        source_name_norm VARCHAR(150) NOT NULL,
        station_id VARCHAR(50) NOT NULL,
        created_by VARCHAR(100) NOT NULL DEFAULT 'OPERATOR_BMKG',
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        PRIMARY KEY (id),
        UNIQUE KEY uq_regency_alias (regency_code, source_name_norm),
        INDEX idx_station_id (station_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(sql_profiles)
                cur.execute(sql_aliases)
            conn.commit()
    except Exception as exc:
        logger.warning("Could not ensure v2 rainfall profile tables: %s", exc)


def _get_target_master_regencies(regency_code: str) -> List[str]:
    rc = regency_code.strip().upper()
    if rc not in REGENCY_REGISTRY:
        raise ValueError(f"Wilayah '{regency_code}' tidak dikenali.")
    cfg = REGENCY_REGISTRY[rc]
    regs = cfg.get("master_regencies")
    if regs:
        return list(regs)
    return [cfg["master_regency"]]


# Canonical 5 BMKGSoft ARG IDs -> DSS-PIK master station_id (strictly aligned with ARG_STATION_IDS)
ARG_BMKGSOFT_ID_MAP: Dict[str, str] = {
    "150150": "21040101B",  # ARG Singkep
    "150151": "21010603B",  # ARG Bintan Timur
    "150152": "21020402B",  # ARG Tanjung Balai Karimun
    "150268": "21710501B",  # ARG Pulau Setokok / ARG Pulau Setotok
    "150269": "21010802B",  # ARG Tembeling
}


def get_regency_stations(regency_code: str) -> List[Dict[str, Any]]:
    rc = regency_code.strip().upper()
    if rc not in REGENCY_REGISTRY:
        raise ValueError(f"Wilayah '{regency_code}' tidak dikenali.")
    cfg = REGENCY_REGISTRY[rc]
    master = get_master_station_lookup()
    if cfg.get("is_arg_group"):
        stations = [
            info
            for info in master.values()
            if (info.get("station_id") or "").strip().upper() in ARG_STATION_IDS
        ]
    else:
        target_regs = {r.strip().lower() for r in _get_target_master_regencies(regency_code)}
        stations = [
            info
            for info in master.values()
            if (info.get("kabupaten") or "").strip().lower() in target_regs
        ]
    stations.sort(key=lambda x: ((x.get("kabupaten") or "").lower(), x["station_name"]))
    return stations


def get_regencies_metadata(include_split_legacy: bool = False) -> List[Dict[str, Any]]:
    master = get_master_station_lookup()
    out = []
    for code, cfg in REGENCY_REGISTRY.items():
        if not include_split_legacy and not cfg.get("visible_in_input", True):
            continue
        target_regs = [r.strip() for r in cfg.get("master_regencies", [cfg["master_regency"]])]
        if cfg.get("is_arg_group"):
            stns = [
                {
                    "station_id": s["station_id"],
                    "station_name": s["station_name"],
                    "kabupaten": s["kabupaten"],
                    "is_arg": True,
                }
                for s in master.values()
                if (s.get("station_id") or "").strip().upper() in ARG_STATION_IDS
            ]
        else:
            target_regs_lower = {r.lower() for r in target_regs}
            stns = [
                {
                    "station_id": s["station_id"],
                    "station_name": s["station_name"],
                    "kabupaten": s["kabupaten"],
                    "is_arg": s["is_arg"],
                }
                for s in master.values()
                if (s.get("kabupaten") or "").strip().lower() in target_regs_lower
            ]
        stns.sort(key=lambda x: ((x.get("kabupaten") or "").lower(), x["station_name"]))

        item: Dict[str, Any] = {
            "code": code,
            "label": cfg["label"],
            "master_regency": cfg["master_regency"],
            "master_regencies": target_regs,
            "is_combined": bool(cfg.get("is_combined", False)),
            "is_arg_group": bool(cfg.get("is_arg_group", False)),
            "supports_raw": cfg["supports_raw"],
            "supports_legacy": cfg["supports_legacy"],
            "stations_count": len(stns),
            "stations": stns,
        }
        if cfg.get("helper_text"):
            item["helper_text"] = cfg["helper_text"]
        if cfg.get("component_regencies"):
            breakdown = []
            for comp_code in cfg["component_regencies"]:
                comp_cfg = REGENCY_REGISTRY.get(comp_code)
                if not comp_cfg:
                    continue
                comp_master = comp_cfg["master_regency"].strip().lower()
                comp_cnt = sum(1 for s in stns if (s.get("kabupaten") or "").strip().lower() == comp_master)
                breakdown.append({
                    "code": comp_code,
                    "label": comp_cfg["label"],
                    "master_regency": comp_cfg["master_regency"],
                    "stations_count": comp_cnt,
                })
            item["component_breakdown"] = breakdown
        out.append(item)
    return out


def _load_db_station_aliases(regency_code: str) -> Dict[str, str]:
    aliases: Dict[str, str] = {}
    rc = regency_code.strip().upper()
    cfg = REGENCY_REGISTRY.get(rc, {})
    codes = [rc] + list(cfg.get("component_regencies") or [])
    try:
        ensure_v2_profile_tables()
        with get_db() as conn:
            with conn.cursor() as cur:
                fmt = ",".join(["%s"] * len(codes))
                cur.execute(
                    f"SELECT source_code, source_name_norm, station_id FROM cews_rainfall_station_aliases WHERE regency_code IN ({fmt})",
                    tuple(codes),
                )
                for row in cur.fetchall():
                    if row.get("source_name_norm"):
                        aliases[row["source_name_norm"].strip().lower()] = row["station_id"].strip().upper()
                    if row.get("source_code"):
                        aliases[row["source_code"].strip().upper()] = row["station_id"].strip().upper()
    except Exception as exc:
        logger.warning("Could not load DB station aliases: %s", exc)
    return aliases


def save_template_profile(
    profile_name: str,
    regency_code: str,
    structure_fingerprint: str,
    sheet_rules: Dict[str, Any],
    header_config: Dict[str, Any],
    date_config: Dict[str, Any],
    value_config: Dict[str, Any],
    station_config: Dict[str, Any],
    ignored_columns: List[Any],
    symbol_mapping: Dict[str, str],
    station_aliases: Optional[List[Dict[str, str]]] = None,
    operator: str = "OPERATOR_BMKG",
    template_kind: str = "CUSTOM_MAPPED",
) -> Dict[str, Any]:
    ensure_v2_profile_tables()
    rc = regency_code.strip().upper()
    if rc not in REGENCY_REGISTRY:
        raise ValueError(f"Wilayah '{regency_code}' tidak valid.")

    profile_id = f"PROF_{rc}_{uuid.uuid4().hex[:10].upper()}"
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO cews_rainfall_template_profiles (
                    profile_id, profile_name, regency_code, template_kind, structure_fingerprint,
                    sheet_rules_json, header_config_json, date_config_json, value_config_json,
                    station_config_json, ignored_columns_json, symbol_mapping_json, version, created_by
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, '1.0.0', %s)
                """,
                (
                    profile_id,
                    profile_name.strip() or f"Profil {rc}",
                    rc,
                    template_kind,
                    structure_fingerprint,
                    json.dumps(sheet_rules),
                    json.dumps(header_config),
                    json.dumps(date_config),
                    json.dumps(value_config),
                    json.dumps(station_config),
                    json.dumps(ignored_columns),
                    json.dumps(symbol_mapping),
                    operator,
                ),
            )
            if station_aliases:
                for al in station_aliases:
                    sname = _norm_name(al.get("source_name", ""))
                    sid = (al.get("station_id") or "").strip().upper()
                    scode = (al.get("source_code") or "").strip().upper() or None
                    if sname and sid:
                        cur.execute(
                            """
                            INSERT INTO cews_rainfall_station_aliases
                                (regency_code, source_code, source_name_norm, station_id, created_by)
                            VALUES (%s, %s, %s, %s, %s)
                            ON DUPLICATE KEY UPDATE
                                source_code = VALUES(source_code),
                                station_id = VALUES(station_id),
                                created_by = VALUES(created_by),
                                updated_at = CURRENT_TIMESTAMP
                            """,
                            (rc, scode, sname, sid, operator),
                        )
        conn.commit()
    return {
        "profile_id": profile_id,
        "profile_name": profile_name,
        "regency_code": rc,
        "template_kind": template_kind,
        "structure_fingerprint": structure_fingerprint,
    }


def list_template_profiles(regency_code: Optional[str] = None) -> List[Dict[str, Any]]:
    ensure_v2_profile_tables()
    with get_db() as conn:
        with conn.cursor() as cur:
            if regency_code:
                cur.execute(
                    "SELECT * FROM cews_rainfall_template_profiles WHERE regency_code = %s ORDER BY updated_at DESC",
                    (regency_code.strip().upper(),),
                )
            else:
                cur.execute("SELECT * FROM cews_rainfall_template_profiles ORDER BY updated_at DESC")
            rows = cur.fetchall()
    out = []
    for r in rows:
        out.append({
            "profile_id": r["profile_id"],
            "profile_name": r["profile_name"],
            "regency_code": r["regency_code"],
            "template_kind": r["template_kind"],
            "structure_fingerprint": r["structure_fingerprint"],
            "sheet_rules": json.loads(r["sheet_rules_json"] or "{}"),
            "header_config": json.loads(r["header_config_json"] or "{}"),
            "date_config": json.loads(r["date_config_json"] or "{}"),
            "value_config": json.loads(r["value_config_json"] or "{}"),
            "station_config": json.loads(r["station_config_json"] or "{}"),
            "ignored_columns": json.loads(r["ignored_columns_json"] or "[]"),
            "symbol_mapping": json.loads(r["symbol_mapping_json"] or "{}"),
            "version": r["version"],
            "created_by": r["created_by"],
            "created_at": str(r["created_at"]),
            "updated_at": str(r["updated_at"]),
        })
    return out


def _find_profile_by_fingerprint(regency_code: str, fingerprint: str) -> Optional[Dict[str, Any]]:
    rc = regency_code.strip().upper()
    cfg = REGENCY_REGISTRY.get(rc, {})
    codes = [rc] + list(cfg.get("component_regencies") or [])
    try:
        ensure_v2_profile_tables()
        with get_db() as conn:
            with conn.cursor() as cur:
                fmt = ",".join(["%s"] * len(codes))
                cur.execute(
                    f"""
                    SELECT * FROM cews_rainfall_template_profiles
                    WHERE regency_code IN ({fmt}) AND structure_fingerprint = %s
                    ORDER BY updated_at DESC LIMIT 1
                    """,
                    tuple(codes) + (fingerprint,),
                )
                r = cur.fetchone()
        if not r:
            return None
        return {
            "profile_id": r["profile_id"],
            "profile_name": r["profile_name"],
            "regency_code": r["regency_code"],
            "template_kind": r["template_kind"],
            "structure_fingerprint": r["structure_fingerprint"],
            "sheet_rules": json.loads(r["sheet_rules_json"] or "{}"),
            "header_config": json.loads(r["header_config_json"] or "{}"),
            "date_config": json.loads(r["date_config_json"] or "{}"),
            "value_config": json.loads(r["value_config_json"] or "{}"),
            "station_config": json.loads(r["station_config_json"] or "{}"),
            "ignored_columns": json.loads(r["ignored_columns_json"] or "[]"),
            "symbol_mapping": json.loads(r["symbol_mapping_json"] or "{}"),
            "version": r["version"],
        }
    except Exception as exc:
        logger.warning("Profile lookup failed: %s", exc)
        return None


# ==============================================================================
# 3. REGION-AWARE CANONICAL NORMALIZATION & STATION MATCHING
# ==============================================================================
def _norm_name(text: Any) -> str:
    if text is None:
        return ""
    s = str(text).strip().lower()
    s = re.sub(r"^\d+[\s._-]+", "", s)
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    return " ".join(s.split())


def normalize_rainfall_value(
    raw_val: Any,
    profile_key: str = "MANUAL_CANONICAL",
    custom_symbol_map: Optional[Dict[str, str]] = None,
    blank_as_missing: bool = False,
    zero_means_ttu: Optional[bool] = None,
) -> Tuple[Optional[float], str, str]:
    """
    Canonical region-aware meteorological value normalizer.
    Returns (rainfall_mm, obs_status, original_symbol).

    Statuses:
      - NOT_PROVIDED  : blank / None / whitespace when blank_as_missing=False (skipped)
      - OBSERVED_ZERO : explicit 0 mm observation -> standardized display '-'
      - OBSERVED_VALID: positive rainfall > 0 mm  -> numeric mm
      - TTU           : trace rainfall            -> standardized display 'TTU'
      - MISSING       : explicit missing or blank observation cell -> standardized display '9999'
      - DAMAGED       : damaged instrument marker -> standardized display '9999'
      - INVALID       : negative numeric value
      - UNRECOGNIZED  : unknown non-numeric text (flagged for operator review)
    """
    if raw_val is None or (isinstance(raw_val, str) and raw_val.strip() == ""):
        if blank_as_missing:
            return None, "MISSING", "9999"
        return None, "NOT_PROVIDED", ""

    # Build active symbol map
    active_map: Dict[str, Tuple[Optional[float], str]] = dict(
        REGION_SYMBOL_PROFILES.get(profile_key, REGION_SYMBOL_PROFILES["MANUAL_CANONICAL"])
    )
    if zero_means_ttu is True:
        active_map["-"] = (0.0, "OBSERVED_ZERO")
        active_map["0"] = (0.0, "TTU")
        active_map["0.0"] = (0.0, "TTU")
        active_map["0,0"] = (0.0, "TTU")
    elif zero_means_ttu is False:
        active_map["0"] = (0.0, "OBSERVED_ZERO")
        active_map["0.0"] = (0.0, "OBSERVED_ZERO")
        active_map["0,0"] = (0.0, "OBSERVED_ZERO")
    if custom_symbol_map:
        for sym, target_status in custom_symbol_map.items():
            k = str(sym).strip().upper()
            st = str(target_status).strip().upper()
            if st == "OBSERVED_ZERO":
                active_map[k] = (0.0, "OBSERVED_ZERO")
            elif st == "TTU":
                active_map[k] = (0.0, "TTU")
            elif st == "MISSING":
                active_map[k] = (None, "MISSING")
            elif st == "DAMAGED":
                active_map[k] = (None, "DAMAGED")
            elif st == "NOT_PROVIDED":
                active_map[k] = (None, "NOT_PROVIDED")

    # Numeric Excel cells must still check special numeric codes (e.g. 0, 8888, 9999)
    if isinstance(raw_val, (int, float)) and not isinstance(raw_val, bool):
        if pd.isna(raw_val):
            return None, "NOT_PROVIDED", ""
        if raw_val < 0:
            return float(raw_val), "INVALID", str(raw_val)
        if abs(float(raw_val) - 8888.0) < 1e-6:
            return 0.0, "TTU", "TTU"
        # Check integer string key first (e.g. "0", "8888", "9999")
        if float(raw_val).is_integer():
            int_key = str(int(raw_val))
            if int_key in active_map:
                rf, st = active_map[int_key]
                return rf, st, ("TTU" if st == "TTU" else int_key)
        float_key = str(round(float(raw_val), 2))
        if float_key in active_map:
            rf, st = active_map[float_key]
            return rf, st, ("TTU" if st == "TTU" else float_key)
        val = round(float(raw_val), 2)
        if val == 0.0:
            return 0.0, "OBSERVED_ZERO", "0"
        return val, "OBSERVED_VALID", str(raw_val)

    s_val = str(raw_val).strip()
    s_upper = s_val.upper()

    if s_upper in ("8888", "8888.0", "8888,0"):
        return 0.0, "TTU", "TTU"

    if s_upper in active_map:
        rf, st = active_map[s_upper]
        return rf, st, ("TTU" if st == "TTU" else s_val)

    # Try numeric string (supports comma decimal)
    try:
        f_val = float(s_val.replace(",", "."))
        if pd.isna(f_val):
            return None, "NOT_PROVIDED", ""
        if f_val < 0:
            return f_val, "INVALID", s_val
        if abs(f_val - 8888.0) < 1e-6:
            return 0.0, "TTU", "TTU"
        if f_val.is_integer() and str(int(f_val)) in active_map:
            rf, st = active_map[str(int(f_val))]
            return rf, st, ("TTU" if st == "TTU" else s_val)
        val = round(f_val, 2)
        if val == 0.0:
            if "0" in active_map:
                rf, st = active_map["0"]
                return rf, st, s_val
            return 0.0, "OBSERVED_ZERO", s_val
        return val, "OBSERVED_VALID", s_val
    except ValueError:
        return None, "UNRECOGNIZED", s_val


def match_station_for_regency(
    regency_code: str,
    raw_code: Optional[str],
    raw_name: Optional[str],
    regency_stations: List[Dict[str, Any]],
    db_aliases: Dict[str, str],
    station_overrides: Optional[Dict[str, str]] = None,
) -> Tuple[Optional[str], str]:
    """
    Matches a source station code/name to a master station_id within the target regency.
    Never invents a station code.
    Returns (station_id_or_None, match_method).
    """
    rc = regency_code.strip().upper()
    valid_ids = {s["station_id"].upper(): s for s in regency_stations}
    code_clean = re.sub(r"[^A-Z0-9]", "", (raw_code or "").strip().upper())
    name_norm = _norm_name(raw_name)

    # 0. Operator overrides from current preview session
    if station_overrides:
        for k in (raw_code, raw_name, name_norm, code_clean):
            if k and k in station_overrides and station_overrides[k].upper() in valid_ids:
                return station_overrides[k].upper(), "OPERATOR_OVERRIDE"

    # 1. Exact station_id match
    if code_clean and code_clean in valid_ids:
        return code_clean, "EXACT_CODE"

    # 2. DB persistent alias match
    if code_clean and code_clean in db_aliases and db_aliases[code_clean] in valid_ids:
        return db_aliases[code_clean], "SAVED_ALIAS_CODE"
    if name_norm and name_norm in db_aliases and db_aliases[name_norm] in valid_ids:
        return db_aliases[name_norm], "SAVED_ALIAS_NAME"

    # 3. Built-in regency alias match
    builtin = RAW_STATION_ALIASES.get(rc, {})
    if name_norm:
        for alias_k, sid in builtin.items():
            if _norm_name(alias_k) == name_norm and sid in valid_ids:
                return sid, "BUILTIN_ALIAS_EXACT"

    # 4. Exact master station_name match
    if name_norm:
        for sid, info in valid_ids.items():
            if _norm_name(info["station_name"]) == name_norm:
                return sid, "EXACT_NAME"

    # 5. Substring match (only if uniquely matches 1 station in regency)
    if name_norm and len(name_norm) >= 4:
        candidates = set()
        for sid, info in valid_ids.items():
            m_norm = _norm_name(info["station_name"])
            if name_norm in m_norm or m_norm in name_norm:
                candidates.add(sid)
        for alias_k, sid in builtin.items():
            a_norm = _norm_name(alias_k)
            if (name_norm in a_norm or a_norm in name_norm) and sid in valid_ids:
                candidates.add(sid)
        if len(candidates) == 1:
            return next(iter(candidates)), "SUBSTRING_UNIQUE"
        if len(candidates) > 1:
            return None, "AMBIGUOUS_NAME"

    return None, "UNMAPPED"


def _compute_dasarian_bounds(year: int, month: int, dasarian: int) -> Tuple[date, date]:
    last_day = calendar.monthrange(year, month)[1]
    if dasarian == 1:
        return date(year, month, 1), date(year, month, 10)
    if dasarian == 2:
        return date(year, month, 11), date(year, month, 20)
    return date(year, month, 21), date(year, month, last_day)


def _extract_sheet_preview(ws, max_rows: int = 15, max_cols: int = 15) -> List[List[str]]:
    grid = []
    for r_idx, row in enumerate(ws.iter_rows(min_row=1, max_row=max_rows, max_col=max_cols, values_only=True), start=1):
        grid.append(["" if v is None else str(v)[:40] for v in row])
    return grid


def _compute_structure_fingerprint(wb) -> str:
    """Computes a structural fingerprint independent of filename or observation values."""
    sig_parts = []
    for sn in wb.sheetnames[:8]:
        ws = wb[sn]
        merged_cnt = len(ws.merged_cells.ranges) if hasattr(ws, "merged_cells") else 0
        header_tokens = []
        for r in ws.iter_rows(min_row=1, max_row=10, max_col=15, values_only=True):
            row_toks = [
                re.sub(r"\d+", "#", str(c).strip().lower())[:20]
                for c in (r or [])
                if c is not None and str(c).strip()
            ]
            if row_toks:
                header_tokens.append("|".join(row_toks[:8]))
        sig_parts.append(f"M{merged_cnt}::" + ";".join(header_tokens[:5]))
    return hashlib.sha256("||".join(sig_parts).encode("utf-8")).hexdigest()[:32]


# ==============================================================================
# 4. AUTOMATIC TEMPLATE DETECTION ENGINE
# ==============================================================================
def _inspect_karimun_raw(wb) -> Optional[Dict[str, Any]]:
    for sn in wb.sheetnames:
        ws = wb[sn]
        found_marker = 0
        for row in ws.iter_rows(min_row=1, max_row=120, max_col=12, values_only=True):
            for cell in (row or []):
                if cell is not None and "no. stasiun hujan" in str(cell).strip().lower():
                    found_marker += 1
        if found_marker >= 1:
            return {
                "template_kind": "RAW_KARIMUN",
                "template_label": "Template Mentah Karimun (Blok Stasiun Vertikal)",
                "is_raw": True,
                "target_sheet": sn,
                "station_blocks_detected": found_marker,
                "period_confirmation_required": True,
                "suggested_year": None,
                "suggested_month": None,
                "suggested_dasarian": None,
                "metadata_conflicts": [
                    "Metadata bulan dan tahun tidak tersedia lengkap pada file mentah Karimun. Operator wajib memilih bulan, tahun, dan dasarian."
                ],
                "confidence": "HIGH",
            }
    return None


LINGGA_CUMULATIVE_IGNORED_SHEETS = frozenset({
    "log_anomali_harian",
    "verifikasi_dasarian",
    "korelasi_enso",
    "index_nino34",
    "mjo_jma",
})
LINGGA_CUMULATIVE_IGNORED_PREFIXES = ("ref_", "lag_cor_")


def _is_lingga_cumulative_ignored_sheet(sheet_name: str) -> bool:
    sn_low = (sheet_name or "").strip().lower()
    if sn_low in LINGGA_CUMULATIVE_IGNORED_SHEETS:
        return True
    return any(sn_low.startswith(pref) for pref in LINGGA_CUMULATIVE_IGNORED_PREFIXES)


def _is_lingga_cumulative_station_sheet(ws, sheet_name: str) -> bool:
    """
    Strictly identifies a Kabupaten Lingga cumulative Google Sheets station worksheet:
      - Sheet name is NOT an analytical/reference sheet (`Log_Anomali_Harian`,
        `Verifikasi_Dasarian`, `Korelasi_ENSO`, `Index_Nino34`, `MJO_JMA`,
        `Ref_*`, `Lag_Cor_*`).
      - Row 1 has EXACTLY 3 non-empty header columns at positions 1, 2, 3 matching
        (case-insensitive, trimmed):
          Col 1: `Tanggal`
          Col 2: `Pos Hujan`
          Col 3: `Curah Hujan` or `Curah Hujan (mm)`
    """
    if _is_lingga_cumulative_ignored_sheet(sheet_name):
        return False

    max_scan_col = max(min(ws.max_column or 10, 50), 10)
    row1 = next(ws.iter_rows(min_row=1, max_row=1, max_col=max_scan_col, values_only=True), None)
    if not row1:
        return False

    non_empty = [
        (idx, " ".join(str(c).strip().lower().split()))
        for idx, c in enumerate(row1, start=1)
        if c is not None and str(c).strip() != ""
    ]
    if len(non_empty) != 3:
        return False
    if [idx for idx, _ in non_empty] != [1, 2, 3]:
        return False

    c1, c2, c3 = non_empty[0][1], non_empty[1][1], non_empty[2][1]
    return (
        c1 == "tanggal"
        and c2 == "pos hujan"
        and c3 in ("curah hujan", "curah hujan (mm)")
    )


def _parse_cumulative_date(val: Any) -> Optional[date]:
    """Parses Excel native date/datetime, ISO yyyy-mm-dd, DD/MM/YYYY, or Indonesian date strings."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    s = str(val).strip()
    if not s or _is_summary_text(s):
        return None

    # ISO YYYY-MM-DD (optionally with timestamp)
    m_iso = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:[T\s].*)?$", s)
    if m_iso:
        try:
            return date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
        except ValueError:
            return None

    # DD/MM/YYYY or DD-MM-YYYY
    m_dmy = re.match(r"^(\d{1,2})[/-](\d{1,2})[/-](\d{4})$", s)
    if m_dmy:
        try:
            return date(int(m_dmy.group(3)), int(m_dmy.group(2)), int(m_dmy.group(1)))
        except ValueError:
            return None

    # Indonesian / English text date: e.g. '21 Okt 2026', '21 Oktober 2026'
    m_txt = re.match(r"^(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})$", s)
    if m_txt:
        m_num = MONTH_NAME_TO_NUM.get(m_txt.group(2).strip().lower())
        if m_num:
            try:
                return date(int(m_txt.group(3)), m_num, int(m_txt.group(1)))
            except ValueError:
                return None

    try:
        dt = pd.to_datetime(s, dayfirst=True, errors="coerce")
        if pd.notnull(dt):
            return dt.date()
    except Exception:
        pass
    return None


def _inspect_lingga_cumulative_multisheet(wb) -> Optional[Dict[str, Any]]:
    """
    Auto-detects the Kabupaten Lingga cumulative multi-sheet Google Sheets `.xlsx` export
    (`pos hujan.xlsx`) where each station occupies its own 3-column sheet:
      `Tanggal | Pos Hujan | Curah Hujan (mm)` (or `Curah Hujan`),
    while ignoring analytical/reference sheets (`Log_Anomali_Harian`, `Verifikasi_Dasarian`,
    `Korelasi_ENSO`, `Index_Nino34`, `MJO_JMA`, `Ref_*`, `Lag_Cor_*`).
    """
    station_sheets: List[str] = []
    ignored_sheets: List[str] = []
    min_d: Optional[date] = None
    max_d: Optional[date] = None

    for sn in wb.sheetnames:
        ws = wb[sn]
        if _is_lingga_cumulative_station_sheet(ws, sn):
            station_sheets.append(sn)
            for row in ws.iter_rows(min_row=2, max_col=3, values_only=True):
                if not row:
                    continue
                d_obj = _parse_cumulative_date(row[0])
                if d_obj is None:
                    continue
                if min_d is None or d_obj < min_d:
                    min_d = d_obj
                if max_d is None or d_obj > max_d:
                    max_d = d_obj
        else:
            ignored_sheets.append(sn)

    if not station_sheets:
        return None

    sug_year = max_d.year if max_d else None
    sug_month = max_d.month if max_d else None
    sug_dasarian = (1 if max_d.day <= 10 else (2 if max_d.day <= 20 else 3)) if max_d else None

    return {
        "template_kind": "RAW_LINGGA_CUMULATIVE",
        "template_label": f"Spreadsheet Kumulatif Multi-Sheet Lingga ({len(station_sheets)} sheet pos)",
        "is_raw": False,
        "is_cumulative_lingga": True,
        "target_sheet": station_sheets[0],
        "detected_station_sheets": station_sheets,
        "ignored_sheets": ignored_sheets,
        "detected_date_range": {
            "start": min_d.isoformat() if min_d else None,
            "end": max_d.isoformat() if max_d else None,
        },
        "period_confirmation_required": False,
        "suggested_year": sug_year,
        "suggested_month": sug_month,
        "suggested_dasarian": sug_dasarian,
        "metadata_conflicts": [],
        "confidence": "HIGH",
    }


def _inspect_lingga_raw(wb) -> Optional[Dict[str, Any]]:
    for sn in wb.sheetnames:
        ws = wb[sn]
        # Check for vertical dates/day numbers in col B (idx 1) and horizontal stations across C..J (idx 2..9)
        top_text = []
        for r in ws.iter_rows(min_row=1, max_row=8, max_col=14, values_only=True):
            for c in (r or []):
                if c is not None:
                    top_text.append(str(c).strip())
        joined_top = " ".join(top_text).lower()

        has_tanggal_col_b = False
        has_dasarian_col = False
        header_row_idx = None
        for r_idx, r in enumerate(ws.iter_rows(min_row=1, max_row=12, max_col=14, values_only=True), start=1):
            vals = [str(c).strip().lower() if c is not None else "" for c in (r or [])]
            if len(vals) > 1 and ("tgl" in vals[1] or "tanggal" in vals[1]):
                has_tanggal_col_b = True
                header_row_idx = r_idx
            if any("dasarian" in v or "das" == v for v in vals[8:]):
                has_dasarian_col = True

        # Count numeric day values 1..31 in col B below header
        day_hits = 0
        if header_row_idx:
            for r in ws.iter_rows(min_row=header_row_idx + 1, max_row=header_row_idx + 35, min_col=2, max_col=2, values_only=True):
                v = r[0] if r else None
                if isinstance(v, (datetime, date)) or (isinstance(v, (int, float)) and 1 <= int(v) <= 31):
                    day_hits += 1

        if has_tanggal_col_b and day_hits >= 2 and (has_dasarian_col or "lingga" in joined_top or "dabo" in joined_top or sn.strip().lower() in MONTH_NAME_TO_NUM):
            sheet_month = MONTH_NAME_TO_NUM.get(sn.strip().lower())
            title_month = None
            title_year = None
            for m_name, m_num in MONTH_NAME_TO_NUM.items():
                if len(m_name) >= 4 and re.search(rf"\b{m_name}\b", joined_top):
                    title_month = m_num
                    break
            m_yr = re.search(r"\b(20\d{2})\b", joined_top)
            if m_yr:
                title_year = int(m_yr.group(1))

            conflicts = []
            if sheet_month and title_month and sheet_month != title_month:
                conflicts.append(
                    f"Konflik periode terdeteksi: nama worksheet '{sn}' ({INDONESIAN_MONTHS[sheet_month - 1]}) "
                    f"berbeda dengan judul dokumen ({INDONESIAN_MONTHS[title_month - 1]} {title_year or ''}). "
                    "Konfirmasi bulan & tahun wajib dilakukan operator."
                )

            return {
                "template_kind": "RAW_LINGGA",
                "template_label": "Template Mentah Lingga / Dabo Singkep (Stasiun Horizontal)",
                "is_raw": True,
                "target_sheet": sn,
                "period_confirmation_required": True,
                "suggested_year": title_year,
                "suggested_month": title_month or sheet_month,
                "suggested_dasarian": None,
                "metadata_conflicts": conflicts,
                "confidence": "HIGH",
            }
    return None


def _inspect_anambas_raw(wb) -> Optional[Dict[str, Any]]:
    for sn in wb.sheetnames:
        ws = wb[sn]
        # Anambas: station metadata in cols A-F (idx 0..5), days 1..30/31 in cols G-AJ (idx 6..36)
        day_header_row = None
        for r_idx, r in enumerate(ws.iter_rows(min_row=1, max_row=12, max_col=42, values_only=True), start=1):
            vals = list(r or [])
            if len(vals) >= 16:
                seq = []
                for c in vals[6:16]:
                    try:
                        seq.append(int(float(str(c).strip())))
                    except Exception:
                        seq.append(-1)
                if seq == list(range(1, 11)):
                    day_header_row = r_idx
                    break
        if day_header_row:
            top_text = " ".join(
                str(c).strip()
                for r in ws.iter_rows(min_row=1, max_row=day_header_row, max_col=15, values_only=True)
                for c in (r or [])
                if c is not None
            )
            m_yr = re.search(r"\b(20\d{2})\b", top_text)
            sug_year = int(m_yr.group(1)) if m_yr else None
            sug_month = MONTH_NAME_TO_NUM.get(sn.strip().lower())
            if not sug_month:
                for m_name, m_num in MONTH_NAME_TO_NUM.items():
                    if len(m_name) >= 4 and re.search(rf"\b{m_name}\b", top_text.lower()):
                        sug_month = m_num
                        break
            return {
                "template_kind": "RAW_ANAMBAS",
                "template_label": "Template Mentah Kepulauan Anambas (Matriks Horizontal G-AJ)",
                "is_raw": True,
                "target_sheet": sn,
                "period_confirmation_required": True,
                "suggested_year": sug_year,
                "suggested_month": sug_month,
                "suggested_dasarian": None,
                "metadata_conflicts": [],
                "confidence": "HIGH",
            }
    return None


def _parse_int_day_header(val: Any) -> Optional[int]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val if 1 <= val <= 31 else None
    if isinstance(val, float):
        if math.isfinite(val) and val.is_integer():
            iv = int(val)
            return iv if 1 <= iv <= 31 else None
        return None
    s = str(val).strip()
    if not s:
        return None
    if re.fullmatch(r"\d{1,2}(?:\.0+)?", s):
        iv = int(float(s))
        return iv if 1 <= iv <= 31 else None
    return None


def _find_natuna_matrix_header(
    rows: List[Tuple[Any, ...]],
) -> Optional[Tuple[int, int, Dict[int, int]]]:
    """
    Dynamically locates the Natuna wide-matrix header within Rows 1..10 (0-indexed 0..9):
      - Searches for a sequential run of integer days 1..10 (starting in col B..E, idx 1..4)
      - Continues collecting strictly consecutive integer days up to 31, stopping cleanly
        before trailing summary columns ('Akumulasi', 'Hari Hujan', 'Terakhir hujan', 'Total', etc.)
      - Identifies the station-name column ('Lokasi Pos' / 'Nama Pos' / 'Pos Hujan') to the left of Day 1.
    Returns (header_row_idx, station_col_idx, day_col_map) or None.
    """
    for r_idx, row in enumerate(rows[:10]):
        vals = list(row or [])
        if len(vals) < 11:
            continue
        max_start = min(5, len(vals) - 10)
        for start_c in range(1, max_start + 1):
            seq = [_parse_int_day_header(vals[c]) for c in range(start_c, start_c + 10)]
            if seq == list(range(1, 11)):
                day_col_map: Dict[int, int] = {}
                expected_day = 1
                for c_idx in range(start_c, min(len(vals), start_c + 32)):
                    d_num = _parse_int_day_header(vals[c_idx])
                    if d_num != expected_day:
                        break
                    day_col_map[c_idx] = d_num
                    expected_day += 1
                    if expected_day > 31:
                        break

                # Locate station column to the left of start_c (default: start_c - 1)
                station_col = start_c - 1
                for cand_c in range(0, start_c):
                    hdr_txt = str(vals[cand_c]).strip().lower() if vals[cand_c] is not None else ""
                    if any(tok in hdr_txt for tok in ("lokasi", "pos", "stasiun", "nama")):
                        station_col = cand_c
                        break
                return r_idx, station_col, day_col_map
    return None


def _inspect_natuna_raw(wb) -> Optional[Dict[str, Any]]:
    # Prioritize 4-digit YYMM sheet names (e.g., '2612', '2701') while supporting any sheet name
    ordered_sheets = sorted(
        wb.sheetnames,
        key=lambda s: (0 if re.fullmatch(r"\d{4}", s.strip()) else 1),
    )
    for sn in ordered_sheets:
        ws = wb[sn]
        top_rows = list(ws.iter_rows(min_row=1, max_row=10, max_col=40, values_only=True))
        found = _find_natuna_matrix_header(top_rows)
        if found:
            day_header_row_idx, _station_col, day_col_map = found
            sug_year = None
            sug_month = None
            conflicts = []
            m_yymm = re.fullmatch(r"(\d{2})(\d{2})", sn.strip())
            if m_yymm:
                yy, mm = int(m_yymm.group(1)), int(m_yymm.group(2))
                if 1 <= mm <= 12:
                    sug_year = 2000 + yy
                    sug_month = mm
                    conflicts.append(
                        f"Nama worksheet '{sn}' terdeteksi sebagai kandidat periode {INDONESIAN_MONTHS[mm - 1]} {sug_year}, "
                        "namun belum terverifikasi. Operator wajib mengonfirmasi bulan dan tahun."
                    )
            else:
                top_text = " ".join(
                    str(c).strip()
                    for r in top_rows[: day_header_row_idx + 1]
                    for c in (r or [])
                    if c is not None
                )
                m_yr = re.search(r"\b(20\d{2})\b", top_text)
                if m_yr:
                    sug_year = int(m_yr.group(1))
                sug_month = MONTH_NAME_TO_NUM.get(sn.strip().lower())
                if not sug_month:
                    for m_name, m_num in MONTH_NAME_TO_NUM.items():
                        if len(m_name) >= 4 and re.search(rf"\b{m_name}\b", top_text.lower()):
                            sug_month = m_num
                            break

            max_day_col = max(day_col_map.values()) if day_col_map else 31
            return {
                "template_kind": "RAW_NATUNA",
                "template_label": f"Template Mentah Natuna (Matriks Stasiun × Tanggal 1–{max_day_col})",
                "is_raw": True,
                "target_sheet": sn,
                "period_confirmation_required": True,
                "suggested_year": sug_year,
                "suggested_month": sug_month,
                "suggested_dasarian": None,
                "metadata_conflicts": conflicts,
                "confidence": "HIGH",
            }
    return None


def _inspect_legacy_template(wb) -> Optional[Dict[str, Any]]:
    for sn in wb.sheetnames:
        if sn.strip().lower() == "data_pos_hujan":
            return {
                "template_kind": "LEGACY_BINTAN_XLSM",
                "template_label": "Template Gabungan Bintan + Tanjungpinang (Data_Pos_Hujan)",
                "is_raw": False,
                "target_sheet": sn,
                "period_confirmation_required": False,
                "suggested_year": None,
                "suggested_month": None,
                "suggested_dasarian": None,
                "metadata_conflicts": [],
                "confidence": "HIGH",
            }
    matched_legacy_sheets = 0
    for sn in wb.sheetnames[:10]:
        ws = wb[sn]
        for r in ws.iter_rows(min_row=1, max_row=2, max_col=4, values_only=True):
            hdr = [str(c).strip().lower() if c is not None else "" for c in (r or [])]
            if len(hdr) >= 2 and hdr[0] in ("tanggal", "date", "tanggal input") and (
                hdr[1] in ("ch", "curah_hujan", "curah hujan", "rainfall", "rr") or "ch" in hdr[1]
            ):
                matched_legacy_sheets += 1
                break
    if matched_legacy_sheets >= 1:
        return {
            "template_kind": "LEGACY_MULTI_SHEET",
            "template_label": f"Template Lama Multi-Sheet ({len(wb.sheetnames)} sheet)",
            "is_raw": False,
            "target_sheet": wb.sheetnames[0],
            "period_confirmation_required": False,
            "suggested_year": None,
            "suggested_month": None,
            "suggested_dasarian": None,
            "metadata_conflicts": [],
            "confidence": "HIGH",
        }
    return None


def _normalize_bmkgsoft_station_id(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, bool):
        return ""
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        return str(int(val)) if val.is_integer() else str(val).strip().upper()
    s = str(val).strip().upper()
    if s.endswith(".0") and s[:-2].isdigit():
        s = s[:-2]
    return s


def _find_arg_bmkgsoft_header(wb) -> Optional[Tuple[str, int, Dict[str, int]]]:
    """
    Locates the BMKGSoft 10-minute ARG export header on sheet 'Worksheet' (fallback: first sheet).
    Required columns (case-insensitive, trimmed):
      ID Stasiun, Nama Stasiun, Lattitude/Latitude, Longitude, Tanggal, rr, rr_flag
    """
    if not wb.sheetnames:
        return None
    target_sheet = wb.sheetnames[0]
    for sname in wb.sheetnames:
        if sname.strip().lower() == "worksheet":
            target_sheet = sname
            break

    ws = wb[target_sheet]
    for row_idx, row_vals in enumerate(ws.iter_rows(min_row=1, max_row=5, max_col=30, values_only=True), start=1):
        col_map: Dict[str, int] = {}
        for col_idx, v in enumerate(row_vals or (), start=1):
            if v is None:
                continue
            norm = " ".join(str(v).strip().lower().split())
            if norm in ("id stasiun", "nama stasiun", "lattitude", "latitude", "longitude", "tanggal", "rr", "rr_flag"):
                key = "latitude" if norm in ("lattitude", "latitude") else norm
                if key not in col_map:
                    col_map[key] = col_idx
        required = {"id stasiun", "nama stasiun", "latitude", "longitude", "tanggal", "rr", "rr_flag"}
        if required.issubset(col_map.keys()):
            return target_sheet, row_idx, col_map
    return None


def _inspect_arg_bmkgsoft_10min(wb) -> Optional[Dict[str, Any]]:
    found = _find_arg_bmkgsoft_header(wb)
    if not found:
        return None
    sheet_name, header_row, col_map = found
    ws = wb[sheet_name]

    bmkg_id = ""
    bmkg_name = ""
    for r in range(header_row + 1, min(header_row + 25, (ws.max_row or 0) + 1)):
        rid = _normalize_bmkgsoft_station_id(ws.cell(r, col_map["id stasiun"]).value)
        rname = ws.cell(r, col_map["nama stasiun"]).value
        if rid:
            bmkg_id = rid
            bmkg_name = str(rname).strip() if rname is not None else rid
            break

    mapped_sid = ARG_BMKGSOFT_ID_MAP.get(bmkg_id)
    is_canonical = mapped_sid is not None
    metadata_conflicts: List[str] = []
    if bmkg_id and not is_canonical:
        label = f"BMKGSoft ARG Non-Kanonikal ({bmkg_id} — {bmkg_name}, Diabaikan)"
        metadata_conflicts.append(
            f"{bmkg_id} ({bmkg_name}) tidak termasuk 5 pos ARG resmi DSS-PIK dan diabaikan."
        )
    elif bmkg_id:
        label = f"BMKGSoft ARG 10-Menitan ({bmkg_id} — {bmkg_name})"
    else:
        label = "BMKGSoft ARG 10-Menitan"

    return {
        "template_kind": "ARG_BMKGSOFT_10MIN",
        "template_label": label,
        "is_raw": False,
        "target_sheet": sheet_name,
        "period_confirmation_required": False,
        "suggested_year": None,
        "suggested_month": None,
        "suggested_dasarian": None,
        "bmkgsoft_station_id": bmkg_id or None,
        "bmkgsoft_station_name": bmkg_name or None,
        "mapped_station_id": mapped_sid,
        "is_canonical_arg": is_canonical,
        "metadata_conflicts": metadata_conflicts,
        "confidence": "HIGH",
    }


def detect_rainfall_template(
    file_bytes: bytes,
    filename: str,
    regency_code: str,
) -> Dict[str, Any]:
    """
    Automatic Template Detection Engine (structure-based, never relies solely on filename).
    Evaluates regency support matrix and saved persistent profiles.
    """
    rc = regency_code.strip().upper()
    if rc not in REGENCY_REGISTRY:
        raise ValueError(f"Wilayah '{regency_code}' tidak dikenali.")
    reg_cfg = REGENCY_REGISTRY[rc]

    fn_low = filename.lower()
    if fn_low.endswith(".xls") and not fn_low.endswith(".xlsx") and not fn_low.endswith(".xlsm"):
        return {
            "filename": filename,
            "status": "UNSUPPORTED_FORMAT",
            "template_kind": None,
            "template_label": "Format .xls (BIFF) tidak didukung",
            "is_raw": False,
            "error_reason": "Format Excel biner lama (.xls) tidak didukung oleh openpyxl. Simpan ulang sebagai .xlsx atau .xlsm.",
            "metadata_conflicts": [],
        }

    try:
        wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
    except Exception as exc:
        return {
            "filename": filename,
            "status": "CORRUPT_FILE",
            "template_kind": None,
            "template_label": "Berkas rusak / tidak dapat dibaca",
            "is_raw": False,
            "error_reason": f"Gagal membuka workbook Excel: {exc}",
            "metadata_conflicts": [],
        }

    try:
        fingerprint = _compute_structure_fingerprint(wb)
        sheetnames = list(wb.sheetnames)
        first_ws = wb[sheetnames[0]] if sheetnames else None
        preview_grid = _extract_sheet_preview(first_ws) if first_ws else []

        # Ordered structural detectors:
        # 0. BMKGSoft ARG 10-minute export (distinct 7-column header signature)
        # 1. Explicit Bintan Macro (Data_Pos_Hujan) FIRST so its Col-B vertical dates never collide with Lingga raw
        # 2. Lingga Cumulative Multi-Sheet Google Sheets export (strict 3-col: Tanggal | Pos Hujan | Curah Hujan (mm))
        # 3. Specific raw formats (Karimun, Anambas, Natuna, Legacy Lingga horizontal)
        # 4. Legacy multi-sheet
        has_bintan_sheet = any(s.strip().lower() == "data_pos_hujan" for s in sheetnames)
        detected = (
            _inspect_arg_bmkgsoft_10min(wb)
            or (_inspect_legacy_template(wb) if has_bintan_sheet else None)
            or _inspect_lingga_cumulative_multisheet(wb)
            or _inspect_karimun_raw(wb)
            or _inspect_anambas_raw(wb)
            or _inspect_natuna_raw(wb)
            or _inspect_lingga_raw(wb)
            or _inspect_legacy_template(wb)
        )

        # Fallback to saved persistent custom profile by structure fingerprint
        if not detected:
            saved_prof = _find_profile_by_fingerprint(rc, fingerprint)
            if saved_prof:
                detected = {
                    "template_kind": "CUSTOM_MAPPED",
                    "profile_id": saved_prof["profile_id"],
                    "template_label": f"Profil Kustom Tersimpan: {saved_prof['profile_name']}",
                    "is_raw": True,
                    "target_sheet": saved_prof["sheet_rules"].get("sheet_name") or sheetnames[0],
                    "period_confirmation_required": True,
                    "suggested_year": None,
                    "suggested_month": None,
                    "suggested_dasarian": None,
                    "metadata_conflicts": [],
                    "confidence": "HIGH",
                }

        if not detected:
            return {
                "filename": filename,
                "status": "NEEDS_MAPPING",
                "template_kind": None,
                "template_label": "Format belum dikenali (Memerlukan Mapping Wizard)",
                "is_raw": True,
                "structure_fingerprint": fingerprint,
                "sheetnames": sheetnames,
                "preview_grid": preview_grid,
                "error_reason": "Struktur workbook tidak cocok dengan 4 template mentah, template lama, maupun profil tersimpan. Gunakan Mapping Wizard.",
                "metadata_conflicts": [],
            }

        # Enforce Regency Support Matrix
        tk = detected["template_kind"]
        if rc == "ARG" and tk != "ARG_BMKGSOFT_10MIN" and tk != "CUSTOM_MAPPED":
            return {
                "filename": filename,
                "status": "REGENCY_TEMPLATE_MISMATCH",
                "template_kind": tk,
                "template_label": detected["template_label"],
                "is_raw": bool(detected.get("is_raw", False)),
                "structure_fingerprint": fingerprint,
                "sheetnames": sheetnames,
                "error_reason": (
                    f"Wilayah {reg_cfg['label']} hanya mendukung berkas Excel BMKGSoft 10-menitan (access_data_*.xlsx). "
                    f"Berkas terdeteksi sebagai {detected['template_label']}."
                ),
                "metadata_conflicts": detected.get("metadata_conflicts", []),
            }

        if rc != "ARG" and tk == "ARG_BMKGSOFT_10MIN":
            return {
                "filename": filename,
                "status": "REGENCY_TEMPLATE_MISMATCH",
                "template_kind": tk,
                "template_label": detected["template_label"],
                "is_raw": False,
                "structure_fingerprint": fingerprint,
                "sheetnames": sheetnames,
                "error_reason": (
                    f"Berkas terdeteksi sebagai {detected['template_label']}. "
                    f"Pilih wilayah 'Pos ARG' untuk mengunggah data ARG."
                ),
                "metadata_conflicts": detected.get("metadata_conflicts", []),
            }

        if rc != "LINGGA" and tk == "RAW_LINGGA_CUMULATIVE":
            return {
                "filename": filename,
                "status": "REGENCY_TEMPLATE_MISMATCH",
                "template_kind": tk,
                "template_label": detected["template_label"],
                "is_raw": False,
                "structure_fingerprint": fingerprint,
                "sheetnames": sheetnames,
                "error_reason": (
                    f"Berkas terdeteksi sebagai {detected['template_label']}. "
                    f"Pilih wilayah 'Kabupaten Lingga (Dabo Singkep)' untuk mengunggah data ini."
                ),
                "metadata_conflicts": detected.get("metadata_conflicts", []),
            }

        if detected["is_raw"] and not reg_cfg["supports_raw"]:
            return {
                "filename": filename,
                "status": "UNSUPPORTED_FOR_REGENCY",
                "template_kind": tk,
                "template_label": detected["template_label"],
                "is_raw": True,
                "structure_fingerprint": fingerprint,
                "sheetnames": sheetnames,
                "error_reason": (
                    f"Wilayah {reg_cfg['label']} saat ini hanya mendukung Template Lama (legacy). "
                    f"Berkas terdeteksi sebagai {detected['template_label']}."
                ),
                "metadata_conflicts": detected.get("metadata_conflicts", []),
            }

        accepted_raw = set(reg_cfg.get("accepted_raw_template_kinds") or [])
        if reg_cfg.get("raw_template_kind"):
            accepted_raw.add(reg_cfg["raw_template_kind"])
        if detected["is_raw"] and tk != "CUSTOM_MAPPED" and accepted_raw and tk not in accepted_raw:
            return {
                "filename": filename,
                "status": "REGENCY_TEMPLATE_MISMATCH",
                "template_kind": tk,
                "template_label": detected["template_label"],
                "is_raw": True,
                "structure_fingerprint": fingerprint,
                "sheetnames": sheetnames,
                "error_reason": (
                    f"Format berkas terdeteksi sebagai {detected['template_label']}, "
                    f"tidak sesuai dengan wilayah terpilih ({reg_cfg['label']})."
                ),
                "metadata_conflicts": detected.get("metadata_conflicts", []),
            }

        return {
            "filename": filename,
            "status": "DETECTED",
            "structure_fingerprint": fingerprint,
            "sheetnames": sheetnames,
            "preview_grid": preview_grid,
            **detected,
        }
    finally:
        wb.close()


# ==============================================================================
# 5. FOUR RAW EXCEL PARSERS + CUSTOM PROFILE PARSER + LEGACY ADAPTER
# ==============================================================================
def _is_summary_text(val: Any) -> bool:
    if val is None:
        return False
    low = str(val).strip().lower()
    return any(low.startswith(k) or f" {k}" in low for k in SUMMARY_ROW_KEYWORDS)


def _parse_day_number(val: Any, target_year: int, target_month: int) -> Optional[date]:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        if pd.isna(val):
            return None
        d_int = int(val)
        last_d = calendar.monthrange(target_year, target_month)[1]
        if 1 <= d_int <= last_d:
            return date(target_year, target_month, d_int)
        return None
    s = str(val).strip()
    if re.fullmatch(r"\d{1,2}", s):
        d_int = int(s)
        last_d = calendar.monthrange(target_year, target_month)[1]
        if 1 <= d_int <= last_d:
            return date(target_year, target_month, d_int)
    try:
        dt = pd.to_datetime(s, errors="coerce")
        if pd.notnull(dt):
            return dt.date()
    except Exception:
        pass
    return None


def parse_raw_karimun(
    file_bytes: bytes,
    filename: str,
    year: int,
    month: int,
    dasarian: Optional[int],
    regency_stations: List[Dict[str, Any]],
    db_aliases: Dict[str, str],
    station_overrides: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """
    Parser for Karimun Raw Workbook:
    - Lembar1 / Lembar2 (skip empty sheets)
    - Multi-station vertical blocks identified by 'No. Stasiun Hujan'
    - Dynamic station count (no hardcoding to 7)
    - Vertical dates, CH values in adjacent column
    - Partial-period import: blank cells / missing days do NOT create records
    """
    wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
    master = get_master_station_lookup()
    start_bound, end_bound = (
        _compute_dasarian_bounds(year, month, dasarian)
        if dasarian in (1, 2, 3)
        else (date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1]))
    )

    entries: List[Dict[str, Any]] = []
    unmapped_stations: List[Dict[str, Any]] = []
    anomalies: List[Dict[str, Any]] = []
    recognized_sids: Set[str] = set()
    out_of_range = 0
    seen_keys: Set[Tuple[str, str]] = set()

    for sn in wb.sheetnames:
        ws = wb[sn]
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            continue

        # Locate all station blocks by scanning for 'No. Stasiun Hujan'
        block_starts: List[Tuple[int, int]] = []  # (row_idx, col_idx)
        for r_idx, row in enumerate(rows):
            for c_idx, cell in enumerate(row or []):
                if cell is not None and "no. stasiun hujan" in str(cell).strip().lower():
                    block_starts.append((r_idx, c_idx))

        if not block_starts:
            continue

        # Group blocks by column band so side-by-side or stacked blocks both work
        col_groups: Dict[int, List[int]] = {}
        for r_idx, c_idx in block_starts:
            col_groups.setdefault(c_idx, []).append(r_idx)

        for base_col, r_indices in col_groups.items():
            r_indices.sort()
            for idx_pos, start_r in enumerate(r_indices):
                end_r = r_indices[idx_pos + 1] if idx_pos + 1 < len(r_indices) else len(rows)

                # Extract station code & name near start_r
                raw_code = ""
                raw_name = ""
                for dr in range(0, min(4, end_r - start_r)):
                    row = rows[start_r + dr]
                    label = str(row[base_col]).strip().lower() if base_col < len(row) and row[base_col] is not None else ""
                    val_candidates = [
                        str(row[c]).strip()
                        for c in range(base_col + 1, min(len(row), base_col + 5))
                        if row[c] is not None and str(row[c]).strip() not in ("", ":")
                    ]
                    if "no. stasiun" in label and val_candidates:
                        raw_code = val_candidates[0]
                    elif ("nama" in label or "pos" in label or "stasiun" in label or "tempat" in label) and "no." not in label and val_candidates:
                        raw_name = val_candidates[0]

                sid, method = match_station_for_regency(
                    "KARIMUN", raw_code, raw_name, regency_stations, db_aliases, station_overrides
                )
                if not sid:
                    unmapped_stations.append({
                        "sheet": sn,
                        "source_code": raw_code,
                        "source_name": raw_name or f"Block@R{start_r + 1}C{base_col + 1}",
                        "reason": method,
                    })
                    continue
                recognized_sids.add(sid)

                # Find date header row inside block
                date_col = base_col
                ch_col = base_col + 1
                data_start = start_r + 2
                for r_i in range(start_r + 1, min(start_r + 8, end_r)):
                    row = rows[r_i]
                    for c_i in range(base_col, min(len(row), base_col + 5)):
                        txt = str(row[c_i]).strip().lower() if row[c_i] is not None else ""
                        if txt in ("tgl", "tanggal", "date"):
                            date_col = c_i
                            data_start = r_i + 1
                        elif any(k in txt for k in ("ch", "curah hujan", "hujan", "mm", "rr")):
                            ch_col = c_i

                for r_i in range(data_start, end_r):
                    row = rows[r_i]
                    if not row or date_col >= len(row):
                        continue
                    raw_d = row[date_col]
                    if _is_summary_text(raw_d):
                        break
                    d_obj = _parse_day_number(raw_d, year, month)
                    if not d_obj:
                        continue
                    if d_obj < start_bound or d_obj > end_bound:
                        out_of_range += 1
                        continue

                    raw_v = row[ch_col] if ch_col < len(row) else None
                    rf_mm, obs_status, orig_sym = normalize_rainfall_value(raw_v, "RAW_KARIMUN", blank_as_missing=True)
                    if obs_status == "NOT_PROVIDED":
                        continue

                    obs_str = d_obj.isoformat()
                    if (sid, obs_str) in seen_keys:
                        anomalies.append({"sheet": sn, "row": r_i + 1, "type": "DUPLICATE_KEY", "station_id": sid, "date": obs_str})
                        continue
                    seen_keys.add((sid, obs_str))

                    p_id, p_lbl, _, _, _ = date_to_dasarian_info(d_obj)
                    entries.append({
                        "station_id": sid,
                        "station_name": master[sid]["station_name"],
                        "kabupaten": master[sid]["kabupaten"],
                        "observation_date": obs_str,
                        "rainfall_mm": rf_mm,
                        "obs_status": obs_status,
                        "original_symbol": orig_sym,
                        "period_id": p_id,
                        "period_label": p_lbl,
                        "source_file": filename,
                        "template_kind": "RAW_KARIMUN",
                    })
    wb.close()
    return {
        "entries": entries,
        "recognized_stations": sorted(recognized_sids),
        "unmapped_stations": unmapped_stations,
        "anomalies": anomalies,
        "out_of_range_count": out_of_range,
        "value_convention_label": CONVENTION_ZERO_HTH_8888_TTU,
    }


def parse_lingga_cumulative_multisheet(
    file_bytes: bytes,
    filename: str,
    regency_stations: List[Dict[str, Any]],
    db_aliases: Dict[str, str],
    station_overrides: Optional[Dict[str, str]] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    year: Optional[int] = None,
    month: Optional[int] = None,
    dasarian: Optional[int] = None,
    filter_mode: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Parser for Kabupaten Lingga Cumulative Multi-Sheet Google Sheets `.xlsx` export (`pos hujan.xlsx`):
      - Strictly parses ONLY 3-column station sheets (`Tanggal | Pos Hujan | Curah Hujan (mm)` / `Curah Hujan`)
        and strictly ignores analytical/reference sheets (`Log_Anomali_Harian`, `Verifikasi_Dasarian`,
        `Korelasi_ENSO`, `Index_Nino34`, `MJO_JMA`, `Ref_*`, `Lag_Cor_*`).
      - Case-insensitive station resolution via sheet name first + cross-checked against `Pos Hujan` column.
      - Reuses canonical Sprint 3.3 normalization:
          * 0 / 0.0 -> OBSERVED_ZERO (0.0 mm, valid dry)
          * > 0 (excl. 8888, 9999) -> OBSERVED_VALID
          * 8888 / 8888.0 / '8888' / 'TTU' -> TTU (0.0 mm, symbol 'TTU')
          * 9999 / 9999.0 / '9999' -> MISSING (None, symbol '9999')
      - Respects optional date-range (`start_date`..`end_date`) or dasarian (`year`/`month`/`dasarian`) filter;
        uneven end dates across stations are preserved gracefully without fabricating missing trailing rows.
      - Deduplicates accidental duplicate `(station_id, observation_date)` within a sheet by keeping the
        last non-empty value and recording a clear preview warning.
    """
    wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
    master = get_master_station_lookup()

    # Determine optional date filter bounds
    d_start_bound: Optional[date] = None
    d_end_bound: Optional[date] = None
    s_clean = (start_date or "").strip()
    e_clean = (end_date or "").strip()
    fmode = (filter_mode or "").strip().upper()

    if s_clean or e_clean:
        if s_clean:
            d_start_bound = date.fromisoformat(s_clean)
        if e_clean:
            d_end_bound = date.fromisoformat(e_clean)
        if d_start_bound and d_end_bound and d_start_bound > d_end_bound:
            raise ValueError("Tanggal mulai filter tidak boleh lebih besar dari tanggal akhir.")
    elif fmode == "ALL":
        d_start_bound = None
        d_end_bound = None
    elif (fmode == "DASARIAN" or fmode == "") and year is not None and month is not None:
        yr_i, mo_i = int(year), int(month)
        if dasarian in (1, 2, 3):
            d_start_bound, d_end_bound = _compute_dasarian_bounds(yr_i, mo_i, int(dasarian))
        else:
            d_start_bound = date(yr_i, mo_i, 1)
            d_end_bound = date(yr_i, mo_i, calendar.monthrange(yr_i, mo_i)[1])

    entries: List[Dict[str, Any]] = []
    unmapped_stations: List[Dict[str, Any]] = []
    anomalies: List[Dict[str, Any]] = []
    duplicate_warnings: List[str] = []
    recognized_sids: Set[str] = set()
    detected_station_sheets: List[str] = []
    ignored_sheets: List[str] = []
    station_date_ranges: Dict[str, Dict[str, Any]] = {}
    out_of_range = 0
    zero_means_ttu = False
    value_convention_label = CONVENTION_ZERO_HTH_8888_TTU

    try:
        # Context-aware symbol convention pre-scan across all detected station sheets
        raw_scan_vals: List[Any] = []
        for sn in wb.sheetnames:
            ws_scan = wb[sn]
            if not _is_lingga_cumulative_station_sheet(ws_scan, sn):
                continue
            for row in ws_scan.iter_rows(min_row=2, max_col=3, values_only=True):
                if row and len(row) > 2 and row[2] is not None:
                    raw_scan_vals.append(row[2])
        zero_means_ttu, value_convention_label, _ = detect_rainfall_symbol_convention(
            raw_scan_vals, default_zero_means_ttu=False
        )

        for sn in wb.sheetnames:
            ws = wb[sn]
            if not _is_lingga_cumulative_station_sheet(ws, sn):
                ignored_sheets.append(sn)
                continue

            detected_station_sheets.append(sn)
            rows = list(ws.iter_rows(min_row=2, max_col=3, values_only=True))

            # Resolve canonical Lingga station_id case-insensitively: sheet name first
            sheet_sid, sheet_method = match_station_for_regency(
                "LINGGA", None, sn, regency_stations, db_aliases, station_overrides
            )

            # Fallback to first non-empty Pos Hujan value if sheet name did not match directly
            if not sheet_sid:
                for row in rows:
                    if not row or len(row) < 2 or row[1] is None:
                        continue
                    pos_txt = str(row[1]).strip()
                    if not pos_txt:
                        continue
                    cand_sid, cand_method = match_station_for_regency(
                        "LINGGA", None, pos_txt, regency_stations, db_aliases, station_overrides
                    )
                    if cand_sid:
                        sheet_sid, sheet_method = cand_sid, cand_method
                        break

            if not sheet_sid:
                unmapped_stations.append({
                    "sheet": sn,
                    "source_code": "",
                    "source_name": sn,
                    "reason": sheet_method,
                })
                continue

            recognized_sids.add(sheet_sid)
            stn_info = master[sheet_sid]
            sheet_entries_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
            sheet_dup_dates: List[str] = []

            for r_offset, row in enumerate(rows, start=2):
                if not row:
                    continue
                raw_date = row[0] if len(row) > 0 else None
                raw_pos = row[1] if len(row) > 1 else None
                raw_val = row[2] if len(row) > 2 else None

                # Skip fully empty trailing rows cleanly
                if (
                    (raw_date is None or str(raw_date).strip() == "")
                    and (raw_pos is None or str(raw_pos).strip() == "")
                    and (raw_val is None or str(raw_val).strip() == "")
                ):
                    continue

                d_obj = _parse_cumulative_date(raw_date)
                if d_obj is None:
                    continue

                # Cross-check Pos Hujan column value (case-insensitive) if populated
                if raw_pos is not None and str(raw_pos).strip():
                    pos_txt = str(raw_pos).strip()
                    row_sid, _ = match_station_for_regency(
                        "LINGGA", None, pos_txt, regency_stations, db_aliases, station_overrides
                    )
                    if row_sid and row_sid != sheet_sid:
                        anomalies.append({
                            "sheet": sn,
                            "row": r_offset,
                            "type": "STATION_NAME_MISMATCH",
                            "station_id": sheet_sid,
                            "row_pos_hujan": pos_txt,
                            "date": d_obj.isoformat(),
                        })

                # Apply selected period / date range filter
                if d_start_bound and d_obj < d_start_bound:
                    out_of_range += 1
                    continue
                if d_end_bound and d_obj > d_end_bound:
                    out_of_range += 1
                    continue

                # Skip blank rainfall cells gracefully so uneven/unentered trailing dates do NOT fabricate MISSING
                if raw_val is None or (isinstance(raw_val, str) and raw_val.strip() == ""):
                    continue

                # Canonical Sprint 3.3 / 3.5 sentinel checks + context-aware normalizer
                if is_bmkg_8888_sentinel(raw_val, str(raw_val)):
                    rf_mm, obs_status, orig_sym = 0.0, "TTU", "TTU"
                elif is_bmkg_9999_sentinel(raw_val, str(raw_val)):
                    rf_mm, obs_status, orig_sym = None, "MISSING", "9999"
                else:
                    rf_mm, obs_status, orig_sym = normalize_rainfall_value(
                        raw_val,
                        "RAW_LINGGA",
                        blank_as_missing=False,
                        zero_means_ttu=zero_means_ttu,
                    )
                    if obs_status == "NOT_PROVIDED":
                        continue
                    if obs_status == "OBSERVED_ZERO":
                        orig_sym = "-" if zero_means_ttu else "0"
                    elif obs_status == "MISSING":
                        orig_sym = "9999"

                obs_str = d_obj.isoformat()
                p_id, p_lbl, _, _, _ = date_to_dasarian_info(d_obj)
                entry_obj = {
                    "station_id": sheet_sid,
                    "station_name": stn_info["station_name"],
                    "kabupaten": stn_info["kabupaten"],
                    "observation_date": obs_str,
                    "rainfall_mm": rf_mm,
                    "obs_status": obs_status,
                    "original_symbol": orig_sym,
                    "period_id": p_id,
                    "period_label": p_lbl,
                    "source_file": filename,
                    "source_sheet": sn,
                    "template_kind": "RAW_LINGGA_CUMULATIVE",
                }

                key = (sheet_sid, obs_str)
                if key in sheet_entries_map:
                    # Keep last non-empty value & record preview warning
                    sheet_dup_dates.append(obs_str)
                    anomalies.append({
                        "sheet": sn,
                        "row": r_offset,
                        "type": "DUPLICATE_DATE_DEDUP_LAST",
                        "station_id": sheet_sid,
                        "date": obs_str,
                    })
                sheet_entries_map[key] = entry_obj

            sheet_entries = list(sheet_entries_map.values())
            entries.extend(sheet_entries)

            if sheet_dup_dates:
                uniq_dups = sorted(set(sheet_dup_dates))
                duplicate_warnings.append(
                    f"Sheet '{sn}' ({stn_info['station_name']}): ditemukan {len(sheet_dup_dates)} baris tanggal duplikat "
                    f"({', '.join(uniq_dups[:5])}{'...' if len(uniq_dups) > 5 else ''}); nilai terakhir yang tidak kosong dipakai."
                )

            if sheet_entries:
                s_dates = sorted(e["observation_date"] for e in sheet_entries)
                station_date_ranges[sheet_sid] = {
                    "station_id": sheet_sid,
                    "station_name": stn_info["station_name"],
                    "sheet_name": sn,
                    "start": s_dates[0],
                    "end": s_dates[-1],
                    "records_count": len(sheet_entries),
                }
    finally:
        wb.close()

    # Identify any master Lingga station not present in this workbook (e.g., 8th station ARG Singkep)
    missing_master_stations = [
        {
            "station_id": s["station_id"],
            "station_name": s["station_name"],
            "is_arg": bool(s.get("is_arg", False)),
        }
        for s in regency_stations
        if s["station_id"].upper() not in recognized_sids
    ]

    return {
        "entries": entries,
        "recognized_stations": sorted(recognized_sids),
        "unmapped_stations": unmapped_stations,
        "anomalies": anomalies,
        "out_of_range_count": out_of_range,
        "ignored_sheets": ignored_sheets,
        "detected_station_sheets": detected_station_sheets,
        "duplicate_warnings": duplicate_warnings,
        "station_date_ranges": station_date_ranges,
        "missing_master_stations": missing_master_stations,
        "zero_means_ttu": zero_means_ttu,
        "value_convention_label": value_convention_label,
    }


def parse_raw_lingga(
    file_bytes: bytes,
    filename: str,
    year: int,
    month: int,
    dasarian: Optional[int],
    regency_stations: List[Dict[str, Any]],
    db_aliases: Dict[str, str],
    station_overrides: Optional[Dict[str, str]] = None,
    target_sheet: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Parser for Lingga / Dabo Singkep Raw Workbook:
    - Multi-row headers & merged cells
    - Dates vertically in col B (idx 1)
    - Horizontal stations in cols C..J (dynamically bounded before Dasarian marker column)
    - Ignores Dasarian marker col and bottom accumulation table
    - Symbols: 0->OBSERVED_ZERO, '-'->MISSING, 8888->TTU, 9999->MISSING
    """
    wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
    sn = target_sheet if target_sheet in wb.sheetnames else wb.sheetnames[0]
    ws = wb[sn]
    rows = list(ws.iter_rows(values_only=True))
    master = get_master_station_lookup()

    start_bound, end_bound = (
        _compute_dasarian_bounds(year, month, dasarian)
        if dasarian in (1, 2, 3)
        else (date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1]))
    )

    # Locate header row with Tanggal in col B (idx 1)
    header_row_idx = 0
    for r_idx, row in enumerate(rows[:12]):
        val_b = str(row[1]).strip().lower() if len(row) > 1 and row[1] is not None else ""
        if "tgl" in val_b or "tanggal" in val_b:
            header_row_idx = r_idx
            break

    # Collect station columns starting at col C (idx 2) until Dasarian/Akumulasi column
    col_station_map: Dict[int, str] = {}
    unmapped_stations: List[Dict[str, Any]] = []
    recognized_sids: Set[str] = set()

    max_cols = max((len(r) for r in rows[header_row_idx:header_row_idx + 3]), default=0)
    for c_idx in range(2, max_cols):
        # Combine multi-row header text for this column
        hdr_parts = []
        for hr in range(header_row_idx, min(header_row_idx + 3, len(rows))):
            v = rows[hr][c_idx] if c_idx < len(rows[hr]) else None
            if v is not None and str(v).strip():
                hdr_parts.append(str(v).strip())
        hdr_text = " ".join(hdr_parts).strip()
        if not hdr_text:
            continue
        low = hdr_text.lower()
        if any(k in low for k in ("dasarian", "jumlah", "total", "rata", "akumulasi", "keterangan")):
            continue

        sid, method = match_station_for_regency(
            "LINGGA", hdr_text, hdr_text, regency_stations, db_aliases, station_overrides
        )
        if sid:
            col_station_map[c_idx] = sid
            recognized_sids.add(sid)
        else:
            unmapped_stations.append({"sheet": sn, "source_code": "", "source_name": hdr_text, "reason": method})

    entries: List[Dict[str, Any]] = []
    anomalies: List[Dict[str, Any]] = []
    seen_keys: Set[Tuple[str, str]] = set()
    out_of_range = 0

    for r_idx in range(header_row_idx + 1, len(rows)):
        row = rows[r_idx]
        if not row or len(row) <= 1:
            continue
        raw_d = row[1]
        if _is_summary_text(raw_d) or (len(row) > 0 and _is_summary_text(row[0])):
            break  # Stop at bottom accumulation table
        d_obj = _parse_day_number(raw_d, year, month)
        if not d_obj:
            continue
        if d_obj < start_bound or d_obj > end_bound:
            out_of_range += 1
            continue

        obs_str = d_obj.isoformat()
        p_id, p_lbl, _, _, _ = date_to_dasarian_info(d_obj)
        for c_idx, sid in col_station_map.items():
            raw_v = row[c_idx] if c_idx < len(row) else None
            rf_mm, obs_status, orig_sym = normalize_rainfall_value(raw_v, "RAW_LINGGA", blank_as_missing=True)
            if obs_status == "NOT_PROVIDED":
                continue
            if (sid, obs_str) in seen_keys:
                anomalies.append({"sheet": sn, "row": r_idx + 1, "type": "DUPLICATE_KEY", "station_id": sid, "date": obs_str})
                continue
            seen_keys.add((sid, obs_str))
            entries.append({
                "station_id": sid,
                "station_name": master[sid]["station_name"],
                "kabupaten": master[sid]["kabupaten"],
                "observation_date": obs_str,
                "rainfall_mm": rf_mm,
                "obs_status": obs_status,
                "original_symbol": orig_sym,
                "period_id": p_id,
                "period_label": p_lbl,
                "source_file": filename,
                "template_kind": "RAW_LINGGA",
            })

    wb.close()
    return {
        "entries": entries,
        "recognized_stations": sorted(recognized_sids),
        "unmapped_stations": unmapped_stations,
        "anomalies": anomalies,
        "out_of_range_count": out_of_range,
        "value_convention_label": CONVENTION_ZERO_HTH_8888_TTU,
    }


def parse_raw_natuna(
    file_bytes: bytes,
    filename: str,
    year: int,
    month: int,
    dasarian: Optional[int],
    regency_stations: List[Dict[str, Any]],
    db_aliases: Dict[str, str],
    station_overrides: Optional[Dict[str, str]] = None,
    target_sheet: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Parser for Natuna Raw Workbook (supports both wide-matrix YYMM format e.g. sheet '2612'
    with blank Row 1 / header Row 2 'Lokasi Pos | 1..31 | Akumulasi | Hari Hujan | Terakhir hujan'
    and legacy Natuna matrix sheets):
    - Dynamic header row detection (Rows 1..10) & station column detection
    - Strict sequential integer day columns 1..days_in_month (trailing summary columns ignored)
    - Context-aware symbol convention detection: '-' -> OBSERVED_ZERO (HTH), 0 -> TTU (default),
      or 0 -> OBSERVED_ZERO & 8888 -> TTU if file uses 8888 without '-'.
    - Respects Dasarian I/II/III, Full Bulan, and optional explicit start_date/end_date filters.
    """
    wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
    sn = target_sheet if target_sheet in wb.sheetnames else wb.sheetnames[0]
    ws = wb[sn]
    rows = list(ws.iter_rows(values_only=True))
    master = get_master_station_lookup()

    last_day_of_month = calendar.monthrange(year, month)[1]
    if start_date or end_date:
        start_bound = date.fromisoformat(start_date) if start_date else date(year, month, 1)
        end_bound = date.fromisoformat(end_date) if end_date else date(year, month, last_day_of_month)
    elif dasarian in (1, 2, 3):
        start_bound, end_bound = _compute_dasarian_bounds(year, month, dasarian)
    else:
        start_bound, end_bound = date(year, month, 1), date(year, month, last_day_of_month)

    found_hdr = _find_natuna_matrix_header(rows)
    if not found_hdr:
        wb.close()
        raise ValueError(
            f"Header matriks harian Natuna (kolom Lokasi Pos dan tanggal 1..31) tidak ditemukan pada sheet '{sn}'."
        )
    day_header_row, station_col, day_col_map = found_hdr

    entries: List[Dict[str, Any]] = []
    unmapped_stations: List[Dict[str, Any]] = []
    anomalies: List[Dict[str, Any]] = []
    recognized_sids: Set[str] = set()
    seen_keys: Set[Tuple[str, str]] = set()
    out_of_range = 0

    # Collect station rows (skip empty/blank trailing rows & summary rows) and active days + raw symbols
    station_rows: List[Tuple[int, str, Tuple[Any, ...]]] = []
    active_natuna_days: Set[int] = set()
    raw_daily_vals: List[Any] = []
    for r_idx in range(day_header_row + 1, len(rows)):
        row = rows[r_idx]
        if not row or station_col >= len(row):
            continue
        raw_cell_name = row[station_col]
        if raw_cell_name is None or str(raw_cell_name).strip() == "":
            continue
        raw_name = str(raw_cell_name).strip()
        if _is_summary_text(raw_name):
            continue
        station_rows.append((r_idx, raw_name, row))
        for c_idx, day_num in day_col_map.items():
            if day_num > last_day_of_month:
                continue
            v = row[c_idx] if c_idx < len(row) else None
            if v is not None and str(v).strip() != "":
                active_natuna_days.add(day_num)
                raw_daily_vals.append(v)

    zero_means_ttu, value_convention_label, _conv_meta = detect_rainfall_symbol_convention(
        raw_daily_vals, default_zero_means_ttu=True
    )

    for _r_idx, raw_name, row in station_rows:
        sid, method = match_station_for_regency(
            "NATUNA", None, raw_name, regency_stations, db_aliases, station_overrides
        )
        if not sid:
            unmapped_stations.append({"sheet": sn, "source_code": "", "source_name": raw_name, "reason": method})
            continue
        recognized_sids.add(sid)

        for c_idx, day_num in day_col_map.items():
            if day_num > last_day_of_month or day_num not in active_natuna_days:
                continue
            d_obj = date(year, month, day_num)
            if d_obj < start_bound or d_obj > end_bound:
                out_of_range += 1
                continue
            raw_v = row[c_idx] if c_idx < len(row) else None
            rf_mm, obs_status, orig_sym = normalize_rainfall_value(
                raw_v,
                "RAW_NATUNA",
                blank_as_missing=True,
                zero_means_ttu=zero_means_ttu,
            )
            if obs_status == "NOT_PROVIDED":
                continue
            obs_str = d_obj.isoformat()
            if (sid, obs_str) in seen_keys:
                continue
            seen_keys.add((sid, obs_str))
            p_id, p_lbl, _, _, _ = date_to_dasarian_info(d_obj)
            entries.append({
                "station_id": sid,
                "station_name": master[sid]["station_name"],
                "kabupaten": master[sid]["kabupaten"],
                "observation_date": obs_str,
                "rainfall_mm": rf_mm,
                "obs_status": obs_status,
                "original_symbol": orig_sym,
                "period_id": p_id,
                "period_label": p_lbl,
                "source_file": filename,
                "source_sheet": sn,
                "template_kind": "RAW_NATUNA",
            })

    wb.close()
    return {
        "entries": entries,
        "recognized_stations": sorted(recognized_sids),
        "unmapped_stations": unmapped_stations,
        "anomalies": anomalies,
        "out_of_range_count": out_of_range,
        "zero_means_ttu": zero_means_ttu,
        "value_convention_label": value_convention_label,
    }


def parse_raw_anambas(
    file_bytes: bytes,
    filename: str,
    year: int,
    month: int,
    dasarian: Optional[int],
    regency_stations: List[Dict[str, Any]],
    db_aliases: Dict[str, str],
    station_overrides: Optional[Dict[str, str]] = None,
    target_sheet: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Parser for Anambas Raw Workbook:
    - Station metadata in cols A-F (idx 0..5); stations without code matched by name
    - Days 1..30/31 in cols G-AJ (idx 6..36)
    - Ignores cols AK-AM (dasarian accumulations) and AN (monthly accumulation)
    - Symbols: '-'->OBSERVED_ZERO, 0->TTU, 9999->MISSING
    """
    wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
    sn = target_sheet if target_sheet in wb.sheetnames else wb.sheetnames[0]
    ws = wb[sn]
    rows = list(ws.iter_rows(values_only=True))
    master = get_master_station_lookup()

    start_bound, end_bound = (
        _compute_dasarian_bounds(year, month, dasarian)
        if dasarian in (1, 2, 3)
        else (date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1]))
    )
    last_day_of_month = calendar.monthrange(year, month)[1]

    day_header_row = 0
    day_col_map: Dict[int, int] = {}
    for r_idx, row in enumerate(rows[:12]):
        temp_map = {}
        for c_idx in range(6, min(len(row), 37)):  # G..AJ (idx 6..36 max)
            val = row[c_idx]
            try:
                d_num = int(float(str(val).strip()))
                if 1 <= d_num <= 31:
                    temp_map[c_idx] = d_num
            except Exception:
                pass
        if len(temp_map) >= 10:
            day_header_row = r_idx
            day_col_map = temp_map
            break

    entries: List[Dict[str, Any]] = []
    unmapped_stations: List[Dict[str, Any]] = []
    anomalies: List[Dict[str, Any]] = []
    recognized_sids: Set[str] = set()
    seen_keys: Set[Tuple[str, str]] = set()
    out_of_range = 0

    # Determine active day columns with at least one explicit observation in Anambas sheet
    active_anambas_days: Set[int] = set()
    for r_idx in range(day_header_row + 1, len(rows)):
        row = rows[r_idx]
        if not row:
            continue
        meta_cells = [str(row[c]).strip() if c < len(row) and row[c] is not None else "" for c in range(6)]
        if not any(meta_cells) or any(_is_summary_text(m) for m in meta_cells if m):
            continue
        for c_idx, day_num in day_col_map.items():
            v = row[c_idx] if c_idx < len(row) else None
            if v is not None and str(v).strip() != "":
                active_anambas_days.add(day_num)

    for r_idx in range(day_header_row + 1, len(rows)):
        row = rows[r_idx]
        if not row:
            continue
        meta_cells = [str(row[c]).strip() if c < len(row) and row[c] is not None else "" for c in range(6)]
        if not any(meta_cells):
            continue
        first_cell_low = meta_cells[0].lower()
        if "keterangan" in first_cell_low or "catatan" in first_cell_low:
            break  # Stop at legend block at bottom of Anambas sheet
        if re.fullmatch(r"\(\d+\)", meta_cells[0]):
            continue  # Skip column-number row e.g. '(1)', '(2)', ...
        if any(_is_summary_text(m) for m in meta_cells if m):
            continue

        # Detect code-like cell (e.g. 21050101A) and match station name across A..F
        raw_code = ""
        text_candidates = []
        for m in meta_cells:
            if not m:
                continue
            if re.fullmatch(r"\d{7,9}[A-Za-z]?", m):
                raw_code = m
            elif not re.fullmatch(r"\d+", m):
                text_candidates.append(m)

        if not raw_code and not text_candidates:
            continue

        sid = None
        method = "UNMAPPED"
        # Try code first, then each non-numeric metadata cell in A..F
        if raw_code:
            sid, method = match_station_for_regency(
                "ANAMBAS", raw_code, text_candidates[0] if text_candidates else "", regency_stations, db_aliases, station_overrides
            )
        if not sid:
            for cand in text_candidates:
                sid, method = match_station_for_regency(
                    "ANAMBAS", None, cand, regency_stations, db_aliases, station_overrides
                )
                if sid:
                    break
        raw_name = text_candidates[0] if text_candidates else ""
        if not sid:
            unmapped_stations.append({"sheet": sn, "source_code": raw_code, "source_name": raw_name, "reason": method})
            continue
        recognized_sids.add(sid)

        for c_idx, day_num in day_col_map.items():
            if day_num > last_day_of_month or day_num not in active_anambas_days:
                continue
            d_obj = date(year, month, day_num)
            if d_obj < start_bound or d_obj > end_bound:
                out_of_range += 1
                continue
            raw_v = row[c_idx] if c_idx < len(row) else None
            rf_mm, obs_status, orig_sym = normalize_rainfall_value(raw_v, "RAW_ANAMBAS", blank_as_missing=True)
            if obs_status == "NOT_PROVIDED":
                continue
            obs_str = d_obj.isoformat()
            if (sid, obs_str) in seen_keys:
                continue
            seen_keys.add((sid, obs_str))
            p_id, p_lbl, _, _, _ = date_to_dasarian_info(d_obj)
            entries.append({
                "station_id": sid,
                "station_name": master[sid]["station_name"],
                "kabupaten": master[sid]["kabupaten"],
                "observation_date": obs_str,
                "rainfall_mm": rf_mm,
                "obs_status": obs_status,
                "original_symbol": orig_sym,
                "period_id": p_id,
                "period_label": p_lbl,
                "source_file": filename,
                "template_kind": "RAW_ANAMBAS",
            })

    wb.close()
    return {
        "entries": entries,
        "recognized_stations": sorted(recognized_sids),
        "unmapped_stations": unmapped_stations,
        "anomalies": anomalies,
        "out_of_range_count": out_of_range,
        "value_convention_label": CONVENTION_DASH_HTH_ZERO_TTU,
    }


def parse_custom_mapped_profile(
    file_bytes: bytes,
    filename: str,
    regency_code: str,
    profile: Dict[str, Any],
    year: int,
    month: int,
    dasarian: Optional[int],
    regency_stations: List[Dict[str, Any]],
    db_aliases: Dict[str, str],
    station_overrides: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Generic parser driven by a persistent Mapping Wizard profile."""
    wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
    sn = profile.get("sheet_rules", {}).get("sheet_name") or wb.sheetnames[0]
    ws = wb[sn] if sn in wb.sheetnames else wb[wb.sheetnames[0]]
    rows = list(ws.iter_rows(values_only=True))
    master = get_master_station_lookup()

    start_bound, end_bound = (
        _compute_dasarian_bounds(year, month, dasarian)
        if dasarian in (1, 2, 3)
        else (date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1]))
    )
    orientation = profile.get("date_config", {}).get("orientation", "VERTICAL")
    header_row = int(profile.get("header_config", {}).get("header_row", 1)) - 1
    date_col = int(profile.get("date_config", {}).get("date_col", 1)) - 1
    station_col = int(profile.get("station_config", {}).get("station_col", 1)) - 1
    value_col = int(profile.get("value_config", {}).get("value_col", 2)) - 1
    fixed_station_id = (profile.get("station_config", {}).get("fixed_station_id") or "").strip().upper()
    ignored_cols = set(int(c) - 1 for c in profile.get("ignored_columns", []))
    sym_map = profile.get("symbol_mapping", {})

    entries: List[Dict[str, Any]] = []
    unmapped_stations: List[Dict[str, Any]] = []
    recognized_sids: Set[str] = set()
    out_of_range = 0

    if orientation == "VERTICAL":
        for r_idx in range(header_row + 1, len(rows)):
            row = rows[r_idx]
            if not row or date_col >= len(row):
                continue
            if _is_summary_text(row[date_col]):
                break
            d_obj = _parse_day_number(row[date_col], year, month)
            if not d_obj:
                continue
            if d_obj < start_bound or d_obj > end_bound:
                out_of_range += 1
                continue
            if fixed_station_id and fixed_station_id in master:
                sid = fixed_station_id
            else:
                raw_st = str(row[station_col]).strip() if station_col < len(row) and row[station_col] is not None else ""
                sid, method = match_station_for_regency(
                    regency_code, raw_st, raw_st, regency_stations, db_aliases, station_overrides
                )
                if not sid:
                    unmapped_stations.append({"sheet": sn, "source_code": "", "source_name": raw_st, "reason": method})
                    continue
            recognized_sids.add(sid)
            raw_v = row[value_col] if value_col < len(row) else None
            rf_mm, obs_status, orig_sym = normalize_rainfall_value(raw_v, "MANUAL_CANONICAL", sym_map)
            if obs_status == "NOT_PROVIDED":
                continue
            p_id, p_lbl, _, _, _ = date_to_dasarian_info(d_obj)
            entries.append({
                "station_id": sid,
                "station_name": master[sid]["station_name"],
                "kabupaten": master[sid]["kabupaten"],
                "observation_date": d_obj.isoformat(),
                "rainfall_mm": rf_mm,
                "obs_status": obs_status,
                "original_symbol": orig_sym,
                "period_id": p_id,
                "period_label": p_lbl,
                "source_file": filename,
                "template_kind": "CUSTOM_MAPPED",
            })
    else:
        # HORIZONTAL: days across columns in header_row, station names in station_col
        last_d = calendar.monthrange(year, month)[1]
        day_cols: Dict[int, int] = {}
        if header_row < len(rows):
            for c_idx, cell in enumerate(rows[header_row]):
                if c_idx in ignored_cols or c_idx == station_col:
                    continue
                try:
                    dn = int(float(str(cell).strip()))
                    if 1 <= dn <= last_d:
                        day_cols[c_idx] = dn
                except Exception:
                    pass
        for r_idx in range(header_row + 1, len(rows)):
            row = rows[r_idx]
            if not row or station_col >= len(row) or row[station_col] is None:
                continue
            raw_st = str(row[station_col]).strip()
            if not raw_st or _is_summary_text(raw_st):
                continue
            sid, method = match_station_for_regency(
                regency_code, raw_st, raw_st, regency_stations, db_aliases, station_overrides
            )
            if not sid:
                unmapped_stations.append({"sheet": sn, "source_code": "", "source_name": raw_st, "reason": method})
                continue
            recognized_sids.add(sid)
            for c_idx, dn in day_cols.items():
                d_obj = date(year, month, dn)
                if d_obj < start_bound or d_obj > end_bound:
                    out_of_range += 1
                    continue
                raw_v = row[c_idx] if c_idx < len(row) else None
                rf_mm, obs_status, orig_sym = normalize_rainfall_value(raw_v, "MANUAL_CANONICAL", sym_map)
                if obs_status == "NOT_PROVIDED":
                    continue
                p_id, p_lbl, _, _, _ = date_to_dasarian_info(d_obj)
                entries.append({
                    "station_id": sid,
                    "station_name": master[sid]["station_name"],
                    "kabupaten": master[sid]["kabupaten"],
                    "observation_date": d_obj.isoformat(),
                    "rainfall_mm": rf_mm,
                    "obs_status": obs_status,
                    "original_symbol": orig_sym,
                    "period_id": p_id,
                    "period_label": p_lbl,
                    "source_file": filename,
                    "template_kind": "CUSTOM_MAPPED",
                })
    wb.close()
    return {
        "entries": entries,
        "recognized_stations": sorted(recognized_sids),
        "unmapped_stations": unmapped_stations,
        "anomalies": [],
        "out_of_range_count": out_of_range,
    }


def parse_arg_bmkgsoft_10min(
    file_bytes: bytes,
    filename: str,
    regency_stations: List[Dict[str, Any]],
    start_date_str: Optional[str] = None,
    end_date_str: Optional[str] = None,
    target_sheet: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Parses a BMKGSoft 10-minute ARG export (`access_data_*.xlsx`) and aggregates
    cumulative `rr` readings to daily rainfall aligned to the `00:00 UTC`
    (`07:00 WIB`) closing reading/transmission date:
      - `observation_date = (ts_utc - 1 minute + 1 day).date()`
      - Initial `00:00:00 UTC` row is KEPT as the closing reading for that date
      - Incomplete trailing next-day tail (`observation_date > ts_utc.max().date()`)
        is excluded so partial next-day accumulations before closing `00:00 UTC` are not ingested
      - Missing/blank/`rr_flag == 9` ticks are ignored (NEVER zero-filled); full-day
        missing yields `rainfall_mm = None`, `obs_status = "MISSING"`, `original_symbol = "ARG_NO_DATA"`
      - Non-canonical ARG IDs (e.g., STG1016 / ARG Lingga) are skipped safely with
        a non-blocking warning and zero DB entries.
    """
    wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True, read_only=True)
    try:
        found = _find_arg_bmkgsoft_header(wb)
        if not found:
            raise ValueError(
                f"Header BMKGSoft ARG 10-menitan (ID Stasiun, Nama Stasiun, Lattitude/Latitude, Longitude, Tanggal, rr, rr_flag) "
                f"tidak ditemukan pada berkas '{filename}'."
            )
        detected_sheet, header_row, col_map = found
        sheet_name = target_sheet if (target_sheet and target_sheet in wb.sheetnames) else detected_sheet
        ws = wb[sheet_name]

        idx_id = col_map["id stasiun"] - 1
        idx_name = col_map["nama stasiun"] - 1
        idx_ts = col_map["tanggal"] - 1
        idx_rr = col_map["rr"] - 1
        idx_flag = col_map["rr_flag"] - 1
        max_needed = max(idx_id, idx_name, idx_ts, idx_rr, idx_flag)

        rows_by_raw_id: Dict[str, Dict[str, Any]] = {}
        for row_idx, row_vals in enumerate(ws.iter_rows(min_row=header_row + 1, values_only=True), start=header_row + 1):
            if not row_vals or len(row_vals) <= max_needed:
                continue
            raw_id = _normalize_bmkgsoft_station_id(row_vals[idx_id])
            raw_ts = row_vals[idx_ts]
            if not raw_id and raw_ts is None:
                continue
            if not raw_id:
                continue
            raw_name_val = row_vals[idx_name]
            raw_name = str(raw_name_val).strip() if raw_name_val is not None else raw_id
            bucket = rows_by_raw_id.setdefault(
                raw_id,
                {"raw_name": raw_name, "ts": [], "rr": [], "flag": []},
            )
            if not bucket["raw_name"] and raw_name:
                bucket["raw_name"] = raw_name
            bucket["ts"].append(raw_ts)
            bucket["rr"].append(row_vals[idx_rr])
            bucket["flag"].append(row_vals[idx_flag])
    finally:
        wb.close()

    if not rows_by_raw_id:
        raise ValueError(f"Tidak ada baris data observasi ARG pada berkas '{filename}'.")

    master_by_id = {s["station_id"].strip().upper(): s for s in regency_stations}
    if len(master_by_id) < len(ARG_STATION_IDS):
        full_master = get_master_station_lookup()
        for sid in ARG_STATION_IDS:
            if sid in full_master:
                master_by_id[sid] = full_master[sid]

    d_start_filter = date.fromisoformat(start_date_str) if start_date_str else None
    d_end_filter = date.fromisoformat(end_date_str) if end_date_str else None

    entries: List[Dict[str, Any]] = []
    recognized_stations: Dict[str, Dict[str, Any]] = {}
    unmapped_stations: List[str] = []
    ignored_warnings: List[str] = []
    anomalies: List[str] = []
    excluded_carryover_dates: List[str] = []
    out_of_range_count = 0

    for raw_id, bucket in rows_by_raw_id.items():
        raw_name = bucket["raw_name"] or raw_id
        mapped_sid = ARG_BMKGSOFT_ID_MAP.get(raw_id)
        if not mapped_sid:
            unmapped_stations.append(f"{raw_id} ({raw_name})")
            ignored_warnings.append(
                f"{raw_id} ({raw_name}) tidak termasuk 5 pos ARG resmi DSS-PIK dan diabaikan."
            )
            continue

        stn_info = master_by_id.get(mapped_sid)
        if not stn_info:
            raise ValueError(
                f"Stasiun ARG kanonikal {mapped_sid} (BMKGSoft ID {raw_id}) tidak ditemukan di tabel master stations."
            )

        cleaned_ts = [v.strip() if isinstance(v, str) else v for v in bucket["ts"]]
        df = pd.DataFrame({
            "raw_ts": cleaned_ts,
            "raw_rr": bucket["rr"],
            "raw_flag": bucket["flag"],
        })
        try:
            df["ts_utc"] = pd.to_datetime(df["raw_ts"], format="mixed", utc=True, errors="coerce")
        except TypeError:
            df["ts_utc"] = pd.to_datetime(df["raw_ts"], utc=True, errors="coerce")
        invalid_ts_cnt = int(df["ts_utc"].isna().sum())
        if invalid_ts_cnt > 0:
            anomalies.append(f"{filename} ({raw_id}): {invalid_ts_cnt} baris Tanggal tidak valid diabaikan.")
        df = df[df["ts_utc"].notna()].copy()
        if df.empty:
            anomalies.append(f"{filename} ({raw_id}): seluruh baris memiliki Tanggal tidak valid.")
            continue

        df["rr_num"] = pd.to_numeric(df["raw_rr"], errors="coerce")
        df["flag_num"] = pd.to_numeric(df["raw_flag"], errors="coerce")
        # 00:00 UTC (07:00 WIB) sending/reading date rule:
        # (D-1 00:01 UTC .. D 00:00 UTC] -> observation_date = D
        df["obs_date"] = (df["ts_utc"] - pd.Timedelta(minutes=1) + pd.Timedelta(days=1)).dt.date

        # Exclude incomplete trailing next-day tail whose closing 00:00 UTC reading is not in file:
        # e.g., file ending 2026-11-30 23:50+00 -> max_ts_date = 2026-11-30 -> drop 2026-12-01.
        # If file explicitly includes 2026-12-01 00:00+00 -> max_ts_date = 2026-12-01 -> keep 2026-12-01.
        max_ts_date = df["ts_utc"].max().date()
        trailing_mask = df["obs_date"] > max_ts_date
        if bool(trailing_mask.any()):
            trailing_dates = sorted({d.isoformat() for d in df.loc[trailing_mask, "obs_date"].tolist()})
            excluded_carryover_dates.extend(trailing_dates)
            df = df[~trailing_mask]

        recognized_stations[mapped_sid] = stn_info

        for obs_date, grp in df.groupby("obs_date", sort=True):
            if d_start_filter and obs_date < d_start_filter:
                out_of_range_count += 1
                continue
            if d_end_filter and obs_date > d_end_filter:
                out_of_range_count += 1
                continue

            valid_mask = grp["rr_num"].notna() & (grp["flag_num"].fillna(-1) != 9)
            valid_rr = grp.loc[valid_mask, "rr_num"]
            validation_note: Optional[str] = None
            raw_val_str = "ARG_NO_DATA"

            if len(valid_rr) == 0:
                rainfall_mm: Optional[float] = None
                obs_status = "MISSING"
                original_symbol = "ARG_NO_DATA"
            else:
                if float(valid_rr.min()) < 0.0:
                    raise ValueError(
                        f"Nilai curah hujan negatif tidak valid pada {stn_info['station_name']} ({mapped_sid}) "
                        f"tanggal {obs_date.isoformat()}: {float(valid_rr.min())}"
                    )
                daily_val = round(float(valid_rr.max()), 2)
                if not math.isfinite(daily_val) or daily_val > MAX_DAILY_RAINFALL_MM:
                    rainfall_mm = None
                    obs_status = "INVALID"
                    raw_val_str = f"{daily_val:.2f}".rstrip("0").rstrip(".")
                    original_symbol = raw_val_str[:20]
                    validation_note = (
                        f"Nilai di luar rentang wajar/database ({raw_val_str} mm > {MAX_DAILY_RAINFALL_MM} mm) "
                        f"pada {stn_info['station_name']} tanggal {obs_date.isoformat()}"
                    )
                    anomalies.append(validation_note)
                elif daily_val == 0.0:
                    rainfall_mm = 0.0
                    obs_status = "OBSERVED_ZERO"
                    original_symbol = "0"
                    raw_val_str = "0"
                else:
                    rainfall_mm = daily_val
                    obs_status = "OBSERVED_VALID"
                    original_symbol = f"{daily_val:.2f}".rstrip("0").rstrip(".")
                    raw_val_str = original_symbol

            p_id, _, _, _, _ = date_to_dasarian_info(obs_date)
            entry_item: Dict[str, Any] = {
                "station_id": mapped_sid,
                "station_name": stn_info["station_name"],
                "kabupaten": stn_info["kabupaten"],
                "observation_date": obs_date.isoformat(),
                "period_id": p_id,
                "rainfall_mm": rainfall_mm,
                "obs_status": obs_status,
                "original_symbol": original_symbol,
                "raw_value": raw_val_str,
                "is_gap_filled": False,
                "source_file": filename,
                "bmkgsoft_station_id": raw_id,
            }
            if validation_note:
                entry_item["validation_note"] = validation_note
            entries.append(entry_item)

    return {
        "entries": entries,
        "recognized_stations": list(recognized_stations.values()),
        "unmapped_stations": unmapped_stations,
        "ignored_warnings": ignored_warnings,
        "anomalies": anomalies,
        "out_of_range_count": out_of_range_count,
        "excluded_carryover_dates": excluded_carryover_dates,
        "zero_means_ttu": False,
        "value_convention_label": CONVENTION_ZERO_HTH_8888_TTU,
    }


def parse_legacy_via_existing(
    file_bytes: bytes,
    filename: str,
    regency_code: str,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Delegates to the validated legacy parse_rainfall_excel() parser to guarantee
    100% backward compatibility for Batam, Bintan, Tanjungpinang, and legacy templates,
    applying optional date range filtering.
    """
    from backend.ingestion_service import _STAGING_SESSIONS

    legacy_res = parse_rainfall_excel(file_bytes, filename)
    token = legacy_res.get("staging_token")
    session_data = _STAGING_SESSIONS.pop(token, {}) if token else {}
    raw_entries = session_data.get("entries", [])

    reg_stations_list = get_regency_stations(regency_code)
    reg_stations = {s["station_id"].upper(): s for s in reg_stations_list}
    filtered = []
    out_of_range = 0
    other_regency_skipped: Set[str] = set()
    for e in raw_entries:
        # Filter out blank None rows from legacy template that represent empty future rows
        if e.get("obs_status") == "MISSING" and e.get("original_symbol") in ("None", "", None):
            continue
        obs_d = e["observation_date"]
        if start_date and obs_d < start_date:
            out_of_range += 1
            continue
        if end_date and obs_d > end_date:
            out_of_range += 1
            continue
        # Strictly enforce selected regency scope:
        # - For BINTAN_TANJUNGPINANG, accepts all 20 master stations (16 Kab. Bintan + 4 Kota Tanjung Pinang)
        #   while preserving each station's true administrative identity (`kabupaten`).
        # - Stations from outside the selected scope are safely ignored without cross-contamination.
        sid_up = e["station_id"].upper()
        if sid_up not in reg_stations:
            other_regency_skipped.add(sid_up)
            continue
        item = dict(e)
        item["station_id"] = sid_up
        item["station_name"] = reg_stations[sid_up]["station_name"]
        item["kabupaten"] = reg_stations[sid_up]["kabupaten"]
        item["source_file"] = filename
        item["template_kind"] = "LEGACY"
        filtered.append(item)

    return {
        "entries": filtered,
        "recognized_stations": sorted(set(e["station_id"] for e in filtered)),
        "unmapped_stations": [
            {"sheet": s, "source_code": "", "source_name": s, "reason": "UNRECOGNIZED_STATION_OR_SHEET"}
            for s in legacy_res.get("summary", {}).get("unrecognized_stations", [])
        ],
        "other_regency_skipped_stations": sorted(other_regency_skipped),
        "anomalies": legacy_res.get("anomalies", []),
        "out_of_range_count": out_of_range,
        "legacy_date_range": legacy_res.get("summary", {}).get("date_range", {}),
        "zero_means_ttu": legacy_res.get("summary", {}).get("zero_means_ttu"),
        "value_convention_label": legacy_res.get("summary", {}).get("value_convention_label") or CONVENTION_DASH_HTH_ZERO_TTU,
    }


# ==============================================================================
# 6. MULTI-FILE DETECT, PREVIEW, DIFF & TRANSACTIONAL COMMIT
# ==============================================================================
def create_detect_batch_session(
    regency_code: str,
    files_payload: List[Tuple[str, bytes]],
) -> Dict[str, Any]:
    _cleanup_expired_sessions()
    rc = regency_code.strip().upper()
    if rc not in REGENCY_REGISTRY:
        raise ValueError(f"Wilayah '{regency_code}' tidak valid.")
    if not files_payload:
        raise ValueError("Minimal satu berkas Excel harus diunggah.")

    batch_session_id = f"DETECT_{rc}_{uuid.uuid4().hex[:12]}"
    file_records = []

    for idx, (fname, fbytes) in enumerate(files_payload):
        file_id = f"F{idx + 1}_{uuid.uuid4().hex[:6]}"
        if len(fbytes) > MAX_UPLOAD_BYTES:
            det = {
                "filename": fname,
                "status": "FILE_TOO_LARGE",
                "template_kind": None,
                "template_label": "Ukuran berkas melebihi batas 25 MB",
                "is_raw": False,
                "error_reason": f"Ukuran berkas {len(fbytes) / (1024 * 1024):.1f} MB melebihi batas maksimum 25 MB.",
                "metadata_conflicts": [],
            }
        else:
            det = detect_rainfall_template(fbytes, fname, rc)

        file_records.append({
            "file_id": file_id,
            "filename": fname,
            "file_size_bytes": len(fbytes),
            "file_sha256": hashlib.sha256(fbytes).hexdigest(),
            "file_bytes": fbytes,
            "detection": det,
        })

    _BATCH_SESSIONS[batch_session_id] = {
        "batch_session_id": batch_session_id,
        "regency_code": rc,
        "regency_label": REGENCY_REGISTRY[rc]["label"],
        "files": {fr["file_id"]: fr for fr in file_records},
        "created_at": datetime.now(),
        "preview": None,
    }

    return {
        "batch_session_id": batch_session_id,
        "regency_code": rc,
        "regency_label": REGENCY_REGISTRY[rc]["label"],
        "files": [
            {
                "file_id": fr["file_id"],
                "filename": fr["filename"],
                "file_size_bytes": fr["file_size_bytes"],
                **fr["detection"],
            }
            for fr in file_records
        ],
    }


def _compare_entries_against_db(entries: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], Dict[str, int], str]:
    """
    Compares parsed/manual entries against cews_rainfall_daily in MariaDB.
    Categorizes every entry as NEW, IDENTICAL, CONFLICT, or INVALID.
    Also tracks counts for MISSING, TTU, UNRECOGNIZED.
    """
    counts = {
        "total": len(entries),
        "new": 0,
        "identical": 0,
        "conflict": 0,
        "invalid": 0,
        "missing": 0,
        "ttu": 0,
        "unrecognized": 0,
    }
    valid_pairs = [
        (e["station_id"], e["observation_date"])
        for e in entries
        if e.get("obs_status") not in ("INVALID", "UNRECOGNIZED", "NOT_PROVIDED")
    ]
    existing_map: Dict[Tuple[str, str], Dict[str, Any]] = {}

    if valid_pairs:
        with get_db() as conn:
            with conn.cursor() as cur:
                chunk_size = 500
                for i in range(0, len(valid_pairs), chunk_size):
                    chunk = valid_pairs[i:i + chunk_size]
                    fmt = ",".join(["(%s, %s)"] * len(chunk))
                    flat = [x for pair in chunk for x in pair]
                    cur.execute(
                        f"SELECT station_id, observation_date, rainfall_mm, obs_status "
                        f"FROM cews_rainfall_daily WHERE (station_id, observation_date) IN ({fmt})",
                        flat,
                    )
                    for r in cur.fetchall():
                        k = (r["station_id"].upper(), r["observation_date"].strftime("%Y-%m-%d"))
                        existing_map[k] = r

    enriched = []
    for e in entries:
        item = dict(e)
        st = item["obs_status"]
        rf = item["rainfall_mm"]

        # Universal Pre-Commit Range & Sanity Guard (prevents MySQL Error 1264 overflow across all parsers)
        if st not in ("INVALID", "UNRECOGNIZED", "NOT_PROVIDED", "MISSING", "DAMAGED", "VOID") and rf is not None:
            try:
                rf_num = round(float(rf), 2)
                if not math.isfinite(rf_num) or rf_num < 0.0 or rf_num > MAX_DAILY_RAINFALL_MM:
                    offending_txt = str(item.get("raw_value") or rf)
                    item["raw_value"] = offending_txt
                    item["original_symbol"] = offending_txt[:20]
                    item["rainfall_mm"] = None
                    item["obs_status"] = "INVALID"
                    item["validation_note"] = item.get("validation_note") or (
                        f"Nilai di luar rentang wajar/database ({offending_txt} mm) pada "
                        f"{item.get('station_name') or item.get('station_id')} tanggal {item.get('observation_date')}"
                    )
                    st = "INVALID"
                    rf = None
                else:
                    item["rainfall_mm"] = rf_num
                    rf = rf_num
            except (TypeError, ValueError):
                item["rainfall_mm"] = None
                item["obs_status"] = "INVALID"
                item["validation_note"] = item.get("validation_note") or (
                    f"Nilai tidak numerik ({rf}) pada "
                    f"{item.get('station_name') or item.get('station_id')} tanggal {item.get('observation_date')}"
                )
                st = "INVALID"
                rf = None

        if st == "INVALID":
            offending = item.get("raw_value") or item.get("original_symbol") or "?"
            item["display_value"] = f"INVALID ({offending})"
        else:
            item["display_value"] = format_standard_display(rf, st)

        if st == "MISSING":
            counts["missing"] += 1
        elif st == "TTU":
            counts["ttu"] += 1

        if st in ("INVALID", "UNRECOGNIZED"):
            item["change_type"] = "INVALID"
            item["old_rainfall_mm"] = None
            item["old_obs_status"] = None
            item["diff"] = None
            counts["invalid"] += 1
            if st == "UNRECOGNIZED":
                counts["unrecognized"] += 1
            enriched.append(item)
            continue

        k = (item["station_id"].upper(), item["observation_date"])
        ex = existing_map.get(k)
        if not ex:
            item["change_type"] = "NEW"
            item["old_rainfall_mm"] = None
            item["old_obs_status"] = None
            item["diff"] = None
            counts["new"] += 1
        else:
            old_rf = float(ex["rainfall_mm"]) if ex["rainfall_mm"] is not None else None
            old_st = ex["obs_status"]
            item["old_rainfall_mm"] = old_rf
            item["old_obs_status"] = old_st

            same_rf = (
                (old_rf is None and rf is None)
                or (old_rf is not None and rf is not None and abs(old_rf - rf) < 1e-6)
            )
            old_st_up = (old_st or "").strip().upper()
            st_up = (st or "").strip().upper()
            same_st = (old_st_up == st_up) or (
                same_rf
                and rf == 0.0
                and old_st_up in ("OBSERVED_VALID", "OBSERVED_ZERO")
                and st_up in ("OBSERVED_VALID", "OBSERVED_ZERO")
            )
            if same_rf and same_st:
                item["change_type"] = "IDENTICAL"
                item["diff"] = 0.0 if (rf is not None and old_rf is not None) else None
                counts["identical"] += 1
            else:
                item["change_type"] = "CONFLICT"
                item["diff"] = round(rf - old_rf, 2) if (rf is not None and old_rf is not None) else None
                counts["conflict"] += 1

        enriched.append(item)

    sorted_ex = sorted(
        (k[0], k[1], float(v["rainfall_mm"]) if v["rainfall_mm"] is not None else None, str(v["obs_status"]))
        for k, v in existing_map.items()
    )
    baseline_fp = hashlib.sha256(repr(sorted_ex).encode("utf-8")).hexdigest()
    return enriched, counts, baseline_fp


def preview_batch_session(
    batch_session_id: str,
    file_configs: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Parses each included file in the batch using its detected/custom template & chosen period,
    merges records safely, compares against MariaDB, and returns full preview.
    """
    _cleanup_expired_sessions()
    if batch_session_id not in _BATCH_SESSIONS:
        raise ValueError("Sesi deteksi berkas tidak ditemukan atau sudah kedaluwarsa. Unggah ulang berkas.")

    session = _BATCH_SESSIONS[batch_session_id]
    rc = session["regency_code"]
    regency_stations = get_regency_stations(rc)
    db_aliases = _load_db_station_aliases(rc)

    all_entries: List[Dict[str, Any]] = []
    file_summaries = []
    global_seen: Set[Tuple[str, str]] = set()
    global_seen_source: Dict[Tuple[str, str], str] = {}
    arg_ignored_warnings: List[str] = []
    extra_warnings: List[str] = []
    info_notes: List[str] = []
    cross_file_duplicates = 0

    for fcfg in file_configs:
        fid = fcfg.get("file_id")
        if not fcfg.get("include", True):
            continue
        fr = session["files"].get(fid)
        if not fr:
            continue

        det = fr["detection"]
        tk = fcfg.get("template_kind_override") or det.get("template_kind")
        profile_id = fcfg.get("profile_id") or det.get("profile_id")
        overrides = fcfg.get("station_overrides") or {}
        fbytes = fr["file_bytes"]
        fname = fr["filename"]

        try:
            if tk == "ARG_BMKGSOFT_10MIN":
                parsed = parse_arg_bmkgsoft_10min(
                    fbytes, fname, regency_stations, fcfg.get("start_date"), fcfg.get("end_date"), det.get("target_sheet"),
                )
            elif tk == "RAW_KARIMUN":
                parsed = parse_raw_karimun(
                    fbytes, fname, int(fcfg["year"]), int(fcfg["month"]), fcfg.get("dasarian"),
                    regency_stations, db_aliases, overrides,
                )
            elif tk == "RAW_LINGGA_CUMULATIVE":
                parsed = parse_lingga_cumulative_multisheet(
                    fbytes,
                    fname,
                    regency_stations,
                    db_aliases,
                    overrides,
                    start_date=fcfg.get("start_date"),
                    end_date=fcfg.get("end_date"),
                    year=int(fcfg["year"]) if fcfg.get("year") not in (None, "") else None,
                    month=int(fcfg["month"]) if fcfg.get("month") not in (None, "") else None,
                    dasarian=(
                        int(fcfg["dasarian"])
                        if fcfg.get("dasarian") not in (None, "", "ALL")
                        else None
                    ),
                    filter_mode=fcfg.get("filter_mode"),
                )
                if parsed.get("duplicate_warnings"):
                    extra_warnings.extend(parsed["duplicate_warnings"])
                miss_master = parsed.get("missing_master_stations") or []
                if miss_master:
                    miss_labels = ", ".join(
                        f"{m['station_name']} ({m['station_id']})" for m in miss_master
                    )
                    info_notes.append(
                        f"Cakupan pos Kab. Lingga: {len(parsed['recognized_stations'])}/{len(regency_stations)} pos master "
                        f"termuat pada berkas '{fname}'. Pos master belum tercantum di berkas: {miss_labels} "
                        f"(tetap valid untuk disimpan)."
                    )
                ign_sheets = parsed.get("ignored_sheets") or []
                if ign_sheets:
                    info_notes.append(
                        f"Berkas '{fname}': {len(ign_sheets)} sheet non-pos diabaikan otomatis "
                        f"({', '.join(ign_sheets[:6])}{'...' if len(ign_sheets) > 6 else ''})."
                    )
            elif tk == "RAW_LINGGA":
                parsed = parse_raw_lingga(
                    fbytes, fname, int(fcfg["year"]), int(fcfg["month"]), fcfg.get("dasarian"),
                    regency_stations, db_aliases, overrides, det.get("target_sheet"),
                )
            elif tk == "RAW_NATUNA":
                parsed = parse_raw_natuna(
                    fbytes, fname, int(fcfg["year"]), int(fcfg["month"]), fcfg.get("dasarian"),
                    regency_stations, db_aliases, overrides, det.get("target_sheet"),
                    start_date=fcfg.get("start_date") or None,
                    end_date=fcfg.get("end_date") or None,
                )
            elif tk == "RAW_ANAMBAS":
                parsed = parse_raw_anambas(
                    fbytes, fname, int(fcfg["year"]), int(fcfg["month"]), fcfg.get("dasarian"),
                    regency_stations, db_aliases, overrides, det.get("target_sheet"),
                )
            elif tk == "CUSTOM_MAPPED" or profile_id:
                profs = [p for p in list_template_profiles(rc) if p["profile_id"] == profile_id]
                if not profs:
                    raise ValueError(f"Profil mapping '{profile_id}' tidak ditemukan.")
                parsed = parse_custom_mapped_profile(
                    fbytes, fname, rc, profs[0], int(fcfg["year"]), int(fcfg["month"]), fcfg.get("dasarian"),
                    regency_stations, db_aliases, overrides,
                )
            elif tk in ("LEGACY_BINTAN_XLSM", "LEGACY_MULTI_SHEET"):
                parsed = parse_legacy_via_existing(
                    fbytes, fname, rc, fcfg.get("start_date"), fcfg.get("end_date")
                )
            else:
                raise ValueError(f"Template berkas '{fname}' belum teridentifikasi atau tidak didukung.")

            if tk == "ARG_BMKGSOFT_10MIN" and parsed.get("ignored_warnings"):
                arg_ignored_warnings.extend(parsed["ignored_warnings"])

            if tk == "ARG_BMKGSOFT_10MIN" and parsed.get("excluded_carryover_dates"):
                excl_dates = sorted(set(parsed["excluded_carryover_dates"]))
                info_notes.append(
                    f"Berkas ARG '{fname}': tanggal {', '.join(excl_dates)} belum disertakan karena waktu ekspor "
                    f"berhenti sebelum pembacaan penutup 00:00 UTC (07:00 WIB) tanggal tersebut. "
                    f"Untuk menyertakan tanggal tersebut, unduh ekspor BMKGSoft hingga H+1."
                )

            # Strict duplicate-station overlap guard for multi-file ARG uploads
            if rc == "ARG" or tk == "ARG_BMKGSOFT_10MIN":
                overlaps_by_stn: Dict[Tuple[str, str, str], List[str]] = {}
                for e in parsed["entries"]:
                    k = (e["station_id"], e["observation_date"])
                    prev_file = global_seen_source.get(k)
                    if prev_file and prev_file != fname:
                        overlaps_by_stn.setdefault(
                            (e["station_id"], e["station_name"], prev_file), []
                        ).append(e["observation_date"])
                if overlaps_by_stn:
                    (dup_sid, dup_name, prev_file), dup_dates = next(iter(overlaps_by_stn.items()))
                    dup_dates_sorted = sorted(set(dup_dates))
                    date_span = (
                        dup_dates_sorted[0]
                        if len(dup_dates_sorted) == 1
                        else f"{dup_dates_sorted[0]} s/d {dup_dates_sorted[-1]}"
                    )
                    raise ValueError(
                        f"Duplikasi stasiun ARG terdeteksi: {dup_name} ({dup_sid}) memiliki {len(dup_dates_sorted)} tanggal "
                        f"tumpang tindih ({date_span}) pada berkas '{prev_file}' dan '{fname}'. "
                        f"Hapus salah satu berkas duplikat sebelum melanjutkan."
                    )

            file_entries = []
            for e in parsed["entries"]:
                k = (e["station_id"], e["observation_date"])
                if k in global_seen:
                    cross_file_duplicates += 1
                    continue
                global_seen.add(k)
                global_seen_source[k] = fname
                file_entries.append(e)

            all_entries.extend(file_entries)
            dates_present = sorted(set(e["observation_date"] for e in file_entries))
            is_ignored_arg = (
                tk == "ARG_BMKGSOFT_10MIN"
                and len(file_entries) == 0
                and len(parsed.get("unmapped_stations") or []) > 0
            )
            file_summaries.append({
                "file_id": fid,
                "filename": fname,
                "template_kind": tk,
                "status": "IGNORED" if is_ignored_arg else "PARSED",
                "records_count": len(file_entries),
                "recognized_stations_count": len(parsed["recognized_stations"]),
                "recognized_station_names": [
                    (s["station_name"] if isinstance(s, dict) else str(s))
                    for s in parsed["recognized_stations"]
                ],
                "unmapped_stations": parsed["unmapped_stations"],
                "ignored_warnings": parsed.get("ignored_warnings", []),
                "ignored_sheets": parsed.get("ignored_sheets", []),
                "missing_master_stations": parsed.get("missing_master_stations", []),
                "station_date_ranges": parsed.get("station_date_ranges", {}),
                "value_convention_label": parsed.get("value_convention_label"),
                "anomalies_count": len(parsed["anomalies"]),
                "out_of_range_count": parsed.get("out_of_range_count", 0),
                "excluded_carryover_dates": parsed.get("excluded_carryover_dates", []),
                "date_coverage": {
                    "start": dates_present[0] if dates_present else None,
                    "end": dates_present[-1] if dates_present else None,
                    "days_count": len(dates_present),
                },
            })
        except ValueError as ve:
            if (rc == "ARG" or tk == "ARG_BMKGSOFT_10MIN") and (
                "Duplikasi stasiun ARG" in str(ve) or "Nilai curah hujan negatif" in str(ve)
            ):
                raise
            file_summaries.append({
                "file_id": fid,
                "filename": fname,
                "template_kind": tk,
                "status": "PARSE_ERROR",
                "error": str(ve),
                "records_count": 0,
                "recognized_stations_count": 0,
                "unmapped_stations": [],
                "anomalies_count": 0,
                "out_of_range_count": 0,
                "date_coverage": {"start": None, "end": None, "days_count": 0},
            })
        except Exception as exc:
            file_summaries.append({
                "file_id": fid,
                "filename": fname,
                "template_kind": tk,
                "status": "PARSE_ERROR",
                "error": str(exc),
                "records_count": 0,
                "recognized_stations_count": 0,
                "unmapped_stations": [],
                "anomalies_count": 0,
                "out_of_range_count": 0,
                "date_coverage": {"start": None, "end": None, "days_count": 0},
            })

    enriched, counts, baseline_fp = _compare_entries_against_db(all_entries)
    dates_all = sorted(set(e["observation_date"] for e in enriched))

    # Surface any out-of-range / invalid observations directly in preview warnings
    invalid_detail_notes = [
        e["validation_note"]
        for e in enriched
        if e.get("change_type") == "INVALID" and e.get("validation_note")
    ]
    if invalid_detail_notes:
        extra_warnings.extend(invalid_detail_notes[:5])
        if len(invalid_detail_notes) > 5:
            extra_warnings.append(
                f"Terdapat {len(invalid_detail_notes) - 5} observasi INVALID lainnya di luar rentang wajar (filter 'INVALID' untuk meninjau semua)."
            )

    # Build administrative-identity-preserving breakdown & QC completeness warnings
    # (critical for unified BINTAN_TANJUNGPINANG so Kab. Bintan and Kota Tanjung Pinang
    #  remain distinct and partial/missing coverage is surfaced transparently)
    reg_cfg = REGENCY_REGISTRY.get(rc, {})
    target_master_regs = _get_target_master_regencies(rc)
    regency_breakdown: List[Dict[str, Any]] = []
    completeness_warnings: List[str] = []

    is_arg_group = bool(reg_cfg.get("is_arg_group", False))
    for master_reg_name in target_master_regs:
        m_low = master_reg_name.strip().lower()
        # For manual regencies (regency_code != "ARG"), exclude canonical ARG_STATION_IDS from
        # the expected manual completeness denominator so Kab. Bintan reports 14/14 (not 14/16).
        expected_stns = [
            s for s in regency_stations
            if (s.get("kabupaten") or "").strip().lower() == m_low
            and (is_arg_group or (s.get("station_id") or "").strip().upper() not in ARG_STATION_IDS)
        ]
        reg_entries = [
            e for e in enriched
            if (e.get("kabupaten") or "").strip().lower() == m_low
        ]
        present_sids = sorted({e["station_id"].upper() for e in reg_entries})
        present_set = set(present_sids)
        missing_stns = [
            {"station_id": s["station_id"], "station_name": s["station_name"]}
            for s in expected_stns
            if s["station_id"].upper() not in present_set
        ]
        reg_counts = {
            "total": len(reg_entries),
            "new": sum(1 for e in reg_entries if e.get("change_type") == "NEW"),
            "conflict": sum(1 for e in reg_entries if e.get("change_type") == "CONFLICT"),
            "identical": sum(1 for e in reg_entries if e.get("change_type") == "IDENTICAL"),
            "invalid": sum(1 for e in reg_entries if e.get("change_type") == "INVALID"),
        }
        regency_breakdown.append({
            "kabupaten": master_reg_name,
            "expected_stations_count": len(expected_stns),
            "recognized_stations_count": len(present_sids),
            "recognized_station_ids": present_sids,
            "missing_stations_count": len(missing_stns),
            "missing_stations": missing_stns,
            "records_count": len(reg_entries),
            "counts": reg_counts,
        })
        if reg_cfg.get("is_combined"):
            if len(present_sids) == 0:
                completeness_warnings.append(
                    f"{master_reg_name}: tidak ada pos yang ditemukan pada berkas (0/{len(expected_stns)} pos)."
                )
            elif len(missing_stns) > 0:
                completeness_warnings.append(
                    f"{master_reg_name}: {len(present_sids)}/{len(expected_stns)} pos terdeteksi ({len(missing_stns)} pos belum tercantum)."
                )

    arg_station_summary: List[Dict[str, Any]] = []
    if reg_cfg.get("is_arg_group"):
        for w in arg_ignored_warnings:
            if w not in completeness_warnings:
                completeness_warnings.append(w)

        present_arg_names: List[str] = []
        missing_arg_names: List[str] = []
        for s in regency_stations:
            sid = s["station_id"].upper()
            stn_entries = [e for e in enriched if e["station_id"].upper() == sid]
            stn_dates = sorted({e["observation_date"] for e in stn_entries})
            is_present = len(stn_entries) > 0
            if is_present:
                present_arg_names.append(s["station_name"])
            else:
                missing_arg_names.append(s["station_name"])
            arg_station_summary.append({
                "station_id": sid,
                "station_name": s["station_name"],
                "kabupaten": s["kabupaten"],
                "present": is_present,
                "records_count": len(stn_entries),
                "valid_count": sum(1 for e in stn_entries if e.get("obs_status") == "OBSERVED_VALID"),
                "zero_count": sum(1 for e in stn_entries if e.get("obs_status") == "OBSERVED_ZERO"),
                "missing_count": sum(1 for e in stn_entries if e.get("obs_status") == "MISSING"),
                "new_count": sum(1 for e in stn_entries if e.get("change_type") == "NEW"),
                "conflict_count": sum(1 for e in stn_entries if e.get("change_type") == "CONFLICT"),
                "identical_count": sum(1 for e in stn_entries if e.get("change_type") == "IDENTICAL"),
                "date_start": stn_dates[0] if stn_dates else None,
                "date_end": stn_dates[-1] if stn_dates else None,
            })

        if len(present_arg_names) == 0:
            completeness_warnings.append(
                f"Belum ada data dari 5 pos ARG kanonikal pada berkas yang dipilih (0/{len(regency_stations)} pos)."
            )
        elif len(missing_arg_names) > 0:
            completeness_warnings.append(
                f"Cakupan Pos ARG: {len(present_arg_names)}/{len(regency_stations)} pos kanonikal termuat "
                f"({', '.join(present_arg_names)}). Belum disertakan pada unggahan ini: {', '.join(missing_arg_names)} "
                f"(tetap dapat disimpan secara parsial)."
            )
    else:
        total_unmapped = sum(len(fs.get("unmapped_stations") or []) for fs in file_summaries)
        if total_unmapped > 0:
            completeness_warnings.append(
                f"Terdapat {total_unmapped} kolom/sheet pos tidak dikenal pada berkas yang dilewati (tidak disimpan ke database)."
            )

    for ew in extra_warnings:
        if ew not in completeness_warnings:
            completeness_warnings.append(ew)

    session["preview"] = {
        "entries": enriched,
        "counts": counts,
        "baseline_fingerprint": baseline_fp,
        "file_summaries": file_summaries,
        "regency_breakdown": regency_breakdown,
        "arg_station_summary": arg_station_summary,
        "completeness_warnings": completeness_warnings,
        "info_notes": info_notes,
        "cross_file_duplicates": cross_file_duplicates,
        "date_range": {"start": dates_all[0] if dates_all else None, "end": dates_all[-1] if dates_all else None},
    }

    detected_conventions = [
        fs["value_convention_label"]
        for fs in file_summaries
        if fs.get("value_convention_label")
    ]
    primary_convention_label = detected_conventions[0] if detected_conventions else None

    return {
        "batch_session_id": batch_session_id,
        "regency_code": rc,
        "regency_label": session["regency_label"],
        "is_combined": bool(reg_cfg.get("is_combined", False)),
        "is_arg_group": bool(reg_cfg.get("is_arg_group", False)),
        "counts": counts,
        "value_convention_label": primary_convention_label,
        "regency_breakdown": regency_breakdown,
        "arg_station_summary": arg_station_summary,
        "completeness_warnings": completeness_warnings,
        "info_notes": info_notes,
        "cross_file_duplicates": cross_file_duplicates,
        "date_range": session["preview"]["date_range"],
        "file_summaries": file_summaries,
        "preview_rows": enriched[:300],
        "total_preview_rows": len(enriched),
    }


def _commit_entries_to_mariadb(
    entries: List[Dict[str, Any]],
    source_label: str,
    file_name_label: str,
    file_sha256: str,
    confirm_conflicts: bool,
    correction_reason: str,
    operator: str,
    baseline_fingerprint: Optional[str] = None,
    regency_code: str = "",
) -> Dict[str, Any]:
    """
    Shared atomic transactional commit to MariaDB used by BOTH Batch Upload v2 and Manual Input v2.
    Writes to:
      - staging_rainfall_import
      - cews_rainfall_daily
      - cews_rainfall_correction_log (for CONFLICT updates with mandatory reason)
      - cews_ingestion_history (with batch_items_json so existing batch rollback works)
    """
    ensure_ingestion_history_table()

    # Re-verify baseline fingerprint if provided (concurrency protection)
    if baseline_fingerprint:
        _, _, current_fp = _compare_entries_against_db(entries)
        if current_fp != baseline_fingerprint:
            raise ValueError(
                "Data di database berubah sejak pratinjau dibuat. Harap muat ulang pratinjau sebelum menyimpan."
            )

    conflict_entries = [e for e in entries if e.get("change_type") == "CONFLICT"]
    new_entries = [e for e in entries if e.get("change_type") == "NEW"]
    invalid_entries = [e for e in entries if e.get("change_type") == "INVALID"]
    identical_entries = [e for e in entries if e.get("change_type") == "IDENTICAL"]

    if conflict_entries and confirm_conflicts and not (correction_reason or "").strip():
        raise ValueError("Alasan koreksi wajib diisi saat menyetujui pembaruan data konflik.")

    if conflict_entries and not confirm_conflicts:
        if not new_entries:
            raise ValueError(
                f"Terdapat {len(conflict_entries)} data konflik dengan database. Centang persetujuan pembaruan konflik dan isi alasan koreksi."
            )
        to_write = list(new_entries)
        rejected_count = len(conflict_entries) + len(invalid_entries)
    else:
        to_write = list(new_entries) + list(conflict_entries)
        rejected_count = len(invalid_entries)

    if not to_write:
        raise ValueError("Tidak ada data baru atau perubahan yang valid untuk disimpan.")

    batch_id = f"BATCH_CH_{regency_code or 'KEPRI'}_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:4].upper()}"
    conn = get_raw_connection()
    conn.autocommit = False

    added_cnt = 0
    updated_cnt = 0
    missing_cnt = 0
    damaged_cnt = 0
    audit_items = []

    try:
        with conn.cursor() as cur:
            for e in to_write:
                sid = e["station_id"].upper()
                sname = e.get("station_name") or sid
                d_str = e["observation_date"]
                d_obj = date.fromisoformat(d_str)
                rf_val = e["rainfall_mm"]
                obs_st = e["obs_status"]
                orig_sym = (e.get("original_symbol") or "")[:20]

                if rf_val is not None:
                    rf_val = round(float(rf_val), 2)
                    if not math.isfinite(rf_val) or rf_val < 0.0 or rf_val > MAX_DAILY_RAINFALL_MM:
                        raise ValueError(
                            f"Nilai curah hujan di luar batas wajar/database pada {sname} ({sid}) "
                            f"tanggal {d_str}: rainfall_mm={rf_val}, obs_status={obs_st}"
                        )

                if obs_st == "MISSING":
                    missing_cnt += 1
                elif obs_st == "DAMAGED":
                    damaged_cnt += 1

                is_obs = 0 if obs_st in ("MISSING", "DAMAGED") else 1
                is_mis = 1 if obs_st in ("MISSING", "DAMAGED") else 0
                data_qual = "DAMAGED" if obs_st == "DAMAGED" else ("MISSING" if obs_st == "MISSING" else "OBSERVED")

                try:
                    # 1. Staging table
                    cur.execute(
                        """
                        INSERT INTO staging_rainfall_import
                        (import_batch_id, station_id, observation_date, rainfall_mm, obs_status, original_symbol,
                         data_quality, is_observed, is_missing, is_gap_filled, rainfall_source, year, month, day, validation_status)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 0, %s, %s, %s, %s, 'COMMITTED')
                        """,
                        (
                            batch_id, sid, d_str, rf_val, obs_st, orig_sym,
                            data_qual, is_obs, is_mis, source_label, d_obj.year, d_obj.month, d_obj.day,
                        ),
                    )

                    ch_type = e.get("change_type", "NEW")
                    if ch_type == "NEW":
                        cur.execute(
                            """
                            INSERT INTO cews_rainfall_daily
                            (station_id, observation_date, rainfall_mm, obs_status, original_symbol,
                             data_quality, is_observed, is_missing, is_gap_filled, rainfall_source)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 0, %s)
                            ON DUPLICATE KEY UPDATE
                                rainfall_mm = VALUES(rainfall_mm),
                                obs_status = VALUES(obs_status),
                                original_symbol = VALUES(original_symbol),
                                data_quality = VALUES(data_quality),
                                is_observed = VALUES(is_observed),
                                is_missing = VALUES(is_missing),
                                updated_at = CURRENT_TIMESTAMP
                            """,
                            (sid, d_str, rf_val, obs_st, orig_sym, data_qual, is_obs, is_mis, source_label),
                        )
                        added_cnt += 1
                    else:
                        # CONFLICT -> log to cews_rainfall_correction_log & update
                        cur.execute(
                            """
                            INSERT INTO cews_rainfall_correction_log
                            (station_id, observation_date, old_rainfall_mm, new_rainfall_mm,
                             old_obs_status, new_obs_status, reason, approved_by, corrected_at)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
                            """,
                            (
                                sid, d_str, e.get("old_rainfall_mm"), rf_val,
                                e.get("old_obs_status"), obs_st, correction_reason.strip(), operator,
                            ),
                        )
                        cur.execute(
                            """
                            UPDATE cews_rainfall_daily
                            SET rainfall_mm = %s, obs_status = %s, original_symbol = %s,
                                data_quality = %s, is_observed = %s, is_missing = %s, is_gap_filled = 0,
                                rainfall_source = %s, updated_at = CURRENT_TIMESTAMP
                            WHERE station_id = %s AND observation_date = %s
                            """,
                            (rf_val, obs_st, orig_sym, data_qual, is_obs, is_mis, source_label, sid, d_str),
                        )
                        updated_cnt += 1
                except Exception as row_exc:
                    logger.error(
                        "Gagal commit baris curah hujan (station_id=%s, station_name=%s, observation_date=%s, rainfall_mm=%s, obs_status=%s): %s",
                        sid, sname, d_str, rf_val, obs_st, row_exc,
                    )
                    raise RuntimeError(
                        f"Gagal menyimpan baris {sname} ({sid}) tanggal {d_str} "
                        f"[rainfall_mm={rf_val}, obs_status={obs_st}]: {row_exc}"
                    ) from row_exc

                audit_items.append({
                    "station_id": sid,
                    "observation_date": d_str,
                    "rainfall_mm": rf_val,
                    "old_rainfall_mm": e.get("old_rainfall_mm"),
                    "obs_status": obs_st,
                    "old_obs_status": e.get("old_obs_status"),
                    "change_type": "UPDATED" if ch_type == "CONFLICT" else "NEW",
                })

            dates_w = [e["observation_date"] for e in to_write]
            periods_w = sorted(set(e["period_id"] for e in to_write if e.get("period_id")))
            scope_json = json.dumps({
                "regency_code": regency_code,
                "confirm_conflicts": confirm_conflicts,
                "correction_reason": correction_reason,
                "source": source_label,
                "periods": periods_w,
            })

            cur.execute(
                """
                INSERT INTO cews_ingestion_history
                (batch_id, data_type, file_name, file_sha256, date_range_start, date_range_end, target_period,
                 total_records, new_records, updated_records, identical_records, rejected_records,
                 missing_records, damaged_records, invalid_records, parser_version, approval_scope,
                 status, operator, notes, batch_items_json)
                VALUES (%s, 'CURAH_HUJAN', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'COMMITTED', %s, %s, %s)
                """,
                (
                    batch_id, file_name_label[:255], file_sha256[:64],
                    min(dates_w), max(dates_w), json.dumps(periods_w),
                    len(to_write), added_cnt, updated_cnt, len(identical_entries), rejected_count,
                    missing_cnt, damaged_cnt, len(invalid_entries), PARSER_VERSION, scope_json,
                    operator, correction_reason or f"Input CH {regency_code}",
                    json.dumps(audit_items, default=str),
                ),
            )
        conn.commit()
    except Exception as exc:
        conn.rollback()
        raise RuntimeError(f"Transaksi penyimpanan dibatalkan (rollback): {exc}")
    finally:
        conn.close()

    # Clear runtime caches to ensure immediate UI visibility (including Dashboard HTH for ARG)
    for mod_clear in ("backend.data_service", "backend.main"):
        try:
            if mod_clear == "backend.data_service":
                from backend.data_service import clear_spi_cache
                clear_spi_cache()
            else:
                import backend.main as _main_mod
                _main_mod._SNAPSHOTS_CACHE.clear()
                _main_mod._PERIODS_MANIFEST = None
        except Exception:
            pass

    return {
        "success": True,
        "batch_id": batch_id,
        "regency_code": regency_code,
        "records_added": added_cnt,
        "records_updated": updated_cnt,
        "records_identical_skipped": len(identical_entries),
        "records_rejected": rejected_count,
        "total_saved": added_cnt + updated_cnt,
        "operator": operator,
        "message": f"Berhasil menyimpan {added_cnt + updated_cnt} observasi ({added_cnt} baru, {updated_cnt} koreksi, {len(identical_entries)} identik dilewati).",
    }


def commit_batch_session(
    batch_session_id: str,
    confirm_conflicts: bool = False,
    correction_reason: str = "",
    operator: str = "OPERATOR_BMKG",
) -> Dict[str, Any]:
    _cleanup_expired_sessions()
    if batch_session_id not in _BATCH_SESSIONS:
        raise ValueError("Sesi batch tidak ditemukan atau sudah kedaluwarsa.")
    session = _BATCH_SESSIONS[batch_session_id]
    prev = session.get("preview")
    if not prev:
        raise ValueError("Pratinjau belum dijalankan untuk sesi ini.")

    fnames = [fs["filename"] for fs in prev["file_summaries"] if fs["status"] == "PARSED"]
    combined_sha = hashlib.sha256("|".join(sorted(fnames)).encode("utf-8")).hexdigest()

    result = _commit_entries_to_mariadb(
        entries=prev["entries"],
        source_label="FILE_UPLOAD_V2",
        file_name_label=", ".join(fnames) or "batch_upload.xlsx",
        file_sha256=combined_sha,
        confirm_conflicts=confirm_conflicts,
        correction_reason=correction_reason,
        operator=operator,
        baseline_fingerprint=prev["baseline_fingerprint"],
        regency_code=session["regency_code"],
    )
    result["regency_label"] = session.get("regency_label", "")
    result["regency_breakdown"] = prev.get("regency_breakdown", [])
    result["completeness_warnings"] = prev.get("completeness_warnings", [])
    _BATCH_SESSIONS.pop(batch_session_id, None)
    return result


# ==============================================================================
# 7. MULTI-DATE MANUAL INPUT (USING SAME CANONICAL ENGINE)
# ==============================================================================
def preview_manual_input_v2(
    regency_code: str,
    station_id: str,
    rows: List[Dict[str, Any]],
) -> Dict[str, Any]:
    rc = regency_code.strip().upper()
    sid = station_id.strip().upper()
    reg_stations = {s["station_id"].upper(): s for s in get_regency_stations(rc)}
    if sid not in reg_stations:
        raise ValueError(f"Stasiun '{sid}' tidak termasuk dalam wilayah {rc}.")
    stn_info = reg_stations[sid]

    parsed_entries = []
    seen_dates: Set[str] = set()
    for r in rows:
        d_str = (r.get("observation_date") or "").strip()
        raw_val = r.get("raw_value")
        rf_mm, obs_status, orig_sym = normalize_rainfall_value(raw_val, "MANUAL_CANONICAL")
        if obs_status == "NOT_PROVIDED":
            continue  # Blank row does NOT create a record

        try:
            d_obj = date.fromisoformat(d_str)
        except ValueError:
            parsed_entries.append({
                "station_id": sid,
                "station_name": stn_info["station_name"],
                "kabupaten": stn_info["kabupaten"],
                "observation_date": d_str,
                "rainfall_mm": None,
                "obs_status": "INVALID",
                "original_symbol": str(raw_val),
                "period_id": "",
                "period_label": "",
                "validation_note": "Format tanggal tidak valid (gunakan YYYY-MM-DD).",
            })
            continue

        if d_str in seen_dates:
            parsed_entries.append({
                "station_id": sid,
                "station_name": stn_info["station_name"],
                "kabupaten": stn_info["kabupaten"],
                "observation_date": d_str,
                "rainfall_mm": rf_mm,
                "obs_status": "INVALID",
                "original_symbol": orig_sym,
                "period_id": "",
                "period_label": "",
                "validation_note": "Tanggal duplikat dalam input manual.",
            })
            continue
        seen_dates.add(d_str)

        p_id, p_lbl, _, _, _ = date_to_dasarian_info(d_obj)
        parsed_entries.append({
            "station_id": sid,
            "station_name": stn_info["station_name"],
            "kabupaten": stn_info["kabupaten"],
            "observation_date": d_str,
            "rainfall_mm": rf_mm,
            "obs_status": obs_status,
            "original_symbol": orig_sym,
            "period_id": p_id,
            "period_label": p_lbl,
            "source_file": "MANUAL_INPUT",
            "template_kind": "MANUAL",
        })

    enriched, counts, baseline_fp = _compare_entries_against_db(parsed_entries)
    return {
        "regency_code": rc,
        "station_id": sid,
        "station_name": stn_info["station_name"],
        "counts": counts,
        "baseline_fingerprint": baseline_fp,
        "items": enriched,
    }


def commit_manual_input_v2(
    regency_code: str,
    station_id: str,
    rows: List[Dict[str, Any]],
    confirm_conflicts: bool = False,
    correction_reason: str = "",
    operator: str = "OPERATOR_BMKG",
    baseline_fingerprint: Optional[str] = None,
) -> Dict[str, Any]:
    prev = preview_manual_input_v2(regency_code, station_id, rows)
    return _commit_entries_to_mariadb(
        entries=prev["items"],
        source_label="MANUAL_INPUT_V2",
        file_name_label=f"MANUAL_{regency_code.upper()}_{station_id.upper()}",
        file_sha256=hashlib.sha256(json.dumps(rows, sort_keys=True).encode("utf-8")).hexdigest(),
        confirm_conflicts=confirm_conflicts,
        correction_reason=correction_reason,
        operator=operator,
        baseline_fingerprint=baseline_fingerprint,
        regency_code=regency_code.upper(),
    )


# ==============================================================================
# 8. PERIOD-BASED SOFT-DELETE (VOID) WITH PREVIEW, TRANSACTION & AUDIT TRAIL
# ==============================================================================
def preview_delete_rainfall_period(
    regency_code: str,
    start_date: str,
    end_date: str,
    station_ids: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Read-only preview of active rainfall records that would be soft-deleted (VOID)
    within a specific regency, date range, and station scope.
    """
    rc = regency_code.strip().upper()
    if rc not in REGENCY_REGISTRY:
        raise ValueError(f"Wilayah '{regency_code}' tidak valid.")

    try:
        s_dt = date.fromisoformat(start_date.strip())
        e_dt = date.fromisoformat(end_date.strip())
    except ValueError:
        raise ValueError("Format tanggal tidak valid. Gunakan YYYY-MM-DD.")
    if s_dt > e_dt:
        raise ValueError("Tanggal mulai tidak boleh lebih besar dari tanggal akhir.")

    reg_stations = {s["station_id"].upper(): s for s in get_regency_stations(rc)}
    if station_ids:
        target_sids = []
        for sid in station_ids:
            u = sid.strip().upper()
            if u not in reg_stations:
                raise ValueError(f"Stasiun '{u}' bukan bagian dari wilayah {REGENCY_REGISTRY[rc]['label']}.")
            target_sids.append(u)
        target_sids = sorted(set(target_sids))
    else:
        target_sids = sorted(reg_stations.keys())

    if not target_sids:
        raise ValueError("Tidak ada stasiun target untuk wilayah terpilih.")

    with get_db() as conn:
        with conn.cursor() as cur:
            fmt = ",".join(["%s"] * len(target_sids))
            cur.execute(
                f"""
                SELECT station_id, observation_date, rainfall_mm, obs_status, original_symbol, rainfall_source
                FROM cews_rainfall_daily
                WHERE UPPER(station_id) IN ({fmt})
                  AND observation_date BETWEEN %s AND %s
                  AND (obs_status IS NULL OR UPPER(obs_status) != 'VOID')
                ORDER BY observation_date ASC, station_id ASC
                """,
                tuple(target_sids) + (s_dt.isoformat(), e_dt.isoformat()),
            )
            rows = cur.fetchall()

    station_counts: Dict[str, int] = {}
    dates_set: Set[str] = set()
    sample_records = []

    for r in rows:
        sid = r["station_id"].upper()
        d_str = r["observation_date"].strftime("%Y-%m-%d")
        rf = float(r["rainfall_mm"]) if r["rainfall_mm"] is not None else None
        obs_st = r.get("obs_status") or "OBSERVED_VALID"
        station_counts[sid] = station_counts.get(sid, 0) + 1
        dates_set.add(d_str)
        if len(sample_records) < 200:
            sample_records.append({
                "station_id": sid,
                "station_name": reg_stations.get(sid, {}).get("station_name", sid),
                "observation_date": d_str,
                "rainfall_mm": rf,
                "obs_status": obs_st,
                "display_value": format_standard_display(rf, obs_st),
                "rainfall_source": r.get("rainfall_source") or "",
            })

    affected_stations = [
        {
            "station_id": sid,
            "station_name": reg_stations.get(sid, {}).get("station_name", sid),
            "records_count": cnt,
        }
        for sid, cnt in sorted(station_counts.items())
    ]

    return {
        "regency_code": rc,
        "regency_label": REGENCY_REGISTRY[rc]["label"],
        "start_date": s_dt.isoformat(),
        "end_date": e_dt.isoformat(),
        "scope_mode": "SELECTED_STATIONS" if station_ids else "ALL_REGENCY_STATIONS",
        "total_records": len(rows),
        "affected_stations_count": len(affected_stations),
        "affected_stations": affected_stations,
        "affected_dates_count": len(dates_set),
        "affected_dates": sorted(dates_set),
        "sample_records": sample_records,
    }


def commit_delete_rainfall_period(
    regency_code: str,
    start_date: str,
    end_date: str,
    reason: str,
    operator: str = "OPERATOR_BMKG",
    station_ids: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Atomically soft-deletes (marks obs_status='VOID', rainfall_mm=NULL) active rainfall records
    for the specified regency, date range, and station scope.
    Logs every affected record to cews_rainfall_correction_log and records a batch audit
    entry in cews_ingestion_history (enabling traceability and recovery).
    """
    if not (reason or "").strip():
        raise ValueError("Alasan penghapusan data wajib diisi.")

    preview = preview_delete_rainfall_period(regency_code, start_date, end_date, station_ids)
    if preview["total_records"] == 0:
        raise ValueError("Tidak ada data curah hujan aktif pada cakupan yang dipilih.")

    rc = preview["regency_code"]
    target_sids = [s["station_id"] for s in preview["affected_stations"]]
    s_str = preview["start_date"]
    e_str = preview["end_date"]
    batch_id = f"VOID_CH_{rc}_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:4].upper()}"

    ensure_ingestion_history_table()
    conn = get_raw_connection()
    conn.autocommit = False

    audit_items = []
    voided_count = 0
    try:
        with conn.cursor() as cur:
            fmt = ",".join(["%s"] * len(target_sids))
            cur.execute(
                f"""
                SELECT station_id, observation_date, rainfall_mm, obs_status, rainfall_source
                FROM cews_rainfall_daily
                WHERE UPPER(station_id) IN ({fmt})
                  AND observation_date BETWEEN %s AND %s
                  AND (obs_status IS NULL OR UPPER(obs_status) != 'VOID')
                FOR UPDATE
                """,
                tuple(target_sids) + (s_str, e_str),
            )
            locked_rows = cur.fetchall()

            for r in locked_rows:
                sid = r["station_id"].upper()
                d_str = r["observation_date"].strftime("%Y-%m-%d")
                old_rf = float(r["rainfall_mm"]) if r["rainfall_mm"] is not None else None
                old_st = r.get("obs_status") or "OBSERVED_VALID"

                cur.execute(
                    """
                    INSERT INTO cews_rainfall_correction_log
                    (station_id, observation_date, old_rainfall_mm, new_rainfall_mm,
                     old_obs_status, new_obs_status, reason, approved_by, corrected_at)
                    VALUES (%s, %s, %s, NULL, %s, 'VOID', %s, %s, CURRENT_TIMESTAMP)
                    """,
                    (sid, d_str, old_rf, old_st, f"[{batch_id}] {reason.strip()}", operator),
                )
                audit_items.append({
                    "station_id": sid,
                    "observation_date": d_str,
                    "old_rainfall_mm": old_rf,
                    "old_obs_status": old_st,
                    "rainfall_mm": None,
                    "obs_status": "VOID",
                    "change_type": "UPDATED",
                })

            cur.execute(
                f"""
                UPDATE cews_rainfall_daily
                SET obs_status = 'VOID',
                    rainfall_mm = NULL,
                    is_observed = 0,
                    is_missing = 1,
                    updated_at = CURRENT_TIMESTAMP
                WHERE UPPER(station_id) IN ({fmt})
                  AND observation_date BETWEEN %s AND %s
                  AND (obs_status IS NULL OR UPPER(obs_status) != 'VOID')
                """,
                tuple(target_sids) + (s_str, e_str),
            )
            voided_count = cur.rowcount

            scope_json = json.dumps({
                "action": "PERIOD_SOFT_DELETE_VOID",
                "regency_code": rc,
                "regency_label": preview["regency_label"],
                "start_date": s_str,
                "end_date": e_str,
                "station_ids": target_sids,
                "reason": reason.strip(),
            })
            cur.execute(
                """
                INSERT INTO cews_ingestion_history
                (batch_id, data_type, file_name, date_range_start, date_range_end, target_period,
                 total_records, new_records, updated_records, identical_records, rejected_records,
                 parser_version, approval_scope, status, operator, notes, batch_items_json)
                VALUES (%s, 'CURAH_HUJAN', %s, %s, %s, %s, %s, 0, %s, 0, 0, %s, %s, 'COMMITTED', %s, %s, %s)
                """,
                (
                    batch_id,
                    f"DELETE_VOID_{rc}_{s_str}_to_{e_str}",
                    s_str,
                    e_str,
                    json.dumps([f"{s_str}..{e_str}"]),
                    voided_count,
                    voided_count,
                    PARSER_VERSION,
                    scope_json,
                    operator,
                    reason.strip(),
                    json.dumps(audit_items, default=str),
                ),
            )
        conn.commit()
    except Exception as exc:
        conn.rollback()
        raise RuntimeError(f"Penghapusan data dibatalkan (rollback): {exc}")
    finally:
        conn.close()

    # Clear runtime caches so SPI & dashboard reflect VOID immediately
    for mod_name in ("backend.data_service", "backend.main"):
        try:
            if mod_name == "backend.data_service":
                from backend.data_service import clear_spi_cache
                clear_spi_cache()
            else:
                from backend.main import _SNAPSHOTS_CACHE
                _SNAPSHOTS_CACHE.clear()
        except Exception:
            pass

    return {
        "success": True,
        "batch_id": batch_id,
        "regency_code": rc,
        "regency_label": preview["regency_label"],
        "start_date": s_str,
        "end_date": e_str,
        "voided_records": voided_count,
        "affected_stations_count": len(target_sids),
        "operator": operator,
        "reason": reason.strip(),
        "message": f"Berhasil menonaktifkan (VOID) {voided_count} record curah hujan pada {len(target_sids)} stasiun ({s_str} s/d {e_str}).",
    }


# ==============================================================================
# 9. TAB 3 OPERATIONAL MANAGEMENT: QUERY, STANDARDIZED CORRECT, VOID & RECOVERY
# ==============================================================================
HUMAN_STATUS_LABELS: Dict[str, str] = {
    "OBSERVED_VALID": "Hujan Terukur",
    "OBSERVED_ZERO": "Tidak Ada Hujan",
    "TTU": "Hujan Tidak Terukur (TTU)",
    "MISSING": "Data Tidak Masuk",
    "DAMAGED": "Alat Rusak",
    "CORRECTED": "Terkoreksi",
    "VOID": "Dibatalkan (VOID)",
}


def _human_status_label(obs_status: Optional[str], rainfall_mm: Optional[float]) -> str:
    st = (obs_status or "").strip().upper()
    if st in HUMAN_STATUS_LABELS:
        if st == "CORRECTED" and rainfall_mm == 0.0:
            return "Tidak Ada Hujan (Terkoreksi)"
        return HUMAN_STATUS_LABELS[st]
    if rainfall_mm is None:
        return "Data Tidak Masuk"
    if float(rainfall_mm) == 0.0:
        return "Tidak Ada Hujan"
    return "Hujan Terukur"


def query_rainfall_records_v2(
    regency_code: Optional[str] = None,
    station_id: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    obs_status: Optional[str] = None,
    source: Optional[str] = None,
    include_void: bool = False,
    limit: int = 100,
    offset: int = 0,
) -> Dict[str, Any]:
    """Filterable query for Tab 3 Rainfall Data Management Center."""
    master = get_master_station_lookup()
    where_parts = []
    params: List[Any] = []

    if not include_void:
        where_parts.append("(obs_status IS NULL OR UPPER(obs_status) != 'VOID')")

    if regency_code and regency_code.strip().upper() in REGENCY_REGISTRY:
        reg_sids = [s["station_id"].upper() for s in get_regency_stations(regency_code)]
        if reg_sids:
            fmt = ",".join(["%s"] * len(reg_sids))
            where_parts.append(f"UPPER(station_id) IN ({fmt})")
            params.extend(reg_sids)

    if station_id and station_id.strip():
        where_parts.append("UPPER(station_id) = %s")
        params.append(station_id.strip().upper())

    if start_date and start_date.strip():
        where_parts.append("observation_date >= %s")
        params.append(start_date.strip())

    if end_date and end_date.strip():
        where_parts.append("observation_date <= %s")
        params.append(end_date.strip())

    if obs_status and obs_status.strip().upper() not in ("", "ALL"):
        where_parts.append("UPPER(obs_status) = %s")
        params.append(obs_status.strip().upper())

    if source and source.strip():
        where_parts.append("UPPER(COALESCE(rainfall_source, '')) LIKE %s")
        params.append(f"%{source.strip().upper()}%")

    where_sql = ("WHERE " + " AND ".join(where_parts)) if where_parts else ""

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) AS total FROM cews_rainfall_daily {where_sql}", tuple(params))
            total = int(cur.fetchone()["total"])

            cur.execute(
                f"""
                SELECT station_id, observation_date, rainfall_mm, obs_status, original_symbol, rainfall_source, updated_at
                FROM cews_rainfall_daily
                {where_sql}
                ORDER BY observation_date DESC, station_id ASC
                LIMIT %s OFFSET %s
                """,
                tuple(params) + (limit, offset),
            )
            rows = cur.fetchall()

    items = []
    for r in rows:
        sid = r["station_id"].upper()
        info = master.get(sid, {})
        rf = float(r["rainfall_mm"]) if r["rainfall_mm"] is not None else None
        st = (r.get("obs_status") or "OBSERVED_VALID").upper()
        items.append({
            "station_id": sid,
            "station_name": info.get("station_name", sid),
            "kabupaten": info.get("kabupaten", ""),
            "observation_date": r["observation_date"].strftime("%Y-%m-%d"),
            "rainfall_mm": rf,
            "obs_status": st,
            "status_label": _human_status_label(st, rf),
            "display_value": format_standard_display(rf, st),
            "rainfall_source": r.get("rainfall_source") or "DATABASE",
            "updated_at": str(r.get("updated_at") or ""),
        })

    return {"total": total, "limit": limit, "offset": offset, "items": items}


def correct_rainfall_record_v2(
    station_id: str,
    observation_date: str,
    value_type: str,
    rainfall_mm: Optional[float],
    reason: str,
    operator: str,
) -> Dict[str, Any]:
    """
    Standardized single-record correction supporting all 5 meteorological states:
      - OBSERVED_VALID (numeric mm > 0)
      - OBSERVED_ZERO  (0.0 mm, display '-')
      - TTU            (0.0 mm, obs_status='TTU', display 'TTU')
      - MISSING        (NULL,   obs_status='MISSING', display '9999')
      - DAMAGED        (NULL,   obs_status='DAMAGED', display '9999')
    """
    if not (reason or "").strip():
        raise ValueError("Alasan koreksi wajib diisi.")

    sid = station_id.strip().upper()
    d_str = observation_date.strip()
    date.fromisoformat(d_str)  # validate YYYY-MM-DD

    vt = value_type.strip().upper()
    if vt == "OBSERVED_VALID":
        if rainfall_mm is None or float(rainfall_mm) < 0:
            raise ValueError("Nilai hujan terukur harus berupa angka tidak negatif (>= 0 mm).")
        if abs(float(rainfall_mm) - 8888.0) < 1e-6 or float(rainfall_mm) == 0.0:
            new_rf, new_st, orig_sym = 0.0, "TTU", "TTU"
            is_obs, is_mis, data_qual = 1, 0, "OBSERVED"
        else:
            new_rf = round(float(rainfall_mm), 2)
            new_st = "OBSERVED_VALID"
            orig_sym = str(new_rf)
            is_obs, is_mis, data_qual = 1, 0, "OBSERVED"
    elif vt == "OBSERVED_ZERO":
        new_rf, new_st, orig_sym = 0.0, "OBSERVED_ZERO", "-"
        is_obs, is_mis, data_qual = 1, 0, "OBSERVED"
    elif vt == "TTU":
        new_rf, new_st, orig_sym = 0.0, "TTU", "TTU"
        is_obs, is_mis, data_qual = 1, 0, "OBSERVED"
    elif vt == "MISSING":
        new_rf, new_st, orig_sym = None, "MISSING", "9999"
        is_obs, is_mis, data_qual = 0, 1, "MISSING"
    elif vt == "DAMAGED":
        new_rf, new_st, orig_sym = None, "DAMAGED", "9999"
        is_obs, is_mis, data_qual = 0, 1, "DAMAGED"
    else:
        raise ValueError(f"Jenis nilai koreksi '{value_type}' tidak valid.")

    conn = get_raw_connection()
    conn.autocommit = False
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT station_id, observation_date, rainfall_mm, obs_status
                FROM cews_rainfall_daily
                WHERE UPPER(station_id) = %s AND observation_date = %s
                FOR UPDATE
                """,
                (sid, d_str),
            )
            existing = cur.fetchone()
            if not existing:
                raise ValueError(f"Rekaman pos {sid} tanggal {d_str} tidak ditemukan.")

            old_rf = float(existing["rainfall_mm"]) if existing["rainfall_mm"] is not None else None
            old_st = existing.get("obs_status") or "OBSERVED_VALID"

            cur.execute(
                """
                UPDATE cews_rainfall_daily
                SET rainfall_mm = %s,
                    obs_status = %s,
                    original_symbol = %s,
                    data_quality = %s,
                    is_observed = %s,
                    is_missing = %s,
                    updated_at = CURRENT_TIMESTAMP
                WHERE UPPER(station_id) = %s AND observation_date = %s
                """,
                (new_rf, new_st, orig_sym, data_qual, is_obs, is_mis, sid, d_str),
            )
            cur.execute(
                """
                INSERT INTO cews_rainfall_correction_log
                (station_id, observation_date, old_rainfall_mm, new_rainfall_mm,
                 old_obs_status, new_obs_status, reason, approved_by, corrected_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
                """,
                (sid, d_str, old_rf, new_rf, old_st, new_st, reason.strip(), operator),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    for mod_name in ("backend.data_service", "backend.main"):
        try:
            if mod_name == "backend.data_service":
                from backend.data_service import clear_spi_cache
                clear_spi_cache()
            else:
                from backend.main import _SNAPSHOTS_CACHE
                _SNAPSHOTS_CACHE.clear()
        except Exception:
            pass

    return {
        "success": True,
        "station_id": sid,
        "observation_date": d_str,
        "old_display": format_standard_display(old_rf, old_st),
        "new_display": format_standard_display(new_rf, new_st),
        "old_obs_status": old_st,
        "new_obs_status": new_st,
        "operator": operator,
        "reason": reason.strip(),
        "message": f"Rekaman {sid} ({d_str}) dikoreksi menjadi {format_standard_display(new_rf, new_st)}.",
    }


def void_selected_rainfall_records(
    records: List[Dict[str, str]],
    reason: str,
    operator: str,
) -> Dict[str, Any]:
    """Atomically soft-deletes (VOID) one or more explicitly selected rainfall records."""
    if not (reason or "").strip():
        raise ValueError("Alasan pembatalan wajib diisi.")
    if not records:
        raise ValueError("Pilih minimal satu rekaman untuk dibatalkan.")

    pairs = sorted({(r["station_id"].strip().upper(), r["observation_date"].strip()) for r in records})
    batch_id = f"VOID_CH_SEL_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:4].upper()}"

    ensure_ingestion_history_table()
    conn = get_raw_connection()
    conn.autocommit = False
    audit_items = []
    dates_affected = []

    try:
        with conn.cursor() as cur:
            for sid, d_str in pairs:
                cur.execute(
                    """
                    SELECT station_id, observation_date, rainfall_mm, obs_status
                    FROM cews_rainfall_daily
                    WHERE UPPER(station_id) = %s AND observation_date = %s
                      AND (obs_status IS NULL OR UPPER(obs_status) != 'VOID')
                    FOR UPDATE
                    """,
                    (sid, d_str),
                )
                row = cur.fetchone()
                if not row:
                    continue
                old_rf = float(row["rainfall_mm"]) if row["rainfall_mm"] is not None else None
                old_st = row.get("obs_status") or "OBSERVED_VALID"

                cur.execute(
                    """
                    UPDATE cews_rainfall_daily
                    SET obs_status = 'VOID', rainfall_mm = NULL, is_observed = 0, is_missing = 1, updated_at = CURRENT_TIMESTAMP
                    WHERE UPPER(station_id) = %s AND observation_date = %s
                    """,
                    (sid, d_str),
                )
                cur.execute(
                    """
                    INSERT INTO cews_rainfall_correction_log
                    (station_id, observation_date, old_rainfall_mm, new_rainfall_mm,
                     old_obs_status, new_obs_status, reason, approved_by, corrected_at)
                    VALUES (%s, %s, %s, NULL, %s, 'VOID', %s, %s, CURRENT_TIMESTAMP)
                    """,
                    (sid, d_str, old_rf, old_st, f"[{batch_id}] {reason.strip()}", operator),
                )
                audit_items.append({
                    "station_id": sid,
                    "observation_date": d_str,
                    "old_rainfall_mm": old_rf,
                    "old_obs_status": old_st,
                    "rainfall_mm": None,
                    "obs_status": "VOID",
                    "change_type": "UPDATED",
                })
                dates_affected.append(d_str)

            if not audit_items:
                raise ValueError("Tidak ada rekaman aktif yang cocok untuk dibatalkan.")

            scope_json = json.dumps({
                "action": "SELECTED_SOFT_DELETE_VOID",
                "count": len(audit_items),
                "reason": reason.strip(),
            })
            cur.execute(
                """
                INSERT INTO cews_ingestion_history
                (batch_id, data_type, file_name, date_range_start, date_range_end, target_period,
                 total_records, new_records, updated_records, identical_records, rejected_records,
                 parser_version, approval_scope, status, operator, notes, batch_items_json)
                VALUES (%s, 'CURAH_HUJAN', %s, %s, %s, %s, %s, 0, %s, 0, 0, %s, %s, 'COMMITTED', %s, %s, %s)
                """,
                (
                    batch_id,
                    f"DELETE_VOID_SELECTED_{len(audit_items)}_RECORDS",
                    min(dates_affected),
                    max(dates_affected),
                    json.dumps([f"{min(dates_affected)}..{max(dates_affected)}"]),
                    len(audit_items),
                    len(audit_items),
                    PARSER_VERSION,
                    scope_json,
                    operator,
                    reason.strip(),
                    json.dumps(audit_items, default=str),
                ),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return {
        "success": True,
        "batch_id": batch_id,
        "voided_records": len(audit_items),
        "operator": operator,
        "message": f"Berhasil membatalkan (VOID) {len(audit_items)} rekaman terpilih.",
    }


def recover_void_batch_v2(
    batch_id: str,
    reason: str,
    operator: str,
) -> Dict[str, Any]:
    """
    Safely recovers records from a VOID batch with conflict protection:
    - Only restores records that are STILL in VOID status.
    - If a record was modified/corrected after the VOID, skips it and reports conflict count.
    """
    if not (reason or "").strip():
        raise ValueError("Alasan pemulihan batch wajib diisi.")

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM cews_ingestion_history WHERE batch_id = %s", (batch_id,))
            batch = cur.fetchone()
    if not batch:
        raise ValueError(f"Batch '{batch_id}' tidak ditemukan.")
    if batch.get("status") == "CANCELLED":
        raise ValueError(f"Batch '{batch_id}' sudah dipulihkan/dibatalkan sebelumnya.")

    items = json.loads(batch.get("batch_items_json") or "[]")
    if not items:
        raise ValueError("Batch ini tidak memiliki detail rekaman untuk dipulihkan.")

    conn = get_raw_connection()
    conn.autocommit = False
    restored_cnt = 0
    conflict_skipped = 0
    conflicts = []

    try:
        with conn.cursor() as cur:
            for item in items:
                sid = item["station_id"].upper()
                d_str = item["observation_date"]
                old_rf = item.get("old_rainfall_mm")
                old_st = item.get("old_obs_status") or "OBSERVED_VALID"

                cur.execute(
                    """
                    SELECT rainfall_mm, obs_status FROM cews_rainfall_daily
                    WHERE UPPER(station_id) = %s AND observation_date = %s
                    FOR UPDATE
                    """,
                    (sid, d_str),
                )
                curr = cur.fetchone()
                if not curr:
                    conflict_skipped += 1
                    continue

                curr_st = (curr.get("obs_status") or "").upper()
                if curr_st != "VOID":
                    # Conflict check: record was already re-imported or corrected after VOID!
                    conflict_skipped += 1
                    conflicts.append({"station_id": sid, "observation_date": d_str, "current_status": curr_st})
                    continue

                is_obs = 0 if old_st in ("MISSING", "DAMAGED") else 1
                is_mis = 1 if old_st in ("MISSING", "DAMAGED") else 0
                cur.execute(
                    """
                    UPDATE cews_rainfall_daily
                    SET rainfall_mm = %s, obs_status = %s, is_observed = %s, is_missing = %s, updated_at = CURRENT_TIMESTAMP
                    WHERE UPPER(station_id) = %s AND observation_date = %s
                    """,
                    (old_rf, old_st, is_obs, is_mis, sid, d_str),
                )
                cur.execute(
                    """
                    INSERT INTO cews_rainfall_correction_log
                    (station_id, observation_date, old_rainfall_mm, new_rainfall_mm,
                     old_obs_status, new_obs_status, reason, approved_by, corrected_at)
                    VALUES (%s, %s, NULL, %s, 'VOID', %s, %s, %s, CURRENT_TIMESTAMP)
                    """,
                    (sid, d_str, old_rf, old_st, f"Pemulihan batch {batch_id}: {reason.strip()}", operator),
                )
                restored_cnt += 1

            cur.execute(
                """
                UPDATE cews_ingestion_history
                SET status = 'CANCELLED', cancellation_reason = %s, cancelled_by = %s, cancelled_at = CURRENT_TIMESTAMP
                WHERE batch_id = %s
                """,
                (f"RECOVERED: {reason.strip()}", operator, batch_id),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return {
        "success": True,
        "batch_id": batch_id,
        "restored_records": restored_cnt,
        "conflict_skipped": conflict_skipped,
        "conflicts": conflicts[:20],
        "operator": operator,
        "message": f"Pemulihan selesai: {restored_cnt} rekaman diaktifkan kembali, {conflict_skipped} dilewati karena konflik perubahan baru.",
    }
