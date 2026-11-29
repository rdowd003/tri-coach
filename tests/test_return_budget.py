"""A return week must never exceed its own hour target.

Review of 149c522: a stage-1 week totalled 265 min against a 198 min target — heavier than the
same week planned at full fitness (255 min). Only the fill loop was budget-aware; the long
session asked for a hardcoded 90 min and the quality slot for 45, so bike alone booked 135 min
against an 84 min target, and the guarantee pass stacked two PM sessions on top.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
import yaml

from tri.library.loader import load_library
from tri.library.selector import SelectionCriteria, select_workout
from tri.planner import return_mode as rm
from tri.planner.periodizer import plan_week
from tri.planner.scheduler import build_week

PROJECT_ROOT = Path(__file__).parent.parent

ZERO = {"swim_m_per_week": 0.0, "bike_min_per_week": 0.0, "run_mi_per_week": 0.0}
SWIM_BEHIND = {"swim_m_per_week": 600.0, "bike_min_per_week": 120.0, "run_mi_per_week": 12.0}
JUST_BACK = {"swim_m_per_week": 1250.0, "bike_min_per_week": 60.0, "run_mi_per_week": 5.0}
HEALTHY = {"swim_m_per_week": 6000.0, "bike_min_per_week": 180.0, "run_mi_per_week": 15.0}

# Four consecutive Mondays: ISO weeks 49–52, so every position in the base rotation (and so
# every weekly hour target, 5.5 / 6.5 / 7.5 / 5.0) is covered.
MONDAYS = [date(2026, 11, 30), date(2026, 12, 7), date(2026, 12, 14), date(2026, 12, 21)]


@pytest.fixture(scope="module")
def library():
    return load_library(PROJECT_ROOT / "library")


@pytest.fixture(scope="module")
def athlete_config():
    with open(PROJECT_ROOT / "config" / "athlete.yaml") as f:
        return yaml.safe_load(f)


def _plan(library, athlete_config, monday, recent_volume):
    targets = plan_week(today=monday, a_race_date=None, has_thresholds=True,
                        recent_volume=recent_volume)
    plan = build_week(
        today=monday, targets=targets, library=list(library.values()),
        athlete_config=athlete_config, recent_volume=recent_volume,
    )
    return targets, plan


def _total_min(plan) -> float:
    return sum(s.workout.duration_min for s in plan.sessions if s.workout)


def _double_days(plan) -> list[str]:
    counts: dict[str, int] = {}
    for s in plan.sessions:
        if s.workout:
            counts[s.day] = counts.get(s.day, 0) + 1
    return sorted(d for d, n in counts.items() if n > 1)


def _durations(plan, sport=None) -> list[float]:
    return [s.workout.duration_min for s in plan.sessions
            if s.workout and (sport is None or s.sport == sport)]


# === the hard constraint ===

@pytest.mark.parametrize("monday", MONDAYS)
@pytest.mark.parametrize("volume,label", [(ZERO, "stage1"), (SWIM_BEHIND, "stage2")])
def test_return_week_never_exceeds_its_hour_target(library, athlete_config, monday, volume, label):
    targets, plan = _plan(library, athlete_config, monday, volume)
    assert targets.return_mode.active
    assert _total_min(plan) <= targets.total_hours * 60, (
        f"{label} {monday}: {_total_min(plan):.0f} min against a "
        f"{targets.total_hours * 60:.0f} min target"
    )


@pytest.mark.parametrize("monday", MONDAYS)
def test_return_week_is_lighter_than_the_same_week_at_full_fitness(
    library, athlete_config, monday
):
    """The review's real complaint: a restart week was heavier than a normal one."""
    _, restart = _plan(library, athlete_config, monday, ZERO)
    _, healthy = _plan(library, athlete_config, monday, HEALTHY)
    assert _total_min(restart) < _total_min(healthy)


@pytest.mark.parametrize("monday", MONDAYS)
def test_sport_target_is_a_preference_not_a_hard_limit(library, athlete_config, monday):
    """A sport may run over its own share as long as the week holds.

    As a hard limit the sport's unspent minutes killed the Sunday ride outright — bike capped at
    84 − 45 = 39 min, and no endurance ride is that short — leaving a 130-minute week with one
    ride. The sport share now shapes the ask; only the week total is enforced.
    """
    targets, plan = _plan(library, athlete_config, monday, ZERO)
    assert _total_min(plan) <= targets.total_hours * 60
    # Nothing is required to overshoot, but the budget must permit it: the long ride does.
    assert sum(_durations(plan, "bike")) > 0


# === the caps ===

@pytest.mark.parametrize("monday", MONDAYS)
def test_stage_one_has_no_session_over_sixty_minutes(library, athlete_config, monday):
    _, plan = _plan(library, athlete_config, monday, ZERO)
    assert max(_durations(plan)) <= rm.STAGE_SESSION_CAP_MIN[1]


@pytest.mark.parametrize("monday", MONDAYS)
def test_stage_two_has_no_session_over_ninety_minutes(library, athlete_config, monday):
    _, plan = _plan(library, athlete_config, monday, SWIM_BEHIND)
    assert max(_durations(plan)) <= rm.STAGE_SESSION_CAP_MIN[2]


@pytest.mark.parametrize("monday", MONDAYS)
def test_first_run_back_is_capped_at_thirty_minutes(library, athlete_config, monday):
    _, plan = _plan(library, athlete_config, monday, ZERO)
    runs = _durations(plan, "run")
    assert runs, "no run scheduled"
    assert runs[0] <= rm.STAGE_FIRST_RUN_CAP_MIN[1]


@pytest.mark.parametrize("monday", MONDAYS)
def test_long_session_is_dropped_or_shrunk_in_stage_one(library, athlete_config, monday):
    """A 90-minute long ride is what blew the budget; in stage 1 it can't survive at full length."""
    _, plan = _plan(library, athlete_config, monday, ZERO)
    assert all(d <= rm.STAGE_SESSION_CAP_MIN[1] for d in _durations(plan, "bike"))


@pytest.mark.parametrize("monday", MONDAYS)
def test_at_most_one_double_day(library, athlete_config, monday):
    _, plan = _plan(library, athlete_config, monday, ZERO)
    assert len(_double_days(plan)) <= rm.MAX_GUARANTEE_PM_SESSIONS


# === nothing changes outside return mode ===

@pytest.mark.parametrize("monday", MONDAYS)
def test_normal_week_keeps_its_long_session(library, athlete_config, monday):
    """The caps are return-mode only: a healthy week still gets its 90-minute ride."""
    _, plan = _plan(library, athlete_config, monday, HEALTHY)
    assert max(_durations(plan)) > rm.STAGE_SESSION_CAP_MIN[1]


@pytest.mark.parametrize("monday", MONDAYS)
def test_stage_three_is_not_capped(library, athlete_config, monday):
    """Stage 3 is normal volume with VO2 held back, so it must plan like a normal week — the
    caps and the budget trimming are for stages 1 and 2 only."""
    targets, plan = _plan(library, athlete_config, monday, JUST_BACK)
    _, healthy = _plan(library, athlete_config, monday, HEALTHY)

    assert targets.return_mode.stage == 3
    assert targets.return_mode.session_cap_min() is None
    assert targets.return_mode.volume_scale == 1.0
    assert max(_durations(plan)) == max(_durations(healthy))
    assert _total_min(plan) == _total_min(healthy)


def test_no_double_days_in_a_normal_week(library, athlete_config):
    _, plan = _plan(library, athlete_config, MONDAYS[0], HEALTHY)
    assert _double_days(plan) == []


# === the week from the review ===

REVIEWED_MONDAY = date(2026, 11, 30)


def test_reviewed_week_fits_its_target(library, athlete_config):
    """The exact case from the 149c522 review: zero volume, week of 2026-11-30.

    Was 265 min against a 198 min target, with two double days and a 50-minute first run.
    """
    targets, plan = _plan(library, athlete_config, REVIEWED_MONDAY, ZERO)

    assert targets.return_mode.stage == 1
    assert targets.total_hours * 60 == pytest.approx(198.0)

    total = _total_min(plan)
    assert total <= targets.total_hours * 60, f"{total:.0f} min against 198"
    assert len(_double_days(plan)) <= 1, _double_days(plan)
    assert all(d <= 30.0 for d in _durations(plan, "run")), _durations(plan, "run")


def test_reviewed_week_matches_the_expected_shape(library, athlete_config):
    """The week the fix was specified against: a ride Monday, a run Wednesday, a swim Saturday,
    an easy 45–60 min ride Sunday, and the second swim as the week's one PM session."""
    targets, plan = _plan(library, athlete_config, REVIEWED_MONDAY, ZERO)
    # The day's main session: its AM slot, or its only slot. Wednesday holds two (run + swim).
    main = {}
    for s in plan.sessions:
        if s.workout and (s.day not in main or s.time_of_day != "pm"):
            main[s.day] = s

    assert main["monday"].sport == "bike"
    assert main["wednesday"].sport == "run"
    assert main["saturday"].sport == "swim"

    sunday = main["sunday"]
    assert sunday.sport == "bike"
    assert 45 <= sunday.workout.duration_min <= 60
    assert sunday.workout.focus == "endurance"          # Z2, not whatever scored best

    pm = [s for s in plan.sessions if s.workout and s.time_of_day == "pm" and s.sport == "swim"]
    assert len(pm) == 1
    assert len([s for s in plan.sessions if s.workout and s.sport == "swim"]) == 2
    assert _total_min(plan) <= targets.total_hours * 60


@pytest.mark.parametrize("monday", MONDAYS)
def test_stage_one_week_has_two_rides(library, athlete_config, monday):
    """The Sunday ride is what the hard sport cap used to delete."""
    _, plan = _plan(library, athlete_config, monday, ZERO)
    assert len(_durations(plan, "bike")) == 2


def test_reviewed_week_is_not_heavier_than_a_healthy_week(library, athlete_config):
    """It was 265 against a healthy week's 255 — a restart heavier than full training."""
    _, restart = _plan(library, athlete_config, REVIEWED_MONDAY, ZERO)
    _, healthy = _plan(library, athlete_config, REVIEWED_MONDAY, HEALTHY)
    assert _total_min(restart) < _total_min(healthy)


def test_reviewed_week_still_covers_every_sport(library, athlete_config):
    """Fixing the overshoot must not cost a sport its session."""
    _, plan = _plan(library, athlete_config, REVIEWED_MONDAY, ZERO)
    trained = {s.sport for s in plan.sessions if s.workout and not s.is_strength}
    assert trained == {"swim", "bike", "run"}


# === the selector's hard ceiling ===

def test_max_duration_min_is_a_hard_ceiling(library):
    """duration_min plus a tolerance is only a preference — the ceiling has to be separate.

    The ask here is 90 min with ±100% tolerance, which is what the long-session path used: on
    its own it returns a 90-minute ride, and the ceiling is the only thing that stops it.
    """
    criteria = dict(sport="bike", focus="endurance", duration_min=90,
                    duration_tolerance_pct=1.0)

    wide = select_workout(list(library.values()), SelectionCriteria(**criteria))
    assert wide is not None and wide.duration_min > 45

    capped = select_workout(list(library.values()),
                            SelectionCriteria(**criteria, max_duration_min=45))
    assert capped is not None and capped.duration_min <= 45


def test_max_duration_min_can_rule_everything_out(library):
    assert select_workout(list(library.values()), SelectionCriteria(
        sport="bike", focus="endurance", duration_min=40, duration_tolerance_pct=1.0,
        max_duration_min=1,
    )) is None
