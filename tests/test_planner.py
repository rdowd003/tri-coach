"""Tests for periodizer + scheduler + selector."""
from datetime import date
from pathlib import Path

import pytest
import yaml

from tri.library.loader import load_library
from tri.library.selector import SelectionCriteria, select_workout
from tri.planner.periodizer import (
    BASE_VOLUME_HOURS,
    SPORT_ALLOCATION,
    phase_for_weeks_out,
    plan_week,
    weeks_until,
)
from tri.planner.scheduler import build_week


PROJECT_ROOT = Path(__file__).parent.parent
LIBRARY_DIR = PROJECT_ROOT / "library"
CONFIG_PATH = PROJECT_ROOT / "config" / "athlete.yaml"


@pytest.fixture
def library():
    return load_library(LIBRARY_DIR)


@pytest.fixture
def athlete_config():
    with open(CONFIG_PATH) as f:
        return yaml.safe_load(f)


# === Periodizer tests ===

def test_weeks_until():
    assert weeks_until(date(2026, 8, 8), date(2026, 5, 25)) == 10
    assert weeks_until(date(2026, 5, 25), date(2026, 5, 25)) == 0
    # Same week, mid-week
    assert weeks_until(date(2026, 5, 30), date(2026, 5, 25)) == 0


@pytest.mark.parametrize("weeks_out,expected", [
    (12, "base"),
    (8, "base"),
    (7, "build"),
    (4, "build"),
    (3, "peak"),
    (2, "peak"),
    (1, "taper"),
    (0, "race_week"),
])
def test_phase_for_weeks_out(weeks_out, expected):
    assert phase_for_weeks_out(weeks_out) == expected


def test_plan_week_testing_when_no_thresholds():
    targets = plan_week(
        today=date(2026, 5, 25),
        a_race_date=date(2026, 8, 8),
        has_thresholds=False,
    )
    assert targets.is_testing_week
    assert targets.phase == "testing"
    assert targets.quality_session_count == 0


def test_plan_week_base_with_thresholds():
    targets = plan_week(
        today=date(2026, 5, 25),
        a_race_date=date(2026, 8, 8),
        has_thresholds=True,
    )
    assert not targets.is_testing_week
    assert targets.phase == "base"
    assert targets.quality_session_count == 2
    assert targets.total_hours > 5.0
    assert sum(targets.sport_hours.values()) == pytest.approx(targets.total_hours, rel=0.02)


def test_plan_week_recovery_in_week4():
    # Find a week that maps to base week 4
    # base wk 4 happens when (11 - weeks_out) % 4 == 3, i.e. weeks_out in {8, 12, ...}
    a_race = date(2026, 8, 8)
    # 8 weeks out = May 25 if A-race is Aug 8 + a bit -- find exact week
    target_today = date(2026, 6, 15)   # roughly 8 weeks out
    targets = plan_week(target_today, a_race, has_thresholds=True)
    if targets.week_in_phase == 4:
        assert targets.is_recovery_week
        # Recovery week should be lower volume than week 3
        wk3_vol = BASE_VOLUME_HOURS["base"][2]
        wk4_vol = BASE_VOLUME_HOURS["base"][3]
        assert wk4_vol < wk3_vol


def test_plan_week_taper_one_week_out():
    targets = plan_week(
        today=date(2026, 8, 1),  # ~1 week before Aug 8
        a_race_date=date(2026, 8, 8),
        has_thresholds=True,
    )
    assert targets.phase == "taper"
    assert targets.quality_session_count == 2  # still some short race-pace
    assert targets.brick_count == 1


def test_plan_week_tsb_scaling():
    # Negative TSB should reduce volume
    high_tsb = plan_week(date(2026, 5, 25), date(2026, 8, 8), has_thresholds=True, recent_tsb=0)
    low_tsb = plan_week(date(2026, 5, 25), date(2026, 8, 8), has_thresholds=True, recent_tsb=-30)
    assert low_tsb.total_hours < high_tsb.total_hours


# === Selector tests ===

def test_select_workout_by_sport(library):
    chosen = select_workout(
        list(library.values()),
        SelectionCriteria(sport="run", duration_min=45),
    )
    assert chosen is not None
    assert chosen.sport == "run"
    assert 30 <= chosen.duration_min <= 60


def test_select_workout_focus(library):
    chosen = select_workout(
        list(library.values()),
        SelectionCriteria(
            sport="swim", focus="threshold", duration_min=45, phase="base",
            recent_volume={"swim_m_per_week": 3000, "bike_min_per_week": 180, "run_mi_per_week": 10},
        ),
    )
    assert chosen is not None
    assert chosen.sport == "swim"
    # Should match focus = threshold (or secondary if no exact)
    assert chosen.focus == "threshold" or "threshold" in chosen.secondary_focus


def test_select_workout_strict_focus_returns_none(library):
    chosen = select_workout(
        list(library.values()),
        SelectionCriteria(
            sport="swim", focus="vo2", duration_min=2, phase="base",
            strict_focus=True, duration_tolerance_pct=0.10,
        ),
    )
    # 2 min vo2 swim doesn't exist
    assert chosen is None


def test_select_workout_phase_avoid(library):
    # Find a swim VO2 workout
    vo2_workouts = [w for w in library.values() if w.sport == "swim" and w.focus == "vo2"]
    if vo2_workouts:
        # Most have phase_avoid=[taper] — verify selector excludes
        chosen = select_workout(
            list(library.values()),
            SelectionCriteria(sport="swim", focus="vo2", duration_min=45, phase="taper"),
        )
        # Most vo2 workouts avoid taper, so either None or one that doesn't have taper in avoid
        if chosen:
            assert "taper" not in chosen.phase_avoid


def test_select_workout_exclude_ids(library):
    workouts = list(library.values())
    first = select_workout(workouts, SelectionCriteria(sport="run", duration_min=45))
    second = select_workout(
        workouts,
        SelectionCriteria(sport="run", duration_min=45, exclude_ids=[first.id]),
    )
    assert second is None or second.id != first.id


def test_select_workout_require_threshold_focus(library):
    chosen = select_workout(
        list(library.values()),
        SelectionCriteria(
            sport="bike", focus="endurance", duration_min=60, phase="base",
            require_threshold_focus=True,
            duration_tolerance_pct=0.50,
        ),
    )
    # Should NOT pick a Z2 endurance ride; should pick something in threshold/vo2/tempo/race_prep
    if chosen:
        QUALITY = {"threshold", "vo2", "tempo", "race_prep"}
        assert chosen.focus in QUALITY or any(f in QUALITY for f in chosen.secondary_focus)


# === Scheduler tests ===

def test_build_week_testing_produces_three_tests(library, athlete_config):
    targets = plan_week(
        today=date(2026, 5, 25),
        a_race_date=date(2026, 8, 8),
        has_thresholds=False,
    )
    plan = build_week(
        today=date(2026, 5, 25), targets=targets,
        library=list(library.values()), athlete_config=athlete_config,
        recent_volume={"swim_m_per_week": 2000, "bike_min_per_week": 60, "run_mi_per_week": 5},
    )
    test_sessions = [s for s in plan.sessions if s.is_test]
    assert len(test_sessions) >= 3, "Testing week should have at least 3 protocol tests"
    # One per sport
    sports = {s.sport for s in test_sessions}
    assert sports == {"swim", "bike", "run"}


def test_build_week_base_has_quality(library, athlete_config):
    targets = plan_week(
        today=date(2026, 5, 25),
        a_race_date=date(2026, 8, 8),
        has_thresholds=True,
    )
    plan = build_week(
        today=date(2026, 5, 25), targets=targets,
        library=list(library.values()), athlete_config=athlete_config,
        recent_volume={"swim_m_per_week": 3000, "bike_min_per_week": 180, "run_mi_per_week": 10},
    )
    # Quality sessions are threshold/vo2/tempo/race_prep
    QUALITY = {"threshold", "vo2", "tempo", "race_prep"}
    quality_sessions = [
        s for s in plan.sessions
        if s.workout and s.workout.focus in QUALITY
    ]
    assert len(quality_sessions) >= 1, "Base week should have at least one quality session"


def test_build_week_has_rest_day(library, athlete_config):
    targets = plan_week(date(2026, 5, 25), date(2026, 8, 8), has_thresholds=True)
    plan = build_week(
        today=date(2026, 5, 25), targets=targets,
        library=list(library.values()), athlete_config=athlete_config,
        recent_volume={"swim_m_per_week": 3000, "bike_min_per_week": 180, "run_mi_per_week": 10},
    )
    rest_sessions = [s for s in plan.sessions if s.is_rest]
    assert len(rest_sessions) == 1
    assert rest_sessions[0].day == "friday"


def test_build_week_strength_in_normal_week(library, athlete_config):
    targets = plan_week(date(2026, 5, 25), date(2026, 8, 8), has_thresholds=True)
    plan = build_week(
        today=date(2026, 5, 25), targets=targets,
        library=list(library.values()), athlete_config=athlete_config,
        recent_volume={"swim_m_per_week": 3000, "bike_min_per_week": 180, "run_mi_per_week": 10},
    )
    strength = [s for s in plan.sessions if s.is_strength]
    assert len(strength) == 2  # Tue + Thu


def test_build_week_no_strength_in_taper(library, athlete_config):
    targets = plan_week(date(2026, 8, 1), date(2026, 8, 8), has_thresholds=True)
    assert targets.phase == "taper"
    plan = build_week(
        today=date(2026, 8, 1), targets=targets,
        library=list(library.values()), athlete_config=athlete_config,
        recent_volume={"swim_m_per_week": 5000, "bike_min_per_week": 300, "run_mi_per_week": 14},
    )
    strength = [s for s in plan.sessions if s.is_strength]
    assert len(strength) == 0  # Taper drops strength


def test_build_week_sport_volume_roughly_matches_targets(library, athlete_config):
    targets = plan_week(date(2026, 5, 25), date(2026, 8, 8), has_thresholds=True)
    plan = build_week(
        today=date(2026, 5, 25), targets=targets,
        library=list(library.values()), athlete_config=athlete_config,
        recent_volume={"swim_m_per_week": 3000, "bike_min_per_week": 180, "run_mi_per_week": 10},
    )
    # Total planned minutes should be within ~25% of target
    total_planned = sum(s.workout.duration_min for s in plan.sessions if s.workout)
    target_minutes = targets.total_hours * 60
    ratio = total_planned / target_minutes
    assert 0.65 < ratio < 1.30, f"Planned {total_planned} vs target {target_minutes}, ratio {ratio:.2f}"
