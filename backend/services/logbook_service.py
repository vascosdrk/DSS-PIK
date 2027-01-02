"""
Operational Logbook, Monthly Duty Schedule (Jadwal Dinas) & Timeliness Scoring Engine
Sprint 3.1 (Phase 1) — BMKG Stasiun Meteorologi Kelas II Raja Haji Fisabilillah Tanjungpinang
"""

from __future__ import annotations

import calendar
import json
import logging
import threading
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from backend.database import get_db

logger = logging.getLogger(__name__)

WIB_TZ = timezone(timedelta(hours=7))

# ==============================================================================
# OFFICIAL SHIFT CODE DICTIONARY & WORKING HOURS
# ==============================================================================
SHIFT_CODES: Dict[str, Dict[str, Any]] = {
    "R": {
        "code": "R",
        "label": "Reguler",
        "description": "Senin–Kamis 07.30–16.00 WIB, Jumat 07.30–16.30 WIB",
        "hours": 8.0,
        "is_klimat_on_duty": True,
        "is_obs": False,
        "is_work": True,
    },
    "AK": {
        "code": "AK",
        "label": "Analis Klimatologi",
        "description": "Dinas Analis Klimatologi 08.00–16.00 WIB",
        "hours": 8.0,
        "is_klimat_on_duty": True,
        "is_obs": False,
        "is_work": True,
    },
    "OBS": {
        "code": "OBS",
        "label": "Dinas Observasi",
        "description": "Dinas Operasional Observasi Meteorologi (terpisah dari piket R/AK Klimat)",
        "hours": 8.0,
        "is_klimat_on_duty": False,
        "is_obs": True,
        "is_work": True,
    },
    "L": {
        "code": "L",
        "label": "Libur",
        "description": "Libur terjadwal / akhir pekan",
        "hours": 0.0,
        "is_klimat_on_duty": False,
        "is_obs": False,
        "is_work": False,
    },
    "C": {
        "code": "C",
        "label": "Cuti",
        "description": "Cuti tahunan / cuti resmi",
        "hours": 0.0,
        "is_klimat_on_duty": False,
        "is_obs": False,
        "is_work": False,
    },
    "LN": {
        "code": "LN",
        "label": "Libur Nasional",
        "description": "Hari Libur Nasional",
        "hours": 0.0,
        "is_klimat_on_duty": False,
        "is_obs": False,
        "is_work": False,
    },
    "CB": {
        "code": "CB",
        "label": "Cuti Bersama",
        "description": "Cuti Bersama Nasional",
        "hours": 0.0,
        "is_klimat_on_duty": False,
        "is_obs": False,
        "is_work": False,
    },
}

VALID_SHIFT_CODES = tuple(SHIFT_CODES.keys())
VALID_CATEGORIES = ("HARIAN", "DASARIAN", "BULANAN", "MUSIMAN")
VALID_ENTRY_STATUSES = ("SELESAI", "KENDALA")
VALID_PARAF_STATUSES = ("PENDING", "APPROVED")

KENDALA_CATEGORIES = (
    "AWOS OFF",
    "Web Error",
    "Proses Perencanaan",
    "Jaringan/Server",
    "Lainnya",
)

# Official 2-letter initials (Opsi B — Sprint 3.5)
DEFAULT_PERSONNEL_INITIALS: Dict[str, str] = {
    "Atikah": "AT",
    "Ade": "AD",
    "Vasco": "VS",
    "Yazid": "YZ",
    "Fauzan": "FZ",
    "Wulung": "WL",
    "Sandi": "SN",
}


def resolve_personnel_initials(short_name: str, explicit_initials: Optional[str] = None) -> str:
    if explicit_initials and str(explicit_initials).strip():
        return str(explicit_initials).strip().upper()[:8]
    sn = (short_name or "").strip()
    if sn in DEFAULT_PERSONNEL_INITIALS:
        return DEFAULT_PERSONNEL_INITIALS[sn]
    clean = "".join(ch for ch in sn.upper() if ch.isalnum())
    return clean[:2] if len(clean) >= 2 else (clean or "??")


# ==============================================================================
# OFFICIAL SEED DATA (TIM API — STAMET RHF TANJUNGPINANG 2027)
# ==============================================================================
SEED_PERSONNEL: List[Dict[str, Any]] = [
    {
        "full_name": "Atikah Rozanah Niri, S.Tr",
        "short_name": "Atikah",
        "initials": "AT",
        "role": "ketua_tim",
        "unit": "Tim API",
        "sort_order": 1,
    },
    {
        "full_name": "Ade Nova Fitrianto, S.Tr.Klim",
        "short_name": "Ade",
        "initials": "AD",
        "role": "anggota",
        "unit": "Tim API",
        "sort_order": 2,
    },
    {
        "full_name": "Vasco Yehezkiel Sidauruk, S.Tr.Klim",
        "short_name": "Vasco",
        "initials": "VS",
        "role": "anggota",
        "unit": "Tim API",
        "sort_order": 3,
    },
    {
        "full_name": "Yazid Berlianul Abid, S.Tr.Klim",
        "short_name": "Yazid",
        "initials": "YZ",
        "role": "anggota",
        "unit": "Tim API",
        "sort_order": 4,
    },
    {
        "full_name": "Ahmad Fauzan Wicaksono, S.Tr.Klim",
        "short_name": "Fauzan",
        "initials": "FZ",
        "role": "anggota",
        "unit": "Tim API",
        "sort_order": 5,
    },
    {
        "full_name": "Wulung Sanjaya, S.Tr.Klim",
        "short_name": "Wulung",
        "initials": "WL",
        "role": "anggota",
        "unit": "Tim API",
        "sort_order": 6,
    },
    {
        "full_name": "Sandi Yusuf Nurhuda, S.Tr.Klim",
        "short_name": "Sandi",
        "initials": "SN",
        "role": "anggota",
        "unit": "Tim API",
        "sort_order": 7,
    },
]


def _act(
    code: str,
    category: str,
    item_no: str,
    description: str,
    deadline_label: str,
    deadline_days: Optional[int],
    scoring_type: str,
    penalty_label: str,
    *,
    parent_code: Optional[str] = None,
    scoring_config: Optional[Dict[str, Any]] = None,
    is_kpi_utama: bool = False,
    skp_target_label: Optional[str] = None,
    skp_multiplier: int = 1,
    evidence_hint: Optional[str] = None,
    autofill_rule: str = "ON_DUTY_DAY",
) -> Dict[str, Any]:
    return {
        "code": code,
        "category": category,
        "parent_code": parent_code,
        "item_no": item_no,
        "description": description,
        "deadline_label": deadline_label,
        "deadline_days": deadline_days,
        "scoring_type": scoring_type,
        "scoring_config_json": json.dumps(scoring_config or {}, ensure_ascii=False),
        "penalty_label": penalty_label,
        "is_kpi_utama": is_kpi_utama,
        "skp_target_label": skp_target_label,
        "skp_multiplier": skp_multiplier,
        "evidence_hint": evidence_hint,
        "autofill_rule": autofill_rule,
    }


SEED_ACTIVITIES: List[Dict[str, Any]] = [
    # ------------------------------------------------------------------
    # HARIAN (3 items)
    # ------------------------------------------------------------------
    _act(
        "HARIAN_01",
        "HARIAN",
        "1",
        "Rekapitulasi data AWOS Tambelan",
        "H0",
        0,
        "STRICT",
        ">H0 = 0%",
        skp_target_label="Uraian tugas Fct",
        autofill_rule="ON_DUTY_DAY",
    ),
    _act(
        "HARIAN_02",
        "HARIAN",
        "2",
        "Rekapitulasi Data Curah Hujan Harian Pos Hujan Kerjasama Pulau Bintan",
        "H0",
        0,
        "STRICT",
        ">H0 = 0%",
        skp_target_label="10x12",
        evidence_hint="Sheet, dan SS WAG",
        autofill_rule="ON_DUTY_DAY",
    ),
    _act(
        "HARIAN_03",
        "HARIAN",
        "3",
        "Pembuatan Peta Analisa Curah Hujan Harian/Ekstrem",
        "H0",
        0,
        "STRICT",
        ">H0 = 0%",
        skp_target_label="10x12",
        evidence_hint="Hasil olahan peta",
        autofill_rule="ON_DUTY_DAY",
    ),
    # ------------------------------------------------------------------
    # DASARIAN (11 items + 4 sub-items = 15 rows)
    # ------------------------------------------------------------------
    _act(
        "DAS_01",
        "DASARIAN",
        "1",
        "Melaporkan Data Pos Hujan Kerjasama Pulau Bintan ke WAG Koordinator",
        "H0",
        0,
        "TIERED",
        "H+1=50%, H+2=25%, >H+2=0%",
        scoring_config={"1": 50, "2": 25, "default": 0},
        autofill_rule="ON_DUTY_DAY",
    ),
    _act(
        "DAS_02",
        "DASARIAN",
        "2",
        "Rekapitulasi Data Curah Hujan Pos Hujan Kerjasama Prov. Kepulauan Riau per dasarian",
        "H+2",
        2,
        "STRICT",
        ">H+2 = 0%",
        autofill_rule="ON_DUTY_DAY",
    ),
    _act(
        "DAS_03",
        "DASARIAN",
        "3",
        "Input Data Curah Hujan Dasarian Prov. Kepulauan Riau di BMKGSatu",
        "H+2",
        2,
        "STRICT",
        ">H+2 = 0%",
        autofill_rule="ON_DUTY_DAY",
    ),
    _act(
        "DAS_04",
        "DASARIAN",
        "4",
        "Melaporkan monitoring HTH Prov. Kepulauan Riau ke Direktorat Perubahan Iklim via email Klimatkepri@gmail.com",
        "H+2",
        2,
        "STRICT",
        ">H+2 = 0%",
        autofill_rule="ON_DUTY_DAY",
    ),
    _act(
        "DAS_05",
        "DASARIAN",
        "5",
        "Verifikasi Prakiraan Curah Hujan dan Sifat Hujan Dasarian Prov. Kepulauan Riau",
        "H+3",
        3,
        "STRICT",
        ">H+3 = 0%",
        autofill_rule="ON_DUTY_DAY",
    ),
    _act(
        "DAS_06",
        "DASARIAN",
        "6",
        "Peringatan Dini Iklim Ekstrem Prov. Kepulauan Riau (PDCHT / PDKM)",
        "H0",
        0,
        "STRICT",
        ">H0 = 0%",
        autofill_rule="ON_DUTY_DAY",
    ),
    _act(
        "DAS_07",
        "DASARIAN",
        "7",
        "Analisis Curah Hujan dan Sifat Hujan Dasarian Prov. Kepulauan Riau",
        "H+2",
        2,
        "STRICT",
        ">H+2 = 0%",
        is_kpi_utama=True,
        autofill_rule="ON_DUTY_DAY",
    ),
    _act(
        "DAS_08",
        "DASARIAN",
        "8",
        "Analisis Dasarian Monitoring HTH Prov. Kepulauan Riau",
        "H+2",
        2,
        "STRICT",
        ">H+2 = 0%",
        is_kpi_utama=True,
        autofill_rule="ON_DUTY_DAY",
    ),
    _act(
        "DAS_09",
        "DASARIAN",
        "9",
        "Prakiraan Curah Hujan dan Sifat Hujan Dasarian Prov. Kepulauan Riau",
        "H0",
        0,
        "TIERED",
        "H+1=50%, H+2=25%, H+3=25%, >H+3=0%",
        scoring_config={"1": 50, "2": 25, "3": 25, "default": 0},
        is_kpi_utama=True,
        autofill_rule="ON_DUTY_DAY",
    ),
    _act(
        "DAS_10",
        "DASARIAN",
        "10",
        "Diseminasi Analisis dan Prakiraan Dasarian Prov. Kepulauan Riau",
        "H+3",
        3,
        "STRICT",
        ">H+3 = 0%",
        is_kpi_utama=True,
        autofill_rule="ON_DUTY_DAY",
    ),
    _act(
        "DAS_10A",
        "DASARIAN",
        "a",
        "Surat pengantar ke KUPT Prov. Kepulauan Riau via Srikandi + email stamet.tanjungpinang@bmkg.go.id",
        "H+3",
        3,
        "STRICT",
        ">H+3 = 0%",
        parent_code="DAS_10",
        autofill_rule="ON_DUTY_DAY",
    ),
    _act(
        "DAS_10B",
        "DASARIAN",
        "b",
        "Infografis dasarian ke Instagram & X",
        "H+3",
        3,
        "STRICT",
        ">H+3 = 0%",
        parent_code="DAS_10",
        autofill_rule="ON_DUTY_DAY",
    ),
    _act(
        "DAS_10C",
        "DASARIAN",
        "c",
        "SIH3 Nasional (Monitoring HTH)",
        "H+3",
        3,
        "STRICT",
        ">H+3 = 0%",
        parent_code="DAS_10",
        autofill_rule="ON_DUTY_DAY",
    ),
    _act(
        "DAS_10D",
        "DASARIAN",
        "d",
        "SIH3 Prov. Kepulauan Riau (Prakiraan CH, SH, monitoring HTH)",
        "H+3",
        3,
        "STRICT",
        ">H+3 = 0%",
        parent_code="DAS_10",
        autofill_rule="ON_DUTY_DAY",
    ),
    _act(
        "DAS_11",
        "DASARIAN",
        "11",
        "Update Perkembangan Musim Prov. Kepulauan Riau",
        "H+1",
        1,
        "STRICT",
        ">H+1 = 0%",
        autofill_rule="ON_DUTY_DAY",
    ),
    # ------------------------------------------------------------------
    # BULANAN (11 items + 6 sub-items = 17 rows)
    # ------------------------------------------------------------------
    _act(
        "BUL_01",
        "BULANAN",
        "1",
        "Rekapitulasi Data Alat Otomatis (ARG / AWS) di Pulau Bintan",
        "H+10",
        10,
        "STRICT",
        ">H+10 = 0%",
        autofill_rule="ON_DUTY_MONTH",
    ),
    _act(
        "BUL_02",
        "BULANAN",
        "2",
        "Mengumpulkan data Fklim Prov. Kepulauan Riau dari masing-masing Stamet",
        "H+5",
        5,
        "PROGRESSIVE_RATIO",
        "(5/tgl)×100%; >10 = 0%",
        scoring_config={"cutoff_day": 10},
        skp_target_label="6x12",
        skp_multiplier=6,
        autofill_rule="ON_DUTY_MONTH",
    ),
    _act(
        "BUL_03",
        "BULANAN",
        "3",
        "Analisis Curah Hujan dan Sifat Hujan Bulanan Prov. Kepulauan Riau",
        "H+2",
        2,
        "PROGRESSIVE_RATIO",
        "(2/tgl)×100%; >10 = 0%",
        scoring_config={"cutoff_day": 10},
        is_kpi_utama=True,
        autofill_rule="ON_DUTY_MONTH",
    ),
    _act(
        "BUL_04",
        "BULANAN",
        "4",
        "Analisis KAT Bulanan Prov. Kepulauan Riau",
        "H+5",
        5,
        "PROGRESSIVE_RATIO",
        "(5/tgl)×100%; >10 = 0%",
        scoring_config={"cutoff_day": 10},
        is_kpi_utama=True,
        autofill_rule="ON_DUTY_MONTH",
    ),
    _act(
        "BUL_05",
        "BULANAN",
        "5",
        "Analisis SPI Bulanan Prov. Kepulauan Riau",
        "H+8",
        8,
        "PROGRESSIVE_RATIO",
        "(8/tgl)×100%; >10 = 0%",
        scoring_config={"cutoff_day": 10},
        is_kpi_utama=True,
        autofill_rule="ON_DUTY_MONTH",
    ),
    _act(
        "BUL_06",
        "BULANAN",
        "6",
        "Prakiraan Curah Hujan dan Sifat Hujan Bulanan Prov. Kepulauan Riau",
        "H+8",
        8,
        "PROGRESSIVE_RATIO",
        "(8/tgl)×100%; >10 = 0%",
        scoring_config={"cutoff_day": 10},
        is_kpi_utama=True,
        autofill_rule="ON_DUTY_MONTH",
    ),
    _act(
        "BUL_07",
        "BULANAN",
        "7",
        "Prakiraan SPI Bulanan Prov. Kepulauan Riau",
        "H+8",
        8,
        "PROGRESSIVE_RATIO",
        "(8/tgl)×100%; >10 = 0%",
        scoring_config={"cutoff_day": 10},
        is_kpi_utama=True,
        autofill_rule="ON_DUTY_MONTH",
    ),
    _act(
        "BUL_08",
        "BULANAN",
        "8",
        "Diseminasi Analisis dan Prakiraan Bulanan Kepulauan Riau",
        "H+8",
        8,
        "PROGRESSIVE_RATIO",
        "(8/tgl)×100%; >10 = 0%",
        scoring_config={"cutoff_day": 10},
        is_kpi_utama=True,
        autofill_rule="ON_DUTY_MONTH",
    ),
    _act(
        "BUL_08A",
        "BULANAN",
        "a",
        "Surat pengantar ke KUPT Prov. Kepulauan Riau via Srikandi + email stamet.tanjungpinang@bmkg.go.id",
        "H+8",
        8,
        "PROGRESSIVE_RATIO",
        "(8/tgl)×100%; >10 = 0%",
        parent_code="BUL_08",
        scoring_config={"cutoff_day": 10},
        autofill_rule="ON_DUTY_MONTH",
    ),
    _act(
        "BUL_08B",
        "BULANAN",
        "b",
        "Infografis bulanan ke Instagram & X + upload buletin ke web Stamet Tanjungpinang",
        "H+8",
        8,
        "PROGRESSIVE_RATIO",
        "(8/tgl)×100%; >10 = 0%",
        parent_code="BUL_08",
        scoring_config={"cutoff_day": 10},
        autofill_rule="ON_DUTY_MONTH",
    ),
    _act(
        "BUL_08C",
        "BULANAN",
        "c",
        "SIH3 Prov. Kepulauan Riau (Prakiraan CH, SH)",
        "H+8",
        8,
        "PROGRESSIVE_RATIO",
        "(8/tgl)×100%; >10 = 0%",
        parent_code="BUL_08",
        scoring_config={"cutoff_day": 10},
        autofill_rule="ON_DUTY_MONTH",
    ),
    _act(
        "BUL_09",
        "BULANAN",
        "9",
        "Verifikasi Prakiraan Curah Hujan dan Sifat Hujan Bulanan Prov. Kepulauan Riau",
        "H+3",
        3,
        "STRICT",
        ">H+3 = 0%",
        autofill_rule="ON_DUTY_MONTH",
    ),
    _act(
        "BUL_10",
        "BULANAN",
        "10",
        "Pembuatan dan diseminasi Buletin Cuaca dan Iklim Prov. Kepulauan Riau",
        "H+20",
        20,
        "PROGRESSIVE_RATIO",
        "(20/tgl)×100%; >31 = 0%",
        scoring_config={"cutoff_day": 31},
        autofill_rule="ALL_TIM_API",
    ),
    _act(
        "BUL_10A",
        "BULANAN",
        "a",
        "Via WhatsApp (Keluarga Stamet TNJ, Forecaster Ops Kepri, Info Cuaca BMKG Kepri, Pos Hujan Tanjungpinang, Data Pos Hujan Kepri, Bu Desi Prov)",
        "H+20",
        20,
        "PROGRESSIVE_RATIO",
        "(20/tgl)×100%; >31 = 0%",
        parent_code="BUL_10",
        scoring_config={"cutoff_day": 31},
        autofill_rule="ALL_TIM_API",
    ),
    _act(
        "BUL_10B",
        "BULANAN",
        "b",
        "Via email stamet.tanjungpinang@bmkg.go.id ke 40 stakeholder",
        "H+20",
        20,
        "PROGRESSIVE_RATIO",
        "(20/tgl)×100%; >31 = 0%",
        parent_code="BUL_10",
        scoring_config={"cutoff_day": 31},
        autofill_rule="ALL_TIM_API",
    ),
    _act(
        "BUL_10C",
        "BULANAN",
        "c",
        "SIH3 Prov. Kepulauan Riau",
        "H+20",
        20,
        "PROGRESSIVE_RATIO",
        "(20/tgl)×100%; >31 = 0%",
        parent_code="BUL_10",
        scoring_config={"cutoff_day": 31},
        autofill_rule="ALL_TIM_API",
    ),
    _act(
        "BUL_11",
        "BULANAN",
        "11",
        "Arsip produk KAT dan SPI dari website iklim.bmkg.go.id",
        "H+10",
        10,
        "STRICT",
        ">H+10 = 0%",
        autofill_rule="ON_DUTY_MONTH",
    ),
    # ------------------------------------------------------------------
    # MUSIMAN (3 items + 3 sub-items = 6 rows)
    # ------------------------------------------------------------------
    _act(
        "MUS_01",
        "MUSIMAN",
        "1",
        "Prakiraan Musim Prov. Kepulauan Riau",
        "H0",
        0,
        "STRICT",
        ">H0 = 0%",
        skp_target_label="2x1",
        autofill_rule="ALL_TIM_API",
    ),
    _act(
        "MUS_02",
        "MUSIMAN",
        "2",
        "Verifikasi Prakiraan Musim Prov. Kepulauan Riau",
        "H0",
        0,
        "STRICT",
        ">H0 = 0%",
        skp_target_label="2x1",
        autofill_rule="ALL_TIM_API",
    ),
    _act(
        "MUS_03",
        "MUSIMAN",
        "3",
        "Pembuatan dan diseminasi Buletin Prediksi Musim Prov. Kepulauan Riau",
        "H+10 dari tanggal pusat",
        10,
        "PROGRESSIVE_RATIO",
        "(10/H+n)×100%; >31 = 0%",
        scoring_config={"cutoff_day": 31},
        skp_target_label="2x1",
        autofill_rule="ALL_TIM_API",
    ),
    _act(
        "MUS_03A",
        "MUSIMAN",
        "a",
        "Via WhatsApp (6 grup operasional)",
        "H+10 dari tanggal pusat",
        10,
        "PROGRESSIVE_RATIO",
        "(10/H+n)×100%; >31 = 0%",
        parent_code="MUS_03",
        scoring_config={"cutoff_day": 31},
        skp_target_label="2x1",
        autofill_rule="ALL_TIM_API",
    ),
    _act(
        "MUS_03B",
        "MUSIMAN",
        "b",
        "Via email stamet.tanjungpinang@bmkg.go.id ke 40 stakeholder",
        "H+10 dari tanggal pusat",
        10,
        "PROGRESSIVE_RATIO",
        "(10/H+n)×100%; >31 = 0%",
        parent_code="MUS_03",
        scoring_config={"cutoff_day": 31},
        skp_target_label="2x1",
        autofill_rule="ALL_TIM_API",
    ),
    _act(
        "MUS_03C",
        "MUSIMAN",
        "c",
        "SIH3 Prov. Kepulauan Riau",
        "H+10 dari tanggal pusat",
        10,
        "PROGRESSIVE_RATIO",
        "(10/H+n)×100%; >31 = 0%",
        parent_code="MUS_03",
        scoring_config={"cutoff_day": 31},
        skp_target_label="2x1",
        autofill_rule="ALL_TIM_API",
    ),
]


def _expand_jan_2027_ranges(ranges: Sequence[Tuple[int, int, str]]) -> Dict[int, str]:
    out: Dict[int, str] = {}
    for start_d, end_d, code in ranges:
        for d in range(start_d, end_d + 1):
            out[d] = code
    return out


# Official January 2027 seed from 01. JANUARI 2027.pdf
SEED_JAN_2027_SCHEDULE: Dict[str, Dict[int, str]] = {
    "Atikah": _expand_jan_2027_ranges(
        [
            (1, 3, "C"),
            (4, 4, "R"),
            (5, 5, "LN"),
            (6, 8, "R"),
            (9, 10, "L"),
            (11, 14, "R"),
            (15, 16, "L"),
            (17, 22, "R"),
            (23, 24, "L"),
            (25, 29, "R"),
            (30, 31, "L"),
        ]
    ),
    "Ade": _expand_jan_2027_ranges(
        [
            (1, 2, "L"),
            (3, 6, "AK"),
            (7, 8, "L"),
            (9, 12, "AK"),
            (13, 14, "L"),
            (15, 18, "AK"),
            (19, 20, "L"),
            (21, 24, "AK"),
            (25, 26, "L"),
            (27, 30, "AK"),
            (31, 31, "L"),
        ]
    ),
    "Vasco": _expand_jan_2027_ranges(
        [
            (1, 4, "AK"),
            (5, 6, "L"),
            (7, 10, "AK"),
            (11, 12, "L"),
            (13, 16, "AK"),
            (17, 18, "L"),
            (19, 22, "AK"),
            (23, 24, "L"),
            (25, 28, "AK"),
            (29, 30, "L"),
            (31, 31, "AK"),
        ]
    ),
    "Yazid": _expand_jan_2027_ranges([(1, 31, "OBS")]),
    "Fauzan": _expand_jan_2027_ranges([(1, 31, "OBS")]),
    "Wulung": _expand_jan_2027_ranges([(1, 31, "OBS")]),
    "Sandi": _expand_jan_2027_ranges([(1, 31, "OBS")]),
}

_INIT_LOCK = threading.Lock()


# ==============================================================================
# DATE & SCORING ENGINE HELPERS
# ==============================================================================
def _coerce_date(val: Any) -> date:
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    if isinstance(val, str):
        return date.fromisoformat(val.strip()[:10])
    raise ValueError(f"Format tanggal tidak valid: {val!r}")


def resolve_default_reference_date(category: str, entry_date: date) -> date:
    """Resolve sensible default H0 reference date for a given activity category."""
    cat = (category or "").upper()
    if cat == "HARIAN":
        return entry_date
    if cat == "DASARIAN":
        if entry_date.day >= 21:
            return date(entry_date.year, entry_date.month, 21)
        if entry_date.day >= 11:
            return date(entry_date.year, entry_date.month, 11)
        return date(entry_date.year, entry_date.month, 1)
    if cat == "BULANAN":
        return date(entry_date.year, entry_date.month, 1)
    # MUSIMAN defaults to entry_date (user can edit to tanggal pusat for Buletin Prediksi Musim)
    return entry_date


def _parse_scoring_config(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            return {}
    return {}


def compute_entry_score(
    activity: Dict[str, Any],
    entry_date: date,
    status: str = "SELESAI",
    reference_date: Optional[date] = None,
    exclude_from_kpi: bool = False,
) -> Tuple[Optional[float], date, int]:
    """
    Deterministic timeliness scoring engine.
    Returns (score_pct, effective_reference_date, delta_or_day_metric).

    Rules:
    - KENDALA: returns None if exclude_from_kpi is True, else 0.0.
    - STRICT: 100.0 if metric <= deadline_days else 0.0.
      * HARIAN/DASARIAN/MUSIMAN: metric = max(0, (entry_date - ref_date).days)
      * BULANAN: metric = day_num = (entry_date - ref_date).days + 1 (equals entry_date.day when ref_date is 1st of month)
    - TIERED: 100.0 if delta <= 0, else lookup str(delta) in scoring_config_json, else default (0.0).
    - PROGRESSIVE_RATIO:
      * BULANAN: day_num = (entry_date - ref_date).days + 1 (equals entry_date.day when ref_date is 1st of month)
        if day_num <= deadline_days -> 100.0
        elif cutoff_day and day_num > cutoff_day -> 0.0
        else -> round((deadline_days / day_num) * 100.0, 2)
      * MUSIMAN / others: delta = (entry_date - ref_date).days
        if delta <= deadline_days -> 100.0
        elif cutoff_day and delta > cutoff_day -> 0.0
        else -> round((deadline_days / delta) * 100.0, 2)
    """
    ed = _coerce_date(entry_date)
    cat = (activity.get("category") or "HARIAN").upper()
    eff_ref = _coerce_date(reference_date) if reference_date is not None else resolve_default_reference_date(cat, ed)
    st = (status or "SELESAI").upper()

    delta_days = (ed - eff_ref).days
    day_num = delta_days + 1 if cat == "BULANAN" else max(0, delta_days)

    if st == "KENDALA":
        if exclude_from_kpi:
            return None, eff_ref, day_num
        return 0.0, eff_ref, day_num

    scoring_type = (activity.get("scoring_type") or "STRICT").upper()
    dl = int(activity.get("deadline_days") or 0)
    cfg = _parse_scoring_config(activity.get("scoring_config_json"))

    if scoring_type == "STRICT":
        metric = day_num if cat == "BULANAN" else max(0, delta_days)
        score = 100.0 if metric <= dl else 0.0
        return score, eff_ref, metric

    if scoring_type == "TIERED":
        d = max(0, delta_days)
        if d <= 0:
            return 100.0, eff_ref, d
        if str(d) in cfg:
            return float(cfg[str(d)]), eff_ref, d
        return float(cfg.get("default", 0.0)), eff_ref, d

    if scoring_type == "PROGRESSIVE_RATIO":
        cutoff_day = cfg.get("cutoff_day")
        metric = day_num if cat == "BULANAN" else max(0, delta_days)
        if metric <= dl:
            return 100.0, eff_ref, metric
        if cutoff_day is not None and metric > int(cutoff_day):
            return 0.0, eff_ref, metric
        if metric <= 0:
            return 100.0, eff_ref, metric
        return round((dl / float(metric)) * 100.0, 2), eff_ref, metric

    return 100.0, eff_ref, max(0, delta_days)


def get_shift_hours(shift_code: str) -> float:
    info = SHIFT_CODES.get((shift_code or "").upper())
    return float(info["hours"]) if info else 0.0


# ==============================================================================
# SCHEMA INITIALIZATION & IDEMPOTENT SEEDING
# ==============================================================================
def ensure_logbook_tables_and_seed(db_context_factory: Callable = get_db) -> Dict[str, int]:
    """
    Create the 4 logbook_* tables if missing and seed personnel, official BMKG
    activity catalog, and January 2027 duty schedule idempotently.
    """
    with _INIT_LOCK:
        with db_context_factory() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS logbook_personnel (
                        id INT AUTO_INCREMENT PRIMARY KEY,
                        full_name VARCHAR(120) NOT NULL,
                        short_name VARCHAR(40) NOT NULL,
                        initials VARCHAR(8) NULL,
                        role VARCHAR(24) NOT NULL DEFAULT 'anggota',
                        unit VARCHAR(40) NOT NULL DEFAULT 'Tim API',
                        is_active BOOLEAN NOT NULL DEFAULT TRUE,
                        sort_order INT NOT NULL DEFAULT 0,
                        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                        UNIQUE KEY uq_logbook_personnel_short_name (short_name)
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                    """
                )

                # Safe idempotent column migration for existing databases (Sprint 3.5 Opsi B initials)
                cur.execute("SHOW COLUMNS FROM logbook_personnel LIKE 'initials'")
                if not cur.fetchone():
                    cur.execute(
                        "ALTER TABLE logbook_personnel ADD COLUMN initials VARCHAR(8) NULL AFTER short_name"
                    )

                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS logbook_activities (
                        id INT AUTO_INCREMENT PRIMARY KEY,
                        code VARCHAR(32) NOT NULL,
                        category VARCHAR(24) NOT NULL,
                        parent_code VARCHAR(32) NULL,
                        item_no VARCHAR(16) NOT NULL,
                        description TEXT NOT NULL,
                        deadline_label VARCHAR(40) NOT NULL,
                        deadline_days INT NULL,
                        scoring_type VARCHAR(24) NOT NULL,
                        scoring_config_json TEXT NULL,
                        penalty_label VARCHAR(120) NOT NULL,
                        is_kpi_utama BOOLEAN NOT NULL DEFAULT FALSE,
                        skp_target_label VARCHAR(40) NULL,
                        skp_multiplier INT NOT NULL DEFAULT 1,
                        evidence_hint VARCHAR(160) NULL,
                        autofill_rule VARCHAR(24) NOT NULL DEFAULT 'ON_DUTY_DAY',
                        sort_order INT NOT NULL DEFAULT 0,
                        is_active BOOLEAN NOT NULL DEFAULT TRUE,
                        UNIQUE KEY uq_logbook_activities_code (code),
                        KEY idx_logbook_activities_category_sort (category, sort_order)
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                    """
                )

                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS logbook_duty_schedules (
                        id INT AUTO_INCREMENT PRIMARY KEY,
                        personnel_id INT NOT NULL,
                        duty_date DATE NOT NULL,
                        shift_code VARCHAR(8) NOT NULL,
                        notes VARCHAR(160) NULL,
                        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                        UNIQUE KEY uq_logbook_duty_person_date (personnel_id, duty_date),
                        KEY idx_logbook_duty_date (duty_date),
                        CONSTRAINT fk_logbook_duty_personnel
                            FOREIGN KEY (personnel_id) REFERENCES logbook_personnel(id)
                            ON DELETE CASCADE
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                    """
                )

                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS logbook_entries (
                        id INT AUTO_INCREMENT PRIMARY KEY,
                        activity_id INT NOT NULL,
                        entry_date DATE NOT NULL,
                        status VARCHAR(16) NOT NULL DEFAULT 'SELESAI',
                        personnel_ids_json TEXT NOT NULL,
                        personnel_names_cache VARCHAR(255) NOT NULL DEFAULT '',
                        reference_date DATE NULL,
                        score_pct DOUBLE NULL,
                        exclude_from_kpi BOOLEAN NOT NULL DEFAULT FALSE,
                        kendala_category VARCHAR(64) NULL,
                        kendala_note TEXT NULL,
                        evidence_note TEXT NULL,
                        paraf_status VARCHAR(16) NOT NULL DEFAULT 'PENDING',
                        paraf_by_id INT NULL,
                        paraf_by_name VARCHAR(120) NULL,
                        paraf_at DATETIME NULL,
                        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                        UNIQUE KEY uq_logbook_entry_act_date (activity_id, entry_date),
                        KEY idx_logbook_entry_date (entry_date),
                        CONSTRAINT fk_logbook_entry_activity
                            FOREIGN KEY (activity_id) REFERENCES logbook_activities(id)
                            ON DELETE CASCADE,
                        CONSTRAINT fk_logbook_entry_paraf_by
                            FOREIGN KEY (paraf_by_id) REFERENCES logbook_personnel(id)
                            ON DELETE SET NULL
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                    """
                )

                # Sprint 3.2 (Phase 2) Tables
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS logbook_data_services (
                        id INT AUTO_INCREMENT PRIMARY KEY,
                        agency_name VARCHAR(200) NOT NULL,
                        request_date DATE NOT NULL,
                        data_description TEXT NOT NULL,
                        completed_date DATE NULL,
                        chk_surat_balasan BOOLEAN NOT NULL DEFAULT FALSE,
                        chk_identitas_pemohon BOOLEAN NOT NULL DEFAULT FALSE,
                        chk_skm BOOLEAN NOT NULL DEFAULT FALSE,
                        chk_logbook_ptsp BOOLEAN NOT NULL DEFAULT FALSE,
                        personnel_ids_json TEXT NOT NULL,
                        personnel_names_cache VARCHAR(255) NOT NULL DEFAULT '',
                        duration_days INT NULL,
                        sla_score_pct DOUBLE NULL,
                        paraf_status VARCHAR(16) NOT NULL DEFAULT 'PENDING',
                        paraf_by_id INT NULL,
                        paraf_by_name VARCHAR(120) NULL,
                        paraf_at DATETIME NULL,
                        notes TEXT NULL,
                        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                        KEY idx_logbook_ds_req_date (request_date),
                        CONSTRAINT fk_logbook_ds_paraf_by
                            FOREIGN KEY (paraf_by_id) REFERENCES logbook_personnel(id)
                            ON DELETE SET NULL
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                    """
                )

                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS logbook_external_activities (
                        id INT AUTO_INCREMENT PRIMARY KEY,
                        activity_type VARCHAR(32) NOT NULL,
                        activity_date DATE NOT NULL,
                        end_date DATE NULL,
                        title VARCHAR(200) NOT NULL,
                        topic TEXT NOT NULL,
                        organizer VARCHAR(200) NOT NULL DEFAULT '',
                        checklist_json TEXT NOT NULL,
                        personnel_ids_json TEXT NOT NULL,
                        personnel_names_cache VARCHAR(255) NOT NULL DEFAULT '',
                        evidence_note TEXT NULL,
                        paraf_status VARCHAR(16) NOT NULL DEFAULT 'PENDING',
                        paraf_by_id INT NULL,
                        paraf_by_name VARCHAR(120) NULL,
                        paraf_at DATETIME NULL,
                        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                        KEY idx_logbook_ext_type_date (activity_type, activity_date),
                        CONSTRAINT fk_logbook_ext_paraf_by
                            FOREIGN KEY (paraf_by_id) REFERENCES logbook_personnel(id)
                            ON DELETE SET NULL
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                    """
                )

                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS logbook_inspections (
                        id INT AUTO_INCREMENT PRIMARY KEY,
                        seed_key VARCHAR(40) NULL,
                        year INT NOT NULL,
                        month INT NOT NULL,
                        inspection_type VARCHAR(16) NOT NULL DEFAULT 'RUTIN',
                        title VARCHAR(160) NOT NULL,
                        scheduled_date DATE NULL,
                        completed_date DATE NULL,
                        locations_json TEXT NOT NULL,
                        work_items_json TEXT NOT NULL,
                        assigned_team_text TEXT NOT NULL,
                        tim_api_personnel_ids_json TEXT NOT NULL,
                        chk_surat_tugas BOOLEAN NOT NULL DEFAULT FALSE,
                        chk_laporan_inspeksi BOOLEAN NOT NULL DEFAULT FALSE,
                        status VARCHAR(16) NOT NULL DEFAULT 'TERJADWAL',
                        notes TEXT NULL,
                        paraf_status VARCHAR(16) NOT NULL DEFAULT 'PENDING',
                        paraf_by_id INT NULL,
                        paraf_by_name VARCHAR(120) NULL,
                        paraf_at DATETIME NULL,
                        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                        UNIQUE KEY uq_logbook_insp_seed_key (seed_key),
                        KEY idx_logbook_insp_ym (year, month),
                        CONSTRAINT fk_logbook_insp_paraf_by
                            FOREIGN KEY (paraf_by_id) REFERENCES logbook_personnel(id)
                            ON DELETE SET NULL
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                    """
                )

                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS logbook_bulletins (
                        id INT AUTO_INCREMENT PRIMARY KEY,
                        year INT NOT NULL,
                        month INT NOT NULL,
                        redaktur_1 VARCHAR(120) NOT NULL DEFAULT 'Atikah Rozanah Niri',
                        redaktur_2 VARCHAR(120) NOT NULL DEFAULT 'Hayu Nur Mahron',
                        pic_api_id INT NOT NULL,
                        pic_api_name VARCHAR(120) NOT NULL,
                        pic_ppac_name VARCHAR(120) NOT NULL,
                        stage_draft_done BOOLEAN NOT NULL DEFAULT FALSE,
                        stage_draft_date DATE NULL,
                        stage_qc_done BOOLEAN NOT NULL DEFAULT FALSE,
                        stage_qc_date DATE NULL,
                        stage_dissem_done BOOLEAN NOT NULL DEFAULT FALSE,
                        stage_dissem_date DATE NULL,
                        dissem_channels_json TEXT NOT NULL,
                        synced_entry_id INT NULL,
                        notes TEXT NULL,
                        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                        UNIQUE KEY uq_logbook_bulletin_ym (year, month),
                        CONSTRAINT fk_logbook_bulletin_pic_api
                            FOREIGN KEY (pic_api_id) REFERENCES logbook_personnel(id)
                            ON DELETE RESTRICT
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                    """
                )

                # 1) Seed 7 Tim API personnel idempotently (including Opsi B 2-letter initials)
                for p in SEED_PERSONNEL:
                    cur.execute(
                        """
                        INSERT INTO logbook_personnel
                            (full_name, short_name, initials, role, unit, is_active, sort_order)
                        VALUES (%s, %s, %s, %s, %s, TRUE, %s)
                        ON DUPLICATE KEY UPDATE
                            full_name = VALUES(full_name),
                            initials = COALESCE(NULLIF(initials, ''), VALUES(initials)),
                            role = VALUES(role),
                            unit = VALUES(unit),
                            sort_order = VALUES(sort_order)
                        """,
                        (
                            p["full_name"],
                            p["short_name"],
                            p["initials"],
                            p["role"],
                            p["unit"],
                            p["sort_order"],
                        ),
                    )
                # Backfill any remaining personnel missing initials
                cur.execute("SELECT id, short_name, initials FROM logbook_personnel")
                for prow in cur.fetchall():
                    if not (prow.get("initials") or "").strip():
                        cur.execute(
                            "UPDATE logbook_personnel SET initials = %s WHERE id = %s",
                            (resolve_personnel_initials(prow["short_name"]), int(prow["id"])),
                        )

                # 2) Seed 41 official BMKG activities idempotently
                for idx, a in enumerate(SEED_ACTIVITIES, start=1):
                    cur.execute(
                        """
                        INSERT INTO logbook_activities
                            (code, category, parent_code, item_no, description,
                             deadline_label, deadline_days, scoring_type, scoring_config_json,
                             penalty_label, is_kpi_utama, skp_target_label, skp_multiplier,
                             evidence_hint, autofill_rule, sort_order, is_active)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, TRUE)
                        ON DUPLICATE KEY UPDATE
                            category = VALUES(category),
                            parent_code = VALUES(parent_code),
                            item_no = VALUES(item_no),
                            description = VALUES(description),
                            deadline_label = VALUES(deadline_label),
                            deadline_days = VALUES(deadline_days),
                            scoring_type = VALUES(scoring_type),
                            scoring_config_json = VALUES(scoring_config_json),
                            penalty_label = VALUES(penalty_label),
                            is_kpi_utama = VALUES(is_kpi_utama),
                            skp_target_label = VALUES(skp_target_label),
                            skp_multiplier = VALUES(skp_multiplier),
                            evidence_hint = VALUES(evidence_hint),
                            autofill_rule = VALUES(autofill_rule),
                            sort_order = VALUES(sort_order)
                        """,
                        (
                            a["code"],
                            a["category"],
                            a["parent_code"],
                            a["item_no"],
                            a["description"],
                            a["deadline_label"],
                            a["deadline_days"],
                            a["scoring_type"],
                            a["scoring_config_json"],
                            a["penalty_label"],
                            1 if a["is_kpi_utama"] else 0,
                            a["skp_target_label"],
                            a["skp_multiplier"],
                            a["evidence_hint"],
                            a["autofill_rule"],
                            idx,
                        ),
                    )

                # 3) Seed January 2027 duty schedules idempotently (INSERT IGNORE preserves edits)
                cur.execute("SELECT id, short_name FROM logbook_personnel")
                pid_map = {row["short_name"]: int(row["id"]) for row in cur.fetchall()}

                jan_rows: List[Tuple[int, str, str]] = []
                for short_name, days_map in SEED_JAN_2027_SCHEDULE.items():
                    pid = pid_map.get(short_name)
                    if not pid:
                        continue
                    for day_num, shift_code in days_map.items():
                        jan_rows.append((pid, f"2027-01-{day_num:02d}", shift_code))

                if jan_rows:
                    cur.executemany(
                        """
                        INSERT IGNORE INTO logbook_duty_schedules
                            (personnel_id, duty_date, shift_code)
                        VALUES (%s, %s, %s)
                        """,
                        jan_rows,
                    )

                # 4) Seed 2027 Inspeksi PHK (1 Special + 6 Routine from official PDF)
                phk_17_stations = [
                    "Bintan Utara",
                    "Ekang Anculai",
                    "Poyotomo",
                    "Bintan Buyu",
                    "Batu 18 Kijang",
                    "Sungai Enam",
                    "Toapaya",
                    "Kawal",
                    "Malang Rapat",
                    "Berakit",
                    "Teluk Sasa",
                    "Sebung Pereh",
                    "Senggarang",
                    "Tanjungpinang Kota",
                    "Galang Batang",
                    "Dompak",
                    "Lagoi",
                ]
                seed_inspections_2027 = [
                    (
                        "PHK_2027_KHUSUS_01",
                        2027,
                        1,
                        "KHUSUS",
                        "Penyampaian SK Pengamat PHK 2027 & Refreshment Pengamat (17 Pos Pulau Bintan)",
                        "2027-01-15",
                        phk_17_stations,
                        [
                            {
                                "station": st,
                                "task": "Penyampaian SK Pengamat PHK 2027 & refreshment pengamat",
                                "done": False,
                            }
                            for st in phk_17_stations
                        ],
                        "Yazid Berlianul Abid, Ahmad Fauzan Wicaksono, Wulung Sanjaya, Sandi Yusuf Nurhuda, Vasco Yehezkiel Sidauruk",
                        [pid_map[s] for s in ("Yazid", "Fauzan", "Wulung", "Sandi", "Vasco") if s in pid_map],
                    ),
                    (
                        "PHK_2027_RUTIN_02",
                        2027,
                        2,
                        "RUTIN",
                        "Inspeksi Rutin PHK Februari 2027 (Bintan Utara, Teluk Sasa, Ekang Anculai)",
                        "2027-02-15",
                        ["Bintan Utara", "Teluk Sasa", "Ekang Anculai"],
                        [
                            {"station": "Bintan Utara", "task": "Penggantian alat penakar hujan & obstacle", "done": False},
                            {"station": "Teluk Sasa", "task": "Perbaikan pondasi/dudukan, penggantian penakar & obstacle", "done": False},
                            {"station": "Ekang Anculai", "task": "Penggantian alat penakar hujan & obstacle", "done": False},
                        ],
                        "Ade Nova Fitrianto, T. Monika Saragih, Robbi Akbar Anugrah, Vivi Putrima Ardah",
                        [pid_map["Ade"]] if "Ade" in pid_map else [],
                    ),
                    (
                        "PHK_2027_RUTIN_04",
                        2027,
                        4,
                        "RUTIN",
                        "Inspeksi Rutin PHK April 2027 (Sebung Pereh, Lagoi)",
                        "2027-04-15",
                        ["Sebung Pereh", "Lagoi"],
                        [
                            {"station": "Sebung Pereh", "task": "Pengecatan pagar pengaman & pemeriksaan rutin", "done": False},
                            {"station": "Lagoi", "task": "Penggantian alat penakar hujan, pemasangan pagar pengaman & pemeriksaan rutin", "done": False},
                        ],
                        "Sandi Yusuf Nurhuda, Hilmi Hanif, Ahmad Zulfa, Rizqi Nur Fitriani",
                        [pid_map["Sandi"]] if "Sandi" in pid_map else [],
                    ),
                    (
                        "PHK_2027_RUTIN_06",
                        2027,
                        6,
                        "RUTIN",
                        "Inspeksi Rutin PHK Juni 2027 (Poyotomo, Bintan Buyu, Toapaya)",
                        "2027-06-15",
                        ["Poyotomo", "Bintan Buyu", "Toapaya"],
                        [
                            {"station": "Poyotomo", "task": "Pengecatan pagar pengaman & pemeriksaan rutin", "done": False},
                            {"station": "Bintan Buyu", "task": "Perbaikan pondasi/dudukan & pemeriksaan rutin", "done": False},
                            {"station": "Toapaya", "task": "Pengecatan pagar pengaman & pemeriksaan rutin", "done": False},
                        ],
                        "Yazid Berlianul Abid, Arifah Dwi Yuliani, Aurelia Ira Stevi Manabung, Annas Dhamar Galuh",
                        [pid_map["Yazid"]] if "Yazid" in pid_map else [],
                    ),
                    (
                        "PHK_2027_RUTIN_08",
                        2027,
                        8,
                        "RUTIN",
                        "Inspeksi Rutin PHK Agustus 2027 (Berakit, Malang Rapat, Kawal)",
                        "2027-08-15",
                        ["Berakit", "Malang Rapat", "Kawal"],
                        [
                            {"station": "Berakit", "task": "Pengecatan pagar pengaman & pemeriksaan rutin", "done": False},
                            {"station": "Malang Rapat", "task": "Pengecatan pagar pengaman & pemeriksaan rutin", "done": False},
                            {"station": "Kawal", "task": "Perbaikan pagar pengaman & pemeriksaan rutin", "done": False},
                        ],
                        "Ahmad Fauzan Wicaksono, Miranda Putri Permatasari, Rifial Supardy, Hayu Nur Mahron",
                        [pid_map["Fauzan"]] if "Fauzan" in pid_map else [],
                    ),
                    (
                        "PHK_2027_RUTIN_09",
                        2027,
                        9,
                        "RUTIN",
                        "Inspeksi Rutin PHK September 2027 (Batu 18 Kijang, Sungai Enam, Galang Batang)",
                        "2027-09-15",
                        ["Batu 18 Kijang", "Sungai Enam", "Galang Batang"],
                        [
                            {"station": "Batu 18 Kijang", "task": "Pengecatan pagar pengaman & pemeriksaan rutin", "done": False},
                            {"station": "Sungai Enam", "task": "Pengecatan pagar pengaman & pemeriksaan rutin", "done": False},
                            {"station": "Galang Batang", "task": "Merapikan obstacle/lingkungan & pemeriksaan rutin", "done": False},
                        ],
                        "Wulung Sanjaya, M. Fadris Dwiandoko, Dwi Astuti, Rizky Aji Pradana",
                        [pid_map["Wulung"]] if "Wulung" in pid_map else [],
                    ),
                    (
                        "PHK_2027_RUTIN_11",
                        2027,
                        11,
                        "RUTIN",
                        "Inspeksi Rutin PHK November 2027 (Senggarang, Tanjungpinang Kota, Dompak)",
                        "2027-11-15",
                        ["Senggarang", "Tanjungpinang Kota", "Dompak"],
                        [
                            {"station": "Senggarang", "task": "Merapikan obstacle/lingkungan & pemeriksaan rutin", "done": False},
                            {"station": "Tanjungpinang Kota", "task": "Merapikan obstacle/lingkungan & pemeriksaan rutin", "done": False},
                            {"station": "Dompak", "task": "Pengecatan pagar pengaman & pemeriksaan rutin", "done": False},
                        ],
                        "Atikah Rozanah Niri, Vasco Yehezkiel Sidauruk, Dodi Frengki Nainggolan, Srini, Rahmad Taufik",
                        [pid_map[s] for s in ("Atikah", "Vasco") if s in pid_map],
                    ),
                ]
                for (
                    skey,
                    iy,
                    im,
                    itype,
                    ititle,
                    isched,
                    ilocs,
                    iitems,
                    iteam,
                    ipids,
                ) in seed_inspections_2027:
                    cur.execute(
                        """
                        INSERT IGNORE INTO logbook_inspections
                            (seed_key, year, month, inspection_type, title, scheduled_date,
                             locations_json, work_items_json, assigned_team_text,
                             tim_api_personnel_ids_json, status)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'TERJADWAL')
                        """,
                        (
                            skey,
                            iy,
                            im,
                            itype,
                            ititle,
                            isched,
                            json.dumps(ilocs, ensure_ascii=False),
                            json.dumps(iitems, ensure_ascii=False),
                            iteam,
                            json.dumps(ipids),
                        ),
                    )

                # 5) Seed 12 Months of PIC Buletin 2027 (Jadwal PIC Buletin Tahun 2027.pdf)
                seed_bulletins_2027 = [
                    (1, "Yazid", "Yazid Berlianul Abid", "Robbi Akbar Anugrah"),
                    (2, "Ade", "Ade Nova Fitrianto", "Arifah Dwi Yuliani"),
                    (3, "Fauzan", "Ahmad Fauzan Wicaksono", "Miranda Putri Permatasari"),
                    (4, "Wulung", "Wulung Sanjaya", "M. Fadris Dwiandoko"),
                    (5, "Sandi", "Sandi Yusuf Nurhuda", "Rizqi Nur Fitriani"),
                    (6, "Vasco", "Vasco Yehezkiel Sidauruk", "Aurelia Ira Stevi Manabung"),
                    (7, "Yazid", "Yazid Berlianul Abid", "Miranda Putri Permatasari"),
                    (8, "Fauzan", "Ahmad Fauzan Wicaksono", "M. Fadris Dwiandoko"),
                    (9, "Sandi", "Sandi Yusuf Nurhuda", "Robbi Akbar Anugrah"),
                    (10, "Ade", "Ade Nova Fitrianto", "Aurelia Ira Stevi Manabung"),
                    (11, "Vasco", "Vasco Yehezkiel Sidauruk", "Rizqi Nur Fitriani"),
                    (12, "Wulung", "Wulung Sanjaya", "Arifah Dwi Yuliani"),
                ]
                default_channels = json.dumps(
                    {"wa": False, "email_40": False, "sih3_kepri": False, "web_stamet": False}
                )
                for bm, bshort, bapi, bppac in seed_bulletins_2027:
                    bpid = pid_map.get(bshort)
                    if not bpid:
                        continue
                    cur.execute(
                        """
                        INSERT IGNORE INTO logbook_bulletins
                            (year, month, redaktur_1, redaktur_2, pic_api_id,
                             pic_api_name, pic_ppac_name, dissem_channels_json)
                        VALUES (2027, %s, 'Atikah Rozanah Niri', 'Hayu Nur Mahron', %s, %s, %s, %s)
                        """,
                        (bm, bpid, bapi, bppac, default_channels),
                    )

                cur.execute("SELECT COUNT(*) AS c FROM logbook_personnel")
                p_count = int(cur.fetchone()["c"])
                cur.execute("SELECT COUNT(*) AS c FROM logbook_activities")
                a_count = int(cur.fetchone()["c"])
                cur.execute(
                    "SELECT COUNT(*) AS c FROM logbook_duty_schedules WHERE duty_date BETWEEN '2027-01-01' AND '2027-01-31'"
                )
                s_count = int(cur.fetchone()["c"])
                cur.execute("SELECT COUNT(*) AS c FROM logbook_inspections WHERE year = 2027")
                insp_count = int(cur.fetchone()["c"])
                cur.execute("SELECT COUNT(*) AS c FROM logbook_bulletins WHERE year = 2027")
                bul_count = int(cur.fetchone()["c"])

        return {
            "personnel_count": p_count,
            "activities_count": a_count,
            "jan_2027_schedule_count": s_count,
            "inspections_2027_count": insp_count,
            "bulletins_2027_count": bul_count,
        }


# ==============================================================================
# SERIALIZERS
# ==============================================================================
def _serialize_date(val: Any) -> Optional[str]:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%d")
    if isinstance(val, date):
        return val.isoformat()
    return str(val)[:10]


def _serialize_datetime(val: Any) -> Optional[str]:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.isoformat()
    return str(val)


def _serialize_activity(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": int(row["id"]),
        "code": row["code"],
        "category": row["category"],
        "parent_code": row["parent_code"],
        "item_no": row["item_no"],
        "description": row["description"],
        "deadline_label": row["deadline_label"],
        "deadline_days": int(row["deadline_days"]) if row["deadline_days"] is not None else None,
        "scoring_type": row["scoring_type"],
        "scoring_config": _parse_scoring_config(row.get("scoring_config_json")),
        "penalty_label": row["penalty_label"],
        "is_kpi_utama": bool(row["is_kpi_utama"]),
        "skp_target_label": row["skp_target_label"],
        "skp_multiplier": int(row.get("skp_multiplier") or 1),
        "evidence_hint": row["evidence_hint"],
        "autofill_rule": row["autofill_rule"],
        "sort_order": int(row.get("sort_order") or 0),
        "is_active": bool(row.get("is_active", True)),
    }


def _serialize_entry(
    row: Dict[str, Any],
    initials_by_id: Optional[Dict[int, str]] = None,
) -> Dict[str, Any]:
    raw_ids = row.get("personnel_ids_json")
    try:
        pids = json.loads(raw_ids) if isinstance(raw_ids, str) else list(raw_ids or [])
        pids = [int(x) for x in pids]
    except Exception:
        pids = []

    names_cache = row.get("personnel_names_cache") or ""
    if initials_by_id is not None and pids:
        init_parts = [initials_by_id[pid] for pid in pids if pid in initials_by_id]
        initials_cache = ", ".join(init_parts)
    elif names_cache:
        initials_cache = ", ".join(
            resolve_personnel_initials(nm.strip())
            for nm in names_cache.split(",")
            if nm.strip()
        )
    else:
        initials_cache = ""

    return {
        "id": int(row["id"]),
        "activity_id": int(row["activity_id"]),
        "entry_date": _serialize_date(row["entry_date"]),
        "status": row["status"],
        "personnel_ids": pids,
        "personnel_names": names_cache,
        "personnel_initials_cache": initials_cache,
        "reference_date": _serialize_date(row.get("reference_date")),
        "score_pct": float(row["score_pct"]) if row.get("score_pct") is not None else None,
        "exclude_from_kpi": bool(row.get("exclude_from_kpi", False)),
        "kendala_category": row.get("kendala_category"),
        "kendala_note": row.get("kendala_note"),
        "evidence_note": row.get("evidence_note"),
        "paraf_status": row.get("paraf_status") or "PENDING",
        "paraf_by_id": int(row["paraf_by_id"]) if row.get("paraf_by_id") is not None else None,
        "paraf_by_name": row.get("paraf_by_name"),
        "paraf_at": _serialize_datetime(row.get("paraf_at")),
        "created_at": _serialize_datetime(row.get("created_at")),
        "updated_at": _serialize_datetime(row.get("updated_at")),
    }


# ==============================================================================
# META, MATRIX & ENTRY CRUD
# ==============================================================================
def get_logbook_meta(db_context_factory: Callable = get_db) -> Dict[str, Any]:
    ensure_logbook_tables_and_seed(db_context_factory)
    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, full_name, short_name, initials, role, unit, is_active, sort_order
                FROM logbook_personnel
                WHERE is_active = TRUE
                ORDER BY sort_order ASC, id ASC
                """
            )
            personnel = [
                {
                    "id": int(r["id"]),
                    "full_name": r["full_name"],
                    "short_name": r["short_name"],
                    "initials": resolve_personnel_initials(r["short_name"], r.get("initials")),
                    "role": r["role"],
                    "unit": r["unit"],
                    "is_active": bool(r["is_active"]),
                    "sort_order": int(r["sort_order"]),
                }
                for r in cur.fetchall()
            ]
            cur.execute(
                """
                SELECT * FROM logbook_activities
                WHERE is_active = TRUE
                ORDER BY sort_order ASC, id ASC
                """
            )
            activities = [_serialize_activity(r) for r in cur.fetchall()]

    return {
        "personnel": personnel,
        "shift_codes": SHIFT_CODES,
        "kendala_categories": list(KENDALA_CATEGORIES),
        "activities": activities,
        "kpi_utama_count": sum(1 for a in activities if a["is_kpi_utama"]),
    }


def _validate_year_month(year: int, month: int) -> Tuple[int, int, int, date, date]:
    if not (2020 <= year <= 2100):
        raise ValueError("Tahun harus antara 2020 dan 2100.")
    if not (1 <= month <= 12):
        raise ValueError("Bulan harus antara 1 dan 12.")
    days_in_month = calendar.monthrange(year, month)[1]
    start_dt = date(year, month, 1)
    end_dt = date(year, month, days_in_month)
    return year, month, days_in_month, start_dt, end_dt


def get_logbook_matrix(
    year: int,
    month: int,
    category: str = "ALL",
    kpi_only: bool = False,
    db_context_factory: Callable = get_db,
) -> Dict[str, Any]:
    ensure_logbook_tables_and_seed(db_context_factory)
    year, month, days_in_month, start_dt, end_dt = _validate_year_month(year, month)

    cat_norm = (category or "ALL").upper().strip()
    if cat_norm != "ALL" and cat_norm not in VALID_CATEGORIES:
        raise ValueError(f"Kategori tidak valid: {category}")

    with db_context_factory() as conn:
        with conn.cursor() as cur:
            # Active personnel
            cur.execute(
                """
                SELECT id, full_name, short_name, initials, role, unit, sort_order
                FROM logbook_personnel
                WHERE is_active = TRUE
                ORDER BY sort_order ASC, id ASC
                """
            )
            personnel = [
                {
                    "id": int(r["id"]),
                    "full_name": r["full_name"],
                    "short_name": r["short_name"],
                    "initials": resolve_personnel_initials(r["short_name"], r.get("initials")),
                    "role": r["role"],
                    "unit": r["unit"],
                    "sort_order": int(r["sort_order"]),
                }
                for r in cur.fetchall()
            ]
            p_by_id = {p["id"]: p for p in personnel}
            initials_by_id = {p["id"]: p["initials"] for p in personnel}

            # All active activities (for KPI summary + filtered output)
            cur.execute(
                """
                SELECT * FROM logbook_activities
                WHERE is_active = TRUE
                ORDER BY sort_order ASC, id ASC
                """
            )
            all_activities = [_serialize_activity(r) for r in cur.fetchall()]
            act_by_id = {a["id"]: a for a in all_activities}

            filtered_activities = []
            for a in all_activities:
                if cat_norm != "ALL" and a["category"] != cat_norm:
                    continue
                if kpi_only and not a["is_kpi_utama"]:
                    continue
                filtered_activities.append(a)

            # All entries for the month
            cur.execute(
                """
                SELECT * FROM logbook_entries
                WHERE entry_date BETWEEN %s AND %s
                ORDER BY entry_date ASC, activity_id ASC
                """,
                (start_dt.isoformat(), end_dt.isoformat()),
            )
            all_entries = [_serialize_entry(r, initials_by_id) for r in cur.fetchall()]

            filtered_act_ids = {a["id"] for a in filtered_activities}
            visible_entries = [e for e in all_entries if e["activity_id"] in filtered_act_ids]

            # Duty schedule for the month
            cur.execute(
                """
                SELECT personnel_id, duty_date, shift_code
                FROM logbook_duty_schedules
                WHERE duty_date BETWEEN %s AND %s
                ORDER BY duty_date ASC, personnel_id ASC
                """,
                (start_dt.isoformat(), end_dt.isoformat()),
            )
            sched_rows = cur.fetchall()

    # Build per-day on-duty (R / AK) & per-person shift lookup
    on_duty_by_date: Dict[str, List[Dict[str, Any]]] = {
        f"{year:04d}-{month:02d}-{d:02d}": [] for d in range(1, days_in_month + 1)
    }
    shifts_by_date: Dict[str, Dict[int, str]] = {
        f"{year:04d}-{month:02d}-{d:02d}": {} for d in range(1, days_in_month + 1)
    }
    on_duty_month_ids: set[int] = set()

    for r in sched_rows:
        d_str = _serialize_date(r["duty_date"])
        pid = int(r["personnel_id"])
        sc = (r["shift_code"] or "").upper()
        if d_str not in shifts_by_date:
            continue
        shifts_by_date[d_str][pid] = sc
        if sc in ("R", "AK") and pid in p_by_id:
            on_duty_month_ids.add(pid)
            on_duty_by_date[d_str].append(
                {
                    "id": pid,
                    "short_name": p_by_id[pid]["short_name"],
                    "initials": p_by_id[pid]["initials"],
                    "full_name": p_by_id[pid]["full_name"],
                    "shift_code": sc,
                }
            )

    # Sort each day's on-duty list by personnel sort_order
    for d_str in on_duty_by_date:
        on_duty_by_date[d_str].sort(key=lambda item: p_by_id[item["id"]]["sort_order"])

    # Monthly summary counters (computed across all entries in the month so KPI cards stay stable)
    total_entries = len(all_entries)
    kendala_count = sum(1 for e in all_entries if e["status"] == "KENDALA")
    approved_count = sum(1 for e in all_entries if e["paraf_status"] == "APPROVED")
    pending_paraf_count = sum(1 for e in all_entries if e["paraf_status"] != "APPROVED")

    kpi_scores: List[float] = []
    excluded_fm_count = 0
    for e in all_entries:
        act = act_by_id.get(e["activity_id"])
        if not act or not act["is_kpi_utama"]:
            continue
        if e["status"] == "KENDALA" and e["exclude_from_kpi"] and e["paraf_status"] == "APPROVED":
            excluded_fm_count += 1
            continue
        if e["score_pct"] is not None:
            kpi_scores.append(float(e["score_pct"]))
        else:
            # Pending Force Majeure kendala still counts as 0.0 until verified/parafed
            kpi_scores.append(0.0)

    avg_kpi_score = round(sum(kpi_scores) / len(kpi_scores), 2) if kpi_scores else None

    # Today's on-duty in WIB (or fallback to current viewed month day if viewing another month)
    today_wib = datetime.now(WIB_TZ).date()
    today_str = today_wib.isoformat()
    on_duty_today: List[Dict[str, Any]] = []
    if today_wib.year == year and today_wib.month == month:
        on_duty_today = on_duty_by_date.get(today_str, [])
    else:
        # Query live today's schedule even if browsing another month
        with db_context_factory() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT s.personnel_id, s.shift_code
                    FROM logbook_duty_schedules s
                    WHERE s.duty_date = %s AND s.shift_code IN ('R', 'AK')
                    """,
                    (today_str,),
                )
                for r in cur.fetchall():
                    pid = int(r["personnel_id"])
                    if pid in p_by_id:
                        on_duty_today.append(
                            {
                                "id": pid,
                                "short_name": p_by_id[pid]["short_name"],
                                "initials": p_by_id[pid]["initials"],
                                "full_name": p_by_id[pid]["full_name"],
                                "shift_code": r["shift_code"],
                            }
                        )
        on_duty_today.sort(key=lambda item: p_by_id[item["id"]]["sort_order"])

    # Weekend metadata for columns 1..N
    days_meta = []
    for d in range(1, days_in_month + 1):
        dt = date(year, month, d)
        d_iso = dt.isoformat()
        days_meta.append(
            {
                "day": d,
                "date": d_iso,
                "weekday": dt.weekday(),  # 0=Mon .. 6=Sun
                "is_weekend": dt.weekday() >= 5,
                "is_today": d_iso == today_str,
                "on_duty": on_duty_by_date[d_iso],
            }
        )

    return {
        "year": year,
        "month": month,
        "days_in_month": days_in_month,
        "today_wib": today_str,
        "category": cat_norm,
        "kpi_only": bool(kpi_only),
        "days": days_meta,
        "personnel": personnel,
        "activities": filtered_activities,
        "entries": visible_entries,
        "on_duty_by_date": on_duty_by_date,
        "shifts_by_date": {
            d_str: {str(k): v for k, v in smap.items()} for d_str, smap in shifts_by_date.items()
        },
        "on_duty_month_personnel_ids": sorted(
            list(on_duty_month_ids), key=lambda pid: p_by_id[pid]["sort_order"]
        ),
        "summary": {
            "total_entries": total_entries,
            "kendala_count": kendala_count,
            "approved_paraf_count": approved_count,
            "pending_paraf_count": pending_paraf_count,
            "avg_kpi_score": avg_kpi_score,
            "kpi_evaluated_count": len(kpi_scores),
            "excluded_fm_count": excluded_fm_count,
            "on_duty_today": on_duty_today,
        },
    }


def upsert_logbook_entry(
    activity_id: int,
    entry_date: date | str,
    status: str = "SELESAI",
    personnel_ids: Optional[Sequence[int]] = None,
    reference_date: Optional[date | str] = None,
    exclude_from_kpi: bool = False,
    kendala_category: Optional[str] = None,
    kendala_note: Optional[str] = None,
    evidence_note: Optional[str] = None,
    db_context_factory: Callable = get_db,
) -> Dict[str, Any]:
    ensure_logbook_tables_and_seed(db_context_factory)

    ed = _coerce_date(entry_date)
    st = (status or "SELESAI").upper().strip()
    if st not in VALID_ENTRY_STATUSES:
        raise ValueError(f"Status entri tidak valid: {status}. Gunakan SELESAI atau KENDALA.")

    clean_pids: List[int] = []
    seen = set()
    for raw_pid in personnel_ids or []:
        pid = int(raw_pid)
        if pid not in seen:
            seen.add(pid)
            clean_pids.append(pid)

    if st == "SELESAI" and not clean_pids:
        raise ValueError("Minimal satu petugas pelaksana wajib dipilih untuk status Selesai.")

    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM logbook_activities WHERE id = %s", (int(activity_id),))
            act_row = cur.fetchone()
            if not act_row:
                raise ValueError(f"Kegiatan dengan id={activity_id} tidak ditemukan.")

            # Resolve personnel names in official sort_order
            names_cache = ""
            if clean_pids:
                placeholders = ",".join(["%s"] * len(clean_pids))
                cur.execute(
                    f"""
                    SELECT id, short_name FROM logbook_personnel
                    WHERE id IN ({placeholders})
                    ORDER BY sort_order ASC, id ASC
                    """,
                    tuple(clean_pids),
                )
                found = cur.fetchall()
                found_ids = [int(r["id"]) for r in found]
                if len(found_ids) != len(clean_pids):
                    raise ValueError("Sebagian ID petugas tidak ditemukan di database.")
                clean_pids = found_ids
                names_cache = ", ".join(r["short_name"] for r in found)

            score_pct, eff_ref, metric_val = compute_entry_score(
                act_row,
                ed,
                status=st,
                reference_date=reference_date,
                exclude_from_kpi=bool(exclude_from_kpi) if st == "KENDALA" else False,
            )

            eff_exclude = bool(exclude_from_kpi) if st == "KENDALA" else False
            eff_kendala_cat = (kendala_category or "").strip() or None if st == "KENDALA" else None
            eff_kendala_note = (kendala_note or "").strip() or None if st == "KENDALA" else None
            eff_evidence = (evidence_note or "").strip() or None

            cur.execute(
                """
                INSERT INTO logbook_entries
                    (activity_id, entry_date, status, personnel_ids_json, personnel_names_cache,
                     reference_date, score_pct, exclude_from_kpi, kendala_category, kendala_note,
                     evidence_note, paraf_status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'PENDING')
                ON DUPLICATE KEY UPDATE
                    status = VALUES(status),
                    personnel_ids_json = VALUES(personnel_ids_json),
                    personnel_names_cache = VALUES(personnel_names_cache),
                    reference_date = VALUES(reference_date),
                    score_pct = VALUES(score_pct),
                    exclude_from_kpi = VALUES(exclude_from_kpi),
                    kendala_category = VALUES(kendala_category),
                    kendala_note = VALUES(kendala_note),
                    evidence_note = VALUES(evidence_note),
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    int(activity_id),
                    ed.isoformat(),
                    st,
                    json.dumps(clean_pids),
                    names_cache,
                    eff_ref.isoformat(),
                    score_pct,
                    1 if eff_exclude else 0,
                    eff_kendala_cat,
                    eff_kendala_note,
                    eff_evidence,
                ),
            )

            cur.execute(
                """
                SELECT * FROM logbook_entries
                WHERE activity_id = %s AND entry_date = %s
                """,
                (int(activity_id), ed.isoformat()),
            )
            saved_row = cur.fetchone()

    entry = _serialize_entry(saved_row)
    return {
        "entry": entry,
        "preview": {
            "score_pct": score_pct,
            "reference_date": eff_ref.isoformat(),
            "metric_days": metric_val,
            "scoring_type": act_row["scoring_type"],
            "deadline_label": act_row["deadline_label"],
        },
    }


def bulk_upsert_logbook_entries(
    entry_date: date | str,
    activity_ids: Sequence[int],
    status: str = "SELESAI",
    personnel_ids: Optional[Sequence[int]] = None,
    reference_date: Optional[date | str] = None,
    evidence_note: Optional[str] = None,
    kendala_category: Optional[str] = None,
    kendala_note: Optional[str] = None,
    exclude_from_kpi: bool = False,
    overwrite_existing: bool = False,
    db_context_factory: Callable = get_db,
) -> Dict[str, Any]:
    """
    Bulk-fills multiple logbook activities on a single date (`entry_date`) in one transaction.
    - Computes exact deterministic timeliness score (`compute_entry_score`) individually for EACH
      activity using its own `scoring_type`, `deadline_days`, and `reference_date`.
    - When `overwrite_existing=False` (default), skips already-filled cells for that date.
    - When `overwrite_existing=True`, updates already-filled cells and creates missing ones.
    """
    ensure_logbook_tables_and_seed(db_context_factory)

    ed = _coerce_date(entry_date)
    st = (status or "SELESAI").upper().strip()
    if st not in VALID_ENTRY_STATUSES:
        raise ValueError(f"Status entri tidak valid: {status}. Gunakan SELESAI atau KENDALA.")

    clean_act_ids: List[int] = []
    seen_acts = set()
    for raw_aid in activity_ids or []:
        aid = int(raw_aid)
        if aid not in seen_acts:
            seen_acts.add(aid)
            clean_act_ids.append(aid)
    if not clean_act_ids:
        raise ValueError("Pilih minimal satu kegiatan untuk diisi sekaligus.")

    clean_pids: List[int] = []
    seen_pids = set()
    for raw_pid in personnel_ids or []:
        pid = int(raw_pid)
        if pid not in seen_pids:
            seen_pids.add(pid)
            clean_pids.append(pid)

    if st == "SELESAI" and not clean_pids:
        raise ValueError("Minimal satu petugas pelaksana wajib dipilih untuk status Selesai.")

    created_count = 0
    updated_count = 0
    skipped_count = 0
    saved_entries: List[Dict[str, Any]] = []

    with db_context_factory() as conn:
        with conn.cursor() as cur:
            # Resolve personnel names & initials in canonical sort_order
            names_cache = ""
            initials_by_id: Dict[int, str] = {}
            if clean_pids:
                p_ph = ",".join(["%s"] * len(clean_pids))
                cur.execute(
                    f"""
                    SELECT id, short_name, initials FROM logbook_personnel
                    WHERE id IN ({p_ph})
                    ORDER BY sort_order ASC, id ASC
                    """,
                    tuple(clean_pids),
                )
                found_p = cur.fetchall()
                if len(found_p) != len(clean_pids):
                    raise ValueError("Sebagian ID petugas tidak ditemukan di database.")
                clean_pids = [int(r["id"]) for r in found_p]
                names_cache = ", ".join(r["short_name"] for r in found_p)
                initials_by_id = {
                    int(r["id"]): resolve_personnel_initials(r["short_name"], r.get("initials"))
                    for r in found_p
                }

            # Load target activities
            a_ph = ",".join(["%s"] * len(clean_act_ids))
            cur.execute(
                f"SELECT * FROM logbook_activities WHERE id IN ({a_ph}) ORDER BY sort_order ASC, id ASC",
                tuple(clean_act_ids),
            )
            act_rows = cur.fetchall()
            act_by_id = {int(r["id"]): r for r in act_rows}
            missing_aids = [aid for aid in clean_act_ids if aid not in act_by_id]
            if missing_aids:
                raise ValueError(f"Kegiatan tidak ditemukan: {missing_aids}")

            # Check existing entries on this date
            cur.execute(
                f"SELECT activity_id FROM logbook_entries WHERE entry_date = %s AND activity_id IN ({a_ph})",
                (ed.isoformat(), *clean_act_ids),
            )
            existing_aids = {int(r["activity_id"]) for r in cur.fetchall()}

            eff_exclude = bool(exclude_from_kpi) if st == "KENDALA" else False
            eff_kendala_cat = (kendala_category or "").strip() or None if st == "KENDALA" else None
            eff_kendala_note = (kendala_note or "").strip() or None if st == "KENDALA" else None
            eff_evidence = (evidence_note or "").strip() or None

            written_aids: List[int] = []
            for aid in clean_act_ids:
                is_existing = aid in existing_aids
                if is_existing and not overwrite_existing:
                    skipped_count += 1
                    continue

                act_row = act_by_id[aid]
                score_pct, eff_ref, _ = compute_entry_score(
                    act_row,
                    ed,
                    status=st,
                    reference_date=reference_date,
                    exclude_from_kpi=eff_exclude,
                )

                cur.execute(
                    """
                    INSERT INTO logbook_entries
                        (activity_id, entry_date, status, personnel_ids_json, personnel_names_cache,
                         reference_date, score_pct, exclude_from_kpi, kendala_category, kendala_note,
                         evidence_note, paraf_status)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'PENDING')
                    ON DUPLICATE KEY UPDATE
                        status = VALUES(status),
                        personnel_ids_json = VALUES(personnel_ids_json),
                        personnel_names_cache = VALUES(personnel_names_cache),
                        reference_date = VALUES(reference_date),
                        score_pct = VALUES(score_pct),
                        exclude_from_kpi = VALUES(exclude_from_kpi),
                        kendala_category = VALUES(kendala_category),
                        kendala_note = VALUES(kendala_note),
                        evidence_note = VALUES(evidence_note),
                        updated_at = CURRENT_TIMESTAMP
                    """,
                    (
                        aid,
                        ed.isoformat(),
                        st,
                        json.dumps(clean_pids),
                        names_cache,
                        eff_ref.isoformat(),
                        score_pct,
                        1 if eff_exclude else 0,
                        eff_kendala_cat,
                        eff_kendala_note,
                        eff_evidence,
                    ),
                )
                if is_existing:
                    updated_count += 1
                else:
                    created_count += 1
                written_aids.append(aid)

            if written_aids:
                w_ph = ",".join(["%s"] * len(written_aids))
                cur.execute(
                    f"""
                    SELECT * FROM logbook_entries
                    WHERE entry_date = %s AND activity_id IN ({w_ph})
                    ORDER BY activity_id ASC
                    """,
                    (ed.isoformat(), *written_aids),
                )
                saved_entries = [_serialize_entry(r, initials_by_id) for r in cur.fetchall()]

    return {
        "entry_date": ed.isoformat(),
        "created_count": created_count,
        "updated_count": updated_count,
        "skipped_count": skipped_count,
        "entries": saved_entries,
    }


def delete_logbook_entry(entry_id: int, db_context_factory: Callable = get_db) -> bool:
    ensure_logbook_tables_and_seed(db_context_factory)
    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM logbook_entries WHERE id = %s", (int(entry_id),))
            return cur.rowcount > 0


def paraf_logbook_entry(
    entry_id: int,
    paraf_status: str = "APPROVED",
    paraf_by_id: Optional[int] = None,
    exclude_from_kpi: Optional[bool] = None,
    db_context_factory: Callable = get_db,
) -> Dict[str, Any]:
    ensure_logbook_tables_and_seed(db_context_factory)
    ps = (paraf_status or "APPROVED").upper().strip()
    if ps not in VALID_PARAF_STATUSES:
        raise ValueError(f"Status paraf tidak valid: {paraf_status}")

    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM logbook_entries WHERE id = %s", (int(entry_id),))
            entry_row = cur.fetchone()
            if not entry_row:
                raise ValueError(f"Entri logbook id={entry_id} tidak ditemukan.")

            cur.execute("SELECT * FROM logbook_activities WHERE id = %s", (int(entry_row["activity_id"]),))
            act_row = cur.fetchone()

            verifier_id: Optional[int] = None
            verifier_name: Optional[str] = None
            paraf_at: Optional[datetime] = None

            if ps == "APPROVED":
                if paraf_by_id is not None:
                    cur.execute(
                        "SELECT id, full_name FROM logbook_personnel WHERE id = %s",
                        (int(paraf_by_id),),
                    )
                else:
                    cur.execute(
                        "SELECT id, full_name FROM logbook_personnel WHERE role = 'ketua_tim' ORDER BY sort_order ASC LIMIT 1"
                    )
                ver = cur.fetchone()
                if not ver:
                    raise ValueError("Verifikator paraf tidak ditemukan.")
                verifier_id = int(ver["id"])
                verifier_name = ver["full_name"]
                paraf_at = datetime.now(WIB_TZ).replace(tzinfo=None)

            new_exclude = bool(entry_row["exclude_from_kpi"])
            new_score = entry_row["score_pct"]
            if exclude_from_kpi is not None and entry_row["status"] == "KENDALA":
                new_exclude = bool(exclude_from_kpi)
                new_score, _, _ = compute_entry_score(
                    act_row,
                    entry_row["entry_date"],
                    status=entry_row["status"],
                    reference_date=entry_row["reference_date"],
                    exclude_from_kpi=new_exclude,
                )

            cur.execute(
                """
                UPDATE logbook_entries
                SET paraf_status = %s,
                    paraf_by_id = %s,
                    paraf_by_name = %s,
                    paraf_at = %s,
                    exclude_from_kpi = %s,
                    score_pct = %s,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = %s
                """,
                (
                    ps,
                    verifier_id,
                    verifier_name,
                    paraf_at,
                    1 if new_exclude else 0,
                    new_score,
                    int(entry_id),
                ),
            )

            cur.execute("SELECT * FROM logbook_entries WHERE id = %s", (int(entry_id),))
            updated = cur.fetchone()

    return _serialize_entry(updated)


def paraf_logbook_entries_batch(
    entry_ids: Sequence[int],
    paraf_by_id: Optional[int] = None,
    paraf_status: str = "APPROVED",
    db_context_factory: Callable = get_db,
) -> Dict[str, Any]:
    ensure_logbook_tables_and_seed(db_context_factory)
    ps = (paraf_status or "APPROVED").upper().strip()
    if ps not in VALID_PARAF_STATUSES:
        raise ValueError(f"Status paraf tidak valid: {paraf_status}")

    clean_ids = [int(i) for i in entry_ids if i is not None]
    if not clean_ids:
        return {"updated_count": 0, "paraf_status": ps, "paraf_by_name": None}

    with db_context_factory() as conn:
        with conn.cursor() as cur:
            verifier_id: Optional[int] = None
            verifier_name: Optional[str] = None
            paraf_at: Optional[datetime] = None

            if ps == "APPROVED":
                if paraf_by_id is not None:
                    cur.execute(
                        "SELECT id, full_name FROM logbook_personnel WHERE id = %s",
                        (int(paraf_by_id),),
                    )
                else:
                    cur.execute(
                        "SELECT id, full_name FROM logbook_personnel WHERE role = 'ketua_tim' ORDER BY sort_order ASC LIMIT 1"
                    )
                ver = cur.fetchone()
                if not ver:
                    raise ValueError("Verifikator paraf tidak ditemukan.")
                verifier_id = int(ver["id"])
                verifier_name = ver["full_name"]
                paraf_at = datetime.now(WIB_TZ).replace(tzinfo=None)

            placeholders = ",".join(["%s"] * len(clean_ids))
            cur.execute(
                f"""
                UPDATE logbook_entries
                SET paraf_status = %s,
                    paraf_by_id = %s,
                    paraf_by_name = %s,
                    paraf_at = %s,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id IN ({placeholders})
                """,
                (ps, verifier_id, verifier_name, paraf_at, *clean_ids),
            )
            updated_count = int(cur.rowcount)

    return {
        "updated_count": updated_count,
        "paraf_status": ps,
        "paraf_by_id": verifier_id,
        "paraf_by_name": verifier_name,
    }


# ==============================================================================
# MONTHLY DUTY SCHEDULE (JADWAL DINAS)
# ==============================================================================
def get_duty_schedule(
    year: int,
    month: int,
    db_context_factory: Callable = get_db,
) -> Dict[str, Any]:
    ensure_logbook_tables_and_seed(db_context_factory)
    year, month, days_in_month, start_dt, end_dt = _validate_year_month(year, month)
    today_str = datetime.now(WIB_TZ).date().isoformat()

    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, full_name, short_name, role, unit, sort_order
                FROM logbook_personnel
                WHERE is_active = TRUE
                ORDER BY sort_order ASC, id ASC
                """
            )
            personnel = [
                {
                    "id": int(r["id"]),
                    "full_name": r["full_name"],
                    "short_name": r["short_name"],
                    "role": r["role"],
                    "unit": r["unit"],
                    "sort_order": int(r["sort_order"]),
                }
                for r in cur.fetchall()
            ]

            cur.execute(
                """
                SELECT id, personnel_id, duty_date, shift_code, notes
                FROM logbook_duty_schedules
                WHERE duty_date BETWEEN %s AND %s
                ORDER BY personnel_id ASC, duty_date ASC
                """,
                (start_dt.isoformat(), end_dt.isoformat()),
            )
            rows = cur.fetchall()

    sched_map: Dict[int, Dict[str, Dict[str, Any]]] = {p["id"]: {} for p in personnel}
    for r in rows:
        pid = int(r["personnel_id"])
        d_str = _serialize_date(r["duty_date"])
        if pid in sched_map and d_str:
            sched_map[pid][d_str] = {
                "shift_code": (r["shift_code"] or "").upper(),
                "notes": r.get("notes"),
            }

    days_meta = []
    for d in range(1, days_in_month + 1):
        dt = date(year, month, d)
        d_iso = dt.isoformat()
        days_meta.append(
            {
                "day": d,
                "date": d_iso,
                "weekday": dt.weekday(),
                "is_weekend": dt.weekday() >= 5,
                "is_today": d_iso == today_str,
            }
        )

    personnel_rows = []
    for p in personnel:
        pid = p["id"]
        cells: Dict[str, str] = {}
        notes_map: Dict[str, Optional[str]] = {}
        counts = {code: 0 for code in VALID_SHIFT_CODES}
        klimat_hours = 0.0
        obs_hours = 0.0

        for d_meta in days_meta:
            d_iso = d_meta["date"]
            cell = sched_map[pid].get(d_iso)
            sc = cell["shift_code"] if cell else ""
            cells[d_iso] = sc
            if cell and cell.get("notes"):
                notes_map[d_iso] = cell["notes"]
            if sc in counts:
                counts[sc] += 1
            if sc in ("R", "AK"):
                klimat_hours += get_shift_hours(sc)
            elif sc == "OBS":
                obs_hours += get_shift_hours(sc)

        klimat_days = counts["R"] + counts["AK"]
        obs_days = counts["OBS"]
        total_work_days = klimat_days + obs_days
        total_work_hours = klimat_hours + obs_hours
        off_days = counts["L"] + counts["C"] + counts["LN"] + counts["CB"]

        personnel_rows.append(
            {
                **p,
                "shifts": cells,
                "notes": notes_map,
                "summary": {
                    "r_days": counts["R"],
                    "ak_days": counts["AK"],
                    "klimat_days": klimat_days,
                    "klimat_hours": round(klimat_hours, 1),
                    "obs_days": obs_days,
                    "obs_hours": round(obs_hours, 1),
                    "total_work_days": total_work_days,
                    "total_work_hours": round(total_work_hours, 1),
                    "l_days": counts["L"],
                    "c_days": counts["C"],
                    "ln_days": counts["LN"],
                    "cb_days": counts["CB"],
                    "off_days": off_days,
                },
            }
        )

    return {
        "year": year,
        "month": month,
        "days_in_month": days_in_month,
        "today_wib": today_str,
        "days": days_meta,
        "shift_codes": SHIFT_CODES,
        "rows": personnel_rows,
    }


def upsert_duty_schedule_cell(
    personnel_id: int,
    duty_date: date | str,
    shift_code: str,
    notes: Optional[str] = None,
    db_context_factory: Callable = get_db,
) -> Dict[str, Any]:
    ensure_logbook_tables_and_seed(db_context_factory)
    dd = _coerce_date(duty_date)
    sc = (shift_code or "").upper().strip()
    if sc not in VALID_SHIFT_CODES:
        raise ValueError(f"Kode dinas tidak valid: {shift_code}. Pilihan: {', '.join(VALID_SHIFT_CODES)}")

    clean_notes = (notes or "").strip() or None
    with db_context_factory() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id, short_name FROM logbook_personnel WHERE id = %s", (int(personnel_id),))
            person = cur.fetchone()
            if not person:
                raise ValueError(f"Personel dengan id={personnel_id} tidak ditemukan.")

            cur.execute(
                """
                INSERT INTO logbook_duty_schedules (personnel_id, duty_date, shift_code, notes)
                VALUES (%s, %s, %s, %s)
                ON DUPLICATE KEY UPDATE
                    shift_code = VALUES(shift_code),
                    notes = VALUES(notes),
                    updated_at = CURRENT_TIMESTAMP
                """,
                (int(personnel_id), dd.isoformat(), sc, clean_notes),
            )

    return {
        "personnel_id": int(personnel_id),
        "short_name": person["short_name"],
        "duty_date": dd.isoformat(),
        "shift_code": sc,
        "hours": get_shift_hours(sc),
        "notes": clean_notes,
    }


def bulk_upsert_duty_schedule(
    items: Optional[Sequence[Dict[str, Any]]] = None,
    pattern: Optional[Dict[str, Any]] = None,
    db_context_factory: Callable = get_db,
) -> Dict[str, Any]:
    """
    Bulk upsert schedule cells via either:
    - explicit `items`: [{"personnel_id": 1, "duty_date": "2027-02-01", "shift_code": "AK", "notes": None}, ...]
    - or `pattern`: {
        "personnel_id": 2,
        "year": 2027,
        "month": 2,
        "mode": "FILL_ALL" | "CYCLE_4AK_2L" | "WEEKDAYS_R",
        "shift_code": "OBS",      # for FILL_ALL
        "cycle_offset": 0,        # 0..5 for CYCLE_4AK_2L (0..3 -> AK, 4..5 -> L)
      }
    """
    ensure_logbook_tables_and_seed(db_context_factory)

    rows_to_write: List[Tuple[int, str, str, Optional[str]]] = []

    if pattern:
        pid = int(pattern["personnel_id"])
        year = int(pattern["year"])
        month = int(pattern["month"])
        _, _, days_in_month, _, _ = _validate_year_month(year, month)
        mode = (pattern.get("mode") or "FILL_ALL").upper().strip()

        if mode == "FILL_ALL":
            sc = (pattern.get("shift_code") or "OBS").upper().strip()
            if sc not in VALID_SHIFT_CODES:
                raise ValueError(f"Kode dinas tidak valid: {sc}")
            for d in range(1, days_in_month + 1):
                rows_to_write.append((pid, f"{year:04d}-{month:02d}-{d:02d}", sc, None))
        elif mode == "CYCLE_4AK_2L":
            offset = int(pattern.get("cycle_offset") or 0) % 6
            for d in range(1, days_in_month + 1):
                pos = (d - 1 + offset) % 6
                sc = "AK" if pos < 4 else "L"
                rows_to_write.append((pid, f"{year:04d}-{month:02d}-{d:02d}", sc, None))
        elif mode == "WEEKDAYS_R":
            for d in range(1, days_in_month + 1):
                dt = date(year, month, d)
                sc = "L" if dt.weekday() >= 5 else "R"
                rows_to_write.append((pid, dt.isoformat(), sc, None))
        else:
            raise ValueError(f"Mode pola jadwal tidak dikenal: {mode}")

    if items:
        for it in items:
            pid = int(it["personnel_id"])
            dd = _coerce_date(it["duty_date"]).isoformat()
            sc = (it.get("shift_code") or "").upper().strip()
            if sc not in VALID_SHIFT_CODES:
                raise ValueError(f"Kode dinas tidak valid: {sc}")
            notes = (it.get("notes") or "").strip() or None
            rows_to_write.append((pid, dd, sc, notes))

    if not rows_to_write:
        return {"updated_count": 0}

    with db_context_factory() as conn:
        with conn.cursor() as cur:
            # Verify all referenced personnel exist
            pids = sorted({r[0] for r in rows_to_write})
            placeholders = ",".join(["%s"] * len(pids))
            cur.execute(
                f"SELECT id FROM logbook_personnel WHERE id IN ({placeholders})",
                tuple(pids),
            )
            found = {int(r["id"]) for r in cur.fetchall()}
            missing = [p for p in pids if p not in found]
            if missing:
                raise ValueError(f"Personel tidak ditemukan: {missing}")

            cur.executemany(
                """
                INSERT INTO logbook_duty_schedules (personnel_id, duty_date, shift_code, notes)
                VALUES (%s, %s, %s, %s)
                ON DUPLICATE KEY UPDATE
                    shift_code = VALUES(shift_code),
                    notes = VALUES(notes),
                    updated_at = CURRENT_TIMESTAMP
                """,
                rows_to_write,
            )

    return {"updated_count": len(rows_to_write)}
