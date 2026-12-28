#!/usr/bin/env python3
"""Apply the existing ad-free sponsored policy before raw source publication.

The final V8 exclusion remains independent. No change to non-sponsored pages,
article copy, identity, metadata, or media. The default mode only verifies.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "newsroom"))
from content_contract import ArticlePage, SITE, declared_sponsored, sponsored_render_check, valid_slug
from apply_design_v8 import enforce_sponsored_ad_free


def plan(root):
    root = Path(root).resolve()
    rows = json.loads((root / "archive.json").read_text(encoding="utf-8"))
    if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
        raise ValueError("Invalid archive schema")
    slugs = [r.get("slug") for r in rows]
    changes = {}
    sponsors = 0
    for row in rows:
        if not declared_sponsored(row):
            continue
        slug = row.get("slug")
        if (not valid_slug(slug) or slugs.count(slug) != 1
                or row.get("canonical_slug") not in (slug, None, "")
                or (isinstance(row.get("sponsored"), bool) and isinstance(row.get("is_sponsored"), bool)
                    and row["sponsored"] != row["is_sponsored"])):
            raise ValueError("Ambiguous sponsored article identity: " + str(slug))
        rel = "articles/" + slug + ".html"
        path = root / rel
        if not path.is_file() or path.is_symlink() or path.resolve() != path:
            raise ValueError("Missing or unsafe sponsored article: " + slug)
        original = path.read_text(encoding="utf-8")
        before = ArticlePage(original).evidence()
        if (before["canonical_links"] != [SITE + "/" + rel] or not before["sponsored_markup"]
                or not before["body_html"] or before["body_count"] != 1):
            raise ValueError("Sponsored article identity, disclosure or original body missing: " + slug)
        changed = enforce_sponsored_ad_free(original, rel, {slug})
        after = ArticlePage(changed).evidence()
        if not sponsored_render_check(changed, slug)["passed"]:
            raise ValueError("Sponsored ad-exclusion contract failed: " + slug)
        fields = set(before) - {"ad_loaders", "sponsored_ad_free_marker"}
        if any(before[k] != after[k] for k in fields):
            raise ValueError("Ad exclusion changed protected editorial evidence: " + slug)
        if enforce_sponsored_ad_free(changed, rel, {slug}) != changed:
            raise ValueError("Sponsored exclusion not idempotent: " + slug)
        sponsors += 1
        if changed != original:
            changes[path] = changed
    return sponsors, changes


def run(root=ROOT, *, apply=False):
    sponsors, changes = plan(root)
    if changes and not apply:
        raise ValueError("Sponsored ad policy not satisfied: " + ", ".join(p.name for p in changes))
    for path, content in changes.items():
        path.write_text(content, encoding="utf-8")
    return {"checked": sponsors, "changed": [p.name for p in changes], "mode": "apply" if apply else "check"}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, default=ROOT)
    p.add_argument("--apply", action="store_true")
    a = p.parse_args()
    print("Sponsored source policy:", json.dumps(run(a.root, apply=a.apply), sort_keys=True))
