"""Tests for `tri sync` (Phase 4 step 2).

The stages are real; what they talk to is faked — no Garmin, no Google, no DB except for the
fingerprint SQL test, which runs inside the `db` fixture's transaction.
"""

from __future__ import annotations

import dataclasses
from datetime import date, datetime, timedelta

import pytest
import typer
from sqlalchemy import text

from tri.commands import sync
from tri.planner import plan_store
from tri.planner.plan_store import StoredSession

# A Tuesday, so "last week's plan" has past days in it.
TUESDAY = date(2026, 12, 1)
THIS_WEEK = plan_store.plan_id_for(date(2026, 11, 30))
LAST_WEEK = plan_store.plan_id_for(date(2026, 11, 23))


def _session(plan_id: str, day_date: date, sport: str = "swim", status: str = "planned",
             row_id: int = 1) -> StoredSession:
    return StoredSession(
        id=row_id, plan_id=plan_id, day_date=day_date, day=day_date.strftime("%A").lower(),
        time_of_day="am", sport=sport, status=status,
    )


@pytest.fixture
def store(monkeypatch):
    """Fake plan_store: in-memory plans, recorded reconcile calls, recorded plan_runs rows."""
    state = {"plans": {}, "reconciled": [], "runs": [], "pushed": []}

    def load_plan(plan_id, session=None):
        return [dataclasses.replace(s) for s in state["plans"].get(plan_id, [])]

    def reconcile_status(plan_id, as_of, session=None):
        state["reconciled"].append((plan_id, as_of))
        for s in state["plans"].get(plan_id, []):
            if s.status == "planned" and s.day_date < as_of:
                s.status = "completed"

    def log_run(**kwargs):
        state["runs"].append(kwargs)
        return 7

    monkeypatch.setattr(sync.plan_store, "load_plan", load_plan)
    monkeypatch.setattr(sync.plan_store, "reconcile_status", reconcile_status)
    monkeypatch.setattr(sync.plan_store, "log_run", log_run)
    return state


@pytest.fixture
def ingest(monkeypatch):
    """Fake Garmin ingest + fingerprint. `calls` records what ran; `changed` toggles new data."""
    from tri.ingest import activities, weight, wellness

    # "last" is the last successful ingest plan_store reports; the day before TUESDAY gives the
    # 3-day minimum window, which most tests assume.
    state = {"calls": [], "changed": False, "raise": None, "last": TUESDAY - timedelta(days=1)}

    def _fake(name, result):
        def inner(start, end, *a, **kw):
            state["calls"].append((name, start, end))
            if state["raise"]:
                raise state["raise"]
            return result
        return inner

    monkeypatch.setattr(activities, "ingest_activities", _fake("activities", 2))
    monkeypatch.setattr(wellness, "ingest_wellness", _fake("wellness", 3))
    monkeypatch.setattr(weight, "ingest_weight", _fake("weight", 1))

    fingerprints = iter(["before", "after"])

    def fingerprint(since, until):
        return next(fingerprints) if state["changed"] else "same"

    monkeypatch.setattr(sync, "data_fingerprint", fingerprint)
    monkeypatch.setattr(sync.plan_store, "last_successful_ingest", lambda session=None: state["last"])
    return state


@pytest.fixture
def rebuilds(monkeypatch):
    """Fake metrics/analytics rebuilds, recording whether they ran."""
    from tri.analytics import rebuild as analytics_rebuild
    from tri.metrics import load, tss

    state = {"calls": []}
    monkeypatch.setattr(tss, "recompute_all_tss", lambda: state["calls"].append("tss") or 5)
    monkeypatch.setattr(load, "rebuild_all",
                        lambda: (state["calls"].append("load"), {"daily_load": 10})[1])
    monkeypatch.setattr(analytics_rebuild, "rebuild_all",
                        lambda: (state["calls"].append("analytics"), {"fct_daily": 20})[1])
    return state


@pytest.fixture
def no_push(monkeypatch):
    """Fake the calendar push so no Google call is attempted."""
    from tri.commands import plan_week

    state = {"calls": []}
    monkeypatch.setattr(plan_week, "_maybe_push_calendar",
                        lambda plan_id, config, **kw: state["calls"].append(plan_id))
    monkeypatch.setattr(plan_week, "load_athlete_config", lambda: {})
    return state


def _statuses(report) -> dict:
    return {s.name: s.status for s in report.stages}


# === stage order and reporting ===

def test_stage_order(store, ingest, rebuilds, no_push):
    report = sync.run_sync(TUESDAY)
    assert [s.name for s in report.stages] == [
        "ingest", "notion pull", "reconcile", "metrics", "analytics", "replan",
        "calendar push", "notion push", "garmin push",
    ]


def test_remaining_stubs_say_which_step_owns_them(store, ingest, rebuilds, no_push):
    report = sync.run_sync(TUESDAY)
    assert _statuses(report)["garmin push"] == sync.STUB     # step 4


def test_notion_pull_skips_when_not_configured(store, ingest, rebuilds, no_push):
    """Same shape as the push: an unconfigured surface skips rather than failing the sync."""
    report = sync.run_sync(TUESDAY)
    stage = next(s for s in report.stages if s.name == "notion pull")
    assert stage.status == sync.SKIPPED
    assert stage.detail == "not configured"


def test_notion_push_skips_when_not_configured(store, ingest, rebuilds, no_push):
    """The conftest no_network guard keeps notion_configured False, which is also what a
    machine without a token sees: the stage skips rather than failing the sync."""
    report = sync.run_sync(TUESDAY)
    stage = next(s for s in report.stages if s.name == "notion push")
    assert stage.status == sync.SKIPPED
    assert stage.detail == "not configured"


# === ingest window ===

def test_ingest_window_is_at_least_three_days(store, ingest, rebuilds, no_push):
    sync.run_sync(TUESDAY)
    assert ingest["calls"] == [
        ("activities", TUESDAY - timedelta(days=3), TUESDAY),
        ("wellness", TUESDAY - timedelta(days=3), TUESDAY),
        ("weight", TUESDAY - timedelta(days=3), TUESDAY),
    ]


def test_ingest_window_reaches_back_to_the_last_ingest(store, ingest, rebuilds, no_push):
    """A week without syncing: the window starts on the last ingest's day, so no day is lost."""
    ingest["last"] = TUESDAY - timedelta(days=9)
    report = sync.run_sync(TUESDAY)
    assert {start for _, start, _ in ingest["calls"]} == {TUESDAY - timedelta(days=9)}
    assert f"since {(TUESDAY - timedelta(days=9)).isoformat()}" in report.stages[0].detail


def test_ingest_window_is_capped_at_thirty_days(store, ingest, rebuilds, no_push):
    ingest["last"] = TUESDAY - timedelta(days=90)
    sync.run_sync(TUESDAY)
    assert {start for _, start, _ in ingest["calls"]} == {TUESDAY - timedelta(days=30)}


def test_no_ingest_on_record_takes_the_full_thirty_days(store, ingest, rebuilds, no_push):
    ingest["last"] = None
    sync.run_sync(TUESDAY)
    assert {start for _, start, _ in ingest["calls"]} == {TUESDAY - timedelta(days=30)}


def test_explicit_days_overrides_the_window(store, ingest, rebuilds, no_push):
    ingest["last"] = TUESDAY - timedelta(days=20)
    sync.run_sync(TUESDAY, days=5)
    assert {start for _, start, _ in ingest["calls"]} == {TUESDAY - timedelta(days=5)}


@pytest.mark.parametrize("gap, expected", [(0, 3), (1, 3), (3, 3), (4, 4), (30, 30), (31, 30)])
def test_ingest_window_days_clamps(gap, expected):
    assert sync.ingest_window_days(TUESDAY, TUESDAY - timedelta(days=gap)) == expected


def test_skip_ingest_contacts_nothing(store, ingest, rebuilds, no_push):
    report = sync.run_sync(TUESDAY, skip_ingest=True)
    assert ingest["calls"] == []
    assert _statuses(report)["ingest"] == sync.SKIPPED
    assert rebuilds["calls"] == []  # nothing ingested, so nothing to rebuild


# === the conditional rebuild ===

def test_metrics_skipped_when_nothing_new(store, ingest, rebuilds, no_push):
    ingest["changed"] = False
    report = sync.run_sync(TUESDAY)
    assert report.new_data is False
    assert rebuilds["calls"] == []
    assert _statuses(report)["metrics"] == sync.SKIPPED
    assert _statuses(report)["analytics"] == sync.SKIPPED


def test_metrics_run_when_new_data_arrived(store, ingest, rebuilds, no_push):
    ingest["changed"] = True
    report = sync.run_sync(TUESDAY)
    assert report.new_data is True
    assert rebuilds["calls"] == ["tss", "load", "analytics"]
    assert _statuses(report)["metrics"] == sync.OK
    assert _statuses(report)["analytics"] == sync.OK


# === reconcile ===

def test_reconcile_covers_last_and_current_week(store, ingest, rebuilds, no_push):
    store["plans"][LAST_WEEK] = [_session(LAST_WEEK, date(2026, 11, 29), row_id=1)]
    store["plans"][THIS_WEEK] = [_session(THIS_WEEK, date(2026, 11, 30), row_id=2)]

    report = sync.run_sync(TUESDAY)

    assert store["reconciled"] == [(LAST_WEEK, TUESDAY), (THIS_WEEK, TUESDAY)]
    assert report.sessions_changed == 2


def test_reconcile_skips_plans_that_do_not_exist(store, ingest, rebuilds, no_push):
    store["plans"][THIS_WEEK] = [_session(THIS_WEEK, date(2026, 11, 30))]
    sync.run_sync(TUESDAY)
    assert store["reconciled"] == [(THIS_WEEK, TUESDAY)]


def test_reconcile_reports_nothing_to_settle(store, ingest, rebuilds, no_push):
    store["plans"][THIS_WEEK] = [_session(THIS_WEEK, date(2026, 12, 5))]  # still in the future
    report = sync.run_sync(TUESDAY)
    assert report.sessions_changed == 0
    assert "nothing to settle" in next(s for s in report.stages if s.name == "reconcile").detail


# === replan stage is detection only ===

def test_replan_reports_candidates_without_a_notion_surface(store, ingest, rebuilds, no_push):
    """No Notion means no way to approve a proposal, so the stage says what it sees and stops."""
    store["plans"][THIS_WEEK] = [
        _session(THIS_WEEK, date(2026, 11, 30), status="skipped", row_id=1),
        _session(THIS_WEEK, date(2026, 12, 2), status="planned", row_id=2),
    ]
    report = sync.run_sync(TUESDAY)
    replan = next(s for s in report.stages if s.name == "replan")
    assert replan.status == sync.SKIPPED
    assert f"1 skipped in {THIS_WEEK}" in replan.detail
    assert "no Notion surface" in replan.detail


# === push ===

def test_calendar_push_runs_for_the_current_week(store, ingest, rebuilds, no_push):
    store["plans"][THIS_WEEK] = [_session(THIS_WEEK, date(2026, 12, 2))]
    report = sync.run_sync(TUESDAY)
    assert no_push["calls"] == [THIS_WEEK]
    assert _statuses(report)["calendar push"] == sync.OK


def test_calendar_push_skipped_without_a_plan(store, ingest, rebuilds, no_push):
    report = sync.run_sync(TUESDAY)
    assert no_push["calls"] == []
    assert _statuses(report)["calendar push"] == sync.SKIPPED


def test_calendar_push_skipped_by_flag(store, ingest, rebuilds, no_push):
    store["plans"][THIS_WEEK] = [_session(THIS_WEEK, date(2026, 12, 2))]
    report = sync.run_sync(TUESDAY, no_calendar=True)
    assert no_push["calls"] == []
    assert _statuses(report)["calendar push"] == sync.SKIPPED


# === the plan_runs row ===

def test_log_run_writes_a_sync_row(store, ingest, rebuilds, no_push):
    store["plans"][THIS_WEEK] = [_session(THIS_WEEK, date(2026, 11, 30))]
    report = sync.run_sync(TUESDAY)
    sync.stage_log_run(report)

    assert len(store["runs"]) == 1
    row = store["runs"][0]
    assert row["command"] == "sync"
    assert row["plan_id"] == THIS_WEEK
    assert row["as_of"] == TUESDAY
    assert row["sessions_written"] == 1
    assert "ingest" in row["summary"] and "reconcile" in row["summary"]
    assert row["params"]["stages"]["garmin push"]["status"] == sync.STUB


def test_cmd_logs_a_row_on_success(store, ingest, rebuilds, no_push, monkeypatch):
    monkeypatch.setattr("tri.notify.notify", lambda title, message: True)
    sync.sync_cmd(as_of=TUESDAY.isoformat(), days=3, skip_ingest=False, no_calendar=True)
    assert len(store["runs"]) == 1
    assert store["runs"][0]["summary"].startswith("ingest:")


# === failure path ===

def test_ingest_failure_aborts_before_reconcile(store, ingest, rebuilds, no_push):
    ingest["raise"] = RuntimeError("MFA code required but no terminal to prompt on")
    with pytest.raises(sync.SyncAborted) as e:
        sync.run_sync(TUESDAY)
    assert e.value.stage == "ingest"
    assert store["reconciled"] == []  # plan untouched
    assert rebuilds["calls"] == []


def test_cmd_notifies_and_logs_on_failure(store, ingest, rebuilds, no_push, monkeypatch):
    notified = []
    monkeypatch.setattr("tri.notify.notify", lambda title, message: notified.append((title, message)))
    ingest["raise"] = RuntimeError("Garmin MFA required")

    with pytest.raises(typer.Exit) as e:
        sync.sync_cmd(as_of=TUESDAY.isoformat(), days=3, skip_ingest=False, no_calendar=True)

    assert e.value.exit_code == 1
    assert len(notified) == 1
    assert "tri sync failed" in notified[0][0]
    assert len(store["runs"]) == 1
    assert store["runs"][0]["summary"].startswith("FAILED at ingest")
    assert store["reconciled"] == []


def test_database_down_aborts_at_ingest(store, ingest, rebuilds, no_push, monkeypatch):
    def boom(since, until):
        raise RuntimeError("connection refused")
    monkeypatch.setattr(sync, "data_fingerprint", boom)

    with pytest.raises(sync.SyncAborted) as e:
        sync.run_sync(TUESDAY)
    assert e.value.stage == "ingest"
    assert "database unreachable" in str(e.value)


# === the fingerprint SQL (DB-backed) ===

def test_fingerprint_sql_tracks_content_not_timestamps(db):
    """New rows and edited fields change the hash; a touch of updated_at does not."""
    day = date(2099, 3, 2)
    db.execute(text("""
        INSERT INTO raw.activities (
            activity_id, activity_type, start_time_local, start_time_gmt,
            duration_sec, distance_m, raw_payload
        ) VALUES (9001, 'lap_swimming', :ts, :ts, 1800, 1500, '{}'::jsonb)
    """), {"ts": datetime.combine(day, datetime.min.time()).replace(hour=7)})

    def fp():
        return db.execute(sync._FINGERPRINT_SQL, {"since": day, "until": day}).one()

    first = fp()
    assert fp() == first  # stable

    db.execute(text("UPDATE raw.activities SET updated_at = now() WHERE activity_id = 9001"))
    assert fp() == first  # updated_at churn is not new data

    db.execute(text("UPDATE raw.activities SET duration_sec = 2400 WHERE activity_id = 9001"))
    assert fp() != first  # an edited duration is

    after_edit = fp()
    db.execute(text("""
        INSERT INTO raw.activities (
            activity_id, activity_type, start_time_local, start_time_gmt, raw_payload
        ) VALUES (9002, 'running', :ts, :ts, '{}'::jsonb)
    """), {"ts": datetime.combine(day, datetime.min.time()).replace(hour=18)})
    assert fp() != after_edit  # so is a new activity


def test_fingerprint_sql_tracks_a_pasted_tag(db):
    """A tag added on the phone must count as new data — reconcile needs the rebuild behind it."""
    day = date(2099, 3, 3)
    db.execute(text("""
        INSERT INTO raw.activities (
            activity_id, activity_type, start_time_local, start_time_gmt, raw_payload
        ) VALUES (9003, 'cycling', :ts, :ts, '{}'::jsonb)
    """), {"ts": datetime.combine(day, datetime.min.time()).replace(hour=7)})

    def fp():
        return db.execute(sync._FINGERPRINT_SQL, {"since": day, "until": day}).one()

    before = fp()
    db.execute(text("UPDATE raw.activities SET planned_workout_id = 'pabc2345' WHERE activity_id = 9003"))
    assert fp() != before


def test_fingerprint_sql_includes_wellness(db):
    day = date(2099, 3, 4)

    def fp():
        return db.execute(sync._FINGERPRINT_SQL, {"since": day, "until": day}).one()

    before = fp()
    db.execute(text("""
        INSERT INTO raw.daily_wellness (date, resting_hr, sleep_score, raw_payload)
        VALUES (:d, 48, 82, '{}'::jsonb)
    """), {"d": day})
    assert fp() != before


# === the push and replan window: this week and next ===

NEXT_WEEK = plan_store.plan_id_for(date(2026, 12, 7))


def test_calendar_push_covers_this_week_and_next(store, ingest, rebuilds, no_push):
    """A Sunday sync must put next week on the calendar, not wait until Monday."""
    store["plans"][THIS_WEEK] = [_session(THIS_WEEK, date(2026, 12, 2))]
    store["plans"][NEXT_WEEK] = [_session(NEXT_WEEK, date(2026, 12, 9))]

    report = sync.run_sync(TUESDAY)

    assert no_push["calls"] == [THIS_WEEK, NEXT_WEEK]
    assert _statuses(report)["calendar push"] == sync.OK


def test_calendar_push_never_touches_last_week(store, ingest, rebuilds, no_push):
    store["plans"][LAST_WEEK] = [_session(LAST_WEEK, date(2026, 11, 25))]
    store["plans"][THIS_WEEK] = [_session(THIS_WEEK, date(2026, 12, 2))]

    sync.run_sync(TUESDAY)

    assert LAST_WEEK not in no_push["calls"]


def test_calendar_push_pushes_next_week_alone_when_this_week_has_no_plan(
    store, ingest, rebuilds, no_push
):
    store["plans"][NEXT_WEEK] = [_session(NEXT_WEEK, date(2026, 12, 9))]
    report = sync.run_sync(TUESDAY)
    assert no_push["calls"] == [NEXT_WEEK]
    assert _statuses(report)["calendar push"] == sync.OK


def test_replan_stage_sees_next_week(store, ingest, rebuilds, no_push):
    """A session skipped in next week's plan has to show up, or a Sunday replan is blind."""
    store["plans"][NEXT_WEEK] = [
        _session(NEXT_WEEK, date(2026, 12, 9), status="skipped", row_id=9),
    ]
    report = sync.run_sync(TUESDAY)

    replan = next(s for s in report.stages if s.name == "replan")
    assert f"1 skipped in {NEXT_WEEK}" in replan.detail


def test_replan_stage_reports_both_weeks(store, ingest, rebuilds, no_push):
    store["plans"][THIS_WEEK] = [
        _session(THIS_WEEK, date(2026, 12, 2), status="skipped", row_id=1),
    ]
    store["plans"][NEXT_WEEK] = [
        _session(NEXT_WEEK, date(2026, 12, 9), status="skipped", row_id=9),
    ]
    report = sync.run_sync(TUESDAY)

    replan = next(s for s in report.stages if s.name == "replan")
    assert THIS_WEEK in replan.detail and NEXT_WEEK in replan.detail


def test_a_moved_row_is_not_a_replan_trigger(store, ingest, rebuilds, no_push):
    """A moved row is the record of a replan that already happened, not a reason for another."""
    store["plans"][THIS_WEEK] = [
        _session(THIS_WEEK, date(2026, 12, 2), status="moved", row_id=1),
    ]
    report = sync.run_sync(TUESDAY)

    replan = next(s for s in report.stages if s.name == "replan")
    assert replan.detail == "nothing skipped or moved"


def test_replan_stage_ignores_last_week(store, ingest, rebuilds, no_push):
    store["plans"][LAST_WEEK] = [
        _session(LAST_WEEK, date(2026, 11, 25), status="skipped", row_id=7),
    ]
    report = sync.run_sync(TUESDAY)

    replan = next(s for s in report.stages if s.name == "replan")
    assert replan.detail == "nothing skipped or moved"


# === last successful ingest (DB-backed) ===

def _log_sync(db, as_of, ingest_status):
    import json
    db.execute(text("""
        INSERT INTO planning.plan_runs (command, plan_id, as_of, params)
        VALUES ('sync', '2099-W10', :as_of, CAST(:params AS JSONB))
    """), {"as_of": as_of,
           "params": json.dumps({"stages": {"ingest": {"status": ingest_status}}})})


def test_last_successful_ingest_ignores_skipped_and_failed_runs(db):
    real = plan_store.last_successful_ingest(session=db)
    ok_day = date(2099, 3, 2)
    _log_sync(db, ok_day, "ok")
    _log_sync(db, ok_day + timedelta(days=1), "skipped")
    _log_sync(db, ok_day + timedelta(days=2), "failed")
    assert plan_store.last_successful_ingest(session=db) == max(d for d in (real, ok_day) if d)
