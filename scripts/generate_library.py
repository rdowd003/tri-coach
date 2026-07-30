"""Generate the initial workout library from structured Python data.

This script is run once to populate library/<sport>/*.yaml. Each workout is defined
as a Python dict, then serialized to YAML. Easier to author and review than typing 75
YAML files by hand. The YAML files are what the system actually reads at runtime.

Run from project root:
    python scripts/generate_library.py

Will refuse to overwrite existing files unless --force is given.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

import yaml


TODAY = date(2026, 5, 22)

# Common YAML dumper config: keep readable, no anchors
class LiteralStr(str):
    """A string subclass yaml will render as a block literal (preserves multiline)."""

yaml.add_representer(
    LiteralStr,
    lambda dumper, data: dumper.represent_scalar("tag:yaml.org,2002:str", data, style="|"),
)


# Shared component dicts to reduce repetition
def warmup_easy_500() -> dict:
    return {
        "kind": "warmup", "name": "Warmup", "distance_m": 500,
        "criticality": "required",
        "intervals": [
            {"reps": 1, "distance_m": 200, "stroke": "freestyle", "intensity": "easy",
             "rest_sec": 20, "note": "Loose and easy, get the feel"},
            {"reps": 6, "distance_m": 50, "stroke": "freestyle", "intensity": "easy",
             "rest_sec": 10, "note": "Build feel each 50"},
        ],
    }

def warmup_drill_400() -> dict:
    return {
        "kind": "warmup", "name": "Warmup with drills", "distance_m": 400,
        "criticality": "required",
        "intervals": [
            {"reps": 4, "distance_m": 50, "stroke": "freestyle", "intensity": "easy",
             "rest_sec": 10, "note": "Smooth and long"},
            {"reps": 4, "distance_m": 50, "stroke": "drill", "intensity": "easy",
             "rest_sec": 10, "note": "Pick a drill: catch-up, fingertip drag, or 6-kick switch"},
        ],
    }

def cooldown_easy(distance_m: int = 200) -> dict:
    return {
        "kind": "cooldown", "name": "Cooldown", "distance_m": distance_m,
        "criticality": "recommended",
        "intervals": [
            {"reps": 1, "distance_m": distance_m, "stroke": "choice", "intensity": "easy",
             "rest_sec": 0, "note": "Easy, smooth, any stroke. Float on your back the last 50."},
        ],
    }


# ========================================================================================
# SWIM WORKOUTS
# ========================================================================================

SWIMS = [
    # --- ENDURANCE ---
    {
        "id": "swim_endurance_2000",
        "name": "Aerobic endurance — 2000",
        "focus": "endurance",
        "purpose": "Build base aerobic capacity at controlled effort. Long steady work in the pool, focus on rhythm and breathing pattern.",
        "phase_fit": ["base", "build"],
        "duration_min": 50,
        "total_distance_m": 2000,
        "estimated_tss": 45,
        "steps": [
            warmup_easy_500(),
            {
                "kind": "main_set", "name": "Continuous aerobic", "distance_m": 1300,
                "criticality": "required",
                "intervals": [
                    {"reps": 1, "distance_m": 800, "stroke": "freestyle", "intensity": "aerobic",
                     "rest_sec": 30, "note": "Steady, controlled. Should feel like 'all day' pace."},
                    {"reps": 4, "distance_m": 100, "stroke": "freestyle", "intensity": "aerobic",
                     "rest_sec": 15, "note": "Hold same pace as the 800. Don't speed up."},
                    {"reps": 1, "distance_m": 100, "stroke": "freestyle", "intensity": "aerobic",
                     "rest_sec": 20, "note": "Final 100, smooth"},
                ],
            },
            cooldown_easy(200),
        ],
        "cues": [
            "Aerobic = conversational pace. You should be able to breathe every 3 strokes",
            "Count strokes on rep 1 of the 100s. Try to match on the last one.",
        ],
        "success_criteria": [
            "Completed the 800 without stopping at the wall",
            "Last 100 not slower than the average of the 100s",
        ],
        "tags": ["endurance", "aerobic", "midweek_weekend"],
        "source": "Standard masters endurance template",
    },
    {
        "id": "swim_endurance_2500_negative_split",
        "name": "Negative-split endurance — 2500",
        "focus": "endurance",
        "secondary_focus": ["pacing"],
        "purpose": "Build aerobic capacity with a pacing twist. Second half faster than first teaches restraint early and rewards finishing strong.",
        "phase_fit": ["base", "build"],
        "duration_min": 60,
        "total_distance_m": 2500,
        "estimated_tss": 55,
        "prerequisites": {"recent_swim_volume_m_per_week": 5000, "min_continuous_swim_m": 500},
        "steps": [
            warmup_easy_500(),
            {
                "kind": "main_set", "name": "Negative split set", "distance_m": 1800,
                "criticality": "required",
                "intervals": [
                    {"reps": 1, "distance_m": 900, "stroke": "freestyle", "intensity": "aerobic",
                     "rest_sec": 30, "note": "Easy aerobic. Save the legs."},
                    {"reps": 1, "distance_m": 900, "stroke": "freestyle", "intensity": "tempo",
                     "rest_sec": 0, "note": "Lift the pace. Aim 30-60 sec faster than first 900."},
                ],
            },
            cooldown_easy(200),
        ],
        "cues": [
            "First 900 feels TOO easy. That's correct.",
            "Settle into the new pace on the second 900 immediately — don't ramp slowly.",
        ],
        "success_criteria": ["Second 900 faster than first by at least 30 sec"],
        "tags": ["endurance", "pacing"],
    },

    # --- THRESHOLD / CSS ---
    {
        "id": "swim_css_8x100",
        "name": "CSS development — 8×100",
        "focus": "threshold",
        "secondary_focus": ["pacing"],
        "purpose": "Build sustainable speed at critical swim threshold. Short rest (15s) keeps you in the zone. Pacing matters more than going hard.",
        "phase_fit": ["base", "build"],
        "phase_avoid": ["taper"],
        "time_of_week_preference": "midweek",
        "duration_min": 45,
        "total_distance_m": 1800,
        "estimated_tss": 55,
        "prerequisites": {
            "recent_swim_volume_m_per_week": 3000,
            "has_threshold": "css_pace",
            "min_continuous_swim_m": 400,
        },
        "steps": [
            warmup_drill_400(),
            {
                "kind": "pre_main", "name": "Activation", "distance_m": 200,
                "criticality": "required",
                "intervals": [
                    {"reps": 4, "distance_m": 50, "stroke": "freestyle", "intensity": "aerobic",
                     "rest_sec": 15, "note": "Build pace through each, last one near CSS"},
                ],
            },
            {
                "kind": "main_set", "name": "CSS development", "distance_m": 800,
                "criticality": "required",
                "intervals": [
                    {"reps": 8, "distance_m": 100, "stroke": "freestyle", "intensity": "threshold",
                     "target": {"type": "pace_per_100", "value": "{css_pace}", "tolerance_sec": 2},
                     "rest_sec": 15,
                     "note": "Hold CSS pace exactly. If you drop more than 2s, take extra 10s rest."},
                ],
            },
            cooldown_easy(400),
        ],
        "cues": [
            "Pace = pace. Don't go out hot on rep 1, you'll pay on rep 6.",
            "Try breathing every 3 strokes. Drop to 2 only if you can't hold it.",
            "Count strokes on rep 1, try to hit same number on rep 8.",
        ],
        "success_criteria": [
            "All 8 reps within 2s of CSS pace",
            "Rep 8 not slower than rep 1 by more than 2s",
            "Stroke count rep 8 within 2 of rep 1",
            "RPE 7-8 on last 2 reps",
        ],
        "tags": ["css", "threshold", "midweek"],
        "source": "SwimSmooth CSS methodology, adapted",
    },
    {
        "id": "swim_css_10x100",
        "name": "CSS development — 10×100",
        "focus": "threshold",
        "purpose": "Progression from 8×100 once that's comfortable. More volume at CSS, same controlled intensity.",
        "phase_fit": ["base", "build"],
        "phase_avoid": ["taper"],
        "time_of_week_preference": "midweek",
        "duration_min": 50,
        "total_distance_m": 2000,
        "estimated_tss": 65,
        "prerequisites": {
            "recent_swim_volume_m_per_week": 5000,
            "has_threshold": "css_pace",
            "min_continuous_swim_m": 800,
        },
        "steps": [
            warmup_drill_400(),
            {
                "kind": "pre_main", "name": "Activation", "distance_m": 200,
                "criticality": "required",
                "intervals": [
                    {"reps": 4, "distance_m": 50, "stroke": "freestyle", "intensity": "aerobic",
                     "rest_sec": 15, "note": "Build to CSS pace on last 50"},
                ],
            },
            {
                "kind": "main_set", "name": "CSS development — extended", "distance_m": 1000,
                "criticality": "required",
                "intervals": [
                    {"reps": 10, "distance_m": 100, "stroke": "freestyle", "intensity": "threshold",
                     "target": {"type": "pace_per_100", "value": "{css_pace}", "tolerance_sec": 2},
                     "rest_sec": 15,
                     "note": "Same as 8×100 protocol, just two more. Reps 8-10 should hurt."},
                ],
            },
            cooldown_easy(400),
        ],
        "cues": [
            "Don't try to be faster — try to be more consistent",
            "If pace is dropping, extend rest before quitting",
        ],
        "success_criteria": ["8 of 10 reps within tolerance", "Finished the set"],
        "tags": ["css", "threshold"],
    },
    {
        "id": "swim_css_400_repeats",
        "name": "CSS endurance — 5×400",
        "focus": "threshold",
        "secondary_focus": ["endurance"],
        "purpose": "Race-distance-plus intervals at CSS. Builds sustained threshold capacity. The 400s teach you what holding race pace really feels like.",
        "phase_fit": ["build"],
        "duration_min": 60,
        "total_distance_m": 2700,
        "estimated_tss": 80,
        "prerequisites": {
            "recent_swim_volume_m_per_week": 6000,
            "has_threshold": "css_pace",
            "min_continuous_swim_m": 800,
        },
        "steps": [
            warmup_easy_500(),
            {
                "kind": "main_set", "name": "5×400 at CSS+5", "distance_m": 2000,
                "criticality": "required",
                "intervals": [
                    {"reps": 5, "distance_m": 400, "stroke": "freestyle", "intensity": "threshold",
                     "target": {"type": "pace_per_100", "value": "{css_pace} + 0:05", "tolerance_sec": 3},
                     "rest_sec": 45,
                     "note": "Slightly easier than CSS pace; sustained over 4 minutes per rep."},
                ],
            },
            cooldown_easy(200),
        ],
        "cues": [
            "These are not max effort 400s. They are 'controlled hard.'",
            "Treat each 400 like a race — even splits matter more than total time.",
        ],
        "success_criteria": ["All 5 reps within 3s/100 of target", "RPE 7-8"],
        "tags": ["css", "threshold", "endurance"],
    },

    # --- VO2 / SPRINT ---
    {
        "id": "swim_vo2_16x50",
        "name": "VO2 sharpener — 16×50",
        "focus": "vo2",
        "purpose": "Top-end speed and oxygen uptake. Short hard intervals with full recovery. Develops the gear above CSS that helps in race finishes and surges.",
        "phase_fit": ["build", "peak"],
        "phase_avoid": ["base", "taper"],
        "time_of_week_preference": "midweek",
        "duration_min": 50,
        "total_distance_m": 2000,
        "estimated_tss": 70,
        "prerequisites": {"recent_swim_volume_m_per_week": 5000, "has_threshold": "css_pace"},
        "steps": [
            warmup_drill_400(),
            {
                "kind": "pre_main", "name": "Activation", "distance_m": 200,
                "criticality": "required",
                "intervals": [
                    {"reps": 4, "distance_m": 50, "stroke": "freestyle", "intensity": "tempo",
                     "rest_sec": 20, "note": "Build to hard on the last"},
                ],
            },
            {
                "kind": "main_set", "name": "16×50 hard", "distance_m": 800,
                "criticality": "required",
                "intervals": [
                    {"reps": 4, "distance_m": 50, "stroke": "freestyle", "intensity": "hard",
                     "rest_sec": 30, "note": "Set 1: faster than CSS by 3-5 seconds"},
                    {"reps": 1, "distance_m": 100, "stroke": "choice", "intensity": "easy",
                     "rest_sec": 0, "note": "Easy 100 between sets"},
                    {"reps": 4, "distance_m": 50, "stroke": "freestyle", "intensity": "hard",
                     "rest_sec": 25, "note": "Set 2: same pace, less rest"},
                    {"reps": 1, "distance_m": 100, "stroke": "choice", "intensity": "easy",
                     "rest_sec": 0, "note": "Easy 100"},
                    {"reps": 4, "distance_m": 50, "stroke": "freestyle", "intensity": "hard",
                     "rest_sec": 20, "note": "Set 3: same pace, less rest"},
                    {"reps": 1, "distance_m": 100, "stroke": "choice", "intensity": "easy",
                     "rest_sec": 0, "note": "Easy 100"},
                    {"reps": 4, "distance_m": 50, "stroke": "freestyle", "intensity": "hard",
                     "rest_sec": 15, "note": "Set 4: hold pace, shortest rest"},
                ],
            },
            cooldown_easy(400),
        ],
        "cues": [
            "Hard does not mean max. You should be able to repeat.",
            "Get the breathing under control during the easy 100s.",
        ],
        "success_criteria": [
            "All 16 within 2 sec of each other",
            "Last 4 not noticeably slower than first 4",
        ],
        "tags": ["vo2", "speed", "race_prep"],
    },
    {
        "id": "swim_race_pace_8x75",
        "name": "Race pace 75s — 8×75",
        "focus": "race_prep",
        "purpose": "Sprint race pace simulation. 75m is close to sprint race 750m broken into manageable chunks. Practice going out at race effort, not max.",
        "phase_fit": ["peak", "taper"],
        "duration_min": 45,
        "total_distance_m": 1700,
        "estimated_tss": 55,
        "prerequisites": {"recent_swim_volume_m_per_week": 4000, "has_threshold": "css_pace"},
        "steps": [
            warmup_drill_400(),
            {
                "kind": "pre_main", "name": "Activation", "distance_m": 300,
                "criticality": "required",
                "intervals": [
                    {"reps": 6, "distance_m": 50, "stroke": "freestyle", "intensity": "tempo",
                     "rest_sec": 15, "note": "Build feel for race pace"},
                ],
            },
            {
                "kind": "main_set", "name": "8×75 at race pace", "distance_m": 600,
                "criticality": "required",
                "intervals": [
                    {"reps": 8, "distance_m": 75, "stroke": "freestyle", "intensity": "threshold",
                     "target": {"type": "pace_per_100", "value": "{css_pace} - 0:03"},
                     "rest_sec": 30,
                     "note": "Slightly faster than CSS. This is what sprint race pace feels like."},
                ],
            },
            cooldown_easy(400),
        ],
        "cues": [
            "If you can't hold this for 750m, you're going too hard.",
            "Find the rhythm that doesn't fall apart with no rest.",
        ],
        "success_criteria": ["All 8 within 1-2s", "Felt sustainable for race distance"],
        "tags": ["race_prep", "peak", "sprint_specific"],
    },

    # --- TECHNIQUE ---
    {
        "id": "swim_technique_drills_45min",
        "name": "Technique focus — drill set",
        "focus": "technique",
        "purpose": "Drill-heavy session to refine stroke. No volume goal, just better swimming. Pick 2-3 drills and rotate.",
        "phase_fit": ["testing", "base", "build", "taper"],
        "duration_min": 45,
        "total_distance_m": 1600,
        "estimated_tss": 30,
        "steps": [
            warmup_easy_500(),
            {
                "kind": "drill_set", "name": "Drill ladder", "distance_m": 1100,
                "criticality": "required",
                "intervals": [
                    {"reps": 4, "distance_m": 50, "stroke": "drill", "intensity": "easy",
                     "rest_sec": 15, "note": "Catch-up drill: full extension front, rotate, pull"},
                    {"reps": 4, "distance_m": 50, "stroke": "freestyle", "intensity": "aerobic",
                     "rest_sec": 10, "note": "Swim with the catch-up feel"},
                    {"reps": 4, "distance_m": 50, "stroke": "drill", "intensity": "easy",
                     "rest_sec": 15, "note": "Fingertip drag: pull elbow high, drag fingers"},
                    {"reps": 4, "distance_m": 50, "stroke": "freestyle", "intensity": "aerobic",
                     "rest_sec": 10, "note": "Swim with high-elbow recovery"},
                    {"reps": 3, "distance_m": 100, "stroke": "freestyle", "intensity": "aerobic",
                     "rest_sec": 20, "note": "Steady, integrate everything"},
                ],
            },
        ],
        "cues": [
            "Quality > quantity. Slow drills are better than fast bad ones.",
            "Pick drills that target your weak points. Common: high elbow, body rotation, breathing timing.",
        ],
        "success_criteria": ["Felt the drill cue carry over into the swim portion"],
        "tags": ["technique", "low_intensity"],
    },

    # --- RECOVERY ---
    {
        "id": "swim_recovery_1500",  # already created above; ensure consistency
        "name": "Recovery swim — 1500",
        "focus": "recovery",
        "purpose": "Active recovery. Easy aerobic swimming with stroke focus. Feel better after than before.",
        "phase_fit": ["testing", "base", "build", "peak", "taper"],
        "duration_min": 35,
        "total_distance_m": 1500,
        "estimated_tss": 25,
        "steps": [
            {
                "kind": "warmup", "name": "Loose warmup", "distance_m": 400,
                "criticality": "required",
                "intervals": [
                    {"reps": 1, "distance_m": 200, "stroke": "freestyle", "intensity": "easy",
                     "rest_sec": 20, "note": "Just get moving"},
                    {"reps": 4, "distance_m": 50, "stroke": "choice", "intensity": "easy",
                     "rest_sec": 15, "note": "Any stroke"},
                ],
            },
            {
                "kind": "drill_set", "name": "Easy drills", "distance_m": 600,
                "criticality": "recommended",
                "intervals": [
                    {"reps": 6, "distance_m": 50, "stroke": "drill", "intensity": "easy",
                     "rest_sec": 20, "note": "Pick 2 drills, alternate"},
                    {"reps": 6, "distance_m": 50, "stroke": "freestyle", "intensity": "easy",
                     "rest_sec": 15},
                ],
            },
            cooldown_easy(500),
        ],
        "cues": ["If you're checking the clock, you're going too hard"],
        "success_criteria": ["Felt more relaxed at end than start"],
        "tags": ["recovery", "easy"],
    },

    # --- LONG ---
    {
        "id": "swim_long_3000",
        "name": "Long aerobic — 3000",
        "focus": "endurance",
        "secondary_focus": ["long"],
        "purpose": "Build top-end endurance and confidence at distance. Mostly continuous swimming at controlled pace. Goal: still feel strong at the end.",
        "phase_fit": ["base", "build"],
        "duration_min": 70,
        "total_distance_m": 3000,
        "estimated_tss": 70,
        "prerequisites": {
            "recent_swim_volume_m_per_week": 7000,
            "min_continuous_swim_m": 1000,
        },
        "steps": [
            warmup_easy_500(),
            {
                "kind": "main_set", "name": "Aerobic distance", "distance_m": 2300,
                "criticality": "required",
                "intervals": [
                    {"reps": 1, "distance_m": 1500, "stroke": "freestyle", "intensity": "aerobic",
                     "rest_sec": 30, "note": "Steady continuous. Controlled."},
                    {"reps": 8, "distance_m": 100, "stroke": "freestyle", "intensity": "aerobic",
                     "rest_sec": 15, "note": "Same pace as the 1500"},
                ],
            },
            cooldown_easy(200),
        ],
        "cues": [
            "This is mileage, not a race. Settle in.",
            "Last 8×100 should feel like a continuation, not a new effort.",
        ],
        "success_criteria": ["Completed without breaking the 1500", "Last 100 not slower than first"],
        "tags": ["long", "endurance", "aerobic_capacity"],
    },

    # --- OPEN WATER PREP ---
    {
        "id": "swim_open_water_sim_2000",
        "name": "Open water simulation — 2000",
        "focus": "race_prep",
        "secondary_focus": ["technique"],
        "purpose": "Simulate open water demands in the pool: sighting, pack swimming awareness, continuous swimming without wall rest.",
        "phase_fit": ["build", "peak"],
        "duration_min": 50,
        "total_distance_m": 2000,
        "estimated_tss": 55,
        "prerequisites": {"recent_swim_volume_m_per_week": 5000, "min_continuous_swim_m": 600},
        "steps": [
            warmup_easy_500(),
            {
                "kind": "main_set", "name": "Sighting set", "distance_m": 1300,
                "criticality": "required",
                "intervals": [
                    {"reps": 1, "distance_m": 600, "stroke": "freestyle", "intensity": "aerobic",
                     "rest_sec": 30, "note": "Sight every 6-8 strokes — lift goggles only, don't break stroke"},
                    {"reps": 1, "distance_m": 400, "stroke": "freestyle", "intensity": "tempo",
                     "rest_sec": 30, "note": "Pace pickup. Keep sighting."},
                    {"reps": 1, "distance_m": 300, "stroke": "freestyle", "intensity": "tempo",
                     "rest_sec": 0, "note": "Race pace finish, sight every 4 strokes the last 100"},
                ],
            },
            cooldown_easy(200),
        ],
        "cues": [
            "Sight low and quick — head just out of water, eyes forward, back down",
            "Practice both sides — open water you don't get to pick the breathing side",
        ],
        "success_criteria": ["Sighted at least every 8 strokes throughout", "Stroke didn't break during sight"],
        "tags": ["open_water", "race_prep", "sighting"],
    },

    # --- KICK SET ---
    {
        "id": "swim_kick_set_1500",
        "name": "Kick development — 1500",
        "focus": "technique",
        "secondary_focus": ["endurance"],
        "purpose": "Build kick strength and leg endurance. Triathletes notoriously under-train kick because they save legs for bike/run, but a baseline matters for race pace and body position.",
        "phase_fit": ["base"],
        "duration_min": 40,
        "total_distance_m": 1500,
        "estimated_tss": 40,
        "equipment_optional": ["kickboard"],
        "steps": [
            warmup_easy_500(),
            {
                "kind": "main_set", "name": "Kick ladder", "distance_m": 800,
                "criticality": "required",
                "intervals": [
                    {"reps": 4, "distance_m": 50, "stroke": "kick", "intensity": "aerobic",
                     "rest_sec": 20, "note": "Kickboard, flutter kick, focus on long legs"},
                    {"reps": 4, "distance_m": 50, "stroke": "freestyle", "intensity": "aerobic",
                     "rest_sec": 15, "note": "Swim with kick awareness — try to feel the kick driving body"},
                    {"reps": 4, "distance_m": 50, "stroke": "kick", "intensity": "tempo",
                     "rest_sec": 25, "note": "Faster kick, board out front"},
                    {"reps": 4, "distance_m": 50, "stroke": "freestyle", "intensity": "tempo",
                     "rest_sec": 15, "note": "Pace pickup"},
                ],
            },
            cooldown_easy(200),
        ],
        "cues": ["Kick from the hip, not the knee", "Toes pointed, ankles loose"],
        "success_criteria": ["Got through all 4 kick sets without leg cramps"],
        "tags": ["kick", "technique", "base"],
    },

    # --- PULL SET ---
    {
        "id": "swim_pull_set_1800",
        "name": "Pull development — 1800",
        "focus": "technique",
        "secondary_focus": ["threshold"],
        "purpose": "Upper body strength endurance. Isolates the pull, which is the dominant propulsion in freestyle. Useful for you specifically given your strong lats from rowing background.",
        "phase_fit": ["base", "build"],
        "duration_min": 50,
        "total_distance_m": 1800,
        "estimated_tss": 55,
        "equipment_required": ["pull_buoy"],
        "prerequisites": {"recent_swim_volume_m_per_week": 4000},
        "steps": [
            warmup_easy_500(),
            {
                "kind": "main_set", "name": "Pull intervals", "distance_m": 1100,
                "criticality": "required",
                "intervals": [
                    {"reps": 1, "distance_m": 300, "stroke": "pull", "intensity": "aerobic",
                     "rest_sec": 30, "note": "Buoy between legs, no kick. Long pull, feel the catch."},
                    {"reps": 4, "distance_m": 100, "stroke": "pull", "intensity": "tempo",
                     "rest_sec": 20, "note": "Same buoy, hold tempo. This should feel strong."},
                    {"reps": 1, "distance_m": 400, "stroke": "pull", "intensity": "aerobic",
                     "rest_sec": 0, "note": "Long pull to finish, smooth"},
                ],
            },
            cooldown_easy(200),
        ],
        "cues": [
            "Buoy keeps legs up — focus entirely on pull mechanics",
            "Your lats are strong — use them. Pull from the back, not the arm.",
        ],
        "success_criteria": ["Felt the pull driving from the back and lat", "Held tempo on the 100s"],
        "tags": ["pull", "technique", "strength_endurance"],
    },
]

# Tag every swim workout
for w in SWIMS:
    w.setdefault("sport", "swim")
    w.setdefault("source", "SwimSmooth / standard masters templates")


# ========================================================================================
# BIKE WORKOUTS
# ========================================================================================

BIKES = [
    # --- ENDURANCE ---
    {
        "id": "bike_z2_60",
        "sport": "bike",
        "name": "Z2 aerobic — 60 min",
        "focus": "endurance",
        "purpose": "Base aerobic ride. Pure Z2 (~65-75% FTP). The foundation of every training plan. Boring is the point.",
        "phase_fit": ["testing", "base", "build", "peak"],
        "duration_min": 60,
        "estimated_tss": 50,
        "steps": [
            {
                "kind": "warmup", "name": "Easy spin", "duration_min": 10,
                "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 600, "intensity": "easy",
                     "target": {"type": "power_watts", "value": "{ftp} * 0.55"},
                     "note": "Spin up cadence, easy power"},
                ],
            },
            {
                "kind": "main_set", "name": "Z2 steady", "duration_min": 45,
                "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 2700, "intensity": "aerobic",
                     "target": {"type": "power_watts", "value": "{ftp} * 0.70", "tolerance_pct": 0.05},
                     "note": "65-75% FTP. Conversational. If you can't say 'I love training' in one breath, ease up."},
                ],
            },
            {
                "kind": "cooldown", "name": "Spin out", "duration_min": 5,
                "criticality": "recommended",
                "intervals": [
                    {"reps": 1, "duration_sec": 300, "intensity": "easy",
                     "target": {"type": "power_watts", "value": "{ftp} * 0.50"}},
                ],
            },
        ],
        "cues": [
            "Cadence 85-95. Higher cadence = less muscular strain.",
            "If HR drifts above Z2, drop the power — let it come back.",
            "Z2 builds the engine. Trust the process.",
        ],
        "success_criteria": ["Average power within 5% of target", "HR stayed mostly Z2"],
        "tags": ["z2", "endurance", "base", "indoor_or_outdoor"],
    },
    {
        "id": "bike_z2_90",
        "sport": "bike",
        "name": "Z2 aerobic — 90 min",
        "focus": "endurance",
        "purpose": "Longer Z2. Same intent, more duration. Builds aerobic durability.",
        "phase_fit": ["base", "build"],
        "duration_min": 90,
        "estimated_tss": 80,
        "steps": [
            {
                "kind": "warmup", "name": "Easy spin", "duration_min": 10, "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 600, "intensity": "easy",
                     "target": {"type": "power_watts", "value": "{ftp} * 0.55"}},
                ],
            },
            {
                "kind": "main_set", "name": "Z2 steady — long", "duration_min": 75, "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 4500, "intensity": "aerobic",
                     "target": {"type": "power_watts", "value": "{ftp} * 0.70", "tolerance_pct": 0.05},
                     "note": "Hold the power. Manage HR drift — drop watts if HR climbs above Z2."},
                ],
            },
            {
                "kind": "cooldown", "name": "Easy spin out", "duration_min": 5, "criticality": "recommended",
                "intervals": [{"reps": 1, "duration_sec": 300, "intensity": "easy"}],
            },
        ],
        "cues": ["The point is duration at controlled intensity", "Eat and drink throughout if outside"],
        "success_criteria": ["Held Z2 for full 75 minutes", "TSS within 10% of target"],
        "tags": ["z2", "endurance", "long"],
    },
    {
        "id": "bike_long_z2_120",
        "sport": "bike",
        "name": "Long aerobic — 2 hour",
        "focus": "endurance",
        "secondary_focus": ["long"],
        "purpose": "The classic long Z2 ride. Builds aerobic capacity, fat utilization, and mental fortitude. Outside if possible — solo or group.",
        "phase_fit": ["base", "build"],
        "time_of_week_preference": "weekend",
        "duration_min": 120,
        "estimated_tss": 110,
        "prerequisites": {"recent_bike_min_per_week": 180},
        "steps": [
            {
                "kind": "warmup", "name": "Spin up", "duration_min": 15, "criticality": "required",
                "intervals": [{"reps": 1, "duration_sec": 900, "intensity": "easy",
                              "target": {"type": "power_watts", "value": "{ftp} * 0.60"}}],
            },
            {
                "kind": "main_set", "name": "Long Z2", "duration_min": 95, "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 5700, "intensity": "aerobic",
                     "target": {"type": "power_watts", "value": "{ftp} * 0.68", "tolerance_pct": 0.07},
                     "note": "Settle in. 65-75% FTP. Two hours is plenty of time to make mistakes."},
                ],
            },
            {
                "kind": "cooldown", "name": "Roll it home", "duration_min": 10, "criticality": "recommended",
                "intervals": [{"reps": 1, "duration_sec": 600, "intensity": "easy"}],
            },
        ],
        "cues": [
            "Fuel from the start. 60-90g carbs per hour for rides this long.",
            "Outside: don't chase Strava segments. This is endurance, not a hammerfest.",
            "If with a group, watch the surges. Hold your power.",
        ],
        "success_criteria": ["Felt strong at 90 minutes", "TSS within target band"],
        "tags": ["long", "endurance", "z2", "weekend"],
    },

    # --- SWEET SPOT ---
    {
        "id": "bike_sweet_spot_3x12",
        "sport": "bike",
        "name": "Sweet spot — 3×12",
        "focus": "threshold",
        "secondary_focus": ["tempo"],
        "purpose": "Sweet spot (88-93% FTP) is the highest-ROI zone for time-crunched athletes. Substantial fitness gains with less recovery cost than threshold.",
        "phase_fit": ["base", "build"],
        "time_of_week_preference": "midweek",
        "duration_min": 75,
        "estimated_tss": 85,
        "prerequisites": {"recent_bike_min_per_week": 120, "has_threshold": "ftp"},
        "steps": [
            {
                "kind": "warmup", "name": "Warmup with primer", "duration_min": 15, "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 600, "intensity": "easy",
                     "target": {"type": "power_watts", "value": "{ftp} * 0.55"}},
                    {"reps": 3, "duration_sec": 30, "intensity": "hard",
                     "target": {"type": "power_watts", "value": "{ftp} * 1.05"},
                     "rest_sec": 60, "note": "Short primers to open up legs"},
                ],
            },
            {
                "kind": "main_set", "name": "3×12 min sweet spot", "duration_min": 48, "criticality": "required",
                "intervals": [
                    {"reps": 3, "duration_sec": 720, "intensity": "threshold",
                     "target": {"type": "power_watts", "value": "{ftp} * 0.90", "tolerance_pct": 0.04},
                     "rest_sec": 240,
                     "note": "88-93% FTP. Should feel 'comfortably hard' — talking in short sentences only."},
                ],
            },
            {
                "kind": "cooldown", "name": "Spin down", "duration_min": 12, "criticality": "recommended",
                "intervals": [{"reps": 1, "duration_sec": 720, "intensity": "easy"}],
            },
        ],
        "cues": [
            "Pace it. The third rep should not be the hardest.",
            "Cadence 85-95. Don't grind.",
        ],
        "success_criteria": ["All 3 intervals within 4% of target", "Could've done a 4th if needed"],
        "tags": ["sweet_spot", "threshold", "midweek"],
    },
    {
        "id": "bike_sweet_spot_4x10",
        "sport": "bike",
        "name": "Sweet spot — 4×10",
        "focus": "threshold",
        "purpose": "Slightly shorter intervals, one more rep. Builds repeatability at sweet spot.",
        "phase_fit": ["base", "build"],
        "duration_min": 75,
        "estimated_tss": 85,
        "prerequisites": {"recent_bike_min_per_week": 150, "has_threshold": "ftp"},
        "steps": [
            {
                "kind": "warmup", "name": "Warmup with primer", "duration_min": 15, "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 600, "intensity": "easy"},
                    {"reps": 3, "duration_sec": 30, "intensity": "hard", "rest_sec": 60},
                ],
            },
            {
                "kind": "main_set", "name": "4×10 sweet spot", "duration_min": 50, "criticality": "required",
                "intervals": [
                    {"reps": 4, "duration_sec": 600, "intensity": "threshold",
                     "target": {"type": "power_watts", "value": "{ftp} * 0.91", "tolerance_pct": 0.04},
                     "rest_sec": 150, "note": "Slightly harder than 3×12 since intervals shorter"},
                ],
            },
            {
                "kind": "cooldown", "name": "Spin down", "duration_min": 10, "criticality": "recommended",
                "intervals": [{"reps": 1, "duration_sec": 600, "intensity": "easy"}],
            },
        ],
        "cues": ["Negative split: rep 4 should be the strongest"],
        "success_criteria": ["4 reps complete within target band"],
        "tags": ["sweet_spot", "threshold"],
    },

    # --- THRESHOLD ---
    {
        "id": "bike_threshold_2x15",
        "sport": "bike",
        "name": "Threshold — 2×15",
        "focus": "threshold",
        "purpose": "Classic threshold work. 15 min at FTP is hard but sustainable. Raises your ceiling.",
        "phase_fit": ["build", "peak"],
        "phase_avoid": ["taper"],
        "duration_min": 75,
        "estimated_tss": 95,
        "prerequisites": {"recent_bike_min_per_week": 180, "has_threshold": "ftp"},
        "steps": [
            {
                "kind": "warmup", "name": "Build warmup", "duration_min": 20, "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 600, "intensity": "easy"},
                    {"reps": 1, "duration_sec": 300, "intensity": "aerobic",
                     "target": {"type": "power_watts", "value": "{ftp} * 0.75"}},
                    {"reps": 3, "duration_sec": 60, "intensity": "tempo",
                     "target": {"type": "power_watts", "value": "{ftp} * 0.95"},
                     "rest_sec": 60, "note": "Primers — taste of threshold"},
                ],
            },
            {
                "kind": "main_set", "name": "2×15 at threshold", "duration_min": 36, "criticality": "required",
                "intervals": [
                    {"reps": 2, "duration_sec": 900, "intensity": "threshold",
                     "target": {"type": "power_watts", "value": "{ftp} * 0.99", "tolerance_pct": 0.03},
                     "rest_sec": 360,
                     "note": "Just under FTP. 'On the edge but in control.' Last minute will be hard."},
                ],
            },
            {
                "kind": "cooldown", "name": "Easy spin", "duration_min": 12, "criticality": "recommended",
                "intervals": [{"reps": 1, "duration_sec": 720, "intensity": "easy"}],
            },
        ],
        "cues": [
            "Get to target watts within first 30 sec, then hold",
            "If you start dropping, you went out too hard",
        ],
        "success_criteria": ["Average power within 3% FTP for both intervals", "Could've done one more rep at lower intensity"],
        "tags": ["threshold", "build"],
    },
    {
        "id": "bike_threshold_3x10",
        "sport": "bike",
        "name": "Threshold — 3×10",
        "focus": "threshold",
        "purpose": "Threshold work with shorter intervals and more reps. Builds threshold repeatability.",
        "phase_fit": ["build", "peak"],
        "duration_min": 75,
        "estimated_tss": 95,
        "prerequisites": {"recent_bike_min_per_week": 180, "has_threshold": "ftp"},
        "steps": [
            {
                "kind": "warmup", "name": "Build warmup", "duration_min": 15, "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 600, "intensity": "easy"},
                    {"reps": 3, "duration_sec": 60, "intensity": "hard", "rest_sec": 60},
                ],
            },
            {
                "kind": "main_set", "name": "3×10 threshold", "duration_min": 48, "criticality": "required",
                "intervals": [
                    {"reps": 3, "duration_sec": 600, "intensity": "threshold",
                     "target": {"type": "power_watts", "value": "{ftp} * 1.00", "tolerance_pct": 0.03},
                     "rest_sec": 360, "note": "Exactly FTP for 10 min. Repeat 3 times."},
                ],
            },
            {
                "kind": "cooldown", "name": "Spin down", "duration_min": 12, "criticality": "recommended",
                "intervals": [{"reps": 1, "duration_sec": 720, "intensity": "easy"}],
            },
        ],
        "cues": ["Don't go out hot on rep 1 — rep 3 should be the test"],
        "success_criteria": ["All 3 at or above FTP", "Rep 3 not slower than rep 1"],
        "tags": ["threshold"],
    },

    # --- VO2 ---
    {
        "id": "bike_vo2_5x3",
        "sport": "bike",
        "name": "VO2 — 5×3 min",
        "focus": "vo2",
        "purpose": "VO2 max intervals. Short, hard, with full recovery. Builds top-end power that helps in surges and breakaways.",
        "phase_fit": ["build"],
        "phase_avoid": ["base", "taper"],
        "duration_min": 65,
        "estimated_tss": 90,
        "prerequisites": {"recent_bike_min_per_week": 240, "has_threshold": "ftp"},
        "steps": [
            {
                "kind": "warmup", "name": "Long warmup", "duration_min": 20, "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 600, "intensity": "easy"},
                    {"reps": 1, "duration_sec": 300, "intensity": "tempo",
                     "target": {"type": "power_watts", "value": "{ftp} * 0.80"}},
                    {"reps": 4, "duration_sec": 30, "intensity": "hard",
                     "target": {"type": "power_watts", "value": "{ftp} * 1.20"},
                     "rest_sec": 60, "note": "Open up the top end"},
                ],
            },
            {
                "kind": "main_set", "name": "5×3 min VO2", "duration_min": 35, "criticality": "required",
                "intervals": [
                    {"reps": 5, "duration_sec": 180, "intensity": "hard",
                     "target": {"type": "power_watts", "value": "{ftp} * 1.15", "tolerance_pct": 0.05},
                     "rest_sec": 240,
                     "note": "115% FTP. Last 30 sec should hurt. Full recovery between."},
                ],
            },
            {
                "kind": "cooldown", "name": "Long cooldown", "duration_min": 10, "criticality": "required",
                "intervals": [{"reps": 1, "duration_sec": 600, "intensity": "easy",
                              "note": "Critical for recovery from VO2 work"}],
            },
        ],
        "cues": [
            "These are HARD. If rep 1 feels easy, you're going too hard.",
            "Cadence stays high — 95+. Don't grind.",
            "Recovery is real recovery. Spin easy.",
        ],
        "success_criteria": ["All 5 reps at or above target", "Last rep within 5% of first rep"],
        "tags": ["vo2", "build"],
    },

    # --- RACE PACE / BRICK ---
    {
        "id": "bike_race_pace_2x10",
        "sport": "bike",
        "name": "Race pace — 2×10 min",
        "focus": "race_prep",
        "purpose": "Sprint tri bike pace simulation. 20K race effort broken into 2 chunks. Practice sustainable race power.",
        "phase_fit": ["peak", "taper"],
        "duration_min": 60,
        "estimated_tss": 75,
        "prerequisites": {"recent_bike_min_per_week": 180, "has_threshold": "ftp"},
        "brick_compatible": True,
        "steps": [
            {
                "kind": "warmup", "name": "Warmup", "duration_min": 15, "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 600, "intensity": "easy"},
                    {"reps": 3, "duration_sec": 60, "intensity": "tempo",
                     "target": {"type": "power_watts", "value": "{ftp} * 0.95"},
                     "rest_sec": 60},
                ],
            },
            {
                "kind": "main_set", "name": "2×10 race pace", "duration_min": 30, "criticality": "required",
                "intervals": [
                    {"reps": 2, "duration_sec": 600, "intensity": "threshold",
                     "target": {"type": "power_watts", "value": "{ftp} * 0.92", "tolerance_pct": 0.04},
                     "rest_sec": 300,
                     "note": "Sprint tri race power is ~88-95% FTP. Find what you can hold for 30 min off the bike."},
                ],
            },
            {
                "kind": "cooldown", "name": "Spin down", "duration_min": 5, "criticality": "recommended",
                "intervals": [{"reps": 1, "duration_sec": 300, "intensity": "easy"}],
            },
        ],
        "cues": [
            "Find race-day cadence and power; this is rehearsal",
            "If doing as brick: transition fast at end and run 10 min easy",
        ],
        "success_criteria": ["Held target power both intervals", "Felt sustainable off the bike"],
        "tags": ["race_prep", "brick_compatible", "sprint_specific"],
    },

    # --- RECOVERY ---
    {
        "id": "bike_recovery_30",
        "sport": "bike",
        "name": "Recovery spin — 30 min",
        "focus": "recovery",
        "purpose": "Active recovery between hard sessions. Easy spinning, no goals.",
        "phase_fit": ["testing", "base", "build", "peak", "taper"],
        "duration_min": 30,
        "estimated_tss": 15,
        "steps": [
            {
                "kind": "main_set", "name": "Easy spin", "duration_min": 30, "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 1800, "intensity": "easy",
                     "target": {"type": "power_watts", "value": "{ftp} * 0.50"},
                     "note": "Below Z2. High cadence (95+). Pure blood flow."},
                ],
            },
        ],
        "cues": ["If it feels like work, slow down"],
        "success_criteria": ["Legs feel looser after"],
        "tags": ["recovery", "easy"],
    },

    # --- TESTS go in tests/ ---
]

# Tag every bike workout with sport=bike
for w in BIKES:
    w.setdefault("sport", "bike")
    w.setdefault("source", "Standard cycling templates, FTP-based; coaching consensus")

# ========================================================================================
# RUN WORKOUTS
# ========================================================================================

RUNS = [
    # --- EASY / Z2 ---
    {
        "id": "run_easy_30",
        "sport": "run",
        "name": "Easy run — 30 min",
        "focus": "endurance",
        "purpose": "Easy aerobic run. Conversational pace. Recovery between quality sessions or bricks.",
        "phase_fit": ["testing", "base", "build", "peak", "taper"],
        "duration_min": 30,
        "total_distance_m": 4800,
        "estimated_tss": 30,
        "steps": [
            {
                "kind": "main_set", "name": "Easy aerobic", "duration_min": 30, "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 1800, "intensity": "easy",
                     "target": {"type": "pace_per_km", "value": "{threshold_run_pace} + 1:30"},
                     "note": "90 sec/km slower than threshold pace. Should feel light."},
                ],
            },
        ],
        "cues": ["If breathing through nose comfortably, pace is right"],
        "success_criteria": ["Conversational throughout", "Could keep going at end"],
        "tags": ["easy", "z2", "short"],
    },
    {
        "id": "run_easy_45",
        "sport": "run",
        "name": "Easy run — 45 min",
        "focus": "endurance",
        "purpose": "Standard mid-week aerobic run. Z2.",
        "phase_fit": ["testing", "base", "build"],
        "duration_min": 45,
        "total_distance_m": 7200,
        "estimated_tss": 45,
        "steps": [
            {
                "kind": "main_set", "name": "Easy aerobic", "duration_min": 45, "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 2700, "intensity": "easy",
                     "target": {"type": "pace_per_km", "value": "{threshold_run_pace} + 1:15"},
                     "note": "Comfortable pace, can hold a conversation"},
                ],
            },
        ],
        "cues": ["Run by feel, not pace. HR should stay Z2."],
        "success_criteria": ["Z2 throughout", "Felt easy"],
        "tags": ["easy", "z2"],
    },
    {
        "id": "run_easy_60",
        "sport": "run",
        "name": "Easy run — 60 min",
        "focus": "endurance",
        "purpose": "Longer aerobic. Below long-run distance but builds aerobic capacity.",
        "phase_fit": ["base", "build"],
        "duration_min": 60,
        "total_distance_m": 9600,
        "estimated_tss": 60,
        "steps": [
            {
                "kind": "main_set", "name": "Easy aerobic — 60 min", "duration_min": 60, "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 3600, "intensity": "easy",
                     "target": {"type": "pace_per_km", "value": "{threshold_run_pace} + 1:15"}},
                ],
            },
        ],
        "cues": ["This is base mileage, not a workout"],
        "success_criteria": ["Stayed easy throughout"],
        "tags": ["easy", "z2"],
    },

    # --- TEMPO ---
    {
        "id": "run_tempo_20",
        "sport": "run",
        "name": "Tempo run — 20 min continuous",
        "focus": "tempo",
        "purpose": "Continuous tempo. Builds lactate threshold. 'Comfortably hard' — hard to talk in full sentences.",
        "phase_fit": ["base", "build"],
        "time_of_week_preference": "midweek",
        "duration_min": 45,
        "total_distance_m": 7500,
        "estimated_tss": 65,
        "prerequisites": {"recent_run_mi_per_week": 10, "has_threshold": "threshold_run_pace"},
        "steps": [
            {
                "kind": "warmup", "name": "Warmup jog", "duration_min": 12, "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 720, "intensity": "easy",
                     "target": {"type": "pace_per_km", "value": "{threshold_run_pace} + 1:30"}},
                ],
            },
            {
                "kind": "main_set", "name": "Tempo — 20 min", "duration_min": 20, "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 1200, "intensity": "tempo",
                     "target": {"type": "pace_per_km", "value": "{threshold_run_pace} + 0:15", "tolerance_sec": 5},
                     "note": "15 sec/km slower than threshold. Comfortably hard."},
                ],
            },
            {
                "kind": "cooldown", "name": "Easy jog", "duration_min": 13, "criticality": "recommended",
                "intervals": [{"reps": 1, "duration_sec": 780, "intensity": "easy"}],
            },
        ],
        "cues": [
            "Pace control matters. Don't drift faster.",
            "If HR climbs above tempo zone in last 5 min, you went too hot",
        ],
        "success_criteria": ["Average pace within 5 sec/km of target", "HR stayed tempo zone"],
        "tags": ["tempo", "threshold", "midweek"],
    },
    {
        "id": "run_tempo_2x10",
        "sport": "run",
        "name": "Tempo — 2×10 min",
        "focus": "tempo",
        "purpose": "Tempo broken into two pieces with short recovery. Less daunting than 20 continuous; same training effect.",
        "phase_fit": ["base", "build"],
        "duration_min": 50,
        "total_distance_m": 8000,
        "estimated_tss": 65,
        "prerequisites": {"recent_run_mi_per_week": 10, "has_threshold": "threshold_run_pace"},
        "steps": [
            {
                "kind": "warmup", "name": "Warmup", "duration_min": 12, "criticality": "required",
                "intervals": [{"reps": 1, "duration_sec": 720, "intensity": "easy"}],
            },
            {
                "kind": "main_set", "name": "2×10 tempo", "duration_min": 25, "criticality": "required",
                "intervals": [
                    {"reps": 2, "duration_sec": 600, "intensity": "tempo",
                     "target": {"type": "pace_per_km", "value": "{threshold_run_pace} + 0:10", "tolerance_sec": 5},
                     "rest_sec": 300, "note": "10 sec/km slower than threshold. Recovery jog between."},
                ],
            },
            {
                "kind": "cooldown", "name": "Easy jog", "duration_min": 13, "criticality": "recommended",
                "intervals": [{"reps": 1, "duration_sec": 780, "intensity": "easy"}],
            },
        ],
        "cues": ["Rep 2 should match rep 1 — don't go out hot"],
        "success_criteria": ["Both reps within target pace band"],
        "tags": ["tempo", "threshold"],
    },

    # --- INTERVAL / VO2 ---
    {
        "id": "run_intervals_6x400",
        "sport": "run",
        "name": "Intervals — 6×400m",
        "focus": "vo2",
        "secondary_focus": ["speed"],
        "purpose": "VO2/speed work. 400s at 5K pace. Builds top-end and turnover.",
        "phase_fit": ["build", "peak"],
        "phase_avoid": ["base", "taper"],
        "duration_min": 50,
        "total_distance_m": 7000,
        "estimated_tss": 70,
        "prerequisites": {"recent_run_mi_per_week": 12, "has_threshold": "threshold_run_pace"},
        "steps": [
            {
                "kind": "warmup", "name": "Warmup + strides", "duration_min": 15, "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 720, "intensity": "easy"},
                    {"reps": 4, "duration_sec": 20, "intensity": "hard",
                     "rest_sec": 60, "note": "Strides — open up the legs, 80% effort"},
                ],
            },
            {
                "kind": "main_set", "name": "6×400m", "duration_min": 25, "criticality": "required",
                "intervals": [
                    {"reps": 6, "distance_m": 400, "intensity": "hard",
                     "target": {"type": "pace_per_km", "value": "{threshold_run_pace} - 0:20"},
                     "rest_sec": 90,
                     "note": "5K pace, ~20 sec/km faster than threshold. 90 sec jog recovery."},
                ],
            },
            {
                "kind": "cooldown", "name": "Cooldown jog", "duration_min": 10, "criticality": "required",
                "intervals": [{"reps": 1, "duration_sec": 600, "intensity": "easy"}],
            },
        ],
        "cues": [
            "Even effort. Rep 6 should match rep 1.",
            "If pace dropping by rep 4, you went too hard early.",
        ],
        "success_criteria": ["All 6 within 3 sec of each other", "Form held through last rep"],
        "tags": ["vo2", "intervals", "track"],
    },
    {
        "id": "run_intervals_4x800",
        "sport": "run",
        "name": "Intervals — 4×800m",
        "focus": "vo2",
        "secondary_focus": ["threshold"],
        "purpose": "Longer intervals. Threshold/VO2 blend. Builds sustainable speed.",
        "phase_fit": ["build", "peak"],
        "duration_min": 55,
        "total_distance_m": 8000,
        "estimated_tss": 75,
        "prerequisites": {"recent_run_mi_per_week": 12, "has_threshold": "threshold_run_pace"},
        "steps": [
            {
                "kind": "warmup", "name": "Warmup + strides", "duration_min": 15, "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 720, "intensity": "easy"},
                    {"reps": 4, "duration_sec": 20, "intensity": "hard", "rest_sec": 60},
                ],
            },
            {
                "kind": "main_set", "name": "4×800m", "duration_min": 28, "criticality": "required",
                "intervals": [
                    {"reps": 4, "distance_m": 800, "intensity": "hard",
                     "target": {"type": "pace_per_km", "value": "{threshold_run_pace} - 0:10"},
                     "rest_sec": 150,
                     "note": "10K to 5K pace. 2:30 jog rest between."},
                ],
            },
            {
                "kind": "cooldown", "name": "Cooldown", "duration_min": 10, "criticality": "required",
                "intervals": [{"reps": 1, "duration_sec": 600, "intensity": "easy"}],
            },
        ],
        "cues": ["Pace yourself — 800 is long enough to blow up if you sprint", "Recovery jog, not walking"],
        "success_criteria": ["All 4 within 5 sec of each other"],
        "tags": ["intervals", "threshold", "vo2"],
    },
    {
        "id": "run_intervals_mile_repeats",
        "sport": "run",
        "name": "Mile repeats — 3×1mi",
        "focus": "threshold",
        "secondary_focus": ["vo2"],
        "purpose": "Threshold-pace mile repeats. Classic 10K race-prep workout.",
        "phase_fit": ["build", "peak"],
        "duration_min": 60,
        "total_distance_m": 9600,
        "estimated_tss": 85,
        "prerequisites": {"recent_run_mi_per_week": 15, "has_threshold": "threshold_run_pace"},
        "steps": [
            {
                "kind": "warmup", "name": "Warmup", "duration_min": 15, "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 720, "intensity": "easy"},
                    {"reps": 4, "duration_sec": 20, "intensity": "hard", "rest_sec": 60},
                ],
            },
            {
                "kind": "main_set", "name": "3×1 mile", "duration_min": 30, "criticality": "required",
                "intervals": [
                    {"reps": 3, "distance_m": 1609, "intensity": "threshold",
                     "target": {"type": "pace_per_mile", "value": "{threshold_run_pace_mi}"},
                     "rest_sec": 180, "note": "Each mile at threshold (~10K race pace). 3 min jog recovery."},
                ],
            },
            {
                "kind": "cooldown", "name": "Cooldown", "duration_min": 12, "criticality": "required",
                "intervals": [{"reps": 1, "duration_sec": 720, "intensity": "easy"}],
            },
        ],
        "cues": ["Pace = pace. Mile 3 should match mile 1.", "Cadence above 170"],
        "success_criteria": ["All 3 miles within 5 sec", "Form intact through mile 3"],
        "tags": ["threshold", "mile_repeats"],
    },

    # --- LONG ---
    {
        "id": "run_long_60_solo",
        "sport": "run",
        "name": "Long run — 60 min solo",
        "focus": "long",
        "secondary_focus": ["endurance"],
        "purpose": "Weekend long run. Standard 6-7 mile endurance run at easy pace.",
        "phase_fit": ["base", "build"],
        "time_of_week_preference": "weekend",
        "duration_min": 60,
        "total_distance_m": 9600,
        "estimated_tss": 60,
        "prerequisites": {"recent_run_mi_per_week": 12},
        "steps": [
            {
                "kind": "main_set", "name": "Long aerobic", "duration_min": 60, "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 3600, "intensity": "easy",
                     "target": {"type": "pace_per_km", "value": "{threshold_run_pace} + 1:00"},
                     "note": "60 sec/km slower than threshold. Easy enough to talk."},
                ],
            },
        ],
        "cues": ["Start easier than you think — last 20 min should match the first"],
        "success_criteria": ["Stayed easy throughout", "Could've kept going"],
        "tags": ["long", "weekend", "endurance"],
    },
    {
        "id": "run_long_75_solo",
        "sport": "run",
        "name": "Long run — 75 min solo",
        "focus": "long",
        "purpose": "Longer base-builder. 7-8 miles for someone running threshold ~6:30/mi.",
        "phase_fit": ["base", "build"],
        "time_of_week_preference": "weekend",
        "duration_min": 75,
        "total_distance_m": 11250,
        "estimated_tss": 75,
        "prerequisites": {"recent_run_mi_per_week": 15},
        "steps": [
            {
                "kind": "main_set", "name": "Long aerobic — 75", "duration_min": 75, "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 4500, "intensity": "easy",
                     "target": {"type": "pace_per_km", "value": "{threshold_run_pace} + 1:00"}},
                ],
            },
        ],
        "cues": ["Fuel if needed past 60 min"],
        "success_criteria": ["Felt strong at 60 min"],
        "tags": ["long", "weekend"],
    },

    # --- BRICK RUN ---
    {
        "id": "run_brick_10",
        "sport": "run",
        "name": "Brick run — 10 min off bike",
        "focus": "race_prep",
        "purpose": "Short brick run after bike. Just enough to teach your legs the transition feel.",
        "phase_fit": ["base", "build"],
        "brick_compatible": True,
        "duration_min": 10,
        "total_distance_m": 1600,
        "estimated_tss": 15,
        "steps": [
            {
                "kind": "main_set", "name": "Off-bike run", "duration_min": 10, "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 600, "intensity": "aerobic",
                     "target": {"type": "pace_per_km", "value": "{threshold_run_pace} + 0:45"},
                     "note": "First 2 min legs will feel like cement. Push through."},
                ],
            },
        ],
        "cues": ["High cadence helps the transition", "Run by feel, not pace, the first 2 min"],
        "success_criteria": ["Got through the cement-legs phase", "Found a rhythm by minute 5"],
        "tags": ["brick", "race_prep"],
    },
    {
        "id": "run_brick_20_race_pace",
        "sport": "run",
        "name": "Brick run — 20 min race pace off bike",
        "focus": "race_prep",
        "purpose": "Sprint-tri brick. 20 min at race pace after a race-pace bike. Specificity.",
        "phase_fit": ["build", "peak"],
        "brick_compatible": True,
        "duration_min": 25,
        "total_distance_m": 4500,
        "estimated_tss": 35,
        "steps": [
            {
                "kind": "main_set", "name": "Race-pace brick", "duration_min": 20, "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 1200, "intensity": "tempo",
                     "target": {"type": "pace_per_km", "value": "{threshold_run_pace} + 0:10"},
                     "note": "Sprint tri race pace. Holds 5K-10K effort off the bike."},
                ],
            },
            {
                "kind": "cooldown", "name": "Easy jog", "duration_min": 5, "criticality": "recommended",
                "intervals": [{"reps": 1, "duration_sec": 300, "intensity": "easy"}],
            },
        ],
        "cues": ["High cadence (180+) helps both speed and the transition"],
        "success_criteria": ["Hit target pace by minute 5", "Held it through minute 20"],
        "tags": ["brick", "race_pace", "sprint_specific"],
    },

    # --- RECOVERY ---
    {
        "id": "run_recovery_20",
        "sport": "run",
        "name": "Recovery jog — 20 min",
        "focus": "recovery",
        "purpose": "Active recovery. Very easy jog. Flush the legs.",
        "phase_fit": ["testing", "base", "build", "peak", "taper"],
        "duration_min": 20,
        "total_distance_m": 2800,
        "estimated_tss": 15,
        "steps": [
            {
                "kind": "main_set", "name": "Easy jog", "duration_min": 20, "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 1200, "intensity": "easy",
                     "target": {"type": "pace_per_km", "value": "{threshold_run_pace} + 2:00"},
                     "note": "Slower than you think. Recovery = recovery."},
                ],
            },
        ],
        "cues": ["If running easier feels weird, that's correct"],
        "success_criteria": ["Legs feel looser after"],
        "tags": ["recovery"],
    },
]

# Tag run workouts
for w in RUNS:
    w.setdefault("sport", "run")
    w.setdefault("source", "Jack Daniels / Hansons templates, threshold-pace based")

# ========================================================================================
# TEST WORKOUTS — protocol tests for thresholds
# ========================================================================================

TESTS = [
    {
        "id": "test_css_swim",
        "sport": "swim",
        "name": "CSS test — 400 + 200 TT",
        "focus": "test",
        "is_test": True,
        "purpose": "Establish Critical Swim Speed. Two max-effort time trials. Output: CSS pace for next 6 weeks of training.",
        "phase_fit": ["testing"],
        "duration_min": 45,
        "total_distance_m": 1800,
        "estimated_tss": 60,
        "prerequisites": {"min_continuous_swim_m": 400},
        "steps": [
            warmup_drill_400(),
            {
                "kind": "pre_main", "name": "Activation", "distance_m": 200, "criticality": "required",
                "intervals": [
                    {"reps": 2, "distance_m": 50, "stroke": "freestyle", "intensity": "tempo",
                     "rest_sec": 20, "note": "Build to threshold pace"},
                    {"reps": 2, "distance_m": 50, "stroke": "freestyle", "intensity": "hard",
                     "rest_sec": 30, "note": "Faster than threshold, prime the system"},
                ],
            },
            {
                "kind": "main_set", "name": "400 + 200 time trials", "distance_m": 600, "criticality": "required",
                "intervals": [
                    {"reps": 1, "distance_m": 400, "stroke": "freestyle", "intensity": "max",
                     "rest_sec": 0, "note": "MAX 400 yd/m TT. Even split. Record time."},
                    {"reps": 1, "distance_m": 200, "stroke": "freestyle", "intensity": "easy",
                     "rest_sec": 300, "note": "5 min easy active recovery — float, easy 50s"},
                    {"reps": 1, "distance_m": 200, "stroke": "freestyle", "intensity": "max",
                     "rest_sec": 0, "note": "MAX 200 yd/m TT. This one HURTS. Record time."},
                ],
            },
            cooldown_easy(200),
        ],
        "cues": [
            "Pace yourself on the 400 — don't blow up at 200",
            "The 200 should hurt. That's the test.",
            "CSS pace = (400_dist - 200_dist) / (400_time - 200_time) per 100",
        ],
        "success_criteria": ["Completed both TTs", "Pace on 200 noticeably faster than 400"],
        "tags": ["test", "css", "protocol"],
        "source": "SwimSmooth CSS protocol",
    },
    {
        "id": "test_ftp_ramp",
        "sport": "bike",
        "name": "FTP ramp test",
        "focus": "test",
        "is_test": True,
        "purpose": "Establish Functional Threshold Power. Ramp protocol: start easy, +20W every minute until failure. FTP = ~75% of peak 1-min power.",
        "phase_fit": ["testing"],
        "duration_min": 45,
        "estimated_tss": 70,
        "equipment_required": ["kickr_smart_trainer"],
        "steps": [
            {
                "kind": "warmup", "name": "Warmup", "duration_min": 10, "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 600, "intensity": "easy",
                     "target": {"type": "power_watts", "value": "100"},
                     "note": "Steady warmup at 100W"},
                ],
            },
            {
                "kind": "main_set", "name": "Ramp", "duration_min": 25, "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 1500, "intensity": "max",
                     "note": "Start at 100W, +20W every minute. Pedal until you can't sustain. Trainer auto-controls if using ERG. Last full minute completed = peak 1-min power. FTP ~= 0.75 * peak."},
                ],
            },
            {
                "kind": "cooldown", "name": "Long cooldown", "duration_min": 10, "criticality": "required",
                "intervals": [{"reps": 1, "duration_sec": 600, "intensity": "easy",
                              "note": "Critical after a max test. Spin easy."}],
            },
        ],
        "cues": [
            "Pace early steps don't matter — they're easy. Stay aero and relaxed.",
            "When you start gritting your teeth, you're close.",
            "Failure = can't maintain target watts even at max effort.",
        ],
        "success_criteria": ["Reached failure (couldn't hold target)", "Recorded peak 1-min power"],
        "tags": ["test", "ftp", "protocol"],
        "source": "Coggan/TrainerRoad ramp protocol",
    },
    {
        "id": "test_run_threshold",
        "sport": "run",
        "name": "Run threshold test — 30 min TT",
        "focus": "test",
        "is_test": True,
        "purpose": "Establish run threshold pace and HR. 30 min time trial. Avg pace = threshold pace. Avg HR of last 20 min = threshold HR.",
        "phase_fit": ["testing"],
        "duration_min": 50,
        "total_distance_m": 8000,
        "estimated_tss": 80,
        "prerequisites": {"recent_run_mi_per_week": 10},
        "steps": [
            {
                "kind": "warmup", "name": "Warmup + strides", "duration_min": 15, "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 720, "intensity": "easy"},
                    {"reps": 4, "duration_sec": 20, "intensity": "hard", "rest_sec": 60,
                     "note": "Strides — short bursts at 90% to wake legs up"},
                ],
            },
            {
                "kind": "main_set", "name": "30 min TT", "duration_min": 30, "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 1800, "intensity": "max",
                     "note": "30 min sustained max effort. Like a 10K race effort. Even split."},
                ],
            },
            {
                "kind": "cooldown", "name": "Easy jog", "duration_min": 10, "criticality": "required",
                "intervals": [{"reps": 1, "duration_sec": 600, "intensity": "easy"}],
            },
        ],
        "cues": [
            "First 10 min: hold back. You'll feel like you can go faster — DON'T.",
            "Last 5 min: empty the tank.",
            "Track or flat course for best data.",
        ],
        "success_criteria": ["Completed 30 min sustained", "Avg pace = threshold pace", "Avg HR (min 11-30) = threshold HR"],
        "tags": ["test", "threshold", "protocol"],
        "source": "Joe Friel / Jack Daniels protocols",
    },
]

# ========================================================================================
# CLUB PLACEHOLDERS
# ========================================================================================

CLUB = [
    {
        "id": "club_run_long_run",
        "sport": "run",
        "name": "Run Club Long Run",
        "focus": "long",
        "secondary_focus": ["endurance"],
        "is_club_placeholder": True,
        "purpose": "Saturday group run. Route varies (4-8 miles). Counts as week's long run. Social pace, no quality work expected.",
        "phase_fit": ["base", "build", "peak"],
        "time_of_week_preference": "weekend",
        "duration_min": 60,
        "total_distance_m": 9600,
        "estimated_tss": 60,
        "steps": [
            {
                "kind": "main_set", "name": "Group long run", "duration_min": 60, "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 3600, "intensity": "easy",
                     "note": "Easy/aerobic pace. Multiple routes — pick whichever fits today's plan. Range: 4-8 miles."},
                ],
            },
        ],
        "cues": [
            "If pace gets pushed by the group, drop back",
            "Use this as social time — don't make it a workout",
        ],
        "success_criteria": ["Stayed conversational", "Finished feeling good"],
        "tags": ["club", "long", "weekend", "social"],
        "notes": "Multiple route options 4-8 miles. Counts as week's long run.",
    },
    {
        "id": "club_tri_track",
        "sport": "run",
        "name": "Tri Club Track Workout",
        "focus": "threshold",
        "secondary_focus": ["vo2"],
        "is_club_placeholder": True,
        "cost": "high",
        "purpose": "Tuesday 6am tri club track. Workouts vary week to week — typically 400/800/mile repeats at threshold-VO2. Conflicts with Tuesday upper-body gym.",
        "phase_fit": ["build", "peak"],
        "phase_avoid": ["taper"],
        "time_of_week_preference": "early_week",
        "duration_min": 60,
        "total_distance_m": 8000,
        "estimated_tss": 75,
        "prerequisites": {"recent_run_mi_per_week": 12, "has_threshold": "threshold_run_pace"},
        "steps": [
            {
                "kind": "warmup", "name": "Group warmup", "duration_min": 15, "criticality": "required",
                "intervals": [{"reps": 1, "duration_sec": 900, "intensity": "easy",
                              "note": "Coach-led warmup, typically jog + dynamics + strides"}],
            },
            {
                "kind": "main_set", "name": "Track set (varies)", "duration_min": 35, "criticality": "required",
                "intervals": [
                    {"reps": 1, "duration_sec": 2100, "intensity": "hard",
                     "note": "Specific workout varies. Typically 6×400 / 4×800 / 3×mile / mixed ladder at threshold-VO2 pace. Coach calls the workout."},
                ],
            },
            {
                "kind": "cooldown", "name": "Group cooldown", "duration_min": 10, "criticality": "required",
                "intervals": [{"reps": 1, "duration_sec": 600, "intensity": "easy"}],
            },
        ],
        "cues": [
            "Show up willing to do whatever they prescribe",
            "If the workout feels too aggressive, modify — split sets, take extra rest",
            "It's 6am. You're allowed to be tired.",
        ],
        "success_criteria": ["Attended", "Hit prescribed paces or modified as needed"],
        "tags": ["club", "track", "early", "high_cost"],
        "notes": "Replaces Tuesday upper-body gym when periodizer flags as priority.",
    },
]

# ========================================================================================
# Render all to YAML
# ========================================================================================

def write_workout(workout_dict: dict, library_dir: Path, force: bool = False) -> Path:
    """Write a single workout to library/<sport>/<id>.yaml."""
    sport = workout_dict["sport"]
    if workout_dict.get("is_club_placeholder"):
        subdir = "club"
    elif workout_dict.get("is_test"):
        subdir = "tests"
    else:
        subdir = sport
    target_dir = library_dir / subdir
    target_dir.mkdir(parents=True, exist_ok=True)
    out_path = target_dir / f"{workout_dict['id']}.yaml"

    if out_path.exists() and not force:
        return out_path  # silently skip

    # Defaults
    workout_dict.setdefault("version", 1)
    workout_dict.setdefault("created", TODAY)
    workout_dict.setdefault("last_modified", TODAY)
    workout_dict.setdefault("equipment_required", [])
    workout_dict.setdefault("equipment_optional", [])
    workout_dict.setdefault("location", ["pool"] if sport == "swim" else ["outdoor", "trainer"] if sport == "bike" else ["outdoor", "treadmill"])
    if sport == "swim":
        workout_dict.setdefault("pool_min_length_m", 25)
    workout_dict.setdefault("phase_fit", ["base", "build"])
    workout_dict.setdefault("phase_avoid", [])
    workout_dict.setdefault("time_of_week_preference", "any")
    workout_dict.setdefault("brick_compatible", False)
    workout_dict.setdefault("secondary_focus", [])
    workout_dict.setdefault("cues", [])
    workout_dict.setdefault("success_criteria", [])
    workout_dict.setdefault("is_club_placeholder", False)
    workout_dict.setdefault("is_test", False)
    workout_dict.setdefault("cost", "low")
    workout_dict.setdefault("tags", [])
    workout_dict.setdefault("prerequisites", {})

    with open(out_path, "w") as f:
        yaml.dump(workout_dict, f, sort_keys=False, default_flow_style=False, width=100)
    return out_path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="Overwrite existing files")
    args = parser.parse_args()

    library_dir = Path(__file__).parent.parent / "library"

    all_workouts = SWIMS + BIKES + RUNS + TESTS + CLUB
    written = 0
    skipped = 0
    for w in all_workouts:
        path = write_workout(w, library_dir, force=args.force)
        if path.exists():
            written += 1
        else:
            skipped += 1

    print(f"Library generation complete:")
    print(f"  Swim: {len(SWIMS)}")
    print(f"  Bike: {len(BIKES)}")
    print(f"  Run:  {len(RUNS)}")
    print(f"  Test: {len(TESTS)}")
    print(f"  Club: {len(CLUB)}")
    print(f"  Total: {len(all_workouts)} workouts")
    print(f"  Written to: {library_dir}")


if __name__ == "__main__":
    main()
