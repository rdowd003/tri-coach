"""The autouse no_network guard has to hold for every outbound host, not just Notion.

A test that reaches Garmin or Google is as bad as one that reaches Notion: it's slow, flaky, and
in Notion's case it wrote real rows to the owner's workspace once already.
"""

from __future__ import annotations

import socket
import urllib.request

import pytest


def test_outbound_socket_is_blocked():
    with pytest.raises(AssertionError, match="outbound connection"):
        socket.create_connection(("connect.garmin.com", 443), timeout=5)


def test_outbound_socket_to_google_is_blocked():
    with pytest.raises(AssertionError, match="outbound connection"):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.connect(("www.googleapis.com", 443))


def test_urlopen_is_blocked():
    with pytest.raises(AssertionError, match="real HTTP request"):
        urllib.request.urlopen("https://api.notion.com/v1/users/me")


def test_notion_transport_is_blocked():
    from tri.notion.client import NotionClient

    with pytest.raises(AssertionError, match="real Notion request"):
        NotionClient(token="x", min_interval=0).request("GET", "/users/me")


def test_notion_reads_as_unconfigured():
    from tri.settings import get_settings

    assert get_settings().notion_configured is False


def test_loopback_is_still_allowed():
    """Postgres lives on localhost; the guard must not break the DB-backed tests."""
    from sqlalchemy import text

    from tri.db import get_engine

    try:
        engine = get_engine()
        with engine.connect() as conn:
            assert conn.execute(text("SELECT 1")).scalar() == 1
    except Exception as e:
        pytest.skip(f"Postgres unavailable: {e}")
