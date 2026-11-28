# Running `tri sync` without a terminal

_Phase 4 step 2. Two triggers, one schedule._

| Trigger | What runs | When |
| --- | --- | --- |
| Menu-bar Shortcut | `tri sync` | On demand |
| launchd job | `tri sync`, then `tri plan-next-week` | Sunday 18:00 |

That's the whole schedule. No daily run, and no 15-minute Notion poll — the Sync button in
Notion comes with step 3.

`tri sync` never plans a week; the Sunday job plans in a second step, after sync, so next week
is built on data that was just pulled.

## Prerequisites

- **Docker Desktop must start at login** (Settings → General → Start Docker Desktop when you
  sign in). Postgres has to be up or sync aborts with a notification.
- A Garmin token in `data/tokens/` and a Google token at `config/google_token.json`. Both are
  refreshed by running the command once from a terminal — unattended runs never prompt.

## The Sunday job

```bash
cp scripts/launchd/com.tricoach.sync.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$UID ~/Library/LaunchAgents/com.tricoach.sync.plist
launchctl enable gui/$UID/com.tricoach.sync
```

Check it, run it now, remove it:

```bash
launchctl print gui/$UID/com.tricoach.sync | grep -E 'state|last exit|runs'
launchctl kickstart -p gui/$UID/com.tricoach.sync    # run immediately, same as Sunday
launchctl bootout gui/$UID/com.tricoach.sync         # unload; re-bootstrap after editing
```

The plist must be re-bootstrapped after any edit — launchd caches it on load.

Output goes to `data/logs/sync.log` (gitignored), appended, newest at the bottom:

```bash
tail -40 data/logs/sync.log
```

If the Mac is asleep at 18:00, launchd runs the job when it next wakes. If it's powered off, the
run is missed — the menu-bar Shortcut covers that.

The clone path is baked into the plist as
`$HOME/Documents/Development/Sandbox/tri-coach/scripts/sync.sh`. Moving the repo means editing
that line, or setting `TRI_PROJECT_DIR` in the plist's `EnvironmentVariables`.

## The menu-bar Shortcut

1. Open **Shortcuts**, File → New Shortcut, name it **Tri Sync**.
2. Add the **Run Shell Script** action.
3. Set **Shell** to `/bin/zsh`, **Pass Input** to `to stdin`, and the script to:

   ```
   "$HOME/Documents/Development/Sandbox/tri-coach/scripts/sync.sh"
   ```

   No arguments — the Shortcut syncs only. Planning stays on the Sunday job.
4. Open the shortcut details (ⓘ in the sidebar) and tick **Pin in Menu Bar**.
5. Run it once from the Shortcuts window. macOS asks to allow shell scripts the first time;
   allow it. Nothing is shown while it runs — watch `data/logs/sync.log` or wait for a
   notification.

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
| database unreachable | Start Docker Desktop, then re-run the Shortcut |

To debug a stage without touching Garmin: `tri sync --skip-ingest`. To see what a run would
report for a past day: `tri sync --skip-ingest --as-of 2026-11-24`.

`TRI_NON_INTERACTIVE=1` forces the no-prompt behavior from a terminal, which is how to check
that an unattended run would succeed:

```bash
TRI_NON_INTERACTIVE=1 .venv/bin/tri sync
```
