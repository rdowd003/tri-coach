"""Tests for tri.planner.ids — slot codes, checksum, and tag parsing (pure, no DB)."""

from __future__ import annotations

from tri.planner.ids import (
    CODE_LEN,
    CUSTOM_SENTINEL,
    is_valid_code,
    parse_tag,
    slot_code,
)


def test_slot_code_is_deterministic():
    a = slot_code("2026-W27", "wednesday", "swim")
    b = slot_code("2026-W27", "wednesday", "swim")
    assert a == b and len(a) == CODE_LEN


def test_slot_code_case_insensitive_on_inputs():
    assert slot_code("2026-w27", "Wednesday", "Swim") == slot_code("2026-W27", "wednesday", "swim")


def test_slot_code_differs_by_slot():
    base = slot_code("2026-W27", "wednesday", "swim")
    assert base != slot_code("2026-W27", "wednesday", "bike")   # sport
    assert base != slot_code("2026-W27", "thursday", "swim")    # day
    assert base != slot_code("2026-W28", "wednesday", "swim")   # week


def test_code_uses_unambiguous_alphabet():
    code = slot_code("2026-W27", "monday", "bike")
    assert not (set(code) & set("01loi"))  # none of the ambiguous chars appear


def test_checksum_catches_single_char_typo():
    code = slot_code("2026-W27", "wednesday", "swim")
    assert is_valid_code(code)
    # flip one body character -> should fail the check
    bad = ("2" if code[0] != "2" else "3") + code[1:]
    assert not is_valid_code(bad)


def test_is_valid_code_rejects_wrong_length():
    assert not is_valid_code("abc")
    assert not is_valid_code(slot_code("2026-W27", "monday", "run") + "x")


def test_parse_planned_and_variant():
    code = slot_code("2026-W27", "wednesday", "swim")
    p = parse_tag(f"[id:p{code}] felt strong")
    assert p.kind == "planned" and p.code == code and p.varied is False

    pv = parse_tag(f"warmup was short [id:pv{code}]")
    assert pv.kind == "variant" and pv.code == code and pv.varied is True


def test_parse_custom_and_legacy_and_none():
    assert parse_tag("[custom] free swim").kind == "custom"
    legacy = parse_tag("[plan:2026-w27-wednesday-swim]")
    assert legacy.kind == "legacy" and legacy.legacy_key == "2026-w27-wednesday-swim"
    assert parse_tag("no tag here") is None
    assert parse_tag(None) is None


def test_id_tag_wins_over_custom():
    code = slot_code("2026-W27", "monday", "bike")
    # both present: the specific id tag takes precedence
    assert parse_tag(f"[id:p{code}] and also [custom]").kind == "planned"


def test_custom_sentinel_value_is_stable():
    # plan_store / ingest rely on this exact value; guard against accidental change.
    assert CUSTOM_SENTINEL == "__custom_workout__"
