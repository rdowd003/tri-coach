# Phase 4 spec

_Written 2026-11-28. Read `PROJECT-STATE.md` first._

## Goal

Phase 4 removes the terminal from daily use. After it ships, a normal week needs no commands, no pasted tags, and no hand translation of workouts into Zwift or the watch.

The owner interacts in three places already on the phone. Notion shows the week and takes feedback, the Garmin watch and Zwift hold the workouts, and a chat with Claude handles questions and changes. The rule-based planner stays as the engine underneath.

## Where the friction comes from

| Manual step today | Where it lives in the code | Phase 4 fix |
| --- | --- | --- |
| Run `tri ingest`, `match`, `metrics`, `analytics` and `plan-next-week` by hand | Separate commands in `src/tri/commands/`, nothing scheduled | One `tri sync` command (step 2) |
| Paste an `[id:p...]` tag into each Garmin activity | `_find_matching_activity` in `planner/plan_store.py` only matches tagged activities | Match by date and sport, tags become an optional override (step 2) |
| Open a terminal to replan when the week changes | `tri replan` flags | Change the row in Notion, sync replans (step 3) |
| Rebuild each bike workout in Zwift | Renderer outputs Markdown and calendar text only | Export the bike library as `.zwo` files (step 4) |
| Hold run and swim targets in your head | No push to the watch exists | Upload and schedule structured workouts on Garmin (step 4) |

Strength sessions already match without a tag in `_find_strength_activity`, which is the precedent for tagless matching.

## Architecture

Everything runs on the owner's Mac, and the Mac only makes outbound API calls. Nothing is hosted and no port is opened.

| Component | Role | Direction |
| --- | --- | --- |
| Postgres in Docker | Source of truth for activities, metrics and the plan | Local |
| `tri sync` | Runs the whole loop | Local |
| Garmin Connect | Activities and wellness in, structured workouts out | Read and write |
| Notion Sessions database | The week, plus status, feel, RPE, notes and date changes | Read and write |
| Zwift workouts folder | Bike library as `.zwo` files | Write |
| Google Calendar | Glance view and `[free]` / `[blocked]` days, unchanged | Read and write |
| Claude chat | Questions, feedback, change requests | Through Notion |

## Build order

Effort figures are rough estimates in working days.

| Step | What gets built | Effort | Done when |
| --- | --- | --- | --- |
| 1. Housekeeping | Pace unit fix, notebook tests, `PROJECT-STATE.md`, 2027 race in `athlete.yaml` | 0.5 | `pytest` is green on a fresh clone and a tempo run renders as about 6:49/mi |
| 2. Sync command | `tri sync`, manual triggers, tagless matching, non-interactive auth, failure alerts | 1.5 to 2.5 | A week passes with zero terminal commands and every swim, bike and run matched |
| 3. Notion surface | Sessions database, two-way sync, replan on date or status change, migration 008 | 2 to 3 | Moving a row on the phone changes the plan after the next sync |
| 4. Workout delivery | `.zwo` export for the 25 bike workouts, Garmin upload and scheduling for run and swim | 2 to 3 | Tomorrow's run is on the watch and every bike workout exists in Zwift under the same title |
| 5. Agent | Claude instructions and a small tool layer over the planner | 1 | "Swim felt rough, cut tomorrow down" results in a changed row in Notion |
| 6. Library and dashboard | New swim and bike workouts, run pacing guardrails, local Streamlit charts | 2 | Gaps below are filled and the fitness trend opens in a browser |

Steps 1 to 3 are done. Day intent (Phase 3 step 4) becomes the date change in Notion, and watch push (Phase 3 step 7) is half of step 4 here. `decide_open_day` stays deferred.

## Step 2. Sync command

`tri sync` chains the existing commands. It starts on request only, and Garmin is contacted only during a run.

Triggers.

- A Sync button in Notion sets a "Sync requested" flag. A launchd job checks Notion for that flag at 09:00, 13:00 and 19:30 and makes no Garmin calls.
- A Shortcut in the Mac menu bar runs `tri sync` immediately.
- One scheduled run on Sunday at 6 p.m. plans the next week.
- A once-daily automatic run is a later option and is off by default.

Each run does the following in order.

1. Ingest Garmin activities and the daily wellness summary since the last successful ingest (3 to 30 days, see step 3). No intraday heart rate.
2. Pull Notion rows edited since the last run, and store feedback and requested changes.
3. Reconcile plan status against activities, by tag first and then by date and sport.
4. Rebuild metrics and analytics only if step 1 brought in something new.
5. Replan the remaining days if a session was skipped, missed or moved.
6. Push the current plan to Notion, Google Calendar and the Garmin calendar.
7. Write a row to `planning.plan_runs`.

**Tagless matching.** A planned swim, bike or run is completed by an unclaimed activity of the same sport on the same date. Tags still win when present, `[custom]` still never completes a slot, and a brick needs both a bike and a run that day. The varied flag moves from the `pv` tag to the Done (varied) status in Notion.

**Running unattended.** `garmin_client.get_client` calls `input()` for an MFA code, and Google auth can open a browser. Under launchd both must fail fast, post a macOS notification, and leave the plan untouched. `calendar.auth.get_credentials` already takes `allow_interactive`.

**No-race mode.** `plan_week.py` and `replan.py` exit with an error when no A-race date is set, and `periodizer.plan_week` clamps a past date to zero weeks out, which `phase_for_weeks_out` maps to `race_week`. With no race or a past race, the planner should plan base-phase weeks instead. Until this is built, a placeholder date more than 7 weeks out has the same effect.

**Limits.** The Notion API allows roughly three requests per second and a week is 10 to 14 rows. Docker Desktop needs to start at login so Postgres is up.

## Step 3. Notion surface (done 2026-12-05)

Built in five parts. Detail, test notes and incidents are in `docs/step3-notes.md`; setup is in `notes/SYNC-SETUP.md`.

Notion gets **this week and next week only**, computed from the run's `as_of`. Past weeks are never pushed. Access uses an internal integration token in `.env` (`NOTION_TOKEN`, `NOTION_SESSIONS_DB_ID`, `NOTION_WEEKS_DB_ID`, optional data source ids), with both databases shared to the integration. The client is stdlib `urllib` on API version `2026-03-11`, throttled to about 3 requests a second with retries on 429 and 5xx.

**Sessions database.** One row per planned session, mirroring `planning.planned_sessions`. The page body holds the workout breakdown, written on create only.

| Property | Type | Who writes it | Maps to |
| --- | --- | --- | --- |
| Session | Title | Sync | Day, sport and workout name, for example "Tue · Bike · Sweet spot 3×10" |
| Date | Date | Sync, then owner | `day_date`. Changing it requests a move |
| Sport | Select | Sync | `sport` |
| Status | Select | Sync, then owner | `status` plus `varied`. Planned, Done, Done (varied), Skipped, Moved |
| Duration (min) | Number | Sync | Library `duration_min` |
| Target TSS | Number | Sync | `target_tss` |
| RPE | Number, 1 to 10 | Owner | `planning.session_feedback` |
| Feel | Select, Very weak to Very strong | Owner | `planning.session_feedback`, mapped to Garmin's bad / flat / ok / good / great |
| Notes | Text | Owner | `planning.session_feedback` |
| Actual | Text | Sync | One line from the matched activity |
| Week | Text | Sync | `plan_id` |
| Session ID | Text | Sync | `short_id` |
| Proposed change | Text | Sync | This row's part of a pending replan proposal |

**Weeks database.** One row per ISO week, titled like `2026-W49 · Nov 30 – Dec 6`. Sync writes Dates, Phase, Planned TSS, Completed TSS, CTL, ATL, TSB, Summary, `Last sync` and `Sync result`. The owner has three controls that sync only reads: `Sync requested`, `Approve replan`, and `Replan` (None, Awaiting approval, Applied, Discarded).

**Migration 008** (additive only) adds `notion_page_id`, `notion_synced_at`, `notion_pushed`, `garmin_workout_id` and `garmin_schedule_id` to `planning.planned_sessions`, and creates `planning.session_feedback`, `planning.plan_weeks` and `planning.replan_proposals`. A partial unique index allows one awaiting proposal per week.

**Push and pull.** Postgres owns the plan. Notion owns Date, Status, RPE, Feel and Notes. `notion_pushed` stores the values sync last wrote, so a pulled value that differs is an owner edit. A row with no snapshot yields no Date or Status edit. Pulled Status goes to `planned_sessions.status` without inventing a matched activity. RPE, Feel and Notes are upserted into `session_feedback`. A Date change is reported and acknowledged, not applied: while it's pending, the push stops writing Date so it can't undo the edit.

**Refused transition.** A past session set back to Planned is refused, with a message in the sync report. Reconcile governs past days from activity evidence and would undo it in the same run. Done and Skipped still apply to past sessions, and a future session can return to Planned. Tested live on 2026-12-05 (run #164).

**Replan proposals.** A skipped session or a pending move triggers a replan, but sync only proposes it. The proposal is stored in `planning.replan_proposals`, each affected row's `Proposed change` gets its part, and the Weeks row reads `Replan` = Awaiting approval, with added sessions named in `Sync result`. On a later sync:

| Owner action or state | Result |
| --- | --- |
| `Approve replan` ticked, plan unchanged since the proposal | Applied. The plan is saved, Notion pages carry to their new rows with feedback intact, `Replan` = Applied, box and `Proposed change` cleared |
| `Replan` set to Discarded | Discarded. Texts cleared and moved dates reset in Notion |
| Plan changed underneath, or a changed day is now past | Discarded, with the reason |
| Nothing | Left awaiting |

The same triggers are not proposed again after a discard, or after an apply while the plan still matches what it produced. A move request never ends with the date left changed: every path that ends without a proposal reverts the Notion date and says why. Proposals are keyed on day, slot and sport, and a move locks every other live session so unrelated workouts don't change. Leftover Moved pages that no row points to are trashed. Replans only touch today and later. Automatic replans are a later config switch.

**The Sync button.** The `com.tricoach.notion-poll` launchd job runs `tri notion poll` at 09:00, 13:00 and 19:30, and once on load. An idle tick is one Notion read of this week's and next week's rows. A tick on either clears the box first (`Sync result` = `running…`), runs `scripts/sync.sh` once, and writes the outcome to `Sync result` and `Last sync`. A failed sync still clears the box. Notion unreachable is silent; a refused token or database notifies at most once a day.

**Sync lock.** `tri sync` and `tri plan-next-week` take an exclusive `flock` on `data/locks/sync.lock`. A second `tri sync` exits 75 without notifying, the poll skips its tick and leaves the box ticked, and `plan-next-week` waits up to 10 minutes.

**Ingest window.** `tri sync` ingests from the day of the last successful sync ingest, clamped to 3 to 30 days, or 30 days with none on record. `--days N` overrides it. Skipped and failed runs don't count.

## Step 4. Workout delivery

**Zwift.** `tri export zwo` writes one `.zwo` file per bike workout into the Zwift workouts folder. All 74 power targets in `library/bike/` use the `ftp_pct` type and `.zwo` expresses power as a fraction of FTP, so the mapping is mechanical. The export runs again only when a library file changes.

The Zwift workout title equals the Notion session title, and the FTP in Zwift has to equal `ftp_w` in `athlete.yaml`. Confirm the Mac folder path and the element names against a file saved from Zwift's own workout builder before writing the exporter. Zwift documents that imported files reach other devices after a restart, with files over 64 KB staying on the importing computer. The owner rides on an iPad, so after each export Zwift has to be opened once on the Mac before the iPad shows the workouts.

**Garmin watch.** `garminconnect` includes `upload_running_workout`, `upload_swimming_workout`, `upload_cycling_workout`, `schedule_workout`, `reschedule_workout` and `unschedule_workout` (checked in 0.3.21), with typed models in `garminconnect.workout`. Sync uploads each run and swim for the next 7 days and schedules it on its date.

Run intervals carry a pace range built from the resolved targets. Swim intervals carry distance and rest, plus the CSS target for the 29 intervals that have one.

**Risk.** This Garmin API is unofficial. The watch push runs last in sync, and a failure raises a notification without blocking planning.

## Step 5. Agent

The planner stays the only thing that writes a plan. The first version is Claude with the Notion connector, reading the Sessions database and editing the same five fields the owner can. The next sync applies the change.

| Request | Agent | Planner |
| --- | --- | --- |
| "Log today's run as RPE 6, legs heavy" | Sets RPE and Notes | Stores feedback |
| "Move Saturday's long ride to Sunday" | Changes the Date | Pins the session and rebalances |
| "I'm skipping tomorrow" | Sets Status to Skipped | Replans remaining days |
| "Why is this week so bike heavy?" | Reads the week and explains | Nothing |
| "How is my fitness trending?" | Reads the weekly summary row | Writes CTL, ATL and TSB each sync |

The agent can always reduce load. It cannot add intensity or volume beyond the planner's weekly targets. A later version can wrap the planner functions as a local tool server for immediate replans on the Mac.

## Step 6. Library and dashboard

| Sport | Today | Gap | Add |
| --- | --- | --- | --- |
| Swim | 30 workouts, 10 threshold and 8 endurance | 1 file mentions fins, paddles or a buoy. 13 workouts already use main-set reps of 400 m or more | About 6 sets with fins, paddles and kick work, and a selector preference for long-rep sets |
| Bike | 25 workouts, 2 VO2 and 1 technique | Thin at the hard end, no over-under session | About 6, each exported to Zwift automatically |
| Run | 19 workouts, 35 of 42 intervals with a pace target | 2 threshold and 1 recovery session, easy pace has no upper limit | About 4 workouts, plus a pace range on every easy interval |

The dashboard is a local Streamlit page over the five analytics tables. It shows fitness trend, weekly volume by sport and planned versus completed sessions. Sync also writes one weekly summary row to Notion.

## Decisions

Decided by the owner on 2026-11-28.

- Replans wait for approval in Notion. Automatic replans come later, once proposals have looked right for a few weeks.
- Sync is manual to start (Notion button or Mac Shortcut), plus Sunday at 6 p.m.
- There is no 2027 race. The planner needs a no-race mode (see step 2).
- The watch is a Forerunner 945, which follows pool swim workouts sent from Garmin Connect, so swims are pushed.
- Zwift rides happen on an iPad. Zwift is installed on the MacBook Air for importing only.

Still open, with defaults.

- [ ] `[free]` and `[blocked]` days stay in Google Calendar. The alternative is a Days database in Notion.
- [ ] Google Calendar push stays as a glance view.
- [ ] Notion (step 3) before workout delivery (step 4).

## Out of scope

- A hosted web app or hosted database. Streamlit does not run on Vercel.
- Zapier, IFTTT or other automation services.
- An always-on server.
- Machine learning in the planner, TrainingPeaks sync and Apple Health.
