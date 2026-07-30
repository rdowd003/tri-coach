"""Ingest workouts from .fit files (typically a TrainingPeaks bulk export).

Use case: historical indoor cycling data from TPV, Zwift, or any other source that produced
.fit files but never made it into Garmin Connect. Reads .fit files from a directory or ZIP,
filters to indoor cycling only by default, and writes into raw.activities alongside Garmin data.

Design choices:
- Synthetic activity_id: negative integer derived from a stable hash of the file content.
  This guarantees no collision with real Garmin IDs (always positive) and makes re-imports
  idempotent (same file content => same ID => UPSERT, no duplicate).
- Filter by sport/sub_sport from the .fit file itself. The defaults match indoor cycling
  (TPV, Zwift, trainer rides), skip everything else with an info log.
- Stores the raw .fit messages we extracted in raw_payload as JSON. The file itself isn't
  stored; if you need to re-extract more fields later, re-run the import.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import zipfile
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, BinaryIO, Iterator

import fitdecode

from tri.db import db_session
from tri.ingest.sql import UPSERT_ACTIVITY_SQL, UPSERT_SPORT_SQL
from tri.logging_setup import get_logger

log = get_logger(__name__)


# Sub-sports we accept as "indoor cycling" — covers TPV, Zwift, generic trainer rides.
INDOOR_CYCLING_SUB_SPORTS = {
    "indoor_cycling",
    "virtual_activity",
    "trainer",
}


@dataclass
class FitParseResult:
    """What we extract from a single .fit file. Mirrors raw.activities columns."""
    activity_id: int
    activity_name: str
    activity_type: str
    sport: str
    sub_sport: str | None
    start_time_local: datetime | None
    duration_sec: float | None
    distance_m: float | None
    avg_hr: int | None
    max_hr: int | None
    avg_power_w: float | None
    max_power_w: float | None
    normalized_power_w: float | None
    avg_cadence: float | None
    calories: int | None
    elevation_gain_m: float | None
    raw_messages: dict[str, Any]                # subset of session fields, stored as JSONB

    def as_db_row(self, source_file: str) -> dict[str, Any]:
        """Build a row dict matching the UPSERT_ACTIVITY_SQL parameters."""
        raw_payload = {
            "source": "fit_file_import",
            "source_file": source_file,
            "session": self.raw_messages,
        }
        return {
            "activity_id": self.activity_id,
            "activity_name": self.activity_name,
            "activity_type": self.activity_type,
            "start_time_local": self.start_time_local,
            "start_time_gmt": self.start_time_local,    # .fit files store local; treat as same
            "duration_sec": self.duration_sec,
            "elapsed_duration_sec": self.duration_sec,
            "moving_duration_sec": self.duration_sec,
            "distance_m": self.distance_m,
            "avg_hr": self.avg_hr,
            "max_hr": self.max_hr,
            "avg_speed_mps": None,
            "max_speed_mps": None,
            "avg_power_w": self.avg_power_w,
            "max_power_w": self.max_power_w,
            "normalized_power_w": self.normalized_power_w,
            "avg_cadence": self.avg_cadence,
            "avg_swim_cadence": None,
            "total_strokes": None,
            "swim_pool_length_m": None,
            "calories": self.calories,
            "elevation_gain_m": self.elevation_gain_m,
            "training_load": None,
            "training_effect": None,
            "anaerobic_effect": None,
            "activity_notes": None,
            "garmin_feel_raw": None,
            "garmin_rpe_raw": None,
            "rpe_1to10": None,
            "feel_label": None,
            "raw_payload": json.dumps(raw_payload, default=str),
        }


def _synthetic_id(content: bytes) -> int:
    """Generate a stable negative ID from file content.

    Real Garmin activity_ids are positive. We use negative IDs for fit-file imports
    so the two namespaces never collide, and so re-importing the same file is idempotent.
    """
    # First 8 bytes of SHA1 → 64-bit int, force negative, leave room from INT64 min
    digest = hashlib.sha1(content).digest()
    n = int.from_bytes(digest[:8], byteorder="big", signed=False)
    # Squeeze into the range (-2^62, 0) so we have headroom both ways
    return -((n % (2**62 - 1)) + 1)


def _maybe(value: Any) -> Any:
    """Convert fitdecode's special values (None, NaN-likes) to plain Python or None."""
    if value is None:
        return None
    # fitdecode returns tuples for some array fields; we want scalars only for our columns
    if isinstance(value, (list, tuple)):
        return None
    return value


def parse_fit_bytes(content: bytes, source_label: str) -> FitParseResult | None:
    """Parse a single .fit file's bytes. Returns None if file is malformed."""
    activity_id = _synthetic_id(content)

    # Walk the .fit messages, pull out the session record (one per workout)
    session_fields: dict[str, Any] = {}
    sport_value: str | None = None
    sub_sport_value: str | None = None
    start_time: datetime | None = None

    try:
        with fitdecode.FitReader(content) as fit:
            for frame in fit:
                if not isinstance(frame, fitdecode.FitDataMessage):
                    continue
                if frame.name == "session":
                    for field in frame.fields:
                        session_fields[field.name] = _maybe(field.value)
                    sport_value = session_fields.get("sport")
                    sub_sport_value = session_fields.get("sub_sport")
                    start_time = session_fields.get("start_time")
                elif frame.name == "sport" and sport_value is None:
                    # Some .fit files put sport in a top-level message instead
                    for field in frame.fields:
                        if field.name == "sport":
                            sport_value = _maybe(field.value)
                        elif field.name == "sub_sport":
                            sub_sport_value = _maybe(field.value)
    except (fitdecode.FitError, ValueError, EOFError) as e:
        log.warning("Could not parse %s: %s", source_label, e)
        return None

    if not session_fields:
        log.debug("No session message in %s, skipping", source_label)
        return None

    return FitParseResult(
        activity_id=activity_id,
        activity_name=f"Imported: {source_label}",
        activity_type=f"{sport_value or 'unknown'}_fit_import",
        sport=str(sport_value) if sport_value else "unknown",
        sub_sport=str(sub_sport_value) if sub_sport_value else None,
        start_time_local=start_time,
        duration_sec=session_fields.get("total_timer_time"),
        distance_m=session_fields.get("total_distance"),
        avg_hr=session_fields.get("avg_heart_rate"),
        max_hr=session_fields.get("max_heart_rate"),
        avg_power_w=session_fields.get("avg_power"),
        max_power_w=session_fields.get("max_power"),
        normalized_power_w=session_fields.get("normalized_power"),
        avg_cadence=session_fields.get("avg_cadence"),
        calories=session_fields.get("total_calories"),
        elevation_gain_m=session_fields.get("total_ascent"),
        raw_messages=session_fields,
    )


def _is_indoor_cycling(result: FitParseResult) -> bool:
    """True if this is an indoor cycling workout we want to keep."""
    if result.sport != "cycling":
        return False
    if result.sub_sport in INDOOR_CYCLING_SUB_SPORTS:
        return True
    return False


def _is_fit_filename(name: str) -> bool:
    """True if a filename looks like a .fit or .fit.gz workout file (case-insensitive)."""
    lower = name.lower()
    return lower.endswith(".fit") or lower.endswith(".fit.gz")


def _maybe_decompress(name: str, content: bytes) -> bytes:
    """If the filename indicates gzip, decompress; otherwise return as-is."""
    if name.lower().endswith(".gz"):
        return gzip.decompress(content)
    return content


def _iter_fit_files(path: Path) -> Iterator[tuple[str, bytes]]:
    """Yield (label, content_bytes) for each .fit file under path.

    Handles:
    - A directory: walks recursively for *.fit and *.fit.gz (case-insensitive)
    - A .zip file: reads .fit and .fit.gz entries directly, decompressing .gz on the fly
    - A single .fit or .fit.gz file: yields it (decompressing if needed)

    All gzipped files are decompressed before being yielded — downstream parser
    always receives raw .fit bytes.
    """
    if path.is_file() and path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as zf:
            for name in zf.namelist():
                if _is_fit_filename(name) and not name.startswith("__MACOSX/"):
                    with zf.open(name) as f:
                        try:
                            yield f"{path.name}::{name}", _maybe_decompress(name, f.read())
                        except (OSError, gzip.BadGzipFile) as e:
                            log.warning("Could not decompress %s: %s", name, e)
        return

    if path.is_file() and _is_fit_filename(path.name):
        content = path.read_bytes()
        yield path.name, _maybe_decompress(path.name, content)
        return

    if path.is_dir():
        # Match both .fit and .fit.gz, case-insensitive
        for pattern in ("*.fit", "*.FIT", "*.fit.gz", "*.FIT.gz"):
            for fit_path in sorted(path.rglob(pattern)):
                content = fit_path.read_bytes()
                yield str(fit_path.relative_to(path)), _maybe_decompress(fit_path.name, content)
        # Also recurse into any .zip files in the directory
        for zip_path in sorted(path.rglob("*.zip")):
            yield from _iter_fit_files(zip_path)
        return

    raise FileNotFoundError(f"Not a .fit/.fit.gz file, .zip, or directory: {path}")


def ingest_fit_files(
    path: Path,
    indoor_cycling_only: bool = True,
) -> dict[str, int]:
    """Ingest .fit files from a directory or ZIP. Returns counts of what happened.

    Args:
        path: directory (walked recursively) or .zip file containing .fit files
        indoor_cycling_only: if True (default), only import sport=cycling + sub_sport in
            (indoor_cycling, virtual_activity, trainer). Other files are counted but skipped.

    Returns:
        {"imported": n, "skipped_filter": n, "skipped_parse": n, "total": n}
        plus per-sport breakdown of skipped files for transparency.
    """
    counts = Counter()
    skipped_breakdown = Counter()

    log.info("Reading .fit files from %s (indoor_cycling_only=%s)", path, indoor_cycling_only)

    with db_session() as sess:
        for label, content in _iter_fit_files(path):
            counts["total"] += 1

            result = parse_fit_bytes(content, label)
            if result is None:
                counts["skipped_parse"] += 1
                continue

            if indoor_cycling_only and not _is_indoor_cycling(result):
                counts["skipped_filter"] += 1
                key = f"{result.sport}/{result.sub_sport or '-'}"
                skipped_breakdown[key] += 1
                log.debug("Skipped %s (sport=%s sub_sport=%s)", label, result.sport, result.sub_sport)
                continue

            row = result.as_db_row(source_file=label)
            sess.execute(UPSERT_ACTIVITY_SQL, row)

            # Classify for derived.activity_sport — indoor cycling always becomes (bike, trainer)
            sess.execute(
                UPSERT_SPORT_SQL,
                {
                    "activity_id": result.activity_id,
                    "sport": "bike",
                    "subtype": "trainer",
                },
            )
            counts["imported"] += 1

            if counts["imported"] % 25 == 0:
                log.info("Imported %d files so far", counts["imported"])

    log.info(
        "Done. Imported=%d, skipped_filter=%d, skipped_parse=%d, total=%d",
        counts["imported"], counts["skipped_filter"], counts["skipped_parse"], counts["total"],
    )
    if skipped_breakdown:
        log.info("Skipped by sport/sub_sport:")
        for key, n in skipped_breakdown.most_common():
            log.info("  %s: %d", key, n)

    return {
        "imported": counts["imported"],
        "skipped_filter": counts["skipped_filter"],
        "skipped_parse": counts["skipped_parse"],
        "total": counts["total"],
        "skipped_breakdown": dict(skipped_breakdown),
    }
