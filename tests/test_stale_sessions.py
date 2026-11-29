"""Re-planning a week must retire the rows its new plan no longer contains.

save_plan UPSERTs by (plan_id, day_date, time_of_day, sport), so a session that moves day — or
is dropped — leaves its old row at status 'planned'. push_sessions then patches that row's
calendar event instead of deleting it, and the week shows a session that isn't in the plan.

DB work runs inside the `db` fixture's transaction and is rolled back, so real plan data is
never touched. No Garmin or Google calls: the calendar service is a mock.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from tri.commands.plan_week import retire_stale_sessions
from tri.library.loader import load_library
from tri.planner import plan_store
from tri.planner.scheduler import PlannedSession, WeekPlan

PROJECT_ROOT = Path(__file__).parent.parent

# Far-future week, so nothing here collides with real plans or activities.
MONDAY = date(2099, 1, 5)
PLAN_ID = "2099-W02"
TODAY = MONDAY  # "today" for the retirement window: the whole week is in the future


@pytest.fixture(scope="module")
def library():
    return load_library(PROJECT_ROOT / "library")


@pytest.fixture(scope="module")
def swim(library):
    return next(w for w in library.values() if w.sport == "swim")


@pytest.fixture(scope="module")
def bike(library):
    return next(w for w in library.values() if w.sport == "bike")


def _day(name: str) -> date:
    days = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    return MONDAY + timedelta(days=days.index(name))


def _session(day: str, sport: str, workout, time_of_day: str = "am") -> PlannedSession:
    return PlannedSession(day=day, day_date=_day(day), time_of_day=time_of_day,
                          sport=sport, workout=workout)


def _plan(*sessions) -> WeekPlan:
    return WeekPlan(week_of=MONDAY, targets=None, sessions=list(sessions))


def _status_by_key(db) -> dict:
    return {r.session_key: r.status for r in plan_store.load_plan(PLAN_ID, session=db)}


# === retirement ===

def test_replan_with_fewer_sessions_retires_the_extras(db, swim, bike):
    first = _plan(
        _session("monday", "swim", swim),
        _session("wednesday", "bike", bike),
        _session("saturday", "swim", swim, time_of_day="pm"),
    )
    plan_store.save_plan(first, session=db)

    second = _plan(_session("monday", "swim", swim))
    plan_store.save_plan(second, session=db)
    retired = retire_stale_sessions(PLAN_ID, second, today=TODAY, session=db)

    assert retired == 2
    statuses = _status_by_key(db)
    assert statuses["2099-w02-monday-swim"] == "planned"
    assert statuses["2099-w02-wednesday-bike"] == "moved"
    assert statuses["2099-w02-saturday-swim"] == "moved"


def test_a_session_that_moved_day_retires_its_old_row(db, bike):
    plan_store.save_plan(_plan(_session("wednesday", "bike", bike)), session=db)

    moved = _plan(_session("saturday", "bike", bike))
    plan_store.save_plan(moved, session=db)
    retired = retire_stale_sessions(PLAN_ID, moved, today=TODAY, session=db)

    assert retired == 1
    statuses = _status_by_key(db)
    assert statuses["2099-w02-wednesday-bike"] == "moved"
    assert statuses["2099-w02-saturday-bike"] == "planned"


def test_unchanged_plan_retires_nothing(db, swim, bike):
    plan = _plan(_session("monday", "swim", swim), _session("wednesday", "bike", bike))
    plan_store.save_plan(plan, session=db)
    plan_store.save_plan(plan, session=db)  # plain re-render

    assert retire_stale_sessions(PLAN_ID, plan, today=TODAY, session=db) == 0
    assert set(_status_by_key(db).values()) == {"planned"}


def test_completed_row_is_left_alone(db, swim, bike):
    from sqlalchemy import text

    plan_store.save_plan(
        _plan(_session("monday", "swim", swim), _session("wednesday", "bike", bike)), session=db
    )
    db.execute(text("""
        UPDATE planning.planned_sessions
        SET status = 'completed', actual_activity_id = '555'
        WHERE plan_id = :pid AND sport = 'bike'
    """), {"pid": PLAN_ID})

    smaller = _plan(_session("monday", "swim", swim))
    assert retire_stale_sessions(PLAN_ID, smaller, today=TODAY, session=db) == 0
    assert _status_by_key(db)["2099-w02-wednesday-bike"] == "completed"


def test_row_matched_to_an_activity_is_left_alone(db, swim, bike):
    """Still 'planned' but already tied to an activity — reconcile's business, not ours."""
    from sqlalchemy import text

    plan_store.save_plan(
        _plan(_session("monday", "swim", swim), _session("wednesday", "bike", bike)), session=db
    )
    db.execute(text("""
        UPDATE planning.planned_sessions SET actual_activity_id = '777'
        WHERE plan_id = :pid AND sport = 'bike'
    """), {"pid": PLAN_ID})

    smaller = _plan(_session("monday", "swim", swim))
    assert retire_stale_sessions(PLAN_ID, smaller, today=TODAY, session=db) == 0
    assert _status_by_key(db)["2099-w02-wednesday-bike"] == "planned"


def test_past_row_is_left_alone(db, swim, bike):
    """Replans only touch today forward; a past session is history even if unplanned now."""
    plan_store.save_plan(
        _plan(_session("monday", "swim", swim), _session("wednesday", "bike", bike)), session=db
    )

    smaller = _plan(_session("monday", "swim", swim))
    # "Today" is Thursday: Monday and Wednesday are both behind us.
    retired = retire_stale_sessions(PLAN_ID, smaller, today=_day("thursday"), session=db)

    assert retired == 0
    assert _status_by_key(db)["2099-w02-wednesday-bike"] == "planned"


def test_rest_and_strength_rows_are_retired_too(db, swim):
    rest = PlannedSession(day="friday", day_date=_day("friday"), time_of_day="all_day",
                          sport="rest", is_rest=True, note="Rest day.")
    strength = PlannedSession(day="tuesday", day_date=_day("tuesday"), time_of_day="am",
                              sport="strength", is_strength=True, strength_class="upper_body")
    plan_store.save_plan(_plan(_session("monday", "swim", swim), rest, strength), session=db)

    smaller = _plan(_session("monday", "swim", swim))
    assert retire_stale_sessions(PLAN_ID, smaller, today=TODAY, session=db) == 2
    statuses = _status_by_key(db)
    assert statuses["2099-w02-friday-rest"] == "moved"
    assert statuses["2099-w02-tuesday-strength"] == "moved"


# === the calendar consequence ===

def test_push_deletes_the_event_of_a_retired_row(db, swim, bike):
    """The reason this matters: a retired row's event has to come off the calendar."""
    from sqlalchemy import text

    from tri.calendar.push import push_sessions

    plan_store.save_plan(
        _plan(_session("monday", "swim", swim), _session("wednesday", "bike", bike)), session=db
    )
    db.execute(text("""
        UPDATE planning.planned_sessions SET calendar_event_id = 'evt_bike'
        WHERE plan_id = :pid AND sport = 'bike'
    """), {"pid": PLAN_ID})

    smaller = _plan(_session("monday", "swim", swim))
    plan_store.save_plan(smaller, session=db)
    assert retire_stale_sessions(PLAN_ID, smaller, today=TODAY, session=db) == 1

    service = MagicMock()
    service.events.return_value.insert.return_value.execute.return_value = {"id": "evt_new"}
    lookup = {swim.id: swim, bike.id: bike}
    counts, updates = push_sessions(
        service, "cal_id", plan_store.load_plan(PLAN_ID, session=db), lookup,
        {"timezone": "America/Denver"},
    )

    assert counts["deleted"] == 1
    service.events.return_value.delete.assert_called_once()
    assert service.events.return_value.delete.call_args.kwargs["eventId"] == "evt_bike"
    # The row's event id is cleared so a later push doesn't try again.
    retired_row = next(r for r in plan_store.load_plan(PLAN_ID, session=db) if r.sport == "bike")
    assert updates.get(retired_row.id, "unset") is None
