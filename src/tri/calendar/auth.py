"""OAuth desktop flow + token cache. Returns an authorized Calendar API service client.

The cached refresh token (google_token_path) is the sensitive artifact: it's written 0600 and
gitignored. First run opens a browser (run_local_server); silent thereafter until revoked.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from tri.calendar import SCOPES
from tri.logging_setup import get_logger
from tri.notify import is_interactive, notify
from tri.settings import get_settings

log = get_logger(__name__)


class CalendarAuthError(RuntimeError):
    """Raised when the google client libs are missing or credentials can't be established."""


def _require_google_libs():
    """Import the optional google-* libraries, with a clear message if they're absent."""
    try:
        from google.auth.transport.requests import Request  # noqa: F401
        from google.oauth2.credentials import Credentials  # noqa: F401
        from google_auth_oauthlib.flow import InstalledAppFlow  # noqa: F401
        from googleapiclient.discovery import build  # noqa: F401
    except ModuleNotFoundError as e:
        raise CalendarAuthError(
            "Google client libraries not installed. Owner must add to pyproject.toml: "
            "google-api-python-client, google-auth-oauthlib, google-auth-httplib2"
        ) from e
    return Request, Credentials, InstalledAppFlow, build


def _load_credentials(token_path: Path, Credentials):
    if not token_path.exists():
        return None
    try:
        return Credentials.from_authorized_user_file(str(token_path), SCOPES)
    except (ValueError, KeyError) as e:
        log.warning("Cached token unreadable (%s); re-authorizing", e)
        return None


def _save_credentials(token_path: Path, creds) -> None:
    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(creds.to_json())
    os.chmod(token_path, 0o600)


def get_credentials(settings=None, *, allow_interactive: bool = True):
    """Return valid OAuth credentials, refreshing or running the browser flow as needed.

    allow_interactive=False suppresses the browser flow (for non-setup commands): if no usable
    cached token exists it raises, rather than blocking on a login the user didn't ask for.
    allow_interactive=True is downgraded automatically when there's no terminal attached, so an
    unattended run can never hang on a browser; it notifies and raises instead.
    """
    settings = settings or get_settings()
    Request, Credentials, InstalledAppFlow, _ = _require_google_libs()

    token_path = Path(settings.google_token_path)
    secret_path = Path(settings.google_client_secret_path)

    creds = _load_credentials(token_path, Credentials)

    if creds and creds.valid:
        return creds

    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            _save_credentials(token_path, creds)
            return creds
        except Exception as e:
            # A dead/revoked refresh token (e.g. invalid_grant — Testing-mode tokens expire after
            # 7 days) can't be refreshed. Drop it and fall through: interactive callers re-auth via
            # the browser (overwriting the stale token); non-interactive callers get the clean
            # CalendarAuthError below, which planning already handles by falling back to yaml-only.
            log.warning("Cached token refresh failed (%s); re-authorizing", e)
            creds = None

    if allow_interactive and not is_interactive():
        # Unattended run (launchd, Shortcut) with no usable token: run_local_server would open a
        # browser and sit there waiting. Say so once and fail instead.
        message = (
            f"Google Calendar needs re-authorizing but this run has no terminal. "
            f"Run `tri calendar setup` from a terminal to refresh {token_path}."
        )
        log.error("%s", message)
        notify("tri: Google Calendar login needs you", message)
        raise CalendarAuthError(message)

    if not allow_interactive:
        raise CalendarAuthError(
            f"No valid cached Google token at {token_path}. Run `tri calendar setup` first."
        )

    if not secret_path.exists():
        raise CalendarAuthError(
            f"Missing OAuth client secret at {secret_path}. Download it from Google Cloud Console "
            f"(Desktop app credentials) and save it there. See notes/GOOGLE-CALENDAR-SETUP.md."
        )

    flow = InstalledAppFlow.from_client_secrets_file(str(secret_path), SCOPES)
    creds = flow.run_local_server(port=0)
    _save_credentials(token_path, creds)
    return creds


def get_calendar_service(settings=None, *, allow_interactive: bool = True):
    """Return an authorized Google Calendar API v3 service client."""
    settings = settings or get_settings()
    _, _, _, build = _require_google_libs()
    creds = get_credentials(settings, allow_interactive=allow_interactive)
    return build("calendar", "v3", credentials=creds, cache_discovery=False)
