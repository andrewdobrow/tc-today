"""Validate the actual final homepage against canonical publication and app feed.

This is intentionally independent of generator ranking and story-ID projection.
Run on the final Pages artifact after all transformations, including deploy-only.
"""
from __future__ import annotations

import argparse
import html
import json
import re
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

HERO_MAX_AGE_HOURS = 72


def _timestamp(value):
    if not value:
        return None
    raw = str(value)
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        try:
            dt = parsedate_to_datetime(raw)
        except (TypeError, ValueError, OverflowError):
            return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo("America/New_York"))
    return dt.astimezone(timezone.utc)


def _headline(value):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", str(value or ""))).split()).casefold()


def _fail(reason):
    raise RuntimeError("Final rendered homepage publication FAILED: " + reason)


def validate_final_homepage(index_html, root, *, expected_slug=None, now=None,
                            max_age_hours=HERO_MAX_AGE_HOURS):
    root = Path(root)
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    sections = re.findall(r'<section\b[^>]*\bdata-cat-hero=["\']all["\'][^>]*>(.*?)</section>', str(index_html or ""), re.I | re.S)
    if len(sections) != 1:
        _fail("expected exactly one all-news hero")
    block = sections[0]
    links = re.findall(r'<a\b[^>]*\bclass=["\'][^"\']*\bhero-v3-link\b[^"\']*["\'][^>]*>', block, re.I)
    headings = re.findall(r'<h1\b[^>]*\bclass=["\'][^"\']*\bhero-v3-headline\b[^"\']*["\'][^>]*>(.*?)</h1>', block, re.I | re.S)
    if len(links) != 1 or len(headings) != 1:
        _fail("hero must carry exactly one link and heading")
    href = re.search(r'\bhref=["\']([^"\']+)["\']', links[0], re.I)
    if not href:
        _fail("missing hero permalink")
    parsed = urlsplit(html.unescape(href.group(1)))
    match = re.fullmatch(r"/articles/([a-z0-9-]+)\.html", parsed.path)
    if not match or parsed.netloc not in ("", "treasurecoast.today", "www.treasurecoast.today"):
        _fail("invalid direct article permalink")
    slug = match.group(1)
    if expected_slug and slug != expected_slug:
        _fail(f"post-selection hero substitution: expected {expected_slug}, rendered {slug}")

    archive = json.loads((root / "archive.json").read_text(encoding="utf-8"))
    rows = [row for row in archive if isinstance(row, dict) and row.get("slug") == slug]
    if len(rows) != 1:
        _fail(f"hero has no unique canonical archive owner: {slug}")
    row = rows[0]
    if (row.get("canonical_slug") or slug) != slug or row.get("ranking_eligible") is not True or row.get("exclude_from_live_recovery"):
        _fail(f"hero is not ranking-eligible and directly canonical: {slug}")
    if _headline(headings[0]) != _headline(row.get("headline")):
        _fail(f"visible headline differs from canonical owner: {slug}")
    candidates = []
    if row.get("meaningful_update_validated"):
        candidates.extend((row.get("canonical_last_material_update_at"), row.get("last_meaningful_update_at")))
    candidates.extend((row.get("canonical_first_published_at"), row.get("first_published"), row.get("date")))
    stamp = next((dt for value in candidates if (dt := _timestamp(value)) is not None), None)
    if stamp is None or stamp > now + timedelta(minutes=5):
        _fail(f"missing or future canonical hero publication timestamp: {slug}")
    age = (now - stamp).total_seconds() / 3600
    if age >= max_age_hours:
        _fail(f"canonical hero is stale ({age:.2f} hours): {slug}")
    if not (root / "articles" / f"{slug}.html").is_file():
        _fail(f"hero article is missing: {slug}")
    feed = json.loads((root / "data" / "top-news-app-feed.json").read_text(encoding="utf-8"))
    if (feed.get("hero") or {}).get("slug") != slug:
        _fail(f"homepage/native Top News hero disagreement: {slug}")
    return {"passed": True, "slug": slug, "canonical_age_hours": round(age, 2)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    args = parser.parse_args()
    root = Path(args.root)
    print(json.dumps(validate_final_homepage((root / "index.html").read_text(encoding="utf-8"), root)))


if __name__ == "__main__":
    main()
