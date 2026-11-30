"""Return-to-training mode: how to plan when the last month holds almost no training.

Pure + deterministic — no DB, no I/O — so the thresholds can be unit-tested and reasoned about.

The planner's inputs are 28-day averages (`fetch_recent_volume_and_tsb`: the sum over the last
28 days divided by 4). Two bands per sport:

  below NEAR_ZERO_FLOORS   nothing has happened in a month
  below RETURN_THRESHOLDS  not enough for the normal workout pool to be appropriate
  below VO2_UNLOCK         back in normal training, but VO2 is still too much too soon

Only swim carries volume prerequisites in the library (every swim workout gates on
`recent_swim_volume_m_per_week`; bike and run gate on nothing). The swim return threshold sits
deliberately above the library's own lowest real gate — 750 m, being 1500 × the selector's 50%
soft-gate allowance — so leaving return mode can't land in a dead zone where return mode is off
but normal selection still fails.

**Stage, not week count.** There is no stored history to count "week 2 of the ramp" from — the
planner sees only the current 28-day averages — so the stage is derived from the volume bands
themselves, and the stage is what gets printed rather than a week number:

  stage 1  all three sports below their floor          no intensity at all, hours × 0.6
  stage 2  at least one sport below its return threshold  easy only for those, hours × 0.8
  stage 3  all sports back, at least one not cleared for VO2  tempo/threshold back, no VO2

As logged volume rebuilds the stage falls out on its own, which is why stage 3 exists: it is the
volume band standing in for "the first week back", with no stored state to count weeks with. See
`notes/plans_temp/return-to-training-plan.md` for the arithmetic.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

SPORTS = ("swim", "bike", "run")

# Key in the recent_volume dict, and the unit it's measured in, per sport.
VOLUME_KEY = {
    "swim": "swim_m_per_week",
    "bike": "bike_min_per_week",
    "run": "run_mi_per_week",
}
VOLUME_UNIT = {"swim": "m", "bike": "min", "run": "mi"}

# Below this, the sport's normal workout pool isn't appropriate yet: easiest eligible only.
RETURN_THRESHOLDS = {"swim": 1000.0, "bike": 50.0, "run": 4.0}

# Below all three of these, nothing has happened in a month: no intensity anywhere.
NEAR_ZERO_FLOORS = {"swim": 400.0, "bike": 20.0, "run": 1.5}

# Out of return mode but below this: tempo and threshold are back, VO2 is not. A volume band
# stands in for "the first week back" because there's no stored state to count weeks with.
#
# Run is 5.0, not 6.0: a normal week's run volume sits around 6–7 mi/wk and its 28-day average
# dips to ~5.5 when a 45-minute run lands in the window, so a 6.0 band made ordinary weeks
# relabel themselves "stage 3 — VO2 held back for run". 5.0 clears the steady state.
VO2_UNLOCK = {"swim": 1500.0, "bike": 75.0, "run": 5.0}

# Weekly-hour multiplier per stage. Stage 1 is a genuine restart; stage 2 is still conservative;
# stage 3 is normal volume with VO2 still held back.
STAGE_VOLUME_SCALE = {0: 1.0, 1: 0.6, 2: 0.8, 3: 1.0}

# Sessions a sport in return mode should get, so the 28-day average actually moves.
#
# Swim gets two because it's the only sport the library gates: two easy swims a week put the
# average over the 750 m gate entering week 3, where one a week would take until week 4.
#
# Run and bike get one, by decision. Run was briefly two so its 28-day average would clear the
# 4 mi threshold entering week 3 under any assumed easy pace; the owner chose one session and a
# later exit instead. One short run a week is also what the stage-1 hour target has room for
# once the first run is capped at 30 min. The ramp test asserts the resulting timeline.
RETURN_QUOTA = {"swim": 2, "bike": 1, "run": 1}

# Foci that count as intensity, and the subset held back for one more volume band.
INTENSITY_FOCI = ("threshold", "vo2", "tempo", "race_prep")
VO2_FOCI = ("vo2",)

# Longest single session a return week may contain. Without this the long session and the
# quality slot ask for hardcoded 90 and 45 minutes with no reference to the week's targets,
# which is how a stage-1 week came to total 265 min against a 198 min target — heavier than the
# same week at full fitness.
STAGE_SESSION_CAP_MIN = {1: 60.0, 2: 90.0}

# The first run back is the one most likely to hurt. Capped harder, and only in stage 1.
STAGE_FIRST_RUN_CAP_MIN = {1: 30.0}

# Second sessions the guarantee pass may stack onto an already-used day, per week.
MAX_GUARANTEE_PM_SESSIONS = 1

# Minutes held back per session the quotas still owe, so the fill loop can't spend the floor's
# budget on another session of a sport that's already covered. Sized to the shortest easy
# sessions in the library (swim 20–25, bike 20, run 25).
QUOTA_RESERVE_MIN = 25.0


@dataclass(frozen=True)
class ReturnMode:
    """What the volume bands say about how to plan this week."""

    active: bool
    stage: int                          # 0 off, 1 near-zero, 2 partial, 3 VO2 held back
    sports: frozenset                   # below their return threshold → easy sessions only
    no_vo2_sports: frozenset            # out of return mode, not yet cleared for VO2
    near_zero: bool                     # all three below their floor → no intensity at all
    volume_scale: float
    reason: str                         # one line, for the CLI and the plan overview

    def easy_only(self, sport: str) -> bool:
        """True when this sport must not be given threshold / VO2 / tempo work."""
        return self.active and (self.near_zero or sport in self.sports)

    def vo2_held_back(self, sport: str) -> bool:
        """True when tempo and threshold are allowed for this sport but VO2 is still too soon."""
        return self.active and sport in self.no_vo2_sports

    def excluded_foci(self, sport: str) -> list[str]:
        """Workout foci that must not be selected for this sport this week."""
        if self.easy_only(sport):
            return list(INTENSITY_FOCI)
        if self.vo2_held_back(sport):
            return list(VO2_FOCI)
        return []

    def short_label(self) -> str:
        """A few words for a surface with no room for `reason` — e.g. the Notion week Summary."""
        if not self.active:
            return ""
        if self.near_zero:
            return "stage 1 of 3 (near zero)"
        if self.sports:
            return f"stage 2 of 3 (rebuilding {', '.join(sorted(self.sports))})"
        return f"stage 3 of 3 (VO2 held back for {', '.join(sorted(self.no_vo2_sports))})"

    def session_cap_min(self) -> Optional[float]:
        """Longest single session this stage allows, or None for no cap."""
        if not self.active:
            return None
        return STAGE_SESSION_CAP_MIN.get(self.stage)

    def first_run_cap_min(self) -> Optional[float]:
        """Cap for the week's first run, or None when the stage doesn't special-case it."""
        if not self.active:
            return None
        return STAGE_FIRST_RUN_CAP_MIN.get(self.stage)

    def quota(self, sport: str) -> int:
        """How many sessions of this sport the week must contain at minimum."""
        if self.active and sport in self.sports:
            return RETURN_QUOTA.get(sport, 1)
        return 1


INACTIVE = ReturnMode(
    active=False, stage=0, sports=frozenset(), no_vo2_sports=frozenset(),
    near_zero=False, volume_scale=1.0, reason="",
)


def _volume(recent_volume: dict, sport: str) -> float:
    try:
        return float(recent_volume.get(VOLUME_KEY[sport], 0.0) or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _format_volumes(recent_volume: dict) -> str:
    parts = []
    for sport in SPORTS:
        v = _volume(recent_volume, sport)
        shown = f"{v:.1f}" if sport == "run" else f"{v:.0f}"
        parts.append(f"{sport} {shown}{VOLUME_UNIT[sport]}")
    return ", ".join(parts)


def assess(recent_volume: Optional[dict], *, volume_known: bool = True) -> ReturnMode:
    """Decide whether this is a return-to-training week, and how restricted it is.

    `volume_known=False` (or no volume dict) returns INACTIVE: not having looked at the
    database is not evidence that nothing was trained, and claiming a return week on a
    `--no-db` run would be wrong.
    """
    if not volume_known or not recent_volume:
        return INACTIVE

    below_return = frozenset(
        s for s in SPORTS if _volume(recent_volume, s) < RETURN_THRESHOLDS[s]
    )
    # A sport that has just cleared its return threshold gets tempo and threshold back, but not
    # VO2 — one more volume band first. This applies whether or not any sport is still below its
    # return threshold, so it's assessed independently.
    no_vo2 = frozenset(
        s for s in SPORTS
        if s not in below_return and _volume(recent_volume, s) < VO2_UNLOCK[s]
    )
    if not below_return and not no_vo2:
        return INACTIVE

    near_zero = all(_volume(recent_volume, s) < NEAR_ZERO_FLOORS[s] for s in SPORTS)
    stage = 1 if near_zero else (2 if below_return else 3)

    volumes = _format_volumes(recent_volume)
    scale_pct = round(STAGE_VOLUME_SCALE[stage] * 100)
    if stage == 1:
        reason = (
            f"stage 1 of 3 (near zero) — 28-day average {volumes} per week. "
            f"No threshold, VO2 or tempo work anywhere; hours at {scale_pct}%."
        )
    elif stage == 2:
        rebuilding = ", ".join(sorted(below_return))
        reason = (
            f"stage 2 of 3 (rebuilding {rebuilding}) — 28-day average {volumes} per week. "
            f"Easy sessions only for {rebuilding}; hours at {scale_pct}%."
        )
    else:
        holding = ", ".join(sorted(no_vo2))
        reason = (
            f"stage 3 of 3 (VO2 held back for {holding}) — 28-day average {volumes} per week. "
            f"Tempo and threshold are back; VO2 waits for another week of volume."
        )

    return ReturnMode(
        active=True,
        stage=stage,
        sports=below_return,
        no_vo2_sports=no_vo2,
        near_zero=near_zero,
        volume_scale=STAGE_VOLUME_SCALE[stage],
        reason=reason,
    )


def evening_hard_block_days(athlete_config: dict) -> frozenset:
    """Days whose hard block runs into the evening — nothing may be added to their PM slot.

    Reads `schedule.hard_blocks`: an entry counts as an evening block when its `time` says so
    or its `hours` range starts at 17:00 or later.
    """
    days = set()
    blocks = (athlete_config.get("schedule", {}) or {}).get("hard_blocks") or []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        day = str(block.get("day", "")).strip().lower()
        if not day:
            continue
        label = str(block.get("time", "")).strip().lower()
        late = label in ("evening", "night")
        if not late:
            hours = str(block.get("hours", ""))
            start = hours.split("-")[0].strip()
            if ":" in start:
                try:
                    late = int(start.split(":")[0]) >= 17
                except ValueError:
                    late = False
        if late:
            days.add(day)
    return frozenset(days)
