-- analytics.dim_thresholds_history
-- One row per (effective_date, threshold). For now, a single row representing
-- "current values, applicable for all history" — until history tracking is added.
-- Loaded from athlete.yaml on rebuild.
--
-- Schema includes effective_date so we can grow into proper history without
-- changing the table shape later.

DROP TABLE IF EXISTS analytics.dim_thresholds_history CASCADE;

CREATE TABLE analytics.dim_thresholds_history (
    effective_date          DATE NOT NULL,
    ftp_w                   INTEGER,
    css_pace_sec_per_100m   INTEGER,
    threshold_run_pace_sec_per_km INTEGER,
    threshold_hr_bpm        INTEGER,
    created_at              TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (effective_date)
);

COMMENT ON TABLE analytics.dim_thresholds_history IS
    'Threshold values over time. Each row is effective from its date until the next row. Currently only the current values are populated; history rotation is a later phase.';
