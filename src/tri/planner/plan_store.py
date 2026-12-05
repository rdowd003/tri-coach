"""Plan storage: persist WeekPlan -> planning.planned_sessions, read it back, reconcile status.

The DB is the source of truth for plan state; markdown is a render. The UNIQUE
(plan_id, day_date, time_of_day, sport) key makes save_plan an UPSERT so re-render/replan
updates rows in place rather than spawning duplicates. Tracking columns (status,
actual_activity_id, calendar_event_id) are preserved on conflict — a plain re-render must not
clobber completion/sync data.

Functions take an optional `session` so callers (and tests) can supply a transaction; when None
they open their own db_session().
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Iterator, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from tri.db import db_session
from tri.logging_setup import get_logger
from tri.planner.ids import ParsedTag, interpret_stored, slot_code
from tri.planner.scheduler import PlannedSession, WeekPlan, session_key_for

log = get_logger(__name__)

# Garmin activity_type values that count as a strength session. Planned strength rows carry no
# library workout_id, so they can't be matched by [plan:<id>] tag — they're matched by date+type.
STRENGTH_ACTIVITY_TYPES = ("strength_training", "indoor_cardio")


def plan_id_for(week_of: date) -> str:
    """ISO-week plan id, e.g. '2026-W23'. Same prefix the renderer builds."""
    iso_year, iso_week, _ = week_of.isocalendar()
    return f"{iso_year}-W{iso_week:02d}"


@dataclass
class StoredSession:
    """In-memory mirror of one planning.planned_sessions row."""

    plan_id: str
    day_date: date
    day: str
    time_of_day: str
    sport: str
    session_key: Optional[str] = None
    short_id: Optional[str] = None
    workout_id: Optional[str] = None
    strength_class: Optional[str] = None
    target_tss: Optional[float] = None
    is_strength: bool = False
    is_test: bool = False
    is_race_sim: bool = False
    is_rest: bool = False
    note: Optional[str] = None
    status: str = "planned"
    varied: bool = False
    actual_activity_id: Optional[str] = None
    calendar_event_id: Optional[str] = None
    created_by_run: Optional[int] = None
    id: Optional[int] = None
    notion_page_id: Optional[str] = None
    notion_pushed: Optional[dict] = None


def _is_missing_table(error: Exception) -> bool:
    """True only for "relation does not exist" — the pre-migration case worth degrading for.

    Anything else (a typo, an untyped parameter, a constraint violation) is a bug and must not be
    reported as "no rows": that cost an afternoon once already.
    """
    try:
        from psycopg import errors as pg_errors
    except ImportError:  # pragma: no cover
        return False
    return isinstance(getattr(error, "orig", None), pg_errors.UndefinedTable)


@contextmanager
def _session_scope(session: Optional[Session]) -> Iterator[Session]:
    """Yield the passed-in session (caller owns commit/rollback) or open a managed one."""
    if session is not None:
        yield session
    else:
        with db_session() as own:
            yield own


_UPSERT_SQL = text("""
    INSERT INTO planning.planned_sessions (
        plan_id, day_date, day, time_of_day, sport, session_key, short_id, workout_id,
        strength_class, target_tss, is_strength, is_test, is_race_sim, is_rest, note,
        created_by_run
    ) VALUES (
        :plan_id, :day_date, :day, :time_of_day, :sport, :session_key, :short_id, :workout_id,
        :strength_class, :target_tss, :is_strength, :is_test, :is_race_sim, :is_rest, :note,
        :created_by_run
    )
    ON CONFLICT (plan_id, day_date, time_of_day, sport) DO UPDATE SET
        day            = EXCLUDED.day,
        session_key    = EXCLUDED.session_key,
        short_id       = EXCLUDED.short_id,
        workout_id     = EXCLUDED.workout_id,
        strength_class = EXCLUDED.strength_class,
        target_tss     = EXCLUDED.target_tss,
        is_strength    = EXCLUDED.is_strength,
        is_test        = EXCLUDED.is_test,
        is_race_sim    = EXCLUDED.is_race_sim,
        is_rest        = EXCLUDED.is_rest,
        note           = EXCLUDED.note,
        updated_at     = now()
    -- status, varied, actual_activity_id, calendar_event_id, created_by_run are intentionally
    -- NOT touched here so a re-render of an unchanged session keeps its tracking/provenance data.
""")


def save_plan(plan: WeekPlan, session: Optional[Session] = None,
              created_by_run: Optional[int] = None) -> None:
    """UPSERT every session in `plan` under its ISO-week plan_id.

    Preserves status / varied / actual_activity_id / calendar_event_id / created_by_run on
    conflict. `created_by_run` links newly-inserted rows to the plan_runs row for this refresh.
    """
    pid = plan_id_for(plan.week_of)
    rows = [_session_to_params(pid, s, created_by_run) for s in plan.sessions]
    with _session_scope(session) as sess:
        for params in rows:
            sess.execute(_UPSERT_SQL, params)
    log.info("Saved %d sessions for plan %s", len(rows), pid)


def _session_to_params(plan_id: str, s: PlannedSession, created_by_run: Optional[int] = None) -> dict:
    return {
        "plan_id": plan_id,
        "day_date": s.day_date,
        "day": s.day,
        "time_of_day": s.time_of_day,
        "sport": s.sport,
        "session_key": session_key_for(plan_id, s),
        "short_id": slot_code(plan_id, s.day, s.sport),
        "workout_id": s.workout.id if s.workout else None,
        "strength_class": s.strength_class,
        "target_tss": s.workout.estimated_tss if s.workout else None,
        "is_strength": s.is_strength,
        "is_test": s.is_test,
        "is_race_sim": s.is_race_sim,
        "is_rest": s.is_rest,
        "note": s.note,
        "created_by_run": created_by_run,
    }


def load_plan(plan_id: str, session: Optional[Session] = None) -> list[StoredSession]:
    """Read back all sessions for a plan_id, ordered by date then time_of_day."""
    sql = text("""
        SELECT id, plan_id, day_date, day, time_of_day, sport, session_key, short_id, workout_id,
               strength_class, target_tss, is_strength, is_test, is_race_sim, is_rest, note,
               status, varied, actual_activity_id, calendar_event_id, created_by_run,
               notion_page_id, notion_pushed
        FROM planning.planned_sessions
        WHERE plan_id = :plan_id
        ORDER BY day_date, time_of_day
    """)
    with _session_scope(session) as sess:
        rows = sess.execute(sql, {"plan_id": plan_id}).mappings().all()
    return [_row_to_stored(r) for r in rows]


def _row_to_stored(r) -> StoredSession:
    tss = r["target_tss"]
    return StoredSession(
        id=r["id"],
        plan_id=r["plan_id"],
        day_date=r["day_date"],
        day=r["day"],
        time_of_day=r["time_of_day"],
        sport=r["sport"],
        session_key=r["session_key"],
        short_id=r["short_id"],
        workout_id=r["workout_id"],
        strength_class=r["strength_class"],
        target_tss=float(tss) if isinstance(tss, Decimal) else tss,
        is_strength=r["is_strength"],
        is_test=r["is_test"],
        is_race_sim=r["is_race_sim"],
        is_rest=r["is_rest"],
        note=r["note"],
        status=r["status"],
        varied=r["varied"],
        actual_activity_id=r["actual_activity_id"],
        calendar_event_id=r["calendar_event_id"],
        created_by_run=r["created_by_run"],
        notion_page_id=r["notion_page_id"],
        notion_pushed=r["notion_pushed"],
    )


def log_run(command: str, plan_id: Optional[str], as_of: Optional[date],
            params: Optional[dict], sessions_written: Optional[int],
            summary: Optional[str] = None, session: Optional[Session] = None) -> int:
    """Record one plan/replan invocation in planning.plan_runs; return its id.

    The returned id is passed to save_plan(created_by_run=...) so each session it writes is
    traceable back to the refresh that produced it. Best-effort: callers that hit a DB error
    should carry on (the plan itself is the important artifact), same as the rest of plan_store.
    """
    import json
    row = None
    with _session_scope(session) as sess:
        row = sess.execute(text("""
            INSERT INTO planning.plan_runs (command, plan_id, as_of, params, sessions_written, summary)
            VALUES (:command, :plan_id, :as_of, CAST(:params AS JSONB), :sessions_written, :summary)
            RETURNING id
        """), {
            "command": command,
            "plan_id": plan_id,
            "as_of": as_of,
            "params": json.dumps(params) if params is not None else None,
            "sessions_written": sessions_written,
            "summary": summary,
        }).scalar_one()
    return int(row)


def last_successful_ingest(session: Optional[Session] = None) -> Optional[date]:
    """as_of of the latest `tri sync` whose ingest stage finished OK, or None if there isn't one.

    Read from plan_runs.params, which sync writes with every stage's status. A skipped ingest
    (--skip-ingest) or a run that failed doesn't count.
    """
    with _session_scope(session) as sess:
        return sess.execute(text("""
            SELECT max(as_of) FROM planning.plan_runs
            WHERE command = 'sync'
              AND params -> 'stages' -> 'ingest' ->> 'status' = 'ok'
        """)).scalar_one()


def update_calendar_event_ids(
    updates: dict[int, Optional[str]], session: Optional[Session] = None
) -> None:
    """Persist calendar_event_id per planned_sessions.id (None clears it for a deleted event)."""
    if not updates:
        return
    with _session_scope(session) as sess:
        for row_id, event_id in updates.items():
            sess.execute(text("""
                UPDATE planning.planned_sessions
                SET calendar_event_id = :event_id, updated_at = now()
                WHERE id = :id
            """), {"event_id": event_id, "id": row_id})


def update_notion_sync(
    page_ids: dict, snapshots: Optional[dict] = None, session: Optional[Session] = None
) -> None:
    """Persist notion_page_id / notion_synced_at / notion_pushed per planned_sessions.id.

    `notion_pushed` is what makes the pull side able to tell an owner edit from our own echo.
    """
    import json

    if not page_ids:
        return
    snapshots = snapshots or {}
    with _session_scope(session) as sess:
        for row_id, page_id in page_ids.items():
            # Release the page from any other row first. One Notion page maps to one session
            # (unique index), and a stale link — a relocation whose carry was missed — would
            # otherwise raise UniqueViolation mid-push and leave Notion half-updated.
            sess.execute(text("""
                UPDATE planning.planned_sessions
                SET notion_page_id = NULL, notion_pushed = NULL, updated_at = now()
                WHERE notion_page_id = :page_id AND id <> :id
            """), {"page_id": page_id, "id": row_id})
            sess.execute(text("""
                UPDATE planning.planned_sessions
                SET notion_page_id = :page_id,
                    notion_synced_at = now(),
                    notion_pushed = CAST(:pushed AS JSONB),
                    updated_at = now()
                WHERE id = :id
            """), {
                "page_id": page_id,
                "pushed": json.dumps(snapshots[row_id]) if row_id in snapshots else None,
                "id": row_id,
            })


@dataclass
class PlanWeekRow:
    """In-memory mirror of one planning.plan_weeks row."""

    plan_id: str
    notion_page_id: Optional[str] = None
    notion_synced_at: Optional[object] = None
    approve_replan_last_seen: bool = False
    last_pulled_at: Optional[object] = None


def load_plan_week(plan_id: str, session: Optional[Session] = None) -> Optional[PlanWeekRow]:
    with _session_scope(session) as sess:
        row = sess.execute(text("""
            SELECT plan_id, notion_page_id, notion_synced_at, approve_replan_last_seen,
                   last_pulled_at
            FROM planning.plan_weeks WHERE plan_id = :plan_id
        """), {"plan_id": plan_id}).mappings().first()
    return PlanWeekRow(**row) if row else None


def upsert_plan_week(
    plan_id: str,
    notion_page_id: Optional[str] = None,
    approve_replan_last_seen: Optional[bool] = None,
    last_pulled_at: Optional[object] = None,
    session: Optional[Session] = None,
) -> None:
    """Create or update the plan_weeks row. Only the arguments passed are changed."""
    with _session_scope(session) as sess:
        sess.execute(text("""
            INSERT INTO planning.plan_weeks (plan_id, notion_page_id, approve_replan_last_seen,
                                             last_pulled_at)
            VALUES (:plan_id, :page_id, COALESCE(:approve, FALSE), :last_pulled)
            ON CONFLICT (plan_id) DO UPDATE SET
                notion_page_id = COALESCE(EXCLUDED.notion_page_id,
                                          planning.plan_weeks.notion_page_id),
                notion_synced_at = CASE WHEN EXCLUDED.notion_page_id IS NOT NULL
                                        THEN now() ELSE planning.plan_weeks.notion_synced_at END,
                approve_replan_last_seen = COALESCE(:approve,
                                              planning.plan_weeks.approve_replan_last_seen),
                last_pulled_at = COALESCE(EXCLUDED.last_pulled_at,
                                          planning.plan_weeks.last_pulled_at),
                updated_at = now()
        """), {
            "plan_id": plan_id, "page_id": notion_page_id,
            "approve": approve_replan_last_seen, "last_pulled": last_pulled_at,
        })


def update_status_from_owner(
    row_id: int, status: str, varied: bool = False, session: Optional[Session] = None
) -> None:
    """Set a session's status from an owner edit, leaving the matched activity alone.

    Notion owns Status (settled decision), so an edit there wins over reconcile. What it must not
    do is invent evidence: marking a session Done by hand does not attach an activity to it, so
    `actual_activity_id` is untouched and TSS totals stay honest.
    """
    with _session_scope(session) as sess:
        sess.execute(text("""
            UPDATE planning.planned_sessions
            SET status = :status, varied = :varied, updated_at = now()
            WHERE id = :id
        """), {"status": status, "varied": varied, "id": row_id})


def upsert_session_feedback(
    row_id: int, rpe=None, feel: Optional[str] = None, notes: Optional[str] = None,
    source: str = "notion", session: Optional[Session] = None,
) -> None:
    """Store the owner's RPE / Feel / Notes for one session. One row per (session, source)."""
    with _session_scope(session) as sess:
        sess.execute(text("""
            INSERT INTO planning.session_feedback (session_id, rpe, feel, notes, source)
            VALUES (:id, :rpe, :feel, :notes, :source)
            ON CONFLICT (session_id, source) DO UPDATE SET
                rpe = EXCLUDED.rpe,
                feel = EXCLUDED.feel,
                notes = EXCLUDED.notes,
                recorded_at = now()
        """), {"id": row_id, "rpe": rpe, "feel": feel, "notes": notes, "source": source})


def load_session_feedback(
    plan_id: str, source: str = "notion", session: Optional[Session] = None
) -> dict:
    """planned_sessions.id -> {rpe, feel, notes} for one plan, so a re-pull can stay quiet."""
    try:
        with _session_scope(session) as sess:
            rows = sess.execute(text("""
                SELECT f.session_id, f.rpe, f.feel, f.notes
                FROM planning.session_feedback f
                JOIN planning.planned_sessions p ON p.id = f.session_id
                WHERE p.plan_id = :plan_id AND f.source = :source
            """), {"plan_id": plan_id, "source": source}).mappings().all()
    except Exception as e:
        if not _is_missing_table(e):
            raise
        log.warning("planning.session_feedback is missing — run migration 008 (%s)", e)
        return {}
    return {
        r["session_id"]: {
            "rpe": float(r["rpe"]) if r["rpe"] is not None else None,
            "feel": r["feel"],
            "notes": r["notes"],
        }
        for r in rows
    }


def acknowledge_notion_date(
    row_id: int, snapshot: dict, new_date: date, session: Optional[Session] = None
) -> None:
    """Record the owner's new Date in the pushed snapshot without moving the session.

    Two things fall out of this. The edit stops being re-detected on every sync, and the push
    can tell a move is pending — snapshot Date differing from `day_date` — so it leaves the Date
    property alone instead of reverting the owner's move before the replan is approved.
    """
    import json

    updated = dict(snapshot or {})
    updated["Date"] = new_date.isoformat()
    with _session_scope(session) as sess:
        sess.execute(text("""
            UPDATE planning.planned_sessions
            SET notion_pushed = CAST(:pushed AS JSONB), updated_at = now()
            WHERE id = :id
        """), {"pushed": json.dumps(updated), "id": row_id})


def save_proposal(
    plan_id: str, as_of: date, proposal: dict, summary: Optional[str] = None,
    session: Optional[Session] = None,
) -> int:
    """Store a replan awaiting approval; returns its id.

    `planned_sessions` is not touched — that's the point of a proposal. The partial unique index
    allows one awaiting row per week, so callers resolve the previous one first.
    """
    import json

    with _session_scope(session) as sess:
        row = sess.execute(text("""
            INSERT INTO planning.replan_proposals (plan_id, as_of, proposal, summary)
            VALUES (:plan_id, :as_of, CAST(:proposal AS JSONB), :summary)
            RETURNING id
        """), {
            "plan_id": plan_id, "as_of": as_of,
            "proposal": json.dumps(proposal), "summary": summary,
        }).scalar_one()
    return int(row)


def resolve_proposal(
    proposal_id: int, status: str, summary: Optional[str] = None,
    proposal_patch: Optional[dict] = None, session: Optional[Session] = None,
) -> None:
    """Mark a proposal applied or discarded. Frees the week for a new one.

    `proposal_patch` is merged into the stored JSON — the apply uses it to record the baseline of
    the plan it produced.
    """
    import json

    with _session_scope(session) as sess:
        sess.execute(text("""
            UPDATE planning.replan_proposals
            SET status = :status,
                summary = COALESCE(:summary, summary),
                proposal = CASE WHEN CAST(:patch AS JSONB) IS NULL THEN proposal
                                ELSE proposal || CAST(:patch AS JSONB) END,
                resolved_at = now()
            WHERE id = :id
        """), {"status": status, "summary": summary, "id": proposal_id,
               "patch": json.dumps(proposal_patch) if proposal_patch else None})


def load_last_proposal(
    plan_id: str, status: Optional[str] = None, session: Optional[Session] = None
) -> Optional[dict]:
    """The most recent proposal for a week, optionally filtered by status.

    Used to honour a discard: a proposal the owner rejected must not be rebuilt from the same
    triggers, so the last discarded row's trigger signature is compared before proposing again.
    """
    try:
        with _session_scope(session) as sess:
            row = sess.execute(text("""
                SELECT id, plan_id, as_of, proposal, summary, status, created_at, resolved_at
                FROM planning.replan_proposals
                WHERE plan_id = :plan_id AND (CAST(:status AS TEXT) IS NULL OR status = :status)
                ORDER BY created_at DESC, id DESC LIMIT 1
            """), {"plan_id": plan_id, "status": status}).mappings().first()
        return dict(row) if row else None
    except Exception as e:
        if not _is_missing_table(e):
            raise
        log.warning("planning.replan_proposals is missing — run migration 008 (%s)", e)
        return None


def carry_notion_link(
    from_row_id: int, to_row_id: int, session: Optional[Session] = None
) -> tuple:
    """Move a session's Notion page and feedback onto the row that replaces it.

    When an approved replan moves a session, the same page has to follow it: the owner's notes
    and RPE belong to that session, and a new page plus a leftover "Moved" row would read as two
    sessions. The old row keeps its history in Postgres but stops being mirrored — its page id is
    cleared, so the push ignores it.

    Returns `(carried_page_id, displaced_page_id)`. The destination may already hold a different
    page — a session moved back onto a slot that was mirrored before. The moved session's own page
    wins, and the one it displaces is returned so the caller can archive it rather than leaving it
    behind to shadow a live row's Session ID.
    """
    import json

    with _session_scope(session) as sess:
        row = sess.execute(text("""
            SELECT notion_page_id, notion_pushed FROM planning.planned_sessions WHERE id = :id
        """), {"id": from_row_id}).mappings().first()
        if not row or not row["notion_page_id"]:
            return (None, None)
        page_id, pushed = row["notion_page_id"], row["notion_pushed"]

        destination = sess.execute(text("""
            SELECT notion_page_id FROM planning.planned_sessions WHERE id = :id
        """), {"id": to_row_id}).mappings().first()
        displaced = (destination or {}).get("notion_page_id")
        if displaced == page_id:
            displaced = None

        # The unique index allows one row per page, so release it before claiming it.
        sess.execute(text("""
            UPDATE planning.planned_sessions
            SET notion_page_id = NULL, notion_pushed = NULL, updated_at = now()
            WHERE id = :id
        """), {"id": from_row_id})
        sess.execute(text("""
            UPDATE planning.planned_sessions
            SET notion_page_id = :page_id, notion_pushed = CAST(:pushed AS JSONB),
                notion_synced_at = now(), updated_at = now()
            WHERE id = :id
        """), {"page_id": page_id,
                 "pushed": json.dumps(pushed) if pushed is not None else None,
                 "id": to_row_id})

        # Feedback follows the session too. Clear any on the destination first: the unique
        # (session_id, source) key would otherwise reject the move.
        sess.execute(text("""
            DELETE FROM planning.session_feedback
            WHERE session_id = :to_id AND source IN (
                SELECT source FROM planning.session_feedback WHERE session_id = :from_id
            )
        """), {"to_id": to_row_id, "from_id": from_row_id})
        sess.execute(text("""
            UPDATE planning.session_feedback SET session_id = :to_id WHERE session_id = :from_id
        """), {"to_id": to_row_id, "from_id": from_row_id})

    if displaced:
        log.info("Page %s displaced from row %s by the carried page %s",
                 displaced, to_row_id, page_id)
    return (page_id, displaced)


def revive_planned(plan_id: str, slots, session: Optional[Session] = None) -> int:
    """Bring a retired slot back to 'planned' when the new plan contains it again.

    `save_plan`'s UPSERT deliberately preserves `status`, so a slot retired by an earlier replan
    stays 'moved' even when a session is planned straight back into it — it would read as Moved
    in Notion and drop out of Planned TSS. Only rows with no matched activity are revived, so a
    completed session is never rewritten, and a row whose slot is absent from the new plan keeps
    its 'moved' status because it genuinely is superseded.

    `slots` is an iterable of (day_date, time_of_day, sport). Returns the number revived.
    """
    revived = 0
    with _session_scope(session) as sess:
        for day_date, time_of_day, sport in slots:
            result = sess.execute(text("""
                UPDATE planning.planned_sessions
                SET status = 'planned', varied = FALSE, updated_at = now()
                WHERE plan_id = :plan_id AND day_date = :day_date
                  AND time_of_day = :time_of_day AND sport = :sport
                  AND status = 'moved' AND actual_activity_id IS NULL
            """), {"plan_id": plan_id, "day_date": day_date,
                   "time_of_day": time_of_day, "sport": sport})
            revived += result.rowcount or 0
    if revived:
        log.info("Revived %d retired slot(s) in %s", revived, plan_id)
    return revived


def load_awaiting_proposal(plan_id: str, session: Optional[Session] = None) -> Optional[dict]:
    """The replan proposal awaiting approval for this week, or None.

    Used by the push to decide whether the week's Replan select is the owner's business
    ("Awaiting approval", leave it) or ours to reset to "None". Part 4 builds on it.
    """
    try:
        with _session_scope(session) as sess:
            row = sess.execute(text("""
                SELECT id, plan_id, as_of, proposal, summary, status, created_at
                FROM planning.replan_proposals
                WHERE plan_id = :plan_id AND status = 'awaiting'
                ORDER BY created_at DESC LIMIT 1
            """), {"plan_id": plan_id}).mappings().first()
        return dict(row) if row else None
    except Exception as e:
        if not _is_missing_table(e):
            raise
        log.warning("planning.replan_proposals is missing — run migration 008 (%s)", e)
        return None


def mark_moved(session_ids, session: Optional[Session] = None) -> None:
    """Flag stored rows as 'moved' (their session was relocated by a replan)."""
    ids = [i for i in session_ids if i is not None]
    if not ids:
        return
    with _session_scope(session) as sess:
        sess.execute(text("""
            UPDATE planning.planned_sessions
            SET status = 'moved', updated_at = now()
            WHERE id = ANY(:ids)
        """), {"ids": ids})


def reconcile_status(plan_id: str, as_of: date, session: Optional[Session] = None) -> None:
    """Mark past 'planned' sessions completed/skipped from what's actually in raw.activities.

    Only touches sessions with day_date < as_of and status='planned':
      - workout-backed (swim/bike/run): completed if an activity on that date either carries
        this slot's id tag or — tagless matching, Phase 4 step 2 — is an unclaimed *untagged*
        activity of the same sport. A tag wins when present: [id:p<code>] / [id:pv<code>] where
        code == short_id, or a legacy [plan:] tag matching the session key / library workout id.
        An [id:pv...] tag also flags the session 'varied' (did the session, workout deviated).
        A [custom] tag marks an intentional off-plan activity and never completes a planned
        slot, so swapping in an unrelated activity leaves the planned session honestly 'skipped'.
      - brick: needs both an unclaimed bike and an unclaimed run that date; the bike is recorded
        as the matched activity. Only one of the two → 'skipped'.
      - strength: completed if any activity on that date is a strength type (date+type match,
        no tag needed).
      - rest: completed once the date has passed (the "plan" was to do nothing).

    An activity is only ever claimed by one session: claims start from what this plan already
    recorded, so a second reconcile pass can't hand one activity to a second same-sport slot.
    """
    with _session_scope(session) as sess:
        pending = sess.execute(text("""
            SELECT id, day_date, sport, short_id, session_key, workout_id, is_rest, is_strength
            FROM planning.planned_sessions
            WHERE plan_id = :plan_id AND status = 'planned' AND day_date < :as_of
            ORDER BY day_date, time_of_day
        """), {"plan_id": plan_id, "as_of": as_of}).mappings().all()

        # Activities already spoken for: those stamped on this plan's completed sessions by an
        # earlier run, plus whatever this pass assigns. Per-plan is enough — ISO-week plans don't
        # share dates, so no other plan can be holding an activity from this week.
        claimed: set[str] = {
            str(a) for (a,) in sess.execute(text("""
                SELECT actual_activity_id FROM planning.planned_sessions
                WHERE plan_id = :plan_id AND actual_activity_id IS NOT NULL
            """), {"plan_id": plan_id}).all()
        }

        for row in pending:
            if row["is_rest"]:
                _set_status(sess, row["id"], "completed", None)
                continue

            acts = _activities_on(sess, row["day_date"])
            varied = False

            if row["is_strength"]:
                act_ids = _find_strength_activity(acts, claimed)
            elif row["sport"] == "brick":
                act_ids = _find_brick_activities(acts, row["short_id"], row["session_key"],
                                                 row["workout_id"], claimed)
            else:
                act_ids, varied = _find_matching_activity(
                    acts, row["sport"], row["short_id"], row["session_key"],
                    row["workout_id"], claimed
                )

            if act_ids:
                claimed.update(act_ids)
                _set_status(sess, row["id"], "completed", act_ids[0], varied)
            else:
                _set_status(sess, row["id"], "skipped", None)


def _set_status(sess: Session, row_id: int, status: str, activity_id: Optional[str],
                varied: bool = False) -> None:
    sess.execute(text("""
        UPDATE planning.planned_sessions
        SET status = :status, actual_activity_id = :activity_id, varied = :varied, updated_at = now()
        WHERE id = :id
    """), {"status": status, "activity_id": activity_id, "varied": varied, "id": row_id})


@dataclass(frozen=True)
class _Activity:
    """One raw.activities row, reduced to what matching needs."""

    activity_id: str
    activity_type: str
    sport: Optional[str]          # normalized: swim | bike | run | strength | other
    tag: Optional[ParsedTag]      # parsed planned_workout_id; None when untagged


def _sport_from_type(activity_type: Optional[str]) -> Optional[str]:
    """Normalized sport for an activity whose derived.activity_sport row isn't computed yet."""
    if not activity_type:
        return None
    from tri.ingest.activities import SPORT_MAPPING  # deferred: keeps garmin deps off this import
    mapped = SPORT_MAPPING.get(activity_type.lower())
    return mapped[0] if mapped else None


def _activities_on(sess: Session, day: date) -> list[_Activity]:
    """Every activity on `day`, earliest first, with its sport and parsed tag resolved."""
    rows = sess.execute(text("""
        SELECT a.activity_id, a.activity_type, a.planned_workout_id, s.sport
        FROM raw.activities a
        LEFT JOIN derived.activity_sport s ON s.activity_id = a.activity_id
        WHERE DATE(a.start_time_local) = :day
        ORDER BY a.start_time_local
    """), {"day": day}).mappings().all()
    return [
        _Activity(
            activity_id=str(r["activity_id"]),
            activity_type=r["activity_type"],
            sport=r["sport"] or _sport_from_type(r["activity_type"]),
            tag=interpret_stored(r["planned_workout_id"]),
        )
        for r in rows
    ]


def _tag_identifies_slot(
    act: _Activity, short_id: Optional[str], legacy_keys: set[str]
) -> Optional[bool]:
    """Whether `act`'s tag names this slot; returns the varied flag, or None for no match.

    A tag identifies the slot when it is:
      - an [id:p<code>] / [id:pv<code>] tag whose code equals this slot's short_id — the current
        form; pv additionally means the workout was varied;
      - a legacy [plan:<key>] tag matching the session key or library workout_id.
    A [custom] tag is intentional off-plan and never completes a planned slot.
    """
    parsed = act.tag
    if parsed is None or parsed.kind == "custom":
        return None
    if parsed.kind in ("planned", "variant") and short_id and parsed.code == short_id:
        return parsed.varied
    if parsed.kind == "legacy" and parsed.legacy_key in legacy_keys:
        return False
    return None


def _find_matching_activity(
    acts: list[_Activity], sport: str, short_id: Optional[str], session_key: Optional[str],
    workout_id: Optional[str], claimed: set[str]
) -> tuple[list[str], bool]:
    """Return ([activity_id], varied) for the activity that completes this slot, or ([], False).

    Tag first: an unclaimed activity whose tag names this slot wins outright, wherever it sits
    in the day. Failing that, tagless matching takes the earliest unclaimed *untagged* activity
    of the same sport — the Phase 4 step 2 rule that removes the need to paste a tag at all.

    Only untagged activities are eligible for the tagless pass. A tag that names some other slot
    (or [custom]) is the athlete having already said what that activity was, so this slot can't
    poach it.
    """
    legacy_keys = {t for t in (session_key, workout_id) if t is not None}

    for act in acts:
        if act.activity_id in claimed:
            continue
        varied = _tag_identifies_slot(act, short_id, legacy_keys)
        if varied is not None:
            return [act.activity_id], varied

    untagged = _first_untagged(acts, sport, claimed)
    return ([untagged], False) if untagged else ([], False)


def _first_untagged(acts: list[_Activity], sport: str, claimed: set[str]) -> Optional[str]:
    """The earliest unclaimed, untagged activity of `sport` on the day."""
    for act in acts:
        if act.activity_id in claimed or act.tag is not None:
            continue
        if act.sport == sport:
            return act.activity_id
    return None


def _find_brick_activities(
    acts: list[_Activity], short_id: Optional[str], session_key: Optional[str],
    workout_id: Optional[str], claimed: set[str]
) -> list[str]:
    """Activity ids completing a brick slot: a tagged match, or else both a bike and a run.

    A brick is only done if both legs are: a lone ride (or a lone run) leaves the slot 'skipped'.
    Both activities are claimed; the bike is returned first, so it's the one recorded as the
    matched activity.
    """
    legacy_keys = {t for t in (session_key, workout_id) if t is not None}
    for act in acts:
        if act.activity_id in claimed:
            continue
        if _tag_identifies_slot(act, short_id, legacy_keys) is not None:
            return [act.activity_id]

    bike = _first_untagged(acts, "bike", claimed)
    run = _first_untagged(acts, "run", claimed | ({bike} if bike else set()))
    return [bike, run] if bike and run else []


def _find_strength_activity(acts: list[_Activity], claimed: set[str]) -> list[str]:
    """The first unclaimed strength-type activity on the day (date+type match, tag ignored)."""
    for act in acts:
        if act.activity_id in claimed:
            continue
        if act.activity_type and act.activity_type.lower() in STRENGTH_ACTIVITY_TYPES:
            return [act.activity_id]
    return []