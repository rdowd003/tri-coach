"""Fill-loop fallback: a sport with nothing selectable must not consume the open days.

The bug this covers: at zero 28-day volume every swim workout is gated out by its
`recent_swim_volume_m_per_week` prerequisite, swim stays the most-behind sport (its remaining
minutes never decrement on a failed selection), so it was re-picked for every open day — leaving
Wednesday and Saturday empty and never placing a run that was 100+ minutes behind.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
import yaml

from tri.library.loader import load_library
from tri.planner.periodizer import plan_week
from tri.planner.scheduler import DAYS, build_week

PROJECT_ROOT = Path(__file__).parent.parent
MONDAY = date(2026, 12, 7)  # a Monday, no A-race ahead → base phase

ZERO_VOLUME = {"swim_m_per_week": 0.0, "bike_min_per_week": 0.0, "run_mi_per_week": 0.0}
HEALTHY_VOLUME = {"swim_m_per_week": 6000.0, "bike_min_per_week": 180.0, "run_mi_per_week": 15.0}


@pytest.fixture(scope="module")
def library():
    return load_library(PROJECT_ROOT / "library")


@pytest.fixture(scope="module")
def athlete_config():
    with open(PROJECT_ROOT / "config" / "athlete.yaml") as f:
        return yaml.safe_load(f)


def _build(library, athlete_config, recent_volume, **kw):
    targets = plan_week(today=MONDAY, a_race_date=None, has_thresholds=True, **kw)
    return build_week(
        today=MONDAY, targets=targets, library=list(library.values()),
        athlete_config=athlete_config, recent_volume=recent_volume,
    )


def _empty_days(plan) -> list[str]:
    return [d for d in DAYS if not any(s.day == d for s in plan.sessions)]


def _sports(plan) -> set[str]:
    return {s.sport for s in plan.sessions if s.workout and not s.is_strength}


def test_gated_sport_does_not_consume_open_days(library, athlete_config):
    """The repro: with zero volume, the open days get a sport that can actually be filled."""
    plan = _build(library, athlete_config, ZERO_VOLUME)
    assert _empty_days(plan) == []


def test_run_is_scheduled_when_swim_is_gated_out(library, athlete_config):
    """Run has no volume prerequisites, so it must get the days swim can't use."""
    plan = _build(library, athlete_config, ZERO_VOLUME)
    assert "run" in _sports(plan)


def test_fill_sessions_land_on_the_previously_empty_days(library, athlete_config):
    """Wednesday and Saturday were the two days lost to the gated swim."""
    plan = _build(library, athlete_config, ZERO_VOLUME)
    filled = {s.day for s in plan.sessions if s.workout and not s.is_strength}
    assert {"wednesday", "saturday"} <= filled


def test_reserved_days_still_respected(library, athlete_config):
    """The fallback must not spill onto the rest day or the strength days."""
    plan = _build(library, athlete_config, ZERO_VOLUME)
    rest_day = athlete_config["schedule"]["recovery_day"]
    assert all(s.is_rest for s in plan.sessions if s.day == rest_day)
    for day in ("tuesday", "thursday"):
        assert all(s.is_strength for s in plan.sessions if s.day == day)


def test_each_day_holds_one_session(library, athlete_config):
    """Falling through to another sport must not stack two sessions on a day."""
    plan = _build(library, athlete_config, ZERO_VOLUME)
    days = [s.day for s in plan.sessions]
    assert len(days) == len(set(days))


def test_no_duplicate_workouts(library, athlete_config):
    plan = _build(library, athlete_config, ZERO_VOLUME)
    ids = [s.workout.id for s in plan.sessions if s.workout]
    assert len(ids) == len(set(ids))


def test_healthy_week_is_unchanged(library, athlete_config):
    """With real volume nothing is gated, so the fallback never triggers: all three sports,
    no empty days, and the quality sessions the periodizer asked for."""
    plan = _build(library, athlete_config, HEALTHY_VOLUME)
    assert _empty_days(plan) == []
    assert _sports(plan) >= {"swim", "bike", "run"}
    quality = {"threshold", "vo2", "tempo", "race_prep"}
    assert any(s.workout.focus in quality for s in plan.sessions if s.workout)


def test_fallback_respects_volume_order(library, athlete_config):
    """Sports are still tried most-behind first — the fallback only changes what happens on a
    failure. With only swim gated, the fill days go to the next most-behind sport, not to swim."""
    plan = _build(library, athlete_config, ZERO_VOLUME)
    assert "swim" not in _sports(plan) or all(
        s.workout.focus in ("recovery", "race_prep")
        for s in plan.sessions if s.sport == "swim" and s.workout
    )
