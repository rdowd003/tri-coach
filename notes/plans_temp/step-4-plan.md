# Phase 4 step 4 — workout delivery: plan

_Branch `phase-4-step-4` from `main` (`cbb2f6f`). Plan only, no code. Written 2026-12-06._

Two independent parts. Part A doesn't touch Garmin or sync. Part B is a new sync stage. Either
can ship first. The **Questions** at the end block specific decisions; each section points to
the ones it depends on.

---

## What the code and library give us

| Fact | Source |
| --- | --- |
| 28 bike files: 25 in `library/bike/` and 3 FTP tests in `library/tests/`. Their intervals have 80 `ftp_pct` targets and 9 with no target. The 9 are the test efforts and the two brick transitions | Library scan |
| 78 `ftp_pct` values are `{ftp} * N` and 1 is `{ftp}`. One is a bare `"100"`, in `test_ftp_ramp.yaml`, and means 100 W, not a fraction | Library scan |
| Two bike workouts (`bike_brick_45_run10`, `bike_brick_60_run20`) contain a `transition` step and a `brick_run` step with a run pace target | Library scan |
| Run targets are all `pace_per_mile`: `{easy_pace}` (33), `{threshold_pace} ± N` (9). None have a tolerance. 12 run intervals have no target (strides, rests) | Library scan |
| Swim: 174 of 203 intervals in `library/swim/` have no target. The other 29 are `pace_per_100` on `{css_pace}` or `{css_pace} - N`, with `tolerance_sec`. Strokes are `freestyle`, `choice` and `kick`, and all distances are in metres | Library scan |
| Thresholds are turned into numbers in one place: `renderer._resolve_target_value`. `{ftp}` → `ftp_w` (220). `{easy_pace}` = threshold + 1:30/mi. `{threshold_pace}` = 245 s/km, shown per mile for mile targets (6:34/mi) | `planner/renderer.py:37` |
| The Notion title comes from `notion.sessions.session_title`: `"Tue · Bike · Sweet spot — 3×10 min"`. It's day · sport · `workout.name` | `notion/sessions.py:56` |
| `garmin_workout_id` and `garmin_schedule_id` are `TEXT` and nullable on `planning.planned_sessions`. Nothing reads or writes them yet. `StoredSession` doesn't carry them | Migration 008, `plan_store.py:43` |
| garminconnect 0.3.21 has `upload_running_workout`, `upload_swimming_workout`, `update_workout` (PUT, keeps the id so schedules stay valid), `delete_workout`, `schedule_workout`, `reschedule_workout`, `unschedule_workout` and `get_scheduled_workout_by_id`. `reschedule_workout` makes 2 calls: a GET, then a PUT | `garminconnect/api/workouts.py` |
| garminconnect's typed models include `PaceTarget` (m/s range), a swim stroke type, and a `SwimCssOffsetTarget`. The CSS offset is a **secondary** target relative to the CSS stored in Garmin Connect | `garminconnect/workout.py` |
| Ingest calls `get_client()` three times (activities, wellness, weight). Each call builds a `Garmin` and logs in from the saved tokens | `ingest/*.py` |
| `athlete.yaml` has `swim_pool.primary: rec_center_25yd`, marked as a placeholder | `config/athlete.yaml:115` |

---

## Part A — Zwift `.zwo` export of bike workouts

### A1. Getting files into the Zwift folder without a background job

macOS privacy protection (TCC) refuses a launchd job's write to `~/Documents`. You won't grant
Full Disk Access, so **no scheduled job writes there**. The export itself needs nothing in
Documents. It writes into the repo, then something you start by hand copies the files across.

**Export step (no permission needed).** `tri zwift export` writes one file per bike workout into
`data/zwift/` (gitignored). The command is pure: library and `athlete.yaml` in, files out. It can
run from anywhere, including sync or launchd, because the repo is in `~/Repositories`, which TCC
doesn't protect. It rewrites a file only when its content changes.

**Install step (run by hand).** Copies `data/zwift/tri_*.zwo` that are new or changed into
`~/Documents/Zwift/Workouts/4808992/`, and prints what it copied. Three ways to start it:

| Option | How you run it | Permission it needs |
| --- | --- | --- |
| **1. `tri zwift install`** in Terminal (recommended) | Type it after a library change | **Files and Folders → Documents** for Terminal (or iTerm). macOS asks once ("Terminal would like to access files in your Documents folder"). That is per-folder access for one app, not Full Disk Access |
| **2. A "Tri Zwift" Shortcut**, Run Shell Script → `scripts/zwift-install.sh` | Click it in the menu bar, like Tri Sync | **Documents** access for Shortcuts, asked once the same way. Same scope as option 1, granted to Shortcuts instead |
| 3. Symlink the export folder into the Zwift ID folder | Nothing to run | None. **Not recommended:** it depends on Zwift following a symlink out of Documents, which I haven't verified, and it hands Zwift files we may rewrite under it (see A3). Listed only so it's ruled out deliberately |

Options 1 and 2 run the same script, so you can have both. Either can end with `open -a Zwift`,
because Zwift on the Mac has to launch once before the iPad sees new workouts.

**What install never does:** delete or rename anything in the Zwift folder, or touch
`workouts.files`. A file we no longer export (a library workout renamed or removed) is listed as
an orphan for you to remove, because deleting is the case the A3 tests leave most uncertain.

### A2. The `.zwo` format

Based on `notes/plans_temp/zwift-sample.zwo`, which is byte-identical to `New_Workout_1.zwo` in the
Zwift folder. The three other files there add `IntervalsT`, `FreeRide`, `Ramp`, `Cadence`, tags,
and `textevent`.

```xml
<workout_file>
    <author>tri-coach</author>
    <name>Sweet spot — 3×10 min</name>
    <description>Build sustainable power just below threshold. …
Cadence 90+. If you're grinding at 70rpm, gear down.</description>
    <sportType>bike</sportType>
    <tags>
        <tag name="TriCoach"/>
    </tags>
    <workout>
        <SteadyState Duration="900" Power="0.60" pace="0">
            <textevent timeoffset="0" message="Easy ramp"/>
        </SteadyState>
        <IntervalsT Repeat="3" OnDuration="600" OffDuration="300" OnPower="0.90" OffPower="0.50" pace="0">
            <textevent timeoffset="0" message="Hold 88-92% FTP. Cadence 90+. 5 min easy between."/>
        </IntervalsT>
        <SteadyState Duration="300" Power="0.50" pace="0"/>
    </workout>
</workout_file>
```

The format, element by element:

- Root `<workout_file>`, children in the sample's order: `author`, `name`, `description`,
  `sportType` (`bike`), `tags`, `workout`. 4-space indent, no XML declaration (the sample has
  none). Every power element carries `pace="0"`, as the sample does.
- **Power is a fraction of the FTP set in Zwift.** It's computed by evaluating the library
  expression with `{ftp}` = 1 (`{ftp} * 0.90` → `0.90`). It is not computed from watts, so
  `ftp_w` only matters through Zwift's FTP setting, which must be 220 (Question A3). Rounded to
  2 decimals.
- The sample stores fractions like `0.65132976` and `Sweet_Spot_3x10_TSS65.zwo` stores `1.0555851`
  for a 88–92% interval. That suggests the builder was given watts and divided by a different FTP.
  We write clean fractions, and Question A3 asks what Zwift's FTP is set to.

| Library interval | `.zwo` element |
| --- | --- |
| `reps: 1`, `ftp_pct` | `SteadyState Duration Power` |
| `reps > 1`, `rest_sec > 0` | `IntervalsT Repeat OnDuration OffDuration OnPower OffPower`. `OffPower` = 0.50, because the library has no rest target (Question A5) |
| `reps > 1`, `rest_sec = 0` | That many `SteadyState`s back to back |
| No target (test efforts, ramp test) | `FreeRide Duration FlatRoad="1"`, with the note as a `textevent` |
| `warmup` / `cooldown` step | `SteadyState`, which matches the library. Question A5 asks whether you'd rather have Zwift's `Warmup` / `Cooldown` ramps (`PowerLow` → `PowerHigh`) |
| `transition`, `brick_run` steps | Dropped. The description gets "Brick: run N min off the bike after this" |
| `note` | `textevent timeoffset="0"` on that element |
| `purpose` + `cues` | `description` |
| `test_ftp_ramp`'s bare `"100"` | Treated as watts (100 / 220). Better fixed in the library as `power_watts` (Question A6) |

- **File name:** `tri_<workout id>.zwo`, e.g. `tri_bike_sweet_spot_3x10.zwo`. It's ASCII, stable
  across renames of `name`, and the `tri_` prefix marks the files as ours.
- **Title:** see Question A1. Notion's title includes the day ("Tue · Bike · …"), and a Zwift
  workout is one per library workout, not per day. I won't choose between per-workout and
  per-session files without your answer.
- **Size:** the library's bike workouts have at most a handful of steps, so each `.zwo` should be
  a few KB, well under the 64 KB sync limit Zwift documents. A test asserts every export stays
  under 32 KB.
- XML is built with `xml.etree.ElementTree` (stdlib), so `&`, `'` and `<` in notes are escaped.
  The sample's `&apos;` style parses the same.

### A3. `workouts.files` — what's known, and what would confirm the rest

**Known, from the files:**

- It's Zwift's own index. Each `<custom_file>` has `name`, `time` (Unix seconds), `guid`,
  `checksum` and `deleted`, plus a `<deleted_files/>` list.
- `time` for `New_Workout_1.zwo` is 10:10:23 on 2026-12-06. The file on disk was written 1 s
  later, so Zwift writes the entry when it saves.
- The other three files were all written to disk at 10:08 today, but their index `time`s are from
  May to July. That fits Zwift re-downloading them from its cloud and keeping the original times.
- **The checksum can't be reproduced.** I tried byte sum mod 256 and 255, XOR, CRC32 mod 256,
  Adler-32 mod 256, file length mod 256 and line count against all four entries. None match.
  Writing a valid entry ourselves isn't possible unless Zwift documents the algorithm.

**Not known:** whether Zwift adds an entry for a file that has none, and uploads it. Zwift's
support page says to copy the file into the ID folder and relaunch, with no mention of the index.
A Zwift Insider article says the file may need listing, and the same article says Zwift calls that
outdated. One forum thread says a file edited in place was ignored, which may be checksum related.

**The tests that settle it.** You run these once, before Part A is built. Use the throwaway file
`notes/plans_temp/zwift-probe.zwo`, titled `tri probe 1 — 3×5 min`. It includes non-ASCII
characters on purpose.

| # | Do | Look for | What it confirms |
| --- | --- | --- | --- |
| T1 | Quit Zwift. `cp workouts.files ~/zwift-before.files`. Copy the probe into `~/Documents/Zwift/Workouts/4808992/`. Launch Zwift on the Mac and open Workouts → Custom Workouts | The probe is listed, and its title renders with `—` and `×` | Zwift reads a new file without an index entry |
| T2 | Quit Zwift. `diff ~/zwift-before.files ~/Documents/Zwift/Workouts/4808992/workouts.files` | A new `<custom_file>` for the probe, `deleted` false | **Zwift adds the entry itself. We never write the index** |
| T3 | Open Zwift on the iPad (relaunch it if needed) | The probe is listed | Cloud sync carries a hand-copied file to the iPad |
| T4 | Edit the probe in place: change `<name>` to `tri probe 2` and one `Power`. Relaunch Zwift on the Mac, then the iPad. Diff the index again | The new name and power on both devices, and the entry's `checksum`/`time` changed | Overwriting a file is how a library change reaches Zwift. **If the old version persists,** install has to write a new file name for changed content and leave the old one for you to delete (Question A4) |
| T5 | Quit Zwift, delete the probe file, relaunch on the Mac, check the iPad, diff the index | Whether the file comes back (re-downloaded), and whether the entry moves to `<deleted_files>` / `deleted` true | Whether removing a workout from the folder removes it everywhere. This decides whether install may ever delete orphans |

Outcomes:

- **T1–T3 pass:** the plan stands as written.
- **T1 passes and T2 shows no new entry:** the file is local only. T3 will fail too, and the iPad
  route needs a rethink (Zwift's builder, or a Zwift-side import feature).
- **T1 fails:** stop. The index is required and its checksum is unknown.

### A4. When the export runs

Library files change rarely, and on purpose. The export writes into the repo, so it could run in
sync. But install has to be run by hand anyway, so export runs as the first half of install.
`tri zwift export` on its own (repo only) is there for checking output. Install prints
`3 new, 1 changed, 0 unchanged, 1 orphan`, and exits nonzero only if it can't write.

---

## Part B — Garmin watch push of runs and swims, next 7 days

### B1. Scope

- **Window:** from today through today + 6, recomputed each sync. Not this week and next week:
  the watch only needs what's coming.
- **Sessions:** `sport` in (`run`, `swim`), `status = 'planned'`, a `workout_id` set, and not
  superseded. Not included: bike (Zwift covers it), strength, rest, `brick` (the race sim),
  club placeholders, and the run inside a bike brick (Question B4).
- **Pushed means:** a Garmin workout template uploaded and scheduled on `day_date`.

### B2. State, and how changes propagate

The two reserved columns hold the ids. One more column is needed to know what was pushed without
asking Garmin, so the plan includes **migration 009** (additive, `IF NOT EXISTS`):

```sql
ALTER TABLE planning.planned_sessions ADD COLUMN IF NOT EXISTS garmin_pushed JSONB;
-- {"hash": "<sha256 of the workout JSON>", "date": "2026-12-08", "name": "…", "at": "…"}
```

Without it, telling "unchanged" from "changed" means a `get_workout_by_id` per session per sync,
which costs 5–6 extra calls every time. That's the alternative if you'd rather not migrate.

**The stage is a diff between the desired and pushed state**, keyed on the `planned_sessions` row:

| Row's state | Action | Garmin calls |
| --- | --- | --- |
| In the window and planned, no `garmin_workout_id` | `upload_*_workout`, store the id, `schedule_workout(day_date)`, store the schedule id and `garmin_pushed` | 2 |
| Has a workout id but no schedule id (the last run died between the two calls) | `schedule_workout` only | 1 |
| Pushed, same hash, same date | Nothing | 0 |
| Pushed, **hash changed** (workout swapped by a replan, a library edit, a threshold change in `athlete.yaml`) | `update_workout(id, json)`. A PUT that keeps the id, so the schedule stays valid | 1 |
| Pushed, **date changed** | `reschedule_workout(schedule_id, new date)` | 2 (GET + PUT) |
| Has ids but is no longer wanted: status `skipped` or `moved`, row retired, sport changed, or deleted | `unschedule_workout`, then `delete_workout`, clear the ids and `garmin_pushed` | 2 |
| Day is in the past | Never touched. A done or missed workout stays on the Garmin calendar as history | 0 |

How each kind of plan change lands:

- **Moved, approved in Notion:** the replan writes a new row and marks the old one `moved`.
  `plan_store.carry_notion_link` already carries the Notion page to the new row. **It carries the
  three Garmin fields too**, in the same statement. The diff then sees one row with a new date and
  reschedules: 2 calls, the same template, no duplicate on the watch. Without the carry it would
  unschedule and delete, then upload and schedule: 4 calls and a new template.
- **Replanned so a slot gets a different workout:** the hash changes, so `update_workout`.
- **Dropped by a replan, or set to Skipped in Notion:** the row's status changes, so unschedule
  and delete.
- **Rows that `revive_planned` brings back:** they carry no ids, so they're treated as new.
- **A session that moves out of the window** (e.g. to day 9): unschedule and delete. It's pushed
  again when it comes within 7 days.

**Idempotency:**

- Each Garmin call is followed at once by its own DB write and commit for that row, so a crash
  leaves state that matches Garmin up to the last call made. Re-running continues from there
  (the "workout id but no schedule id" row above).
- A 404 on `update_workout`, `reschedule` or `unschedule` means you deleted it in Garmin Connect.
  The ids are cleared and the row is treated as new (re-upload) or as done (removal).
- Every uploaded workout's description ends with `[tri:<short_id>]`. If an upload succeeds and the
  process dies before the id is stored, the template is an orphan in Garmin's library, but it isn't
  scheduled, so the watch doesn't show it. A later `tri garmin orphans` could list those by the
  marker. That's not in this step.
- Running sync twice in a row: the second run makes **0 Garmin calls** in this stage.

**Garmin calls a normal sync adds:**

| Sync | Added calls |
| --- | --- |
| Nothing changed | 0 |
| Typical daily sync: one new day enters the window, usually 0–2 runs or swims | 0–4 |
| First run, or after a week with no syncs: about 5 run/swim sessions in 7 days (W49 had 2 runs and 3 swims) | about 10 |
| An approved move | 2 |
| Threshold change in `athlete.yaml` | 1 per pushed session, about 5 |

These sit on top of ingest, which is a few dozen calls. No login is added (B3).

### B3. Login, and failing without retrying

- **One client per sync.** Today ingest builds three clients. The plan makes `stage_ingest` create
  one with `get_client()`, pass it to the three ingest functions (they already take one, or gain an
  optional `client=` argument), and keep it on the `SyncReport` for the watch stage. No second login.
- **Failed login:** `stage_ingest` already raises `SyncAborted` on `GarminAuthError`, after one
  notification from the auth layer. Sync stops before the push stage, so **the watch push is never
  reached and never logs in.** Nothing retries.
- **`--skip-ingest` skips the watch push too** ("Garmin is contacted only during sync" and
  `--skip-ingest` promises no Garmin contact). Reported as `SKIPPED — --skip-ingest`.
- **A failure during the push** (401/403 mid-stage, 5xx, timeout): stop the stage at the first
  failed call, record `FAILED: <what>` in the report and `plan_runs`, post one notification, and
  don't retry. The plan is untouched, and every row already pushed keeps its ids, so the next sync
  continues. A 429 also stops the stage. There's no in-stage backoff, because the next sync is the
  retry.
- **Order:** the stage runs last in `stage_push`, after Notion and the calendar, as the spec says.
  Its failure never blocks planning or the other pushes.

### B4. Building the Garmin workouts

- **Name:** the Notion title, e.g. `Tue · Run · VO2 — 6×800m`. Garmin's name length limit and
  Unicode handling aren't documented; the manual test checks both (step G3). Fallback: an ASCII
  copy of the title, truncated.
- **Run steps:**
  - A `duration_sec` interval ends on time. A `distance_m` interval (5 of them, e.g. 800 m) ends
    on distance.
  - `reps > 1` becomes a repeat group. `rest_sec` becomes a recovery step with no target.
  - `warmup` and `cooldown` kinds map to Garmin's warmup and cooldown step types.
  - Pace targets become `PaceTarget(slow, fast)` in m/s, from the same resolver the renderer uses.
  - The library has no run tolerances, so the range needs a rule (Question B2). Proposed default:
    ±0:10/mi for threshold and VO2 work. For easy and recovery, either no target, or a wide band
    (easy − 0:30 to easy + 1:00), so the watch doesn't beep through every easy run.
  - The interval's `note` becomes the step description.
- **Swim steps:**
  - A `distance_m` interval ends on distance, with the stroke mapped (`freestyle` → free,
    `choice` → any stroke, `kick` → drill/kick, and `kickboard` as equipment if Garmin accepts it).
  - `rest_sec` becomes a rest step, timed (fixed rest).
  - Repeats become repeat groups.
  - Pool length: see Question B1. Distances are in metres and `athlete.yaml` says a 25 yd pool.
- **Run brick legs** (`brick_run` in a bike workout): not pushed in this step (Question B4).

### B5. What the watch shows for swim intervals with no target

That's 174 of 203 intervals. They're pushed with `no.target`. On a pool-swim workout the
Forerunner 945 shows:

- the step's distance (e.g. "200 m") with distance and lengths counting down;
- the stroke, if one was set;
- the rest step's countdown.

There is no pace prompt and no alert. The library note ("Long and smooth", "Mix strokes — back,
breast, free") goes into the step description. **Whether the 945 shows step descriptions during a
swim is unverified**, and the manual test checks it (step G5). If it doesn't, the note only appears
in Garmin Connect on the phone.

For the 29 CSS intervals there are two options, and the test decides:

1. **Secondary target `swim.css.offset`** (`{css_pace} - 3` → offset −3 s). The watch computes the
   pace from the CSS stored in Garmin Connect. That CSS must be set to 1:50/100 m (athlete.yaml
   says 110 s). The open question is whether the 945's firmware supports CSS targets at all; newer
   watches do. G5 checks.
2. **Fallback:** no target, with the pace written into the step description ("@ 1:47/100 m").
   That always works, but the watch only shows it if it shows descriptions.

Filling in the 174 missing targets is a library change, and stays with step 6.

### B6. Where a threshold scaling factor would go later (not built)

The thresholds are dated May 2026 (CSS 2026-05-25, FTP 2026-05-30, run 2026-05-25).

- **One hook for numbers we compute:** every threshold enters through
  `renderer._resolve_target_value`. Both the Garmin builder and the Zwift exporter call it (or a
  small `thresholds_from(config)` it's split into) rather than reading `athlete.yaml` themselves.
  A future `threshold_scale` (per sport, e.g. 0.95 for bike, or derived from return-mode stage)
  then applies in one place, and the Notion text, calendar, Markdown, Garmin and Zwift all agree.
- **Two targets that aren't computed by us:**
  - **Zwift:** a `.zwo` stores fractions of Zwift's FTP. Scaling there means either changing FTP
    in Zwift (one number, no re-export) or multiplying the fractions at export. Pick one when the
    scale is built.
  - **Garmin swim CSS offset** (if B5 option 1 is used): relative to Garmin's stored CSS, so it
    would scale by changing CSS in Garmin Connect.
- The `garmin_pushed` hash covers resolved values, so changing a threshold or scale re-pushes the
  window automatically with `update_workout` (1 call per session).

---

## Tests (automated)

No network, no live Garmin or Zwift. Fakes like those in the Notion tests.

**Part A**, `tests/test_zwift_export.py`:
- Every bike workout exports, parses back as XML, and has root `workout_file` and the sample's
  child order.
- Power is `{ftp}` free: changing `ftp_w` doesn't change the output.
- Each mapping row in A2 has a test: `SteadyState`, `IntervalsT`, unrolled zero-rest reps,
  `FreeRide`, dropped brick steps with the brick line in the description, and textevent escaping
  (`'`, `&`, `<`).
- Durations sum to the library's step totals.
- Every file is under 32 KB.
- Output is deterministic: a second export rewrites nothing.
- Install, against a temp "Zwift folder": copies new and changed files, leaves unchanged ones
  alone, never deletes, never touches `workouts.files` (byte-identical after), and reports orphans.

**Part B**, `tests/test_garmin_push.py` with a fake client that records calls:
- First push: upload + schedule for each run/swim in the 7-day window. Nothing for bike, strength,
  rest, past days or day 8.
- Second run: 0 calls.
- Each row of the B2 table: hash change → 1 `update_workout`; date change → `reschedule`; skipped,
  moved or retired → unschedule + delete and ids cleared; schedule-id-missing → schedule only;
  404 → re-upload.
- An approved move via the existing proposal path (`test_notion_replan_stage`-style, real
  transaction) carries the Garmin ids and results in exactly one reschedule.
- A failure on the 3rd call: the stage reports FAILED, no 4th call, one notification, the first two
  rows keep their ids, and the next run continues.
- `GarminAuthError` at ingest: no call at all in the push stage (fake client asserts untouched).
- `--skip-ingest`: stage SKIPPED, no client created.
- One `get_client` per sync (patched, counts calls).
- Builder: pace range math (m/s, slow = lower), distance vs time end conditions, repeat groups,
  stroke mapping, CSS offset sign, and the `[tri:<short_id>]` marker.
- Migration 009 applies twice cleanly (DB-backed).

---

## Manual test procedure (for you)

### Zwift

- **Z0.** Run T1–T5 above with the probe file. Report the outcomes before Part A is built.
- **Z1.** After Part A: run `tri zwift install` (or the Shortcut). Allow the Documents prompt once.
  It should print `N new` and list the files.
- **Z2.** Launch Zwift on the Mac. Workouts → Custom Workouts. Check that:
  - the titles match Question A1's answer;
  - "Sweet spot — 3×10 min" shows 15 min at 60%, three 10 min blocks at 90% with 5 min at 50%,
    and 5 min at 50%;
  - the watts equal 220 × fraction.
- **Z3.** Open Zwift on the iPad. The same workouts appear. Ride the first 2 min of one to see a
  textevent message.
- **Z4.** Run install again. It should print `0 new, 0 changed`.

### Garmin and the Forerunner 945

- **G1.** `tri sync` from a terminal (or tick Sync requested). The report has a `garmin push` line,
  e.g. `4 uploaded, 4 scheduled`.
- **G2.** Garmin Connect app → Calendar: each run and swim from the next 7 days is on its date,
  titled like the Notion row.
- **G3.** Check one title with `—` and `×` renders, and isn't cut off.
- **G4.** Sync the watch (Connect app → device sync). On the 945: Training → Training Calendar →
  today or tomorrow. Open a run: the steps, the repeat count and the pace range are there. Start it,
  check the pace alert fires outside the range, and discard.
- **G5.** Open a swim on the 945 (needs pool swim, set to the right pool length):
  - Does the 200 m step show its distance and stroke?
  - Does the step note show at all?
  - For a CSS interval, does a pace target appear (CSS offset support)?
  - Report what you see; it decides B5.
- **G6.** **Move:** in Notion, change a future run's Date by one day, sync, tick Approve replan,
  sync again. In Garmin Connect the same workout is on the new date and not on the old one, and the
  watch matches after its next sync.
- **G7.** **Skip:** set a future swim to Skipped in Notion and sync. It's gone from the Garmin
  calendar, and from Workouts too (the template is deleted).
- **G8.** **Idempotency:** sync twice in a row. The second report says `garmin push: nothing to do`.
- **G9.** **Failure:** with the Mac offline, run `tri sync`. Ingest fails, there's one
  notification, and the push isn't attempted. The report and `plan_runs` show it.

---

## Questions for you

**Part A**

- **A1. Zwift title.** You asked for the title to equal the Notion session title. That title
  includes the day and sport (`Tue · Bike · Sweet spot — 3×10 min`), but a `.zwo` is one per
  library workout and isn't tied to a day. Which do you want?
  - (a) **Per workout:** title = the workout name, the part of the Notion title after
    `Tue · Bike · `. You'd match the Notion row by name. Files change only with the library; this
    is what the spec describes.
  - (b) **Per session:** one file per planned bike session in the next 7 days, titled exactly
    like Notion. Every week adds new files and old ones need removing, and T5 decides whether
    removal works.
- **A2. Delivery.** `tri zwift install` in Terminal, a "Tri Zwift" Shortcut, or both?
- **A3. Zwift's FTP.** What FTP is Zwift set to? It has to be 220 to match `athlete.yaml`. Your
  builder files hold fractions like 1.0556 for a sweet-spot interval, which suggests a different
  setting when they were made.
- **A4. If T4 fails** (Zwift ignores an overwritten file): write changed content under a new file
  name (`tri_<id>_v2.zwo`) and list the old one for you to delete?
- **A5. Rest and ramps.** `OffPower` 0.50 between intervals, and plain `SteadyState` for warmups
  and cooldowns as the library says, or Zwift's ramping `Warmup` / `Cooldown`?
- **A6. The ramp test.** Export the three FTP tests at all? And may I fix `test_ftp_ramp`'s
  `ftp_pct: "100"` to `power_watts`? It's a targeted library edit.

**Part B**

- **B1. Pool length.** `athlete.yaml` says `rec_center_25yd`, marked as a placeholder, and the
  library is in metres. Is the pool 25 yd or 25 m? With 25 yd, a "200 m" step can't be whole
  lengths. Options: push in yards and convert (200 m → 225 yd = 9 lengths), or keep metres and
  let the watch round. The answer goes in `athlete.yaml`, which you edit.
- **B2. Run pace ranges.** ±0:10/mi on quality work? And for easy runs: no target, or a wide band
  (−0:30 / +1:00)?
- **B3. Migration 009** (`garmin_pushed JSONB`), or no migration and one `get_workout_by_id` per
  pushed session per sync to detect changes?
- **B4. Brick runs.** Skip the run leg of bike bricks and the race sim for now, or push the run
  leg as its own run workout on the same day?
- **B5. Sunday timing.** The Sunday job runs sync, then plan-next-week. At sync time next week's
  plan doesn't exist yet, so Monday's and Tuesday's runs reach the watch only at the next sync, and
  the poll only syncs when the box is ticked. Options:
  - (a) Accept it, and tick Sync on Monday morning.
  - (b) Add a third step to the Sunday job, a push-only sync (`tri sync --no-ingest-push-only` or
    similar). It's still a sync, so the rule holds, but it adds one Garmin login on Sundays.
  - (c) Swap the order to plan, then sync. Settled decision 2026-11-28 says sync first so the plan
    uses fresh data, so I'm not proposing it. Listed for completeness.
- **B6. Template cleanup.** Delete the Garmin template when unscheduling (keeps your Garmin
  Workouts list clean), or keep the templates?

---

## Decisions and probe results (2026-12-06)

**Probe tests** (run by the owner with `zwift-probe.zwo`):

| Test | Result |
| --- | --- |
| T1 | **Pass.** The copied file is listed in Zwift on the Mac |
| T2 | **Pass.** Zwift adds its own `workouts.files` entry. We never write the index |
| T3 | **Pass.** The file reaches the iPad |
| T4 | **Fail as a delivery route.** An in-place edit shows on the Mac, but the index entry's `time` and `checksum` didn't change and the iPad kept the old version. Overwrites don't propagate |
| T5 | **Pass.** Deleting the file removes it on the Mac and the iPad, and Zwift adds a `<hash>` under `<deleted_files>` |

Consequence: a changed workout ships under a **new file name**, and the old file is deleted.
Because Zwift remembers deleted files, a file name is **never reused**.

**Part A:**

- **A1:** One file per library workout. Title = the workout name.
- **A2:** Both `tri zwift install` and a Shortcut, running the same script.
- **A3:** Zwift's FTP is set to 220. `athlete.yaml` stays at 220.
- **A4:** Changed content gets a new file name.
- **A5:** Flat `SteadyState` warmups and cooldowns, and `OffPower` 0.50, as the library says.
- **A6:** Export the FTP tests. Fix `test_ftp_ramp`'s bare `"100"` as a targeted library edit.

**Part B (for later):**

- **B1:** The pool is 25 yd. Metre distances are converted to yards, rounded to whole 25 yd lengths.
- **B2:** ±0:10/mi on threshold and VO2 work. No target on easy and recovery runs.
- **B3:** Migration 009 (`garmin_pushed JSONB`).
- **B4:** Skip brick run legs.
- **B5:** Add a push step after planning in the Sunday job.
- **B6:** Delete the Garmin template when unscheduling.

---

## Part A summary (2026-12-06)

_On `phase-4-step-4`. Not committed or pushed. `pyproject.toml`, `config/athlete.yaml` and
`docker-compose.yml` were not touched. Nothing was written to the real Zwift folder: the
smoke-test export went to a scratch directory, and `data/zwift/` doesn't exist yet._

### Files

| File | Change |
| --- | --- |
| `src/tri/zwift/__init__.py` | **New.** Package docstring |
| `src/tri/zwift/export.py` | **New.** `workout_to_zwo` (the A2 mapping), `export_library` (versioned files and `manifest.json`), `zwo_duration_sec` |
| `src/tri/zwift/install.py` | **New.** `running_zwift_processes`, `install`, `InstallReport`, `open_zwift` |
| `src/tri/commands/zwift.py` | **New.** `tri zwift export`, `tri zwift install [--no-open]` |
| `src/tri/cli.py` | Registers `zwift` |
| `src/tri/settings.py` | `zwift_workouts_dir`, default `~/Documents/Zwift/Workouts/4808992`, env `ZWIFT_WORKOUTS_DIR`. The only place the Zwift id appears in code |
| `scripts/zwift-install.sh` | **New**, executable. The Shortcut's entry point: runs `tri zwift install "$@"`, logs to `data/logs/zwift-install.log` (trimmed like the others), and posts the last output line as a notification |
| `library/tests/test_ftp_ramp.yaml` | Warmup target `ftp_pct "100"` → `power_watts "100"` (A6). Exports as `Power="0.45"` (100/220) |
| `.gitignore` | `data/zwift/` |
| `.env.example` | Commented `ZWIFT_WORKOUTS_DIR` line |
| `notes/SYNC-SETUP.md` | New section: Zwift workouts, the Documents permission, the Tri Zwift Shortcut recipe |
| `tests/test_zwift_export.py` | **New.** 77 tests |
| `tests/test_zwift_install.py` | **New.** 17 tests |
| `tests/test_launch_scripts.py` | `zwift-install.sh` added to the syntax check, plus 3 wrapper tests |

### How it behaves

- **Versions.** `manifest.json` maps workout id → `{version, hash, file}`. The hash is SHA-256 of
  the `.zwo` text. N goes up only when the hash changes, and only ever goes up: content that
  reverts still gets a new N. Entries for workouts removed from the library are kept, so a
  restored workout continues its numbering. If the manifest is lost, export starts above the
  highest `tri_<id>_v<N>.zwo` in `data/zwift/` or the Zwift folder. A version that was deleted
  from both places could then be reused, which is why SYNC-SETUP says not to delete the manifest.
- **`data/zwift/`** holds only current versions. Older version files there are removed; they're
  repo-side copies.
- **How the Zwift check works.** It runs `ps -axo comm=`, which lists executable paths with no
  arguments, and matches the basename against `ZwiftAppSilicon`, `ZwiftApp` and
  `ZwiftLauncher-OSX`. I identified the names on this Mac:
  - `ZwiftAppSilicon` was running from `~/Library/Application Support/Zwift/`, next to
    `ZwiftApp` (the Intel build).
  - `ZwiftLauncher-OSX` is the `CFBundleExecutable` of `/Applications/Zwift.app`.
  - `ZwiftMacCrashHandler` runs alongside the game and is ignored.

  Not `pgrep -x`: `ZwiftLauncher-OSX` is 17 characters, longer than the 16-character process
  name `pgrep` matches against.
- **Install order.** The Zwift check comes first, then export, then copies (each via a temporary
  `.<name>.partial` and a rename), then deletes. An interrupted run never leaves a workout missing.
- **Counts.** "replaced" = a new version copied for a workout that had an older `tri_` file in the
  folder, which is then deleted. "removed" = a `tri_` file whose workout has no current version.
- **Refusals** (exit 1, message on stderr, Zwift not opened):
  - Zwift is running.
  - The folder doesn't exist (names `ZWIFT_WORKOUTS_DIR`).
  - macOS denied access (names the Privacy & Security setting).
  - A file in the folder has the current version's name but different content. It's left alone
    for you to delete, since an overwrite wouldn't reach the iPad.
- **Deleted only:** `^tri_[a-z0-9_]+_v\d+\.zwo$`. `workouts.files`, `New_Workout*.zwo`,
  `tri_notes.txt` and `tri_bike_x.zwo` are pinned as untouched in the tests.

### Tests

`pytest tests/ -q` with Postgres up: **813 passed** (715 before, 98 new). The first run of the
wrapper tests caught a zsh bug: single-line output was indexed by character, so the notification
said "t". Fixed before the final run.

### Export check

All 28 bike workouts export. The largest file is 2,079 bytes. `test_ftp_ramp` is the only workout
whose output depends on `ftp_w`.

`tri_bike_sweet_spot_3x10_v1.zwo`:

```xml
<workout_file>
    <author>tri-coach</author>
    <name>Sweet spot — 3×10 min</name>
    <description>Build sustainable power just below threshold. Sweet spot is 88-94% FTP. Lower stress than threshold, higher than Z2.
• Sweet spot is the most efficient FTP-building zone.
• Cadence 90+. If you're grinding at 70rpm, gear down.
tri-coach · bike_sweet_spot_3x10</description>
    <sportType>bike</sportType>
    <tags>
        <tag name="TriCoach"/>
    </tags>
    <workout>
        <SteadyState Duration="900" Power="0.60" pace="0">
            <textevent timeoffset="0" message="Easy ramp"/>
        </SteadyState>
        <IntervalsT Repeat="3" OnDuration="600" OffDuration="300" OnPower="0.90" OffPower="0.50" pace="0">
            <textevent timeoffset="0" message="Hold 88-92% FTP. Cadence 90+. 5 min easy between."/>
        </IntervalsT>
        <SteadyState Duration="300" Power="0.50" pace="0">
            <textevent timeoffset="0" message="Easy"/>
        </SteadyState>
    </workout>
</workout_file>
```

### Manual test steps for you

1. **Quit Zwift** on the Mac (it was running while I worked).
2. `tri zwift install --no-open` in Terminal. If macOS asks for Documents access for Terminal,
   allow it. Expect `28 new, 0 replaced, 0 removed, 0 unchanged`.
3. `ls ~/Documents/Zwift/Workouts/4808992/`: 28 `tri_*_v1.zwo` files, plus your 4 builder
   workouts and `workouts.files`, untouched.
4. **Refusal:** open Zwift, run `tri zwift install` again. Expect `Zwift is running
   (ZwiftAppSilicon)…` and exit 1, with nothing copied. Quit Zwift.
5. `tri zwift install` (no flag). Expect `0 new, 0 replaced, 0 removed, 28 unchanged`, then Zwift
   opens. In Workouts → Custom Workouts:
   - The 28 titles match the library names, with `—` and `×` intact.
   - "Sweet spot — 3×10 min" shows 15 min at 132 W, 3 × (10 min at 198 W / 5 min at 110 W), and
     5 min at 110 W.
6. Quit Zwift and diff `workouts.files` against your earlier copy: 28 new entries written by Zwift.
7. Open Zwift on the iPad (relaunch if it was open): the same 28 appear. Start "Sweet spot —
   3×10 min" and check the "Easy ramp" message shows at the start, then end the ride.
8. **Version bump:** in `library/bike/bike_sweet_spot_3x10.yaml`, change `{ftp} * 0.90` to
   `{ftp} * 0.91`, quit Zwift, and run `tri zwift install`. Expect `0 new, 1 replaced, 0 removed,
   27 unchanged`, and `tri_bike_sweet_spot_3x10_v2.zwo` in place of `_v1`. On the iPad, after a
   Mac launch, the workout shows 200 W. **Revert the library edit**, then install again. Expect
   `_v3` (a name is never reused).
9. **Shortcut:** build Tri Zwift from the SYNC-SETUP recipe, quit Zwift, and run it from the menu
   bar. Allow the Documents prompt for Shortcuts. Expect a "Tri Zwift" notification with the
   summary, then Zwift opens.
10. Check Zwift's FTP is still 220, or the watts in step 5 won't match.

### Not done

- `PROJECT-STATE.md` doesn't mention Part A yet. It gets updated once the steps above pass.
- The real Documents permission prompt for Terminal and Shortcuts couldn't be tested here.
- While identifying the Zwift process names, a `pgrep -lf` printed the running game's command
  line, which includes Zwift login tokens, into the session output. They weren't written to any
  file. Install's own check reads executable names only.
