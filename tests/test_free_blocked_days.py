"""Tests for [free]/[blocked] day flags and free-day-aware scheduling (pure, no DB)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
import yaml

from tri.calendar.availability import parse_day_flags
from tri.library.loader import load_library
from tri.planner.periodizer import WeeklyTargets
from tri.planner.scheduler import build_week

PROJECT_ROOT = Path(__file__).parent.parent
MONDAY = date(2099, 1, 5)  # ISO 2099-W02 Monday


@pytest.fixture(scope="module")
def library():
    return load_library(PROJECT_ROOT / "library")


@pytest.fixture(scope="module")
def athlete_config():
    with open(PROJECT_ROOT / "config" / "athlete.yaml") as f:
        return yaml.safe_load(f)


def _allday(datestr: str, title: str, end: str | None = None) -> dict:
    ev = {"start": {"date": datestr}, "summary": title}
    if end:
        ev["end"] = {"date": end}
    return ev


def _timed(datestr: str, hour: int, title: str) -> dict:
    return {"start": {"dateTime": f"{datestr}T{hour:02d}:00:00-07:00"}, "summary": title}


# === parse_day_flags ===

def test_free_and_blocked_tags_parse():
    events = [
        _allday("2099-01-09", "[free] day off"),        # friday
        _allday("2099-01-07", "Travel [blocked]"),      # wednesday
    ]
    flags = parse_day_flags(events, MONDAY)
    assert flags.free == {"friday"}
    assert flags.blocked == {"wednesday"}


def test_untagged_allday_and_timed_events_ignored():
    events = [
        _allday("2099-01-06", "Someone's birthday"),    # untagged all-day -> ignored
        _timed("2099-01-06", 9, "[free] meeting"),      # timed -> ignored even if tagged
    ]
    flags = parse_day_flags(events, MONDAY)
    assert flags.free == set() and flags.blocked == set()


def test_blocked_wins_over_free_on_same_day():
    events = [
        _allday("2099-01-08", "[free] maybe"),          # thursday
        _allday("2099-01-08", "[blocked] actually gone"),
    ]
    flags = parse_day_flags(events, MONDAY)
    assert flags.blocked == {"thursday"}
    assert "thursday" not in flags.free


def test_multiday_event_flags_each_day():
    # Fri–Sun inclusive: Google end date is exclusive, so end = Monday next
    flags = parse_day_flags([_allday("2099-01-09", "[free] long weekend", end="2099-01-12")], MONDAY)
    assert flags.free == {"friday", "saturday", "sunday"}


# === build_week free-day behavior ===

def _targets(**kw) -> WeeklyTargets:
    base = dict(
        phase="base", week_in_phase=1, total_hours=7.0,
        sport_hours={"swim": 2.0, "bike": 3.0, "run": 2.0},
        quality_session_count=2, brick_count=0,
    )
    base.update(kw)
    return WeeklyTargets(**base)


ZERO_VOL = {"swim_m_per_week": 3000, "bike_min_per_week": 120, "run_mi_per_week": 10}


def _plan(library, cfg, **kw):
    return build_week(
        today=MONDAY, targets=_targets(), library=list(library.values()),
        athlete_config=cfg, recent_volume=ZERO_VOL, **kw,
    )


def test_free_recovery_day_gets_trained_and_rest_relocates(library, athlete_config):
    rest_day = (athlete_config.get("schedule", {}) or {}).get("recovery_day") or "friday"
    all_days = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]

    plan = _plan(library, athlete_config, available_days=all_days, free_days=[rest_day])
    rests = [s for s in plan.sessions if s.is_rest]

    # The week still has exactly one rest day, but it moved off the day you took off...
    assert len(rests) == 1
    assert rests[0].day != rest_day
    # ...and the freed recovery day now carries a real (non-rest) session.
    freed_day_sessions = [s for s in plan.sessions if s.day == rest_day and not s.is_rest]
    assert freed_day_sessions, "the freed recovery day should be trained, not left empty"


def test_blocked_day_gets_nothing(library, athlete_config):
    days = ["monday", "tuesday", "thursday", "friday", "saturday", "sunday"]  # wednesday blocked
    plan = build_week(
        today=MONDAY, targets=_targets(), library=list(library.values()),
        athlete_config=athlete_config, recent_volume=ZERO_VOL, available_days=days,
    )
    assert all(s.day != "wednesday" for s in plan.sessions)


def test_no_free_days_unchanged(library, athlete_config):
    """With no free_days, behavior matches a plain build (rest on the configured recovery day)."""
    rest_day = (athlete_config.get("schedule", {}) or {}).get("recovery_day") or "friday"
    plan = _plan(library, athlete_config)
    rests = [s for s in plan.sessions if s.is_rest]
    assert rests and all(s.day == rest_day for s in rests)
