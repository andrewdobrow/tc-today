import json
import os
import sys
import types


if "feedparser" not in sys.modules:
    feedparser = types.ModuleType("feedparser")
    feedparser.parse = lambda *args, **kwargs: types.SimpleNamespace(entries=[])
    sys.modules["feedparser"] = feedparser

if "anthropic" not in sys.modules:
    anthropic = types.ModuleType("anthropic")

    class _Anthropic:
        def __init__(self, *args, **kwargs):
            self.messages = types.SimpleNamespace(create=lambda *a, **k: None)

    anthropic.Anthropic = _Anthropic
    sys.modules["anthropic"] = anthropic

os.environ.setdefault("ANTHROPIC_API_KEY", "offline-test-key")

from scripts import generate


def _roundup_item(**updates):
    body = (
        "Treasure Coast residents have a full slate of events to choose from this weekend, "
        "including a Bahamian Festival in Stuart, Oktoberfest in Port St. Lucie and a market. "
        "Families can attend several unrelated activities across the region. " * 8
    )
    item = {
        "headline": "GreenMarket, Bahamian Festival and Oktoberfest Headline Treasure Coast Weekend",
        "title": "GreenMarket, Bahamian Festival and Oktoberfest Headline Treasure Coast Weekend",
        "source_headline": "Fun things to do on the Treasure Coast and in Palm Beach this weekend - WPBF",
        "source_title": "Fun things to do on the Treasure Coast and in Palm Beach this weekend - WPBF",
        "body": body,
        "article_text": body,
        "summary": body,
        "source_quality": "full",
        "source_word_count": 220,
        "link": "https://www.wpbf.com/article/florida-fun-things-treasure-coast-palm-beach-weekend-county/73991347",
        "feed_url": "https://news.google.com/rss/search?q=treasure+coast+events",
    }
    item.update(updates)
    return item


def test_wpbf_recurring_weekend_roundup_is_detected_and_unpublishable():
    item = _roundup_item()
    assert generate._is_external_weekend_event_roundup(item) is True
    assert generate._publishable_article(item, hero=True) is False
    assessment = generate._category_eligibility_contract_assessment("things_to_do", item)
    assert assessment["eligible"] is False
    assert assessment["reason"] == "publisher_weekend_roundup_reserved_for_tct_guide"


def test_tct_custom_weekend_guide_is_exempt_from_roundup_guard():
    item = _roundup_item(
        headline="Looking for something to do this weekend? Here are the Top 5 local events for Oct. 3-4",
        title="Looking for something to do this weekend? Here are the Top 5 local events for Oct. 3-4",
        source_headline="",
        source_title="",
        is_custom=True,
        authoritative_custom=True,
    )
    assert generate._is_external_weekend_event_roundup(item) is False
    assert generate._publishable_article(item, hero=True) is True


def test_fetch_headlines_drops_generic_publisher_weekend_roundup_before_enrichment(monkeypatch):
    generic = {
        "title": "Fun things to do on the Treasure Coast and in Palm Beach this weekend - WPBF",
        "summary": "A list of several events across the Treasure Coast this weekend.",
        "link": "https://www.wpbf.com/article/florida-fun-things-treasure-coast-palm-beach-weekend-county/73991347",
        "published": "Fri, 02 Oct 2026 13:57:00 GMT",
        "source": {"title": "WPBF", "href": "https://www.wpbf.com"},
    }
    normal = {
        "title": "Fellsmere Rabies Alert Issued After Positive Bat Near Sonrise Apartments",
        "summary": "Health officials issued a 60-day rabies alert after a bat tested positive.",
        "link": "https://www.wpbf.com/article/example-rabies-story/12345678",
        "published": "Fri, 02 Oct 2026 13:58:00 GMT",
        "source": {"title": "WPBF", "href": "https://www.wpbf.com"},
    }

    monkeypatch.setattr(
        generate.feedparser,
        "parse",
        lambda *args, **kwargs: types.SimpleNamespace(entries=[generic, normal]),
    )
    # Avoid live fetches; the test only verifies the ingestion boundary.
    monkeypatch.setattr(generate, "fetch_article_text", lambda *args, **kwargs: "verified source text " * 80)
    rows = generate.fetch_headlines(["https://example.test/rss"], limit=10)
    titles = [row.get("title") for row in rows]
    assert generic["title"] not in titles
    assert normal["title"] in titles


def test_brand_new_permalink_overwrites_inherited_old_first_published(monkeypatch):
    monkeypatch.setattr(generate, "_now_eastern_rfc822", lambda: "Fri, 02 Oct 2026 23:05:00 -0400")
    item = {
        "headline": "A genuinely new article",
        "first_published": "Mon, 27 Jul 2026 23:15:29 -0400",
    }
    stamp = generate._stamp_brand_new_tct_publication_time(item)
    assert stamp == "Fri, 02 Oct 2026 23:05:00 -0400"
    assert item["first_published"] == stamp


def test_oct_2_wpbf_duplicate_cleanup_redirects_to_tct_weekend_guide(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True)
    policy = {
        "schema_version": 1,
        "retirements": [
            {
                "slug": "2026-10-02-greenmarket-bahamian-festival-and-oktoberfest-headline-treasure-coast-weekend",
                "source_domain": "wpbf.com",
                "action": "canonical_redirect",
                "target_slug": "2026-10-02-treasure-coast-weekend-events-oct-3-4",
                "reason": "duplicate weekend roundup",
            }
        ],
    }
    (data_dir / "source-retirement-editor-overrides.json").write_text(json.dumps(policy), encoding="utf-8")
    articles = tmp_path / "articles"
    articles.mkdir()
    duplicate_slug = policy["retirements"][0]["slug"]
    target_slug = policy["retirements"][0]["target_slug"]
    (articles / f"{duplicate_slug}.html").write_text("<html>duplicate</html>", encoding="utf-8")
    (articles / f"{target_slug}.html").write_text("<html>canonical</html>", encoding="utf-8")
    archive = [
        {
            "slug": duplicate_slug,
            "headline": "GreenMarket, Bahamian Festival and Oktoberfest Headline Treasure Coast Weekend",
            "source_url": "https://www.wpbf.com/article/florida-fun-things-treasure-coast-palm-beach-weekend-county/73991347",
            "category_key": "things_to_do",
        },
        {
            "slug": target_slug,
            "headline": "Looking for something to do this weekend? Here are the Top 5 local events for Oct. 3-4",
            "is_custom": True,
            "authoritative_custom": True,
            "category_key": "things_to_do",
        },
    ]
    kept, redirects, report = generate.apply_source_retirement_cleanup_to_archive(
        archive, articles, tmp_path
    )
    assert [row["slug"] for row in kept] == [target_slug]
    assert report["redirect_count"] == 1
    assert redirects[0]["source_slug"] == duplicate_slug
    assert redirects[0]["target_slug"] == target_slug


def test_editor_retirement_overlay_contains_both_known_wpbf_weekend_duplicates():
    from pathlib import Path

    payload = json.loads(
        (Path(__file__).resolve().parents[1] / "data" / "source-retirement-editor-overrides.json").read_text(encoding="utf-8")
    )
    by_slug = {row["slug"]: row for row in payload["retirements"]}
    assert by_slug[
        "2026-10-02-greenmarket-bahamian-festival-and-oktoberfest-headline-treasure-coast-weekend"
    ]["target_slug"] == "2026-10-02-treasure-coast-weekend-events-oct-3-4"
    assert by_slug[
        "2026-09-25-bacon-and-bbq-festival-at-midflorida-event-center-tops-weekend-events"
    ]["target_slug"] == "2026-09-22-treasure-coast-weekend-events-sep-26-27"


def test_editor_retirement_overlay_merges_with_baseline_policy(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True)
    baseline = {
        "schema_version": 1,
        "retirements": [
            {
                "slug": "baseline-story",
                "action": "retire",
                "reason": "baseline remains intact",
            }
        ],
    }
    overlay = {
        "schema_version": 1,
        "retirements": [
            {
                "slug": "editor-story",
                "action": "retire",
                "reason": "editor overlay",
            }
        ],
    }
    (data_dir / "source-retirement-cleanup.json").write_text(json.dumps(baseline), encoding="utf-8")
    (data_dir / "source-retirement-editor-overrides.json").write_text(json.dumps(overlay), encoding="utf-8")

    rows = generate._load_source_retirement_cleanup(tmp_path)
    by_slug = {row["slug"]: row for row in rows}
    assert set(by_slug) == {"baseline-story", "editor-story"}

NEW_YEAR_SOURCE = "https://www.wpbf.com/article/palm-beach-county-new-years-eve-family-events/74823424"
NEW_YEAR_REPRINT = "2027-01-01-families-can-welcome-2027-with-countdowns-and-fireworks-in-palm-beach-county-and"
NEW_YEAR_TCT_GUIDE = "2026-12-27-treasure-coast-new-years-eve-events-2027"


def test_holiday_roundup_caught_even_when_the_generated_title_changes():
    item = _roundup_item(
        title="Families can welcome 2027 with countdowns and fireworks in Palm Beach County and on the Treasure Coast",
        headline="Families can welcome 2027 with countdowns and fireworks in Palm Beach County and on the Treasure Coast",
        source_headline="Family-friendly New Year's Eve events across Palm Beach County and the Treasure Coast - WPBF",
        source_title="",
        link=NEW_YEAR_SOURCE,
    )
    assert generate._is_external_weekend_event_roundup(item)
    assert not generate._publishable_article(item)
    assert not generate._category_eligibility_contract_assessment("things_to_do", item)["eligible"]


def test_holiday_roundup_guard_does_not_block_single_event_or_hard_news():
    for title in (
        "Fort Pierce businesses planned celebrations despite New Year's Eve fireworks cancellation",
        "Fort Pierce cancels New Year's Eve fireworks, citing budget concerns",
        "Palm City to host New Year's Eve fireworks at Charlie Leighton Park",
        "New Year's Eve events canceled after severe storm",
    ):
        item = dict(title=title, headline=title, source_headline=title)
        assert not generate._is_external_weekend_event_roundup(item)
    assert not generate._is_external_weekend_event_roundup({
        "headline": "Family-friendly New Year's Eve events across the Treasure Coast",
        "authoritative_custom": True,
    })


def test_retired_exact_source_stays_blocked_regardless_of_headline_or_new_slug(tmp_path):
    from pathlib import Path
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    overlay = Path(__file__).resolve().parents[1] / "data" / "source-retirement-editor-overrides.json"
    (data_dir / overlay.name).write_text(overlay.read_text(encoding="utf-8"), encoding="utf-8")
    item = {"headline": "An entirely different rewritten title", "slug": "2027-01-02-a-different-slug",
            "link": NEW_YEAR_SOURCE + "?utm_source=feed"}
    assert generate._editor_retired_source_republication(item, tmp_path)
    assert generate._editor_retired_source_republication({"source_url": NEW_YEAR_SOURCE}, tmp_path)
    assert not generate._editor_retired_source_republication({
        "source_url": "https://www.wpbf.com/article/different-story/74823425"
    }, tmp_path)
    assert not generate._editor_retired_source_republication(dict(item, is_custom=True), tmp_path)
    # URL blocking is forward-only: it does not add permission to retire a changed historical slug.
    assert generate._source_retirement_policy_for_slug(
        item["slug"], generate._source_retirement_policy_by_slug(tmp_path)
    ) is None


def test_holiday_source_is_blocked_after_google_wrapper_resolution(monkeypatch, tmp_path):
    from pathlib import Path
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    overlay = Path(__file__).resolve().parents[1] / "data" / "source-retirement-editor-overrides.json"
    (data_dir / overlay.name).write_text(overlay.read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(generate, "OUTPUT_DIR", tmp_path)
    wrapper = {
        "title": "Family celebrations and local fireworks - WPBF",
        "summary": "A story about local family celebrations.",
        "link": "https://news.google.com/rss/articles/example?oc=5",
        "published": "Thu, 31 Dec 2026 16:08:00 GMT",
        "source": {"title": "WPBF", "href": "https://www.wpbf.com"},
    }
    normal = {
        "title": "Martin County lifeguards rescue teen",
        "summary": "A local lifeguard rescue.",
        "link": "https://www.wpbf.com/article/unrelated-local-news/74823425",
        "published": "Thu, 31 Dec 2026 16:08:00 GMT",
        "source": {"title": "WPBF", "href": "https://www.wpbf.com"},
    }
    monkeypatch.setattr(generate.feedparser, "parse", lambda *args, **kwargs:
                        types.SimpleNamespace(entries=[wrapper, normal]))
    monkeypatch.setattr(generate, "_trusted_discovery_locality_hint", lambda item: True)
    monkeypatch.setattr(generate, "_trusted_publisher_identity", lambda *args: ("wpbf", ("wpbf.com",)))
    monkeypatch.setattr(generate, "resolve_google_news_url", lambda *args: NEW_YEAR_SOURCE)
    monkeypatch.setattr(generate, "fetch_article_text", lambda *args, **kwargs: "Verified source text. " * 100)
    rows = generate.fetch_headlines(["https://example.test/rss"], limit=10)
    assert [r["link"] for r in rows] == [normal["link"]]


def test_january_1_duplicate_exact_retirement_preserves_original_custom_guide(tmp_path):
    from pathlib import Path
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    overlay = Path(__file__).resolve().parents[1] / "data" / "source-retirement-editor-overrides.json"
    (data_dir / overlay.name).write_text(overlay.read_text(encoding="utf-8"), encoding="utf-8")
    articles = tmp_path / "articles"
    articles.mkdir()
    original = "<html>Original custom guide content</html>"
    (articles / (NEW_YEAR_TCT_GUIDE + ".html")).write_text(original, encoding="utf-8")
    (articles / (NEW_YEAR_REPRINT + ".html")).write_text("<html>Duplicate</html>", encoding="utf-8")
    rows = [
        {"slug": NEW_YEAR_TCT_GUIDE, "headline": "11 of the best New Year's Eve events on the Treasure Coast",
         "is_custom": True, "authoritative_custom": True},
        {"slug": NEW_YEAR_REPRINT, "headline": "Families can welcome 2027", "source_url": NEW_YEAR_SOURCE},
    ]
    kept, redirects, report = generate.apply_source_retirement_cleanup_to_archive(rows, articles, tmp_path)
    assert [row["slug"] for row in kept] == [NEW_YEAR_TCT_GUIDE]
    assert not redirects
    assert report["retired_count"] == 1
    assert "noindex" in (articles / (NEW_YEAR_REPRINT + ".html")).read_text(encoding="utf-8")
    assert (articles / (NEW_YEAR_TCT_GUIDE + ".html")).read_text(encoding="utf-8") == original

