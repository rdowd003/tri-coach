"""Analytics query helpers. Each function returns a pandas DataFrame ready to plot.

These are the entry points used by the dashboard notebook and any future
`tri report` command. Keeping them in one module means plots are reusable
without rebuilding the SQL each time.
"""

from datetime import date, timedelta
from typing import Optional

import pandas as pd

from tri.db import get_engine


def fitness_history(days: int = 365) -> pd.DataFrame:
    """CTL/ATL/TSB time series.

    Columns: date, ctl, atl, tsb, ctl_swim, ctl_bike, ctl_run.
    """
    engine = get_engine()
    cutoff = date.today() - timedelta(days=days)
    return pd.read_sql(
        """
        SELECT date, ctl, atl, tsb, ctl_swim, ctl_bike, ctl_run
        FROM analytics.fct_daily
        WHERE date >= %(cutoff)s
        ORDER BY date
        """,
        engine,
        params={"cutoff": cutoff},
        parse_dates=["date"],
    )


def weekly_tss_by_sport(weeks: int = 12) -> pd.DataFrame:
    """One row per (week_start, sport). Use pivot for stacked-bar plots.

    Columns: week_start, sport, tss_total, activity_count, tracked_pct.
    """
    engine = get_engine()
    cutoff = date.today() - timedelta(weeks=weeks)
    return pd.read_sql(
        """
        SELECT week_start, sport, tss_total, activity_count, tracked_pct
        FROM analytics.fct_weekly
        WHERE week_start >= %(cutoff)s
        ORDER BY week_start, sport
        """,
        engine,
        params={"cutoff": cutoff},
        parse_dates=["week_start"],
    )


def workout_log(
    start: date,
    end: date,
    sport: Optional[str] = None,
) -> pd.DataFrame:
    """Workout list for a date range. Optionally filter by sport.

    Columns: activity_date, sport, activity_name, duration_min, tss,
    match_status, planned_workout_id, planned_workout_name,
    tss_delta_vs_planned, feel_label, rpe_1to10, notes.
    """
    engine = get_engine()
    params: dict = {"start": start, "end": end}
    sport_clause = ""
    if sport:
        sport_clause = "AND sport = %(sport)s"
        params["sport"] = sport
    return pd.read_sql(
        f"""
        SELECT
            activity_date,
            sport,
            activity_name,
            ROUND((duration_sec / 60.0)::numeric, 1) AS duration_min,
            tss,
            match_status,
            planned_workout_id,
            planned_workout_name,
            tss_delta_vs_planned,
            feel_label,
            rpe_1to10,
            activity_notes AS notes
        FROM analytics.fct_workouts
        WHERE activity_date BETWEEN %(start)s AND %(end)s
          {sport_clause}
        ORDER BY activity_date, start_time_local
        """,
        engine,
        params=params,
        parse_dates=["activity_date"],
    )


def weight_history(days: int = 365) -> pd.DataFrame:
    """Daily weight series with the most-recent weight on or before each day.

    Columns: date, weight_kg, weight_lb. Days with no weight yet are dropped.
    """
    engine = get_engine()
    cutoff = date.today() - timedelta(days=days)
    df = pd.read_sql(
        """
        SELECT date, latest_weight_kg AS weight_kg
        FROM analytics.fct_daily
        WHERE date >= %(cutoff)s
          AND latest_weight_kg IS NOT NULL
        ORDER BY date
        """,
        engine,
        params={"cutoff": cutoff},
        parse_dates=["date"],
    )
    if not df.empty:
        df["weight_kg"] = df["weight_kg"].astype(float)
        df["weight_lb"] = df["weight_kg"] * 2.20462
    return df


def planned_vs_actual_summary(weeks: int = 12) -> pd.DataFrame:
    """How are you doing relative to the plan? Per-week summary.

    Columns: week_start, sport, activity_count, matched_count, custom_count,
    untagged_count, tracked_pct, planned_tss_matched, actual_tss_matched,
    tss_delta_pct_matched.
    """
    engine = get_engine()
    cutoff = date.today() - timedelta(weeks=weeks)
    return pd.read_sql(
        """
        SELECT
            week_start, sport,
            activity_count, matched_count, custom_count, untagged_count,
            tracked_pct,
            planned_tss_matched, actual_tss_matched, tss_delta_pct_matched
        FROM analytics.fct_weekly
        WHERE week_start >= %(cutoff)s
        ORDER BY week_start, sport
        """,
        engine,
        params={"cutoff": cutoff},
        parse_dates=["week_start"],
    )


def hrv_vs_load(days: int = 90) -> pd.DataFrame:
    """Overnight HRV against the previous day's TSS. For "what does my body tolerate" analysis.

    Columns: date, hrv_overnight_avg_ms, prev_day_tss, prev_day_ctl, tsb.
    """
    engine = get_engine()
    cutoff = date.today() - timedelta(days=days)
    return pd.read_sql(
        """
        SELECT
            d.date,
            d.hrv_overnight_avg_ms,
            prev.tss_total AS prev_day_tss,
            prev.ctl       AS prev_day_ctl,
            d.tsb
        FROM analytics.fct_daily d
        LEFT JOIN analytics.fct_daily prev ON prev.date = d.date - INTERVAL '1 day'
        WHERE d.date >= %(cutoff)s
          AND d.hrv_overnight_avg_ms IS NOT NULL
        ORDER BY d.date
        """,
        engine,
        params={"cutoff": cutoff},
        parse_dates=["date"],
    )


def sport_volume_trends(weeks: int = 12) -> pd.DataFrame:
    """Per-week per-sport volume (distance for swim/run, time for bike).

    Columns: week_start, sport, distance_km, duration_hr, activity_count.
    Distance is meters → km for swim/run, NULL for bike (use duration_hr instead).
    """
    engine = get_engine()
    cutoff = date.today() - timedelta(weeks=weeks)
    df = pd.read_sql(
        """
        SELECT
            week_start, sport,
            distance_m_total / 1000.0 AS distance_km,
            duration_min_total / 60.0 AS duration_hr,
            activity_count
        FROM analytics.fct_weekly
        WHERE week_start >= %(cutoff)s
          AND sport IN ('swim', 'bike', 'run')
        ORDER BY week_start, sport
        """,
        engine,
        params={"cutoff": cutoff},
        parse_dates=["week_start"],
    )
    return df
