"""tri calendar — Google Calendar setup + push.

  tri calendar setup            OAuth + create the two app-owned calendars + store IDs (run once)
  tri calendar push [--week]    export planned_sessions -> workout-calendar events (idempotent)

See notes/GOOGLE-CALENDAR-SETUP.md for the one-time Google Cloud console steps.
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import typer

from tri.calendar import WORKOUT_CALENDAR_KEY
from tri.calendar.auth import CalendarAuthError, get_calendar_service
from tri.calendar.calendars import ensure_calendars, load_calendar_ids
from tri.calendar.push import push_sessions
from tri.commands.plan_week import load_athlete_config, monday_of_this_week
from tri.library.loader import load_library
from tri.logging_setup import get_logger
from tri.planner import plan_store

app = typer.Typer(no_args_is_help=True)
log = get_logger(__name__)


def _plan_id_from_week(week: str | None) -> str:
    """Resolve a plan_id from --week ('2026-W23' or a YYYY-MM-DD) or the current week."""
    if not week:
        return plan_store.plan_id_for(monday_of_this_week())
    if "-W" in week.upper():
        return week.upper()
    try:
        d = datetime.strptime(week, "%Y-%m-%d").date()
    except ValueError:
        raise typer.BadParameter("--week must be like '2026-W23' or a date 'YYYY-MM-DD'")
    return plan_store.plan_id_for(d)


def _library_lookup() -> dict:
    project_root = Path(__file__).parent.parent.parent.parent
    return dict(load_library(project_root / "library"))


@app.command("setup")
def setup_cmd() -> None:
    """One-time: authorize via browser and create the workout + availability calendars."""
    try:
        service = get_calendar_service(allow_interactive=True)
        ids = ensure_calendars(service)
    except CalendarAuthError as e:
        typer.echo(f"ERROR: {e}", err=True)
        raise typer.Exit(1)
    typer.echo("✓ Calendars ready:")
    for key, cid in ids.items():
        typer.echo(f"  {key}: {cid}")
    typer.echo("\nShare these to your phone's Google account (workout: read-only, availability: edit).")


@app.command("push")
def push_cmd(
    week: str = typer.Option(None, "--week", help="ISO week '2026-W23' or a date; default this week"),
    update_past: bool = typer.Option(False, "--update-past", help="Also re-sync events on days already past (default: leave past days untouched)"),
) -> None:
    """Push this week's planned sessions to the workout calendar (create/patch/delete)."""
    plan_id = _plan_id_from_week(week)

    sessions = plan_store.load_plan(plan_id)
    if not sessions:
        typer.echo(f"No stored plan for {plan_id}. Run `tri plan-this-week` first.", err=True)
        raise typer.Exit(1)

    ids = load_calendar_ids()
    try:
        service = get_calendar_service(allow_interactive=True)
        ids = ensure_calendars(service)  # creates if first run, else no-op
    except CalendarAuthError as e:
        typer.echo(f"ERROR: {e}", err=True)
        raise typer.Exit(1)

    calendar_id = ids.get(WORKOUT_CALENDAR_KEY)
    if not calendar_id:
        typer.echo("ERROR: workout calendar id missing. Run `tri calendar setup`.", err=True)
        raise typer.Exit(1)

    config = load_athlete_config()
    counts, updates = push_sessions(service, calendar_id, sessions, _library_lookup(), config,
                                    update_past=update_past)
    plan_store.update_calendar_event_ids(updates)

    msg = (f"✓ {plan_id}: {counts['created']} created, {counts['patched']} updated, "
           f"{counts['deleted']} deleted")
    if counts.get("skipped_past"):
        msg += f", {counts['skipped_past']} past-day skipped"
    typer.echo(msg)
