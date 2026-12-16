#!/usr/bin/env python3
"""Reapply editor-approved image URLs to retained published pages and feeds.

The generator correctly applies overrides when it renders a story, but older
published HTML survives routine runs. Keep those pages, cards and RSS images
aligned without regenerating copy or changing unrelated stories.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
from urllib.parse import urlparse

try:
    from scripts.sync_editorial_image_archive import sync_archive
except ModuleNotFoundError:
    from sync_editorial_image_archive import sync_archive

ROOT = Path(__file__).resolve().parents[1]
LEDGER = Path("data/article-image-overrides.json")
META_IMAGE = re.compile(
    r'<meta\b[^>]*\b(?:property="og:image"|name="twitter:image")[^>]*'
    r'\bcontent="([^"]+)"', re.I
)
HERO_IMAGE = re.compile(
    r'<figure\b[^>]*\bclass="[^"]*\barticle-hero-image\b[^"]*"[^>]*>'
    r'\s*<img\b[^>]*\bsrc="([^"]+)"', re.I | re.S
)
IMG_SRC = re.compile(r'(<img\b[^>]*\bsrc=")[^"]+(")', re.I)
RSS_IMAGE = re.compile(
    r'(<(?:media:content|media:thumbnail|enclosure)\b[^>]*\burl=")[^"]+(")', re.I
)


def _write_if_changed(path: Path, before: str, after: str) -> bool:
    if after == before:
        return False
    path.write_text(after, encoding="utf-8")
    return True


def _fix_article(path: Path, approved: str) -> bool:
    if not path.is_file():
        return False
    before = path.read_text(encoding="utf-8")
    # Social metadata, visible lead image and JSON-LD all refer to the same
    # existing image. Replace only those known image URLs in this exact story.
    sources = set(META_IMAGE.findall(before))
    sources.update(HERO_IMAGE.findall(before))
    if not sources:
        return False  # Redirect stub, or no image-bearing article to repair.
    after = before
    for source in sources:
        if source and source != approved:
            after = after.replace(source, approved)
    return _write_if_changed(path, before, after)


def _fix_card_page(path: Path, slug: str, approved: str) -> bool:
    if not path.is_file():
        return False
    before = path.read_text(encoding="utf-8")
    if slug not in before:
        return False
    # Only touch image tags nested inside links to the exact selected story.
    # This prevents another article's image from being replaced on news grids.
    target = re.compile(
        r'<a\b[^>]*\bhref="[^"]*/articles/'
        + re.escape(slug)
        + r'\.html(?:[?#][^"]*)?"[^>]*>.*?</a>',
        re.I | re.S,
    )

    def fix_anchor(match: re.Match[str]) -> str:
        return IMG_SRC.sub(lambda m: m.group(1) + approved + m.group(2), match.group(0))

    after = target.sub(fix_anchor, before)
    return _write_if_changed(path, before, after)


def _fix_feed(path: Path, slug: str, approved: str) -> bool:
    if not path.is_file():
        return False
    before = path.read_text(encoding="utf-8")
    if slug not in before:
        return False

    def fix_item(match: re.Match[str]) -> str:
        item = match.group(0)
        if f"/articles/{slug}.html" not in item:
            return item
        return RSS_IMAGE.sub(lambda m: m.group(1) + approved + m.group(2), item)

    after = re.sub(r"<item\b[^>]*>.*?</item>", fix_item, before, flags=re.I | re.S)
    return _write_if_changed(path, before, after)



def _fix_rss_social_image_authority(path: Path, slug: str, approved: str) -> bool:
    """Keep the generated RSS image-authority ledger aligned with editor overrides.

    The RSS generator can refresh this bounded report from the original source
    image while a previously published story remains in the feed. This
    post-generation reconciliation updates only the exact article's image URL.
    """
    if not path.is_file():
        return False
    before = path.read_text(encoding="utf-8")
    payload = json.loads(before)
    items = payload.get("items")
    if not isinstance(items, list):
        raise ValueError("RSS social image authority must contain an items list")

    changed = False
    for row in items:
        if isinstance(row, dict) and row.get("slug") == slug and row.get("image_url") != approved:
            row["image_url"] = approved
            changed = True
    if not changed:
        return False
    return _write_if_changed(path, before, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def reconcile(root: Path = ROOT) -> list[str]:
    root = Path(root)
    payload = json.loads((root / LEDGER).read_text(encoding="utf-8"))
    overrides = payload.get("overrides") or {}
    touched: set[str] = set()

    cards = list(root.glob("*.html")) + list(root.glob("*/index.html"))
    for slug, data in overrides.items():
        if not isinstance(data, dict) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", slug):
            continue
        approved = str(data.get("image_url") or "").strip()
        parsed = urlparse(approved)
        if parsed.scheme != "https" or not parsed.netloc:
            raise ValueError(f"Invalid HTTPS image override for {slug}")
        article_path = root / "articles" / (slug + ".html")
        if _fix_article(article_path, approved):
            touched.add(str(article_path.relative_to(root)))
        for page in cards:
            if _fix_card_page(page, slug, approved):
                touched.add(str(page.relative_to(root)))
        if _fix_feed(root / "feed.xml", slug, approved):
            touched.add("feed.xml")
        if _fix_rss_social_image_authority(
            root / "data/rss-social-image-authority.json", slug, approved
        ):
            touched.add("data/rss-social-image-authority.json")

    # Temporarily substitute city photographs for unverified listing cards.
    # Preserve the exact article-specific rights-removal override where present.
    library = json.loads((root / "data/editorial-image-library.json").read_text(encoding="utf-8")) if (root / "data/editorial-image-library.json").is_file() else {}
    for city in ("jensen-beach", "stuart"):
        page = root / city / "index.html"
        pool = library.get("pools", {}).get("cities/" + city, [])
        if not page.is_file() or not pool:
            continue
        before = page.read_text(encoding="utf-8")
        cursor = 0

        def city_card(match):
            nonlocal cursor
            slug = match.group(1)
            entry = overrides.get(slug, {})
            if str(entry.get("reason", "")).startswith("replace_rights_flagged_image_catalog_"):
                approved = entry["image_url"]
            else:
                approved = "https://treasurecoast.today" + pool[cursor % len(pool)]
                cursor += 1
            return IMG_SRC.sub(lambda img: img.group(1) + approved + img.group(2), match.group(0))

        after = re.sub(
            r'<a\b[^>]*\bhref="[^"]*/articles/([^"/]+)\.html(?:[?#][^"]*)?"[^>]*>.*?</a>',
            city_card, before, flags=re.I | re.S,
        )
        if _write_if_changed(page, before, after):
            touched.add(str(page.relative_to(root)))

    # iOS reads archive.json, not the website HTML. Keep its native thumbnail
    # pinned to the same editorial selection, even on deploy-only runs.
    archive_path = root / "archive.json"
    if archive_path.is_file():
        before = archive_path.read_bytes()
        sync_archive(root)
        if archive_path.read_bytes() != before:
            touched.add("archive.json")
    # Exact withdrawn URLs can also appear in historical related-story cards,
    # alternate feeds and generated JSON, outside the slug-linked card markup.
    import html
    replacements = {}
    for entry in overrides.values():
        if not isinstance(entry, dict):
            continue
        for blocked in entry.get("blocked_image_urls", []):
            if blocked and blocked != entry.get("image_url"):
                replacements[blocked] = entry["image_url"]
                replacements[html.escape(blocked, quote=True)] = entry["image_url"]
    if replacements:
        pattern = re.compile("|".join(re.escape(url) for url in sorted(replacements, key=len, reverse=True)))
        for suffix in ("*.html", "*.xml", "*.json", "*.js"):
            for path in root.rglob(suffix):
                relative = path.relative_to(root)
                if any(part.startswith(".") or part in ("tests", "scripts", "tct_engine", "node_modules", "venv", "__pycache__") for part in relative.parts):
                    continue
                if relative == LEDGER:
                    continue
                before = path.read_text(encoding="utf-8")
                after = pattern.sub(lambda match: replacements[match.group(0)], before)
                if _write_if_changed(path, before, after):
                    touched.add(str(relative))
    return sorted(touched)


if __name__ == "__main__":
    changed = reconcile()
    print(f"Editor-approved image surfaces reconciled: {len(changed)} changed: {changed}")
