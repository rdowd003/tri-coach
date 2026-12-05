"""Pushing the plan into Notion. Every call goes through a fake transport — no network.

The properties asserted here are the live ones, read from the two databases' schemas.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from tri.library.schema import Workout
from tri.notion import schema as sc
from tri.notion import sessions as ns
from tri.notion import weeks as nw
from tri.notion.client import NotionClient
from tri.planner.plan_store import StoredSession

SESSIONS_DS = "42655d2c-f242-81df-a6a8-000b2f4c53a5"
WEEKS_DS = "42655d2c-f242-81f2-9969-000b2f9448e5"
MONDAY = date(2026, 11, 30)
PLAN_ID = "2026-W49"

ATHLETE = {"timezone": "America/Denver"}


class Recorder:
    """Transport that records calls and answers them plausibly."""

    def __init__(self, query_results=None, existing_page=None):
        self.calls = []
        self.query_results = query_results if query_results is not None else []
        self.existing_page = existing_page
        self.created = 0

    def __call__(self, method, url, body, headers):
        self.calls.append({"method": method, "url": url, "body": body})
        if url.endswith("/query"):
            results = self.query_results
            if self.existing_page:
                results = [{"id": self.existing_page, "properties": {}}]
            return 200, {"results": results, "has_more": False}
        if method == "POST" and url.endswith("/pages"):
            self.created += 1
            return 200, {"id": f"page_new_{self.created}"}
        return 200, {"id": "page_patched"}

    # convenience accessors
    def creates(self):
        return [c for c in self.calls if c["method"] == "POST" and c["url"].endswith("/pages")]

    def patches(self):
        return [c for c in self.calls if c["method"] == "PATCH"]

    def queries(self):
        return [c for c in self.calls if c["url"].endswith("/query")]


def _client(recorder):
    return NotionClient(token="ntn_test", transport=recorder, min_interval=0,
                        sleep=lambda s: None)


def _workout(**kw) -> Workout:
    base = dict(
        id="bike_z2_60", sport="bike", name="Z2 — 60 min", focus="endurance",
        purpose="Aerobic base", duration_min=60.0, estimated_tss=45.0, steps=[],
    )
    base.update(kw)
    return Workout(**base)


def _stored(**kw) -> StoredSession:
    base = dict(
        id=1, plan_id=PLAN_ID, day_date=date(2026, 12, 1), day="tuesday", time_of_day="am",
        sport="bike", workout_id="bike_z2_60", short_id="k7m2qpf", target_tss=45.0,
    )
    base.update(kw)
    return StoredSession(**base)


def _props(call) -> dict:
    return call["body"]["properties"]


# === titles ===

def test_title_is_day_sport_and_workout():
    assert ns.session_title(_stored(), _workout()) == "Tue · Bike · Z2 — 60 min"


def test_title_for_strength_and_rest():
    strength = _stored(sport="strength", is_strength=True, strength_class="upper_body",
                       workout_id=None)
    assert ns.session_title(strength) == "Tue · Strength · Upper Body"
    rest = _stored(sport="rest", is_rest=True, workout_id=None, day="friday")
    assert ns.session_title(rest) == "Fri · Rest"


# === session properties ===

def test_properties_cover_what_sync_owns():
    props = ns.session_properties(_stored(), _workout(), actual="Morning Ride · 62 min")
    assert set(props) == set(sc.SESSION_PUSHED_PROPS)
    assert props[sc.SESSION_DATE] == {"date": {"start": "2026-12-01"}}
    assert props[sc.SESSION_SPORT] == {"select": {"name": "Bike"}}
    assert props[sc.SESSION_STATUS] == {"select": {"name": "Planned"}}
    assert props[sc.SESSION_DURATION] == {"number": 60.0}
    assert props[sc.SESSION_TARGET_TSS] == {"number": 45.0}
    assert props[sc.SESSION_WEEK]["rich_text"][0]["text"]["content"] == PLAN_ID
    assert props[sc.SESSION_ID]["rich_text"][0]["text"]["content"] == "k7m2qpf"


def test_properties_never_include_the_owners_fields():
    props = ns.session_properties(_stored(), _workout())
    for owned in (sc.SESSION_RPE, sc.SESSION_FEEL, sc.SESSION_NOTES, sc.SESSION_PROPOSED):
        assert owned not in props


@pytest.mark.parametrize("status,varied,expected", [
    ("planned", False, "Planned"),
    ("completed", False, "Done"),
    ("completed", True, "Done (varied)"),
    ("skipped", False, "Skipped"),
    ("moved", False, "Moved"),
])
def test_status_is_pushed_for_every_state(status, varied, expected):
    props = ns.session_properties(_stored(status=status, varied=varied), _workout())
    assert props[sc.SESSION_STATUS] == {"select": {"name": expected}}


def test_a_moved_session_is_never_pushed_as_planned():
    """The reason this matters: a superseded row must not look live in the week view."""
    props = ns.session_properties(_stored(status="moved"), _workout())
    assert props[sc.SESSION_STATUS]["select"]["name"] == "Moved"


def test_rest_rows_carry_no_duration_or_tss():
    rest = _stored(sport="rest", is_rest=True, workout_id=None, target_tss=None)
    props = ns.session_properties(rest)
    assert props[sc.SESSION_DURATION] == {"number": None}
    assert props[sc.SESSION_TARGET_TSS] == {"number": None}


# === upsert behaviour ===

def test_first_push_creates_and_parents_on_the_data_source():
    recorder = Recorder()
    result = ns.upsert_sessions(_client(recorder), SESSIONS_DS, [_stored()],
                                {"bike_z2_60": _workout()}, ATHLETE)

    assert (result.created, result.patched) == (1, 0)
    create = recorder.creates()[0]
    assert create["body"]["parent"] == {"type": "data_source_id",
                                       "data_source_id": SESSIONS_DS}
    assert result.page_ids == {1: "page_new_1"}


def test_known_page_id_patches_without_querying():
    recorder = Recorder()
    ns.upsert_sessions(_client(recorder), SESSIONS_DS,
                       [_stored(notion_page_id="page_abc")],
                       {"bike_z2_60": _workout()}, ATHLETE)

    assert recorder.queries() == []          # no lookup needed
    assert recorder.creates() == []          # and nothing duplicated
    assert recorder.patches()[0]["url"].endswith("/pages/page_abc")


def test_page_is_found_by_session_id_when_the_link_is_missing():
    """Survives a page the owner recreated, or a lost notion_page_id."""
    recorder = Recorder(existing_page="page_found")
    result = ns.upsert_sessions(_client(recorder), SESSIONS_DS, [_stored()],
                                {"bike_z2_60": _workout()}, ATHLETE)

    query = recorder.queries()[0]
    assert query["body"]["filter"] == {"property": sc.SESSION_ID,
                                       "rich_text": {"equals": "k7m2qpf"}}
    assert (result.created, result.patched) == (0, 1)
    assert result.page_ids == {1: "page_found"}


def test_body_is_written_on_create_only():
    workout = _workout(steps=[{
        "kind": "main_set", "name": "Steady", "duration_min": 40,
        "intervals": [{"reps": 1, "duration_sec": 2400, "intensity": "aerobic"}],
    }])
    recorder = Recorder()
    ns.upsert_sessions(_client(recorder), SESSIONS_DS, [_stored()],
                       {"bike_z2_60": workout}, ATHLETE)
    assert recorder.creates()[0]["body"].get("children"), "no workout breakdown on create"

    patcher = Recorder()
    ns.upsert_sessions(_client(patcher), SESSIONS_DS, [_stored(notion_page_id="page_abc")],
                       {"bike_z2_60": workout}, ATHLETE)
    assert "children" not in patcher.patches()[0]["body"]


def test_snapshot_records_what_was_pushed():
    recorder = Recorder()
    result = ns.upsert_sessions(_client(recorder), SESSIONS_DS,
                                [_stored(status="completed", varied=True)],
                                {"bike_z2_60": _workout()}, ATHLETE)
    snapshot = result.snapshots[1]
    assert snapshot[sc.SESSION_DATE] == "2026-12-01"
    assert snapshot[sc.SESSION_STATUS] == "Done (varied)"
    # Never pushed, so anything found on pull is the owner's.
    assert snapshot[sc.SESSION_RPE] is None
    assert snapshot[sc.SESSION_FEEL] is None
    assert snapshot[sc.SESSION_NOTES] is None


def test_actual_line_is_pushed_when_an_activity_matched():
    recorder = Recorder()
    ns.upsert_sessions(_client(recorder), SESSIONS_DS, [_stored(status="completed")],
                       {"bike_z2_60": _workout()}, ATHLETE,
                       actuals={1: "Morning Ride · 62 min · TSS 48"})
    actual = _props(recorder.creates()[0])[sc.SESSION_ACTUAL]
    assert actual["rich_text"][0]["text"]["content"] == "Morning Ride · 62 min · TSS 48"


def test_a_week_of_sessions_stays_inside_the_rate_limit_budget():
    """10–14 sessions a week; one call each when the page id is known."""
    stored = [_stored(id=i, notion_page_id=f"page_{i}", day_date=date(2026, 12, 1))
              for i in range(1, 13)]
    recorder = Recorder()
    result = ns.upsert_sessions(_client(recorder), SESSIONS_DS, stored,
                                {"bike_z2_60": _workout()}, ATHLETE)
    assert result.patched == 12
    assert len(recorder.calls) == 12


# === weeks ===

def test_week_title_spans_the_week():
    assert nw.week_title(PLAN_ID, MONDAY) == "2026-W49 · Nov 30 – Dec 6"
    assert nw.week_title("2026-W50", date(2026, 12, 7)) == "2026-W50 · Dec 7–13"


MOUNTAIN = timezone(timedelta(hours=-7))


def test_week_properties_are_the_facts_not_the_controls():
    facts = nw.WeekFacts(
        plan_id=PLAN_ID, week_of=MONDAY, phase="base", planned_tss=210.0,
        completed_tss=150.0, ctl=42.1, atl=38.0, tsb=4.1, summary="base week 1",
        last_sync=datetime(2026, 11, 30, 18, 5, tzinfo=MOUNTAIN),
        sync_result="ingest: 2 activities",
    )
    props = nw.week_properties(facts)

    assert props[sc.WEEK_DATES] == {"date": {"start": "2026-11-30", "end": "2026-12-06"}}
    assert props[sc.WEEK_PHASE] == {"select": {"name": "Base"}}
    assert props[sc.WEEK_PLANNED_TSS] == {"number": 210.0}
    assert props[sc.WEEK_COMPLETED_TSS] == {"number": 150.0}
    assert props[sc.WEEK_TSB] == {"number": 4.1}
    # Sync requested and Approve replan are never written by a push.
    for control in (sc.WEEK_SYNC_REQUESTED, sc.WEEK_APPROVE_REPLAN):
        assert control not in props


def test_last_sync_is_a_local_timestamp_not_a_bare_day():
    facts = nw.WeekFacts(plan_id=PLAN_ID, week_of=MONDAY,
                         last_sync=datetime(2026, 11, 29, 18, 5, 30, tzinfo=MOUNTAIN))
    start = nw.week_properties(facts)[sc.WEEK_LAST_SYNC]["date"]["start"]
    assert start == "2026-11-29T18:05:30-07:00"


def test_last_sync_rejects_a_date_or_a_naive_datetime():
    """A bare date renders as a day and loses the run time; a naive datetime reads as UTC."""
    with pytest.raises(TypeError, match="timezone-aware"):
        sc.datetime_value(date(2026, 11, 29))
    with pytest.raises(TypeError, match="naive"):
        sc.datetime_value(datetime(2026, 11, 29, 18, 5))
    assert sc.datetime_value(None) == {"date": None}


def test_fitness_numbers_are_rounded_to_one_decimal():
    """CTL/ATL/TSB come out of the model as long floats and are unreadable in a Notion cell."""
    facts = nw.WeekFacts(plan_id=PLAN_ID, week_of=MONDAY,
                         ctl=22.48489523911159, atl=23.509383624123434,
                         tsb=-1.0244883850118427)
    props = nw.week_properties(facts)
    assert props[sc.WEEK_CTL] == {"number": 22.5}
    assert props[sc.WEEK_ATL] == {"number": 23.5}
    assert props[sc.WEEK_TSB] == {"number": -1.0}


def test_planned_tss_is_not_rounded():
    """Only the fitness numbers are rounded; TSS totals are already whole-ish."""
    facts = nw.WeekFacts(plan_id=PLAN_ID, week_of=MONDAY, planned_tss=142.5)
    assert nw.week_properties(facts)[sc.WEEK_PLANNED_TSS] == {"number": 142.5}


def test_replan_state_is_written_when_there_is_no_proposal():
    facts = nw.WeekFacts(plan_id=PLAN_ID, week_of=MONDAY, replan_state=sc.REPLAN_NONE)
    assert nw.week_properties(facts)[sc.WEEK_REPLAN] == {"select": {"name": "None"}}


def test_replan_state_is_left_alone_while_a_proposal_is_pending():
    """Omitted, not set: the push must not stamp over 'Awaiting approval'."""
    facts = nw.WeekFacts(plan_id=PLAN_ID, week_of=MONDAY, replan_state=None)
    assert sc.WEEK_REPLAN not in nw.week_properties(facts)


def test_week_upsert_creates_then_patches():
    recorder = Recorder()
    facts = nw.WeekFacts(plan_id=PLAN_ID, week_of=MONDAY, phase="base")
    page_id = nw.upsert_week(_client(recorder), WEEKS_DS, facts)
    assert page_id == "page_new_1"

    patcher = Recorder()
    nw.upsert_week(_client(patcher), WEEKS_DS, facts, page_id="page_week")
    assert patcher.queries() == []
    assert patcher.patches()[0]["url"].endswith("/pages/page_week")


def test_week_lookup_filters_on_the_plan_id():
    recorder = Recorder()
    nw.find_week_page(_client(recorder), WEEKS_DS, PLAN_ID)
    assert recorder.queries()[0]["body"]["filter"] == {
        "property": sc.WEEK_TITLE, "title": {"starts_with": PLAN_ID}
    }


def test_read_flags_defaults_when_the_week_has_no_row():
    recorder = Recorder(query_results=[])
    flags = nw.read_flags(_client(recorder), WEEKS_DS, PLAN_ID)
    assert flags.exists is False
    assert flags.sync_requested is False
    assert flags.replan_state == sc.REPLAN_NONE


def test_read_flags_reads_the_controls():
    page = {"id": "page_week", "properties": {
        sc.WEEK_SYNC_REQUESTED: {"checkbox": True},
        sc.WEEK_APPROVE_REPLAN: {"checkbox": True},
        sc.WEEK_REPLAN: {"select": {"name": sc.REPLAN_AWAITING}},
    }}
    recorder = Recorder(query_results=[page])
    flags = nw.read_flags(_client(recorder), WEEKS_DS, PLAN_ID)
    assert (flags.page_id, flags.sync_requested, flags.approve_replan) == (
        "page_week", True, True)
    assert flags.replan_state == sc.REPLAN_AWAITING


def test_requested_syncs_filters_on_the_checkbox_and_the_two_weeks():
    recorder = Recorder(query_results=[])
    nw.requested_syncs(_client(recorder), WEEKS_DS, ["2026-W49", "2026-W50"])
    body = recorder.queries()[0]["body"]
    assert body["filter"] == {"and": [
        {"property": sc.WEEK_SYNC_REQUESTED, "checkbox": {"equals": True}},
        {"or": [{"property": sc.WEEK_TITLE, "title": {"starts_with": "2026-W49"}},
                {"property": sc.WEEK_TITLE, "title": {"starts_with": "2026-W50"}}]},
    ]}
    assert body["page_size"] == 2


def test_clear_sync_request_unticks_and_records():
    from datetime import timezone

    recorder = Recorder()
    when = datetime(2026, 11, 30, 18, 5, tzinfo=timezone.utc)
    nw.clear_sync_request(_client(recorder), "page_week", when, "ok: 5 sessions")
    body = recorder.patches()[0]["body"]["properties"]
    assert body[sc.WEEK_SYNC_REQUESTED] == {"checkbox": False}
    assert body[sc.WEEK_LAST_SYNC] == sc.datetime_value(when)
    assert "T18:05" in body[sc.WEEK_LAST_SYNC]["date"]["start"]
    assert body[sc.WEEK_SYNC_RESULT]["rich_text"][0]["text"]["content"] == "ok: 5 sessions"


def test_restore_sync_request_ticks_the_box_again():
    recorder = Recorder()
    nw.restore_sync_request(_client(recorder), "page_week", "waiting: another sync was running")
    body = recorder.patches()[0]["body"]["properties"]
    assert body[sc.WEEK_SYNC_REQUESTED] == {"checkbox": True}


def test_set_replan_state_can_clear_the_approval():
    recorder = Recorder()
    nw.set_replan_state(_client(recorder), "page_week", sc.REPLAN_APPLIED, clear_approval=True)
    body = recorder.patches()[0]["body"]["properties"]
    assert body[sc.WEEK_REPLAN] == {"select": {"name": "Applied"}}
    assert body[sc.WEEK_APPROVE_REPLAN] == {"checkbox": False}


# === the sync stage ===

def test_push_stage_skips_when_notion_is_not_configured(monkeypatch):
    from tri.commands import sync

    class Settings:
        notion_configured = False

    monkeypatch.setattr("tri.settings.get_settings", lambda: Settings())
    report = sync.SyncReport(as_of=MONDAY)
    sync.stage_notion_push(report)

    stage = report.stages[-1]
    assert (stage.name, stage.status) == ("notion push", sync.SKIPPED)
    assert stage.detail == "not configured"


def test_push_stage_reports_a_notion_failure_without_raising(monkeypatch):
    """The plan is already saved; a Notion outage must not fail the sync."""
    from tri.commands import sync
    from tri.notion.client import NotionError

    class Settings:
        notion_configured = True
        notion_sessions_ds_id = SESSIONS_DS
        notion_weeks_ds_id = WEEKS_DS
        notion_sessions_db_id = "db1"
        notion_weeks_db_id = "db2"

    monkeypatch.setattr("tri.settings.get_settings", lambda: Settings())
    monkeypatch.setattr("tri.notion.client.client_from_settings",
                        lambda *a, **kw: (_ for _ in ()).throw(
                            NotionError(503, "unavailable", "service unavailable")))

    report = sync.SyncReport(as_of=MONDAY)
    sync.stage_notion_push(report)

    stage = report.stages[-1]
    assert (stage.name, stage.status) == ("notion push", sync.FAILED)
    assert "503" in stage.detail


# === recovery when a page is gone ===

class GoneThenCreate(Recorder):
    """PATCH fails the way Notion answers a trashed page; POST then succeeds."""

    def __call__(self, method, url, body, headers):
        self.calls.append({"method": method, "url": url, "body": body})
        if url.endswith("/query"):
            return 200, {"results": [], "has_more": False}
        if method == "PATCH":
            return 400, {"code": "validation_error",
                         "message": "Can't edit block that is archived. You must unarchive "
                                    "the block before editing."}
        self.created += 1
        return 200, {"id": f"page_recreated_{self.created}"}


def test_session_row_is_recreated_when_the_page_was_deleted():
    """Deleting a row in Notion must not wedge every later sync."""
    recorder = GoneThenCreate()
    result = ns.upsert_sessions(_client(recorder), SESSIONS_DS,
                                [_stored(notion_page_id="page_trashed")],
                                {"bike_z2_60": _workout()}, ATHLETE)
    assert (result.created, result.patched) == (1, 0)
    assert result.page_ids == {1: "page_recreated_1"}


def test_week_row_is_recreated_when_the_page_was_deleted():
    recorder = GoneThenCreate()
    facts = nw.WeekFacts(plan_id=PLAN_ID, week_of=MONDAY, phase="base")
    assert nw.upsert_week(_client(recorder), WEEKS_DS, facts,
                          page_id="page_trashed") == "page_recreated_1"


class BadRequest(Recorder):
    """Every page write fails with a real validation error, not a 'gone' page."""

    def __call__(self, method, url, body, headers):
        self.calls.append({"method": method, "url": url, "body": body})
        if url.endswith("/query"):
            return 200, {"results": [], "has_more": False}
        return 400, {"code": "validation_error", "message": "Sport is not a property"}


def test_a_real_error_is_recorded_not_raised():
    """One bad row must not strand the rest of the week; the push is idempotent, so a later run
    picks it up. The failure is recorded, logged, and makes the stage report FAILED."""
    result = ns.upsert_sessions(_client(BadRequest()), SESSIONS_DS,
                                [_stored(notion_page_id="page_abc")],
                                {"bike_z2_60": _workout()}, ATHLETE)
    assert result.total == 0
    assert len(result.failed) == 1
    label, reason = result.failed[0]
    assert label == "tuesday bike"
    assert "Sport is not a property" in reason
    assert "1 failed" in result.detail()


def test_one_bad_row_does_not_strand_the_others():
    class FailsOnce(Recorder):
        def __call__(self, method, url, body, headers):
            self.calls.append({"method": method, "url": url, "body": body})
            if url.endswith("/query"):
                return 200, {"results": [], "has_more": False}
            if "page_bad" in url:
                return 400, {"code": "validation_error", "message": "nope"}
            return 200, {"id": "page_ok"}

    sessions = [_stored(id=1, notion_page_id="page_bad"),
                _stored(id=2, notion_page_id="page_good", day="thursday")]
    result = ns.upsert_sessions(_client(FailsOnce()), SESSIONS_DS, sessions,
                                {"bike_z2_60": _workout()}, ATHLETE)

    assert result.patched == 1
    assert len(result.failed) == 1
    assert 2 in result.page_ids and 1 not in result.page_ids


def test_is_page_gone_classification():
    from tri.notion.client import NotionError, is_page_gone

    assert is_page_gone(NotionError(404, "object_not_found", "Could not find page"))
    assert is_page_gone(NotionError(400, "validation_error",
                                    "Can't edit block that is archived."))
    assert not is_page_gone(NotionError(400, "validation_error", "Sport is not a property"))
    assert not is_page_gone(NotionError(429, None, "rate limited"))


# === the push window: current and next week only ===

def test_push_covers_this_week_and_next_only(monkeypatch):
    """Notion mirrors what's ahead, not history. Past weeks are never pushed."""
    from datetime import timedelta as td

    from tri.commands import sync

    asked = []

    class Settings:
        notion_configured = True
        notion_sessions_ds_id = SESSIONS_DS
        notion_weeks_ds_id = WEEKS_DS
        notion_sessions_db_id = "db1"
        notion_weeks_db_id = "db2"
        notion_token = "ntn_test"

    monkeypatch.setattr("tri.settings.get_settings", lambda: Settings())
    monkeypatch.setattr("tri.notion.client.client_from_settings",
                        lambda *a, **kw: _client(Recorder()))
    monkeypatch.setattr(sync.plan_store, "load_plan",
                        lambda plan_id, session=None: asked.append(plan_id) or [])

    as_of = date(2026, 12, 2)            # a Wednesday in 2026-W49
    sync.stage_notion_push(sync.SyncReport(as_of=as_of))

    monday = as_of - td(days=as_of.weekday())
    assert asked == [sync.plan_store.plan_id_for(monday),
                     sync.plan_store.plan_id_for(monday + td(days=7))]
    assert "2026-W48" not in asked      # last week is history
