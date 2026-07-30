"""Pull activities from Garmin Connect into raw.activities.

Strategy:
- Fetch the activity list for a date range (lightweight)
- For each activity not already in DB, fetch full details
- Upsert into raw.activities, keeping the full JSON payload

Idempotent: re-running for the same dates is safe.
"""

import json
import re
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import text

from tri.db import db_session
from tri.ingest.garmin_client import get_client
from tri.ingest.sql import UPSERT_ACTIVITY_SQL, UPSERT_SPORT_SQL
from tri.logging_setup import get_logger

log = get_logger(__name__)


# Tag parsing lives in tri.planner.ids (shared with the renderer + reconcile). Re-exported
# here so existing importers of CUSTOM_SENTINEL from this module keep working.
from tri.planner.ids import CUSTOM_SENTINEL, parse_tag, stored_value


# Map Garmin's activityType.typeKey values to our normalized sport categories.
SPORT_MAPPING: dict[str, tuple[str, str | None]] = {
    "running": ("run", "road"),
    "treadmill_running": ("run", "treadmill"),
    "indoor_running": ("run", "treadmill"),
    "trail_running": ("run", "trail"),
    "track_running": ("run", "track"),
    "street_running": ("run", "road"),
    "cycling": ("bike", "road"),
    "road_biking": ("bike", "road"),
    "indoor_cycling": ("bike", "trainer"),
    "virtual_ride": ("bike", "trainer"),
    "mountain_biking": ("bike", "mtb"),
    "gravel_cycling": ("bike", "gravel"),
    "lap_swimming": ("swim", "pool"),
    "open_water_swimming": ("swim", "open_water"),
    "swimming": ("swim", "pool"),
    "strength_training": ("strength", None),
    "indoor_cardio": ("strength", None),
    "yoga": ("other", "yoga"),
    "walking": ("other", "walking"),
    "hiking": ("other", "hiking"),
}


def _classify_sport(garmin_type: str) -> tuple[str, str | None]:
    """Map Garmin activity type to (sport, subtype). Falls back to 'other'."""
    return SPORT_MAPPING.get(garmin_type.lower(), ("other", None))


def _safe_get(d: dict, *keys: str, default: Any = None) -> Any:
    for key in keys:
        if not isinstance(d, dict):
            return default
        d = d.get(key)
        if d is None:
            return default
    return d


def _feel_label_from_raw(feel_raw: int | None) -> str | None:
    if feel_raw is None:
        return None
    if feel_raw < 12:
        return "bad"
    if feel_raw < 37:
        return "flat"
    if feel_raw < 62:
        return "ok"
    if feel_raw < 87:
        return "good"
    return "great"


def extract_plan_id(notes: str | None) -> str | None:
    """Return the value to store in planned_workout_id for an activity's tag.

    Delegates to tri.planner.ids. The stored form is bracketless and normalized:
      - [id:p<code>]  / [id:pv<code>] → 'p<code>' / 'pv<code>'  (planned / planned-variant)
      - [custom]                      → CUSTOM_SENTINEL          (intentional off-plan)
      - [plan:<key>]                  → '<key>'                  (legacy: session key / library id)
    Returns None if no recognized tag is present. Reconcile interprets it via ids.interpret_stored.
    """
    return stored_value(parse_tag(notes))


def _activity_to_row(activity: dict) -> dict[str, Any]:
    """Extract our schema columns from a Garmin activity payload."""
    feel_raw = activity.get("workoutFeel")
    rpe_raw = activity.get("workoutRpe")
    rpe_1to10 = round(rpe_raw / 10.0, 1) if rpe_raw is not None else None
    feel_label = _feel_label_from_raw(feel_raw)
    notes = activity.get("description")
    planned_workout_id = extract_plan_id(notes)

    return {
        "activity_id": activity["activityId"],
        "activity_name": activity.get("activityName"),
        "activity_type": _safe_get(activity, "activityType", "typeKey", default="unknown"),
        "start_time_local": activity.get("startTimeLocal"),
        "start_time_gmt": activity.get("startTimeGMT"),
        "duration_sec": activity.get("duration"),
        "elapsed_duration_sec": activity.get("elapsedDuration"),
        "moving_duration_sec": activity.get("movingDuration"),
        "distance_m": activity.get("distance"),
        "avg_hr": activity.get("averageHR"),
        "max_hr": activity.get("maxHR"),
        "avg_speed_mps": activity.get("averageSpeed"),
        "max_speed_mps": activity.get("maxSpeed"),
        "avg_power_w": activity.get("avgPower"),
        "max_power_w": activity.get("maxPower"),
        "normalized_power_w": activity.get("normPower"),
        "avg_cadence": activity.get("averageRunningCadenceInStepsPerMinute")
        or activity.get("averageBikingCadenceInRevPerMinute"),
        "avg_swim_cadence": activity.get("averageSwimCadenceInStrokesPerMinute"),
        "total_strokes": activity.get("strokes"),
        "swim_pool_length_m": activity.get("poolLength"),
        "calories": activity.get("calories"),
        "elevation_gain_m": activity.get("elevationGain"),
        "training_load": activity.get("activityTrainingLoad"),
        "training_effect": activity.get("aerobicTrainingEffect"),
        "anaerobic_effect": activity.get("anaerobicTrainingEffect"),
        "activity_notes": notes,
        "garmin_feel_raw": feel_raw,
        "garmin_rpe_raw": rpe_raw,
        "rpe_1to10": rpe_1to10,
        "feel_label": feel_label,
        "planned_workout_id": planned_workout_id,
        "raw_payload": json.dumps(activity),
    }


def ingest_activities(start: date, end: date, fetch_details: bool = True) -> int:
    """Pull activities from Garmin for a date range and upsert into raw.activities."""
    client = get_client()
    log.info("Fetching activities %s to %s", start, end)

    activities = client.get_activities_by_date(
        start.isoformat(),
        end.isoformat(),
    )
    log.info("Garmin returned %d activities", len(activities))

    count = 0
    with db_session() as sess:
        for activity in activities:
            activity_id = activity["activityId"]
            activity_type = _safe_get(activity, "activityType", "typeKey", default="unknown")

            if fetch_details:
                try:
                    detail = client.get_activity(activity_id)
                    activity = {**activity, **detail} if isinstance(detail, dict) else activity
                except Exception as e:
                    log.warning("Failed to fetch detail for %s: %s", activity_id, e)

            row = _activity_to_row(activity)
            sess.execute(UPSERT_ACTIVITY_SQL, row)

            sport, subtype = _classify_sport(activity_type)
            sess.execute(
                UPSERT_SPORT_SQL,
                {"activity_id": activity_id, "sport": sport, "subtype": subtype},
            )
            count += 1

            if count % 25 == 0:
                log.info("Processed %d activities", count)

    log.info("Ingested %d activities", count)
    return count


def ingest_recent(days: int = 90) -> int:
    end = date.today()
    start = end - timedelta(days=days)
    return ingest_activities(start, end)
