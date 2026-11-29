"""Periodizer: given today's date and race calendar, decide what kind of week this is."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Optional

from tri.planner.return_mode import INACTIVE, ReturnMode, assess


BASE_VOLUME_HOURS = {
    "testing":   [5.0],
    "base":      [5.5, 6.5, 7.5, 5.0],
    "build":     [6.5, 7.0, 8.0, 5.5],
    "peak":      [6.5, 5.5],
    "taper":     [4.0],
    "race_week": [2.0],
    "race_sim":  [4.5],   # Lower than recovery week — fresh legs for Saturday's sim
}

SPORT_ALLOCATION = {
    "testing":   {"swim": 0.30, "bike": 0.40, "run": 0.30},
    "base":      {"swim": 0.32, "bike": 0.42, "run": 0.26},
    "build":     {"swim": 0.25, "bike": 0.45, "run": 0.30},
    "peak":      {"swim": 0.22, "bike": 0.43, "run": 0.35},
    "taper":     {"swim": 0.25, "bike": 0.35, "run": 0.40},
    "race_week": {"swim": 0.20, "bike": 0.40, "run": 0.40},
    "race_sim":  {"swim": 0.25, "bike": 0.40, "run": 0.35},
}

QUALITY_SESSIONS = {"testing": 0, "base": 2, "build": 3, "peak": 3, "taper": 2, "race_week": 1, "race_sim": 1}
BRICK_FREQUENCY = {"testing": 0, "base": 0, "build": 1, "peak": 2, "taper": 1, "race_week": 0, "race_sim": 1}


@dataclass
class WeeklyTargets:
    phase: str
    week_in_phase: int
    total_hours: float
    sport_hours: dict[str, float] = field(default_factory=dict)
    quality_session_count: int = 0
    brick_count: int = 0
    notes: list[str] = field(default_factory=list)
    is_recovery_week: bool = False
    is_testing_week: bool = False
    is_race_sim_week: bool = False
    test_variant: str = "short"
    weeks_to_race: int = 0
    has_race: bool = True
    return_mode: ReturnMode = INACTIVE


def weeks_until(target_date: date, today: date) -> int:
    return (target_date - today).days // 7


def phase_for_weeks_out(weeks_out: int) -> str:
    if weeks_out <= 0:
        return "race_week"
    if weeks_out == 1:
        return "taper"
    if weeks_out <= 3:
        return "peak"
    if weeks_out <= 7:
        return "build"
    return "base"


def base_week_in_phase(today: date) -> int:
    """Position in the 4-week base rotation when there's no race to count back from.

    Anchored to the ISO week number so consecutive weeks progress 1→2→3→4 (three building
    weeks then a recovery week) and the same week always resolves the same way. A 53-week ISO
    year stretches one cycle to five weeks at the boundary; harmless for open-ended base work.
    """
    return ((today.isocalendar()[1] - 1) % 4) + 1


def plan_week(
    today: date,
    a_race_date: Optional[date] = None,
    has_thresholds: bool = False,
    volume_scale: float = 1.0,
    recent_tsb: Optional[float] = None,
    force_testing_week: bool = False,
    test_variant: str = "short",
    force_race_sim: bool = False,
    recent_volume: Optional[dict] = None,
    volume_known: bool = True,
) -> WeeklyTargets:
    # No-race mode: an unset or already-past A-race means there is nothing to count back from,
    # so the week is open-ended base work. Without this, a past date clamps to zero weeks out
    # and every week would plan as race_week.
    has_race = a_race_date is not None and weeks_until(a_race_date, today) >= 0
    weeks_out = max(0, weeks_until(a_race_date, today)) if has_race else 0
    phase = phase_for_weeks_out(weeks_out) if has_race else "base"

    # Race sim takes priority over testing logic — if user forces both, sim wins
    if force_race_sim:
        phase_for_logic = "race_sim"
        is_testing_week = False
        is_race_sim_week = True
        week_in_phase = 1
    else:
        is_testing_week = force_testing_week or (not has_thresholds)
        is_race_sim_week = False
        if is_testing_week:
            phase_for_logic = "testing"
            week_in_phase = 1
        else:
            phase_for_logic = phase
            if phase == "base":
                week_in_phase = (
                    ((11 - weeks_out) % 4) + 1 if has_race else base_week_in_phase(today)
                )
            elif phase == "build":
                week_in_phase = ((7 - weeks_out) % 4) + 1
            elif phase == "peak":
                week_in_phase = (3 - weeks_out) + 1
            else:
                week_in_phase = 1

    # Return-to-training assessment. A race-sim or testing week is already a fixed template, so
    # the restrictions only apply to normal weeks.
    return_mode = INACTIVE
    if not is_race_sim_week and not is_testing_week:
        return_mode = assess(recent_volume, volume_known=volume_known)

    volumes = BASE_VOLUME_HOURS.get(phase_for_logic, [5.0])
    idx = min(week_in_phase - 1, len(volumes) - 1)
    total_hours = volumes[idx] * volume_scale

    is_recovery = phase_for_logic in ("base", "build") and week_in_phase == 4

    if recent_tsb is not None and recent_tsb < -20:
        total_hours *= 0.85

    # Return to training: the normal curve assumes a body that's been training. Cut the week
    # back (stage 1 = 60%, stage 2 = 80%) and drop bricks while there's no base to brick off.
    if return_mode.active:
        total_hours *= return_mode.volume_scale

    allocation = SPORT_ALLOCATION.get(phase_for_logic, SPORT_ALLOCATION["base"])
    sport_hours = {sport: total_hours * pct for sport, pct in allocation.items()}

    notes: list[str] = []
    if is_race_sim_week:
        notes.append(
            "Race-sim week. Saturday's session is a full sprint-distance simulation "
            "(swim → bike → run). The rest of the week is built around it: lower volume, "
            "Friday rest, easy sessions on the supporting days. Treat the sim like race day "
            "for fueling and pacing."
        )
    elif is_testing_week:
        notes.append(
            f"Testing week ({test_variant} variant). Re-establish CSS, FTP, and run threshold "
            f"before real periodization begins."
        )
    if not has_race:
        notes.append(
            "No A-race on the calendar — planning open-ended base weeks on a 4-week rotation. "
            "Set races.a_race in athlete.yaml to periodize toward a date."
        )
    if is_recovery:
        notes.append("Recovery week: volume drops ~30%. Don't compensate by going harder.")
    if not is_race_sim_week:
        if phase_for_logic == "base":
            notes.append("Base phase: mostly Z2, 2 quality sessions. Trust the slow build.")
        elif phase_for_logic == "build":
            notes.append("Build phase: race-specific intensity. Threshold work increases.")
        elif phase_for_logic == "peak":
            notes.append("Peak: sharpening race-pace efforts.")
        elif phase_for_logic == "taper":
            notes.append("Taper: cut volume, keep short race-pace efforts.")

    return WeeklyTargets(
        phase=phase_for_logic,
        week_in_phase=week_in_phase,
        total_hours=round(total_hours, 1),
        sport_hours={k: round(v, 1) for k, v in sport_hours.items()},
        quality_session_count=QUALITY_SESSIONS.get(phase_for_logic, 2),
        # Quality *slots* survive a return week — the scheduler fills them with easy aerobic
        # work rather than deleting them, so the week keeps its shape.
        brick_count=0 if return_mode.near_zero else BRICK_FREQUENCY.get(phase_for_logic, 0),
        notes=notes,
        is_recovery_week=is_recovery,
        is_testing_week=is_testing_week,
        is_race_sim_week=is_race_sim_week,
        test_variant=test_variant,
        weeks_to_race=weeks_out,
        has_race=has_race,
        return_mode=return_mode,
    )
