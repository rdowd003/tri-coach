"""Selector: pick a workout from the library given criteria."""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Optional

from tri.library.schema import Workout
from tri.logging_setup import get_logger

log = get_logger(__name__)


@dataclass
class SelectionCriteria:
    sport: str
    focus: Optional[str] = None
    duration_min: Optional[float] = None
    max_duration_min: Optional[float] = None   # hard ceiling; duration_min alone is a preference
    phase: Optional[str] = None
    day_of_week: Optional[str] = None
    duration_tolerance_pct: float = 0.30
    exclude_ids: list[str] = field(default_factory=list)
    exclude_foci: list[str] = field(default_factory=list)   # hard filter, e.g. no VO2 this week
    recent_volume: dict = field(default_factory=dict)
    available_equipment: list[str] = field(default_factory=list)
    prefer_brick_compatible: bool = False
    strict_focus: bool = False    # if True and no focus match, return None instead of falling back
    allow_secondary_focus: bool = True   # accept workouts where the focus is in secondary_focus
    require_threshold_focus: bool = False   # for quality sessions: require focus in {threshold, vo2, tempo, race_prep}


def _meets_prerequisites(workout: Workout, criteria: SelectionCriteria) -> bool:
    """Check prereqs. Volume prereqs are 'soft' — within 50% counts as meeting.
    min_continuous_swim_m is a hard fitness gate (you can't do 8x100 if you can't swim 400 continuous).
    has_threshold means we need a tested value, not a placeholder."""
    p = workout.prerequisites
    rv = criteria.recent_volume

    # Soft volume gates: allow if recent volume is at least 50% of required
    if p.recent_swim_volume_m_per_week is not None:
        if rv.get("swim_m_per_week", 0) < p.recent_swim_volume_m_per_week * 0.5:
            return False
    if p.recent_bike_min_per_week is not None:
        if rv.get("bike_min_per_week", 0) < p.recent_bike_min_per_week * 0.5:
            return False
    if p.recent_run_mi_per_week is not None:
        if rv.get("run_mi_per_week", 0) < p.recent_run_mi_per_week * 0.5:
            return False

    # Hard fitness gate: can you swim the required continuous distance?
    if p.min_continuous_swim_m is not None:
        # We don't currently track this; assume yes for now unless explicit hint in criteria
        pass

    return True


def _has_required_equipment(workout: Workout, criteria: SelectionCriteria) -> bool:
    if not workout.equipment_required:
        return True
    if not criteria.available_equipment:
        return True
    # Match by keyword: required 'power_meter' matches available 'assioma_power_meter'.
    # We do this both ways: a required keyword matches if it's a substring of any available item,
    # OR if any available item is a substring of the required keyword.
    avail_lower = [a.lower() for a in criteria.available_equipment]
    for req in workout.equipment_required:
        req_l = req.lower()
        found = any(req_l in a or a in req_l for a in avail_lower)
        if not found:
            return False
    return True


def _phase_compatible(workout: Workout, phase: Optional[str]) -> bool:
    if phase is None:
        return True
    if phase in workout.phase_avoid:
        return False
    if workout.phase_fit and phase not in workout.phase_fit:
        return False
    return True


def _score(workout: Workout, criteria: SelectionCriteria) -> float:
    score = 0.0
    if criteria.duration_min is not None:
        delta_pct = abs(workout.duration_min - criteria.duration_min) / criteria.duration_min
        score -= delta_pct * 100
    if criteria.focus and workout.focus == criteria.focus:
        score += 50
    elif criteria.focus and criteria.focus in workout.secondary_focus:
        score += 20
    if criteria.phase and criteria.phase in workout.phase_fit:
        score += 10
    if criteria.day_of_week:
        if criteria.day_of_week in ("saturday", "sunday") and workout.time_of_week_preference == "weekend":
            score += 5
        if criteria.day_of_week in ("tuesday", "wednesday", "thursday") and workout.time_of_week_preference == "midweek":
            score += 5
    if criteria.prefer_brick_compatible and workout.brick_compatible:
        score += 15
    score += random.uniform(0, 2)
    return score


def select_workout(
    workouts: list[Workout],
    criteria: SelectionCriteria,
) -> Optional[Workout]:
    candidates = [
        w for w in workouts
        if w.sport == criteria.sport
        and w.id not in criteria.exclude_ids
        and _phase_compatible(w, criteria.phase)
        and _meets_prerequisites(w, criteria)
        and _has_required_equipment(w, criteria)
    ]

    # Hard duration ceiling. `duration_min` plus a tolerance is a preference — with a wide
    # tolerance the selector can return a workout at twice the requested length — so a caller
    # that must not exceed a budget sets this instead of relying on the ask.
    if criteria.max_duration_min is not None:
        candidates = [w for w in candidates if w.duration_min <= criteria.max_duration_min]

    # Hard focus exclusions (return-to-training weeks). Secondary focus counts too: an endurance
    # ride with a tempo block in it is still tempo work, and the fallback paths below can reach a
    # workout through its secondary focus.
    if criteria.exclude_foci:
        blocked = {f.lower() for f in criteria.exclude_foci}
        candidates = [
            w for w in candidates
            if w.focus.lower() not in blocked
            and not any(f.lower() in blocked for f in w.secondary_focus)
        ]

    if criteria.duration_min is not None:
        max_dur = criteria.duration_min * (1 + criteria.duration_tolerance_pct)
        min_dur = criteria.duration_min * (1 - criteria.duration_tolerance_pct)
        candidates = [w for w in candidates if min_dur <= w.duration_min <= max_dur]

    # By default, never substitute a test workout or recovery workout when asking for something else
    if criteria.focus and criteria.focus not in ("test", "recovery"):
        candidates = [w for w in candidates if w.focus not in ("test", "recovery")]

    if criteria.focus:
        exact_match = [w for w in candidates if w.focus == criteria.focus]
        secondary_match = [w for w in candidates if criteria.focus in w.secondary_focus]
        if exact_match:
            candidates = exact_match
        elif criteria.strict_focus:
            log.warning(
                "Selector: strict_focus=True and no %s match for sport=%s; returning None",
                criteria.focus, criteria.sport,
            )
            return None
        elif criteria.allow_secondary_focus and secondary_match:
            candidates = secondary_match
        # else: keep current candidates, let scoring sort it out

    if criteria.require_threshold_focus:
        QUALITY_FOCI = {"threshold", "vo2", "tempo", "race_prep"}
        quality_match = [w for w in candidates if w.focus in QUALITY_FOCI or any(f in QUALITY_FOCI for f in w.secondary_focus)]
        if quality_match:
            candidates = quality_match
        else:
            log.warning(
                "Selector: require_threshold_focus=True but no quality workout for sport=%s; returning None",
                criteria.sport,
            )
            return None

    if not candidates:
        # DEBUG, not WARNING: callers retry at several duration tolerances and fall through to
        # another sport, so a single failed attempt is normal control flow, not a problem. The
        # scheduler logs one INFO line when a sport turns out to be unfillable for the week.
        log.debug(
            "Selector: no workout for sport=%s focus=%s duration=%s phase=%s",
            criteria.sport, criteria.focus, criteria.duration_min, criteria.phase,
        )
        return None

    candidates.sort(key=lambda w: _score(w, criteria), reverse=True)
    return candidates[0]
