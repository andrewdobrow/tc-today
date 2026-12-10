#!/usr/bin/env python3
"""Reconcile public article timestamps to validated canonical publication receipts.

No model calls, article rewrites, lastmod inference, or timestamp refreshes.
Run after all content/presentation transforms, including deploy-only builds.
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
EASTERN = ZoneInfo("America/New_York")
SITE = "https://treasurecoast.today"
SCHEMA = re.compile(r'(<script\b[^>]*\btype=["\']application/ld\+json["\'][^>]*>)(.*?)(</script\s*>)', re.I | re.S)
PUBLISHED = re.compile(r'<span\b[^>]*\bclass=["\']article-published["\'][^>]*>.*?</span>', re.I | re.S)
UPDATED = re.compile(r'<span\b[^>]*\bclass=["\']article-updated["\'][^>]*>.*?</span>', re.I | re.S)
TIMES = re.compile(r'(<div\b[^>]*\bclass=["\']article-times["\'][^>]*>)(.*?)(</div>)', re.I | re.S)
META = re.compile(r'<meta\b[^>]*>', re.I)
ATTR = re.compile(r'([:\w-]+)\s*=\s*(["\'])(.*?)\2', re.S)


def _precise(value):
    raw = str(value or "").strip()
    if not raw or re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        try:
            dt = parsedate_to_datetime(raw)
        except (ValueError, TypeError, OverflowError):
            return None
    return dt.astimezone(timezone.utc) if dt and dt.tzinfo else None


def _iso(dt):
    return dt.astimezone(EASTERN).isoformat(timespec="seconds")


def _label(dt):
    dt = dt.astimezone(EASTERN)
    return f"{dt:%B} {dt.day}, {dt.year} at {dt.hour % 12 or 12}:{dt:%M} {dt:%p} ET"


def _attributes(tag):
    return {m[1].lower(): m[3] for m in ATTR.finditer(tag)}


def _article_objects(payload):
    if isinstance(payload, list):
        for obj in payload:
            yield from _article_objects(obj)
    elif isinstance(payload, dict):
        if payload.get("@type") in ("NewsArticle", "Article"):
            yield payload
        if isinstance(payload.get("@graph"), list):
            yield from _article_objects(payload["@graph"])


def _existing_publication(text):
    """Legacy records without a precise archive receipt can retain an existing one.
    Conflicting HTML publication receipts are not guessed or silently replaced.
    """
    dates = set()
    for match in META.finditer(text):
        attrs = _attributes(match[0])
        if attrs.get("property") == "article:published_time":
            dt = _precise(attrs.get("content"))
            if dt:
                dates.add(dt)
    for match in SCHEMA.finditer(text):
        try:
            for obj in _article_objects(json.loads(match[2])):
                dt = _precise(obj.get("datePublished"))
                if dt:
                    dates.add(dt)
        except (ValueError, TypeError):
            continue
    return next(iter(dates)) if len(dates) == 1 else None


def canonical_dates(row, text="", *, now=None):
    """Return precise publication/update instants only for validated material updates."""
    if row.get("meaningful_update_validated") is not True:
        return None
    first = (_precise(row.get("canonical_first_published_at"))
             or _precise(row.get("first_published"))
             or _existing_publication(text))
    updates = [_precise(row.get(key)) for key in
               ("canonical_last_material_update_at", "last_meaningful_update_at")]
    updates = [dt for dt in updates if dt is not None]
    if not first or not updates:
        return None
    last = max(updates)
    now = now or datetime.now(timezone.utc)
    if last <= first or last > now + timedelta(minutes=5):
        return None
    return first, last


def canonical_iso_dates(row, text="", *, now=None):
    dates = canonical_dates(row, text, now=now)
    return tuple(_iso(dt) for dt in dates) if dates else None


def _self_canonical(text, slug):
    for tag in re.findall(r'<link\b[^>]*>', text, re.I):
        attrs = _attributes(tag)
        if attrs.get("rel", "").lower() == "canonical":
            return attrs.get("href") == f"{SITE}/articles/{slug}.html"
    return False


def _set_meta(head, name, value):
    tag = f'<meta property="{name}" content="{value}">'
    seen = False

    def replace(match):
        nonlocal seen
        if _attributes(match[0]).get("property") != name:
            return match[0]
        if seen:
            return ""
        seen = True
        return tag

    head = META.sub(replace, head)
    return head if seen else head.rstrip() + "\n  " + tag + "\n"


def reconcile_article(text, row, *, now=None):
    """Only the exact canonical page can receive the archive's verified dates."""
    slug = str(row.get("slug") or "")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", slug):
        return text
    if row.get("canonical_slug") not in (None, "", slug):
        return text
    if not _self_canonical(text, slug) or re.search(r'<meta\b[^>]*http-equiv=["\']refresh', text, re.I):
        return text
    dates = canonical_dates(row, text, now=now)
    close = re.search(r'</head\s*>', text, re.I)
    if not dates or not close:
        return text
    first, last = dates
    pub, mod = _iso(first), _iso(last)
    head, body = text[:close.start()], text[close.start():]

    def fix_schema(match):
        try:
            payload = json.loads(match[2])
        except (ValueError, TypeError):
            return match[0]
        changed = False
        for obj in _article_objects(payload):
            if obj.get("datePublished") != pub or obj.get("dateModified") != mod:
                obj["datePublished"], obj["dateModified"] = pub, mod
                changed = True
        if not changed:
            return match[0]
        return match[1] + json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/") + match[3]

    head = SCHEMA.sub(fix_schema, head)
    head = _set_meta(head, "article:published_time", pub)
    head = _set_meta(head, "article:modified_time", mod)
    pub_span = f'<span class="article-published">Published {_label(first)}</span>'
    upd_span = f'<span class="article-updated">Updated {_label(last)}</span>'

    def fix_times(match):
        inner = UPDATED.sub("", match[2])
        if PUBLISHED.search(inner):
            inner = PUBLISHED.sub(lambda _: pub_span + "\n        " + upd_span, inner, count=1)
        else:
            inner = inner.rstrip() + "\n        " + pub_span + "\n        " + upd_span + "\n      "
        # Removing/reinserting a span must not accumulate whitespace on reruns.
        inner = re.sub(r'(\</span>)[ \t]*\n(?:[ \t]*\n)+([ \t]*)$', r'\1\n\2', inner)
        return match[1] + inner + match[3]

    if TIMES.search(body):
        # Preserve already-correct byline markup byte-for-byte.
        times = TIMES.search(body)[2]
        if PUBLISHED.findall(times) != [pub_span] or UPDATED.findall(times) != [upd_span]:
            body = TIMES.sub(fix_times, body, count=1)
    elif PUBLISHED.search(body):
        if PUBLISHED.findall(body) != [pub_span] or UPDATED.findall(body) != [upd_span]:
            body = UPDATED.sub("", body, count=1)
            body = PUBLISHED.sub(lambda _: pub_span + "\n        " + upd_span, body, count=1)
    return head + body


def run(root=ROOT, *, check=False, now=None):
    root = Path(root)
    rows = json.loads((root / "archive.json").read_text(encoding="utf-8"))
    if not isinstance(rows, list):
        raise ValueError("Canonical archive must be a list")
    owners = {}
    duplicate = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        slug = str(row.get("slug") or "")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", slug) or row.get("canonical_slug") not in (None, "", slug):
            continue
        if slug in owners:
            duplicate.add(slug)
        owners[slug] = row
    changed, validated, unresolved = [], 0, []
    for slug, row in owners.items():
        if row.get("meaningful_update_validated") is not True:
            continue
        path = root / "articles" / (slug + ".html")
        if slug in duplicate or not path.is_file():
            unresolved.append(slug)
            continue
        original = path.read_text(encoding="utf-8")
        if not _self_canonical(original, slug) or not canonical_dates(row, original, now=now):
            unresolved.append(slug)
            continue
        validated += 1
        new = reconcile_article(original, row, now=now)
        if new != original:
            changed.append(slug)
            if not check:
                path.write_text(new, encoding="utf-8")
    report = {"validated": validated, "changed": changed, "unresolved": unresolved}
    print("Canonical article update timestamps:", json.dumps(report))
    if check and changed:
        raise RuntimeError("Validated article update metadata/byline drift: " + ", ".join(changed))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    run(check=args.check)
