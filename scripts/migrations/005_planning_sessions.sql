-- Phase 2 — plan storage. Enables replan + planned-vs-actual + idempotent calendar sync.
-- The legacy planning.planned_workouts table (docker/init.sql) is left untouched; this is the
-- table the Phase 2 planner actually writes to.
CREATE SCHEMA IF NOT EXISTS planning;

CREATE TABLE IF NOT EXISTS planning.planned_sessions (
    id                 BIGSERIAL PRIMARY KEY,
    plan_id            TEXT        NOT NULL,            -- ISO week, e.g. '2026-W23'
    day_date           DATE        NOT NULL,
    day                TEXT        NOT NULL,            -- monday..sunday
    time_of_day        TEXT        NOT NULL,            -- am | pm | all_day | am_brick | morning
    sport              TEXT        NOT NULL,            -- swim|bike|run|brick|strength|rest
    workout_id         TEXT,                            -- library id; NULL for rest/strength
    strength_class     TEXT,
    target_tss         NUMERIC,                         -- from Workout.estimated_tss; NULL for rest/strength
    is_strength        BOOLEAN     NOT NULL DEFAULT FALSE,
    is_test            BOOLEAN     NOT NULL DEFAULT FALSE,
    is_race_sim        BOOLEAN     NOT NULL DEFAULT FALSE,
    is_rest            BOOLEAN     NOT NULL DEFAULT FALSE,
    note               TEXT,
    status             TEXT        NOT NULL DEFAULT 'planned', -- planned|completed|skipped|moved
    actual_activity_id TEXT,                            -- raw.activities.activity_id once matched
    calendar_event_id  TEXT,                            -- Google Calendar event id (idempotent sync)
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (plan_id, day_date, time_of_day, sport)
);

CREATE INDEX IF NOT EXISTS idx_planned_sessions_plan_id ON planning.planned_sessions (plan_id);
CREATE INDEX IF NOT EXISTS idx_planned_sessions_status  ON planning.planned_sessions (status);