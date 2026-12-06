"""`tri notion poll`: the scheduled check behind the Sync button (09:00, 13:00, 19:30).

Everything is faked: the Notion transport records calls, sync.sh is a callable, the plan_runs
read is a callable, and the notifier collects messages. No live Notion, no Garmin, no Postgres.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest
from sqlalchemy.exc import OperationalError

from tri import runlock
from tri.commands import notion as poll_mod
from tri.notion import schema as sc
from tri.notion.client import NotionClient

TUESDAY = date(2026, 12, 1)            # 2026-W49; next week is 2026-W50
SUNDAY = date(2026, 12, 6)             # still 2026-W49
NOW = datetime(2026, 12, 1, 18, 5, tzinfo=timezone.utc)


class Settings:
    notion_configured = True
    notion_token = "ntn_test"
    notion_weeks_ds_id = "weeks_ds"
    notion_weeks_db_id = "weeks_db"
    notion_sessions_db_id = "sessions_db"
    notion_sessions_ds_id = "sessions_ds"


class Transport:
    """Records every Notion call. `ticked` is the query's answer; `fail` makes calls fail."""

    def __init__(self, ticked=(), fail_query=None, fail_patch=None):
        self.calls = []
        self.ticked = list(ticked)
        self.fail_query = fail_query
        self.fail_patch = fail_patch

    def __call__(self, method, url, body, headers):
        self.calls.append({"method": method, "url": url, "body": body})
        if url.endswith("/query"):
            if self.fail_query:
                return self.fail_query
            return 200, {"results": [{"id": p, "properties": {}} for p in self.ticked],
                         "has_more": False}
        if method == "PATCH" and self.fail_patch:
            return self.fail_patch
        return 200, {"id": "patched"}

    def patches(self):
        return [c for c in self.calls if c["method"] == "PATCH"]


def _client(transport):
    return NotionClient(token="ntn_test", transport=transport, min_interval=0,
                        sleep=lambda s: None)


@pytest.fixture
def world(tmp_path):
    """Default collaborators for poll(); tests override what they need."""
    state = {"runs": 0, "exit": 0, "error": "", "summary": "ingest: 2 activities; notion push: ok",
             "notified": []}

    def run_sync():
        state["runs"] += 1
        return state["exit"], state["error"]

    def read_summary(since):
        if isinstance(state["summary"], Exception):
            raise state["summary"]
        return state["summary"]

    state["kwargs"] = dict(
        settings=Settings(),
        lock_held=lambda: False,
        run_sync=run_sync,
        read_summary_since=read_summary,
        now=lambda: NOW,
        notifier=lambda title, message: state["notified"].append((title, message)),
        stamp=tmp_path / "config-error",
    )
    return state


def _poll(world, transport, today=TUESDAY, **overrides):
    kwargs = {**world["kwargs"], **overrides}
    return poll_mod.poll(today, client=_client(transport), **kwargs)


def _props(patch):
    return patch["body"]["properties"]


def _result_text(patch):
    return _props(patch)[sc.WEEK_SYNC_RESULT]["rich_text"][0]["text"]["content"]


# === the idle path ===

def test_idle_is_one_notion_read_and_nothing_else(world, monkeypatch):
    """No box ticked: one query, no writes, no sync, no Postgres, no Garmin, no Google."""
    import tri.db
    from tri.calendar import auth
    from tri.ingest import garmin_client

    def forbidden(*a, **kw):
        raise AssertionError("the idle poll touched something it must not")

    monkeypatch.setattr(tri.db, "get_engine", forbidden)
    monkeypatch.setattr(tri.db, "db_session", forbidden)
    monkeypatch.setattr(garmin_client, "get_client", forbidden)
    monkeypatch.setattr(auth, "get_credentials", forbidden)

    transport = Transport(ticked=[])
    result = poll_mod.poll(
        TUESDAY, client=_client(transport),
        **{**world["kwargs"], "read_summary_since": forbidden, "now": forbidden},
    )

    assert result.status == "idle"
    assert len(transport.calls) == 1 and transport.calls[0]["url"].endswith("/query")
    assert world["runs"] == 0
    assert world["notified"] == []


def test_the_query_names_this_week_and_next(world):
    transport = Transport()
    _poll(world, transport)
    body = transport.calls[0]["body"]
    assert "/data_sources/weeks_ds/query" in transport.calls[0]["url"]
    assert body["filter"]["and"][0] == {
        "property": sc.WEEK_SYNC_REQUESTED, "checkbox": {"equals": True}}
    assert [f["title"]["starts_with"] for f in body["filter"]["and"][1]["or"]] == [
        "2026-W49", "2026-W50"]


def test_a_sunday_still_means_this_week_and_next(world):
    transport = Transport()
    _poll(world, transport, today=SUNDAY)
    names = [f["title"]["starts_with"] for f in transport.calls[0]["body"]["filter"]["and"][1]["or"]]
    assert names == ["2026-W49", "2026-W50"]


def test_not_configured_contacts_nothing(world):
    class Off(Settings):
        notion_configured = False

    transport = Transport(ticked=["page_w49"])
    result = _poll(world, transport, settings=Off())
    assert result.status == "not configured"
    assert transport.calls == [] and world["runs"] == 0


# === a running sync ===

def test_a_held_lock_skips_before_any_notion_call(world):
    transport = Transport(ticked=["page_w49"])
    result = _poll(world, transport, lock_held=lambda: True)
    assert result.status == "busy"
    assert transport.calls == [] and world["runs"] == 0


def test_the_real_lock_is_what_the_poll_checks(world, sync_lock_in_tmp):
    transport = Transport(ticked=["page_w49"])
    kwargs = {k: v for k, v in world["kwargs"].items() if k != "lock_held"}
    with runlock.hold():
        result = poll_mod.poll(TUESDAY, client=_client(transport), **kwargs)
    assert result.status == "busy" and transport.calls == []


def test_losing_the_lock_race_ticks_the_box_again(world):
    world["exit"] = runlock.EXIT_BUSY
    transport = Transport(ticked=["page_w49"])
    result = _poll(world, transport)

    assert result.status == "lost race"
    first, last = transport.patches()
    assert _props(first)[sc.WEEK_SYNC_REQUESTED] == {"checkbox": False}
    assert _props(last)[sc.WEEK_SYNC_REQUESTED] == {"checkbox": True}
    assert _result_text(last) == poll_mod.WAITING
    assert world["notified"] == []


# === a ticked box ===

@pytest.mark.parametrize("ticked", [["page_w49"], ["page_w50"], ["page_w49", "page_w50"]])
def test_a_tick_runs_one_sync_and_clears_every_ticked_row(world, ticked):
    transport = Transport(ticked=ticked)
    result = _poll(world, transport)

    assert world["runs"] == 1
    assert result.status == "ran" and result.exit_code == 0
    patches = transport.patches()
    # Cleared before the run ("running…"), then the outcome after.
    assert len(patches) == 2 * len(ticked)
    before, after = patches[:len(ticked)], patches[len(ticked):]
    assert [p["url"].rsplit("/", 1)[1] for p in after] == ticked
    for p in before:
        assert _props(p)[sc.WEEK_SYNC_REQUESTED] == {"checkbox": False}
        assert _result_text(p) == poll_mod.RUNNING
    for p in after:
        assert _props(p)[sc.WEEK_SYNC_REQUESTED] == {"checkbox": False}
        assert _props(p)[sc.WEEK_LAST_SYNC] == sc.datetime_value(NOW)
        assert _result_text(p) == "ok: ingest: 2 activities; notion push: ok"


def test_the_box_is_cleared_before_sync_runs(world):
    transport = Transport(ticked=["page_w49"])

    def run_sync():
        assert len(transport.patches()) == 1, "the box must be cleared before the run"
        return 0, ""

    _poll(world, transport, run_sync=run_sync)


def test_a_failed_sync_still_clears_the_box_and_records_why(world):
    world["exit"] = 1
    world["summary"] = "FAILED at ingest; ingest: garmin ingest failed (Failed to retrieve social profile)"
    transport = Transport(ticked=["page_w49"])
    result = _poll(world, transport)

    last = transport.patches()[-1]
    assert _props(last)[sc.WEEK_SYNC_REQUESTED] == {"checkbox": False}
    assert _result_text(last) == (
        "failed: ingest: garmin ingest failed (Failed to retrieve social profile)")
    assert result.exit_code == 1
    assert world["notified"] == [], "tri sync already notified; the poll must not repeat it"


def test_postgres_down_in_the_summary_gets_the_docker_hint(world):
    world["exit"] = 1
    world["summary"] = ("FAILED at ingest; ingest: database unreachable "
                        "((psycopg.OperationalError) connection refused)")
    transport = Transport(ticked=["page_w49"])
    _poll(world, transport)
    assert _result_text(transport.patches()[-1]) == (
        "failed: Postgres not reachable, is Docker running?")


def test_postgres_down_when_reading_the_outcome_gets_the_docker_hint(world):
    """Postgres down means sync couldn't write its plan_runs row and the poll can't read it."""
    world["exit"] = 1
    world["summary"] = OperationalError("SELECT 1", {}, Exception("connection refused"))
    transport = Transport(ticked=["page_w49"])
    _poll(world, transport)
    assert _result_text(transport.patches()[-1]) == poll_mod.POSTGRES_DOWN


def test_a_failure_with_no_plan_runs_row_points_at_the_log(world):
    world["exit"] = 1
    world["summary"] = None
    transport = Transport(ticked=["page_w49"])
    _poll(world, transport)
    assert _result_text(transport.patches()[-1]) == (
        "failed: sync.sh exited 1, see data/logs/sync.log")


@pytest.mark.parametrize("error", ["sync timed out after 30 min", "/x/scripts/sync.sh not found"])
def test_timeout_or_missing_sync_sh_clears_records_and_notifies(world, error):
    world["exit"], world["error"] = None, error
    transport = Transport(ticked=["page_w49"])
    result = _poll(world, transport)

    assert _result_text(transport.patches()[-1]) == f"failed: {error}"
    assert _props(transport.patches()[-1])[sc.WEEK_SYNC_REQUESTED] == {"checkbox": False}
    assert len(world["notified"]) == 1 and error in world["notified"][0][1]
    assert result.exit_code == 1


def test_a_long_result_is_truncated(world):
    world["summary"] = "x" * 5000
    transport = Transport(ticked=["page_w49"])
    _poll(world, transport)
    assert len(_result_text(transport.patches()[-1])) == poll_mod.RESULT_LIMIT


# === Notion trouble ===

@pytest.mark.parametrize("failure", [(0, {"code": "network", "message": "timed out"}),
                                     (503, {"message": "unavailable"}),
                                     (429, {"message": "slow down"})])
def test_notion_unreachable_exits_quietly(world, failure):
    transport = Transport(ticked=["page_w49"], fail_query=failure)
    result = _poll(world, transport)
    assert result.status == "unreachable" and result.exit_code == 0
    assert world["runs"] == 0 and world["notified"] == []


def test_a_network_exception_from_the_transport_is_unreachable(world):
    def transport(method, url, body, headers):
        raise TimeoutError("read timed out")

    result = poll_mod.poll(TUESDAY, client=_client(transport), **world["kwargs"])
    assert result.status == "unreachable" and world["notified"] == []


@pytest.mark.parametrize("status", [401, 403, 404])
def test_a_config_error_notifies_at_most_once_a_day(world, status):
    transport = Transport(fail_query=(status, {"message": "nope"}))
    first = _poll(world, transport)
    _poll(world, transport)
    assert first.status == "config error" and first.exit_code == 1
    assert len(world["notified"]) == 1

    _poll(world, transport, today=date(2026, 12, 2))
    assert len(world["notified"]) == 2


def test_notion_down_while_clearing_runs_no_sync(world):
    transport = Transport(ticked=["page_w49"], fail_patch=(503, {"message": "down"}))
    result = _poll(world, transport)
    assert result.status == "unreachable"
    assert world["runs"] == 0


def test_notion_down_after_the_sync_notifies(world):
    transport = Transport(ticked=["page_w49"])
    calls = {"n": 0}
    real = transport.__call__

    def flaky(method, url, body, headers):
        if method == "PATCH":
            calls["n"] += 1
            if calls["n"] > 1:      # the clear worked; the outcome write doesn't
                transport.calls.append({"method": method, "url": url, "body": body})
                return 503, {"message": "down"}
        return real(method, url, body, headers)

    result = poll_mod.poll(TUESDAY, client=_client(flaky), **world["kwargs"])
    assert world["runs"] == 1
    assert result.status == "write failed"
    assert len(world["notified"]) == 1


def test_a_missing_data_source_id_falls_back_to_discovery(world):
    class NoDs(Settings):
        notion_weeks_ds_id = ""

    def transport(method, url, body, headers):
        transport.calls.append(url)
        if "/databases/" in url:
            return 200, {"data_sources": [{"id": "found_ds"}]}
        return 200, {"results": [], "has_more": False}
    transport.calls = []

    result = poll_mod.poll(TUESDAY, client=_client(transport),
                           **{**world["kwargs"], "settings": NoDs()})
    assert result.status == "idle"
    assert len(transport.calls) == 2 and "found_ds" in transport.calls[1]


# === the real sync.sh runner ===

def test_run_sync_sh_reports_the_exit_code(tmp_path):
    script = tmp_path / "sync.sh"
    script.write_text("#!/bin/sh\n[ \"$TRI_NON_INTERACTIVE\" = 1 ] || exit 9\nexit 3\n")
    script.chmod(0o755)
    assert poll_mod.run_sync_sh(script) == (3, "")


def test_run_sync_sh_missing(tmp_path):
    code, error = poll_mod.run_sync_sh(tmp_path / "nope.sh")
    assert code is None and "not found" in error


def test_run_sync_sh_kills_the_whole_group_on_timeout(tmp_path):
    marker = tmp_path / "child-survived"
    script = tmp_path / "sync.sh"
    # The grandchild stands in for `tri sync`: it must die with the wrapper.
    script.write_text(f"#!/bin/sh\n(sleep 1; touch {marker}) &\nsleep 30\n")
    script.chmod(0o755)
    code, error = poll_mod.run_sync_sh(script, timeout=0.3)
    assert code is None and "timed out" in error
    import time
    time.sleep(1.5)
    assert not marker.exists()


# === the command ===

def test_poll_cmd_prints_one_line_and_exits_with_the_result(monkeypatch, capsys):
    import typer

    monkeypatch.setattr(poll_mod, "poll", lambda today: poll_mod.PollResult("idle", "nothing"))
    with pytest.raises(typer.Exit) as e:
        poll_mod.poll_cmd(as_of="2026-12-01")
    assert e.value.exit_code == 0
    out = capsys.readouterr().out.strip().splitlines()
    assert len(out) == 1 and out[0].endswith("poll: idle — nothing")
