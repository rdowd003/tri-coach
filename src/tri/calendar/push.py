"""Export planned sessions -> workout-calendar events. Idempotent on planned_sessions.calendar_event_id.

No google import here: push_sessions takes an already-built `service` (mockable). The command in
tri.commands.calendar wires auth + DB persistence around it.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Optional

from tri.library.schema import Workout
from tri.logging_setup import get_logger
from tri.planner.plan_store import StoredSession

log = get_logger(__name__)

# Used only when athlete.yaml has no preferred_training_times entry for the slot.
_FALLBACK_START = {"morning": "06:00", "evening": "18:00"}
_DEFAULT_TZ = "America/Chicago"
_DEFAULT_STRENGTH_MIN = 50

_SPORT_LABEL = {
    "swim": "Swim", "bike": "Bike", "run": "Run", "brick": "Brick", "strength": "Strength",
}


def _timezone(athlete_config: dict) -> str:
    return (
        athlete_config.get("timezone")
        or athlete_config.get("athlete", {}).get("timezone")
        or _DEFAULT_TZ
    )


def _slot_start(day_date, time_of_day: str, athlete_config: dict) -> str:
    """Return 'HH:MM' for a session's slot, from preferred_training_times with a fallback."""
    sched = (athlete_config.get("schedule", {}) or {}).get("preferred_training_times", {}) or {}
    is_weekend = day_date.weekday() >= 5
    if time_of_day in ("am", "morning", "am_brick"):
        key = "weekend_morning" if is_weekend else "weekday_morning"
        fallback = _FALLBACK_START["morning"]
    else:  # pm, evening, anything else
        key = "weekend_afternoon" if is_weekend else "weekday_evening"
        fallback = _FALLBACK_START["evening"]
    window = sched.get(key)
    if isinstance(window, str) and "-" in window:
        return window.split("-")[0].strip()
    return fallback


def event_times(stored: StoredSession, workout: Optional[Workout], athlete_config: dict
                ) -> tuple[datetime, datetime]:
    """(start, end) naive local datetimes for the session."""
    start_hm = _slot_start(stored.day_date, stored.time_of_day, athlete_config)
    hour, minute = (int(x) for x in start_hm.split(":"))
    start = datetime.combine(stored.day_date, datetime.min.time()).replace(hour=hour, minute=minute)
    duration = int(workout.duration_min) if workout else _DEFAULT_STRENGTH_MIN
    return start, start + timedelta(minutes=max(duration, 15))


def _title(stored: StoredSession, workout: Optional[Workout]) -> str:
    label = _SPORT_LABEL.get(stored.sport, stored.sport.title())
    if workout:
        dur = int(workout.duration_min)
        tss = f", TSS {int(stored.target_tss)}" if stored.target_tss else ""
        return f"{label} · {workout.name} ({dur}m{tss})"
    if stored.is_strength:
        cls = (stored.strength_class or "session").replace("_", " ")
        return f"{label} · {cls} ({_DEFAULT_STRENGTH_MIN}m)"
    return f"{label} · {stored.note or 'session'}"


def _description(stored: StoredSession, workout: Optional[Workout], athlete_config: dict) -> str:
    lines: list[str] = []
    if stored.note:
        lines.append(stored.note)
    if workout and getattr(workout, "purpose", None):
        lines.append("")
        lines.append(workout.purpose)
    if workout:
        dur = f"~{int(workout.duration_min)} min" if workout.duration_min else ""
        tss = f"TSS ~{int(workout.estimated_tss)}" if workout.estimated_tss else ""
        meta = " · ".join(x for x in (dur, tss) if x)
        if meta:
            lines.append("")
            lines.append(meta)
        # Full step-by-step breakdown so tapping the event on a phone shows the whole session.
        from tri.planner.renderer import format_structure_plain
        structure = format_structure_plain(workout, athlete_config)
        if structure:
            lines.append("")
            lines.append(structure)
    # The tracking tag the owner copies into the Garmin activity note from their phone.
    # Only workout-backed sessions get a tag (strength is matched by date+type, rest needs none).
    # Prefer the session's short id ([id:p<code>]); fall back to the legacy tag if absent.
    if stored.workout_id and stored.short_id:
        lines.append("")
        lines.append(f"[id:p{stored.short_id}]")
    elif stored.workout_id:
        lines.append("")
        lines.append(f"[plan:{stored.workout_id}]")
    return "\n".join(lines)


def event_body_for(stored: StoredSession, workout: Optional[Workout], athlete_config: dict) -> dict:
    """Build the Google Calendar event resource for one session."""
    start, end = event_times(stored, workout, athlete_config)
    tz = _timezone(athlete_config)
    return {
        "summary": _title(stored, workout),
        "description": _description(stored, workout, athlete_config),
        "start": {"dateTime": start.isoformat(), "timeZone": tz},
        "end": {"dateTime": end.isoformat(), "timeZone": tz},
    }


def push_sessions(service, calendar_id: str, sessions: list[StoredSession],
                  workout_lookup: dict[str, Workout], athlete_config: dict,
                  today: Optional[date] = None, update_past: bool = False
                  ) -> tuple[dict, dict]:
    """Create/patch/delete events for `sessions`. Idempotent on calendar_event_id.

    Days already past (day_date < today) are left alone by default — not created, patched, or
    deleted — so a late-week or catch-up push only touches today-forward and never clobbers a past
    event you may have tweaked on your phone. Pass update_past=True to also re-patch/-delete past
    events (e.g. to refresh their bodies). New events are never created for past days regardless.
    Returns (counts, updates) mapping planned_sessions.id -> new calendar_event_id (or None when
    deleted), for the caller to persist.
    """
    today = today or date.today()
    counts = {"created": 0, "patched": 0, "deleted": 0, "skipped_past": 0}
    updates: dict[int, Optional[str]] = {}

    for s in sessions:
        is_frozen_past = s.day_date < today and not update_past

        # Rest days and superseded ('moved') rows carry no event; delete a stale one if present.
        if s.is_rest or s.status == "moved":
            if s.calendar_event_id:
                if is_frozen_past:
                    counts["skipped_past"] += 1
                else:
                    service.events().delete(calendarId=calendar_id, eventId=s.calendar_event_id).execute()
                    updates[s.id] = None
                    counts["deleted"] += 1
            continue

        workout = workout_lookup.get(s.workout_id) if s.workout_id else None
        body = event_body_for(s, workout, athlete_config)

        if s.calendar_event_id:
            if is_frozen_past:
                counts["skipped_past"] += 1
            else:
                service.events().patch(
                    calendarId=calendar_id, eventId=s.calendar_event_id, body=body
                ).execute()
                counts["patched"] += 1
        elif s.day_date < today:
            # No event yet and the day's already past — never create a workout in the past.
            counts["skipped_past"] += 1
        else:
            created = service.events().insert(calendarId=calendar_id, body=body).execute()
            updates[s.id] = created["id"]
            counts["created"] += 1

    return counts, updates
