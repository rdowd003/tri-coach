"""Bike library → Zwift `.zwo` files, versioned so a file name is never reused.

Format follows a file saved from Zwift's own builder (notes/plans_temp/zwift-sample.zwo): root
`workout_file`, children author / name / description / sportType / tags / workout, 4-space indent,
no XML declaration, `pace="0"` on every power element. Power is a fraction of the FTP set in
Zwift, so `{ftp}` is evaluated as 1 and `ftp_w` only matters for watt targets.

Why versions: Zwift ignores an overwritten file on other devices (probe T4), and remembers a
deleted file name (T5). So changed content ships as `tri_<id>_v<N+1>.zwo`, and N only ever goes
up — the manifest keeps every workout it has seen, including ones since removed from the library.

| Library interval                     | `.zwo`                                                  |
| ------------------------------------ | ------------------------------------------------------- |
| reps 1, power target                 | SteadyState (+ SteadyState at 0.50 for any rest)        |
| reps > 1, rest > 0, power target     | IntervalsT, OffPower 0.50                               |
| reps > 1, rest 0, power target       | that many SteadyStates                                  |
| no target                            | FreeRide FlatRoad="1" (rest as FreeRide too)            |
| transition / brick_run steps         | dropped; the description says to run off the bike       |
| note                                 | textevent at offset 0                                   |
"""

from __future__ import annotations

import hashlib
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from simpleeval import simple_eval

from tri.library.schema import Interval, Workout
from tri.logging_setup import get_logger

log = get_logger(__name__)

AUTHOR = "tri-coach"
TAG = "TriCoach"
REST_POWER = 0.50
DROPPED_KINDS = {"transition", "brick_run"}
MANIFEST_NAME = "manifest.json"
FILE_RE = re.compile(r"^tri_(?P<id>[a-z0-9_]+)_v(?P<version>\d+)\.zwo$")


class ExportError(ValueError):
    """A bike workout that can't be expressed as a `.zwo`."""


# === XML ===

def file_name(workout_id: str, version: int) -> str:
    return f"tri_{workout_id}_v{version}.zwo"


def _power_fraction(interval: Interval, ftp_w: float) -> Optional[float]:
    """The interval's power as a fraction of FTP, or None when it has no power target."""
    target = interval.target
    if target is None or target.value is None or target.type == "free":
        return None
    if target.type == "ftp_pct":
        value = simple_eval(target.value.replace("{ftp}", "1"))
    elif target.type == "power_watts":
        value = float(simple_eval(target.value.replace("{ftp}", str(ftp_w)))) / ftp_w
    else:
        raise ExportError(f"target type {target.type!r} has no Zwift equivalent")
    if not isinstance(value, (int, float)) or not 0 < value < 3:
        raise ExportError(f"power {target.value!r} doesn't resolve to a fraction of FTP")
    return float(value)


def _fmt(power: float) -> str:
    return f"{power:.2f}"


def _sec(value: float) -> str:
    return str(int(round(value)))


def _add(parent: ET.Element, tag: str, note: Optional[str], **attrs: str) -> None:
    el = ET.SubElement(parent, tag, attrs)
    if note:
        ET.SubElement(el, "textevent", {"timeoffset": "0", "message": note})


def _intervals_xml(parent: ET.Element, interval: Interval, ftp_w: float, where: str) -> None:
    if interval.duration_sec is None:
        raise ExportError(f"{where}: a bike interval needs duration_sec")
    on = _sec(interval.duration_sec)
    rest = interval.rest_sec or 0
    power = _power_fraction(interval, ftp_w)
    note = (interval.note or "").strip() or None

    if power is None:
        for i in range(interval.reps):
            _add(parent, "FreeRide", note if i == 0 else None, Duration=on, FlatRoad="1")
            if rest:
                _add(parent, "FreeRide", None, Duration=_sec(rest), FlatRoad="1")
        return

    if interval.reps > 1 and rest:
        _add(parent, "IntervalsT", note, Repeat=str(interval.reps), OnDuration=on,
             OffDuration=_sec(rest), OnPower=_fmt(power), OffPower=_fmt(REST_POWER), pace="0")
        return

    for i in range(interval.reps):
        _add(parent, "SteadyState", note if i == 0 else None,
             Duration=on, Power=_fmt(power), pace="0")
        if rest:
            _add(parent, "SteadyState", None, Duration=_sec(rest), Power=_fmt(REST_POWER),
                 pace="0")


def _description(workout: Workout) -> str:
    parts = [" ".join(workout.purpose.split())]
    parts += [f"• {c}" for c in workout.cues]
    run = [s for s in workout.steps if s.kind == "brick_run"]
    if run:
        minutes = sum((s.duration_sec or 0) for s in run) / 60
        parts.append(f"Brick: run {minutes:.0f} min off the bike after this (not in this file).")
    parts.append(f"{AUTHOR} · {workout.id}")
    return "\n".join(parts)


def workout_to_zwo(workout: Workout, ftp_w: float) -> str:
    """One bike workout as `.zwo` text. Deterministic: same input, same bytes."""
    if workout.sport != "bike":
        raise ExportError(f"{workout.id} is a {workout.sport} workout")
    root = ET.Element("workout_file")
    ET.SubElement(root, "author").text = AUTHOR
    ET.SubElement(root, "name").text = workout.name
    ET.SubElement(root, "description").text = _description(workout)
    ET.SubElement(root, "sportType").text = "bike"
    tags = ET.SubElement(root, "tags")
    ET.SubElement(tags, "tag", {"name": TAG})
    body = ET.SubElement(root, "workout")
    for s_i, step in enumerate(workout.steps):
        if step.kind in DROPPED_KINDS:
            continue
        for i_i, interval in enumerate(step.intervals):
            _intervals_xml(body, interval, ftp_w, f"{workout.id} step {s_i} interval {i_i}")
    if not len(body):
        raise ExportError(f"{workout.id} has no bike intervals")
    ET.indent(root, space="    ")
    # ElementTree writes "<tag />"; Zwift's builder writes "<tag/>".
    return ET.tostring(root, encoding="unicode").replace(" />", "/>") + "\n"


def zwo_duration_sec(xml_text: str) -> int:
    """Total ride time of a `.zwo`, for tests and the export report."""
    total = 0
    for el in ET.fromstring(xml_text).find("workout"):
        if el.tag == "IntervalsT":
            total += int(el.get("Repeat")) * (int(el.get("OnDuration")) + int(el.get("OffDuration")))
        else:
            total += int(el.get("Duration"))
    return total


# === manifest and export ===

@dataclass
class Exported:
    workout_id: str
    version: int
    file: str
    status: str        # "new" (first version), "changed" (version bumped), "unchanged"


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_manifest(out_dir: Path) -> dict:
    path = out_dir / MANIFEST_NAME
    if not path.exists():
        return {}
    return json.loads(path.read_text())


def _highest_version_on_disk(workout_id: str, folders: list[Path]) -> int:
    """Without a manifest, never go below a version already written somewhere."""
    best = 0
    for folder in folders:
        if not folder.is_dir():
            continue
        for p in folder.glob(f"tri_{workout_id}_v*.zwo"):
            m = FILE_RE.match(p.name)
            if m and m.group("id") == workout_id:
                best = max(best, int(m.group("version")))
    return best


def export_library(library: dict[str, Workout], ftp_w: float, out_dir: Path,
                   also_seen: Optional[list[Path]] = None) -> list[Exported]:
    """Write the current `.zwo` of every bike workout into `out_dir` and update the manifest.

    `out_dir` holds only current versions; older version files there are removed (they're
    repo-side copies, not the Zwift folder). The manifest keeps an entry for every workout ever
    exported, so a workout removed and later restored continues its numbering.
    `also_seen`: other folders whose `tri_*` files count as used names (the Zwift folder).
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = load_manifest(out_dir)
    results: list[Exported] = []
    current_files: set[str] = set()

    for workout_id in sorted(library):
        workout = library[workout_id]
        if workout.sport != "bike":
            continue
        text = workout_to_zwo(workout, ftp_w)
        digest = _sha(text)
        entry = manifest.get(workout_id)
        if entry and entry["hash"] == digest:
            version, status = entry["version"], "unchanged"
        else:
            floor = max(entry["version"] if entry else 0,
                        _highest_version_on_disk(workout_id, [out_dir, *(also_seen or [])]))
            version = floor + 1
            status = "changed" if floor else "new"
        name = file_name(workout_id, version)
        path = out_dir / name
        if not path.exists() or path.read_text() != text:
            path.write_text(text)
        manifest[workout_id] = {"version": version, "hash": digest, "file": name}
        current_files.add(name)
        results.append(Exported(workout_id, version, name, status))

    for stale in out_dir.glob("tri_*.zwo"):
        if stale.name not in current_files:
            stale.unlink()

    tmp = out_dir / (MANIFEST_NAME + ".tmp")
    tmp.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    tmp.replace(out_dir / MANIFEST_NAME)
    return results
