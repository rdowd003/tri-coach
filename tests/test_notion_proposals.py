"""Proposal bookkeeping: signatures, staleness, wording, and the store.

The pure parts are tested directly; the store parts use the `db` fixture's transaction.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import text

from tri.notion import proposals as pr
from tri.planner import plan_store
from tri.planner.plan_store import StoredSession

MONDAY = date(2099, 1, 5)
PLAN_ID = "2099-W02"


def _stored(day="wednesday", offset=2, **kw) -> StoredSession:
    base = dict(
        id=1, plan_id=PLAN_ID, day_date=MONDAY + timedelta(days=offset), day=day,
        time_of_day="am", sport="run", session_key=f"{PLAN_ID.lower()}-{day}-run",
        short_id="xqbekfy", workout_id="run_easy_z2_30", status="planned",
    )
    base.update(kw)
    return StoredSession(**base)


# === trigger signature (amendment 1) ===

def test_signature_is_stable_regardless_of_order():
    a = pr.trigger_signature(["k1", "k2"], [("k3", date(2099, 1, 8))])
    b = pr.trigger_signature(["k2", "k1"], [("k3", date(2099, 1, 8))])
    assert a == b


def test_signature_changes_when_a_skip_is_added():
    before = pr.trigger_signature(["k1"], [])
    after = pr.trigger_signature(["k1", "k2"], [])
    assert before != after


def test_signature_changes_when_a_requested_date_changes():
    before = pr.trigger_signature([], [("k1", date(2099, 1, 8))])
    after = pr.trigger_signature([], [("k1", date(2099, 1, 9))])
    assert before != after


def test_signature_ignores_blanks():
    assert pr.trigger_signature(["k1", None], [("k2", None)]) == pr.trigger_signature(["k1"], [])


def test_empty_signature_is_stable():
    assert pr.trigger_signature([], []) == pr.trigger_signature([], [])


# === baseline (amendment 4) ===

def test_baseline_changes_with_a_date_a_workout_or_a_status():
    base = [_stored()]
    original = pr.baseline_hash(base)
    assert pr.baseline_hash([_stored(offset=4)]) != original          # date moved
    assert pr.baseline_hash([_stored(workout_id="run_long_60")]) != original
    assert pr.baseline_hash([_stored(status="completed")]) != original


def test_baseline_is_order_independent():
    a, b = _stored(day="wednesday"), _stored(day="saturday", offset=5, id=2)
    assert pr.baseline_hash([a, b]) == pr.baseline_hash([b, a])


# === staleness (amendment 4) ===

def _proposal_changing(days: list[int], arrangement: list[int] = None) -> pr.Proposal:
    """A proposal that changes `days`, over an arrangement covering `arrangement` days."""
    arrangement = arrangement if arrangement is not None else days
    return pr.Proposal(
        plan_id=PLAN_ID, as_of=MONDAY,
        sessions=[{"day": "x", "day_date": (MONDAY + timedelta(days=d)).isoformat(),
                   "time_of_day": "am", "sport": "run", "workout_id": None}
                  for d in arrangement],
        changed_dates=[(MONDAY + timedelta(days=d)).isoformat() for d in days],
        texts={"page_1": "Drop"},
    )


def test_a_proposal_changing_only_the_future_is_not_stale():
    """Age alone doesn't matter: computed yesterday, still applies to today onwards."""
    proposal = _proposal_changing([2, 3])
    assert proposal.touches_past_day(MONDAY + timedelta(days=2)) is False


def test_a_proposal_changing_a_past_day_is_stale():
    proposal = _proposal_changing([1, 3])
    assert proposal.touches_past_day(MONDAY + timedelta(days=2)) is True


def test_untouched_past_sessions_in_the_arrangement_do_not_make_it_stale():
    """The arrangement is the whole week. Only the days the proposal *changes* count — otherwise
    a Tuesday sync would discard a proposal that merely rearranges the weekend."""
    proposal = _proposal_changing([5, 6], arrangement=[0, 1, 2, 5, 6])
    assert proposal.touches_past_day(MONDAY + timedelta(days=2)) is False


def test_a_move_reset_counts_as_a_changed_day():
    """Resetting a row's date is a change to that day, so it must not be scheduled in the past."""
    proposal = pr.Proposal(plan_id=PLAN_ID, as_of=MONDAY, sessions=[],
                           move_resets={"page_1": MONDAY.isoformat()},
                           changed_dates=[MONDAY.isoformat()])
    assert proposal.touches_past_day(MONDAY + timedelta(days=1)) is True


# === empty diff (amendment 5) ===

def test_a_proposal_with_nothing_in_it_is_empty():
    assert pr.Proposal(plan_id=PLAN_ID, as_of=MONDAY).is_empty is True


def test_a_proposal_with_text_or_additions_is_not_empty():
    assert pr.Proposal(plan_id=PLAN_ID, as_of=MONDAY, texts={"p": "Drop"}).is_empty is False
    assert pr.Proposal(plan_id=PLAN_ID, as_of=MONDAY, additions=["Sat swim"]).is_empty is False


# === wording ===

def test_move_text_reads_like_a_sentence():
    assert pr.move_text(date(2026, 12, 5)) == "Move to Sat 12/05"
    assert pr.move_text(date(2026, 12, 3)) == "Move to Thu 12/03"


def test_move_text_warns_about_a_dropped_strength_class():
    text_ = pr.move_text(date(2026, 12, 3), strength_conflict="Strength · Lower Body")
    assert text_ == "Move to Thu 12/03 — drops Strength · Lower Body"


def test_drop_and_swap_text():
    assert pr.drop_text() == "Drop"
    assert pr.swap_text("Z2 — 45 min") == "Swap to Z2 — 45 min"


# === strength conflict and pin slot ===

def test_strength_conflict_is_detected_on_the_target_day():
    thursday = MONDAY + timedelta(days=3)
    sessions = [_stored(day="thursday", offset=3, sport="strength", is_strength=True,
                        strength_class="lower_body", workout_id=None, id=2)]
    assert pr.strength_conflict_label(sessions, thursday) == "Strength · Lower Body"
    assert pr.strength_conflict_label(sessions, MONDAY) is None


def test_pin_slot_avoids_displacing_an_existing_session():
    thursday = MONDAY + timedelta(days=3)
    busy = [_stored(day="thursday", offset=3, sport="strength", is_strength=True,
                    time_of_day="am", id=2)]
    assert pr.pin_slot(busy, thursday) == "pm"
    assert pr.pin_slot([], thursday) == "am"


def test_pin_slot_falls_back_to_am_when_pm_is_taken():
    thursday = MONDAY + timedelta(days=3)
    busy = [_stored(day="thursday", offset=3, time_of_day="pm", id=2)]
    assert pr.pin_slot(busy, thursday) == "am"


# === serialisation round trip ===

def test_session_round_trip(tmp_path):
    from pathlib import Path

    from tri.library.loader import load_library
    from tri.planner.scheduler import PlannedSession

    library = load_library(Path(__file__).parent.parent / "library")
    workout = next(w for w in library.values() if w.sport == "run")
    original = PlannedSession(day="saturday", day_date=date(2026, 12, 5), time_of_day="pm",
                              sport="run", workout=workout, note="pinned by owner")

    payload = pr.serialize_session(original)
    restored = pr.deserialize_session(payload, dict(library))

    assert restored.day == "saturday"
    assert restored.day_date == date(2026, 12, 5)
    assert restored.time_of_day == "pm"
    assert restored.workout.id == workout.id
    assert restored.note == "pinned by owner"


def test_proposal_json_round_trip():
    proposal = pr.Proposal(
        plan_id=PLAN_ID, as_of=MONDAY, sessions=[{"day": "monday"}],
        texts={"page_1": "Drop"}, move_resets={"page_2": "2099-01-07"},
        carries=[{"from_session_key": "k"}], additions=["Sat swim"],
        signature="sig", baseline="base", summary="1 moved",
    )
    row = {"plan_id": PLAN_ID, "as_of": MONDAY, "proposal": proposal.to_json()}
    restored = pr.Proposal.from_row(row)

    assert restored.signature == "sig" and restored.baseline == "base"
    assert restored.texts == {"page_1": "Drop"}
    assert restored.additions == ["Sat swim"]
    assert restored.summary == "1 moved"


# === the store (DB-backed) ===

def test_save_and_load_awaiting(db):
    proposal = pr.Proposal(plan_id=PLAN_ID, as_of=MONDAY, texts={"p": "Drop"},
                           signature="sig1", summary="1 dropped")
    pid = plan_store.save_proposal(PLAN_ID, MONDAY, proposal.to_json(), proposal.summary,
                                   session=db)

    row = plan_store.load_awaiting_proposal(PLAN_ID, session=db)
    assert row["id"] == pid and row["status"] == "awaiting"
    assert pr.Proposal.from_row(row).signature == "sig1"


def test_only_one_awaiting_proposal_per_week(db):
    plan_store.save_proposal(PLAN_ID, MONDAY, {"signature": "a"}, session=db)
    with pytest.raises(Exception):
        plan_store.save_proposal(PLAN_ID, MONDAY, {"signature": "b"}, session=db)


def test_resolving_frees_the_week(db):
    first = plan_store.save_proposal(PLAN_ID, MONDAY, {"signature": "a"}, session=db)
    plan_store.resolve_proposal(first, pr.STATUS_DISCARDED, session=db)

    assert plan_store.load_awaiting_proposal(PLAN_ID, session=db) is None
    second = plan_store.save_proposal(PLAN_ID, MONDAY, {"signature": "b"}, session=db)
    assert second != first


def test_last_discarded_proposal_is_readable(db):
    """How a discard is honoured: its signature is compared before proposing again."""
    pid = plan_store.save_proposal(PLAN_ID, MONDAY, {"signature": "sig1"}, session=db)
    plan_store.resolve_proposal(pid, pr.STATUS_DISCARDED, session=db)

    last = plan_store.load_last_proposal(PLAN_ID, status=pr.STATUS_DISCARDED, session=db)
    assert last["id"] == pid
    assert pr.Proposal.from_row(last).signature == "sig1"


def test_resolve_records_a_reason(db):
    pid = plan_store.save_proposal(PLAN_ID, MONDAY, {"signature": "a"}, session=db)
    plan_store.resolve_proposal(pid, pr.STATUS_DISCARDED, summary="discarded by owner",
                                session=db)
    row = plan_store.load_last_proposal(PLAN_ID, session=db)
    assert row["summary"] == "discarded by owner"
    assert row["resolved_at"] is not None


# === carrying a page across a move (amendment 3) ===

@pytest.fixture
def two_rows(db):
    """Two stored sessions: one with a Notion page and feedback, one bare."""
    from pathlib import Path

    from tri.library.loader import load_library
    from tri.planner.scheduler import PlannedSession, WeekPlan

    library = load_library(Path(__file__).parent.parent / "library")
    run = next(w for w in library.values() if w.sport == "run")
    swim = next(w for w in library.values() if w.sport == "swim")
    plan_store.save_plan(WeekPlan(week_of=MONDAY, targets=None, sessions=[
        PlannedSession(day="wednesday", day_date=MONDAY + timedelta(days=2),
                       time_of_day="am", sport="run", workout=run),
        PlannedSession(day="saturday", day_date=MONDAY + timedelta(days=5),
                       time_of_day="am", sport="swim", workout=swim),
    ]), session=db)
    rows = plan_store.load_plan(PLAN_ID, session=db)
    source = next(r for r in rows if r.sport == "run")
    dest = next(r for r in rows if r.sport == "swim")

    plan_store.update_notion_sync({source.id: "page_run"}, {source.id: {"Date": "2099-01-07"}},
                                  session=db)
    plan_store.upsert_session_feedback(source.id, rpe=6, feel="good", notes="felt fine",
                                       session=db)
    return source, dest


def test_page_and_feedback_follow_the_session(db, two_rows):
    source, dest = two_rows
    carried, displaced = plan_store.carry_notion_link(source.id, dest.id, session=db)

    assert carried == "page_run"
    assert displaced is None
    rows = {r.id: r for r in plan_store.load_plan(PLAN_ID, session=db)}
    assert rows[dest.id].notion_page_id == "page_run"
    assert rows[source.id].notion_page_id is None        # no longer mirrored
    assert rows[dest.id].notion_pushed == {"Date": "2099-01-07"}

    feedback = plan_store.load_session_feedback(PLAN_ID, session=db)
    assert dest.id in feedback and feedback[dest.id]["notes"] == "felt fine"
    assert source.id not in feedback


def test_carrying_replaces_feedback_already_on_the_destination(db, two_rows):
    source, dest = two_rows
    plan_store.upsert_session_feedback(dest.id, rpe=3, notes="stale", session=db)

    plan_store.carry_notion_link(source.id, dest.id, session=db)

    count = db.execute(text("""
        SELECT count(*) FROM planning.session_feedback WHERE session_id = :id
    """), {"id": dest.id}).scalar_one()
    assert count == 1
    assert plan_store.load_session_feedback(PLAN_ID, session=db)[dest.id]["notes"] == "felt fine"


def test_carrying_nothing_is_a_no_op(db, two_rows):
    source, dest = two_rows
    assert plan_store.carry_notion_link(dest.id, source.id, session=db) == (None, None)


def test_the_destination_s_own_page_is_displaced_not_silently_lost(db, two_rows):
    """A session moved back onto a slot that was mirrored before: the moved session's page wins,
    and the page it displaces is returned so the caller can archive it."""
    source, dest = two_rows
    plan_store.update_notion_sync({dest.id: "page_old_swim"}, session=db)

    carried, displaced = plan_store.carry_notion_link(source.id, dest.id, session=db)

    assert carried == "page_run"
    assert displaced == "page_old_swim"
    rows = {r.id: r for r in plan_store.load_plan(PLAN_ID, session=db)}
    assert rows[dest.id].notion_page_id == "page_run"
    assert rows[source.id].notion_page_id is None


# === summary line (Weeks "Sync result") ===

def test_summary_names_the_added_sessions():
    counts = {"moved": 1, "dropped": 0, "swapped": 0, "added": 2}
    additions = ["Sat am run · Recovery jog 25", "Sun swim · Easy 1500"]
    assert pr.summarize(counts, additions) == (
        "1 moved, added: Sat am run · Recovery jog 25 / Sun swim · Easy 1500"
    )


def test_summary_without_additions_keeps_the_counts():
    assert pr.summarize({"moved": 1, "dropped": 2, "swapped": 0, "added": 0}, []) == (
        "1 moved, 2 dropped"
    )
    assert pr.summarize({"moved": 0, "dropped": 0, "swapped": 0, "added": 0}, []) == "no change"
