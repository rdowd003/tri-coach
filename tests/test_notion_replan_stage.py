"""The proposal lifecycle in `stage_replan`: propose, leave alone, apply, discard.

Notion is a fake client throughout. The plan lives in a real transaction so "nothing is written
to planned_sessions until approval" is checked against the database rather than a mock.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest
import yaml

from tri.commands import sync
from tri.notion import proposals as pr
from tri.notion import schema as sc
from tri.notion import sessions as ns
from tri.planner import plan_store

PROJECT_ROOT = Path(__file__).parent.parent
MONDAY = date(2099, 1, 5)          # ISO 2099-W02, far from real data
PLAN_ID = "2099-W02"
WEEKS_DS = "weeks_ds"


class FakeNotion:
    """Records page writes; answers week queries from `flags`."""

    def __init__(self, page_id="page_week", sync_requested=False, approve=False,
                 replan_state=sc.REPLAN_NONE):
        self.page_id = page_id
        self.flags = {
            sc.WEEK_SYNC_REQUESTED: {"checkbox": sync_requested},
            sc.WEEK_APPROVE_REPLAN: {"checkbox": approve},
            sc.WEEK_REPLAN: {"select": {"name": replan_state}},
        }
        self.updates = []

    # the subset of NotionClient the stage uses
    def query(self, data_source_id, filter_=None, sorts=None, page_size=100, start_cursor=None):
        return {"results": [{"id": self.page_id, "properties": self.flags}], "has_more": False}

    def iter_query(self, *a, **kw):
        return iter(self.query(*a, **kw)["results"])

    def update_page(self, page_id, properties=None, in_trash=None):
        self.updates.append((page_id, properties or {}))
        return {"id": page_id}

    def create_page(self, *a, **kw):
        raise AssertionError("the replan stage must not create Notion pages")

    def data_source_id(self, database_id):
        return WEEKS_DS

    # helpers for assertions
    def props_written(self, page_id):
        merged = {}
        for pid, props in self.updates:
            if pid == page_id:
                merged.update(props)
        return merged

    def proposed_texts(self):
        return {
            pid: sc.read_rich_text(props[sc.SESSION_PROPOSED])
            for pid, props in self.updates if sc.SESSION_PROPOSED in props
        }

    def dates_written(self):
        return {
            pid: props[sc.SESSION_DATE]["date"]
            for pid, props in self.updates if sc.SESSION_DATE in props
        }


@pytest.fixture
def athlete_config():
    with open(PROJECT_ROOT / "config" / "athlete.yaml") as f:
        return yaml.safe_load(f)


@pytest.fixture
def notion_ready(monkeypatch):
    """Make the stage believe Notion is configured, with a fake client."""
    fake = FakeNotion()

    class Settings:
        notion_configured = True
        notion_sessions_ds_id = "sessions_ds"
        notion_weeks_ds_id = WEEKS_DS
        notion_sessions_db_id = "db1"
        notion_weeks_db_id = "db2"
        notion_token = "ntn_test"

    monkeypatch.setattr("tri.settings.get_settings", lambda: Settings())
    monkeypatch.setattr("tri.notion.client.client_from_settings", lambda *a, **kw: fake)
    return fake


@pytest.fixture
def week(db, monkeypatch):
    """A stored week with a skipped Wednesday run, each row linked to a Notion page."""
    from tri.library.loader import load_library
    from tri.planner.scheduler import PlannedSession, WeekPlan

    library = load_library(PROJECT_ROOT / "library")
    run = next(w for w in library.values() if w.sport == "run" and w.duration_min <= 45)
    swim = next(w for w in library.values() if w.sport == "swim")
    bike = next(w for w in library.values() if w.sport == "bike" and w.duration_min <= 60)

    sessions = [
        PlannedSession(day="monday", day_date=MONDAY, time_of_day="am", sport="bike",
                       workout=bike),
        PlannedSession(day="wednesday", day_date=MONDAY + timedelta(days=2), time_of_day="am",
                       sport="run", workout=run),
        PlannedSession(day="saturday", day_date=MONDAY + timedelta(days=5), time_of_day="am",
                       sport="swim", workout=swim),
    ]
    plan_store.save_plan(WeekPlan(week_of=MONDAY, targets=None, sessions=sessions), session=db)

    rows = plan_store.load_plan(PLAN_ID, session=db)
    plan_store.update_notion_sync(
        {r.id: f"page_{r.sport}" for r in rows},
        {r.id: {sc.SESSION_DATE: r.day_date.isoformat(),
                sc.SESSION_STATUS: sc.STATUS_PLANNED} for r in rows},
        session=db,
    )
    # Route the stage's own plan_store calls into this transaction.
    for name in ("load_plan", "load_awaiting_proposal", "load_last_proposal", "save_proposal",
                 "resolve_proposal", "upsert_plan_week", "acknowledge_notion_date",
                 "carry_notion_link", "save_plan", "load_session_feedback"):
        original = getattr(plan_store, name)
        monkeypatch.setattr(
            plan_store, name,
            lambda *a, _f=original, **kw: _f(*a, **{**kw, "session": db}),
        )
    return plan_store.load_plan(PLAN_ID, session=db)


def _skip(db, rows, sport="run"):
    row = next(r for r in rows if r.sport == sport)
    plan_store.update_status_from_owner(row.id, "skipped", session=db)
    return row


def _report(as_of=MONDAY, moves=None):
    report = sync.SyncReport(as_of=as_of)
    report.move_requests = moves or []
    return report


def _run_stage(report, fake, monkeypatch):
    """Run the stage for PLAN_ID's week only."""
    monkeypatch.setattr(sync, "_sync_window", lambda as_of: [MONDAY])
    sync.stage_replan(report, client=fake)
    return report.stages[-1]


# === proposing ===

def test_a_skip_raises_a_proposal_without_touching_the_plan(db, week, notion_ready, monkeypatch):
    _skip(db, week)
    before = {r.id: (r.day_date, r.workout_id) for r in plan_store.load_plan(PLAN_ID, session=db)}

    stage = _run_stage(_report(), notion_ready, monkeypatch)

    assert stage.status == sync.OK
    assert "awaiting approval" in stage.detail
    after = {r.id: (r.day_date, r.workout_id) for r in plan_store.load_plan(PLAN_ID, session=db)}
    assert after == before, "planned_sessions must not change before approval"

    row = plan_store.load_awaiting_proposal(PLAN_ID, session=db)
    assert row is not None and row["status"] == "awaiting"


def test_the_week_is_set_to_awaiting_approval(db, week, notion_ready, monkeypatch):
    _skip(db, week)
    _run_stage(_report(), notion_ready, monkeypatch)

    written = notion_ready.props_written("page_week")
    assert written[sc.WEEK_REPLAN] == {"select": {"name": sc.REPLAN_AWAITING}}


def test_no_proposal_when_nothing_is_disturbed(db, week, notion_ready, monkeypatch):
    stage = _run_stage(_report(), notion_ready, monkeypatch)
    assert stage.detail == "nothing to propose"
    assert plan_store.load_awaiting_proposal(PLAN_ID, session=db) is None
    assert notion_ready.proposed_texts() == {}


def test_a_second_sync_leaves_the_proposal_alone(db, week, notion_ready, monkeypatch):
    _skip(db, week)
    _run_stage(_report(), notion_ready, monkeypatch)
    first_id = plan_store.load_awaiting_proposal(PLAN_ID, session=db)["id"]
    notion_ready.updates.clear()

    stage = _run_stage(_report(), notion_ready, monkeypatch)

    assert stage.detail.endswith("proposal awaiting approval (unchanged)")
    assert plan_store.load_awaiting_proposal(PLAN_ID, session=db)["id"] == first_id
    assert notion_ready.proposed_texts() == {}, "no text rewritten"


# === amendment 5: no proposal when the diff is empty ===

def test_no_proposal_when_the_rearrangement_changes_nothing(db, week, notion_ready, monkeypatch):
    """A skip the scheduler can't improve on shouldn't nag the owner."""
    monkeypatch.setattr(pr, "build", lambda **kw: pr.Proposal(plan_id=PLAN_ID, as_of=MONDAY))
    _skip(db, week)

    stage = _run_stage(_report(), notion_ready, monkeypatch)

    assert "nothing to change" in stage.detail
    assert plan_store.load_awaiting_proposal(PLAN_ID, session=db) is None


# === amendment 1: a discarded proposal is not rebuilt ===

def test_a_discarded_proposal_is_not_rebuilt_for_the_same_triggers(
    db, week, notion_ready, monkeypatch
):
    _skip(db, week)
    _run_stage(_report(), notion_ready, monkeypatch)

    notion_ready.flags[sc.WEEK_REPLAN] = {"select": {"name": sc.REPLAN_DISCARDED}}
    stage = _run_stage(_report(), notion_ready, monkeypatch)
    assert "discarded by owner" in stage.detail

    # Same triggers, next sync: nothing comes back.
    notion_ready.flags[sc.WEEK_REPLAN] = {"select": {"name": sc.REPLAN_DISCARDED}}
    stage = _run_stage(_report(), notion_ready, monkeypatch)
    assert "not rebuilt" in stage.detail
    assert plan_store.load_awaiting_proposal(PLAN_ID, session=db) is None


def test_a_new_trigger_gets_a_fresh_proposal_after_a_discard(db, week, notion_ready, monkeypatch):
    _skip(db, week)
    _run_stage(_report(), notion_ready, monkeypatch)
    notion_ready.flags[sc.WEEK_REPLAN] = {"select": {"name": sc.REPLAN_DISCARDED}}
    _run_stage(_report(), notion_ready, monkeypatch)

    # A second skip changes the signature.
    rows = plan_store.load_plan(PLAN_ID, session=db)
    _skip(db, rows, sport="swim")
    notion_ready.flags[sc.WEEK_REPLAN] = {"select": {"name": sc.REPLAN_NONE}}

    stage = _run_stage(_report(), notion_ready, monkeypatch)
    assert "awaiting approval" in stage.detail
    assert plan_store.load_awaiting_proposal(PLAN_ID, session=db) is not None


# === discard housekeeping, including amendment 2 ===

def test_discarding_clears_the_proposed_text(db, week, notion_ready, monkeypatch):
    _skip(db, week)
    _run_stage(_report(), notion_ready, monkeypatch)
    pages_with_text = set(notion_ready.proposed_texts())
    notion_ready.updates.clear()

    notion_ready.flags[sc.WEEK_REPLAN] = {"select": {"name": sc.REPLAN_DISCARDED}}
    _run_stage(_report(), notion_ready, monkeypatch)

    cleared = notion_ready.proposed_texts()
    assert set(cleared) >= pages_with_text
    assert all(value == "" for value in cleared.values())
    written = notion_ready.props_written("page_week")
    assert written[sc.WEEK_REPLAN] == {"select": {"name": sc.REPLAN_DISCARDED}}
    assert written[sc.WEEK_APPROVE_REPLAN] == {"checkbox": False}


def test_discarding_a_move_resets_the_notion_date_and_pending_state(
    db, week, notion_ready, monkeypatch
):
    """Amendment 2: the row must stop showing a date the plan will never have."""
    run_row = next(r for r in week if r.sport == "run")
    new_date = run_row.day_date + timedelta(days=3)

    from tri.notion.pull import SessionEdit

    edit = SessionEdit(session_id=run_row.id, page_id="page_run", short_id=run_row.short_id,
                       label="wednesday run", new_date=new_date)
    plan_store.acknowledge_notion_date(run_row.id, run_row.notion_pushed, new_date, session=db)

    _run_stage(_report(moves=[(PLAN_ID, edit)]), notion_ready, monkeypatch)
    assert plan_store.load_awaiting_proposal(PLAN_ID, session=db) is not None
    notion_ready.updates.clear()

    notion_ready.flags[sc.WEEK_REPLAN] = {"select": {"name": sc.REPLAN_DISCARDED}}
    _run_stage(_report(moves=[]), notion_ready, monkeypatch)

    # The plan's date went back to Notion...
    assert notion_ready.dates_written().get("page_run") == {
        "start": run_row.day_date.isoformat()
    }
    # ...and the pending-move state is gone, so the push resumes owning Date.
    from tri.notion.pull import has_pending_move

    reloaded = next(r for r in plan_store.load_plan(PLAN_ID, session=db) if r.id == run_row.id)
    assert has_pending_move(reloaded) is False


# === amendment 4: staleness ===

def test_a_proposal_is_discarded_when_the_plan_changes_underneath(
    db, week, notion_ready, monkeypatch
):
    _skip(db, week)
    _run_stage(_report(), notion_ready, monkeypatch)

    # Something else moves the plan: a different session completes.
    swim = next(r for r in plan_store.load_plan(PLAN_ID, session=db) if r.sport == "swim")
    plan_store.update_status_from_owner(swim.id, "completed", session=db)

    stage = _run_stage(_report(), notion_ready, monkeypatch)
    assert "changed underneath" in stage.detail


def _store_crafted_proposal(db, rows, changed_dates):
    """A proposal whose arrangement is today's plan, changing only `changed_dates`.

    Built by hand so the staleness rule can be tested on its own, without depending on which
    days the scheduler happens to rearrange.
    """
    proposal = pr.Proposal(
        plan_id=PLAN_ID, as_of=MONDAY,
        sessions=[{
            "day": r.day, "day_date": r.day_date.isoformat(), "time_of_day": r.time_of_day,
            "sport": r.sport, "workout_id": r.workout_id, "strength_class": r.strength_class,
            "is_strength": r.is_strength, "is_test": r.is_test, "is_race_sim": r.is_race_sim,
            "is_rest": r.is_rest, "note": r.note,
        } for r in rows],
        texts={"page_run": "Drop"},
        changed_dates=[d.isoformat() for d in changed_dates],
        signature="crafted", baseline=pr.baseline_hash(rows), summary="1 dropped",
    )
    return plan_store.save_proposal(PLAN_ID, MONDAY, proposal.to_json(), proposal.summary,
                                    session=db)


def test_a_proposal_from_yesterday_still_applies_today(db, week, notion_ready, monkeypatch):
    """Amendment 4: age is not staleness. Only a past day it would change counts."""
    rows = plan_store.load_plan(PLAN_ID, session=db)
    _store_crafted_proposal(db, rows, [MONDAY + timedelta(days=5)])   # changes Saturday only

    notion_ready.flags[sc.WEEK_APPROVE_REPLAN] = {"checkbox": True}
    stage = _run_stage(_report(as_of=MONDAY + timedelta(days=1)), notion_ready, monkeypatch)

    assert "applied" in stage.detail


def test_a_crafted_proposal_changing_a_past_day_is_discarded(db, week, notion_ready, monkeypatch):
    rows = plan_store.load_plan(PLAN_ID, session=db)
    _store_crafted_proposal(db, rows, [MONDAY])                       # changes Monday

    notion_ready.flags[sc.WEEK_APPROVE_REPLAN] = {"checkbox": True}
    stage = _run_stage(_report(as_of=MONDAY + timedelta(days=1)), notion_ready, monkeypatch)

    assert "already past" in stage.detail


def test_a_proposal_touching_a_past_day_is_discarded(db, week, notion_ready, monkeypatch):
    _skip(db, week)
    _run_stage(_report(as_of=MONDAY), notion_ready, monkeypatch)

    # A week later, the Monday session it would rearrange is history.
    stage = _run_stage(_report(as_of=MONDAY + timedelta(days=7)), notion_ready, monkeypatch)
    assert "already past" in stage.detail


# === approval ===

def test_nothing_is_applied_without_the_tick(db, week, notion_ready, monkeypatch):
    _skip(db, week)
    before = {r.session_key: r.day_date for r in plan_store.load_plan(PLAN_ID, session=db)}
    _run_stage(_report(), notion_ready, monkeypatch)
    after = {r.session_key: r.day_date for r in plan_store.load_plan(PLAN_ID, session=db)}
    assert after == before


def test_ticking_approve_applies_the_proposal(db, week, notion_ready, monkeypatch):
    _skip(db, week)
    _run_stage(_report(), notion_ready, monkeypatch)
    notion_ready.updates.clear()

    notion_ready.flags[sc.WEEK_APPROVE_REPLAN] = {"checkbox": True}
    stage = _run_stage(_report(), notion_ready, monkeypatch)

    assert stage.status == sync.OK and "applied" in stage.detail
    row = plan_store.load_last_proposal(PLAN_ID, session=db)
    assert row["status"] == "applied"

    written = notion_ready.props_written("page_week")
    assert written[sc.WEEK_REPLAN] == {"select": {"name": sc.REPLAN_APPLIED}}
    assert written[sc.WEEK_APPROVE_REPLAN] == {"checkbox": False}
    assert all(v == "" for v in notion_ready.proposed_texts().values())


def test_applying_twice_is_a_no_op(db, week, notion_ready, monkeypatch):
    _skip(db, week)
    _run_stage(_report(), notion_ready, monkeypatch)
    notion_ready.flags[sc.WEEK_APPROVE_REPLAN] = {"checkbox": True}
    _run_stage(_report(), notion_ready, monkeypatch)

    stage = _run_stage(_report(), notion_ready, monkeypatch)
    assert "already applied for these triggers" in stage.detail
    assert plan_store.load_awaiting_proposal(PLAN_ID, session=db) is None


def test_a_tick_with_nothing_awaiting_just_clears_the_box(db, week, notion_ready, monkeypatch):
    notion_ready.flags[sc.WEEK_APPROVE_REPLAN] = {"checkbox": True}
    _run_stage(_report(), notion_ready, monkeypatch)

    assert notion_ready.props_written("page_week")[sc.WEEK_APPROVE_REPLAN] == {"checkbox": False}


# === amendment 3: the page follows the session ===

def test_an_approved_move_carries_the_page_and_the_feedback(db, week, notion_ready, monkeypatch):
    run_row = next(r for r in week if r.sport == "run")
    plan_store.upsert_session_feedback(run_row.id, rpe=6, notes="felt fine", session=db)
    new_date = run_row.day_date + timedelta(days=3)

    from tri.notion.pull import SessionEdit

    edit = SessionEdit(session_id=run_row.id, page_id="page_run", short_id=run_row.short_id,
                       label="wednesday run", new_date=new_date)
    plan_store.acknowledge_notion_date(run_row.id, run_row.notion_pushed, new_date, session=db)
    _run_stage(_report(moves=[(PLAN_ID, edit)]), notion_ready, monkeypatch)

    proposal = pr.Proposal.from_row(plan_store.load_awaiting_proposal(PLAN_ID, session=db))
    if not proposal.carries:
        pytest.skip("the scheduler did not honour the move; carry path covered by unit tests")

    notion_ready.flags[sc.WEEK_APPROVE_REPLAN] = {"checkbox": True}
    _run_stage(_report(), notion_ready, monkeypatch)

    rows = plan_store.load_plan(PLAN_ID, session=db)
    holders = [r for r in rows if r.notion_page_id == "page_run"]
    assert len(holders) == 1, "exactly one row may own the page"
    assert holders[0].day_date == new_date, "the page followed the session to its new day"

    feedback = plan_store.load_session_feedback(PLAN_ID, session=db)
    assert feedback[holders[0].id]["notes"] == "felt fine"
    assert notion_ready.updates, "the page was patched, not recreated"


# === an applied proposal suppresses only while the plan still matches it ===

def test_an_applied_proposal_suppresses_while_the_plan_is_unchanged(
    db, week, notion_ready, monkeypatch
):
    _skip(db, week)
    _run_stage(_report(), notion_ready, monkeypatch)
    notion_ready.flags[sc.WEEK_APPROVE_REPLAN] = {"checkbox": True}
    _run_stage(_report(), notion_ready, monkeypatch)

    notion_ready.flags[sc.WEEK_APPROVE_REPLAN] = {"checkbox": False}
    stage = _run_stage(_report(), notion_ready, monkeypatch)

    assert "already applied for these triggers; plan unchanged since" in stage.detail
    assert plan_store.load_awaiting_proposal(PLAN_ID, session=db) is None


def test_the_same_triggers_propose_again_once_the_plan_moves(db, week, notion_ready, monkeypatch):
    """The 2026-W49 dead end: a hand recovery changed the plan, but the applied proposal kept
    suppressing the same request, so the move could never be acted on again."""
    _skip(db, week)
    _run_stage(_report(), notion_ready, monkeypatch)
    notion_ready.flags[sc.WEEK_APPROVE_REPLAN] = {"checkbox": True}
    _run_stage(_report(), notion_ready, monkeypatch)
    notion_ready.flags[sc.WEEK_APPROVE_REPLAN] = {"checkbox": False}

    # Something changes the plan underneath — exactly what the recovery did by hand.
    rows = plan_store.load_plan(PLAN_ID, session=db)
    plan_store.update_status_from_owner(rows[0].id, "skipped", session=db)

    stage = _run_stage(_report(), notion_ready, monkeypatch)

    assert "awaiting approval" in stage.detail
    assert plan_store.load_awaiting_proposal(PLAN_ID, session=db) is not None


def test_a_proposal_applied_without_a_baseline_does_not_suppress(db, week, notion_ready,
                                                                 monkeypatch):
    """Rows applied before `applied_baseline` existed (proposal 178) can't be compared, so they
    must not block a rebuild."""
    rows = plan_store.load_plan(PLAN_ID, session=db)
    _skip(db, rows)
    signature = pr.trigger_signature(
        [r.session_key for r in plan_store.load_plan(PLAN_ID, session=db)
         if r.status == "skipped"], [],
    )
    legacy = plan_store.save_proposal(PLAN_ID, MONDAY, {"signature": signature}, session=db)
    plan_store.resolve_proposal(legacy, pr.STATUS_APPLIED, session=db)

    stage = _run_stage(_report(), notion_ready, monkeypatch)
    assert "awaiting approval" in stage.detail


# === a move request never ends with the date left changed ===

def _pending_move(db, rows, days=3):
    """Put a row in the state a pull leaves behind: snapshot date ahead of the plan's."""
    row = next(r for r in rows if r.sport == "run")
    new_date = row.day_date + timedelta(days=days)
    plan_store.acknowledge_notion_date(row.id, row.notion_pushed, new_date, session=db)
    return row, new_date


def test_a_pending_move_is_picked_up_without_a_fresh_pull(db, week, notion_ready, monkeypatch):
    """The pull acknowledges a date change, so a later run sees no edit. The request is still
    durable state and must be read back from the plan."""
    row, new_date = _pending_move(db, week)

    stage = _run_stage(_report(moves=[]), notion_ready, monkeypatch)

    assert "awaiting approval" in stage.detail
    proposal = pr.Proposal.from_row(plan_store.load_awaiting_proposal(PLAN_ID, session=db))
    assert proposal.carries or proposal.texts


def test_a_suppressed_move_resets_the_notion_date(db, week, notion_ready, monkeypatch):
    """Suppression must not leave the owner's date in Notion with nothing behind it."""
    row, new_date = _pending_move(db, week)
    signature = pr.trigger_signature([], [(row.session_key, new_date)])
    applied = plan_store.save_proposal(
        PLAN_ID, MONDAY,
        {"signature": signature,
         "applied_baseline": pr.baseline_hash(plan_store.load_plan(PLAN_ID, session=db))},
        session=db,
    )
    plan_store.resolve_proposal(applied, pr.STATUS_APPLIED, session=db)
    notion_ready.updates.clear()

    stage = _run_stage(_report(moves=[]), notion_ready, monkeypatch)

    assert "move request reverted" in stage.detail
    assert notion_ready.dates_written().get("page_run") == {"start": row.day_date.isoformat()}

    from tri.notion.pull import has_pending_move

    reloaded = next(r for r in plan_store.load_plan(PLAN_ID, session=db) if r.id == row.id)
    assert has_pending_move(reloaded) is False


def test_a_move_to_a_past_day_is_reverted_with_a_reason(db, week, notion_ready, monkeypatch):
    row, _ = _pending_move(db, week, days=-1)   # yesterday, relative to the session
    notion_ready.updates.clear()

    stage = _run_stage(_report(as_of=row.day_date, moves=[]), notion_ready, monkeypatch)

    assert "already past" in stage.detail
    assert notion_ready.dates_written().get("page_run") == {"start": row.day_date.isoformat()}


def test_an_empty_rearrangement_reverts_the_move(db, week, notion_ready, monkeypatch):
    row, _ = _pending_move(db, week)
    monkeypatch.setattr(pr, "build", lambda **kw: pr.Proposal(plan_id=PLAN_ID, as_of=MONDAY))
    notion_ready.updates.clear()

    stage = _run_stage(_report(moves=[]), notion_ready, monkeypatch)

    assert "move request reverted" in stage.detail
    assert notion_ready.dates_written().get("page_run") == {"start": row.day_date.isoformat()}


def test_a_move_request_never_ends_as_nothing_to_propose(db, week, notion_ready, monkeypatch):
    """The failure mode this closes: 'nothing to propose' with the date still changed."""
    _pending_move(db, week)
    stage = _run_stage(_report(moves=[]), notion_ready, monkeypatch)
    assert stage.detail != "nothing to propose"
    assert "2099-W02" in stage.detail


# === the round trip: A -> B -> A keeps one page throughout ===

def test_a_move_there_and_back_keeps_one_page(db, week, notion_ready, monkeypatch):
    """2026-W49 test C: moving the run to Saturday and back crossed two pages, because the carry
    resolved its source row by `session_key` — which two rows on one day share — and the vacated
    slot's leftover page was still there to be adopted.

    One page, the same id throughout, correct title, date and status at each end.
    """
    run_row = next(r for r in week if r.sport == "run")
    original_page = run_row.notion_page_id
    original_date = run_row.day_date
    saturday = MONDAY + timedelta(days=5)

    def _page_holder():
        """Follow the page, not "the run": a sparse week also gets gap-filling runs added."""
        return next((r for r in plan_store.load_plan(PLAN_ID, session=db)
                     if r.notion_page_id == original_page), None)

    def _move_to(target, row):
        plan_store.acknowledge_notion_date(row.id, row.notion_pushed or {}, target, session=db)
        _run_stage(_report(moves=[]), notion_ready, monkeypatch)
        notion_ready.flags[sc.WEEK_APPROVE_REPLAN] = {"checkbox": True}
        stage = _run_stage(_report(moves=[]), notion_ready, monkeypatch)
        notion_ready.flags[sc.WEEK_APPROVE_REPLAN] = {"checkbox": False}
        return stage

    # --- there ---
    stage = _move_to(saturday, run_row)
    assert "applied" in stage.detail, stage.detail

    moved = _page_holder()
    assert moved is not None, "the page must follow the session, not stay behind"
    assert moved.day_date == saturday
    assert moved.sport == "run" and moved.status == "planned"

    # --- and back ---
    stage = _move_to(original_date, moved)
    assert "applied" in stage.detail, stage.detail

    back = _page_holder()
    assert back is not None, "the page came back with the session"
    assert back.day_date == original_date
    assert back.sport == "run" and back.status == "planned"

    # One live row owns that page, and no other row holds it.
    rows = plan_store.load_plan(PLAN_ID, session=db)
    holders = [r for r in rows if r.notion_page_id == original_page]
    assert len(holders) == 1
    assert holders[0].status == "planned"

    # The properties the push would write for it describe Wednesday, planned, on the right date.
    props = ns.session_properties(back, None)
    assert props[sc.SESSION_STATUS] == {"select": {"name": sc.STATUS_PLANNED}}
    assert props[sc.SESSION_DATE] == {"date": {"start": original_date.isoformat()}}
    assert "Wed" in sc.read_title({"title": [
        {"plain_text": props[sc.SESSION_TITLE]["title"][0]["text"]["content"]}]})
    assert back.short_id == run_row.short_id, "the Session ID is the slot's, and it came back"
    assert back.id == run_row.id or back.day == run_row.day


def test_the_round_trip_leaves_no_second_page_to_adopt(db, week, notion_ready, monkeypatch):
    """After the round trip, any row that still exists for the vacated slot must hold no page —
    otherwise the next push can adopt it through the shared Session ID."""
    run_row = next(r for r in week if r.sport == "run")
    saturday = MONDAY + timedelta(days=5)

    original_page = run_row.notion_page_id
    for target in (saturday, run_row.day_date):
        current = next(r for r in plan_store.load_plan(PLAN_ID, session=db)
                       if r.notion_page_id == original_page)
        plan_store.acknowledge_notion_date(current.id, current.notion_pushed or {}, target,
                                           session=db)
        _run_stage(_report(moves=[]), notion_ready, monkeypatch)
        notion_ready.flags[sc.WEEK_APPROVE_REPLAN] = {"checkbox": True}
        _run_stage(_report(moves=[]), notion_ready, monkeypatch)
        notion_ready.flags[sc.WEEK_APPROVE_REPLAN] = {"checkbox": False}

    rows = plan_store.load_plan(PLAN_ID, session=db)
    holders = [r for r in rows if r.notion_page_id == original_page]
    assert len(holders) == 1, "exactly one row owns the page"
    assert holders[0].status == "planned"
    # No superseded run row keeps a page to be adopted through the shared Session ID.
    assert all(r.notion_page_id is None
               for r in rows if r.sport == "run" and r.status == "moved")


def test_the_sync_result_names_what_a_proposal_adds(db, week, notion_ready, monkeypatch):
    """Added sessions have no Notion row to carry the proposed text, so the line names them."""
    _skip(db, week)
    stage = _run_stage(_report(), notion_ready, monkeypatch)

    row = plan_store.load_awaiting_proposal(PLAN_ID, session=db)
    additions = row["proposal"]["additions"]
    assert additions, "the sparse fixture week should gain sessions"
    assert "added: " in stage.detail
    for label in additions:
        assert label in stage.detail
        assert label.split()[0] in {"Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"}
