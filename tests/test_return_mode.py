"""Return-to-training mode: thresholds, the session guarantee, and where it may place.

Legality is the point of most of these: the guarantee pass may never use the rest day, a
[blocked] day, a day before as_of, or the PM slot of a day whose hard block runs into the
evening. When it can't place a session legally it skips it and says so.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest
import yaml

from tri.library.loader import load_library
from tri.planner import return_mode as rm
from tri.planner.periodizer import plan_week
from tri.planner.return_mode import INACTIVE, assess, evening_hard_block_days
from tri.planner.scheduler import DAYS, build_week

PROJECT_ROOT = Path(__file__).parent.parent
MONDAY = date(2026, 12, 7)

ZERO = {"swim_m_per_week": 0.0, "bike_min_per_week": 0.0, "run_mi_per_week": 0.0}
HEALTHY = {"swim_m_per_week": 6000.0, "bike_min_per_week": 180.0, "run_mi_per_week": 15.0}
SWIM_BEHIND = {"swim_m_per_week": 600.0, "bike_min_per_week": 120.0, "run_mi_per_week": 12.0}
# Everything just cleared its return threshold but nothing has cleared the VO2 band yet.
JUST_BACK = {"swim_m_per_week": 1250.0, "bike_min_per_week": 60.0, "run_mi_per_week": 4.5}
# What a normal week's 28-day averages look like in steady state. Run dips to ~5.5 when a
# 45-minute run lands in the window, which is why its VO2 band is 5.0 and not 6.0.
STEADY_STATE = {"swim_m_per_week": 2000.0, "bike_min_per_week": 140.0, "run_mi_per_week": 5.5}

INTENSITY = ("threshold", "vo2", "tempo", "race_prep")


@pytest.fixture(scope="module")
def library():
    return load_library(PROJECT_ROOT / "library")


@pytest.fixture(scope="module")
def athlete_config():
    with open(PROJECT_ROOT / "config" / "athlete.yaml") as f:
        return yaml.safe_load(f)


def _build(library, athlete_config, recent_volume, monday=MONDAY, **kw):
    targets = plan_week(today=monday, a_race_date=None, has_thresholds=True,
                        recent_volume=recent_volume)
    return build_week(
        today=monday, targets=targets, library=list(library.values()),
        athlete_config=athlete_config, recent_volume=recent_volume, **kw
    )


def _trained(plan, sport=None):
    return [s for s in plan.sessions
            if s.workout is not None and not s.is_strength
            and (sport is None or s.sport == sport)]


# === assess: the volume bands ===

def test_zero_volume_is_stage_one():
    mode = assess(ZERO)
    assert mode.active is True
    assert mode.stage == 1
    assert mode.near_zero is True
    assert mode.sports == frozenset({"swim", "bike", "run"})
    assert mode.volume_scale == 0.6


def test_one_sport_behind_is_stage_two():
    mode = assess(SWIM_BEHIND)
    assert mode.stage == 2
    assert mode.near_zero is False
    assert mode.sports == frozenset({"swim"})
    assert mode.volume_scale == 0.8


def test_healthy_volume_is_inactive():
    assert assess(HEALTHY) == INACTIVE


def test_just_back_is_stage_three_with_vo2_held_back():
    """Out of return mode but not yet cleared for VO2 — the band that stands in for
    'the first week back'."""
    mode = assess(JUST_BACK)
    assert mode.active is True
    assert mode.stage == 3
    assert mode.sports == frozenset()
    assert mode.no_vo2_sports == frozenset({"swim", "bike", "run"})
    assert mode.volume_scale == 1.0           # hours are normal again
    assert mode.excluded_foci("run") == ["vo2"]
    assert mode.easy_only("run") is False


def test_vo2_unlock_boundaries():
    for sport, key in rm.VOLUME_KEY.items():
        under = {**HEALTHY, key: rm.VO2_UNLOCK[sport] - 0.01}
        assert sport in assess(under).no_vo2_sports
        at = {**HEALTHY, key: rm.VO2_UNLOCK[sport]}
        assert sport not in assess(at).no_vo2_sports


def test_vo2_unlock_is_above_the_return_threshold():
    """Otherwise stage 3 could never happen — a sport would clear both bands at once."""
    for sport in rm.SPORTS:
        assert rm.VO2_UNLOCK[sport] > rm.RETURN_THRESHOLDS[sport]


def test_steady_state_volume_is_not_return_mode():
    """A normal week must not relabel itself 'stage 3'. Run's 28-day average oscillates around
    5.5–7 mi in steady state, so its VO2 band sits at 5.0 rather than 6.0."""
    assert assess(STEADY_STATE) == INACTIVE
    for run_mi in (5.0, 5.5, 6.3, 7.1):
        volume = {**STEADY_STATE, "run_mi_per_week": run_mi}
        assert assess(volume) == INACTIVE, f"run {run_mi} mi/wk read as return mode"


def test_unknown_volume_is_inactive():
    """--no-db passes zeros; not having looked is not evidence of a restart."""
    assert assess(ZERO, volume_known=False) == INACTIVE
    assert assess(None) == INACTIVE
    assert assess({}) == INACTIVE


def test_return_threshold_boundaries():
    """At the threshold the sport is out of return mode; a hair under it is in."""
    for sport, key in rm.VOLUME_KEY.items():
        at = {**HEALTHY, key: rm.RETURN_THRESHOLDS[sport]}
        assert sport not in assess(at).sports
        under = {**HEALTHY, key: rm.RETURN_THRESHOLDS[sport] - 0.01}
        assert sport in assess(under).sports


def test_near_zero_needs_all_three_sports_down():
    """One trained sport keeps the week out of stage 1 — 'total volume near zero' means total."""
    almost = {"swim_m_per_week": 0.0, "bike_min_per_week": 0.0,
              "run_mi_per_week": rm.NEAR_ZERO_FLOORS["run"]}
    mode = assess(almost)
    assert mode.near_zero is False
    assert mode.stage == 2


def test_swim_return_threshold_clears_the_library_gate():
    """Leaving return mode must not land in a dead zone: the swim threshold sits above the
    library's lowest real gate (1500 m prereq × the selector's 50% allowance)."""
    assert rm.RETURN_THRESHOLDS["swim"] > 750.0


def test_reason_names_the_stage_and_the_volumes():
    """Printed verbatim by the CLI and the overview, so it has to carry the why. The stage is
    named rather than a week number — there's no stored history to count weeks from."""
    reason = assess(ZERO).reason
    assert "stage 1 of 3" in reason and "near zero" in reason
    assert "swim 0m" in reason and "60%" in reason
    assert "rebuilding swim" in assess(SWIM_BEHIND).reason
    assert "VO2 held back" in assess(JUST_BACK).reason


# === no intensity on a restart (part 3) ===

def test_near_zero_week_has_no_intensity_at_all(library, athlete_config):
    plan = _build(library, athlete_config, ZERO)
    assert [s.workout.id for s in _trained(plan) if s.workout.focus in INTENSITY] == []


def test_near_zero_week_has_no_intensity_in_secondary_focus(library, athlete_config):
    """An endurance ride with a tempo block in it is still tempo work."""
    plan = _build(library, athlete_config, ZERO)
    for s in _trained(plan):
        assert not any(f in INTENSITY for f in s.workout.secondary_focus), s.workout.id


def test_near_zero_week_cuts_hours_to_60_percent():
    full = plan_week(today=MONDAY, a_race_date=None, has_thresholds=True)
    restart = plan_week(today=MONDAY, a_race_date=None, has_thresholds=True, recent_volume=ZERO)
    assert restart.total_hours == pytest.approx(round(full.total_hours * 0.6, 1), abs=0.11)


def test_stage_two_cuts_hours_to_80_percent():
    full = plan_week(today=MONDAY, a_race_date=None, has_thresholds=True)
    partial = plan_week(today=MONDAY, a_race_date=None, has_thresholds=True,
                        recent_volume=SWIM_BEHIND)
    assert partial.total_hours == pytest.approx(round(full.total_hours * 0.8, 1), abs=0.11)


def test_stage_three_keeps_full_hours():
    full = plan_week(today=MONDAY, a_race_date=None, has_thresholds=True)
    back = plan_week(today=MONDAY, a_race_date=None, has_thresholds=True,
                     recent_volume=JUST_BACK)
    assert back.total_hours == full.total_hours


def test_near_zero_week_drops_bricks():
    """Nothing to brick off yet. Checked in a phase that would otherwise schedule one."""
    a_race = MONDAY + timedelta(weeks=5)      # build phase → brick_count 1
    full = plan_week(today=MONDAY, a_race_date=a_race, has_thresholds=True)
    assert full.brick_count >= 1
    restart = plan_week(today=MONDAY, a_race_date=a_race, has_thresholds=True,
                        recent_volume=ZERO)
    assert restart.brick_count == 0


def test_quality_slots_become_easy_aerobic_not_deleted(library, athlete_config):
    """The week keeps its shape: the midweek quality days still hold sessions."""
    plan = _build(library, athlete_config, ZERO)
    assert len(_trained(plan)) >= 4
    assert all(s.workout.focus in ("endurance", "recovery", "technique") for s in _trained(plan))


def test_stage_two_keeps_intensity_for_trained_sports(library, athlete_config):
    """Swim is rebuilding; bike and run are trained, so their quality work survives."""
    plan = _build(library, athlete_config, SWIM_BEHIND)
    assert any(s.workout.focus in INTENSITY for s in _trained(plan) if s.sport != "swim")
    assert all(s.workout.focus not in INTENSITY for s in _trained(plan, "swim"))


def test_stage_three_allows_threshold_but_no_vo2(library, athlete_config):
    """First week back: tempo and threshold only."""
    plan = _build(library, athlete_config, JUST_BACK)
    foci = {s.workout.focus for s in _trained(plan)}
    assert "vo2" not in foci
    for s in _trained(plan):
        assert "vo2" not in s.workout.secondary_focus, s.workout.id


def test_vo2_returns_once_the_band_is_cleared(library, athlete_config):
    """Sanity check on the ramp's end state: nothing blocks VO2 at full volume."""
    mode = assess(HEALTHY)
    assert mode == INACTIVE
    assert mode.excluded_foci("run") == []


# === evening hard blocks ===

def test_evening_hard_blocks_from_config(athlete_config):
    """athlete.yaml has school on Tuesday and Thursday evenings."""
    assert evening_hard_block_days(athlete_config) == frozenset({"tuesday", "thursday"})


def test_evening_block_detected_from_hours_alone():
    cfg = {"schedule": {"hard_blocks": [{"day": "monday", "hours": "18:00-21:00"}]}}
    assert evening_hard_block_days(cfg) == frozenset({"monday"})


def test_daytime_block_is_not_an_evening_block():
    cfg = {"schedule": {"hard_blocks": [
        {"day": "monday", "time": "morning", "hours": "09:00-12:00"},
        {"day": "sunday", "hours": "not-a-range"},
        {"day": "", "time": "evening"},
        "junk",
    ]}}
    assert evening_hard_block_days(cfg) == frozenset()


def test_no_schedule_config_is_safe():
    assert evening_hard_block_days({}) == frozenset()


# === the session guarantee ===

def test_every_sport_with_a_target_gets_a_session(library, athlete_config):
    plan = _build(library, athlete_config, ZERO)
    for sport in ("swim", "bike", "run"):
        assert _trained(plan, sport), f"{sport} has no session"


def test_gated_swim_gets_two_sessions_when_a_legal_day_exists(library, athlete_config):
    """Two easy swims a week is what moves swim's 28-day average.

    The quota competes with two later constraints — one double day per week, and the week's hour
    target — so it isn't always reachable. When the second swim is dropped it is reported, never
    silently missing. The week of 2026-11-30 has room; MONDAY (2026-12-07) does not.
    """
    plan = _build(library, athlete_config, ZERO)
    swims = _trained(plan, "swim")
    assert len(swims) >= 1
    if len(swims) < 2:
        assert any("swim session 2 of 2" in r for r in plan.rejected_reasons), (
            plan.rejected_reasons
        )

    roomy = _build(library, athlete_config, ZERO, monday=date(2026, 11, 30))
    assert len(_trained(roomy, "swim")) == 2
    assert roomy.rejected_reasons == []


def test_guaranteed_sessions_are_easy(library, athlete_config):
    plan = _build(library, athlete_config, ZERO)
    for s in _trained(plan, "swim"):
        assert s.workout.focus in ("recovery", "technique", "endurance")


def test_guaranteed_sessions_are_distinct_workouts(library, athlete_config):
    plan = _build(library, athlete_config, ZERO)
    ids = [s.workout.id for s in _trained(plan)]
    assert len(ids) == len(set(ids))


def test_never_places_on_the_rest_day(library, athlete_config):
    plan = _build(library, athlete_config, ZERO)
    rest_day = athlete_config["schedule"]["recovery_day"]
    assert all(s.is_rest for s in plan.sessions if s.day == rest_day)


def test_never_adds_a_pm_session_to_an_evening_blocked_day(library, athlete_config):
    """Tuesday and Thursday evenings are school — strength in the morning is all they get."""
    plan = _build(library, athlete_config, ZERO)
    for day in evening_hard_block_days(athlete_config):
        assert all(s.is_strength for s in plan.sessions if s.day == day)


def test_respects_blocked_days(library, athlete_config):
    """A [blocked] calendar day is out of the pool for guaranteed sessions too."""
    open_days = ["monday", "wednesday", "saturday", "sunday"]
    plan = _build(library, athlete_config, ZERO, available_days=open_days)
    assert all(s.day in open_days or s.is_rest or s.is_strength for s in plan.sessions)


def test_respects_as_of(library, athlete_config):
    """Replanning mid-week must not place a guaranteed session on a day already past."""
    as_of = MONDAY + timedelta(days=4)  # Friday
    plan = _build(library, athlete_config, ZERO, as_of=as_of)
    fresh = [s for s in plan.sessions if not s.is_rest]
    assert all(s.day_date >= as_of for s in fresh), [
        (s.day, s.sport) for s in fresh if s.day_date < as_of
    ]


def test_unplaceable_session_is_skipped_and_reported(library, athlete_config):
    """One open day can't hold two swims — the second is skipped and the reason says why."""
    plan = _build(library, athlete_config, ZERO, available_days=["monday"])
    assert len(_trained(plan, "swim")) < 2
    assert any("no legal day left" in r for r in plan.rejected_reasons)


def test_healthy_week_has_no_guaranteed_sessions(library, athlete_config):
    plan = _build(library, athlete_config, HEALTHY)
    assert not any(s.note and "Return to training" in s.note for s in plan.sessions)
    assert plan.rejected_reasons == []


def test_stage_two_only_restricts_the_behind_sport(library, athlete_config):
    """Swim is rebuilding; bike and run are trained, so only swim is held to easy sessions."""
    plan = _build(library, athlete_config, SWIM_BEHIND)
    swims = _trained(plan, "swim")
    assert swims
    assert all(s.workout.focus in ("recovery", "technique", "endurance") for s in swims)
    assert len(swims) == 2 or any("swim session 2 of 2" in r for r in plan.rejected_reasons)


def test_one_session_per_day_per_sport(library, athlete_config):
    plan = _build(library, athlete_config, ZERO)
    seen = [(s.day, s.sport) for s in _trained(plan)]
    assert len(seen) == len(set(seen))


def test_pm_doubling_lands_on_a_legal_day(library, athlete_config):
    """A second session shares a day only when that day is legal and has a free PM slot."""
    plan = _build(library, athlete_config, ZERO)
    evening_blocked = evening_hard_block_days(athlete_config)
    for s in _trained(plan):
        if s.time_of_day == "pm":
            assert s.day not in evening_blocked
            assert sum(1 for o in plan.sessions
                       if o.day == s.day and o.time_of_day == "pm") == 1


# === the output line (part 5) ===

def test_overview_announces_return_mode(library, athlete_config):
    from tri.planner.renderer import render_overview

    overview = render_overview(_build(library, athlete_config, ZERO), athlete_config)
    assert "Return to training" in overview
    assert "stage 1 of 3" in overview          # the stage, not a week number
    assert "near zero" in overview             # why
    assert "60%" in overview                   # what it did about it


def test_overview_names_the_rebuilding_sport(library, athlete_config):
    from tri.planner.renderer import render_overview

    overview = render_overview(_build(library, athlete_config, SWIM_BEHIND), athlete_config)
    assert "stage 2 of 3" in overview and "rebuilding swim" in overview


def test_overview_is_silent_on_a_normal_week(library, athlete_config):
    from tri.planner.renderer import render_overview

    overview = render_overview(_build(library, athlete_config, HEALTHY), athlete_config)
    assert "Return to training" not in overview


def test_sports_not_in_the_week_are_not_invented(library, athlete_config):
    """Only sports the periodizer gave hours to are guaranteed."""
    plan = _build(library, athlete_config, ZERO)
    assert all(s.sport in ("swim", "bike", "run", "strength", "rest") for s in plan.sessions)
