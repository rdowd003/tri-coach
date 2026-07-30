"""Tests for the test-variant filter and race-sim week behavior."""
from datetime import date
from pathlib import Path

import pytest
import yaml

from tri.library.loader import load_library
from tri.planner.periodizer import plan_week
from tri.planner.scheduler import build_week, _pick_test_for_sport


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


# === _pick_test_for_sport tests ===

def test_pick_test_for_sport_short_run(library):
    tests = [w for w in library.values() if w.is_test or w.focus == "test"]
    chosen = _pick_test_for_sport(tests, "run", "short")
    assert chosen is not None
    assert chosen.sport == "run"
    # Should pick the 1-mile, not the 5K
    assert "mile" in chosen.id.lower() or chosen.test_variant in ("short", "both")


def test_pick_test_for_sport_full_run(library):
    tests = [w for w in library.values() if w.is_test or w.focus == "test"]
    chosen = _pick_test_for_sport(tests, "run", "full")
    assert chosen is not None
    assert chosen.sport == "run"
    # Should pick the 5K
    assert "5k" in chosen.id.lower() or chosen.test_variant in ("full", "both")


def test_pick_test_for_sport_short_bike(library):
    tests = [w for w in library.values() if w.is_test or w.focus == "test"]
    chosen = _pick_test_for_sport(tests, "bike", "short")
    assert chosen is not None
    assert chosen.sport == "bike"
    assert chosen.test_variant in ("short", "both")
    # Should NOT pick the 60-min full test
    assert "60min" not in chosen.id.lower()


def test_pick_test_for_sport_full_bike(library):
    tests = [w for w in library.values() if w.is_test or w.focus == "test"]
    chosen = _pick_test_for_sport(tests, "bike", "full")
    assert chosen is not None
    assert chosen.sport == "bike"
    # Should pick the 60-min, not the ramp or 20-min
    assert chosen.test_variant in ("full", "both")


def test_pick_test_for_sport_swim_both_variants(library):
    """Swim test is variant=both — should be picked regardless of variant flag."""
    tests = [w for w in library.values() if w.is_test or w.focus == "test"]
    short = _pick_test_for_sport(tests, "swim", "short")
    full = _pick_test_for_sport(tests, "swim", "full")
    assert short is not None
    assert full is not None
    assert short.sport == "swim"
    assert full.sport == "swim"
    # Both should pick the CSS test since it has variant=both
    assert short.id == full.id == "test_css_swim"


# === Periodizer flag tests ===

def test_force_testing_week_overrides_thresholds():
    targets = plan_week(
        today=date(2026, 6, 15),
        a_race_date=date(2026, 8, 8),
        has_thresholds=True,  # would normally NOT be a testing week
        force_testing_week=True,
    )
    assert targets.is_testing_week
    assert targets.phase == "testing"


def test_test_variant_propagates_to_targets():
    targets = plan_week(
        today=date(2026, 5, 25),
        a_race_date=date(2026, 8, 8),
        has_thresholds=False,
        test_variant="full",
    )
    assert targets.test_variant == "full"


def test_test_variant_default_is_short():
    targets = plan_week(
        today=date(2026, 5, 25),
        a_race_date=date(2026, 8, 8),
        has_thresholds=False,
    )
    assert targets.test_variant == "short"


def test_force_race_sim_marks_week():
    targets = plan_week(
        today=date(2026, 7, 6),  # ~peak phase
        a_race_date=date(2026, 8, 8),
        has_thresholds=True,
        force_race_sim=True,
    )
    assert targets.is_race_sim_week
    assert not targets.is_testing_week
    assert targets.phase == "race_sim"


def test_race_sim_overrides_testing_when_both_forced():
    targets = plan_week(
        today=date(2026, 7, 6),
        a_race_date=date(2026, 8, 8),
        has_thresholds=False,  # would normally trigger testing
        force_race_sim=True,
    )
    assert targets.is_race_sim_week
    assert not targets.is_testing_week


# === Scheduler tests for test variants ===

def test_testing_week_short_variant_picks_mile(library, athlete_config):
    targets = plan_week(
        today=date(2026, 5, 25),
        a_race_date=date(2026, 8, 8),
        has_thresholds=False,
        test_variant="short",
    )
    plan = build_week(
        today=date(2026, 5, 25), targets=targets,
        library=list(library.values()), athlete_config=athlete_config,
        recent_volume={"swim_m_per_week": 2000, "bike_min_per_week": 60, "run_mi_per_week": 5},
    )
    run_test = next((s for s in plan.sessions if s.is_test and s.sport == "run"), None)
    assert run_test is not None
    assert run_test.workout.test_variant in ("short", "both")
    # Should be the 1-mile, not the 5K
    assert "mile" in run_test.workout.id.lower()


def test_testing_week_full_variant_picks_5k(library, athlete_config):
    targets = plan_week(
        today=date(2026, 5, 25),
        a_race_date=date(2026, 8, 8),
        has_thresholds=False,
        test_variant="full",
    )
    plan = build_week(
        today=date(2026, 5, 25), targets=targets,
        library=list(library.values()), athlete_config=athlete_config,
        recent_volume={"swim_m_per_week": 2000, "bike_min_per_week": 60, "run_mi_per_week": 5},
    )
    run_test = next((s for s in plan.sessions if s.is_test and s.sport == "run"), None)
    assert run_test is not None
    assert "5k" in run_test.workout.id.lower()

    bike_test = next((s for s in plan.sessions if s.is_test and s.sport == "bike"), None)
    assert bike_test is not None
    assert bike_test.workout.test_variant in ("full", "both")


def test_testing_week_default_is_short(library, athlete_config):
    """When no variant is specified, default to short."""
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
    run_test = next((s for s in plan.sessions if s.is_test and s.sport == "run"), None)
    assert run_test is not None
    assert "mile" in run_test.workout.id.lower()


# === Scheduler tests for race-sim week ===

def test_race_sim_week_schedules_sim_on_saturday(library, athlete_config):
    targets = plan_week(
        today=date(2026, 7, 6),
        a_race_date=date(2026, 8, 8),
        has_thresholds=True,
        force_race_sim=True,
    )
    plan = build_week(
        today=date(2026, 7, 6), targets=targets,
        library=list(library.values()), athlete_config=athlete_config,
        recent_volume={"swim_m_per_week": 5000, "bike_min_per_week": 240, "run_mi_per_week": 14},
    )
    sim_session = next((s for s in plan.sessions if s.is_race_sim), None)
    assert sim_session is not None
    assert sim_session.day == "saturday"
    assert sim_session.workout.is_race_sim


def test_race_sim_week_has_friday_rest(library, athlete_config):
    targets = plan_week(
        today=date(2026, 7, 6),
        a_race_date=date(2026, 8, 8),
        has_thresholds=True,
        force_race_sim=True,
    )
    plan = build_week(
        today=date(2026, 7, 6), targets=targets,
        library=list(library.values()), athlete_config=athlete_config,
        recent_volume={"swim_m_per_week": 5000, "bike_min_per_week": 240, "run_mi_per_week": 14},
    )
    friday = next((s for s in plan.sessions if s.day == "friday"), None)
    assert friday is not None
    assert friday.is_rest


def test_race_sim_week_lower_volume_than_normal(library, athlete_config):
    sim_targets = plan_week(
        today=date(2026, 7, 6), a_race_date=date(2026, 8, 8),
        has_thresholds=True, force_race_sim=True,
    )
    normal_targets = plan_week(
        today=date(2026, 7, 6), a_race_date=date(2026, 8, 8),
        has_thresholds=True,
    )
    assert sim_targets.total_hours < normal_targets.total_hours


def test_race_sim_week_skips_thursday_strength(library, athlete_config):
    """Race-sim week keeps Tuesday gym only — too close to Saturday sim for Thursday."""
    targets = plan_week(
        today=date(2026, 7, 6), a_race_date=date(2026, 8, 8),
        has_thresholds=True, force_race_sim=True,
    )
    plan = build_week(
        today=date(2026, 7, 6), targets=targets,
        library=list(library.values()), athlete_config=athlete_config,
        recent_volume={"swim_m_per_week": 5000, "bike_min_per_week": 240, "run_mi_per_week": 14},
    )
    strength_days = [s.day for s in plan.sessions if s.is_strength]
    assert "thursday" not in strength_days


# === Library validation: race sim and new tests load cleanly ===

def test_race_sim_workout_exists_in_library(library):
    race_sims = [w for w in library.values() if w.is_race_sim]
    assert len(race_sims) >= 1
    sim = race_sims[0]
    assert sim.sport == "brick"
    assert sim.focus == "race_prep"


def test_new_test_variants_in_library(library):
    tests = [w for w in library.values() if w.is_test or w.focus == "test"]
    # Should have both short and full run tests
    run_tests = [w for w in tests if w.sport == "run"]
    variants = {w.test_variant for w in run_tests if w.test_variant}
    assert "short" in variants
    assert "full" in variants

    # Should have a 60-min bike test
    bike_60 = [w for w in tests if w.sport == "bike" and "60min" in w.id]
    assert len(bike_60) == 1
    assert bike_60[0].test_variant == "full"
