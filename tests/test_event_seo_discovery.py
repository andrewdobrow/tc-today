"""Regression coverage for event SEO discovery, address fidelity and sitemap dates."""
import json
import xml.etree.ElementTree as ET

from scripts import build_audience_features as features


def test_venue_enrichment_is_exact_and_unambiguous():
    base = {"venue": "Example Hall", "city": "Stuart", "county": "Martin"}
    rows = [
        dict(base, address="123 Main St, Stuart, FL 34994"),
        dict(base, address=""),
        dict(base, city="Palm City", address=""),
    ]
    assert features._enrich_event_venues(rows) == 1
    assert rows[1]["address"] == rows[0]["address"]
    assert rows[2]["address"] == ""
    rows.append(dict(base, address="456 Main St"))
    rows.append(dict(base, address=""))
    assert features._enrich_event_venues(rows) == 0
    assert rows[-1]["address"] == ""


def test_location_schema_uses_real_address_fields():
    address = features._event_location_schema({
        "venue": "Example Hall", "city": "Stuart",
        "address": "123 Main St, Stuart, FL 34994",
    })["address"]
    assert address == {"@type": "PostalAddress", "addressRegion": "FL",
                       "addressCountry": "US", "addressLocality": "Stuart",
                       "postalCode": "34994", "streetAddress": "123 Main St"}
    location = features._event_location_schema({"city": "Stuart"})
    assert "name" not in location
    assert "streetAddress" not in location["address"]


def test_event_sitemap_and_hubs_are_crawlable_and_remove_stale_urls(tmp_path, monkeypatch):
    monkeypatch.setattr(features, "ROOT", tmp_path)
    (tmp_path / "data").mkdir()
    (tmp_path / "events").mkdir()
    detail = "/events/0123456789abcdef12-art-walk.html"
    (tmp_path / detail.lstrip("/")).write_text("event")
    (tmp_path / "events.html").write_text("<html><main>Calendar</main></html>")
    (tmp_path / "sitemap.xml").write_text(
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"></urlset>')
    data = tmp_path / "data/events.json"
    event = {"title": "Art Walk", "detail_url": detail, "starts_at": "2027-01-10T10:00:00-05:00",
             "county": "Martin", "city": "Stuart"}
    data.write_text(json.dumps({"events": [event]}))
    report = features.update_sitemap()
    assert report["event_discovery"]["event_urls"] == 1
    ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    root = ET.parse(tmp_path / "sitemap.xml").getroot()
    node = next(n for n in root.findall("s:url", ns) if n.findtext("s:loc", namespaces=ns).endswith(detail))
    assert node.find("s:lastmod", ns) is None
    dedicated = (tmp_path / "events/sitemap.xml").read_text()
    assert detail in dedicated
    for name in ("index.html", "2027-01.html", "martin.html"):
        assert f'href="{detail}"' in (tmp_path / "events/calendar" / name).read_text()
    assert "/events/calendar/index.html" in (tmp_path / "events.html").read_text()
    data.write_text(json.dumps({"events": []}))
    features.update_sitemap()
    assert detail not in (tmp_path / "events/sitemap.xml").read_text()
    assert not (tmp_path / "events/calendar/2027-01.html").exists()
    assert detail not in (tmp_path / "events/calendar/index.html").read_text()
    assert (tmp_path / "events.html").read_text().count("TCT_EVENT_DISCOVERY_START") == 1
