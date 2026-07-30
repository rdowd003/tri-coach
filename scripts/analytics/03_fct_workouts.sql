-- analytics.fct_workouts
-- One row per completed activity. Wide, denormalized for analytics. Joins
-- raw.activities + derived.activity_sport + derived.activity_tss + the planned
-- workout (if tagged via [plan:<id>] or [custom]).

DROP TABLE IF EXISTS analytics.fct_workouts CASCADE;

CREATE TABLE analytics.fct_workouts AS
WITH base AS (
    SELECT
        a.activity_id,
        a.activity_name,
        a.activity_type,
        DATE(a.start_time_local)            AS activity_date,
        a.start_time_local,
        a.duration_sec,
        a.moving_duration_sec,
        a.distance_m,
        a.avg_hr,
        a.max_hr,
        a.avg_power_w,
        a.normalized_power_w,
        a.calories,
        a.elevation_gain_m,
        a.training_load                     AS garmin_training_load,
        a.training_effect                   AS garmin_training_effect,
        a.activity_notes,
        a.feel_label,
        a.rpe_1to10,
        a.planned_workout_id,
        s.sport,
        s.subtype,
        t.tss,
        t.method                            AS tss_method
    FROM raw.activities a
    LEFT JOIN derived.activity_sport s ON a.activity_id = s.activity_id
    LEFT JOIN derived.activity_tss   t ON a.activity_id = t.activity_id
)
SELECT
    b.*,
    -- Match status against the workout library
    CASE
        WHEN b.planned_workout_id IS NULL                      THEN 'untagged'
        WHEN b.planned_workout_id = '__custom_workout__'       THEN 'custom'
        WHEN lib.workout_id IS NOT NULL                        THEN 'matched'
        ELSE 'unmatched'
    END AS match_status,
    -- Planned-workout context (NULL when not matched)
    lib.name             AS planned_workout_name,
    lib.focus            AS planned_focus,
    lib.duration_min     AS planned_duration_min,
    lib.estimated_tss    AS planned_estimated_tss,
    -- Delta: actual vs planned (NULL when not matched)
    CASE WHEN lib.estimated_tss IS NOT NULL AND b.tss IS NOT NULL
         THEN b.tss - lib.estimated_tss END                    AS tss_delta_vs_planned,
    CASE WHEN lib.duration_min IS NOT NULL AND b.duration_sec IS NOT NULL
         THEN (b.duration_sec / 60.0) - lib.duration_min END   AS duration_delta_vs_planned_min,
    -- Time-of-day buckets for analysis
    EXTRACT(HOUR FROM b.start_time_local)::INTEGER             AS start_hour,
    EXTRACT(DOW  FROM b.start_time_local)::INTEGER             AS start_dow,  -- 0=Sun, 6=Sat
    TO_CHAR(b.start_time_local, 'Day')                         AS start_dow_name
FROM base b
LEFT JOIN analytics.dim_workout_library lib
       ON b.planned_workout_id = lib.workout_id;

CREATE INDEX idx_fct_workouts_date ON analytics.fct_workouts (activity_date);
CREATE INDEX idx_fct_workouts_sport ON analytics.fct_workouts (sport);
CREATE INDEX idx_fct_workouts_match ON analytics.fct_workouts (match_status);

COMMENT ON TABLE analytics.fct_workouts IS
    'One row per completed activity. Joins raw + derived + planned-workout context. Denormalized for analytics. Rebuilt on each `tri analytics rebuild`.';
