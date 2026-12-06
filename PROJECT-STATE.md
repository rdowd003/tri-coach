# tri-coach project state

_Rebuilt 2026-11-28 from the code at commit `d9d19fd` and the project chat history. The earlier copy of this file was lost before the first commit. Updated 2026-11-28 for Phase 4 step 2 and 2026-12-05 for the step 3 follow-ups._

## Where things stand

Phases 1, 1.5 and 2 are complete. Phase 3 stopped after steps 1, 2, 2.5, 3 and 6. Phase 4 is specified in `notes/PHASE-4-SPEC.md`; steps 1 (housekeeping), 2 (sync command) and 3 (Notion Sessions and Weeks, replan proposals, the Sync button poll) are done. Step 4 (Garmin workout push) is next.

The A-race in `config/athlete.yaml` (USAT Sprint Nationals, 2026-08-08) has passed, and no 2027 race is planned. The planner now handles that directly — an unset or past race plans base-phase weeks on a 4-week rotation. The placeholder-date workaround is no longer needed, and `athlete.yaml` needs no edit.

## What is built

| Area | Status | Where |
| --- | --- | --- |
| Garmin ingest (activities, wellness, weight, .fit files) | Working | `src/tri/ingest/` |
| TSS, CTL / ATL / TSB, weekly summaries | Working | `src/tri/metrics/` |
| Analytics mart, 5 SQL models | Working | `scripts/analytics/`, `src/tri/analytics/` |
| Workout library, 84 YAML files (30 swim, 25 bike, 19 run, 7 tests, 2 club, 1 race sim) | Working | `library/` |
| Periodizer, scheduler, selector, Markdown renderer | Working | `src/tri/planner/`, `src/tri/library/` |
| Plan storage in `planning.planned_sessions` and `planning.plan_runs` | Working | `planner/plan_store.py`, migrations 005 to 007 |
| `tri replan` with `--as-of`, `--missed`, `--free`, `--busy`, `--update-past` | Working | `commands/replan.py` |
| Google Calendar push, auth recovery, past-day freeze | Working | `src/tri/calendar/` |
| Calendar read of `[free]` / `[blocked]` all-day events | Working | `calendar/availability.py` |
| Session tags and plan-to-actual reconcile | Working, tag optional | `planner/ids.py`, `plan_store.reconcile_status` |
| No-race mode (base weeks when the A-race is unset or past) | Working | `planner/periodizer.py` |
| `tri sync` — ingest, reconcile, conditional rebuild, calendar push, `plan_runs` row | Working | `commands/sync.py` |
| Unattended auth: MFA and Google browser flow refused without a terminal | Working | `src/tri/notify.py`, `ingest/garmin_client.py`, `calendar/auth.py` |
| Sunday 18:00 launchd job (sync, plan, weekly DB backup) and the Tri Sync menu-bar Shortcut | Installed and working (2026-12-05) | `scripts/sync.sh`, `scripts/launchd/`, `notes/SYNC-SETUP.md` |
| Notion Sync button: poll of `Sync requested` at 09:00, 13:00 and 19:30, one sync at a time (`data/locks/sync.lock`) | Installed and working (2026-12-05); schedule changed from every 15 minutes the same day, reinstall pending | `commands/notion.py`, `runlock.py`, `scripts/notion-poll.sh`, `scripts/launchd/` |
| Fill-loop sport fallback (a gated sport no longer wastes open days) | Working | `planner/scheduler.py` |
| Return-to-training mode (easy-only sessions, no intensity, hour cuts, self-ending ramp) | Working | `planner/return_mode.py`, `planner/scheduler.py` |

## What is not built

- Day intent on replan (`--day DAY --do SPEC`), specified in chat only. Phase 4 replaces it with a date change in Notion.
- `decide_open_day` policy for free days, deferred until feedback data exists.
- Push of structured workouts to the Garmin watch. Now Phase 4 step 4.
- Any UI, agent, Notion or Zwift integration. All Phase 4.
- `--pin`, `--no-strength`, `tri move`, `tri set-threshold`, the iOS check-in Shortcut. Never started.
- Automatic replan inside sync. Sync proposes a replan in Notion and applies it only once approved there.
- Sync's Garmin workout push. A stub that reports step 4 owns it.

## Baseline facts

- Repo lives at `~/Repositories/tri-coach`. The plists, `sync.sh`, `notion-poll.sh` and the Shortcut all use that path.
- Database `tri_coach`, user `tri`, Postgres 16 in Docker. Migrated through 008.
- Python 3.12, virtualenv in `.venv/`.
- 715 tests collected, all passing with Postgres up (2026-12-05). Database-backed tests skip without Postgres; on a fresh clone the 3 notebook tests skip too.
- `garminconnect` 0.3.x already exposes workout upload and scheduling calls.
- `garminconnect` upgraded from 0.3.3 to 0.3.21 on 2026-12-05, after `tri sync` failed at ingest with "Failed to retrieve social profile". `pyproject.toml` requires `>=0.3.21`.
- `notebooks/`, `data/`, `.env` and the Google token files are gitignored.

## Settled decisions

These were decided in earlier sessions and should not be reopened without a reason.

**Tagging and completion.** The tag in a Garmin activity note is `[id:p<code>]` for done as planned, `[id:pv<code>]` for done but varied, and `[custom]` for an intentional off-plan activity. `[custom]` never completes a planned slot. The code is 7 characters, 6 hashed from plan id, day and sport plus 1 checksum. Legacy `[plan:...]` tags still parse. Reconcile matches an activity to the slot, so deviating from the prescription still counts as done.

**Tagless matching (step 2).** Pasting a tag is now optional. A planned swim, bike or run is completed by an unclaimed *untagged* activity of the same sport on the same date; a brick needs both a bike and a run. A tag still wins when present, and any tagged activity — `[custom]` or a tag naming another slot — is ineligible for tagless matching, so an activity the athlete has already labelled can't be poached. Several same-sport slots on one day take activities earliest-first. An activity is claimed once: claims seed from what the plan already recorded, so re-running reconcile can't double-assign.

**Unattended runs.** `is_interactive()` (tty check, overridable with `TRI_NON_INTERACTIVE=1`) gates every prompt. Without a terminal, a Garmin MFA prompt and the Google browser flow both notify and raise instead of blocking; sync aborts at ingest so the plan is left untouched. The notification is posted by the auth layer, and sync doesn't duplicate it.

**Return-to-training mode.** When the last 28 days hold almost no training, the planner plans for
the body it has. Thresholds live in `planner/return_mode.py` and are compared against the 28-day
averages `fetch_recent_volume_and_tsb` already computes (28-day sum ÷ 4).

| Sport | Return threshold (below → easy sessions only) | Near-zero floor | VO2 unlock |
| --- | --- | --- | --- |
| Swim | 1000 m/wk | 400 m/wk | 1500 m/wk |
| Bike | 50 min/wk | 20 min/wk | 75 min/wk |
| Run | 4 mi/wk | 1.5 mi/wk | 5 mi/wk |

Run's VO2 band is 5 mi/wk, not 6: a normal week's 28-day run average oscillates between about
5.5 and 7 mi, so a 6 mi band made ordinary weeks relabel themselves "stage 3 — VO2 held back for
run". A consequence is that run can clear its return threshold and its VO2 band in consecutive
weeks, so a distinct stage-3 week isn't guaranteed to appear in a ramp; the ordering is what's
asserted (VO2 never arrives before a sport is out of return mode).

Three stages, and the **stage is printed, not a week number** — the planner sees only current
volume, with no stored history to count ramp weeks from.

- **Stage 1** (all three below their floor): no threshold, VO2 or tempo anywhere, hours × 0.6, no bricks.
- **Stage 2** (at least one sport below its return threshold): easy only for those sports, intensity stays for trained ones, hours × 0.8.
- **Stage 3** (all sports back, at least one below its VO2 unlock): tempo and threshold return, VO2 waits one more volume band. This band is what stands in for "the first week back".

**A return week never exceeds `targets.total_hours`.** Every placement path — quality slot, long
session, fill loop, guarantee pass — consults one hard cap: the smallest of the stage's session
cap, the week's unspent minutes (less a 25 min reserve per quota session still owed), and 30 min
for the first run in stage 1. The sport's own unspent minutes are a *preference* that shapes the
ask, not a limit — as a hard limit they deleted the Sunday ride outright. The long session aims
at the hard cap rather than the sport's leftovers, or its tolerance window falls below every Z2
ride and the slot picks whatever scores best.
Stage 1 allows no session over 60 min and stage 2 none over 90; the long ride is shrunk or
dropped accordingly. Stages 1 and 2 only — stage 3 is normal volume and plans like a normal week.
`SelectionCriteria.max_duration_min` is the hard ceiling behind this, because `duration_min` plus
a tolerance is only a preference.

Every sport with a weekly target gets at least one session; swim gets two, which is what moves
its 28-day average fast enough. Run and bike get one. The guarantee pass may create at most one
double day per week, and places nothing that would breach the hour target — a session it drops
for either reason is reported in the CLI output and `plan.rejected_reasons`. Placement is legal
or it doesn't happen: never the rest day, a `[blocked]` day, a day before `as_of`, or the PM slot
of a day whose hard block runs into the evening (Tue/Thu school).

The swim return threshold sits above the library's own lowest swim gate (750 m) so that leaving
return mode can't land in a dead zone where normal selection still fails. On prescribed volume
bike and run exit return mode entering week 3, swim entering week 4, and everything is cleared
for VO2 by week 5. Swim is the late one because the one-double-day rule costs it a second session
in some weeks. `tests/test_return_ramp.py` simulates the ramp under two easy-pace assumptions and
asserts the exit week doesn't move between them; per-sport weeks aren't pinned, since run's
week-3 margin is 4.1 mi against a 4.0 threshold at the slower pace.

**Past sessions can't return to Planned.** A past session set back to `Planned` in Notion is refused with a message in the sync report, because reconcile governs past days from activity evidence and would undo it in the same run. `Done` and `Skipped` apply; a future session can return to `Planned`. Tested live on 2026-12-05 (run #164).

**Availability.** The tri-coach calendar is write-mostly. Planning reads back only all-day `[free]` and `[blocked]` events, and `[blocked]` wins a collision. Timed events and other calendars are ignored.

**Past days.** Calendar push leaves days before today untouched unless `--update-past` is passed.

**Planner.** Rule-based, no machine learning. Replan is a generalization of `build_week` through `as_of`, `locked_sessions` and `available_days`, so there is one scheduler.

**Scope.** TrainingPeaks sync and broad Apple Health ingest were declined. Body weight is logged by CLI.

**Config.** `config/athlete.yaml` stays in the public repo by the owner's choice (2026-11-28). Assistants do not edit `pyproject.toml`, `athlete.yaml` or `docker-compose.yml`.

**Phase 4 choices.** Notion is the interactive surface and nothing is hosted. Sync is manual to start, triggered by a Notion button or a Mac Shortcut, with one scheduled run on Sunday evening. Garmin is contacted only during a sync. Replans wait for the owner's approval in Notion until automatic replans are switched on. The watch is a Forerunner 945 and Zwift runs on an iPad.

**Sync triggers (2026-11-28).** `tri sync` syncs only; it never plans a week. The Sunday 18:00 launchd job runs `tri sync` and then `tri plan-next-week`, in that order, so the plan is built on data just pulled — and plans even if sync failed, rather than leaving Monday with no plan. It then runs `scripts/backup_db.sh weekly`; a failed backup is logged and notified but doesn't change the job's exit code, and old backups are not pruned. The menu-bar Shortcut runs `tri sync` alone, and the Notion poll syncs only; neither backs up. No daily sync.

**The Sync button (step 3 part 5, 2026-12-05).** A second launchd job, `com.tricoach.notion-poll`, runs `tri notion poll` at 09:00, 13:00 and 19:30 daily, and once on load (changed from every 15 minutes on 2026-12-05). An idle tick is one Notion read of the Weeks rows for this week and next, and touches nothing else. A tick on either row runs `scripts/sync.sh` once. The poll clears the box *before* the run (`Sync result` = `running…`) and writes the outcome after, so a Notion outage after the run can't re-trigger Garmin and a tick made during the run survives. A failed sync still clears the box. `tri sync` and `tri plan-next-week` hold an exclusive lock: a second `tri sync` exits 75 without notifying, the poll skips its tick and leaves the box ticked, and plan-next-week waits up to 10 minutes. Notion unreachable is silent; Notion refusing the token or the database notifies at most once a day. `sync.log` and `notion-poll.log` are trimmed to their last 2000 lines past 1 MB.

## Known issues

- Feel, RPE and notes are ingested from Garmin but the planner does not read them.
- `tri match` treats any well-formed tag as matched without checking that the slot exists, and does not know about tagless matching — `tri sync` is the accurate view of completion now.
- The selector still logs `require_threshold_focus=True but no quality workout` at WARNING once per duration-tolerance retry (three times per gated quality slot). Same retry-loop noise as the `no workout for sport=` message that moved to DEBUG; it should follow.
- 174 of 203 swim intervals have no pace target, which limits what a watch push can show for swims.
- Tagless matching pairs same-sport sessions by start time, not by which workout was actually done. Two runs on one day could be attributed to the wrong slots; a tag on either fixes it.
- Only swim workouts carry volume prerequisites; bike and run gate on nothing. So return mode is the only thing keeping intensity off a detrained runner or rider.
- The library's swim VO2 workouts need 4000 m/wk (2000 after the selector's 50% allowance), which outlasts the 1500 m/wk VO2 unlock. Harmless — no quality slot asks for swim VO2, so those weeks get threshold swimming — and pinned by a test in `tests/test_return_ramp.py`.
- A stage-1 week lands a little under its hour target (190 of 198 min for the week of 2026-11-30). The fill loop only ever asks for `endurance`, so a small remaining budget can't be spent on a 20–30 min recovery session. Under target is the safe direction.
- Swim's second easy session is dropped in some return weeks because the fill loop takes the open days before the guarantee pass runs, and only one double day is allowed. It's reported in `plan.rejected_reasons`, never silent, and it delays swim's exit from return mode to week 4.
- `schedule.hard_blocks` is only read by the return-mode guarantee pass. The rest of the scheduler still places sessions by day, not by time of day, so the module docstring's claim that hard blocks are respected is aspirational elsewhere.
- The no-race base rotation is keyed to the ISO week number, so a 53-week ISO year stretches one cycle to five weeks at the year boundary.

## Fixed in Phase 4 step 1

- Run pace targets rendered per-km values with a `/mi` suffix ("4:05 + 0:15/mi"). `{threshold_pace}` now follows the unit of the target, and offsets collapse to one pace ("6:49/mi").
- Three notebook tests failed on a fresh clone because `notebooks/` is gitignored. They now skip when the notebook is absent.

## Built in Phase 4 step 2

- **No-race mode.** `periodizer.plan_week` takes an optional `a_race_date`; unset or past means base phase, with `week_in_phase` from the ISO week instead of counting back from a race. `WeeklyTargets.has_race` renders as `Weeks to A-race: n/a`. `plan-week`/`replan` no longer exit without a race and share one `a_race_date_from(config)` helper.
- **Tagless matching** in `plan_store.reconcile_status`, with the sport read from `derived.activity_sport` (falling back to mapping `activity_type` when it isn't derived yet).
- **`tri sync`**, nine reported stages. Metrics and analytics rebuild only when the ingest window's content hash changed — a hash, not a timestamp, because the activity upsert bumps `updated_at` on every run. Reconcile covers last week's plan as well as this week's, since it only touches days before `as_of`. Every run writes a `planning.plan_runs` row, failures included.
- **`src/tri/notify.py`** — `is_interactive()` and best-effort macOS notifications.
- **Sunday 18:00 launchd plist, the `scripts/sync.sh` wrapper, and `notes/SYNC-SETUP.md`** (install steps plus the pinned-Shortcut recipe). The plist is written but not installed; `launchctl bootstrap` is the owner's step.
- 74 new tests. `tests/test_auth.py::test_dead_token_interactive_reauths_via_browser` now declares a tty, since the browser flow requires one.
