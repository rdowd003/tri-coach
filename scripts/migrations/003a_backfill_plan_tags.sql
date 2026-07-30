-- One-time backfill: extract [plan:<id>] and [custom] tags from existing
-- activity_notes into the planned_workout_id column. Safe to re-run; only
-- updates rows where planned_workout_id is null and the notes contain a
-- parseable tag.
--
-- Run via: docker compose exec -T postgres psql -U tri -d tri_coach < scripts/migrations/003a_backfill_plan_tags.sql

-- Part 1: [plan:<id>] tags
UPDATE raw.activities
SET planned_workout_id = LOWER(matches[1])
FROM (
    SELECT activity_id, regexp_match(activity_notes, '\[plan:([a-z0-9_]+)\]', 'i') AS matches
    FROM raw.activities
    WHERE activity_notes IS NOT NULL
      AND planned_workout_id IS NULL
      AND activity_notes ~* '\[plan:[a-z0-9_]+\]'
) AS m
WHERE raw.activities.activity_id = m.activity_id
  AND m.matches IS NOT NULL;

-- Part 2: [custom] tags (only if no [plan:...] was found above)
UPDATE raw.activities
SET planned_workout_id = '__custom_workout__'
WHERE activity_notes IS NOT NULL
  AND planned_workout_id IS NULL
  AND activity_notes ~* '\[custom\]';
