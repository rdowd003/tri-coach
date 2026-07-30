"""tri ingest <subcommand>"""

from datetime import date, datetime, timedelta
from pathlib import Path

import typer

from tri.ingest import activities, fit_files, weight, wellness
from tri.logging_setup import get_logger

app = typer.Typer(no_args_is_help=True)
log = get_logger(__name__)


@app.command("activities")
def ingest_activities_cmd(
    days: int = typer.Option(90, "--days", "-d", help="Lookback window in days"),
    start: str = typer.Option(None, "--start", help="Start date YYYY-MM-DD (overrides --days)"),
    end: str = typer.Option(None, "--end", help="End date YYYY-MM-DD"),
    no_details: bool = typer.Option(False, "--no-details", help="Skip per-activity detail fetch (faster, less data)"),
) -> None:
    """Pull activities from Garmin into raw.activities."""
    if start:
        start_date = datetime.fromisoformat(start).date()
        end_date = datetime.fromisoformat(end).date() if end else date.today()
        count = activities.ingest_activities(start_date, end_date, fetch_details=not no_details)
    else:
        count = activities.ingest_recent(days)
    typer.echo(f"✓ Ingested {count} activities")


@app.command("wellness")
def ingest_wellness_cmd(
    days: int = typer.Option(30, "--days", "-d", help="Lookback window in days"),
    start: str = typer.Option(None, "--start"),
    end: str = typer.Option(None, "--end"),
    skip_weight: bool = typer.Option(False, "--skip-weight", help="Skip weight ingest (just HRV/sleep/RHR/readiness)"),
) -> None:
    """Pull daily wellness (HRV, sleep, RHR, readiness) and weight from Garmin."""
    if start:
        start_date = datetime.fromisoformat(start).date()
        end_date = datetime.fromisoformat(end).date() if end else date.today()
        w_count = wellness.ingest_wellness(start_date, end_date)
        wt_count = 0 if skip_weight else weight.ingest_weight(start_date, end_date)
    else:
        w_count = wellness.ingest_recent_wellness(days)
        wt_count = 0 if skip_weight else weight.ingest_recent_weight(days)
    typer.echo(f"✓ Ingested {w_count} days of wellness data, {wt_count} weight entries")


@app.command("weight")
def ingest_weight_cmd(
    days: int = typer.Option(30, "--days", "-d", help="Lookback window in days"),
    start: str = typer.Option(None, "--start"),
    end: str = typer.Option(None, "--end"),
) -> None:
    """Pull body-composition weight measurements from Garmin into raw.weight_log.

    Rows are tagged source='garmin'. Manual entries (via `tri weight log`) stay
    tagged source='manual'. They coexist; queries can filter by source as needed.
    """
    if start:
        start_date = datetime.fromisoformat(start).date()
        end_date = datetime.fromisoformat(end).date() if end else date.today()
        count = weight.ingest_weight(start_date, end_date)
    else:
        count = weight.ingest_recent_weight(days)
    typer.echo(f"✓ Ingested {count} weight entries")


@app.command("calendar")
def ingest_calendar_cmd(
    week: str = typer.Option(None, "--week", help="ISO week '2026-W23' or a date; default this week"),
) -> None:
    """Read busy blocks from the events (availability) calendar for the week.

    This is the input side of calendar integration: it shows what `tri replan` / `tri plan-*`
    will treat as blocked. Degrades to a clear message if calendars aren't set up.
    """
    from tri.calendar import EVENTS_CALENDAR_KEY
    from tri.calendar.auth import CalendarAuthError, get_calendar_service
    from tri.calendar.availability import (
        fetch_week_events,
        fully_blocked_days,
        parse_busy_slots,
    )
    from tri.calendar.calendars import load_calendar_ids

    if week and "-W" in week.upper():
        yr, wk = week.upper().split("-W")
        monday = date.fromisocalendar(int(yr), int(wk), 1)
    elif week:
        d = datetime.strptime(week, "%Y-%m-%d").date()
        monday = d - timedelta(days=d.weekday())
    else:
        today = date.today()
        monday = today - timedelta(days=today.weekday())

    events_cal = load_calendar_ids().get(EVENTS_CALENDAR_KEY)
    if not events_cal:
        typer.echo("Calendars not set up. Run `tri calendar setup` first.", err=True)
        raise typer.Exit(1)

    try:
        service = get_calendar_service(allow_interactive=False)
        events = fetch_week_events(service, events_cal, monday)
    except CalendarAuthError as e:
        typer.echo(f"ERROR: {e}", err=True)
        raise typer.Exit(1)

    busy = parse_busy_slots(events, monday)
    blocked = fully_blocked_days(busy)
    typer.echo(f"Busy blocks for week of {monday} ({len(events)} events):")
    if not busy:
        typer.echo("  (none)")
    for day in ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]:
        if day in busy:
            mark = " — DAY BLOCKED" if day in blocked else ""
            typer.echo(f"  {day}: {', '.join(sorted(busy[day]))}{mark}")


@app.command("all")
def ingest_all_cmd(
    days: int = typer.Option(90, "--days", "-d", help="Lookback window"),
) -> None:
    """Pull activities (last N days), wellness (last 30 days), and weight (last 30 days). Typical daily/weekly run."""
    a = activities.ingest_recent(days)
    w = wellness.ingest_recent_wellness(min(days, 30))
    wt = weight.ingest_recent_weight(min(days, 30))
    typer.echo(f"✓ Ingested {a} activities, {w} wellness days, {wt} weight entries")


@app.command("fit-files")
def ingest_fit_files_cmd(
    path: Path = typer.Argument(..., help="Directory or .zip file containing .fit files"),
    all_sports: bool = typer.Option(
        False, "--all-sports", help="Import every sport (default: indoor cycling only)"
    ),
) -> None:
    """Import .fit files from a bulk export (e.g., TrainingPeaks → TPV historical rides).

    By default only imports indoor/virtual cycling. Outdoor rides and other activities
    are skipped because they're already in your Garmin Connect history.

    Files are identified by content hash, so re-running with the same files is idempotent.
    Indoor rides are classified as sport=bike, subtype=trainer.

    After import, run `tri metrics rebuild` to update TSS/CTL/ATL with the new data.
    """
    if not path.exists():
        typer.echo(f"✗ Path not found: {path}", err=True)
        raise typer.Exit(1)

    result = fit_files.ingest_fit_files(path, indoor_cycling_only=not all_sports)

    typer.echo(f"✓ Imported {result['imported']} workouts")
    if result["skipped_filter"]:
        typer.echo(f"  Skipped {result['skipped_filter']} non-indoor-cycling files (use --all-sports to include them)")
    if result["skipped_parse"]:
        typer.echo(f"  Skipped {result['skipped_parse']} malformed files")
    typer.echo(f"  Total scanned: {result['total']}")
    typer.echo()
    typer.echo("Next: run `tri metrics rebuild` to update TSS and fitness state with the new data.")
