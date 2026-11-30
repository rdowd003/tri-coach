"""Reading the owner's Notion edits into Postgres.

The point of these tests is the distinction the whole pull rests on: an owner edit versus sync's
own echo. `notion_pushed` is what makes that decidable, so most of this file is about what
happens when the snapshot agrees, disagrees, or is missing.

Notion calls go through a fake transport; the DB-backed tests use the `db` fixture's transaction.
"""

from __future__ import annotations

import dataclasses
from datetime import date, timedelta

import pytest
from sqlalchemy import text

from tri.notion import pull as np
from tri.notion import schema as sc
from tri.notion import sessions as ns
from tri.notion.client import NotionClient
from tri.planner import plan_store
from tri.planner.plan_store import StoredSession

SESSIONS_DS = "42655d2c-f242-81df-a6a8-000b2f4c53a5"
PLAN_ID = "2026-W49"
WED = date(2026, 12, 2)
SAT = date(2026, 12, 5)


def _stored(**kw) -> StoredSession:
    """A session as the push left it: page linked, snapshot recorded."""
    base = dict(
        id=1, plan_id=PLAN_ID, day_date=WED, day="wednesday", time_of_day="am",
        sport="run", workout_id="run_easy_z2_30", short_id="xqbekfy", target_tss=25.0,
        notion_page_id="page_run",
        notion_pushed={
            sc.SESSION_DATE: WED.isoformat(),
            sc.SESSION_STATUS: sc.STATUS_PLANNED,
            sc.SESSION_RPE: None, sc.SESSION_FEEL: None, sc.SESSION_NOTES: None,
        },
    )
    base.update(kw)
    return StoredSession(**base)


def _page(page_id="page_run", date_=WED, status="Planned", rpe=None, feel=None, notes=None,
          short_id="xqbekfy") -> dict:
    """A Notion page as the API returns it (plain_text, not text.content)."""
    def rt(value):
        return {"rich_text": [{"plain_text": value}] if value else []}

    return {
        "id": page_id,
        "properties": {
            sc.SESSION_DATE: {"date": {"start": date_.isoformat()} if date_ else None},
            sc.SESSION_STATUS: {"select": {"name": status} if status else None},
            sc.SESSION_RPE: {"number": rpe},
            sc.SESSION_FEEL: {"select": {"name": feel} if feel else None},
            sc.SESSION_NOTES: rt(notes),
            sc.SESSION_ID: rt(short_id),
        },
    }


# === nothing changed ===

def test_an_untouched_row_is_not_an_edit():
    """The push wrote Date and Status; reading them back must not look like a change."""
    edits, ignored = np.read_edits([_page()], [_stored()])
    assert edits == []
    assert ignored == 0


def test_a_row_we_never_pushed_is_ignored():
    """Not a slot in the plan — no snapshot, no page link, no match by session code."""
    edits, ignored = np.read_edits(
        [_page(page_id="page_stranger", short_id="zzzzzzz")], [_stored()]
    )
    assert edits == []
    assert ignored == 1


def test_a_row_with_no_snapshot_yields_no_date_or_status_edit():
    """Without a snapshot we can't tell an edit from our own write, so we don't guess."""
    stored = _stored(notion_pushed=None)
    edits, _ = np.read_edits([_page(status="Skipped", date_=SAT)], [stored])
    assert edits == []


# === status ===

@pytest.mark.parametrize("option,expected,varied", [
    ("Done", "completed", False),
    ("Done (varied)", "completed", True),
    ("Skipped", "skipped", False),
    ("Moved", "moved", False),
])
def test_status_edits_are_detected(option, expected, varied):
    edits, _ = np.read_edits([_page(status=option)], [_stored()])
    assert len(edits) == 1
    assert edits[0].new_status == expected
    assert edits[0].new_varied is varied
    assert edits[0].has_status_change


def test_status_matching_the_snapshot_is_not_an_edit():
    stored = _stored(notion_pushed={**_stored().notion_pushed,
                                    sc.SESSION_STATUS: sc.STATUS_DONE})
    edits, _ = np.read_edits([_page(status="Done")], [stored])
    assert edits == []


# === date ===

def test_a_moved_date_is_detected():
    edits, _ = np.read_edits([_page(date_=SAT)], [_stored()])
    assert len(edits) == 1
    assert edits[0].new_date == SAT
    assert edits[0].has_move


def test_a_cleared_date_is_not_treated_as_a_move():
    """An empty Date is a mistake, not an instruction to move the session to nowhere."""
    edits, _ = np.read_edits([_page(date_=None)], [_stored()])
    assert edits == []


# === feedback ===

def test_feedback_is_an_edit_whenever_it_is_present():
    """RPE, Feel and Notes are never pushed, so any value is the owner's."""
    edits, _ = np.read_edits([_page(rpe=6, feel="Strong", notes="legs heavy")], [_stored()])
    assert len(edits) == 1
    edit = edits[0]
    assert (edit.rpe, edit.feel, edit.notes) == (6.0, "good", "legs heavy")
    assert edit.feedback_changed


def test_feel_is_stored_in_garmin_buckets():
    edits, _ = np.read_edits([_page(feel="Very weak")], [_stored()])
    assert edits[0].feel == "bad"


def test_feedback_already_stored_is_not_reported_again():
    """Otherwise every sync would report the same RPE as new."""
    existing = {1: {"rpe": 6.0, "feel": "good", "notes": "legs heavy"}}
    edits, _ = np.read_edits(
        [_page(rpe=6, feel="Strong", notes="legs heavy")], [_stored()], existing
    )
    assert edits == []


def test_changed_feedback_is_reported():
    existing = {1: {"rpe": 6.0, "feel": "good", "notes": "legs heavy"}}
    edits, _ = np.read_edits(
        [_page(rpe=8, feel="Strong", notes="legs heavy")], [_stored()], existing
    )
    assert len(edits) == 1 and edits[0].rpe == 8.0


def test_empty_notes_and_absent_notes_are_the_same():
    existing = {1: {"rpe": 6.0, "feel": None, "notes": None}}
    edits, _ = np.read_edits([_page(rpe=6, notes="")], [_stored()], existing)
    assert edits == []


# === several edits at once ===

def test_one_row_can_carry_status_feedback_and_a_move():
    edits, _ = np.read_edits(
        [_page(date_=SAT, status="Done", rpe=7, notes="moved to Saturday")], [_stored()]
    )
    edit = edits[0]
    assert edit.has_move and edit.has_status_change and edit.feedback_changed
    assert edit.new_date == SAT and edit.new_status == "completed" and edit.rpe == 7.0


def test_page_matched_by_session_code_when_the_link_is_lost():
    stored = _stored(notion_page_id=None)
    edits, ignored = np.read_edits([_page(page_id="page_recreated", status="Skipped")], [stored])
    assert ignored == 0
    assert len(edits) == 1 and edits[0].new_status == "skipped"


# === the query ===

def test_week_filter_shape():
    assert np.week_filter(["2026-W49"]) == {
        "property": sc.SESSION_WEEK, "rich_text": {"equals": "2026-W49"}
    }
    both = np.week_filter(["2026-W49", "2026-W50"])
    assert set(both) == {"or"} and len(both["or"]) == 2


def test_fetch_pages_queries_the_sessions_data_source():
    calls = []

    def transport(method, url, body, headers):
        calls.append((url, body))
        return 200, {"results": [_page()], "has_more": False}

    client = NotionClient(token="ntn_test", transport=transport, min_interval=0)
    pages = np.fetch_pages(client, SESSIONS_DS, [PLAN_ID])

    assert len(pages) == 1
    url, body = calls[0]
    assert url.endswith(f"/data_sources/{SESSIONS_DS}/query")
    assert body["filter"]["property"] == sc.SESSION_WEEK


def test_fetch_pages_with_no_weeks_makes_no_call():
    def transport(method, url, body, headers):
        raise AssertionError("should not query")

    client = NotionClient(token="ntn_test", transport=transport, min_interval=0)
    assert np.fetch_pages(client, SESSIONS_DS, []) == []


# === applying to Postgres (DB-backed) ===

MONDAY_2099 = date(2099, 1, 5)
PLAN_2099 = "2099-W02"


@pytest.fixture
def seeded(db):
    """One stored session, pushed and snapshotted, as the pull expects to find it."""
    from tri.library.loader import load_library
    from pathlib import Path
    from tri.planner.scheduler import PlannedSession, WeekPlan

    library = load_library(Path(__file__).parent.parent / "library")
    workout = next(w for w in library.values() if w.sport == "run")
    session = PlannedSession(day="wednesday", day_date=MONDAY_2099 + timedelta(days=2),
                             time_of_day="am", sport="run", workout=workout)
    plan_store.save_plan(WeekPlan(week_of=MONDAY_2099, targets=None, sessions=[session]),
                         session=db)
    stored = plan_store.load_plan(PLAN_2099, session=db)[0]
    snapshot = ns.pushed_snapshot(stored)
    plan_store.update_notion_sync({stored.id: "page_seeded"}, {stored.id: snapshot}, session=db)
    return plan_store.load_plan(PLAN_2099, session=db)[0]


def test_status_edit_lands_in_postgres(db, seeded):
    edits, _ = np.read_edits([_page(page_id="page_seeded", date_=seeded.day_date,
                                    status="Skipped", short_id=seeded.short_id)], [seeded])
    result = np.apply_edits(edits, [seeded], session=db)

    assert result.statuses_applied == 1
    assert plan_store.load_plan(PLAN_2099, session=db)[0].status == "skipped"


def test_done_by_hand_does_not_invent_a_matched_activity(db, seeded):
    edits, _ = np.read_edits([_page(page_id="page_seeded", date_=seeded.day_date,
                                    status="Done", short_id=seeded.short_id)], [seeded])
    np.apply_edits(edits, [seeded], session=db)

    row = plan_store.load_plan(PLAN_2099, session=db)[0]
    assert row.status == "completed"
    assert row.actual_activity_id is None     # no evidence was fabricated


def test_varied_is_stored(db, seeded):
    edits, _ = np.read_edits([_page(page_id="page_seeded", date_=seeded.day_date,
                                    status="Done (varied)", short_id=seeded.short_id)], [seeded])
    np.apply_edits(edits, [seeded], session=db)
    row = plan_store.load_plan(PLAN_2099, session=db)[0]
    assert (row.status, row.varied) == ("completed", True)


def test_feedback_lands_in_session_feedback(db, seeded):
    edits, _ = np.read_edits([_page(page_id="page_seeded", date_=seeded.day_date,
                                    rpe=6, feel="Strong", notes="legs heavy",
                                    short_id=seeded.short_id)], [seeded])
    result = np.apply_edits(edits, [seeded], session=db)

    assert result.feedback_saved == 1
    stored_feedback = plan_store.load_session_feedback(PLAN_2099, session=db)
    assert stored_feedback[seeded.id] == {"rpe": 6.0, "feel": "good", "notes": "legs heavy"}


def test_feedback_upserts_rather_than_duplicating(db, seeded):
    for rpe in (6, 8):
        edits, _ = np.read_edits(
            [_page(page_id="page_seeded", date_=seeded.day_date, rpe=rpe,
                   short_id=seeded.short_id)], [seeded],
            plan_store.load_session_feedback(PLAN_2099, session=db),
        )
        np.apply_edits(edits, [seeded], session=db)

    rows = db.execute(text("""
        SELECT count(*) FROM planning.session_feedback WHERE session_id = :id
    """), {"id": seeded.id}).scalar_one()
    assert rows == 1
    assert plan_store.load_session_feedback(PLAN_2099, session=db)[seeded.id]["rpe"] == 8.0


def test_a_move_is_recorded_but_not_applied(db, seeded):
    new_date = seeded.day_date + timedelta(days=3)
    edits, _ = np.read_edits([_page(page_id="page_seeded", date_=new_date,
                                    short_id=seeded.short_id)], [seeded])
    result = np.apply_edits(edits, [seeded], session=db)

    assert result.moves_requested == 1
    row = plan_store.load_plan(PLAN_2099, session=db)[0]
    assert row.day_date == seeded.day_date                      # the plan has not moved
    assert row.notion_pushed[sc.SESSION_DATE] == new_date.isoformat()   # but it's acknowledged


def test_an_acknowledged_move_is_not_re_detected(db, seeded):
    """Otherwise every sync would report the same move until it was approved."""
    new_date = seeded.day_date + timedelta(days=3)
    page = _page(page_id="page_seeded", date_=new_date, short_id=seeded.short_id)

    edits, _ = np.read_edits([page], [seeded])
    np.apply_edits(edits, [seeded], session=db)

    reloaded = plan_store.load_plan(PLAN_2099, session=db)
    again, _ = np.read_edits([page], reloaded)
    assert again == []


def test_push_leaves_date_alone_while_a_move_is_pending(db, seeded):
    """The push must not revert the owner's move before the replan is approved."""
    new_date = seeded.day_date + timedelta(days=3)
    edits, _ = np.read_edits([_page(page_id="page_seeded", date_=new_date,
                                    short_id=seeded.short_id)], [seeded])
    np.apply_edits(edits, [seeded], session=db)
    pending = plan_store.load_plan(PLAN_2099, session=db)[0]

    assert np.has_pending_move(pending) is True
    props = ns.session_properties(pending, None)
    assert sc.SESSION_DATE not in props
    # And the snapshot keeps the owner's date, so the move stays acknowledged.
    assert ns.pushed_snapshot(pending)[sc.SESSION_DATE] == new_date.isoformat()


def test_no_pending_move_when_dates_agree(db, seeded):
    assert np.has_pending_move(seeded) is False
    assert sc.SESSION_DATE in ns.session_properties(seeded, None)


# === the sync stage ===

def test_pull_stage_reports_edits(monkeypatch):
    from tri.commands import sync

    class Settings:
        notion_configured = True
        notion_sessions_ds_id = SESSIONS_DS
        notion_weeks_ds_id = "weeks_ds"
        notion_sessions_db_id = "db1"
        notion_weeks_db_id = "db2"
        notion_token = "ntn_test"

    stored = _stored()
    monkeypatch.setattr("tri.settings.get_settings", lambda: Settings())
    monkeypatch.setattr("tri.notion.client.client_from_settings",
                        lambda *a, **kw: NotionClient(token="ntn_test", min_interval=0,
                                                      transport=lambda *x: (200, {})))
    monkeypatch.setattr(sync.plan_store, "load_plan",
                        lambda plan_id, session=None: [stored] if plan_id == PLAN_ID else [])
    monkeypatch.setattr(sync.plan_store, "load_session_feedback",
                        lambda plan_id, **kw: {})
    monkeypatch.setattr(sync.plan_store, "upsert_plan_week", lambda *a, **kw: None)
    monkeypatch.setattr(np, "fetch_pages",
                        lambda *a, **kw: [_page(status="Skipped", rpe=7)])
    applied = []
    monkeypatch.setattr(np, "apply_edits",
                        lambda edits, stored_sessions, **kw: applied.append(edits)
                        or np.PullResult(statuses_applied=1, feedback_saved=1, edits=edits))

    report = sync.SyncReport(as_of=WED)
    sync.stage_notion_pull(report)

    stage = report.stages[-1]
    assert stage.status == sync.OK
    assert "1 status" in stage.detail and "1 feedback" in stage.detail
    assert len(applied) == 1


def test_pull_stage_hands_moves_to_the_replan_stage(monkeypatch):
    from tri.commands import sync

    class Settings:
        notion_configured = True
        notion_sessions_ds_id = SESSIONS_DS
        notion_weeks_ds_id = "weeks_ds"
        notion_sessions_db_id = "db1"
        notion_weeks_db_id = "db2"
        notion_token = "ntn_test"

    stored = _stored()
    monkeypatch.setattr("tri.settings.get_settings", lambda: Settings())
    monkeypatch.setattr("tri.notion.client.client_from_settings",
                        lambda *a, **kw: NotionClient(token="ntn_test", min_interval=0,
                                                      transport=lambda *x: (200, {})))
    monkeypatch.setattr(sync.plan_store, "load_plan",
                        lambda plan_id, session=None: [stored] if plan_id == PLAN_ID else [])
    monkeypatch.setattr(sync.plan_store, "load_session_feedback", lambda plan_id, **kw: {})
    monkeypatch.setattr(sync.plan_store, "upsert_plan_week", lambda *a, **kw: None)
    monkeypatch.setattr(np, "fetch_pages", lambda *a, **kw: [_page(date_=SAT)])
    monkeypatch.setattr(np, "apply_edits",
                        lambda edits, stored_sessions, **kw:
                        np.PullResult(moves_requested=1, edits=edits))

    report = sync.SyncReport(as_of=WED)
    sync.stage_notion_pull(report)

    assert len(report.move_requests) == 1
    plan_id, edit = report.move_requests[0]
    assert plan_id == PLAN_ID and edit.new_date == SAT


def test_pull_stage_survives_a_notion_outage(monkeypatch):
    """The plan in Postgres is still correct; a pull failure must not fail the sync."""
    from tri.commands import sync
    from tri.notion.client import NotionError

    class Settings:
        notion_configured = True
        notion_sessions_ds_id = SESSIONS_DS
        notion_weeks_ds_id = "weeks_ds"
        notion_sessions_db_id = "db1"
        notion_weeks_db_id = "db2"
        notion_token = "ntn_test"

    monkeypatch.setattr("tri.settings.get_settings", lambda: Settings())
    monkeypatch.setattr("tri.notion.client.client_from_settings",
                        lambda *a, **kw: (_ for _ in ()).throw(
                            NotionError(502, "bad_gateway", "upstream error")))

    report = sync.SyncReport(as_of=WED)
    sync.stage_notion_pull(report)

    assert report.stages[-1].status == sync.FAILED
    assert "502" in report.stages[-1].detail


# === option A: a past session can't go back to Planned ===

def test_planned_on_a_past_session_is_refused(db, seeded):
    """Reconcile would re-skip it on the same run, so the pull says no instead of being overruled."""
    page = _page(page_id="page_seeded", date_=seeded.day_date, status="Planned",
                 short_id=seeded.short_id)
    pushed = dict(seeded.notion_pushed or {})
    pushed[sc.SESSION_STATUS] = sc.STATUS_SKIPPED      # we last pushed Skipped
    plan_store.update_status_from_owner(seeded.id, "skipped", session=db)
    stored = dataclasses.replace(seeded, status="skipped", notion_pushed=pushed)

    edits, _ = np.read_edits([page], [stored])
    assert edits and edits[0].new_status == "planned"

    result = np.apply_edits(edits, [stored], session=db,
                            today=seeded.day_date + timedelta(days=1))

    assert result.statuses_applied == 0
    assert len(result.refused) == 1
    assert "can't return to Planned" in result.refused[0]
    assert "Done" in result.refused[0] and "Skipped" in result.refused[0]
    assert plan_store.load_plan(PLAN_2099, session=db)[0].status == "skipped"


def test_done_and_skipped_still_apply_to_a_past_session(db, seeded):
    for option, expected in (("Done", "completed"), ("Skipped", "skipped")):
        page = _page(page_id="page_seeded", date_=seeded.day_date, status=option,
                     short_id=seeded.short_id)
        current = plan_store.load_plan(PLAN_2099, session=db)[0]
        edits, _ = np.read_edits([page], [current])
        result = np.apply_edits(edits, [current], session=db,
                                today=seeded.day_date + timedelta(days=1))
        assert result.refused == []
        assert plan_store.load_plan(PLAN_2099, session=db)[0].status == expected


def test_planned_on_a_future_session_is_applied(db, seeded):
    """Reconcile never touches future rows, so there's no conflict to refuse."""
    pushed = dict(seeded.notion_pushed or {})
    pushed[sc.SESSION_STATUS] = sc.STATUS_SKIPPED
    stored = dataclasses.replace(seeded, status="skipped", notion_pushed=pushed)
    plan_store.update_status_from_owner(stored.id, "skipped", session=db)

    page = _page(page_id="page_seeded", date_=seeded.day_date, status="Planned",
                 short_id=seeded.short_id)
    edits, _ = np.read_edits([page], [stored])
    result = np.apply_edits(edits, [stored], session=db,
                            today=seeded.day_date - timedelta(days=1))

    assert result.refused == []
    assert result.statuses_applied == 1
    assert plan_store.load_plan(PLAN_2099, session=db)[0].status == "planned"


def test_a_refusal_does_not_block_the_feedback_on_the_same_row(db, seeded):
    pushed = dict(seeded.notion_pushed or {})
    pushed[sc.SESSION_STATUS] = sc.STATUS_SKIPPED
    stored = dataclasses.replace(seeded, status="skipped", notion_pushed=pushed)

    page = _page(page_id="page_seeded", date_=seeded.day_date, status="Planned", rpe=6,
                 short_id=seeded.short_id)
    edits, _ = np.read_edits([page], [stored])
    result = np.apply_edits(edits, [stored], session=db,
                            today=seeded.day_date + timedelta(days=1))

    assert len(result.refused) == 1
    assert result.feedback_saved == 1
    assert plan_store.load_session_feedback(PLAN_2099, session=db)[seeded.id]["rpe"] == 6.0


def test_refusals_are_reported_in_the_stage_detail():
    result = np.PullResult(refused=["wednesday run: a past session can't return to Planned"])
    assert "1 refused" in result.detail()
