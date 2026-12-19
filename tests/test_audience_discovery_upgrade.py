from scripts import audience_discovery as d
from scripts import build_audience_features as f


def story(slug, headline, date="2026-11-01", **extra):
    return {"slug": slug, "headline": headline, "date": date, "county_keys": ["martin"], **extra}


def test_development_beats_incidental_groundbreaking():
    current = story("rio", "Rio Marine Village breaks ground in Jensen Beach with 342 apartments and marina")
    unrelated = story("school", "Murray Middle School breaks ground on $33 million rebuild")
    related = story("housing", "Commission approves residential development with 150 townhouses")
    _, rows = f._related_entries(current, [unrelated, related])
    assert rows[0]["slug"] == "housing"
    assert not f._strong_related_match(current, unrelated)


def test_historical_named_project_found_outside_recent_pool():
    old = story("old", "Rio Marine Village receives approval")
    current = story("now", "Rio Marine Village begins construction")
    index = d.historical_index([old])
    assert old in d.historical_candidates(current, index)


def test_contextual_link_is_exact_idempotent_and_keeps_quotes_and_lead():
    old = story("old", "Rio Marine Village receives approval")
    current = story("now", "New project opens", "2026-12-01")
    page = '<div class="article-body"><p>Rio Marine Village is planned.</p><p>Work at Rio Marine Village starts this month.</p><p>“Rio Marine Village is great,” she said.</p></div>'
    updated = d.context_links(page, current, [old], {"old": old})
    assert updated.count('data-tct-recirculation-link="contextual"') == 1
    assert d.OWN_LINK.sub(lambda m: m.group(1), updated) == page
    assert d.context_links(updated, current, [old], {"old": old}) == updated
    assert d.context_links(page, current, [old], {}) == page
    assert d.context_links(page, dict(current, sponsored=True), [old], {"old": old}) == page


def test_no_future_target_or_redirect(tmp_path):
    old = story("old", "Rio Marine Village receives approval", "2026-12-02")
    current = story("now", "New project opens", "2026-12-01")
    page = '<div class="article-body"><p>Lead.</p><p>Work at Rio Marine Village starts this month.</p></div>'
    assert d.context_links(page, current, [old], {"old": old}) == page
    folder = tmp_path / "articles"
    folder.mkdir()
    (folder / "old.html").write_text('<head><meta http-equiv="refresh" content="0;url=/other"></head><h1 class="article-headline">Redirect</h1>')
    assert d.public_targets(tmp_path, [old]) == {}


def test_description_uses_complete_sentence_and_keeps_dates():
    page = '<head><meta name="description" content="Truncated wor"><script type="application/ld+json">{"@type":"NewsArticle","datePublished":"2026-12-01","dateModified":"2026-12-01","description":"Old"}</script></head><div class="article-body"><p>St. Lucie County approved a new road improvement plan on Monday. More details follow.</p></div>'
    updated = d.refresh_description(page)
    assert "St. Lucie County approved a new road improvement plan on Monday." in updated
    assert updated.count("2026-12-01") == 2
    assert d.refresh_description(updated) == updated


def test_directory_reconciliation_is_idempotent(tmp_path):
    path = tmp_path / "development"
    path.mkdir()
    (path / "index.html").write_text("hub")
    block = d.directory(tmp_path)
    result = d.insert_directory("<main>News</main>", block)
    assert 'href="/development/"' in result
    assert d.insert_directory(result, block) == result


def test_context_rebuild_ignores_existing_owned_inline_link():
    old = story("old", "Rio Marine Village receives approval")
    current = story("now", "New project opens", "2026-12-01")
    page = '<div class="article-body"><p>Lead.</p><p>Work at Rio Marine Village starts this month.</p><!-- TCT_ARTICLE_INLINE_RECOMMENDATION_START --><aside><a href="/articles/old.html">Also read</a></aside><!-- TCT_ARTICLE_INLINE_RECOMMENDATION_END --></div>'
    updated = d.context_links(page, current, [old], {"old": old})
    assert 'data-tct-recirculation-link="contextual"' in updated
    assert d.context_links(updated, current, [old], {"old": old}) == updated


def test_hub_sitemap_does_not_touch_event_entries(tmp_path):
    path = tmp_path / "development"
    path.mkdir()
    (path / "index.html").write_text("hub")
    sitemap = tmp_path / "sitemap.xml"
    sitemap.write_text('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>https://treasurecoast.today/events/example.html</loc></url></urlset>')
    assert d.append_hub_sitemap(tmp_path)["added"] == 1
    assert "https://treasurecoast.today/events/example.html" in sitemap.read_text()
    assert "https://treasurecoast.today/development/" in sitemap.read_text()
    assert d.append_hub_sitemap(tmp_path)["added"] == 0
