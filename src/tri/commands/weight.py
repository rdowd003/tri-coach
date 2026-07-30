"""tri weight — log/view body weight measurements (manual + Garmin)."""

from datetime import date, datetime
from typing import Optional

import typer
from sqlalchemy import text

from tri.db import db_session
from tri.logging_setup import get_logger

app = typer.Typer(no_args_is_help=True)
log = get_logger(__name__)


@app.command("log")
def log_cmd(
    weight: float = typer.Argument(..., help="Weight in kg (e.g. 72.4). Pass --lb to use pounds."),
    measured_at: Optional[str] = typer.Option(
        None, "--at", "--measured-at",
        help="Timestamp ISO format (e.g. 2026-05-22 or 2026-05-22T07:00). Defaults to now.",
    ),
    lb: bool = typer.Option(False, "--lb", help="Interpret weight as pounds; convert to kg."),
    note: Optional[str] = typer.Option(None, "--note", "-n", help="Optional note"),
    source: str = typer.Option("manual", "--source", help="Source label (default: manual)."),
) -> None:
    """Log a body weight measurement.

    Examples:
        tri weight log 72.4
        tri weight log 159.2 --lb
        tri weight log 72.4 --at 2026-05-22T07:00 --note "post-coffee, pre-workout"
    """
    if lb:
        weight_kg = round(weight * 0.453592, 2)
        typer.echo(f"Converted {weight} lb → {weight_kg} kg")
    else:
        weight_kg = round(weight, 2)

    if measured_at is None:
        ts = datetime.now()
    else:
        # Accept date-only or full timestamp
        if "T" in measured_at or " " in measured_at:
            ts = datetime.fromisoformat(measured_at.replace(" ", "T"))
        else:
            ts = datetime.combine(date.fromisoformat(measured_at), datetime.min.time())

    with db_session() as sess:
        sess.execute(text("""
            INSERT INTO raw.weight_log (measured_at, weight_kg, source, note)
            VALUES (:ts, :wkg, :src, :note)
            ON CONFLICT (measured_at, source) DO UPDATE SET
                weight_kg = EXCLUDED.weight_kg,
                note = EXCLUDED.note
        """), {"ts": ts, "wkg": weight_kg, "src": source, "note": note})

    typer.echo(f"✓ Logged {weight_kg} kg at {ts.isoformat()} (source={source})")
    if note:
        typer.echo(f"  note: {note}")


@app.command("recent")
def recent_cmd(
    days: int = typer.Option(30, "--days", "-d", help="Show last N days"),
    source: Optional[str] = typer.Option(None, "--source", help="Filter to source (e.g. manual, garmin). Default: all."),
) -> None:
    """Show recent weight entries (all sources by default)."""
    params: dict = {}
    where = f"measured_at >= NOW() - INTERVAL '{days} days'"
    if source:
        where += " AND source = :src"
        params["src"] = source

    with db_session() as sess:
        rows = sess.execute(text(f"""
            SELECT measured_at, weight_kg, source, note
            FROM raw.weight_log
            WHERE {where}
            ORDER BY measured_at DESC
        """), params).fetchall()

    if not rows:
        if source:
            typer.echo(f"No {source} weight entries in the last {days} days.")
        else:
            typer.echo(f"No weight entries in the last {days} days.")
        return

    suffix = f" (source={source})" if source else ""
    typer.echo(f"Last {len(rows)} weight entries{suffix}:")
    typer.echo(f"  {'When':<20}  {'Weight':>14}  {'Source':<10}  Note")
    typer.echo(f"  {'-'*20}  {'-'*14}  {'-'*10}  {'-'*30}")
    for ts, wkg, src, note in rows:
        ts_s = ts.strftime("%Y-%m-%d %H:%M")
        note_s = (note or "")[:50]
        wkg_lb = float(wkg) * 2.20462
        typer.echo(f"  {ts_s:<20}  {float(wkg):>4.1f}kg/{wkg_lb:>5.1f}lb  {src:<10}  {note_s}")


@app.command("stats")
def stats_cmd(
    days: int = typer.Option(30, "--days", "-d", help="Window in days"),
    source: Optional[str] = typer.Option(None, "--source", help="Filter to source (e.g. manual, garmin). Default: all."),
) -> None:
    """Show weight stats over a window (all sources by default)."""
    params: dict = {}
    where = f"measured_at >= NOW() - INTERVAL '{days} days'"
    if source:
        where += " AND source = :src"
        params["src"] = source

    with db_session() as sess:
        row = sess.execute(text(f"""
            SELECT
                COUNT(*),
                AVG(weight_kg)::numeric(5,2) AS avg_kg,
                MIN(weight_kg) AS min_kg,
                MAX(weight_kg) AS max_kg,
                (SELECT weight_kg FROM raw.weight_log
                 WHERE {where}
                 ORDER BY measured_at DESC LIMIT 1) AS latest_kg,
                (SELECT weight_kg FROM raw.weight_log
                 WHERE {where}
                 ORDER BY measured_at ASC LIMIT 1) AS earliest_kg
            FROM raw.weight_log
            WHERE {where}
        """), params).fetchone()

    if not row or row[0] == 0:
        scope = f" (source={source})" if source else ""
        typer.echo(f"No weight entries in the last {days} days{scope}.")
        return

    count, avg_kg, min_kg, max_kg, latest_kg, earliest_kg = row
    trend = float(latest_kg) - float(earliest_kg)
    scope = f" (source={source})" if source else ""
    typer.echo(f"Weight stats — last {days} days{scope} ({count} entries):")
    typer.echo(f"  Average: {float(avg_kg):.2f} kg ({float(avg_kg)*2.20462:.1f} lb)")
    typer.echo(f"  Range:   {float(min_kg):.2f} – {float(max_kg):.2f} kg")
    typer.echo(f"  Latest:  {float(latest_kg):.2f} kg ({float(latest_kg)*2.20462:.1f} lb)")
    typer.echo(f"  Trend:   {trend:+.2f} kg over window")

    # If no source filter, also break down by source
    if not source:
        with db_session() as sess:
            breakdown = sess.execute(text(f"""
                SELECT source, COUNT(*) FROM raw.weight_log
                WHERE measured_at >= NOW() - INTERVAL '{days} days'
                GROUP BY source ORDER BY source
            """)).fetchall()
        if len(breakdown) > 1:
            parts = [f"{src}: {n}" for src, n in breakdown]
            typer.echo(f"  By source: {', '.join(parts)}")
