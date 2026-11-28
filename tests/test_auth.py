"""Tests for OAuth credential recovery when a cached refresh token is dead (invalid_grant)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from tri.calendar.auth import CalendarAuthError, get_credentials


def _dead_creds() -> MagicMock:
    """An expired credential whose refresh fails, like a lapsed/revoked refresh token."""
    c = MagicMock()
    c.valid = False
    c.expired = True
    c.refresh_token = "stale"
    c.refresh.side_effect = Exception(
        "('invalid_grant: Bad Request', {'error': 'invalid_grant'})"
    )
    return c


def _settings(tmp_path):
    s = MagicMock()
    s.google_token_path = tmp_path / "token.json"
    s.google_client_secret_path = tmp_path / "secret.json"
    return s


def test_dead_token_noninteractive_degrades_cleanly(tmp_path):
    """Non-interactive callers (planning) get CalendarAuthError, not a raw refresh error — which
    the calendar helpers already catch to fall back to yaml-only."""
    settings = _settings(tmp_path)
    libs = (MagicMock(), MagicMock(), MagicMock(), MagicMock())
    with patch("tri.calendar.auth._require_google_libs", return_value=libs), \
         patch("tri.calendar.auth._load_credentials", return_value=_dead_creds()):
        with pytest.raises(CalendarAuthError):
            get_credentials(settings, allow_interactive=False)


def test_dead_token_interactive_reauths_via_browser(tmp_path, monkeypatch):
    """Interactive callers (setup/push) recover automatically: the failed refresh falls through to
    the browser flow, which returns and saves a fresh token — no manual token deletion needed.

    The browser flow now also requires a terminal (Phase 4 step 2), so say there is one —
    pytest's captured streams aren't ttys. See test_non_interactive.py for the launchd case.
    """
    monkeypatch.setattr("tri.calendar.auth.is_interactive", lambda: True)
    settings = _settings(tmp_path)
    settings.google_client_secret_path.write_text("{}")  # exists → past the missing-secret guard

    fresh = MagicMock()
    fresh.valid = True
    InstalledAppFlow = MagicMock()
    InstalledAppFlow.from_client_secrets_file.return_value.run_local_server.return_value = fresh
    libs = (MagicMock(), MagicMock(), InstalledAppFlow, MagicMock())

    with patch("tri.calendar.auth._require_google_libs", return_value=libs), \
         patch("tri.calendar.auth._load_credentials", return_value=_dead_creds()), \
         patch("tri.calendar.auth._save_credentials") as save:
        got = get_credentials(settings, allow_interactive=True)

    assert got is fresh                 # re-authed through the browser flow
    save.assert_called_once()           # fresh token written, overwriting the dead one
