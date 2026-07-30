-- Phase 1.5 schema additions
-- Run via: psql -d tri -f scripts/migrations/002_subjective_and_weight.sql

-- Add subjective fields to raw.activities
ALTER TABLE raw.activities
    ADD COLUMN IF NOT EXISTS activity_notes TEXT,
    ADD COLUMN IF NOT EXISTS garmin_feel_raw INTEGER,         -- 0-100 from Garmin
    ADD COLUMN IF NOT EXISTS garmin_rpe_raw INTEGER,          -- 0-100 from Garmin (divide by 10 for 1-10)
    ADD COLUMN IF NOT EXISTS rpe_1to10 NUMERIC(3,1),          -- computed/normalized 1-10
    ADD COLUMN IF NOT EXISTS feel_label TEXT;                 -- bucketed: bad/flat/ok/good/great

COMMENT ON COLUMN raw.activities.activity_notes IS
    'Free-text notes from Garmin Connect activity description';
COMMENT ON COLUMN raw.activities.garmin_feel_raw IS
    'Garmin Connect feel value 0-100. Higher = better.';
COMMENT ON COLUMN raw.activities.garmin_rpe_raw IS
    'Garmin Connect RPE value 0-100. Divide by 10 for traditional 1-10 RPE.';
COMMENT ON COLUMN raw.activities.rpe_1to10 IS
    'Normalized RPE on 1-10 scale.';
COMMENT ON COLUMN raw.activities.feel_label IS
    'Bucketed feel: bad/flat/ok/good/great.';

-- Manual weight log table
CREATE TABLE IF NOT EXISTS raw.weight_log (
    measured_at TIMESTAMP NOT NULL,
    weight_kg   NUMERIC(5,2) NOT NULL,
    source      TEXT NOT NULL DEFAULT 'manual',  -- 'manual', 'apple_health', 'garmin'
    note        TEXT,
    created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (measured_at, source)
);

CREATE INDEX IF NOT EXISTS idx_weight_log_date
    ON raw.weight_log (measured_at);

COMMENT ON TABLE raw.weight_log IS
    'Body weight measurements. Multiple sources allowed; manual CLI entry is primary for now.';
