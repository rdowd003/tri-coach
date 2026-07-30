-- Phase 1.6 — Plan-to-actual matching
-- Run via: docker compose exec -T postgres psql -U tri -d tri_coach -f scripts/migrations/003_planned_workout_id.sql

-- Add planned_workout_id to raw.activities. Parsed from activity_notes
-- on ingest, looking for a tag like [plan:test_run_threshold_1mile].
ALTER TABLE raw.activities
    ADD COLUMN IF NOT EXISTS planned_workout_id TEXT;

CREATE INDEX IF NOT EXISTS idx_activities_planned_workout_id
    ON raw.activities (planned_workout_id)
    WHERE planned_workout_id IS NOT NULL;

COMMENT ON COLUMN raw.activities.planned_workout_id IS
    'Workout library id extracted from activity_notes via [plan:<id>] tag. NULL if no tag or untagged.';
