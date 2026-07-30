# tri-coach CLI reference
_Updated July 2026 — covers all phases through Phase 2 (replan + Google Calendar)_

---

## Daily / weekly rhythm

```bash
# Morning catch-up: pull new data, recompute metrics, check status
tri ingest all && tri metrics rebuild && tri analytics rebuild && tri status

# Sunday evening: plan the upcoming week
tri plan-next-week

# Any morning: see today's planned session
tri today

# Mid-week: check how recent workouts mapped to the plan
tri match

# Mid-week: re-fit remaining days around changes
tri replan
```

---

## `tri ingest` — pull data from Garmin

### Activities
```bash
tri ingest activities                          # last 90 days (default)
tri ingest activities --days 30               # custom lookback
tri ingest activities -d 30                   # shorthand
tri ingest activities --start 2026-01-01      # from date
tri ingest activities --start 2026-01-01 --end 2026-03-01
tri ingest activities --no-details            # faster, skips per-activity detail fetch
tri ingest activities --days 7 --no-details
```

### Wellness (HRV, sleep, RHR, readiness, weight)
```bash
tri ingest wellness                            # last 30 days (default)
tri ingest wellness --days 7
tri ingest wellness --start 2026-05-01 --end 2026-05-25
tri ingest wellness --skip-weight             # skip weight, just HRV/sleep/RHR
tri ingest wellness --days 7 --skip-weight
```

### Weight (Garmin scale data)
```bash
tri ingest weight                              # last 30 days (default)
tri ingest weight --days 7
tri ingest weight --days 90
tri ingest weight --start 2026-01-01 --end 2026-05-25
```

### All-in-one
```bash
tri ingest all                                 # 90d activities + 30d wellness + 30d weight
tri ingest all --days 14
tri ingest all -d 14
```

### Historical .fit file import
```bash
tri ingest fit-files ~/Downloads/tpv-export/          # indoor cycling only (default)
tri ingest fit-files ~/Downloads/tpv-export.zip
tri ingest fit-files ~/Downloads/tpv-export/ --all-sports
tri ingest fit-files ~/Downloads/tpv-export/ && tri metrics rebuild
```

### Google Calendar (availability)
```bash
tri ingest calendar                            # pull [free] / [blocked] tags from calendar
tri ingest calendar --days 14
```

---

## `tri metrics` — recompute derived metrics

```bash
tri metrics rebuild                            # recompute TSS, CTL, ATL, TSB across all history
```

Run after: new activity ingest, threshold updates in `athlete.yaml`, or bulk .fit import.

---

## `tri analytics` — rebuild analytics mart tables

```bash
tri analytics rebuild                          # drop and rebuild all analytics tables
```

---

## `tri status` — current fitness snapshot

```bash
tri status                                     # CTL/ATL/TSB + recent volume by sport
```

---

## `tri today` — today's planned session

```bash
tri today                                      # print today's session as markdown
```

---

## `tri plan-*` — generate weekly plan

| Command | What it plans |
|---|---|
| `tri plan-next-week` | Next Monday → following Sunday ← **use this on Sundays** |
| `tri plan-this-week` | Monday of the current calendar week |
| `tri plan-week` | Legacy alias; supports `--start` for any Monday |

All three accept the same flags.

### Basic planning
```bash
tri plan-next-week                             # standard — use this Sunday evening
tri plan-this-week
tri plan-week --start 2026-07-07              # arbitrary Monday
tri plan-next-week --output data/plans/2026-07
tri plan-next-week -o data/plans/2026-07
tri plan-next-week --no-db                    # skip DB lookups (no TSB inputs)
tri plan-next-week --no-calendar              # don't push to Google Calendar
```

### Days off (lean-in days)
```bash
# --off marks a day you're free from work — planner may schedule a bigger session there
tri plan-next-week --off friday
tri plan-next-week --off monday --off friday   # multiple days
```

### Force a testing week
```bash
tri plan-next-week --test-week                # short variant: 1-mile run TT, CSS swim, ramp bike
tri plan-next-week --test-week --test-length-full  # full: 5K run, CSS swim, 60-min bike TT
tri plan-this-week --test-week
```
Notes:
- Prompts if last test was <30 days ago
- `--test-length-full` without `--test-week` prints a warning and is ignored
- Mutually exclusive with `--race-sim`

### Force a race-simulation week
```bash
tri plan-next-week --race-sim                 # Saturday = sprint-tri sim; week built around it
tri plan-this-week --race-sim
```
Notes:
- Prompts if a sim was done within the last 14 days
- Mutually exclusive with `--test-week`

---

## `tri replan` — mid-week replan

Re-fits remaining days around what's already done and any schedule changes.

```bash
tri replan                                     # replan remaining days from today
tri replan --as-of 2026-07-08                 # replan from a specific date
tri replan --free friday                      # mark Friday as newly available
tri replan --busy wednesday                   # mark Wednesday as newly blocked
tri replan --free friday --busy wednesday     # combine
tri replan --yes                              # skip confirmation prompt
tri replan --no-calendar                      # don't push changes to Google Calendar
```

Typical usage: "couldn't swim today, Friday is now free"
```bash
tri replan --free friday
```

---

## `tri calendar` — Google Calendar integration

```bash
tri calendar setup                             # first-time OAuth setup
tri calendar push                             # push current week's plan to calendar
tri calendar push --week 2026-07-07           # push a specific week's plan
```

---

## `tri match` — match activities to planned sessions

```bash
tri match                                      # compare recent workouts to plan
tri match --days 7
tri match --days 14
```

Output shows: matched / custom (`[custom]`) / unmatched / untagged sessions.

---

## `tri weight` — manual weight logging

```bash
tri weight log 72.4                            # log a manual weight entry (kg)
tri weight recent                              # recent entries (all sources)
tri weight recent --source garmin --days 7    # Garmin scale only
tri weight recent --days 30
```

---

## Phase reference (as of July 2026, race Aug 8)

| Weeks to race | Phase | Strength config |
|---|---|---|
| 4–5 weeks (now) | Build W3–W4 | `max_per_week: 0` (injury override) |
| 2–3 weeks | Peak | `max_per_week: 0` |
| 1 week | Taper | `max_per_week: 0` |
| Race week | Race | — |

---

## Common one-liners

```bash
# Full morning refresh
tri ingest all && tri metrics rebuild && tri analytics rebuild && tri status

# Sunday planning
tri plan-next-week

# Sunday with a day off next week
tri plan-next-week --off friday

# After missing a session mid-week
tri replan --free friday

# After updating thresholds in athlete.yaml
tri metrics rebuild && tri status

# Check if last week's workouts matched the plan
tri match --days 7
```
