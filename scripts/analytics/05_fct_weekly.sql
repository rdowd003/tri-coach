-- analytics.fct_weekly
-- One row per (iso_year, iso_week, sport). TSS totals, distance, time,
-- count, completion rate. Useful for "how am I doing over time" plots.

DROP TABLE IF EXISTS analytics.fct_weekly CASCADE;

CREATE TABLE analytics.fct_weekly AS
WITH week_sport AS (
    SELECT
        EXTRACT(ISOYEAR FROM activity_date)::INTEGER AS iso_year,
        EXTRACT(WEEK    FROM activity_date)::INTEGER AS iso_week,
        DATE_TRUNC('week', activity_date)::DATE       AS week_start,
        COALESCE(sport, 'unknown')                    AS sport,
        COUNT(*)                                      AS activity_count,
        COALESCE(SUM(tss), 0)                         AS tss_total,
        COALESCE(SUM(duration_sec) / 60.0, 0)         AS duration_min_total,
        COALESCE(SUM(distance_m), 0)                  AS distance_m_total,
        AVG(rpe_1to10)                                AS avg_rpe,
        COUNT(*) FILTER (WHERE match_status = 'matched')  AS matched_count,
        COUNT(*) FILTER (WHERE match_status = 'custom')   AS custom_count,
        COUNT(*) FILTER (WHERE match_status = 'untagged') AS untagged_count,
        -- Planned TSS for matched workouts only (lets you compare expected vs actual)
        COALESCE(SUM(planned_estimated_tss) FILTER (WHERE match_status = 'matched'), 0)
                                                      AS planned_tss_matched,
        COALESCE(SUM(tss) FILTER (WHERE match_status = 'matched'), 0)
                                                      AS actual_tss_matched
    FROM analytics.fct_workouts
    GROUP BY iso_year, iso_week, DATE_TRUNC('week', activity_date), sport
)
SELECT
    *,
    CASE
        WHEN activity_count = 0 THEN NULL
        ELSE (matched_count + custom_count)::float / activity_count
    END AS tracked_pct,
    CASE
        WHEN planned_tss_matched > 0
        THEN (actual_tss_matched - planned_tss_matched) / planned_tss_matched
        ELSE NULL
    END AS tss_delta_pct_matched
FROM week_sport;

CREATE INDEX idx_fct_weekly_week ON analytics.fct_weekly (iso_year, iso_week);
CREATE INDEX idx_fct_weekly_start ON analytics.fct_weekly (week_start);

COMMENT ON TABLE analytics.fct_weekly IS
    'One row per (week, sport). TSS totals, distance, time, match counts, planned-vs-actual TSS deltas for matched workouts.';
