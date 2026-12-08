from scripts.apply_design_v8 import transform, MARK, PHOTO, CSS, JS, retire_directory

def test_transform_preserves_integrations_and_named_author():
    source = '''<!doctype html><html><head><link rel="canonical" href="https://treasurecoast.today/articles/a.html"><script data-tct-mediavine-src="//example.test/ad"></script></head><body><header class="site-masthead"><div class="masthead-promo-slot"><a class="masthead-app-store" href="/app">App</a></div></header><div class="article-meta"><span class="article-category">Martin County</span><span class="article-byline">By <a href="/author/andrew-dobrow.html" rel="author">Andrew Dobrow</a></span></div><div class="article-times"><span>Published Dec 7</span></div><h1 class="article-headline">A headline</h1><div class="article-body"><p>Original text.</p></div><script data-uid="30e15672d3"></script><script data-uid="bdf645fbde"></script><footer></footer></body></html>'''
    result = transform(source, 'articles/a.html')
    assert MARK in result and PHOTO in result and CSS in result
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


def test_article_deck_sentence_boundaries_and_truncation():
    from scripts.apply_design_v8 import _first_complete_sentence
    assert _first_complete_sentence('St. Lucie County officials approved the plan on Dec. 7. More follows.') == 'St. Lucie County officials approved the plan on Dec. 7.'
    assert _first_complete_sentence('The new rate is 11.6 percent for eligible homeowners. More follows.') == 'The new rate is 11.6 percent for eligible homeowners.'
    assert _first_complete_sentence('Fort Pierce officials are considering a new plan...') == ''
    assert _first_complete_sentence('Fort Pierce officials are considering a new plan') == ''
    assert _first_complete_sentence('The meeting will begin at 7 p.m. Tuesday in Stuart. Doors open early.') == 'The meeting will begin at 7 p.m. Tuesday in Stuart.'



def test_article_deck_is_idempotent_and_preserves_body_and_sponsored_deck():
    from scripts.apply_design_v8 import _article_deck
    headline = '<h1 class="article-headline">New billboard proposal</h1>'
    lead = 'Fort Pierce officials are considering new rules for signs at their next commission meeting.'
    detail = 'The proposed ordinance would allow qualifying billboards to reach 25 feet without a height variance on smaller properties.'
    body = '<div class="article-body"><p>' + lead + '</p><p>' + detail + '</p></div>'
    source = '<meta name="description" content="' + lead + '">' + headline + body
    transformed = _article_deck(source)
    assert headline + '\n<p class="tct-v8-article-deck">' + detail + '</p>' in transformed
    assert _article_deck(transformed) == transformed
    assert body in transformed
    assert '<meta name="description" content="' + lead + '">' in transformed
    sponsored = headline + '<p class="article-guest-deck">An authored subhead.</p>' + body
    assert _article_deck(sponsored) == sponsored
    assert 'tct-v8-article-deck' not in _article_deck(headline + '<div class="article-body"><p>' + lead + '</p></div>')


def test_article_deck_prefers_distinct_authored_text_and_rejects_redundant_or_unsupported_numbers():
    from scripts.apply_design_v8 import _article_deck
    headline = '<h1 class="article-headline">City considers billboard rules</h1>'
    lead = 'Fort Pierce commissioners are considering a change to the existing city billboard regulations.'
    detail = 'The proposed ordinance would allow qualifying billboards to reach 25 feet without a height variance on smaller properties.'
    body = '<div class="article-body"><p>' + lead + '</p><p>' + detail + '</p></div>'
    authored = 'Smaller properties could qualify for billboards reaching 25 feet without a height variance under the proposed ordinance.'
    def render(value):
        return _article_deck('<meta name="tct:article-deck" content="' + value + '">' + headline + body)
    assert '<p class="tct-v8-article-deck">' + authored + '</p>' in render(authored)
    assert '<p class="tct-v8-article-deck">' + detail + '</p>' in render(lead)
    assert '<p class="tct-v8-article-deck">' + detail + '</p>' in render(authored.replace('25 feet', '90 feet'))
