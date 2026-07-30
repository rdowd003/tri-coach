"""Pull daily wellness from Garmin: HRV, sleep, RHR, stress, training readiness.

These signals drive the readiness adjuster in the planner.
"""

import json
from datetime import date, timedelta
from typing import Any

from sqlalchemy import text

from tri.db import db_session
from tri.ingest.garmin_client import get_client
from tri.logging_setup import get_logger

log = get_logger(__name__)


UPSERT_WELLNESS_SQL = text("""
    INSERT INTO raw.daily_wellness (
        date, resting_hr, max_hr, avg_stress, max_stress,
        body_battery_high, body_battery_low,
        sleep_total_sec, sleep_deep_sec, sleep_rem_sec, sleep_light_sec, sleep_awake_sec,
        sleep_score, hrv_overnight_avg_ms, hrv_status, training_readiness,
        raw_payload, updated_at
    ) VALUES (
        :date, :resting_hr, :max_hr, :avg_stress, :max_stress,
        :body_battery_high, :body_battery_low,
        :sleep_total_sec, :sleep_deep_sec, :sleep_rem_sec, :sleep_light_sec, :sleep_awake_sec,
        :sleep_score, :hrv_overnight_avg_ms, :hrv_status, :training_readiness,
        CAST(:raw_payload AS JSONB), NOW()
    )
    ON CONFLICT (date) DO UPDATE SET
        resting_hr = EXCLUDED.resting_hr,
        hrv_overnight_avg_ms = EXCLUDED.hrv_overnight_avg_ms,
        hrv_status = EXCLUDED.hrv_status,
        training_readiness = EXCLUDED.training_readiness,
        sleep_total_sec = EXCLUDED.sleep_total_sec,
        sleep_score = EXCLUDED.sleep_score,
        raw_payload = EXCLUDED.raw_payload,
        updated_at = NOW()
""")


def _safe_int(v: Any) -> int | None:
    if v is None:
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _safe_float(v: Any) -> float | None:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _fetch_day(client, day: date) -> dict[str, Any] | None:
    """Fetch all wellness data for one day, return a row dict ready to upsert.
    Returns None if the day has no useful data (e.g. didn't wear watch)."""
    day_str = day.isoformat()
    combined: dict[str, Any] = {"date": day_str}
    raw_payload: dict[str, Any] = {"date": day_str}

    try:
        stats = client.get_stats(day_str) or {}
        raw_payload["stats"] = stats
        combined["resting_hr"] = _safe_int(stats.get("restingHeartRate"))
        combined["max_hr"] = _safe_int(stats.get("maxHeartRate"))
        combined["avg_stress"] = _safe_int(stats.get("averageStressLevel"))
        combined["max_stress"] = _safe_int(stats.get("maxStressLevel"))
        combined["body_battery_high"] = _safe_int(stats.get("bodyBatteryHighestValue"))
        combined["body_battery_low"] = _safe_int(stats.get("bodyBatteryLowestValue"))
    except Exception as e:
        log.debug("No stats for %s: %s", day_str, e)

    try:
        sleep = client.get_sleep_data(day_str) or {}
        raw_payload["sleep"] = sleep
        sleep_dto = sleep.get("dailySleepDTO") or {}
        combined["sleep_total_sec"] = _safe_int(sleep_dto.get("sleepTimeSeconds"))
        combined["sleep_deep_sec"] = _safe_int(sleep_dto.get("deepSleepSeconds"))
        combined["sleep_rem_sec"] = _safe_int(sleep_dto.get("remSleepSeconds"))
        combined["sleep_light_sec"] = _safe_int(sleep_dto.get("lightSleepSeconds"))
        combined["sleep_awake_sec"] = _safe_int(sleep_dto.get("awakeSleepSeconds"))
        sleep_scores = sleep_dto.get("sleepScores") or {}
        combined["sleep_score"] = _safe_int(
            (sleep_scores.get("overall") or {}).get("value") if isinstance(sleep_scores.get("overall"), dict) else sleep_scores.get("overall")
        )
    except Exception as e:
        log.debug("No sleep for %s: %s", day_str, e)

    try:
        hrv = client.get_hrv_data(day_str) or {}
        raw_payload["hrv"] = hrv
        if isinstance(hrv, dict):
            hrv_summary = hrv.get("hrvSummary") or {}
            combined["hrv_overnight_avg_ms"] = _safe_float(hrv_summary.get("lastNightAvg"))
            combined["hrv_status"] = hrv_summary.get("status")
    except Exception as e:
        log.debug("No HRV for %s: %s", day_str, e)

    try:
        readiness = client.get_training_readiness(day_str)
        raw_payload["training_readiness"] = readiness
        if isinstance(readiness, list) and readiness:
            combined["training_readiness"] = _safe_int(readiness[0].get("score"))
        elif isinstance(readiness, dict):
            combined["training_readiness"] = _safe_int(readiness.get("score"))
    except Exception as e:
        log.debug("No training readiness for %s: %s", day_str, e)

    # If literally nothing useful came back, skip
    useful_keys = ["resting_hr", "sleep_total_sec", "hrv_overnight_avg_ms", "training_readiness"]
    if not any(combined.get(k) is not None for k in useful_keys):
        return None

    # Fill any missing columns with None so SQLAlchemy is happy
    all_columns = [
        "date", "resting_hr", "max_hr", "avg_stress", "max_stress",
        "body_battery_high", "body_battery_low",
        "sleep_total_sec", "sleep_deep_sec", "sleep_rem_sec", "sleep_light_sec", "sleep_awake_sec",
        "sleep_score", "hrv_overnight_avg_ms", "hrv_status", "training_readiness",
    ]
    for col in all_columns:
        combined.setdefault(col, None)

    combined["raw_payload"] = json.dumps(raw_payload)
    return combined


def ingest_wellness(start: date, end: date) -> int:
    """Ingest wellness data day-by-day for a date range."""
    client = get_client()
    log.info("Fetching wellness data %s to %s", start, end)

    count = 0
    day = start
    with db_session() as sess:
        while day <= end:
            row = _fetch_day(client, day)
            if row is not None:
                sess.execute(UPSERT_WELLNESS_SQL, row)
                count += 1
            day += timedelta(days=1)

            if count > 0 and count % 10 == 0:
                log.info("Processed %d wellness days", count)

    log.info("Ingested %d days of wellness data", count)
    return count


def ingest_recent_wellness(days: int = 30) -> int:
    """Convenience: ingest last N days of wellness."""
    end = date.today()
    start = end - timedelta(days=days)
    return ingest_wellness(start, end)
