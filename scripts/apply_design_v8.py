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

import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts.news_submission import ensure_submission_footer
MARK = 'data-tct-design="v8"'
PHOTO = '<img class="tct-v8-author-photo" src="/images/andrew-dobrow.png" alt="" width="40" height="40" decoding="async">'
CSS = '<link rel="stylesheet" href="/tct-v8.css?v=28" data-tct-v8-style>'
JS = '<script src="/tct-v8.js?v=8" data-tct-v8-script></script>'
HEADLINE_JS = '<script defer src="/tct-article-headline.js?v=2" data-tct-headline-fit></script>'
ADVERTISE = '<a class="tct-v8-advertise" href="/advertise.html">ADVERTISE</a>'
HEADER = re.compile(r'<header\b[^>]*class="[^"]*\bsite-masthead\b[^"]*"[^>]*>[\s\S]*?</header>', re.I)
FOOTER = re.compile(r'<footer\b[^>]*>[\s\S]*?</footer>', re.I)
MISSING_LINK = re.compile(r'<a\b[^>]*href="/missing-persons\.html"[^>]*>\s*Missing Persons\s*</a>', re.I)
APP_PROMO = re.compile(r'<a\b[^>]*class="(?:masthead-app-store|masthead-newsletter)"[^>]*>[\s\S]*?</a>', re.I)
BYLINE = re.compile(r'(<span class="article-byline">)(By\s+<a href="/author/andrew-dobrow\.html" rel="author">Andrew Dobrow</a>)')
ARTICLE_HEADER = re.compile(r'<div class="article-meta">\s*(<span class="article-category"[^>]*>[\s\S]*?</span>)\s*(<span class="article-byline">[\s\S]*?</span>)\s*</div>\s*(<div class="article-times">[\s\S]*?</div>)\s*(<h1 class="article-headline"[^>]*>[\s\S]*?</h1>)', re.I)

ARTICLE_HEADLINE = re.compile(r'<h1 class="article-headline"[^>]*>[\s\S]*?</h1>', re.I)
ARTICLE_DECK = re.compile(r'\n<p class="tct-v8-article-deck">[\s\S]*?</p>', re.I)
def _plain(value):
    return ' '.join(html_lib.unescape(re.sub(r'<[^>]+>', '', str(value or ''))).split())

def _remove_article_deck(h):
    # Regular article decks are disabled. Leave authored guest subheads,
    # SEO metadata and the original reporting untouched.
    h = ARTICLE_DECK.sub('', h)
    return re.sub(r'<meta\s+name="tct:article-deck"\s+content="[^"]*"\s*/?>', '', h, flags=re.I)


HEADLINE_AD = '<div class="mv-headline-ad">\n  <div class="mv_slot_target_desktop" data-slot="SidebarAtf" data-hint-slot-sizes="d300x250"></div>\n</div>'

HEADING_GRID = re.compile(
    r'(<h1 class="article-headline"[^>]*>[\s\S]*?</h1>[\s\S]*?)'
    r'(<div class="article-editorial-grid">)(?=\s*<div class="article-main-column">)', re.I)
RAIL = '<aside class="article-side-rail">'

def _add_headline_ad(h):
    # Keep the text header and main story in their own grid track;
    # the ad and Related Coverage share the independent sidebar.
    if 'data-tct-mediavine-src=' not in h or RAIL not in h:
        return h
    if 'class="tct-v8-article-heading"' in h:
        return h
    # Migrate the previous float-based placement if already applied.
    if HEADLINE_AD in h:
        h = h.replace(HEADLINE_AD + '\n', '', 1)
    if 'data-slot="SidebarAtf"' in h:
        return h
    match = HEADING_GRID.search(h)
    if not match:
        return h
    h = h[:match.start()] + match[2] + '\n<div class="tct-v8-article-heading">' + match[1] + '</div>\n' + h[match.end():]
    return h.replace(RAIL, RAIL + HEADLINE_AD, 1)

# Keep the author and original publication/update timestamps together.
# Match only the standard named-author header, leaving guest layouts intact.
COMPACT_BYLINE = re.compile(
    r'<div class="article-meta tct-v8-byline-row">\s*'
    r'<span class="article-byline">\s*(' + re.escape(PHOTO) + r')'
    r'<span>(By\s+<a href="/author/andrew-dobrow\.html" rel="author">Andrew Dobrow</a>)</span>\s*</span>\s*</div>\s*'
    r'(<div class="article-times">[\s\S]*?</div>)', re.I)

def _compact_article_byline(h):
    return COMPACT_BYLINE.sub(
        lambda m: '<div class="article-meta tct-v8-byline-row tct-v8-compact-byline">'
        + m[1] + '<span class="article-byline">' + m[2] + '</span>' + m[3] + '</div>',
        h, count=1)

def _fit_article_headline(h):
    """Set a typography tier from the complete headline, not the story body."""
    def fit(match):
        title = _plain(match[0])
        n = len(title)
        tier = 'short' if n <= 55 else 'medium' if n <= 75 else 'long' if n <= 110 else 'extended'
        original = re.sub(r'\s+data-v8-headline-size="[^"]*"', '', match[0], count=1)
        return original.replace('<h1 class="article-headline"', '<h1 class="article-headline" data-v8-headline-size="' + tier + '"', 1)
    return ARTICLE_HEADLINE.sub(fit, h, count=1)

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

def _add_headline_fit_script(h):
    # Load only for actual article headings, not redirect or archive pages.
    if not ARTICLE_HEADLINE.search(h):
        return h
    if 'data-tct-headline-fit' in h:
        return re.sub(r'/tct-article-headline\.js\?v=\d+', '/tct-article-headline.js?v=2', h)
    return re.sub(r'</head>', HEADLINE_JS + '\n</head>', h, count=1, flags=re.I)

def transform(html, relative):
    if MARK in html:
        # Refresh cache keys even for previously transformed HTML.
        h = re.sub(r'/tct-v8\.css\?v=\d+', '/tct-v8.css?v=28',
                      re.sub(r'/tct-v8\.js\?v=\d+', '/tct-v8.js?v=8', html))
        return _add_headline_fit_script(_add_headline_ad(_compact_article_byline(_fit_article_headline(_remove_article_deck(h))))) if relative.startswith('articles/') else h
    if not HEADER.search(html):
        return html
    h = HEADER.sub(header_update, html, count=1)
    h = FOOTER.sub(lambda m: MISSING_LINK.sub('', m.group()), h)
    h = re.sub(r'<html(?=\s|>)', '<html ' + MARK, h, count=1, flags=re.I)
    h = re.sub(r'</head>', CSS + '\n</head>', h, count=1, flags=re.I)
    if relative.startswith('articles/'):
        h = ARTICLE_HEADER.sub(lambda m: '<div class="tct-v8-article-category">' + m[1] + '</div>\n' + m[4] + '\n<div class="article-meta tct-v8-byline-row">' + m[2] + '</div>\n' + m[3], h, count=1)
        h = BYLINE.sub(lambda m: m[1] + PHOTO + '<span>' + m[2] + '</span>', h, count=1)
        h = _add_headline_fit_script(_add_headline_ad(_compact_article_byline(_fit_article_headline(_remove_article_deck(h)))))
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


# Sponsored features are paid placements, not inventory for other advertisers.
# This final deployment policy runs AFTER the normal ad-slot/layout adapter,
# including on older articles; no network request to Mediavine is made.
SPONSORED_BYLINE = re.compile(
    r'<span\b[^>]*\bclass=["\'][^"\']*\barticle-sponsored-byline\b[^"\']*["\'][^>]*>', re.I
)
SPONSORED_AD_LOADER = re.compile(
    r'<script\b(?=[^>]*(?:\bdata-tct-mediavine-member-gate\b|'
    r'\bdata-tct-mediavine-src\s*=|'
    r'\bsrc\s*=\s*["\'](?:https?:)?//scripts\.mediavine\.com/|'
    r'\bsrc\s*=\s*["\']/member-ad-gate\.js(?:[?"\'])))[^>]*>[\s\S]*?</script>',
    re.I
)
SPONSORED_AD_FREE_STYLE = (
    '<style data-tct-sponsored-ad-free>'
    '.mv-headline-ad,.mv-leader,.mv_slot_target_desktop,.mv_slot_target_mobile,'
    '.article-ad-banner,.article-banner-slot,.article-house-banner,.mv-grid-ad'
    '{display:none!important;min-height:0!important;margin:0!important}'
    '</style>'
)

def sponsored_article_slugs(root):
    rows = json.loads((root / 'archive.json').read_text(encoding='utf-8'))
    return {row['slug'] for row in rows if isinstance(row, dict)
            and row.get('slug') and (row.get('sponsored') is True or row.get('is_sponsored') is True)}

def enforce_sponsored_ad_free(h, relative, sponsored_slugs=()):
    # Match only actual article pages, not homepage cards, archive, ordinary
    # reporting about sponsors, or the shared CSS class definitions.
    if not relative.startswith('articles/') or not ARTICLE_HEADLINE.search(h):
        return h
    if Path(relative).stem not in sponsored_slugs and not SPONSORED_BYLINE.search(h):
        return h
    h = SPONSORED_AD_LOADER.sub('', h)
    if 'data-tct-sponsored-ad-free' not in h:
        h = re.sub(r'</head>', SPONSORED_AD_FREE_STYLE + '\n</head>', h, count=1, flags=re.I)
    assert 'data-tct-sponsored-ad-free' in h, relative
    assert not SPONSORED_AD_LOADER.search(h), relative
    assert 'data-tct-mediavine-src=' not in h and 'scripts.mediavine.com/tags/' not in h, relative
    return h

def refresh_article_main_script(html, relative):
    """Refresh only the version query of existing local main.js script tags."""
    if not relative.startswith('articles/'):
        return html
    return re.sub(r'(<script\b[^>]*\bsrc="/main\.js\?v=)[^"&]+(")', r'\g<1>1.13.9.131\2', html)



# The homepage defines the approved masthead and its required presentation
# assets. Apply the same contract to every real public masthead at deployment,
# including pages regenerated AFTER the free-news normalization pass.
SEARCH_OVERLAY = re.compile(
    r'<div\b(?=[^>]*\bid=["\']tct-site-search["\'])[^>]*>[\s\S]*?</section>\s*</div>',
    re.I,
)
LINK_TAG = re.compile(r'<link\b[^>]*>', re.I)
MAIN_SCRIPT = re.compile(r'<script\b[^>]*\bsrc=["\']/main\.js(?:\?[^"\']*)?["\'][^>]*>\s*</script>', re.I)
SHARED_STACK = ("membership.css", "donation-model.css", "tct-v8.css")


def _stylesheet(page, name):
    pattern = re.compile(r'\bhref=["\']/' + re.escape(name) + r'(?:\?[^"\']*)?["\']', re.I)
    return next((tag.group() for tag in LINK_TAG.finditer(page) if pattern.search(tag.group())), "")


def _active_nav(header):
    active = set()
    for tag in re.findall(r'<a\b[^>]*>', header, flags=re.I):
        if not (re.search(r'\bclass=["\'][^"\']*\bactive\b', tag) or 'aria-current="page"' in tag):
            continue
        href = re.search(r'\bhref=["\']([^"\']+)["\']', tag)
        if href:
            active.add(href.group(1))
    return active


def _canonical_header(source, active, relative):
    if relative == "index.html":
        return source
    # Non-homepage navigation uses ordinary hyperlinks, not the homepage's
    # client-side category filter. Preserve the page's active tab/ARIA state.
    source = re.sub(r'\s+data-cat=["\'][^"\']*["\']', '', source)
    source = re.sub(r'\s+aria-current=["\']page["\']', '', source)
    source = re.sub(r'(\bclass=["\'][^"\']*?)\s+active(?=["\'])', r'\1', source)
    def activate(match):
        tag = match.group()
        href = re.search(r'\bhref=["\']([^"\']+)["\']', tag)
        if not href or href.group(1) not in active:
            return tag
        if not re.search(r'\bclass=["\'][^"\']*\b(?:cat-btn|mobile-nav-link|nav-section-link)\b', tag):
            return tag
        tag = re.sub(r'(\bclass=["\'][^"\']*)(["\'])', r'\1 active\2', tag, count=1)
        return tag[:-1] + ' aria-current="page">'
    return re.sub(r'<a\b[^>]*>', activate, source, flags=re.I)


def normalize_shared_masthead(page, relative, homepage):
    """Normalize public chrome without modifying article copy or ad/Kit scripts."""
    current = HEADER.search(page)
    if not current:
        return page
    reference = HEADER.search(homepage)
    if not reference:
        raise RuntimeError("Approved homepage masthead missing")
    source = reference.group()
    header = _canonical_header(source, _active_nav(current.group()), relative)
    page = page[:current.start()] + header + page[current.end():]

    # Preserve page-specific CSS and the main stylesheet's existing position.
    # The masthead's override stack must have the same order as the homepage.
    head = re.search(r'<head\b[^>]*>[\s\S]*?</head>', page, re.I)
    if not head:
        raise RuntimeError("Public masthead without a document head: " + relative)
    old_head = head.group()
    new_head = old_head
    base = _stylesheet(homepage, "style.css")
    if not base:
        raise RuntimeError("Approved homepage style.css missing")
    existing_base = _stylesheet(new_head, "style.css")
    if existing_base:
        new_head = new_head.replace(existing_base, base, 1)
    else:
        new_head = re.sub(r'</head>', lambda m: base + '\n' + m.group(), new_head, count=1, flags=re.I)
    # The font link is identical to the homepage; don't add duplicates.
    font = next((m.group() for m in LINK_TAG.finditer(homepage) if 'fonts.googleapis.com/css2?' in m.group()), "")
    if font and 'fonts.googleapis.com/css2?' not in new_head:
        new_head = re.sub(r'</head>', lambda m: font + '\n' + m.group(), new_head, count=1, flags=re.I)
    stack = []
    for name in SHARED_STACK:
        tag = _stylesheet(homepage, name)
        if not tag:
            raise RuntimeError("Approved homepage stylesheet missing: " + name)
        stack.append(tag)
        pattern = re.compile(
            r'[ \t]*<link\b(?=[^>]*\bhref=["\']/' + re.escape(name)
            + r'(?:\?[^"\']*)?["\'])[^>]*>[ \t]*(?:\r?\n)?', re.I,
        )
        new_head = pattern.sub('', new_head)
    new_head = re.sub(r'</head>', lambda m: '\n'.join(stack) + '\n' + m.group(), new_head, count=1, flags=re.I)
    page = page[:head.start()] + new_head + page[head.end():]

    # Freshly rendered topic/city pages copied the button but not its dialog.
    # Use the same homepage dialog exactly once and retain existing main.js.
    overlay = SEARCH_OVERLAY.search(homepage)
    if overlay:
        existing = SEARCH_OVERLAY.search(page)
        if existing:
            page = page[:existing.start()] + overlay.group() + page[existing.end():]
        else:
            end = HEADER.search(page).end()
            page = page[:end] + '\n' + overlay.group() + page[end:]
    if not MAIN_SCRIPT.search(page):
        script = MAIN_SCRIPT.search(homepage)
        if not script:
            raise RuntimeError("Approved homepage main.js missing")
        page = re.sub(r'</body>', lambda m: script.group() + '\n' + m.group(), page, count=1, flags=re.I)
    return page


def enable_large_article_previews(h, relative):
    """Opt indexable editorial articles into large search/Discover previews."""
    if not relative.startswith('articles/') or not ARTICLE_HEADLINE.search(h):
        return h
    head = re.search(r'<head\b[^>]*>[\s\S]*?</head>', h, re.I)
    if not head:
        return h
    tags = re.findall(r'<meta\b[^>]*>', head.group(), re.I)
    robot_tags = [tag for tag in tags if re.search(r'\bname\s*=\s*["\'](?:robots|googlebot)["\']', tag, re.I)]
    # Respect explicit indexing/preview restrictions and never alter redirects.
    if any(re.search(r'\b(?:noindex|none)\b|max-image-preview\s*:', tag, re.I) for tag in robot_tags):
        return h
    if re.search(r'<meta\b[^>]*\bhttp-equiv\s*=\s*["\']refresh["\']', head.group(), re.I):
        return h
    return h[:head.end() - len('</head>')] + '<meta name="robots" content="max-image-preview:large">\n' + h[head.end() - len('</head>'):]


def add_buying_guide_navigation(page):
    """Link the guide hub from secondary menus and the footer, not primary tabs."""
    surfaces = (
        (r'<nav\b(?=[^>]*\bid=["\']tct-mobile-nav["\'])[^>]*>[\s\S]*?</nav>',
         '<a href="/archive.html" class="mobile-nav-link">Archive</a>',
         '<a href="/buying-guides/" class="mobile-nav-link">Buying Guides</a>'),
        (r'<nav\b(?=[^>]*\bclass=["\'][^"\']*\bcategory-nav\b)[^>]*>[\s\S]*?</nav>',
         '<a href="/archive.html" class="nav-section-link">Archive</a>',
         '<a href="/buying-guides/" class="nav-section-link">Buying Guides</a>'),
        (r'<footer\b[^>]*>[\s\S]*?</footer>',
         '<a href="/archive.html">Archive</a>',
         '<a href="/buying-guides/">Buying Guides</a>'),
    )
    for pattern, anchor, link in surfaces:
        def add(match):
            section = match.group()
            if re.search(r'\bhref=["\']/buying-guides/["\']', section, re.I):
                return section
            return section.replace(anchor, link + '\n          ' + anchor, 1)
        page = re.sub(pattern, add, page, count=1, flags=re.I)
    return page


def run(root=ROOT):
    assert (root / 'images/andrew-dobrow.png').is_file(), 'Author portrait missing'
    for name in ('tct-v8.css', 'tct-v8.js', 'tct-article-headline.js'):
        assert (root / name).is_file(), name
    updated = 0
    sponsored_slugs = sponsored_article_slugs(root)
    homepage = transform((root / 'index.html').read_text(encoding='utf-8'), 'index.html')
    buying_guides_live = (root / 'buying-guides' / 'index.html').is_file()
    if buying_guides_live:
        homepage = add_buying_guide_navigation(homepage)
    ad_free = 0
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
                assert before.split('<div class="article-body">',1)[1].split('</footer>',1)[0].split('<footer',1)[0].replace(HEADLINE_AD, '') == after.split('<div class="article-body">',1)[1].split('</footer>',1)[0].split('<footer',1)[0].replace(HEADLINE_AD, ''), ('Article body changed',relative)
            assert transform(after, relative) == after, ('Non-idempotent',relative)
        # Use one approved masthead and matching CSS on all publication paths.
        after = normalize_shared_masthead(after, relative, homepage)
        assert normalize_shared_masthead(after, relative, homepage) == after, ('Non-idempotent masthead', relative)
        if buying_guides_live:
            after = add_buying_guide_navigation(after)
            assert add_buying_guide_navigation(after) == after, ('Non-idempotent buying guide navigation', relative)
        after = ensure_submission_footer(after)
        assert ensure_submission_footer(after) == after, ('Non-idempotent submission footer', relative)
        # Keep normal presentation invariants intact, then apply the explicit
        # paid-content exception before uploading the Pages artifact.
        after = enable_large_article_previews(after, relative)
        assert enable_large_article_previews(after, relative) == after, ('Non-idempotent robots preview', relative)
        after = refresh_article_main_script(after, relative)
        assert refresh_article_main_script(after, relative) == after, ('Non-idempotent main.js version', relative)
        after = enforce_sponsored_ad_free(after, relative, sponsored_slugs)
        if 'data-tct-sponsored-ad-free' in after:
            ad_free += 1
            assert enforce_sponsored_ad_free(after, relative, sponsored_slugs) == after
        if after != before:
            path.write_text(after, encoding='utf-8')
            updated += 1
    for slug in sponsored_slugs:
        page = root / 'articles' / (slug + '.html')
        assert page.is_file(), ('Missing sponsored article', slug)
        assert 'data-tct-sponsored-ad-free' in page.read_text(encoding='utf-8'), slug
    print(f'Ad-free sponsored article pages: {ad_free}')
    for name in ('index.html','events.html','advertise.html','podcast/index.html','archive.html','newsroom.html','author/andrew-dobrow.html'):
        h = (root / name).read_text(encoding='utf-8')
        assert MARK in h and CSS in h and ADVERTISE in h, ('Missing V8 presentation',name)
    retire_directory(root)
    print(f'V8 presentation applied to {updated} pages; canonical and Kit markers preserved; Mediavine excluded only on sponsored articles.')

if __name__ == '__main__':
    run()
