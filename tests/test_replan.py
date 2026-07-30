"""Tests for replan: generalized build_week window/locking + replan helper logic.

These are pure (no DB) — the DB paths (save/load/reconcile) are covered in test_plan_store.py.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
import yaml

from tri.commands.replan import (
    available_days_from,
    diff_plans,
    remaining_targets,
)
from tri.library.loader import load_library
from tri.library.schema import Workout
from tri.planner.periodizer import WeeklyTargets
from tri.planner.plan_store import StoredSession
from tri.planner.scheduler import PlannedSession, build_week

PROJECT_ROOT = Path(__file__).parent.parent
LIBRARY_DIR = PROJECT_ROOT / "library"
CONFIG_PATH = PROJECT_ROOT / "config" / "athlete.yaml"

MONDAY = date(2099, 1, 5)        # ISO 2099-W02 Monday
ZERO_VOL = {"swim_m_per_week": 0.0, "bike_min_per_week": 0.0, "run_mi_per_week": 0.0}


@pytest.fixture(scope="module")
def library():
    return load_library(LIBRARY_DIR)


@pytest.fixture(scope="module")
def athlete_config():
    with open(CONFIG_PATH) as f:
        return yaml.safe_load(f)


def _day(name: str) -> date:
    days = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    return MONDAY + days.index(name) * (date(2099, 1, 6) - date(2099, 1, 5))


def _targets(**kw) -> WeeklyTargets:
    base = dict(
        phase="base", week_in_phase=1, total_hours=6.0,
        sport_hours={"swim": 2.0, "bike": 2.0, "run": 2.0},
        quality_session_count=2, brick_count=0,
    )
    base.update(kw)
    return WeeklyTargets(**base)


def _workout(sport="bike", focus="endurance", duration=120, wid="x_test") -> Workout:
    return Workout(
        id=wid, sport=sport, name=f"{sport} session", focus=focus,
        purpose="test", duration_min=duration, estimated_tss=50, steps=[],
    )


# === build_week window honoring ===

def test_build_week_never_schedules_before_as_of(library, athlete_config):
    as_of = _day("wednesday")
    plan = build_week(
        MONDAY, _targets(), list(library.values()), athlete_config, ZERO_VOL, as_of=as_of,
    )
    assert plan.sessions, "expected some sessions placed"
    assert all(s.day_date >= as_of for s in plan.sessions)


def test_build_week_keeps_locked_and_frees_rest_day(library, athlete_config):
    swim = next(w for w in library.values() if w.sport == "swim")
    locked = [PlannedSession(
        day="monday", day_date=_day("monday"), time_of_day="am", sport="swim", workout=swim,
    )]
    available = available_days_from(athlete_config, free=["friday"], busy=[])

    plan = build_week(
        MONDAY, _targets(), list(library.values()), athlete_config, ZERO_VOL,
        as_of=_day("tuesday"), locked_sessions=locked, available_days=available,
    )

    # Locked Monday swim survives unchanged even though Monday < as_of.
    monday_swim = [s for s in plan.sessions if s.day == "monday" and s.sport == "swim"]
    assert len(monday_swim) == 1 and monday_swim[0].workout is swim

    # Friday is freed: it must NOT be marked as a rest day anymore.
    assert not any(s.day == "friday" and s.is_rest for s in plan.sessions)

    # Nothing new before as_of; only the locked Monday session predates it.
    assert all(s.day_date >= _day("tuesday") for s in plan.sessions if s is not locked[0])


def test_build_week_locked_volume_reduces_fill_budget(library, athlete_config):
    # A locked bike session that eats the whole bike budget => no additional bike fill placed.
    big_bike = _workout(sport="bike", duration=120, wid="locked_bike")
    locked = [PlannedSession(
        day="monday", day_date=_day("monday"), time_of_day="am", sport="bike", workout=big_bike,
    )]
    # phase=peak => the weekly long session is a run, so bike appears only via the fill budget.
    targets = _targets(phase="peak", sport_hours={"swim": 2.0, "bike": 2.0, "run": 2.0},
                       quality_session_count=0)

    plan = build_week(
        MONDAY, targets, list(library.values()), athlete_config, ZERO_VOL,
        as_of=MONDAY, locked_sessions=locked, available_days=list(_all_days()),
    )

    extra_bike = [s for s in plan.sessions
                  if s.sport == "bike" and s.workout and s.workout.id != "locked_bike"]
    extra_bike_min = sum(s.workout.duration_min for s in extra_bike)
    # Budget was 120 min, fully consumed by the locked session → little/no top-up.
    assert extra_bike_min <= 15


# === helper logic ===

def test_available_days_from_free_and_busy(athlete_config):
    days = available_days_from(athlete_config, free=["friday"], busy=["monday"])
    assert "friday" in days       # freed
    assert "monday" not in days   # busied
    assert "wednesday" in days


def test_available_days_default_reserves_rest_day(athlete_config):
    days = available_days_from(athlete_config, free=[], busy=[])
    assert "friday" not in days   # recovery_day reserved by default
    assert "sunday" in days


def test_available_days_busy_slot_blocks_whole_day(athlete_config):
    days = available_days_from(athlete_config, free=[], busy=["monday:pm"])
    assert "monday" not in days


def test_remaining_targets_nets_quality_and_brick():
    full = _targets(quality_session_count=3, brick_count=1)
    locked = [
        PlannedSession(day="wednesday", day_date=_day("wednesday"), time_of_day="pm",
                       sport="swim", workout=_workout(sport="swim", focus="threshold")),
        PlannedSession(day="sunday", day_date=_day("sunday"), time_of_day="am_brick",
                       sport="run", workout=_workout(sport="run", focus="endurance")),
    ]
    rt = remaining_targets(full, locked)
    assert rt.quality_session_count == 2   # one threshold done
    assert rt.brick_count == 0             # one brick done (am_brick)


def test_diff_plans_detects_move_add_drop_unchanged():
    as_of = _day("tuesday")

    def stored(day, sport, wid):
        return StoredSession(plan_id="2099-W02", day_date=_day(day), day=day,
                             time_of_day="am", sport=sport, workout_id=wid)

    def planned(day, sport, wid):
        return PlannedSession(day=day, day_date=_day(day), time_of_day="am", sport=sport,
                              workout=_workout(sport=sport, wid=wid))

    old = [
        stored("wednesday", "swim", "swim_css"),    # will move to friday
        stored("thursday", "run", "run_tempo"),     # will be dropped
        stored("saturday", "bike", "bike_long"),    # unchanged
    ]
    new = [
        planned("friday", "swim", "swim_css"),      # moved here
        planned("saturday", "bike", "bike_long"),   # unchanged
        planned("sunday", "run", "run_easy"),       # added
    ]

    d = diff_plans(old, new, as_of)
    assert [( _m[0].day, _m[1].day) for _m in d["moved"]] == [("wednesday", "friday")]
    assert [s.day for s in d["added"]] == ["sunday"]
    assert [s.day for s in d["dropped"]] == ["thursday"]
    assert len(d["unchanged"]) == 1


def _all_days():
    return ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]