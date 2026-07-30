"""Tests for plan-to-actual matching: tag extraction + renderer footer."""

from datetime import date
from pathlib import Path

import pytest
import yaml

from tri.ingest.activities import CUSTOM_SENTINEL, extract_plan_id
from tri.library.loader import load_library
from tri.planner.periodizer import plan_week
from tri.planner.renderer import render_day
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


# === extract_plan_id ===

def test_extract_plan_id_simple():
    assert extract_plan_id("[plan:test_run_threshold_1mile]") == "test_run_threshold_1mile"


def test_extract_plan_id_with_notes_before():
    assert extract_plan_id("Felt strong [plan:bike_endurance_z2_60] paced well") == "bike_endurance_z2_60"


def test_extract_plan_id_with_notes_after():
    assert extract_plan_id("[plan:swim_css_400s_3x400] hard but doable") == "swim_css_400s_3x400"


def test_extract_plan_id_case_insensitive():
    assert extract_plan_id("[PLAN:Test_Run_Threshold_1mile]") == "test_run_threshold_1mile"


def test_extract_plan_id_first_match_wins():
    """If somehow two tags appear, take the first."""
    assert extract_plan_id("[plan:first_one] then [plan:second_one]") == "first_one"


def test_extract_plan_id_no_tag():
    assert extract_plan_id("Just a regular note, no tag") is None


def test_extract_plan_id_empty_string():
    assert extract_plan_id("") is None


def test_extract_plan_id_none():
    assert extract_plan_id(None) is None


def test_extract_plan_id_malformed_brackets():
    """Make sure we don't match partial brackets or wrong syntax."""
    assert extract_plan_id("plan:nope") is None
    assert extract_plan_id("[plan nope]") is None
    assert extract_plan_id("[plan:]") is None
    assert extract_plan_id("[other:foo]") is None


def test_extract_plan_id_with_numbers_and_underscores():
    """Workout ids contain digits and underscores; both should be supported."""
    assert extract_plan_id("[plan:swim_css_400s_3x400]") == "swim_css_400s_3x400"
    assert extract_plan_id("[plan:test_bike_60min]") == "test_bike_60min"
    assert extract_plan_id("[plan:swim_4x200_z3]") == "swim_4x200_z3"


def test_extract_plan_id_accepts_hyphenated_session_key():
    """Session-key tags are hyphenated (e.g. 2026-w27-wednesday-swim) and must parse."""
    assert extract_plan_id("[plan:2026-w27-wednesday-swim]") == "2026-w27-wednesday-swim"
    assert extract_plan_id("[plan:test-run-1mile]") == "test-run-1mile"


def test_extract_plan_id_rejects_special_chars():
    """Dots and spaces are still not valid tag characters (hyphens now are — session keys)."""
    assert extract_plan_id("[plan:test.run.1mile]") is None
    assert extract_plan_id("[plan:test run 1mile]") is None


# === [custom] tag ===

def test_extract_custom_tag_alone():
    assert extract_plan_id("[custom]") == CUSTOM_SENTINEL


def test_extract_custom_tag_with_notes():
    assert extract_plan_id("[custom] free swim, felt good") == CUSTOM_SENTINEL
    assert extract_plan_id("Just messing around [custom]") == CUSTOM_SENTINEL


def test_extract_custom_tag_case_insensitive():
    assert extract_plan_id("[CUSTOM]") == CUSTOM_SENTINEL
    assert extract_plan_id("[Custom]") == CUSTOM_SENTINEL


def test_plan_tag_wins_over_custom():
    """If both tags somehow appear, [plan:...] wins (intentional override)."""
    assert extract_plan_id("[plan:swim_aerobic_2000] [custom]") == "swim_aerobic_2000"
    assert extract_plan_id("[custom] but actually [plan:swim_aerobic_2000]") == "swim_aerobic_2000"


def test_custom_sentinel_format():
    """Sentinel must be safely distinguishable from real workout ids."""
    # Real ids never start with underscore
    assert CUSTOM_SENTINEL.startswith("_")
    # Double underscore wrapping
    assert CUSTOM_SENTINEL.startswith("__") and CUSTOM_SENTINEL.endswith("__")


# === Renderer footer ===

def test_renderer_includes_plan_tag_footer(library, athlete_config):
    """Every rendered workout file should include a copy-paste [id:p<code>] block."""
    targets = plan_week(
        today=date(2026, 5, 25), a_race_date=date(2026, 8, 8),
        has_thresholds=False,
    )
    plan = build_week(
        today=date(2026, 5, 25), targets=targets,
        library=list(library.values()), athlete_config=athlete_config,
        recent_volume={"swim_m_per_week": 2000, "bike_min_per_week": 60, "run_mi_per_week": 5},
    )
    workout_sessions = [s for s in plan.sessions if s.workout is not None and not s.is_strength]
    assert len(workout_sessions) > 0

    from tri.planner.ids import slot_code
    for s in workout_sessions:
        code = slot_code("2026-W21", s.day, s.sport)
        rendered = render_day(s, athlete_config, short_id=code)
        expected_tag = f"[id:p{code}]"
        assert expected_tag in rendered, f"Missing {expected_tag} in rendered output for {s.workout.id}"
        assert "Tracking:" in rendered or "tracking" in rendered.lower()


def test_renderer_footer_includes_example(library, athlete_config):
    """Example line should show the user how to combine the tag with notes."""
    targets = plan_week(
        today=date(2026, 5, 25), a_race_date=date(2026, 8, 8),
        has_thresholds=False,
    )
    plan = build_week(
        today=date(2026, 5, 25), targets=targets,
        library=list(library.values()), athlete_config=athlete_config,
        recent_volume={"swim_m_per_week": 2000, "bike_min_per_week": 60, "run_mi_per_week": 5},
    )
    workout_session = next((s for s in plan.sessions if s.workout is not None and not s.is_strength), None)
    assert workout_session is not None
    rendered = render_day(workout_session, athlete_config)
    # The example shows "[plan:<id>] felt strong..." pattern
    assert "felt strong" in rendered.lower() or "Example" in rendered


def test_renderer_rest_day_no_tag(athlete_config):
    """Rest days shouldn't have a [plan:...] tag — no workout to track."""
    from tri.planner.scheduler import PlannedSession
    rest = PlannedSession(
        day="friday", day_date=date(2026, 5, 29),
        time_of_day="all_day", sport="rest", is_rest=True,
        note="Rest day.",
    )
    rendered = render_day(rest, athlete_config)
    assert "[plan:" not in rendered
    assert "[id:" not in rendered


def test_renderer_strength_no_tag(athlete_config):
    """Strength sessions are group classes, no library workout id."""
    from tri.planner.scheduler import PlannedSession
    strength = PlannedSession(
        day="tuesday", day_date=date(2026, 5, 26),
        time_of_day="am", sport="strength", is_strength=True,
        strength_class="upper_body",
    )
    rendered = render_day(strength, athlete_config)
    assert "[plan:" not in rendered
    assert "[id:" not in rendered
