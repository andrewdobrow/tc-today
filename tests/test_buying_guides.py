from copy import deepcopy
from pathlib import Path

from scripts import audience_discovery as discovery
from scripts.apply_design_v8 import add_buying_guide_navigation


def _render(root, archive):
    return discovery.render_hubs(
        root, archive,
        page_head=lambda title, desc, path, structured_data=None: (
            f'<title>{title}</title><link rel="canonical" href="https://treasurecoast.today{path}">'
        ),
        page_header=lambda **kwargs: "",
        page_footer=lambda: "",
        story_card=lambda row: f'<article><a href="/articles/{row["slug"]}.html">{row["headline"]}</a></article>',
        county_keys=lambda row: set(),
        cities=[],
        entry_date=lambda row: row.get("date", ""),
        entry_cities=lambda row: [],
    )


def _article(root, slug, **fields):
    row = {"slug": slug, "headline": slug, "date": "2026-12-20", **fields}
    path = root / "articles" / (slug + ".html")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        '<html><head><link rel="canonical" href="https://treasurecoast.today/articles/'
        + slug + '.html"></head><body><h1 class="article-headline">Article</h1></body></html>',
        encoding="utf-8",
    )
    return row


def test_buying_guides_are_explicit_canonical_and_cumulative(tmp_path):
    first = _article(tmp_path, "reading-list", article_type="product_guide", category_key="things_to_do")
    archive = [first]
    report = _render(tmp_path, archive)
    assert report["buying-guides"] == {"stories": 1, "displayed": 1, "rendered": True}
    guides = [_article(tmp_path, f"guide-{i}", article_type="product_guide", category_key="florida") for i in range(45)]
    unrelated = _article(tmp_path, "best-amazon-news", headline="Best Amazon products in local news")
    sponsor = _article(tmp_path, "sponsored-guide", article_type="product_guide", sponsored=True)
    missing = {"slug": "missing", "headline": "Missing", "article_type": "product_guide"}
    alias = dict(first, slug="old-reading", canonical_slug="reading-list")
    archive += guides + [unrelated, sponsor, missing, alias]
    original = deepcopy(archive)
    result = _render(tmp_path, archive)
    assert result["buying-guides"] == {"stories": 46, "displayed": 46, "rendered": True}
    page = (tmp_path / "buying-guides" / "index.html").read_text()
    assert 'href="https://treasurecoast.today/buying-guides/"' in page
    assert "at no additional cost to you" in page
    assert "All buying guides" in page
    assert page.count('href="/articles/reading-list.html"') == 1
    for row in guides:
        assert f'href="/articles/{row["slug"]}.html"' in page
    for slug in ("best-amazon-news", "sponsored-guide", "missing", "old-reading"):
        assert f'href="/articles/{slug}.html"' not in page
    assert archive == original
    assert "buying-guides" not in discovery.topic_keys(first)
    assert "buying-guides" in discovery.hub_topic_keys(first)
    (tmp_path / "sitemap.xml").write_text('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"></urlset>')
    discovery.append_hub_sitemap(tmp_path)
    assert "https://treasurecoast.today/buying-guides/" in (tmp_path / "sitemap.xml").read_text()


def test_buying_guides_secondary_navigation_is_idempotent():
    html = (
        '<nav id="tct-mobile-nav"><a href="/archive.html" class="mobile-nav-link">Archive</a></nav>'
        '<nav class="category-nav"><a href="/" class="cat-btn">Top News</a>'
        '<details><a href="/archive.html" class="nav-section-link">Archive</a></details></nav>'
        '<main>Original content</main>'
        '<footer><a href="/archive.html">Archive</a></footer>'
    )
    result = add_buying_guide_navigation(html)
    assert result.count('href="/buying-guides/"') == 3
    assert 'href="/buying-guides/" class="cat-btn"' not in result
    assert '<main>Original content</main>' in result
    assert add_buying_guide_navigation(result) == result
