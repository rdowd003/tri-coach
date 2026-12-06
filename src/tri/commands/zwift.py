"""tri zwift export / install — bike workouts as Zwift `.zwo` files.

  tri zwift export     library → data/zwift/ (versioned files + manifest.json). Repo only.
  tri zwift install    refuse if Zwift is running, export, then bring the Zwift workouts folder
                       in line: copy new versions, delete superseded tri_ files, open Zwift.

Install is run by hand (Terminal, or the Tri Zwift Shortcut via scripts/zwift-install.sh):
macOS blocks launchd jobs from writing into ~/Documents.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

import typer

from tri.logging_setup import get_logger

log = get_logger(__name__)

app = typer.Typer(no_args_is_help=True, help="Zwift: export bike workouts as .zwo, install them")

PROJECT_ROOT = Path(__file__).parent.parent.parent.parent
EXPORT_DIR = PROJECT_ROOT / "data" / "zwift"


def zwift_dir_from_settings() -> Path:
    from tri.settings import get_settings

    return Path(get_settings().zwift_workouts_dir).expanduser()


def run_export(export_dir: Path = EXPORT_DIR, also_seen: Optional[list[Path]] = None):
    from tri.commands.plan_week import load_athlete_config
    from tri.library.loader import load_library
    from tri.zwift.export import export_library

    config = load_athlete_config()
    ftp_w = float((config.get("thresholds") or {}).get("ftp_w") or 0)
    if ftp_w <= 0:
        raise typer.BadParameter("thresholds.ftp_w is not set in config/athlete.yaml")
    library = load_library(PROJECT_ROOT / "library")
    return export_library(library, ftp_w, export_dir, also_seen=also_seen)


def run_install(zwift_dir: Path, export_dir: Path = EXPORT_DIR,
                zwift_running: Optional[Callable[[], list[str]]] = None):
    """Check Zwift isn't running, export, install. Returns the InstallReport."""
    from tri.zwift.install import InstallError, install, running_zwift_processes

    check = zwift_running or running_zwift_processes
    running = check()
    if running:
        raise InstallError(
            f"Zwift is running ({', '.join(running)}). Quit Zwift, then run this again: "
            "it reads the workouts folder at launch."
        )
    seen = [zwift_dir] if zwift_dir.is_dir() else []
    exported = run_export(export_dir, also_seen=seen)
    return install(exported, export_dir, zwift_dir, zwift_running=check)


@app.command("export")
def export_cmd() -> None:
    """Write the current .zwo of every bike workout into data/zwift/. Touches nothing else."""
    results = run_export()
    counts = {s: sum(r.status == s for r in results) for s in ("new", "changed", "unchanged")}
    for r in results:
        if r.status != "unchanged":
            typer.echo(f"  {r.status:8} {r.file}")
    typer.echo(f"{len(results)} bike workouts: {counts['new']} new, {counts['changed']} changed, "
               f"{counts['unchanged']} unchanged → {EXPORT_DIR}")


@app.command("install")
def install_cmd(
    no_open: bool = typer.Option(False, "--no-open", help="Don't open Zwift afterwards"),
) -> None:
    """Export, then copy new versions into the Zwift folder and delete superseded tri_ files."""
    from tri.zwift.install import InstallError, open_zwift

    zwift_dir = zwift_dir_from_settings()
    try:
        report = run_install(zwift_dir)
    except InstallError as e:
        typer.echo(f"tri zwift install: {e}", err=True)
        raise typer.Exit(1)

    for label, names in (("new", report.new), ("replaced", report.replaced),
                         ("removed", report.removed)):
        for name in names:
            typer.echo(f"  {label:8} {name}")
    typer.echo(report.summary())
    if not no_open:
        open_zwift()
