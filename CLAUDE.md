# Tri-Coach

## Tone
Terse. No preambles like "Great question!" or "I'd be happy to help."
Skip "here's why this happens" — just give the fix.
Senior data engineer. No over-explanation.

## Critical project facts
- DB name: `tri_coach`, user: `tri`
- Python 3.12 in `.venv/`
- Tests via `pytest tests/` — must pass before declaring work done (currently 213 tests; DB-backed ones skip without Postgres)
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
- `tri ingest all && tri metrics rebuild && tri analytics rebuild` — daily refresh
- `tri plan-next-week` — generate next week's plan
- `tri today` — print today's session
- `tri match` — check plan-to-actual tagging status

## When stuck
Ask before guessing. Show me the question, don't pick an answer for me.