"""Notion client and schema mappers. No network: the transport is a fake.

The token checks matter as much as the HTTP ones — an internal integration token is a bearer
credential, and logs and tracebacks are the easy ways to leak one.
"""

from __future__ import annotations

import logging
from datetime import date

import pytest

from tri.notion import client as client_mod
from tri.notion import schema as sc
from tri.notion.client import (
    NOTION_VERSION,
    NotionClient,
    NotionError,
    NotionNotConfigured,
    client_from_settings,
)

TOKEN = "ntn_supersecret_do_not_leak_0123456789"
SESSIONS_DB = "42655d2cf24281aa8e09d6c203cb2ecd"
SESSIONS_DS = "42655d2c-f242-81df-a6a8-000b2f4c53a5"


class FakeTransport:
    """Records calls and replays queued responses. Responses are (status, body)."""

    def __init__(self, *responses):
        self.queue = list(responses) or [(200, {})]
        self.calls = []

    def __call__(self, method, url, body, headers):
        self.calls.append({"method": method, "url": url, "body": body, "headers": headers})
        return self.queue.pop(0) if len(self.queue) > 1 else self.queue[0]


def _client(*responses, **kw):
    transport = FakeTransport(*responses)
    sleeps = []
    ticks = iter(range(1, 10_000))
    client = NotionClient(
        token=TOKEN, transport=transport,
        sleep=sleeps.append, clock=lambda: float(next(ticks)),
        **kw,
    )
    return client, transport, sleeps


# === request plumbing ===

def test_sends_version_and_auth_headers():
    client, transport, _ = _client((200, {"ok": True}))
    assert client.request("GET", "/pages/x") == {"ok": True}

    headers = transport.calls[0]["headers"]
    assert headers["Notion-Version"] == NOTION_VERSION
    assert headers["Authorization"] == f"Bearer {TOKEN}"
    assert transport.calls[0]["url"] == "https://api.notion.com/v1/pages/x"


def test_version_is_the_data_source_era():
    """Below 2025-09-03 the data-source endpoints don't exist."""
    assert NOTION_VERSION >= "2025-09-03"


def test_no_token_raises_not_configured():
    client = NotionClient(token="", transport=FakeTransport())
    with pytest.raises(NotionNotConfigured):
        client.request("GET", "/pages/x")


def test_error_status_raises_with_notions_message():
    client, _, _ = _client((404, {"code": "object_not_found", "message": "Could not find page"}))
    with pytest.raises(NotionError) as e:
        client.request("GET", "/pages/x")
    assert e.value.status == 404
    assert e.value.code == "object_not_found"
    assert "Could not find page" in str(e.value)


def test_retries_on_429_and_honours_retry_after():
    client, transport, sleeps = _client(
        (429, {"message": "rate limited", "_retry_after": "2"}),
        (200, {"ok": True}),
    )
    assert client.request("GET", "/pages/x") == {"ok": True}
    assert len(transport.calls) == 2
    assert 2.0 in sleeps


def test_retries_on_server_error_then_gives_up():
    client, transport, _ = _client((503, {"message": "unavailable"}))
    with pytest.raises(NotionError) as e:
        client.request("GET", "/pages/x")
    assert e.value.status == 503
    assert len(transport.calls) == client_mod.MAX_ATTEMPTS


def test_does_not_retry_a_client_error():
    client, transport, _ = _client((400, {"message": "bad request"}))
    with pytest.raises(NotionError):
        client.request("POST", "/pages", {"x": 1})
    assert len(transport.calls) == 1


def test_throttles_between_calls():
    """~3 requests a second: a second call inside the window waits."""
    transport = FakeTransport((200, {}))
    sleeps = []
    now = [100.0]
    client = NotionClient(token=TOKEN, transport=transport, sleep=sleeps.append,
                          clock=lambda: now[0], min_interval=0.35)
    client.request("GET", "/a")
    client.request("GET", "/b")          # same instant → must sleep the full interval
    assert sleeps and sleeps[-1] == pytest.approx(0.35)


def test_no_throttle_when_interval_is_zero():
    client, _, sleeps = _client((200, {}), min_interval=0)
    client.request("GET", "/a")
    client.request("GET", "/b")
    assert sleeps == []


# === the token must not leak ===

def test_repr_hides_the_token():
    client, _, _ = _client()
    assert TOKEN not in repr(client)
    assert TOKEN not in str(client)
    assert "redacted" in repr(client)


def test_token_is_absent_from_logs_on_retry(caplog):
    client, _, _ = _client((429, {"message": "slow down"}), (200, {"ok": True}))
    with caplog.at_level(logging.DEBUG):
        client.request("GET", "/pages/x")
    assert caplog.records, "expected a retry log line"
    assert TOKEN not in caplog.text


def test_token_is_absent_from_errors(caplog):
    client, _, _ = _client((401, {"code": "unauthorized", "message": "API token is invalid"}))
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(NotionError) as e:
            client.request("GET", "/pages/x")
    assert TOKEN not in str(e.value)
    assert TOKEN not in repr(e.value)
    assert TOKEN not in caplog.text


def test_request_bodies_are_not_logged(caplog):
    """A page body can hold workout detail; the log keeps to method, path and status."""
    client, _, _ = _client((500, {"message": "oops"}), (200, {}))
    with caplog.at_level(logging.DEBUG):
        client.request("POST", "/pages", {"properties": {"Notes": "secret note"}})
    assert "secret note" not in caplog.text


# === data sources ===

def test_data_source_id_is_discovered_and_cached():
    client, transport, _ = _client(
        (200, {"data_sources": [{"id": SESSIONS_DS, "name": "Sessions"}]}),
    )
    assert client.data_source_id(SESSIONS_DB) == SESSIONS_DS
    assert client.data_source_id(SESSIONS_DB) == SESSIONS_DS   # cached
    assert len(transport.calls) == 1
    assert transport.calls[0]["url"].endswith(f"/databases/{SESSIONS_DB}")


def test_database_without_a_data_source_raises():
    client, _, _ = _client((200, {"data_sources": []}))
    with pytest.raises(NotionError) as e:
        client.data_source_id(SESSIONS_DB)
    assert e.value.code == "no_data_source"


def test_create_page_parents_on_the_data_source():
    """2025-09-03 onward: pages are children of a data source, not a database."""
    client, transport, _ = _client((200, {"id": "page_1"}))
    client.create_page(SESSIONS_DS, {sc.SESSION_TITLE: sc.title("Tue · Bike")})

    body = transport.calls[0]["body"]
    assert body["parent"] == {"type": "data_source_id", "data_source_id": SESSIONS_DS}
    assert transport.calls[0]["url"].endswith("/pages")


def test_query_hits_the_data_source_endpoint():
    client, transport, _ = _client((200, {"results": [], "has_more": False}))
    client.query(SESSIONS_DS, filter_={"property": "Week", "rich_text": {"equals": "2026-W49"}})

    assert transport.calls[0]["url"].endswith(f"/data_sources/{SESSIONS_DS}/query")
    assert transport.calls[0]["body"]["filter"]["property"] == "Week"


def test_iter_query_follows_pagination():
    client, _, _ = _client(
        (200, {"results": [{"id": "a"}], "has_more": True, "next_cursor": "c1"}),
        (200, {"results": [{"id": "b"}], "has_more": False}),
    )
    assert [p["id"] for p in client.iter_query(SESSIONS_DS)] == ["a", "b"]


def test_update_page_trashes_with_in_trash_not_archived():
    """2026-03-11 rejects the old `archived` field outright:
    "body.archived should be not present, instead was `true`"."""
    client, transport, _ = _client((200, {}))
    client.update_page("page_1", in_trash=True)
    assert transport.calls[0]["method"] == "PATCH"
    assert transport.calls[0]["body"] == {"in_trash": True}
    assert "archived" not in transport.calls[0]["body"]


def test_client_from_settings_without_a_token():
    class Settings:
        notion_token = ""
    with pytest.raises(NotionNotConfigured):
        client_from_settings(Settings())


def test_client_from_settings_builds_a_client():
    class Settings:
        notion_token = TOKEN
    client = client_from_settings(Settings(), transport=FakeTransport(), min_interval=0)
    assert client.token == TOKEN
    assert TOKEN not in repr(client)


# === schema mappers ===

def test_status_round_trip():
    cases = [("planned", False), ("completed", False), ("completed", True),
             ("skipped", False), ("moved", False)]
    for status, varied in cases:
        assert sc.status_from_notion(sc.notion_status(status, varied)) == (status, varied)


def test_status_names_match_the_live_schema():
    """The options really in the Sessions database."""
    live = {"Planned", "Done", "Done (varied)", "Skipped", "Moved"}
    produced = {sc.notion_status(s, v) for s, v in
                [("planned", False), ("completed", False), ("completed", True),
                 ("skipped", False), ("moved", False)]}
    assert produced == live


def test_moved_never_reads_as_planned():
    assert sc.notion_status("moved") == sc.STATUS_MOVED
    assert sc.notion_status("moved") != sc.STATUS_PLANNED


def test_unknown_status_reads_as_planned():
    assert sc.status_from_notion(None) == ("planned", False)
    assert sc.status_from_notion("Nonsense") == ("planned", False)


def test_sport_mapping_covers_every_planned_sport():
    live = {"Swim", "Bike", "Run", "Brick", "Strength", "Rest"}
    assert {sc.notion_sport(s) for s in
            ("swim", "bike", "run", "brick", "strength", "rest")} == live


def test_feel_maps_garmin_buckets_both_ways():
    for bucket in ("bad", "flat", "ok", "good", "great"):
        assert sc.feel_from_notion(sc.notion_feel(bucket)) == bucket
    assert sc.notion_feel("ok") == "Normal"
    assert sc.notion_feel(None) is None
    assert sc.feel_from_notion(None) is None
    assert sc.feel_from_notion("Nonsense") is None


def test_feel_options_match_the_live_schema():
    live = {"Very weak", "Weak", "Normal", "Strong", "Very strong"}
    assert set(sc.FEEL_TO_NOTION.values()) == live


def test_phase_maps_to_a_live_option():
    live = {"Base", "Build", "Peak", "Taper", "Race week", "Testing"}
    for phase in ("base", "build", "peak", "taper", "race_week", "testing",
                  "race_sim", "recovery"):
        assert sc.notion_phase(phase) in live
    assert sc.notion_phase("base") == "Base"
    assert sc.notion_phase("race_week") == "Race week"
    assert sc.notion_phase("nonsense") == "Base"


# === property builders and readers ===

def test_scalar_builders_round_trip_through_readers():
    """Numbers, selects and checkboxes have the same shape going out and coming back."""
    assert sc.read_number(sc.number(38.5)) == 38.5
    assert sc.read_number(sc.number(None)) is None
    assert sc.read_select(sc.select("Done")) == "Done"
    assert sc.read_select(sc.select(None)) is None
    assert sc.read_checkbox(sc.checkbox(True)) is True
    assert sc.read_checkbox(sc.checkbox(False)) is False


def test_text_builders_emit_the_request_shape():
    """Text is asymmetric on purpose: requests carry text.content, responses plain_text."""
    assert sc.title("Tue · Bike")["title"][0]["text"]["content"] == "Tue · Bike"
    assert sc.rich_text("felt strong")["rich_text"][0]["text"]["content"] == "felt strong"
    assert sc.rich_text(None) == {"rich_text": []}
    assert sc.read_rich_text({"rich_text": []}) == ""
    assert sc.read_rich_text(None) == ""


def test_builders_emit_plain_text_that_readers_see():
    """Notion echoes plain_text on read; builders send text.content. Fake the echo."""
    built = sc.title("Wed · Swim")
    echoed = {"title": [{"plain_text": part["text"]["content"]} for part in built["title"]]}
    assert sc.read_title(echoed) == "Wed · Swim"


def test_date_value_and_reader():
    assert sc.date_value(date(2026, 12, 2)) == {"date": {"start": "2026-12-02"}}
    assert sc.date_value(None) == {"date": None}
    assert sc.date_value(date(2026, 11, 30), date(2026, 12, 6))["date"]["end"] == "2026-12-06"
    assert sc.read_date({"date": {"start": "2026-12-02"}}) == date(2026, 12, 2)
    assert sc.read_date({"date": None}) is None
    assert sc.read_date(None) is None


def test_date_reader_tolerates_a_datetime_start():
    assert sc.read_date({"date": {"start": "2026-12-02T06:00:00.000-07:00"}}) == date(2026, 12, 2)


def test_long_text_is_truncated_not_rejected():
    """Notion rejects rich_text over 2000 characters."""
    assert len(sc.rich_text("x" * 5000)["rich_text"][0]["text"]["content"]) == 2000
    assert len(sc.title("y" * 5000)["title"][0]["text"]["content"]) == 2000


def test_owned_properties_are_not_in_the_pushed_set():
    """RPE, Feel and Notes are the owner's; sync must never write them."""
    for prop in (sc.SESSION_RPE, sc.SESSION_FEEL, sc.SESSION_NOTES):
        assert prop not in sc.SESSION_PUSHED_PROPS
    assert sc.SESSION_STATUS in sc.SESSION_PUSHED_PROPS      # sync writes it
    assert sc.SESSION_STATUS in sc.SESSION_OWNED_PROPS       # and the owner may override it
