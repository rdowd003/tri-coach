"""tri status — current fitness snapshot."""

from datetime import date, timedelta

import pandas as pd
import typer
from rich.console import Console
from rich.table import Table

from tri.db import get_engine

app = typer.Typer(invoke_without_command=True)
console = Console()


@app.callback(invoke_without_command=True)
def status_cmd(
    days: int = typer.Option(28, "--days", "-d", help="History window to show"),
) -> None:
    """Print current CTL/ATL/TSB and recent weekly summary."""
    engine = get_engine()
    today = date.today()
    start = today - timedelta(days=days)

    # Current fitness
    fb = pd.read_sql(
        f"SELECT * FROM derived.fitness_balance WHERE date <= '{today}' ORDER BY date DESC LIMIT 1",
        engine,
    )
    if fb.empty:
        console.print("[yellow]No fitness data yet. Run `tri ingest all` then `tri metrics rebuild`.[/yellow]")
        return

    row = fb.iloc[0]
    tsb = row["tsb"]
    tsb_color = "green" if tsb > 5 else "yellow" if tsb > -10 else "red"

    console.print()
    console.print(f"[bold]Current fitness (as of {row['date']})[/bold]")
    console.print(f"  CTL (fitness):   [cyan]{row['ctl']:.1f}[/cyan]")
    console.print(f"  ATL (fatigue):   [cyan]{row['atl']:.1f}[/cyan]")
    console.print(f"  TSB (form):      [{tsb_color}]{tsb:+.1f}[/{tsb_color}]")
    console.print()
    console.print(
        f"  By sport CTL:  swim [cyan]{row['ctl_swim']:.1f}[/cyan]"
        f"  · bike [cyan]{row['ctl_bike']:.1f}[/cyan]"
        f"  · run [cyan]{row['ctl_run']:.1f}[/cyan]"
    )
    console.print()

    # Recent weeks table
    weekly = pd.read_sql(
        f"""
        SELECT week_start, tss_total, tss_swim, tss_bike, tss_run,
               swim_distance_m, bike_duration_sec, run_distance_m, activity_count
        FROM derived.weekly_summary
        WHERE week_start >= '{start}'
        ORDER BY week_start DESC
        LIMIT 6
        """,
        engine,
        parse_dates=["week_start"],
    )

    if weekly.empty:
        return

    table = Table(title="Recent weeks", show_header=True, header_style="bold")
    table.add_column("Week of", style="dim")
    table.add_column("TSS", justify="right")
    table.add_column("Swim", justify="right")
    table.add_column("Bike", justify="right")
    table.add_column("Run", justify="right")
    table.add_column("Activities", justify="right")

    for _, w in weekly.iterrows():
        swim_str = f"{w['swim_distance_m']/1000:.1f}km" if w['swim_distance_m'] else "—"
        bike_str = f"{w['bike_duration_sec']/3600:.1f}h" if w['bike_duration_sec'] else "—"
        run_str = f"{w['run_distance_m']/1609.34:.1f}mi" if w['run_distance_m'] else "—"
        table.add_row(
            w["week_start"].strftime("%Y-%m-%d"),
            f"{w['tss_total']:.0f}",
            swim_str,
            bike_str,
            run_str,
            str(int(w["activity_count"])),
        )

    console.print(table)
    console.print()
