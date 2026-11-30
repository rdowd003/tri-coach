# Phase 4 step 3, part 4 — replan as a proposal

Branch `phase-4-step-3-notion`. Parts 0–3 are committed. Nothing here is coded yet.

## What triggers a proposal

Anything in the sync window (this week and next) that makes the remaining days wrong:

| Trigger | Where it comes from |
| --- | --- |
| A session is `skipped` | reconcile, or a Status edit pulled from Notion |
| A `Date` changed in Notion | `report.move_requests`, already carried by the pull |

A `moved` row is **not** a trigger: it's the record of a replan that already happened.

## Building the proposal

Reuse the existing replan machinery rather than a second scheduler — `commands/replan.py`
already has the pieces, and they're module-level:

```
_reconstruct(stored, lookup)      StoredSession -> PlannedSession
available_days_from(config, …)    day pool, rest day reserved
remaining_targets(full, locked)   net completed quality/bricks out
diff_plans(old, new, as_of)       moved / added / dropped / changed
```

Flow per week: load the stored plan → lock the completed sessions → pin any move-requested
session on its **new** day → `build_week(as_of=today, locked_sessions=…)` → `diff_plans`.

**Verified, since the spec flagged it as unknown:** `locked_sessions` does pin a *future*
session. A run pinned to Thursday survived on Thursday with no duplicate, and its duration was
charged against the week's budget.

**Flagged, found while verifying:** pinning a session onto Tuesday or Thursday **silently drops
that day's strength class**. `_drop_unplaceable` treats a locked anchor as owning the day, so the
strength slot is discarded. "Strength classes stay as configured" is a standing instruction, so
the proposal will:

- place a pinned session in the **`pm` slot** when the target day already holds strength, so both
  survive, and
- say so in the proposed text when that isn't possible (an evening hard block on Tue/Thu), e.g.
  `Move to Thu 12/03 — drops Strength · Lower Body`.

## Storing it

One row in `planning.replan_proposals`, nothing written to `planned_sessions`:

| Column | Content |
| --- | --- |
| `plan_id`, `as_of` | the week and the day the proposal was computed from |
| `proposal` | JSONB: `{"sessions": [...], "diff": {...}, "baseline": "<hash>", "texts": {...}}` |
| `summary` | one line for the CLI and the week's `Sync result` |
| `status` | `awaiting` → `applied` / `discarded` |

`sessions` is the full arrangement (day, date, slot, sport, workout id, strength class, flags,
note) so applying it later replays a decision rather than recomputing one on volume that has
since moved. `baseline` is a hash of the current plan (session key, date, workout, status) — a
mismatch at approval time means the plan changed underneath and the proposal is stale.

The partial unique index allows one `awaiting` row per week, so a new trigger resolves the
existing proposal first (discarded, superseded) rather than queueing a second.

## What the owner sees

**Per affected Sessions row**, in `Proposed change`, plain words:

| Diff | Text |
| --- | --- |
| moved | `Move to Thu 12/03` |
| dropped | `Drop` |
| changed workout | `Swap to Z2 — 45 min` |
| added | *no row to write on* — see below |

An added session has no `planned_sessions` row and therefore no Notion page until the proposal is
applied, so it can't carry text. Additions go in the week's `Sync result` and the CLI line
(`+ Sat swim · Easy recovery — 1500`). Creating the page early would show a session in the week
view that hasn't been approved.

**On the week row:** `Replan` → `Awaiting approval`. Nothing else about the week changes.

## Approval, and the discard problem

Checked at the start of the replan stage, before any new proposal is built:

| Observed | Action |
| --- | --- |
| `Approve replan` ticked + proposal awaiting + baseline matches | **Apply.** `save_plan`, `mark_moved` the dropped/relocated rows, `retire_stale_sessions`, re-render the markdown, then `Replan` → `Applied`, untick the checkbox, clear every `Proposed change`. The calendar and Notion pushes in stage 6 then carry the new plan |
| `Replan` select set to `Discarded` by the owner | **Discard** + clear text |
| Baseline no longer matches | **Discard** + clear text, summary says the plan changed underneath |
| `as_of` is in the past (a week rolled over) | **Discard** as stale |
| `Approve replan` ticked but nothing awaiting | Untick it; nothing else |
| Otherwise | Leave `Awaiting approval`, write no text again |

**Item 4 needs a change of control, and here's why.** "If I untick" is only observable if a sync
saw the box ticked and *didn't* apply — and a seen tick always applies, so that state is nearly
unreachable. A tick-and-untick between two syncs leaves no trace at all.
`plan_weeks.approve_replan_last_seen` is kept for the one real case (a sync saw the tick but the
apply failed), but the **primary discard control is the `Replan` select** — the owner sets it to
`Discarded`. That option already exists in the schema. If you'd rather have a dedicated
`Reject replan` checkbox, say so and I'll use that instead; a checkbox is a cleaner phone target
than a select.

Applying is idempotent: `status` moves to `applied` in the same transaction as the plan write, so
a second sync finds nothing awaiting.

## Item 5 — the past-session conflict, three options

The problem: the owner sets a past session back to `Planned`; the pull applies it at stage 2;
reconcile at stage 3 sees a past `planned` row with no matching activity and marks it `skipped`
again. "Notion owns Status" loses for that one transition.

| Option | Cost | |
| --- | --- | --- |
| **A. Refuse the transition** — the pull doesn't apply `Planned` on a past session; it reports `ignored: a past session can't return to Planned — set Done if you did it, Skipped if you didn't` | No schema change, no new state. One owner transition is refused instead of silently reverted. Contradicts the letter of "Notion owns Status", but the owner's actual intent is expressible in the two statuses that do stick | **recommended** |
| **B. `status_source` column** (migration 009) — reconcile skips rows whose status came from Notion | A migration, plus a lifetime question: a frozen row never gets an activity attached automatically, so if the session is later done it needs a tag or a manual fix. Full semantics, more machinery, a new way to be wrong | |
| **C. Exemption inside `notion_pushed`** — record `{"_owner_planned": true}` alongside the snapshot | No migration, but reconcile starts reading a Notion-shaped column: a layering smell that will confuse the next reader | |

**Recommendation: A**, implemented as one condition in `pull.apply_edits` plus a reported line.
It makes the system's position explicit rather than quietly fighting the owner. B stays available
if the full semantics matter later.

## Files

| File | Change |
| --- | --- |
| `src/tri/notion/proposals.py` | **New.** Build, text, baseline hash, apply, discard — the pure parts separated from I/O |
| `src/tri/planner/plan_store.py` | `save_proposal`, `resolve_proposal`, reuse of `load_awaiting_proposal` |
| `src/tri/notion/sessions.py` | `write_proposed_change` / `clear_proposed_change` for a set of rows |
| `src/tri/notion/weeks.py` | `set_replan_state` already exists; used for all four transitions |
| `src/tri/commands/sync.py` | `stage_replan` becomes real: resolve first, then build. Reads the week flags via the pull stage so the flags are fetched once |
| `src/tri/notion/pull.py` | Option A: refuse `Planned` on a past session, report it |

## Tests, all mocked

Proposal: built from a skip; built from a move request; a pinned future session survives;
a pin onto a strength day keeps strength by using the pm slot; `planned_sessions` is untouched;
one awaiting row per week (a new trigger supersedes); text wording for move / drop / swap;
additions reported but not written to Notion.

Approval: applies only when ticked; the plan matches the proposal afterwards; `Replan` → Applied
with the checkbox and texts cleared; a second sync is a no-op; discard on the `Discarded` select;
discard when the baseline changed; discard when stale; a tick with nothing awaiting just unticks.

Part 3 conflict: a past session set to `Planned` is refused and reported; `Done` and `Skipped`
still apply; a *future* session set back to `Planned` is applied normally (reconcile never touches
future rows).

## Phone test script

Each step is one edit on the phone, then `tri sync --skip-ingest` (no Garmin contact). W49 is
`2026-W49`, the week of Nov 30.

**1. Create a proposal from a move.**
In Sessions, open `Wed · Run · Easy Z2 — 30 min` and change `Date` to **Thu Dec 3**.

```
✓ notion pull — 2026-W49: 1 move request(s)
✓ replan — proposal awaiting approval: 1 moved — Wed run → Thu 12/03
✓ notion push — 2026-W49: 0 created, 10 updated
```

In Notion: that row's `Proposed change` reads `Move to Thu 12/03`, any row the rearrangement
displaces carries its own text, and the week's `Replan` is `Awaiting approval`. The run's `Date`
still shows **Thu Dec 3** (the push leaves a pending move alone) while the plan still has it on
Wednesday.

**2. Confirm nothing drifts.** Change nothing; sync again.

```
✓ notion pull — no edits
✓ replan — proposal awaiting approval (unchanged)
```

No new text, no second proposal.

**3. Approve it.** Tick `Approve replan` on the W49 week row; sync.

```
✓ replan — applied: 1 moved, 0 added, 0 dropped
✓ calendar push — 2026-W49
✓ notion push — 2026-W49: 1 created, 10 updated
```

In Notion: `Replan` is `Applied`, `Approve replan` is unticked, every `Proposed change` is empty,
and the run row now sits on Thursday as part of the plan. The old Wednesday row reads `Moved`.

**4. Discard one.** Set `Sat · Swim · Easy recovery — 1500` `Status` to **Skipped**; sync (a
proposal appears). Then set the week's `Replan` to **Discarded** and sync again.

```
✓ replan — proposal discarded by owner
```

Texts cleared, plan untouched, the skipped session stays skipped.

**5. The refused transition (item 5, option A).** Set a *past* session's `Status` back to
**Planned**; sync.

```
✓ notion pull — 2026-W49: 1 edit ignored (past session can't return to Planned)
```

The row is left as it was; the line tells you to use Done or Skipped.

## Out of scope

No automatic replans (the config flag comes later), no Garmin workout push (step 4), no new
Notion properties — `Proposed change` and `Replan` already exist. Nothing is committed or pushed.
