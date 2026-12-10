#!/usr/bin/env python3
"""Project explicit publisher-approved copy rewrites onto existing public surfaces.

These are copy edits, not new reporting. No timestamps, images, story identity,
or canonical URL are changed. Apply only the approved slug and old/new headline.
"""
from __future__ import annotations

import html
import json
import re
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]


def render_body(body):
    blocks = []
    for block in str(body).split("\n\n"):
        block = block.strip()
        if not block:
            continue
        if block.startswith("## "):
            blocks.append('<h2 class="article-section">' + html.escape(block[3:]) + '</h2>')
        else:
            blocks.append('<p>' + html.escape(block) + '</p>')
    return "".join(blocks)


def _write(path, content):
    if path.read_text(encoding="utf-8") != content:
        path.write_text(content, encoding="utf-8")


def _patch_json(value, slug, ov, *, archive=False):
    count = 0
    if isinstance(value, list):
        for item in value:
            count += _patch_json(item, slug, ov, archive=archive)
    elif isinstance(value, dict):
        old, new = ov["original_headline"], ov["headline"]
        matches = value.get("headline") in (old, new)
        if archive:
            matches = matches and value.get("slug") == slug
        else:
            # Public category projections can omit slugs. Require exact headline
            # and, where present, matching URL/slug; never match fuzzy text.
            identity = value.get("slug") or value.get("permalink") or value.get("article_url")
            matches = matches and (not identity or slug in str(identity))
        if matches:
            value["headline"] = new
            value["teaser"] = ov["teaser"]
            if "body" in value or archive:
                value["body"] = ov["body"]
            if archive:
                value["article_word_count"] = len(ov["body"].split())
                value["article_paragraph_count"] = sum(not b.startswith("## ") for b in ov["body"].split("\n\n") if b.strip())
            count += 1
        for child in list(value.values()):
            if isinstance(child, (dict, list)):
                count += _patch_json(child, slug, ov, archive=archive)
    return count


def _patch_page(text, slug, ov):
    old, new = ov["original_headline"], ov["headline"]
    if not re.search(r'<link\b[^>]*rel="canonical"[^>]*href="https://treasurecoast\.today/articles/' + re.escape(slug) + r'\.html"', text):
        return text
    heading = re.search(r'<h1\b[^>]*class="article-headline[^"]*"[^>]*>(.*?)</h1>', text, re.S)
    if not heading or html.unescape(re.sub(r"<[^>]+>", "", heading[1])) not in (old, new):
        return text
    # The body consists of paragraphs, subheads, and optionally an inline related
    # story. Stop before the existing read-next/support/share blocks.
    pattern = re.compile(r'(<div class="article-body">).*?(</div>)(?=\s*(?:<!-- TCT_ARTICLE_RECIRCULATION_START -->|<!-- TCT_ARTICLE_READER_SUPPORT_START -->|<aside class="newsletter-inline-slot|<div class="article-share"))', re.S)
    text, n = pattern.subn(lambda m: m[1] + render_body(ov["body"]) + m[2], text, count=1)
    if not n:
        raise ValueError("Approved rewrite could not locate article body: " + slug)
    text = text.replace(html.escape(old), html.escape(new)).replace(old, new)
    text = text.replace(quote(old, safe=""), quote(new, safe=""))
    text = text.replace(quote(old), quote(new))
    for attr, name in (("name", "description"), ("property", "og:description"), ("name", "twitter:description")):
        meta = re.compile(r'(<meta ' + attr + r'="' + name + r'" content=")[^"]*(">)')
        text = meta.sub(lambda m: m[1] + html.escape(ov["teaser"], quote=True) + m[2], text)
    schema = re.compile(r'(<script\b[^>]*type="application/ld\+json"[^>]*>)(.*?)(</script>)', re.S)
    def schema_repl(match):
        try:
            obj = json.loads(match[2])
        except (ValueError, TypeError):
            return match[0]
        if not isinstance(obj, dict) or obj.get("@type") not in ("NewsArticle", "Article"):
            return match[0]
        obj["headline"], obj["description"] = new, ov["teaser"]
        return match[1] + json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/") + match[3]
    return schema.sub(schema_repl, text)


def run(root=ROOT):
    root = Path(root)
    overrides = json.loads((root / "data/article-content-overrides.json").read_text(encoding="utf-8"))["overrides"]
    for slug, ov in overrides.items():
        if ov.get("approved_copy_rewrite") is not True:
            continue
        if not re.fullmatch(r"[a-z0-9-]+", slug):
            raise ValueError("Invalid approved rewrite slug")
        archive = root / "archive.json"
        rows = json.loads(archive.read_text(encoding="utf-8"))
        owners = [row for row in rows if row.get("slug") == slug]
        if len(owners) != 1 or owners[0].get("headline") not in (ov["original_headline"], ov["headline"]):
            continue
        # Do not replace later material reporting with an old copy edit.
        if owners[0].get("meaningful_update_validated"):
            continue
        for path in (archive, root / "data.json"):
            if path.is_file():
                data = json.loads(path.read_text(encoding="utf-8"))
                if _patch_json(data, slug, ov, archive=path == archive):
                    _write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        path = root / "articles" / (slug + ".html")
        if path.is_file():
            before = path.read_text(encoding="utf-8")
            _write(path, _patch_page(before, slug, ov))
        old, new = ov["original_headline"], ov["headline"]
        # Replace exact approved headline across related-story displays as well.
        # Only the selected title string is replaced; unrelated stories stay intact.
        for path in [root / "index.html", root / "archive.html", root / "feed.xml", *sorted((root / "articles").glob("*.html"))]:
            if not path.is_file():
                continue
            before = path.read_text(encoding="utf-8")
            if old not in before and html.escape(old) not in before:
                continue
            after = before.replace(html.escape(old), html.escape(new)).replace(old, new)
            if path.name in ("index.html", "feed.xml"):
                after = after.replace(html.escape(ov["original_teaser"]), html.escape(ov["teaser"])).replace(ov["original_teaser"], ov["teaser"])
            _write(path, after)
        print("Applied approved copy rewrite:", slug)


if __name__ == "__main__":
    run()
