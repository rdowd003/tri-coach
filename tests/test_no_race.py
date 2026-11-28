"""No-race mode (Phase 4 step 2): an unset or already-past A-race plans base-phase weeks.

Before this, `periodizer.plan_week` clamped a past date to zero weeks out, which
`phase_for_weeks_out` maps to 'race_week' — so every week after the race planned as race week.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest
import yaml

from tri.commands.plan_week import a_race_date_from
from tri.library.loader import load_library
from tri.planner.periodizer import base_week_in_phase, plan_week
from tri.planner.renderer import render_overview
from tri.planner.scheduler import build_week

PROJECT_ROOT = Path(__file__).parent.parent
LIBRARY_DIR = PROJECT_ROOT / "library"
CONFIG_PATH = PROJECT_ROOT / "config" / "athlete.yaml"

MONDAY = date(2026, 11, 30)  # a Monday, well past the 2026-08-08 A-race


@pytest.fixture(scope="module")
def library():
    return load_library(LIBRARY_DIR)


@pytest.fixture(scope="module")
def athlete_config():
    with open(CONFIG_PATH) as f:
        return yaml.safe_load(f)


# === phase selection ===

def test_no_race_date_plans_base():
    t = plan_week(today=MONDAY, a_race_date=None, has_thresholds=True)
    assert t.phase == "base"
    assert t.has_race is False
    assert t.weeks_to_race == 0


def test_past_race_plans_base_not_race_week():
    t = plan_week(today=MONDAY, a_race_date=date(2026, 8, 8), has_thresholds=True)
    assert t.phase == "base"
    assert t.has_race is False


def test_race_yesterday_is_past():
    """A race that has happened is past, even by a day — next week is base, not race week."""
    t = plan_week(today=MONDAY, a_race_date=MONDAY - timedelta(days=1), has_thresholds=True)
    assert t.phase == "base"
    assert t.has_race is False


def test_race_later_this_week_is_still_race_week():
    """weeks_until floors to 0 for a race inside the planned week — that's race week, not base."""
    t = plan_week(today=MONDAY, a_race_date=MONDAY + timedelta(days=3), has_thresholds=True)
    assert t.phase == "race_week"
    assert t.has_race is True
    assert t.weeks_to_race == 0


def test_future_race_behavior_unchanged():
    """Weeks-out phases and the base counting-back rotation are untouched by no-race mode."""
    a_race = date(2026, 8, 8)
    assert plan_week(today=date(2026, 8, 3), a_race_date=a_race, has_thresholds=True).phase == "race_week"
    assert plan_week(today=date(2026, 7, 27), a_race_date=a_race, has_thresholds=True).phase == "taper"
    assert plan_week(today=date(2026, 7, 13), a_race_date=a_race, has_thresholds=True).phase == "peak"
    assert plan_week(today=date(2026, 6, 29), a_race_date=a_race, has_thresholds=True).phase == "build"

    far = plan_week(today=date(2026, 5, 25), a_race_date=a_race, has_thresholds=True)
    assert far.phase == "base"
    assert far.has_race is True
    assert far.week_in_phase == ((11 - far.weeks_to_race) % 4) + 1  # counted back from the race


# === the no-race base rotation ===

def test_base_rotation_is_anchored_to_iso_week():
    assert base_week_in_phase(date(2026, 11, 30)) == ((date(2026, 11, 30).isocalendar()[1] - 1) % 4) + 1
    # Same week always resolves the same way, whatever day it's asked about.
    assert base_week_in_phase(date(2026, 11, 30)) == base_week_in_phase(date(2026, 12, 6))


def test_base_rotation_progresses_and_recovers():
    """Four consecutive weeks walk the rotation and include exactly one recovery week."""
    weeks = [MONDAY + timedelta(weeks=i) for i in range(4)]
    targets = [plan_week(today=w, a_race_date=None, has_thresholds=True) for w in weeks]
    assert sorted(t.week_in_phase for t in targets) == [1, 2, 3, 4]
    assert sum(1 for t in targets if t.is_recovery_week) == 1
    # Recovery week is the light one.
    recovery = next(t for t in targets if t.is_recovery_week)
    assert all(recovery.total_hours <= t.total_hours for t in targets)


def test_no_race_uses_base_volume_and_quality():
    t = plan_week(today=MONDAY, a_race_date=None, has_thresholds=True)
    assert t.total_hours in (5.5, 6.5, 7.5, 5.0)
    assert t.quality_session_count == 2
    assert t.brick_count == 0
    assert sorted(t.sport_hours) == ["bike", "run", "swim"]


def test_no_race_note_explains_the_mode():
    t = plan_week(today=MONDAY, a_race_date=None, has_thresholds=True)
    assert any("No A-race" in n for n in t.notes)


def test_missing_thresholds_still_force_a_testing_week():
    """No-race mode is orthogonal to the testing-week override."""
    t = plan_week(today=MONDAY, a_race_date=None, has_thresholds=False)
    assert t.is_testing_week is True
    assert t.phase == "testing"
    assert t.has_race is False


# === plumbing: config read + render ===

def test_a_race_date_from_config():
    with open(CONFIG_PATH) as f:
        config = yaml.safe_load(f)
    assert a_race_date_from(config) == date(2026, 8, 8)
    assert a_race_date_from({}) is None
    assert a_race_date_from({"races": {"a_race": {}}}) is None
    assert a_race_date_from({"races": {"a_race": {"date": "2027-06-05"}}}) == date(2027, 6, 5)


def test_overview_renders_weeks_to_race_as_na(library, athlete_config):
    targets = plan_week(today=MONDAY, a_race_date=None, has_thresholds=True)
    plan = build_week(
        today=MONDAY, targets=targets, library=list(library.values()),
        athlete_config=athlete_config,
        recent_volume={"swim_m_per_week": 2000, "bike_min_per_week": 120, "run_mi_per_week": 8},
    )
    overview = render_overview(plan, athlete_config)
    assert "**Weeks to A-race:** n/a" in overview
    assert "Phase: Base" in overview.replace("**", "")


def test_no_race_week_still_schedules_sessions(library, athlete_config):
    """The end-to-end point of the mode: a past race no longer collapses the week to race week."""
    targets = plan_week(today=MONDAY, a_race_date=date(2026, 8, 8), has_thresholds=True)
    plan = build_week(
        today=MONDAY, targets=targets, library=list(library.values()),
        athlete_config=athlete_config,
        recent_volume={"swim_m_per_week": 2000, "bike_min_per_week": 120, "run_mi_per_week": 8},
    )
    trained = [s for s in plan.sessions if not s.is_rest]
    assert len(trained) >= 5
    assert {s.sport for s in trained} >= {"swim", "bike", "run"}
