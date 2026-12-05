# Phase 4 step 3, part 5: the 15-minute Notion poll

Branch `phase-4-step-3-notion`. Parts 0–4 are committed (`4c4d739`). Nothing here is coded yet.
Four questions at the end need an answer before I start.

## What already exists

- `weeks.requested_syncs()` makes one query for every ticked row. It has **no week filter**,
  so it would pick up a stale tick on an old week. I'll replace it.
- `weeks.clear_sync_request()` unticks the box and writes `Last sync` and `Sync result`. It writes
  `Last sync` as a bare date, while the push writes an aware datetime (see `sync._local_now`).
  I'll change it to the datetime so the two writers agree.
- `scripts/sync.sh` already pins the project directory, the venv, the log and
  `TRI_NON_INTERACTIVE`. The poll calls it unchanged.
- No lock exists anywhere. Two syncs can run at once today.

## The command: `tri notion poll`

A new `notion` sub-app in `src/tri/commands/notion.py`, registered in `cli.py`. One tick goes
through these steps:

| # | Step | Contacts |
| --- | --- | --- |
| 1 | Notion not configured → log one line, exit 0 | nothing |
| 2 | Sync lock held (see below) → log `sync running, skipped`, exit 0. The box stays ticked | nothing |
| 3 | **One query** on the Weeks data source: `Sync requested = true AND (Week starts_with <this week's plan_id> OR starts_with <next week's>)` | Notion, 1 read |
| 4 | Notion unreachable (network error, timeout, 5xx/429 after the client's retries) → log, exit 0, no notification | — |
| 5 | Nothing ticked → log `nothing requested`, exit 0 | — |
| 6 | Ticked → run `scripts/sync.sh` (no args) as a subprocess, with `TRI_NON_INTERACTIVE=1` and a 30-minute timeout | Garmin / Google / Postgres, through sync |
| 7 | Read the outcome: the newest `plan_runs` row with `command = 'sync'` and `run_at` ≥ the tick's start. Its `summary` already reads `FAILED at ingest; …` on failure. If there is no row, use `sync.sh exited N, see data/logs/sync.log` | Postgres |
| 8 | Clear every ticked row among the two: untick, `Last sync` = now in the athlete's zone, `Sync result` = `ok: …` / `failed: …`, truncated to 1800 characters | Notion, 1 write per ticked row |

The Weeks data source id comes from `NOTION_WEEKS_DS_ID` in `.env`, which is set. Discovery
would cost a second read, so if the variable is missing the poll falls back to discovery and logs
a warning.

**Today's date** is `date.today()`, the same as `tri sync`. "This week and next" is
`sync._sync_window`, so the poll and the push always agree on which two rows they mean.

**Import isolation.** On the idle path (steps 1–5), the poll imports only settings, the Notion
client, `weeks` and the lock helper. `tri.db.get_engine`, the Garmin client and the Google
calendar auth are never called. The database engine is already created lazily, so importing
`tri.cli` doesn't connect. A test checks both.

**Notifications.** `tri sync` already posts a notification when it fails, and the auth layer
posts one for MFA or a Google login. The poll doesn't repeat those. It notifies only for its own
failures: `sync.sh` missing or timed out, or the sync ran but the result couldn't be written back
to Notion (step 8).

## The lock

The rule is "a sync already running (the Sunday job, the Shortcut or a manual run) → skip the
tick". The Shortcut and the Sunday job go through `sync.sh`, but a manual `tri sync` doesn't. So
the lock lives in Python, in `tri sync` itself:

- New `src/tri/runlock.py`: `fcntl.flock` on `data/locks/sync.lock`. The kernel releases it
  when the process dies, so a crash can't leave a stale lock.
- `sync_cmd` takes the lock without waiting. If it's held, `tri sync` prints
  `another sync is running`, exits **75** (`EX_TEMPFAIL`) and doesn't notify. That's quiet for
  the poll, and a manual run sees the message.
- The poll's step 2 tests the lock and releases it straight away. A sync could still start
  between that test and step 6. Then `sync.sh` returns 75, the poll treats the tick as skipped
  and the box stays ticked (see question 1 for how).

## The plist: `scripts/launchd/com.tricoach.notion-poll.plist`

- Same shape as `com.tricoach.sync.plist`: `zsh -lc`, `$HOME`-relative path,
  `TRI_NON_INTERACTIVE=1`, `ProcessType Background`.
- `StartInterval 900`, `RunAtLoad true` (an idle tick is harmless).
- launchd never starts a second copy of a job while one is running, so a slow sync can't stack
  ticks.
- It runs a new wrapper, `scripts/notion-poll.sh`. This is a copy of `sync.sh`'s setup (cd, venv
  check, non-interactive) that appends to `data/logs/notion-poll.log` and runs
  `tri notion poll`. The sync it triggers still logs to `sync.log`.

## Docs

- **`notes/SYNC-SETUP.md`:**
  - The trigger table becomes three triggers and two schedules.
  - The setup becomes one section per job, each with install (`cp` + `bootstrap` + `enable`),
    verify (`launchctl print`, `kickstart -p`, the log tail, and how to tick the box to test) and
    uninstall (`bootout` + `rm`).
  - A note that the poll needs Docker running only when a box is ticked.
  - I won't run `launchctl`.
- **`com.tricoach.sync.plist`:** a comment-only edit. Its header comment still says "no Notion
  poll".
- **`PROJECT-STATE.md`:** step 3 marked done, and the poll added under "Sync triggers". That
  entry said "no 15-minute Notion poll until step 3 needs one", so this is the change it
  anticipated, not a reversal. The test count is updated too.
- **`docs/step3-notes.md`:** a part 5 section.

## Tests (all mocked, no live Notion writes)

All of them use a fake Notion client that counts calls, a fake `sync.sh` runner and a fake
notifier. The conftest network guard stays on.

1. **Idle:** exactly 1 Notion call (a query), no writes, and the runner is never called. `tri.db.get_engine`,
   the Garmin client factory and the Google credentials loader are all patched to raise, to
   prove they aren't touched.
2. **Filter:** the query filter names this week's and next week's plan ids and the checkbox, and
   nothing else. A Sunday `as_of` still means the week running today plus next week.
3. **Ticked this week only / next week only / both:** the runner is called once. Every ticked row
   gets the untick, `Last sync` and `Sync result` in its write.
4. **Sync fails** (the runner returns 1, `plan_runs` row `FAILED at ingest; …`): the box is still
   cleared, `Sync result` starts `failed:` and carries the reason, and the poll doesn't notify.
5. **Notion unreachable** at the query (URLError, a 503 after retries): exit 0, no notification,
   the runner is never called.
6. **Lock held:** no Notion call and no runner call. `sync_cmd` with the lock held exits 75
   without notifying. A runner that returns 75 leaves the box ticked.
7. **Timeout or missing `sync.sh`:** the box is cleared, the failure is written, and the poll
   notifies once.
8. **The lock itself** (on a real file in `tmp_path`): a second holder can't take it, and a
   process that exits releases it.
9. `weeks.clear_sync_request` writes an aware datetime.

## Open questions

**1. Clear the box before the sync or after?** The brief says run, then clear. That has two
gaps:
- If Notion fails at the final write, the box stays ticked, and the next tick pulls from Garmin
  again. That repeats every 15 minutes until Notion is back.
- A tick the owner makes while the sync is running is wiped by the final clear.

*Recommendation:* clear first (untick, `Sync result` = `running…`), then run, then write the
outcome. If the run loses the lock race (exit 75), the poll ticks the box again. If you want it
literally as written, I'll clear afterwards and accept both gaps.

**2. Should `tri plan-next-week` also take the lock?** The Sunday job runs sync and then
plan-next-week. With the lock only in `tri sync`, a poll tick can start a sync while next week is
being planned. Both would then write next week's rows, in Postgres and in Notion. *Recommendation:*
yes. It waits up to 10 minutes for the lock rather than failing, so a poll-triggered sync never
costs the Sunday plan.

**3. Notion refusing the token (401/403) or a missing data source (404).** These are config
errors, not "unreachable". Retrying won't fix them, and staying quiet means the Sync button just
stops working. *Recommendation:* notify, but at most once a day, using a stamp file in
`data/logs/`. Otherwise I'll treat them like unreachable and stay quiet.

**4. Logging idle ticks.** One line every 15 minutes is about 96 lines a day in
`notion-poll.log`. *Recommendation:* log them. It's the simplest way to confirm the job is alive,
and the file stays small. The alternative is to log only ticks that did something and rely on
`launchctl print` for liveness.

## Out of scope

No Notion schema changes. The `Sync requested` checkbox exists; a Notion button that ticks it is
yours to add. No change to the Sunday schedule or to what `tri sync` does, apart from the lock.
No edits to `pyproject.toml`, `athlete.yaml` or `docker-compose.yml`. Nothing committed or pushed.
