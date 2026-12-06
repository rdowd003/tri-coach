"""tri notion poll — the check behind the Sync button in Notion, at 09:00, 13:00 and 19:30.

Run by the `com.tricoach.notion-poll` launchd job (scripts/notion-poll.sh). One tick:

  1. Notion not configured                → log, exit 0.
  2. A sync is running (the sync lock)    → log, exit 0, box left ticked.
  3. One query on the Weeks data source for `Sync requested` on this week's or next week's row.
     Notion unreachable                   → log, exit 0, no notification; next tick retries.
     Nothing ticked                       → log, exit 0.
  4. Ticked: clear the box first (`Sync result` = "running…"), so a tick made during the run
     survives and a Notion outage after the run can't re-trigger Garmin on every tick.
  5. Run scripts/sync.sh. If another sync took the lock in the meantime (exit 75), tick the box
     again and stop.
  6. Write the outcome from the run's planning.plan_runs row to `Sync result` and `Last sync`.

Until step 4, nothing here touches Postgres, Garmin or Google: the idle path is one Notion read.

`tri sync` posts its own notification when it fails, so the poll doesn't repeat it. The poll
notifies only for its own problems: sync.sh missing or timed out, the outcome not written back,
or Notion refusing the token or the database (at most once a day).
"""

from __future__ import annotations

import os
import signal
import subprocess
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

import typer

from tri.logging_setup import get_logger

log = get_logger(__name__)

app = typer.Typer(no_args_is_help=True, help="Notion: the Sync button poll")

PROJECT_ROOT = Path(__file__).parent.parent.parent.parent
SYNC_SH = PROJECT_ROOT / "scripts" / "sync.sh"
#: Holds the date of the last config-error notification, so a broken token notifies once a day.
CONFIG_ERROR_STAMP = PROJECT_ROOT / "data" / "logs" / "notion-poll.config-error"

SYNC_TIMEOUT_SEC = 30 * 60
RUNNING = "running…"
WAITING = "waiting: another sync was running"
POSTGRES_DOWN = "failed: Postgres not reachable, is Docker running?"
RESULT_LIMIT = 1800

# Text in a sync summary, or in the error reading it back, that means Postgres was down.
_POSTGRES_DOWN_MARKERS = ("database unreachable", "connection refused", "could not connect",
                          "connection to server")


# === outcomes ===

@dataclass
class SyncOutcome:
    """What sync.sh did, as the poll will report it."""

    exit_code: Optional[int]               # None: never ran or timed out
    result: str                            # the `Sync result` text
    notify: Optional[str] = None           # set when the poll itself must notify

    @property
    def busy(self) -> bool:
        from tri.runlock import EXIT_BUSY
        return self.exit_code == EXIT_BUSY


@dataclass
class PollResult:
    status: str                            # not configured | busy | unreachable | config error
                                           # | idle | ran | lost race | write failed
    detail: str = ""
    pages: list = field(default_factory=list)
    exit_code: int = 0


# === the pieces the tick is built from (each one replaceable in tests) ===

def run_sync_sh(path: Path = None, timeout: float = SYNC_TIMEOUT_SEC) -> tuple[Optional[int], str]:
    """Run sync.sh in its own process group. Returns (exit code, error). A timeout kills the
    whole group, `tri sync` included, so it can't keep the lock after the poll gave up."""
    path = Path(path or SYNC_SH)
    if not path.exists():
        return None, f"{path} not found"
    env = {**os.environ, "TRI_NON_INTERACTIVE": "1"}
    try:
        proc = subprocess.Popen([str(path)], env=env, start_new_session=True,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        return None, f"could not start sync.sh ({e})"
    try:
        return proc.wait(timeout=timeout), ""
    except subprocess.TimeoutExpired:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(proc.pid, sig)
                proc.wait(timeout=10)
                break
            except (ProcessLookupError, subprocess.TimeoutExpired):
                continue
        return None, f"sync timed out after {int(timeout // 60)} min"


def last_sync_summary(since: datetime) -> Optional[str]:
    """Summary of the newest `tri sync` plan_runs row written since `since`, or None."""
    from sqlalchemy import text

    from tri.db import db_session

    with db_session() as sess:
        return sess.execute(text("""
            SELECT summary FROM planning.plan_runs
            WHERE command = 'sync' AND run_at >= :since
            ORDER BY id DESC LIMIT 1
        """), {"since": since}).scalar()


def _postgres_down(text_: str) -> bool:
    lowered = text_.lower()
    return any(marker in lowered for marker in _POSTGRES_DOWN_MARKERS)


def describe_outcome(exit_code: Optional[int], error: str,
                     read_summary: Callable[[], Optional[str]]) -> SyncOutcome:
    """Turn sync.sh's exit and its plan_runs row into the `Sync result` text."""
    from tri.runlock import EXIT_BUSY

    if exit_code is None:
        return SyncOutcome(None, f"failed: {error}", notify=error)
    if exit_code == EXIT_BUSY:
        return SyncOutcome(exit_code, WAITING)

    try:
        summary = read_summary()
    except Exception as e:
        if _postgres_down(str(e)) or "OperationalError" in type(e).__name__:
            return SyncOutcome(exit_code, POSTGRES_DOWN)
        summary = None

    if summary and _postgres_down(summary):
        return SyncOutcome(exit_code, POSTGRES_DOWN)
    if exit_code == 0:
        return SyncOutcome(0, f"ok: {summary}" if summary else "ok")
    if summary:
        # "FAILED at ingest; ingest: garmin ingest failed (…)" → the stage already names itself.
        if summary.startswith("FAILED at ") and "; " in summary:
            summary = summary.split("; ", 1)[1]
        return SyncOutcome(exit_code, f"failed: {summary}")
    return SyncOutcome(exit_code, f"failed: sync.sh exited {exit_code}, see data/logs/sync.log")


def _is_unreachable(error: Exception) -> bool:
    """Network trouble Notion may recover from by the next tick, as opposed to a config error."""
    from tri.notion.client import NotionError

    if isinstance(error, NotionError):
        return error.status == 0 or error.status == 429 or error.status >= 500
    return isinstance(error, (OSError, TimeoutError))


def _notify_config_error_once(message: str, notifier: Callable, today: date,
                              stamp: Path) -> None:
    """A token Notion refuses won't fix itself, but notifying on every tick is noise."""
    try:
        if stamp.exists() and stamp.read_text().strip() == today.isoformat():
            return
        stamp.parent.mkdir(parents=True, exist_ok=True)
        stamp.write_text(today.isoformat())
    except OSError as e:
        log.warning("Could not use the notification stamp %s (%s)", stamp, e)
    notifier("tri Notion poll needs attention", message)


# === the tick ===

def poll(
    today: date,
    *,
    settings=None,
    client=None,
    lock_held: Callable[[], bool] = None,
    run_sync: Callable[[], tuple[Optional[int], str]] = None,
    read_summary_since: Callable[[datetime], Optional[str]] = None,
    now: Callable[[], datetime] = None,
    notifier: Callable[[str, str], object] = None,
    stamp: Path = None,
) -> PollResult:
    """One tick. Every collaborator is injectable; the defaults are the real ones."""
    from tri import runlock
    from tri.notion import weeks as notion_weeks
    from tri.notion.client import NotionError, client_from_settings
    from tri.planner.plan_store import plan_id_for
    from tri.commands.sync import _sync_window

    if settings is None:
        from tri.settings import get_settings
        settings = get_settings()
    lock_held = lock_held or runlock.is_held
    run_sync = run_sync or run_sync_sh
    read_summary_since = read_summary_since or last_sync_summary
    now = now or _athlete_now
    if notifier is None:
        from tri.notify import notify as notifier
    stamp = stamp or CONFIG_ERROR_STAMP

    if not settings.notion_configured:
        return PollResult("not configured")
    if lock_held():
        return PollResult("busy", "a sync is running; box left as it is")

    plan_ids = [plan_id_for(monday) for monday in _sync_window(today)]

    def failed_notion(e: Exception, what: str) -> PollResult:
        if _is_unreachable(e):
            return PollResult("unreachable", f"{what}: {e}")
        _notify_config_error_once(f"{what}: {e}", notifier, today, stamp)
        return PollResult("config error", f"{what}: {e}", exit_code=1)

    try:
        client = client or client_from_settings(settings)
        weeks_ds = settings.notion_weeks_ds_id
        if not weeks_ds:
            log.warning("NOTION_WEEKS_DS_ID is not set; discovering it costs a second read")
            weeks_ds = client.data_source_id(settings.notion_weeks_db_id)
        ticked = notion_weeks.requested_syncs(client, weeks_ds, plan_ids)
    except (NotionError, OSError, TimeoutError) as e:
        return failed_notion(e, "Weeks query")

    if not ticked:
        return PollResult("idle", f"nothing requested ({', '.join(plan_ids)})")

    pages = [flags.page_id for flags in ticked]

    # Clear first: from here on a Notion outage can't make the next tick sync again.
    try:
        stamp_time = now()
        for page_id in pages:
            notion_weeks.clear_sync_request(client, page_id, stamp_time, RUNNING)
    except (NotionError, OSError, TimeoutError) as e:
        # Nothing has run. Whatever got cleared, the next tick sees the rest; the owner can
        # re-tick a row that was cleared.
        return failed_notion(e, "clearing Sync requested")

    # Margin for the Docker VM's clock, which stamps run_at, drifting from the Mac's.
    started = datetime.now().astimezone() - timedelta(seconds=30)
    exit_code, error = run_sync()
    outcome = describe_outcome(exit_code, error, lambda: read_summary_since(started))

    if outcome.busy:
        try:
            for page_id in pages:
                notion_weeks.restore_sync_request(client, page_id, WAITING)
        except (NotionError, OSError, TimeoutError) as e:
            notifier("tri Notion poll", f"Another sync was running and the Sync box could "
                                        f"not be re-ticked ({e}). Tick it again.")
            return PollResult("write failed", str(e), pages, exit_code=1)
        return PollResult("lost race", WAITING, pages)

    if outcome.notify:
        notifier("tri Notion poll: sync did not run", outcome.notify)

    result = outcome.result[:RESULT_LIMIT]
    try:
        finished = now()
        for page_id in pages:
            notion_weeks.clear_sync_request(client, page_id, finished, result)
    except (NotionError, OSError, TimeoutError) as e:
        notifier("tri Notion poll", f"Sync finished ({result[:80]}) but Notion could not be "
                                    f"updated: {e}")
        return PollResult("write failed", f"{result} / {e}", pages, exit_code=1)

    return PollResult("ran", result, pages, exit_code=0 if exit_code == 0 else 1)


def _athlete_now() -> datetime:
    from tri.commands.plan_week import load_athlete_config
    from tri.commands.sync import _local_now

    return _local_now(load_athlete_config())


@app.command("poll")
def poll_cmd(
    as_of: str = typer.Option(None, "--as-of", help="Treat this date as today (YYYY-MM-DD)"),
) -> None:
    """Check the Weeks database for `Sync requested`; run one sync if it's ticked. Never prompts."""
    today = date.fromisoformat(as_of) if as_of else date.today()
    result = poll(today)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"{stamp} poll: {result.status}"
    if result.detail:
        line += f" — {result.detail}"
    typer.echo(line)
    raise typer.Exit(result.exit_code)
