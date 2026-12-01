from scripts import update_events as events
from scripts import build_audience_features as features


def row(**overrides):
    result = dict(title="Stuart Art Walk", starts_at="2026-12-12T18:00-05:00",
                  county="Martin", city="Stuart", venue="Example Hall",
                  source_url="https://example.com/calendar",
                  event_url="https://example.com/art-walk", source_priority=5,
                  source_name="Official venue", time_known=True)
    result.update(overrides)
    result["id"] = events._event_id(result)
    return result


def test_metadata_survives_duplicate_merge():
    a = row()
    b = row(source_priority=20, image_url="https://example.com/art.jpg",
            description="An event description", offer_price="15",
            offer_currency="USD", offer_url="https://example.com/tickets")
    merged = events._dedupe_cross_source([b, a])
    assert len(merged) == 1
    assert merged[0]["image_url"] == b["image_url"]
    assert merged[0]["offer_url"] == b["offer_url"]
    assert merged[0]["description"] == b["description"]


def test_distinct_locations_not_merged():
    a = row()
    b = row(venue="Another Hall")
    c = row(city="Vero Beach", county="Indian River", venue="Example Hall")
    assert len(events._dedupe_cross_source([a, b, c])) == 3


def test_unique_existing_permalink_reused_not_other_occurrence():
    previous = row()
    previous["detail_url"] = features._event_detail_path(previous)
    current = row(title="Stuart Art Walk!")
    next_week = row(starts_at="2026-12-19T18:00-05:00")
    assert events._preserve_event_permalinks([current, next_week], [previous]) == 1
    assert features._event_detail_path(current) == previous["detail_url"]
    assert features._event_detail_path(next_week) != previous["detail_url"]


def test_unambiguous_source_page_metadata():
    html = """<html><head><meta property="og:description" content="An evening of local art."></head>
    <body><h1>Stuart Art Walk</h1><time datetime="2026-12-12T18:00:00-05:00"></time>
    <img itemprop="image" src="/art.jpg"></body></html>"""
    a = row()
    result = events._event_detail_page_metadata(html, a, a["event_url"])
    assert result["description"] == "An evening of local art."
    assert result["image_url"] == "https://example.com/art.jpg"
    assert not events._event_detail_page_metadata(html, row(starts_at="2026-12-19T18:00-05:00"), a["event_url"])
    assert not events._event_detail_page_metadata(html, row(title="Another event"), a["event_url"])


def test_boilerplate_punctuation_rejected(monkeypatch):
    monkeypatch.setenv("TCT_EVENTS_NOW", "2026-11-30T19:00:00-05:00")
    source = {"id": "fixture", "name": "Fixture", "url": "https://example.com/calendar", "county": "Martin"}
    assert events._normalize_event({"title": "Upcoming events.", "starts_at": "2026-12-12T18:00-05:00"}, source, events._window(180)) is None
