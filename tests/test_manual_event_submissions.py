from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from scripts import update_events as events


def _window():
    os.environ["TCT_EVENTS_NOW"] = "2026-09-27T01:00:00-04:00"
    return events._window(180)


def test_manual_submitted_event_is_normalized_and_kept(tmp_path: Path):
    path = tmp_path / "events-manual.json"
    path.write_text(json.dumps({
        "schema_version": 1,
        "events": [{
            "title": "FREE CONCERT: Beach Jam (2nd Annual Pick, Paddle & Play Beach Jam)",
            "starts_at": "2026-11-14T10:00:00-05:00",
            "ends_at": "2026-11-14T20:00:00-05:00",
            "venue": "Causeway Cove Marina",
            "address": "601 Seaway Drive, Fort Pierce, FL 34949",
            "city": "Fort Pierce",
            "county": "St. Lucie",
            "category": "Community",
            "price": "Free",
            "event_url": "https://stabilizerevitalizefortpierce.org/beach-jam",
            "ticket_url": "https://www.eventbrite.com/e/beach-jam",
            "organizer_name": "Stabilize Revitalize Fort Pierce, Inc.",
            "source_name": "Stabilize Revitalize Fort Pierce, Inc.",
            "source_url": "https://stabilizerevitalizefortpierce.org/beach-jam"
        }]
    }), encoding="utf-8")

    loaded = events._manual_submitted_events(path, _window())
    assert len(loaded) == 1
    event = loaded[0]
    assert event["county"] == "St. Lucie"
    assert event["starts_at"] == "2026-11-14T10:00-05:00"
    assert event["ends_at"] == "2026-11-14T20:00-05:00"
    assert event["source_kind"] == "organizer"
    assert event["source_priority"] == 3
    assert event["organizer_name"] == "Stabilize Revitalize Fort Pierce, Inc."


def test_manual_submitted_event_still_obeys_treasure_coast_boundary(tmp_path: Path):
    path = tmp_path / "events-manual.json"
    path.write_text(json.dumps({
        "schema_version": 1,
        "events": [{
            "title": "Palm Beach Event",
            "starts_at": "2026-11-14T10:00:00-05:00",
            "city": "West Palm Beach",
            "county": "Palm Beach",
            "event_url": "https://example.com/event",
            "source_name": "Example Organizer",
            "source_url": "https://example.com/event"
        }]
    }), encoding="utf-8")
    assert events._manual_submitted_events(path, _window()) == []


def test_manual_direct_organizer_submission_wins_duplicate_source():
    window = _window()
    manual_source = {
        "id": "submitted-organizer",
        "name": "Organizer",
        "url": "https://organizer.example/event",
        "county": "St. Lucie",
        "city": "Fort Pierce",
        "kind": "organizer",
        "priority": 3,
    }
    tourism_source = {
        "id": "tourism",
        "name": "Tourism Calendar",
        "url": "https://tourism.example/event",
        "county": "St. Lucie",
        "city": "Fort Pierce",
        "kind": "tourism",
        "priority": 35,
    }
    manual = events._normalize_event({
        "title": "Beach Jam",
        "starts_at": "2026-11-14T10:00:00-05:00",
        "venue": "Causeway Cove Marina",
        "description": "Organizer-supplied description",
        "event_url": "https://organizer.example/event",
    }, manual_source, window)
    tourism = events._normalize_event({
        "title": "Beach Jam",
        "starts_at": "2026-11-14T10:00:00-05:00",
        "venue": "Causeway Cove Marina",
        "event_url": "https://tourism.example/event",
    }, tourism_source, window)
    merged = events._dedupe_cross_source([tourism, manual])
    assert len(merged) == 1
    assert merged[0]["source_name"] == "Organizer"
    assert merged[0]["event_url"] == "https://organizer.example/event"


def test_repository_manual_events_file_contains_beach_jam():
    root = Path(__file__).resolve().parents[1]
    loaded = events._manual_submitted_events(root / "data" / "events-manual.json", _window())
    matches = [event for event in loaded if "Beach Jam" in event["title"]]
    assert len(matches) == 1
    assert matches[0]["venue"] == "Causeway Cove Marina"
    assert matches[0]["price"] == "Free"


def test_manual_events_file_schema_must_be_valid(tmp_path: Path):
    path = tmp_path / "events-manual.json"
    path.write_text('{"schema_version": 999, "events": []}', encoding="utf-8")
    with pytest.raises(RuntimeError, match="events-manual.json is invalid"):
        events._manual_submitted_events(path, _window())


def test_manual_submitted_event_allows_longer_description(tmp_path: Path):
    description = (
        "Beach Jam is a free waterfront concert and community festival featuring live music, "
        "paddleboarding, a skate jam, kids activities, vendors, food trucks, family-friendly games "
        "and a Community Resource Village. Kairo Reef is among the confirmed performers. "
        "The event also serves as a cancer-awareness fundraiser benefiting Friends in Pink and Care Bag."
    )
    assert 260 < len(description) < 500
    path = tmp_path / "events-manual.json"
    path.write_text(json.dumps({
        "schema_version": 1,
        "events": [{
            "title": "Beach Jam",
            "starts_at": "2026-11-14T10:00:00-05:00",
            "ends_at": "2026-11-14T20:00:00-05:00",
            "venue": "Causeway Cove Marina",
            "city": "Fort Pierce",
            "county": "St. Lucie",
            "description": description,
            "event_url": "https://example.com/beach-jam",
            "source_name": "Organizer",
            "source_url": "https://example.com/beach-jam"
        }]
    }), encoding="utf-8")

    loaded = events._manual_submitted_events(path, _window())
    assert loaded[0]["description"] == description
    assert not loaded[0]["description"].endswith("…")


@pytest.mark.parametrize("manual_submission,limit", [(False, 650), (True, 500)])
def test_event_description_preserves_source_detail_and_respects_limit(manual_submission, limit):
    source = {
        "id": "tourism-source",
        "name": "Tourism Calendar",
        "url": "https://example.com/events",
        "county": "St. Lucie",
        "city": "Fort Pierce",
        "kind": "organizer" if manual_submission else "tourism",
        "priority": 3 if manual_submission else 35,
        "manual_submission": manual_submission,
    }
    # The former 260-character limit predates indexable event detail pages.
    # Preserve useful source text within the current cap, rather than clipping
    # it prematurely; also enforce clipping on genuinely oversized text.
    raw = {
        "title": "Long event description",
        "starts_at": "2026-11-14T10:00:00-05:00",
        "description": "word " * 100,
    }
    event = events._normalize_event(raw, source, _window())
    assert event is not None
    assert event["description"] == raw["description"].strip()

    raw["description"] = "word " * 200
    event = events._normalize_event(raw, source, _window())
    assert event is not None
    assert limit - 5 <= len(event["description"]) <= limit
    assert event["description"].endswith("word…")
    assert raw["description"].startswith(event["description"][:-1])

    # Distinguish the two policies with a description between their caps.
    raw["description"] = "word " * 120
    event = events._normalize_event(raw, source, _window())
    assert event is not None
    if manual_submission:
        assert len(event["description"]) <= 500
        assert event["description"].endswith("…")
    else:
        assert event["description"] == raw["description"].strip()
