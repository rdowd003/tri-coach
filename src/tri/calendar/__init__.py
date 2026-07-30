"""Google Calendar integration (Phase 2).

Plain ingest/export, same spirit as Garmin ingest — not "agents". The app creates and touches
ONLY calendars it created (scope: calendar.app.created), so it can never see the owner's personal
calendar, Gmail, or Drive.

The google-* client libraries are an optional dependency: every module here imports them lazily
inside functions, so the rest of the CLI works whether or not they're installed.
"""

SCOPES = ["https://www.googleapis.com/auth/calendar.app.created"]

# Keys used in config/google_calendars.json
WORKOUT_CALENDAR_KEY = "workout"
EVENTS_CALENDAR_KEY = "events"
