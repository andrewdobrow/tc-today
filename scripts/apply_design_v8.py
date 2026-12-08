#!/usr/bin/env python3
"""Apply the approved V8 presentation to the deployment checkout.

The canonical generated HTML, editorial ranking, feeds, article copy, and ad
and newsletter integration remain authoritative. Never deploy the shadow
prototype or its review controls. This pass is repeatable and stdlib-only.
"""
from pathlib import Path
import html as html_lib
import json
import re

ROOT = Path(__file__).resolve().parents[1]
MARK = 'data-tct-design="v8"'
PHOTO = '<img class="tct-v8-author-photo" src="/images/andrew-dobrow.png" alt="" width="40" height="40" decoding="async">'
CSS = '<link rel="stylesheet" href="/tct-v8.css?v=6" data-tct-v8-style>'
JS = '<script src="/tct-v8.js?v=3" data-tct-v8-script></script>'
ADVERTISE = '<a class="tct-v8-advertise" href="/advertise.html">ADVERTISE</a>'
HEADER = re.compile(r'<header\b[^>]*class="[^"]*\bsite-masthead\b[^"]*"[^>]*>[\s\S]*?</header>', re.I)
FOOTER = re.compile(r'<footer\b[^>]*>[\s\S]*?</footer>', re.I)
MISSING_LINK = re.compile(r'<a\b[^>]*href="/missing-persons\.html"[^>]*>\s*Missing Persons\s*</a>', re.I)
APP_PROMO = re.compile(r'<a\b[^>]*class="(?:masthead-app-store|masthead-newsletter)"[^>]*>[\s\S]*?</a>', re.I)
BYLINE = re.compile(r'(<span class="article-byline">)(By\s+<a href="/author/andrew-dobrow\.html" rel="author">Andrew Dobrow</a>)')
ARTICLE_HEADER = re.compile(r'<div class="article-meta">\s*(<span class="article-category"[^>]*>[\s\S]*?</span>)\s*(<span class="article-byline">[\s\S]*?</span>)\s*</div>\s*(<div class="article-times">[\s\S]*?</div>)\s*(<h1 class="article-headline"[^>]*>[\s\S]*?</h1>)', re.I)

ARTICLE_HEADLINE = re.compile(r'<h1 class="article-headline"[^>]*>[\s\S]*?</h1>', re.I)
ARTICLE_DECK = re.compile(r'\n<p class="tct-v8-article-deck">[\s\S]*?</p>', re.I)
DESCRIPTION = re.compile(r'<meta\s+name="description"\s+content="([^"]*)"', re.I)
NEWS_SCHEMA = re.compile(r'<script\b[^>]*type="application/ld\+json"[^>]*>([\s\S]*?)</script>', re.I)
FIRST_BODY = re.compile(r'<div class="article-body"[^>]*>\s*<p\b[^>]*>([\s\S]*?)</p>', re.I)

def _plain(value):
    return ' '.join(html_lib.unescape(re.sub(r'<[^>]+>', '', str(value or ''))).split())

def _first_complete_sentence(value):
    text = _plain(value)
    for match in re.finditer(r'[.!?](?:["”’)]*)($|\s+)', text):
        end = match.start() + len(match.group().rstrip())
        sentence = text[:end]
        if sentence.endswith(('...', '…')):
            return ''
        if re.search(r'\b(?:St|Ft|Dr|Mr|Mrs|Ms|Jr|Sr|No|Gov|Rep|Sen|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec|[A-Z]|a\.m|p\.m)\.
    h = MISSING_LINK.sub('', match.group())
    h = APP_PROMO.sub(ADVERTISE, h, count=1)
    if ADVERTISE not in h:
        h = h.replace('<div class="masthead-promo-slot">', '<div class="masthead-promo-slot">' + ADVERTISE, 1)
    h = re.sub(r'<time\b[^>]*id="tct-live-time"[^>]*>[\s\S]*?</time>', '', h, count=1)
    h = re.sub(r'<a\b[^>]*id="tct-live-weather"[^>]*>[\s\S]*?</a>', '', h, count=1)
    h = re.sub(r'<script data-tct-live-masthead>[\s\S]*?</script>', '', h, count=1)
    # Add the podcast to both existing menu groups; preserve other links,
    # native disclosure triangle, data-cat attributes and hamburger logic.
    if not re.search(r'href="/podcast/"[^>]*class="mobile-nav-link', h):
        h = re.sub(r'(<a href="/archive\.html" class="mobile-nav-link[^"]*"[^>]*>Archive</a>)', r'<a href="/podcast/" class="mobile-nav-link">Podcast</a>\n          \1', h, count=1)
    if not re.search(r'href="/podcast/"[^>]*class="nav-section-link', h):
        h = re.sub(r'(<a href="/archive\.html" class="nav-section-link[^"]*"[^>]*>Archive</a>)', r'<a href="/podcast/" class="nav-section-link">Podcast</a>\n              \1', h, count=1)
    # Search remains accessible from the mobile drawer, not a second header button.
    if not re.search(r'href="/search\.html"[^>]*class="mobile-nav-link', h):
        h = re.sub(r'(<a href="/archive\.html" class="mobile-nav-link[^"]*"[^>]*>Archive</a>)', r'<a href="/search.html" class="mobile-nav-link">Search</a>\n          \1', h, count=1)
    primary = re.search(r'<nav class="category-nav category-nav--primary"[^>]*>[\s\S]*?</nav>', h)
    if primary:
        nav = primary.group()
        if not re.search(r'<a href="/advertise\.html" class="cat-btn', nav):
            nav = re.sub(r'(<details class="nav-sections">)', r'<a href="/advertise.html" class="cat-btn">Advertise</a>\n        \1', nav, count=1)
        nav = re.sub(r'<a href="/advertise\.html" class="nav-section-link[^"]*"[^>]*>Advertise</a>', '', nav)
        h = h[:primary.start()] + nav + h[primary.end():]
    return h

def transform(html, relative):
    if MARK in html:
        # Refresh cache keys even for previously transformed HTML.
        h = re.sub(r'/tct-v8\.css\?v=\d+', '/tct-v8.css?v=6',
                      re.sub(r'/tct-v8\.js\?v=\d+', '/tct-v8.js?v=3', html))
        return _article_deck(h) if relative.startswith('articles/') else h
    if not HEADER.search(html):
        return html
    h = HEADER.sub(header_update, html, count=1)
    h = FOOTER.sub(lambda m: MISSING_LINK.sub('', m.group()), h)
    h = re.sub(r'<html(?=\s|>)', '<html ' + MARK, h, count=1, flags=re.I)
    h = re.sub(r'</head>', CSS + '\n</head>', h, count=1, flags=re.I)
    if relative.startswith('articles/'):
        h = ARTICLE_HEADER.sub(lambda m: '<div class="tct-v8-article-category">' + m[1] + '</div>\n' + m[4] + '\n<div class="article-meta tct-v8-byline-row">' + m[2] + '</div>\n' + m[3], h, count=1)
        h = BYLINE.sub(lambda m: m[1] + PHOTO + '<span>' + m[2] + '</span>', h, count=1)
        h = _article_deck(h)
    if relative == 'newsroom.html':
        h = h.replace('<h2>Andrew Dobrow</h2>', '<img class="tct-v8-newsroom-photo" src="/images/andrew-dobrow.png" alt="Andrew Dobrow" width="144" height="144" loading="lazy"><h2>Andrew Dobrow</h2>', 1)
    if relative == 'author/andrew-dobrow.html':
        h = h.replace('<h1 class="author-name">Andrew Dobrow</h1>', '<img class="tct-v8-newsroom-photo" src="/images/andrew-dobrow.png" alt="Andrew Dobrow" width="144" height="144"><h1 class="author-name">Andrew Dobrow</h1>', 1)
    if relative == 'index.html':
        h = h.replace('class="grid-card tct-membership-card tct-donation-card"', 'class="grid-card support-grid-card tct-membership-card tct-donation-card"')
        h = re.sub(r'</body>', JS + '\n</body>', h, count=1, flags=re.I)
    return h

RETIRED = '''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="robots" content="noindex,follow"><meta http-equiv="refresh" content="0;url=/archive.html"><title>Treasure Coast Today — News Archive</title></head><body><p>The missing-person directory is no longer maintained. <a href="/archive.html">Browse Treasure Coast Today news coverage.</a></p></body></html>'''
def retire_directory(root):
    # The former directory and its record pages are not news articles.
    # Do not leave stale FDLE record cards presented as current listings.
    pages = [root / 'missing-persons.html', *(root / 'missing-persons').rglob('*.html')]
    for page in pages:
        if page.is_file():
            page.write_text(RETIRED, encoding='utf-8')
    sitemap = root / 'sitemap.xml'
    if sitemap.is_file():
        before = sitemap.read_text(encoding='utf-8')
        after = re.sub(r'<url>(?:(?!</url>)[\s\S])*?<loc>https://treasurecoast\.today/missing-persons(?:\.html|/[^<]*)</loc>[\s\S]*?</url>\s*', '', before)
        if after != before:
            sitemap.write_text(after, encoding='utf-8')

def run(root=ROOT):
    assert (root / 'images/andrew-dobrow.png').is_file(), 'Author portrait missing'
    for name in ('tct-v8.css', 'tct-v8.js'):
        assert (root / name).is_file(), name
    updated = 0
    for path in root.rglob('*.html'):
        relative = path.relative_to(root).as_posix()
        if any(x.startswith('.') or x in ('node_modules','venv','__pycache__') for x in path.relative_to(root).parts):
            continue
        before = path.read_text(encoding='utf-8')
        after = transform(before, relative)
        if after != before:
            # Guard publisher scripts and canonical metadata against accidental edits.
            for marker in ('G-GLJY7M6F3G', 'data-tct-mediavine-src=', 'rel="canonical"',
                           'data-tct-recirculation-link="inline"',
                           'data-tct-recirculation-link="read_next"',
                           'data-tct-recirculation-link="sidebar"',
                           'data-tct-recirculation="inline"', 'class="mv-leader"'):
                assert before.count(marker) == after.count(marker), (relative, marker)
            # Preserve every Kit form/modal and the shared analytics listener,
            # not just the two known homepage forms.
            for pattern in (r'data-uid="[^"]+"', r'<script[^>]+src="/main\.js[^"]*"',
                            r'data-tct-mediavine-src="[^"]+"'):
                assert sorted(re.findall(pattern, before)) == sorted(re.findall(pattern, after)), (relative, pattern)
            if relative.startswith('articles/') and '<div class="article-body">' in before:
                assert before.split('<div class="article-body">',1)[1].split('</footer>',1)[0].split('<footer',1)[0] == after.split('<div class="article-body">',1)[1].split('</footer>',1)[0].split('<footer',1)[0], ('Article body changed',relative)
            assert transform(after, relative) == after, ('Non-idempotent',relative)
            path.write_text(after, encoding='utf-8')
            updated += 1
    for name in ('index.html','events.html','advertise.html','podcast/index.html','archive.html','newsroom.html','author/andrew-dobrow.html'):
        h = (root / name).read_text(encoding='utf-8')
        assert MARK in h and CSS in h and ADVERTISE in h, ('Missing V8 presentation',name)
    retire_directory(root)
    print(f'V8 presentation applied to {updated} pages; canonical, Kit, and Mediavine markers unchanged.')

if __name__ == '__main__':
    run()
, sentence, re.I) and end < len(text):
            continue
        if len(sentence.split()) >= 6 and len(sentence) <= 280:
            return sentence
        return ''
    return ''

def _article_deck(h):
    h = ARTICLE_DECK.sub('', h)
    if 'class="article-guest-deck"' in h:
        return h
    headline = ARTICLE_HEADLINE.search(h)
    if not headline:
        return h
    candidates = []
    meta = DESCRIPTION.search(h)
    if meta:
        candidates.append(meta[1])
    for match in NEWS_SCHEMA.finditer(h):
        try:
            schema = json.loads(match[1])
        except (ValueError, TypeError):
            continue
        if isinstance(schema, dict) and schema.get('@type') == 'NewsArticle':
            candidates.append(schema.get('description', ''))
    body = FIRST_BODY.search(h)
    if body:
        candidates.append(body[1])
    for candidate in candidates:
        deck = _first_complete_sentence(candidate)
        if deck and deck.rstrip('.!?').casefold() != _plain(headline[0]).rstrip('.!?').casefold():
            return h[:headline.end()] + '\n<p class="tct-v8-article-deck">' + html_lib.escape(deck) + '</p>' + h[headline.end():]
    return h

def header_update(match):
    h = MISSING_LINK.sub('', match.group())
    h = APP_PROMO.sub(ADVERTISE, h, count=1)
    if ADVERTISE not in h:
        h = h.replace('<div class="masthead-promo-slot">', '<div class="masthead-promo-slot">' + ADVERTISE, 1)
    h = re.sub(r'<time\b[^>]*id="tct-live-time"[^>]*>[\s\S]*?</time>', '', h, count=1)
    h = re.sub(r'<a\b[^>]*id="tct-live-weather"[^>]*>[\s\S]*?</a>', '', h, count=1)
    h = re.sub(r'<script data-tct-live-masthead>[\s\S]*?</script>', '', h, count=1)
    # Add the podcast to both existing menu groups; preserve other links,
    # native disclosure triangle, data-cat attributes and hamburger logic.
    if not re.search(r'href="/podcast/"[^>]*class="mobile-nav-link', h):
        h = re.sub(r'(<a href="/archive\.html" class="mobile-nav-link[^"]*"[^>]*>Archive</a>)', r'<a href="/podcast/" class="mobile-nav-link">Podcast</a>\n          \1', h, count=1)
    if not re.search(r'href="/podcast/"[^>]*class="nav-section-link', h):
        h = re.sub(r'(<a href="/archive\.html" class="nav-section-link[^"]*"[^>]*>Archive</a>)', r'<a href="/podcast/" class="nav-section-link">Podcast</a>\n              \1', h, count=1)
    # Search remains accessible from the mobile drawer, not a second header button.
    if not re.search(r'href="/search\.html"[^>]*class="mobile-nav-link', h):
        h = re.sub(r'(<a href="/archive\.html" class="mobile-nav-link[^"]*"[^>]*>Archive</a>)', r'<a href="/search.html" class="mobile-nav-link">Search</a>\n          \1', h, count=1)
    primary = re.search(r'<nav class="category-nav category-nav--primary"[^>]*>[\s\S]*?</nav>', h)
    if primary:
        nav = primary.group()
        if not re.search(r'<a href="/advertise\.html" class="cat-btn', nav):
            nav = re.sub(r'(<details class="nav-sections">)', r'<a href="/advertise.html" class="cat-btn">Advertise</a>\n        \1', nav, count=1)
        nav = re.sub(r'<a href="/advertise\.html" class="nav-section-link[^"]*"[^>]*>Advertise</a>', '', nav)
        h = h[:primary.start()] + nav + h[primary.end():]
    return h

def transform(html, relative):
    if MARK in html:
        # Refresh cache keys even for previously transformed HTML.
        return re.sub(r'/tct-v8\.css\?v=\d+', '/tct-v8.css?v=6',
                      re.sub(r'/tct-v8\.js\?v=\d+', '/tct-v8.js?v=3', html))
    if not HEADER.search(html):
        return html
    h = HEADER.sub(header_update, html, count=1)
    h = FOOTER.sub(lambda m: MISSING_LINK.sub('', m.group()), h)
    h = re.sub(r'<html(?=\s|>)', '<html ' + MARK, h, count=1, flags=re.I)
    h = re.sub(r'</head>', CSS + '\n</head>', h, count=1, flags=re.I)
    if relative.startswith('articles/'):
        h = ARTICLE_HEADER.sub(lambda m: '<div class="tct-v8-article-category">' + m[1] + '</div>\n' + m[4] + '\n<div class="article-meta tct-v8-byline-row">' + m[2] + '</div>\n' + m[3], h, count=1)
        h = BYLINE.sub(lambda m: m[1] + PHOTO + '<span>' + m[2] + '</span>', h, count=1)
    if relative == 'newsroom.html':
        h = h.replace('<h2>Andrew Dobrow</h2>', '<img class="tct-v8-newsroom-photo" src="/images/andrew-dobrow.png" alt="Andrew Dobrow" width="144" height="144" loading="lazy"><h2>Andrew Dobrow</h2>', 1)
    if relative == 'author/andrew-dobrow.html':
        h = h.replace('<h1 class="author-name">Andrew Dobrow</h1>', '<img class="tct-v8-newsroom-photo" src="/images/andrew-dobrow.png" alt="Andrew Dobrow" width="144" height="144"><h1 class="author-name">Andrew Dobrow</h1>', 1)
    if relative == 'index.html':
        h = h.replace('class="grid-card tct-membership-card tct-donation-card"', 'class="grid-card support-grid-card tct-membership-card tct-donation-card"')
        h = re.sub(r'</body>', JS + '\n</body>', h, count=1, flags=re.I)
    return h

RETIRED = '''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="robots" content="noindex,follow"><meta http-equiv="refresh" content="0;url=/archive.html"><title>Treasure Coast Today — News Archive</title></head><body><p>The missing-person directory is no longer maintained. <a href="/archive.html">Browse Treasure Coast Today news coverage.</a></p></body></html>'''
def retire_directory(root):
    # The former directory and its record pages are not news articles.
    # Do not leave stale FDLE record cards presented as current listings.
    pages = [root / 'missing-persons.html', *(root / 'missing-persons').rglob('*.html')]
    for page in pages:
        if page.is_file():
            page.write_text(RETIRED, encoding='utf-8')
    sitemap = root / 'sitemap.xml'
    if sitemap.is_file():
        before = sitemap.read_text(encoding='utf-8')
        after = re.sub(r'<url>(?:(?!</url>)[\s\S])*?<loc>https://treasurecoast\.today/missing-persons(?:\.html|/[^<]*)</loc>[\s\S]*?</url>\s*', '', before)
        if after != before:
            sitemap.write_text(after, encoding='utf-8')

def run(root=ROOT):
    assert (root / 'images/andrew-dobrow.png').is_file(), 'Author portrait missing'
    for name in ('tct-v8.css', 'tct-v8.js'):
        assert (root / name).is_file(), name
    updated = 0
    for path in root.rglob('*.html'):
        relative = path.relative_to(root).as_posix()
        if any(x.startswith('.') or x in ('node_modules','venv','__pycache__') for x in path.relative_to(root).parts):
            continue
        before = path.read_text(encoding='utf-8')
        after = transform(before, relative)
        if after != before:
            # Guard publisher scripts and canonical metadata against accidental edits.
            for marker in ('G-GLJY7M6F3G', 'data-tct-mediavine-src=', 'rel="canonical"',
                           'data-tct-recirculation-link="inline"',
                           'data-tct-recirculation-link="read_next"',
                           'data-tct-recirculation-link="sidebar"',
                           'data-tct-recirculation="inline"', 'class="mv-leader"'):
                assert before.count(marker) == after.count(marker), (relative, marker)
            # Preserve every Kit form/modal and the shared analytics listener,
            # not just the two known homepage forms.
            for pattern in (r'data-uid="[^"]+"', r'<script[^>]+src="/main\.js[^"]*"',
                            r'data-tct-mediavine-src="[^"]+"'):
                assert sorted(re.findall(pattern, before)) == sorted(re.findall(pattern, after)), (relative, pattern)
            if relative.startswith('articles/') and '<div class="article-body">' in before:
                assert before.split('<div class="article-body">',1)[1].split('</footer>',1)[0].split('<footer',1)[0] == after.split('<div class="article-body">',1)[1].split('</footer>',1)[0].split('<footer',1)[0], ('Article body changed',relative)
            assert transform(after, relative) == after, ('Non-idempotent',relative)
            path.write_text(after, encoding='utf-8')
            updated += 1
    for name in ('index.html','events.html','advertise.html','podcast/index.html','archive.html','newsroom.html','author/andrew-dobrow.html'):
        h = (root / name).read_text(encoding='utf-8')
        assert MARK in h and CSS in h and ADVERTISE in h, ('Missing V8 presentation',name)
    retire_directory(root)
    print(f'V8 presentation applied to {updated} pages; canonical, Kit, and Mediavine markers unchanged.')

if __name__ == '__main__':
    run()
