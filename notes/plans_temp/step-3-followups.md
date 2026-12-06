# Step 3 follow-ups

_Branch `step-3-followups` from `main`. Not committed._

## Plan

1. **Poll schedule.** `com.tricoach.notion-poll.plist`: `StartInterval 900` → `StartCalendarInterval`
   array of three dicts (09:00, 13:00, 19:30), `RunAtLoad` kept. Replace "15 minutes" / "15-minute"
   wherever it describes the poll: both plist comments, `notes/SYNC-SETUP.md` (trigger table row,
   section intro, verify grep → match the calendar entries instead of `run interval`), `CLAUDE.md`,
   `src/tri/commands/notion.py`, plus the same wording in `scripts/notion-poll.sh`,
   `src/tri/runlock.py`, `src/tri/notion/weeks.py`, `tests/test_notion_poll.py`,
   `notes/PHASE-4-SPEC.md`, `PROJECT-STATE.md`. README has no mention today. Historical records
   (`docs/step3-notes.md`, older files in `notes/plans_temp/`) stay as written.
   `tests/test_launch_scripts.py` asserts `StartInterval == 900`; rewrite it for the three times.
2. **Sunday backup.** In `scripts/sync.sh`, inside the `--plan-next-week` branch, after
   `plan-next-week`: run `scripts/backup_db.sh weekly` (the tag the old manual routine used).
   Output goes to `sync.log` like everything else; on failure log a line and post a notification
   via `osascript`. `sync`/`plan` exit codes unchanged. No pruning. Tests in `tests/test_schedule.py`:
   fake `backup_db.sh` and a fake `osascript` on `PATH` (so the suite never posts a real
   notification); assert backup runs only with `--plan-next-week`, after planning, and that a
   failing backup notifies but leaves the exit code alone.
3. **bootstrap.sh:** `uv venv --python 3.12`.
4. **Docs:** PHASE-4-SPEC step 3 rewritten from `docs/step3-notes.md`; PROJECT-STATE facts;
   README day-to-day section.
5. `pytest tests/ -q`, then a summary below.

## Summary

_Done on `step-3-followups`. Not committed or pushed. `pyproject.toml`, `config/athlete.yaml` and
`docker-compose.yml` were not touched._

### Files changed

| File | Change |
| --- | --- |
| `scripts/launchd/com.tricoach.notion-poll.plist` | `StartInterval 900` → `StartCalendarInterval` at 09:00, 13:00, 19:30. `RunAtLoad` kept. Comment updated. `plutil -lint` OK |
| `scripts/launchd/com.tricoach.sync.plist` | Comment only |
| `scripts/sync.sh` | `--plan-next-week` runs `scripts/backup_db.sh weekly` after planning. On failure: `--- backup FAILED` in `sync.log` plus an `osascript` notification. Exit codes unchanged |
| `scripts/bootstrap.sh` | `uv venv --python 3.12` |
| `scripts/notion-poll.sh`, `src/tri/commands/notion.py`, `src/tri/notion/weeks.py`, `src/tri/runlock.py` | Comments and docstrings: no more "15-minute". No behaviour change |
| `tests/test_launch_scripts.py` | Plist test asserts the three calendar entries and `RunAtLoad` |
| `tests/test_schedule.py` | Fake `backup_db.sh` and a fake `osascript` on `PATH` in the temp project, so tests never post a notification. The Sunday path now expects the backup call. New test: a failing backup notifies and logs but exit is 0. The Shortcut path still asserts sync alone |
| `tests/test_notion_poll.py` | Docstring |
| `notes/SYNC-SETUP.md` | Trigger table, Sunday job section (backup), poll section intro, verify grep now `'state|last exit|runs|Hour|Minute'`, a row for the backup notification |
| `notes/PHASE-4-SPEC.md` | Step 3 rewritten as built. Step 2's trigger line and ingest line updated. "Steps 1 to 3 are done" |
| `PROJECT-STATE.md` | Both jobs and the Shortcut installed and working (2026-12-05), `>=0.3.21`, repo path, refused back-to-Planned (run #164) as a settled decision, poll schedule, Sunday backup, test count 713 |
| `README.md` | Day-to-day section: Notion flow instead of the manual Sunday routine. Backups section comment says the Sunday job makes the weekly one |
| `CLAUDE.md` | Scheduling line: new poll times, Sunday backup |

History left as written: `docs/step3-notes.md` and the older files in `notes/plans_temp/` still
say 15 minutes.

### Tests

`pytest tests/ -q` with Postgres up: **713 passed** (712 before, plus one backup-failure test).

### Reinstall the poll job

launchd caches a plist on load, so the poll has to be booted out and bootstrapped again:

```bash
cd ~/Repositories/tri-coach
launchctl bootout gui/$UID/com.tricoach.notion-poll
cp scripts/launchd/com.tricoach.notion-poll.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$UID ~/Library/LaunchAgents/com.tricoach.notion-poll.plist
launchctl enable gui/$UID/com.tricoach.notion-poll
launchctl print gui/$UID/com.tricoach.notion-poll | grep -E 'state|last exit|runs|Hour|Minute'
tail -3 data/logs/notion-poll.log    # RunAtLoad writes a fresh idle line
```

The Sunday job needs no reinstall. Its plist only changed in a comment, and it calls
`sync.sh`, which is read on every run.

### Flagged

- `backup_db.sh` uses `set -o pipefail`, so a failed `pg_dump` exits nonzero. But `gzip` has
  already created the output file, so a failed run leaves a small, invalid
  `tri_coach-YYYY-MM-DD-weekly.sql.gz` that looks like a real backup. I left `backup_db.sh`
  unchanged. The SYNC-SETUP troubleshooting row says to delete it. If you want, a fix is to dump
  to a temp file and `mv` it into place only on success.
- `backup_db.sh` calls `docker compose` by name. Under launchd it relies on the `zsh -lc` login
  PATH to find `docker`. The first Sunday run will show whether that works; a failure would show
  up as the backup notification.

## Follow-up: atomic backup (2026-12-06)

- `scripts/backup_db.sh` dumps to `$OUTFILE.partial` and renames it to `$OUTFILE` only when both
  `pg_dump` and `gzip` succeed (pipefail inside an `if`). On failure it prints an error to stderr
  and exits 1. A `trap … EXIT` removes the `.partial` file on every exit path, including an
  interrupt. This resolves the first flagged item above.
- `notes/SYNC-SETUP.md`: the backup troubleshooting row no longer says to delete an invalid file.
- `tests/test_launch_scripts.py`: two tests run a copy of the script in a temp project with a
  fake `docker` first on `PATH`. A failing `docker` leaves no `tri_coach-*.sql.gz` and no
  `.partial` file. A succeeding one produces the renamed `-weekly.sql.gz` with the dumped content.
- `PROJECT-STATE.md` test count is now 715.
- `pytest tests/ -q` with Postgres up: **715 passed**.
