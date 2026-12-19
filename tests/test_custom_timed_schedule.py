from datetime import datetime, timezone
import json

import pytest

from tct_engine.custom_schedule import publication_target, schedule_ready
from scripts.validate_package import validate_custom_queue


@pytest.mark.parametrize("day,before,at", [
    ("2026-12-18", "2026-12-19T00:29:59+00:00", "2026-12-19T00:30:00+00:00"),
    ("2026-07-18", "2026-07-18T23:29:59+00:00", "2026-07-18T23:30:00+00:00"),
])
def test_eastern_release_in_winter_and_summer(day, before, at):
    target = day + "T19:30"
    assert not schedule_ready(day, target, now=datetime.fromisoformat(before))
    assert schedule_ready(day, target, now=datetime.fromisoformat(at))


def test_date_only_preserves_eastern_midnight():
    assert not schedule_ready("2026-12-19", now=datetime(2026, 12, 19, 4, 59, tzinfo=timezone.utc))
    assert schedule_ready("2026-12-19", now=datetime(2026, 12, 19, 5, 0, tzinfo=timezone.utc))
    assert schedule_ready()


@pytest.mark.parametrize("day,clock", [
    ("2026-03-08", "2026-03-08T02:30"),
    ("2026-11-01", "2026-11-01T01:30"),
    ("2026-12-18", "2026-12-19T08:00"),
    ("2026-12-18", "2026-12-18T08:00Z"),
    ("2026-12-18", "2026-12-18T25:00"),
    ("", "2026-12-18T08:00"),
    ("2026-02-30", ""),
])
def test_invalid_or_ambiguous_schedule_fails_closed(day, clock):
    with pytest.raises(ValueError):
        publication_target(day, clock)


def test_future_invalid_schedule_rejected_by_package_validator(tmp_path):
    path = tmp_path / "custom_articles.json"
    path.write_text(json.dumps([dict(headline="Future story", category="martin",
        body="Future copy", publish_on="2026-12-19", publish_at="2026-12-20T08:00")]))
    assert any("publish_at local date must match publish_on" in error for error in validate_custom_queue(path))
