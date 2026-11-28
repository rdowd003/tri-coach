"""Run/swim pace targets render in the unit of the target, with offsets collapsed.

Regression for the '4:05 + 0:15/mi' bug: {threshold_pace} is stored per-km but was printed
verbatim in front of a /mi suffix.
"""

from pathlib import Path

import pytest

from tri.library.loader import load_library
from tri.library.schema import Target
from tri.planner.renderer import _eval_pace_expr, _format_target, format_structure_plain

PROJECT_ROOT = Path(__file__).parent.parent

# 245 sec/km threshold -> 394 sec/mi = 6:34/mi; CSS 110 sec/100 = 1:50
CONFIG = {"thresholds": {
    "ftp_w": 220, "css_pace_sec_per_100m": 110, "threshold_run_pace_sec_per_km": 245,
}}


@pytest.mark.parametrize("value,ttype,expected", [
    ("{threshold_pace}", "pace_per_mile", "6:34/mi"),
    ("{threshold_pace} + 0:15", "pace_per_mile", "6:49/mi"),
    ("{threshold_pace} - 0:20", "pace_per_mile", "6:14/mi"),
    ("{threshold_run_pace_mi}", "pace_per_mile", "6:34/mi"),
    ("{threshold_pace}", "pace_per_km", "4:05/km"),
    ("{threshold_pace} + 0:15", "pace_per_km", "4:20/km"),
    ("{easy_pace}", "pace_per_mile", "8:04/mi"),
    ("{easy_pace} + 0:30", "pace_per_mile", "8:34/mi"),
    ("{css_pace}", "pace_per_100", "1:50/100"),
    ("{css_pace} - 3", "pace_per_100", "1:47/100"),
    ("{ftp} * 0.90", "ftp_pct", "198"),
])
def test_target_renders_in_its_own_unit(value, ttype, expected):
    assert _format_target(Target(type=ttype, value=value), CONFIG) == expected


def test_eval_pace_expr_ignores_non_pace_strings():
    assert _eval_pace_expr("220 * 0.9") is None
    assert _eval_pace_expr("6:34") is None
    assert _eval_pace_expr("0:10 - 0:20") is None


def test_no_library_run_or_swim_target_leaves_an_unresolved_offset():
    """Every rendered pace line in the library is a single pace, never 'X + Y/unit'."""
    library = load_library(PROJECT_ROOT / "library")
    for w in library.values():
        if w.sport not in ("run", "swim", "brick", "bike"):
            continue
        text = format_structure_plain(w, CONFIG)
        for line in text.splitlines():
            assert " + 0:" not in line and " - 0:" not in line, f"{w.id}: {line}"
            assert "{" not in line, f"{w.id}: unresolved placeholder in {line}"
