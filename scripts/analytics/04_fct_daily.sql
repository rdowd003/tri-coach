-- analytics.fct_daily
-- One row per day in the active history window. Joins fitness state (CTL/ATL/TSB),
-- wellness (HRV/sleep/RHR/readiness), most-recent weight, and that day's
-- activity totals. The main table for time-series plots.

DROP TABLE IF EXISTS analytics.fct_daily CASCADE;

CREATE TABLE analytics.fct_daily AS
WITH
-- Generate a continuous date series from the earliest of any data source to today
all_dates AS (
    SELECT MIN(d)::date AS first_date FROM (
        SELECT MIN(DATE(start_time_local))::timestamp AS d FROM raw.activities
        UNION ALL
        SELECT MIN(date)::timestamp                       FROM derived.fitness_balance
        UNION ALL
        SELECT MIN(date)::timestamp                       FROM raw.daily_wellness
        UNION ALL
        SELECT (CURRENT_DATE - INTERVAL '90 days')::timestamp
    ) AS u
),
date_range AS (
    SELECT generate_series(
        (SELECT first_date FROM all_dates),
        CURRENT_DATE,
        '1 day'::interval
    )::date AS the_date
),
-- Per-day activity rollups from fct_workouts (which we just built)
day_activity AS (
    SELECT
        activity_date AS the_date,
        COUNT(*)                                                AS activity_count,
        COALESCE(SUM(tss), 0)                                   AS tss_total,
        COALESCE(SUM(CASE WHEN sport = 'swim' THEN tss END), 0) AS tss_swim,
        COALESCE(SUM(CASE WHEN sport = 'bike' THEN tss END), 0) AS tss_bike,
        COALESCE(SUM(CASE WHEN sport = 'run'  THEN tss END), 0) AS tss_run,
        COALESCE(SUM(duration_sec) / 60.0, 0)                   AS duration_min_total,
        COALESCE(SUM(CASE WHEN sport = 'swim' THEN distance_m   END), 0) AS swim_distance_m,
        COALESCE(SUM(CASE WHEN sport = 'bike' THEN duration_sec END) / 60.0, 0) AS bike_duration_min,
        COALESCE(SUM(CASE WHEN sport = 'run'  THEN distance_m   END), 0) AS run_distance_m,
        AVG(rpe_1to10)                                          AS avg_rpe,
        COUNT(*) FILTER (WHERE match_status = 'matched')        AS matched_count,
        COUNT(*) FILTER (WHERE match_status = 'custom')         AS custom_count,
        COUNT(*) FILTER (WHERE match_status = 'untagged')       AS untagged_count
    FROM analytics.fct_workouts
    GROUP BY activity_date
),
-- Most recent weight on or before each day (LATERAL would also work; this is simpler)
day_weight AS (
    SELECT DISTINCT ON (dr.the_date)
        dr.the_date,
        w.weight_kg AS latest_weight_kg
    FROM date_range dr
    LEFT JOIN raw.weight_log w ON DATE(w.measured_at) <= dr.the_date
    ORDER BY dr.the_date, w.measured_at DESC
)
SELECT
    dr.the_date                            AS date,
    EXTRACT(DOW FROM dr.the_date)::INTEGER AS dow,
    TO_CHAR(dr.the_date, 'Day')            AS dow_name,
    EXTRACT(ISOYEAR FROM dr.the_date)::INTEGER AS iso_year,
    EXTRACT(WEEK   FROM dr.the_date)::INTEGER  AS iso_week,
    -- Fitness state
    fb.ctl,
    fb.atl,
    fb.tsb,
    fb.ctl_swim,
    fb.ctl_bike,
    fb.ctl_run,
    -- Wellness
    dw.resting_hr,
    dw.hrv_overnight_avg_ms,
    dw.hrv_status,
    dw.sleep_total_sec,
    dw.sleep_score,
    dw.training_readiness,
    dw.avg_stress,
    -- Activity rollups (zero, not null, when no activity)
    COALESCE(da.activity_count, 0)         AS activity_count,
    COALESCE(da.tss_total, 0)              AS tss_total,
    COALESCE(da.tss_swim, 0)               AS tss_swim,
    COALESCE(da.tss_bike, 0)               AS tss_bike,
    COALESCE(da.tss_run, 0)                AS tss_run,
    COALESCE(da.duration_min_total, 0)     AS duration_min_total,
    COALESCE(da.swim_distance_m, 0)        AS swim_distance_m,
    COALESCE(da.bike_duration_min, 0)      AS bike_duration_min,
    COALESCE(da.run_distance_m, 0)         AS run_distance_m,
    da.avg_rpe,
    COALESCE(da.matched_count, 0)          AS matched_count,
    COALESCE(da.custom_count, 0)           AS custom_count,
    COALESCE(da.untagged_count, 0)         AS untagged_count,
    -- Weight (most recent on or before this date)
    weight.latest_weight_kg
FROM date_range dr
LEFT JOIN derived.fitness_balance fb ON fb.date = dr.the_date
LEFT JOIN raw.daily_wellness       dw ON dw.date = dr.the_date
LEFT JOIN day_activity             da ON da.the_date = dr.the_date
LEFT JOIN day_weight               weight ON weight.the_date = dr.the_date;

CREATE INDEX idx_fct_daily_date ON analytics.fct_daily (date);

COMMENT ON TABLE analytics.fct_daily IS
    'One row per day. Joins fitness state, wellness, weight, and activity rollups. Main table for time-series plots.';
