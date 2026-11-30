"""HTTP client for the Notion API.

Version `2026-03-11`, the current one. From 2025-09-03 onward a database is a container and the
*data source* inside it holds the schema and the rows, so:

    schema   GET  /v1/data_sources/{data_source_id}
    rows     POST /v1/data_sources/{data_source_id}/query
    create   POST /v1/pages  with parent {"type": "data_source_id", ...}

Data source ids are discovered once from a database id and cached (or supplied in `.env` to skip
the call).

Two things this module is careful about:

**The token never leaves it.** It goes into one Authorization header and nowhere else: not into
logs, not into exception messages, not into `repr`. `NotionError` carries Notion's own status and
message only.

**Notion's rate limit is about three requests a second.** Calls are spaced by `min_interval` and
429s are retried honouring `Retry-After`, so a week of 10–14 sessions (~20 requests) stays inside
the limit without the caller thinking about it.

Transport and sleep are injectable, so tests exercise all of this without a network or a wait.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Optional

from tri.logging_setup import get_logger

log = get_logger(__name__)

NOTION_VERSION = "2026-03-11"
API_ROOT = "https://api.notion.com/v1"

# ~3 requests/second is Notion's documented average limit.
MIN_INTERVAL_SEC = 0.35
MAX_ATTEMPTS = 4
RETRY_STATUSES = (429, 500, 502, 503, 504)
TIMEOUT_SEC = 30

# Response = (status, parsed body). A transport never raises for an HTTP error status.
Transport = Callable[[str, str, Optional[dict], dict], tuple[int, dict]]


class NotionError(RuntimeError):
    """A Notion API call failed. Carries Notion's status and message, never the request."""

    def __init__(self, status: int, code: Optional[str], message: str):
        self.status = status
        self.code = code
        super().__init__(f"Notion API {status}" + (f" [{code}]" if code else "") + f": {message}")


class NotionNotConfigured(RuntimeError):
    """No token or database id — the caller should skip the stage, not fail the run."""


def is_page_gone(error: NotionError) -> bool:
    """True when a page can't be patched because it's in the trash or no longer exists.

    Notion answers a PATCH on a trashed page with 400 validation_error, "Can't edit block that
    is archived", and a deleted one with 404 object_not_found. Either way the stored page id is
    stale and the caller should create a fresh page — deleting a row in Notion must not wedge
    every later sync.
    """
    if error.status == 404:
        return True
    return error.status == 400 and "archived" in str(error).lower()


def _urllib_transport(
    method: str, url: str, body: Optional[dict], headers: dict
) -> tuple[int, dict]:
    """Stdlib transport. urllib keeps the dependency list as it is (`requests` is only present
    transitively, via garminconnect), and this client makes ~20 calls per sync."""
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    for key, value in headers.items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SEC) as response:
            raw = response.read()
            return response.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            parsed = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            parsed = {"message": raw.decode(errors="replace")[:200]}
        # Retry-After lives on the response headers, not the body.
        if e.headers and e.headers.get("Retry-After"):
            parsed = {**parsed, "_retry_after": e.headers.get("Retry-After")}
        return e.code, parsed
    except urllib.error.URLError as e:
        raise NotionError(0, "network", str(e.reason)) from e


@dataclass
class NotionClient:
    """Thin, synchronous Notion client. One instance per sync run."""

    token: str
    # Resolved in __post_init__ rather than defaulted here: a dataclass default binds the
    # function object at class-creation time, which would make the module-level transport
    # unpatchable — and an unpatchable transport means a stray test writes to the real
    # workspace. Late binding keeps the test guard in tests/conftest.py effective.
    transport: Optional[Transport] = None
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    min_interval: float = MIN_INTERVAL_SEC
    _last_call_at: float = field(default=0.0, repr=False)
    _data_sources: dict = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        if self.transport is None:
            self.transport = _urllib_transport

    def __repr__(self) -> str:  # never print the token
        return f"NotionClient(version={NOTION_VERSION!r}, token=<redacted>)"

    __str__ = __repr__

    # === plumbing ===

    def _headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self.token}",
            "Notion-Version": NOTION_VERSION,
            "Content-Type": "application/json",
        }

    def _throttle(self) -> None:
        if not self.min_interval:
            return
        gap = self.clock() - self._last_call_at
        if gap < self.min_interval:
            self.sleep(self.min_interval - gap)

    def _retry_delay(self, attempt: int, body: dict) -> float:
        after = body.get("_retry_after")
        if after is not None:
            try:
                return float(after)
            except (TypeError, ValueError):
                pass
        return min(2.0 ** attempt, 8.0)

    def request(self, method: str, path: str, body: Optional[dict] = None) -> dict:
        """One API call, throttled and retried. Raises NotionError on a final failure."""
        if not self.token:
            raise NotionNotConfigured("No Notion token configured")

        url = f"{API_ROOT}{path}"
        last: tuple[int, dict] = (0, {})
        for attempt in range(MAX_ATTEMPTS):
            self._throttle()
            status, parsed = self.transport(method, url, body, self._headers())
            self._last_call_at = self.clock()

            if 200 <= status < 300:
                return parsed

            last = (status, parsed)
            if status in RETRY_STATUSES and attempt < MAX_ATTEMPTS - 1:
                delay = self._retry_delay(attempt, parsed)
                # Path only — a body can hold page content, and nothing here logs headers.
                log.info("Notion %s %s -> %s; retrying in %.1fs", method, path, status, delay)
                self.sleep(delay)
                continue
            break

        status, parsed = last
        raise NotionError(status, parsed.get("code"), parsed.get("message", "unknown error"))

    # === databases and data sources ===

    def retrieve_database(self, database_id: str) -> dict:
        return self.request("GET", f"/databases/{database_id}")

    def data_source_id(self, database_id: str) -> str:
        """The database's single data source id, cached for the life of the client.

        Since 2025-09-03 a database can hold several data sources; these two hold one each. If
        that ever changes, the first is used and the rest logged.
        """
        if database_id in self._data_sources:
            return self._data_sources[database_id]

        sources = self.retrieve_database(database_id).get("data_sources") or []
        if not sources:
            raise NotionError(0, "no_data_source",
                              f"database {database_id} exposes no data source")
        if len(sources) > 1:
            log.warning("Database %s has %d data sources; using the first",
                        database_id, len(sources))
        ds_id = sources[0]["id"]
        self._data_sources[database_id] = ds_id
        return ds_id

    def retrieve_data_source(self, data_source_id: str) -> dict:
        """The schema: property names and types."""
        return self.request("GET", f"/data_sources/{data_source_id}")

    # === rows ===

    def query(
        self,
        data_source_id: str,
        filter_: Optional[dict] = None,
        sorts: Optional[list] = None,
        page_size: int = 100,
        start_cursor: Optional[str] = None,
    ) -> dict:
        body: dict[str, Any] = {"page_size": page_size}
        if filter_:
            body["filter"] = filter_
        if sorts:
            body["sorts"] = sorts
        if start_cursor:
            body["start_cursor"] = start_cursor
        return self.request("POST", f"/data_sources/{data_source_id}/query", body)

    def iter_query(
        self, data_source_id: str, filter_: Optional[dict] = None,
        sorts: Optional[list] = None, page_size: int = 100,
    ) -> Iterator[dict]:
        """Every matching page, following pagination."""
        cursor = None
        while True:
            response = self.query(data_source_id, filter_, sorts, page_size, cursor)
            yield from response.get("results", [])
            if not response.get("has_more"):
                return
            cursor = response.get("next_cursor")
            if not cursor:
                return

    def create_page(
        self, data_source_id: str, properties: dict, children: Optional[list] = None
    ) -> dict:
        body: dict[str, Any] = {
            "parent": {"type": "data_source_id", "data_source_id": data_source_id},
            "properties": properties,
        }
        if children:
            body["children"] = children
        return self.request("POST", "/pages", body)

    def update_page(
        self, page_id: str, properties: Optional[dict] = None, in_trash: Optional[bool] = None
    ) -> dict:
        """Patch properties and/or move the page to the trash.

        The field is `in_trash`, not `archived`: 2026-03-11 rejects the old name outright
        ("body.archived should be not present"). Trashing is recoverable from Notion's UI.
        """
        body: dict[str, Any] = {}
        if properties is not None:
            body["properties"] = properties
        if in_trash is not None:
            body["in_trash"] = in_trash
        return self.request("PATCH", f"/pages/{page_id}", body)

    def retrieve_page(self, page_id: str) -> dict:
        return self.request("GET", f"/pages/{page_id}")

    def append_blocks(self, page_id: str, children: list) -> dict:
        return self.request("PATCH", f"/blocks/{page_id}/children", {"children": children})


def client_from_settings(settings=None, **kwargs) -> NotionClient:
    """Build a client from settings. Raises NotionNotConfigured when there's no token."""
    from tri.settings import get_settings

    settings = settings or get_settings()
    if not settings.notion_token:
        raise NotionNotConfigured(
            "NOTION_TOKEN is not set. Add the internal integration token to .env "
            "and share both databases with the integration."
        )
    return NotionClient(token=settings.notion_token, **kwargs)
