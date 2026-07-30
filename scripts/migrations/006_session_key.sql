-- Phase 3 (§6) — stable session key for plan↔actual matching.
-- The [plan:...] tag now carries a session key ('<plan_id>-<day>-<sport>', or
-- '<plan_id>-<day>-strength') instead of the library workout id, so a logged activity links to
-- the *slot* rather than to the specific workout prescribed. That makes completion survive
-- deviating from the prescription or re-rendering the slot with a different workout, and it
-- fixes reconcile marking a done-but-different session as skipped.
--
-- Idempotent: safe to re-run. Column add is IF NOT EXISTS; backfill only fills NULLs.

ALTER TABLE planning.planned_sessions
    ADD COLUMN IF NOT EXISTS session_key TEXT;

-- Backfill existing rows to match session_key_for() in scheduler.py exactly:
--   lower('<plan_id>-<day>-<sport|strength>')
UPDATE planning.planned_sessions
SET session_key = lower(
        plan_id || '-' || day || '-' ||
        CASE WHEN is_strength THEN 'strength' ELSE sport END
    )
WHERE session_key IS NULL;

CREATE INDEX IF NOT EXISTS idx_planned_sessions_session_key
    ON planning.planned_sessions (session_key);
