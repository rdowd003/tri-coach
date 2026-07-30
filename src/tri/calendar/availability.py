"""Read the events (availability) calendar -> busy blocks / day flags for the planner.

The input side of calendar integration, mirroring Garmin ingest. Parsing is pure (testable with
plain dicts); the service-backed helpers degrade gracefully to None when the calendar isn't set up
so planning falls back to yaml-only availability.

The tri-coach calendar is write-mostly: the planner pushes sessions to it and the owner drags them
around. The ONLY things planning reads back are two day-level, all-day title tags the owner adds:
  [blocked] — assign nothing this day (travel, a brutal work day, …)
  [free]    — a day off: lean in (long / extra session welcome, rest never lands here)
Everything else on the calendar — timed events, untagged all-day events — is ignored. Time-slot
granularity is intentionally out of scope for now.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Optional

from tri.calendar import EVENTS_CALENDAR_KEY, WORKOUT_CALENDAR_KEY
from tri.calendar.calendars import load_calendar_ids
from tri.logging_setup import get_logger
from tri.planner.scheduler import DAYS

log = get_logger(__name__)

FREE_TAG = "[free]"
BLOCKED_TAG = "[blocked]"


@dataclass
class DayFlags:
    """Day-level planning flags read from the tri-coach calendar's tagged all-day events."""
    free: set[str] = field(default_factory=set)     # days to lean into (never rest here)
    blocked: set[str] = field(default_factory=set)  # days to keep clear of any assignment


def _day_name(d: date, monday: date) -> Optional[str]:
    offset = (d - monday).days
    if 0 <= offset < 7:
        return DAYS[offset]
    return None


def parse_busy_slots(events: list[dict], monday: date) -> dict[str, set[str]]:
    """Google event resources -> {day_name: {'am'|'pm'|'all_day'}} for the week of `monday`.

    A timed event before noon marks the day's 'am' slot busy, noon-or-later marks 'pm'. An
    all-day event (date, not dateTime) marks 'all_day'.
    """
    busy: dict[str, set[str]] = defaultdict(set)
    for ev in events:
        if ev.get("transparency") == "transparent":
            continue  # "free" events don't block
        start = ev.get("start", {})
        if "date" in start:  # all-day
            day = _day_name(date.fromisoformat(start["date"]), monday)
            if day:
                busy[day].add("all_day")
            continue
        raw = start.get("dateTime")
        if not raw:
            continue
        dt = datetime.fromisoformat(raw)
        day = _day_name(dt.date(), monday)
        if day:
            busy[day].add("am" if dt.hour < 12 else "pm")
    return dict(busy)


def fully_blocked_days(busy_slots: dict[str, set[str]]) -> set[str]:
    """Days unavailable at day-granularity: all-day blocked, or both am+pm busy. An evening-only
    block (e.g. Tue 'pm') does NOT remove the day — its morning is still trainable."""
    blocked = set()
    for day, slots in busy_slots.items():
        if "all_day" in slots or {"am", "pm"} <= slots:
            blocked.add(day)
    return blocked


# === service-backed (graceful) ===

def fetch_week_events(service, calendar_id: str, monday: date) -> list[dict]:
    time_min = f"{monday.isoformat()}T00:00:00Z"
    time_max = f"{(monday + timedelta(days=7)).isoformat()}T00:00:00Z"
    result = service.events().list(
        calendarId=calendar_id, timeMin=time_min, timeMax=time_max,
        singleEvents=True, orderBy="startTime",
    ).execute()
    return result.get("items", [])


def calendar_busy_days(monday: date, settings=None) -> Optional[set[str]]:
    """Fully-blocked days for the week from the events calendar, or None if it isn't set up /
    unreachable (planner then falls back to yaml-only availability)."""
    ids = load_calendar_ids(None if settings is None else settings.google_calendars_path)
    events_cal = ids.get(EVENTS_CALENDAR_KEY)
    if not events_cal:
        return None
    try:
        from tri.calendar.auth import get_calendar_service

        service = get_calendar_service(settings, allow_interactive=False)
        events = fetch_week_events(service, events_cal, monday)
    except Exception as e:
        log.warning("Calendar availability unavailable (%s); using yaml-only", e)
        return None
    return fully_blocked_days(parse_busy_slots(events, monday))


def parse_day_flags(events: list[dict], monday: date) -> DayFlags:
    """All-day events whose title carries [free] or [blocked] -> per-day flags for the week.

    Only all-day events are considered, and only the two tags matter — timed events and untagged
    all-day events are ignored (this calendar is write-mostly). Multi-day all-day events flag every
    day they span. [blocked] wins over [free] on a collision.
    """
    flags = DayFlags()
    for ev in events:
        start = ev.get("start", {})
        if "date" not in start:  # all-day events only carry day flags
            continue
        title = (ev.get("summary") or "").lower()
        has_blocked = BLOCKED_TAG in title
        has_free = FREE_TAG in title
        if not (has_blocked or has_free):
            continue  # untagged all-day event: ignore
        start_d = date.fromisoformat(start["date"])
        end = ev.get("end", {})
        end_d = date.fromisoformat(end["date"]) if "date" in end else start_d + timedelta(days=1)
        d = start_d
        while d < end_d:
            day = _day_name(d, monday)
            if day:
                if has_blocked:
                    flags.blocked.add(day)
                else:
                    flags.free.add(day)
            d += timedelta(days=1)
    flags.free -= flags.blocked  # blocked wins on collision
    return flags


def calendar_day_flags(monday: date, settings=None) -> Optional[DayFlags]:
    """[free]/[blocked] day flags from the tri-coach calendar(s), or None if unreachable.

    Reads both the workout and events calendars (whichever are configured) and unions their tags,
    so it doesn't matter which one the owner adds the marker to.
    """
    ids = load_calendar_ids(None if settings is None else settings.google_calendars_path)
    cal_ids = [ids.get(WORKOUT_CALENDAR_KEY), ids.get(EVENTS_CALENDAR_KEY)]
    cal_ids = [c for c in cal_ids if c]
    if not cal_ids:
        return None
    try:
        from tri.calendar.auth import get_calendar_service

        service = get_calendar_service(settings, allow_interactive=False)
        events: list[dict] = []
        for cid in cal_ids:
            events.extend(fetch_week_events(service, cid, monday))
    except Exception as e:
        log.warning("Calendar day flags unavailable (%s); using yaml-only", e)
        return None
    return parse_day_flags(events, monday)