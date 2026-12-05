"""Mirror a plan week into the Notion Weeks database.

One row per ISO week. Sync writes the week's facts — dates, phase, TSS, CTL/ATL/TSB, a summary,
when it last ran and what happened. The owner owns three controls that sync only reads: the
`Sync requested` checkbox (the 15-minute poll, part 5), `Approve replan` (part 4) and the
`Replan` state.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Optional

from tri.logging_setup import get_logger
from tri.notion import schema as sc
from tri.notion.client import NotionClient, NotionError, is_page_gone

log = get_logger(__name__)


@dataclass(frozen=True)
class WeekFlags:
    """The owner-owned controls on a week row."""

    page_id: Optional[str] = None
    sync_requested: bool = False
    approve_replan: bool = False
    replan_state: str = sc.REPLAN_NONE

    @property
    def exists(self) -> bool:
        return self.page_id is not None


@dataclass
class WeekFacts:
    """What sync writes about a week."""

    plan_id: str
    week_of: date
    phase: Optional[str] = None
    planned_tss: Optional[float] = None
    completed_tss: Optional[float] = None
    ctl: Optional[float] = None
    atl: Optional[float] = None
    tsb: Optional[float] = None
    summary: Optional[str] = None
    last_sync: Optional[object] = None      # timezone-aware datetime, in the athlete's zone
    sync_result: Optional[str] = None
    # The Replan select. None leaves the owner's value alone — the push must not overwrite
    # "Awaiting approval" while a proposal is pending. Set it to REPLAN_NONE when there isn't one.
    replan_state: Optional[str] = None


def week_title(plan_id: str, week_of: date) -> str:
    """'2026-W49 · Nov 30 – Dec 6'."""
    end = week_of + timedelta(days=6)
    if week_of.month == end.month:
        span = f"{week_of:%b %-d}–{end:%-d}"
    else:
        span = f"{week_of:%b %-d} – {end:%b %-d}"
    return f"{plan_id} · {span}"


def week_properties(facts: WeekFacts) -> dict:
    """The properties sync owns. The three controls are deliberately absent."""
    end = facts.week_of + timedelta(days=6)
    properties = {
        sc.WEEK_TITLE: sc.title(week_title(facts.plan_id, facts.week_of)),
        sc.WEEK_DATES: sc.date_value(facts.week_of, end),
        sc.WEEK_PLANNED_TSS: sc.number(facts.planned_tss),
        sc.WEEK_COMPLETED_TSS: sc.number(facts.completed_tss),
        # One decimal: the fitness numbers are otherwise unreadable in a Notion cell.
        sc.WEEK_CTL: sc.number(facts.ctl, decimals=1),
        sc.WEEK_ATL: sc.number(facts.atl, decimals=1),
        sc.WEEK_TSB: sc.number(facts.tsb, decimals=1),
        sc.WEEK_SUMMARY: sc.rich_text(facts.summary),
        sc.WEEK_LAST_SYNC: sc.datetime_value(facts.last_sync),
        sc.WEEK_SYNC_RESULT: sc.rich_text(facts.sync_result),
    }
    if facts.phase:
        properties[sc.WEEK_PHASE] = sc.select(sc.notion_phase(facts.phase))
    if facts.replan_state is not None:
        properties[sc.WEEK_REPLAN] = sc.select(facts.replan_state)
    return properties


def find_week_page(client: NotionClient, data_source_id: str, plan_id: str) -> Optional[str]:
    """The week row whose title starts with the plan id, or None."""
    response = client.query(
        data_source_id,
        filter_={"property": sc.WEEK_TITLE, "title": {"starts_with": plan_id}},
        page_size=1,
    )
    results = response.get("results") or []
    return results[0]["id"] if results else None


def read_flags(client: NotionClient, data_source_id: str, plan_id: str) -> WeekFlags:
    """The owner's controls for one week. Used by the replan approval and the poll."""
    response = client.query(
        data_source_id,
        filter_={"property": sc.WEEK_TITLE, "title": {"starts_with": plan_id}},
        page_size=1,
    )
    results = response.get("results") or []
    if not results:
        return WeekFlags()
    page = results[0]
    props = page.get("properties", {})
    return WeekFlags(
        page_id=page["id"],
        sync_requested=sc.read_checkbox(props.get(sc.WEEK_SYNC_REQUESTED)),
        approve_replan=sc.read_checkbox(props.get(sc.WEEK_APPROVE_REPLAN)),
        replan_state=sc.read_select(props.get(sc.WEEK_REPLAN)) or sc.REPLAN_NONE,
    )


def requested_syncs(client: NotionClient, data_source_id: str,
                    plan_ids: list[str]) -> list[WeekFlags]:
    """The week rows among `plan_ids` with `Sync requested` ticked. One query: the only Notion
    call the 15-minute poll makes when nothing is ticked.

    Limited to the given weeks, so a tick left on an old row can't trigger syncs forever.
    """
    response = client.query(
        data_source_id,
        filter_={"and": [
            {"property": sc.WEEK_SYNC_REQUESTED, "checkbox": {"equals": True}},
            {"or": [{"property": sc.WEEK_TITLE, "title": {"starts_with": plan_id}}
                    for plan_id in plan_ids]},
        ]},
        page_size=len(plan_ids) or 1,
    )
    out = []
    for page in response.get("results") or []:
        props = page.get("properties", {})
        out.append(WeekFlags(
            page_id=page["id"],
            sync_requested=True,
            approve_replan=sc.read_checkbox(props.get(sc.WEEK_APPROVE_REPLAN)),
            replan_state=sc.read_select(props.get(sc.WEEK_REPLAN)) or sc.REPLAN_NONE,
        ))
    return out


def upsert_week(
    client: NotionClient, data_source_id: str, facts: WeekFacts,
    page_id: Optional[str] = None,
) -> str:
    """Create or patch the week row; returns its page id."""
    properties = week_properties(facts)
    page_id = page_id or find_week_page(client, data_source_id, facts.plan_id)
    if page_id:
        try:
            client.update_page(page_id, properties)
        except NotionError as e:
            if not is_page_gone(e):
                raise
            # Stored id points at a trashed or deleted row; make a new one.
            log.info("Notion week page %s is gone; recreating the row", page_id)
            page_id = None
    if not page_id:
        page_id = client.create_page(data_source_id, properties)["id"]
    log.info("Notion week %s upserted", facts.plan_id)
    return page_id


def set_replan_state(client: NotionClient, page_id: str, state: str,
                     clear_approval: bool = False) -> None:
    """Move the week's Replan select, optionally unticking Approve replan."""
    properties = {sc.WEEK_REPLAN: sc.select(state)}
    if clear_approval:
        properties[sc.WEEK_APPROVE_REPLAN] = sc.checkbox(False)
    client.update_page(page_id, properties)


def clear_sync_request(client: NotionClient, page_id: str, last_sync,
                       result: str) -> None:
    """Untick `Sync requested` and record what happened. `last_sync` is an aware datetime.

    The poll calls this before the sync runs (result "running…") and again with the outcome.
    Cleared even when the run fails, so a failing sync can't re-trigger every 15 minutes; the
    reason goes into `Sync result`.
    """
    client.update_page(page_id, {
        sc.WEEK_SYNC_REQUESTED: sc.checkbox(False),
        sc.WEEK_LAST_SYNC: sc.datetime_value(last_sync),
        sc.WEEK_SYNC_RESULT: sc.rich_text(result),
    })


def restore_sync_request(client: NotionClient, page_id: str, result: str) -> None:
    """Tick `Sync requested` again: the poll cleared it but another sync got the lock first."""
    client.update_page(page_id, {
        sc.WEEK_SYNC_REQUESTED: sc.checkbox(True),
        sc.WEEK_SYNC_RESULT: sc.rich_text(result),
    })
