"""tri sync — one command for the whole loop, so a normal week needs no terminal.

Sync chains the existing commands and contacts Garmin only while it runs:

  1. Ingest the last 3 days of activities + daily wellness (no intraday HR).
  2. Pull Notion rows edited since the last run.                        [stub — step 3]
  3. Reconcile plan status against activities (tag first, then date + sport).
  4. Rebuild metrics + analytics, only if step 1 actually brought in new data.
  5. Replan the remaining days if something was skipped, missed or moved. [stub — step 3]
  6. Push the plan to Notion / Google Calendar / the Garmin calendar.
     Calendar is live; Notion is step 3 and the watch push is step 4.
  7. Write a row to planning.plan_runs.

Sync does not plan a week. The Sunday job runs `tri sync` and then
`tri plan-next-week`, in that order, so the plan is built on fresh data.

Nothing here prompts: it has to behave the same from a menu-bar Shortcut, from launchd, and
from a terminal. A stage that needs interactive auth fails fast with a notification and leaves
the plan untouched (see tri.notify).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional

import typer
from sqlalchemy import text

from tri.db import db_session
from tri.logging_setup import get_logger
from tri.planner import plan_store

log = get_logger(__name__)

# Ingest window. Short on purpose: sync runs often, and a 3-day window covers a late upload or a
# watch that synced a day behind without re-pulling months of history.
INGEST_WINDOW_DAYS = 3

OK, SKIPPED, STUB, FAILED = "ok", "skipped", "stub", "failed"


@dataclass
class StageResult:
    name: str
    status: str
    detail: str = ""

    def line(self) -> str:
        mark = {OK: "✓", SKIPPED: "·", STUB: "·", FAILED: "✗"}.get(self.status, "·")
        suffix = f" — {self.detail}" if self.detail else ""
        return f"  {mark} {self.name}{suffix}"


@dataclass
class SyncReport:
    as_of: date
    stages: list[StageResult] = field(default_factory=list)
    new_data: bool = False
    sessions_changed: int = 0
    failed_stage: Optional[str] = None

    def add(self, result: StageResult) -> StageResult:
        self.stages.append(result)
        typer.echo(result.line())
        return result

    def summary(self) -> str:
        parts = [f"{s.name}: {s.detail or s.status}" for s in self.stages]
        return "; ".join(parts)

    def params(self) -> dict:
        return {
            "new_data": self.new_data,
            "stages": {s.name: {"status": s.status, "detail": s.detail} for s in self.stages},
        }


class SyncAborted(RuntimeError):
    """A stage failed in a way that must stop the run before anything touches the plan.

    `notified` marks a failure whose own layer already posted a notification (blocked auth), so
    the command doesn't stack a second one on top.
    """

    def __init__(self, stage: str, message: str, notified: bool = False):
        super().__init__(message)
        self.stage = stage
        self.notified = notified


# === new-data detection ===

_FINGERPRINT_SQL = text("""
    SELECT
        (SELECT md5(COALESCE(string_agg(f, '|' ORDER BY f), ''))
         FROM (
            SELECT activity_id
                   || ':' || COALESCE(duration_sec::text, '')
                   || ':' || COALESCE(distance_m::text, '')
                   || ':' || COALESCE(planned_workout_id, '') AS f
            FROM raw.activities
            WHERE DATE(start_time_local) BETWEEN :since AND :until
         ) a),
        (SELECT md5(COALESCE(string_agg(f, '|' ORDER BY f), ''))
         FROM (
            SELECT date::text
                   || ':' || COALESCE(hrv_overnight_avg_ms::text, '')
                   || ':' || COALESCE(sleep_score::text, '')
                   || ':' || COALESCE(resting_hr::text, '') AS f
            FROM raw.daily_wellness
            WHERE date BETWEEN :since AND :until
         ) w)
""")


def data_fingerprint(since: date, until: date) -> str:
    """Content hash of the ingest window: new rows and edited ones both change it.

    Not a timestamp check — the activity upsert bumps updated_at on every run, so timestamps
    always look new. Hashing the fields metrics actually consume (duration, distance, the plan
    tag, the wellness numbers) means a re-ingest of unchanged data is correctly seen as nothing
    new, while a note edited on the phone to add a tag is seen as a change.
    """
    with db_session() as sess:
        acts, wellness = sess.execute(
            _FINGERPRINT_SQL, {"since": since, "until": until}
        ).one()
    return f"{acts}/{wellness}"


# === stages ===

def stage_ingest(report: SyncReport, days: int) -> bool:
    """Pull the recent window from Garmin. Returns True when the window's content changed."""
    end = report.as_of
    start = end - timedelta(days=days)

    try:
        before = data_fingerprint(start, end)
    except Exception as e:
        raise SyncAborted("ingest", f"database unreachable ({e})") from e

    from tri.ingest import activities, weight, wellness
    from tri.ingest.garmin_client import GarminAuthError

    try:
        # Activity list + per-activity detail and the daily wellness summary. No intraday HR:
        # nothing here fetches it, and nothing downstream reads it.
        a = activities.ingest_activities(start, end)
        w = wellness.ingest_wellness(start, end)
        wt = weight.ingest_weight(start, end)
    except GarminAuthError as e:
        # Already notified by the auth layer. Abort before reconcile so the plan is untouched.
        raise SyncAborted("ingest", str(e), notified=True) from e
    except Exception as e:
        raise SyncAborted("ingest", f"garmin ingest failed ({e})") from e

    after = data_fingerprint(start, end)
    report.new_data = after != before
    report.add(StageResult(
        "ingest", OK,
        f"{a} activities, {w} wellness days, {wt} weights "
        f"({'new data' if report.new_data else 'nothing new'})",
    ))
    return report.new_data


def stage_notion_pull(report: SyncReport) -> None:
    report.add(StageResult("notion pull", STUB, "deferred to Phase 4 step 3"))


def stage_reconcile(report: SyncReport) -> int:
    """Reconcile the plans that can still have unreconciled past days.

    Both last week's and this week's plan: reconcile only touches day_date < as_of, so on a
    Monday or Tuesday last Sunday's session still belongs to the previous plan_id and would
    otherwise never be settled. Next week's plan has no past days, so it's left alone.
    """
    changed_total = 0
    details = []
    for plan_id in _plans_to_reconcile(report.as_of):
        before = {s.id: s.status for s in plan_store.load_plan(plan_id)}
        if not before:
            continue
        plan_store.reconcile_status(plan_id, report.as_of)
        changed = [s for s in plan_store.load_plan(plan_id) if before.get(s.id) != s.status]
        changed_total += len(changed)
        if changed:
            completed = sum(1 for s in changed if s.status == "completed")
            skipped = sum(1 for s in changed if s.status == "skipped")
            details.append(f"{plan_id}: {completed} completed, {skipped} skipped")

    report.sessions_changed = changed_total
    report.add(StageResult("reconcile", OK, "; ".join(details) or "nothing to settle"))
    return changed_total


def _plans_to_reconcile(as_of: date) -> list[str]:
    monday = as_of - timedelta(days=as_of.weekday())
    return [plan_store.plan_id_for(monday - timedelta(days=7)), plan_store.plan_id_for(monday)]


def stage_metrics(report: SyncReport) -> None:
    """Rebuild metrics + analytics, but only when the ingest window changed."""
    if not report.new_data:
        report.add(StageResult("metrics", SKIPPED, "no new data"))
        report.add(StageResult("analytics", SKIPPED, "no new data"))
        return

    from tri.metrics import load, tss

    tss_count = tss.recompute_all_tss()
    counts = load.rebuild_all()
    report.add(StageResult(
        "metrics", OK,
        f"{tss_count} TSS, " + ", ".join(f"{n} {name}" for name, n in counts.items()),
    ))

    from tri.analytics import rebuild as analytics_rebuild

    tables = analytics_rebuild.rebuild_all()
    report.add(StageResult("analytics", OK, f"{len(tables)} tables, {sum(tables.values())} rows"))


def stage_replan(report: SyncReport) -> None:
    """Report what a replan would be for, without applying one.

    Replans wait for approval in Notion (settled decision), so applying one belongs to step 3.
    Until then sync says what it sees and leaves the plan alone.
    """
    plan_id = plan_store.plan_id_for(report.as_of - timedelta(days=report.as_of.weekday()))
    stored = plan_store.load_plan(plan_id)
    disturbed = [s for s in stored if s.status in ("skipped", "moved")]
    detail = (
        f"{len(disturbed)} session(s) skipped/moved in {plan_id} — proposal deferred to step 3"
        if disturbed else "nothing skipped or moved"
    )
    report.add(StageResult("replan", STUB, detail))


def stage_push(report: SyncReport, no_calendar: bool) -> None:
    """Push the current plan outward. Google Calendar is live; Notion and the watch are stubs."""
    plan_id = plan_store.plan_id_for(report.as_of - timedelta(days=report.as_of.weekday()))

    if no_calendar:
        report.add(StageResult("calendar push", SKIPPED, "--no-calendar"))
    elif not plan_store.load_plan(plan_id):
        report.add(StageResult("calendar push", SKIPPED, f"no stored plan for {plan_id}"))
    else:
        from tri.commands.plan_week import _maybe_push_calendar, load_athlete_config

        # Already non-interactive and already swallows a missing/unconfigured calendar.
        _maybe_push_calendar(plan_id, load_athlete_config())
        report.add(StageResult("calendar push", OK, plan_id))

    report.add(StageResult("notion push", STUB, "deferred to Phase 4 step 3"))
    report.add(StageResult("garmin push", STUB, "deferred to Phase 4 step 4"))


def stage_log_run(report: SyncReport) -> Optional[int]:
    """Write the planning.plan_runs row for this sync. Best-effort, like the rest of plan_store."""
    monday = report.as_of - timedelta(days=report.as_of.weekday())
    summary = report.summary()
    if report.failed_stage:
        summary = f"FAILED at {report.failed_stage}; {summary}"
    try:
        run_id = plan_store.log_run(
            command="sync",
            plan_id=plan_store.plan_id_for(monday),
            as_of=report.as_of,
            params=report.params(),
            sessions_written=report.sessions_changed,
            summary=summary,
        )
        typer.echo(f"  ✓ Logged run #{run_id}")
        return run_id
    except Exception as e:
        log.warning("Could not write plan_runs row (%s)", e)
        return None


# === orchestration ===

def run_sync(as_of: date, *, days: int = INGEST_WINDOW_DAYS, skip_ingest: bool = False,
             no_calendar: bool = False) -> SyncReport:
    """Run the stages in order. Raises SyncAborted if a stage stops the run."""
    report = SyncReport(as_of=as_of)
    typer.echo(f"Sync as of {as_of.isoformat()} ({as_of.strftime('%A')}):")

    if skip_ingest:
        report.add(StageResult("ingest", SKIPPED, "--skip-ingest (no Garmin contact)"))
    else:
        stage_ingest(report, days)

    stage_notion_pull(report)
    stage_reconcile(report)
    stage_metrics(report)
    stage_replan(report)
    stage_push(report, no_calendar)
    return report


def sync_cmd(
    as_of: str = typer.Option(None, "--as-of", help="Treat this date as today (YYYY-MM-DD)"),
    days: int = typer.Option(INGEST_WINDOW_DAYS, "--days", "-d", help="Ingest lookback window"),
    skip_ingest: bool = typer.Option(False, "--skip-ingest", help="Don't contact Garmin; reconcile and push from what's already in the DB"),
    no_calendar: bool = typer.Option(False, "--no-calendar", help="Don't push to Google Calendar"),
) -> None:
    """Run the whole loop: ingest, reconcile, rebuild, push. Never prompts.

    Ingests the last 3 days of activities and daily wellness (no intraday HR), reconciles the
    plan against what was actually done, rebuilds metrics and analytics only if new data
    arrived, and logs the run to planning.plan_runs.
    """
    from datetime import datetime

    from tri.notify import notify

    as_of_date = datetime.strptime(as_of, "%Y-%m-%d").date() if as_of else date.today()

    try:
        report = run_sync(as_of_date, days=days, skip_ingest=skip_ingest,
                          no_calendar=no_calendar)
    except SyncAborted as e:
        report = SyncReport(as_of=as_of_date)
        report.failed_stage = e.stage
        report.add(StageResult(e.stage, FAILED, str(e)))
        stage_log_run(report)
        if not e.notified:
            notify("tri sync failed", f"{e.stage}: {e}")
        raise typer.Exit(1)
    except Exception as e:  # unexpected: still notify, still leave a trail
        log.exception("Sync failed")
        report = SyncReport(as_of=as_of_date)
        report.failed_stage = "sync"
        report.add(StageResult("sync", FAILED, str(e)))
        stage_log_run(report)
        notify("tri sync failed", str(e))
        raise typer.Exit(1)

    stage_log_run(report)
