"""Tests for TSS computation. Pure functions, no DB required."""

import pytest

from tri.metrics.tss import (
    AthleteThresholds,
    compute_tss_for_activity,
    tss_for_strength,
    tss_for_swim,
    tss_from_hr,
    tss_from_power,
    tss_from_run_pace,
)


def test_power_tss_at_threshold_for_one_hour_equals_100():
    """1 hour at FTP should give exactly 100 TSS (definition)."""
    assert tss_from_power(duration_sec=3600, normalized_power=250, ftp=250) == 100.0


def test_power_tss_half_hour_at_threshold():
    """30 min at FTP = 50 TSS."""
    assert tss_from_power(3600 / 2, 250, 250) == 50.0


def test_power_tss_above_threshold():
    """1 hour at 110% FTP = 121 TSS (intensity^2)."""
    assert tss_from_power(3600, 275, 250) == pytest.approx(121.0)


def test_power_tss_zero_when_missing_ftp():
    assert tss_from_power(3600, 250, 0) == 0.0


def test_hr_tss_at_threshold():
    """1 hour at threshold HR = 100 TSS."""
    assert tss_from_hr(3600, 170, 170) == 100.0


def test_run_pace_tss_at_threshold():
    """1 hour at threshold pace (4:30/km = 270 sec/km) covering 13.33 km."""
    # If we run 13.33 km in 3600 sec, avg pace = 270 sec/km = threshold. IF = 1.0. TSS = 100.
    tss = tss_from_run_pace(duration_sec=3600, distance_m=13333, threshold_pace_sec_per_km=270)
    assert 99 < tss < 101


def test_swim_tss_below_css():
    """Easy swim (slower than CSS) should give lower TSS than threshold."""
    # CSS 1:50/100m = 110 sec/100m. Swimming 1.5km in 30 min = 30*60/15 = 120 sec/100m.
    tss = tss_for_swim(duration_sec=1800, distance_m=1500, css_pace_sec_per_100m=110)
    # IF = 110/120 = 0.917. TSS = 0.5h * 0.917^2 * 100 = 42
    assert 40 < tss < 45


def test_strength_tss_one_hour():
    """1 hour strength = 30 TSS by definition."""
    assert tss_for_strength(3600) == 30.0


def test_compute_for_bike_with_power():
    th = AthleteThresholds(ftp_w=250.0, threshold_hr=170.0)
    tss, method = compute_tss_for_activity(
        sport="bike",
        duration_sec=3600,
        distance_m=40000,
        avg_hr=160,
        normalized_power_w=250,
        thresholds=th,
    )
    assert method == "power"
    assert tss == 100.0


def test_compute_falls_back_to_hr_when_no_power():
    th = AthleteThresholds(ftp_w=250.0, threshold_hr=170.0)
    tss, method = compute_tss_for_activity(
        sport="bike",
        duration_sec=3600,
        distance_m=40000,
        avg_hr=170,
        normalized_power_w=None,
        thresholds=th,
    )
    assert method == "hr"
    assert tss == 100.0


def test_compute_falls_back_to_duration_when_nothing():
    th = AthleteThresholds()
    tss, method = compute_tss_for_activity(
        sport="bike", duration_sec=3600, distance_m=None, avg_hr=None, normalized_power_w=None, thresholds=th
    )
    assert method == "duration_estimate"
    assert tss == 50.0
