"""The shell side of the unattended runs: log trimming, script syntax, the plists."""

from __future__ import annotations

import plistlib
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
SCRIPTS = ROOT / "scripts"

pytestmark = pytest.mark.skipif(shutil.which("zsh") is None, reason="zsh not installed")


def _trim(path: Path, max_bytes: int, keep: int) -> None:
    subprocess.run(
        ["zsh", "-c", f'source "{SCRIPTS / "trim-log.sh"}"; trim_log "{path}"'],
        check=True,
        env={"PATH": "/usr/bin:/bin", "TRI_LOG_MAX_BYTES": str(max_bytes),
             "TRI_LOG_KEEP_LINES": str(keep)},
    )


def test_a_log_over_the_limit_keeps_its_last_lines(tmp_path):
    log = tmp_path / "sync.log"
    log.write_text("".join(f"line {i}\n" for i in range(1, 501)))
    _trim(log, max_bytes=1000, keep=20)
    lines = log.read_text().splitlines()
    assert lines == [f"line {i}" for i in range(481, 501)]
    assert not list(tmp_path.glob("*.trim.*"))


def test_a_log_under_the_limit_is_untouched(tmp_path):
    log = tmp_path / "sync.log"
    content = "".join(f"line {i}\n" for i in range(50))
    log.write_text(content)
    _trim(log, max_bytes=1_000_000, keep=20)
    assert log.read_text() == content


def test_a_missing_log_is_fine(tmp_path):
    _trim(tmp_path / "absent.log", max_bytes=10, keep=5)
    assert not (tmp_path / "absent.log").exists()


def test_the_defaults_are_one_megabyte_and_two_thousand_lines(tmp_path):
    log = tmp_path / "big.log"
    log.write_text("".join(f"{i:07d} {'x' * 200}\n" for i in range(6000)))   # ~1.2 MB
    subprocess.run(["zsh", "-c", f'source "{SCRIPTS / "trim-log.sh"}"; trim_log "{log}"'],
                   check=True, env={"PATH": "/usr/bin:/bin"})
    lines = log.read_text().splitlines()
    assert len(lines) == 2000 and lines[-1].startswith("0005999")


@pytest.mark.parametrize("name", ["sync.sh", "notion-poll.sh", "trim-log.sh"])
def test_scripts_parse(name):
    subprocess.run(["zsh", "-n", str(SCRIPTS / name)], check=True)


@pytest.mark.parametrize("name", ["sync.sh", "notion-poll.sh"])
def test_both_wrappers_trim_their_log_before_appending(name):
    text = (SCRIPTS / name).read_text()
    log = "sync.log" if name == "sync.sh" else "notion-poll.log"
    assert text.index(f"trim_log data/logs/{log}") < text.index(f"exec >> data/logs/{log}")


def test_the_poll_plist_runs_three_times_a_day_non_interactively():
    with open(SCRIPTS / "launchd" / "com.tricoach.notion-poll.plist", "rb") as f:
        plist = plistlib.load(f)
    assert plist["Label"] == "com.tricoach.notion-poll"
    assert plist["StartCalendarInterval"] == [
        {"Hour": 9, "Minute": 0},
        {"Hour": 13, "Minute": 0},
        {"Hour": 19, "Minute": 30},
    ]
    assert "StartInterval" not in plist
    assert plist["RunAtLoad"] is True
    assert plist["EnvironmentVariables"]["TRI_NON_INTERACTIVE"] == "1"
    assert plist["ProgramArguments"][-1].endswith('scripts/notion-poll.sh"')


def _backup_project(tmp_path: Path, docker_body: str) -> tuple[Path, dict]:
    """A copy of backup_db.sh in a temp project (it writes under its own parent dir), with a
    fake `docker` first on PATH."""
    project = tmp_path / "project"
    (project / "scripts").mkdir(parents=True)
    shutil.copy(SCRIPTS / "backup_db.sh", project / "scripts" / "backup_db.sh")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    docker = fake_bin / "docker"
    docker.write_text("#!/bin/sh\n" + docker_body)
    docker.chmod(0o755)
    return project, {"PATH": f"{fake_bin}:/usr/bin:/bin"}


def test_a_failed_backup_leaves_no_file_behind(tmp_path):
    project, env = _backup_project(tmp_path, "echo 'partial dump'\nexit 1\n")
    proc = subprocess.run(["bash", str(project / "scripts" / "backup_db.sh"), "weekly"],
                          env=env, capture_output=True, text=True)
    assert proc.returncode != 0
    backups = project / "data" / "backups"
    assert not list(backups.glob("tri_coach-*.sql.gz"))
    assert not list(backups.glob("*.partial"))


def test_a_successful_backup_is_renamed_into_place(tmp_path):
    project, env = _backup_project(tmp_path, "echo 'dump'\n")
    proc = subprocess.run(["bash", str(project / "scripts" / "backup_db.sh"), "weekly"],
                          env=env, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    backups = project / "data" / "backups"
    [out] = backups.glob("tri_coach-*-weekly.sql.gz")
    assert subprocess.run(["gzip", "-dc", str(out)], capture_output=True,
                          text=True).stdout == "dump\n"
    assert not list(backups.glob("*.partial"))
