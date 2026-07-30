"""Pull body-composition weight measurements from Garmin Connect.

Garmin's body composition endpoint returns daily entries with weight (grams), body fat %,
muscle mass, hydration, etc. We only care about weight for now.

Weight rows go into raw.weight_log with source='garmin'. The primary key is
(measured_at, source), so manual and Garmin entries on the same exact timestamp
coexist as separate rows — no overwriting, no deduping required.

Timestamp handling:
- If Garmin returns a precise timestamp (real scale sync), use it.
- If Garmin returns date-only, default to 07:00 local (typical morning weigh-in).
"""

from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import text

from tri.db import db_session
from tri.ingest.garmin_client import get_client
from tri.logging_setup import get_logger

log = get_logger(__name__)


UPSERT_WEIGHT_SQL = text("""
    INSERT INTO raw.weight_log (measured_at, weight_kg, source, note)
    VALUES (:ts, :wkg, :src, :note)
    ON CONFLICT (measured_at, source) DO UPDATE SET
        weight_kg = EXCLUDED.weight_kg,
        note = EXCLUDED.note
""")


# Fallback weigh-in time when Garmin gives us date-only
DEFAULT_WEIGH_IN_TIME = time(7, 0, 0)


def _safe_float(v: Any) -> float | None:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _parse_timestamp(entry: dict, day: date) -> datetime | None:
    """Extract the most precise timestamp available from a body-composition entry.

    Garmin's payload varies. Common shapes:
      - {"date": "2026-05-20", "weight": 72400.0, ...}                 (date-only)
      - {"samplePk": 1716192000000, "weight": 72400, ...}              (ms epoch)
      - {"calendarDate": "2026-05-20", "weight": ..., "timestampLocal": "2026-05-20T07:14:00"}

    Falls back to `day` at 07:00 local when no time component is found.
    """
    # Preferred: explicit local timestamp string
    ts_str = entry.get("timestampLocal") or entry.get("timestampGMT") or entry.get("startDateLocal")
    if ts_str:
        try:
            return datetime.fromisoformat(str(ts_str).replace("Z", "+00:00").replace("T", " ").split(".")[0].replace(" ", "T"))
        except (ValueError, TypeError):
            pass

    # samplePk is sometimes a millisecond epoch
    sample_pk = entry.get("samplePk") or entry.get("samplePrimaryKey")
    if sample_pk is not None:
        try:
            # samplePk values can be either seconds or milliseconds; normalize
            n = int(sample_pk)
            if n > 10_000_000_000:    # ms epoch (post-2286 in seconds, so this is ms)
                n = n // 1000
            return datetime.fromtimestamp(n)
        except (ValueError, OSError, OverflowError):
            pass

    # Fallback: 07:00 local on the day
    return datetime.combine(day, DEFAULT_WEIGH_IN_TIME)


def _extract_weight_kg(entry: dict) -> float | None:
    """Garmin returns weight in grams. Convert to kg with 2 decimal places.

    Sometimes nested under 'totalAverage' (multi-measurement days) or directly as 'weight'.
    """
    w = entry.get("weight")
    if w is None:
        nested = entry.get("totalAverage") or {}
        w = nested.get("weight") if isinstance(nested, dict) else None
    w_f = _safe_float(w)
    if w_f is None:
        return None
    # Garmin's API returns grams. Sanity-check: a weight in kg would be ~30-200,
    # in grams ~30000-200000. If the value is < 500, assume someone changed the API
    # and it's already kg.
    if w_f < 500:
        return round(w_f, 2)
    return round(w_f / 1000.0, 2)


def _iter_weight_entries(payload: Any) -> list[dict]:
    """Garmin's body composition response wraps the entries in different shapes.
    Normalize to a flat list of dicts."""
    if payload is None:
        return []
    if isinstance(payload, list):
        return [e for e in payload if isinstance(e, dict)]
    if isinstance(payload, dict):
        # Common: {"dateWeightList": [...]} or {"weightList": [...]}
        for key in ("dateWeightList", "weightList", "entries"):
            v = payload.get(key)
            if isinstance(v, list):
                return [e for e in v if isinstance(e, dict)]
        # Sometimes it returns a single entry as a dict
        if "weight" in payload or "totalAverage" in payload:
            return [payload]
    return []


def _fetch_day_weight(client, day: date) -> list[dict[str, Any]] | None:
    """Fetch body composition for one day; return list of upsert-ready row dicts (or None).

    A single day can contain multiple measurements (e.g. weighed twice).
    Each becomes its own row keyed on (measured_at, 'garmin').
    """
    day_str = day.isoformat()
    try:
        payload = client.get_body_composition(day_str)
    except AttributeError:
        # Older garmin lib may name it differently — try a couple alternates
        try:
            payload = client.get_weigh_ins(day_str, day_str)
        except Exception as e:
            log.debug("No body_composition method on client (%s); aborting", e)
            return None
    except Exception as e:
        log.debug("No body composition for %s: %s", day_str, e)
        return None

    entries = _iter_weight_entries(payload)
    if not entries:
        return None

    rows: list[dict[str, Any]] = []
    for entry in entries:
        wkg = _extract_weight_kg(entry)
        if wkg is None:
            continue
        ts = _parse_timestamp(entry, day)
        if ts is None:
            continue
        rows.append({
            "ts": ts,
            "wkg": wkg,
            "src": "garmin",
            "note": None,
        })
    return rows or None


def ingest_weight(start: date, end: date) -> int:
    """Ingest Garmin weight measurements for a date range. Returns row count."""
    client = get_client()
    log.info("Fetching Garmin weight %s to %s", start, end)

    count = 0
    day = start
    with db_session() as sess:
        while day <= end:
            rows = _fetch_day_weight(client, day)
            if rows:
                for row in rows:
                    sess.execute(UPSERT_WEIGHT_SQL, row)
                    count += 1
            day += timedelta(days=1)

            if count > 0 and count % 25 == 0:
                log.info("Processed %d weight entries", count)

    log.info("Ingested %d weight entries", count)
    return count


def ingest_recent_weight(days: int = 30) -> int:
    """Convenience: last N days."""
    end = date.today()
    start = end - timedelta(days=days)
    return ingest_weight(start, end)
