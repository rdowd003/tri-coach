"""Notion integration (Phase 4 step 3).

The Sessions and Weeks databases already exist and are never created here — only read and
written. `client` holds the HTTP layer, `schema` the property names and value mappings.
"""

from tri.notion.client import (
    NOTION_VERSION,
    NotionClient,
    NotionError,
    NotionNotConfigured,
    client_from_settings,
)

__all__ = [
    "NOTION_VERSION",
    "NotionClient",
    "NotionError",
    "NotionNotConfigured",
    "client_from_settings",
]
