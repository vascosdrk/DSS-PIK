-- ============================================================================
-- Migration: 20261129_widen_deterministic_value_precision.sql
-- DSS-PIK — Preserve Full Deterministic (EnsMean) Precision (4 Decimal Places)
--
-- Purpose:
--   Widens `cews_forecast_deterministic_snapshot.value_mm` from DECIMAL(8,2)
--   to DECIMAL(12,4) so source ECMWF EnsMean values (e.g. 360.7304, 299.7652,
--   360.7000) are stored and retrieved without rounding or truncation.
--
-- Guarantees:
--   - 100% idempotent and non-destructive (widening precision only)
--   - Preserves all existing historical rows untouched
--   - Compatible with running application versions
-- ============================================================================

ALTER TABLE cews_forecast_deterministic_snapshot
    MODIFY COLUMN value_mm DECIMAL(12,4) NOT NULL;
