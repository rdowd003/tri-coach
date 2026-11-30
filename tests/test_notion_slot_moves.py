"""Regressions from the 2026-W49 crash: UniqueViolation on idx_planned_sessions_notion_page.

The incident in one line: a session moved from `wed pm` to `wed am` created a second row sharing
its `session_key` and `short_id`, nothing carried the Notion page, nothing retired the vacated
row, and the push then found the old row's page by that shared `short_id` and tried to claim it
for the new row.

Four bugs sat behind it, each with its own section below.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest
import yaml
from sqlalchemy import text

from tri.commands.plan_week import retire_stale_sessions
from tri.notion import proposals as pr
from tri.notion import schema as sc
from tri.notion import sessions as ns
from tri.planner import plan_store
from tri.planner.plan_store import StoredSession
from tri.planner.scheduler import PlannedSession, WeekPlan

PROJECT_ROOT = Path(__file__).parent.parent
MONDAY = date(2099, 1, 5)
PLAN_ID = "2099-W02"
WED = MONDAY + timedelta(days=2)
SAT = MONDAY + timedelta(days=5)


@pytest.fixture(scope="module")
def library():
    from tri.library.loader import load_library

    return dict(load_library(PROJECT_ROOT / "library"))


@pytest.fixture(scope="module")
def athlete_config():
    with open(PROJECT_ROOT / "config" / "athlete.yaml") as f:
        return yaml.safe_load(f)


def _stored(**kw) -> StoredSession:
    base = dict(
        id=1, plan_id=PLAN_ID, day_date=WED, day="wednesday", time_of_day="pm", sport="swim",
        workout_id="swim_short_recovery_1000", session_key=f"{PLAN_ID.lower()}-wednesday-swim",
        short_id="v3xkayr", status="planned", notion_page_id="page_wed_swim",
    )
    base.update(kw)
    return StoredSession(**base)


def _planned(day="wednesday", day_date=WED, slot="am", sport="swim",
             workout=None) -> PlannedSession:
    return PlannedSession(day=day, day_date=day_date, time_of_day=slot, sport=sport,
                          workout=workout)


# === (a) a slot change is a relocation, not an invisible edit ===

def test_slot_change_is_reported_as_a_move(library):
    """wed pm -> wed am used to be invisible: same (day, sport) key, same workout."""
    workout = library["swim_short_recovery_1000"]
    old = [_stored(time_of_day="pm")]
    new = [_planned(slot="am", workout=workout)]

    diff = pr.diff_slots(old, new, MONDAY)

    assert len(diff["moved"]) == 1
    moved_from, moved_to = diff["moved"][0]
    assert (moved_from.time_of_day, moved_to.time_of_day) == ("pm", "am")
    assert diff["dropped"] == [] and diff["added"] == []


def test_slot_only_move_is_worded_without_a_date(library):
    """'Move to Wed 01/07' would read as no change when the day hasn't changed."""
    assert pr.slot_label(_planned(slot="am")) == "Wed am"
    assert pr.slot_label(_planned(slot="pm")) == "Wed pm"


def test_the_vacated_slot_is_retired(db, library):
    """Keyed on session_key alone, the old row survived holding the page."""
    swim = library["swim_short_recovery_1000"]
    plan_store.save_plan(WeekPlan(week_of=MONDAY, targets=None, sessions=[
        _planned(slot="pm", workout=swim)]), session=db)
    rows = plan_store.load_plan(PLAN_ID, session=db)
    plan_store.update_notion_sync({rows[0].id: "page_wed_swim"}, session=db)

    # The new plan has the same session on the morning slot.
    new_plan = WeekPlan(week_of=MONDAY, targets=None, sessions=[_planned(slot="am", workout=swim)])
    plan_store.save_plan(new_plan, session=db)
    retired = retire_stale_sessions(PLAN_ID, new_plan, today=MONDAY, session=db)

    assert retired == 1
    by_slot = {r.time_of_day: r for r in plan_store.load_plan(PLAN_ID, session=db)}
    assert by_slot["pm"].status == "moved"
    assert by_slot["am"].status == "planned"


def test_claiming_a_page_releases_it_from_any_other_row(db, library):
    """The belt-and-braces fix: a stale link converges instead of raising UniqueViolation."""
    swim = library["swim_short_recovery_1000"]
    plan_store.save_plan(WeekPlan(week_of=MONDAY, targets=None, sessions=[
        _planned(slot="pm", workout=swim), _planned(slot="am", workout=swim)]), session=db)
    rows = {r.time_of_day: r for r in plan_store.load_plan(PLAN_ID, session=db)}
    plan_store.update_notion_sync({rows["pm"].id: "page_wed_swim"}, session=db)

    # The same page is now claimed for the other row — the exact situation that crashed.
    plan_store.update_notion_sync({rows["am"].id: "page_wed_swim"}, session=db)

    after = {r.time_of_day: r for r in plan_store.load_plan(PLAN_ID, session=db)}
    assert after["am"].notion_page_id == "page_wed_swim"
    assert after["pm"].notion_page_id is None
    holders = db.execute(text("""
        SELECT count(*) FROM planning.planned_sessions
        WHERE plan_id = :pid AND notion_page_id = 'page_wed_swim'
    """), {"pid": PLAN_ID}).scalar_one()
    assert holders == 1


# === (f) a superseded row never claims a page ===

def test_a_moved_row_without_a_page_is_skipped(library, athlete_config):
    """Looking it up by short_id would find its live sibling's page and steal it."""
    calls = []

    def transport(method, url, body, headers):
        calls.append((method, url))
        return 200, {"results": [{"id": "page_wed_swim"}], "has_more": False}

    from tri.notion.client import NotionClient

    client = NotionClient(token="ntn_test", transport=transport, min_interval=0)
    result = ns.upsert_sessions(
        client, "ds", [_stored(status="moved", notion_page_id=None)],
        library, athlete_config,
    )

    assert result.skipped == 1
    assert result.total == 0
    assert calls == [], "no lookup, no write"


def test_a_moved_row_with_a_page_is_still_marked_moved(library, athlete_config):
    """History the owner can see: the row stays, showing Moved."""
    writes = []

    def transport(method, url, body, headers):
        writes.append((method, url, body))
        return 200, {"id": "page_wed_swim"}

    from tri.notion.client import NotionClient

    client = NotionClient(token="ntn_test", transport=transport, min_interval=0)
    result = ns.upsert_sessions(
        client, "ds", [_stored(status="moved")], library, athlete_config,
    )

    assert result.patched == 1
    props = writes[0][2]["properties"]
    assert props[sc.SESSION_STATUS] == {"select": {"name": sc.STATUS_MOVED}}


# === (e) superseded rows are not part of the plan being compared ===

def test_a_moved_row_is_not_treated_as_a_live_slot(library):
    """The root cause: an already-moved sat run made a session pinned to Saturday look like a
    workout swap on a live slot, so no relocation was detected and no page was carried."""
    run_30 = library["run_easy_z2_30"]
    old = [
        _stored(id=1, day="wednesday", day_date=WED, time_of_day="am", sport="run",
                workout_id="run_easy_z2_30", session_key=f"{PLAN_ID.lower()}-wednesday-run",
                short_id="xqbekfy", notion_page_id="page_wed_run"),
        _stored(id=2, day="saturday", day_date=SAT, time_of_day="am", sport="run",
                workout_id="run_short_recovery_25", session_key=f"{PLAN_ID.lower()}-saturday-run",
                short_id="765842u", status="moved", notion_page_id="page_sat_run"),
    ]
    new = [_planned(day="saturday", day_date=SAT, slot="am", sport="run", workout=run_30)]

    diff = pr.diff_slots(old, new, MONDAY)

    # The run relocated Wednesday -> Saturday; the superseded row is not in the comparison.
    assert len(diff["moved"]) == 1
    moved_from, moved_to = diff["moved"][0]
    assert moved_from.id == 1 and moved_to.day == "saturday"
    assert diff["swapped"] == [], "the superseded row must not look like a swap"


def test_a_swap_is_still_a_swap(library):
    old = [_stored()]
    new = [_planned(slot="pm", workout=library["swim_recovery_1500"])]
    diff = pr.diff_slots(old, new, MONDAY)
    assert len(diff["swapped"]) == 1
    assert diff["moved"] == []


def test_past_days_and_rest_are_excluded(library):
    old = [_stored(day="monday", day_date=MONDAY, time_of_day="am")]
    diff = pr.diff_slots(old, [], MONDAY + timedelta(days=1))
    assert diff["dropped"] == [], "a past session is not dropped by a replan"


# === (b) a slot the new plan contains comes back as planned ===

def test_a_retired_slot_is_revived(db, library):
    swim = library["swim_short_recovery_1000"]
    plan_store.save_plan(WeekPlan(week_of=MONDAY, targets=None, sessions=[
        _planned(slot="am", workout=swim)]), session=db)
    row = plan_store.load_plan(PLAN_ID, session=db)[0]
    plan_store.mark_moved([row.id], session=db)

    revived = plan_store.revive_planned(PLAN_ID, [(WED, "am", "swim")], session=db)

    assert revived == 1
    assert plan_store.load_plan(PLAN_ID, session=db)[0].status == "planned"


def test_a_slot_the_plan_does_not_contain_stays_moved(db, library):
    swim = library["swim_short_recovery_1000"]
    plan_store.save_plan(WeekPlan(week_of=MONDAY, targets=None, sessions=[
        _planned(slot="am", workout=swim)]), session=db)
    row = plan_store.load_plan(PLAN_ID, session=db)[0]
    plan_store.mark_moved([row.id], session=db)

    # The new plan puts the swim somewhere else entirely.
    assert plan_store.revive_planned(PLAN_ID, [(SAT, "pm", "swim")], session=db) == 0
    assert plan_store.load_plan(PLAN_ID, session=db)[0].status == "moved"


def test_a_completed_session_is_never_revived(db, library):
    """The guard that keeps history honest: a matched activity means it happened."""
    swim = library["swim_short_recovery_1000"]
    plan_store.save_plan(WeekPlan(week_of=MONDAY, targets=None, sessions=[
        _planned(slot="am", workout=swim)]), session=db)
    row = plan_store.load_plan(PLAN_ID, session=db)[0]
    db.execute(text("""
        UPDATE planning.planned_sessions
        SET status = 'moved', actual_activity_id = '12345' WHERE id = :id
    """), {"id": row.id})

    assert plan_store.revive_planned(PLAN_ID, [(WED, "am", "swim")], session=db) == 0
    assert plan_store.load_plan(PLAN_ID, session=db)[0].status == "moved"


# === (c) a move request moves one session ===

def test_a_move_request_locks_every_other_session(db, library, athlete_config):
    """`build_week` re-selected the week, and selector._score has a random tiebreak, so unrelated
    sessions changed workout for no reason. Everything but the moved session is now pinned."""
    bike = library["bike_z2_45_short"]
    run = library["run_easy_z2_30"]
    swim = library["swim_short_recovery_1000"]
    long_swim = library["swim_recovery_1500"]

    plan_store.save_plan(WeekPlan(week_of=MONDAY, targets=None, sessions=[
        _planned(day="monday", day_date=MONDAY, slot="pm", sport="bike", workout=bike),
        _planned(day="wednesday", day_date=WED, slot="am", sport="run", workout=run),
        _planned(day="wednesday", day_date=WED, slot="pm", sport="swim", workout=swim),
        _planned(day="saturday", day_date=SAT, slot="am", sport="swim", workout=long_swim),
    ]), session=db)
    stored = plan_store.load_plan(PLAN_ID, session=db)
    run_row = next(r for r in stored if r.sport == "run")

    proposal = pr.build(
        plan_id=PLAN_ID, monday=MONDAY, as_of=MONDAY, stored=stored,
        moves=[(run_row, SAT)], library=library, athlete_config=athlete_config,
        recent_volume={"swim_m_per_week": 6000.0, "bike_min_per_week": 180.0,
                       "run_mi_per_week": 15.0},
    )

    arrangement = {(s["day"], s["time_of_day"], s["sport"]): s["workout_id"]
                   for s in proposal.sessions}
    # Every session that wasn't moved keeps its day, slot and workout.
    assert arrangement[("monday", "pm", "bike")] == "bike_z2_45_short"
    assert arrangement[("wednesday", "pm", "swim")] == "swim_short_recovery_1000"
    assert arrangement[("saturday", "am", "swim")] == "swim_recovery_1500"
    assert "swapped" not in proposal.summary, proposal.summary


def test_a_move_request_records_a_carry_for_the_moved_session(db, library, athlete_config):
    """Without a carry the Notion page stays on the vacated row — the 2026-W49 symptom."""
    run = library["run_easy_z2_30"]
    swim = library["swim_short_recovery_1000"]
    plan_store.save_plan(WeekPlan(week_of=MONDAY, targets=None, sessions=[
        _planned(day="wednesday", day_date=WED, slot="am", sport="run", workout=run),
        _planned(day="wednesday", day_date=WED, slot="pm", sport="swim", workout=swim),
    ]), session=db)
    stored = plan_store.load_plan(PLAN_ID, session=db)
    run_row = next(r for r in stored if r.sport == "run")
    plan_store.update_notion_sync({run_row.id: "page_wed_run"}, session=db)
    stored = plan_store.load_plan(PLAN_ID, session=db)
    run_row = next(r for r in stored if r.sport == "run")

    proposal = pr.build(
        plan_id=PLAN_ID, monday=MONDAY, as_of=MONDAY, stored=stored,
        moves=[(run_row, SAT)], library=library, athlete_config=athlete_config,
        recent_volume={"swim_m_per_week": 6000.0, "bike_min_per_week": 180.0,
                       "run_mi_per_week": 15.0},
    )

    assert proposal.carries, "a move with no carry strands the page"
    carry = proposal.carries[0]
    assert carry["from_session_key"] == run_row.session_key
    assert carry["to_day"] == "saturday"
    assert "page_wed_run" in proposal.texts
    assert proposal.texts["page_wed_run"].startswith("Move to Sat")


def test_the_summary_counts_every_kind_of_change(library):
    """The proposal said "1 moved" while three things happened."""
    run_30 = library["run_easy_z2_30"]
    swim_1000 = library["swim_short_recovery_1000"]
    old = [
        _stored(id=1, time_of_day="pm", workout_id="swim_short_recovery_1000"),
        _stored(id=2, day="saturday", day_date=SAT, time_of_day="am", sport="run",
                workout_id="run_easy_z2_30", session_key=f"{PLAN_ID.lower()}-saturday-run",
                short_id="765842u", notion_page_id="page_sat_run"),
    ]
    new = [
        _planned(slot="am", workout=swim_1000),                      # slot move
        _planned(day="sunday", day_date=MONDAY + timedelta(days=6), slot="am", sport="bike",
                 workout=library["bike_z2_60"]),                      # addition
    ]
    diff = pr.diff_slots(old, new, MONDAY)

    assert len(diff["moved"]) == 1        # the swim changed slot
    assert len(diff["dropped"]) == 1      # the saturday run is gone
    assert len(diff["added"]) == 1        # the sunday bike is new


# === superseded pages are archived ===

class WeekPages:
    """Transport answering a week query, recording what gets trashed."""

    def __init__(self, pages):
        self.pages = pages
        self.queries = []
        self.trashed = []
        self.other_writes = []

    def __call__(self, method, url, body, headers):
        if url.endswith("/query"):
            self.queries.append(body)
            return 200, {"results": self.pages, "has_more": False}
        page_id = url.rsplit("/", 1)[-1]
        if body.get("in_trash"):
            self.trashed.append(page_id)
        else:
            self.other_writes.append((page_id, body))
        return 200, {"id": page_id}


def _notion_page(page_id, short_id="v3xkayr", status=sc.STATUS_MOVED):
    return {"id": page_id, "properties": {
        sc.SESSION_ID: {"rich_text": [{"plain_text": short_id}]},
        sc.SESSION_STATUS: {"select": {"name": status}},
    }}


def _client(transport):
    from tri.notion.client import NotionClient

    return NotionClient(token="ntn_test", transport=transport, min_interval=0)


def test_an_unreferenced_moved_page_is_trashed():
    transport = WeekPages([_notion_page("page_orphan")])
    trashed = ns.archive_superseded(_client(transport), "ds", PLAN_ID, [])

    assert trashed == ["page_orphan"]
    assert transport.trashed == ["page_orphan"]


def test_a_referenced_moved_page_is_kept():
    """A superseded row that still owns its page stays visible as history."""
    transport = WeekPages([_notion_page("page_kept")])
    rows = [_stored(status="moved", notion_page_id="page_kept")]

    assert ns.archive_superseded(_client(transport), "ds", PLAN_ID, rows) == []
    assert transport.trashed == []


def test_the_query_asks_for_this_week():
    transport = WeekPages([])
    ns.archive_superseded(_client(transport), "ds", PLAN_ID, [])
    assert transport.queries[0]["filter"] == {
        "property": sc.SESSION_WEEK, "rich_text": {"equals": PLAN_ID}
    }


def test_a_page_shadowing_a_live_session_id_is_trashed():
    """The 2026-W49 crossing: two pages carried one Session ID, and the push adopted the stale
    one. A shadow goes even when its Status still reads Planned."""
    transport = WeekPages([
        _notion_page("page_live", short_id="xqbekfy", status=sc.STATUS_PLANNED),
        _notion_page("page_shadow", short_id="xqbekfy", status=sc.STATUS_PLANNED),
    ])
    rows = [_stored(short_id="xqbekfy", notion_page_id="page_live")]

    trashed = ns.archive_superseded(_client(transport), "ds", PLAN_ID, rows)

    assert trashed == ["page_shadow"]
    assert "page_live" not in transport.trashed


def test_an_unreferenced_planned_page_shadowing_nothing_is_left_alone():
    """It may be the owner's own page; guessing about it is the wrong kind of tidy."""
    transport = WeekPages([
        _notion_page("page_live", short_id="xqbekfy", status=sc.STATUS_PLANNED),
        _notion_page("page_mine", short_id="zzzzzzz", status=sc.STATUS_PLANNED),
    ])
    rows = [_stored(short_id="xqbekfy", notion_page_id="page_live")]

    assert ns.archive_superseded(_client(transport), "ds", PLAN_ID, rows) == []


def test_nothing_else_is_written():
    transport = WeekPages([_notion_page("page_orphan")])
    ns.archive_superseded(_client(transport), "ds", PLAN_ID, [])
    assert transport.other_writes == [], "archiving must not touch properties"


def test_a_gone_page_is_not_an_error():
    class AlreadyGone(WeekPages):
        def __call__(self, method, url, body, headers):
            if url.endswith("/query"):
                return 200, {"results": self.pages, "has_more": False}
            return 404, {"code": "object_not_found", "message": "Could not find page"}

    transport = AlreadyGone([_notion_page("page_vanished")])
    assert ns.archive_superseded(_client(transport), "ds", PLAN_ID, []) == []


def test_a_second_run_finds_nothing():
    """Trashed pages drop out of the query, so this is idempotent."""
    transport = WeekPages([_notion_page("page_orphan")])
    client = _client(transport)
    ns.archive_superseded(client, "ds", PLAN_ID, [])

    transport.pages = []
    assert ns.archive_superseded(client, "ds", PLAN_ID, []) == []
    assert transport.trashed == ["page_orphan"]


# === a live row never adopts a page another row holds ===

def test_a_row_without_a_page_skips_pages_other_rows_own():
    """find_page_by_session_id returned the first match, which crossed the two run pages."""
    queried = []

    def transport(method, url, body, headers):
        if url.endswith("/query"):
            queried.append(body)
            return 200, {"results": [{"id": "page_taken"}, {"id": "page_free"}],
                         "has_more": False}
        return 200, {"id": "page_free"}

    found = ns.find_page_by_session_id(_client(transport), "ds", "v3xkayr",
                                       exclude={"page_taken"})
    assert found == "page_free"


def test_no_page_is_adopted_when_every_match_is_taken():
    def transport(method, url, body, headers):
        if url.endswith("/query"):
            return 200, {"results": [{"id": "page_taken"}], "has_more": False}
        return 200, {"id": "page_new"}

    assert ns.find_page_by_session_id(_client(transport), "ds", "v3xkayr",
                                      exclude={"page_taken"}) is None


def test_the_push_excludes_pages_its_own_rows_hold(library, athlete_config):
    """A live row with no page must not take the page the moved row still holds."""
    creates = []

    def transport(method, url, body, headers):
        if url.endswith("/query"):
            return 200, {"results": [{"id": "page_held"}], "has_more": False}
        if method == "POST" and url.endswith("/pages"):
            creates.append(body)
            return 200, {"id": "page_fresh"}
        return 200, {"id": "page_held"}

    sessions = [
        _stored(id=1, time_of_day="pm", status="moved", notion_page_id="page_held"),
        _stored(id=2, time_of_day="am", notion_page_id=None),
    ]
    result = ns.upsert_sessions(_client(transport), "ds", sessions, library, athlete_config)

    assert result.page_ids[2] == "page_fresh", "a new page, not the one the moved row holds"
    assert result.page_ids.get(1) == "page_held"
    assert len(creates) == 1
