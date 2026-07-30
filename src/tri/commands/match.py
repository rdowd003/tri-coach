"""tri match — show how recent activities map (or don't) to planned workouts.

Reads raw.activities.planned_workout_id (parsed at ingest from [plan:...] tags)
and reports these categories:
  - matched: activity has a valid [plan:...] tag — either a session key
    (e.g. 2026-w27-wednesday-swim) or a library workout id that exists in the library
  - unmatched: activity has a [plan:...] tag that is neither a session key nor a known
    library id (typo or stale)
  - custom: activity is tagged [custom] (intentional off-library session)
  - untagged: activity has no [plan:...] tag at all

Helpful after a few days of tagging to spot misses. Use --tag-missing to print
ready-to-paste tag suggestions for untagged activities based on date + sport.
"""

import re
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import typer
from rich.console import Console
from rich.table import Table

from tri.db import get_engine
from tri.planner.ids import interpret_stored
from tri.library.loader import load_library

app = typer.Typer(invoke_without_command=True)
console = Console()

# Session-key tag shape: '<iso-year>-w<week>-<day>-<sport>' (lowercased), e.g.
# '2026-w27-wednesday-swim'. Distinguishes a valid slot tag from a stale/typo'd library id.
SESSION_KEY_RE = re.compile(r"^\d{4}-w\d{2}-[a-z]+-[a-z_]+$")


@app.callback(invoke_without_command=True)
def match_cmd(
    days: int = typer.Option(14, "--days", "-d", help="Lookback window"),
    show_matched: bool = typer.Option(False, "--show-matched", help="Also list matched activities (default: only unmatched/untagged)"),
    tag_missing: bool = typer.Option(False, "--tag-missing", help="For untagged activities, scan the plans directory and suggest a [plan:...] tag based on date + sport"),
    plans_dir: str = typer.Option("data/plans", "--plans-dir", help="Where to look for plan files (used by --tag-missing)"),
) -> None:
    """Show how recent activities match to planned workouts."""
    engine = get_engine()
    project_root = Path(__file__).parent.parent.parent.parent
    today = date.today()
    cutoff = today - timedelta(days=days)

    df = pd.read_sql(
        """
        SELECT
            a.activity_id,
            a.activity_name,
            a.start_time_local,
            a.duration_sec,
            a.distance_m,
            a.planned_workout_id,
            a.activity_notes,
            s.sport
        FROM raw.activities a
        LEFT JOIN derived.activity_sport s ON a.activity_id = s.activity_id
        WHERE a.start_time_local >= %(cutoff)s
        ORDER BY a.start_time_local DESC
        """,
        engine,
        params={"cutoff": cutoff},
        parse_dates=["start_time_local"],
    )

    if df.empty:
        console.print(f"[yellow]No activities in the last {days} days.[/yellow]")
        return

    library = load_library(project_root / "library")
    library_ids = set(library.keys())

    df["status"] = df.apply(
        lambda r: _status_for(r["planned_workout_id"], library_ids), axis=1,
    )

    counts = df["status"].value_counts().to_dict()
    matched_n = counts.get("matched", 0)
    custom_n = counts.get("custom", 0)
    unmatched_n = counts.get("unmatched", 0)
    untagged_n = counts.get("untagged", 0)
    total = len(df)
    # "Tracked" = matched + custom (anything the user intentionally tagged)
    tracked_n = matched_n + custom_n
    pct_tracked = (tracked_n / total * 100) if total else 0

    console.print()
    console.print(f"[bold]Last {days} days — {total} activities[/bold]")
    console.print(f"  matched:    [green]{matched_n}[/green]   (linked to library workouts)")
    if custom_n:
        console.print(f"  custom:     [cyan]{custom_n}[/cyan]   (intentional, off-library)")
    if unmatched_n:
        console.print(f"  unmatched:  [red]{unmatched_n}[/red]   (tag points to a workout id not in library)")
    if untagged_n:
        console.print(f"  untagged:   [yellow]{untagged_n}[/yellow]   (no tag in description)")
    console.print(f"  tracked:    [bold]{tracked_n}/{total}[/bold] ({pct_tracked:.0f}%)")
    console.print()

    # Build the table(s)
    if show_matched and matched_n:
        _print_table(df[df["status"] == "matched"], "Matched", library)

    if custom_n:
        _print_table(df[df["status"] == "custom"], "Custom (off-library)", library)

    if unmatched_n:
        _print_table(df[df["status"] == "unmatched"], "Unmatched (tag id unknown)", library)

    if untagged_n:
        untagged = df[df["status"] == "untagged"].copy()
        if tag_missing:
            untagged["suggestion"] = untagged.apply(
                lambda r: _suggest_tag_for(r, project_root / plans_dir), axis=1,
            )
        _print_table(untagged, "Untagged", library, show_suggestion=tag_missing)


def _status_for(planned_id, library_ids: set[str]) -> str:
    if planned_id is None or (isinstance(planned_id, float) and pd.isna(planned_id)):
        return "untagged"
    parsed = interpret_stored(str(planned_id))
    if parsed is None:
        return "untagged"
    if parsed.kind == "custom":
        return "custom"
    if parsed.kind in ("planned", "variant"):
        return "matched"  # checksum-valid slot code
    # legacy: session key or library id
    key = parsed.legacy_key
    if key in library_ids or SESSION_KEY_RE.match(key):
        return "matched"
    return "unmatched"


def _print_table(rows: pd.DataFrame, title: str, library: dict, show_suggestion: bool = False) -> None:
    table = Table(title=title, show_header=True, header_style="bold")
    table.add_column("Date", style="dim", no_wrap=True)
    table.add_column("Sport", no_wrap=True)
    table.add_column("Activity name")
    table.add_column("Tag / planned")
    if show_suggestion:
        table.add_column("Suggested tag")

    for _, r in rows.iterrows():
        date_str = r["start_time_local"].strftime("%Y-%m-%d %H:%M")
        sport = r["sport"] or "—"
        name = (r["activity_name"] or "")[:40]
        pid = r["planned_workout_id"]
        # pandas turns SQL NULLs into NaN floats; normalize to None
        if isinstance(pid, float) and pd.isna(pid):
            pid = None
        parsed = interpret_stored(pid) if pid else None
        if parsed is None:
            tag_display = "[dim](none)[/dim]"
        elif parsed.kind == "custom":
            tag_display = "[cyan]custom[/cyan] (off-plan)"
        elif parsed.kind == "variant":
            tag_display = f"[green]{pid}[/green] (slot · varied)"
        elif parsed.kind == "planned":
            tag_display = f"[green]{pid}[/green] (slot)"
        elif parsed.legacy_key in library:
            tag_display = f"[green]{parsed.legacy_key}[/green] → {library[parsed.legacy_key].name[:40]}"
        elif SESSION_KEY_RE.match(parsed.legacy_key):
            tag_display = f"[green]{parsed.legacy_key}[/green] (slot)"
        else:
            tag_display = f"[red]{parsed.legacy_key}[/red] (unknown tag)"

        if show_suggestion:
            sugg = r.get("suggestion") or ""
            table.add_row(date_str, sport, name, tag_display, sugg)
        else:
            table.add_row(date_str, sport, name, tag_display)

    console.print(table)
    console.print()


def _suggest_tag_for(activity_row, plans_dir: Path) -> str:
    """Best-effort suggestion: scan plans_dir for a file matching the activity's
    date + sport, and return the [plan:<id>] tag if found.

    Looks for files like 2026-W22-monday-run.md where the day-of-week matches the
    activity's start date and the sport matches.
    """
    if not plans_dir.exists():
        return "(no plans dir)"
    sport = activity_row["sport"]
    if not sport:
        return ""
    activity_date = activity_row["start_time_local"].date()
    day_name = activity_date.strftime("%A").lower()
    iso_year, iso_week, _ = activity_date.isocalendar()
    prefix = f"{iso_year}-W{iso_week:02d}"

    # Look for a matching file
    candidates = list(plans_dir.glob(f"{prefix}-{day_name}-{sport}.md"))
    # Also try brick (for the run portion of a brick session)
    if not candidates and sport == "run":
        candidates = list(plans_dir.glob(f"{prefix}-{day_name}-brick.md"))

    if not candidates:
        return ""

    # Read the file and pull the tag out of the embedded [id:p<code>] block we render.
    text = candidates[0].read_text()
    match = re.search(r"\[id:pv?[0-9a-z]+\]", text, re.IGNORECASE)
    if match:
        return match.group(0)
    # Fall back to a legacy [plan:...] tag for plans rendered before the id switch.
    legacy = re.search(r"\[plan:[a-z0-9_\-]+\]", text, re.IGNORECASE)
    return legacy.group(0) if legacy else ""
