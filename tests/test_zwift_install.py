"""Part A install: export → the Zwift folder. A temp folder stands in for Zwift's, and a fake
process check stands in for `ps`, so nothing touches ~/Documents or the real Zwift."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tri.commands import zwift as zwift_cmd
from tri.library.schema import Workout
from tri.zwift import install as inst
from tri.zwift.export import export_library
from tri.zwift.install import InstallError, install

FTP = 220
NOT_RUNNING = lambda: []  # noqa: E731


def _w(wid, power=0.9):
    return Workout(id=wid, sport="bike", name=wid, focus="endurance", purpose="p",
                   duration_min=10, estimated_tss=5,
                   steps=[{"kind": "main_set", "name": "m", "intervals": [
                       {"duration_sec": 600, "target": {"type": "ftp_pct",
                                                        "value": f"{{ftp}} * {power}"}}]}])


@pytest.fixture
def folders(tmp_path):
    export_dir, zwift_dir = tmp_path / "export", tmp_path / "Workouts" / "4808992"
    zwift_dir.mkdir(parents=True)
    # What Zwift and the owner keep there, none of which install may touch.
    (zwift_dir / "workouts.files").write_text("<custom_file_directory>index</custom_file_directory>")
    (zwift_dir / "New_Workout_1.zwo").write_text("<workout_file>owner's</workout_file>")
    (zwift_dir / "tri_notes.txt").write_text("not a workout")
    (zwift_dir / "tri_bike_x.zwo").write_text("no version, not ours")
    return export_dir, zwift_dir


def _others(zwift_dir):
    return {p.name: p.read_bytes() for p in zwift_dir.iterdir()
            if not (p.name.startswith("tri_bike_") and "_v" in p.name)}


def _run(lib, export_dir, zwift_dir, running=NOT_RUNNING):
    exported = export_library(lib, FTP, export_dir, also_seen=[zwift_dir])
    return install(exported, export_dir, zwift_dir, zwift_running=running)


def _tri(zwift_dir):
    return sorted(p.name for p in zwift_dir.glob("tri_*_v*.zwo"))


def test_first_install_copies_everything_and_touches_nothing_else(folders):
    export_dir, zwift_dir = folders
    others = _others(zwift_dir)
    report = _run({"bike_a": _w("bike_a"), "bike_b": _w("bike_b")}, export_dir, zwift_dir)
    assert report.summary() == "2 new, 0 replaced, 0 removed, 0 unchanged"
    assert _tri(zwift_dir) == ["tri_bike_a_v1.zwo", "tri_bike_b_v1.zwo"]
    assert (zwift_dir / "tri_bike_a_v1.zwo").read_bytes() == (export_dir / "tri_bike_a_v1.zwo").read_bytes()
    assert _others(zwift_dir) == others          # workouts.files byte-identical, too


def test_a_second_install_changes_nothing(folders):
    export_dir, zwift_dir = folders
    lib = {"bike_a": _w("bike_a")}
    _run(lib, export_dir, zwift_dir)
    mtime = (zwift_dir / "tri_bike_a_v1.zwo").stat().st_mtime_ns
    assert _run(lib, export_dir, zwift_dir).summary() == "0 new, 0 replaced, 0 removed, 1 unchanged"
    assert (zwift_dir / "tri_bike_a_v1.zwo").stat().st_mtime_ns == mtime


def test_changed_content_replaces_the_old_version(folders):
    export_dir, zwift_dir = folders
    others = _others(zwift_dir)
    _run({"bike_a": _w("bike_a", 0.9)}, export_dir, zwift_dir)
    report = _run({"bike_a": _w("bike_a", 0.95)}, export_dir, zwift_dir)
    assert report.summary() == "0 new, 1 replaced, 0 removed, 0 unchanged"
    assert report.replaced == ["tri_bike_a_v2.zwo"]
    assert _tri(zwift_dir) == ["tri_bike_a_v2.zwo"]
    assert _others(zwift_dir) == others


def test_a_workout_gone_from_the_library_is_removed(folders):
    export_dir, zwift_dir = folders
    _run({"bike_a": _w("bike_a"), "bike_b": _w("bike_b")}, export_dir, zwift_dir)
    report = _run({"bike_a": _w("bike_a")}, export_dir, zwift_dir)
    assert report.summary() == "0 new, 0 replaced, 1 removed, 1 unchanged"
    assert report.removed == ["tri_bike_b_v1.zwo"]
    assert _tri(zwift_dir) == ["tri_bike_a_v1.zwo"]


def test_a_stray_old_version_is_removed(folders):
    export_dir, zwift_dir = folders
    (zwift_dir / "tri_bike_a_v1.zwo").write_text("left over")
    report = _run({"bike_a": _w("bike_a")}, export_dir, zwift_dir)
    # The leftover forces the export above it, so the leftover counts as replaced.
    assert report.replaced == ["tri_bike_a_v2.zwo"]
    assert _tri(zwift_dir) == ["tri_bike_a_v2.zwo"]


def test_refuses_while_zwift_is_running_and_writes_nothing(folders):
    export_dir, zwift_dir = folders
    before = {p.name for p in zwift_dir.iterdir()}
    with pytest.raises(InstallError, match="Zwift is running \\(ZwiftAppSilicon\\)"):
        zwift_cmd.run_install(zwift_dir, export_dir, zwift_running=lambda: ["ZwiftAppSilicon"])
    assert not export_dir.exists()                 # refused before exporting
    assert {p.name for p in zwift_dir.iterdir()} == before


def test_install_itself_also_refuses_while_running(folders):
    export_dir, zwift_dir = folders
    exported = export_library({"bike_a": _w("bike_a")}, FTP, export_dir)
    with pytest.raises(InstallError, match="Quit Zwift"):
        install(exported, export_dir, zwift_dir, zwift_running=lambda: ["ZwiftLauncher-OSX"])
    assert not _tri(zwift_dir)


def test_a_missing_folder_names_the_setting(tmp_path):
    exported = export_library({"bike_a": _w("bike_a")}, FTP, tmp_path / "export")
    with pytest.raises(InstallError, match="ZWIFT_WORKOUTS_DIR"):
        install(exported, tmp_path / "export", tmp_path / "nope", zwift_running=NOT_RUNNING)


def test_a_same_named_file_with_other_content_is_left_alone(folders):
    export_dir, zwift_dir = folders
    _run({"bike_a": _w("bike_a")}, export_dir, zwift_dir)
    (zwift_dir / "tri_bike_a_v1.zwo").write_text("edited by hand")
    exported = export_library({"bike_a": _w("bike_a")}, FTP, export_dir)   # unchanged → v1
    with pytest.raises(InstallError, match="delete it by hand"):
        install(exported, export_dir, zwift_dir, zwift_running=NOT_RUNNING)
    assert (zwift_dir / "tri_bike_a_v1.zwo").read_text() == "edited by hand"


def test_a_failed_copy_leaves_no_partial_file(folders, monkeypatch):
    export_dir, zwift_dir = folders
    exported = export_library({"bike_a": _w("bike_a")}, FTP, export_dir)

    def boom(src, dst):
        Path(dst).write_text("half")
        raise OSError("disk full")

    monkeypatch.setattr(inst.shutil, "copyfile", boom)
    with pytest.raises(OSError):
        install(exported, export_dir, zwift_dir, zwift_running=NOT_RUNNING)
    assert not list(zwift_dir.glob(".*partial")) and not _tri(zwift_dir)


def test_a_permission_error_explains_the_documents_setting(folders, monkeypatch):
    export_dir, zwift_dir = folders
    exported = export_library({"bike_a": _w("bike_a")}, FTP, export_dir)

    def denied(*a, **k):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(inst, "_copy", denied)
    with pytest.raises(InstallError, match="Documents Folder"):
        install(exported, export_dir, zwift_dir, zwift_running=NOT_RUNNING)


def test_the_process_check_reads_executable_names_only(monkeypatch):
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        out = ("/sbin/launchd\n"
               "/Users/x/Library/Application Support/Zwift/ZwiftAppSilicon\n"
               "/Users/x/Library/Application Support/Zwift/ZwiftMacCrashHandler\n"
               "/Applications/Zwift.app/Contents/MacOS/ZwiftLauncher-OSX\n")
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

    monkeypatch.setattr(inst.subprocess, "run", fake_run)
    assert inst.running_zwift_processes() == ["ZwiftAppSilicon", "ZwiftLauncher-OSX"]
    assert seen["cmd"] == ["ps", "-axo", "comm="]     # no arguments, so no tokens in output


def test_the_zwift_folder_comes_from_settings(monkeypatch, tmp_path):
    from tri import settings as settings_mod

    class S:
        zwift_workouts_dir = Path("~/Documents/Zwift/Workouts/4808992")

    monkeypatch.setattr(settings_mod, "get_settings", lambda: S())
    assert zwift_cmd.zwift_dir_from_settings() == Path.home() / "Documents/Zwift/Workouts/4808992"


def test_the_default_folder_is_the_owners_zwift_id():
    from tri.settings import Settings

    assert Settings.model_fields["zwift_workouts_dir"].default == \
        Path("~/Documents/Zwift/Workouts/4808992")


@pytest.mark.parametrize("args,opened", [([], True), (["--no-open"], False)])
def test_the_command_prints_the_summary_and_opens_zwift_unless_told_not_to(
        monkeypatch, tmp_path, args, opened):
    from tri.cli import app

    calls = []
    report = inst.InstallReport(new=["tri_bike_a_v1.zwo"], unchanged=["tri_bike_b_v3.zwo"])
    monkeypatch.setattr(zwift_cmd, "zwift_dir_from_settings", lambda: tmp_path)
    monkeypatch.setattr(zwift_cmd, "run_install", lambda d: report)
    monkeypatch.setattr(inst, "open_zwift", lambda: calls.append("open"))
    result = CliRunner().invoke(app, ["zwift", "install", *args])
    assert result.exit_code == 0, result.output
    assert "1 new, 0 replaced, 0 removed, 1 unchanged" in result.output
    assert calls == (["open"] if opened else [])


def test_the_command_exits_1_with_the_reason_and_does_not_open(monkeypatch, tmp_path):
    from tri.cli import app

    calls = []

    def refuse(d):
        raise InstallError("Zwift is running (ZwiftAppSilicon). Quit Zwift, then run this again.")

    monkeypatch.setattr(zwift_cmd, "zwift_dir_from_settings", lambda: tmp_path)
    monkeypatch.setattr(zwift_cmd, "run_install", refuse)
    monkeypatch.setattr(inst, "open_zwift", lambda: calls.append("open"))
    result = CliRunner().invoke(app, ["zwift", "install"])
    assert result.exit_code == 1
    assert "Zwift is running" in result.output
    assert calls == []
