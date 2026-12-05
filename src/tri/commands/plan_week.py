"""tri plan-week — generate a weekly training plan.

Three command variants:
  tri plan-this-week    — plan the current calendar week (Monday of this week)
  tri plan-next-week    — plan the upcoming calendar week (next Monday)
  tri plan-week         — legacy alias for plan-next-week; supports --start for any Monday

Optional flags (apply to all three variants):
  --test-week               Force a testing week, overriding the normal plan.
  --test-length-full        Use the full-length variant of tests (5K run, 60-min bike).
                            Only meaningful with --test-week; ignored otherwise (with a warning).
  --race-sim                Force a race-simulation week. Saturday gets the sprint-tri sim;
                            the rest of the week is built around it. Prompts if a sim was done
                            within the last 14 days.
"""

from datetime import date, datetime, timedelta
from pathlib import Path

import typer
import yaml
from sqlalchemy import text

from tri.db import db_session
from tri.library.loader import load_library
from tri.logging_setup import get_logger
from tri.planner.periodizer import plan_week as periodize_week
from tri.planner.scheduler import build_week, DAYS
from tri.planner.renderer import write_plan_to_disk
from tri.planner import plan_store

app = typer.Typer(no_args_is_help=True)
log = get_logger(__name__)


# Threshold for recency-warning prompts
TEST_RECENCY_THRESHOLD_DAYS = 30
RACE_SIM_RECENCY_THRESHOLD_DAYS = 14


def load_athlete_config() -> dict:
    project_root = Path(__file__).parent.parent.parent.parent
    config_path = project_root / "config" / "athlete.yaml"
    with open(config_path) as f:
        return yaml.safe_load(f)


def a_race_date_from(config: dict) -> date | None:
    """The A-race date from athlete.yaml, or None when none is set.

    None is a supported state, not an error: the periodizer plans open-ended base weeks when
    there's no race (and when the configured race is already past).
    """
    a_race = config.get("races", {}).get("a_race", {}) or {}
    raw = a_race.get("date")
    if not raw:
        return None
    return raw if isinstance(raw, date) else datetime.strptime(str(raw), "%Y-%m-%d").date()


def fetch_recent_volume_and_tsb() -> tuple[dict, float | None]:
    """Pull recent 28-day volume averages and current TSB from DB."""
    recent_volume = {"swim_m_per_week": 0.0, "bike_min_per_week": 0.0, "run_mi_per_week": 0.0}
    tsb = None
    try:
        with db_session() as sess:
            vol_row = sess.execute(text("""
                SELECT
                    COALESCE(SUM(CASE WHEN s.sport = 'swim' THEN a.distance_m END), 0) / 4 AS swim_m_per_week,
                    COALESCE(SUM(CASE WHEN s.sport = 'bike' THEN a.duration_sec END), 0) / 60.0 / 4 AS bike_min_per_week,
                    COALESCE(SUM(CASE WHEN s.sport = 'run' THEN a.distance_m END), 0) * 0.000621371 / 4 AS run_mi_per_week
                FROM raw.activities a
                LEFT JOIN derived.activity_sport s ON a.activity_id = s.activity_id
                WHERE a.start_time_local >= NOW() - INTERVAL '28 days'
            """)).fetchone()
            if vol_row:
                recent_volume = {
                    "swim_m_per_week": float(vol_row[0] or 0),
                    "bike_min_per_week": float(vol_row[1] or 0),
                    "run_mi_per_week": float(vol_row[2] or 0),
                }
            tsb_row = sess.execute(text("""
                SELECT tsb FROM derived.fitness_balance
                WHERE date = (SELECT MAX(date) FROM derived.fitness_balance)
            """)).fetchone()
            if tsb_row:
                tsb = float(tsb_row[0])
    except Exception as e:
        log.warning("Could not fetch DB metrics (%s); planning without recent volume", e)
    return recent_volume, tsb


def monday_of_this_week(today: date | None = None) -> date:
    """Return the Monday of the calendar week containing `today`."""
    today = today or date.today()
    return today - timedelta(days=today.weekday())


def monday_of_next_week(today: date | None = None) -> date:
    """Return the Monday of the next calendar week (always strictly future)."""
    today = today or date.today()
    days_ahead = (0 - today.weekday()) % 7
    if days_ahead == 0:
        days_ahead = 7
    return today + timedelta(days=days_ahead)


def _remaining_window(
    week_start: date, today: date | None = None
) -> tuple[date | None, list[str] | None]:
    """The sub-week still open for scheduling when planning mid-week.

    If `today` falls inside the target week *after* its Monday, return
    ``(today, [day names from today through Sunday])``. Otherwise — a future week, or
    today is the Monday itself — return ``(None, None)`` so the whole week is planned as
    before. This is what stops a Wednesday (re)plan from being built on the assumption
    that Monday's and Tuesday's sessions happened.
    """
    today = today or date.today()
    week_end = week_start + timedelta(days=6)
    if week_start < today <= week_end:
        return today, DAYS[today.weekday():]
    return None, None


def _most_recent_test_date(config: dict) -> date | None:
    """Return the most recent _last_tested date across CSS/FTP/run threshold, or None."""
    thresholds = config.get("thresholds", {}) or {}
    dates = []
    for key in ("css_last_tested", "ftp_last_tested", "threshold_run_last_tested"):
        v = thresholds.get(key)
        if v is None:
            continue
        if isinstance(v, date):
            dates.append(v)
        else:
            try:
                dates.append(datetime.strptime(str(v), "%Y-%m-%d").date())
            except ValueError:
                continue
    return max(dates) if dates else None


def _confirm_test_week_if_recent(config: dict, week_start: date) -> bool:
    """If any threshold was tested within TEST_RECENCY_THRESHOLD_DAYS, prompt to confirm.
    Returns True to proceed, False to abort."""
    most_recent = _most_recent_test_date(config)
    if most_recent is None:
        return True
    days_since = (week_start - most_recent).days
    if days_since >= TEST_RECENCY_THRESHOLD_DAYS:
        return True
    typer.echo(
        f"\n⚠️  Last threshold test was {days_since} days ago ({most_recent.isoformat()}). "
        f"Testing more often than every {TEST_RECENCY_THRESHOLD_DAYS} days is mostly noise."
    )
    return typer.confirm("Force a testing week anyway?", default=False)


def _confirm_race_sim_if_recent(week_start: date, output_path: Path) -> bool:
    """Best-effort recency check on race-sim weeks. Looks at the most recently written
    overview file marked with 'Race simulation week' within RACE_SIM_RECENCY_THRESHOLD_DAYS.
    If found, prompt; otherwise proceed."""
    if not output_path.exists():
        return True
    cutoff = week_start - timedelta(days=RACE_SIM_RECENCY_THRESHOLD_DAYS)
    recent_sim = None
    try:
        for f in sorted(output_path.glob("*-overview.md"), reverse=True):
            try:
                text_content = f.read_text()
            except OSError:
                continue
            if "Race simulation week" not in text_content:
                continue
            # Parse week date from filename like "2026-W30-overview.md" — best effort
            try:
                iso = f.stem.split("-overview")[0]
                yr, wk = iso.split("-W")
                # Monday of that ISO week
                week_date = date.fromisocalendar(int(yr), int(wk), 1)
            except (ValueError, IndexError):
                continue
            if week_date >= cutoff:
                recent_sim = week_date
                break
    except OSError:
        return True
    if recent_sim is None:
        return True
    days_since = (week_start - recent_sim).days
    typer.echo(
        f"\n⚠️  Last race-sim week was {days_since} days ago (week of {recent_sim.isoformat()}). "
        f"Doing sims more often than every {RACE_SIM_RECENCY_THRESHOLD_DAYS} days is hard on recovery."
    )
    return typer.confirm("Force another race-sim week anyway?", default=False)


def retire_stale_sessions(plan_id: str, plan, today: date | None = None, session=None) -> int:
    """Mark rows of `plan_id` that the new plan no longer contains as 'moved'. Returns the count.

    Re-planning a week that already has a plan UPSERTs by (plan_id, day_date, time_of_day,
    sport), so a session that moved day — or was dropped — leaves its old row behind at status
    'planned'. push_sessions then patches that row's calendar event instead of deleting it, and
    the week shows a session that isn't in the plan any more.

    Only rows that are safe to retire: still 'planned', never matched to an activity, and dated
    today or later. A completed, skipped or past row is history and is left alone. Rows with no
    session_key (pre-migration-006) can't be identified, so they're left alone too.
    """
    from tri.planner.scheduler import session_key_for

    today = today or date.today()
    # Keyed on the slot too: session_key is plan_id-day-sport, so a session moving between am
    # and pm shares a key with the row it vacated. Keyed on the name alone, that vacated row
    # survives holding the Notion page, and the push then links one page to two rows.
    current_keys = {(session_key_for(plan_id, s), s.time_of_day) for s in plan.sessions}
    stored = plan_store.load_plan(plan_id, session=session)

    stale = [
        row.id for row in stored
        if row.session_key
        and (row.session_key, row.time_of_day) not in current_keys
        and row.status == "planned"
        and row.actual_activity_id is None
        and row.day_date >= today
    ]
    if stale:
        plan_store.mark_moved(stale, session=session)
        log.info("Retired %d stale session(s) from %s", len(stale), plan_id)
    return len(stale)


def _maybe_push_calendar(plan_id: str, config: dict, update_past: bool = False) -> None:
    """Auto-push the just-saved plan to Google Calendar, if it's set up. Silent + non-interactive.

    Never blocks on a browser (allow_interactive=False) and never fails a plan run: if the
    calendar isn't configured or the google libs aren't installed, it quietly no-ops.
    """
    from tri.calendar import WORKOUT_CALENDAR_KEY
    from tri.calendar.calendars import load_calendar_ids, ensure_calendars

    if not load_calendar_ids():
        return  # not set up — nothing to do, no noise

    try:
        from tri.calendar.auth import get_calendar_service
        from tri.calendar.push import push_sessions

        sessions = plan_store.load_plan(plan_id)
        service = get_calendar_service(allow_interactive=False)
        ids = ensure_calendars(service)
        calendar_id = ids.get(WORKOUT_CALENDAR_KEY)
        project_root = Path(__file__).parent.parent.parent.parent
        lookup = dict(load_library(project_root / "library"))
        counts, updates = push_sessions(service, calendar_id, sessions, lookup, config,
                                        update_past=update_past)
        plan_store.update_calendar_event_ids(updates)
        msg = (f"  ✓ Calendar: {counts['created']} created, {counts['patched']} updated, "
               f"{counts['deleted']} deleted")
        if counts.get("skipped_past"):
            msg += f", {counts['skipped_past']} past-day skipped"
        typer.echo(msg)
    except Exception as e:
        log.warning("Calendar push skipped (%s)", e)


def _run_plan(
    week_start: date,
    output: str,
    no_db: bool,
    force_testing_week: bool = False,
    test_length_full: bool = False,
    force_race_sim: bool = False,
    no_calendar: bool = False,
    full_week: bool = False,
    command: str = "plan-week",
    off: list[str] | None = None,
    update_past: bool = False,
) -> None:
    """Generate a plan for the given Monday and write to disk."""
    if week_start.weekday() != 0:
        typer.echo(
            f"WARNING: {week_start} is a {week_start.strftime('%A')}, not a Monday. "
            f"Plans are normally Monday-anchored.",
            err=True,
        )

    # Validate flag combinations
    if test_length_full and not force_testing_week:
        typer.echo(
            "WARNING: --test-length-full has no effect without --test-week. Ignoring.",
            err=True,
        )
        test_length_full = False

    if force_testing_week and force_race_sim:
        typer.echo(
            "ERROR: --test-week and --race-sim are mutually exclusive. Pick one.",
            err=True,
        )
        raise typer.Exit(1)

    test_variant = "full" if test_length_full else "short"

    typer.echo(f"Planning week of {week_start} ({week_start.strftime('%A')})...")

    config = load_athlete_config()
    a_race_date = a_race_date_from(config)

    project_root = Path(__file__).parent.parent.parent.parent
    output_path = project_root / output if not Path(output).is_absolute() else Path(output)

    # Recency checks (these prompt the user)
    if force_testing_week:
        if not _confirm_test_week_if_recent(config, week_start):
            typer.echo("Aborted.")
            raise typer.Exit(0)
    if force_race_sim:
        if not _confirm_race_sim_if_recent(week_start, output_path):
            typer.echo("Aborted.")
            raise typer.Exit(0)

    if no_db:
        recent_volume, tsb = {"swim_m_per_week": 0.0, "bike_min_per_week": 0.0, "run_mi_per_week": 0.0}, None
    else:
        recent_volume, tsb = fetch_recent_volume_and_tsb()

    typer.echo(f"  Recent (28d avg): swim {recent_volume['swim_m_per_week']:.0f}m/wk, "
               f"bike {recent_volume['bike_min_per_week']:.0f}min/wk, "
               f"run {recent_volume['run_mi_per_week']:.1f}mi/wk")
    if tsb is not None:
        typer.echo(f"  Current TSB: {tsb:+.1f}")

    has_thresholds = (
        config.get("thresholds", {}).get("css_last_tested") is not None
        and config.get("thresholds", {}).get("ftp_last_tested") is not None
        and config.get("thresholds", {}).get("threshold_run_last_tested") is not None
    )

    library = load_library(project_root / "library")
    typer.echo(f"  Library: {len(library)} workouts")

    targets = periodize_week(
        today=week_start, a_race_date=a_race_date,
        has_thresholds=has_thresholds,
        volume_scale=config.get("volume_scale", 1.0),
        recent_tsb=tsb,
        force_testing_week=force_testing_week,
        test_variant=test_variant,
        force_race_sim=force_race_sim,
        recent_volume=recent_volume,
        # --no-db substitutes zeros; not having looked isn't evidence that nothing was trained,
        # so return mode stays off rather than declaring a restart week on no data.
        volume_known=not no_db,
    )
    if not targets.has_race:
        typer.echo("  No A-race ahead (unset or already past) — planning base-phase weeks")
    typer.echo(f"  Phase: {targets.phase} (week {targets.week_in_phase})")
    if targets.is_race_sim_week:
        typer.echo(f"  → Race-sim week (Saturday will be the sprint-tri simulation)")
    elif targets.is_testing_week:
        typer.echo(f"  → Testing week (variant: {targets.test_variant})")
    if targets.return_mode.active:
        typer.echo(f"  ⚠ Return to training — {targets.return_mode.reason}")
    typer.echo(f"  Target hours: {targets.total_hours}h  Quality: {targets.quality_session_count}  Bricks: {targets.brick_count}")

    recovery_day = (config.get("schedule", {}) or {}).get("recovery_day") or "friday"

    # Day-level availability. The tri-coach calendar is write-mostly: planning only reads back
    # [free] (lean in) and [blocked] (assign nothing) all-day tags; everything else is ignored.
    # --off DAY adds a free day from the terminal.
    free_days: set[str] = {d.lower() for d in (off or [])}
    blocked_days: set[str] = set()
    if not no_calendar:
        from tri.calendar.availability import calendar_day_flags
        flags = calendar_day_flags(week_start)
        if flags is not None:
            free_days |= flags.free
            blocked_days |= flags.blocked
            marks = []
            if flags.free:
                marks.append(f"free: {', '.join(sorted(flags.free))}")
            if flags.blocked:
                marks.append(f"blocked: {', '.join(sorted(flags.blocked))}")
            if marks:
                typer.echo(f"  Calendar days — {'; '.join(marks)}")

    # Restrict the plannable pool only when there's an actual constraint: drop blocked days, and
    # reserve the recovery day for rest unless it's been freed. No constraints → leave it to
    # build_week's default (yaml-only) behavior.
    available_days = None
    if blocked_days or free_days:
        available_days = [
            d for d in DAYS
            if d not in blocked_days and (d != recovery_day or d in free_days)
        ]

    # As-of correctness: planning the current week mid-week must not place (or budget volume
    # for) sessions on days already past. Restrict the day pool to today→Sunday and tell
    # build_week to schedule nothing before today. Volume for the dropped days is simply not
    # placed — the fill loop is day-gated, so fewer days means fewer sessions, not a crammed
    # back-half. Use --full-week to force a whole Monday–Sunday plan (e.g. a retro/full view).
    as_of = None
    if not full_week:
        as_of, remaining = _remaining_window(week_start)
        if remaining is not None:
            remaining_set = set(remaining)
            if available_days is None:
                available_days = [d for d in DAYS if d != recovery_day and d in remaining_set]
            else:
                available_days = [d for d in available_days if d in remaining_set]
            past = [d for d in DAYS if d not in remaining_set]
            typer.echo(
                f"  Mid-week plan: scheduling {remaining[0]}→sunday as-of "
                f"{as_of.isoformat()} ({', '.join(past)} already past, skipped)"
            )

    plan = build_week(
        today=week_start, targets=targets, library=list(library.values()),
        athlete_config=config, recent_volume=recent_volume,
        as_of=as_of,
        available_days=available_days,
        free_days=sorted(free_days),
    )

    # Sessions the scheduler wanted but couldn't place legally (rest day, hard blocks, blocked
    # days). Printed so a thin week is explained rather than just looking thin.
    for reason in plan.rejected_reasons:
        typer.echo(f"  · not scheduled — {reason}")

    files = write_plan_to_disk(plan, config, output_path)

    if not no_db:
        plan_id = plan_store.plan_id_for(plan.week_of)
        try:
            run_id = plan_store.log_run(
                command=command,
                plan_id=plan_id,
                as_of=as_of,
                params={
                    "full_week": full_week, "no_calendar": no_calendar,
                    "test_week": force_testing_week, "race_sim": force_race_sim,
                },
                sessions_written=len(plan.sessions),
                summary=f"{targets.phase} week; {len(plan.sessions)} sessions",
            )
            plan_store.save_plan(plan, created_by_run=run_id)
            typer.echo(f"  ✓ Saved plan {plan_id} to DB (run #{run_id})")
            plan_store.revive_planned(
                plan_id, [(s.day_date, s.time_of_day, s.sport) for s in plan.sessions]
            )
            retired = retire_stale_sessions(plan_id, plan)
            if retired:
                typer.echo(f"  ✓ Retired {retired} session(s) no longer in the plan")
            if not no_calendar:
                _maybe_push_calendar(plan_id, config, update_past=update_past)
        except Exception as e:
            log.warning("Could not save plan to DB (%s); markdown written, DB skipped", e)

    typer.echo(f"\n✓ Wrote {len(files)} files to {output_path}")
    try:
        typer.echo(f"  Overview: {files[0].relative_to(project_root)}")
        for f in files[1:]:
            typer.echo(f"  · {f.relative_to(project_root)}")
    except ValueError:
        typer.echo(f"  Overview: {files[0]}")
        for f in files[1:]:
            typer.echo(f"  · {f.name}")


def plan_this_week_cmd(
    output: str = typer.Option("data/plans", "--output", "-o", help="Output directory"),
    no_db: bool = typer.Option(False, "--no-db", help="Skip database lookups"),
    test_week: bool = typer.Option(False, "--test-week", help="Force a testing week"),
    test_length_full: bool = typer.Option(False, "--test-length-full", help="Use full-length tests (requires --test-week)"),
    race_sim: bool = typer.Option(False, "--race-sim", help="Force a race-simulation week"),
    no_calendar: bool = typer.Option(False, "--no-calendar", help="Don't push to Google Calendar"),
    update_past: bool = typer.Option(False, "--update-past", help="Also re-sync calendar events on days already past (default: leave past days untouched)"),
    full_week: bool = typer.Option(False, "--full-week", help="Plan the whole Mon–Sun week even if run mid-week (don't skip past days)"),
    off: list[str] = typer.Option(None, "--off", help="Day(s) you're taking off work — lean in, don't rest there. Repeatable, e.g. --off friday"),
) -> None:
    """Plan the current calendar week (Monday of this week through Sunday)."""
    _run_plan(
        monday_of_this_week(), output, no_db,
        command="plan-this-week",
        off=off,
        update_past=update_past,
        force_testing_week=test_week,
        test_length_full=test_length_full,
        force_race_sim=race_sim,
        no_calendar=no_calendar,
        full_week=full_week,
    )


#: How long plan-next-week waits for a running sync before giving up.
PLAN_LOCK_WAIT_SEC = 600


def plan_next_week_cmd(
    output: str = typer.Option("data/plans", "--output", "-o", help="Output directory"),
    no_db: bool = typer.Option(False, "--no-db", help="Skip database lookups"),
    test_week: bool = typer.Option(False, "--test-week", help="Force a testing week"),
    test_length_full: bool = typer.Option(False, "--test-length-full", help="Use full-length tests (requires --test-week)"),
    race_sim: bool = typer.Option(False, "--race-sim", help="Force a race-simulation week"),
    no_calendar: bool = typer.Option(False, "--no-calendar", help="Don't push to Google Calendar"),
    update_past: bool = typer.Option(False, "--update-past", help="Also re-sync calendar events on days already past (default: leave past days untouched)"),
    off: list[str] = typer.Option(None, "--off", help="Day(s) you're taking off work — lean in, don't rest there. Repeatable, e.g. --off friday"),
) -> None:
    """Plan the upcoming calendar week (next Monday through following Sunday).

    Holds the sync lock, waiting up to 10 minutes for it: a sync started by the Notion poll must
    not write next week's rows while this plans them.
    """
    from tri import runlock
    from tri.notify import notify

    try:
        with runlock.hold(wait_sec=PLAN_LOCK_WAIT_SEC):
            _run_plan(
                monday_of_next_week(), output, no_db,
                command="plan-next-week",
                off=off,
                update_past=update_past,
                force_testing_week=test_week,
                test_length_full=test_length_full,
                force_race_sim=race_sim,
                no_calendar=no_calendar,
            )
    except runlock.LockBusy:
        message = f"a sync held the lock for {PLAN_LOCK_WAIT_SEC // 60} minutes; next week not planned"
        typer.echo(f"tri plan-next-week: {message}")
        notify("tri plan-next-week failed", message)
        raise typer.Exit(runlock.EXIT_BUSY)



def plan_week_cmd(
    start: str = typer.Option(None, "--start", help="Week start date (Monday). Defaults to next Monday."),
    output: str = typer.Option("data/plans", "--output", "-o", help="Output directory"),
    no_db: bool = typer.Option(False, "--no-db", help="Skip database lookups"),
    test_week: bool = typer.Option(False, "--test-week", help="Force a testing week"),
    test_length_full: bool = typer.Option(False, "--test-length-full", help="Use full-length tests (requires --test-week)"),
    race_sim: bool = typer.Option(False, "--race-sim", help="Force a race-simulation week"),
    no_calendar: bool = typer.Option(False, "--no-calendar", help="Don't push to Google Calendar"),
    update_past: bool = typer.Option(False, "--update-past", help="Also re-sync calendar events on days already past (default: leave past days untouched)"),
    full_week: bool = typer.Option(False, "--full-week", help="Plan the whole Mon–Sun week even if run mid-week (don't skip past days)"),
    off: list[str] = typer.Option(None, "--off", help="Day(s) you're taking off work — lean in, don't rest there. Repeatable, e.g. --off friday"),
) -> None:
    """[legacy] Generate a weekly plan. Defaults to next Monday. Use --start to pick any Monday.

    Prefer `tri plan-this-week` or `tri plan-next-week` for clarity.
    """
    if start:
        week_start = datetime.strptime(start, "%Y-%m-%d").date()
    else:
        week_start = monday_of_next_week()
    _run_plan(
        week_start, output, no_db,
        command="plan-week",
        off=off,
        update_past=update_past,
        force_testing_week=test_week,
        test_length_full=test_length_full,
        force_race_sim=race_sim,
        no_calendar=no_calendar,
        full_week=full_week,
    )
