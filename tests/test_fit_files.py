"""Tests for fit-file ingest.

We construct minimal synthetic .fit files in memory using fit_tool (a small helper),
or by hand-crafting bytes if needed. The goal is to test the parse + filter logic
without needing real fixture files committed to the repo.
"""

import io
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest

from tri.ingest.fit_files import (
    INDOOR_CYCLING_SUB_SPORTS,
    FitParseResult,
    _is_indoor_cycling,
    _iter_fit_files,
    _synthetic_id,
)


def test_synthetic_id_is_negative():
    """Synthetic IDs must be negative to avoid collision with Garmin's positive IDs."""
    assert _synthetic_id(b"hello world") < 0


def test_synthetic_id_is_stable():
    """Same content → same ID (this is what makes re-imports idempotent)."""
    content = b"some fit file bytes"
    assert _synthetic_id(content) == _synthetic_id(content)


def test_synthetic_id_differs_for_different_content():
    assert _synthetic_id(b"file_a") != _synthetic_id(b"file_b")


def test_synthetic_id_within_safe_range():
    """Should fit in PostgreSQL BIGINT and leave headroom from INT64 limits."""
    # Test with many different inputs
    for i in range(100):
        sid = _synthetic_id(f"content_{i}".encode())
        # PostgreSQL BIGINT is -2^63 to 2^63-1
        # We constrain to -2^62 to -1 to leave headroom
        assert -(2**62) < sid < 0


def _make_result(sport: str, sub_sport: str | None) -> FitParseResult:
    """Helper to construct a result for filter testing."""
    return FitParseResult(
        activity_id=-1,
        activity_name="test",
        activity_type=f"{sport}_fit_import",
        sport=sport,
        sub_sport=sub_sport,
        start_time_local=None,
        duration_sec=3600,
        distance_m=30000,
        avg_hr=140,
        max_hr=170,
        avg_power_w=200,
        max_power_w=350,
        normalized_power_w=210,
        avg_cadence=85,
        calories=600,
        elevation_gain_m=0,
        raw_messages={},
    )


def test_filter_accepts_indoor_cycling():
    assert _is_indoor_cycling(_make_result("cycling", "indoor_cycling"))


def test_filter_accepts_virtual_activity():
    assert _is_indoor_cycling(_make_result("cycling", "virtual_activity"))


def test_filter_accepts_trainer():
    assert _is_indoor_cycling(_make_result("cycling", "trainer"))


def test_filter_rejects_outdoor_cycling():
    """Critical: don't import outdoor rides (they're already in Garmin)."""
    assert not _is_indoor_cycling(_make_result("cycling", "road"))
    assert not _is_indoor_cycling(_make_result("cycling", None))
    assert not _is_indoor_cycling(_make_result("cycling", "gravel_cycling"))


def test_filter_rejects_running():
    assert not _is_indoor_cycling(_make_result("running", "treadmill_running"))


def test_filter_rejects_swimming():
    assert not _is_indoor_cycling(_make_result("swimming", "lap_swimming"))


def test_filter_rejects_unknown_sport():
    assert not _is_indoor_cycling(_make_result("unknown", None))


def test_indoor_sub_sports_complete():
    """The constant we filter against should at minimum include these known TPV/Zwift values."""
    assert "indoor_cycling" in INDOOR_CYCLING_SUB_SPORTS
    assert "virtual_activity" in INDOOR_CYCLING_SUB_SPORTS
    assert "trainer" in INDOOR_CYCLING_SUB_SPORTS


def test_iter_finds_fit_in_zip(tmp_path: Path):
    """ZIP iteration should yield .fit files and skip non-.fit entries."""
    zip_path = tmp_path / "export.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("workout_a.fit", b"fake fit content A")
        zf.writestr("workout_b.fit", b"fake fit content B")
        zf.writestr("readme.txt", b"this is documentation, not a workout")

    results = list(_iter_fit_files(zip_path))
    labels = [label for label, _ in results]
    contents = [content for _, content in results]

    assert len(results) == 2
    assert any("workout_a.fit" in label for label in labels)
    assert any("workout_b.fit" in label for label in labels)
    assert b"fake fit content A" in contents
    assert b"fake fit content B" in contents


def test_iter_skips_macos_metadata(tmp_path: Path):
    """ZIPs from macOS sometimes include __MACOSX/ metadata; skip it."""
    zip_path = tmp_path / "export.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("workout.fit", b"real content")
        zf.writestr("__MACOSX/workout.fit", b"metadata garbage")

    results = list(_iter_fit_files(zip_path))
    assert len(results) == 1
    assert "real content" in results[0][1].decode("latin-1")


def test_iter_directory_walks_recursively(tmp_path: Path):
    """A directory input should find .fit files at any depth."""
    (tmp_path / "subdir").mkdir()
    (tmp_path / "top.fit").write_bytes(b"top level")
    (tmp_path / "subdir" / "nested.fit").write_bytes(b"nested")
    (tmp_path / "subdir" / "not_a_fit.txt").write_bytes(b"ignore me")

    results = list(_iter_fit_files(tmp_path))
    assert len(results) == 2
    labels = [label for label, _ in results]
    assert any("top.fit" in label for label in labels)
    assert any("nested.fit" in label for label in labels)


def test_iter_directory_descends_into_zips(tmp_path: Path):
    """A directory containing both .fit and .zip files should pull from both."""
    (tmp_path / "loose.fit").write_bytes(b"loose")

    zip_path = tmp_path / "bundle.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("inside_zip.fit", b"zipped")

    results = list(_iter_fit_files(tmp_path))
    assert len(results) == 2
    contents = [content for _, content in results]
    assert b"loose" in contents
    assert b"zipped" in contents


def test_iter_raises_on_missing(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        list(_iter_fit_files(tmp_path / "does_not_exist"))


def test_iter_handles_gzipped_fit_in_zip(tmp_path: Path):
    """TrainingPeaks exports as .fit.gz inside the ZIP — must decompress on read."""
    import gzip

    zip_path = tmp_path / "tp_export.zip"
    raw_content = b"this is what a fit file would look like uncompressed"
    gz_content = gzip.compress(raw_content)

    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("workout_a.fit.gz", gz_content)
        zf.writestr("workout_b.FIT.gz", gz_content)  # uppercase variant

    results = list(_iter_fit_files(zip_path))
    assert len(results) == 2
    # Critical: contents must be the decompressed bytes, not the gzip envelope
    for _, content in results:
        assert content == raw_content


def test_iter_handles_uppercase_fit_extension(tmp_path: Path):
    """Some exports use .FIT (uppercase) — must match case-insensitively."""
    zip_path = tmp_path / "mixed.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("lower.fit", b"lowercase content")
        zf.writestr("upper.FIT", b"uppercase content")

    results = list(_iter_fit_files(zip_path))
    assert len(results) == 2
    contents = [c for _, c in results]
    assert b"lowercase content" in contents
    assert b"uppercase content" in contents


def test_iter_handles_gzipped_fit_in_directory(tmp_path: Path):
    """Same gzip handling for loose .fit.gz files in a directory."""
    import gzip

    raw = b"raw fit bytes"
    (tmp_path / "workout.fit.gz").write_bytes(gzip.compress(raw))

    results = list(_iter_fit_files(tmp_path))
    assert len(results) == 1
    assert results[0][1] == raw


def test_iter_warns_on_bad_gzip_but_continues(tmp_path: Path):
    """Corrupted .gz files should log a warning and be skipped, not crash."""
    zip_path = tmp_path / "mixed.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("good.fit", b"valid raw fit")
        zf.writestr("bad.fit.gz", b"not actually gzipped data")

    results = list(_iter_fit_files(zip_path))
    # Only the good file should make it through
    assert len(results) == 1
    assert results[0][1] == b"valid raw fit"


def test_is_fit_filename_variants():
    """Helper should match all the realistic naming variants we'll see."""
    from tri.ingest.fit_files import _is_fit_filename
    assert _is_fit_filename("workout.fit")
    assert _is_fit_filename("workout.FIT")
    assert _is_fit_filename("workout.fit.gz")
    assert _is_fit_filename("workout.FIT.gz")
    assert _is_fit_filename("workout.Fit.Gz")
    assert _is_fit_filename("tp-5347202.2025-05-23-14-00-47-886Z.GarminPing.AAAAAGgwf49Lhff7.FIT.gz")
    assert _is_fit_filename("312CCFCA78E08EAE_20250609_201111_s.fit.gz")
    assert not _is_fit_filename("readme.txt")
    assert not _is_fit_filename("workout.tcx")
    assert not _is_fit_filename("workout.tcx.gz")
