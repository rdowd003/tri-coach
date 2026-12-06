"""Copy exported `.zwo` files into the Zwift workouts folder. Run by hand, never by launchd.

macOS privacy protection refuses a launchd job's write into ~/Documents, so this runs from
Terminal (`tri zwift install`) or a Shortcut (`scripts/zwift-install.sh`); each asks once for
Documents access.

Rules, from the probe tests (notes/plans_temp/step-4-plan.md):
- Zwift adds its own `workouts.files` entry for a new file (T2). We never touch the index.
- An overwritten file doesn't reach the iPad (T4), so content changes arrive as a new version
  file and the old version is deleted. Deleting propagates (T5).
- Zwift must not be running: it reads the folder at launch, and a file changing under a running
  game is the case we haven't tested.
- Only files named `tri_<id>_v<N>.zwo` are ever written or deleted. Anything else in the folder,
  the owner's own builder workouts included, is left alone.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from tri.zwift.export import FILE_RE, Exported

# Process names checked against `ps -axo comm=` (executable path, no arguments), by basename.
# ZwiftAppSilicon is the game on Apple silicon, ZwiftApp the Intel build, ZwiftLauncher-OSX the
# launcher (the CFBundleExecutable of /Applications/Zwift.app). The crash handler is ignored.
ZWIFT_PROCESSES = frozenset({"ZwiftAppSilicon", "ZwiftApp", "ZwiftLauncher-OSX"})


class InstallError(RuntimeError):
    """Install refused or failed; the message says what to do."""


def running_zwift_processes() -> list[str]:
    """Names of running Zwift processes. Reads executable paths only, never arguments."""
    out = subprocess.run(["ps", "-axo", "comm="], capture_output=True, text=True,
                         check=True).stdout
    names = {os.path.basename(line.strip()) for line in out.splitlines() if line.strip()}
    return sorted(names & ZWIFT_PROCESSES)


@dataclass
class InstallReport:
    new: list[str] = field(default_factory=list)
    replaced: list[str] = field(default_factory=list)     # new version in, old version out
    removed: list[str] = field(default_factory=list)      # tri_ file with no current version
    unchanged: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return (f"{len(self.new)} new, {len(self.replaced)} replaced, "
                f"{len(self.removed)} removed, {len(self.unchanged)} unchanged")


def _copy(src: Path, dest_dir: Path) -> None:
    """Copy via a temp name and rename, so a failed copy never leaves a half file under a real
    name. The temp name starts with '.', which Zwift doesn't treat as a workout."""
    tmp = dest_dir / f".{src.name}.partial"
    try:
        shutil.copyfile(src, tmp)
        tmp.replace(dest_dir / src.name)
    finally:
        tmp.unlink(missing_ok=True)


def install(exported: list[Exported], export_dir: Path, zwift_dir: Path,
            zwift_running: Callable[[], list[str]] = running_zwift_processes) -> InstallReport:
    """Bring `zwift_dir`'s tri_ files in line with the current export. Copies before deleting,
    so an interrupted run never leaves a workout missing."""
    running = zwift_running()
    if running:
        raise InstallError(
            f"Zwift is running ({', '.join(running)}). Quit Zwift, then run this again: "
            "it reads the workouts folder at launch."
        )
    if not zwift_dir.is_dir():
        raise InstallError(
            f"No Zwift workouts folder at {zwift_dir}. Set ZWIFT_WORKOUTS_DIR in .env to "
            "~/Documents/Zwift/Workouts/<your Zwift id>."
        )

    report = InstallReport()
    current = {e.file: e for e in exported}
    try:
        present = {p.name for p in zwift_dir.iterdir() if FILE_RE.match(p.name)}
    except PermissionError as e:
        raise InstallError(_permission_message(zwift_dir)) from e

    replaced_ids: set[str] = set()
    try:
        for name, entry in sorted(current.items()):
            src = export_dir / name
            dest = zwift_dir / name
            if name in present:
                if dest.read_bytes() != src.read_bytes():
                    raise InstallError(
                        f"{dest} differs from the export under the same name. An overwrite "
                        "wouldn't reach the iPad, so it's left alone: delete it by hand and "
                        "run again."
                    )
                report.unchanged.append(name)
                continue
            _copy(src, zwift_dir)
            older = [p for p in present
                     if FILE_RE.match(p).group("id") == entry.workout_id]
            if older:
                report.replaced.append(name)
                replaced_ids.add(entry.workout_id)
            else:
                report.new.append(name)

        for name in sorted(present - set(current)):
            (zwift_dir / name).unlink()
            if FILE_RE.match(name).group("id") not in replaced_ids:
                report.removed.append(name)
    except PermissionError as e:
        raise InstallError(_permission_message(zwift_dir)) from e
    return report


def _permission_message(zwift_dir: Path) -> str:
    return (
        f"macOS refused access to {zwift_dir}. Allow Documents access for the app running this "
        "(System Settings → Privacy & Security → Files and Folders → Terminal or Shortcuts → "
        "Documents Folder), then run again. Full Disk Access isn't needed."
    )


def open_zwift() -> None:
    subprocess.run(["open", "-a", "Zwift"], check=False)
