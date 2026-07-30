"""Session id codes and activity-tag parsing.

Pure + deterministic — no DB, no I/O — so it can be unit-tested in isolation.

Two things live here:

1. `slot_code(plan_id, day, sport)` → a short, stable, typo-detectable code for a plan slot.
   It's derived (hashed) from the slot, so re-rendering the same week yields the same code.
   The code is 6 body characters from an unambiguous alphabet (no 0/1/l/o/i) plus a 7th
   check character, so a single fat-finger is *detectable* rather than silently landing on a
   different real code.

2. `parse_tag(token)` → interpret the text a user pastes into a Garmin activity note. Tags:
     [id:p<code>]    activity_id  -> did the planned session exactly            (kind='planned')
     [id:pv<code>]   activity_id  -> did the planned session, workout varied    (kind='variant')
     [custom]                     -> did an intentional off-plan session         (kind='custom')
     [plan:<key>]                 -> legacy tag (session key or library id)       (kind='legacy')
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Optional

# Unambiguous base-31 alphabet: digits 2-9 and lowercase letters minus l, o, i.
ALPHABET = "23456789abcdefghjkmnpqrstuvwxyz"
_BASE = len(ALPHABET)
_INDEX = {c: i for i, c in enumerate(ALPHABET)}

BODY_LEN = 6            # hashed body characters
CODE_LEN = BODY_LEN + 1  # + 1 check character


def _check_char(body: str) -> str:
    """Position-weighted checksum over the body -> one alphabet character."""
    total = sum((i + 1) * _INDEX[c] for i, c in enumerate(body))
    return ALPHABET[total % _BASE]


def slot_code(plan_id: str, day: str, sport: str) -> str:
    """Deterministic 7-char code for a plan slot. Stable across re-renders of the same slot."""
    seed = f"{plan_id.lower()}|{day.lower()}|{sport.lower()}"
    digest = hashlib.sha256(seed.encode()).digest()
    num = int.from_bytes(digest[:8], "big")
    body_chars = []
    for _ in range(BODY_LEN):
        num, rem = divmod(num, _BASE)
        body_chars.append(ALPHABET[rem])
    body = "".join(body_chars)
    return body + _check_char(body)


def is_valid_code(code: str) -> bool:
    """True if `code` is a well-formed 7-char code with a correct check character."""
    if not code or len(code) != CODE_LEN:
        return False
    if any(c not in _INDEX for c in code):
        return False
    body, check = code[:BODY_LEN], code[BODY_LEN]
    return _check_char(body) == check


# [id:<token>] — token is (pv|p)<7-char code>. Case-insensitive; the code alphabet is lowercase.
ID_TAG_RE = re.compile(r"\[id:(pv|p)([" + ALPHABET + r"]{" + str(CODE_LEN) + r"})\]", re.IGNORECASE)
# [plan:<key>] — legacy tag (session key or library id).
PLAN_TAG_RE = re.compile(r"\[plan:([a-z0-9_\-]+)\]", re.IGNORECASE)
# [custom] — intentional off-plan session.
CUSTOM_TAG_RE = re.compile(r"\[custom\]", re.IGNORECASE)

CUSTOM_SENTINEL = "__custom_workout__"


@dataclass(frozen=True)
class ParsedTag:
    kind: str                      # 'planned' | 'variant' | 'custom' | 'legacy'
    code: Optional[str] = None     # slot code for planned/variant
    legacy_key: Optional[str] = None  # session key / library id for legacy
    varied: bool = False


def parse_tag(notes: Optional[str]) -> Optional[ParsedTag]:
    """Parse the first recognized tag in `notes`. Precedence: [id:] > [plan:] > [custom]."""
    if not notes:
        return None
    m = ID_TAG_RE.search(notes)
    if m:
        prefix = m.group(1).lower()
        code = m.group(2).lower()
        if prefix == "pv":
            return ParsedTag(kind="variant", code=code, varied=True)
        return ParsedTag(kind="planned", code=code)
    m = PLAN_TAG_RE.search(notes)
    if m:
        return ParsedTag(kind="legacy", legacy_key=m.group(1).lower())
    if CUSTOM_TAG_RE.search(notes):
        return ParsedTag(kind="custom")
    return None


def stored_value(parsed: Optional[ParsedTag]) -> Optional[str]:
    """Serialize a ParsedTag to the string kept in raw.activities.planned_workout_id."""
    if parsed is None:
        return None
    if parsed.kind == "custom":
        return CUSTOM_SENTINEL
    if parsed.kind in ("planned", "variant"):
        return ("pv" if parsed.varied else "p") + parsed.code
    return parsed.legacy_key  # legacy


_STORED_CODE_RE = re.compile(r"^(pv|p)([" + ALPHABET + r"]{" + str(CODE_LEN) + r"})$")


def interpret_stored(stored: Optional[str]) -> Optional[ParsedTag]:
    """Interpret the bracketless value stored in raw.activities.planned_workout_id.

    Inverse of stored_value: a p/pv code (checksum-valid) → planned/variant, the custom
    sentinel → custom, anything else → a legacy session key / library id.
    """
    if stored is None:
        return None
    if stored == CUSTOM_SENTINEL:
        return ParsedTag(kind="custom")
    m = _STORED_CODE_RE.match(stored)
    if m and is_valid_code(m.group(2)):
        if m.group(1) == "pv":
            return ParsedTag(kind="variant", code=m.group(2), varied=True)
        return ParsedTag(kind="planned", code=m.group(2))
    return ParsedTag(kind="legacy", legacy_key=stored)
