"""Shared pytest fixtures.

`db` gives a transaction-scoped SQLAlchemy Session bound to the local tri_coach Postgres. Every
test runs inside a transaction that is rolled back at teardown, so DB tests never pollute real
data. If the database isn't reachable (Docker down), DB-backed tests skip rather than fail —
the pure-function suite stays green either way.
"""

from __future__ import annotations

import pytest
from sqlalchemy.orm import sessionmaker

from tri.db import get_engine


#: Hosts a test may connect to. Postgres runs on the loopback interface; everything else
#: outbound (Notion, Garmin, Google) is a mistake.
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0", ""})


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Block every outbound connection except the loopback interface.

    Learned the hard way: `stage_notion_push` reads the real settings, so a sync test that didn't
    stub it created rows in the live Sessions and Weeks databases. Four layers, all autouse:

    1. `socket.socket.connect` refuses any address that isn't loopback or a unix socket. This is
       the backstop that also covers Garmin and Google, which don't go through urllib.
    2. `urllib.request.urlopen` raises, naming the URL for a quicker diagnosis.
    3. The Notion transport raises, with the "inject a fake transport" hint.
    4. `notion_configured` reads False, so stages that check it skip rather than connect.

    Postgres still works: it dials localhost:5432. A test that wants the Notion path uses its own
    fake transport (see tests/test_notion_push.py), which reaches none of these layers.
    """
    import socket
    import urllib.request

    import tri.notion.client as notion_client

    real_connect = socket.socket.connect

    def guarded_connect(self, address, *args, **kwargs):
        # A string address is a unix domain socket: local by definition.
        if isinstance(address, tuple):
            host = address[0]
            if host not in LOCAL_HOSTS and not str(host).startswith("127."):
                raise AssertionError(
                    f"test attempted an outbound connection to {host}:{address[1]}. "
                    "Only loopback is allowed; inject a fake transport or client instead."
                )
        return real_connect(self, address, *args, **kwargs)

    def forbidden(method, url, body, headers):
        raise AssertionError(
            f"test attempted a real Notion request: {method} {url}. "
            "Inject a fake transport instead."
        )

    def no_urlopen(*args, **kwargs):
        target = getattr(args[0], "full_url", args[0]) if args else "?"
        raise AssertionError(f"test attempted a real HTTP request: {target}")

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(notion_client, "_urllib_transport", forbidden)
    monkeypatch.setattr(urllib.request, "urlopen", no_urlopen)

    from tri.settings import Settings

    monkeypatch.setattr(Settings, "notion_configured", property(lambda self: False))


@pytest.fixture(autouse=True)
def plans_dir_in_tmp(tmp_path, monkeypatch):
    """Keep plan markdown out of the real data/plans.

    Learned the hard way: the replan-stage tests apply a proposal, and `sync._apply` rendered the
    2099-W02 week into the owner's data/plans folder.
    """
    import tri.commands.sync as sync

    target = tmp_path / "plans"
    monkeypatch.setattr(sync, "PLANS_DIR", target)
    return target


@pytest.fixture(autouse=True)
def sync_lock_in_tmp(tmp_path, monkeypatch):
    """Tests take the sync lock in tmp_path, never data/locks: a real sync must not fail a test,
    and a test must not block a real sync."""
    import tri.runlock as runlock

    target = tmp_path / "locks" / "sync.lock"
    monkeypatch.setattr(runlock, "LOCK_PATH", target)
    return target


@pytest.fixture
def db():
    try:
        engine = get_engine()
        conn = engine.connect()
    except Exception as e:  # pragma: no cover - environment-dependent
        pytest.skip(f"Postgres unavailable: {e}")

    trans = conn.begin()
    session = sessionmaker(bind=conn, expire_on_commit=False)()
    try:
        yield session
    finally:
        session.close()
        trans.rollback()
        conn.close()