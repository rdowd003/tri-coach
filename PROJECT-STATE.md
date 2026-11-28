# tri-coach project state

_Rebuilt 2026-11-28 from the code at commit `d9d19fd` and the project chat history. The earlier copy of this file was lost before the first commit._

## Where things stand

Phases 1, 1.5 and 2 are complete. Phase 3 stopped after steps 1, 2, 2.5, 3 and 6. Phase 4 is specified in `notes/PHASE-4-SPEC.md` and its step 1 (housekeeping) is the change that added this file.

The A-race in `config/athlete.yaml` (USAT Sprint Nationals, 2026-08-08) has passed, and no 2027 race is planned. A past race date currently makes every week plan as `race_week`, so Phase 4 step 2 adds a no-race mode. A placeholder date more than 7 weeks out is the workaround until then.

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
| Session tags and plan-to-actual reconcile | Working, tag required | `planner/ids.py`, `plan_store.reconcile_status` |

## What is not built

- Day intent on replan (`--day DAY --do SPEC`), specified in chat only. Phase 4 replaces it with a date change in Notion.
- `decide_open_day` policy for free days, deferred until feedback data exists.
- Push of structured workouts to the Garmin watch. Now Phase 4 step 4.
- Any UI, agent, Notion or Zwift integration. All Phase 4.
- `--pin`, `--no-strength`, `tri move`, `tri set-threshold`, the iOS check-in Shortcut. Never started.

## Baseline facts

- Database `tri_coach`, user `tri`, Postgres 16 in Docker. Migrated through 007.
- Python 3.12, virtualenv in `.venv/`.
- 213 tests collected. On a machine without Postgres, 193 pass and 20 skip (17 database tests, 3 notebook tests).
- `garminconnect` 0.3.x already exposes workout upload and scheduling calls.
- `notebooks/`, `data/`, `.env` and the Google token files are gitignored.

## Settled decisions

These were decided in earlier sessions and should not be reopened without a reason.

**Tagging and completion.** The tag in a Garmin activity note is `[id:p<code>]` for done as planned, `[id:pv<code>]` for done but varied, and `[custom]` for an intentional off-plan activity. `[custom]` never completes a planned slot. The code is 7 characters, 6 hashed from plan id, day and sport plus 1 checksum. Legacy `[plan:...]` tags still parse. Reconcile matches an activity to the slot, so deviating from the prescription still counts as done.

**Availability.** The tri-coach calendar is write-mostly. Planning reads back only all-day `[free]` and `[blocked]` events, and `[blocked]` wins a collision. Timed events and other calendars are ignored.

**Past days.** Calendar push leaves days before today untouched unless `--update-past` is passed.

**Planner.** Rule-based, no machine learning. Replan is a generalization of `build_week` through `as_of`, `locked_sessions` and `available_days`, so there is one scheduler.

**Scope.** TrainingPeaks sync and broad Apple Health ingest were declined. Body weight is logged by CLI.

**Config.** `config/athlete.yaml` stays in the public repo by the owner's choice (2026-11-28). Assistants do not edit `pyproject.toml`, `athlete.yaml` or `docker-compose.yml`.

**Phase 4 choices.** Notion is the interactive surface and nothing is hosted. Sync is manual to start, triggered by a Notion button or a Mac Shortcut, with one scheduled run on Sunday evening. Garmin is contacted only during a sync. Replans wait for the owner's approval in Notion until automatic replans are switched on. The watch is a Forerunner 945 and Zwift runs on an iPad.

## Known issues

- Feel, RPE and notes are ingested from Garmin but the planner does not read them.
- `tri match` treats any well-formed tag as matched without checking that the slot exists.
- The swim selector logs a WARNING when a fallback succeeds. It should be DEBUG or INFO.
- 174 of 203 swim intervals have no pace target, which limits what a watch push can show for swims.

## Fixed in this change

- Run pace targets rendered per-km values with a `/mi` suffix ("4:05 + 0:15/mi"). `{threshold_pace}` now follows the unit of the target, and offsets collapse to one pace ("6:49/mi").
- Three notebook tests failed on a fresh clone because `notebooks/` is gitignored. They now skip when the notebook is absent.
