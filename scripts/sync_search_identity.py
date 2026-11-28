#!/usr/bin/env python3
"""Preserve TCT search identity on rendered pages without changing editorial copy."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SITE = "https://treasurecoast.today/"
NAME = "Treasure Coast Today"
ORG_ID = SITE + "#organization"
WEB_ID = SITE + "#website"
OG_NAME = '<meta property="og:site_name" content="Treasure Coast Today">'
SCHEMA_RE = re.compile(r'(<script\b[^>]*\btype=["\']application/ld\+json["\'][^>]*>)(.*?)(</script\s*>)', re.I | re.S)


def publisher():
    return {
        "@type": "NewsMediaOrganization", "@id": ORG_ID,
        "name": NAME, "url": SITE,
        "logo": {"@type": "ImageObject", "url": SITE + "logo.png"},
    }


def site_schema_tags():
    website = {
        "@context": "https://schema.org", "@type": "WebSite", "@id": WEB_ID,
        "url": SITE, "name": NAME, "alternateName": "TCT",
        "publisher": {"@id": ORG_ID},
    }
    organization = {"@context": "https://schema.org", **publisher(), "legalName": "Treasure Coast Today LLC"}
    return "\n".join(
        '<script type="application/ld+json" data-tct-site-identity>'
        + json.dumps(obj, ensure_ascii=True, separators=(",", ":")) + "</script>"
        for obj in (website, organization)
    )


def _set_meta(head, property_name, value):
    pattern = re.compile(r'<meta\b[^>]*\bproperty=["\']' + re.escape(property_name) + r'["\'][^>]*>', re.I)
    tag = f'<meta property="{property_name}" content="{value}">'
    if pattern.search(head):
        return pattern.sub(tag, head, count=1)
    return head + "\n  " + tag + "\n"


def _article_schema(head):
    article_dates = {}

    def replace(match):
        try:
            data = json.loads(match.group(2))
        except (ValueError, TypeError):
            return match.group(0)
        objects = data if isinstance(data, list) else [data]
        changed = False
        for obj in objects:
            if not isinstance(obj, dict) or obj.get("@type") not in ("NewsArticle", "Article"):
                continue
            old = obj.get("publisher")
            if isinstance(old, dict) and old.get("name") not in (None, "", NAME):
                continue
            obj["publisher"] = {**(old or {}), **publisher()} if isinstance(old, dict) else publisher()
            for field, prop in (("datePublished", "article:published_time"), ("dateModified", "article:modified_time")):
                value = obj.get(field)
                if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})", value):
                    article_dates[prop] = value
            changed = True
        if not changed:
            return match.group(0)
        return match.group(1) + json.dumps(data, ensure_ascii=True, separators=(",", ":")).replace("</", "<\\/") + match.group(3)
    head = SCHEMA_RE.sub(replace, head)
    for prop, value in article_dates.items():
        head = _set_meta(head, prop, value)
    return head


def normalize(text, *, homepage=False, article=False):
    close = re.search(r'</head\s*>', text, re.I)
    if not close:
        return text
    head, tail = text[:close.start()], text[close.start():]
    if not re.search(r'<link\b[^>]*\brel=["\']canonical["\'][^>]*\bhref=["\']https://treasurecoast\.today(?:/[^"\']*)?["\']', head, re.I):
        return text
    head = _set_meta(head, "og:site_name", NAME)
    if homepage:
        head = re.sub(r'<link\b[^>]*\brel=["\']canonical["\'][^>]*>', '<link rel="canonical" href="' + SITE + '">', head, count=1, flags=re.I)
        head = _set_meta(head, "og:url", SITE)
        # Only remove our own prior blocks. Preserve any unrelated structured data.
        head = re.sub(r'[ \t]*<script\b[^>]*\bdata-tct-site-identity\b[^>]*>.*?</script>[ \t]*\n?', '', head, flags=re.I | re.S)
        head = head.rstrip() + "\n  " + site_schema_tags() + "\n"
    if article:
        head = _article_schema(head)
        # Google Discover allows larger previews when publishers opt in. Never
        # override an existing robots/googlebot rule or add one to redirect stubs.
        if not re.search(r'<meta\b[^>]*\bname=["\'](?:robots|googlebot)["\']', head, re.I):
            head = head.rstrip() + '\n  <meta name="robots" content="max-image-preview:large">\n'
    return head + tail


def validate_homepage(text):
    head = re.split(r'</head\s*>', text, maxsplit=1, flags=re.I)[0]
    nodes = []
    for match in SCHEMA_RE.finditer(head):
        try:
            data = json.loads(match.group(2))
        except ValueError:
            continue
        nodes.extend(data if isinstance(data, list) else [data])
    websites = [obj for obj in nodes if isinstance(obj, dict) and obj.get("@type") == "WebSite"]
    orgs = [obj for obj in nodes if isinstance(obj, dict) and obj.get("@id") == ORG_ID]
    assert len(websites) == 1 and websites[0]["name"] == NAME and websites[0]["url"] == SITE and websites[0]["alternateName"] == "TCT" and websites[0]["publisher"]["@id"] == ORG_ID, "Homepage WebSite schema missing or inconsistent"
    assert len(orgs) == 1 and orgs[0]["name"] == NAME and orgs[0]["@type"] == "NewsMediaOrganization", "Homepage publisher schema missing or inconsistent"
    assert OG_NAME in head, "Homepage Open Graph site name missing"
    assert '<link rel="canonical" href="' + SITE + '">' in head, "Homepage canonical mismatch"


def run(root=ROOT, *, check=False):
    paths = [root / "index.html", *sorted(root.glob("*.html")), *sorted((root / "articles").glob("*.html"))]
    count = 0
    for path in dict.fromkeys(paths):
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        homepage = path == root / "index.html"
        article = path.parent == root / "articles" and "article-headline" in text
        updated = normalize(text, homepage=homepage, article=article)
        if updated != text:
            if check:
                raise RuntimeError("Search identity metadata drift: " + str(path))
            path.write_text(updated, encoding="utf-8")
            count += 1
    validate_homepage((root / "index.html").read_text(encoding="utf-8"))
    print(f"Search identity metadata: {count} pages normalized; homepage validated")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    run(check=args.check)
