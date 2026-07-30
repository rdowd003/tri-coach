"""tri replan — re-fit the remaining days of the current week around what's done + schedule changes.

Replan is build_week run over a *constrained remaining window* (one scheduling brain, not a fork):
reconcile what's done -> lock it -> recompute the open window/budget -> re-run the scheduler from
as_of -> diff -> confirm -> persist + re-render + re-sync calendar.

  tri replan [--as-of DATE] [--missed SPORT|ID ...] [--free DAY ...] [--busy DAY[:am|pm] ...]
             [--yes] [--no-calendar] [--output data/plans]
"""

from __future__ import annotations

import dataclasses
from datetime import date, datetime
from pathlib import Path

import typer

from tri.commands.plan_week import (
    _maybe_push_calendar,
    fetch_recent_volume_and_tsb,
    load_athlete_config,
    monday_of_this_week,
)
from tri.library.loader import load_library
from tri.logging_setup import get_logger
from tri.planner import plan_store
from tri.planner.periodizer import WeeklyTargets, plan_week as periodize_week
from tri.planner.plan_store import StoredSession
from tri.planner.renderer import write_plan_to_disk
from tri.planner.scheduler import DAYS, PlannedSession, WeekPlan, build_week

app = typer.Typer(no_args_is_help=True)
log = get_logger(__name__)

# Focuses that count as a "quality" session, for netting remaining quality_session_count.
_QUALITY_FOCUSES = {"threshold", "vo2", "tempo", "speed", "power", "test", "race_prep"}


def _a_race_date(config: dict) -> date:
    a_race = config.get("races", {}).get("a_race", {})
    raw = a_race.get("date")
    if not raw:
        typer.echo("ERROR: No A-race defined in athlete.yaml", err=True)
        raise typer.Exit(1)
    return raw if isinstance(raw, date) else datetime.strptime(raw, "%Y-%m-%d").date()


def _has_thresholds(config: dict) -> bool:
    t = config.get("thresholds", {})
    return all(
        t.get(k) is not None
        for k in ("css_last_tested", "ftp_last_tested", "threshold_run_last_tested")
    )


def _reconstruct(s: StoredSession, lookup: dict) -> PlannedSession:
    """StoredSession (DB row) -> PlannedSession (in-memory), resolving the library workout."""
    return PlannedSession(
        day=s.day, day_date=s.day_date, time_of_day=s.time_of_day, sport=s.sport,
        workout=lookup.get(s.workout_id) if s.workout_id else None,
        is_strength=s.is_strength, strength_class=s.strength_class,
        is_test=s.is_test, is_race_sim=s.is_race_sim, note=s.note, is_rest=s.is_rest,
    )


def available_days_from(config: dict, free: list[str], busy: list[str]) -> list[str]:
    """Day-granularity availability: all days open by default; rest day reserved unless freed;
    --busy removes a day (slot suffix accepted but blocks the whole day in v1, pre calendar-read).
    """
    sched = config.get("schedule", {}) or {}
    rest_day = sched.get("recovery_day") or "friday"
    free_set = {f.lower() for f in free}
    busy_days = {b.split(":")[0].lower() for b in busy}
    out = []
    for d in DAYS:
        if d in busy_days:
            continue
        if d == rest_day and d not in free_set:
            continue
        out.append(d)
    return out


def remaining_targets(full: WeeklyTargets, locked: list[PlannedSession]) -> WeeklyTargets:
    """Net completed quality/brick out of the week's targets. Per-sport volume is handled by
    build_week's budget math (locked durations are seeded), so sport_hours is left whole."""
    done_quality = sum(
        1 for s in locked if s.workout and s.workout.focus in _QUALITY_FOCUSES
    )
    done_brick = sum(1 for s in locked if s.sport == "brick" or s.time_of_day == "am_brick")
    return dataclasses.replace(
        full,
        quality_session_count=max(0, full.quality_session_count - done_quality),
        brick_count=max(0, full.brick_count - done_brick),
    )


def _wid(s) -> str | None:
    if isinstance(s, StoredSession):
        return s.workout_id
    return s.workout.id if getattr(s, "workout", None) else None


def diff_plans(old: list[StoredSession], new: list[PlannedSession], as_of: date) -> dict:
    """Compare the remaining window (day_date >= as_of), keyed by (day, sport)."""
    old_map = {(s.day, s.sport): s for s in old if s.day_date >= as_of and not s.is_rest}
    new_map = {(s.day, s.sport): s for s in new if s.day_date >= as_of and not s.is_rest}

    added = [new_map[k] for k in new_map if k not in old_map]
    dropped = [old_map[k] for k in old_map if k not in new_map]
    unchanged = [new_map[k] for k in new_map if k in old_map and _wid(new_map[k]) == _wid(old_map[k])]
    changed = [(old_map[k], new_map[k]) for k in new_map
               if k in old_map and _wid(new_map[k]) != _wid(old_map[k])]

    # A workout id that left one day and reappeared on another = a move.
    dropped_ids = {_wid(s): s for s in dropped if _wid(s)}
    moved = [(dropped_ids[_wid(a)], a) for a in added if _wid(a) in dropped_ids]
    moved_ids = {_wid(a) for _, a in moved}
    added = [a for a in added if _wid(a) not in moved_ids]
    dropped = [d for d in dropped if _wid(d) not in moved_ids]

    return {"moved": moved, "added": added, "dropped": dropped,
            "changed": changed, "unchanged": unchanged}


def _label(s) -> str:
    wid = _wid(s) or (s.strength_class if s.is_strength else None) or s.sport
    return f"{s.day} {s.sport}:{wid}"


def _print_diff(d: dict) -> None:
    if not any(d[k] for k in ("moved", "added", "dropped", "changed")):
        typer.echo("  No changes — remaining plan already optimal.")
        return
    for old, new in d["moved"]:
        typer.echo(f"  moved      {_wid(old)}: {old.day} → {new.day}")
    for old, new in d["changed"]:
        typer.echo(f"  changed    {old.day} {old.sport}: {_wid(old)} → {_wid(new)}")
    for s in d["added"]:
        typer.echo(f"  added      {_label(s)}")
    for s in d["dropped"]:
        typer.echo(f"  dropped    {_label(s)}")
    typer.echo(f"  unchanged  {len(d['unchanged'])} session(s)")


@app.command()
def replan_cmd(
    as_of: str = typer.Option(None, "--as-of", help="First day still open to replanning; default today"),
    missed: list[str] = typer.Option(None, "--missed", help="Force a session missed (sport or workout id)"),
    free: list[str] = typer.Option(None, "--free", help="Mark a day newly available, e.g. friday"),
    busy: list[str] = typer.Option(None, "--busy", help="Mark a day/slot newly blocked, e.g. monday or monday:pm"),
    yes: bool = typer.Option(False, "--yes", help="Skip the confirmation prompt"),
    no_calendar: bool = typer.Option(False, "--no-calendar", help="Don't push changes to Google Calendar"),
    update_past: bool = typer.Option(False, "--update-past", help="Also re-sync calendar events on days already past (default: leave past days untouched)"),
    output: str = typer.Option("data/plans", "--output", "-o", help="Output directory"),
) -> None:
    """Re-fit the remaining days of this week around what's done and any schedule changes."""
    as_of_date = datetime.strptime(as_of, "%Y-%m-%d").date() if as_of else date.today()
    missed = [m.lower() for m in (missed or [])]
    free = free or []
    busy = busy or []

    monday = monday_of_this_week(as_of_date)
    plan_id = plan_store.plan_id_for(monday)

    stored = plan_store.load_plan(plan_id)
    if not stored:
        # If no plan for this week (e.g. running on Sunday after planning next week),
        # check next week automatically before erroring.
        from tri.commands.plan_week import monday_of_next_week
        next_monday = monday_of_next_week(as_of_date)
        next_plan_id = plan_store.plan_id_for(next_monday)
        next_stored = plan_store.load_plan(next_plan_id)
        if next_stored:
            typer.echo(f"No plan for {plan_id} — found {next_plan_id}, replanning that week.")
            monday = next_monday
            plan_id = next_plan_id
            stored = next_stored
        else:
            typer.echo(f"No stored plan for {plan_id}. Run `tri plan-next-week` first.", err=True)
            raise typer.Exit(1)

    # Reconcile what's actually been done, then reload.
    plan_store.reconcile_status(plan_id, as_of_date)
    stored = plan_store.load_plan(plan_id)

    config = load_athlete_config()
    project_root = Path(__file__).parent.parent.parent.parent
    library = load_library(project_root / "library")
    lookup = dict(library)

    # Lock completed sessions (minus any the user force-flagged --missed). These are seeded into
    # the rebuild, never moved, and their volume is subtracted from the remaining budget.
    def _is_missed(s: StoredSession) -> bool:
        return s.sport in missed or (s.workout_id and s.workout_id in missed)

    locked = [_reconstruct(s, lookup) for s in stored
              if s.status == "completed" and not _is_missed(s)]

    free_days = {f.lower() for f in free}
    available = available_days_from(config, free, busy)

    # Layer in the tri-coach calendar's [free]/[blocked] day tags; CLI --free still wins over a
    # calendar block. [free] days join the pool and lean-in set; [blocked] days drop out.
    from tri.calendar.availability import calendar_day_flags
    flags = calendar_day_flags(monday)
    if flags is not None:
        free_days |= flags.free
        available = [d for d in available if d not in flags.blocked or d in free_days]
        for d in flags.free:
            if d not in available:
                available.append(d)
        marks = []
        if flags.free:
            marks.append(f"free: {', '.join(sorted(flags.free))}")
        if flags.blocked:
            marks.append(f"blocked: {', '.join(sorted(flags.blocked))}")
        if marks:
            typer.echo(f"  Calendar days — {'; '.join(marks)}")

    # Same periodizer numbers as the original plan, then net out what's done.
    full_targets = periodize_week(
        today=monday, a_race_date=_a_race_date(config),
        has_thresholds=_has_thresholds(config),
        volume_scale=config.get("volume_scale", 1.0),
    )
    targets = remaining_targets(full_targets, locked)

    recent_volume, _ = fetch_recent_volume_and_tsb()

    new_plan: WeekPlan = build_week(
        today=monday, targets=targets, library=list(library.values()),
        athlete_config=config, recent_volume=recent_volume,
        as_of=as_of_date, locked_sessions=locked, available_days=available,
        free_days=sorted(free_days),
    )

    typer.echo(f"Replan {plan_id} as of {as_of_date} ({as_of_date.strftime('%A')}):")
    d = diff_plans(stored, new_plan.sessions, as_of_date)
    _print_diff(d)

    if not (yes or d["moved"] or d["added"] or d["dropped"] or d["changed"]):
        return  # nothing changed; no prompt needed
    if not yes and not typer.confirm("\nApply this replan?", default=True):
        typer.echo("Aborted.")
        raise typer.Exit(0)

    # Persist: UPSERT the new plan (preserves tracking cols), flag relocated old rows as 'moved'.
    run_id = plan_store.log_run(
        command="replan", plan_id=plan_id, as_of=as_of_date,
        params={"no_calendar": no_calendar},
        sessions_written=len(new_plan.sessions),
        summary=f"replan as of {as_of_date}; "
                f"{len(d['added'])} added, {len(d['moved'])} moved, {len(d['dropped'])} dropped",
    )
    plan_store.save_plan(new_plan, created_by_run=run_id)
    moved_old_ids = [old.id for old, _ in d["moved"]] + [s.id for s in d["dropped"]]
    plan_store.mark_moved(moved_old_ids)

    output_path = project_root / output if not Path(output).is_absolute() else Path(output)
    files = write_plan_to_disk(new_plan, config, output_path)
    typer.echo(f"✓ Re-rendered {len(files)} files to {output_path}")

    if not no_calendar:
        _maybe_push_calendar(plan_id, config, update_past=update_past)