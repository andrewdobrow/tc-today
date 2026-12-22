"""Weekend-guide expiration contracts independent of the rotating editorial queue."""
from __future__ import annotations

import importlib
import json
import os
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

ROOT = Path(__file__).resolve().parents[1]
QUEUE = ROOT / "custom_articles.json"
CURRENT_ID = "treasure-coast-top-five-weekend-2026-10-24-25"
WEEKEND_FIXTURE = ROOT / "tests" / "fixtures" / "weekend_top_five_oct_24_25_2026.json"
OLD_ID = "treasure-coast-top-five-weekend-2026-10-10-11"


def _items():
    return json.loads(QUEUE.read_text(encoding="utf-8"))


def _weekend_example():
    """Use the historical Oct. 24–25 submission without requeueing it."""
    return json.loads(WEEKEND_FIXTURE.read_text(encoding="utf-8"))


def _engine():
    if "feedparser" not in sys.modules:
        feedparser = types.ModuleType("feedparser")
        feedparser.parse = lambda *args, **kwargs: types.SimpleNamespace(entries=[])
        sys.modules["feedparser"] = feedparser
    if "anthropic" not in sys.modules:
        anthropic = types.ModuleType("anthropic")
        class _Anthropic:
            def __init__(self, *args, **kwargs):
                self.messages = types.SimpleNamespace(create=lambda **kwargs: None)
        anthropic.Anthropic = _Anthropic
        sys.modules["anthropic"] = anthropic
    os.environ.setdefault("ANTHROPIC_API_KEY", "offline-test-key")
    return importlib.import_module("scripts.generate")


def _as_of(monkeypatch, engine, instant):
    original = engine.datetime
    class FrozenDateTime(original):
        @classmethod
        def now(cls, tz=None):
            if tz is None:
                return instant.replace(tzinfo=None)
            return instant.astimezone(tz)
    monkeypatch.setattr(engine, "datetime", FrozenDateTime)


def test_october_tenth_weekend_guide_expires_after_events(monkeypatch, tmp_path):
    """Retired Oct. 10–11 edition may be archived, but cannot be live now."""
    old = {
        "custom_id": OLD_ID,
        "slug": "2026-10-09-treasure-coast-weekend-events-oct-10-11",
        "headline": "Top five weekend events for Oct. 10-11",
        "teaser": "Historical calendar guide.",
        "body": "Five historical weekend events.",
        "category": "things_to_do",
        "publish_on": "2026-10-09",
        "expires": "2026-10-12",
    }
    (tmp_path / "custom_articles.json").write_text(json.dumps([old]), encoding="utf-8")
    engine = _engine()
    monkeypatch.setattr(engine, "OUTPUT_DIR", tmp_path)
    _as_of(monkeypatch, engine, datetime(2026, 10, 21, 12, tzinfo=timezone.utc))
    assert not any(x.get("custom_id") == OLD_ID for x in engine.load_custom_articles())
    assert all(x.get("custom_id") != OLD_ID for x in _items())


def test_stale_weekend_guide_cannot_stay_in_active_queue(monkeypatch, tmp_path):
    """The generator must ignore an expired queued guide rather than republish it."""
    # A dated guide must expire even after it leaves the active editorial queue.
    (tmp_path / "custom_articles.json").write_text(
        json.dumps([_weekend_example()]), encoding="utf-8"
    )
    engine = _engine()
    monkeypatch.setattr(engine, "OUTPUT_DIR", tmp_path)
    _as_of(monkeypatch, engine, datetime(2026, 10, 27, 12, tzinfo=timezone.utc))
    assert not any(x.get("custom_id") == CURRENT_ID for x in engine.load_custom_articles())


def test_weekend_event_guides_in_current_editor_queue_have_expiration():
    # Queue entries change whenever a new custom article is submitted. Check
    # each queued weekend guide, without requiring a retired guide to remain.
    for row in _items():
        if "weekend" not in str(row.get("custom_id", "")).lower():
            continue
        expiry = row.get("expires")
        assert isinstance(expiry, str) and expiry, (
            f"Date-specific weekend guide requires expires: {row['headline']}"
        )
        expires_on = datetime.strptime(expiry, "%Y-%m-%d").date()
        publish_on = datetime.strptime(row["publish_on"], "%Y-%m-%d").date()
        assert expires_on > publish_on
    # Separately retain the specific Oct. 24–25 expiration regression.
    example = _weekend_example()
    assert example["expires"] == "2026-10-26"


def test_current_weekend_guide_is_available_through_sunday_evening(monkeypatch, tmp_path):
    """Oct 25 evening hike should not be discarded by a UTC-midnight cutoff."""
    (tmp_path / "custom_articles.json").write_text(
        json.dumps([_weekend_example()]), encoding="utf-8"
    )
    engine = _engine()
    monkeypatch.setattr(engine, "OUTPUT_DIR", tmp_path)
    _as_of(monkeypatch, engine, datetime(2026, 10, 26, 0, 0, tzinfo=timezone.utc))
    published = engine.load_custom_articles()
    assert any(x.get("custom_id") == CURRENT_ID for x in published)


NOV_WEEKEND_ARTICLE = ROOT / "articles" / "2026-11-12-treasure-coast-weekend-events-nov-13-15.html"


def test_november_13_15_roundup_remains_published_after_queue_turnover():
    """Historical published guides stay readable when a new custom story is queued."""
    page = NOV_WEEKEND_ARTICLE.read_text(encoding="utf-8")
    assert "Nov. 13–15" in page
    assert "article-hero-image" in page
    assert "Stuart Air Show" in page
    for title in (
        "Stuart Air Show",
        "Mr Motwn",
        "PalmCon",
        "Pick, Paddle & Play Beach Jam",
        "Hispanic Heritage Festival",
    ):
        assert title in page
    assert page.count('<h2 class="article-section">') >= 5


def _assert_single_editorial_batch(entries):
    """A rotating queue contains one release, not an arbitrary article count."""
    assert isinstance(entries, list) and entries
    if len(entries) > 1:
        batches = [row.get("editorial_batch") for row in entries]
        assert all(isinstance(batch, str) and batch.strip() for batch in batches)
        assert len(set(batches)) == 1, "mixed editorial release batches"
        if len({row["publish_on"] for row in entries}) != 1:
            # A single approved editorial release may be intentionally staggered
            # across days only with explicit, valid Eastern release times.
            from tct_engine.custom_schedule import publication_target
            assert all(row.get("publish_at") for row in entries), "mixed dates without timed scheduling"
            for row in entries:
                publication_target(row["publish_on"], row["publish_at"])
    assert len({row["custom_id"] for row in entries}) == len(entries)
    assert len({row["slug"] for row in entries}) == len(entries)


@pytest.mark.parametrize("count", [1, 2, 3, 5])
def test_one_editorial_batch_accepts_distinct_stories(count):
    entries = [dict(custom_id=f"story-{i}", slug=f"slug-{i}",
                    editorial_batch="approved-release", publish_on="2026-12-01")
               for i in range(count)]
    if count == 1:
        entries[0].pop("editorial_batch")  # legacy single-story release
    _assert_single_editorial_batch(entries)


@pytest.mark.parametrize("change", [
    {"editorial_batch": "different-release"},
    {"editorial_batch": None},
    {"editorial_batch": " "},
    {"publish_on": "2026-12-02"},
    {"custom_id": "story-0"},
    {"slug": "slug-0"},
])
def test_one_editorial_batch_rejects_inconsistent_entries(change):
    entries = [dict(custom_id=f"story-{i}", slug=f"slug-{i}",
                    editorial_batch="approved-release", publish_on="2026-12-01")
               for i in range(3)]
    entries[-1].update(change)
    with pytest.raises(AssertionError):
        _assert_single_editorial_batch(entries)


def _assert_sponsor_metadata(article):
    """Both ordinary editorial copy and explicitly sponsored releases may queue."""
    assert isinstance(article.get("sponsored"), bool), "sponsored must be an explicit boolean"
    if article["sponsored"]:
        name = article.get("sponsor_name")
        assert isinstance(name, str) and name.strip(), "sponsored article requires sponsor_name"
        # A website is optional, but a supplied URL must be a real HTTP(S) link.
        sponsor_url = article.get("sponsor_url")
        if sponsor_url is not None:
            assert isinstance(sponsor_url, str) and sponsor_url.strip()
            from urllib.parse import urlsplit
            url = urlsplit(sponsor_url)
            assert url.scheme in ("https", "http") and url.hostname, "invalid sponsor_url"


@pytest.mark.parametrize("article", [
    {"sponsored": False},
    {"sponsored": True, "sponsor_name": "Example Sponsor"},
    {"sponsored": True, "sponsor_name": "Example Sponsor", "sponsor_url": "https://example.com/"},
])
def test_custom_queue_accepts_editorial_and_sponsored_releases(article):
    _assert_sponsor_metadata(article)


@pytest.mark.parametrize("article", [
    {},
    {"sponsored": "false"},
    {"sponsored": True},
    {"sponsored": True, "sponsor_name": " "},
    {"sponsored": True, "sponsor_name": "Example Sponsor", "sponsor_url": "not-a-url"},
    {"sponsored": True, "sponsor_name": "Example Sponsor", "sponsor_url": "https://"},
])
def test_custom_queue_rejects_invalid_sponsorship_metadata(article):
    with pytest.raises(AssertionError):
        _assert_sponsor_metadata(article)


def test_current_custom_queue_contains_only_one_new_editorial_request():
    """All active stories belong to one editor-approved release."""
    entries = _items()
    _assert_single_editorial_batch(entries)
    for article in entries:
        assert article["custom_id"]
        assert article["slug"]
        assert article["headline"]
        if article.get("article_type") == "product_guide":
            # Structured guides intentionally derive their body from the approved
            # intro, product records and closing. Validate the same contract the
            # publication workflow uses, rather than requiring duplicate copy.
            assert str(article.get("intro") or article.get("body") or "").strip()
            assert article["products"]
            normalized = _engine()._normalize_product_guide(dict(article))
            assert normalized["body"]
            assert normalized["product_count"] == len(article["products"])
            for product in normalized["products"]:
                assert product["name"] in normalized["body"]
                assert product["image_url"].startswith(("https://", "http://"))
                assert product["affiliate_url"].startswith(("https://", "http://"))
        else:
            assert article["body"]
        assert article["publish_on"]
        _assert_sponsor_metadata(article)
        if article["custom_id"] == "indian-river-2050-transportation-plan-amendment-2026-11-28":
            assert article["image_url"] == "https://treasurecoast.today/images/CR512.webp"
            assert (ROOT / "images/CR512.webp").is_file()


def test_november_13_15_roundup_preserves_original_event_sources():
    """Archived event guides must retain their source links after calendar rollover.

    data/events.json is a rolling feed that legitimately drops yesterday's
    individual sessions even when a multi-day event is still underway.
    Requiring a historical listing to be present there makes production tests
    date-dependent; the live calendar itself has separate validation tests.
    """
    guide = NOV_WEEKEND_ARTICLE.read_text(encoding="utf-8")
    source_events = (
        ("Stuart Air Show", "https://www.stuartairshow.com/"),
        ("Mr Motwn", "https://www.riversidetheatre.com/loop-music-calendar"),
        ("PalmCon", "https://palmcon.net/treasure-coast"),
        ("Pick, Paddle & Play Beach Jam", "https://www.stabilizerevitalizefortpierce.org/pick-paddle-and-play-beach-jam"),
        ("Hispanic Heritage Festival", "https://www.stuartfl.gov/m/calendar/event/detail/6883"),
    )
    for title, organizer_url in source_events:
        assert title in guide, f"Archived weekend guide lost event: {title}"
        assert organizer_url in guide, f"Archived weekend guide lost its organizer link: {organizer_url}"


def test_november_13_15_guide_expires_after_sunday_in_eastern_time(monkeypatch, tmp_path):
    """An 8 p.m. Eastern reader on Nov. 15 can still see the current guide."""
    # Recreate the dated guide in an isolated test queue; production now queues
    # a different custom article, while the published guide remains archived.
    old_guide = {
        "custom_id": "treasure-coast-top-five-weekend-2026-11-13-15",
        "headline": "Looking for something to do this weekend? Here are the Top 5 local events for Nov. 13–15",
        "teaser": "Weekend events across the Treasure Coast.",
        "body": "Stuart Air Show, PalmCon and more local weekend events.",
        "category": "things_to_do",
        "publish_on": "2026-11-11",
        "expires": "2026-11-16",
    }
    (tmp_path / "custom_articles.json").write_text(json.dumps([old_guide]), encoding="utf-8")
    engine = _engine()
    monkeypatch.setattr(engine, "OUTPUT_DIR", tmp_path)
    _as_of(monkeypatch, engine, datetime(2026, 11, 16, 1, 0, tzinfo=timezone.utc))
    assert any(
        story.get("custom_id") == "treasure-coast-top-five-weekend-2026-11-13-15"
        for story in engine.load_custom_articles()
    )
    _as_of(monkeypatch, engine, datetime(2026, 11, 17, 12, 0, tzinfo=timezone.utc))
    assert not any(
        story.get("custom_id") == "treasure-coast-top-five-weekend-2026-11-13-15"
        for story in engine.load_custom_articles()
    )


def test_one_editorial_batch_accepts_explicit_staggered_dates():
    rows = [dict(custom_id="one", slug="one", editorial_batch="batch",
                 publish_on="2026-12-18", publish_at="2026-12-18T19:00"),
            dict(custom_id="two", slug="two", editorial_batch="batch",
                 publish_on="2026-12-19", publish_at="2026-12-19T08:00")]
    _assert_single_editorial_batch(rows)
