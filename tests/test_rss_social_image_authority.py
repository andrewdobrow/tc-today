import importlib.util
import os
import re
import sys
import types
from pathlib import Path


def _load_generate():
    if "feedparser" not in sys.modules:
        feedparser = types.ModuleType("feedparser")
        feedparser.parse = lambda *args, **kwargs: types.SimpleNamespace(entries=[])
        sys.modules["feedparser"] = feedparser
    if "anthropic" not in sys.modules:
        anthropic = types.ModuleType("anthropic")
        anthropic.Anthropic = lambda *args, **kwargs: types.SimpleNamespace(
            messages=types.SimpleNamespace(
                create=lambda *a, **k: (_ for _ in ()).throw(
                    RuntimeError("AI calls disabled in RSS image tests")
                )
            )
        )
        sys.modules["anthropic"] = anthropic
    os.environ.setdefault("ANTHROPIC_API_KEY", "offline-test-key")
    path = Path(__file__).resolve().parents[1] / "scripts" / "generate.py"
    spec = importlib.util.spec_from_file_location("generate_rss_social_image_test", path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


generate = _load_generate()


def _media_urls(feed_xml: str):
    return re.findall(r'<media:content url="([^"]+)" medium="image" />', feed_xml)


def test_social_image_resolver_prefers_verified_source_image_from_any_publisher_cdn():
    source = (
        "https://kubrick.htvapps.com/htv-prod/images/story-photo.jpg"
        "?crop=0.5xw&resize=1200:*"
    )
    item = {
        "category_key": "indian_river",
        "image_url": source,
    }

    assert generate._social_syndication_image_url(item) == source


def test_social_image_resolver_uses_selected_editorial_photo_before_category_og():
    item = {
        "category_key": "crime",
        "image_url": (
            "https://treasurecoast.today/images/editorial/"
            "cities/port-st-lucie/port-st-lucie-beautiful.webp"
        ),
    }

    assert generate._social_syndication_image_url(item) == (
        "https://treasurecoast.today/images/editorial/cities/port-st-lucie/port-st-lucie-beautiful.webp"
    )


def test_social_image_resolver_uses_category_og_when_image_is_missing_or_branded():
    assert generate._social_syndication_image_url(
        {"category_key": "martin", "image_url": ""}
    ) == "https://treasurecoast.today/og-martin.png"

    assert generate._social_syndication_image_url(
        {
            "category_key": "st_lucie",
            "image_url": "https://treasurecoast.today/og-image.png",
        }
    ) == "https://treasurecoast.today/og-st_lucie.png"


def test_rss_always_emits_source_editorial_or_category_og_image(tmp_path, monkeypatch):
    archive = [
        {
            "slug": "source-story",
            "headline": "Source image story",
            "teaser": "A story with a verified publisher image.",
            "category_key": "indian_river",
            "first_published": "Fri, 31 Jul 2026 09:00:00 -0400",
            "image_url": "https://kubrick.htvapps.com/htv-prod/images/source.jpg?resize=1200:*",
        },
        {
            "slug": "editorial-placeholder-story",
            "headline": "Editorial placeholder story",
            "teaser": "A story using a reusable on-page editorial image.",
            "category_key": "crime",
            "first_published": "Fri, 31 Jul 2026 08:00:00 -0400",
            "image_url": (
                "https://treasurecoast.today/images/editorial/"
                "topics/crime-public-safety/police-lights.webp"
            ),
        },
        {
            "slug": "missing-image-story",
            "headline": "Missing image story",
            "teaser": "A story with no source image.",
            "category_key": "martin",
            "first_published": "Fri, 31 Jul 2026 07:00:00 -0400",
            "image_url": "",
        },
    ]
    (tmp_path / "archive.json").write_text(
        __import__("json").dumps(archive), encoding="utf-8"
    )
    monkeypatch.setattr(generate, "OUTPUT_DIR", tmp_path)

    feed = generate.render_rss_feed([], {}, max_items=10)
    urls = _media_urls(feed)

    assert len(urls) == 3
    assert any(url.startswith("https://kubrick.htvapps.com/") for url in urls)
    assert "https://treasurecoast.today/images/editorial/topics/crime-public-safety/police-lights.webp" in urls
    assert "https://treasurecoast.today/og-martin.png" in urls
    assert not any("/images/fallback/" in url for url in urls)


def test_article_open_graph_uses_same_authoritative_social_image_policy():
    source_url = "https://kubrick.htvapps.com/htv-prod/images/source-story.jpg"
    source_page = generate.render_article_page(
        {
            "headline": "Publisher source image remains social image",
            "teaser": "A verified source image should appear in social metadata.",
            "body": "This is the confirmed article body with enough context for rendering.",
            "image_url": source_url,
            "first_published": "Fri, 31 Jul 2026 09:00:00 -0400",
        },
        "Indian River County",
        "indian_river",
        "2026-07-31",
        "source-image-story",
    )
    assert f'<meta property="og:image" content="{source_url}">' in source_page

    placeholder_page = generate.render_article_page(
        {
            "headline": "Editorial photo used in social metadata",
            "teaser": "The reusable article image is the social preview.",
            "body": "This is the confirmed article body with enough context for rendering.",
            "image_url": (
                "https://treasurecoast.today/images/editorial/"
                "cities/port-st-lucie/port-st-lucie-beautiful.webp"
            ),
            "first_published": "Fri, 31 Jul 2026 09:00:00 -0400",
        },
        "Crime & Safety",
        "crime",
        "2026-07-31",
        "placeholder-image-story",
    )
    assert (
        '<meta property="og:image" content="https://treasurecoast.today/images/editorial/cities/port-st-lucie/port-st-lucie-beautiful.webp">'
        in placeholder_page
    )


def test_runtime_rss_social_image_contract_passes_and_reports_counts(tmp_path, monkeypatch):
    archive = [
        {
            "slug": "verified-source",
            "headline": "Verified source",
            "teaser": "Verified source image story.",
            "category_key": "indian_river",
            "first_published": "Fri, 31 Jul 2026 09:00:00 -0400",
            "image_url": "https://kubrick.htvapps.com/htv-prod/images/source.jpg",
        },
        {
            "slug": "category-fallback",
            "headline": "Category fallback",
            "teaser": "Editorial placeholder story.",
            "category_key": "crime",
            "first_published": "Fri, 31 Jul 2026 08:00:00 -0400",
            "image_url": "https://treasurecoast.today/images/editorial/cities/stuart/stuart.webp",
        },
    ]
    import json

    (tmp_path / "archive.json").write_text(json.dumps(archive), encoding="utf-8")
    monkeypatch.setattr(generate, "OUTPUT_DIR", tmp_path)
    (tmp_path / "feed.xml").write_text(
        generate.render_rss_feed([], {}, max_items=10), encoding="utf-8"
    )

    report = generate.validate_rss_social_image_contract(tmp_path)

    assert report["status"] == "passed"
    assert report["rss_items"] == 2
    assert report["source_images"] == 1
    assert report["editorial_photo_images"] == 1
    assert report["category_og_images"] == 0
    assert (tmp_path / "data" / "rss-social-image-contract.json").exists()


def test_runtime_rss_social_image_contract_rejects_unrecorded_editorial_photo(tmp_path):
    import json
    import pytest

    archive = [
        {
            "slug": "bad-image",
            "headline": "Bad image",
            "teaser": "This feed item is intentionally invalid.",
            "category_key": "crime",
            "first_published": "Fri, 31 Jul 2026 08:00:00 -0400",
            "image_url": "https://treasurecoast.today/images/editorial/cities/stuart/stuart.webp",
        }
    ]
    (tmp_path / "archive.json").write_text(json.dumps(archive), encoding="utf-8")
    (tmp_path / "feed.xml").write_text(
        """<?xml version="1.0"?><rss xmlns:media="http://search.yahoo.com/mrss/"><channel>
        <item><guid>https://treasurecoast.today/articles/bad-image.html</guid>
        <media:content url="https://treasurecoast.today/images/editorial/cities/stuart/stuart.webp" medium="image" />
        </item></channel></rss>""",
        encoding="utf-8",
    )

    with pytest.raises(RuntimeError, match="RSS social image contract FAILED"):
        generate.validate_rss_social_image_contract(tmp_path)

    report = json.loads(
        (tmp_path / "data" / "rss-social-image-contract.json").read_text(encoding="utf-8")
    )
    assert report["status"] == "failed"
    assert report["issue_count"] >= 1


def test_live_source_enrichment_is_persisted_before_contract_validation(tmp_path, monkeypatch):
    import json

    source = "https://kubrick.htvapps.com/htv-prod/images/live-source.jpg"
    archive = [
        {
            "slug": "live-source-story",
            "headline": "Live source story",
            "teaser": "The archive still has an article-only placeholder.",
            "category_key": "crime",
            "first_published": "Fri, 31 Jul 2026 08:00:00 -0400",
            "image_url": (
                "https://treasurecoast.today/images/editorial/"
                "topics/crime-public-safety/police-lights.webp"
            ),
        }
    ]
    (tmp_path / "archive.json").write_text(json.dumps(archive), encoding="utf-8")
    articles = tmp_path / "articles"
    articles.mkdir()
    (articles / "live-source-story.html").write_text(
        '''<html><head>
<meta property="og:image" content="https://treasurecoast.today/og-crime.png">
<meta name="twitter:image" content="https://treasurecoast.today/og-crime.png">
<script type="application/ld+json">{"@type":"NewsArticle","image":["https://treasurecoast.today/og-crime.png"]}</script>
</head><body><img src="https://treasurecoast.today/images/editorial/topics/crime-public-safety/police-lights.webp"></body></html>''',
        encoding="utf-8",
    )
    monkeypatch.setattr(generate, "OUTPUT_DIR", tmp_path)
    categories = [
        {
            "category_key": "crime",
            "hero": {
                "slug": "live-source-story",
                "_archived_slug": "live-source-story",
                "headline": "Live source story",
                "category_key": "crime",
                "image_url": source,
            },
            "cards": [],
        }
    ]

    feed = generate.render_rss_feed(categories, {}, max_items=10)
    (tmp_path / "feed.xml").write_text(feed, encoding="utf-8")
    persisted = json.loads((tmp_path / "archive.json").read_text(encoding="utf-8"))

    assert persisted[0]["image_url"].endswith("police-lights.webp")
    assert persisted[0]["source_image_url"] == source
    assert persisted[0]["social_image_source"] == "verified_live_article_source"
    assert source in feed

    page = (articles / "live-source-story.html").read_text(encoding="utf-8")
    assert f'<meta property="og:image" content="{source}">' in page
    assert f'<meta name="twitter:image" content="{source}">' in page
    assert 'police-lights.webp' in page  # visible article fallback remains untouched

    report = generate.validate_rss_social_image_contract(tmp_path)
    assert report["status"] == "passed"
    assert report["persisted_source_images"] == 1
    assert report["article_social_metadata_matches"] == 1


def test_editorial_photo_sync_does_not_replace_visible_article_photo(tmp_path, monkeypatch):
    import json

    archive = [
        {
            "slug": "category-og-story",
            "headline": "Category OG story",
            "teaser": "No source image exists.",
            "category_key": "martin",
            "first_published": "Fri, 31 Jul 2026 08:00:00 -0400",
            "image_url": (
                "https://treasurecoast.today/images/editorial/"
                "cities/stuart/stuart.webp"
            ),
        }
    ]
    (tmp_path / "archive.json").write_text(json.dumps(archive), encoding="utf-8")
    articles = tmp_path / "articles"
    articles.mkdir()
    (articles / "category-og-story.html").write_text(
        '''<html><head>
<meta property="og:image" content="https://treasurecoast.today/og-image.png">
<meta name="twitter:image" content="https://treasurecoast.today/og-image.png">
<script type="application/ld+json">{"@type":"NewsArticle","image":["https://treasurecoast.today/og-image.png"]}</script>
</head><body><img src="https://treasurecoast.today/images/editorial/cities/stuart/stuart.webp"></body></html>''',
        encoding="utf-8",
    )
    monkeypatch.setattr(generate, "OUTPUT_DIR", tmp_path)

    feed = generate.render_rss_feed([], {}, max_items=10)
    (tmp_path / "feed.xml").write_text(feed, encoding="utf-8")
    page = (articles / "category-og-story.html").read_text(encoding="utf-8")

    assert "https://treasurecoast.today/images/editorial/cities/stuart/stuart.webp" in feed
    assert '<meta property="og:image" content="https://treasurecoast.today/images/editorial/cities/stuart/stuart.webp">' in page
    assert 'cities/stuart/stuart.webp' in page
    report = generate.validate_rss_social_image_contract(tmp_path)
    assert report["status"] == "passed"


def test_live_category_recovery_persists_exact_fallback_authority(tmp_path, monkeypatch):
    import json

    archive = [
        {
            "slug": "category-recovery-story",
            "headline": "Category recovery story",
            "teaser": "The live placement has the authoritative category context.",
            "category_key": "crime",
            "first_published": "Fri, 31 Jul 2026 08:00:00 -0400",
            "image_url": "https://treasurecoast.today/images/editorial/cities/stuart/stuart.webp",
        }
    ]
    (tmp_path / "archive.json").write_text(json.dumps(archive), encoding="utf-8")
    articles = tmp_path / "articles"
    articles.mkdir()
    (articles / "category-recovery-story.html").write_text(
        '''<html><head>
<meta content="https://treasurecoast.today/og-image.png" property="og:image">
<meta content="https://treasurecoast.today/og-image.png" name="twitter:image">
<script type="application/ld+json">{"@type":"NewsArticle","image":["https://treasurecoast.today/og-image.png"]}</script>
</head><body></body></html>''',
        encoding="utf-8",
    )
    monkeypatch.setattr(generate, "OUTPUT_DIR", tmp_path)
    categories = [
        {
            "category_key": "martin",
            "hero": {
                "slug": "category-recovery-story",
                "_archived_slug": "category-recovery-story",
                "headline": "Category recovery story",
                "category_key": "martin",
                "image_url": "https://treasurecoast.today/images/editorial/cities/stuart/stuart.webp",
            },
            "cards": [],
        }
    ]

    feed = generate.render_rss_feed(categories, {}, max_items=10)
    (tmp_path / "feed.xml").write_text(feed, encoding="utf-8")
    persisted = json.loads((tmp_path / "archive.json").read_text(encoding="utf-8"))[0]

    assert "https://treasurecoast.today/images/editorial/cities/stuart/stuart.webp" in feed
    assert persisted["category_key"] == "crime"  # editorial archive identity is untouched
    assert persisted["rss_social_image_url"] == "https://treasurecoast.today/images/editorial/cities/stuart/stuart.webp"
    assert persisted["rss_social_image_kind"] == "editorial_photo"
    assert persisted["rss_social_image_category_key"] == "martin"

    report = generate.validate_rss_social_image_contract(tmp_path)
    assert report["status"] == "passed"
    assert report["authority_items"] == 1


def test_social_meta_sync_handles_content_before_marker_attribute(tmp_path):
    source = "https://cdn.example.com/story-image.jpg?x=1&y=2"
    article = tmp_path / "story.html"
    article.write_text(
        '''<html><head>
<meta content="https://treasurecoast.today/og-image.png" property="og:image">
<meta content="https://treasurecoast.today/og-image.png" name="twitter:image">
<script type="application/ld+json">{"@type":"NewsArticle","image":["https://treasurecoast.today/og-image.png"]}</script>
</head><body></body></html>''',
        encoding="utf-8",
    )

    assert generate._sync_article_social_image_metadata(article, source) is True
    page = article.read_text(encoding="utf-8")
    assert generate._meta_tag_content(page, "property", "og:image") == source
    assert generate._meta_tag_content(page, "name", "twitter:image") == source
    assert source.replace("&", "&amp;") in page


def test_article_visible_hero_prefers_durable_source_image_over_editorial_fallback():
    source_url = "https://cbs12.com/resources/media2/16x9/1200/source-crash.jpg"
    fallback_url = (
        "https://treasurecoast.today/images/editorial/topics/"
        "roads-transportation/traffic.webp"
    )
    page = generate.render_article_page(
        {
            "headline": "One northbound lane reopens on Florida's Turnpike after fatal box truck crash in St. Lucie County",
            "teaser": "One northbound lane reopened after a fatal box truck crash.",
            "body": "The crash happened on Florida's Turnpike in St. Lucie County.",
            "image_url": fallback_url,
            "source_image_url": source_url,
            "image_credit": "CBS12",
            "first_published": "Mon, 07 Sep 2026 14:51:06 -0400",
        },
        "Crime & Safety",
        "crime",
        "2026-09-07",
        "turnpike-source-image-authority",
    )

    assert f'<figure class="article-hero-image"><img src="{source_url}"' in page
    assert f'<meta property="og:image" content="{source_url}">' in page
    assert fallback_url not in page


def test_sebastian_selected_photo_replaces_branded_metadata_in_retained_article(tmp_path):
    import json
    photo = "https://treasurecoast.today/images/editorial/cities/sebastian/Welcome-to-Sebastian.webp"
    branded = "https://treasurecoast.today/og-indian_river.png"
    row = {"slug":"sebastian-test","headline":"Sebastian annexation","category_key":"indian_river","image_url":photo,"is_custom":True}
    (tmp_path / "archive.json").write_text(json.dumps([row]))
    (tmp_path / "articles").mkdir()
    page = tmp_path / "articles/sebastian-test.html"
    page.write_text(f'<html><head><meta property="og:image" content="{branded}"><meta property="og:image:width" content="1200"><meta property="og:image:height" content="630"><meta name="twitter:image" content="{branded}"><script type="application/ld+json">{{"@type":"NewsArticle","image":["{branded}"]}}</script></head><body><figure class="article-hero-image"><img src="{photo}"></figure><p>Preserve text.</p></body></html>')
    assert generate.reconcile_retained_editorial_social_photos(tmp_path)==1
    result=page.read_text()
    assert branded not in result
    assert "og:image:width" not in result and "og:image:height" not in result
    assert f'"image":["{photo}"]' in result and "Preserve text." in result
    assert generate.reconcile_retained_editorial_social_photos(tmp_path)==0


def test_source_priority_and_legacy_fallback_are_preserved():
    photo="https://treasurecoast.today/images/editorial/cities/sebastian/Welcome-to-Sebastian.webp"
    source="https://cdn.example.com/photos/story.jpg"
    assert generate._social_syndication_image_url({"image_url":photo,"source_image_url":source})==source
    assert not generate._is_social_editorial_photo("https://treasurecoast.today.evil.example/images/editorial/photo.jpg")
    assert not generate._is_social_editorial_photo("https://treasurecoast.today/images/editorial/../logo.png")
    assert generate._social_syndication_image_url({"image_url":"https://treasurecoast.today/images/fallback/old.jpg","category_key":"indian_river"})=="https://treasurecoast.today/og-indian_river.png"
