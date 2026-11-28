"""macOS notifications + a terminal check, for commands that have to run unattended.

`tri sync` runs from launchd and from a menu-bar Shortcut, where there is no one to answer a
prompt and nowhere for output to go. Two pieces:

  is_interactive()  — is there a terminal to prompt on? Set TRI_NON_INTERACTIVE=1 to force no.
  notify()          — post a macOS notification. Best-effort: never raises, never blocks.
"""

from __future__ import annotations

import os
import subprocess
import sys

from tri.logging_setup import get_logger

log = get_logger(__name__)

NON_INTERACTIVE_ENV = "TRI_NON_INTERACTIVE"
_TRUE = {"1", "true", "yes", "on"}
_NOTIFY_TIMEOUT_SEC = 5


def is_interactive() -> bool:
    """True when both stdin and stdout are a terminal and nothing forced otherwise.

    The env var is the override launchd uses: a job can inherit odd file descriptors, and
    guessing wrong means a command blocking forever on an MFA prompt no one will see.
    """
    if os.environ.get(NON_INTERACTIVE_ENV, "").strip().lower() in _TRUE:
        return False
    try:
        return sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, ValueError):
        # Closed or replaced streams (pytest capture, launchd) — assume no terminal.
        return False


def _escape(text: str) -> str:
    """Escape for an AppleScript string literal."""
    return text.replace("\\", "\\\\").replace('"', '\\"')


def notify(title: str, message: str) -> bool:
    """Post a macOS notification. Returns True if it was delivered.

    Swallows every failure: a notification is how the user hears about a problem, so it must
    never become a second problem. Non-darwin platforms log instead.
    """
    if sys.platform != "darwin":
        log.info("notify: %s — %s", title, message)
        return False
    script = (
        f'display notification "{_escape(message)}" '
        f'with title "{_escape(title)}"'
    )
    try:
        subprocess.run(
            ["osascript", "-e", script],
            check=True, capture_output=True, timeout=_NOTIFY_TIMEOUT_SEC,
        )
        return True
    except Exception as e:
        log.warning("Could not post notification (%s): %s — %s", e, title, message)
        return False
