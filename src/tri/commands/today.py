"""tri today — print today's session from the most recent plan."""

from datetime import date
from pathlib import Path

import typer

app = typer.Typer(no_args_is_help=False, invoke_without_command=True)


def _find_today_file(plans_dir: Path) -> Path | None:
    """Search plans_dir for a markdown file for today's date.

    Files are named like 2026-W22-monday-run.md. We match on day name within
    the current ISO week.
    """
    if not plans_dir.exists():
        return None

    today = date.today()
    iso_year, iso_week, _ = today.isocalendar()
    prefix = f"{iso_year}-W{iso_week:02d}"
    day_name = today.strftime("%A").lower()

    candidates = list(plans_dir.glob(f"{prefix}-{day_name}-*.md"))
    if not candidates:
        return None
    # Prefer non-strength session if multiple
    candidates.sort(key=lambda p: ("strength" in p.name, p.name))
    return candidates[0]


@app.callback(invoke_without_command=True)
def today_cmd(
    plans_dir: str = typer.Option("data/plans", "--plans-dir", help="Plans directory"),
) -> None:
    """Print today's planned session."""
    project_root = Path(__file__).parent.parent.parent.parent
    pd = project_root / plans_dir if not Path(plans_dir).is_absolute() else Path(plans_dir)

    today_file = _find_today_file(pd)
    if today_file is None:
        typer.echo(f"No plan file found for today in {pd}")
        typer.echo("Run `tri plan-week` first.")
        raise typer.Exit(1)

    typer.echo(today_file.read_text())
