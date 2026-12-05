"""The sync lock: one sync (or Sunday plan) at a time."""

from __future__ import annotations

import subprocess
import sys

import pytest
import typer

from tri import runlock


def test_a_second_holder_is_refused(sync_lock_in_tmp):
    with runlock.hold():
        assert runlock.is_held()
        with pytest.raises(runlock.LockBusy):
            with runlock.hold():
                pass
    assert not runlock.is_held()


def test_waiting_gives_up_at_the_deadline(sync_lock_in_tmp):
    now = [0.0]
    sleeps = []

    def sleep(sec):
        sleeps.append(sec)
        now[0] += sec

    with runlock.hold():
        with pytest.raises(runlock.LockBusy):
            with runlock.hold(wait_sec=3, sleep=sleep, clock=lambda: now[0]):
                pass
    assert sleeps == [1.0, 1.0, 1.0]


def test_no_lock_file_means_not_held(sync_lock_in_tmp):
    assert not sync_lock_in_tmp.exists()
    assert runlock.is_held() is False


def test_a_dead_process_releases_the_lock(sync_lock_in_tmp):
    """flock dies with its process, so a crashed sync can't leave a stale lock."""
    code = (
        "import sys, os; from pathlib import Path; import tri.runlock as r; "
        f"r.LOCK_PATH = Path({str(sync_lock_in_tmp)!r}); "
        "cm = r.hold(); cm.__enter__(); os._exit(1)"
    )
    subprocess.run([sys.executable, "-c", code], check=False)
    assert sync_lock_in_tmp.exists()
    assert runlock.is_held() is False


def test_sync_exits_75_without_notifying_when_busy(sync_lock_in_tmp, monkeypatch):
    from tri.commands import sync

    notified = []
    monkeypatch.setattr("tri.notify.notify", lambda *a: notified.append(a))
    monkeypatch.setattr(sync, "run_sync", lambda *a, **kw: pytest.fail("sync ran under a held lock"))

    with runlock.hold():
        with pytest.raises(typer.Exit) as e:
            sync.sync_cmd(as_of="2026-12-01", days=3, skip_ingest=True, no_calendar=True)
    assert e.value.exit_code == runlock.EXIT_BUSY
    assert notified == []


def test_plan_next_week_waits_then_gives_up_and_notifies(sync_lock_in_tmp, monkeypatch):
    from tri.commands import plan_week

    notified = []
    monkeypatch.setattr("tri.notify.notify", lambda *a: notified.append(a))
    monkeypatch.setattr(plan_week, "_run_plan", lambda *a, **kw: pytest.fail("planned under a held lock"))
    monkeypatch.setattr(plan_week, "PLAN_LOCK_WAIT_SEC", 0)

    with runlock.hold():
        with pytest.raises(typer.Exit) as e:
            plan_week.plan_next_week_cmd(
                output="data/plans", no_db=True, test_week=False, test_length_full=False,
                race_sim=False, no_calendar=True, update_past=False, off=None,
            )
    assert e.value.exit_code == runlock.EXIT_BUSY
    assert len(notified) == 1


def test_plan_next_week_holds_the_lock_while_planning(sync_lock_in_tmp, monkeypatch):
    from tri.commands import plan_week

    seen = []
    monkeypatch.setattr(plan_week, "_run_plan", lambda *a, **kw: seen.append(runlock.is_held()))
    plan_week.plan_next_week_cmd(
        output="data/plans", no_db=True, test_week=False, test_length_full=False,
        race_sim=False, no_calendar=True, update_past=False, off=None,
    )
    assert seen == [True]
    assert not runlock.is_held()
