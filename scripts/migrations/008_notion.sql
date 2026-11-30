-- Phase 4 step 3 — the Notion surface.
--
-- planned_sessions gains the link to its Notion page plus the delivery columns step 4 will use:
--   notion_page_id    — the page mirroring this slot; NULL until the first push
--   notion_synced_at  — when sync last wrote that page
--   notion_pushed     — the property values sync last wrote, as JSONB. This is the conflict rule
--                       from the spec made checkable: Postgres owns the plan, Notion owns Date,
--                       Status, RPE, Feel and Notes, so a pulled value that differs from what we
--                       last pushed is an owner edit and is kept. Without the snapshot, "differs"
--                       can't be distinguished from "we wrote that ourselves".
--   garmin_workout_id / garmin_schedule_id — reserved for step 4's watch push.
--
-- New tables:
--   session_feedback  — RPE / Feel / Notes the owner types in Notion. One row per
--                       (session, source) so a re-pull updates instead of piling up.
--   plan_weeks        — one row per plan week, mirroring the Weeks database. Not in the original
--                       spec: the Weeks database arrived later. approve_replan_last_seen exists
--                       because a checkbox returning to false isn't observable without state,
--                       and the spec wants a cleared checkbox to discard the proposal.
--   replan_proposals  — a replan waiting for approval. Nothing is written to planned_sessions
--                       until the owner ticks Approve replan in Notion.
--
-- Idempotent: safe to re-run.

ALTER TABLE planning.planned_sessions
    ADD COLUMN IF NOT EXISTS notion_page_id     TEXT,
    ADD COLUMN IF NOT EXISTS notion_synced_at   TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS notion_pushed      JSONB,
    ADD COLUMN IF NOT EXISTS garmin_workout_id  TEXT,
    ADD COLUMN IF NOT EXISTS garmin_schedule_id TEXT;

-- One Notion page maps to at most one planned session.
CREATE UNIQUE INDEX IF NOT EXISTS idx_planned_sessions_notion_page
    ON planning.planned_sessions (notion_page_id)
    WHERE notion_page_id IS NOT NULL;


CREATE TABLE IF NOT EXISTS planning.session_feedback (
    id          BIGSERIAL PRIMARY KEY,
    session_id  BIGINT      NOT NULL REFERENCES planning.planned_sessions (id) ON DELETE CASCADE,
    rpe         NUMERIC,                      -- 1..10, as the owner types it
    feel        TEXT,                         -- Garmin buckets: bad|flat|ok|good|great
    notes       TEXT,
    source      TEXT        NOT NULL DEFAULT 'notion',   -- notion | garmin | cli
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (session_id, source)
);

CREATE INDEX IF NOT EXISTS idx_session_feedback_session
    ON planning.session_feedback (session_id);


CREATE TABLE IF NOT EXISTS planning.plan_weeks (
    plan_id                  TEXT PRIMARY KEY,            -- ISO week, e.g. '2026-W49'
    notion_page_id           TEXT,
    notion_synced_at         TIMESTAMPTZ,
    approve_replan_last_seen BOOLEAN     NOT NULL DEFAULT FALSE,
    last_pulled_at           TIMESTAMPTZ,                 -- high-water mark for edited-since pulls
    created_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at               TIMESTAMPTZ NOT NULL DEFAULT now()
);


CREATE TABLE IF NOT EXISTS planning.replan_proposals (
    id          BIGSERIAL   PRIMARY KEY,
    plan_id     TEXT        NOT NULL,
    as_of       DATE        NOT NULL,
    proposal    JSONB       NOT NULL,                     -- the arrangement build_week produced
    summary     TEXT,                                     -- what the owner sees per row
    status      TEXT        NOT NULL DEFAULT 'awaiting',  -- awaiting | applied | discarded
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    resolved_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_replan_proposals_plan
    ON planning.replan_proposals (plan_id, status);

-- At most one proposal awaiting approval per week.
CREATE UNIQUE INDEX IF NOT EXISTS idx_replan_proposals_one_awaiting
    ON planning.replan_proposals (plan_id)
    WHERE status = 'awaiting';
