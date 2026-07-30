"""Workout library schema. Pydantic models for the YAML workout files in library/."""

from __future__ import annotations

from datetime import date
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


Sport = Literal["swim", "bike", "run", "brick", "strength"]
Focus = Literal[
    "endurance", "threshold", "vo2", "technique", "recovery",
    "race_prep", "test", "race", "tempo", "speed", "long", "pacing", "power",
]
Intensity = Literal["recovery", "easy", "aerobic", "tempo", "threshold", "hard", "max"]
Criticality = Literal["required", "recommended", "bonus"]
PhaseName = Literal["testing", "base", "build", "peak", "taper", "race_week", "recovery"]
StepKind = Literal[
    "warmup", "pre_main", "main_set", "secondary_set",
    "cooldown", "drill_set", "transition", "recovery_set", "brick_run",
]
Location = Literal["pool", "open_water", "trainer", "outdoor", "track", "treadmill", "gym"]
TestVariant = Literal["short", "full", "both"]


class Target(BaseModel):
    type: Literal[
        "pace_per_100", "pace_per_mile", "pace_per_km", "power_watts",
        "hr_bpm", "hr_pct", "ftp_pct", "rpe", "free",
    ]
    value: Optional[str] = None
    tolerance_sec: Optional[int] = None
    tolerance_pct: Optional[float] = None
    tolerance_w: Optional[int] = None
    tolerance_bpm: Optional[int] = None


class Interval(BaseModel):
    reps: int = Field(default=1, ge=1)
    distance_m: Optional[float] = None
    duration_sec: Optional[float] = None
    stroke: Optional[str] = None
    intensity: Intensity = "easy"
    target: Optional[Target] = None
    rest_sec: int = 0
    rest_distance_m: Optional[float] = None
    note: Optional[str] = None


class Step(BaseModel):
    kind: StepKind
    name: str
    distance_m: Optional[float] = None
    duration_min: Optional[float] = None
    duration_sec: Optional[float] = None
    description: Optional[str] = None
    criticality: Criticality = "required"
    intervals: list[Interval] = Field(default_factory=list)


class Prerequisites(BaseModel):
    model_config = ConfigDict(extra="allow")
    recent_swim_volume_m_per_week: Optional[float] = None
    recent_bike_min_per_week: Optional[float] = None
    recent_run_mi_per_week: Optional[float] = None
    has_threshold: Optional[str] = None
    min_continuous_swim_m: Optional[float] = None
    min_long_run_mi: Optional[float] = None
    min_long_bike_min: Optional[float] = None


class Workout(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    sport: Sport
    name: str
    version: int = 1

    focus: Focus
    secondary_focus: list[str] = Field(default_factory=list)
    purpose: str

    phase_fit: list[PhaseName] = Field(default_factory=lambda: ["base", "build"])
    phase_avoid: list[PhaseName] = Field(default_factory=list)
    time_of_week_preference: str = "any"
    brick_compatible: bool = False

    duration_min: float
    total_distance_m: Optional[float] = None
    estimated_tss: float
    steps: list[Step]

    equipment_required: list[str] = Field(default_factory=list)
    equipment_optional: list[str] = Field(default_factory=list)
    pool_min_length_m: Optional[float] = None
    location: list[str] = Field(default_factory=list)
    prerequisites: Prerequisites = Field(default_factory=Prerequisites)

    cues: list[str] = Field(default_factory=list)
    success_criteria: list[str] = Field(default_factory=list)

    is_club_placeholder: bool = False
    is_test: bool = False
    is_race_sim: bool = False
    test_variant: Optional[TestVariant] = None
    cost: Literal["low", "medium", "high"] = "low"

    source: Optional[str] = None
    notes: Optional[str] = None
    tags: list[str] = Field(default_factory=list)
    created: Optional[date] = None
    last_modified: Optional[date] = None
