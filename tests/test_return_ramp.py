"""Return mode has to end by itself. This simulates the ramp and asserts when it does.

Each week: plan with the current 28-day averages, bank the volume the planner actually
prescribed, roll the 28-day window forward, repeat. Nothing is mocked — the periodizer and
scheduler run for real, so the exit weeks are a property of the thresholds and the library
rather than of arithmetic on paper.

Run volume is the one estimate: no run workout in the library carries `total_distance_m`, so
miles come from duration at an assumed easy pace. The whole simulation is parametrised over two
paces (8:30 and 9:30 per mile) because that assumption is what decides whether run clears its
threshold — with one run a week it exited on week 3 at 8:30 and week 4 at 9:30, which is why
`RETURN_QUOTA["run"]` is 2.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest
import yaml

from tri.library.loader import load_library
from tri.library.selector import SelectionCriteria, select_workout
from tri.planner import return_mode as rm
from tri.planner.periodizer import plan_week
from tri.planner.scheduler import build_week

PROJECT_ROOT = Path(__file__).parent.parent
START_MONDAY = date(2026, 12, 7)
WEEKS = 6
EASY_PACES_MIN_PER_MI = (8.5, 9.5)
ZERO = {"swim_m_per_week": 0.0, "bike_min_per_week": 0.0, "run_mi_per_week": 0.0}


@pytest.fixture(scope="module")
def library():
    return load_library(PROJECT_ROOT / "library")


@pytest.fixture(scope="module")
def athlete_config():
    with open(PROJECT_ROOT / "config" / "athlete.yaml") as f:
        return yaml.safe_load(f)


def _prescribed_volume(plan, easy_pace: float) -> dict:
    """What a week of this plan adds, in the units the 28-day averages use."""
    out = dict.fromkeys(ZERO, 0.0)
    for s in plan.sessions:
        if s.workout is None or s.is_strength:
            continue
        if s.sport == "swim":
            out["swim_m_per_week"] += s.workout.total_distance_m or 0.0
        elif s.sport == "bike":
            out["bike_min_per_week"] += s.workout.duration_min
        elif s.sport == "run":
            out["run_mi_per_week"] += s.workout.duration_min / easy_pace
    return out


def _simulate(library, athlete_config, easy_pace: float) -> list[dict]:
    """Walk WEEKS weeks from a standing start. One row per week."""
    rows = []
    banked: list[dict] = []
    recent = dict(ZERO)

    for week in range(1, WEEKS + 1):
        monday = START_MONDAY + timedelta(weeks=week - 1)
        targets = plan_week(today=monday, a_race_date=None, has_thresholds=True,
                            recent_volume=recent)
        plan = build_week(
            today=monday, targets=targets, library=list(library.values()),
            athlete_config=athlete_config, recent_volume=recent,
        )
        rows.append({
            "week": week,
            "stage": targets.return_mode.stage,
            "in_return": set(targets.return_mode.sports),
            "no_vo2": set(targets.return_mode.no_vo2_sports),
            "recent": dict(recent),
            "hours": targets.total_hours,
            "rejected": list(plan.rejected_reasons),
            "foci": {s.workout.focus for s in plan.sessions if s.workout},
            "total_min": sum(s.workout.duration_min for s in plan.sessions if s.workout),
            "target_min": targets.total_hours * 60,
        })

        banked.append(_prescribed_volume(plan, easy_pace))
        window = banked[-4:]
        recent = {k: sum(w[k] for w in window) / 4 for k in recent}

    return rows


@pytest.fixture(scope="module", params=EASY_PACES_MIN_PER_MI, ids=lambda p: f"{p}min_per_mi")
def ramp(request, library, athlete_config):
    return _simulate(library, athlete_config, request.param)


# === the stage sequence ===

def test_ramp_starts_at_stage_one(ramp):
    assert ramp[0]["stage"] == 1
    assert ramp[0]["in_return"] == {"swim", "bike", "run"}


def test_return_mode_ends_by_itself(ramp):
    """The whole point: nothing has to switch it off."""
    assert ramp[-1]["stage"] == 0
    assert ramp[-1]["in_return"] == set()


def test_every_sport_exits_return_mode_by_week_four(ramp):
    """Everything is out of return mode entering week 4.

    Swim is the late one now: the one-double-day rule costs it a second session in some weeks,
    so its 28-day average clears 1000 m in week 4 rather than week 3. Bike and run clear their
    thresholds in week 3. Per-sport weeks aren't pinned individually — run's week-3 margin is
    thin (4.1 mi against 4.0 at the slower assumed pace) and pinning it would make the test
    brittle. What matters is that the ramp is over by week 4 under either pace.
    """
    exits = {
        sport: next(r["week"] for r in ramp if sport not in r["in_return"])
        for sport in ("swim", "bike", "run")
    }
    assert max(exits.values()) <= 4, exits
    assert all(r["in_return"] == set() for r in ramp if r["week"] >= 4)


def test_run_clears_its_threshold_with_margin(ramp):
    """The sensitive one: run has no library gate, so the threshold is the only brake, and its
    volume is an estimate. Needs real headroom at the exit, not a hairline pass."""
    week4 = next(r for r in ramp if r["week"] == 4)
    assert week4["recent"]["run_mi_per_week"] >= rm.RETURN_THRESHOLDS["run"] * 1.1


def test_intensity_comes_back_in_stages(ramp):
    """Restrictions only ever loosen, and VO2 never arrives before the sport is out of return mode.

    Whether a distinct stage-3 week appears depends on where a sport's volume lands relative to
    its VO2 band — run passes through its 4–5 mi band in the same week it leaves return mode, so
    the ramp can step from stage 2 straight to normal. What must hold is the ordering.
    """
    stages = [r["stage"] for r in ramp]
    assert stages[0] == 1
    assert 1 not in stages[1:], "went back to a near-zero week"
    assert stages[-1] == 0

    for sport in ("swim", "bike", "run"):
        left_return = next(r["week"] for r in ramp if sport not in r["in_return"])
        vo2_allowed = next(
            (r["week"] for r in ramp
             if sport not in r["in_return"] and sport not in r["no_vo2"]),
            None,
        )
        assert vo2_allowed is not None, f"{sport} never cleared for VO2"
        assert vo2_allowed >= left_return, (
            f"{sport}: VO2 at week {vo2_allowed} but still rebuilding until {left_return}"
        )


def test_vo2_is_unlocked_by_week_five(ramp):
    """Tempo and threshold come back as each sport clears its return threshold; VO2 follows a
    volume band later, and everything is cleared for it by week 5 under either pace."""
    week5 = next(r for r in ramp if r["week"] == 5)
    assert week5["no_vo2"] == set()
    assert week5["stage"] == 0
    assert all(r["no_vo2"] == set() for r in ramp if r["week"] >= 5)


def test_no_intensity_while_near_zero(ramp):
    intensity = {"threshold", "vo2", "tempo", "race_prep"}
    assert not (ramp[0]["foci"] & intensity)


def test_hours_climb_back(ramp):
    """Stage 1 is cut to 60%; by the time return mode is off the week is full length again."""
    assert ramp[0]["hours"] < ramp[-1]["hours"]


def test_the_only_skipped_sessions_are_the_double_day_cap(ramp):
    """Skips are allowed, but only for the reasons the design permits, and they're reported.

    One double day per week means the second easy swim is occasionally dropped when the fill
    loop has already used the open days. That costs swim some volume without delaying its exit
    (asserted above), and it never silently disappears — it lands in plan.rejected_reasons.
    """
    for row in ramp:
        for reason in row["rejected"]:
            assert "double day" in reason or "target" in reason, (row["week"], reason)


def test_every_week_stays_within_its_hour_target(ramp):
    """The budget holds across the whole ramp, not just in the week that was reviewed."""
    for row in ramp:
        assert row["total_min"] <= row["target_min"] + 0.01, row


def test_no_week_is_heavier_than_a_normal_week(ramp, library, athlete_config):
    """The review's complaint, checked over the whole ramp: while return mode is on, a week
    must not out-weigh the same week planned at full fitness."""
    healthy = {"swim_m_per_week": 6000.0, "bike_min_per_week": 180.0, "run_mi_per_week": 15.0}
    for row in ramp:
        if row["stage"] not in (1, 2):
            continue
        monday = START_MONDAY + timedelta(weeks=row["week"] - 1)
        targets = plan_week(today=monday, a_race_date=None, has_thresholds=True,
                            recent_volume=healthy)
        normal = build_week(
            today=monday, targets=targets, library=list(library.values()),
            athlete_config=athlete_config, recent_volume=healthy,
        )
        normal_min = sum(s.workout.duration_min for s in normal.sessions if s.workout)
        assert row["total_min"] <= normal_min, (row["week"], row["total_min"], normal_min)


# === the library's own gate reopens on the same timeline ===

def test_swim_pool_is_open_before_the_policy_lets_go(ramp, library):
    """No dead zone: the library's own swim gate must never outlast return mode.

    The 750 m prerequisite gate clears in week 3, while the 1000 m policy threshold keeps swim
    in return mode until week 4 — conservative by one week, which is the safe direction. The
    failure this guards against is the reverse: return mode lifting while normal selection still
    returns nothing.
    """
    for row in ramp:
        if "swim" in row["in_return"]:
            continue
        for focus in ("endurance", "threshold"):
            chosen = select_workout(list(library.values()), SelectionCriteria(
                sport="swim", focus=focus, duration_min=45, duration_tolerance_pct=0.5,
                recent_volume=row["recent"], strict_focus=True,
            ))
            assert chosen is not None, (
                f"week {row['week']}: swim is out of return mode but no {focus} swim is "
                f"selectable at {row['recent']['swim_m_per_week']:.0f} m/wk"
            )


def test_swim_vo2_policy_unlocks_before_the_library_does(ramp, library):
    """A known and harmless boundary, pinned so it can't change unnoticed.

    The policy allows VO2 again at 1500 m/wk, but the library's swim VO2 workouts require
    4000 m/wk (2000 after the selector's 50% allowance), so swim VO2 stays unselectable for a
    week or two after the hold-back lifts. Nothing asks for it — no quality slot requests swim
    VO2 (the swim slot asks for threshold) — so the week simply gets threshold swimming, which
    is what this asserts. Aligning the policy to 2000 m/wk would instead delay swim's all-clear
    by two weeks for no gain.
    """
    assert rm.VO2_UNLOCK["swim"] < 2000.0  # the gap being documented

    allowed = next(r for r in ramp if "swim" not in r["no_vo2"] and r["week"] >= 3)
    volume = allowed["recent"]

    no_vo2_yet = select_workout(list(library.values()), SelectionCriteria(
        sport="swim", focus="vo2", duration_min=40, duration_tolerance_pct=0.5,
        recent_volume=volume, strict_focus=True,
    ))
    threshold_instead = select_workout(list(library.values()), SelectionCriteria(
        sport="swim", focus="threshold", duration_min=45, duration_tolerance_pct=0.5,
        recent_volume=volume, strict_focus=True,
    ))
    if volume["swim_m_per_week"] < 2000.0:
        assert no_vo2_yet is None
    assert threshold_instead is not None, "swim quality slot would be empty"


# === the ramp is not a one-pace fluke ===

def test_exit_week_is_stable_across_easy_pace_assumptions(library, athlete_config):
    """Run miles are estimated from duration, so the exit must not hinge on the pace guess."""
    exits = []
    for pace in EASY_PACES_MIN_PER_MI:
        rows = _simulate(library, athlete_config, pace)
        exits.append(next(r["week"] for r in rows if not r["in_return"]))
    assert len(set(exits)) == 1, f"exit week moved with the pace assumption: {exits}"
