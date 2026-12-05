"""One sync at a time.

`tri sync` and `tri plan-next-week` hold an exclusive `flock` on `data/locks/sync.lock`. The
Sunday job, the menu-bar Shortcut, a manual run and the 15-minute Notion poll all start a sync
through `tri sync`, so this one lock covers them all.

flock is released by the kernel when the process exits, crash included, so a dead run can't
leave a stale lock behind.
"""

from __future__ import annotations

import fcntl
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

#: Patched to tmp_path for every test (tests/conftest.py).
LOCK_PATH = Path(__file__).parent.parent.parent / "data" / "locks" / "sync.lock"

#: `tri sync` exits with this when another sync holds the lock (EX_TEMPFAIL). The poll reads it as
#: "skipped, try again next tick".
EXIT_BUSY = 75


class LockBusy(RuntimeError):
    """Another process holds the sync lock."""


def _path(path: Optional[Path]) -> Path:
    return Path(path) if path is not None else LOCK_PATH


def _try_lock(fd: int) -> bool:
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False


@contextmanager
def hold(wait_sec: float = 0, path: Optional[Path] = None,
         sleep=time.sleep, clock=time.monotonic) -> Iterator[None]:
    """Hold the sync lock for the block. Waits up to `wait_sec`, then raises LockBusy."""
    lock_path = _path(path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        deadline = clock() + wait_sec
        while not _try_lock(fd):
            if clock() >= deadline:
                raise LockBusy("another sync is running")
            sleep(1.0)
        os.ftruncate(fd, 0)
        os.write(fd, f"{os.getpid()}\n".encode())
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def is_held(path: Optional[Path] = None) -> bool:
    """True when some other process holds the lock. Takes and drops it at once if free."""
    lock_path = _path(path)
    if not lock_path.exists():
        return False
    fd = os.open(lock_path, os.O_RDWR)
    try:
        if _try_lock(fd):
            fcntl.flock(fd, fcntl.LOCK_UN)
            return False
        return True
    finally:
        os.close(fd)
