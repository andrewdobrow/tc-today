"""Apply the published free-news article presentation to a new canonical story.

The legacy engine's raw article renderer is not the deployed article template.
Use the frozen, reviewed site's shared modules and the production design and
recommendation helpers. Never borrow another story's headline, body, media,
sharing URLs, metadata, or recommendation cards.
"""
from __future__ import annotations
import json
import re
from email.utils import parsedate_to_datetime
from pathlib import Path
from content_contract import ArticlePage, SITE

CONTRACT = "free-news-article-v1"
BANNER = re.compile(r'<(?P<tag>a|section)\b(?=[^>]*\bclass=["\'][^"\']*\barticle-banner-slot\b)[^>]*>.*?</(?P=tag)>', re.I | re.S)
NEWSLETTER = re.compile(r'<aside\b(?=[^>]*\bclass=["\'][^"\']*\bnewsletter-inline-slot--article\b)[^>]*>.*?</aside>', re.I | re.S)
SUPPORT = re.compile(r'<!-- TCT_ARTICLE_READER_SUPPORT_START -->.*?<!-- TCT_ARTICLE_READER_SUPPORT_END -->', re.S)
FOOTER = re.compile(r'<footer\b[^>]*>.*?</footer>', re.I | re.S)
RAIL = re.compile(r'<aside\s+class=["\']article-side-rail["\']>.*?</aside>', re.I | re.S)
AD = re.compile(r'<script\b(?=[^>]*(?:data-tct-mediavine-member-gate|\bsrc=["\'](?:https?:)?//scripts\.mediavine\.com/))[^>]*>\s*</script>', re.I | re.S)
MODAL = re.compile(r'<script\b(?=[^>]*\bdata-uid=["\'](?:be625cadfe|bdf645fbde)["\'])[^>]*>\s*</script>', re.I | re.S)
LEGACY = re.compile(r'\b(?:membership-subscribe-price|footer-membership-ask|newsletter-inline-slot--paywall|data-tct-paywall-newsletter)\b|<img\b[^>]*\bsrc=["\'][^"\']*/support-banner\.png', re.I)


class PresentationError(ValueError): pass


def require(value, message):
    if not value: raise PresentationError(message)


def exact(pattern, page, name):
    matches = list(pattern.finditer(page))
    require(len(matches) == 1, "Expected exactly one current " + name)
    return matches[0].group()


def replace(pattern, page, value, name):
    exact(pattern, page, name)
    return pattern.sub(lambda _: value, page, count=1)


def outside_body(page):
    evidence = ArticlePage(page).evidence()
    body = evidence["body_html"]
    require(evidence["body_count"] == 1 and not evidence["unclosed_body"] and bool(body), "Article presentation requires a complete body")
    slot = '<div class="article-body">' + body + '</div>'
    require(page.count(slot) == 1, "Article body is not an exact isolated slot")
    return page.replace(slot, '<div class="article-body"></div>', 1)


def shared_reference(root, archive):
    """Select recent canonical free-news chrome, never a redirect or older template."""
    for row in sorted(archive, key=lambda r: (str(r.get("date") or ""), str(r.get("slug") or "")), reverse=True)[:120]:
        if row.get("sponsored") or row.get("is_sponsored"): continue
        slug = row.get("canonical_slug") or row.get("slug")
        if not isinstance(slug, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,160}", slug): continue
        path = root / "articles" / (slug + ".html")
        if not path.is_file(): continue
        page = path.read_text(encoding="utf-8")
        try:
            chrome = outside_body(page)
            if ArticlePage(page).evidence()["canonical_links"] != [SITE + "/articles/" + slug + ".html"]: continue
            if BANNER.search(chrome) or LEGACY.search(chrome): continue
            footer = exact(FOOTER, chrome, "footer")
            support = exact(SUPPORT, chrome, "reader support appeal")
            newsletter = exact(NEWSLETTER, chrome, "article newsletter")
            if "footer-donation-ask" not in footer or "donate.stripe.com/" not in support or 'data-uid="30e15672d3"' not in newsletter: continue
            ad = exact(AD, chrome, "ad loader")
            if "data-tct-mediavine-member-gate" not in ad: continue
            modal = exact(MODAL, chrome, "newsletter modal")
            return footer, support, newsletter, ad, modal
        except PresentationError:
            continue
    raise PresentationError("No recent canonical free-news article supplies the current presentation. Refresh the source before publishing.")


def render(root, page, row, archive, body, *, audience, design, reference=None):
    """Normalize shared modules and add story-specific discovery without modifying copy."""
    root = Path(root)
    relative = "articles/" + row["slug"] + ".html"
    footer, support, newsletter, ad, modal = reference or shared_reference(root, archive)
    # Isolate the approved copy before changing any template modules. Reinsert
    # precisely the approved bytes after transformations (including URLs).
    slot = '<div class="article-body">' + body + '</div>'
    require(page.count(slot) == 1, "The approved article body is not isolated")
    sentinel = '<div class="article-body"><p data-tct-private-body-placeholder>PLACEHOLDER</p></div>'
    require(sentinel not in page, "Unexpected article placeholder")
    page = page.replace(slot, sentinel, 1)
    page = BANNER.sub("", page)
    page = replace(FOOTER, page, footer, "footer")
    page = SUPPORT.sub("", page)
    page = replace(NEWSLETTER, page, newsletter, "article newsletter")
    page = AD.sub("", page)
    # The existing design uses the reviewed gate marker to place the headline
    # ad slot. Private Worker response transforms disable its execution.
    if not row.get("sponsored"):
        page = page.replace("</head>", ad + "\n</head>", 1)
    page = MODAL.sub("", page)
    page = page.replace("</body>", modal + "\n</body>", 1)
    # Build only the new story's recommendations with the production selector.
    # All links must exist in the approved frozen archive; never copy a reference
    # article's sidebar. No changes to article body/context links in this pass.
    targets = audience.discovery.public_targets(root, archive)
    candidates = [dict(x) for x in targets.values()]
    item = dict(row)
    audience._prepare_recirculation_features([item, *candidates])
    now = parsedate_to_datetime(row["first_published"])
    title, related = audience._related_entries(item, candidates, now=now)
    genuine = [r for r in related if audience._strong_related_match(item, r)]
    fallback = [r for r in related if not audience._strong_related_match(item, r)]
    sidebar = (audience._render_related_section(title, genuine) + audience._render_related_section("More Local News", fallback)
               if genuine and fallback else audience._render_related_section(title, related))
    sidebar = '<aside class="article-side-rail">' + sidebar + audience._preferred_source_module(True) + audience._community_partner_module() + '</aside>'
    page = replace(RAIL, page, sidebar, "article sidebar")
    page = audience._ensure_preferred_script(page)
    # The support appeal belongs after Read Next, immediately before the
    # newsletter (never the retired top banner).
    recirc = audience._render_article_recirculation(related)
    page = page.replace(sentinel, sentinel + "\n" + recirc, 1)
    # The canonical source's article newsletter module is exactly one slot.
    page = page.replace(newsletter, support + "\n" + newsletter, 1)
    prior_root = audience.ROOT
    try:
        audience.ROOT = root
        breadcrumb, schema = audience._breadcrumb_for(row)
    finally:
        audience.ROOT = prior_root
    meta = '<div class="article-meta">'
    require(page.count(meta) == 1, "Article metadata slot is ambiguous")
    page = page.replace(meta, breadcrumb + "\n" + meta, 1)
    schema_tag = audience.BREADCRUMB_JSONLD_START + '<script type="application/ld+json" data-tct-breadcrumb-jsonld>' + json.dumps(schema, ensure_ascii=True).replace("<", "\\u003c") + '</script>' + audience.BREADCRUMB_JSONLD_END
    page = page.replace("</head>", schema_tag + "\n</head>", 1)
    home = (root / "index.html").read_text(encoding="utf-8")
    home = design.transform(home, "index.html")
    page = design.normalize_shared_masthead(design.transform(page, relative), relative, home)
    if (root / "buying-guides/index.html").is_file():
        page = design.add_buying_guide_navigation(page)
    page = design.enable_large_article_previews(page, relative)
    page = design.refresh_article_main_script(page, relative)
    page = page.replace(sentinel, slot, 1)
    if row.get("sponsored"):
        from stage_publish import sponsored_stage_transform
        page = sponsored_stage_transform(page, row["slug"])
    check(page, row, body, support, newsletter, design)
    return page


def check(page, row, body, support, newsletter, design):
    chrome = outside_body(page)
    require(not BANNER.search(chrome) and not LEGACY.search(chrome), "Retired subscription or top article banner survives")
    require(exact(SUPPORT, chrome, "reader support appeal") == support, "Reader support differs from current published article")
    require(exact(NEWSLETTER, chrome, "article newsletter") == newsletter, "Newsletter differs from current published article")
    require(chrome.index('<div class="article-body"></div>') < chrome.index("TCT_ARTICLE_READER_SUPPORT_START") < chrome.index(newsletter), "Reader support is in the wrong position")
    if "TCT_ARTICLE_RECIRCULATION_END" in chrome:
        require(chrome.index("TCT_ARTICLE_RECIRCULATION_END") < chrome.index("TCT_ARTICLE_READER_SUPPORT_START"), "Reader support must follow Read Next")
    require("footer-donation-ask" in exact(FOOTER, chrome, "footer"), "Retired footer presentation")
    require(design.MARK in page and design.HEADER.search(page) and 'data-tct-headline-fit' in page, "Current article design is missing")
    require("TCT_BREADCRUMB_START" in chrome and "preferred-source-card" in chrome, "Current article discovery presentation is missing")
    require(ArticlePage(page).evidence()["body_html"] == body, "Presentation changed the approved copy")
