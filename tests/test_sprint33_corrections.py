"""
Sprint 3.3 Automated Verification Suite:
1. Code 8888 / 8888.0 -> canonical TTU normalization (all parsers, correction,
   numeric/SPI processing, and idempotent MariaDB startup migration).
2. Informasi Pos Hujan operational completeness conservation:
   operating_calendar_days (first_obs .. today WIB) == valid_count + missing_count,
   counting 0.0 mm / '-' / TTU / 8888 as Valid and ONLY 9999 / unrecorded as Missing.
3. Monthly Auto-Backup schedule strictly on day 7 at 02:00 WIB.
4. UI verification: ZOM double-layer contrast casing, Sun|Moon icon-only theme toggle,
   and Kamus 5-page sync.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from backend import backup_service
from backend.data_service import get_station_detailed_info
from backend.database import get_db
from backend.rainfall_ingestion_v2 import (
    REGION_SYMBOL_PROFILES,
    correct_rainfall_record_v2,
    format_standard_display,
    normalize_rainfall_value,
)
from backend.rainfall_normalization import (
    is_bmkg_8888_sentinel,
    normalize_existing_8888_rows_to_ttu,
    normalize_rainfall_for_numeric,
    normalize_rainfall_for_spi,
)
from backend.sop_export_service import parse_kartu_hujan_raw_value

ROOT_DIR = Path(__file__).resolve().parent.parent
WIB = dt.timezone(dt.timedelta(hours=7))


# ==============================================================================
# 1. CODE 8888 / 8888.0 -> CANONICAL TTU NORMALIZATION
# ==============================================================================
def test_8888_normalizes_to_ttu_across_all_parsers_and_math():
    # Sentinel detection
    assert is_bmkg_8888_sentinel(8888) is True
    assert is_bmkg_8888_sentinel(8888.0) is True
    assert is_bmkg_8888_sentinel(None, "8888") is True
    assert is_bmkg_8888_sentinel(None, "8888.0") is True
    assert is_bmkg_8888_sentinel(12.5, "12.5") is False

    # Every regional profile in rainfall_ingestion_v2 maps 8888 -> (0.0, 'TTU')
    for profile_name in REGION_SYMBOL_PROFILES:
        for raw_val in (8888, 8888.0, "8888", "8888.0", "8888,0"):
            rf, st, sym = normalize_rainfall_value(raw_val, profile_name)
            assert rf == 0.0, f"{profile_name} failed rf for {raw_val!r}"
            assert st == "TTU", f"{profile_name} failed status for {raw_val!r}"
            assert sym == "TTU", f"{profile_name} failed sym for {raw_val!r}"

    # Kartu Hujan parser produces canonical (0.0, 'TTU', 'TTU')
    for raw_kh in ("8888", "8888.0", "8888,0", "TTU", "ttu"):
        assert parse_kartu_hujan_raw_value(raw_kh) == (0.0, "TTU", "TTU")

    # Standard display never shows 8888
    assert format_standard_display(8888.0, "OBSERVED_VALID") == "TTU"
    assert format_standard_display(0.0, "TTU") == "TTU"

    # Numeric & SPI math NEVER treat 8888 as 8888.0 mm
    assert normalize_rainfall_for_numeric(8888.0, "OBSERVED_VALID") == 0.0
    assert normalize_rainfall_for_spi(8888.0, "OBSERVED_VALID", "8888") == 0.0


def test_idempotent_db_migration_and_correction_for_8888():
    test_sid = "21020302A"
    test_date = "2099-12-31"
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM cews_rainfall_daily WHERE station_id = %s AND observation_date = %s",
                (test_sid, test_date),
            )
            cur.execute(
                """
                INSERT INTO cews_rainfall_daily
                    (station_id, observation_date, rainfall_mm, obs_status, original_symbol,
                     data_quality, is_observed, is_missing, is_gap_filled, rainfall_source)
                VALUES (%s, %s, 8888.0, 'OBSERVED_VALID', '8888.0', 'OBSERVED', 1, 0, 0, 'FILE_UPLOAD_V2')
                """,
                (test_sid, test_date),
            )
    try:
        # First pass normalizes our synthetic 8888.0 row (plus any real legacy rows)
        affected_first = normalize_existing_8888_rows_to_ttu()
        assert affected_first >= 1

        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT rainfall_mm, obs_status, original_symbol, is_missing FROM cews_rainfall_daily WHERE station_id = %s AND observation_date = %s",
                    (test_sid, test_date),
                )
                row = cur.fetchone()
                assert float(row["rainfall_mm"]) == 0.0
                assert row["obs_status"] == "TTU"
                assert row["original_symbol"] == "TTU"
                assert int(row["is_missing"]) == 0

        # Second pass is strictly idempotent (0 rows left to normalize)
        assert normalize_existing_8888_rows_to_ttu() == 0

        # Operational v2 correction passing 8888.0 under OBSERVED_VALID also auto-normalizes to TTU
        correct_rainfall_record_v2(
            station_id=test_sid,
            observation_date=test_date,
            value_type="OBSERVED_VALID",
            rainfall_mm=8888.0,
            reason="Uji normalisasi 8888 -> TTU",
            operator="TEST_OPERATOR",
        )
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT rainfall_mm, obs_status, original_symbol FROM cews_rainfall_daily WHERE station_id = %s AND observation_date = %s",
                    (test_sid, test_date),
                )
                row2 = cur.fetchone()
                assert float(row2["rainfall_mm"]) == 0.0
                assert row2["obs_status"] == "TTU"
                assert row2["original_symbol"] == "TTU"
    finally:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM cews_rainfall_correction_log WHERE station_id = %s AND observation_date = %s",
                    (test_sid, test_date),
                )
                cur.execute(
                    "DELETE FROM cews_rainfall_daily WHERE station_id = %s AND observation_date = %s",
                    (test_sid, test_date),
                )


# ==============================================================================
# 2. INFORMASI POS HUJAN COMPLETENESS CONSERVATION (REAL-TIME WIB)
# ==============================================================================
def test_station_info_completeness_exact_calendar_conservation():
    today_wib = dt.datetime.now(WIB).date()

    for sid in ("21720201A", "21020302A"):
        info = get_station_detailed_info(sid)
        assert info["reference_today_wib"] == today_wib.isoformat()
        assert info["first_observation_date"] is not None

        first_d = dt.date.fromisoformat(info["first_observation_date"])
        expected_cal_days = (today_wib - first_d).days + 1
        assert info["operating_calendar_days"] == expected_cal_days

        # Strict conservation: Total Hari Operasi === Data Valid + Data Tidak Lengkap
        assert info["operating_calendar_days"] == info["valid_count"] + info["missing_count"]
        assert info["valid_count"] == (
            info["rain_days_count"]
            + info["dry_zero_days_count"]
            + info["dry_sub1mm_days_count"]
            + info["ttu_count"]
        )
        assert info["missing_count"] == (
            info["explicit_missing_count"] + info["unrecorded_days_count"]
        )
        assert round(info["completeness_pct"] + info["missing_pct"], 2) == 100.0
        # Historical 0.0 mm dry days with NULL original_symbol must now be counted!
        assert info["dry_zero_days_count"] > 0


# ==============================================================================
# 3. MONTHLY AUTO-BACKUP ON DAY 7 AT 02:00 WIB
# ==============================================================================
def test_backup_scheduler_monthly_day_7_at_0200_wib(tmp_path):
    assert backup_service.get_backup_days() == [7]

    # Before day 7 -> same month day 7 02:00 WIB (skips day 2!)
    r1 = backup_service.compute_next_scheduled_run_wib(
        dt.datetime(2027, 1, 1, 23, 0, tzinfo=WIB)
    )
    assert (r1.year, r1.month, r1.day, r1.hour, r1.minute) == (2027, 1, 7, 2, 0)

    # Just after day 7 02:00 -> next month day 7 02:00 WIB (skips days 12 & 22!)
    r2 = backup_service.compute_next_scheduled_run_wib(
        dt.datetime(2027, 1, 7, 2, 1, tzinfo=WIB)
    )
    assert (r2.year, r2.month, r2.day, r2.hour, r2.minute) == (2027, 2, 7, 2, 0)

    # Year rollover: Dec 7 02:05 -> Jan 7 next year 02:00 WIB
    r3 = backup_service.compute_next_scheduled_run_wib(
        dt.datetime(2027, 12, 7, 2, 5, tzinfo=WIB)
    )
    assert (r3.year, r3.month, r3.day, r3.hour, r3.minute) == (2028, 1, 7, 2, 0)

    listed = backup_service.list_backups(backup_dir=tmp_path)
    assert listed["scheduler"]["backup_days"] == [7]
    assert "Otomatis Bulanan — Setiap Tanggal 7, pukul 02.00 WIB" in listed["scheduler"]["schedule_label"]


# ==============================================================================
# 4. FRONTEND HYGIENE: ZOM HALO, ICON-ONLY THEME TOGGLE, KAMUS 5-PAGE SYNC
# ==============================================================================
def test_frontend_zom_icon_theme_toggle_and_kamus_sync():
    map_jsx = (ROOT_DIR / "frontend" / "src" / "components" / "MapLeaflet.jsx").read_text(encoding="utf-8")
    assert "haloLayer" in map_jsx and "strokeLayer" in map_jsx

    for comp in ("Header.jsx", "LoginPage.jsx"):
        src = (ROOT_DIR / "frontend" / "src" / "components" / comp).read_text(encoding="utf-8")
        assert "ds-theme-icon-switch" in src
        assert 'aria-label="Mode Terang"' in src
        assert 'aria-label="Mode Gelap"' in src
        assert "<span>{isNordicSlate ? 'Gelap' : 'Terang'}</span>" not in src

    kamus_jsx = (ROOT_DIR / "frontend" / "src" / "components" / "KamusPage.jsx").read_text(encoding="utf-8")
    assert "5 Halaman Utama" in kamus_jsx
    assert "Logbook Operasional" in kamus_jsx
    assert "8888" in kamus_jsx
    assert "9999" in kamus_jsx
    assert "Tanggal 7" in kamus_jsx
    assert "X-API-Key" in kamus_jsx
