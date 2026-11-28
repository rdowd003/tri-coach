"""Garmin Connect client. Wraps cyberjunky/python-garminconnect.

Auth flow:
1. First run: prompt for credentials + MFA, save tokens to disk
2. Subsequent runs: load tokens, auto-refresh as needed
3. Tokens last "indefinitely" as long as refresh token stays valid (Garmin's words)

Unattended runs (launchd, a menu-bar Shortcut) have no terminal, so an MFA prompt there would
block forever on an `input()` nobody can see. Without a terminal the prompt is refused instead:
one macOS notification, a GarminAuthError, and nothing written.
"""

from pathlib import Path
from typing import Callable, Optional

from garminconnect import Garmin

from tri.logging_setup import get_logger
from tri.notify import is_interactive, notify
from tri.settings import get_settings

log = get_logger(__name__)

MFA_BLOCKED_MESSAGE = (
    "Garmin asked for an MFA code, but this run has no terminal to prompt on. "
    "Run `tri ingest activities -d 3` once from a terminal to refresh the saved tokens."
)


class GarminAuthError(RuntimeError):
    """Login can't complete without someone present — e.g. MFA with no terminal."""


def _prompt_mfa() -> str:
    """Called by the library when MFA is required."""
    return input("Garmin MFA code: ").strip()


def _mfa_refuser() -> Callable[[], str]:
    """A prompt_mfa that notifies and fails instead of blocking on stdin.

    Carries a `called` flag: garminconnect may wrap whatever the callback raises, so get_client
    checks the flag to report a login failure that was really a blocked MFA prompt.
    """
    def refuse() -> str:
        refuse.called = True  # type: ignore[attr-defined]
        log.error("Garmin MFA required but no terminal is attached")
        notify("tri: Garmin login needs you", MFA_BLOCKED_MESSAGE)
        raise GarminAuthError(MFA_BLOCKED_MESSAGE)

    refuse.called = False  # type: ignore[attr-defined]
    return refuse


def get_client(allow_interactive: Optional[bool] = None) -> Garmin:
    """Get an authenticated Garmin client.

    On first call: logs in fresh, prompts MFA if needed, saves tokens.
    On subsequent calls: loads saved tokens, auto-refreshes.

    allow_interactive defaults to whether there's a terminal attached. When there isn't, an MFA
    prompt raises GarminAuthError rather than waiting on input nobody will type.
    """
    settings = get_settings()
    tokens_dir = Path(settings.garmin_tokens_dir).expanduser().resolve()
    tokens_dir.mkdir(parents=True, exist_ok=True)

    interactive = is_interactive() if allow_interactive is None else allow_interactive
    refuser = None if interactive else _mfa_refuser()

    client = Garmin(
        email=settings.garmin_email,
        password=settings.garmin_password,
        prompt_mfa=_prompt_mfa if interactive else refuser,
    )

    try:
        # login() will use saved tokens if they exist at this path
        client.login(str(tokens_dir))
        log.info("Garmin login successful (using cached tokens if present)")
    except Exception as e:
        if refuser is not None and refuser.called:  # type: ignore[attr-defined]
            raise GarminAuthError(MFA_BLOCKED_MESSAGE) from e
        log.error("Garmin login failed: %s", e)
        raise

    return client
