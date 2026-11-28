"""Unattended runs (launchd, menu-bar Shortcut) must fail fast instead of prompting.

Covers tri.notify, the Garmin MFA refusal, and the Google browser-flow guard.
"""

from __future__ import annotations

import subprocess
from unittest.mock import MagicMock, patch

import pytest

from tri import notify as notify_mod
from tri.calendar.auth import CalendarAuthError, get_credentials
from tri.ingest import garmin_client
from tri.notify import is_interactive, notify


class _Tty:
    """Stand-in for a stream attached to a terminal."""

    def __init__(self, tty: bool):
        self._tty = tty

    def isatty(self) -> bool:
        return self._tty


def _pretend_tty(monkeypatch) -> None:
    """Pretend a terminal is attached (pytest's captured streams are not ttys).

    Call this from the test body, not a fixture: pytest re-assigns sys.stdout when it resumes
    capturing for the call phase, which would undo a patch made during setup.
    """
    monkeypatch.delenv(notify_mod.NON_INTERACTIVE_ENV, raising=False)
    monkeypatch.setattr(notify_mod.sys, "stdin", _Tty(True))
    monkeypatch.setattr(notify_mod.sys, "stdout", _Tty(True))


# === is_interactive ===

def test_interactive_when_both_streams_are_ttys(monkeypatch):
    _pretend_tty(monkeypatch)
    assert is_interactive() is True


def test_env_var_forces_non_interactive(monkeypatch):
    _pretend_tty(monkeypatch)
    for value in ("1", "true", "YES", "on"):
        monkeypatch.setenv(notify_mod.NON_INTERACTIVE_ENV, value)
        assert is_interactive() is False


def test_env_var_off_leaves_tty_detection_alone(monkeypatch):
    _pretend_tty(monkeypatch)
    monkeypatch.setenv(notify_mod.NON_INTERACTIVE_ENV, "0")
    assert is_interactive() is True


def test_not_interactive_without_a_tty(monkeypatch):
    monkeypatch.delenv(notify_mod.NON_INTERACTIVE_ENV, raising=False)
    monkeypatch.setattr(notify_mod.sys, "stdin", _Tty(True))
    monkeypatch.setattr(notify_mod.sys, "stdout", _Tty(False))
    assert is_interactive() is False


def test_not_interactive_when_streams_are_unusable(monkeypatch):
    """A closed or replaced stream (launchd) must read as non-interactive, not blow up."""
    monkeypatch.delenv(notify_mod.NON_INTERACTIVE_ENV, raising=False)
    monkeypatch.setattr(notify_mod.sys, "stdin", object())
    assert is_interactive() is False


# === notify ===

def test_notify_posts_through_osascript(monkeypatch):
    calls = []
    monkeypatch.setattr(notify_mod.sys, "platform", "darwin")
    monkeypatch.setattr(subprocess, "run", lambda argv, **kw: calls.append((argv, kw)))

    assert notify("tri sync failed", "Garmin MFA required") is True

    argv, kwargs = calls[0]
    assert argv[0] == "osascript" and argv[1] == "-e"
    assert 'display notification "Garmin MFA required"' in argv[2]
    assert 'with title "tri sync failed"' in argv[2]
    assert kwargs["timeout"] == notify_mod._NOTIFY_TIMEOUT_SEC  # can't hang the run


def test_notify_escapes_quotes(monkeypatch):
    calls = []
    monkeypatch.setattr(notify_mod.sys, "platform", "darwin")
    monkeypatch.setattr(subprocess, "run", lambda argv, **kw: calls.append(argv))

    notify('say "hi"', 'back\\slash and "quotes"')

    script = calls[0][2]
    assert '\\"hi\\"' in script
    assert '\\\\slash' in script


def test_notify_never_raises(monkeypatch):
    """A notification failing must not become a second failure."""
    monkeypatch.setattr(notify_mod.sys, "platform", "darwin")

    def boom(*a, **kw):
        raise subprocess.TimeoutExpired("osascript", 5)
    monkeypatch.setattr(subprocess, "run", boom)

    assert notify("title", "message") is False


def test_notify_is_a_noop_off_darwin(monkeypatch):
    monkeypatch.setattr(notify_mod.sys, "platform", "linux")
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("ran osascript"))
    assert notify("title", "message") is False


# === Garmin MFA ===

def _fake_garmin(prompt_mfa_called: list):
    """A Garmin stand-in whose login() needs MFA, like a first login or expired tokens."""
    class FakeGarmin:
        def __init__(self, email, password, prompt_mfa=None):
            self._prompt_mfa = prompt_mfa

        def login(self, tokens_dir):
            prompt_mfa_called.append(True)
            # garminconnect wraps callback errors, so do the same — get_client must still
            # report this as a blocked MFA prompt.
            try:
                self._prompt_mfa()
            except Exception as e:
                raise RuntimeError(f"login failed: {e}") from e
    return FakeGarmin


@pytest.fixture
def garmin_settings(monkeypatch, tmp_path):
    settings = MagicMock()
    settings.garmin_email = "a@b.c"
    settings.garmin_password = "pw"
    settings.garmin_tokens_dir = tmp_path / "tokens"
    monkeypatch.setattr(garmin_client, "get_settings", lambda: settings)
    return settings


def test_mfa_refused_without_a_terminal(garmin_settings, monkeypatch):
    called, notes = [], []
    monkeypatch.setattr(garmin_client, "Garmin", _fake_garmin(called))
    monkeypatch.setattr(garmin_client, "notify", lambda t, m: notes.append((t, m)))
    monkeypatch.setattr("builtins.input", lambda *a: pytest.fail("prompted for MFA"))

    with pytest.raises(garmin_client.GarminAuthError) as e:
        garmin_client.get_client(allow_interactive=False)

    assert "no terminal" in str(e.value)
    assert called == [True]
    assert len(notes) == 1  # exactly one notification, from the auth layer
    assert "Garmin" in notes[0][0]


def test_mfa_prompts_when_interactive(garmin_settings, monkeypatch):
    """With a terminal, the prompt is still the real input() — unchanged behavior."""
    prompted = []
    monkeypatch.setattr(garmin_client, "Garmin", _fake_garmin([]))
    monkeypatch.setattr(garmin_client, "notify", lambda t, m: pytest.fail("notified"))
    monkeypatch.setattr("builtins.input", lambda *a: prompted.append(a) or "123456")

    client = garmin_client.get_client(allow_interactive=True)

    assert client is not None
    assert len(prompted) == 1  # the code was read from stdin, and login completed


def test_allow_interactive_defaults_to_tty_detection(garmin_settings, monkeypatch):
    monkeypatch.setattr(garmin_client, "Garmin", _fake_garmin([]))
    monkeypatch.setattr(garmin_client, "notify", lambda t, m: None)
    monkeypatch.setattr(garmin_client, "is_interactive", lambda: False)
    monkeypatch.setattr("builtins.input", lambda *a: pytest.fail("prompted for MFA"))

    with pytest.raises(garmin_client.GarminAuthError):
        garmin_client.get_client()


def test_non_mfa_login_failure_is_not_disguised(garmin_settings, monkeypatch):
    """Bad credentials stay a plain error; only a blocked MFA prompt becomes GarminAuthError."""
    class FakeGarmin:
        def __init__(self, email, password, prompt_mfa=None):
            pass

        def login(self, tokens_dir):
            raise RuntimeError("401 unauthorized")

    monkeypatch.setattr(garmin_client, "Garmin", FakeGarmin)
    with pytest.raises(RuntimeError) as e:
        garmin_client.get_client(allow_interactive=False)
    assert not isinstance(e.value, garmin_client.GarminAuthError)


# === Google browser flow ===

def _dead_creds() -> MagicMock:
    c = MagicMock()
    c.valid = False
    c.expired = True
    c.refresh_token = "stale"
    c.refresh.side_effect = Exception("invalid_grant")
    return c


def _settings(tmp_path):
    s = MagicMock()
    s.google_token_path = tmp_path / "token.json"
    s.google_client_secret_path = tmp_path / "secret.json"
    return s


def test_browser_flow_refused_without_a_terminal(tmp_path, monkeypatch):
    """allow_interactive=True from launchd must not open a browser and wait."""
    settings = _settings(tmp_path)
    settings.google_client_secret_path.write_text("{}")
    InstalledAppFlow = MagicMock()
    libs = (MagicMock(), MagicMock(), InstalledAppFlow, MagicMock())

    notes = []
    monkeypatch.setattr("tri.calendar.auth.notify", lambda t, m: notes.append((t, m)))
    monkeypatch.setattr("tri.calendar.auth.is_interactive", lambda: False)

    with patch("tri.calendar.auth._require_google_libs", return_value=libs), \
         patch("tri.calendar.auth._load_credentials", return_value=_dead_creds()):
        with pytest.raises(CalendarAuthError) as e:
            get_credentials(settings, allow_interactive=True)

    assert "no terminal" in str(e.value)
    InstalledAppFlow.from_client_secrets_file.assert_not_called()
    assert len(notes) == 1


def test_push_path_still_degrades_quietly(tmp_path, monkeypatch):
    """allow_interactive=False is the plan/push path: it raises but must not notify, since a
    calendar that was never set up is normal and planning falls back to yaml-only."""
    settings = _settings(tmp_path)
    libs = (MagicMock(), MagicMock(), MagicMock(), MagicMock())
    monkeypatch.setattr("tri.calendar.auth.notify", lambda t, m: pytest.fail("notified"))

    with patch("tri.calendar.auth._require_google_libs", return_value=libs), \
         patch("tri.calendar.auth._load_credentials", return_value=_dead_creds()):
        with pytest.raises(CalendarAuthError):
            get_credentials(settings, allow_interactive=False)


# === sync's abort path ===

def test_sync_does_not_double_notify_on_blocked_auth(monkeypatch):
    """The auth layer already notified, so sync must not post a second notification."""
    from tri.commands import sync

    notes = []
    monkeypatch.setattr("tri.notify.notify", lambda t, m: notes.append((t, m)))
    monkeypatch.setattr(sync, "run_sync", lambda *a, **kw: (_ for _ in ()).throw(
        sync.SyncAborted("ingest", garmin_client.MFA_BLOCKED_MESSAGE, notified=True)))
    monkeypatch.setattr(sync, "stage_log_run", lambda report: 1)

    import typer
    with pytest.raises(typer.Exit):
        sync.sync_cmd(as_of="2026-12-01", days=3, skip_ingest=False, no_calendar=True)

    assert notes == []
