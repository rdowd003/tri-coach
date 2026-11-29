# Return-to-training plan

Reproduced it exactly — same symptoms. Here's the diagnosis and plan.

## What's actually broken

```
monday     pm   bike   bike_climbing_simulation     ← threshold bike
tuesday    am   strength
thursday   am   strength
friday          rest
sunday     am   bike   bike_z2_90
days with nothing: ['wednesday', 'saturday']
```

Two independent causes:

1. **Only swim has volume prerequisites.** All 32 swim workouts gate on `recent_swim_volume_m_per_week`; bike (28) and run (23) have *no* volume prereqs at all. At zero volume the selectable swims are just 3 recovery (800/1000/1500 m), 1 race_prep, 2 tests — so the Wednesday threshold swim returns `None`.
2. **The fill loop picks the most-behind sport and gives up for the day.** Swim stays most-behind forever (its remaining minutes never decrement on failure), so it's re-picked for Wednesday *and* Saturday, both fail, and run — 102 min behind — is never tried. That's why there's no run: a loop bug, not a fitness gate.

## Thresholds

28-day averages, exactly as `fetch_recent_volume_and_tsb` computes them (sum over 28 days ÷ 4).

| Sport | Return threshold (below → sport in return mode) | Near-zero floor |
| --- | --- | --- |
| Swim | 1000 m/wk | 400 m/wk |
| Bike | 50 min/wk | 20 min/wk |
| Run | 4 mi/wk | 1.5 mi/wk |

The swim return threshold is deliberately **above the library's own 750 m gate** (= 1500 × 0.5, the lowest real swim prereq), so leaving return mode can't land in a dead zone where normal selection still fails.

**Near zero = all three below their floor** (your "total recent volume"), i.e. ≲1600 m swum, ≲80 min riding and ≲6 mi run in the last month. One well-trained sport doesn't ban intensity for the whole week.

| Stage | Condition | Effect |
| --- | --- | --- |
| 1 | All three below the floors | No threshold/VO2/tempo anywhere; hours × **0.6** |
| 2 | Not near-zero, ≥1 sport below its return threshold | Intensity returns for recovered sports only; hours × **0.8** |
| off | All at/above return thresholds | Normal |

Stage 2's 0.8 is my addition for a smooth ramp — say so and I'll drop it, leaving stage 2 at full hours.

## Ramp-out (part 4) — it works, with one condition

Return mode prescribes **two** easy swims/week (`swim_recovery_1500` + `swim_short_recovery_1000` ≈ 2500 m/wk). The 28-day average then goes:

| After week | Swim 28-day avg | Unlocks |
| --- | --- | --- |
| 1 | 625 m | nothing |
| 2 | 1250 m | 750 m library gate **and** the 1000 m return threshold |
| 3 | 1875 m | — |
| 4 | 2500 m | the 2000 m VO2 gate |

So the normal swim pool reopens entering **week 3**. With only *one* swim/week it's week 4 — too slow, which is why return mode schedules two swims where days allow (swim is the only gated sport). Bike clears 50 min/wk at week 2, run clears 4 mi/wk at week 3.

**No shortened window needed.** The standard 28-day average reopens on your 2–3 week timeline provided the plan prescribes 2 easy swims/week and they get done — and tying the ramp to work actually logged is the behavior you want. I'll assert this with a simulation test rather than leaving it as arithmetic on paper.

## Changes

**New `src/tri/planner/return_mode.py`** (pure, no I/O): the thresholds above, plus `assess(recent_volume) -> ReturnMode(active, stage, sports, near_zero, volume_scale, reason)`. `reason` is the one-liner parts 3 and 5 print.

**`periodizer.py`** — `plan_week` gains `recent_volume=None` and `volume_known=True`. When return mode is active: `no_intensity` for stage 1 (or per-sport at stage 2), `total_hours *= volume_scale`, `brick_count = 0`, a note, and `return_mode` on `WeeklyTargets`. Quality *slots* stay — the scheduler converts them rather than deleting them, so the week keeps its shape.

**`scheduler.py`** — three changes:
- *Part 1*: the fill loop walks sports in most-behind order and falls through to the next when selection fails. A sport that yields nothing at max tolerance is remembered and not retried on later days (that failure is a prereq/phase fact, not a day-specific one) — this is what stops swim from eating every open day.
- *Part 3*: with `no_intensity`, a quality slot keeps its day and slot but asks for `endurance` with `require_threshold_focus=False`.
- *Part 2*: a guarantee pass after the fill loop — any sport with a weekly target and fewer than its return-mode quota (swim 2, bike 1, run 1) gets its easiest eligible session via a `recovery → technique → endurance` ladder at short duration and wide tolerance. Empty placeable days first; if none remain, a `pm` slot on a day with no same-sport session. Gated to return mode so normal weeks are untouched.

**`plan_week.py` / `renderer.py`** (part 5) — one line each: `⚠ Return-to-training week N of ~3 — 28-day volume swim …, bike …, run …; no threshold/VO2/tempo, hours at 60%`, and the same as a callout under the phase line in the overview.

**One thing to flag:** `tri plan-* --no-db` currently substitutes zeros for recent volume, which would read as a return week. I'll pass `volume_known=False` there so return mode stays off when we simply didn't look — the selector's existing `--no-db` behavior is unchanged.

**Strength** — untouched: `preferred_days`, `max_per_week` and the Tue/Thu reservations all stay as configured. No `athlete.yaml` edits.

## Tests, run after each part

| Part | Tests |
| --- | --- |
| 1 | The exact repro: run lands on Wed+Sat, no empty days, swim failure doesn't consume days; a sport failing once isn't retried; normal-volume week unchanged |
| 2 | Each sport with a target gets ≥1 session; swim gets 2; sessions are recovery/technique/short-endurance; doubling-up path when days run out |
| 3 | Zero-volume week has no threshold/VO2/tempo focus anywhere; hours ≈ 0.6×; bricks dropped; `assess` boundary values |
| 4 | Four-week simulation accumulating prescribed volume → return mode off entering week 3, and `select_workout` for swim endurance/threshold succeeds at that volume |
| 5 | Overview contains the return-mode line with the stage; absent on a normal week |

Then `PROJECT-STATE.md` gets a **Return-to-training mode** settled-decisions block with the thresholds, stages and ramp expectation.
