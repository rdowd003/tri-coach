"""Training Stress Score (TSS) computation per activity.

TSS is the universal load currency. Different methods for each sport:

- BIKE with power: TSS = (duration_sec * NP * IF) / (FTP * 3600) * 100
  where IF = NP / FTP. So TSS = duration_hr * IF^2 * 100.
  This is the gold standard, requires power meter and known FTP.

- RUN with pace: rTSS uses a normalized graded pace vs threshold pace.
  Simplified version: TSS = duration_hr * (avg_pace_ratio)^2 * 100
  where avg_pace_ratio = threshold_pace / activity_pace.

- BIKE without power, RUN without pace: TSS = TRIMP-style HR-based estimate
  hrTSS = duration_hr * (avg_hr_ratio)^2 * 100
  where avg_hr_ratio = avg_hr / threshold_hr.

- SWIM: sTSS based on duration + intensity.
  Without CSS-based pace data per interval (which Garmin doesn't reliably give us),
  we use duration * intensity_factor estimate based on distance and time.

- STRENGTH: fixed estimate per session length (no good way to compute properly).
  ~30 TSS per hour of strength training, half if "easy".

When in doubt, fall back to duration-based estimate to ensure every activity gets a TSS.
"""

from dataclasses import dataclass

from sqlalchemy import text

from tri.db import db_session
from tri.logging_setup import get_logger

log = get_logger(__name__)


@dataclass
class AthleteThresholds:
    """The numbers TSS computation needs from athlete config.

    For Phase 0, these come from a minimal placeholder. Phase 2 wires them to athlete.yaml.
    """
    ftp_w: float | None = None              # Functional Threshold Power (cycling, watts)
    threshold_hr: float | None = None       # Lactate threshold HR (bpm)
    threshold_run_pace_sec_per_km: float | None = None   # threshold run pace, sec/km
    css_pace_sec_per_100m: float | None = None           # critical swim speed, sec/100m


# Phase 0 default — placeholder thresholds so TSS can be computed even before user configures them.
# These get OVERRIDDEN by athlete.yaml in Phase 2. They're rough averages for an intermediate triathlete.
DEFAULT_THRESHOLDS = AthleteThresholds(
    ftp_w=200.0,
    threshold_hr=170.0,
    threshold_run_pace_sec_per_km=4 * 60 + 30,    # 4:30/km
    css_pace_sec_per_100m=110.0,                  # 1:50/100m
)


def tss_from_power(duration_sec: float, normalized_power: float, ftp: float) -> float:
    """Bike TSS using normalized power and FTP. Coggan's formula."""
    if ftp <= 0 or duration_sec <= 0 or normalized_power is None:
        return 0.0
    intensity_factor = normalized_power / ftp
    return (duration_sec / 3600.0) * (intensity_factor**2) * 100.0


def tss_from_hr(duration_sec: float, avg_hr: float, threshold_hr: float) -> float:
    """HR-based TSS (hrTSS / TRIMP-like). Used when power/pace unavailable."""
    if threshold_hr <= 0 or duration_sec <= 0 or avg_hr is None or avg_hr <= 0:
        return 0.0
    hr_ratio = avg_hr / threshold_hr
    return (duration_sec / 3600.0) * (hr_ratio**2) * 100.0


def tss_from_run_pace(duration_sec: float, distance_m: float, threshold_pace_sec_per_km: float) -> float:
    """Run TSS from pace. distance_m and duration_sec give avg pace; compare to threshold."""
    if duration_sec <= 0 or distance_m <= 0 or threshold_pace_sec_per_km <= 0:
        return 0.0
    avg_pace_sec_per_km = duration_sec / (distance_m / 1000.0)
    if avg_pace_sec_per_km <= 0:
        return 0.0
    # IF = threshold_pace / actual_pace. Faster than threshold => IF > 1.
    intensity_factor = threshold_pace_sec_per_km / avg_pace_sec_per_km
    return (duration_sec / 3600.0) * (intensity_factor**2) * 100.0


def tss_for_swim(duration_sec: float, distance_m: float, css_pace_sec_per_100m: float) -> float:
    """Swim TSS estimate from total distance / time vs CSS pace.

    Coarser than per-interval CSS data, but useful as a baseline.
    """
    if duration_sec <= 0 or distance_m <= 0 or css_pace_sec_per_100m <= 0:
        return 0.0
    avg_pace_sec_per_100m = (duration_sec / distance_m) * 100.0
    if avg_pace_sec_per_100m <= 0:
        return 0.0
    intensity_factor = css_pace_sec_per_100m / avg_pace_sec_per_100m
    return (duration_sec / 3600.0) * (intensity_factor**2) * 100.0


def tss_for_strength(duration_sec: float) -> float:
    """Strength training TSS estimate. Rough: 30 TSS/hour."""
    if duration_sec <= 0:
        return 0.0
    return (duration_sec / 3600.0) * 30.0


def compute_tss_for_activity(
    sport: str,
    duration_sec: float | None,
    distance_m: float | None,
    avg_hr: float | None,
    normalized_power_w: float | None,
    thresholds: AthleteThresholds,
) -> tuple[float, str]:
    """Compute TSS for one activity. Returns (tss, method_used)."""
    duration_sec = duration_sec or 0.0
    distance_m = distance_m or 0.0

    if sport == "bike":
        if normalized_power_w and thresholds.ftp_w:
            return tss_from_power(duration_sec, normalized_power_w, thresholds.ftp_w), "power"
        if avg_hr and thresholds.threshold_hr:
            return tss_from_hr(duration_sec, avg_hr, thresholds.threshold_hr), "hr"
        return (duration_sec / 3600.0) * 50.0, "duration_estimate"

    if sport == "run":
        if distance_m > 0 and thresholds.threshold_run_pace_sec_per_km:
            return tss_from_run_pace(duration_sec, distance_m, thresholds.threshold_run_pace_sec_per_km), "pace"
        if avg_hr and thresholds.threshold_hr:
            return tss_from_hr(duration_sec, avg_hr, thresholds.threshold_hr), "hr"
        return (duration_sec / 3600.0) * 60.0, "duration_estimate"

    if sport == "swim":
        if distance_m > 0 and thresholds.css_pace_sec_per_100m:
            return tss_for_swim(duration_sec, distance_m, thresholds.css_pace_sec_per_100m), "pace"
        return (duration_sec / 3600.0) * 50.0, "duration_estimate"

    if sport == "strength":
        return tss_for_strength(duration_sec), "duration_estimate"

    # Other / unknown sports
    return (duration_sec / 3600.0) * 30.0, "duration_estimate"


SELECT_ACTIVITIES_SQL = text("""
    SELECT
        a.activity_id,
        s.sport,
        a.duration_sec,
        a.distance_m,
        a.avg_hr,
        a.normalized_power_w
    FROM raw.activities a
    LEFT JOIN derived.activity_sport s ON a.activity_id = s.activity_id
""")

UPSERT_TSS_SQL = text("""
    INSERT INTO derived.activity_tss (activity_id, tss, method)
    VALUES (:activity_id, :tss, :method)
    ON CONFLICT (activity_id) DO UPDATE SET
        tss = EXCLUDED.tss,
        method = EXCLUDED.method,
        computed_at = NOW()
""")


def recompute_all_tss(thresholds: AthleteThresholds = DEFAULT_THRESHOLDS) -> int:
    """Recompute TSS for every activity in the database. Idempotent."""
    log.info("Recomputing TSS for all activities (FTP=%s, CSS=%s sec/100m)",
             thresholds.ftp_w, thresholds.css_pace_sec_per_100m)
    count = 0
    with db_session() as sess:
        rows = sess.execute(SELECT_ACTIVITIES_SQL).mappings().all()
        for row in rows:
            sport = row["sport"] or "other"
            tss, method = compute_tss_for_activity(
                sport=sport,
                duration_sec=row["duration_sec"],
                distance_m=row["distance_m"],
                avg_hr=row["avg_hr"],
                normalized_power_w=row["normalized_power_w"],
                thresholds=thresholds,
            )
            sess.execute(
                UPSERT_TSS_SQL,
                {"activity_id": row["activity_id"], "tss": tss, "method": method},
            )
            count += 1
    log.info("Recomputed TSS for %d activities", count)
    return count
