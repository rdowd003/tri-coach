# tri-coach

A self-service triathlon training system. Pulls data from Garmin Connect, computes training load,
generates structured weekly plans as Markdown, and (eventually) pushes workouts back to your watch.

Built for a single athlete (me). Single source of truth for thresholds, schedule, races, and constraints
is `config/athlete.yaml`. No login screens, no SaaS, no monthly fee.

---

## Status

**Working now (Phases 1 to 3, partial):**
- Pull activities, daily wellness and .fit files from Garmin (incl. subjective Feel / RPE / notes)
- Compute TSS per activity, daily load, CTL / ATL / TSB per sport, weekly summaries, analytics mart
- 84-workout library (swim / bike / run / tests / club placeholders) in YAML
- Periodizer + scheduler + renderer generates Markdown weekly plans respecting constraints
- Plans stored in the `planning` schema, with `tri replan` for mid-week changes
- Google Calendar push of sessions, and `[free]` / `[blocked]` day read-back
- Plan-to-actual matching via `[id:p...]` tags in Garmin activity notes
- Manual body weight logging via CLI, DB backup script

**Next (Phase 4, see `notes/PHASE-4-SPEC.md`):**
- One `tri sync` command, triggered from Notion or a Mac Shortcut, with tagless matching
- Notion as the phone surface for the week, feedback and rescheduling
- Bike workouts exported to Zwift, run and swim workouts pushed to the Garmin watch
- A Claude agent over the planner, more library workouts, a local dashboard

Current state and settled decisions live in `PROJECT-STATE.md`.

---

## Quickstart

**Prerequisites:**
- macOS or Linux
- Docker Desktop (for Postgres)
- Python 3.12+
- A Garmin Connect account

```bash
# 1. Clone or extract
cd tri-coach

# 2. Set up credentials
cp .env.example .env
# Edit .env: add your Garmin email and password

# 3. Bootstrap (starts Postgres, installs deps, ingests last 90 days, computes metrics)
./scripts/bootstrap.sh

# 4. Verify
tri status
```

You should see your current CTL / ATL / TSB by sport plus recent-weeks summary.

---

## Day-to-day usage

A normal week needs no terminal. Setup for all of this is in `notes/SYNC-SETUP.md`.

- **Notion is the daily surface.** The Sessions database shows the week. Set Status, RPE, Feel
  and Notes there, or change a session's Date to ask for a move.
- **Sync from Notion:** tick `Sync requested` on this week's row in the Weeks database. A
  launchd job checks at 09:00, 13:00 and 19:30, runs `tri sync`, and writes the outcome to
  `Sync result`.
- **Sync from the Mac:** the **Tri Sync** Shortcut in the menu bar runs `tri sync` immediately.
- **Sunday 18:00:** a launchd job runs `tri sync`, plans next week and backs up the database to
  `data/backups/`.
- **Replans are proposals.** A skipped or moved session makes sync propose a rearrangement on
  the week's Weeks row. Tick `Approve replan` to apply it at the next sync, or set
  `Replan` = Discarded.
- **Tags are optional.** A planned swim, bike or run is matched to an untagged activity of the
  same sport on the same day. Add an `[id:p…]` tag in the Garmin note only to settle an
  ambiguous match, or `[custom]` for an off-plan session.

Failures arrive as a macOS notification. Logs are in `data/logs/`.

The commands are still there for anything else:

```bash
# Sync by hand (same as the Shortcut); --skip-ingest leaves Garmin alone
tri sync

# See today's session
tri today

# Log body weight (Monday mornings or whenever)
tri weight log 72.4              # kg
tri weight log 159.2 --lb        # pounds (converts)
tri weight recent --days 14
tri weight stats --days 30

# Generate plans
tri plan-next-week               # default: next Monday's week
tri plan-this-week               # current calendar week
tri plan-week --start 2026-06-15 # any Monday explicitly

# Specific date-range data pull
tri ingest activities --start 2026-05-01 --end 2026-05-21
tri ingest wellness --start 2026-05-01 --end 2026-05-21

# After editing thresholds in config/athlete.yaml
tri metrics rebuild
```

---

## Architecture

```
External (read)            Ingest                       Storage                          Surfaces
─────────────────          ──────────────────           ──────────────────────           ─────────────────
Garmin Connect      ─────► tri ingest activities ─────► raw.activities             ────► tri status
                           tri ingest wellness          raw.daily_wellness               tri today
                           tri ingest fit-files         raw.weight_log                   tri plan-next-week
Manual entry        ─────► tri weight log               (preserves full JSONB)
.fit files (TPV)    ─────► tri ingest fit-files
                                                        Derived (computed):
                                                        ──────────────────────
                                                        derived.activity_sport
                                                        derived.activity_tss
                                                        derived.daily_load
                                                        derived.fitness_balance     ────► data/plans/*.md
                                                        derived.weekly_summary            (Markdown weekly plans)

                                                        Planning (Phase 2):
                                                        ──────────────────────
                                                        planning.*                  ────► (Garmin push, later)
```

Three Postgres schemas:
- **`raw`** — Garmin data as-is, including full JSON payloads. Re-derivable from JSONB if our extracted schema changes.
- **`derived`** — computed metrics. Rebuildable from `raw` at any time via `tri metrics rebuild`.
- **`planning`** — what the planner schedules: stored sessions, status, and a log of planning runs.

The planner reads from `derived` (recent volume, TSB) + `config/athlete.yaml` (thresholds, schedule, races) + `library/*.yaml` (workout pool) and writes Markdown files to `data/plans/` and rows to `planning.planned_sessions`.

---

## Repo layout

```
tri-coach/
├── config/
│   └── athlete.yaml         # thresholds, schedule, races, strength prefs, club workouts
├── data/
│   ├── plans/               # generated weekly Markdown plans (gitignored)
│   ├── backups/             # gzipped Postgres dumps (gitignored)
│   └── tokens/              # Garmin SSO tokens (gitignored)
├── docker/
│   └── init.sql             # Postgres schemas + tables
├── docker-compose.yml       # Postgres service
├── library/                 # workout library (YAML files, ~80 workouts)
│   ├── swim/
│   ├── bike/
│   ├── run/
│   ├── tests/               # CSS / FTP / run threshold protocol tests
│   └── club/                # Run Club Saturday, Tri Club track Tuesday placeholders
├── notes/                   # reference docs (see notes/README.md)
├── notebooks/               # Jupyter exploration
├── scripts/
│   ├── bootstrap.sh         # one-shot setup
│   ├── backup_db.sh         # dump Postgres to data/backups/
│   ├── restore_db.sh        # restore a backup
│   ├── generate_library.py  # regenerate library YAMLs (don't run unless intended)
│   └── migrations/          # numbered SQL migrations
├── src/tri/
│   ├── cli.py               # main entry: `tri`
│   ├── db.py                # SQLAlchemy session
│   ├── settings.py          # env config
│   ├── logging_setup.py
│   ├── ingest/              # Garmin pull
│   │   ├── activities.py
│   │   ├── wellness.py
│   │   ├── fit_files.py
│   │   └── garmin_client.py
│   ├── metrics/             # TSS + CTL/ATL/TSB + weekly summaries
│   │   ├── tss.py
│   │   └── load.py
│   ├── library/             # workout schema + loader + selector
│   │   ├── schema.py
│   │   ├── loader.py
│   │   └── selector.py
│   ├── planner/             # periodizer + scheduler + renderer
│   │   ├── periodizer.py
│   │   ├── scheduler.py
│   │   └── renderer.py
│   └── commands/            # CLI subcommands
│       ├── ingest.py
│       ├── metrics.py
│       ├── status.py
│       ├── plan_week.py
│       ├── today.py
│       └── weight.py
└── tests/                   # pytest (213 tests)
```

---

## Backups

```bash
# Manual backup (the Sunday job already makes a weekly one)
./scripts/backup_db.sh weekly

# Restore (confirms before overwriting)
./scripts/restore_db.sh data/backups/tri_coach-2026-05-22-weekly.sql.gz
```

Backups go to `data/backups/`. Each gzipped dump is ~20-50MB.

---

## Garmin auth

Uses `cyberjunky/python-garminconnect`, which mimics the mobile-app SSO flow.

- **First login** prompts for MFA (if enabled), saves token to `data/tokens/garmin_tokens.json` (mode 0600)
- **Subsequent runs** reuse the token, auto-refreshing
- A full re-login is only needed if the refresh token expires (months) or you change your password

Treat the token file like a password. It's in `.gitignore` by default.

**Rate limiting:** Garmin doesn't publish official limits. Weekly ingest of `--days 7` (a few dozen API calls) is well below anything that gets flagged. Don't hammer it with 1000+ calls/hr and you'll be fine.

---

## Configuring your athlete

Everything personal lives in `config/athlete.yaml`. Edit there, then:

```bash
tri metrics rebuild       # if thresholds changed (recomputes historical TSS)
tri plan-next-week        # if schedule / races / volume caps changed
```

Key sections:
- `thresholds` — CSS, FTP, run threshold pace (+ `_last_tested` dates)
- `caps` — hard maxes per sport (won't exceed)
- `schedule` — hard blocks (school nights), preferred training times, rest day
- `strength` — gym days, classes
- `club_workouts` — Run Club Saturday, Tri Club track Tuesday (with conflict flags)
- `races` — A-race, B-races, C-races
- `volume_scale` — global multiplier (1.0 = defaults; lower to ~0.85 if weeks feel too heavy)

---

## Troubleshooting

**"Garmin login failed"** — usually MFA. Run any `tri` command and respond to the prompt.

**Token expired** — delete `data/tokens/garmin_tokens.json` and re-run; you'll need MFA again.

**"No fitness data yet"** — run `tri ingest all --days 90 && tri metrics rebuild`.

**Postgres connection refused** — `docker compose ps`. Restart with `docker compose restart`.

**Migration / SQL errors** — DB name is `tri_coach`, user is `tri`. Common stumble.

**`docker compose exec` TTY error** — use `-T` when piping: `docker compose exec -T postgres psql ...`

**Plan says "testing week" when you don't expect** — one of the `_last_tested` dates in `athlete.yaml` is null. Fill it in and re-plan.

---

## Tests

```bash
pytest tests/ -v
# 213 tests; DB-backed ones skip when Postgres is down
```

Run before bundling any code changes.

---

## License / sharing

Personal project, no license. If you fork it for your own training, that's fine — but the workout library, periodization curves, and athlete config are tuned for me. Treat them as a starting point, not gospel.
