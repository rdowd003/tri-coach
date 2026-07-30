"""tri analytics <subcommand>"""

import typer

from tri.analytics import rebuild as analytics_rebuild

app = typer.Typer(no_args_is_help=True)


@app.command("rebuild")
def rebuild_cmd() -> None:
    """Drop and rebuild all analytics.* mart tables from raw + derived + library.

    Run after `tri metrics rebuild` (which itself runs after `tri ingest all`).
    Idempotent. The mart is throwaway — truth lives in raw and derived.
    """
    counts = analytics_rebuild.rebuild_all()
    typer.echo("✓ Analytics rebuild complete")
    for table, n in counts.items():
        typer.echo(f"  · analytics.{table}: {n} rows")
