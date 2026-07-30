"""Aggregate TSS into daily load, then weekly summaries and CTL/ATL/TSB.

CTL (Chronic Training Load): 42-day exponentially weighted moving average of daily TSS.
    Represents fitness. Slow to build, slow to lose.

ATL (Acute Training Load): 7-day exponentially weighted moving average of daily TSS.
    Represents fatigue. Builds quickly, drops quickly.

TSB (Training Stress Balance): CTL - ATL.
    Positive = fresh/recovered. Negative = fatigued. Race day target: 0 to +20.
"""

from datetime import date, timedelta

import pandas as pd
from sqlalchemy import text

from tri.db import db_session, get_engine
from tri.logging_setup import get_logger

log = get_logger(__name__)

CTL_TIME_CONSTANT = 42  # days
ATL_TIME_CONSTANT = 7   # days


def rebuild_daily_load() -> int:
    """Aggregate activity TSS into daily totals (overall and per sport).

    Idempotent: truncates and rebuilds derived.daily_load. Cheap operation.
    """
    log.info("Rebuilding daily_load")
    with db_session() as sess:
        # Truncate then rebuild — daily totals are 100% derivable from activities
        sess.execute(text("TRUNCATE derived.daily_load"))
        sess.execute(text("""
            INSERT INTO derived.daily_load (
                date, tss_total,
                tss_swim, tss_bike, tss_run, tss_strength, tss_other,
                duration_total_sec, activity_count
            )
            SELECT
                DATE(a.start_time_local) AS date,
                COALESCE(SUM(t.tss), 0) AS tss_total,
                COALESCE(SUM(CASE WHEN s.sport = 'swim' THEN t.tss ELSE 0 END), 0) AS tss_swim,
                COALESCE(SUM(CASE WHEN s.sport = 'bike' THEN t.tss ELSE 0 END), 0) AS tss_bike,
                COALESCE(SUM(CASE WHEN s.sport = 'run' THEN t.tss ELSE 0 END), 0) AS tss_run,
                COALESCE(SUM(CASE WHEN s.sport = 'strength' THEN t.tss ELSE 0 END), 0) AS tss_strength,
                COALESCE(SUM(CASE WHEN s.sport NOT IN ('swim','bike','run','strength') THEN t.tss ELSE 0 END), 0) AS tss_other,
                COALESCE(SUM(a.duration_sec), 0)::INTEGER AS duration_total_sec,
                COUNT(*) AS activity_count
            FROM raw.activities a
            LEFT JOIN derived.activity_sport s ON a.activity_id = s.activity_id
            LEFT JOIN derived.activity_tss t ON a.activity_id = t.activity_id
            GROUP BY DATE(a.start_time_local)
        """))
        count = sess.execute(text("SELECT COUNT(*) FROM derived.daily_load")).scalar()
    log.info("daily_load: %d days", count)
    return count


def rebuild_fitness_balance() -> int:
    """Compute CTL/ATL/TSB for every day from first activity through today.

    EWMA formula: today = yesterday + (today_tss - yesterday) / time_constant
    """
    log.info("Rebuilding fitness_balance (CTL/ATL/TSB)")
    engine = get_engine()

    # Pull daily totals
    daily = pd.read_sql(
        "SELECT date, tss_total, tss_swim, tss_bike, tss_run FROM derived.daily_load ORDER BY date",
        engine,
        parse_dates=["date"],
    )

    if daily.empty:
        log.warning("No daily_load data; skipping fitness_balance")
        return 0

    # Fill date gaps so the EWMA decays on rest days
    full_range = pd.date_range(daily["date"].min(), date.today())
    daily = daily.set_index("date").reindex(full_range, fill_value=0).rename_axis("date").reset_index()

    # EWMA via the recursive formula
    def ewma(series: pd.Series, time_constant: int) -> pd.Series:
        alpha = 1 / time_constant
        result = []
        prev = 0.0
        for x in series:
            prev = prev + alpha * (x - prev)
            result.append(prev)
        return pd.Series(result, index=series.index)

    daily["ctl"] = ewma(daily["tss_total"], CTL_TIME_CONSTANT)
    daily["atl"] = ewma(daily["tss_total"], ATL_TIME_CONSTANT)
    daily["tsb"] = daily["ctl"] - daily["atl"]
    daily["ctl_swim"] = ewma(daily["tss_swim"], CTL_TIME_CONSTANT)
    daily["ctl_bike"] = ewma(daily["tss_bike"], CTL_TIME_CONSTANT)
    daily["ctl_run"] = ewma(daily["tss_run"], CTL_TIME_CONSTANT)

    # Write back
    output = daily[["date", "ctl", "atl", "tsb", "ctl_swim", "ctl_bike", "ctl_run"]].copy()
    output["date"] = output["date"].dt.date

    with db_session() as sess:
        sess.execute(text("TRUNCATE derived.fitness_balance"))
        for _, row in output.iterrows():
            sess.execute(
                text("""
                    INSERT INTO derived.fitness_balance
                    (date, ctl, atl, tsb, ctl_swim, ctl_bike, ctl_run)
                    VALUES (:date, :ctl, :atl, :tsb, :ctl_swim, :ctl_bike, :ctl_run)
                """),
                row.to_dict(),
            )

    log.info("fitness_balance: %d days", len(output))
    return len(output)


def rebuild_weekly_summary() -> int:
    """Aggregate daily_load into ISO weeks."""
    log.info("Rebuilding weekly_summary")
    with db_session() as sess:
        sess.execute(text("TRUNCATE derived.weekly_summary"))
        sess.execute(text("""
            INSERT INTO derived.weekly_summary (
                iso_year, iso_week, week_start,
                tss_total, tss_swim, tss_bike, tss_run, tss_strength,
                duration_total_sec, activity_count
            )
            SELECT
                EXTRACT(ISOYEAR FROM date)::INT AS iso_year,
                EXTRACT(WEEK FROM date)::INT AS iso_week,
                DATE_TRUNC('week', date)::DATE AS week_start,
                SUM(tss_total),
                SUM(tss_swim),
                SUM(tss_bike),
                SUM(tss_run),
                SUM(tss_strength),
                SUM(duration_total_sec)::INT,
                SUM(activity_count)::INT
            FROM derived.daily_load
            GROUP BY iso_year, iso_week, week_start
        """))
        # Also fill in per-sport distance/duration breakdowns from raw.activities
        sess.execute(text("""
            UPDATE derived.weekly_summary ws SET
                swim_distance_m = sub.swim_dist,
                bike_duration_sec = sub.bike_dur,
                run_distance_m = sub.run_dist
            FROM (
                SELECT
                    EXTRACT(ISOYEAR FROM DATE(a.start_time_local))::INT AS iso_year,
                    EXTRACT(WEEK FROM DATE(a.start_time_local))::INT AS iso_week,
                    SUM(CASE WHEN s.sport='swim' THEN a.distance_m ELSE 0 END) AS swim_dist,
                    SUM(CASE WHEN s.sport='bike' THEN a.duration_sec ELSE 0 END)::INT AS bike_dur,
                    SUM(CASE WHEN s.sport='run' THEN a.distance_m ELSE 0 END) AS run_dist
                FROM raw.activities a
                LEFT JOIN derived.activity_sport s ON a.activity_id = s.activity_id
                GROUP BY iso_year, iso_week
            ) sub
            WHERE ws.iso_year = sub.iso_year AND ws.iso_week = sub.iso_week
        """))
        count = sess.execute(text("SELECT COUNT(*) FROM derived.weekly_summary")).scalar()
    log.info("weekly_summary: %d weeks", count)
    return count


def rebuild_all() -> dict[str, int]:
    """Rebuild every derived table in the right order. Run after any ingest."""
    counts = {}
    counts["daily_load"] = rebuild_daily_load()
    counts["fitness_balance"] = rebuild_fitness_balance()
    counts["weekly_summary"] = rebuild_weekly_summary()
    return counts


def current_status(as_of: date | None = None) -> dict:
    """Return a snapshot dict of where you are right now: CTL/ATL/TSB + recent weeks."""
    as_of = as_of or date.today()
    engine = get_engine()
    fb = pd.read_sql(
        f"SELECT * FROM derived.fitness_balance WHERE date <= '{as_of}' ORDER BY date DESC LIMIT 1",
        engine,
    )
    weekly = pd.read_sql(
        "SELECT * FROM derived.weekly_summary ORDER BY week_start DESC LIMIT 4",
        engine,
    )
    return {
        "as_of": as_of.isoformat(),
        "current": fb.iloc[0].to_dict() if not fb.empty else {},
        "recent_weeks": weekly.to_dict(orient="records"),
    }
