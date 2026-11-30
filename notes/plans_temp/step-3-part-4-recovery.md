# Part 4 — crash diagnosis, fixes and W49 recovery

`UniqueViolation` on `idx_planned_sessions_notion_page`, page `42855d2c-f242-81ec-9c0c-c5adfa4a8307`
(Wed swim), row id `6361`, during the Notion push of phone-script step 3. `Replan` reads
`Applied`.

**Nothing has been run.** No `tri sync`, no Notion write, no Postgres write — this is from reading
the code. The one command I want to run is in §1 and needs your approval.

## 1. The read-only inventory I need

```
docker compose exec -T postgres psql -U tri -d tri_coach \
 -c "SELECT id, day, time_of_day, sport, workout_id, status, session_key, short_id,
            notion_page_id, calendar_event_id
     FROM planning.planned_sessions
     WHERE plan_id = '2026-W49'
     ORDER BY day_date, time_of_day, sport;" \
 -c "SELECT id, plan_id, as_of, status, summary, created_at, resolved_at,
            proposal->'signature' AS signature,
            proposal->'carries'   AS carries,
            proposal->'texts'     AS texts,
            proposal->'changed_dates' AS changed_dates
     FROM planning.replan_proposals
     WHERE plan_id = '2026-W49' ORDER BY id;" \
 -c "SELECT id, notion_page_id, count(*) OVER (PARTITION BY notion_page_id) AS rows_on_page
     FROM planning.planned_sessions
     WHERE plan_id = '2026-W49' AND notion_page_id IS NOT NULL
     ORDER BY notion_page_id;"
```

Two `SELECT`s you asked for, plus a third that shows directly whether two rows claim one page.
No writes, no Notion calls. The recovery SQL in §5 is written against what this returns, so the
exact ids there are placeholders until it runs.

## 2. The three suspected bugs — all three are real

They share one root cause, so here it is first.

### Root cause: two different notions of "the same session"

| Identity | Includes `time_of_day`? |
| --- | --- |
| `planned_sessions` UNIQUE key `(plan_id, day_date, time_of_day, sport)` | **yes** |
| `session_key` = `plan_id-day-sport` | no |
| `short_id` = `hash(plan_id, day, sport)` | no |
| `diff_plans` key `(day, sport)` | no |
| `retire_stale_sessions` key `session_key` | no |

So moving a session between `am` and `pm` on the same day creates a **second row with the same
`session_key` and the same `short_id`**. Every mechanism that identifies a session by key then
sees one session where the database has two.

### (a) Slot change creates a row the push links to the old row's page — **REAL, and the crash**

Chain for Wed swim `pm` → `am`:

1. `save_plan` UPSERTs on `(…, time_of_day, …)`, so `Wed-am-swim` is **inserted**; the old
   `Wed-pm-swim` row survives, still holding page `…81ec`.
2. `carries` is built only from `diff["moved"]`, and `diff_plans` keys on `(day, sport)` — the
   slot change is the *same* key, so it is **not** in `moved` and no carry is recorded.
3. `retire_stale_sessions` keys on `session_key`, which both rows share, so the old row is
   **not** retired either.
4. The push reaches the new row with `notion_page_id = NULL`, falls back to
   `find_page_by_session_id(short_id)` — identical `short_id` — and finds the **old row's page**.
5. It patches that page, then `update_notion_sync` writes the page id onto the new row while the
   old row still holds it → unique index violation on `idx_planned_sessions_notion_page`.

That is exactly the reported error, page and row. Everything before the violation had already
been written to Notion, which is why the push is half-applied.

### (b) A revived slot keeps `status = 'moved'` — **REAL**

`_UPSERT_SQL` deliberately does not touch `status` on conflict, so that a plain re-render can't
clobber completion data. W49 already contains a Saturday run row at `status = 'moved'`, retired
by an earlier replan. If the approved arrangement places a session on that same
`(day_date, time_of_day, sport)`, the UPSERT updates the row in place and the **`moved` status
survives**: the newly planned session reads as `Moved` in Notion, is excluded from `Planned TSS`,
and reconcile ignores it. Whether it bit on this run depends on the slot the pin chose — the
inventory in §1 will say — but the mechanism is real either way.

### (c) The proposal under-reports what it changes — **REAL**

Two separate faults:

- **Collateral churn.** `build` locks only completed sessions plus the pinned one, so
  `build_week` re-selects everything else from scratch — and `selector._score` adds
  `random.uniform(0, 2)`, so unrelated sessions can change workout for no reason. A move request
  should move one session, not reshuffle the week.
- **Blind spots in the count and the text.** `diff_plans` keys on `(day, sport)` and compares
  only `workout_id`, so a **slot change is invisible** (not counted, no `Proposed change`
  written). A workout swap is reported as `changed`, but the Wed swim slot change was not — which
  is why you saw "1 moved" while three things happened.

## 3. The fixes

### Fix A — carry the page for every relocated row, slot changes included

- `pr.build` computes its own diff keyed on **`(day, time_of_day, sport)`** so a slot change is a
  relocation like any other, and records a `carry` for it.
- `carry_notion_link` is called for every carry, as now, but the carry list is complete.
- `retire_stale_sessions` keys on **`(session_key, time_of_day)`** so the vacated slot's row is
  retired instead of lingering with the page.
- Belt and braces in the push: before claiming a page for a row, **release it from any other row
  in one statement** (the technique `carry_notion_link` already uses). A stale link can then
  never raise; it converges.

Not doing: adding `time_of_day` to `session_key` / `short_id`. It would change every short id,
break the `[id:p…]` tags already pasted in Garmin and every `Session ID` in Notion. The deeper
fix — making the UPSERT key `(plan_id, day, sport)` so a slot change updates in place — is a
migration and a behaviour change for `tri replan` too; worth considering later, not during a
recovery.

### Fix B — a slot the new plan contains comes back as planned

New `plan_store.revive_planned(plan_id, slots)`: for each `(day_date, time_of_day, sport)` in the
new arrangement, set `status = 'planned'` where the row is `'moved'` **and**
`actual_activity_id IS NULL`. Called from `pr.apply` right after `save_plan`, and from
`_run_plan` so a plain re-plan behaves the same. Rows that are genuinely superseded keep `moved`
because the new plan doesn't contain their slot; completed rows are untouched by the
`actual_activity_id` guard.

### Fix C — a move request moves one session

In `pr.build`, when there are move requests, lock **every** session that isn't being moved to its
day, slot and workout — not just the completed ones. `build_week` then has only the pinned
session to place plus any genuine gap. And the proposal reports every change: `moved` (including
slot-only, worded `Move to Wed pm`), `dropped`, `swapped`, `added`, each counted and each written
to its row's `Proposed change`.

### Fix D — a failed push must be re-runnable

- Page claiming releases any other holder first (Fix A), so the constraint can't be hit twice.
- `upsert_sessions` catches a per-row failure, records it, and carries on, so one bad row doesn't
  strand the rest of the week; the stage reports `n updated, m failed`.
- The push is already idempotent through `notion_page_id`; with the release-first claim, re-running
  after any crash converges on the correct state.

## 4. Tests to add with the fixes

**(a)** slot change pm→am yields a carry; the vacated row is retired and holds no page; exactly
one row owns a page after apply; a stale cross-row link is released rather than raising;
`find_page_by_session_id` can't hand one page to two rows.
**(b)** an arrangement placing a session on a `moved` slot revives it to `planned`; a `moved` row
whose slot is *not* in the new plan stays `moved`; a `completed` row with an activity is never
revived.
**(c)** a move request leaves every other session's day, slot and workout untouched; the summary
and the texts include slot-only moves; the counts match the number of `Proposed change` writes.
**(d)** a push that fails on one row still updates the others and reports the failure; re-running
after a simulated crash reaches the same state as a clean run.

## 5. W49 recovery

Target — the plan before the test:

| Day | Slot | Sport | Workout |
| --- | --- | --- | --- |
| Mon | am | bike | Z2 — 45 min |
| Tue | am | strength | Upper Body |
| Wed | am | run | Easy Z2 — 30 min |
| Wed | pm | swim | Short recovery — 1000 |
| Thu | am | strength | Lower Body |
| Fri | — | rest | — |
| Sat | am | swim | Easy recovery — 1500 |
| Sun | am | bike | Z2 endurance — 60 min |

The two rows already `moved` before the test (Sat run, Sun swim) stay `moved`.

Order matters: Postgres first, then let the push converge Notion. No hand-editing of Notion rows
except the one case below.

1. **Inventory** — run §1. Everything below is finalised against its output.
2. **Land the fixes** (A–D) with their tests, and confirm the suite is green. Recovering before
   fixing would just re-break on the next push.
3. **Postgres, in one transaction**, from the inventory:
   - delete the rows the bad apply inserted that aren't in the target (expected: the `Wed-am-swim`
     row, id `6361` per the error, plus any `Sat-pm-run`-style row the move created);
   - restore the run to `Wed am` and the swim to `Wed pm` with their original workouts;
   - `revive_planned` for every target slot, so nothing in the target reads `moved`;
   - ensure each `notion_page_id` is held by exactly one row — the Wed swim page `…81ec` belongs
     to the `Wed-pm-swim` row;
   - leave `calendar_event_id` alone; the calendar push reconciles from it.
   I'll write the exact statements once I can see the ids, and show them for approval before
   running anything.
4. **Notion** — one deliberate check: if step 3's inventory shows a **duplicate page** created for
   a session (two pages carrying the same `Session ID`), the newer one is trashed by hand. The
   earlier accidental-write cleanup used `in_trash`, which is recoverable. Otherwise Notion needs
   no manual edit: the push rewrites every property it owns.
5. **Re-run the push only** (not a full sync) with the fixed code, then verify:
   - 8 rows for W49 in Postgres matching the table above, each with one page;
   - the Sessions database showing those 8 and nothing else as `Planned`;
   - `Planned TSS` back to 142 on the week row;
   - `Proposed change` empty on every row.
6. **Proposal row** — the apply did happen, so the row stays `applied`; its summary gets
   ` — partially applied, recovered by hand` appended, rather than being rewritten to pretend
   otherwise. The trigger signature stays stored, so the same skip won't immediately re-propose.
7. **Re-run phone step 3** afterwards to confirm an approved move now carries its page cleanly.

## 6. What I'd like from you

1. Approval to run the §1 inventory command.
2. Then approval of the exact step-3 SQL, which I'll show before running.

Not started: no fixes written, no tests written, nothing committed.

---

# Inventory results — what actually happened

Run 2026-11-30. 13 rows in W49, one applied proposal (id 178,
`summary = "applied: 2 dropped, 3 changed"`, **`carries = []`**, changed dates 12-02, 12-05,
12-06).

| id | day | slot | sport | workout | status | page | cal event |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1450 | mon | pm | bike | z2_45_short | planned | …fabbd | yes |
| 1451 | tue | am | strength | — | planned | …c399bd | yes |
| **2073** | wed | am | run | easy_z2_30 | **moved** | …b84497 | — |
| **6361** | wed | am | swim | **recovery_1500** | planned | **none** | **yes** |
| 2074 | wed | pm | swim | short_recovery_1000 | planned | **…81ec** | yes |
| 1452 | thu | am | strength | — | planned | …fcc639 | yes |
| 1453 | fri | all_day | rest | — | planned | …d15253 | — |
| **6364** | sat | am | run | **easy_z2_30** | planned | **none** | **yes** |
| 2077 | sat | am | swim | recovery_1500 | planned | …fa1ad | yes |
| 2078 | sat | pm | run | short_recovery_25 | moved | …84122 | — |
| **6365** | sat | pm | swim | **short_recovery_1000** | planned | **none** | **yes** |
| 1454 | sun | am | bike | z2_60 | planned | …96bb | yes |
| 2516 | sun | am | swim | short_recovery_1000 | moved | …9ec | — |

No page is held by two rows (the violation aborted the claim before it committed).

## Corrections to the diagnosis

**(a) Confirmed, and it happened twice.** Rows 6361 (`wed am swim`) and 6365 (`sat pm swim`) are
new rows sharing `session_key`/`short_id` with 2074 and 2077, which still hold the pages. The
push reached 6361, found page `…81ec` by the shared `short_id`, patched it, then tried to claim
it → the violation you saw. Row 6365 would have done the same to `…fa1ad` on the next run.

**(b) Real as a mechanism, but it did not fire here.** The revived Saturday run landed on
`sat am` while the superseded row sits on `sat pm`, so no UPSERT collision occurred and no
status was wrongly preserved. I said "the inventory will say" — it says no. The fix is still
worth making; it just wasn't part of this failure.

**(c) Confirmed, and worse than described.** `carries` is empty and the summary reads
"2 dropped, 3 changed" with **no moved at all**. The move was never recognised as a move, which
is why no page followed it and why row 6364 has no page.

## The root cause the three bugs hang off: `diff_plans` treats superseded rows as live

`diff_plans` filters on `day_date >= as_of and not is_rest` — **no status filter**. So the
already-`moved` `sat pm run` (2078) and `sun am swim` (2516) were in `old_map` as if they were
live sessions. That one omission produced the whole cascade:

- `old_map[(saturday, run)]` was the superseded row, so the run pinned to Saturday compared as a
  **workout swap on an existing slot** instead of an arrival → no `moved` pair → **no carry**;
- the Wednesday run had no counterpart in `new_map` → **dropped** → `mark_moved(2073)`, so the
  run left the plan with its page stranded on Wednesday;
- `sun am swim` (long since superseded) counted as a second **dropped**;
- `wednesday-swim` and `saturday-swim` came out as **changed** because `build_week` re-selected
  them (bug c's collateral churn), and the slot halves of those changes were invisible.

Excluding `moved` rows from `old_map` would have made the pinned Saturday run an addition and the
Wednesday run a drop with the **same workout id** — which `diff_plans` already pairs into a
`moved`, producing the carry that was missing. This is the first fix to make.

## One more thing the earlier plan missed: the calendar is wrong too

Rows 6361, 6364 and 6365 each carry a `calendar_event_id`. Stage 6 pushes the calendar **before**
Notion, so three events for sessions that shouldn't exist were created and committed before the
crash. Deleting those rows outright would orphan the events, because `push_sessions` only deletes
an event it can still find on a row. So the recovery marks them `moved` first and lets the
calendar push remove the events, then deletes the rows.

## Additional fix: never claim a page for a superseded row

A `moved` row with no page must not look up a page by `short_id` — with the release-first claim
from Fix A it would otherwise *steal* the live row's page. `upsert_sessions` will only patch a
`moved` row that already owns a page (to set Status = Moved), and never look one up or create one.

## The exact recovery SQL (for approval)

### Phase 1 — Postgres, one transaction

```sql
BEGIN;

-- The Wednesday run is the plan, not history. Revive it.
UPDATE planning.planned_sessions
SET status = 'planned', updated_at = now()
WHERE id = 2073 AND plan_id = '2026-W49'
  AND status = 'moved' AND actual_activity_id IS NULL;

-- Retire the three rows the failed apply inserted, so the calendar push removes their events.
UPDATE planning.planned_sessions
SET status = 'moved', updated_at = now()
WHERE id IN (6361, 6364, 6365) AND plan_id = '2026-W49'
  AND actual_activity_id IS NULL AND notion_page_id IS NULL;

-- Expect: 1 row revived, 3 retired.
SELECT id, day, time_of_day, sport, status, notion_page_id, calendar_event_id
FROM planning.planned_sessions WHERE plan_id = '2026-W49'
ORDER BY day_date, time_of_day, sport;

COMMIT;
```

### Phase 2 — reconcile the surfaces with the fixed code

1. Land fixes A–D plus the two found here (status filter in the proposal diff; no page claim for
   superseded rows), with tests, suite green.
2. Push W49 only — calendar and Notion, no ingest, no replan:
   - the calendar deletes the three bogus events and creates one for the revived Wednesday run;
   - Notion rewrites every property it owns on the eight live rows.
3. Verify: 8 live rows as in the target table, each page held once, `Planned TSS` = 142,
   `Proposed change` empty, Sessions showing exactly those 8 as Planned.

### Phase 3 — delete the artifacts (optional, after phase 2 confirms)

```sql
DELETE FROM planning.planned_sessions
WHERE id IN (6361, 6364, 6365) AND plan_id = '2026-W49'
  AND status = 'moved' AND calendar_event_id IS NULL AND notion_page_id IS NULL;
```

Only once their events are gone and nothing references them. They're bug artifacts rather than
training history, but leaving them as `moved` is harmless with the "no page claim for superseded
rows" fix in place.

### Proposal row 178

Stays `applied` — it did run. Its summary gets ` — partially applied; recovered by hand` appended,
so the audit trail says what happened instead of implying a clean apply.

## One read I'd like to add

A read-only Notion check before phase 2, to confirm no duplicate page was created and to see
which properties the half-finished push had already rewritten:

```python
# read-only: query both data sources, print Session ID / title / date / status per page
```

No writes.

---

# Phase 1 done, fixes landed

_626 tests pass (538 + 88 DB skips). Nothing committed. The phase-2 push has **not** run._

## Phase 1 result

`1 revived, 3 retired`. W49 now holds the 8 target rows as `planned` (Mon pm bike, Tue am
strength, **Wed am run**, Wed pm swim 1000, Thu am strength, Fri rest, Sat am swim 1500, Sun am
bike 60), the two pre-test rows still `moved`, and the three artifacts (6361, 6364, 6365) now
`moved` so the calendar push will delete their events.

## Notion's current state (read-only)

10 pages, **no duplicates**. Two are wrong and both are fixable by the re-push:

| Session ID | shows | should show |
| --- | --- | --- |
| `xqbekfy` Wed run | Date **2026-12-05**, Status **Moved** | Date 2026-12-02, Status Planned |
| `hj9qxt4` Sat swim | *Short recovery — 1000* | *Easy recovery — 1500* |

`Proposed change` is empty everywhere, the week reads `Replan = Applied`, `Approve replan` false,
`Planned TSS` 142.

## Your addition 1 — confirmed, and the statement

Row 2073's snapshot holds `Date = 2026-12-05` against `day_date = 2026-12-02`, so
`has_pending_move` is **true** and the push would omit the Date property, leaving the page on
Dec 5. One separate write is needed before the phase-2 push:

```sql
UPDATE planning.planned_sessions
SET notion_pushed = jsonb_set(notion_pushed, '{Date}', to_jsonb(day_date::text)),
    updated_at = now()
WHERE id = 2073 AND plan_id = '2026-W49'
  AND notion_pushed->>'Date' <> day_date::text;

-- Expect 1 row; then pushed_date = 2026-12-02 = day_date, so the push writes Date and Status.
SELECT id, day_date, notion_pushed->>'Date' AS pushed_date,
       (notion_pushed->>'Date') <> day_date::text AS pending_move
FROM planning.planned_sessions WHERE id = 2073;
```

Not run — it needs your approval.

## Six fixes landed

| | Fix | Where |
| --- | --- | --- |
| A | Proposal diff keyed on `(day, time_of_day, sport)`; slot changes are relocations with carries | `notion/proposals.py: diff_slots` |
| A | `retire_stale_sessions` keyed on `(session_key, time_of_day)`, so a vacated slot is retired | `commands/plan_week.py` |
| A | Claiming a page releases it from any other row first — a stale link converges instead of raising | `plan_store.update_notion_sync` |
| B | `revive_planned` brings a retired slot back to `planned` when the new plan contains it; guarded by `actual_activity_id IS NULL`. Called from the proposal apply *and* a plain re-plan | `plan_store`, `proposals.apply`, `plan_week` |
| C | A move request locks every other live session to its day, slot and workout; counts and texts cover moved / dropped / swapped / added, with slot-only moves worded `Move to Wed am` | `notion/proposals.py: build` |
| D | A per-row push failure is recorded and the run continues; **the stage reports FAILED** so resilience can't read as success | `notion/sessions.py`, `commands/sync.py` |
| E | Superseded (`moved`) rows are excluded from the comparison — the root cause | `diff_slots` |
| F | A `moved` row with no page never looks one up: by `short_id` it would find its live sibling's page and steal it | `notion/sessions.py` |

## Tests added — 15, in `tests/test_notion_slot_moves.py`

Slot change reported as a move; slot-only wording; the vacated slot retired; claiming a page
releases the other holder (one holder afterwards, asserted in SQL); a page-less `moved` row makes
no API call at all; a `moved` row with a page is still marked Moved; a superseded row isn't a live
slot (the root-cause test); a genuine swap is still a swap; past days and rest excluded; retired
slot revived; a slot absent from the new plan stays moved; a completed session is never revived;
a move request leaves every other session's day, slot and workout alone; a move records a carry
and writes `Move to Sat …`; the summary counts every kind of change.

Plus two rewritten in `test_notion_push.py`: a real validation error is now recorded rather than
raised, and one bad row doesn't strand the others.

## Phase 2, still to run — awaiting approval

1. The `jsonb_set` statement above (clears the pending move on 2073).
2. Push W49 only — no ingest, no replan.
3. **Verification, as you asked:** compare each of the 8 pages' title, date, status and workout
   against the target table, and report the calendar push counts — expecting **3 deleted, 1
   created**.

---

# Phase 2 results — W49 recovered

_Run 2026-11-29. No `tri sync`: the pending-move statement, then `stage_push` only (calendar +
Notion, no ingest, no pull, no replan). Nothing committed._

## Pending move cleared

```
UPDATE 1
 id   | day_date   | pushed_date | pending_move
 2073 | 2026-12-02 | 2026-12-02  | f
```

## Push output

```
✓ Calendar: 1 created, 6 updated, 3 deleted
✓ calendar push — 2026-W49
✓ notion push — 2026-W49: 0 created, 10 updated
```

**Calendar counts match the expectation exactly: 3 deleted, 1 created.** The three deletions are
the bogus events for rows 6361, 6364 and 6365; the creation is the revived Wednesday run, whose
event had been deleted when it was wrongly marked moved. Six updates are the untouched sessions.

Notion updated 10 pages — the 8 live rows plus the 2 pre-test `moved` rows that still own pages
(re-asserting Status = Moved). The three artifacts were **skipped**, not looked up, because they
carry no page: fix F working. No row failed.

## Verification — all 8 pages against the target table

| target slot | notion title | date | status | min | tss | ok |
| --- | --- | --- | --- | --- | --- | --- |
| monday pm bike | Mon · Bike · Z2 — 45 min | 2026-11-30 | Planned | 45 | 35 | yes |
| tuesday am strength | Tue · Strength · Upper Body | 2026-12-01 | Planned | — | — | yes |
| wednesday am run | Wed · Run · Easy Z2 — 30 min | 2026-12-02 | Planned | 30 | 25 | yes |
| wednesday pm swim | Wed · Swim · Short recovery — 1000 | 2026-12-02 | Planned | 25 | 12 | yes |
| thursday am strength | Thu · Strength · Lower Body | 2026-12-03 | Planned | — | — | yes |
| friday all_day rest | Fri · Rest | 2026-12-04 | Planned | — | — | yes |
| saturday am swim | Sat · Swim · Easy recovery — 1500 | 2026-12-05 | Planned | 30 | 20 | yes |
| sunday am bike | Sun · Bike · Z2 endurance — 60 min | 2026-12-06 | Planned | 60 | 50 | yes |

Each row compares title, date, status, workout id, duration and target TSS. Both pages that were
wrong are fixed: `xqbekfy` went from *Date 12-05 / Moved* to *Date 12-02 / Planned*, and
`hj9qxt4` from *Short recovery — 1000* back to *Easy recovery — 1500*.

Also verified:

- 10 pages total, **no extra Planned pages**, no duplicates;
- exactly 2 pages show Moved — `765842u` (Sat run) and `fv5jy75` (Sun swim), the two superseded
  before the test;
- **no page carries `Proposed change` text**;
- week row: `Planned TSS = 142`, `Approve replan` false, `Last sync 2026-11-29T20:36`;
- Postgres: **0 pages held by two rows**, the three artifacts hold neither page nor event, and
  every live row has both.

## One expected change worth noting

The week's `Replan` select now reads **None**, not `Applied`. The push resets it whenever no
proposal is awaiting — the behaviour you asked for in the earlier round of fixes. `Applied` was
only ever the transient state between the apply and the next push.

## Outstanding — not run, needs approval

1. **Proposal 178's audit note** (a separate write):

   ```sql
   UPDATE planning.replan_proposals
   SET summary = summary || ' — partially applied; recovered by hand 2026-11-29'
   WHERE id = 178 AND plan_id = '2026-W49' AND status = 'applied';
   ```

2. **Phase 3, optional:** delete rows 6361, 6364, 6365. They now hold no page and no event, so
   they're inert; with fix F in place they can't interfere with a future push. They're bug
   artifacts rather than training history, so I'd remove them, but it isn't required.

   ```sql
   DELETE FROM planning.planned_sessions
   WHERE id IN (6361, 6364, 6365) AND plan_id = '2026-W49'
     AND status = 'moved' AND calendar_event_id IS NULL AND notion_page_id IS NULL;
   ```

3. **Re-run phone step 3** to confirm an approved move now carries its page cleanly. Worth doing
   before part 5.

---

# Step 1 dead end after the recovery — cause, fixes, re-render

_634 tests pass. Nothing committed. No Notion or Postgres write beyond the re-render of
`data/plans` (item 4), which touches neither._

## 1. Cause — confirmed, your diagnosis was right on both counts

`planning.plan_runs` holds the whole sequence:

| run | at | pull | replan |
| --- | --- | --- | --- |
| 93 | 20:43:35 | `2026-W49: 1 move request(s)` | `already proposed for these triggers` |
| 94 | 20:44:07 | `no edits` | `nothing to propose` |
| 95 | 20:47:04 | `no edits` | `nothing to propose` |

So a third sync you didn't mention — 20:43:35 — **did** detect the move. It acknowledged the date
(snapshot → 2026-12-05) and then the replan suppressed the proposal, because proposal 178 is
`applied` with signature `3ec7487496cceb74` and the new request produces the same signature: same
session key, same requested date. From then on the pull had nothing to detect, the replan had no
trigger, and the request was invisible to both.

Row 2073 still reads `pushed_date = 2026-12-05` against `day_date = 2026-12-02`, so
`has_pending_move` is true and the push keeps omitting the Date property — which is why Notion
still shows Dec 5. Proposal 178 has **no** `applied_baseline` (the field didn't exist), so there
was nothing to make the suppression conditional.

Two faults, exactly as you split them: the suppression rule was unconditional, and a move request
that produced no proposal left the date changed with nothing acting on it.

## 2. Fix — suppression is now conditional on the plan still matching

`Proposal.applied_baseline` records the hash of the plan an apply **produced**, written into the
proposal row when it resolves. `_suppression_reason` then distinguishes three cases:

| Last proposal, same signature | Behaviour |
| --- | --- |
| `discarded` | suppress — the owner said no |
| `applied`, `applied_baseline` == current plan | suppress — "already applied for these triggers; plan unchanged since" |
| `applied`, baseline differs **or missing** | **propose again** |

The missing-baseline case is what un-sticks proposal 178: a proposal applied before the field
existed can't be compared, so it no longer blocks a rebuild.

## 3. Fix — a move request can never end with the date left changed

Two parts.

**The request is read back from the plan, not from the run.** A pull acknowledges a date change
so it isn't re-detected, which means a later sync sees no edit at all — yet the request is still
durable state, because the snapshot's Date differs from `day_date`. `_move_requests` now merges
this run's pull with every row where `has_pending_move` is true, so a move whose first proposal
was suppressed is still live on the next sync.

**Every path that ends without a proposal reverts the move and says why.** The Notion date goes
back to the plan's date, the pending-move state is cleared, and the stage reports:

| Outcome | Stage line |
| --- | --- |
| Suppressed by a previous proposal | `move request reverted (already applied for these triggers; plan unchanged since)` |
| Requested day already past | `move request reverted (the requested day is already past)` |
| Rearrangement changes nothing | `move request reverted (the rearrangement changes nothing)` |

`nothing to propose` with a date still changed is no longer reachable — there's a test named for
exactly that.

## Tests added — 9 in `tests/test_notion_replan_stage.py`

An applied proposal suppresses while the plan is unchanged; the same triggers propose again once
the plan moves (the 2026-W49 dead end); a proposal applied without a baseline doesn't suppress;
a pending move is picked up without a fresh pull; a suppressed move resets the Notion date and
clears the pending state; a move to a past day is reverted with a reason; an empty rearrangement
reverts the move; and a move request never ends as "nothing to propose".

## 4. `data/plans` re-rendered

Was stale from 20:11 — it still carried `2026-W49-saturday-run.md` and had no
`wednesday-run.md`. Re-rendered from Postgres (live rows only; a `moved` row is history and gets
no file):

```
2026-W49-overview.md   monday-bike   tuesday-strength   wednesday-run
wednesday-swim   thursday-strength   saturday-swim   sunday-bike
```

8 files, and `saturday-run.md` is gone — `write_plan_to_disk` removes this week's leftovers.

## 5. Statements to put W49 back in a clean state — awaiting approval

Two writes, one per surface. Notion's Wed run page shows Dec 5 and row 2073 carries the pending
move; both need to read 2026-12-02.

```sql
-- Postgres: clear the pending-move state so the push owns Date again.
UPDATE planning.planned_sessions
SET notion_pushed = jsonb_set(notion_pushed, '{Date}', to_jsonb(day_date::text)),
    updated_at = now()
WHERE id = 2073 AND plan_id = '2026-W49'
  AND notion_pushed->>'Date' <> day_date::text;
```

```python
# Notion: put the plan's date back on the Wed run page (read-then-patch, one call).
#   client.update_page("42855d2c-f242-81b3-9925-c63852f84497",
#                      {"Date": {"date": {"start": "2026-12-02"}}})
```

With the fixes in place the push would correct the date on its own once the pending state is
cleared, so the Notion call is belt-and-braces; running the SQL and then a push-only would do it
in one step. Your call which.

After that, redoing step 1 should produce: pull `1 move request(s)`, replan
`proposal awaiting approval: 1 moved`, and `Move to Sat 12/05` on the Wed run row.
