"""tri CLI entry point. Subcommands defined in tri.commands.*"""

import typer

from tri.commands import (
    analytics,
    calendar,
    ingest,
    match,
    metrics,
    notion,
    plan_week,
    replan,
    status,
    sync,
    today,
    weight,
    zwift,
)
from tri.logging_setup import setup_logging

app = typer.Typer(
    name="tri",
    help="Self-service triathlon training system",
    no_args_is_help=True,
    add_completion=False,
)

app.add_typer(ingest.app, name="ingest", help="Pull data from Garmin")
app.add_typer(metrics.app, name="metrics", help="Recompute derived metrics")
app.add_typer(analytics.app, name="analytics", help="Rebuild analytics mart tables")
app.add_typer(status.app, name="status", help="Show current training status")
app.add_typer(today.app, name="today", help="Print today's planned session")
app.add_typer(weight.app, name="weight", help="Log/view body weight")
app.add_typer(match.app, name="match", help="Show how recent activities map to planned workouts")
app.add_typer(calendar.app, name="calendar", help="Google Calendar setup + push planned sessions")
app.command("plan-week")(plan_week.plan_week_cmd)
app.command("plan-this-week")(plan_week.plan_this_week_cmd)
app.command("plan-next-week")(plan_week.plan_next_week_cmd)
app.command("replan")(replan.replan_cmd)
app.command("sync")(sync.sync_cmd)
app.add_typer(notion.app, name="notion", help="Notion: the Sync button poll")
app.add_typer(zwift.app, name="zwift", help="Zwift: export bike workouts as .zwo, install them")


@app.callback()
def main_callback() -> None:
    setup_logging()


if __name__ == "__main__":
    app()
