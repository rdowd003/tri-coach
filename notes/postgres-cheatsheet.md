# Postgres cheatsheet for tri-coach

A practical reference for querying your training database. Examples use the actual schema you have.

---

## Connecting

### Command line (psql)

```bash
# Connect using values from your .env
docker exec -it tri-coach-postgres psql -U tri -d tri_coach

# Or from your host machine if you have psql installed
psql postgresql://tri:tri_local_dev@localhost:5432/tri_coach
```

### Python (the way the notebook does it)

```python
import pandas as pd
from sqlalchemy import create_engine

engine = create_engine("postgresql+psycopg://tri:tri_local_dev@localhost:5432/tri_coach")

df = pd.read_sql("SELECT * FROM raw.activities LIMIT 5", engine)
```

---

## psql essentials (when in the interactive shell)

| Command | Does |
|---|---|
| `\l` | List databases |
| `\dn` | List schemas |
| `\dt raw.*` | List tables in `raw` schema |
| `\d raw.activities` | Describe table columns + indexes |
| `\dv derived.*` | List views in `derived` schema |
| `\df` | List functions |
| `\x` | Toggle expanded display (helpful for wide rows) |
| `\timing` | Toggle query timing |
| `\e` | Edit query in $EDITOR |
| `\q` | Quit |
| `\?` | All psql commands |
| `\h SELECT` | SQL help for any keyword |

**Tip:** start every psql session with `\x auto` — it switches to vertical display automatically when rows are too wide for your terminal.

---

## Schema map

Three schemas, each with a clear job:

| Schema | Purpose | Rebuilt from? |
|---|---|---|
| `raw` | Garmin data as-is | Never — this is source of truth |
| `derived` | Computed metrics | Always rebuildable from `raw` via `tri metrics rebuild` |
| `planning` | What's scheduled | Will be populated in Phase 2+ |

### Key tables

```
raw.activities              -- one row per workout
raw.daily_wellness          -- one row per day (HRV, sleep, RHR)

derived.activity_sport      -- normalized sport classification per activity
derived.activity_tss        -- TSS per activity, plus method used
derived.daily_load          -- total TSS per day, per sport
derived.fitness_balance     -- CTL/ATL/TSB per day
derived.weekly_summary      -- weekly aggregates

derived.activities_enriched -- VIEW joining activities + sport + TSS (the convenient one)
derived.current_fitness     -- VIEW returning most recent fitness_balance row
```

### Important: schema-qualified names

Postgres uses schemas for namespacing. Always prefix tables with the schema:

```sql
-- Right
SELECT * FROM raw.activities;

-- Wrong (will fail unless `raw` is in your search_path)
SELECT * FROM activities;
```

You can set search_path per session if you want to skip prefixes:

```sql
SET search_path TO raw, derived, public;
```

---

## SELECT basics

### Filtering by date

Postgres has rich date handling. A few patterns:

```sql
-- Activities in May 2026
SELECT * FROM raw.activities
WHERE start_time_local >= '2026-05-01'
  AND start_time_local <  '2026-06-01';

-- Last 7 days (relative to now)
SELECT * FROM raw.activities
WHERE start_time_local >= NOW() - INTERVAL '7 days';

-- Just the date portion of a timestamp
SELECT DATE(start_time_local) AS activity_date, * FROM raw.activities;

-- Day of week (0=Sunday, 6=Saturday)
SELECT EXTRACT(DOW FROM start_time_local) AS dow, * FROM raw.activities;

-- ISO week number
SELECT EXTRACT(WEEK FROM start_time_local) AS iso_week,
       EXTRACT(ISOYEAR FROM start_time_local) AS iso_year
FROM raw.activities;

-- Truncate to week start (Monday)
SELECT DATE_TRUNC('week', start_time_local)::DATE AS week_start FROM raw.activities;
```

### Joining

```sql
-- Activity with normalized sport + TSS
SELECT
    a.start_time_local,
    a.activity_name,
    s.sport,
    s.subtype,
    a.duration_sec / 60.0 AS duration_min,
    t.tss,
    t.method AS tss_method
FROM raw.activities a
LEFT JOIN derived.activity_sport s ON a.activity_id = s.activity_id
LEFT JOIN derived.activity_tss t ON a.activity_id = t.activity_id
ORDER BY a.start_time_local DESC
LIMIT 20;
```

The pre-built view `derived.activities_enriched` does this join for you — use it when you can:

```sql
SELECT * FROM derived.activities_enriched
ORDER BY start_time_local DESC LIMIT 20;
```

### Aggregating

```sql
-- Total TSS per sport, last 30 days
SELECT
    sport,
    COUNT(*)                    AS workouts,
    SUM(tss)                    AS total_tss,
    AVG(tss)                    AS avg_tss,
    SUM(duration_sec)/3600.0    AS total_hours
FROM derived.activities_enriched
WHERE start_time_local >= NOW() - INTERVAL '30 days'
GROUP BY sport
ORDER BY total_tss DESC;

-- Weekly TSS rollup
SELECT
    DATE_TRUNC('week', start_time_local)::DATE AS week_start,
    sport,
    SUM(tss) AS week_tss
FROM derived.activities_enriched
GROUP BY week_start, sport
ORDER BY week_start DESC, sport;
```

### Common math

```sql
-- Meters per second to miles per hour
SELECT avg_speed_mps * 2.23694 AS avg_speed_mph FROM raw.activities;

-- Meters to miles
SELECT distance_m / 1609.34 AS distance_mi FROM raw.activities;

-- Seconds to hh:mm:ss formatted string
SELECT TO_CHAR((duration_sec || ' seconds')::INTERVAL, 'HH24:MI:SS') AS duration FROM raw.activities;

-- Pace per mile from speed
SELECT 60.0 / (avg_speed_mps * 2.23694) AS pace_min_per_mile FROM raw.activities WHERE avg_speed_mps > 0;
```

---

## Querying JSON columns (raw_payload)

This is one of Postgres's superpowers. Every Garmin payload is in `raw_payload` as JSONB, so you can extract fields that aren't in our main columns.

```sql
-- Get arbitrary field
SELECT
    activity_id,
    raw_payload->>'activityName' AS name,           -- ->> returns TEXT
    raw_payload->'summaryDTO'->'distance' AS dist   -- ->  returns JSONB (chainable)
FROM raw.activities
LIMIT 5;

-- Cast to a number
SELECT (raw_payload->>'avgPower')::FLOAT AS avg_power FROM raw.activities;

-- Filter by JSON field
SELECT * FROM raw.activities
WHERE raw_payload->>'deviceId' = '12345';

-- Index a JSON field for fast filtering (if you query it a lot)
CREATE INDEX idx_activities_device ON raw.activities ((raw_payload->>'deviceId'));
```

`raw.daily_wellness.raw_payload` has sub-objects: `stats`, `sleep`, `hrv`, `training_readiness`. To inspect:

```sql
SELECT raw_payload FROM raw.daily_wellness ORDER BY date DESC LIMIT 1 \x
```

(The `\x` at the end turns on expanded display for that one query.)

---

## Useful "show me what's in here" queries

These are the ones you'll run first to get oriented.

```sql
-- How many activities total?
SELECT COUNT(*), MIN(start_time_local), MAX(start_time_local) FROM raw.activities;

-- Activity counts by sport
SELECT sport, COUNT(*) FROM derived.activity_sport GROUP BY sport ORDER BY COUNT(*) DESC;

-- All distinct Garmin activity types (helpful for spotting unmapped ones)
SELECT activity_type, COUNT(*) FROM raw.activities GROUP BY activity_type ORDER BY COUNT(*) DESC;

-- Days with wellness data
SELECT COUNT(*), MIN(date), MAX(date) FROM raw.daily_wellness;

-- Latest fitness state
SELECT * FROM derived.current_fitness;

-- All weekly summaries
SELECT * FROM derived.weekly_summary ORDER BY week_start DESC;
```

---

## Modifying data

Generally, don't. Your data should flow `Garmin → ingest → raw → derived`. If something's wrong:

| Problem | Fix |
|---|---|
| Wrong sport classification | Edit the SPORT_MAPPING in `src/tri/ingest/activities.py`, re-run `tri ingest`, then `tri metrics rebuild` |
| Wrong TSS values | Update thresholds in athlete config (Phase 2) or `tri/metrics/tss.py` (Phase 0), then `tri metrics rebuild` |
| Stale derived data | `tri metrics rebuild` |
| Want a clean slate | `docker compose down -v` then start over |

If you really need to fix one row by hand:

```sql
-- Update a single activity's sport classification
UPDATE derived.activity_sport
SET sport = 'bike', subtype = 'trainer'
WHERE activity_id = 12345678;

-- This is overwritten on next `tri ingest`, so for permanent fixes, update the mapping in Python.
```

---

## Performance tips (for when you have months of data)

These don't matter much for your data volume, but worth knowing:

```sql
-- Use indexes — check what's indexed
\d+ raw.activities

-- See what a query is doing
EXPLAIN ANALYZE
SELECT * FROM raw.activities WHERE start_time_local >= NOW() - INTERVAL '7 days';

-- LIMIT during exploration
SELECT * FROM raw.activities ORDER BY start_time_local DESC LIMIT 10;
```

---

## Pandas patterns (using SQLAlchemy engine)

```python
import pandas as pd
from sqlalchemy import create_engine, text

engine = create_engine("postgresql+psycopg://tri:tri_local_dev@localhost:5432/tri_coach")

# Read a query — pandas does the type conversion
df = pd.read_sql("SELECT * FROM derived.activities_enriched", engine,
                 parse_dates=["start_time_local", "activity_date"])

# Parameterized query (avoids SQL injection if values come from user input)
df = pd.read_sql(
    text("SELECT * FROM raw.activities WHERE start_time_local >= :since"),
    engine,
    params={"since": "2026-05-01"},
)

# Read a table directly
df = pd.read_sql_table("activities", engine, schema="raw")

# Write a dataframe back (rare for this use case)
df.to_sql("scratch_table", engine, schema="public", if_exists="replace", index=False)
```

**Common patterns once you have a dataframe:**

```python
# Group by sport and aggregate
df.groupby("sport").agg(workouts=("activity_id", "count"),
                        total_tss=("tss", "sum"),
                        total_hours=("duration_sec", lambda s: s.sum()/3600))

# Resample to weekly (need datetime index)
df = df.set_index("start_time_local")
weekly = df.resample("W")["tss"].sum()

# Filter
recent_bikes = df[(df.sport == "bike") & (df.start_time_local >= "2026-05-01")]

# Pivot
pivot = df.pivot_table(index="activity_date", columns="sport", values="tss", aggfunc="sum", fill_value=0)
```

---

## When something goes weird

```sql
-- Connection refused?
-- Check Docker: `docker compose ps`
-- Restart:      `docker compose restart`

-- Permission denied?
-- You probably need to use the credentials in .env, not your system user.

-- "relation does not exist"?
-- You forgot the schema prefix. Use `raw.activities` not `activities`.

-- Column has weird type?
-- JSONB needs casting: `(raw_payload->>'avgPower')::FLOAT` not `raw_payload->>'avgPower'`

-- Query returns rows but pandas shows NaN?
-- Check the column type. Postgres NULL becomes pandas NaN; NaN in numerics is normal.
```
