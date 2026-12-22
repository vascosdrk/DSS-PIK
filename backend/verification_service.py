"""
backend/verification_service.py

Automated Forecast Verification Engine for Curah Hujan (CH 9x9) & Sifat Hujan (SH 3x3)
for DSS-PIK BMKG Kepulauan Riau.

Fixes legacy Excel workbook bugs:
- CH 9x9 uses strict clean upper-inclusive boundaries (<=10, <=20, <=50, <=75, <=100,
  <=150, <=200, <=300, >300 for Dasarian; <=20..>500 for Bulanan) so decimals like
  10.5 mm map cleanly to class 2 (11-20 mm) instead of falling through `<11`.
- SH 3x3 counts ALL valid manual stations with normal_mm > 0 (up to 52 manual stations,
  fixing legacy `$G$6:$G$40` truncation and row-44 label typo `BN & AN`).
- Excludes 5 ARG stations (has_normal=False) cleanly and guards normal_mm == 0.
"""

from __future__ import annotations

import io
import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from backend.climate_normals_service import (
    MONTH_NAMES_ID,
    ROMAN_DASARIAN,
    classify_ch_9class,
    compute_sh_metrics,
    dasarian_date_range,
    get_ch_class_defs,
    get_manual_stations_with_normals,
    get_station_normal,
    load_forecast_ch_period,
    load_observed_ch_period,
    monthly_date_range,
    normalize_daily_rainfall_for_accumulation,
    period_date_range,
)
from backend.config import INSTITUTION_NAME, SYSTEM_NAME
from backend.database import get_db

SH_CLASSES = ["BN", "N", "AN"]
SH_CODE_MAP = {"BN": 1, "N": 2, "AN": 3}


# ==============================================================================
# PURE CALCULATION KERNELS (UNIT-TESTABLE WITHOUT DB)
# ==============================================================================

def compute_ch_verification_from_pairs(
    pairs: Sequence[Dict[str, Any]],
    resolution: str = "DASARIAN",
) -> Dict[str, Any]:
    """Compute 9x9 CH contingency matrix, summary KPIs, and continuous error metrics.

    Each item in `pairs` must have:
      station_id, station_name, kabupaten, forecast_mm (float), obs_mm (float).
    """
    res = str(resolution or "DASARIAN").upper().strip()
    class_defs = get_ch_class_defs(res)

    freq = [[0 for _ in range(9)] for _ in range(9)]
    rows: List[Dict[str, Any]] = []

    sesuai = 0
    dev1 = 0
    dev2p = 0
    over1 = 0
    under1 = 0
    over2p = 0
    under2p = 0
    abs_errs: List[float] = []
    sq_errs: List[float] = []
    biases: List[float] = []

    for item in pairs:
        fc_val = item.get("forecast_mm")
        obs_val = item.get("obs_mm")
        if fc_val is None or obs_val is None:
            continue
        fc_mm = float(fc_val)
        obs_mm = float(obs_val)
        f_cls, f_lbl = classify_ch_9class(fc_mm, res)
        o_cls, o_lbl = classify_ch_9class(obs_mm, res)
        if f_cls is None or o_cls is None:
            continue

        freq[f_cls - 1][o_cls - 1] += 1
        diff = f_cls - o_cls
        dev = abs(diff)

        if dev == 0:
            sesuai += 1
            verdict = "SESUAI"
        elif dev == 1:
            dev1 += 1
            verdict = "MENYIMPANG_1"
            if diff > 0:
                over1 += 1
            else:
                under1 += 1
        else:
            dev2p += 1
            verdict = "MENYIMPANG_GE2"
            if diff > 0:
                over2p += 1
            else:
                under2p += 1

        err = fc_mm - obs_mm
        abs_errs.append(abs(err))
        sq_errs.append(err * err)
        biases.append(err)

        rows.append(
            {
                "station_id": item.get("station_id"),
                "station_name": item.get("station_name"),
                "kabupaten": item.get("kabupaten"),
                "forecast_mm": round(fc_mm, 2),
                "forecast_class": f_cls,
                "forecast_label": f_lbl,
                "obs_mm": round(obs_mm, 2),
                "obs_class": o_cls,
                "obs_label": o_lbl,
                "pair_code": f"{f_cls}-{o_cls}",
                "diff": diff,
                "dev": dev,
                "verdict": verdict,
            }
        )

    n = len(rows)
    pct = [
        [round((freq[r][c] / n) * 100.0, 2) if n > 0 else 0.0 for c in range(9)]
        for r in range(9)
    ]

    def _pct(cnt: int) -> Optional[float]:
        return round((cnt / n) * 100.0, 2) if n > 0 else None

    tol1 = sesuai + dev1
    summary = {
        "n_stations": n,
        "sesuai_count": sesuai,
        "sesuai_pct": _pct(sesuai),
        "menyimpang_1_count": dev1,
        "menyimpang_1_pct": _pct(dev1),
        "toleransi_1_interval_count": tol1,
        "toleransi_1_interval_pct": _pct(tol1),
        "menyimpang_ge2_count": dev2p,
        "menyimpang_ge2_pct": _pct(dev2p),
        "overestimate_1_count": over1,
        "overestimate_1_pct": _pct(over1),
        "underestimate_1_count": under1,
        "underestimate_1_pct": _pct(under1),
        "overestimate_ge2_count": over2p,
        "overestimate_ge2_pct": _pct(over2p),
        "underestimate_ge2_count": under2p,
        "underestimate_ge2_pct": _pct(under2p),
        "mae": round(sum(abs_errs) / n, 2) if n > 0 else None,
        "rmse": round(math.sqrt(sum(sq_errs) / n), 2) if n > 0 else None,
        "bias": round(sum(biases) / n, 2) if n > 0 else None,
    }

    return {
        "resolution": res,
        "classes": class_defs,
        "matrix_freq": freq,
        "matrix_pct": pct,
        "summary": summary,
        "rows": rows,
    }


def compute_sh_verification_from_pairs(
    pairs: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """Compute 3x3 SH contingency matrix and BMKG KPIs across ALL valid manual stations.

    Each item in `pairs` must have:
      station_id, station_name, kabupaten, forecast_mm, obs_mm, normal_mm.
    Stations with normal_mm is None or normal_mm <= 0 are skipped safely and logged.
    """
    freq = [[0 for _ in range(3)] for _ in range(3)]
    pair_counts: Dict[str, int] = {
        f"{fc}-{ob}": 0 for fc in SH_CLASSES for ob in SH_CLASSES
    }
    rows: List[Dict[str, Any]] = []
    skipped_zero_normal: List[str] = []

    sesuai_tepat = 0
    mendekati = 0
    menyimpang = 0

    for item in pairs:
        fc_val = item.get("forecast_mm")
        obs_val = item.get("obs_mm")
        norm_val = item.get("normal_mm")
        if fc_val is None or obs_val is None or norm_val is None:
            continue
        if float(norm_val) <= 0.0:
            skipped_zero_normal.append(str(item.get("station_id") or ""))
            continue

        fc_sh = compute_sh_metrics(float(fc_val), float(norm_val))
        obs_sh = compute_sh_metrics(float(obs_val), float(norm_val))
        f_cat = fc_sh["sh_category"]
        o_cat = obs_sh["sh_category"]
        if f_cat not in SH_CODE_MAP or o_cat not in SH_CODE_MAP:
            continue

        f_code = SH_CODE_MAP[f_cat]
        o_code = SH_CODE_MAP[o_cat]
        freq[f_code - 1][o_code - 1] += 1
        pair_key = f"{f_cat}-{o_cat}"
        pair_counts[pair_key] += 1

        dev = abs(f_code - o_code)
        if dev == 0:
            sesuai_tepat += 1
            verdict = "SESUAI_TEPAT"
        elif dev == 1:
            mendekati += 1
            verdict = "MENDEKATI"
        else:
            menyimpang += 1
            verdict = "MENYIMPANG"

        rows.append(
            {
                "station_id": item.get("station_id"),
                "station_name": item.get("station_name"),
                "kabupaten": item.get("kabupaten"),
                "normal_mm": round(float(norm_val), 2),
                "forecast_mm": round(float(fc_val), 2),
                "forecast_sh_pct": fc_sh["sh_pct"],
                "forecast_sh_category": f_cat,
                "forecast_sh_code": f_code,
                "obs_mm": round(float(obs_val), 2),
                "obs_sh_pct": obs_sh["sh_pct"],
                "obs_sh_category": o_cat,
                "obs_sh_code": o_code,
                "pair_code": pair_key,
                "dev": dev,
                "verdict": verdict,
            }
        )

    n = len(rows)
    pct = [
        [round((freq[r][c] / n) * 100.0, 2) if n > 0 else 0.0 for c in range(3)]
        for r in range(3)
    ]

    def _pct(cnt: int) -> Optional[float]:
        return round((cnt / n) * 100.0, 2) if n > 0 else None

    sesuai_total = sesuai_tepat + mendekati
    pair_breakdown = {
        k: {"count": v, "pct": _pct(v)} for k, v in pair_counts.items()
    }
    group_breakdown = [
        {
            "label": "Sesuai Tepat (BN-BN, N-N, AN-AN)",
            "count": sesuai_tepat,
            "pct": _pct(sesuai_tepat),
        },
        {
            "label": "Mendekati (BN-N, N-BN, N-AN, AN-N)",
            "count": mendekati,
            "pct": _pct(mendekati),
        },
        {
            "label": "Menyimpang (BN & AN)",
            "count": menyimpang,
            "pct": _pct(menyimpang),
        },
    ]

    summary = {
        "n_stations": n,
        "sesuai_tepat_count": sesuai_tepat,
        "sesuai_tepat_pct": _pct(sesuai_tepat),
        "mendekati_count": mendekati,
        "mendekati_pct": _pct(mendekati),
        "sesuai_total_count": sesuai_total,
        "sesuai_total_pct": _pct(sesuai_total),  # Matches official BMKG T32
        "menyimpang_count": menyimpang,
        "menyimpang_pct": _pct(menyimpang),  # Matches official BMKG T33 (BN <-> AN)
        "skipped_zero_normal_count": len(skipped_zero_normal),
        "skipped_zero_normal_stations": skipped_zero_normal,
        "pair_breakdown": pair_breakdown,
        "group_breakdown": group_breakdown,
    }

    return {
        "classes": SH_CLASSES,
        "matrix_freq": freq,
        "matrix_pct": pct,
        "summary": summary,
        "rows": rows,
    }


# ==============================================================================
# LIVE DATABASE VERIFICATION SERVICES
# ==============================================================================

def get_verification_summary(
    year: int,
    month: int,
    dasarian: Optional[int] = None,
    resolution: str = "DASARIAN",
    vintage_date: Optional[str] = None,
    require_complete_obs: bool = True,
) -> Dict[str, Any]:
    """Run full CH (9x9) and SH (3x3) verification for a period & forecast vintage."""
    res = str(resolution or "DASARIAN").upper().strip()
    if res not in ("DASARIAN", "BULANAN"):
        raise ValueError(f"Unsupported resolution: {resolution}")

    start_d, end_d, expected_days, period_label = period_date_range(year, month, dasarian, res)
    manual_stations = get_manual_stations_with_normals()
    manual_ids = [s["station_id"] for s in manual_stations]

    obs_map, _ = load_observed_ch_period(year, month, dasarian, res, station_ids=manual_ids)
    fc_map, fc_meta = load_forecast_ch_period(year, month, dasarian, res, vintage_date=vintage_date)

    pairs: List[Dict[str, Any]] = []
    excluded_reasons: Dict[str, int] = {
        "no_forecast": 0,
        "no_observation": 0,
        "incomplete_observation": 0,
    }

    for st in manual_stations:
        sid = st["station_id"]
        fc = fc_map.get(sid)
        ob = obs_map.get(sid)
        if not fc:
            excluded_reasons["no_forecast"] += 1
            continue
        if not ob:
            excluded_reasons["no_observation"] += 1
            continue
        if require_complete_obs and not ob["is_complete"]:
            excluded_reasons["incomplete_observation"] += 1
            continue

        obs_mm = ob["complete_ch_mm"] if require_complete_obs else ob["ch_mm"]
        if obs_mm is None:
            excluded_reasons["incomplete_observation"] += 1
            continue

        normal_mm, _ = get_station_normal(sid, month, dasarian, res)
        pairs.append(
            {
                "station_id": sid,
                "station_name": st["station_name"],
                "kabupaten": st["kabupaten"],
                "forecast_mm": fc["ch_mm"],
                "obs_mm": obs_mm,
                "normal_mm": normal_mm,
            }
        )

    ch_res = compute_ch_verification_from_pairs(pairs, resolution=res)
    sh_res = compute_sh_verification_from_pairs(pairs)

    # Append 5 ARG display rows at the end in canonical order (strictly excluded from scoring/matrices/KPIs)
    from backend.climate_normals_service import get_all_canonical_stations
    from backend.config import ARG_STATION_IDS as _ARG_IDS

    arg_stations = [
        s for s in get_all_canonical_stations()
        if s.get("is_arg", False) or s.get("station_id") in _ARG_IDS
    ]
    for st in arg_stations:
        ch_res["rows"].append(
            {
                "station_id": st["station_id"],
                "station_name": st["station_name"],
                "kabupaten": st["kabupaten"],
                "is_arg": True,
                "excluded_from_score": True,
                "forecast_mm": None,
                "forecast_class": None,
                "forecast_label": None,
                "obs_mm": None,
                "obs_class": None,
                "obs_label": None,
                "pair_code": "-",
                "dev": None,
                "signed_dev": None,
                "verdict": "ARG (Dikecualikan dari Skor)",
            }
        )
        sh_res["rows"].append(
            {
                "station_id": st["station_id"],
                "station_name": st["station_name"],
                "kabupaten": st["kabupaten"],
                "is_arg": True,
                "excluded_from_score": True,
                "normal_mm": None,
                "forecast_mm": None,
                "forecast_sh_pct": None,
                "forecast_sh_category": None,
                "forecast_sh_code": None,
                "obs_mm": None,
                "obs_sh_pct": None,
                "obs_sh_category": None,
                "obs_sh_code": None,
                "pair_code": "-",
                "dev": None,
                "verdict": "ARG (Dikecualikan dari Skor)",
            }
        )

    return {
        "system": SYSTEM_NAME,
        "institution": INSTITUTION_NAME,
        "resolution": res,
        "year": int(year),
        "month": int(month),
        "dasarian": int(dasarian) if (res == "DASARIAN" and dasarian is not None) else None,
        "period_label": period_label,
        "start_date": start_d.isoformat(),
        "end_date": end_d.isoformat(),
        "expected_days": expected_days,
        "selected_vintage": fc_meta.get("selected_vintage"),
        "available_vintages": fc_meta.get("available_vintages", []),
        "manual_stations_total": len(manual_stations),
        "arg_excluded_count": 5,
        "require_complete_obs": require_complete_obs,
        "excluded_reasons": excluded_reasons,
        "ch": ch_res,
        "sh": sh_res,
    }


def get_annual_verification_summary(
    year: int,
    resolution: str = "DASARIAN",
    require_complete_obs: bool = True,
) -> Dict[str, Any]:
    """Compute annual verification summary across all 36 dasarians (or 12 months)
    using 2 batched SQL queries for high performance."""
    res = str(resolution or "DASARIAN").upper().strip()
    if res not in ("DASARIAN", "BULANAN"):
        raise ValueError(f"Unsupported resolution: {resolution}")

    y = int(year)
    manual_stations = get_manual_stations_with_normals()
    manual_by_id = {s["station_id"]: s for s in manual_stations}
    manual_ids = list(manual_by_id.keys())
    placeholders = ",".join(["%s"] * len(manual_ids))

    # Batch 1: All daily observations for year y across 52 manual stations
    obs_by_period: Dict[Tuple[int, int], Dict[str, Dict[str, float]]] = {}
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
                [f"{y}-01-01", f"{y}-12-31"] + manual_ids,
            )
            for row in cur.fetchall():
                val = normalize_daily_rainfall_for_accumulation(
                    row.get("rainfall_mm"),
                    row.get("obs_status"),
                    row.get("original_symbol"),
                    row.get("is_missing"),
                )
                if val is None:
                    continue
                d_obj = row["observation_date"]
                m_num = d_obj.month
                day_num = d_obj.day
                d_num = 1 if day_num <= 10 else (2 if day_num <= 20 else 3)
                pkey = (m_num, d_num) if res == "DASARIAN" else (m_num, 0)
                obs_by_period.setdefault(pkey, {}).setdefault(row["station_id"], {})[str(d_obj)] = val

            # Batch 2: All deterministic ENSMEAN forecasts for target_year = y
            # Latest issue_date per period, ADJUSTED > REGULAR
            cur.execute(
                f"""
                SELECT UPPER(station_id) AS station_id, target_month, target_dasarian,
                       issue_date, value_mm, adjustment_status
                FROM cews_forecast_deterministic_snapshot
                WHERE UPPER(forecast_resolution) = %s
                  AND target_year = %s
                  AND UPPER(forecast_variable) = 'ENSMEAN'
                  AND COALESCE(is_voided, 0) = 0
                  AND UPPER(station_id) IN ({placeholders})
                ORDER BY target_month ASC, target_dasarian ASC, issue_date DESC,
                         CASE WHEN UPPER(COALESCE(adjustment_status, 'REGULAR')) = 'ADJUSTED' THEN 0 ELSE 1 END ASC,
                         id DESC
                """,
                [res, y] + manual_ids,
            )
            fc_rows = cur.fetchall()

    # Keep latest vintage per target period, then ADJUSTED > REGULAR per station within that vintage
    fc_latest_vintage: Dict[Tuple[int, int], str] = {}
    fc_by_period: Dict[Tuple[int, int], Dict[str, float]] = {}
    for r in fc_rows:
        if r.get("value_mm") is None:
            continue
        m_num = int(r["target_month"])
        d_num = int(r.get("target_dasarian") or 0) if res == "DASARIAN" else 0
        pkey = (m_num, d_num)
        v_str = str(r["issue_date"])
        if pkey not in fc_latest_vintage:
            fc_latest_vintage[pkey] = v_str
        if v_str != fc_latest_vintage[pkey]:
            continue
        sid = r["station_id"]
        if sid not in fc_by_period.setdefault(pkey, {}):
            fc_by_period[pkey][sid] = round(float(r["value_mm"]), 2)

    # Apply non-destructive forecaster inline adjustments for this year
    try:
        from backend.forecast_adjustment_service import get_deterministic_overrides_bulk

        bulk_ov = get_deterministic_overrides_bulk(resolution=res, target_year=y)
        for pkey, v_str in fc_latest_vintage.items():
            m_num, d_num = pkey
            tp = f"{y:04d}-{m_num:02d}-das{d_num}" if res == "DASARIAN" else f"{y:04d}-{m_num:02d}"
            v_key = str(v_str)[:10]
            for sid in manual_ids:
                ov_val = bulk_ov.get((tp, v_key, sid))
                if ov_val is not None:
                    fc_by_period.setdefault(pkey, {})[sid] = round(float(ov_val), 2)
    except Exception:
        pass

    periods: List[Dict[str, Any]] = []
    period_keys = (
        [(m, d) for m in range(1, 13) for d in (1, 2, 3)]
        if res == "DASARIAN"
        else [(m, 0) for m in range(1, 13)]
    )

    for m_num, d_num in period_keys:
        if res == "DASARIAN":
            _, _, expected_days = dasarian_date_range(y, m_num, d_num)
            p_label = f"{MONTH_NAMES_ID[m_num]} {ROMAN_DASARIAN[d_num]}"
        else:
            _, _, expected_days = monthly_date_range(y, m_num)
            p_label = f"{MONTH_NAMES_ID[m_num]} {y}"

        pkey = (m_num, d_num)
        fc_map = fc_by_period.get(pkey, {})
        ob_map = obs_by_period.get(pkey, {})

        pairs: List[Dict[str, Any]] = []
        for sid, st in manual_by_id.items():
            if sid not in fc_map or sid not in ob_map:
                continue
            day_map = ob_map[sid]
            if require_complete_obs and len(day_map) < expected_days:
                continue
            normal_mm, _ = get_station_normal(sid, m_num, d_num if res == "DASARIAN" else None, res)
            pairs.append(
                {
                    "station_id": sid,
                    "station_name": st["station_name"],
                    "kabupaten": st["kabupaten"],
                    "forecast_mm": fc_map[sid],
                    "obs_mm": round(sum(day_map.values()), 2),
                    "normal_mm": normal_mm,
                }
            )

        ch_s = compute_ch_verification_from_pairs(pairs, resolution=res)["summary"]
        sh_s = compute_sh_verification_from_pairs(pairs)["summary"]

        periods.append(
            {
                "month": m_num,
                "dasarian": d_num if res == "DASARIAN" else None,
                "period_label": p_label,
                "vintage_date": fc_latest_vintage.get(pkey),
                "n_stations_ch": ch_s["n_stations"],
                "ch_sesuai_pct": ch_s["sesuai_pct"],
                "ch_toleransi_1_interval_pct": ch_s["toleransi_1_interval_pct"],
                "ch_menyimpang_ge2_pct": ch_s["menyimpang_ge2_pct"],
                "ch_mae": ch_s["mae"],
                "ch_rmse": ch_s["rmse"],
                "n_stations_sh": sh_s["n_stations"],
                "sh_sesuai_tepat_pct": sh_s["sesuai_tepat_pct"],
                "sh_mendekati_pct": sh_s["mendekati_pct"],
                "sh_sesuai_total_pct": sh_s["sesuai_total_pct"],
                "sh_menyimpang_pct": sh_s["menyimpang_pct"],
            }
        )

    def _avg(vals: List[Optional[float]]) -> Optional[float]:
        valid = [v for v in vals if v is not None]
        return round(sum(valid) / len(valid), 2) if valid else None

    monthly_averages: List[Dict[str, Any]] = []
    for m_num in range(1, 13):
        m_items = [p for p in periods if p["month"] == m_num and p["n_stations_ch"] > 0]
        monthly_averages.append(
            {
                "month": m_num,
                "month_name": MONTH_NAMES_ID[m_num],
                "verified_periods": len(m_items),
                "ch_sesuai_pct": _avg([p["ch_sesuai_pct"] for p in m_items]),
                "ch_toleransi_1_interval_pct": _avg([p["ch_toleransi_1_interval_pct"] for p in m_items]),
                "ch_menyimpang_ge2_pct": _avg([p["ch_menyimpang_ge2_pct"] for p in m_items]),
                "sh_sesuai_tepat_pct": _avg([p["sh_sesuai_tepat_pct"] for p in m_items]),
                "sh_sesuai_total_pct": _avg([p["sh_sesuai_total_pct"] for p in m_items]),
                "sh_menyimpang_pct": _avg([p["sh_menyimpang_pct"] for p in m_items]),
            }
        )

    verified_all = [p for p in periods if p["n_stations_ch"] > 0]
    annual_averages = {
        "verified_periods": len(verified_all),
        "total_periods": len(periods),
        "ch_sesuai_pct": _avg([p["ch_sesuai_pct"] for p in verified_all]),
        "ch_toleransi_1_interval_pct": _avg([p["ch_toleransi_1_interval_pct"] for p in verified_all]),
        "ch_menyimpang_ge2_pct": _avg([p["ch_menyimpang_ge2_pct"] for p in verified_all]),
        "ch_mae": _avg([p["ch_mae"] for p in verified_all]),
        "ch_rmse": _avg([p["ch_rmse"] for p in verified_all]),
        "sh_sesuai_tepat_pct": _avg([p["sh_sesuai_tepat_pct"] for p in verified_all]),
        "sh_sesuai_total_pct": _avg([p["sh_sesuai_total_pct"] for p in verified_all]),
        "sh_menyimpang_pct": _avg([p["sh_menyimpang_pct"] for p in verified_all]),
    }

    return {
        "system": SYSTEM_NAME,
        "institution": INSTITUTION_NAME,
        "year": y,
        "resolution": res,
        "annual_averages": annual_averages,
        "monthly_averages": monthly_averages,
        "periods": periods,
    }


# ==============================================================================
# 1-CLICK FORMATTED EXCEL EXPORT (.xlsx)
# ==============================================================================

def export_verification_excel(
    year: int,
    month: int,
    dasarian: Optional[int] = None,
    resolution: str = "DASARIAN",
    metric: str = "BOTH",
    vintage_date: Optional[str] = None,
) -> Tuple[bytes, str]:
    """Generate SKP-ready formatted Excel workbook for CH (9x9), SH (3x3), & Annual Recap."""
    res = str(resolution or "DASARIAN").upper().strip()
    met = str(metric or "BOTH").upper().strip()
    if met not in ("CH", "SH", "BOTH"):
        raise ValueError(f"Unsupported metric: {metric}")

    ver = get_verification_summary(
        year=year, month=month, dasarian=dasarian, resolution=res, vintage_date=vintage_date
    )
    annual = get_annual_verification_summary(year=year, resolution=res)

    wb = openpyxl.Workbook()
    # Remove default sheet; create structured sheets
    wb.remove(wb.active)

    hdr_fill = PatternFill("solid", fgColor="1E3A5F")
    sub_fill = PatternFill("solid", fgColor="E2E8F0")
    diag_fill = PatternFill("solid", fgColor="DCFCE7")
    near_fill = PatternFill("solid", fgColor="FEF9C3")
    miss_fill = PatternFill("solid", fgColor="FEE2E2")
    hdr_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    bold_font = Font(name="Calibri", size=10, bold=True, color="0F172A")
    title_font = Font(name="Calibri", size=12, bold=True, color="0F172A")
    reg_font = Font(name="Calibri", size=10)
    thin = Side(border_style="thin", color="CBD5E1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    # --- Sheet 1: Verifikasi CH (9x9) ---
    if met in ("CH", "BOTH"):
        ws = wb.create_sheet("Verifikasi_CH")
        ch = ver["ch"]
        cs = ch["summary"]

        ws["A1"] = f"VERIFIKASI PRAKIRAAN CURAH HUJAN ({res}) — {ver['period_label']}"
        ws["A1"].font = title_font
        ws["A2"] = (
            f"{INSTITUTION_NAME} | Vintage: {ver.get('selected_vintage') or '-'} | "
            f"Pos Terverifikasi: {cs['n_stations']}/{ver['manual_stations_total']} Pos Manual"
        )
        ws["A2"].font = Font(name="Calibri", size=9, italic=True, color="475569")

        # KPI block (Rows 4..8)
        kpi_rows = [
            ("Jumlah Pos Terverifikasi", cs["n_stations"], "MAE (mm)", cs["mae"]),
            ("Sesuai Tepat (Dev = 0)", f"{cs['sesuai_pct'] or 0:.2f}% ({cs['sesuai_count']})", "RMSE (mm)", cs["rmse"]),
            ("Menyimpang 1 Interval (Dev = 1)", f"{cs['menyimpang_1_pct'] or 0:.2f}% ({cs['menyimpang_1_count']})", "Bias (mm)", cs["bias"]),
            ("Toleransi <= 1 Interval (Dev <= 1)", f"{cs['toleransi_1_interval_pct'] or 0:.2f}% ({cs['toleransi_1_interval_count']})", "Over / Under 1 Int", f"{cs['overestimate_1_pct'] or 0:.2f}% / {cs['underestimate_1_pct'] or 0:.2f}%"),
            ("Menyimpang >= 2 Interval (Dev >= 2)", f"{cs['menyimpang_ge2_pct'] or 0:.2f}% ({cs['menyimpang_ge2_count']})", "Over / Under >=2 Int", f"{cs['overestimate_ge2_pct'] or 0:.2f}% / {cs['underestimate_ge2_pct'] or 0:.2f}%"),
        ]
        for idx, (k1, v1, k2, v2) in enumerate(kpi_rows, 4):
            ws.cell(row=idx, column=1, value=k1).font = bold_font
            ws.cell(row=idx, column=3, value=v1).font = reg_font
            ws.cell(row=idx, column=5, value=k2).font = bold_font
            ws.cell(row=idx, column=7, value=v2).font = reg_font

        # 9x9 Frequency Matrix starting Row 10
        ws["A10"] = "MATRIKS KONTINGENSI 9x9 CH — FREKUENSI (Baris = Prakiraan, Kolom = Observasi)"
        ws["A10"].font = bold_font
        ws.cell(row=11, column=1, value="Prak \\ Obs").fill = hdr_fill
        ws.cell(row=11, column=1).font = hdr_font
        ws.cell(row=11, column=1).border = border
        for c_i, cdef in enumerate(ch["classes"], 2):
            c = ws.cell(row=11, column=c_i, value=f"K{cdef['class']} ({cdef['label']})")
            c.fill = hdr_fill
            c.font = hdr_font
            c.alignment = Alignment(horizontal="center", wrap_text=True)
            c.border = border
        for r_i, cdef in enumerate(ch["classes"]):
            rr = 12 + r_i
            rh = ws.cell(row=rr, column=1, value=f"K{cdef['class']} ({cdef['label']})")
            rh.fill = sub_fill
            rh.font = bold_font
            rh.border = border
            for c_i in range(9):
                val = ch["matrix_freq"][r_i][c_i]
                cell = ws.cell(row=rr, column=2 + c_i, value=val)
                cell.alignment = Alignment(horizontal="center")
                cell.border = border
                d = abs(r_i - c_i)
                if d == 0:
                    cell.fill = diag_fill
                elif d == 1:
                    cell.fill = near_fill
                elif val > 0:
                    cell.fill = miss_fill

        # Per-station rows starting Row 23
        ws["A23"] = "RINCIAN VERIFIKASI CH PER STASIUN"
        ws["A23"].font = bold_font
        st_headers = [
            "No", "ID Stasiun", "Nama Pos", "Kabupaten/Kota",
            "Prakiraan (mm)", "Kelas Prak", "Label Prak",
            "Observasi (mm)", "Kelas Obs", "Label Obs",
            "Pasangan", "Deviasi", "Status",
        ]
        for ci, h in enumerate(st_headers, 1):
            c = ws.cell(row=24, column=ci, value=h)
            c.fill = hdr_fill
            c.font = hdr_font
            c.alignment = Alignment(horizontal="center", wrap_text=True)
            c.border = border
        for idx, row in enumerate(ch["rows"], 1):
            rr = 24 + idx
            vals = [
                idx, row["station_id"], row["station_name"], row["kabupaten"],
                row["forecast_mm"], row["forecast_class"], row["forecast_label"],
                row["obs_mm"], row["obs_class"], row["obs_label"],
                row["pair_code"], row["dev"], row["verdict"],
            ]
            for ci, val in enumerate(vals, 1):
                c = ws.cell(row=rr, column=ci, value=val)
                c.border = border
                c.font = reg_font
                if ci in (1, 2, 6, 9, 11, 12, 13):
                    c.alignment = Alignment(horizontal="center")
                elif ci in (5, 8):
                    c.alignment = Alignment(horizontal="right")
                    if isinstance(val, (int, float)):
                        c.number_format = "0.00"

        for ci, w in enumerate([16, 13, 28, 20, 14, 11, 13, 14, 11, 13, 11, 10, 16], 1):
            ws.column_dimensions[get_column_letter(ci)].width = w

    # --- Sheet 2: Verifikasi SH (3x3) ---
    if met in ("SH", "BOTH"):
        ws = wb.create_sheet("Verifikasi_SH")
        sh = ver["sh"]
        ss = sh["summary"]

        ws["A1"] = f"VERIFIKASI PRAKIRAAN SIFAT HUJAN ({res}) — {ver['period_label']}"
        ws["A1"].font = title_font
        ws["A2"] = (
            f"{INSTITUTION_NAME} | Vintage: {ver.get('selected_vintage') or '-'} | "
            f"Pos Terverifikasi: {ss['n_stations']} Pos Manual (Normal > 0)"
        )
        ws["A2"].font = Font(name="Calibri", size=9, italic=True, color="475569")

        sh_kpis = [
            ("Jumlah Pos Terverifikasi", ss["n_stations"]),
            ("Sesuai Tepat (BN-BN, N-N, AN-AN)", f"{ss['sesuai_tepat_pct'] or 0:.2f}% ({ss['sesuai_tepat_count']})"),
            ("Mendekati (BN-N, N-BN, N-AN, AN-N)", f"{ss['mendekati_pct'] or 0:.2f}% ({ss['mendekati_count']})"),
            ("Sesuai Total / T32 (Sesuai + Mendekati)", f"{ss['sesuai_total_pct'] or 0:.2f}% ({ss['sesuai_total_count']})"),
            ("Menyimpang / T33 (BN & AN)", f"{ss['menyimpang_pct'] or 0:.2f}% ({ss['menyimpang_count']})"),
        ]
        for idx, (k, v) in enumerate(sh_kpis, 4):
            ws.cell(row=idx, column=1, value=k).font = bold_font
            ws.cell(row=idx, column=4, value=v).font = reg_font

        # 3x3 Matrices (Freq & Pct)
        ws["A10"] = "MATRIKS KONTINGENSI 3x3 SH — FREKUENSI & PERSENTASE"
        ws["A10"].font = bold_font
        ws.cell(row=11, column=1, value="Prak \\ Obs").fill = hdr_fill
        ws.cell(row=11, column=1).font = hdr_font
        ws.cell(row=11, column=1).border = border
        for ci, cls_lbl in enumerate(SH_CLASSES, 2):
            c = ws.cell(row=11, column=ci, value=f"{cls_lbl} (Freq)")
            c.fill = hdr_fill
            c.font = hdr_font
            c.alignment = Alignment(horizontal="center")
            c.border = border
            c2 = ws.cell(row=11, column=ci + 4, value=f"{cls_lbl} (%)")
            c2.fill = hdr_fill
            c2.font = hdr_font
            c2.alignment = Alignment(horizontal="center")
            c2.border = border
        for r_i, r_lbl in enumerate(SH_CLASSES):
            rr = 12 + r_i
            rh = ws.cell(row=rr, column=1, value=r_lbl)
            rh.fill = sub_fill
            rh.font = bold_font
            rh.border = border
            for c_i in range(3):
                cf = ws.cell(row=rr, column=2 + c_i, value=sh["matrix_freq"][r_i][c_i])
                cp = ws.cell(row=rr, column=6 + c_i, value=sh["matrix_pct"][r_i][c_i])
                for cell in (cf, cp):
                    cell.alignment = Alignment(horizontal="center")
                    cell.border = border
                    d = abs(r_i - c_i)
                    if d == 0:
                        cell.fill = diag_fill
                    elif d == 1:
                        cell.fill = near_fill
                    else:
                        cell.fill = miss_fill
                cp.number_format = "0.00"

        # Per-station rows starting Row 17
        ws["A17"] = "RINCIAN VERIFIKASI SIFAT HUJAN PER STASIUN"
        ws["A17"].font = bold_font
        sh_headers = [
            "No", "ID Stasiun", "Nama Pos", "Kabupaten/Kota", "Normal (mm)",
            "Prak CH (mm)", "Prak SH (%)", "Prak SH",
            "Obs CH (mm)", "Obs SH (%)", "Obs SH", "Pasangan", "Status",
        ]
        for ci, h in enumerate(sh_headers, 1):
            c = ws.cell(row=18, column=ci, value=h)
            c.fill = hdr_fill
            c.font = hdr_font
            c.alignment = Alignment(horizontal="center", wrap_text=True)
            c.border = border
        for idx, row in enumerate(sh["rows"], 1):
            rr = 18 + idx
            vals = [
                idx, row["station_id"], row["station_name"], row["kabupaten"], row["normal_mm"],
                row["forecast_mm"], row["forecast_sh_pct"], row["forecast_sh_category"],
                row["obs_mm"], row["obs_sh_pct"], row["obs_sh_category"],
                row["pair_code"], row["verdict"],
            ]
            for ci, val in enumerate(vals, 1):
                c = ws.cell(row=rr, column=ci, value=val)
                c.border = border
                c.font = reg_font
                if ci in (1, 2, 8, 11, 12, 13):
                    c.alignment = Alignment(horizontal="center")
                elif ci in (5, 6, 7, 9, 10):
                    c.alignment = Alignment(horizontal="right")
                    if isinstance(val, (int, float)):
                        c.number_format = "0.00"

        for ci, w in enumerate([16, 13, 28, 20, 12, 12, 12, 10, 12, 12, 10, 11, 15], 1):
            ws.column_dimensions[get_column_letter(ci)].width = w

    # --- Sheet 3: Rekap Tahunan ---
    ws_ann = wb.create_sheet("Rekap_Tahunan")
    ws_ann["A1"] = f"REKAPITULASI VERIFIKASI TAHUNAN {int(year)} ({res})"
    ws_ann["A1"].font = title_font
    ann_headers = [
        "Periode", "Vintage", "N Pos CH", "CH Sesuai (%)", "CH Toleransi <=1 Int (%)",
        "CH Menyimpang >=2 (%)", "MAE (mm)", "RMSE (mm)",
        "N Pos SH", "SH Sesuai Tepat (%)", "SH Sesuai Total / T32 (%)", "SH Menyimpang / T33 (%)",
    ]
    for ci, h in enumerate(ann_headers, 1):
        c = ws_ann.cell(row=3, column=ci, value=h)
        c.fill = hdr_fill
        c.font = hdr_font
        c.alignment = Alignment(horizontal="center", wrap_text=True)
        c.border = border
    for idx, p in enumerate(annual["periods"], 1):
        rr = 3 + idx
        vals = [
            p["period_label"], p["vintage_date"] or "-", p["n_stations_ch"],
            p["ch_sesuai_pct"], p["ch_toleransi_1_interval_pct"], p["ch_menyimpang_ge2_pct"],
            p["ch_mae"], p["ch_rmse"],
            p["n_stations_sh"], p["sh_sesuai_tepat_pct"], p["sh_sesuai_total_pct"], p["sh_menyimpang_pct"],
        ]
        for ci, val in enumerate(vals, 1):
            c = ws_ann.cell(row=rr, column=ci, value=val)
            c.border = border
            c.font = reg_font
            if ci in (2, 3, 9):
                c.alignment = Alignment(horizontal="center")
            elif ci >= 4 and isinstance(val, (int, float)):
                c.alignment = Alignment(horizontal="right")
                c.number_format = "0.00"
    for ci, w in enumerate([18, 12, 10, 14, 20, 18, 11, 11, 10, 16, 22, 20], 1):
        ws_ann.column_dimensions[get_column_letter(ci)].width = w

    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    m_name = MONTH_NAMES_ID.get(int(month), f"{int(month):02d}")
    if res == "DASARIAN":
        fname = f"Verifikasi_{met}_Kepri_{m_name}_{ROMAN_DASARIAN[int(dasarian)]}_{int(year)}.xlsx"
    else:
        fname = f"Verifikasi_{met}_Kepri_Bulanan_{m_name}_{int(year)}.xlsx"
    return buf.getvalue(), fname
