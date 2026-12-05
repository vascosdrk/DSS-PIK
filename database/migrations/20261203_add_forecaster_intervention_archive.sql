-- ============================================================================
-- Migration: 20261203_add_forecaster_intervention_archive.sql
-- Phase 1 (Master Refinement) — Generator Output Auto-Archive & Version History
--
-- Purpose:
--   Creates/extends `cews_forecaster_warning_snapshots` as the SINGLE source
--   of truth for Generator Output archives (PDKM & PDCHT) with:
--   - Persistent disk file references for JPG & JSON (NO base64 blobs in DB)
--   - Full version history (v1, v2, v3, ...) without overwriting prior versions
--   - DSS initial recommendation snapshot + Forecaster intervention diff
--   - Audit metadata (saved_by, saved_at, forecast_issue_date, rule & geometry version)
--
-- Guarantees:
--   - 100% additive and idempotent (CREATE TABLE IF NOT EXISTS + ADD COLUMN IF NOT EXISTS)
--   - Never modifies or deletes existing historical operational tables
--   - Safe for repeated runs on both fresh and already-migrated MariaDB 10.6+/11.x
-- ============================================================================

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

-- Idempotent additive upgrades for existing tables created prior to Generator Output unification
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
