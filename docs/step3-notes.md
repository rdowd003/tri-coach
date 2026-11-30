# Phase 4 step 3 — part 0 and part 1 notes

_Branch `phase-4-step-3-notion`, nothing committed or pushed. 471 tests passed at the time of
writing; 505 after part 2 — see the part 2 section at the end, which supersedes the manual steps
below (migration 008 is now applied and the ids are in `.env`)._

No secret values appear in this file. The Notion token and the Postgres password live only in
`.env`, which is gitignored.

## Part 0 — two small fixes (done)

| File | Change |
| --- | --- |
| `src/tri/planner/return_mode.py` | `VO2_UNLOCK["run"]` 6.0 → 5.0 mi/wk, so an ordinary week stops relabelling itself "stage 3 — VO2 held back for run" |
| `src/tri/library/selector.py` | `no workout for sport=…` moved from WARNING to DEBUG. The fill loop's one INFO line per unfillable sport is kept |
| `tests/test_return_mode.py` | `JUST_BACK` run volume 5.0 → 4.5 (still inside the narrower band); new `test_steady_state_volume_is_not_return_mode` pinning that 5.0–7.1 mi/wk reads as normal |
| `tests/test_return_ramp.py` | `test_intensity_comes_back_in_stages` now asserts ordering instead of "stage 3 appears"; `test_vo2_is_unlocked_by_week_five` no longer pins week 4 to stage 3 |
| `PROJECT-STATE.md` | VO2 table updated, plus three lines left stale by `e80cb07` (see below) |

**Consequence worth knowing:** with a 4–5 mi band, run can clear its return threshold and its VO2
band in consecutive weeks, so a distinct stage-3 week is no longer guaranteed to appear in a ramp.
The tests now assert the invariant that matters — VO2 never arrives before a sport is out of
return mode, and restrictions only ever loosen.

A planning run that emitted nine WARNINGs now emits three, all from a different message
(`require_threshold_focus=True but no quality workout`), which fires once per duration-tolerance
retry. Left alone because only one message was in scope; recorded as a known issue.

### Stale doc lines corrected

`e80cb07` left `PROJECT-STATE.md` describing the pre-budget-fix planner. Fixed while editing the
same section:

- the sport's unspent minutes were listed among the hard caps; they're a preference now
- the ramp claimed swim/bike exit in week 3 and run in week 4; it's bike/run in week 3, swim in week 4
- a known issue said a stage-1 week lands at 130 of 198 min; it's 190 of 198

## Part 1 — migration and Notion client (done; migration applied 2026-11-29)

| File | What it is |
| --- | --- |
| `scripts/migrations/008_notion.sql` | **New.** Applied — see the verification in the part 2 section |
| `src/tri/notion/__init__.py` | **New.** Package exports |
| `src/tri/notion/client.py` | **New.** `NotionClient` over stdlib `urllib`: version header, data-source discovery with caching, ~3 req/s throttle, 429/5xx retry honouring `Retry-After`, injectable transport/clock/sleep |
| `src/tri/notion/schema.py` | **New.** Live property names, select options, and pure mappers for Status / Sport / Feel / Phase, plus property builders and readers |
| `src/tri/settings.py` | `notion_token`, `notion_sessions_db_id`, `notion_weeks_db_id`, optional `notion_*_ds_id`, and a `notion_configured` property |
| `.env.example` | Notion section with placeholders only |
| `tests/test_notion_client.py` | **New.** 36 tests, no network |
| `notes/plans_temp/step-3-notion-plan.md` | **New.** The approved plan for all five parts |

`sessions.py` and `weeks.py` were in the plan under part 1 but moved to part 2: the upsert
behaviour they exist for is what part 2 tests, and they'd have landed here untested.

### API facts, read from the live API rather than assumed

- **Version `2026-03-11`** — the newest in Notion's current docs, verified against both databases.
- From `2025-09-03` on, a database is a container and the **data source** holds the schema and
  rows: `GET /v1/data_sources/{id}`, `POST /v1/data_sources/{id}/query`, and page creation
  parents are `{"type": "data_source_id", …}`.
- Both databases hold exactly one data source and were empty (0 rows), so the first push creates
  everything.
- Two mappings the schemas force: **Feel** (Notion's Very weak…Very strong ↔ Garmin's
  bad/flat/ok/good/great) and **Phase** (no `race_sim` or `recovery` option, so they map to the
  phase underneath and are explained in the week Summary).

### Token handling

The token exists in one place: the `Authorization` header built inside `NotionClient`. `repr`
redacts it, no log line carries headers or request bodies, and `NotionError` carries only
Notion's status, code and message. Tests assert the token appears in no log record, no exception
string, and no `repr`.

## What migration 008 does

**Target:** database `tri_coach` on the `tri-coach-postgres` container (postgres:16.14-alpine),
user `tri`. The same instance the app uses — `.env` points at `localhost:5432`, which is that
container's mapped port. There is only one Postgres in this project.

Additive only. Verified by applying it inside a transaction, inspecting, and rolling back:

| Change | Detail |
| --- | --- |
| 5 columns on `planning.planned_sessions` | `notion_page_id`, `notion_synced_at`, `notion_pushed` (JSONB), `garmin_workout_id`, `garmin_schedule_id` — all nullable, no defaults, so no table rewrite and no row is modified |
| `planning.session_feedback` | RPE / Feel / Notes from Notion. `UNIQUE (session_id, source)` so a re-pull updates instead of piling up |
| `planning.plan_weeks` | One row per plan week: `notion_page_id`, `notion_synced_at`, `approve_replan_last_seen`, `last_pulled_at`. New since the spec, because the Weeks database is |
| `planning.replan_proposals` | A replan awaiting approval: `plan_id`, `as_of`, `proposal` JSONB, `status`, timestamps |
| 4 indexes | `idx_planned_sessions_notion_page`, `idx_session_feedback_session`, `idx_replan_proposals_plan`, `idx_replan_proposals_one_awaiting` |

Nothing is dropped, renamed or retyped; there is no `UPDATE` or `DELETE`. The 69 existing
`planned_sessions` rows are untouched and all read `notion_page_id IS NULL` afterwards. Every
statement uses `IF NOT EXISTS`, so re-running is a no-op.

`notion_pushed` is the spec's conflict rule made checkable: it stores the property values sync
last wrote, so a pulled value that differs is an owner edit rather than our own echo.

**One constraint you're accepting:** `idx_replan_proposals_one_awaiting` is a partial unique
index, so a second awaiting proposal for the same week raises a unique violation instead of
silently queueing. Part 4 resolves the existing proposal first.

## Which ids go in `.env`, and where they come from

| Variable | Value | Source |
| --- | --- | --- |
| `NOTION_TOKEN` | already set — not reproduced here | Your internal integration token. Authenticates as the integration bot `tri-coach`; both databases are shared with it, or the reads below would have 404'd |
| `NOTION_SESSIONS_DB_ID` | `42655d2cf24281aa8e09d6c203cb2ecd` | **From your message.** Verified to resolve to a database titled "Sessions" |
| `NOTION_WEEKS_DB_ID` | `42655d2cf24281cca7bbde33cc2ef2d1` | **From your message.** Verified to resolve to a database titled "Weeks" |
| `NOTION_SESSIONS_DS_ID` (optional) | `42655d2c-f242-81df-a6a8-000b2f4c53a5` | **From the live API**: `GET /v1/databases/{sessions id}` → `data_sources[0].id` |
| `NOTION_WEEKS_DS_ID` (optional) | `42655d2c-f242-81f2-9969-000b2f9448e5` | **From the live API**: same call on the Weeks database |

Database and data source ids are not credentials — useless without the token — but they are
per-workspace, so they're configured rather than hardcoded. The data source ids are optional: the
client discovers them from the database ids, and pinning them saves one API call per sync.

## Manual steps for you

_Items 1 and 2 are done — kept for the record of what was changed and why._

1. ~~**Apply migration 008**~~ **(done)** (nothing in parts 2–4 can be tested until the columns exist):

   ```
   docker compose exec -T postgres psql -U tri -d tri_coach < scripts/migrations/008_notion.sql
   ```

   Use the `<` redirect, not `-f`: psql inside the container can't see host paths.

2. ~~**Add the two database ids to `.env`**~~ **(done — all four ids added)** — it currently holds `NOTION_TOKEN` only, so
   `notion_configured` is False and the Notion stages would skip:

   ```
   NOTION_SESSIONS_DB_ID=42655d2cf24281aa8e09d6c203cb2ecd
   NOTION_WEEKS_DB_ID=42655d2cf24281cca7bbde33cc2ef2d1
   ```

   The two `*_DS_ID` lines above are optional.

3. **Decide about `requests`.** The client uses stdlib `urllib` because `requests` is present
   only as a transitive dependency of `garminconnect` and I don't edit `pyproject.toml`. If you'd
   rather use it, add `requests>=2.32` to the dependencies and say so.

4. Nothing else. No Notion writes have been made — every call so far was a read — and no Garmin
   or Google call was made at any point.

---

# Part 2 — push: the one-week verification run

_Pushed `2026-W49` only, on request, then stopped. 505 tests pass. Nothing committed._

## What is in Notion now

**Sessions database — 10 rows**, one per stored session in `2026-W49`:

| Date | Sport | Status | Min | TSS | Session ID | Title |
| --- | --- | --- | --- | --- | --- | --- |
| 2026-11-30 | Bike | Planned | 45 | 35 | h25pe4q | Mon · Bike · Z2 — 45 min |
| 2026-12-01 | Strength | Planned | — | — | vk7ue9y | Tue · Strength · Upper Body |
| 2026-12-02 | Swim | Planned | 25 | 12 | v3xkayr | Wed · Swim · Short recovery — 1000 |
| 2026-12-02 | Run | Planned | 30 | 25 | xqbekfy | Wed · Run · Easy Z2 — 30 min |
| 2026-12-03 | Strength | Planned | — | — | 56y4k3d | Thu · Strength · Lower Body |
| 2026-12-04 | Rest | Planned | — | — | hjnqnbw | Fri · Rest |
| 2026-12-05 | Run | **Moved** | 25 | 18 | 765842u | Sat · Run · Recovery jog — 25 min |
| 2026-12-05 | Swim | Planned | 30 | 20 | hj9qxt4 | Sat · Swim · Easy recovery — 1500 |
| 2026-12-06 | Bike | Planned | 60 | 50 | nhkb3n9 | Sun · Bike · Z2 endurance — 60 min |
| 2026-12-06 | Swim | **Moved** | 25 | 12 | fv5jy75 | Sun · Swim · Short recovery — 1000 |

Page bodies carry the workout breakdown (2–11 paragraph blocks), written on create only.

**Weeks database — 1 row:** `2026-W49 · Nov 30 – Dec 6`, Dates 2026-11-30 → 2026-12-06,
Phase Base, Planned TSS 172, Completed TSS empty, CTL 22.48…, ATL 23.51…, TSB -1.02…,
Last sync 2026-11-30, Sync result `manual push: step 3 part 2 verification`.

**Verified programmatically, not by eye:** RPE, Feel and Notes are empty on all 10 rows — sync
never writes them. `Proposed change` is likewise untouched, and the three week controls read
`Sync requested` false, `Approve replan` false, `Replan` None.

**Postgres side:** 10/10 sessions have `notion_page_id` and a `notion_pushed` snapshot;
`plan_weeks` holds one row for `2026-W49` with its page id and sync timestamp.

## What failed or was skipped

| | |
| --- | --- |
| `2026-W50` | **Skipped** — no stored plan for that week, so the stage reported only W49. The push covers this week and next by design |
| `Completed TSS` | **Empty, correctly** — no session in W49 has a matched activity yet |
| First push attempt | **Failed** with `400 Can't edit block that is archived` at the Weeks stage. Cause and fix below |
| Session pages | Created during that failed attempt (the sessions had already succeeded before the week row failed), so the successful run reported `0 created, 10 updated` |

## Incident: test suite wrote to the live databases

Wiring the push into `tri sync` meant the full test suite ran `stage_notion_push`, which reads
real settings. With the ids freshly added to `.env`, `notion_configured` was True and
`test_sync`'s **fake** plan data was pushed to the real workspace: **8 session rows and 1 week
row**, titled things like `Mon · Swim · Swim`. Noticed because the suite's wall time went from
7s to 19s.

Cleanup and prevention:

- All 9 pages moved to Notion's trash (recoverable in the UI). Both databases returned to 0 rows,
  which is where they started.
- `tests/conftest.py` gained an autouse `no_network` fixture: the Notion transport **and**
  `urllib.request.urlopen` raise, and `notion_configured` reads False.
- The first version of that guard **did not work** — `NotionClient.transport` was a dataclass
  default, which binds the function object at class-creation time, so patching the module global
  missed it. A deliberate escape test caught this. `transport` now defaults to `None` and is
  resolved in `__post_init__`, which is a real testability fix rather than test scaffolding.
- The accident also wrote **Postgres** state (`notion_page_id` on real W49 rows, a `plan_weeks`
  row) pointing at pages that were then trashed. That is what made the first manual push fail.

## Two API findings, both from needing the code rather than reading it

1. **`archived` is rejected by `2026-03-11`**: `body.archived should be not present, instead was
   true`. The field is `in_trash`. Found only because cleanup needed it; the push path doesn't
   trash pages, so no unit test would have exercised it.
2. **A stale page id must not wedge sync.** A PATCH against a trashed page answers
   `400 validation_error … is archived`, and a deleted one `404 object_not_found`. Both now mean
   "create a fresh page" (`client.is_page_gone`). Deleting a row in Notion by hand would
   otherwise have broken every later sync. Deliberately narrow: a 400 about a bad property still
   raises, with tests pinning both sides.

## Flagged for you

- **CTL/ATL/TSB push as raw floats** — `22.48489523911159`. Notion keeps the full value, so it
  reads badly unless the property is formatted in the UI. Worth rounding to one decimal on the
  way out; not changed yet.
- **The week Summary is long**: `base week 1; 3.3h target; stage 1 of 3 (near zero) — 28-day
  average swim 0m, bike 0min, run 0.0mi per week. No threshold, VO2 or tempo work anywhere;
  hours at 60%.` Correct but wordy for a week row; easy to shorten to the stage clause alone.
- **Strength and Rest rows carry null Duration and TSS** rather than being omitted, so the week
  reads complete in Notion. Say so if you'd rather they were left out of the database.
- Nothing has been committed on `phase-4-step-3-notion`, and no Garmin or Google call has been
  made at any point in this step.

---

# Part 2 — review fixes and re-push

_518 tests pass. `2026-W49` re-pushed; nothing committed._

## The seven fixes

| # | Fix | Where |
| --- | --- | --- |
| 1 | `Planned TSS` excludes `moved` rows — W49 now 142, was 172 (the superseded Sat run 18 and Sun swim 12 are no longer planned work) | `commands/sync.py` `_week_facts` |
| 2 | `Last sync` is a timezone-aware datetime, not a UTC date | new `schema.datetime_value`, `sync._local_now` |
| 3 | CTL / ATL / TSB rounded to one decimal on push; the database keeps full precision | `schema.number(decimals=)`, `weeks.week_properties` |
| 4 | `Replan` is written as "None" when no proposal is awaiting, and **omitted** while one is, so a push can't stamp over "Awaiting approval" | `WeekFacts.replan_state`, `plan_store.load_awaiting_proposal` |
| 5 | Week `Summary` shortened to phase, target hours and the stage clause | `ReturnMode.short_label()` |
| 6 | The `no_network` test fixture now blocks every outbound socket except loopback | `tests/conftest.py`, `tests/test_network_guard.py` |
| 7 | `.claude/settings.local.json` added to `.gitignore` (still tracked — command below) | `.gitignore` |

Two judgement calls inside those:

- **`datetime_value` is strict.** A plain `date` or a naive `datetime` raises `TypeError` with an
  explanation rather than silently producing a bare day or a UTC-read timestamp. One existing
  test was passing a `date` and now passes an aware datetime.
- **Only the fitness numbers are rounded.** `Planned TSS` and `Completed TSS` pass through
  unrounded, since they're already whole-ish and rounding them would hide a real total.

## The push window, now explicit

Notion gets **the current week and next week only**. Past weeks are never pushed: the window is
computed from the run's `as_of`, and `test_push_covers_this_week_and_next_only` pins it, asserting
last week's plan id is not even read. The re-push ran with `as_of` = today (2026-11-29, in W48),
so it covered W48 — which has no stored plan and was skipped — and W49.

## The Weeks row after the re-push

```
Week            2026-W49 · Nov 30 – Dec 6
Dates           2026-11-30 → 2026-12-06
Phase           Base
Planned TSS     142.0          (was 172.0 — moved rows now excluded)
Completed TSS   None           (nothing matched yet)
CTL             22.5           (was 22.48489523911159)
ATL             23.5
TSB             -1.0
Summary         'Base week 1 · 3.3h target · stage 1 of 3 (near zero)'
Last sync       2026-11-29T19:57:00-06:00
Sync result     'manual push: step 3 part 2 re-push after fixes'
Replan          None
Sync requested  False
Approve replan  False
```

Sessions database still holds 10 rows — updated in place, nothing duplicated.

## Flagged

**`athlete.yaml` had no `timezone` key**, so the timestamp used the `America/Chicago` default
baked into `calendar/push.py`, giving `-06:00` — an hour out for Mountain time, for the Last sync
stamp and for calendar event times, which share the resolver. **Resolved:** the owner added
`timezone: America/Denver`, and timestamps now read `-07:00`.

## Manual step for you

`.claude/settings.local.json` is ignored from now on but still tracked, so git keeps reporting it.
Untrack it without deleting the file:

```
git rm --cached .claude/settings.local.json
```

Not run, as asked.

---

# Part 3 — pull

_551 tests pass (500 + 51 DB skips). Nothing committed, no live Notion writes from tests._

## How an owner edit is told from our own echo

This is the whole problem the pull solves, and `notion_pushed` is what makes it decidable.

| Property | Written by sync? | How an edit is detected |
| --- | --- | --- |
| `Date` | Yes | Pulled value differs from the snapshot |
| `Status` | Yes | Pulled value differs from the snapshot |
| `RPE` | Never | Any value is the owner's; compared against `session_feedback` so it isn't re-reported |
| `Feel` | Never | Same, mapped back to Garmin buckets (Strong → `good`) |
| `Notes` | Never | Same; empty text and absent are treated alike |

A row with **no snapshot** yields no Date or Status edit — without it, an edit can't be told from
our own write, so the pull doesn't guess. A row sync **never pushed** is ignored entirely (not a
slot in the plan); it's matched by `notion_page_id` first and by `Session ID` second, so a page
that lost its link still resolves.

## What lands where

| Edit | Effect |
| --- | --- |
| `Status` | `planned_sessions.status` (+ `varied` for "Done (varied)"). `actual_activity_id` is **left alone** — marking a session Done by hand doesn't fabricate a matched activity, so TSS totals stay honest |
| `RPE` / `Feel` / `Notes` | `planning.session_feedback`, upserted on `(session_id, source)` so a re-pull updates one row rather than piling up |
| `Date` | **Reported, not applied.** Moving a session rearranges the week, which needs the replan proposal and your approval (part 4) |

## The move problem, and how it's handled without a migration

A changed Date creates a three-way bind: the plan hasn't moved, the owner's Notion row has, and
the next push would write the plan's date back and silently undo the edit.

The pull **acknowledges** the new date in the snapshot (`plan_store.acknowledge_notion_date`).
Two things follow from that one write:

- the same move isn't re-detected on every sync, and
- `pull.has_pending_move()` becomes derivable — the snapshot's Date differs from `day_date` — so
  `session_properties` **omits the Date property** while a move is pending, and `pushed_snapshot`
  keeps the owner's date rather than claiming we wrote the plan's.

No new column, and the state is self-describing. When part 4 applies the move, `day_date` catches
up, the two agree again, and the push resumes writing Date.

## Files

| File | What |
| --- | --- |
| `src/tri/notion/pull.py` | **New.** `read_edits` (pure comparison), `fetch_pages`, `apply_edits`, `has_pending_move` |
| `src/tri/planner/plan_store.py` | `update_status_from_owner`, `upsert_session_feedback`, `load_session_feedback`, `acknowledge_notion_date` |
| `src/tri/notion/sessions.py` | Date omitted and snapshot preserved while a move is pending |
| `src/tri/commands/sync.py` | `stage_notion_pull` replaces the stub; `_notion_context` and `_sync_window` shared with the push; `SyncReport.move_requests` carries moves to the replan stage, which now names them |
| `tests/test_notion_pull.py` | **New.** 32 tests: snapshot comparison, every status option, feedback idempotency, the move/acknowledge/push-omits-Date chain, the sync stage |

The query filters on `Week` rather than `last_edited_time`: 10–14 rows a week is free to compare,
and a timestamp filter can miss an edit when clocks disagree. Deviation from the plan, noted here.

## Flagged — a real conflict I did not silently resolve

**Reconcile can overrule an owner's Status on a past session.** The pull runs at stage 2 and
reconcile at stage 3. Reconcile only touches rows that are still `planned`, so:

- Owner sets **Done** or **Skipped** on a past session → pull applies it → reconcile leaves it
  alone (not `planned`). Correct.
- Owner sets a past session **back to Planned** → pull applies it → reconcile re-evaluates it in
  the same run and marks it skipped again unless an activity matches.

The second case contradicts "Notion owns Status" for that one transition. Fixing it needs a
marker saying a status came from an owner edit (a `source` column on `planned_sessions`, or
reading `session_feedback`), which is more than part 3 was scoped for. Worth deciding in part 4.

## Part 3 follow-up — the sync window, applied everywhere

_557 tests pass (506 + 51 DB skips). Nothing committed._

**The calendar push and the replan stage were still single-week.** Both computed the Monday of
`as_of` and looked no further, while the Notion stages had moved to `_sync_window` (this week and
next). On a Sunday that meant next week's plan — the one starting the next morning — reached
Notion but not Google Calendar, and a session skipped or moved in it was invisible to the replan
stage. Both now walk `_sync_window`, so all four stages agree on which weeks sync cares about.

- `stage_push` pushes the calendar for each week in the window that has a stored plan, and
  reports them together (`2026-W49, 2026-W50`). With no plan in either week it skips and names
  both, rather than naming only the current one.
- `stage_replan` aggregates skipped and moved sessions across both weeks and prefixes each move
  request with its plan id.

Six tests pin the window: both weeks pushed, next week pushed alone when this week has no plan,
last week never pushed, next week's skipped session reported, both weeks reported together, and
last week's skipped session ignored.

The timezone note from the part 2 and part 3 sections is resolved — `athlete.yaml` now sets
`America/Denver`, and `Last sync` stamps read `-07:00`.
