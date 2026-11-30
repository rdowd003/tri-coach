"""tri sync — one command for the whole loop, so a normal week needs no terminal.

Sync chains the existing commands and contacts Garmin only while it runs:

  1. Ingest the last 3 days of activities + daily wellness (no intraday HR).
  2. Pull the owner's Notion edits (Date, Status, RPE, Feel, Notes) into Postgres.
  3. Reconcile plan status against activities (tag first, then date + sport).
  4. Rebuild metrics + analytics, only if step 1 actually brought in new data.
  5. Replan the remaining days if something was skipped, missed or moved. [stub — part 4]
  6. Push the plan to Notion / Google Calendar / the Garmin calendar.
     Calendar and Notion are live; the watch push is step 4.
  7. Write a row to planning.plan_runs.

Sync does not plan a week. The Sunday job runs `tri sync` and then
`tri plan-next-week`, in that order, so the plan is built on fresh data.

Nothing here prompts: it has to behave the same from a menu-bar Shortcut, from launchd, and
from a terminal. A stage that needs interactive auth fails fast with a notification and leaves
the plan untouched (see tri.notify).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import typer
from sqlalchemy import text

from tri.db import db_session
from tri.logging_setup import get_logger
from tri.notion import schema as sc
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
    # (plan_id, SessionEdit) for every Date the owner changed. Handed to the replan stage, which
    # proposes a rearrangement rather than applying one.
    move_requests: list = field(default_factory=list)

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


def _notion_context(settings=None):
    """(client, sessions_data_source, weeks_data_source) or None when Notion isn't set up."""
    from tri.settings import get_settings

    settings = settings or get_settings()
    if not settings.notion_configured:
        return None

    from tri.notion.client import client_from_settings

    client = client_from_settings(settings)
    sessions_ds = settings.notion_sessions_ds_id or client.data_source_id(
        settings.notion_sessions_db_id
    )
    weeks_ds = settings.notion_weeks_ds_id or client.data_source_id(
        settings.notion_weeks_db_id
    )
    return client, sessions_ds, weeks_ds


def _sync_window(as_of: date) -> list:
    """The two Mondays Notion mirrors: this week and next. Past weeks are never touched."""
    monday = as_of - timedelta(days=as_of.weekday())
    return [monday, monday + timedelta(days=7)]


def stage_notion_pull(report: SyncReport, client=None) -> None:
    """Read the owner's Date / Status / RPE / Feel / Notes edits into Postgres.

    Runs before reconcile so a session the owner already marked Skipped isn't re-derived from
    activity data. Status edits are applied; a changed Date is recorded as a move request for the
    replan stage, which needs approval before anything is rearranged.
    """
    from tri.notion.client import NotionError, NotionNotConfigured

    try:
        context = _notion_context()
        if context is None:
            report.add(StageResult("notion pull", SKIPPED, "not configured"))
            return
        pull_client, sessions_ds, _ = context
        pull_client = client or pull_client

        from tri.notion import pull as notion_pull

        details = []
        for monday in _sync_window(report.as_of):
            plan_id = plan_store.plan_id_for(monday)
            stored = plan_store.load_plan(plan_id)
            if not stored:
                continue

            pages = notion_pull.fetch_pages(pull_client, sessions_ds, [plan_id])
            edits, ignored = notion_pull.read_edits(
                pages, stored, plan_store.load_session_feedback(plan_id)
            )
            result = notion_pull.apply_edits(edits, stored)
            result.ignored_pages = ignored

            report.move_requests.extend(
                (plan_id, e) for e in result.edits if e.has_move
            )
            plan_store.upsert_plan_week(plan_id, last_pulled_at=datetime.now(timezone.utc))
            if result.total or ignored:
                suffix = f", {ignored} unknown row(s) ignored" if ignored else ""
                details.append(f"{plan_id}: {result.detail()}{suffix}")

        report.add(StageResult("notion pull", OK, "; ".join(details) or "no edits"))
    except (NotionError, NotionNotConfigured) as e:
        # Pulling is not worth failing a sync for: the plan in Postgres is still correct.
        report.add(StageResult("notion pull", FAILED, str(e)))
        log.warning("Notion pull failed (%s)", e)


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

    Replans wait for approval in Notion (settled decision), so applying one belongs to part 4.
    Until then sync says what it sees and leaves the plan alone.

    Both weeks in the sync window, not just this one: a Sunday run has next week's plan stored
    and that's exactly the week a skip or a move needs rearranging.
    """
    bits = []
    for monday in _sync_window(report.as_of):
        plan_id = plan_store.plan_id_for(monday)
        stored = plan_store.load_plan(plan_id)
        if not stored:
            continue
        disturbed = [s for s in stored if s.status in ("skipped", "moved")]
        if disturbed:
            bits.append(f"{len(disturbed)} session(s) skipped/moved in {plan_id}")

    if report.move_requests:
        moves = ", ".join(
            f"{plan_id} {e.label} → {e.new_date}" for plan_id, e in report.move_requests
        )
        bits.append(f"move requested: {moves}")

    detail = (
        "; ".join(bits) + " — proposal deferred to part 4" if bits
        else "nothing skipped or moved"
    )
    report.add(StageResult("replan", STUB, detail))


def stage_push(report: SyncReport, no_calendar: bool) -> None:
    """Push the plan outward. Google Calendar and Notion are live; the watch is step 4.

    Calendar covers the same this-week-and-next window as Notion: on a Sunday the interesting
    week is the one starting tomorrow, and pushing only the current week left it off the calendar
    until Monday.
    """
    if no_calendar:
        report.add(StageResult("calendar push", SKIPPED, "--no-calendar"))
    else:
        from tri.commands.plan_week import _maybe_push_calendar, load_athlete_config

        config = load_athlete_config()
        pushed = []
        for monday in _sync_window(report.as_of):
            plan_id = plan_store.plan_id_for(monday)
            if not plan_store.load_plan(plan_id):
                continue
            # Already non-interactive and already swallows a missing/unconfigured calendar.
            _maybe_push_calendar(plan_id, config)
            pushed.append(plan_id)

        if pushed:
            report.add(StageResult("calendar push", OK, ", ".join(pushed)))
        else:
            report.add(StageResult(
                "calendar push", SKIPPED,
                f"no stored plan for {' or '.join(plan_store.plan_id_for(m) for m in _sync_window(report.as_of))}",
            ))

    stage_notion_push(report)
    report.add(StageResult("garmin push", STUB, "deferred to Phase 4 step 4"))


def _week_facts(plan_id: str, monday: date, stored: list, report: SyncReport):
    """Assemble the Weeks row for one plan week from the plan and the derived metrics."""
    from tri.commands.plan_week import (
        a_race_date_from,
        fetch_recent_volume_and_tsb,
        load_athlete_config,
    )
    from tri.notion.weeks import WeekFacts
    from tri.planner.periodizer import plan_week as periodize_week

    config = load_athlete_config()
    recent_volume, _ = fetch_recent_volume_and_tsb()
    targets = periodize_week(
        today=monday, a_race_date=a_race_date_from(config),
        has_thresholds=all(
            (config.get("thresholds", {}) or {}).get(k) is not None
            for k in ("css_last_tested", "ftp_last_tested", "threshold_run_last_tested")
        ),
        volume_scale=config.get("volume_scale", 1.0),
        recent_volume=recent_volume,
    )

    # Moved rows are superseded, so their TSS is not planned work any more. Rest rows have none.
    planned_tss = sum(
        s.target_tss or 0 for s in stored if not s.is_rest and s.status != "moved"
    ) or None
    completed_tss, ctl, atl, tsb = _week_metrics(plan_id)

    summary_bits = [f"{targets.phase.title()} week {targets.week_in_phase}",
                    f"{targets.total_hours}h target"]
    if targets.return_mode.active:
        summary_bits.append(targets.return_mode.short_label())
    if targets.is_race_sim_week:
        summary_bits.append("race-sim week")

    # Replan stays the owner's while a proposal is pending; otherwise it reads None.
    proposal = plan_store.load_awaiting_proposal(plan_id)
    replan_state = None if proposal else sc.REPLAN_NONE

    return WeekFacts(
        plan_id=plan_id, week_of=monday, phase=targets.phase,
        planned_tss=planned_tss, completed_tss=completed_tss,
        ctl=ctl, atl=atl, tsb=tsb,
        summary=" · ".join(summary_bits),
        last_sync=_local_now(config),
        sync_result=report.summary()[:1800],
        replan_state=replan_state,
    )


def _local_now(athlete_config: dict):
    """Now, as an aware datetime in the athlete's timezone.

    Notion renders a date-only value as a bare day, which loses the time of the run and reads a
    day off for anyone east of UTC. The athlete's zone comes from athlete.yaml, the same source
    the calendar push uses.
    """
    from zoneinfo import ZoneInfo

    from tri.calendar.push import _timezone

    try:
        tz = ZoneInfo(_timezone(athlete_config))
    except Exception:  # unknown zone name — better a UTC timestamp than no timestamp
        log.warning("Unknown timezone in athlete.yaml; stamping Last sync in UTC")
        tz = timezone.utc
    return datetime.now(tz)


_WEEK_METRICS_SQL = text("""
    SELECT
        (SELECT SUM(t.tss)
         FROM planning.planned_sessions p
         JOIN derived.activity_tss t ON t.activity_id::text = p.actual_activity_id
         WHERE p.plan_id = :plan_id) AS completed_tss,
        (SELECT ctl FROM derived.fitness_balance
         ORDER BY date DESC LIMIT 1) AS ctl,
        (SELECT atl FROM derived.fitness_balance
         ORDER BY date DESC LIMIT 1) AS atl,
        (SELECT tsb FROM derived.fitness_balance
         ORDER BY date DESC LIMIT 1) AS tsb
""")


def _week_metrics(plan_id: str) -> tuple:
    """(completed_tss, ctl, atl, tsb) — actual TSS for matched activities, latest fitness."""
    try:
        with db_session() as sess:
            row = sess.execute(_WEEK_METRICS_SQL, {"plan_id": plan_id}).one()
        return tuple(float(v) if v is not None else None for v in row)
    except Exception as e:
        log.warning("Could not read week metrics (%s)", e)
        return (None, None, None, None)


_ACTUALS_SQL = text("""
    SELECT p.id, a.activity_name, a.activity_type, a.duration_sec, a.distance_m, t.tss
    FROM planning.planned_sessions p
    JOIN raw.activities a ON a.activity_id::text = p.actual_activity_id
    LEFT JOIN derived.activity_tss t ON t.activity_id = a.activity_id
    WHERE p.plan_id = :plan_id AND p.actual_activity_id IS NOT NULL
""")


def _actual_lines(plan_id: str) -> dict:
    """planned_sessions.id -> one line describing the activity that completed it."""
    try:
        with db_session() as sess:
            rows = sess.execute(_ACTUALS_SQL, {"plan_id": plan_id}).mappings().all()
    except Exception as e:
        log.warning("Could not read matched activities (%s)", e)
        return {}

    out = {}
    for r in rows:
        bits = [r["activity_name"] or r["activity_type"]]
        if r["duration_sec"]:
            bits.append(f"{r['duration_sec'] / 60:.0f} min")
        if r["distance_m"]:
            bits.append(f"{r['distance_m'] / 1000:.2f} km")
        if r["tss"] is not None:
            bits.append(f"TSS {float(r['tss']):.0f}")
        out[r["id"]] = " · ".join(str(b) for b in bits if b)
    return out


def stage_notion_push(report: SyncReport, client=None) -> None:
    """Upsert this week's (and next week's) sessions and the week rows into Notion.

    Skips cleanly when Notion isn't configured, the same shape as the calendar stage: a surface
    that isn't set up shouldn't fail a sync.
    """
    from tri.settings import get_settings

    settings = get_settings()
    if not settings.notion_configured:
        report.add(StageResult("notion push", SKIPPED, "not configured"))
        return

    from tri.commands.plan_week import load_athlete_config
    from tri.library.loader import load_library
    from tri.notion import sessions as notion_sessions
    from tri.notion import weeks as notion_weeks
    from tri.notion.client import NotionError, NotionNotConfigured

    try:
        context = _notion_context(settings)
        push_client, sessions_ds, weeks_ds = context
        client = client or push_client

        project_root = Path(__file__).parent.parent.parent.parent
        lookup = dict(load_library(project_root / "library"))
        config = load_athlete_config()

        details = []
        for week_monday in _sync_window(report.as_of):
            plan_id = plan_store.plan_id_for(week_monday)
            stored = plan_store.load_plan(plan_id)
            if not stored:
                continue

            pushed = notion_sessions.upsert_sessions(
                client, sessions_ds, stored, lookup, config,
                actuals=_actual_lines(plan_id),
            )
            plan_store.update_notion_sync(pushed.page_ids, pushed.snapshots)

            week_row = plan_store.load_plan_week(plan_id)
            page_id = notion_weeks.upsert_week(
                client, weeks_ds, _week_facts(plan_id, week_monday, stored, report),
                page_id=week_row.notion_page_id if week_row else None,
            )
            plan_store.upsert_plan_week(plan_id, notion_page_id=page_id)
            details.append(f"{plan_id}: {pushed.created} created, {pushed.patched} updated")

        report.add(StageResult(
            "notion push", OK, "; ".join(details) or "no stored plan to push"
        ))
    except (NotionError, NotionNotConfigured) as e:
        # A Notion failure must not cost the rest of the sync: the plan is already saved.
        report.add(StageResult("notion push", FAILED, str(e)))
        log.warning("Notion push failed (%s)", e)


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
