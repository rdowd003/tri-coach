# Google Calendar setup (one-time, human-only)

Claude Code can't click the Google Cloud console — this is on you. ~10 minutes, once.

## Security model
- **OAuth desktop flow**, single user, token cached locally at `config/google_token.json` (written
  `0600`, gitignored). The refresh token is the sensitive artifact.
- **Scope:** `https://www.googleapis.com/auth/calendar.app.created` — *"Make secondary Google
  calendars, and see, create, change, and delete events on them."* Verified against Google's scope
  docs (June 2026). The app can touch **only calendars it created** — it cannot see your personal
  calendar, Gmail, or Drive. Do not widen this scope; doing so breaks the isolation guarantee.
- Optionally do all of this under a **dedicated throwaway Google account**, then share both
  calendars to your primary account (workout = read-only, availability = edit). Code is identical
  either way.

## Steps
1. Google Cloud Console → create a project named `tri-coach` (no billing, no resources).
2. APIs & Services → Library → enable **Google Calendar API**.
3. OAuth consent screen: User type **External**; set app name + email; add the scope above; set
   publishing status to **In production** (NOT Testing — Testing expires the refresh token after
   7 days). No verification needed for personal use under 100 users; you'll click through one
   "unverified app" warning the first time you authorize.
4. Credentials → Create credentials → OAuth client ID → Application type **Desktop app** →
   download the JSON.
5. Save it to `config/google_client_secret.json` (gitignored).
6. Add the Python deps (see **Installing the Python deps** below).
7. Run `tri calendar setup` — opens a browser, click through the unverified-app warning, consent.
   This creates the two calendars ("Tri-Coach Workouts", "Tri-Coach Availability"), stores their
   IDs in `config/google_calendars.json` (gitignored), and caches the token. Silent thereafter.

## Installing the Python deps

Three packages are needed. Until they're installed the calendar code stays dormant (lazy imports),
so the rest of the app is unaffected.

**1. Add to `pyproject.toml`, inside the `dependencies = [` list** (after `fitdecode`, before the
closing `]`):

```toml
    "google-api-python-client>=2.0",
    "google-auth-oauthlib>=1.2",
    "google-auth-httplib2>=0.2",
```

So the tail of the block reads:

```toml
    "fitdecode>=0.10.0",
    "google-api-python-client>=2.0",
    "google-auth-oauthlib>=1.2",
    "google-auth-httplib2>=0.2",
]
```

**2. Reinstall** (run from the project root). This re-reads `pyproject.toml` and pulls the three
packages plus their transitive deps (`google-auth`, `googleapiclient`, …):

```
.venv/bin/pip install -e .
```

You do **not** need to stop the Postgres Docker container first — `pip install` only touches the
`.venv/` and never connects to the database.

**3. Verify it took:**

```
.venv/bin/python -c "import googleapiclient, google_auth_oauthlib, google.auth; print('google libs OK')"
```

When that prints `google libs OK`, proceed to step 7 (`tri calendar setup`).

## .gitignore (owner adds)
```
config/google_client_secret.json
config/google_token.json
config/google_calendars.json
```

## Usage after setup
- `tri calendar push [--week 2026-W23]` — push planned sessions to the workout calendar (idempotent).
- Planning (`tri plan-this-week` etc.) auto-pushes once calendars exist; suppress with `--no-calendar`.
- Drop busy blocks on the "Tri-Coach Availability" calendar from your phone; Phase 2 step 4
  (`tri ingest calendar`) reads them so replan respects real availability.