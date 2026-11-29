"""Render WeekPlan to markdown files."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from simpleeval import simple_eval

from tri.library.schema import Interval, Step, Target, Workout
from tri.logging_setup import get_logger
from tri.planner.periodizer import WeeklyTargets
from tri.planner.scheduler import DAYS, PlannedSession, WeekPlan, session_slug
from tri.planner.ids import slot_code

log = get_logger(__name__)


_PACE_EXPR_RE = re.compile(r"^\s*(\d+):(\d{2})\s*([+-])\s*(?:(\d+):(\d{2})|(\d+))\s*$")


def _eval_pace_expr(expr: str) -> str | None:
    """Collapse 'M:SS +/- M:SS' or 'M:SS +/- N' (seconds) into a single 'M:SS'. None if no match."""
    m = _PACE_EXPR_RE.match(expr)
    if not m:
        return None
    base = int(m.group(1)) * 60 + int(m.group(2))
    delta = int(m.group(4)) * 60 + int(m.group(5)) if m.group(4) is not None else int(m.group(6))
    total = base + delta if m.group(3) == "+" else base - delta
    if total <= 0:
        return None
    mins, secs = divmod(total, 60)
    return f"{mins}:{secs:02d}"


def _resolve_target_value(target_value: str, athlete_config: dict,
                          target_type: str | None = None) -> str:
    """Resolve a target value like '{ftp} * 0.85' against athlete config thresholds.

    For simple numeric placeholders ({ftp}, {css_pace}, etc.) we substitute the value.
    Run pace placeholders resolve in the unit of the target: `{threshold_pace}` is per-mile for a
    `pace_per_mile` target and per-km otherwise, so it always agrees with the suffix
    `_format_target` appends. Pace offsets ('6:34 + 0:15', '1:50 - 3') collapse to one pace.
    """
    if target_value is None:
        return ""

    thresholds = athlete_config.get("thresholds", {})
    ftp = thresholds.get("ftp_w", 200)
    css_pace_sec = thresholds.get("css_pace_sec_per_100m", 110)
    thr_pace_km = thresholds.get("threshold_run_pace_sec_per_km", 270)

    # Format pace from seconds
    def fmt_pace(sec):
        m, s = divmod(int(sec), 60)
        return f"{m}:{s:02d}"

    css_pace_str = fmt_pace(css_pace_sec)
    thr_pace_str = fmt_pace(thr_pace_km)
    thr_pace_mi_str = fmt_pace(thr_pace_km * 1.609)
    easy_pace_mi_str = fmt_pace(thr_pace_km * 1.609 + 90)   # threshold + 1:30/mi
    easy_pace_km_str = fmt_pace(thr_pace_km + 90)

    # {threshold_pace} follows the target's unit (stored per-km; shown per-mile for mile targets)
    thr_generic_str = thr_pace_mi_str if target_type == "pace_per_mile" else thr_pace_str

    # Substitute placeholders
    substituted = (target_value
                   .replace("{ftp}", str(ftp))
                   .replace("{css_pace}", css_pace_str)
                   .replace("{threshold_run_pace_mi}", thr_pace_mi_str)
                   .replace("{threshold_run_pace}", thr_generic_str)
                   .replace("{threshold_pace}", thr_generic_str)
                   .replace("{easy_pace}", easy_pace_mi_str)
                   .replace("{easy_pace_km}", easy_pace_km_str))

    # A pace with an offset ("6:34 + 0:15", "1:50 - 3") becomes a single pace
    pace = _eval_pace_expr(substituted)
    if pace is not None:
        return pace

    # If it's now a numeric expression like "200 * 0.85", evaluate it
    try:
        result = simple_eval(substituted)
        if isinstance(result, (int, float)):
            return f"{int(round(result))}"
    except Exception:
        pass

    return substituted


def _format_target(target: Target, athlete_config: dict) -> str:
    """Format a target for display."""
    if target is None or target.value is None:
        return ""
    val = _resolve_target_value(target.value, athlete_config, target.type)
    if target.type == "power_watts":
        return f"{val}W"
    if target.type == "pace_per_100":
        return f"{val}/100"
    if target.type == "pace_per_km":
        return f"{val}/km"
    if target.type == "pace_per_mile":
        return f"{val}/mi"
    if target.type == "hr_bpm":
        return f"{val} bpm"
    return val


def _format_interval(iv: Interval, athlete_config: dict, sport: str) -> str:
    """One-line description of an interval for the table."""
    parts = []
    if iv.reps > 1:
        parts.append(f"{iv.reps}×")
    if iv.distance_m:
        parts.append(f"{int(iv.distance_m)}m" if sport == "swim" else f"{iv.distance_m/1000:.1f}km")
    elif iv.duration_sec:
        m = int(iv.duration_sec // 60)
        s = int(iv.duration_sec % 60)
        parts.append(f"{m}:{s:02d}" if s else f"{m} min")
    return " ".join(parts) if parts else "—"


def _interval_plain(iv: Interval, athlete_config: dict, sport: str) -> str:
    """One compact plain-text line for an interval (no markdown/table): reps, intensity, target,
    stroke, rest, note — whatever's present."""
    bits = [_format_interval(iv, athlete_config, sport)]
    if iv.intensity:
        bits.append(f"@ {iv.intensity}")
    if iv.target:
        t = _format_target(iv.target, athlete_config)
        if t:
            bits.append(t)
    if sport == "swim" and iv.stroke and iv.stroke != "free":
        bits.append(iv.stroke)
    if iv.rest_sec:
        bits.append(f"{iv.rest_sec}s rest")
    if iv.note:
        bits.append(f"({iv.note})")
    return " ".join(bits)


def format_structure_plain(workout: Workout, athlete_config: dict) -> str:
    """Compact plain-text step breakdown for surfaces without markdown — e.g. a calendar event
    body read on a phone. One line per step header, one per interval. Empty string if the workout
    carries no structured steps."""
    if not workout or not workout.steps:
        return ""
    out: list[str] = []
    for step in workout.steps:
        head = f"▸ {step.kind.replace('_', ' ').title()}: {step.name}"
        if step.distance_m:
            head += f" — {int(step.distance_m)}m"
        elif step.duration_min:
            head += f" — {int(step.duration_min)} min"
        if step.criticality != "required":
            head += f" ({step.criticality})"
        out.append(head)
        for iv in step.intervals:
            out.append("   " + _interval_plain(iv, athlete_config, workout.sport))
    return "\n".join(out)


def _step_to_md_table(step: Step, athlete_config: dict, sport: str) -> str:
    """Render a step's intervals as a markdown table."""
    if not step.intervals:
        return ""
    lines = []
    # Header
    cols = ["Set", "Stroke/Type", "Intensity", "Target", "Rest", "Note"] if sport == "swim" else \
           ["Set", "Intensity", "Target", "Rest", "Note"]
    lines.append("| " + " | ".join(cols) + " |")
    lines.append("|" + "|".join("---" for _ in cols) + "|")
    for iv in step.intervals:
        rep_str = _format_interval(iv, athlete_config, sport)
        intensity = iv.intensity
        target_str = _format_target(iv.target, athlete_config) if iv.target else ""
        rest_str = f"{iv.rest_sec}s" if iv.rest_sec else "—"
        note = iv.note or ""
        if sport == "swim":
            lines.append(f"| {rep_str} | {iv.stroke or 'free'} | {intensity} | {target_str} | {rest_str} | {note} |")
        else:
            lines.append(f"| {rep_str} | {intensity} | {target_str} | {rest_str} | {note} |")
    return "\n".join(lines)


def render_day(session: PlannedSession, athlete_config: dict, short_id: str | None = None) -> str:
    """Render one PlannedSession to markdown.

    `short_id` is the slot's code, emitted in the [id:p<code>] tracking tag. When omitted
    (older callers / tests), the tag falls back to the workout id for backward compatibility.
    """
    if session.is_rest:
        return (
            f"# {session.day.title()} {session.day_date.isoformat()} — Rest day\n\n"
            f"{session.note}\n"
        )
    if session.is_strength:
        return (
            f"# {session.day.title()} {session.day_date.isoformat()} — Strength: {session.strength_class}\n\n"
            f"Group strength class, {session.time_of_day.upper()}. ~50 min.\n\n"
            f"_Not a structured workout — follow whatever the class does._\n"
        )
    w = session.workout
    if w is None:
        return f"# {session.day.title()} {session.day_date.isoformat()} — (no workout)\n"

    lines = []
    lines.append(f"# {session.day.title()} {session.day_date.isoformat()} · {session.sport.title()} · {w.name}")
    lines.append("")
    dist_str = ""
    if w.total_distance_m:
        if w.sport == "swim":
            dist_str = f" · **Distance:** {int(w.total_distance_m)}m"
        else:
            dist_str = f" · **Distance:** {w.total_distance_m/1000:.1f}km"
    lines.append(f"**Duration:** ~{int(w.duration_min)} min{dist_str} · **TSS:** ~{int(w.estimated_tss)}")
    if session.note:
        lines.append(f"\n> {session.note}")
    lines.append("")
    lines.append(f"### What this workout is doing\n")
    lines.append(f"> **Focus:** {w.focus}" + (f" · also: {', '.join(w.secondary_focus)}" if w.secondary_focus else "") + "\n")
    lines.append(w.purpose)
    lines.append("")

    for step in w.steps:
        head = f"## {step.kind.replace('_', ' ').title()}: {step.name}"
        if step.distance_m:
            head += f" — {int(step.distance_m)}m"
        elif step.duration_min:
            head += f" — {int(step.duration_min)} min"
        if step.criticality != "required":
            head += f" _({step.criticality})_"
        lines.append(head)
        if step.description:
            lines.append(f"\n{step.description}\n")
        lines.append("")
        lines.append(_step_to_md_table(step, athlete_config, w.sport))
        lines.append("")

    if w.cues:
        lines.append("## Coaching cues")
        for c in w.cues:
            lines.append(f"- {c}")
        lines.append("")

    if w.success_criteria:
        lines.append("## What success looks like")
        for s in w.success_criteria:
            lines.append(f"- [ ] {s}")
        lines.append("")

    # For test workouts, append a "how to compute your threshold" section
    if w.focus == "test" or w.is_test:
        lines.append(_render_test_computation(w))

    # Plan-to-actual matching tag — paste this into the Garmin Connect
    # activity description to link the activity back to this planned workout.
    lines.append("")
    lines.append("---")
    lines.append("")
    code = short_id or w.id
    lines.append("**Tracking:** when you save this activity in Garmin, paste one tag into the description so it can be matched back to the plan:")
    lines.append("")
    lines.append(f"```\n[id:p{code}]\n```")
    lines.append("")
    lines.append("Use the tag that fits what you did:")
    lines.append(f"- `[id:p{code}]` — did this session as planned")
    lines.append(f"- `[id:pv{code}]` — did this session, but varied the workout")
    lines.append("- `[custom]` — did your own off-plan activity instead (this session stays un-done)")
    lines.append("")
    lines.append("Free-form notes are fine before or after the tag. Example:")
    lines.append(f"`[id:p{code}] felt strong, paced 6:08/5:58`")
    lines.append("")

    if w.source:
        lines.append(f"\n_Source: {w.source}_")

    return "\n".join(lines)


def _render_test_computation(w) -> str:
    """Append step-by-step instructions for computing the threshold from this test."""
    sport = w.sport
    # Detect 1-mile vs 5K variant for run
    if sport == "run":
        is_mile = "mile" in w.id.lower() or "1mile" in w.id.lower()
        if is_mile:
            return """## How to compute your threshold from this test

1. Open the activity in Garmin Connect (web or mobile).
2. Find **Avg Pace** for the 1-mile main set (the actual TT lap, not warmup/cooldown).
3. Convert to seconds-per-km, then apply the 1-mile → threshold multiplier:
   ```
   mile_pace_sec_per_km = (mile_time_sec / 1.609)
   threshold_run_pace_sec_per_km = round(mile_pace_sec_per_km * 1.08)
   ```

   Example: 6:00 mile = 360 sec → 360/1.609 = 224 sec/km → × 1.08 = **242 sec/km** threshold.

4. Update `config/athlete.yaml`:
   ```yaml
   thresholds:
     threshold_run_pace_sec_per_km: 242
     threshold_run_last_tested: 2026-05-25   # today's date
   ```

5. Run `tri metrics rebuild` to recompute historical TSS with the new value.

Note: Mile TT slightly overestimates threshold pace vs a 5K TT. If you've done a recent 5K race, prefer that. If this is your first test in a while, this is a fine starting number — recompute after a 5K when convenient.
"""
        return """## How to compute your threshold from this test

1. Open the activity in Garmin Connect (web or mobile).
2. Find **Avg Pace** for the 5K main set (the full 5K, not warmup/cooldown). If you pressed lap at the start and end of the TT, it'll be the lap pace. Otherwise eyeball it from the splits.
3. Convert to seconds-per-km:
   ```
   threshold_run_pace_sec_per_km = (5K_total_time_sec / 5) + 9
   ```
   The `+9` is the threshold adjustment (≈ +15 sec/mile slower than 5K race pace).

   Example: 21:30 for 5K → 1290 sec → 1290/5 = 258 sec/km → **267 sec/km** threshold.

4. Update `config/athlete.yaml`:
   ```yaml
   thresholds:
     threshold_run_pace_sec_per_km: 267
     threshold_run_last_tested: 2026-05-25   # today's date
   ```

5. Optional: record `threshold_hr` from your avg HR during the last 10–15 min of the TT.

6. Run `tri metrics rebuild` to recompute historical TSS with the new value.
"""
    if sport == "swim":
        return """## How to compute your threshold from this test

1. Open the activity in Garmin Connect → switch to **Lengths** or **Laps** view.
2. Find your **400m time** and your **200m time** (the two max-effort efforts). They'll show as separate laps if you pressed the button between sets — otherwise read the per-length splits and total.
3. Compute CSS pace:
   ```
   css_sec_per_100m = (400_time_sec - 200_time_sec) / 2
   ```

   Example: 400 in 7:00 (420 sec), 200 in 3:20 (200 sec) → (420 - 200) / 2 = **110 sec/100m** (i.e., 1:50/100m).

4. Update `config/athlete.yaml`:
   ```yaml
   thresholds:
     css_pace_sec_per_100m: 110
     css_last_tested: 2026-05-27   # today's date
   ```

5. Run `tri metrics rebuild` to recompute historical TSS.

If the math feels off, [SwimSmooth's CSS calculator](https://www.swimsmooth.com/css) takes the two times directly and spits out CSS.
"""
    if sport == "bike":
        is_60min = "60min" in w.id.lower()
        if is_60min:
            return """## How to compute your threshold from this test

1. Open the activity in Garmin Connect.
2. Find **Avg Power** for the 60-min main set (the actual TT lap, not warmup/cooldown).
3. FTP = the avg power directly. No correction factor — by definition, FTP is the power you can hold for ~60 minutes.
   ```
   ftp_w = round(avg_power_60min)
   ```

   Example: avg 220W → FTP = **220W**.

Update `config/athlete.yaml`:
```yaml
thresholds:
  ftp_w: 220
  ftp_last_tested: 2026-05-29   # today's date
```

Run `tri metrics rebuild` to recompute historical TSS with the new value.

Note: 60-min TTs are punishing. Expect a few days of compromised training after. If the number is meaningfully different from a recent ramp/20-min estimate, this one wins.
"""
        return """## How to compute your threshold from this test

**If you did the 20-minute TT (this workout's protocol):**

1. Open the activity in Garmin Connect.
2. Find **Avg Power** for the 20-min main set (the actual TT lap, not warmup/cooldown).
3. Compute FTP:
   ```
   ftp_w = round(avg_power_20min * 0.95)
   ```
   Example: avg 230W → FTP = **218W**.

**If you did the FTP Ramp test on the Kickr instead:**

1. Open the activity in Garmin Connect.
2. Find your **Best 1-min Avg Power** (usually shown in the stats panel).
3. Compute FTP:
   ```
   ftp_w = round(best_1min_avg_power * 0.75)
   ```
   Example: 290W peak → FTP = **218W**.

Update `config/athlete.yaml`:
```yaml
thresholds:
  ftp_w: 218
  ftp_last_tested: 2026-05-29   # today's date
```

Run `tri metrics rebuild` to recompute historical TSS with the new value.
"""
    return ""


def render_overview(plan: WeekPlan, athlete_config: dict) -> str:
    """Render the week overview markdown."""
    t = plan.targets
    lines = []
    lines.append(f"# Week of {plan.week_of.isoformat()}")
    lines.append("")
    weeks_out = t.weeks_to_race if t.has_race else "n/a"
    lines.append(f"**Phase:** {t.phase.title()} · **Week:** {t.week_in_phase} · **Weeks to A-race:** {weeks_out}")
    a_race = athlete_config.get("races", {}).get("a_race", {})
    if a_race:
        lines.append(f"**A-race:** {a_race.get('name', '')}, {a_race.get('date', '')}")
    lines.append("")

    if t.return_mode.active:
        lines.append(f"> 🔄 **Return to training** — {t.return_mode.reason}")
        lines.append("")

    if t.is_race_sim_week:
        lines.append("> 🏁 **Race simulation week.** Saturday is a full sprint-distance sim (750m swim → 20km bike → 5km run). The rest of the week supports it: lower volume, Friday rest, easy openers. Treat the sim like race day for fueling and pacing.")
        lines.append("")
    elif t.is_testing_week:
        variant = t.test_variant or "short"
        lines.append(f"> ⚠️ **Testing week ({variant}).** Thresholds (CSS, FTP, run pace) are stale or missing. Three of this week's workouts are protocol tests. Take them seriously — guessed numbers will give you wrong zones for weeks.")
        lines.append("")
    elif t.is_recovery_week:
        lines.append("> 🔄 **Recovery week.** Volume drops ~30%. Resist the urge to make up for it.")
        lines.append("")

    lines.append("## Week targets")
    lines.append("")
    lines.append(f"| Metric | Target |")
    lines.append(f"|---|---|")
    lines.append(f"| Total hours | {t.total_hours} |")
    for sport, h in sorted(t.sport_hours.items()):
        lines.append(f"| {sport.title()} | {h}h |")
    lines.append(f"| Quality sessions | {t.quality_session_count} |")
    lines.append(f"| Bricks | {t.brick_count} |")
    lines.append("")

    lines.append("## The week at a glance")
    lines.append("")
    lines.append("| Day | Sport | Workout | Duration |")
    lines.append("|---|---|---|---|")
    for s in plan.sessions:
        if s.is_rest:
            lines.append(f"| {s.day.title()} {s.day_date.strftime('%m/%d')} | rest | — | — |")
        elif s.is_strength:
            lines.append(f"| {s.day.title()} {s.day_date.strftime('%m/%d')} | strength | {s.strength_class} | ~50 min |")
        elif s.workout:
            w = s.workout
            lines.append(f"| {s.day.title()} {s.day_date.strftime('%m/%d')} | {s.sport} | {w.name} | {int(w.duration_min)} min |")
        else:
            lines.append(f"| {s.day.title()} {s.day_date.strftime('%m/%d')} | {s.sport} | (TBD) | — |")
    lines.append("")

    if t.notes:
        lines.append("## What this week is doing")
        lines.append("")
        for note in t.notes:
            lines.append(f"- {note}")
        lines.append("")

    return "\n".join(lines)


def write_plan_to_disk(plan: WeekPlan, athlete_config: dict, output_dir: Path) -> list[Path]:
    """Write the overview + one file per session to output_dir, and clear this week's leftovers.

    Re-planning a week writes a new set of files but can't overwrite a file for a session that
    no longer exists — a swim moved from Wednesday to Saturday leaves the Wednesday file behind,
    and the directory then shows a session the plan doesn't contain. Any `{prefix}-*.md` this
    call didn't just write is removed. Scoped to this week's prefix: other weeks' plans in the
    same directory are never touched.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    iso_year, iso_week, _ = plan.week_of.isocalendar()
    prefix = f"{iso_year}-W{iso_week:02d}"

    overview_path = output_dir / f"{prefix}-overview.md"
    overview_path.write_text(render_overview(plan, athlete_config))
    written.append(overview_path)

    for s in plan.sessions:
        if s.is_rest:
            continue
        slug = session_slug(s)
        code = slot_code(prefix, s.day, s.sport)
        day_path = output_dir / f"{prefix}-{slug}.md"
        day_path.write_text(render_day(s, athlete_config, short_id=code))
        written.append(day_path)

    _remove_stale_files(output_dir, prefix, written)

    return written


def _remove_stale_files(output_dir: Path, prefix: str, written: list[Path]) -> None:
    """Delete `{prefix}-*.md` files in output_dir that this render didn't produce."""
    keep = {p.resolve() for p in written}
    for path in output_dir.glob(f"{prefix}-*.md"):
        if path.resolve() in keep:
            continue
        try:
            path.unlink()
            log.info("Removed stale plan file %s", path.name)
        except OSError as e:
            log.warning("Could not remove stale plan file %s (%s)", path.name, e)
