# Tri-Coach

## Tone
Terse. No preambles like "Great question!" or "I'd be happy to help."
Skip "here's why this happens" — just give the fix.
Senior data engineer. No over-explanation.

## Critical project facts
- DB name: `tri_coach`, user: `tri`
- Python 3.12 in `.venv/`
- Tests via `pytest tests/` — must pass before declaring work done (currently 287 tests; DB-backed ones skip without Postgres)
- Migrations: `docker compose exec -T postgres psql -U tri -d tri_coach < scripts/migrations/NNN_*.sql`
  Use `<` redirect, NOT `-f` — psql in container can't see host paths
- Read PROJECT-STATE.md for current state and settled decisions, then notes/PHASE-4-SPEC.md for what to build next

## Working rules
- No unsolicited refactoring. If it works, don't propose rewriting it.
- Don't edit pyproject.toml, athlete.yaml, or docker-compose.yml. Describe needed changes inline; owner will apply.
- Library has ~84 working YAML workouts. Improvements are additive or targeted edits, not regenerations.
- Settled decisions in PROJECT-STATE.md are settled. Don't re-litigate.

## Stack
- Postgres 16 in Docker (docker-compose.yml)
- Garmin lib: cyberjunky/python-garminconnect
- Rule-based brain, no ML
- Markdown plans, Jupyter for analytics

## Common commands
- `tri sync` — the normal refresh: ingest since the last successful ingest (3–30 days), reconcile the plan, rebuild only if new data, push the calendar, log the run. Never prompts
- `tri sync --skip-ingest` — same without contacting Garmin
- `tri plan-next-week` — generate next week's plan (sync does not plan; the Sunday job runs sync then this)
- `tri ingest all && tri metrics rebuild && tri analytics rebuild` — full rebuild over a longer window, when sync's 30-day cap isn't enough
- `tri today` — print today's session
- `tri match` — tag view only; it doesn't know about tagless matching, so `tri sync` is the accurate completion check

## Scheduling
- Two launchd jobs (`scripts/launchd/`): Sunday 18:00 sync + plan + DB backup, and a `tri notion poll` at 09:00, 13:00 and 19:30 daily that syncs only when `Sync requested` is ticked in Notion. Plus an on-demand menu-bar Shortcut. Setup in notes/SYNC-SETUP.md
- One sync at a time: `tri sync` exits 75 if another holds `data/locks/sync.lock`
- Unattended runs set `TRI_NON_INTERACTIVE=1`: no MFA prompt, no browser, failures arrive as a macOS notification. Use it to check a command is safe to schedule

## When stuck
Ask before guessing. Show me the question, don't pick an answer for me.