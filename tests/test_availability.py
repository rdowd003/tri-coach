"""Tests for tri.calendar.availability — busy-block parsing (pure, no network)."""

from __future__ import annotations

from datetime import date

from tri.calendar.availability import (
    fetch_week_events,
    fully_blocked_days,
    parse_busy_slots,
)
from unittest.mock import MagicMock

MONDAY = date(2099, 1, 5)  # ISO 2099-W02 Monday


def _timed(day_offset: int, start_hm: str, end_hm="23:00") -> dict:
    d = date.fromordinal(MONDAY.toordinal() + day_offset)
    return {
        "start": {"dateTime": f"{d.isoformat()}T{start_hm}:00"},
        "end": {"dateTime": f"{d.isoformat()}T{end_hm}:00"},
    }


def _all_day(day_offset: int) -> dict:
    d = date.fromordinal(MONDAY.toordinal() + day_offset)
    return {"start": {"date": d.isoformat()}, "end": {"date": d.isoformat()}}


def test_busy_tuesday_evening_marks_pm_slot():
    # Tuesday (offset 1) 18:30 school block.
    busy = parse_busy_slots([_timed(1, "18:30")], MONDAY)
    assert busy == {"tuesday": {"pm"}}


def test_busy_morning_marks_am_slot():
    busy = parse_busy_slots([_timed(2, "07:00", "08:00")], MONDAY)
    assert busy == {"wednesday": {"am"}}


def test_all_day_event_marks_all_day():
    busy = parse_busy_slots([_all_day(4)], MONDAY)
    assert busy == {"friday": {"all_day"}}


def test_transparent_event_does_not_block():
    ev = _timed(1, "18:30")
    ev["transparency"] = "transparent"
    assert parse_busy_slots([ev], MONDAY) == {}


def test_event_outside_week_ignored():
    busy = parse_busy_slots([_timed(9, "10:00")], MONDAY)  # next week
    assert busy == {}


def test_fully_blocked_requires_both_slots_or_all_day():
    busy = {
        "tuesday": {"pm"},                 # evening only — still trainable in am
        "wednesday": {"am", "pm"},         # both -> blocked
        "friday": {"all_day"},             # all-day -> blocked
    }
    assert fully_blocked_days(busy) == {"wednesday", "friday"}


def test_fetch_week_events_queries_week_range():
    service = MagicMock()
    service.events.return_value.list.return_value.execute.return_value = {"items": [{"x": 1}]}
    items = fetch_week_events(service, "cal_events", MONDAY)

    assert items == [{"x": 1}]
    _, kwargs = service.events.return_value.list.call_args
    assert kwargs["calendarId"] == "cal_events"
    assert kwargs["timeMin"].startswith("2099-01-05")
    assert kwargs["timeMax"].startswith("2099-01-12")  # monday + 7 days
    assert kwargs["singleEvents"] is True