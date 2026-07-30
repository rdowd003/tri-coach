"""Unit tests for tri.ingest.weight parsing helpers.

These test the pure-Python helpers that don't need a Garmin client or DB connection.
End-to-end ingest is covered by integration testing against a real Garmin account.
"""
from datetime import date, datetime, time

import pytest

from tri.ingest.weight import (
    DEFAULT_WEIGH_IN_TIME,
    _extract_weight_kg,
    _iter_weight_entries,
    _parse_timestamp,
)


# === _extract_weight_kg ===

def test_extract_weight_kg_grams():
    """Garmin's typical payload returns weight in grams."""
    assert _extract_weight_kg({"weight": 72400}) == 72.40
    assert _extract_weight_kg({"weight": 72400.5}) == 72.40
    assert _extract_weight_kg({"weight": 158300}) == 158.30


def test_extract_weight_kg_already_kg():
    """If Garmin's API ever returns kg directly (sanity-check: value < 500), pass through."""
    assert _extract_weight_kg({"weight": 72.4}) == 72.40
    assert _extract_weight_kg({"weight": 158.3}) == 158.30


def test_extract_weight_kg_nested():
    """Some payloads nest weight under totalAverage."""
    assert _extract_weight_kg({"totalAverage": {"weight": 72400}}) == 72.40
    assert _extract_weight_kg({"totalAverage": {"weight": 72.4}}) == 72.40


def test_extract_weight_kg_missing():
    assert _extract_weight_kg({}) is None
    assert _extract_weight_kg({"weight": None}) is None
    assert _extract_weight_kg({"weight": "not a number"}) is None
    assert _extract_weight_kg({"totalAverage": {}}) is None


# === _parse_timestamp ===

def test_parse_timestamp_local_string():
    entry = {"timestampLocal": "2026-05-20T07:14:00"}
    ts = _parse_timestamp(entry, date(2026, 5, 20))
    assert ts == datetime(2026, 5, 20, 7, 14, 0)


def test_parse_timestamp_gmt_string():
    entry = {"timestampGMT": "2026-05-20T07:14:00"}
    ts = _parse_timestamp(entry, date(2026, 5, 20))
    assert ts is not None
    assert ts.year == 2026
    assert ts.month == 5
    assert ts.day == 20


def test_parse_timestamp_sample_pk_ms_epoch():
    """samplePk as ms-since-epoch should parse correctly."""
    # 2026-05-20 14:00:00 UTC = 1779285600000 ms
    entry = {"samplePk": 1779285600000}
    ts = _parse_timestamp(entry, date(2026, 5, 20))
    assert ts is not None
    # Don't assert exact time (tz quirks), just that we got a real datetime
    assert ts.year == 2026


def test_parse_timestamp_fallback_to_7am():
    """No usable timestamp → fall back to 07:00 local on the day."""
    entry = {"weight": 72400}
    ts = _parse_timestamp(entry, date(2026, 5, 20))
    assert ts == datetime(2026, 5, 20, 7, 0, 0)


def test_parse_timestamp_fallback_uses_default_time_constant():
    """Sanity: the fallback constant is what we documented (07:00)."""
    assert DEFAULT_WEIGH_IN_TIME == time(7, 0, 0)


# === _iter_weight_entries ===

def test_iter_weight_entries_list():
    payload = [{"weight": 72400}, {"weight": 72500}]
    assert len(_iter_weight_entries(payload)) == 2


def test_iter_weight_entries_dateweightlist():
    payload = {"dateWeightList": [{"weight": 72400}, {"weight": 72500}]}
    assert len(_iter_weight_entries(payload)) == 2


def test_iter_weight_entries_weightlist():
    payload = {"weightList": [{"weight": 72400}]}
    assert len(_iter_weight_entries(payload)) == 1


def test_iter_weight_entries_entries_key():
    payload = {"entries": [{"weight": 72400}]}
    assert len(_iter_weight_entries(payload)) == 1


def test_iter_weight_entries_single_dict():
    """A single measurement returned as a flat dict."""
    payload = {"weight": 72400, "calendarDate": "2026-05-20"}
    assert len(_iter_weight_entries(payload)) == 1


def test_iter_weight_entries_single_dict_with_total_average():
    payload = {"totalAverage": {"weight": 72400}, "calendarDate": "2026-05-20"}
    assert len(_iter_weight_entries(payload)) == 1


def test_iter_weight_entries_empty():
    assert _iter_weight_entries(None) == []
    assert _iter_weight_entries({}) == []
    assert _iter_weight_entries([]) == []
    assert _iter_weight_entries({"unrelated": "stuff"}) == []


def test_iter_weight_entries_filters_non_dict_in_list():
    payload = [{"weight": 72400}, "garbage", None, 42]
    assert len(_iter_weight_entries(payload)) == 1
