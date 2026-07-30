-- Phase 3 (step 2.5) — planning metadata + short session ids.
--
-- planning.plan_runs: one row per plan/replan command, an audit trail of refreshes. Each
-- planned_sessions row records which run created it (created_by_run).
--
-- planned_sessions gains:
--   short_id   — the deterministic 7-char code the user pastes as [id:p<code>] / [id:pv<code>].
--                Derived (hashed) from (plan_id, day, sport) in tri.planner.ids.slot_code, so it's
--                stable across re-renders. Left NULL here; a re-render / plan run backfills it
--                (the code can't be recomputed in pure SQL without duplicating the hash+checksum).
--   varied     — set when the activity that completed this session was tagged [id:pv...]
--                (did the session, but the workout deviated).
--
-- Idempotent: safe to re-run.

CREATE TABLE IF NOT EXISTS planning.plan_runs (
    id               BIGSERIAL PRIMARY KEY,
    run_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    command          TEXT        NOT NULL,   -- plan-this-week | plan-next-week | plan-week | replan
    plan_id          TEXT,                    -- ISO week the run targeted
    as_of            DATE,                    -- as-of used for mid-week planning (NULL if full week)
    params           JSONB,                   -- flags used, e.g. {"full_week": true, "off": ["friday"]}
    sessions_written INTEGER,
    summary          TEXT
);

CREATE INDEX IF NOT EXISTS idx_plan_runs_plan_id ON planning.plan_runs (plan_id);
CREATE INDEX IF NOT EXISTS idx_plan_runs_run_at  ON planning.plan_runs (run_at DESC);

ALTER TABLE planning.planned_sessions
    ADD COLUMN IF NOT EXISTS short_id       TEXT,
    ADD COLUMN IF NOT EXISTS varied         BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS created_by_run BIGINT REFERENCES planning.plan_runs (id);

CREATE INDEX IF NOT EXISTS idx_planned_sessions_short_id ON planning.planned_sessions (short_id);
