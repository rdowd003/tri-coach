"""Part A export: library → `.zwo`, and the versioned manifest that never reuses a file name."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from tri.library.loader import load_library
from tri.library.schema import Workout
from tri.zwift.export import (
    ExportError,
    export_library,
    file_name,
    workout_to_zwo,
    zwo_duration_sec,
)

ROOT = Path(__file__).parent.parent
LIBRARY = load_library(ROOT / "library")
BIKE = {k: w for k, w in LIBRARY.items() if w.sport == "bike"}
FTP = 220
POWER_TAGS = {"SteadyState", "IntervalsT", "Warmup", "Cooldown", "Ramp"}


def _workout(intervals_by_step, wid="bike_probe", name="Probe", **extra) -> Workout:
    steps = [{"kind": kind, "name": kind, "intervals": ivs} for kind, ivs in intervals_by_step]
    return Workout(id=wid, sport="bike", name=name, focus="endurance", purpose="Probe purpose.",
                   duration_min=30, estimated_tss=20, steps=steps, **extra)


def _ftp(v):
    return {"type": "ftp_pct", "value": f"{{ftp}} * {v}"}


def _body(xml_text):
    return list(ET.fromstring(xml_text).find("workout"))


# === every library bike workout ===

def test_the_library_has_the_bike_workouts_the_plan_counts():
    assert len(BIKE) == 28


@pytest.mark.parametrize("wid", sorted(BIKE))
def test_every_bike_workout_exports_in_the_samples_shape(wid):
    text = workout_to_zwo(BIKE[wid], FTP)
    root = ET.fromstring(text)
    assert root.tag == "workout_file"
    assert [c.tag for c in root] == ["author", "name", "description", "sportType", "tags", "workout"]
    assert root.findtext("name") == BIKE[wid].name
    assert root.findtext("sportType") == "bike"
    assert not text.startswith("<?xml")
    assert " />" not in text
    for el in root.find("workout"):
        assert el.tag in POWER_TAGS | {"FreeRide"}
        if el.tag in POWER_TAGS:
            assert el.get("pace") == "0"
    assert len(text.encode()) < 32 * 1024


@pytest.mark.parametrize("wid", sorted(BIKE))
def test_durations_match_the_library(wid):
    w = BIKE[wid]
    expected = sum(iv.reps * (iv.duration_sec + iv.rest_sec)
                   for s in w.steps if s.kind not in ("transition", "brick_run")
                   for iv in s.intervals)
    assert zwo_duration_sec(workout_to_zwo(w, FTP)) == expected


def test_power_is_a_fraction_of_ftp_so_ftp_w_only_moves_watt_targets():
    changed = {wid for wid, w in BIKE.items() if workout_to_zwo(w, 220) != workout_to_zwo(w, 250)}
    assert changed == {"test_ftp_ramp"}   # its 100 W warmup is the one watt target


def test_the_ftp_ramp_warmup_is_100_watts():
    first = _body(workout_to_zwo(BIKE["test_ftp_ramp"], 220))[0]
    assert first.tag == "SteadyState" and first.get("Power") == "0.45"   # 100 / 220


def test_sweet_spot_matches_the_plan():
    body = _body(workout_to_zwo(BIKE["bike_sweet_spot_3x10"], FTP))
    assert [(e.tag, dict(e.attrib)) for e in body] == [
        ("SteadyState", {"Duration": "900", "Power": "0.60", "pace": "0"}),
        ("IntervalsT", {"Repeat": "3", "OnDuration": "600", "OffDuration": "300",
                        "OnPower": "0.90", "OffPower": "0.50", "pace": "0"}),
        ("SteadyState", {"Duration": "300", "Power": "0.50", "pace": "0"}),
    ]


def test_export_is_deterministic():
    assert all(workout_to_zwo(w, FTP) == workout_to_zwo(w, FTP) for w in BIKE.values())


# === the mapping, one rule at a time ===

def test_single_rep_is_a_steady_state_with_its_note():
    body = _body(workout_to_zwo(_workout([("warmup", [
        {"duration_sec": 600, "target": _ftp(0.55), "note": "spin"}])]), FTP))
    assert body[0].tag == "SteadyState" and body[0].get("Power") == "0.55"
    assert body[0].find("textevent").attrib == {"timeoffset": "0", "message": "spin"}


def test_reps_with_rest_become_intervals_t_at_half_ftp_off():
    body = _body(workout_to_zwo(_workout([("main_set", [
        {"reps": 4, "duration_sec": 240, "rest_sec": 120, "target": _ftp(1.06)}])]), FTP))
    assert len(body) == 1 and body[0].tag == "IntervalsT"
    assert body[0].get("Repeat") == "4" and body[0].get("OffPower") == "0.50"


def test_reps_without_rest_are_unrolled_and_the_note_is_not_repeated():
    body = _body(workout_to_zwo(_workout([("main_set", [
        {"reps": 3, "duration_sec": 300, "target": _ftp(0.8), "note": "steady"}])]), FTP))
    assert [e.tag for e in body] == ["SteadyState"] * 3
    assert [len(e.findall("textevent")) for e in body] == [1, 0, 0]


def test_a_single_rep_with_rest_gets_a_rest_block():
    body = _body(workout_to_zwo(_workout([("main_set", [
        {"duration_sec": 300, "rest_sec": 60, "target": _ftp(1.0)}])]), FTP))
    assert [(e.tag, e.get("Power")) for e in body] == [("SteadyState", "1.00"),
                                                       ("SteadyState", "0.50")]


def test_no_target_is_a_free_ride():
    body = _body(workout_to_zwo(_workout([("main_set", [
        {"reps": 2, "duration_sec": 60, "rest_sec": 60}])]), FTP))
    assert [e.tag for e in body] == ["FreeRide"] * 4
    assert all(e.get("FlatRoad") == "1" for e in body)


def test_brick_run_and_transition_are_dropped_and_the_run_is_named():
    w = _workout([
        ("main_set", [{"duration_sec": 1800, "target": _ftp(0.85)}]),
        ("transition", [{"duration_sec": 180}]),
        ("brick_run", [{"duration_sec": 600,
                        "target": {"type": "pace_per_mile", "value": "{threshold_pace}"}}]),
    ])
    for s in w.steps:
        if s.kind == "brick_run":
            s.duration_sec = 600
    text = workout_to_zwo(w, FTP)
    assert zwo_duration_sec(text) == 1800
    assert "Brick: run 10 min off the bike" in ET.fromstring(text).findtext("description")


def test_awkward_characters_survive_a_round_trip():
    note = """It's <hard> & "fast" — 3×5"""
    w = _workout([("main_set", [{"duration_sec": 60, "target": _ftp(1), "note": note}])],
                 name="Over/under — 3×5 & more")
    root = ET.fromstring(workout_to_zwo(w, FTP))
    assert root.findtext("name") == "Over/under — 3×5 & more"
    assert root.find("workout")[0].find("textevent").get("message") == note


def test_description_holds_purpose_cues_and_the_id():
    w = _workout([("main_set", [{"duration_sec": 60, "target": _ftp(1)}])], cues=["Cadence 90+"])
    desc = ET.fromstring(workout_to_zwo(w, FTP)).findtext("description")
    assert desc.splitlines() == ["Probe purpose.", "• Cadence 90+", "tri-coach · bike_probe"]


def test_refusals():
    with pytest.raises(ExportError, match="run workout"):
        workout_to_zwo(LIBRARY["run_vo2_6x800"], FTP)
    with pytest.raises(ExportError, match="no Zwift equivalent"):
        workout_to_zwo(_workout([("main_set", [
            {"duration_sec": 60, "target": {"type": "hr_bpm", "value": "150"}}])]), FTP)
    with pytest.raises(ExportError, match="duration_sec"):
        workout_to_zwo(_workout([("main_set", [{"distance_m": 1000, "target": _ftp(1)}])]), FTP)


# === versions and the manifest ===

def _lib(power=0.9, wid="bike_probe"):
    return {wid: _workout([("main_set", [{"duration_sec": 600, "target": _ftp(power)}])], wid=wid)}


def _manifest(out):
    return json.loads((out / "manifest.json").read_text())


def test_first_export_is_v1_and_writes_the_manifest(tmp_path):
    [r] = export_library(_lib(), FTP, tmp_path)
    assert (r.version, r.file, r.status) == (1, "tri_bike_probe_v1.zwo", "new")
    m = _manifest(tmp_path)["bike_probe"]
    assert m["version"] == 1 and m["file"] == r.file and len(m["hash"]) == 64
    assert (tmp_path / r.file).exists()


def test_unchanged_content_keeps_its_version_and_file(tmp_path):
    export_library(_lib(), FTP, tmp_path)
    before = (tmp_path / "tri_bike_probe_v1.zwo").stat().st_mtime_ns
    [r] = export_library(_lib(), FTP, tmp_path)
    assert (r.version, r.status) == (1, "unchanged")
    assert (tmp_path / "tri_bike_probe_v1.zwo").stat().st_mtime_ns == before


def test_changed_content_bumps_the_version_and_drops_the_old_file(tmp_path):
    export_library(_lib(0.9), FTP, tmp_path)
    [r] = export_library(_lib(0.95), FTP, tmp_path)
    assert (r.version, r.status) == (2, "changed")
    assert sorted(p.name for p in tmp_path.glob("*.zwo")) == ["tri_bike_probe_v2.zwo"]


def test_reverted_content_never_reuses_a_name(tmp_path):
    export_library(_lib(0.9), FTP, tmp_path)
    export_library(_lib(0.95), FTP, tmp_path)
    [r] = export_library(_lib(0.9), FTP, tmp_path)
    assert r.file == "tri_bike_probe_v3.zwo"


def test_a_workout_removed_from_the_library_keeps_its_numbering(tmp_path):
    export_library(_lib(0.9), FTP, tmp_path)
    export_library({}, FTP, tmp_path)
    assert not list(tmp_path.glob("*.zwo"))
    assert _manifest(tmp_path)["bike_probe"]["version"] == 1
    [r] = export_library(_lib(0.95), FTP, tmp_path)
    assert r.version == 2


def test_without_a_manifest_versions_start_above_any_file_already_out_there(tmp_path):
    out, zwift = tmp_path / "out", tmp_path / "zwift"
    zwift.mkdir()
    (zwift / "tri_bike_probe_v4.zwo").write_text("old")
    (zwift / "tri_bike_probe_extra_v9.zwo").write_text("another workout's file")
    [r] = export_library(_lib(), FTP, out, also_seen=[zwift])
    assert r.file == "tri_bike_probe_v5.zwo"


def test_file_name():
    assert file_name("bike_sweet_spot_3x10", 2) == "tri_bike_sweet_spot_3x10_v2.zwo"
