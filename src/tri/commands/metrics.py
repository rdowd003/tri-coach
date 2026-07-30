"""tri metrics <subcommand>"""

import typer

from tri.metrics import load, tss

app = typer.Typer(no_args_is_help=True)


@app.command("rebuild")
def rebuild_cmd() -> None:
    """Recompute all derived metrics: TSS, daily_load, fitness_balance, weekly_summary.

    Idempotent. Run after every ingest, or whenever thresholds change.
    """
    tss_count = tss.recompute_all_tss()
    typer.echo(f"✓ TSS computed for {tss_count} activities")
    counts = load.rebuild_all()
    for name, n in counts.items():
        typer.echo(f"✓ {name}: {n} rows")
