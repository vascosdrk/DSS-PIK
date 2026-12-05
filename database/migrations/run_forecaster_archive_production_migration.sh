#!/usr/bin/env bash
# ==============================================================================
# DSS-PIK — Forecaster Archive Production Migration Runner (2-Mode, Fail-Fast)
#
# Target: Coolify MariaDB 11.4 container (database: cews_db)
# Migration: database/migrations/20261203_add_forecaster_intervention_archive.sql
#
# MODE 1 — BACKUP ONLY (no schema changes):
#   bash /tmp/run_forecaster_archive_production_migration.sh --backup-only
#
# MODE 2 — MIGRATION ONLY (after user downloads backup via Coolify > Files
#          and confirms local SHA-256 matches container SHA-256):
#   bash /tmp/run_forecaster_archive_production_migration.sh --migrate-only \
#     --backup-file /tmp/cews_db_pre_forecaster_archive_<TS>.sql.gz \
#     --expected-sha256 <SHA256_CONFIRMED>
#
# Guarantees:
#   - Never drops/truncates existing operational tables or alters historical rows
#   - 100% additive & idempotent (CREATE TABLE IF NOT EXISTS + ADD COLUMN IF NOT EXISTS)
#   - Verifies restore integrity to temporary database before migration
#   - Verifies baseline counts & SUM(probability_value) before and after migration
#   - Exits immediately on any error (`set -euo pipefail`)
# ==============================================================================
set -euo pipefail

DB_NAME="${CEWS_DB_NAME:-cews_db}"
DB_USER="root"
DB_PASS="${MARIADB_ROOT_PASSWORD:?MARIADB_ROOT_PASSWORD is not set in container environment}"
TEMP_DB="cews_db_restore_verify_fc"

MODE=""
BACKUP_FILE=""
EXPECTED_SHA256=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --backup-only)
      MODE="BACKUP_ONLY"
      shift
      ;;
    --migrate-only)
      MODE="MIGRATE_ONLY"
      shift
      ;;
    --backup-file)
      BACKUP_FILE="${2:-}"
      shift 2
      ;;
    --expected-sha256)
      EXPECTED_SHA256="${2:-}"
      shift 2
      ;;
    *)
      echo "ERROR: Argumen tidak dikenal: $1"
      echo "Gunakan: --backup-only  ATAU  --migrate-only --backup-file <path> --expected-sha256 <sha256>"
      exit 1
      ;;
  esac
done

if [[ -z "${MODE}" ]]; then
  echo "ERROR: Mode wajib dipilih (--backup-only atau --migrate-only)."
  exit 1
fi

mysql_exec() {
  mariadb -u"${DB_USER}" -p"${DB_PASS}" --default-character-set=utf8mb4 "$@"
}

capture_baseline() {
  STN_CNT="$(mysql_exec -N -B -D "${DB_NAME}" -e "SELECT COUNT(*) FROM stations;")"
  CH_CNT="$(mysql_exec -N -B -D "${DB_NAME}" -e "SELECT COUNT(*) FROM cews_rainfall_daily;")"
  PROB_CNT="$(mysql_exec -N -B -D "${DB_NAME}" -e "SELECT COUNT(*) FROM cews_forecast_snapshot;")"
  PROB_SUM="$(mysql_exec -N -B -D "${DB_NAME}" -e "SELECT COALESCE(ROUND(SUM(probability_value), 2), 0) FROM cews_forecast_snapshot;")"
  DET_EXISTS="$(mysql_exec -N -B -D information_schema -e "SELECT COUNT(*) FROM TABLES WHERE TABLE_SCHEMA='${DB_NAME}' AND TABLE_NAME='cews_forecast_deterministic_snapshot';")"
  if [[ "${DET_EXISTS}" -eq 1 ]]; then
    DET_CNT="$(mysql_exec -N -B -D "${DB_NAME}" -e "SELECT COUNT(*) FROM cews_forecast_deterministic_snapshot;")"
  else
    DET_CNT="0"
  fi
  if [[ "${STN_CNT}" -lt 57 ]]; then
    echo "FAIL: Jumlah master stations (${STN_CNT}) kurang dari 57."
    exit 1
  fi
}

apply_forecaster_archive_migration() {
  local run_label="$1"
  echo "--- Menjalankan Migrasi Forecaster Archive (${run_label}) ---"
  mysql_exec -D "${DB_NAME}" <<'SQL'
CREATE TABLE IF NOT EXISTS cews_forecaster_warning_snapshots (
    id                              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    archive_uid                     VARCHAR(64)     NULL,
    period_id                       VARCHAR(30)     NOT NULL,
    period_label                    VARCHAR(120)    NULL,
    hazard_type                     ENUM('PDKM', 'PDCHT') NOT NULL,
    pdcht_resolution_mode           VARCHAR(20)     NOT NULL DEFAULT 'DASARIAN',
    version_number                  INT UNSIGNED    NOT NULL DEFAULT 1,
    snapshot_status                 ENUM('DRAFT', 'FINAL') NOT NULL DEFAULT 'FINAL',
    is_active_version               TINYINT(1)      NOT NULL DEFAULT 1,
    station_statuses_json           LONGTEXT        NOT NULL,
    forecaster_interventions_json   LONGTEXT        NOT NULL,
    dss_initial_recommendation_json LONGTEXT        NULL,
    final_recommendation_json       LONGTEXT        NULL,
    final_narrative                 TEXT            NULL,
    change_notes                    TEXT            NULL,
    jpg_filename                    VARCHAR(255)    NULL,
    jpg_file_path                   VARCHAR(512)    NULL,
    json_filename                   VARCHAR(255)    NULL,
    json_file_path                  VARCHAR(512)    NULL,
    forecast_issue_date             VARCHAR(32)     NULL,
    evaluation_rule_version         VARCHAR(64)     NULL DEFAULT 'DSS-PIK-BMKG-2026.12',
    geometry_version                VARCHAR(128)    NULL DEFAULT 'BATASWILAYAH_KECAMATAN.gdb::BATAS_KECAMATAN_AR::80_KECAMATAN_EPSG4326',
    source_snapshot_id              VARCHAR(64)     NULL,
    saved_by                        VARCHAR(80)     NOT NULL,
    saved_at                        DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uq_fc_snap_period_hazard_ver (period_id, hazard_type, version_number),
    KEY idx_fc_snap_lookup (period_id, hazard_type, is_active_version, snapshot_status),
    KEY idx_fc_snap_history (period_id, hazard_type, version_number),
    KEY idx_fc_snap_saved_at (saved_at),
    KEY idx_fc_snap_archive_uid (archive_uid)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

ALTER TABLE cews_forecaster_warning_snapshots
    ADD COLUMN IF NOT EXISTS archive_uid                     VARCHAR(64)  NULL AFTER id,
    ADD COLUMN IF NOT EXISTS period_label                    VARCHAR(120) NULL AFTER period_id,
    ADD COLUMN IF NOT EXISTS dss_initial_recommendation_json LONGTEXT     NULL AFTER forecaster_interventions_json,
    ADD COLUMN IF NOT EXISTS jpg_filename                    VARCHAR(255) NULL AFTER change_notes,
    ADD COLUMN IF NOT EXISTS jpg_file_path                   VARCHAR(512) NULL AFTER jpg_filename,
    ADD COLUMN IF NOT EXISTS json_filename                   VARCHAR(255) NULL AFTER jpg_file_path,
    ADD COLUMN IF NOT EXISTS json_file_path                  VARCHAR(512) NULL AFTER json_filename,
    ADD COLUMN IF NOT EXISTS forecast_issue_date             VARCHAR(32)  NULL AFTER json_file_path,
    ADD COLUMN IF NOT EXISTS evaluation_rule_version         VARCHAR(64)  NULL DEFAULT 'DSS-PIK-BMKG-2026.12' AFTER forecast_issue_date,
    ADD COLUMN IF NOT EXISTS geometry_version                VARCHAR(128) NULL DEFAULT 'BATASWILAYAH_KECAMATAN.gdb::BATAS_KECAMATAN_AR::80_KECAMATAN_EPSG4326' AFTER evaluation_rule_version,
    ADD COLUMN IF NOT EXISTS source_snapshot_id              VARCHAR(64)  NULL AFTER geometry_version;

CREATE INDEX IF NOT EXISTS idx_fc_snap_saved_at ON cews_forecaster_warning_snapshots (saved_at);
CREATE INDEX IF NOT EXISTS idx_fc_snap_archive_uid ON cews_forecaster_warning_snapshots (archive_uid);
SQL
}

# ==============================================================================
# MODE 1: BACKUP ONLY
# ==============================================================================
if [[ "${MODE}" == "BACKUP_ONLY" ]]; then
  echo "========================================================================"
  echo "MODE 1 — BACKUP ONLY (PRE-MIGRATION FORECASTER ARCHIVE)"
  echo "========================================================================"
  capture_baseline
  echo "[PREFLIGHT] Baseline produksi (${DB_NAME}):"
  echo "  - stations                           : ${STN_CNT}"
  echo "  - cews_rainfall_daily                : ${CH_CNT}"
  echo "  - cews_forecast_snapshot             : ${PROB_CNT}"
  echo "  - SUM(probability_value)             : ${PROB_SUM}"
  echo "  - cews_forecast_deterministic_snap   : ${DET_CNT}"

  TS="$(date +%Y%m%d_%H%M%S)"
  OUT_FILE="/tmp/cews_db_pre_forecaster_archive_${TS}.sql.gz"
  echo "[1/4] Membuat full compressed dump ke ${OUT_FILE} ..."
  mariadb-dump -u"${DB_USER}" -p"${DB_PASS}" \
    --single-transaction --routines --triggers --events \
    --default-character-set=utf8mb4 "${DB_NAME}" | gzip -9 > "${OUT_FILE}"

  echo "[2/4] Memvalidasi gzip & footer dump ..."
  gzip -t "${OUT_FILE}"
  if ! zcat "${OUT_FILE}" | tail -n 15 | grep -q "Dump completed"; then
    echo "FAIL: Footer 'Dump completed' tidak ditemukan pada ${OUT_FILE}."
    exit 1
  fi

  echo "[3/4] Uji restore ke database sementara (${TEMP_DB}) ..."
  mysql_exec -e "DROP DATABASE IF EXISTS ${TEMP_DB}; CREATE DATABASE ${TEMP_DB} CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
  zcat "${OUT_FILE}" | mysql_exec -D "${TEMP_DB}"

  R_STN="$(mysql_exec -N -B -D "${TEMP_DB}" -e "SELECT COUNT(*) FROM stations;")"
  R_CH="$(mysql_exec -N -B -D "${TEMP_DB}" -e "SELECT COUNT(*) FROM cews_rainfall_daily;")"
  R_PROB="$(mysql_exec -N -B -D "${TEMP_DB}" -e "SELECT COUNT(*) FROM cews_forecast_snapshot;")"
  R_SUM="$(mysql_exec -N -B -D "${TEMP_DB}" -e "SELECT COALESCE(ROUND(SUM(probability_value), 2), 0) FROM cews_forecast_snapshot;")"
  mysql_exec -e "DROP DATABASE IF EXISTS ${TEMP_DB};"

  if [[ "${R_STN}" != "${STN_CNT}" || "${R_CH}" != "${CH_CNT}" || "${R_PROB}" != "${PROB_CNT}" || "${R_SUM}" != "${PROB_SUM}" ]]; then
    echo "FAIL: Ketidakcocokan data hasil restore!"
    echo "  Prod   : stn=${STN_CNT}, ch=${CH_CNT}, prob=${PROB_CNT}, sum=${PROB_SUM}"
    echo "  Restore: stn=${R_STN}, ch=${R_CH}, prob=${R_PROB}, sum=${R_SUM}"
    exit 1
  fi

  echo "[4/4] Menghitung SHA-256 & ukuran file ..."
  SHA256_VAL="$(sha256sum "${OUT_FILE}" | awk '{print $1}')"
  SIZE_HUMAN="$(ls -lh "${OUT_FILE}" | awk '{print $5}')"

  echo "========================================================================"
  echo "STATUS MODE 1 (BACKUP ONLY): PASS"
  echo "Backup File : ${OUT_FILE}"
  echo "Ukuran      : ${SIZE_HUMAN}"
  echo "SHA-256     : ${SHA256_VAL}"
  echo "------------------------------------------------------------------------"
  echo "LANGKAH WAJIB BERIKUTNYA:"
  echo "1. Unduh ${OUT_FILE} melalui Coolify > Files ke laptop Anda."
  echo "2. Verifikasi SHA-256 lokal identik dengan: ${SHA256_VAL}"
  echo "3. Jalankan MODE 2:"
  echo "   bash /tmp/run_forecaster_archive_production_migration.sh --migrate-only \\"
  echo "     --backup-file ${OUT_FILE} \\"
  echo "     --expected-sha256 ${SHA256_VAL}"
  echo "========================================================================"
  exit 0
fi

# ==============================================================================
# MODE 2: MIGRATION ONLY
# ==============================================================================
if [[ "${MODE}" == "MIGRATE_ONLY" ]]; then
  echo "========================================================================"
  echo "MODE 2 — MIGRATION ONLY (cews_forecaster_warning_snapshots)"
  echo "========================================================================"
  if [[ -z "${BACKUP_FILE}" || -z "${EXPECTED_SHA256}" ]]; then
    echo "FAIL: --backup-file dan --expected-sha256 wajib diberikan pada MODE 2."
    exit 1
  fi
  if [[ ! -f "${BACKUP_FILE}" ]]; then
    echo "FAIL: File backup tidak ditemukan: ${BACKUP_FILE}"
    exit 1
  fi

  ACTUAL_SHA256="$(sha256sum "${BACKUP_FILE}" | awk '{print $1}')"
  if [[ "${ACTUAL_SHA256,,}" != "${EXPECTED_SHA256,,}" ]]; then
    echo "FAIL: SHA-256 tidak cocok! Expected=${EXPECTED_SHA256}, Actual=${ACTUAL_SHA256}"
    exit 1
  fi
  gzip -t "${BACKUP_FILE}"
  echo "[1/4] Verifikasi backup & SHA-256: PASS (${ACTUAL_SHA256})"

  capture_baseline
  PRE_STN="${STN_CNT}"
  PRE_CH="${CH_CNT}"
  PRE_PROB="${PROB_CNT}"
  PRE_SUM="${PROB_SUM}"
  PRE_DET="${DET_CNT}"

  echo "[2/4] Eksekusi migrasi & uji idempotency (2x run) ..."
  apply_forecaster_archive_migration "Run 1"
  apply_forecaster_archive_migration "Run 2 - Idempotency Check"

  echo "[3/4] Verifikasi struktur tabel, kolom, unique key, & index ..."
  COL_CNT="$(mysql_exec -N -B -D information_schema -e "SELECT COUNT(*) FROM COLUMNS WHERE TABLE_SCHEMA='${DB_NAME}' AND TABLE_NAME='cews_forecaster_warning_snapshots';")"
  UQ_CNT="$(mysql_exec -N -B -D information_schema -e "SELECT COUNT(DISTINCT INDEX_NAME) FROM STATISTICS WHERE TABLE_SCHEMA='${DB_NAME}' AND TABLE_NAME='cews_forecaster_warning_snapshots' AND INDEX_NAME='uq_fc_snap_period_hazard_ver';")"
  IDX_CNT="$(mysql_exec -N -B -D information_schema -e "SELECT COUNT(DISTINCT INDEX_NAME) FROM STATISTICS WHERE TABLE_SCHEMA='${DB_NAME}' AND TABLE_NAME='cews_forecaster_warning_snapshots';")"

  if [[ "${COL_CNT}" -lt 25 ]]; then
    echo "FAIL: Jumlah kolom cews_forecaster_warning_snapshots (${COL_CNT}) < 25."
    exit 1
  fi
  if [[ "${UQ_CNT}" -ne 1 ]]; then
    echo "FAIL: Unique key uq_fc_snap_period_hazard_ver tidak ditemukan."
    exit 1
  fi

  echo "[4/4] Verifikasi integritas data historis pasca-migrasi ..."
  capture_baseline
  if [[ "${STN_CNT}" != "${PRE_STN}" || "${CH_CNT}" != "${PRE_CH}" || "${PROB_CNT}" != "${PRE_PROB}" || "${PROB_SUM}" != "${PRE_SUM}" || "${DET_CNT}" != "${PRE_DET}" ]]; then
    echo "FAIL: Data historis berubah pasca-migrasi!"
    exit 1
  fi

  echo "========================================================================"
  echo "STATUS MODE 2 (MIGRATION ONLY): PASS — DATABASE PRODUKSI SIAP DEPLOY"
  echo "  - Tabel cews_forecaster_warning_snapshots : TERSEDIA (${COL_CNT} kolom, ${IDX_CNT} indeks)"
  echo "  - Unique key versioning                   : PASS (uq_fc_snap_period_hazard_ver)"
  echo "  - Idempotency (2x run)                    : PASS"
  echo "  - stations                                : ${STN_CNT} (tidak berubah)"
  echo "  - cews_rainfall_daily                     : ${CH_CNT} (tidak berubah)"
  echo "  - cews_forecast_snapshot                  : ${PROB_CNT} (tidak berubah)"
  echo "  - SUM(probability_value)                  : ${PROB_SUM} (tidak berubah)"
  echo "  - cews_forecast_deterministic_snapshot    : ${DET_CNT} (tidak berubah)"
  echo "========================================================================"
  exit 0
fi
