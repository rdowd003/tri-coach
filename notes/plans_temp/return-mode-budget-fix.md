# Return-mode budget fix

Follow-up to review of `149c522`. Branch: `return-mode-budget-fix`. Not pushed.

## Confirmed

Week of 2026-11-30 (ISO W49 → base week 1, 5.5 h), zero 28-day volume:

```
stage 1   target 198 min   actual 265 min (134%)
  monday     pm   bike    45min endurance  bike_z2_45_short
  wednesday  am   run     50min endurance  run_easy_z2_50
  wednesday  pm   swim    25min recovery   swim_short_recovery_1000
  saturday   am   swim    30min recovery   swim_recovery_1500
  saturday   pm   run     25min recovery   run_short_recovery_25
  sunday     am   bike    90min endurance  bike_z2_90
  per-sport: swim 55 (target 66), bike 135 (target 84), run 75 (target 54)
  double days: wednesday, saturday
```

A healthy week for the same Monday is 255 min, so the restart week is 4% heavier than a normal
week and 34% over its own target. Stage 2 is at 100% of target (265/264) — on target by
coincidence, with the same unbudgeted sessions underneath.

### Causes

1. **The long session ignores the budget.** It asks for a hardcoded `duration_min=90` (bike) or
   `60` (run) with no reference to `targets.sport_hours`. One 90-min ride against an 84-min
   stage-1 bike target is the single biggest overshoot.
2. **Quality slots ignore the budget.** Hardcoded `duration_min=45`, placed before the long
   session, so bike books 45 + 90 = 135 min against 84.
3. **Only the fill loop is budget-aware** (it decrements `sport_remaining_minutes`), and by the
   time it runs the overspend has already happened.
4. **The guarantee pass added two PM sessions**, each on a day that already had one.
5. **Duration tolerance is two-sided.** Even asking for a short session, `duration_tolerance_pct`
   up to 1.0 lets the selector return a workout at twice the requested length, so asking is not
   the same as capping.

## Part 1 — the week's total must not exceed `targets.total_hours`

**`library/selector.py`** — new `max_duration_min: Optional[float]` on `SelectionCriteria`, a
hard filter applied with the other hard filters. Needed because `duration_min` plus a tolerance
is a preference, not a ceiling (cause 5).

**`planner/return_mode.py`** — two new caps:

| Constant | Stage 1 | Stage 2 |
| --- | --- | --- |
| `STAGE_SESSION_CAP_MIN` — longest single session | 60 | 90 |
| `STAGE_FIRST_RUN_CAP_MIN` — the first run back | 30 | — |
| `STAGE_MAX_PM_SESSIONS` — PM sessions the guarantee may add | 1 | 1 |

**`planner/scheduler.py`** — one `_return_cap(sport)` helper consulted by all four placement
paths (quality slot, long session, fill loop, guarantee ladder). It returns the smallest of:

- the stage's session cap,
- **the week's unspent minutes** — `targets.total_hours * 60` minus what's already placed, which
  is what makes the hard constraint hold rather than approximately hold,
- the sport's unspent minutes,
- 30 min if this is a run and no run is placed yet (stage 1).

Each path passes it as both `duration_min` (so scoring prefers a session that fits) and
`max_duration_min` (so nothing longer can come back). A path whose cap reaches zero places
nothing instead of overspending.

The guarantee pass additionally stops after one PM session per week; a second one is skipped and
reported in `plan.rejected_reasons`, the same as an unplaceable session today.

Stage 3 is unaffected — it is normal volume by definition, with only VO2 held back.

**Expected stage-1 week**: quality bike ≈45, long bike ≤60 and budget-trimmed, first run ≤30,
two easy swims 25 + 30 — roughly 190 min against 198, with one double day.

**Tests** (`tests/test_return_budget.py`): total ≤ target at stages 1 and 2; no session over the
stage cap; the first run ≤30 min in stage 1; at most one PM session; a return week is never
heavier than the same week planned at healthy volume; stage 3 and normal weeks unchanged;
`max_duration_min` honoured by the selector directly.

## Part 2 — `RETURN_QUOTA["run"]` back to 1

Reverting to the approved value. The quota was raised to 2 in `149c522` because run's week-3
exit margin (4.4 mi vs the 4.0 threshold) flipped to week 4 under a slower assumed easy pace.
With one run a week, capped at 30 min in stage 1, run volume per week drops to ≈3.5 mi in week 1
and ≈7 mi thereafter, so the 28-day average reaches 4.0 mi entering **week 4**, not week 3.

Per instruction, **week 4 is accepted** rather than compensated for. Work:

- `RETURN_QUOTA = {"swim": 2, "bike": 1, "run": 1}`, with the comment rewritten to record that
  run exits in week 4 by decision, not by accident.
- Re-run the ramp simulation and update `tests/test_return_ramp.py` to the measured exit weeks
  (`test_every_sport_exits_return_mode_by_week_three` → by week 4, and the VO2-unlock assertion
  to whatever the measurement shows, reported before I change it).
- `PROJECT-STATE.md`: the "exits entering week 3, VO2 in week 4" claim becomes the measured
  timeline, and the run-quota rationale paragraph is replaced.
- The two-pace stability assertion stays — the exit week must still not move with the pace
  assumption. If it does, I'll report rather than tune.

## Part 3 — the regression test from the review

`tests/test_return_budget.py`, zero volume, week of **2026-11-30** specifically:

- total prescribed minutes ≤ `targets.total_hours * 60`
- at most one day with two sessions
- no run longer than 30 min

## Out of scope

Nothing changes for normal weeks, stage 3, race-sim or testing weeks. No `athlete.yaml`,
`pyproject.toml` or `docker-compose.yml` edits. No push.
