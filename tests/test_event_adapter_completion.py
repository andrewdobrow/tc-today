"""Source-specific event SEO regressions and truthful lifecycle behavior."""
from scripts import update_events as events
from scripts import build_audience_features as features


def source(**overrides):
    base = {"id":"fixture","name":"Fixture","url":"https://hirams.com/events/",
            "county":"Indian River","city":"Sebastian","venue":"Capt Hiram's Resort",
            "address":"1580 US Highway 1, Sebastian, FL 32958","kind":"venue"}
    base.update(overrides)
    return base


def test_hirams_preserves_occurrence_specific_links(monkeypatch):
    monkeypatch.setenv("TCT_EVENTS_NOW","2026-11-30T12:00:00-05:00")
    html = """<a href="/event/innuendo-duo-1/"><span>02 Dec</span><h3>Innuendo Duo</h3>
    <span>12-02-2026 @ 02:00 PM -</span></a>
    <a href="/event/innuendo-duo-2/"><span>27 Dec</span><h3>Innuendo Duo</h3>
    <span>12-27-2026 @ 02:00 PM -</span></a>"""
    rows = events._capt_hirams_events(html, source(), events._window(180))
    assert len(rows) == 2
    assert [r["event_url"] for r in rows] == [
        "https://hirams.com/event/innuendo-duo-1/", "https://hirams.com/event/innuendo-duo-2/"]
    assert rows[0]["id"] != rows[1]["id"]


def test_wpem_detail_metadata_requires_matching_date():
    row = {"title":"Innuendo Duo","starts_at":"2026-12-27T14:00-05:00","time_known":True}
    html = """<div class="wpem-single-event-page"><h2>Innuendo Duo</h2>
    <div class="wpem-event-date-time">12-27-2026 @ 02:00 PM</div>
    <div class="wpem-event-description"><p>Acoustic duo performance.</p></div>
    <div class="wpem-event-banner-img"><img src="/duo.jpg"></div></div>"""
    result = events._event_detail_page_metadata(html,row,"https://hirams.com/event/duo/")
    assert result["description"] == "Acoustic duo performance."
    assert result["image_url"] == "https://hirams.com/duo.jpg"
    assert not events._event_detail_page_metadata(html,dict(row,starts_at="2026-12-02T14:00-05:00"),"https://hirams.com/event/duo/")


def test_municipal_ical_separates_venue_from_address(monkeypatch):
    monkeypatch.setenv("TCT_EVENTS_NOW","2026-11-30T12:00:00-05:00")
    calendar = """BEGIN:VCALENDAR
BEGIN:VEVENT
SUMMARY:Craft Club
DTSTART:20261201T100000
LOCATION:Riverview Park - 600 U.S. Highway 1 Sebastian FL 32958
DESCRIPTION:https://example.com/calendar.aspx?EID=6162
END:VEVENT
END:VCALENDAR"""
    rows = events._parse_ical(calendar,source(kind="government",venue="",address=""),events._window(180))
    assert len(rows) == 1
    assert rows[0]["venue"] == "Riverview Park"
    assert rows[0]["address"] == "600 U.S. Highway 1 Sebastian FL 32958"


def test_verified_metadata_never_overwrites_current_source(monkeypatch):
    monkeypatch.setenv("TCT_EVENTS_NOW","2026-11-30T12:00:00-05:00")
    cfg = source(venue="Example Hall",address="",verified_event_metadata=[
        {"title":"Art Walk","venue":"Example Hall","address":"123 Main St",
         "description":"Verified description.","verified_url":"https://example.com/art-walk"}])
    row = events._normalize_event({"title":"Art Walk","starts_at":"2026-12-01T10:00-05:00","description":"Live details."},cfg,events._window(180))
    assert row["address"] == "123 Main St"
    assert row["description"] == "Live details."
    other = events._normalize_event({"title":"Other Walk","starts_at":"2026-12-01T10:00-05:00"},cfg,events._window(180))
    assert not other["address"]


def test_withdrawn_event_remains_readable_but_not_indexable():
    text = '<html><head><script type="application/ld+json">{"@type":"Event","name":"Example"}</script></head><body><p class="event-detail-when">December 1</p></body></html>'
    result = features._mark_event_page_unconfirmed(text)
    assert '"@type":"Event"' not in result
    assert 'content="noindex,follow"' in result
    assert 'data-tct-event-unconfirmed' in result
    assert 'This event has ended' not in result
    assert features._mark_event_page_unconfirmed(result).count("data-tct-event-unconfirmed") == 1
