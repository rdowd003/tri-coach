# Running `tri sync` without a terminal

_Phase 4 steps 2 and 3. Three triggers, two schedules._

| Trigger | What runs | When |
| --- | --- | --- |
| Menu-bar Shortcut | `tri sync` | On demand |
| Sync button in Notion (`Sync requested` on a Weeks row) | `tri sync`, through the poll job | At the next poll: 09:00, 13:00 or 19:30 |
| Sunday launchd job | `tri sync`, then `tri plan-next-week`, then a database backup | Sunday 18:00 |

There is no daily run. `tri sync` never plans a week. The Sunday job plans in a second step,
after sync, so next week is built on data that was just pulled, and then backs up the database.

**One sync at a time.** `tri sync` and `tri plan-next-week` hold a lock on
`data/locks/sync.lock`:
- A second `tri sync` prints `another sync is running` and exits 75, without a notification.
- The poll skips its tick and leaves the box ticked.
- `plan-next-week` waits up to 10 minutes for the lock.

The kernel drops the lock when the process exits, so a crashed run can't leave it held.

## Prerequisites

- **Docker Desktop must start at login** (Settings → General → Start Docker Desktop when you
  sign in). Postgres has to be up or sync aborts with a notification.
- A Garmin token in `data/tokens/` and a Google token at `config/google_token.json`. Both are
  refreshed by running the command once from a terminal — unattended runs never prompt.

## The Sunday job (`com.tricoach.sync`)

`scripts/sync.sh --plan-next-week` runs `tri sync`, `tri plan-next-week`, then
`scripts/backup_db.sh weekly`, which writes `data/backups/tri_coach-YYYY-MM-DD-weekly.sql.gz`.
A failed backup is logged in `sync.log` and posts a notification, but doesn't change the job's
exit code. Old backups are not pruned. The Shortcut and the poll never back up.

Install:

```bash
cp scripts/launchd/com.tricoach.sync.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$UID ~/Library/LaunchAgents/com.tricoach.sync.plist
launchctl enable gui/$UID/com.tricoach.sync
```

Verify:

```bash
launchctl print gui/$UID/com.tricoach.sync | grep -E 'state|last exit|runs'
launchctl kickstart -p gui/$UID/com.tricoach.sync    # run it now, same as Sunday: sync + plan + backup
tail -40 data/logs/sync.log
```

Uninstall:

```bash
launchctl bootout gui/$UID/com.tricoach.sync
rm ~/Library/LaunchAgents/com.tricoach.sync.plist
```

If the Mac is asleep at 18:00, launchd runs the job when it next wakes. If it's powered off, the
run is missed. The menu-bar Shortcut or the Notion button covers that.

## The Notion poll (`com.tricoach.notion-poll`)

At 09:00, 13:00 and 19:30 daily, and once when it's loaded, the poll runs
`scripts/notion-poll.sh`, which runs `tri notion poll`. A time missed while the Mac is asleep
runs once when it wakes:

| Situation | What happens |
| --- | --- |
| A sync is running | Tick skipped, box left ticked. No Notion call |
| Neither this week's nor next week's row is ticked | One Notion read, nothing else. No Garmin, Google or Postgres |
| Either row ticked | The ticked rows are cleared (`Sync result` = `running…`), `scripts/sync.sh` runs once, and then `Sync result` and `Last sync` get the outcome |
| Sync fails | The box stays cleared and `Sync result` says why, e.g. `failed: Postgres not reachable, is Docker running?`. `tri sync` posts the notification |
| Notion unreachable | Silent; the next tick tries again |
| Notion refuses the token or the database | A notification, at most once a day |

Install:

```bash
cp scripts/launchd/com.tricoach.notion-poll.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$UID ~/Library/LaunchAgents/com.tricoach.notion-poll.plist
launchctl enable gui/$UID/com.tricoach.notion-poll
```

Verify:

```bash
launchctl print gui/$UID/com.tricoach.notion-poll | grep -E 'state|last exit|runs|Hour|Minute'
tail -5 data/logs/notion-poll.log     # one line per tick: "… poll: idle — nothing requested (…)"
```

`RunAtLoad` is on, so the bootstrap itself writes the first line. To test the button end to end:
1. Tick `Sync requested` on this week's row in Notion.
2. Run `launchctl kickstart -p gui/$UID/com.tricoach.notion-poll`, or wait for the next poll time.
3. Within a minute `Sync result` should read `running…`. When the sync finishes, it should read
   `ok: …`.
4. `tail -40 data/logs/sync.log` shows the sync itself.

Uninstall:

```bash
launchctl bootout gui/$UID/com.tricoach.notion-poll
rm ~/Library/LaunchAgents/com.tricoach.notion-poll.plist
```

The poll needs Docker only when a box is ticked. An idle tick never touches Postgres.

## Both jobs

- **After editing a plist,** `bootout` and `bootstrap` it again: launchd caches the plist on load.
- **Moving the repo** means editing the path baked into each plist
  (`$HOME/Repositories/tri-coach/scripts/…`), or setting `TRI_PROJECT_DIR` in
  each plist's `EnvironmentVariables`.
- **Logs** are appended in `data/logs/` (gitignored), newest at the bottom:
  - `sync.log`: every sync, whichever trigger started it.
  - `notion-poll.log`: one line per poll tick.

  Each wrapper trims its own log to the last 2000 lines once it passes 1 MB, before it starts
  appending.

## The menu-bar Shortcut

1. Open **Shortcuts**, File → New Shortcut, name it **Tri Sync**.
2. Add the **Run Shell Script** action.
3. Set **Shell** to `/bin/zsh`, **Pass Input** to `to stdin`, and the script to:

   ```
   "$HOME/Repositories/tri-coach/scripts/sync.sh"
   ```

   No arguments — the Shortcut syncs only. Planning stays on the Sunday job.
4. Open the shortcut details (ⓘ in the sidebar) and tick **Pin in Menu Bar**.
5. Run it once from the Shortcuts window. macOS asks to allow shell scripts the first time;
   allow it. Nothing is shown while it runs — watch `data/logs/sync.log` or wait for a
   notification.

## Zwift workouts (`tri zwift install`)

Bike workouts reach Zwift as `.zwo` files in `~/Documents/Zwift/Workouts/4808992/` (set
`ZWIFT_WORKOUTS_DIR` in `.env` to change it). This is **run by hand, never by launchd**: macOS
blocks a launchd job from writing into Documents, and the jobs above don't have Full Disk Access.

`tri zwift install`:
1. Refuses if Zwift is running. It checks `ps -axo comm=` for `ZwiftAppSilicon`, `ZwiftApp` or
   `ZwiftLauncher-OSX`. Quit Zwift first.
2. Exports every bike workout into `data/zwift/`, versioned as `tri_<workout id>_v<N>.zwo`.
   N goes up only when the content changes, and a name is never reused. Zwift remembers deleted
   files, and an overwritten file never reaches the iPad. `data/zwift/manifest.json` records the
   versions. Don't delete it: without it, numbering restarts above whatever `tri_` files are still
   in the Zwift folder.
3. Copies new versions into the Zwift folder, then deletes `tri_*_v*.zwo` files that aren't a
   current version. Nothing else in the folder is touched: not `workouts.files`, and not your own
   builder workouts.
4. Prints `N new, N replaced, N removed, N unchanged`, then opens Zwift (`--no-open` to skip).

Open Zwift on the Mac once after an install. That is what uploads the new files. Then the iPad
shows them, after a relaunch if it was already open.

**Documents permission.** The first run asks "… would like to access files in your Documents
folder" for whichever app runs it (Terminal, iTerm, or Shortcuts). Allow it. That grants the
Documents folder only, for that app only, not Full Disk Access. If it was denied, install says so;
turn it on in System Settings → Privacy & Security → Files and Folders → (the app) → Documents
Folder.

### The Tri Zwift Shortcut

1. Shortcuts → File → New Shortcut, name it **Tri Zwift**.
2. Add **Run Shell Script**. **Shell** `/bin/zsh`, **Pass Input** `to stdin`, script:

   ```
   "$HOME/Repositories/tri-coach/scripts/zwift-install.sh"
   ```

3. ⓘ → **Pin in Menu Bar**.
4. Run it once from the Shortcuts window and allow the Documents prompt (it asks for Shortcuts).

The script appends to `data/logs/zwift-install.log`. The summary line arrives as a notification,
titled "Tri Zwift: not installed" when it refused, e.g. because Zwift was running.

## When something breaks

Sync posts a macOS notification and leaves the plan untouched. `planning.plan_runs` has a row
for every run, failed ones included:

```sql
SELECT run_at, sessions_written, summary FROM planning.plan_runs
WHERE command = 'sync' ORDER BY run_at DESC LIMIT 5;
```

| Notification | Fix |
| --- | --- |
| Garmin login needs you | `tri ingest activities -d 3` in a terminal, enter the MFA code |
| Google Calendar login needs you | `tri calendar setup` in a terminal |
| database unreachable | Start Docker Desktop, then re-run the Shortcut or tick the box again |
| tri backup: Weekly database backup failed | Check `data/logs/sync.log`; usually Docker wasn't up. Run `./scripts/backup_db.sh weekly` by hand |
| tri Notion poll needs attention | The Notion token was refused or a database id is wrong: check `NOTION_*` in `.env` and that both databases are shared with the integration |

To debug a stage without touching Garmin: `tri sync --skip-ingest`. To see what a run would
report for a past day: `tri sync --skip-ingest --as-of 2026-11-24`.

`TRI_NON_INTERACTIVE=1` forces the no-prompt behavior from a terminal, which is how to check
that an unattended run would succeed:

```bash
TRI_NON_INTERACTIVE=1 .venv/bin/tri sync
```
