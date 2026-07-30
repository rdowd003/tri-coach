"""Garmin Connect client. Wraps cyberjunky/python-garminconnect.

Auth flow:
1. First run: prompt for credentials + MFA, save tokens to disk
2. Subsequent runs: load tokens, auto-refresh as needed
3. Tokens last "indefinitely" as long as refresh token stays valid (Garmin's words)
"""

from getpass import getpass
from pathlib import Path

from garminconnect import Garmin

from tri.logging_setup import get_logger
from tri.settings import get_settings

log = get_logger(__name__)


def _prompt_mfa() -> str:
    """Called by the library when MFA is required."""
    return input("Garmin MFA code: ").strip()


def get_client() -> Garmin:
    """Get an authenticated Garmin client.

    On first call: logs in fresh, prompts MFA if needed, saves tokens.
    On subsequent calls: loads saved tokens, auto-refreshes.
    """
    settings = get_settings()
    tokens_dir = Path(settings.garmin_tokens_dir).expanduser().resolve()
    tokens_dir.mkdir(parents=True, exist_ok=True)

    client = Garmin(
        email=settings.garmin_email,
        password=settings.garmin_password,
        prompt_mfa=_prompt_mfa,
    )

    try:
        # login() will use saved tokens if they exist at this path
        client.login(str(tokens_dir))
        log.info("Garmin login successful (using cached tokens if present)")
    except Exception as e:
        log.error("Garmin login failed: %s", e)
        raise

    return client
