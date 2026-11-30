# Phase 4 step 3 — Notion Sessions + Weeks

Branch `phase-4-step-3-notion`. No commit or push until approved.

Part 0 (VO2 band 6 → 5 mi, selector log level) is already done: 435 tests pass.

## What the API actually says

Read from the live API with the token in `.env` (never printed, never logged).

**Version: `2026-03-11`**, the newest in Notion's current docs. Verified against both databases:
`GET /v1/data_sources/{id}` and `POST /v1/data_sources/{id}/query` both return 200. From
`2025-09-03` onward a database is a container and the *data source* holds the schema, so:

- schema reads: `GET /v1/data_sources/{data_source_id}`
- row queries: `POST /v1/data_sources/{data_source_id}/query`
- page creation parent: `{"type": "data_source_id", "data_source_id": "..."}`

Data source ids (discovered from the database ids via `GET /v1/databases/{id}`, cacheable in
`.env` to save a call):

| Database | Database id | Data source id |
| --- | --- | --- |
| Sessions | `42655d2cf24281aa8e09d6c203cb2ecd` | `42655d2c-f242-81df-a6a8-000b2f4c53a5` |
| Weeks | `42655d2cf24281cca7bbde33cc2ef2d1` | `42655d2c-f242-81f2-9969-000b2f9448e5` |

Both databases are empty (0 rows), so the first push creates everything.

### Sessions — 13 properties

`Session` (title), `Date` (date), `Sport` (select), `Status` (select), `Duration (min)` (number),
`Target TSS` (number), `RPE` (number), `Feel` (select), `Notes` (rich_text), `Actual` (rich_text),
`Week` (rich_text), `Session ID` (rich_text), `Proposed change` (rich_text).

- `Sport`: Swim, Bike, Run, Brick, Strength, Rest
- `Status`: Planned, Done, Done (varied), Skipped, Moved
- `Feel`: Very weak, Weak, Normal, Strong, Very strong

### Weeks — 14 properties

`Week` (title), `Dates` (date), `Phase` (select), `Planned TSS`, `Completed TSS`, `CTL`, `ATL`,
`TSB` (numbers), `Summary` (rich_text), `Sync requested` (checkbox), `Approve replan` (checkbox),
`Replan` (select), `Last sync` (date), `Sync result` (rich_text).

- `Phase`: Base, Build, Peak, Taper, Race week, Testing
- `Replan`: None, Awaiting approval, Applied, Discarded

### Two mappings the schemas force

1. **Feel.** Notion uses Very weak…Very strong; Garmin's `feel_label` is bad/flat/ok/good/great.
   The spec says "same buckets as the Garmin Feel field", so the client maps
   bad↔Very weak, flat↔Weak, ok↔Normal, good↔Strong, great↔Very strong.
2. **Phase.** `race_week` → "Race week", everything else title-cased. `race_sim` has no option;
   it maps to the underlying phase with the sim called out in `Summary`.

## Constraint: no new dependencies

`requests` is installed but only as a transitive dependency of `garminconnect`, and I don't edit
`pyproject.toml`. The client uses stdlib `urllib.request` — fine for the ~20 calls a sync makes.
If you'd rather use `requests`, add `requests>=2.32` to `pyproject.toml` and I'll switch.

## Part 1 — migration 008 and the client

`scripts/migrations/008_notion.sql`, idempotent like the others:

```sql
ALTER TABLE planning.planned_sessions
    ADD COLUMN IF NOT EXISTS notion_page_id     TEXT,
    ADD COLUMN IF NOT EXISTS notion_synced_at   TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS notion_pushed      JSONB,
    ADD COLUMN IF NOT EXISTS garmin_workout_id  TEXT,
    ADD COLUMN IF NOT EXISTS garmin_schedule_id TEXT;
```

`notion_pushed` is the conflict rule from the spec made concrete: the values sync last wrote, so
a difference on pull is an owner edit and is kept.

New tables:

- `planning.session_feedback` — session id, rpe, feel, notes, source, recorded_at;
  `UNIQUE (session_id, source)` so a re-pull updates rather than piles up.
- `planning.plan_weeks` — plan_id (PK), notion_page_id, notion_synced_at,
  approve_replan_last_seen BOOLEAN. New since the spec, because the Weeks database is.
- `planning.replan_proposals` — plan_id, as_of, proposal JSONB, status
  (awaiting/applied/discarded), created_at, resolved_at.

New package `src/tri/notion/`:

| Module | Role |
| --- | --- |
| `client.py` | `NotionClient`: one `_request` method over urllib, version header, ~3 req/s throttle, 429/5xx retry honouring `Retry-After`, data-source discovery |
| `schema.py` | Property names, select options, and the Feel/Phase/Status mappings as pure functions |
| `sessions.py` | Upsert / query / read one Sessions row |
| `weeks.py` | Upsert the Weeks row, read the two checkboxes |

`settings.py` gains `notion_token`, `notion_sessions_db_id`, `notion_weeks_db_id`, optional
`notion_sessions_ds_id` / `notion_weeks_ds_id`. `.env.example` gets placeholders only
(`NOTION_TOKEN=secret_xxx`, the two database ids as empty values).

**Token handling.** It lives only in the settings object and the Authorization header. The client
has a `__repr__` that omits it, never logs headers or request bodies, and raises `NotionError`
with status + Notion's error message only. A test asserts the token string appears in no log
record and no exception text.

Tests: throttle spacing, 429 retry with `Retry-After`, error mapping, data-source discovery
caching, every schema mapper in both directions, token never leaks. All against a fake transport
— no network.

## Part 2 — push

Fills the `notion push` stub in `tri sync` (stage 6) for this week's plan and next week's if one
exists.

- Match a row by `notion_page_id`; if absent, query by `Session ID` == `short_id`; else create.
- Writes `Session` ("Tue · Bike · Sweet spot 3×10"), `Date`, `Sport`, `Status`,
  `Duration (min)`, `Target TSS`, `Actual` (one line from the matched activity), `Week`,
  `Session ID`. It never writes RPE, Feel or Notes — those are yours.
- Page body gets `renderer.format_structure_plain` **on create only**, so a later sync doesn't
  overwrite anything you typed in the page.
- Then stores `notion_page_id`, `notion_synced_at` and the `notion_pushed` snapshot.

**Moved rows: Status = "Moved", not archived.** The option already exists in your schema, which
reads as intent; the row stays visible as history and stays available to the pull side; and
archiving is a one-way door for a later push unless I add un-archive logic. So a retired row
shows as Moved and never as Planned.

The Weeks row carries `Dates`, `Phase`, planned vs completed TSS, CTL/ATL/TSB, `Summary`,
`Last sync` and `Sync result`.

Tests: create-then-patch idempotency, the exact property payload, status mapping for all five
statuses, moved rows never pushed as Planned, body written once, `notion_pushed` recorded,
missing token → stage reports "not configured" and skips (same shape as the calendar stage).

## Part 3 — pull

Stage 2 of sync, before reconcile, as the spec orders it.

- Query the Sessions data source filtered to the current plan weeks, with
  `last_edited_time` after the last pull.
- For each row, compare against `notion_pushed`. Only differences are owner edits.
  - `RPE`, `Feel`, `Notes` → `planning.session_feedback` (source `notion`).
  - `Status` → `planned_sessions.status` (+ `varied` for "Done (varied)"). Notion owns Status, so
    an edit wins; `actual_activity_id` is left alone, so marking something Done by hand doesn't
    invent a matched activity.
  - `Date` → collected as a move request and handed to stage 5. Nothing is replanned here.

Tests (DB-backed): each field lands in the right table; an unedited row writes nothing; a row
we never pushed is ignored; feedback upserts rather than duplicating; a Done edit doesn't
fabricate an activity id; date changes are returned, not applied.

## Part 4 — replan as a proposal

- Skipped / moved / date-changed sessions from stage 3 trigger a proposal: `build_week` with
  `as_of=today`, completed sessions locked, a date-changed session pinned to its new day.
- The diff is written to `Proposed change` on each affected row, the Weeks row gets
  `Replan` = "Awaiting approval", and the arrangement is stored in `planning.replan_proposals`.
  **Nothing is saved to `planned_sessions`.**
- Next sync: `Approve replan` ticked + a proposal awaiting → apply it (save_plan, mark_moved,
  retire stale rows, re-render, push), set `Replan` = "Applied", untick the box.
- Discard: the spec says clearing the checkbox discards. A checkbox returning to false isn't
  observable without state, so `plan_weeks.approve_replan_last_seen` records what we last saw —
  true→false means cleared, and the proposal is marked Discarded. Setting `Replan` = "Discarded"
  by hand does the same. A proposal whose `as_of` has passed is discarded as stale.

Tests: proposal written without touching the plan; apply only on tick; applying is idempotent
(a second sync doesn't re-apply); clearing the tick discards; stale proposal discarded; `Replan`
transitions None → Awaiting approval → Applied/Discarded.

## Part 5 — the 15-minute poll

- New CLI: `tri notion poll`. Queries **only** the Weeks database for `Sync requested` = true.
  No ticked row → prints one line and exits 0. **Garmin is never contacted on this path** —
  the command cannot reach the ingest code at all; it shells out to `scripts/sync.sh` only when
  a box is ticked.
- After the run it unticks `Sync requested` and writes `Last sync` / `Sync result`. The box is
  cleared even when sync fails, so a failing sync can't re-trigger every 15 minutes; the failure
  goes into `Sync result` and a macOS notification.
- `scripts/launchd/com.tricoach.notion-poll.plist`: `StartInterval` 900, `TRI_NON_INTERACTIVE=1`,
  logging to `data/logs/notion-poll.log`. Install steps appended to `notes/SYNC-SETUP.md`.
- The Sunday 18:00 job is unchanged. Two schedules total after this.

Tests: no ticked row → sync.sh not invoked (asserted with a fake runner); ticked → invoked once,
box cleared, result written; sync failure → box still cleared and the failure recorded; the poll
makes exactly two Notion calls in the idle case.

## Sync stage order after this step

| Stage | Before | After |
| --- | --- | --- |
| 1 ingest | Garmin, 3 days | unchanged |
| 2 notion pull | stub | real (part 3) |
| 3 reconcile | real | unchanged |
| 4 metrics/analytics | real | unchanged |
| 5 replan | detect only | proposal + approved apply (part 4) |
| 6 push | calendar only | calendar + Notion sessions and week (part 2) |
| 7 plan_runs row | real | unchanged |

## Out of scope

No database or property creation — both exist and the integration only reads their schemas.
No Garmin workout push (step 4), no Streamlit (step 6), no agent (step 5). No edits to
`athlete.yaml`, `pyproject.toml` or `docker-compose.yml`. Migration 008 is written but you run it.

## Docs at the end

`PROJECT-STATE.md`: step 3 marked done, the Notion decisions (version, data sources, Moved over
archive, conflict rule, poll gating) under settled decisions, migration level 008, test count.
`notes/PHASE-4-SPEC.md`: step 3 updated for the Weeks database, the real property names, the
`2026-03-11` data-source API, and the discard mechanism.
