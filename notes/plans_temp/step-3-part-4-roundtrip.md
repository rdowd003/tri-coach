# Test C — the crossed run pages

Moving the run Sat → Wed and approving printed `applied: 1 moved`, but the two run pages swapped
identities. 648 tests pass with the fixes below. **Nothing has been synced or written** — the one
command I'd like to run is in §1, and the recovery statements in §5 need approval.

## Observed

| page | title | Session ID | Status | Date |
| --- | --- | --- | --- | --- |
| `…b84497` (the one you edited) | Sat · Run · Easy Z2 — 30 min | `765842u` | Moved | 2026-12-02 |
| `…84122` (old Recovery jog) | Wed · Run · Easy Z2 — 30 min | `xqbekfy` | Planned | 2026-12-05 |

Each page carries the other's identity. Postgres and `data/plans` are correct.

## 1. The inventory I'd like to confirm it with

```
docker compose exec -T postgres psql -U tri -d tri_coach \
 -c "SELECT id, day, time_of_day, status, session_key, short_id, notion_page_id,
            notion_pushed->>'Date' AS pushed_date, notion_pushed->>'Status' AS pushed_status
     FROM planning.planned_sessions
     WHERE plan_id = '2026-W49' AND sport = 'run'
     ORDER BY day_date, time_of_day;" \
 -c "SELECT id, status, created_at::timestamp(0), resolved_at::timestamp(0), summary,
            proposal->'carries' AS carries, proposal->>'signature' AS signature,
            proposal->>'applied_baseline' AS applied_baseline
     FROM planning.replan_proposals
     WHERE plan_id = '2026-W49' ORDER BY id DESC LIMIT 2;"
```

## 2. Cause — the carry resolved its source row by a key two rows share

Read from the code; the query above would confirm the row ids.

`pr.apply` resolved a carry's source like this:

```python
before = {s.session_key: s for s in plan_store.load_plan(plan_id)}   # ← ambiguous
old = before.get(carry["from_session_key"])
```

`session_key` is `plan_id-day-sport` — **no slot**. Test B had put the run on Saturday while the
superseded `sat pm` row from the original replan was still there, so two rows carried
`2026-w49-saturday-run`. `load_plan` orders by `day_date, time_of_day`, so `pm` came last and
**won the dict** — the carry moved the *old* row's leftover page (`…84122`) instead of the page
you had edited (`…b84497`).

What followed from that single mis-resolution:

1. The live Wednesday row received `…84122`; the row left on Saturday kept `…b84497`.
2. The push wrote each row's identity onto the page it now held — hence the swap. Both dates were
   omitted because each row had a pending move, so each page kept the date it already showed:
   `…b84497` kept your 12-02, `…84122` kept the old 12-05.
3. Test B had already left two pages carrying `765842u` (the push had stamped that id onto
   `…b84497`), which is the duplicate-Session-ID state that made step 2 possible.

This is the same root cause as the original crash — `session_key` and `short_id` ignore the slot —
in the one place I hadn't fixed: the carry's own lookup.

## 3. Fixes

| | Fix |
| --- | --- |
| 1 | **A carry identifies its source row by id.** `from_session_id` is stored on the carry, with `(session_key, time_of_day)` as a fallback for proposals written before this. No key lookup can pick the wrong row. |
| 2 | **`before` is keyed on `(session_key, time_of_day)`** for that fallback, so even the old path is unambiguous. |
| 3 | **`carry_notion_link` reports the page it displaces.** It returns `(carried, displaced)`: if the destination already held a page, the moved session's page wins and the displaced one is handed back for archiving instead of being silently orphaned. |
| 4 | **A row never adopts a page another row holds.** `find_page_by_session_id` takes an `exclude` set — the page ids this week's rows already own — and fetches several matches so an excluded page can't hide a usable one. This is your item 2 directly: a live row can't take the moved session's page while that session still owns it. |
| 5 | **Archiving widened** (your item 3, below). |

## 4. Your item 3 — yes, and here is the exact rule

Archiving every `Moved` page the moment its session has a live replacement is the right call, and
I've implemented a slightly sharper version of it, because "has a live replacement" is hard to
read off a page but "shadows a live Session ID" is exact. `archive_superseded` now trashes, from
one query over the week:

1. **A `Moved` page no row points to** — a leftover whose row was deleted or whose page was
   carried away.
2. **An unreferenced page whose `Session ID` a referenced page also carries** — a shadow, trashed
   even if its Status still reads `Planned`, because that is precisely what the push can adopt.

Never touched: a page a row points to (so a superseded session that still owns its page stays
visible as history), and an unreferenced `Planned` page that shadows nothing — that may be a page
you made yourself, and guessing about it is the wrong kind of tidy.

Net effect: two non-trashed pages can no longer share a `Session ID`, which is the invariant you
were after. The deeper alternative — putting the slot into `short_id` — still isn't worth it: it
would change every session code and invalidate the `[id:p…]` tags already in Garmin.

## 5. Recovery statements for the crossed pages — awaiting approval

The two pages need their identities swapped back. The cleanest route is to let the push do it:
give each row the page that belongs to it, then push.

```sql
BEGIN;

-- The page you edited belongs to the live Wednesday run.
UPDATE planning.planned_sessions
SET notion_page_id = NULL, notion_pushed = NULL, updated_at = now()
WHERE plan_id = '2026-W49' AND notion_page_id IN
      ('42855d2c-f242-81b3-9925-c63852f84497', '42855d2c-f242-812e-b3c6-e42800a84122');

UPDATE planning.planned_sessions
SET notion_page_id = '42855d2c-f242-81b3-9925-c63852f84497', updated_at = now()
WHERE plan_id = '2026-W49' AND sport = 'run' AND status = 'planned'
  AND day_date = DATE '2026-12-02';

-- Expect: one run row holding b84497, no row holding 84122.
SELECT id, day, time_of_day, status, short_id, notion_page_id
FROM planning.planned_sessions
WHERE plan_id = '2026-W49' AND sport = 'run' ORDER BY day_date, time_of_day;

COMMIT;
```

Then a **push-only** run (no ingest, no pull, no replan). With the fixes in place it will:

- rewrite `…b84497` as `Wed · Run · Easy Z2 — 30 min`, `xqbekfy`, Planned, 2026-12-02;
- find `…84122` unreferenced and shadowing a live `Session ID`, and **trash it**.

If you'd rather not have the push decide, the alternative is two direct page patches plus one
`in_trash` call; the SQL route exercises the fixed path, which is what I'd prefer to verify.

## 6. Tests added

`tests/test_notion_replan_stage.py`

- **`test_a_move_there_and_back_keeps_one_page`** — your item 4. Moves the run A → B → A through
  the full propose/approve/apply cycle and asserts: the page follows the session both ways, it is
  **the same page id throughout**, exactly one row owns it at the end, that row is `planned`, and
  the properties the push would write describe Wednesday, the right date and `Planned`. It tracks
  the *page*, not "the run" — a sparse week also gets gap-filling runs added, which is what made
  my first version of this test pick the wrong row.
- **`test_the_round_trip_leaves_no_second_page_to_adopt`** — after the round trip no superseded
  run row holds a page, so nothing can be adopted through the shared `Session ID`.

`tests/test_notion_slot_moves.py` (archiving and adoption)

- a shadowing page is trashed even when its Status reads `Planned`, while the live page is kept;
- an unreferenced `Planned` page that shadows nothing is left alone;
- a row without a page skips pages other rows own, and adopts none when every match is taken;
- the push creates a fresh page rather than taking the one a `moved` row still holds.

`tests/test_notion_proposals.py`

- `carry_notion_link` reports the displaced page instead of losing it silently.

---

# Recovery results

_Run 2026-11-29. Inventory → preconditions checked → recovery SQL → push only (no ingest, no
pull, no replan). Nothing committed._

## 1. Inventory — diagnosis confirmed

| id | day | slot | status | short_id | page | pushed date |
| --- | --- | --- | --- | --- | --- | --- |
| 2073 | wednesday | am | **planned** | `xqbekfy` | **…84122** (wrong page) | 2026-12-05 |
| 7847 | saturday | am | moved | `765842u` | **…b84497** (the page you edited) | 2026-12-02 |
| 2078 | saturday | pm | moved | `765842u` | — | — |

Proposal 413 (`applied: 1 moved`) carries
`{"from_session_key": "2026-w49-saturday-run", "to_day": "wednesday", …}` and **no
`from_session_id`** — written before the fix. Rows 7847 and 2078 both carry that session key, and
`load_plan` orders am before pm, so the pm row won the dict and the carry moved *its* leftover
page. Exactly the mechanism in §2.

Preconditions were as described: one planned run row on 2026-12-02, holding the wrong page, with
the edited page on a moved Saturday row. Proceeded.

## 2. Recovery SQL

`UPDATE 2` (both page links cleared), `UPDATE 1` (the edited page given to row 2073):

| id | day | slot | status | short_id | page |
| --- | --- | --- | --- | --- | --- |
| 2073 | wednesday | am | planned | `xqbekfy` | …b84497 |
| 7847 | saturday | am | moved | `765842u` | — |
| 2078 | saturday | pm | moved | `765842u` | — |

## 3. Push

```
✓ Calendar: 0 created, 7 updated, 0 deleted
✓ notion push — 2026-W49: 0 created, 9 updated, 1 superseded page(s) archived
```

## 4. Report

**Page `…b84497` — the one you edited:**

| | |
| --- | --- |
| title | `Wed · Run · Easy Z2 — 30 min` |
| Session ID | `xqbekfy` |
| Status | `Planned` |
| Date | 2026-12-02 |
| in trash | no |

**Page `…84122` — the leftover: `in_trash = True`.** Archived by the push as a shadow — it was
unreferenced and carried `xqbekfy`, the same Session ID as a referenced page. (Its stale content
is still visible in the trash, showing why it had to go: `Wed · Run`, `xqbekfy`, Date 2026-12-05.)

**Calendar: 0 created, 7 updated, 0 deleted.** Nothing to create or delete — every live session
already had an event and the superseded rows had none, so the run only refreshed the seven events
that exist. The Friday rest day never gets one.

**The database as a whole:** 9 live pages, **no duplicate Session IDs**, 8 showing `Planned` for
the 8 live sessions and one showing `Moved` (`fv5jy75`, the Sunday swim superseded before any of
these tests).

| Session ID | date | status | title |
| --- | --- | --- | --- |
| `h25pe4q` | 2026-11-30 | Planned | Mon · Bike · Z2 — 45 min |
| `vk7ue9y` | 2026-12-01 | Planned | Tue · Strength · Upper Body |
| `v3xkayr` | 2026-12-02 | Planned | Wed · Swim · Short recovery — 1000 |
| `xqbekfy` | 2026-12-02 | Planned | Wed · Run · Easy Z2 — 30 min |
| `56y4k3d` | 2026-12-03 | Planned | Thu · Strength · Lower Body |
| `hjnqnbw` | 2026-12-04 | Planned | Fri · Rest |
| `hj9qxt4` | 2026-12-05 | Planned | Sat · Swim · Easy recovery — 1500 |
| `nhkb3n9` | 2026-12-06 | Planned | Sun · Bike · Z2 endurance — 60 min |
| `fv5jy75` | 2026-12-06 | Moved | Sun · Swim · Short recovery — 1000 |

The crossing is undone and the invariant you asked for holds: no two live pages share a Session
ID. Worth noting the two Saturday run rows (7847, 2078) remain in Postgres as `moved` with no
pages — correct history, invisible in Notion, and harmless to a future push now that a page-less
moved row is never looked up.
