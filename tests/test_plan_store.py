"""Tests for tri.planner.plan_store — save/load round-trip, tracking preservation, reconcile.

All DB work happens inside the `db` fixture's transaction (rolled back at teardown), so these
never touch real plan data. They skip if Postgres isn't reachable.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

from tri.ingest.activities import CUSTOM_SENTINEL
from tri.library.loader import load_library
from tri.planner import plan_store
from tri.planner.ids import slot_code
from tri.planner.scheduler import PlannedSession, WeekPlan

PROJECT_ROOT = Path(__file__).parent.parent
LIBRARY_DIR = PROJECT_ROOT / "library"

# Far-future Monday with no real activities, so reconcile reads against raw.activities are
# isolated from live data (the `db` fixture rolls back writes but real rows are still visible).
MONDAY = date(2099, 1, 5)  # ISO 2099-W02, a Monday
PLAN_ID = "2099-W02"


@pytest.fixture(scope="module")
def library():
    return load_library(LIBRARY_DIR)


@pytest.fixture
def sample_workout(library):
    # Any real swim workout; we only need .id / .estimated_tss / .duration_min.
    return next(w for w in library.values() if w.sport == "swim")


def _day(name: str) -> date:
    days = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    return MONDAY + timedelta(days=days.index(name))


def _insert_activity(db, activity_id: int, day: date, activity_type: str,
                     planned_workout_id: str | None) -> None:
    db.execute(text("""
        INSERT INTO raw.activities (
            activity_id, activity_type, start_time_local, start_time_gmt,
            raw_payload, planned_workout_id
        ) VALUES (
            :id, :atype, :ts, :ts, '{}'::jsonb, :pwid
        )
    """), {
        "id": activity_id,
        "atype": activity_type,
        "ts": datetime.combine(day, datetime.min.time()).replace(hour=7),
        "pwid": planned_workout_id,
    })


def _make_plan(sample_workout) -> WeekPlan:
    sessions = [
        PlannedSession(
            day="wednesday", day_date=_day("wednesday"), time_of_day="pm",
            sport="swim", workout=sample_workout,
        ),
        PlannedSession(
            day="tuesday", day_date=_day("tuesday"), time_of_day="am",
            sport="strength", is_strength=True, strength_class="upper_body",
            note="Group strength class",
        ),
        PlannedSession(
            day="friday", day_date=_day("friday"), time_of_day="all_day",
            sport="rest", is_rest=True, note="Rest day.",
        ),
    ]
    return WeekPlan(week_of=MONDAY, targets=None, sessions=sessions)


def test_plan_id_for():
    assert plan_store.plan_id_for(MONDAY) == PLAN_ID


def test_save_load_roundtrip(db, sample_workout):
    plan = _make_plan(sample_workout)
    plan_store.save_plan(plan, session=db)

    stored = plan_store.load_plan(PLAN_ID, session=db)
    assert len(stored) == 3

    swim = next(s for s in stored if s.sport == "swim")
    assert swim.workout_id == sample_workout.id
    assert swim.target_tss == pytest.approx(sample_workout.estimated_tss)
    assert swim.status == "planned"
    assert swim.day == "wednesday"

    strength = next(s for s in stored if s.sport == "strength")
    assert strength.is_strength is True
    assert strength.strength_class == "upper_body"
    assert strength.workout_id is None
    assert strength.target_tss is None

    rest = next(s for s in stored if s.sport == "rest")
    assert rest.is_rest is True


def test_save_is_idempotent_upsert(db, sample_workout):
    plan = _make_plan(sample_workout)
    plan_store.save_plan(plan, session=db)
    plan_store.save_plan(plan, session=db)  # re-render
    stored = plan_store.load_plan(PLAN_ID, session=db)
    assert len(stored) == 3  # no duplicates


def test_save_preserves_tracking_columns(db, sample_workout):
    plan = _make_plan(sample_workout)
    plan_store.save_plan(plan, session=db)

    # Simulate completion + calendar sync having stamped tracking columns.
    db.execute(text("""
        UPDATE planning.planned_sessions
        SET status = 'completed', actual_activity_id = '999', calendar_event_id = 'evt_abc'
        WHERE plan_id = :pid AND sport = 'swim'
    """), {"pid": PLAN_ID})

    # Re-render with a changed note must NOT clobber tracking columns.
    plan.sessions[0].note = "edited note"
    plan_store.save_plan(plan, session=db)

    swim = next(s for s in plan_store.load_plan(PLAN_ID, session=db) if s.sport == "swim")
    assert swim.status == "completed"
    assert swim.actual_activity_id == "999"
    assert swim.calendar_event_id == "evt_abc"
    assert swim.note == "edited note"  # content still updates


def test_reconcile_completed_when_tagged(db, sample_workout):
    plan = _make_plan(sample_workout)
    plan_store.save_plan(plan, session=db)
    _insert_activity(db, 1001, _day("wednesday"), "lap_swimming", sample_workout.id)

    plan_store.reconcile_status(PLAN_ID, as_of=_day("thursday"), session=db)

    swim = next(s for s in plan_store.load_plan(PLAN_ID, session=db) if s.sport == "swim")
    assert swim.status == "completed"
    assert swim.actual_activity_id == "1001"


def test_reconcile_custom_does_not_complete_slot(db, sample_workout):
    """New behavior: a [custom] activity is intentional off-plan and does NOT complete the
    planned slot — the planned swim stays honestly 'skipped'. (Reverses the old behavior where
    the custom sentinel matched any same-day slot.)"""
    plan = _make_plan(sample_workout)
    plan_store.save_plan(plan, session=db)
    _insert_activity(db, 1002, _day("wednesday"), "lap_swimming", CUSTOM_SENTINEL)

    plan_store.reconcile_status(PLAN_ID, as_of=_day("thursday"), session=db)

    swim = next(s for s in plan_store.load_plan(PLAN_ID, session=db) if s.sport == "swim")
    assert swim.status == "skipped"
    assert swim.actual_activity_id is None


def test_reconcile_completed_by_id_code(db, sample_workout):
    """Current tag form: 'p<code>' where code == the slot's short_id → completed, not varied."""
    plan = _make_plan(sample_workout)
    plan_store.save_plan(plan, session=db)
    code = slot_code(PLAN_ID, "wednesday", "swim")
    _insert_activity(db, 1006, _day("wednesday"), "lap_swimming", f"p{code}")

    plan_store.reconcile_status(PLAN_ID, as_of=_day("thursday"), session=db)

    swim = next(s for s in plan_store.load_plan(PLAN_ID, session=db) if s.sport == "swim")
    assert swim.status == "completed"
    assert swim.actual_activity_id == "1006"
    assert swim.varied is False


def test_reconcile_variant_tag_sets_varied(db, sample_workout):
    """'pv<code>' completes the slot AND flags it varied (did the session, workout deviated)."""
    plan = _make_plan(sample_workout)
    plan_store.save_plan(plan, session=db)
    code = slot_code(PLAN_ID, "wednesday", "swim")
    _insert_activity(db, 1007, _day("wednesday"), "lap_swimming", f"pv{code}")

    plan_store.reconcile_status(PLAN_ID, as_of=_day("thursday"), session=db)

    swim = next(s for s in plan_store.load_plan(PLAN_ID, session=db) if s.sport == "swim")
    assert swim.status == "completed"
    assert swim.varied is True


def test_reconcile_typo_code_does_not_match(db, sample_workout):
    """A code with a broken check character fails validation, so it is not treated as a slot
    code and cannot silently complete a different slot — the swim is skipped."""
    plan = _make_plan(sample_workout)
    plan_store.save_plan(plan, session=db)
    code = slot_code(PLAN_ID, "wednesday", "swim")
    bad = code[:-1] + ("2" if code[-1] != "2" else "3")  # flip the check character
    _insert_activity(db, 1008, _day("wednesday"), "lap_swimming", f"p{bad}")

    plan_store.reconcile_status(PLAN_ID, as_of=_day("thursday"), session=db)

    swim = next(s for s in plan_store.load_plan(PLAN_ID, session=db) if s.sport == "swim")
    assert swim.status == "skipped"


def test_reconcile_completed_by_session_key(db, sample_workout):
    """Current tag form: an activity tagged with the slot's session key reconciles as done."""
    plan = _make_plan(sample_workout)
    plan_store.save_plan(plan, session=db)
    _insert_activity(db, 1004, _day("wednesday"), "lap_swimming", "2099-w02-wednesday-swim")

    plan_store.reconcile_status(PLAN_ID, as_of=_day("thursday"), session=db)

    swim = next(s for s in plan_store.load_plan(PLAN_ID, session=db) if s.sport == "swim")
    assert swim.status == "completed"
    assert swim.actual_activity_id == "1004"


def test_reconcile_completed_when_deviated_from_prescription(db, sample_workout):
    """Core §6 guarantee: doing a *different* workout than prescribed still counts as done,
    because the session-key tag identifies the slot, not the workout's contents. Under the old
    workout_id match this was wrongly marked 'skipped'."""
    plan = _make_plan(sample_workout)
    plan_store.save_plan(plan, session=db)
    # The slot prescribed `sample_workout`, but the logged activity carries only the session-key
    # tag (as the renderer now emits) — its planned_workout_id is NOT sample_workout.id.
    session_key = "2099-w02-wednesday-swim"
    assert session_key != sample_workout.id
    _insert_activity(db, 1005, _day("wednesday"), "lap_swimming", session_key)

    plan_store.reconcile_status(PLAN_ID, as_of=_day("thursday"), session=db)

    swim = next(s for s in plan_store.load_plan(PLAN_ID, session=db) if s.sport == "swim")
    assert swim.status == "completed"
    assert swim.actual_activity_id == "1005"


def test_stored_session_has_session_key(db, sample_workout):
    """save_plan stamps a session key matching the filename stem / rendered tag."""
    plan = _make_plan(sample_workout)
    plan_store.save_plan(plan, session=db)
    stored = plan_store.load_plan(PLAN_ID, session=db)
    swim = next(s for s in stored if s.sport == "swim")
    strength = next(s for s in stored if s.sport == "strength")
    assert swim.session_key == "2099-w02-wednesday-swim"
    assert strength.session_key == "2099-w02-tuesday-strength"  # strength keyed by '-strength'


def test_reconcile_skipped_when_no_activity(db, sample_workout):
    plan = _make_plan(sample_workout)
    plan_store.save_plan(plan, session=db)

    plan_store.reconcile_status(PLAN_ID, as_of=_day("thursday"), session=db)

    swim = next(s for s in plan_store.load_plan(PLAN_ID, session=db) if s.sport == "swim")
    assert swim.status == "skipped"
    assert swim.actual_activity_id is None


def test_reconcile_strength_by_activity_type(db, sample_workout):
    plan = _make_plan(sample_workout)
    plan_store.save_plan(plan, session=db)
    # Strength sessions carry no [plan:] tag — matched by date + type only.
    _insert_activity(db, 1003, _day("tuesday"), "strength_training", None)

    plan_store.reconcile_status(PLAN_ID, as_of=_day("thursday"), session=db)

    strength = next(s for s in plan_store.load_plan(PLAN_ID, session=db) if s.sport == "strength")
    assert strength.status == "completed"
    assert strength.actual_activity_id == "1003"


def test_reconcile_strength_skipped_when_absent(db, sample_workout):
    plan = _make_plan(sample_workout)
    plan_store.save_plan(plan, session=db)

    plan_store.reconcile_status(PLAN_ID, as_of=_day("thursday"), session=db)

    strength = next(s for s in plan_store.load_plan(PLAN_ID, session=db) if s.sport == "strength")
    assert strength.status == "skipped"


def test_reconcile_rest_completed_by_date(db, sample_workout):
    plan = _make_plan(sample_workout)
    plan_store.save_plan(plan, session=db)

    plan_store.reconcile_status(PLAN_ID, as_of=_day("saturday"), session=db)

    rest = next(s for s in plan_store.load_plan(PLAN_ID, session=db) if s.sport == "rest")
    assert rest.status == "completed"


def test_reconcile_ignores_future_sessions(db, sample_workout):
    plan = _make_plan(sample_workout)
    plan_store.save_plan(plan, session=db)

    # as_of before any session date — nothing past, nothing reconciled.
    plan_store.reconcile_status(PLAN_ID, as_of=MONDAY, session=db)

    stored = plan_store.load_plan(PLAN_ID, session=db)
    assert all(s.status == "planned" for s in stored)


def test_save_stamps_short_id_and_run_link(db, sample_workout):
    """save_plan stamps a valid short_id and links rows to the plan_runs row for the refresh."""
    run_id = plan_store.log_run(
        command="plan-this-week", plan_id=PLAN_ID, as_of=None,
        params={"full_week": False}, sessions_written=3, session=db,
    )
    plan_store.save_plan(_make_plan(sample_workout), session=db, created_by_run=run_id)

    from tri.planner.ids import is_valid_code
    swim = next(s for s in plan_store.load_plan(PLAN_ID, session=db) if s.sport == "swim")
    assert swim.short_id == slot_code(PLAN_ID, "wednesday", "swim")
    assert is_valid_code(swim.short_id)
    assert swim.created_by_run == run_id

    cmd = db.execute(
        text("SELECT command FROM planning.plan_runs WHERE id = :i"), {"i": run_id}
    ).scalar_one()
    assert cmd == "plan-this-week"