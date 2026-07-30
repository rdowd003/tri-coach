"""Rebuild analytics.* mart tables from raw + derived + library.

Run order matters:
  1. dim_thresholds_history    — loaded from athlete.yaml
  2. dim_workout_library       — loaded from library/*.yaml
  3. fct_workouts              — depends on dim_workout_library
  4. fct_daily                 — depends on fct_workouts
  5. fct_weekly                — depends on fct_workouts

All tables are dropped and recreated each rebuild. The mart is throwaway —
truth lives in raw.* and derived.*.
"""

from datetime import date, datetime
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import text

from tri.db import db_session
from tri.library.loader import load_library
from tri.logging_setup import get_logger

log = get_logger(__name__)


ANALYTICS_SQL_DIR = Path(__file__).parent.parent.parent.parent / "scripts" / "analytics"


def _load_athlete_config() -> dict:
    project_root = Path(__file__).parent.parent.parent.parent
    config_path = project_root / "config" / "athlete.yaml"
    with open(config_path) as f:
        return yaml.safe_load(f)


def _exec_sql_file(sess, path: Path) -> None:
    """Execute a .sql file as a single multi-statement script.

    Uses the underlying DBAPI cursor so that string literals containing
    semicolons (e.g. in COMMENT ON TABLE bodies) don't break the script.
    """
    sql = path.read_text()
    conn = sess.connection().connection  # raw DBAPI connection
    cursor = conn.cursor()
    try:
        cursor.execute(sql)
    finally:
        cursor.close()


def _load_thresholds(sess, config: dict) -> int:
    """Populate analytics.dim_thresholds_history with the current values from athlete.yaml.

    For now, a single row with effective_date = the earliest available _last_tested,
    or today if none. History rotation is deferred.
    """
    thresholds = config.get("thresholds", {}) or {}

    # Pick the earliest _last_tested date as the effective date; fall back to today
    last_tested_dates = []
    for key in ("css_last_tested", "ftp_last_tested", "threshold_run_last_tested"):
        v = thresholds.get(key)
        if v is None:
            continue
        if isinstance(v, date):
            last_tested_dates.append(v)
        else:
            try:
                last_tested_dates.append(datetime.strptime(str(v), "%Y-%m-%d").date())
            except (TypeError, ValueError):
                continue
    effective_date = min(last_tested_dates) if last_tested_dates else date.today()

    sess.execute(
        text("""
            INSERT INTO analytics.dim_thresholds_history (
                effective_date, ftp_w, css_pace_sec_per_100m,
                threshold_run_pace_sec_per_km, threshold_hr_bpm
            ) VALUES (
                :ed, :ftp, :css, :run, :hr
            )
        """),
        {
            "ed":  effective_date,
            "ftp": thresholds.get("ftp_w"),
            "css": thresholds.get("css_pace_sec_per_100m"),
            "run": thresholds.get("threshold_run_pace_sec_per_km"),
            "hr":  thresholds.get("threshold_hr_bpm"),
        },
    )
    return 1


def _load_library(sess) -> int:
    """Populate analytics.dim_workout_library from the YAML library."""
    project_root = Path(__file__).parent.parent.parent.parent
    library = load_library(project_root / "library")

    count = 0
    for workout_id, w in library.items():
        sess.execute(
            text("""
                INSERT INTO analytics.dim_workout_library (
                    workout_id, name, sport, focus, secondary_focus,
                    duration_min, estimated_tss, total_distance_m,
                    phase_fit, is_test, is_race_sim, test_variant, tags
                ) VALUES (
                    :id, :name, :sport, :focus, :secondary_focus,
                    :duration_min, :estimated_tss, :total_distance_m,
                    :phase_fit, :is_test, :is_race_sim, :test_variant, :tags
                )
            """),
            {
                "id": workout_id,
                "name": w.name,
                "sport": w.sport,
                "focus": w.focus,
                "secondary_focus": list(w.secondary_focus or []),
                "duration_min": w.duration_min,
                "estimated_tss": w.estimated_tss,
                "total_distance_m": w.total_distance_m,
                "phase_fit": list(w.phase_fit or []),
                "is_test": bool(w.is_test or w.focus == "test"),
                "is_race_sim": bool(getattr(w, "is_race_sim", False)),
                "test_variant": getattr(w, "test_variant", None),
                "tags": list(w.tags or []),
            },
        )
        count += 1
    return count


def rebuild_all() -> dict[str, int]:
    """Drop and rebuild all analytics tables.

    Returns a dict of {table_name: row_count} for each table.
    """
    if not ANALYTICS_SQL_DIR.exists():
        raise FileNotFoundError(f"Analytics SQL directory not found: {ANALYTICS_SQL_DIR}")

    sql_files = sorted(ANALYTICS_SQL_DIR.glob("*.sql"))
    if not sql_files:
        raise FileNotFoundError(f"No SQL files in {ANALYTICS_SQL_DIR}")

    counts: dict[str, int] = {}

    with db_session() as sess:
        config = _load_athlete_config()

        # 01: thresholds — create table, then load
        _exec_sql_file(sess, ANALYTICS_SQL_DIR / "01_dim_thresholds_history.sql")
        n = _load_thresholds(sess, config)
        counts["dim_thresholds_history"] = n
        log.info("dim_thresholds_history: %d rows", n)

        # 02: library — create table, then load
        _exec_sql_file(sess, ANALYTICS_SQL_DIR / "02_dim_workout_library.sql")
        n = _load_library(sess)
        counts["dim_workout_library"] = n
        log.info("dim_workout_library: %d rows", n)

        # 03-05: pure-SQL builds (CREATE TABLE AS SELECT)
        for sql_file in sql_files:
            if sql_file.name in ("01_dim_thresholds_history.sql", "02_dim_workout_library.sql"):
                continue
            _exec_sql_file(sess, sql_file)
            # Get row count
            table_name = sql_file.stem.split("_", 1)[1]  # "03_fct_workouts" → "fct_workouts"
            row_count = sess.execute(
                text(f"SELECT COUNT(*) FROM analytics.{table_name}")
            ).scalar() or 0
            counts[table_name] = int(row_count)
            log.info("%s: %d rows", table_name, row_count)

    return counts
