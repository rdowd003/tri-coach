"""Load workout YAML files into validated Workout objects."""

from __future__ import annotations

from pathlib import Path

import yaml

from tri.library.schema import Workout
from tri.logging_setup import get_logger

log = get_logger(__name__)


def load_workout(path: Path) -> Workout:
    """Load one YAML file into a Workout."""
    with open(path) as f:
        data = yaml.safe_load(f)
    return Workout(**data)


def load_library(library_root: Path) -> dict[str, Workout]:
    """Walk library_root recursively, validate each .yaml as a Workout."""
    workouts: dict[str, Workout] = {}
    errors: list[str] = []
    for yaml_path in sorted(library_root.rglob("*.yaml")):
        try:
            w = load_workout(yaml_path)
            if w.id in workouts:
                errors.append(f"Duplicate id: {w.id} (in {yaml_path})")
                continue
            workouts[w.id] = w
        except Exception as e:
            errors.append(f"{yaml_path}: {e}")
    if errors:
        msg = "Library load errors:\n" + "\n".join(f"  - {e}" for e in errors)
        raise ValueError(msg)
    log.info("Loaded %d workouts from %s", len(workouts), library_root)
    return workouts


def workouts_by_sport(workouts: dict[str, Workout]) -> dict[str, list[Workout]]:
    out: dict[str, list[Workout]] = {}
    for w in workouts.values():
        out.setdefault(w.sport, []).append(w)
    return out


def workouts_by_focus(workouts: dict[str, Workout]) -> dict[str, list[Workout]]:
    out: dict[str, list[Workout]] = {}
    for w in workouts.values():
        out.setdefault(w.focus, []).append(w)
    return out
