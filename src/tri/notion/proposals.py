"""A replan the owner hasn't approved yet.

Nothing here writes to `planning.planned_sessions`. A proposal is the arrangement `build_week`
produced, stored whole in `planning.replan_proposals` with three pieces of bookkeeping:

* **trigger signature** — what provoked it (skipped slots, requested moves). A proposal the owner
  discarded must not come straight back, so the same signature is not proposed twice.
* **baseline** — a hash of the plan it was computed against. If the plan moved underneath, the
  proposal is stale and is discarded rather than applied to a week it no longer fits.
* **texts** — the plain-words line written into each affected row's `Proposed change`, keyed by
  Notion page id so it can be cleared again whatever happens to the session rows.

The arrangement is stored rather than recomputed at approval time: approving replays the decision
the owner saw, not a fresh one computed on volume that has since moved.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import date
from typing import Iterable, Optional

from tri.logging_setup import get_logger

log = get_logger(__name__)

STATUS_AWAITING = "awaiting"
STATUS_APPLIED = "applied"
STATUS_DISCARDED = "discarded"

_DAY_ABBREV = {
    0: "Mon", 1: "Tue", 2: "Wed", 3: "Thu", 4: "Fri", 5: "Sat", 6: "Sun",
}


# === signatures ===

def trigger_signature(skipped_keys: Iterable[str], moves: Iterable[tuple]) -> str:
    """Stable id for *why* a proposal exists: which slots were skipped, which moves were asked.

    Compared against the last discarded proposal, so rejecting a proposal doesn't invite the
    same one back on the next sync. Adding a new skip or changing a requested date changes the
    signature and a fresh proposal becomes fair game.
    """
    parts = sorted(f"skip:{k}" for k in skipped_keys if k)
    parts += sorted(f"move:{k}->{d.isoformat()}" for k, d in moves if k and d)
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


def baseline_hash(stored_sessions: Iterable) -> str:
    """Hash of the plan a proposal was computed against: slot, date, workout, status."""
    parts = sorted(
        f"{s.session_key}:{s.day_date.isoformat()}:{s.workout_id or '-'}:{s.status}"
        for s in stored_sessions
    )
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


# === serialisation ===

def serialize_session(session) -> dict:
    """PlannedSession -> JSON. Only what's needed to rebuild the slot."""
    return {
        "day": session.day,
        "day_date": session.day_date.isoformat(),
        "time_of_day": session.time_of_day,
        "sport": session.sport,
        "workout_id": session.workout.id if session.workout else None,
        "strength_class": session.strength_class,
        "is_strength": session.is_strength,
        "is_test": session.is_test,
        "is_race_sim": session.is_race_sim,
        "is_rest": session.is_rest,
        "note": session.note,
    }


def deserialize_session(payload: dict, workout_lookup: dict):
    """JSON -> PlannedSession, resolving the library workout."""
    from tri.planner.scheduler import PlannedSession

    workout_id = payload.get("workout_id")
    return PlannedSession(
        day=payload["day"],
        day_date=date.fromisoformat(payload["day_date"]),
        time_of_day=payload["time_of_day"],
        sport=payload["sport"],
        workout=workout_lookup.get(workout_id) if workout_id else None,
        is_strength=payload.get("is_strength", False),
        strength_class=payload.get("strength_class"),
        is_test=payload.get("is_test", False),
        is_race_sim=payload.get("is_race_sim", False),
        note=payload.get("note"),
        is_rest=payload.get("is_rest", False),
    )


# === the words the owner reads ===

def _day_label(value: date) -> str:
    return f"{_DAY_ABBREV[value.weekday()]} {value.month:02d}/{value.day:02d}"


def move_text(new_date: date, strength_conflict: Optional[str] = None) -> str:
    text = f"Move to {_day_label(new_date)}"
    if strength_conflict:
        text += f" — drops {strength_conflict}"
    return text


def drop_text() -> str:
    return "Drop"


def swap_text(workout_name: str) -> str:
    return f"Swap to {workout_name}"


# === the proposal ===

@dataclass
class Proposal:
    """What gets stored, plus what the caller needs to act on it."""

    plan_id: str
    as_of: date
    sessions: list = field(default_factory=list)       # serialized arrangement
    texts: dict = field(default_factory=dict)          # page_id -> proposed change
    move_resets: dict = field(default_factory=dict)    # page_id -> plan date (ISO) to restore
    carries: list = field(default_factory=list)        # old session_key -> new slot
    additions: list = field(default_factory=list)      # labels with no row to write on
    changed_dates: list = field(default_factory=list)  # ISO days the proposal would alter
    signature: str = ""
    baseline: str = ""
    # Hash of the plan this proposal *produced*, written when it is applied. An applied proposal
    # suppresses a rebuild for the same triggers only while the plan still matches it; if the
    # plan has moved since, the same request deserves a fresh proposal.
    applied_baseline: str = ""
    summary: str = ""

    @property
    def is_empty(self) -> bool:
        """No change to propose. A proposal with an empty diff is noise, not information."""
        return not (self.texts or self.additions or self.carries)

    def to_json(self) -> dict:
        return {
            "sessions": self.sessions,
            "texts": self.texts,
            "move_resets": self.move_resets,
            "carries": self.carries,
            "additions": self.additions,
            "changed_dates": self.changed_dates,
            "signature": self.signature,
            "baseline": self.baseline,
            "applied_baseline": self.applied_baseline,
            "summary": self.summary,
        }

    @classmethod
    def from_row(cls, row: dict) -> "Proposal":
        payload = row.get("proposal") or {}
        return cls(
            plan_id=row["plan_id"],
            as_of=row["as_of"],
            sessions=payload.get("sessions", []),
            texts=payload.get("texts", {}),
            move_resets=payload.get("move_resets", {}),
            carries=payload.get("carries", []),
            additions=payload.get("additions", []),
            changed_dates=payload.get("changed_dates", []),
            signature=payload.get("signature", ""),
            baseline=payload.get("baseline", ""),
            applied_baseline=payload.get("applied_baseline", ""),
            summary=payload.get("summary", row.get("summary") or ""),
        )

    def touches_past_day(self, today: date) -> bool:
        """True when the proposal would alter a day that is already past.

        Only the days it *changes* count. The stored arrangement covers the whole week, so
        checking every session would make a Tuesday sync discard a proposal that merely
        rearranges the weekend. Age alone is not staleness: a proposal computed yesterday that
        only touches today onwards still applies.
        """
        return any(date.fromisoformat(d) < today for d in self.changed_dates)


def strength_conflict_label(stored_sessions: list, target_date: date) -> Optional[str]:
    """The strength class already on `target_date`, if any.

    Pinning a session onto a strength day makes `_drop_unplaceable` discard the strength slot,
    because a locked anchor owns the day. Strength classes are configured, not negotiable, so the
    owner is told when a move would cost one.
    """
    for s in stored_sessions:
        if s.day_date == target_date and s.is_strength:
            return f"Strength · {(s.strength_class or 'strength').replace('_', ' ').title()}"
    return None


def diff_slots(old: list, new: list, as_of: date) -> dict:
    """Compare a stored plan with a proposed one, keyed on (day, time_of_day, sport).

    Two differences from `replan.diff_plans`, both of which caused the 2026-W49 incident:

    * **Superseded rows are excluded.** A `moved` row is history. Left in, the already-moved
      `sat pm run` made a session pinned to Saturday look like a workout swap on a live slot, so
      no relocation was detected and the Notion page never followed the session.
    * **The slot is part of the key.** `planned_sessions` is unique on
      `(plan_id, day_date, time_of_day, sport)`, so `wed pm` → `wed am` is a *new row*. Keyed
      without the slot, that relocation is invisible: nothing is carried, nothing is retired, and
      the push then finds the old row's page by its shared `short_id`.

    Returns moved / added / dropped / swapped. A dropped and an added session carrying the same
    workout are paired as a move.
    """
    live = [s for s in old
            if s.day_date >= as_of and not s.is_rest and s.status != "moved"]
    old_map = {(s.day, s.time_of_day, s.sport): s for s in live}
    new_map = {(s.day, s.time_of_day, s.sport): s for s in new
               if s.day_date >= as_of and not s.is_rest}

    def wid(session):
        if hasattr(session, "workout_id"):
            return session.workout_id
        return session.workout.id if session.workout else None

    added = [new_map[k] for k in new_map if k not in old_map]
    dropped = [old_map[k] for k in old_map if k not in new_map]
    swapped = [(old_map[k], new_map[k]) for k in new_map
               if k in old_map and wid(new_map[k]) != wid(old_map[k])]

    # Same workout gone from one slot and arrived in another: a relocation, not a drop plus an add.
    moved = []
    for arrival in list(added):
        match = next((d for d in dropped
                      if wid(d) and wid(d) == wid(arrival) and d.sport == arrival.sport), None)
        if match is not None:
            moved.append((match, arrival))
            added.remove(arrival)
            dropped.remove(match)

    return {"moved": moved, "added": added, "dropped": dropped, "swapped": swapped}


def slot_label(session) -> str:
    """'Wed pm' — for wording a relocation that only changed the slot."""
    day = _DAY_ABBREV[session.day_date.weekday()]
    slot = session.time_of_day
    return f"{day} {slot}" if slot in ("am", "pm") else day


def summarize(counts: dict, additions: list) -> str:
    """One line for the Weeks `Sync result`. Additions are named: no Notion row carries them yet,
    so this line is the only place the owner sees what a proposal would add."""
    parts = [f"{n} {name}" for name, n in counts.items() if n and name != "added"]
    if additions:
        parts.append("added: " + " / ".join(additions))
    return ", ".join(parts) or "no change"


def build(
    plan_id: str,
    monday: date,
    as_of: date,
    stored: list,
    moves: list,
    library: dict,
    athlete_config: dict,
    recent_volume: dict,
) -> Proposal:
    """Compute a replan for one week and describe it. Writes nothing.

    `moves` is a list of (StoredSession, new_date) the owner asked for in Notion. Each is pinned
    on its new day through `build_week`'s `locked_sessions`, which does hold future sessions in
    place — alongside the completed ones, which are locked for the usual reason.
    """
    from tri.commands.replan import _reconstruct, available_days_from, remaining_targets
    from tri.commands.plan_week import a_race_date_from
    from tri.planner.periodizer import plan_week as periodize_week
    from tri.planner.scheduler import build_week
    import dataclasses

    move_by_id = {s.id: new_date for s, new_date in moves}

    locked = []
    if moves:
        # A move request moves one session. Everything else is locked to its day, slot and
        # workout, or `build_week` re-selects the week — and `selector._score` adds a random
        # tiebreak, so unrelated sessions change workout for no reason (2026-W49).
        for session in stored:
            if (session.id in move_by_id or session.is_rest
                    or session.status in ("moved", "skipped")
                    or session.day_date < as_of):
                continue
            locked.append(_reconstruct(session, library))
    else:
        for session in stored:
            if session.status == "completed":
                locked.append(_reconstruct(session, library))
    for session, new_date in moves:
        pinned = _reconstruct(session, library)
        slot = pin_slot([s for s in stored if s.id != session.id], new_date)
        locked.append(dataclasses.replace(
            pinned, day=_weekday_name(new_date), day_date=new_date, time_of_day=slot,
            note="Moved in Notion",
        ))

    full_targets = periodize_week(
        today=monday, a_race_date=a_race_date_from(athlete_config),
        has_thresholds=all(
            (athlete_config.get("thresholds", {}) or {}).get(k) is not None
            for k in ("css_last_tested", "ftp_last_tested", "threshold_run_last_tested")
        ),
        volume_scale=athlete_config.get("volume_scale", 1.0),
        recent_volume=recent_volume,
    )
    targets = remaining_targets(full_targets, locked)

    new_plan = build_week(
        today=monday, targets=targets, library=list(library.values()),
        athlete_config=athlete_config, recent_volume=recent_volume,
        as_of=as_of, locked_sessions=locked,
        available_days=available_days_from(athlete_config, [], []),
    )
    diff = diff_slots(stored, new_plan.sessions, as_of)

    proposal = Proposal(
        plan_id=plan_id, as_of=as_of,
        sessions=[serialize_session(s) for s in new_plan.sessions],
        signature=trigger_signature(
            [s.session_key for s in stored if s.status == "skipped"],
            [(s.session_key, d) for s, d in moves],
        ),
        baseline=baseline_hash(stored),
    )

    counts = {"moved": 0, "dropped": 0, "swapped": 0, "added": 0}
    changed_dates: set = set()

    for old, new in diff["moved"]:
        if old.notion_page_id:
            if new.day_date == old.day_date:
                # Same day, different slot: "Move to Thu 12/03" would read as no change at all.
                proposal.texts[old.notion_page_id] = f"Move to {slot_label(new)}"
            else:
                conflict = strength_conflict_label(
                    [s for s in stored if s.id != old.id], new.day_date
                )
                proposal.texts[old.notion_page_id] = move_text(new.day_date, conflict)
            if old.id in move_by_id:
                # The owner's own move: its row already shows the new date in Notion.
                proposal.move_resets[old.notion_page_id] = old.day_date.isoformat()
        proposal.carries.append({
            # The row id is the only unambiguous handle: session_key is plan_id-day-sport, so
            # two rows on the same day in different slots share it, and resolving by key picked
            # the wrong row — moving the wrong page (2026-W49 round trip).
            "from_session_id": old.id,
            "from_session_key": old.session_key,
            "from_time_of_day": old.time_of_day,
            "to_day": new.day, "to_day_date": new.day_date.isoformat(),
            "to_time_of_day": new.time_of_day, "to_sport": new.sport,
        })
        changed_dates.update({old.day_date.isoformat(), new.day_date.isoformat()})
        counts["moved"] += 1

    for old in diff["dropped"]:
        if old.notion_page_id:
            proposal.texts[old.notion_page_id] = drop_text()
        changed_dates.add(old.day_date.isoformat())
        counts["dropped"] += 1

    for old, new in diff["swapped"]:
        if old.notion_page_id and new.workout:
            proposal.texts[old.notion_page_id] = swap_text(new.workout.name)
        changed_dates.add(old.day_date.isoformat())
        counts["swapped"] += 1

    for new in diff["added"]:
        label = f"{slot_label(new)} {new.sport}"
        if new.workout:
            label += f" · {new.workout.name}"
        proposal.additions.append(label)
        changed_dates.add(new.day_date.isoformat())
        counts["added"] += 1

    # A move the owner asked for that the rearrangement didn't honour still needs its row put
    # back, or Notion keeps showing a date the plan will never have.
    honoured = {old.id for old, _ in diff["moved"]}
    for session, _new_date in moves:
        if session.id not in honoured and session.notion_page_id:
            proposal.move_resets[session.notion_page_id] = session.day_date.isoformat()

    changed_dates.update(proposal.move_resets.values())
    proposal.changed_dates = sorted(changed_dates)
    proposal.summary = summarize(counts, proposal.additions)
    return proposal


def apply(proposal: Proposal, monday: date, library: dict, athlete_config: dict,
          recent_volume: dict, output_dir=None) -> dict:
    """Write an approved proposal to the plan. Returns what it did.

    The arrangement is replayed from storage, not recomputed: the owner approved what they saw.
    Each moved session's Notion page follows it to the new row, so the owner's notes and RPE stay
    attached and no second page appears.
    """
    from tri.commands.plan_week import retire_stale_sessions
    from tri.planner import plan_store
    from tri.planner.periodizer import plan_week as periodize_week
    from tri.planner.scheduler import WeekPlan

    sessions = [deserialize_session(s, library) for s in proposal.sessions]

    # Targets are recomputed for the markdown header only; the arrangement itself is replayed.
    from tri.commands.plan_week import a_race_date_from

    targets = periodize_week(
        today=monday, a_race_date=a_race_date_from(athlete_config),
        has_thresholds=all(
            (athlete_config.get("thresholds", {}) or {}).get(k) is not None
            for k in ("css_last_tested", "ftp_last_tested", "threshold_run_last_tested")
        ),
        volume_scale=athlete_config.get("volume_scale", 1.0),
        recent_volume=recent_volume,
    )
    plan = WeekPlan(week_of=monday, targets=targets, sessions=sessions)

    rows_before = plan_store.load_plan(proposal.plan_id)
    before_by_id = {s.id: s for s in rows_before}
    # Keyed on the slot as well: session_key alone is ambiguous when a day holds two sessions of
    # one sport, and `load_plan` orders am before pm, so the later row silently won.
    before_by_slot = {(s.session_key, s.time_of_day): s for s in rows_before}
    plan_store.save_plan(plan)

    # A slot retired by an earlier replan keeps status='moved' through the UPSERT (which
    # preserves tracking columns on purpose), so a session planned back into it would read as
    # Moved in Notion and drop out of Planned TSS.
    revived = plan_store.revive_planned(
        proposal.plan_id, [(s.day_date, s.time_of_day, s.sport) for s in sessions]
    )

    after = plan_store.load_plan(proposal.plan_id)
    by_slot = {(s.day, s.time_of_day, s.sport): s for s in after}

    carried, displaced = [], []
    for carry in proposal.carries:
        old = before_by_id.get(carry.get("from_session_id"))
        if old is None:
            old = before_by_slot.get(
                (carry.get("from_session_key"), carry.get("from_time_of_day"))
            )
        new = by_slot.get((carry["to_day"], carry["to_time_of_day"], carry["to_sport"]))
        if old is None or new is None or old.id == new.id:
            continue
        page_id, displaced_page = plan_store.carry_notion_link(old.id, new.id)
        if page_id:
            carried.append(page_id)
        if displaced_page:
            displaced.append(displaced_page)

    retired = retire_stale_sessions(proposal.plan_id, plan)

    files = []
    if output_dir is not None:
        from tri.planner.renderer import write_plan_to_disk

        files = write_plan_to_disk(plan, athlete_config, output_dir)

    return {
        "sessions_written": len(sessions),
        "pages_carried": carried,
        "pages_displaced": displaced,
        "revived": revived,
        "retired": retired,
        "files": len(files),
        # What the plan looks like now. Stored on the proposal so a later run can tell whether
        # the plan still matches what this proposal produced.
        "applied_baseline": baseline_hash(plan_store.load_plan(proposal.plan_id)),
    }


def _weekday_name(value: date) -> str:
    from tri.planner.scheduler import DAYS

    return DAYS[value.weekday()]


def pin_slot(stored_sessions: list, target_date: date) -> str:
    """Which slot a pinned session should take on its new day.

    `pm` when the day already holds a session, so a strength class (or anything else) isn't
    displaced by the pin; `am` otherwise.
    """
    taken = {s.time_of_day for s in stored_sessions if s.day_date == target_date}
    return "pm" if taken and "pm" not in taken else "am"
