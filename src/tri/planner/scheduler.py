"""Scheduler: take WeeklyTargets + athlete config + library, produce a concrete week of workouts.

Slots are assigned by day. Hard constraints (school evenings, gym slots) are respected.
Quality sessions go midweek; long sessions go weekend; tests get spread out.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional

from tri.library.schema import Workout
from tri.library.selector import SelectionCriteria, select_workout
from tri.logging_setup import get_logger
from tri.planner.periodizer import WeeklyTargets
from tri.planner.return_mode import (
    MAX_GUARANTEE_PM_SESSIONS,
    QUOTA_RESERVE_MIN,
    evening_hard_block_days,
)

log = get_logger(__name__)


DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


@dataclass
class PlannedSession:
    day: str
    day_date: date
    time_of_day: str       # "am" | "pm"
    sport: str
    workout: Optional[Workout] = None
    is_strength: bool = False
    strength_class: Optional[str] = None
    is_test: bool = False
    is_race_sim: bool = False
    note: Optional[str] = None
    is_rest: bool = False


@dataclass
class WeekPlan:
    week_of: date           # Monday of the week
    targets: WeeklyTargets
    sessions: list[PlannedSession] = field(default_factory=list)
    rejected_reasons: list[str] = field(default_factory=list)


def _monday_of(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _day_date(monday: date, day_name: str) -> date:
    return monday + timedelta(days=DAYS.index(day_name))


# Preference order for relocating a rest day off a day the owner took off: light/aerobic days
# first, strength days (Tue/Thu) last since they're already committed.
_REST_RELOCATE_ORDER = ["monday", "friday", "wednesday", "saturday", "sunday", "tuesday", "thursday"]


def _relocate_rest_day(
    original_rest: str, free_set: set[str], available_set: Optional[set[str]]
) -> Optional[str]:
    """Pick a day to host rest when the configured rest day was freed for training.

    Chosen up front (before placement) so the day can be reserved. Eligible = not the original
    rest day, not a day off (free), not a reserved strength day (Tue/Thu), and — when availability
    is constrained — actually available. Returns None if no day qualifies (week carries no rest).
    """
    for d in _REST_RELOCATE_ORDER:
        if d == original_rest or d in free_set or d in ("tuesday", "thursday"):
            continue
        if available_set is not None and d not in available_set:
            continue
        return d
    return None


def session_slug(session: "PlannedSession") -> str:
    """The '{day}-{sport}' slug (or '{day}-strength' for strength) used as a session's
    markdown filename stem and as the tail of its stable session key."""
    if session.is_strength:
        return f"{session.day}-strength"
    return f"{session.day}-{session.sport}"


def session_key_for(plan_id: str, session: "PlannedSession") -> str:
    """Stable slot identifier: '<plan_id>-<slug>', lowercased.

    This ties a logged activity to the *slot* it belongs to — Wednesday's swim — rather
    than to the specific workout that was prescribed. It matches the day file's stem and is
    what goes in the [plan:...] tag, so completion survives deviating from the prescription
    or re-rendering the plan with a different workout in that slot.
    """
    return f"{plan_id}-{session_slug(session)}".lower()


def _pick_test_for_sport(
    tests: list[Workout],
    sport: str,
    variant: str,
) -> Optional[Workout]:
    """Pick a test workout for a given sport that matches the variant.

    Selection logic:
      1. Filter to sport.
      2. Prefer workouts whose test_variant exactly matches the requested variant.
      3. If none, accept workouts tagged test_variant: both.
      4. If none, fall back to any test for this sport (back-compat).
      5. Among the chosen pool, prefer workouts whose `has_threshold` is null (i.e. they
         PRODUCE a threshold, marking them as primary protocol tests rather than benchmarks).
      6. Final tiebreak: lowest TSS (faster recovery).
    """
    sport_tests = [w for w in tests if w.sport == sport]
    if not sport_tests:
        return None

    exact = [w for w in sport_tests if (w.test_variant or "") == variant]
    both = [w for w in sport_tests if (w.test_variant or "") == "both"]

    if exact:
        candidates = exact
    elif both:
        candidates = both
    else:
        candidates = sport_tests

    # Prefer "primary" tests (the ones that establish thresholds) over benchmarks
    primary = [
        w for w in candidates
        if getattr(w.prerequisites, "has_threshold", "missing") is None
    ]
    if primary:
        candidates = primary

    # Prefer pure tests (no secondary_focus) over hybrid benchmarks
    # (e.g. the swim baseline 1000 has secondary_focus=[endurance] — that's a
    # benchmark, not a threshold protocol)
    pure = [w for w in candidates if not w.secondary_focus]
    if pure:
        candidates = pure

    # Tiebreak: lowest TSS
    return min(candidates, key=lambda w: w.estimated_tss)


def build_week(
    today: date,
    targets: WeeklyTargets,
    library: list[Workout],
    athlete_config: dict,
    recent_volume: dict,
    *,
    as_of: date | None = None,
    locked_sessions: list[PlannedSession] | None = None,
    available_days: list[str] | None = None,
    free_days: list[str] | None = None,
) -> WeekPlan:
    """Build a concrete week plan.

    Replan params (all default-None, so existing callers are unaffected):
      as_of            — first day still open to (re)planning; nothing is placed before it.
      locked_sessions  — already-done/anchored sessions; seeded in place, never moved, and their
                         duration counts against the remaining per-sport budget.
      available_days   — subset of DAYS open from as_of onward; intersected with the reserved-day
                         guards (Tue/Thu strength, recovery-day rest).
      free_days        — days off the owner wants to lean into ([free] calendar tag / --off /
                         replan --free): rest never lands here, and the long session prefers one.
                         If the configured recovery day is free, rest relocates to a lighter day.
    """
    monday = _monday_of(today)
    plan = WeekPlan(week_of=monday, targets=targets)
    # What the last 28 days say about how hard this week may be (INACTIVE in a normal week).
    return_mode = targets.return_mode

    # --- Replan scaffolding (no-ops on a normal full-week build) ---
    as_of = max(as_of, monday) if as_of else monday
    locked_sessions = locked_sessions or []
    available_set = set(available_days) if available_days is not None else None
    free_set = set(free_days) if free_days else set()
    plan.sessions.extend(locked_sessions)

    # Decide the rest day up front so it can be reserved (kept out of placement) — otherwise a
    # freed recovery day plus the same weekly volume can fill all seven days and leave no rest.
    _sched_cfg = athlete_config.get("schedule", {}) or {}
    _rest_day = _sched_cfg.get("recovery_day") or "friday"
    # The recovery day is "freed" when flagged [free]/--off, or (legacy replan --free) when it's
    # explicitly in the available set. A freed rest day becomes trainable; rest relocates.
    _rest_freed = (_rest_day in free_set) or (available_set is not None and _rest_day in available_set)
    effective_rest = _relocate_rest_day(_rest_day, free_set, available_set) if _rest_freed else _rest_day

    def _placeable(day: str) -> bool:
        """A NEW session may go on this day: it's on/after as_of, not blocked by availability, and
        not the day reserved for rest."""
        if day == effective_rest:
            return False
        if _day_date(monday, day) < as_of:
            return False
        if available_set is not None and day not in available_set:
            return False
        return True

    def _day_taken(day: str) -> bool:
        return any(s.day == day for s in plan.sessions)

    def _placed_min(sport: Optional[str] = None) -> float:
        """Minutes already placed this week, overall or for one sport."""
        return sum(s.workout.duration_min for s in plan.sessions
                   if s.workout is not None and (sport is None or s.sport == sport))

    def _sport_session_count(sport: str) -> int:
        return sum(1 for s in plan.sessions
                   if s.sport == sport and s.workout is not None and not s.is_strength)

    def _quota_reserve(exclude_sport: Optional[str] = None) -> float:
        """Minutes to leave unspent for return-mode quota sessions not yet placed.

        The guarantee pass runs last, so without this the fill loop can spend the week's whole
        budget and squeeze out a session the week is required to contain. One owed session of
        `exclude_sport` is discounted: the placement asking for the cap is itself part of that
        sport's quota.
        """
        if not return_mode.active:
            return 0.0
        owed = 0
        for sport, hours in targets.sport_hours.items():
            if hours <= 0:
                continue
            sport_owed = max(0, return_mode.quota(sport) - _sport_session_count(sport))
            if sport == exclude_sport and sport_owed > 0:
                sport_owed -= 1
            owed += sport_owed
        return owed * QUOTA_RESERVE_MIN

    def _return_hard_cap(sport: str) -> Optional[float]:
        """Longest session return mode will *allow* for `sport` right now; None = no cap.

        Hard limits only: the week's unspent minutes (less the quota floor), the stage's session
        cap, and the first-run cap while no run is placed. The week term is what makes "a return
        week never exceeds targets.total_hours" hold exactly.

        The sport's own unspent minutes are deliberately NOT here — as a hard limit they ruled
        out the Sunday ride entirely (bike capped at 84 − 45 = 39 min, and no endurance ride is
        that short), leaving a 130-minute week. They shape `_return_preferred_duration` instead.

        Stages 1 and 2 only. Stage 3 is normal volume with VO2 held back, so it keeps the
        ordinary (uncapped) placement behaviour.
        """
        if not return_mode.active or return_mode.session_cap_min() is None:
            return None
        caps = [
            targets.total_hours * 60 - _placed_min() - _quota_reserve(sport),
            return_mode.session_cap_min(),
        ]
        if sport == "run" and _placed_min("run") == 0:
            first_run = return_mode.first_run_cap_min()
            if first_run is not None:
                caps.append(first_run)
        return max(0.0, min(caps))

    def _return_preferred_duration(sport: str, requested: float) -> float:
        """What to aim at: the sport's unspent minutes, as a preference, within the hard cap.

        Scoring pulls the choice towards this length, but a workout up to the hard cap can still
        be selected — which is how a 45-minute Z2 ride still lands when bike has 39 minutes of
        its target left.
        """
        hard = _return_hard_cap(sport)
        if hard is None:
            return requested
        preferred = requested
        sport_target = targets.sport_hours.get(sport)
        if sport_target is not None:
            unspent = sport_target * 60 - _placed_min(sport)
            if unspent > 0:
                preferred = min(preferred, unspent)
        return max(1.0, min(preferred, hard))

    def _drop_unplaceable() -> None:
        """Replan filter: keep locked anchors; drop fresh sessions before as_of, on blocked days,
        or duplicating a locked day. Rest days are exempt from the availability check (a rest day
        is intentional, not 'unavailable'). No-op on a normal full-week build."""
        if not locked_sessions and as_of <= monday and available_set is None:
            return
        locked_ids = {id(s) for s in locked_sessions}
        locked_list = [s for s in plan.sessions if id(s) in locked_ids]
        fresh = [s for s in plan.sessions if id(s) not in locked_ids]
        taken_days = {s.day for s in locked_list}
        kept = list(locked_list)
        for s in fresh:
            if s.day in taken_days:
                continue  # a locked anchor already owns this day
            if _day_date(monday, s.day) < as_of:
                continue  # before the replan window
            if available_set is not None and not s.is_rest and s.day not in available_set:
                continue  # day blocked by availability
            kept.append(s)
            taken_days.add(s.day)
        plan.sessions[:] = kept

    # Athlete constraints
    strength_prefs = athlete_config.get("strength", {})
    preferred_strength = strength_prefs.get("preferred_days", [])
    club_workouts = athlete_config.get("club_workouts", [])
    equipment = athlete_config.get("equipment", {}).get("available", [])

    # === RACE-SIM WEEK SPECIAL CASE (takes priority over everything else) ===
    if targets.is_race_sim_week:
        race_sim = next((w for w in library if w.is_race_sim), None)
        if race_sim is None:
            # Fallback: look for race_prep brick
            race_sim = next(
                (w for w in library if w.focus == "race_prep" and w.sport == "brick"),
                None,
            )
        if race_sim is None:
            log.error("Race-sim week requested but no race_sim workout in library")
            return plan

        # Saturday is preferred for the race sim
        sim_day = "saturday"
        plan.sessions.append(PlannedSession(
            day=sim_day,
            day_date=_day_date(monday, sim_day),
            time_of_day="am",
            sport="brick",
            workout=race_sim,
            is_race_sim=True,
            note=f"RACE SIMULATION: {race_sim.name}",
        ))

        # Strength: keep Tuesday morning only (Thursday too close to Saturday sim)
        if preferred_strength:
            tue = next((p for p in preferred_strength if p.get("day") == "tuesday"), None)
            if tue:
                plan.sessions.append(PlannedSession(
                    day="tuesday",
                    day_date=_day_date(monday, "tuesday"),
                    time_of_day=tue.get("time", "am"),
                    sport="strength",
                    is_strength=True,
                    strength_class=tue.get("class", "full_body"),
                    note=f"Group strength class: {tue.get('class', 'full_body')} (light — race sim Saturday)",
                ))

        # Monday: easy swim recovery (or technique/drill set)
        easy_swim = select_workout(library, SelectionCriteria(
            sport="swim", focus="technique", duration_min=40,
            duration_tolerance_pct=0.50, recent_volume=recent_volume,
        )) or select_workout(library, SelectionCriteria(
            sport="swim", focus="recovery", duration_min=40,
            duration_tolerance_pct=0.50, recent_volume=recent_volume,
        )) or select_workout(library, SelectionCriteria(
            sport="swim", focus="endurance", duration_min=40,
            duration_tolerance_pct=0.50, recent_volume=recent_volume,
        ))
        if easy_swim:
            plan.sessions.append(PlannedSession(
                day="monday", day_date=_day_date(monday, "monday"),
                time_of_day="am", sport="swim", workout=easy_swim,
                note="Light swim — race sim Saturday",
            ))

        # Wednesday: short bike opener (race-pace touches, low volume)
        bike_opener = select_workout(library, SelectionCriteria(
            sport="bike", focus="tempo", duration_min=45, phase="peak",
            duration_tolerance_pct=0.50, recent_volume=recent_volume,
            available_equipment=equipment,
        )) or select_workout(library, SelectionCriteria(
            sport="bike", focus="endurance", duration_min=45,
            duration_tolerance_pct=0.50, recent_volume=recent_volume,
            available_equipment=equipment,
        ))
        if bike_opener:
            plan.sessions.append(PlannedSession(
                day="wednesday", day_date=_day_date(monday, "wednesday"),
                time_of_day="pm", sport="bike", workout=bike_opener,
                note="Short opener — keep it short, you need fresh legs Saturday",
            ))

        # Thursday: short easy run (shake-out) — skip gym this day
        easy_run = select_workout(library, SelectionCriteria(
            sport="run", focus="endurance", duration_min=30,
            duration_tolerance_pct=0.50, recent_volume=recent_volume,
        )) or select_workout(library, SelectionCriteria(
            sport="run", focus="recovery", duration_min=30,
            duration_tolerance_pct=0.50, recent_volume=recent_volume,
        ))
        if easy_run:
            plan.sessions.append(PlannedSession(
                day="thursday", day_date=_day_date(monday, "thursday"),
                time_of_day="am", sport="run", workout=easy_run,
                note="Easy shake-out — gym skipped this week",
            ))

        # Friday: MANDATORY REST
        plan.sessions.append(PlannedSession(
            day="friday", day_date=_day_date(monday, "friday"),
            time_of_day="all_day", sport="rest", is_rest=True,
            note="REST. Mandatory before tomorrow's race sim. Walk, stretch, hydrate, prep gear/nutrition.",
        ))

        # Sunday: optional recovery spin or walk
        recovery = select_workout(library, SelectionCriteria(
            sport="bike", focus="recovery", duration_min=45,
            duration_tolerance_pct=0.50, recent_volume=recent_volume,
            available_equipment=equipment,
        )) or select_workout(library, SelectionCriteria(
            sport="bike", focus="endurance", duration_min=45,
            duration_tolerance_pct=0.50, recent_volume=recent_volume,
            available_equipment=equipment,
        ))
        if recovery:
            plan.sessions.append(PlannedSession(
                day="sunday", day_date=_day_date(monday, "sunday"),
                time_of_day="am", sport="bike", workout=recovery,
                note="Recovery spin — flush the legs from yesterday. Optional; replace with a walk if needed.",
            ))

        _drop_unplaceable()
        plan.sessions.sort(key=lambda s: (DAYS.index(s.day), s.time_of_day))
        return plan

    # === 1. STRENGTH SLOTS (default, may be displaced by higher-priority sessions later) ===
    strength_days = []
    strength_rules = strength_prefs.get("rules", {})
    phase_overrides = strength_rules.get("phase_overrides", {})
    current_phase_override = phase_overrides.get(targets.phase, {})
    max_strength = current_phase_override.get(
        "max_per_week",
        strength_rules.get("max_per_week", 2),
    )

    if not targets.is_testing_week and max_strength > 0:
        for pref in preferred_strength[:max_strength]:
            day = pref["day"]
            plan.sessions.append(PlannedSession(
                day=day,
                day_date=_day_date(monday, day),
                time_of_day=pref.get("time", "am"),
                sport="strength",
                is_strength=True,
                strength_class=pref.get("class", "full_body"),
                note=f"Group strength class: {pref.get('class', 'full_body')}",
            ))
            strength_days.append(day)

    # === 2. CLUB PLACEHOLDERS ===
    # If a club workout is preferred and not already conflicting with strength, schedule it
    for club in club_workouts:
        if not club.get("preferred", False):
            continue
        if club.get("day") in strength_days:
            continue
        # Find the matching club workout in library
        club_w = next((w for w in library if w.id == f"club_{club.get('id', '').replace('club_', '')}" or w.id == club.get("id")), None)
        # Try matching by name too
        if club_w is None:
            club_w = next((w for w in library if w.is_club_placeholder and w.sport == club.get("sport")), None)
        if club_w:
            plan.sessions.append(PlannedSession(
                day=club["day"],
                day_date=_day_date(monday, club["day"]),
                time_of_day=club.get("time", "morning"),
                sport=club["sport"],
                workout=club_w,
                note=f"Club workout: {club['name']}",
            ))

    # === 3. TESTING WEEK SPECIAL CASE ===
    if targets.is_testing_week:
        tests = [w for w in library if w.is_test or w.focus == "test"]
        variant = targets.test_variant or "short"
        test_slots = [
            ("monday",    "pm", "run"),
            ("wednesday", "pm", "swim"),
            ("friday",    "pm", "bike"),
        ]
        for day, tod, sport in test_slots:
            test_w = _pick_test_for_sport(tests, sport, variant)
            if test_w and day not in [s.day for s in plan.sessions]:
                plan.sessions.append(PlannedSession(
                    day=day, day_date=_day_date(monday, day), time_of_day=tod,
                    sport=sport, workout=test_w, is_test=True,
                    note=f"Threshold test ({variant}): {test_w.name}",
                ))
        # Add easy aerobic sessions on saturday + sunday
        easy_run = select_workout(library, SelectionCriteria(
            sport="run", focus="endurance", duration_min=45,
            duration_tolerance_pct=0.50, recent_volume=recent_volume,
        ))
        long_bike = select_workout(library, SelectionCriteria(
            sport="bike", focus="endurance", duration_min=90,
            duration_tolerance_pct=0.50, recent_volume=recent_volume,
        ))
        if easy_run and "saturday" not in [s.day for s in plan.sessions]:
            plan.sessions.append(PlannedSession(
                day="saturday", day_date=_day_date(monday, "saturday"),
                time_of_day="am", sport="run", workout=easy_run,
                note="Easy aerobic between tests",
            ))
        if long_bike and "sunday" not in [s.day for s in plan.sessions]:
            plan.sessions.append(PlannedSession(
                day="sunday", day_date=_day_date(monday, "sunday"),
                time_of_day="am", sport="bike", workout=long_bike,
                note="Easy aerobic between tests",
            ))
        _drop_unplaceable()
        plan.sessions.sort(key=lambda s: (DAYS.index(s.day), s.time_of_day))
        return plan

    # === 4. NORMAL WEEK: fill in quality + endurance sessions ===
    used_workout_ids: set[str] = set()
    used_days: set[str] = set(s.day for s in plan.sessions)

    # Recovery/rest day was decided up front (effective_rest) and is reserved via _placeable.
    # Keep it out of the fill pool too.
    if available_set is not None:
        day_pool = [d for d in DAYS if d in available_set and d != effective_rest]
    else:
        day_pool = [d for d in DAYS if d != effective_rest]

    # Per-sport plan: how much time, how many sessions
    sport_hours = targets.sport_hours
    # Estimate: average session ~40-60 min, so num_sessions ~= hours * 60 / 50
    sessions_per_sport = {
        sport: max(1, round(h * 60 / 50))
        for sport, h in sport_hours.items()
    }

    # Quality sessions: spread across midweek. Wednesday is the prime quality day.
    # Slot order: swim quality midweek, bike quality earlier or different day, run quality near end.
    quality_plan = []
    if targets.quality_session_count >= 1:
        quality_plan.append(("swim", "threshold", "wednesday", "pm"))
    if targets.quality_session_count >= 2:
        quality_plan.append(("bike", "threshold", "monday", "pm"))
    if targets.quality_session_count >= 3:
        quality_plan.append(("run", "tempo", "thursday", "pm"))

    for sport, focus, day, tod in quality_plan:
        # If chosen day already has same-sport session, or is closed to (re)planning, try alternatives
        if any(s.day == day and s.sport == sport for s in plan.sessions) or not _placeable(day):
            for alt in ["monday", "wednesday", "thursday"]:
                if (alt != "tuesday" and _placeable(alt)
                        and not any(s.day == alt and s.sport == sport for s in plan.sessions)):
                    day = alt
                    break
        if not _placeable(day):
            continue

        # Return mode softens the slot without deleting it: a sport coming back from nothing
        # gets easy aerobic work in its quality slot; one that's just back out of return mode
        # gets tempo/threshold but no VO2 for another volume band.
        easy_only = return_mode.easy_only(sport)
        slot_focus = "endurance" if easy_only else focus
        exclude_foci = return_mode.excluded_foci(sport)

        cap = _return_hard_cap(sport)
        if cap is not None and cap <= 0:
            continue  # no budget left — placing nothing beats going over the week's target
        slot_duration = _return_preferred_duration(sport, 45)

        # Pick workout, requiring quality focus
        chosen = None
        for tol in (0.40, 0.70, 1.0):
            chosen = select_workout(library, SelectionCriteria(
                sport=sport, focus=slot_focus, duration_min=slot_duration,
                max_duration_min=cap, phase=targets.phase,
                day_of_week=day, exclude_ids=list(used_workout_ids), recent_volume=recent_volume,
                available_equipment=equipment, duration_tolerance_pct=tol,
                exclude_foci=exclude_foci,
                require_threshold_focus=not easy_only,
            ))
            if chosen:
                break
        if chosen:
            plan.sessions.append(PlannedSession(
                day=day, day_date=_day_date(monday, day), time_of_day=tod,
                sport=sport, workout=chosen,
            ))
            used_workout_ids.add(chosen.id)
            used_days.add(day)

    # Long session (sport-dependent)
    long_day = _sched_cfg.get("long_session_day") or "sunday"
    # Lean into a day off: if a free day is open for a fresh session, host the long session there.
    free_long = next((d for d in DAYS if d in free_set and _placeable(d) and d not in used_days), None)
    if free_long:
        long_day = free_long
    long_sport = "bike" if targets.phase in ("base", "build") else "run"
    long_focus = "long" if long_sport == "run" else "endurance"
    if long_day not in used_days and _placeable(long_day):
        long_cap = _return_hard_cap(long_sport)
        long_duration = 90 if long_sport == "bike" else 60
        if long_cap is not None:
            # The long session aims at the cap, not at what the sport has left on its target:
            # it's meant to be the week's longest ride, and the stage cap is the real bound.
            # Aiming at the sport's leftovers put the tolerance window below every Z2 ride and
            # the slot fell through to whatever scored best — a technique ride, not an easy one.
            long_duration = min(long_duration, long_cap)
        chosen = None
        # A return week has no budget for a long session; the cap shrinks it, or rules it out.
        for tol in ((0.40, 0.70, 1.0) if long_cap is None or long_cap > 0 else ()):
            chosen = select_workout(library, SelectionCriteria(
                sport=long_sport, focus=long_focus,
                duration_min=long_duration, max_duration_min=long_cap,
                phase=targets.phase, day_of_week=long_day,
                exclude_ids=list(used_workout_ids), recent_volume=recent_volume,
                available_equipment=equipment, duration_tolerance_pct=tol,
                exclude_foci=return_mode.excluded_foci(long_sport),
            ))
            if chosen:
                break
        if chosen:
            plan.sessions.append(PlannedSession(
                day=long_day, day_date=_day_date(monday, long_day),
                time_of_day="am", sport=long_sport, workout=chosen,
                note="Weekly long session",
            ))
            used_workout_ids.add(chosen.id)
            used_days.add(long_day)

    # Fill remaining days with endurance/recovery sessions to hit sport hour targets
    sport_remaining_minutes = {
        sport: max(0, h * 60 - sum(s.workout.duration_min for s in plan.sessions if s.workout and s.sport == sport))
        for sport, h in sport_hours.items()
    }

    # Sports with nothing selectable at all (prerequisite or phase gates). Tracked across days:
    # a failure at ±100% duration tolerance is a fact about the sport, not about the day, so
    # retrying it every day would waste the whole open window on it — which is exactly how a
    # gated-out swim used to leave Wednesday and Saturday empty and never place a run.
    unfillable_sports: set[str] = set()

    for day in day_pool:
        if day in used_days or not _placeable(day):
            continue
        if (day == "tuesday" or day == "thursday") and max_strength > 0:
            # Reserved for strength when strength is active; open for normal sessions when max=0
            continue
        # Sports still owed meaningful time, most-behind first. Fall through to the next one when
        # the most-behind sport has nothing selectable, rather than leaving the day empty.
        sport_order = sorted(
            (s for s, m in sport_remaining_minutes.items()
             if m > 15 and s not in unfillable_sports),
            key=lambda s: sport_remaining_minutes[s],
            reverse=True,
        )
        if not sport_order:
            break
        for sport in sport_order:
            target_dur = min(sport_remaining_minutes[sport], 60)
            cap = _return_hard_cap(sport)
            if cap is not None:
                if cap <= 0:
                    unfillable_sports.add(sport)
                    continue
                target_dur = _return_preferred_duration(sport, target_dur)
            chosen = None
            for tol in (0.40, 0.70, 1.0):
                chosen = select_workout(library, SelectionCriteria(
                    sport=sport, focus="endurance", duration_min=target_dur,
                    max_duration_min=cap,
                    phase=targets.phase, day_of_week=day,
                    exclude_ids=list(used_workout_ids), recent_volume=recent_volume,
                    available_equipment=equipment, duration_tolerance_pct=tol,
                    exclude_foci=return_mode.excluded_foci(sport),
                ))
                if chosen:
                    break
            if chosen is None:
                unfillable_sports.add(sport)
                log.info(
                    "Fill: nothing selectable for %s (%.0f min owed); trying the next sport",
                    sport, sport_remaining_minutes[sport],
                )
                continue
            plan.sessions.append(PlannedSession(
                day=day, day_date=_day_date(monday, day), time_of_day="am",
                sport=sport, workout=chosen,
            ))
            used_workout_ids.add(chosen.id)
            used_days.add(day)
            sport_remaining_minutes[sport] -= chosen.duration_min
            break

    # Brick run after Sunday's long bike if bricks scheduled this week
    if targets.brick_count >= 1:
        sunday_session = next((s for s in plan.sessions if s.day == "sunday" and s.sport == "bike"), None)
        if sunday_session:
            brick_run = next((w for w in library if w.brick_compatible and w.sport == "run"
                              and w.duration_min <= 20), None)
            if brick_run:
                plan.sessions.append(PlannedSession(
                    day="sunday", day_date=_day_date(monday, "sunday"),
                    time_of_day="am_brick", sport="run", workout=brick_run,
                    note="Brick run off the bike",
                ))

    # Rest day marker on the reserved recovery day (relocated up front if the configured day was
    # freed for training). It was kept out of placement, so it's still empty. effective_rest is
    # None only when a freed rest day had nowhere eligible to relocate to (week then has no rest).
    if effective_rest is not None and effective_rest not in used_days:
        plan.sessions.append(PlannedSession(
            day=effective_rest, day_date=_day_date(monday, effective_rest),
            time_of_day="all_day", sport="rest", is_rest=True,
            note="Rest day. Walk, stretch, no structured training.",
        ))
        used_days.add(effective_rest)

    _drop_unplaceable()

    # === RETURN-TO-TRAINING GUARANTEE ===
    # Runs last, after _drop_unplaceable, so a session it places can't be dropped again.
    _ensure_return_sessions(
        plan, monday, library, targets, recent_volume, equipment, athlete_config,
        used_workout_ids, _placeable, _return_hard_cap,
    )

    plan.sessions.sort(key=lambda s: (DAYS.index(s.day), s.time_of_day))
    return plan


# Easiest-first ladder for a sport that's coming back from nothing, with the duration to aim for.
# Recovery sessions first, then technique, then the shortest endurance work.
_RETURN_LADDER = {
    "swim": [("recovery", 30), ("technique", 40), ("endurance", 40)],
    "bike": [("recovery", 40), ("technique", 50), ("endurance", 45)],
    "run": [("recovery", 25), ("technique", 35), ("endurance", 30)],
}


def _select_easiest(
    library: list[Workout], sport: str, recent_volume: dict, equipment: list[str],
    exclude_ids: set[str], exclude_foci: list[str], cap: Optional[float] = None,
) -> Optional[Workout]:
    """The easiest session this sport is actually eligible for, or None if it has none."""
    for focus, duration in _RETURN_LADDER.get(sport, [("endurance", 40)]):
        chosen = select_workout(library, SelectionCriteria(
            sport=sport, focus=focus,
            duration_min=duration if cap is None else min(duration, cap),
            max_duration_min=cap,
            exclude_ids=list(exclude_ids), exclude_foci=exclude_foci,
            recent_volume=recent_volume,
            available_equipment=equipment, duration_tolerance_pct=1.0,
            strict_focus=True,
        ))
        if chosen:
            return chosen
    return None


def _ensure_return_sessions(
    plan: WeekPlan, monday: date, library: list[Workout], targets: WeeklyTargets,
    recent_volume: dict, equipment: list[str], athlete_config: dict,
    used_workout_ids: set[str], placeable, return_hard_cap,
) -> None:
    """Give every sport with a weekly target its minimum number of sessions in return mode.

    Placement is legal or it doesn't happen: `placeable` already rules out the rest day, days
    before as_of and [blocked] days, and a PM slot is never added to a day whose hard block runs
    into the evening. At most one PM session is stacked onto an already-used day per week, and
    nothing is placed that would take the week over `targets.total_hours` (`return_hard_cap`). A
    session that can't be placed — typically the second swim once the week is full — is skipped
    and recorded in `plan.rejected_reasons` so the CLI can say so.
    """
    return_mode = targets.return_mode
    if not return_mode.active:
        return

    evening_blocked = evening_hard_block_days(athlete_config)

    def _sport_sessions(sport: str) -> list[PlannedSession]:
        return [s for s in plan.sessions
                if s.sport == sport and s.workout is not None and not s.is_strength]

    def _free_day() -> Optional[str]:
        """An open day with nothing on it at all."""
        return next((d for d in DAYS
                     if placeable(d) and not any(s.day == d for s in plan.sessions)), None)

    def _pm_day(sport: str) -> Optional[str]:
        """A day that can take a second session: legal, no evening hard block, no same-sport
        session already, and nothing in the PM slot. Lightest existing session first, so the
        extra lands on the easiest day."""
        candidates = [
            d for d in DAYS
            if placeable(d)
            and d not in evening_blocked
            and not any(s.day == d and s.sport == sport for s in plan.sessions)
            and not any(s.day == d and s.time_of_day == "pm" for s in plan.sessions)
            and any(s.day == d for s in plan.sessions)
        ]

        def _load(day: str) -> float:
            return sum(s.workout.duration_min for s in plan.sessions
                       if s.day == day and s.workout)

        return min(candidates, key=_load) if candidates else None

    pm_added = 0

    for sport in [s for s, hours in targets.sport_hours.items() if hours > 0]:
        quota = return_mode.quota(sport)
        while len(_sport_sessions(sport)) < quota:
            nth = len(_sport_sessions(sport)) + 1
            cap = return_hard_cap(sport)
            if cap is not None and cap <= 0:
                plan.rejected_reasons.append(
                    f"{sport} session {nth} of {quota} skipped — the week is already at its "
                    f"{targets.total_hours}h target"
                )
                break

            chosen = _select_easiest(
                library, sport, recent_volume, equipment, used_workout_ids,
                return_mode.excluded_foci(sport), cap,
            )
            if chosen is None:
                plan.rejected_reasons.append(
                    f"{sport}: no eligible session for a return week within the remaining "
                    f"{cap:.0f} min" if cap is not None else
                    f"{sport}: no eligible session for a return week, even at the easiest level"
                )
                break

            day = _free_day()
            time_of_day = "am"
            if day is None:
                if pm_added >= MAX_GUARANTEE_PM_SESSIONS:
                    plan.rejected_reasons.append(
                        f"{sport} session {nth} of {quota} skipped — only "
                        f"{MAX_GUARANTEE_PM_SESSIONS} double day per week in a return week"
                    )
                    break
                day = _pm_day(sport)
                time_of_day = "pm"
            if day is None:
                plan.rejected_reasons.append(
                    f"{sport} session {nth} of {quota} skipped — no legal day left "
                    f"(rest day, hard blocks and blocked days excluded)"
                )
                break
            if time_of_day == "pm":
                pm_added += 1

            plan.sessions.append(PlannedSession(
                day=day, day_date=_day_date(monday, day), time_of_day=time_of_day,
                sport=sport, workout=chosen,
                note="Return to training — easy session to rebuild volume",
            ))
            used_workout_ids.add(chosen.id)
