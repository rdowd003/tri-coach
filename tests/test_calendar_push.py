"""Tests for tri.calendar.push — event-body construction and idempotent create/patch/delete.

The Google service object is mocked; no network. Pure-function event building is asserted
directly; push_sessions is asserted via mock call inspection.
"""

from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock

import pytest

from tri.calendar.push import event_body_for, event_times, push_sessions
from tri.library.schema import Workout
from tri.planner.plan_store import StoredSession

ATHLETE = {
    "schedule": {
        "preferred_training_times": {
            "weekday_morning": "06:00-08:00",
            "weekday_evening": "17:00-20:00",
            "weekend_morning": "07:00-11:00",
            "weekend_afternoon": "14:00-17:00",
        }
    },
    "timezone": "America/Denver",
}

WED = date(2099, 1, 7)   # weekday
SAT = date(2099, 1, 10)  # weekend


def _workout() -> Workout:
    return Workout(
        id="swim_css", sport="swim", name="CSS intervals", focus="threshold",
        purpose="Build critical swim speed", duration_min=45, estimated_tss=38, steps=[],
    )


def _stored(**kw) -> StoredSession:
    base = dict(
        plan_id="2099-W02", day_date=WED, day="wednesday", time_of_day="pm",
        sport="swim", workout_id="swim_css", short_id="k7m2qpf", target_tss=38.0, id=1,
    )
    base.update(kw)
    return StoredSession(**base)


def _service_with_insert(event_id="evt_new") -> MagicMock:
    service = MagicMock()
    service.events.return_value.insert.return_value.execute.return_value = {"id": event_id}
    return service


# === event body / times ===

def test_event_times_weekday_pm():
    stored = _stored()
    start, end = event_times(stored, _workout(), ATHLETE)
    assert (start.hour, start.minute) == (17, 0)      # weekday_evening start
    assert (end.hour, end.minute) == (17, 45)         # +45 min duration


def test_event_times_weekend_morning():
    stored = _stored(day_date=SAT, day="saturday", time_of_day="am")
    start, _ = event_times(stored, _workout(), ATHLETE)
    assert (start.hour, start.minute) == (7, 0)       # weekend_morning start


def test_event_times_fallback_when_no_config():
    stored = _stored(time_of_day="am")
    start, _ = event_times(stored, _workout(), {})
    assert (start.hour, start.minute) == (6, 0)       # hard-coded morning fallback


def test_event_body_title_and_tag():
    body = event_body_for(_stored(), _workout(), ATHLETE)
    assert body["summary"] == "Swim · CSS intervals (45m, TSS 38)"
    assert "[id:pk7m2qpf]" in body["description"]
    assert body["start"]["timeZone"] == "America/Denver"


def test_event_body_includes_workout_structure():
    """A workout's step breakdown is embedded in the event body (so a phone tap shows the session),
    appearing before the tracking tag."""
    from tri.library.schema import Interval, Step, Workout
    w = Workout(
        id="swim_css", sport="swim", name="CSS intervals", focus="threshold",
        purpose="Build critical swim speed", duration_min=45, estimated_tss=38,
        steps=[
            Step(kind="warmup", name="Easy swim", distance_m=400,
                 intervals=[Interval(reps=4, distance_m=50, intensity="easy")]),
            Step(kind="main_set", name="CSS", distance_m=1200,
                 intervals=[Interval(reps=3, distance_m=400, intensity="threshold", rest_sec=30)]),
        ],
    )
    desc = event_body_for(_stored(), w, ATHLETE)["description"]
    assert "Build critical swim speed" in desc          # purpose
    assert "TSS ~38" in desc                             # meta line
    assert "Warmup: Easy swim" in desc                   # step header
    assert "Main Set: CSS" in desc
    assert "3× 400m" in desc and "threshold" in desc     # interval detail
    # structure comes before the tag
    assert desc.index("Main Set: CSS") < desc.index("[id:pk7m2qpf]")


def test_event_body_strength_has_no_plan_tag():
    stored = _stored(
        sport="strength", workout_id=None, target_tss=None,
        is_strength=True, strength_class="upper_body", time_of_day="am",
    )
    body = event_body_for(stored, None, ATHLETE)
    assert body["summary"].startswith("Strength · upper body")
    assert "[plan:" not in body["description"]
    assert "[id:" not in body["description"]


# === push idempotency ===

def test_push_inserts_when_no_event_id():
    service = _service_with_insert("evt_123")
    sessions = [_stored(calendar_event_id=None)]
    counts, updates = push_sessions(service, "cal1", sessions, {"swim_css": _workout()}, ATHLETE)

    service.events.return_value.insert.assert_called_once()
    service.events.return_value.patch.assert_not_called()
    assert counts == {"created": 1, "patched": 0, "deleted": 0, "skipped_past": 0}
    assert updates == {1: "evt_123"}


def test_push_skips_creating_events_for_past_days():
    """A late-week / catch-up push doesn't create workout events for days already gone."""
    service = _service_with_insert("evt_future")
    past = _stored(id=1, calendar_event_id=None, day_date=date(2026, 7, 1), day="wednesday")
    future = _stored(id=2, calendar_event_id=None, day_date=date(2026, 7, 5), day="sunday")
    counts, updates = push_sessions(
        service, "cal1", [past, future], {"swim_css": _workout()}, ATHLETE,
        today=date(2026, 7, 4),
    )
    assert counts["created"] == 1 and counts["skipped_past"] == 1
    service.events.return_value.insert.assert_called_once()   # only the future session
    assert updates == {2: "evt_future"}                       # past one got no event


def test_push_leaves_existing_past_day_events_untouched_by_default():
    """A past day that already has an event is left alone — not re-patched — so a repeated push
    only touches today-forward and can't clobber a phone-tweaked past event."""
    service = MagicMock()
    past = _stored(id=3, calendar_event_id="evt_x", day_date=date(2026, 7, 1))
    counts, _ = push_sessions(
        service, "cal1", [past], {"swim_css": _workout()}, ATHLETE, today=date(2026, 7, 4),
    )
    assert counts["patched"] == 0 and counts["skipped_past"] == 1
    service.events.return_value.patch.assert_not_called()


def test_push_update_past_forces_patch_of_past_events():
    """--update-past (update_past=True) re-patches past events, e.g. to refresh their bodies."""
    service = MagicMock()
    service.events.return_value.patch.return_value.execute.return_value = {}
    past = _stored(id=4, calendar_event_id="evt_y", day_date=date(2026, 7, 1))
    counts, _ = push_sessions(
        service, "cal1", [past], {"swim_css": _workout()}, ATHLETE,
        today=date(2026, 7, 4), update_past=True,
    )
    assert counts["patched"] == 1 and counts["skipped_past"] == 0
    service.events.return_value.patch.assert_called_once()


def test_push_patches_when_event_id_present():
    service = _service_with_insert()
    sessions = [_stored(calendar_event_id="evt_existing")]
    counts, updates = push_sessions(service, "cal1", sessions, {"swim_css": _workout()}, ATHLETE)

    service.events.return_value.patch.assert_called_once()
    service.events.return_value.insert.assert_not_called()
    assert counts["patched"] == 1
    assert updates == {}  # nothing new to persist


def test_push_deletes_rest_with_stale_event():
    service = _service_with_insert()
    sessions = [_stored(sport="rest", workout_id=None, is_rest=True,
                        calendar_event_id="evt_old", id=7)]
    counts, updates = push_sessions(service, "cal1", sessions, {}, ATHLETE)

    service.events.return_value.delete.assert_called_once()
    assert counts["deleted"] == 1
    assert updates == {7: None}


def test_push_skips_rest_without_event():
    service = _service_with_insert()
    sessions = [_stored(sport="rest", workout_id=None, is_rest=True, calendar_event_id=None)]
    counts, updates = push_sessions(service, "cal1", sessions, {}, ATHLETE)

    service.events.return_value.delete.assert_not_called()
    assert counts == {"created": 0, "patched": 0, "deleted": 0, "skipped_past": 0}
    assert updates == {}


def test_push_deletes_moved_session():
    service = _service_with_insert()
    sessions = [_stored(status="moved", calendar_event_id="evt_moved", id=9)]
    counts, updates = push_sessions(service, "cal1", sessions, {"swim_css": _workout()}, ATHLETE)

    service.events.return_value.delete.assert_called_once()
    assert counts["deleted"] == 1
    assert updates == {9: None}
