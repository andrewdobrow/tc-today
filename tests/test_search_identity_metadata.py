import json
import re
from scripts.sync_search_identity import normalize, validate_homepage, SITE, ORG_ID


def test_homepage_has_one_authoritative_site_name_and_is_idempotent():
    old = '<html><head><link rel="canonical" href="https://treasurecoast.today"><meta property="og:url" content="https://treasurecoast.today"></head><body>Unchanged</body></html>'
    new = normalize(old, homepage=True)
    validate_homepage(new)
    assert new == normalize(new, homepage=True)
    assert new.split("</head>")[1] == old.split("</head>")[1]


def test_article_identity_preserves_dates_author_and_body():
    data = {"@type": "NewsArticle", "headline": "Example", "author": {"name": "Guest"}, "datePublished": "2026-11-27T16:49:16-05:00", "dateModified": "2026-11-27T17:00:00-05:00", "publisher": {"name": "Treasure Coast Today"}}
    old = '<head><link rel="canonical" href="' + SITE + 'articles/example.html"><script type="application/ld+json">' + json.dumps(data) + '</script></head><body>Original</body>'
    new = normalize(old, article=True)
    found = json.loads(re.search(r'<script[^>]+>(.*?)</script>', new).group(1))
    assert found["publisher"]["@id"] == ORG_ID
    assert found["author"] == data["author"]
    assert found["datePublished"] == data["datePublished"]
    assert found["dateModified"] == data["dateModified"]
    assert '<meta property="article:published_time" content="2026-11-27T16:49:16-05:00">' in new
    assert '<meta property="article:modified_time" content="2026-11-27T17:00:00-05:00">' in new
    assert "max-image-preview:large" in new
    assert new == normalize(new, article=True)
    assert new.split("</head>")[1] == old.split("</head>")[1]


def test_existing_robots_directives_and_external_canonical_are_preserved():
    old = '<head><link rel="canonical" href="' + SITE + 'articles/example.html"><meta name="robots" content="noindex"></head>'
    assert "max-image-preview" not in normalize(old, article=True)
    external = '<head><link rel="canonical" href="https://example.com"></head>'
    assert normalize(external, article=True) == external
