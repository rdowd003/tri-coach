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
                     planned_workout_id: str | None, hour: int = 7,
                     sport: str | None = None) -> None:
    """Insert a raw.activities row; `sport` also writes the derived.activity_sport row.

    Leaving `sport` None mirrors an activity whose sport hasn't been derived yet — matching
    falls back to mapping activity_type.
    """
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
        "ts": datetime.combine(day, datetime.min.time()).replace(hour=hour),
        "pwid": planned_workout_id,
    })
    if sport is not None:
        db.execute(text("""
            INSERT INTO derived.activity_sport (activity_id, sport) VALUES (:id, :sport)
        """), {"id": activity_id, "sport": sport})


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


# === Tagless matching (Phase 4 step 2) ===

def _plan_with(sessions) -> WeekPlan:
    return WeekPlan(week_of=MONDAY, targets=None, sessions=sessions)


def _swim_slot(sample_workout, day="wednesday", time_of_day="pm"):
    return PlannedSession(day=day, day_date=_day(day), time_of_day=time_of_day,
                          sport="swim", workout=sample_workout)


def test_reconcile_tagless_same_sport_completes(db, sample_workout):
    """An untagged swim on the planned day completes the planned swim — no tag pasted."""
    plan_store.save_plan(_make_plan(sample_workout), session=db)
    _insert_activity(db, 2001, _day("wednesday"), "lap_swimming", None, sport="swim")

    plan_store.reconcile_status(PLAN_ID, as_of=_day("thursday"), session=db)

    swim = next(s for s in plan_store.load_plan(PLAN_ID, session=db) if s.sport == "swim")
    assert swim.status == "completed"
    assert swim.actual_activity_id == "2001"
    assert swim.varied is False  # varied now comes from Notion status, not a tagless match


def test_reconcile_tagless_requires_same_sport(db, sample_workout):
    """An untagged ride does not complete a planned swim."""
    plan_store.save_plan(_make_plan(sample_workout), session=db)
    _insert_activity(db, 2002, _day("wednesday"), "cycling", None, sport="bike")

    plan_store.reconcile_status(PLAN_ID, as_of=_day("thursday"), session=db)

    swim = next(s for s in plan_store.load_plan(PLAN_ID, session=db) if s.sport == "swim")
    assert swim.status == "skipped"
    assert swim.actual_activity_id is None


def test_reconcile_tagless_uses_derived_sport(db, sample_workout):
    """Sport comes from derived.activity_sport, so an odd Garmin activity_type still matches."""
    plan_store.save_plan(_make_plan(sample_workout), session=db)
    _insert_activity(db, 2003, _day("wednesday"), "open_water_swimming", None, sport="swim")

    plan_store.reconcile_status(PLAN_ID, as_of=_day("thursday"), session=db)

    swim = next(s for s in plan_store.load_plan(PLAN_ID, session=db) if s.sport == "swim")
    assert swim.status == "completed"
    assert swim.actual_activity_id == "2003"


def test_reconcile_tag_wins_over_untagged_activity(db, sample_workout):
    """With both on the day, the tagged activity claims the slot even though it started later."""
    plan_store.save_plan(_make_plan(sample_workout), session=db)
    code = slot_code(PLAN_ID, "wednesday", "swim")
    _insert_activity(db, 2004, _day("wednesday"), "lap_swimming", None, hour=6, sport="swim")
    _insert_activity(db, 2005, _day("wednesday"), "lap_swimming", f"pv{code}", hour=18, sport="swim")

    plan_store.reconcile_status(PLAN_ID, as_of=_day("thursday"), session=db)

    swim = next(s for s in plan_store.load_plan(PLAN_ID, session=db) if s.sport == "swim")
    assert swim.actual_activity_id == "2005"
    assert swim.varied is True  # the pv tag still carries the varied flag


def test_reconcile_tagless_skips_activity_tagged_for_another_slot(db, sample_workout):
    """A tag naming a different slot is the athlete having already said what that activity was."""
    plan_store.save_plan(_make_plan(sample_workout), session=db)
    other_code = slot_code(PLAN_ID, "thursday", "swim")
    _insert_activity(db, 2006, _day("wednesday"), "lap_swimming", f"p{other_code}", sport="swim")

    plan_store.reconcile_status(PLAN_ID, as_of=_day("thursday"), session=db)

    swim = next(s for s in plan_store.load_plan(PLAN_ID, session=db) if s.sport == "swim")
    assert swim.status == "skipped"


def test_reconcile_tagless_claims_each_activity_once(db, sample_workout):
    """Two same-sport slots on one day take one activity each, earliest first."""
    plan_store.save_plan(_plan_with([
        _swim_slot(sample_workout, time_of_day="am"),
        _swim_slot(sample_workout, time_of_day="pm"),
    ]), session=db)
    _insert_activity(db, 2007, _day("wednesday"), "lap_swimming", None, hour=6, sport="swim")
    _insert_activity(db, 2008, _day("wednesday"), "lap_swimming", None, hour=19, sport="swim")

    plan_store.reconcile_status(PLAN_ID, as_of=_day("thursday"), session=db)

    stored = plan_store.load_plan(PLAN_ID, session=db)
    assert all(s.status == "completed" for s in stored)
    assert {s.actual_activity_id for s in stored} == {"2007", "2008"}


def test_reconcile_tagless_one_activity_two_slots(db, sample_workout):
    """One swim can't complete two planned swims — the second is honestly skipped."""
    plan_store.save_plan(_plan_with([
        _swim_slot(sample_workout, time_of_day="am"),
        _swim_slot(sample_workout, time_of_day="pm"),
    ]), session=db)
    _insert_activity(db, 2009, _day("wednesday"), "lap_swimming", None, sport="swim")

    plan_store.reconcile_status(PLAN_ID, as_of=_day("thursday"), session=db)

    stored = plan_store.load_plan(PLAN_ID, session=db)
    assert sorted(s.status for s in stored) == ["completed", "skipped"]


def test_reconcile_does_not_reclaim_an_already_matched_activity(db, sample_workout):
    """A second reconcile pass can't hand an activity already recorded to another slot."""
    plan_store.save_plan(_plan_with([
        _swim_slot(sample_workout, time_of_day="am"),
        _swim_slot(sample_workout, time_of_day="pm"),
    ]), session=db)
    _insert_activity(db, 2010, _day("wednesday"), "lap_swimming", None, sport="swim")

    # First pass: one slot completes, one is skipped. Re-open the skipped slot (as a replan
    # would) and reconcile again — the activity is already spoken for.
    plan_store.reconcile_status(PLAN_ID, as_of=_day("thursday"), session=db)
    db.execute(text("""
        UPDATE planning.planned_sessions SET status = 'planned'
        WHERE plan_id = :pid AND status = 'skipped'
    """), {"pid": PLAN_ID})

    plan_store.reconcile_status(PLAN_ID, as_of=_day("thursday"), session=db)

    stored = plan_store.load_plan(PLAN_ID, session=db)
    assert sorted(s.status for s in stored) == ["completed", "skipped"]
    assert [s.actual_activity_id for s in stored if s.status == "completed"] == ["2010"]


def test_reconcile_brick_needs_bike_and_run(db):
    """A brick slot completes only when both legs are there; the bike is the recorded activity."""
    plan_store.save_plan(_plan_with([
        PlannedSession(day="saturday", day_date=_day("saturday"), time_of_day="am",
                       sport="brick", is_race_sim=True, note="RACE SIMULATION"),
    ]), session=db)
    _insert_activity(db, 2011, _day("saturday"), "cycling", None, hour=9, sport="bike")
    _insert_activity(db, 2012, _day("saturday"), "running", None, hour=10, sport="run")

    plan_store.reconcile_status(PLAN_ID, as_of=_day("sunday"), session=db)

    brick = next(s for s in plan_store.load_plan(PLAN_ID, session=db) if s.sport == "brick")
    assert brick.status == "completed"
    assert brick.actual_activity_id == "2011"


def test_reconcile_brick_bike_only_is_skipped(db):
    plan_store.save_plan(_plan_with([
        PlannedSession(day="saturday", day_date=_day("saturday"), time_of_day="am",
                       sport="brick", note="brick"),
    ]), session=db)
    _insert_activity(db, 2013, _day("saturday"), "cycling", None, sport="bike")

    plan_store.reconcile_status(PLAN_ID, as_of=_day("sunday"), session=db)

    brick = next(s for s in plan_store.load_plan(PLAN_ID, session=db) if s.sport == "brick")
    assert brick.status == "skipped"
    assert brick.actual_activity_id is None


def test_reconcile_brick_legs_are_both_claimed(db):
    """Both brick legs are consumed, so a same-day run slot can't also claim the brick's run."""
    plan_store.save_plan(_plan_with([
        PlannedSession(day="saturday", day_date=_day("saturday"), time_of_day="am",
                       sport="brick", note="brick"),
        PlannedSession(day="saturday", day_date=_day("saturday"), time_of_day="pm",
                       sport="run", workout=None),
    ]), session=db)
    _insert_activity(db, 2014, _day("saturday"), "cycling", None, hour=9, sport="bike")
    _insert_activity(db, 2015, _day("saturday"), "running", None, hour=10, sport="run")

    plan_store.reconcile_status(PLAN_ID, as_of=_day("sunday"), session=db)

    stored = {s.sport: s for s in plan_store.load_plan(PLAN_ID, session=db)}
    assert stored["brick"].status == "completed"
    assert stored["run"].status == "skipped"


def test_reconcile_brick_matches_by_tag_alone(db):
    """A tagged brick activity completes the slot without needing both legs logged separately."""
    plan_store.save_plan(_plan_with([
        PlannedSession(day="saturday", day_date=_day("saturday"), time_of_day="am",
                       sport="brick", note="brick"),
    ]), session=db)
    code = slot_code(PLAN_ID, "saturday", "brick")
    _insert_activity(db, 2016, _day("saturday"), "cycling", f"p{code}", sport="bike")

    plan_store.reconcile_status(PLAN_ID, as_of=_day("sunday"), session=db)

    brick = next(s for s in plan_store.load_plan(PLAN_ID, session=db) if s.sport == "brick")
    assert brick.status == "completed"
    assert brick.actual_activity_id == "2016"


def test_reconcile_custom_activity_is_never_tagless_matched(db, sample_workout):
    """[custom] stays off-limits to tagless matching, not just to the tag pass."""
    plan_store.save_plan(_make_plan(sample_workout), session=db)
    _insert_activity(db, 2017, _day("wednesday"), "lap_swimming", CUSTOM_SENTINEL, sport="swim")

    plan_store.reconcile_status(PLAN_ID, as_of=_day("thursday"), session=db)

    swim = next(s for s in plan_store.load_plan(PLAN_ID, session=db) if s.sport == "swim")
    assert swim.status == "skipped"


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