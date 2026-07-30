# Workout evaluation log — spreadsheet schema

A simple, low-friction format for tracking how workouts actually felt so we can prune the library based on real signal in a few weeks.

## Where to log

A Google Sheet or Apple Numbers spreadsheet. One row per workout completed (or skipped). I'll write a `tri ingest workout-eval` command later to slurp this into the DB.

## Columns

Copy-paste these as your header row:

```
date | workout_id | sport | completed | duration_min_actual | rpe | feel | fit | difficulty | enjoyment | would_repeat | notes
```

### Field definitions

**date** — `YYYY-MM-DD`, the date you did (or were supposed to do) the workout.

**workout_id** — the exact ID from the planner. Find it in:
- The day's markdown file (filename or the workout title)
- e.g. `swim_css_dev_8x100`, `bike_sweet_spot_3x10`, `run_long_60`
- For skipped workouts, still put the ID and mark `completed = no`
- For unplanned workouts not from the library, use `adhoc_<sport>_<short_descriptor>` (e.g. `adhoc_run_easy_with_friend`)

**sport** — `swim` / `bike` / `run` / `strength` / `brick` / `other`

**completed** — `yes` / `no` / `partial` (did the warmup and main set but skipped cooldown, etc.)

**duration_min_actual** — how long it actually took. Use this column especially when the planner said 60 min and the workout took 75. Integer.

**rpe** — Rate of Perceived Exertion, 1-10 scale:
- 1-2: barely working, talk in full sentences
- 3-4: easy aerobic, comfortable
- 5-6: moderate, somewhat hard, short sentences
- 7-8: hard, words only, focused
- 9: very hard, near-max sustainable
- 10: max effort, can't sustain
- Record overall RPE for the session, not per-set. If you want per-set granularity, use the notes field.

**feel** — `great` / `good` / `ok` / `flat` / `bad`. One word. How you felt during the session, separate from how hard it was. You can have RPE 8 and feel great (good workout), or RPE 8 and feel bad (struggling).

**fit** — how well the prescribed workout fit your fitness level today:
- `too_easy` — could have done more
- `just_right` — challenging but doable
- `too_hard` — couldn't hit the targets / had to modify
- `wrong_focus` — workout itself didn't match what you needed (e.g. VO2 day when you needed easy)

**difficulty** — 1-5 stars. How hard was this workout to *execute correctly*? Different from RPE. A drill set might be RPE 3 but difficulty 4 because the technique was hard to nail.

**enjoyment** — 1-5 stars. Just: did you like doing it?

**would_repeat** — `yes` / `no` / `maybe`. Honest answer. If the answer is "no," that workout is a candidate for removal.

**notes** — freeform. Anything that didn't fit the other columns:
- "First 4 reps felt great, last 2 fell apart" → pacing problem
- "Pool was crowded, had to share a lane" → context, not the workout's fault
- "Skipped because work meeting ran long" → why skipped
- "Did 3x12 instead of 4x10, ran out of time" → modification

## Example rows

```
date         workout_id              sport  completed  duration_actual  rpe  feel   fit         difficulty  enjoyment  would_repeat  notes
2026-05-25   bike_sweet_spot_3x10    bike   yes        62               7    good   just_right  4           4          yes           Held target W all 3 reps. Last min of rep 3 was hard.
2026-05-26   tuesday_strength        strength yes      50               5    flat   just_right  3           3          maybe         Tired going in, pushed through. Squats felt heavy.
2026-05-27   swim_css_dev_8x100      swim   partial    35               7    ok     too_hard    4           3          maybe         Did 6 of 8 reps. CSS pace estimate is probably too aggressive.
2026-05-28   run_easy_45             run    yes        45               4    great  just_right  2           5          yes           Best run in weeks. HR stayed low.
2026-05-29   --rest--                rest   yes        --               --   --     --          --          --         --            Friday rest day
2026-05-30   club_run_long_run       run    yes        65               5    good   just_right  3           5          yes           6.2 miles with the group, conversational pace
2026-05-31   bike_z2_90              bike   no         --               --   --     --          --          --         no            Skipped. Felt cooked from the week. Went for a walk instead.
```

## What to capture vs ignore

**Always log:**
- Did you do it? (completed field)
- RPE
- Feel
- Fit assessment
- Did you like it?

**Skip if you're in a rush:**
- Duration (we have Garmin for actual time)
- Notes (only fill if there's a real reason)
- Difficulty stars (nice-to-have, not critical)

**Don't log:**
- Power/pace numbers — Garmin has those already
- HR data — Garmin has it
- Distance — Garmin has it

The point of this log is the *subjective* data Garmin can't capture.

## What I'll do with it

After 3-4 weeks of logs, I can:

1. **Identify under-performing workouts** (`would_repeat = no` AND `fit ≠ too_easy`) → candidates for removal
2. **Find pacing/threshold issues** (multiple `fit = too_hard` on threshold work) → suggest re-testing
3. **Spot enjoyment patterns** (always `enjoyment = 5` on outdoor rides, `2` on trainer rides) → bias selector toward outdoor when possible
4. **Calibrate volume** (RPE consistently 8+ on workouts that should be RPE 6) → reduce intensity assumptions
5. **Surface fit mismatches** (frequent `wrong_focus`) → re-tune the periodizer

You don't need to do anything with the data until then. Just log it.

## Logging cadence

Easiest workflow: open the sheet on your phone after the shower / cooldown. 30 seconds per entry. The honest "5-minute version":

- RPE: 7
- Feel: ok
- Fit: just_right
- Repeat: yes
- Notes: (blank)

That's enough. Don't make logging itself a chore — that's how habits die.

If you want a paper-and-pen alternative: dollar-store notebook, same columns abbreviated to first letters. Transfer to sheet weekly.

## When to start

Start with the first plan you actually run. Don't try to backfill. Goal: 3 weeks of consistent logs (15-20 workouts) before we use it for pruning.
