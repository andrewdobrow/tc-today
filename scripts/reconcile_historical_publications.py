#!/usr/bin/env python3
"""Reviewed, exact-identity legacy timestamp repair. Dry-run unless --apply.

Never infer a publication from a slug/date or create a material update. This
migration is intentionally NOT an automatic production workflow. Run on a
disposable checkout and review the resulting diff before a normal generation.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from email.utils import format_datetime

from sync_article_update_timestamps import (
    EASTERN, META, SCHEMA, PUBLISHED, UPDATED, _article_objects, _attributes,
    _precise, _iso, _label, _self_canonical,
)

# Earliest committed archive and HTML agree for July and October; the August
# archive receipt differs from the committed HTML by a one-second serialization
# discrepancy (the archive is authoritative). Later archive row drift in July
# used a different reporting source but retained the same publication ID.
REPAIRS = (
    ("2026-07-31-woman-86-dies-in-port-st-lucie-crash-after-failing-to-yield-at-intersection",
     "publication:036d4ccc7989f0a04c9076c2", "2026-07-31T15:50:16Z",
     "2026-07-31T20:49:46Z", "2026-07-29T01:51:37Z",
     "179500067fb06f2329124ce7b6ec81a6e621d63b"),
    ("2026-08-26-desantis-seeks-statewide-review-of-license-plate-camera-use-amid-surveillance-co",
     "publication:15fb84954b5e7534e431d746", "2026-08-26T21:05:28Z",
     "2026-08-26T21:05:28Z", "2026-08-26T21:05:27Z",
     "ec5bcf44f986c91a5bb9cb0cb7052ba533f4399b"),
    ("2026-10-02-two-miami-women-charged-after-tow-yard-shooting-near-stuart-sparks-school-lockou",
     "publication:7ce1322397816fb442947546", "2026-10-03T01:48:43Z",
     "2026-10-03T01:48:43Z", "2026-10-03T22:49:58Z",
     "6ad7fe69e0c665e29a03a7baeb25469d18561532"),
)


def repair_page(text, slug, first, old_html, row):
    if not _self_canonical(text, slug):
        raise ValueError("Not a self-canonical article: " + slug)
    close = re.search(r'</head\s*>', text, re.I)
    if not close:
        raise ValueError("Missing HTML head: " + slug)
    head, body = text[:close.start()], text[close.start():]
    seen = {"article:published_time": [], "article:modified_time": []}
    for match in META.finditer(head):
        attrs = _attributes(match[0])
        if attrs.get("property") in seen:
            seen[attrs["property"]].append(_precise(attrs.get("content")))
    pubs, mods = seen["article:published_time"], seen["article:modified_time"]
    if len(pubs) != 1 or pubs[0] not in (first, old_html) or len(mods) != 1 or mods[0] is None:
        raise ValueError("Unexpected historical social timestamps: " + slug)
    previous_pub, previous_mod = pubs[0], mods[0]
    # Only precisely witnessed incorrect values are repairable. Retain later
    # modification receipt, but don't invent an Updated badge or ranking credit.
    if previous_mod < first and previous_mod != old_html:
        raise ValueError("Unrecognized invalid chronology: " + slug)
    if row.get("meaningful_update_validated") is True and previous_pub != first:
        raise ValueError("New material update requires review: " + slug)
    modified = max(previous_mod, first)
    count = 0

    def schema(match):
        nonlocal count
        payload = json.loads(match[2])
        changed = False
        for obj in _article_objects(payload):
            count += 1
            if (_precise(obj.get("datePublished")), _precise(obj.get("dateModified"))) != (previous_pub, previous_mod):
                raise ValueError("Structured and social dates disagree: " + slug)
            for key, before, after in (("datePublished", previous_pub, first), ("dateModified", previous_mod, modified)):
                if before != after:
                    obj[key] = _iso(after)
                    changed = True
        return (match[1] + json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/") + match[3]) if changed else match[0]

    head = SCHEMA.sub(schema, head)
    if count != 1:
        raise ValueError("Expected exactly one article schema: " + slug)

    def meta(match):
        prop = _attributes(match[0]).get("property")
        if prop == "article:published_time" and previous_pub != first:
            return f'<meta property="{prop}" content="{_iso(first)}">'
        if prop == "article:modified_time" and previous_mod != modified:
            return f'<meta property="{prop}" content="{_iso(modified)}">'
        return match[0]

    head = META.sub(meta, head)
    matches = PUBLISHED.findall(body)
    old_span = f'<span class="article-published">Published {_label(previous_pub)}</span>'
    new_span = f'<span class="article-published">Published {_label(first)}</span>'
    if matches != [old_span] and matches != [new_span]:
        raise ValueError("Unexpected visible publication receipt: " + slug)
    if matches == [old_span] and old_span != new_span:
        body = PUBLISHED.sub(lambda _: new_span, body, count=1)
    return head + body


def run(root, *, apply=False):
    root = Path(root)
    archive = root / "archive.json"
    archive_raw = archive.read_text(encoding="utf-8")
    rows = json.loads(archive_raw)
    if not isinstance(rows, list):
        raise ValueError("Archive must be a list")
    changed = {}
    report = []
    archive_changed = False
    for slug, pub, desired, old_archive, old_html, evidence in REPAIRS:
        matches = [r for r in rows if r.get("slug") == slug]
        if len(matches) != 1 or sum(r.get("publication_id") == pub for r in rows) != 1:
            raise ValueError("Missing/ambiguous historical publication: " + slug)
        row = matches[0]
        if (row.get("publication_id"),row.get("canonical_publication_id"),row.get("canonical_slug")) != (pub,pub,slug):
            raise ValueError("Publication identity changed: " + slug)
        first, prior, html_prior = map(_precise,(desired,old_archive,old_html))
        if row.get("date") != first.astimezone(EASTERN).date().isoformat():
            raise ValueError("Archive local publication day changed: " + slug)
        for key in ("first_published","canonical_first_published_at"):
            if key == "canonical_first_published_at" and not row.get(key):
                continue
            if _precise(row.get(key)) not in (prior,first):
                raise ValueError("Unexpected archive timestamp: " + slug + " " + key)
            if _precise(row[key]) != first:
                if row.get("meaningful_update_validated") is True:
                    raise ValueError("Historical receipt changed after material update: " + slug)
                row[key]=format_datetime(first.astimezone(EASTERN))
                archive_changed=True
        path=root/"articles"/(slug+".html")
        original=path.read_text(encoding="utf-8")
        output=repair_page(original,slug,first,html_prior,row)
        if output!=original:
            changed[path]=output
        report.append({"slug":slug,"publication_id":pub,"first_published":desired,"historical_commit":evidence,"page_change":output!=original})
    if archive_changed:
        changed[archive]=json.dumps(rows,ensure_ascii=False,indent=2)+"\n"
    # All evidence validated before any writes. Caller must use a disposable checkout.
    if apply:
        for path, value in changed.items():
            path.write_text(value,encoding="utf-8")
    return {"mode":"apply" if apply else "dry_run","archive_changed":archive_changed,"changed_paths":[str(p.relative_to(root)) for p in changed],"repairs":report}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,default=Path(__file__).resolve().parents[1])
    parser.add_argument("--apply",action="store_true")
    args=parser.parse_args()
    print(json.dumps(run(args.root,apply=args.apply),indent=2))
