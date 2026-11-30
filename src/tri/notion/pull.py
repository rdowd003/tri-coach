"""Read the owner's edits out of the Notion Sessions database.

Notion owns five properties: Date, Status, RPE, Feel and Notes. Everything else is the plan's and
is overwritten on every push. The problem this module solves is telling an owner edit from sync's
own echo, and it does it with the `notion_pushed` snapshot written by the push:

* **Date and Status** are written by sync, so an edit is "the pulled value differs from the
  snapshot". Without the snapshot, every push would read back as a change.
* **RPE, Feel and Notes** are never written by sync, so any value there is the owner's by
  definition. They're compared against `planning.session_feedback` instead, so a value already
  stored isn't reported as new on every run.

Status edits are applied immediately. Date edits are only *reported*: moving a session rearranges
the week, which needs the replan proposal and the owner's approval (part 4). The pull does
acknowledge the new date in the snapshot, which stops it being re-detected forever and tells the
push that a move is pending — see `plan_store.acknowledge_notion_date`.

A row sync never pushed has no snapshot and is ignored: it isn't a slot in the plan.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from datetime import date
from typing import Optional

from tri.logging_setup import get_logger
from tri.notion import schema as sc
from tri.notion.client import NotionClient
from tri.planner.plan_store import StoredSession

log = get_logger(__name__)


@dataclass(frozen=True)
class SessionEdit:
    """One session's owner edits, as pulled."""

    session_id: int
    page_id: str
    short_id: Optional[str] = None
    label: str = ""

    new_date: Optional[date] = None          # owner moved it — reported, not applied
    new_status: Optional[str] = None         # planned | completed | skipped | moved
    new_varied: bool = False
    rpe: Optional[float] = None
    feel: Optional[str] = None               # Garmin bucket: bad|flat|ok|good|great
    notes: Optional[str] = None
    feedback_changed: bool = False

    @property
    def has_status_change(self) -> bool:
        return self.new_status is not None

    @property
    def has_move(self) -> bool:
        return self.new_date is not None

    @property
    def is_empty(self) -> bool:
        return not (self.has_status_change or self.has_move or self.feedback_changed)


@dataclass
class PullResult:
    statuses_applied: int = 0
    feedback_saved: int = 0
    moves_requested: int = 0
    edits: list = None
    ignored_pages: int = 0
    refused: list = None          # owner edits the pull declined, with the reason

    def __post_init__(self):
        if self.edits is None:
            self.edits = []
        if self.refused is None:
            self.refused = []

    @property
    def total(self) -> int:
        return (self.statuses_applied + self.feedback_saved + self.moves_requested
                + len(self.refused))

    def detail(self) -> str:
        if not self.total:
            return "no edits"
        bits = []
        if self.refused:
            bits.append(f"{len(self.refused)} refused ({self.refused[0]})")
        if self.statuses_applied:
            bits.append(f"{self.statuses_applied} status")
        if self.feedback_saved:
            bits.append(f"{self.feedback_saved} feedback")
        if self.moves_requested:
            bits.append(f"{self.moves_requested} move request(s)")
        return ", ".join(bits)


def week_filter(plan_ids: list[str]) -> dict:
    """Notion filter matching the Week property against the plan ids being synced."""
    clauses = [{"property": sc.SESSION_WEEK, "rich_text": {"equals": pid}} for pid in plan_ids]
    return clauses[0] if len(clauses) == 1 else {"or": clauses}


def _feedback_differs(pulled: dict, stored: Optional[dict]) -> bool:
    stored = stored or {}
    for key in ("rpe", "feel", "notes"):
        new, old = pulled.get(key), stored.get(key)
        # Treat empty text and absent as the same thing.
        if (new or None) != (old or None):
            return True
    return False


def read_edits(
    pages: list[dict],
    stored_sessions: list[StoredSession],
    existing_feedback: Optional[dict] = None,
) -> tuple[list[SessionEdit], int]:
    """Compare Notion pages against the plan and the snapshots. Pure — no I/O.

    Returns (edits, ignored_page_count).
    """
    by_page = {s.notion_page_id: s for s in stored_sessions if s.notion_page_id}
    by_short_id = {s.short_id: s for s in stored_sessions if s.short_id}
    existing_feedback = existing_feedback or {}

    edits: list[SessionEdit] = []
    ignored = 0

    for page in pages:
        props = page.get("properties", {})
        stored = by_page.get(page.get("id"))
        if stored is None:
            # Fall back to the session code, so a page we lost the link to still matches.
            stored = by_short_id.get(sc.read_rich_text(props.get(sc.SESSION_ID)))
        if stored is None or stored.id is None:
            ignored += 1
            continue

        snapshot = stored.notion_pushed or {}

        # --- Date and Status: ours to write, so compare against what we wrote ---
        new_date = None
        pulled_date = sc.read_date(props.get(sc.SESSION_DATE))
        snapshot_date = snapshot.get(sc.SESSION_DATE)
        if pulled_date and snapshot_date and pulled_date.isoformat() != snapshot_date:
            new_date = pulled_date

        new_status = None
        new_varied = False
        pulled_status = sc.read_select(props.get(sc.SESSION_STATUS))
        snapshot_status = snapshot.get(sc.SESSION_STATUS)
        if pulled_status and snapshot_status and pulled_status != snapshot_status:
            new_status, new_varied = sc.status_from_notion(pulled_status)

        # --- RPE, Feel, Notes: never written by sync, so compare against the database ---
        pulled_feedback = {
            "rpe": sc.read_number(props.get(sc.SESSION_RPE)),
            "feel": sc.feel_from_notion(sc.read_select(props.get(sc.SESSION_FEEL))),
            "notes": sc.read_rich_text(props.get(sc.SESSION_NOTES)) or None,
        }
        has_any = any(v is not None for v in pulled_feedback.values())
        feedback_changed = has_any and _feedback_differs(
            pulled_feedback, existing_feedback.get(stored.id)
        )

        edit = SessionEdit(
            session_id=stored.id,
            page_id=page.get("id", ""),
            short_id=stored.short_id,
            label=f"{stored.day} {stored.sport}",
            new_date=new_date,
            new_status=new_status,
            new_varied=new_varied,
            rpe=pulled_feedback["rpe"],
            feel=pulled_feedback["feel"],
            notes=pulled_feedback["notes"],
            feedback_changed=feedback_changed,
        )
        if not edit.is_empty:
            edits.append(edit)

    return edits, ignored


def fetch_pages(client: NotionClient, data_source_id: str, plan_ids: list[str]) -> list[dict]:
    """Every Sessions row belonging to the given plan weeks.

    Filtered by Week rather than `last_edited_time`: the window is 10–14 rows a week, comparing
    them is free, and a timestamp filter can miss an edit if the clocks disagree.
    """
    if not plan_ids:
        return []
    return list(client.iter_query(data_source_id, filter_=week_filter(plan_ids)))


def apply_edits(edits: list[SessionEdit], stored_sessions: list[StoredSession],
                session=None, today: Optional[date] = None) -> PullResult:
    """Write the edits to Postgres. Status lands now; a move is only recorded.

    One transition is refused: a **past** session set back to `Planned`. Reconcile runs after
    this and governs past days from activity evidence, so it would mark the row skipped again on
    the same run — the owner's edit would appear to be ignored. Refusing it says so instead, and
    the intent is expressible either way: `Done` if the session happened, `Skipped` if it didn't.
    """
    from tri.planner import plan_store

    result = PullResult(edits=list(edits))
    snapshots = {s.id: (s.notion_pushed or {}) for s in stored_sessions}
    dates = {s.id: s.day_date for s in stored_sessions}
    today = today or date.today()

    for edit in edits:
        if (edit.new_status == "planned"
                and dates.get(edit.session_id) is not None
                and dates[edit.session_id] < today):
            result.refused.append(
                f"{edit.label}: a past session can't return to Planned — "
                f"set Done if you did it, Skipped if you didn't"
            )
            log.info("Notion: refused Planned on past session %s", edit.label)
            edit = dataclasses.replace(edit, new_status=None, new_varied=False)
            if edit.is_empty:
                continue

        if edit.has_status_change:
            plan_store.update_status_from_owner(
                edit.session_id, edit.new_status, edit.new_varied, session=session
            )
            result.statuses_applied += 1
            log.info("Notion: %s set to %s", edit.label, edit.new_status)

        if edit.feedback_changed:
            plan_store.upsert_session_feedback(
                edit.session_id, rpe=edit.rpe, feel=edit.feel, notes=edit.notes,
                session=session,
            )
            result.feedback_saved += 1

        if edit.has_move:
            # Acknowledged, not applied: the replan needs approval (part 4). Acknowledging stops
            # the edit repeating every sync and marks the move pending for the push.
            plan_store.acknowledge_notion_date(
                edit.session_id, snapshots.get(edit.session_id, {}), edit.new_date,
                session=session,
            )
            result.moves_requested += 1
            log.info("Notion: %s move requested to %s", edit.label, edit.new_date)

    return result


def has_pending_move(stored: StoredSession) -> bool:
    """True when the owner's Date in Notion differs from the plan's, awaiting a replan.

    Derived from the snapshot rather than a column: after `acknowledge_notion_date` the snapshot
    holds the owner's date while `day_date` still holds the plan's. The push consults this and
    leaves Date alone, so it can't revert the move before the proposal is approved.
    """
    snapshot = stored.notion_pushed or {}
    pushed_date = snapshot.get(sc.SESSION_DATE)
    if not pushed_date or stored.day_date is None:
        return False
    return pushed_date != stored.day_date.isoformat()
