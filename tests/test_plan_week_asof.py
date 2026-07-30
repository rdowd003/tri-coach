"""Tests for mid-week as-of correctness in plan_week.

Pure (no DB): they exercise `_remaining_window`, the helper that decides whether a plan run
is mid-week and, if so, which days are still open. The build_week side of "never schedule
before as_of" is covered separately in test_replan.py.
"""

from __future__ import annotations

from datetime import date

from tri.commands.plan_week import _remaining_window

# ISO 2099-W02: Monday 2099-01-05 … Sunday 2099-01-11
MONDAY = date(2099, 1, 5)
WEDNESDAY = date(2099, 1, 7)
SUNDAY = date(2099, 1, 11)


def test_monday_run_plans_whole_week():
    # Today is the Monday the week starts on — nothing has passed, plan it all.
    as_of, remaining = _remaining_window(MONDAY, today=MONDAY)
    assert as_of is None
    assert remaining is None


def test_midweek_run_restricts_to_today_through_sunday():
    as_of, remaining = _remaining_window(MONDAY, today=WEDNESDAY)
    assert as_of == WEDNESDAY
    assert remaining == ["wednesday", "thursday", "friday", "saturday", "sunday"]
    # The past days are exactly the ones excluded.
    assert "monday" not in remaining and "tuesday" not in remaining


def test_last_day_run_restricts_to_sunday_only():
    as_of, remaining = _remaining_window(MONDAY, today=SUNDAY)
    assert as_of == SUNDAY
    assert remaining == ["sunday"]


def test_future_week_is_unrestricted():
    # Planning next week while today is still this week: full week ahead, no restriction.
    as_of, remaining = _remaining_window(MONDAY, today=date(2099, 1, 1))
    assert as_of is None
    assert remaining is None


def test_past_week_is_unrestricted():
    # Week already fully behind us (retro plan): don't half-restrict it.
    as_of, remaining = _remaining_window(MONDAY, today=date(2099, 1, 20))
    assert as_of is None
    assert remaining is None


def test_today_is_included_in_the_window():
    # as_of == today means today is still plannable (>= as_of), not skipped.
    as_of, remaining = _remaining_window(MONDAY, today=WEDNESDAY)
    assert remaining[0] == "wednesday"
    assert as_of == WEDNESDAY
