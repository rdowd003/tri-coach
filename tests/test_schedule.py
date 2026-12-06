"""The Sunday schedule: 18:00, sync, plan-next-week, then a DB backup (Phase 4 step 2).

Guards the two deliverables that nothing else exercises — the launchd plist and the wrapper
script both triggers run. The wrapper is driven with a fake `tri` in a temp project, so these
never touch Garmin, the DB, or the real plan.
"""

from __future__ import annotations

import os
import plistlib
import stat
import subprocess
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
PLIST = PROJECT_ROOT / "scripts" / "launchd" / "com.tricoach.sync.plist"
SYNC_SH = PROJECT_ROOT / "scripts" / "sync.sh"


@pytest.fixture(scope="module")
def plist() -> dict:
    with open(PLIST, "rb") as f:
        return plistlib.load(f)


# === the plist ===

def test_runs_sunday_at_six_pm(plist):
    assert plist["StartCalendarInterval"] == {"Weekday": 0, "Hour": 18, "Minute": 0}


def test_no_other_schedule(plist):
    """One scheduled run only — no daily run, no interval poll."""
    assert "StartInterval" not in plist
    assert isinstance(plist["StartCalendarInterval"], dict)  # not a list of several times
    assert plist["RunAtLoad"] is False  # loading it must not fire a sync


def test_job_syncs_then_plans(plist):
    command = plist["ProgramArguments"][-1]
    assert command.endswith("scripts/sync.sh\" --plan-next-week")


def test_job_is_marked_non_interactive(plist):
    assert plist["EnvironmentVariables"]["TRI_NON_INTERACTIVE"] == "1"
    assert plist["Label"] == "com.tricoach.sync"


# === the wrapper script ===

def test_sync_sh_is_executable():
    assert os.stat(SYNC_SH).st_mode & stat.S_IXUSR


def _fake_project(tmp_path: Path) -> Path:
    """A temp project whose .venv/bin/tri records its arguments instead of doing anything."""
    bin_dir = tmp_path / ".venv" / "bin"
    bin_dir.mkdir(parents=True)
    tri = bin_dir / "tri"
    tri.write_text(
        "#!/bin/zsh\n"
        'echo "CALL: $* non_interactive=${TRI_NON_INTERACTIVE:-unset}" >> "$TRI_CALLS"\n'
    )
    tri.chmod(0o755)
    _write_backup(tmp_path, exit_code=0)
    # A stand-in osascript first on PATH, so no test posts a real notification.
    fake_bin = tmp_path / "fakebin"
    fake_bin.mkdir()
    osascript = fake_bin / "osascript"
    osascript.write_text('#!/bin/zsh\necho "NOTIFY: $*" >> "$TRI_CALLS"\n')
    osascript.chmod(0o755)
    return tmp_path


def _write_backup(project: Path, exit_code: int) -> None:
    backup = project / "scripts" / "backup_db.sh"
    backup.parent.mkdir(parents=True, exist_ok=True)
    backup.write_text(f'#!/bin/zsh\necho "CALL: backup $*" >> "$TRI_CALLS"\nexit {exit_code}\n')
    backup.chmod(0o755)


def _run(project: Path, *args: str) -> tuple[int, list[str]]:
    calls = project / "calls.txt"
    env = {**os.environ, "TRI_PROJECT_DIR": str(project), "TRI_CALLS": str(calls),
           "PATH": f"{project / 'fakebin'}:{os.environ.get('PATH', '/usr/bin:/bin')}"}
    env.pop("TRI_NON_INTERACTIVE", None)  # the script must set this itself
    proc = subprocess.run([str(SYNC_SH), *args], env=env, capture_output=True, text=True)
    lines = calls.read_text().splitlines() if calls.exists() else []
    return proc.returncode, lines


def test_wrapper_syncs_only_by_default(tmp_path):
    """What the menu-bar Shortcut runs: sync, nothing else."""
    project = _fake_project(tmp_path)
    code, calls = _run(project)
    assert code == 0
    assert calls == ["CALL: sync non_interactive=1"]


def test_wrapper_plans_after_syncing(tmp_path):
    """What the Sunday job runs: sync first, so the plan uses fresh data."""
    project = _fake_project(tmp_path)
    code, calls = _run(project, "--plan-next-week")
    assert code == 0
    assert calls == [
        "CALL: sync non_interactive=1",
        "CALL: plan-next-week non_interactive=1",
        "CALL: backup weekly",
    ]


def test_wrapper_backup_failure_notifies_but_keeps_the_exit_code(tmp_path):
    project = _fake_project(tmp_path)
    _write_backup(project, exit_code=1)
    code, calls = _run(project, "--plan-next-week")
    assert code == 0
    assert calls[:3] == [
        "CALL: sync non_interactive=1",
        "CALL: plan-next-week non_interactive=1",
        "CALL: backup weekly",
    ]
    assert len(calls) == 4 and calls[3].startswith("NOTIFY:") and "backup failed" in calls[3]
    log = (project / "data" / "logs" / "sync.log").read_text()
    assert "backup FAILED" in log
    assert "exit: sync=0 plan=0" in log


def test_wrapper_logs_to_the_project(tmp_path):
    project = _fake_project(tmp_path)
    _run(project)
    log = (project / "data" / "logs" / "sync.log").read_text()
    assert "sync.sh" in log
    assert "exit: sync=0 plan=0" in log


def test_wrapper_plans_even_when_sync_fails(tmp_path):
    """Sync failing must not leave Monday with no plan; the exit code still reports it."""
    project = _fake_project(tmp_path)
    (project / ".venv" / "bin" / "tri").write_text(
        "#!/bin/zsh\n"
        'echo "CALL: $*" >> "$TRI_CALLS"\n'
        '[[ "$1" == "sync" ]] && exit 3\n'
        "exit 0\n"
    )
    (project / ".venv" / "bin" / "tri").chmod(0o755)

    code, calls = _run(project, "--plan-next-week")

    assert calls == ["CALL: sync", "CALL: plan-next-week", "CALL: backup weekly"]
    assert code == 3


def test_wrapper_fails_clearly_on_a_bad_project_dir(tmp_path):
    proc = subprocess.run(
        [str(SYNC_SH)], capture_output=True, text=True,
        env={**os.environ, "TRI_PROJECT_DIR": str(tmp_path / "nope")},
    )
    assert proc.returncode == 1
    assert "no project dir" in proc.stderr


def test_wrapper_fails_clearly_without_a_virtualenv(tmp_path):
    proc = subprocess.run(
        [str(SYNC_SH)], capture_output=True, text=True,
        env={**os.environ, "TRI_PROJECT_DIR": str(tmp_path)},
    )
    assert proc.returncode == 1
    assert "no tri executable" in proc.stderr
