"""write_plan_to_disk must clear this week's leftover files — and only this week's.

A session that moves day leaves its old markdown behind, so the directory shows a session the
plan no longer contains. Everything here runs in tmp_path.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest
import yaml

from tri.library.loader import load_library
from tri.planner.periodizer import plan_week
from tri.planner.renderer import write_plan_to_disk
from tri.planner.scheduler import PlannedSession, WeekPlan

PROJECT_ROOT = Path(__file__).parent.parent
MONDAY = date(2099, 1, 5)      # ISO 2099-W02
PREFIX = "2099-W02"


@pytest.fixture(scope="module")
def athlete_config():
    with open(PROJECT_ROOT / "config" / "athlete.yaml") as f:
        return yaml.safe_load(f)


@pytest.fixture(scope="module")
def workouts():
    library = load_library(PROJECT_ROOT / "library")
    return (
        next(w for w in library.values() if w.sport == "swim"),
        next(w for w in library.values() if w.sport == "bike"),
    )


def _day(name: str) -> date:
    days = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    return MONDAY + timedelta(days=days.index(name))


_TARGETS = plan_week(today=MONDAY, a_race_date=None, has_thresholds=True)


def _plan(*sessions) -> WeekPlan:
    return WeekPlan(week_of=MONDAY, targets=_TARGETS, sessions=list(sessions))


def _session(day: str, sport: str, workout) -> PlannedSession:
    return PlannedSession(day=day, day_date=_day(day), time_of_day="am",
                          sport=sport, workout=workout)


def _names(d: Path) -> set[str]:
    return {p.name for p in d.glob("*.md")}


def test_moved_session_leaves_no_stale_file(tmp_path, athlete_config, workouts):
    swim, bike = workouts
    write_plan_to_disk(_plan(_session("wednesday", "swim", swim)), athlete_config, tmp_path)
    assert f"{PREFIX}-wednesday-swim.md" in _names(tmp_path)

    write_plan_to_disk(_plan(_session("saturday", "swim", swim)), athlete_config, tmp_path)

    assert _names(tmp_path) == {f"{PREFIX}-overview.md", f"{PREFIX}-saturday-swim.md"}


def test_dropped_session_leaves_no_stale_file(tmp_path, athlete_config, workouts):
    swim, bike = workouts
    write_plan_to_disk(
        _plan(_session("monday", "swim", swim), _session("wednesday", "bike", bike)),
        athlete_config, tmp_path,
    )
    written = write_plan_to_disk(
        _plan(_session("monday", "swim", swim)), athlete_config, tmp_path
    )

    assert _names(tmp_path) == {p.name for p in written}
    assert f"{PREFIX}-wednesday-bike.md" not in _names(tmp_path)


def test_other_weeks_are_untouched(tmp_path, athlete_config, workouts):
    """Only this week's prefix is cleared — the directory holds every week's plan."""
    swim, _ = workouts
    other = tmp_path / "2099-W03-monday-run.md"
    other.write_text("another week")
    unrelated = tmp_path / "notes.md"
    unrelated.write_text("not a plan file")

    write_plan_to_disk(_plan(_session("monday", "swim", swim)), athlete_config, tmp_path)

    assert other.exists() and other.read_text() == "another week"
    assert unrelated.exists()


def test_returned_paths_are_what_remains(tmp_path, athlete_config, workouts):
    swim, bike = workouts
    written = write_plan_to_disk(
        _plan(_session("monday", "swim", swim), _session("wednesday", "bike", bike)),
        athlete_config, tmp_path,
    )
    assert all(p.exists() for p in written)
    assert _names(tmp_path) == {p.name for p in written}


def test_rewriting_the_same_plan_keeps_everything(tmp_path, athlete_config, workouts):
    swim, bike = workouts
    plan = _plan(_session("monday", "swim", swim), _session("wednesday", "bike", bike))
    first = write_plan_to_disk(plan, athlete_config, tmp_path)
    second = write_plan_to_disk(plan, athlete_config, tmp_path)

    assert {p.name for p in first} == {p.name for p in second}
    assert _names(tmp_path) == {p.name for p in second}


def test_rest_days_do_not_leave_files(tmp_path, athlete_config, workouts):
    """Rest days are skipped by the renderer, so a rest day on a previously-trained day must
    clear that day's file rather than leave it orphaned."""
    swim, _ = workouts
    write_plan_to_disk(_plan(_session("friday", "swim", swim)), athlete_config, tmp_path)

    rest = PlannedSession(day="friday", day_date=_day("friday"), time_of_day="all_day",
                          sport="rest", is_rest=True, note="Rest day.")
    write_plan_to_disk(_plan(rest), athlete_config, tmp_path)

    assert _names(tmp_path) == {f"{PREFIX}-overview.md"}


def test_unwritable_stale_file_does_not_fail_the_render(tmp_path, athlete_config, workouts,
                                                        monkeypatch):
    """A file that can't be removed is logged, not raised — the plan is the deliverable."""
    swim, bike = workouts
    write_plan_to_disk(
        _plan(_session("monday", "swim", swim), _session("wednesday", "bike", bike)),
        athlete_config, tmp_path,
    )

    def boom(self, *a, **kw):
        raise OSError("read-only file system")

    monkeypatch.setattr(Path, "unlink", boom)
    written = write_plan_to_disk(_plan(_session("monday", "swim", swim)), athlete_config, tmp_path)

    assert all(p.exists() for p in written)
