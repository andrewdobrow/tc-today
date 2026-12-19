from scripts.apply_design_v8 import transform, MARK, PHOTO, CSS, JS, retire_directory

def test_transform_preserves_integrations_and_named_author():
    source = '''<!doctype html><html><head><link rel="canonical" href="https://treasurecoast.today/articles/a.html"><script data-tct-mediavine-src="//example.test/ad"></script></head><body><header class="site-masthead"><div class="masthead-promo-slot"><a class="masthead-app-store" href="/app">App</a></div></header><div class="article-meta"><span class="article-category">Martin County</span><span class="article-byline">By <a href="/author/andrew-dobrow.html" rel="author">Andrew Dobrow</a></span></div><div class="article-times"><span>Published Dec 7</span></div><h1 class="article-headline">A headline</h1><div class="article-body"><p>Original text.</p></div><script data-uid="30e15672d3"></script><script data-uid="bdf645fbde"></script><footer></footer></body></html>'''
    result = transform(source, 'articles/a.html')
    assert MARK in result and PHOTO in result and CSS in result
    assert result.count('data-tct-headline-fit') == 1
    assert result.index('A headline') < result.index(PHOTO)
    assert '<div class="article-body"><p>Original text.</p></div>' in result
    for marker in ('data-uid="30e15672d3"', 'data-uid="bdf645fbde"', 'data-tct-mediavine-src=', 'rel="canonical"'):
        assert source.count(marker) == result.count(marker)
    assert transform(result,'articles/a.html') == result

def test_retired_directory_does_not_remove_news_articles(tmp_path):
    (tmp_path/'missing-persons').mkdir()
    (tmp_path/'missing-persons.html').write_text('Old directory')
    (tmp_path/'missing-persons'/'person.html').write_text('Old record')
    (tmp_path/'sitemap.xml').write_text('<urlset><url><loc>https://treasurecoast.today/articles/missing-persons-report.html</loc></url><url><loc>https://treasurecoast.today/missing-persons.html</loc></url><url><loc>https://treasurecoast.today/missing-persons/person.html</loc></url><url><loc>https://treasurecoast.today/archive.html</loc></url></urlset>')
    retire_directory(tmp_path)
    assert 'noindex,follow' in (tmp_path/'missing-persons.html').read_text()
    assert 'noindex,follow' in (tmp_path/'missing-persons'/'person.html').read_text()
    sitemap=(tmp_path/'sitemap.xml').read_text()
    assert '/articles/missing-persons-report.html' in sitemap and '/archive.html' in sitemap
    assert '/missing-persons.html' not in sitemap and '/missing-persons/person.html' not in sitemap


def test_regular_article_decks_are_removed_without_touching_seo_or_guest_subheads():
    from scripts.apply_design_v8 import _remove_article_deck
    seo = '<meta name="description" content="Original SEO description.">'
    old_meta = '<meta name="tct:article-deck" content="Previously generated deck.">'
    headline = '<h1 class="article-headline">A headline</h1>'
    old_deck = '\n<p class="tct-v8-article-deck">Previously generated deck.</p>'
    guest = '<p class="article-guest-deck">Editor-approved guest subhead.</p>'
    body = '<div class="article-body"><p>Original reporting stays intact.</p></div>'
    source = seo + old_meta + headline + old_deck + body
    assert _remove_article_deck(source) == seo + headline + body
    assert _remove_article_deck(seo + headline + body) == seo + headline + body
    assert _remove_article_deck(seo + headline + guest + body) == seo + headline + guest + body
    assert _remove_article_deck(_remove_article_deck(source)) == _remove_article_deck(source)


def test_mediavine_desktop_headline_slot_is_exact_and_idempotent():
    from scripts.apply_design_v8 import HEADLINE_AD, _add_headline_ad
    headline = '<h1 class="article-headline">Headline</h1>'
    byline = '<div class="article-meta tct-v8-byline-row">Byline</div>'
    opening = '<div class="article-editorial-grid">'
    main = '<div class="article-main-column"><div class="article-body">Original copy</div></div>'
    rail = '<aside class="article-side-rail"><section>Related</section></aside></div>'
    loader = '<script data-tct-mediavine-src="//example.test/ad"></script>'
    source = loader + headline + byline + opening + main + rail
    result = _add_headline_ad(source)
    assert result == loader + opening + '\n<div class="tct-v8-article-heading">' + headline + byline + '</div>\n' + main + rail.replace('<aside class="article-side-rail">', '<aside class="article-side-rail">' + HEADLINE_AD)
    assert result.count('data-slot="SidebarAtf"') == 1
    assert 'class="mv_slot_target_desktop" data-slot="SidebarAtf" data-hint-slot-sizes="d300x250"' in result
    assert _add_headline_ad(result) == result
    assert _add_headline_ad(loader + HEADLINE_AD + '\n' + headline + byline + opening + main + rail) == result
    assert _add_headline_ad(headline + byline + opening + main + rail) == headline + byline + opening + main + rail
    assert _add_headline_ad(loader + headline) == loader + headline
    marked = '<html data-tct-design="v8"><head><link rel="stylesheet" href="/tct-v8.css?v=12"></head><body>' + source + '</body></html>'
    updated = transform(marked, 'articles/a.html')
    # Verify that the old cache key was replaced with the current adapter key.
    # The desktop-slot test must not depend on an unrelated CSS release number.
    assert HEADLINE_AD in updated
    assert CSS.split('href="')[1].split('"')[0] in updated
    assert '/tct-v8.css?v=12' not in updated
    assert transform(updated, 'articles/a.html') == updated
    assert HEADLINE_AD not in transform(marked, 'index.html')
    assert updated.count('data-tct-headline-fit') == 1
    assert 'data-tct-headline-fit' not in transform(marked, 'index.html')


def test_compact_author_block_preserves_both_timestamp_values_and_is_idempotent():
    from scripts.apply_design_v8 import _compact_article_byline
    byline = 'By <a href="/author/andrew-dobrow.html" rel="author">Andrew Dobrow</a>'
    dates = '<div class="article-times"><span class="article-published">Published Dec 8</span><span class="article-updated">Updated Dec 9</span></div>'
    original = '<div class="article-meta tct-v8-byline-row"><span class="article-byline">' + PHOTO + '<span>' + byline + '</span></span></div>\n' + dates
    updated = _compact_article_byline(original)
    assert 'tct-v8-compact-byline' in updated
    assert PHOTO + '<span class="article-byline">' + byline + '</span>' + dates in updated
    assert updated.count('Published Dec 8') == updated.count('Updated Dec 9') == 1
    assert _compact_article_byline(updated) == updated


def test_sponsored_ad_free_policy_removes_loaders_and_preserves_reporting():
    from scripts.apply_design_v8 import enforce_sponsored_ad_free
    raw = ('<html><head><script async src="//scripts.mediavine.com/tags/example.js"></script>'
           '<script data-tct-mediavine-member-gate data-tct-mediavine-src="//scripts.mediavine.com/tags/example.js" src="/member-ad-gate.js?v=1"></script>'
           '<script src="/main.js?v=1"></script><link rel="canonical" href="https://example.com/a"></head><body>'
           '<h1 class="article-headline">A feature</h1>'
           '<span class="article-byline article-sponsored-byline">Sponsored by Example</span>'
           '<div class="article-body"><p>Original reporting.</p></div>'
           '<script data-uid="kit"></script></body></html>')
    result = enforce_sponsored_ad_free(raw, 'articles/a.html')
    assert 'data-tct-sponsored-ad-free' in result
    assert 'scripts.mediavine.com' not in result
    assert '/member-ad-gate.js' not in result
    for marker in ('<p>Original reporting.</p>', 'Sponsored by Example', 'rel="canonical"',
                   'data-uid="kit"', 'src="/main.js?v=1"'):
        assert marker in result
    assert enforce_sponsored_ad_free(result, 'articles/a.html') == result
    assert enforce_sponsored_ad_free(raw, 'index.html') == raw
    ordinary = raw.replace('article-sponsored-byline', 'ordinary-byline')
    assert enforce_sponsored_ad_free(ordinary, 'articles/a.html') == ordinary
    assert 'data-tct-sponsored-ad-free' in enforce_sponsored_ad_free(ordinary, 'articles/a.html', {'a'})


def test_existing_sponsored_pages_and_advertising_offer():
    from pathlib import Path
    from scripts.apply_design_v8 import sponsored_article_slugs, enforce_sponsored_ad_free
    root = Path(__file__).resolve().parents[1]
    slugs = sponsored_article_slugs(root)
    assert {
        '2026-10-04-three-generations-later-packard-roofing-remains-rooted-on-the-treasure-coast',
        '2026-10-21-new-xfinity-store-opens-in-stuart-comcast-announces-35000-grant-for-martin-county-pal',
        'florida-roof-age-law-roof-inspection-treasure-coast-homeowners',
    }.issubset(slugs)
    for slug in slugs:
        relative = 'articles/' + slug + '.html'
        raw = (root / relative).read_text(encoding='utf-8')
        updated = enforce_sponsored_ad_free(transform(raw, relative), relative, slugs)
        assert 'data-tct-sponsored-ad-free' in updated
        assert 'data-tct-mediavine-src=' not in updated
        assert 'scripts.mediavine.com/tags/' not in updated
        assert 'article-sponsored-byline' in updated
    for relative in ('content/advertise-page.html', 'advertise.html'):
        assert 'Ad-free reading experience.' in (root / relative).read_text(encoding='utf-8')


def test_headline_script_cache_key_refreshes_without_duplicate_script():
    from scripts.apply_design_v8 import HEADLINE_JS, _add_headline_fit_script
    old = '<html><head><script defer src="/tct-article-headline.js?v=1" data-tct-headline-fit></script></head><body><h1 class="article-headline">A headline</h1></body></html>'
    updated = _add_headline_fit_script(old)
    assert HEADLINE_JS in updated
    assert updated.count('data-tct-headline-fit') == 1
    assert '/tct-article-headline.js?v=1"' not in updated
    assert _add_headline_fit_script(updated) == updated



def test_shared_masthead_normalizes_assets_navigation_and_search_on_generated_hubs():
    from pathlib import Path
    from scripts.apply_design_v8 import normalize_shared_masthead, HEADER, SEARCH_OVERLAY
    root = Path(__file__).resolve().parents[1]
    home = transform((root / "index.html").read_text(encoding="utf-8"), "index.html")
    article = ('<html><head><title>Property tax news</title>'
               '<link rel="canonical" href="https://treasurecoast.today/property-taxes/">'
               '<link rel="stylesheet" href="/style.css?v=old"><style>.city-page{color:black}</style>'
               '</head><body><header class="site-masthead"><nav>'
               '<a class="cat-btn active" href="/?cat=martin">Martin County</a>'
               '</nav></header><main><h1>Treasure Coast Property Tax News</h1></main>'
               '<script src="/main.js?v=old"></script></body></html>')
    rendered = normalize_shared_masthead(transform(article, "property-taxes/index.html"), "property-taxes/index.html", home)
    for name in ("style.css", "membership.css", "donation-model.css", "tct-v8.css"):
        assert rendered.count('href="/' + name + '?') == 1
    assert rendered.index('href="/membership.css?') < rendered.index('href="/donation-model.css?') < rendered.index('href="/tct-v8.css?')
    assert HEADER.search(rendered).group().count('class="support-btn membership-subscribe-btn tct-donate-header"') == 1
    assert 'href="/?cat=martin" class="cat-btn active"' in rendered
    assert 'data-cat="martin"' not in HEADER.search(rendered).group()
    assert rendered.count('id="tct-site-search"') == 1
    assert SEARCH_OVERLAY.search(rendered).group() == SEARCH_OVERLAY.search(home).group()
    assert '<main><h1>Treasure Coast Property Tax News</h1></main>' in rendered
    assert '<style>.city-page{color:black}</style>' in rendered
    assert 'href="https://treasurecoast.today/property-taxes/"' in rendered
    assert rendered.count('src="/main.js?v=old"') == 1
    assert normalize_shared_masthead(rendered, "property-taxes/index.html", home) == rendered


def test_shared_masthead_leaves_redirects_untouched():
    from scripts.apply_design_v8 import normalize_shared_masthead
    redirect = '<html><head><meta http-equiv="refresh" content="0;url=/archive.html"></head></html>'
    assert normalize_shared_masthead(redirect, "articles/retired.html", "") == redirect
