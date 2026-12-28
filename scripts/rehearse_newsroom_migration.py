#!/usr/bin/env python3
"""Offline retirement + historical dates rehearsal on a disposable checkout.

Use production generator tail functions and refuse unrelated archive/redirect
changes. No API generation, publishing, Git commits, or push. This is not a
command for a live checkout and deliberately has no production workflow hook.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"newsroom"))
from content_contract import ArticlePage, SITE
from reconcile_historical_publications import run as historical_repair, REPAIRS
from enforce_sponsored_source_policy import run as sponsor_policy

SOURCE="2026-11-06-st-lucie-county-search-warrant-operation-includes-two-fort-pierce-homes"
TARGET="2026-11-05-40-arrested-in-rico-investigation-targeting-fort-pierces-23rd-street-gang"
SOURCE_ID="publication:789551b87d69a79eacd5ac88"
TARGET_ID="publication:60aa98ade6ded42fbbbdad58"

def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))

def exact_owner(rows, slug, pub, *, optional=False):
    matches=[r for r in rows if r.get("slug")==slug]
    ids=[r for r in rows if r.get("publication_id")==pub]
    if not matches and not ids and optional:
        return None
    if len(matches)!=1 or len(ids)!=1 or matches[0] is not ids[0]:
        raise ValueError("Missing or ambiguous retirement publication: "+slug)
    row=matches[0]
    if row.get("canonical_slug")!=slug or row.get("canonical_publication_id")!=pub:
        raise ValueError("Unexpected retirement authority: "+slug)
    return row

def redirect_map(doc):
    rows=doc["redirects"]
    mapping={r["source_slug"]:r["target_slug"] for r in rows}
    if len(mapping)!=len(rows):
        raise ValueError("Duplicate canonical redirect sources")
    return mapping

def verify_retirement_delta(before,after,prior_redirects,actual_redirects):
    expected=[r for r in before if r.get("slug")!=SOURCE]
    if after!=expected:
        raise ValueError("Unexpected archive changes in retirement: manual review required")
    expected_redirects={**prior_redirects,SOURCE:TARGET}
    if actual_redirects!=expected_redirects:
        raise ValueError("Unexpected canonical redirect changes: manual review required")

def verify_active_recent_surfaces(root):
    # Reviewed historical dates are from July to October, and the retired
    # preview dates from November. Do not regenerate recent RSS/app/ranking
    # from a guessed category dataset. A new occurrence requires review.
    routes={SOURCE,*[r[0] for r in REPAIRS]}
    for name in ("feed.xml","news-sitemap.xml","data/top-news-app-feed.json",
                 "data/top-stories-ranking-report.json","index.html","data.json"):
        path=root/name
        if path.is_file():
            text=path.read_text(encoding="utf-8")
            # A historical article may legitimately appear on homepage or rank
            # report; only retired routes are forbidden there. Exact historical
            # timestamps in date-bearing recent RSS/news sitemap need projection.
            required_absent=routes if name in ("feed.xml","news-sitemap.xml") else {SOURCE}
            if any(slug in text for slug in required_absent):
                raise ValueError("Historical migration touches an unrehearsed active surface: "+name)

def run(root=ROOT):
    root=Path(root).resolve()
    if root!=ROOT.resolve():
        raise ValueError("Use the script inside the disposable checkout (generator ROOT is checkout-bound)")
    sys.path.insert(0,str(root))
    from scripts import generate as g
    from scripts import build_audience_features as audience
    archive_path=root/"archive.json"
    before=read_json(archive_path)
    exact_owner(before,TARGET,TARGET_ID)
    source=exact_owner(before,SOURCE,SOURCE_ID,optional=True)
    target_page=root/"articles"/(TARGET+".html")
    if ArticlePage(target_page.read_text(encoding="utf-8")).evidence()["canonical_links"]!=[SITE+"/articles/"+TARGET+".html"]:
        raise ValueError("Retirement destination is not a self-canonical article")
    manifest=root/"data/canonical-redirects.json"
    prior_redirects=redirect_map(read_json(manifest))
    if prior_redirects.get(SOURCE) not in (None,TARGET) or (source is None and prior_redirects.get(SOURCE)!=TARGET):
        raise ValueError("Retirement redirect conflict")
    verify_active_recent_surfaces(root)
    repaired=historical_repair(root,apply=True)
    if historical_repair(root)["changed_paths"]:
        raise ValueError("Historical migration not idempotent")
    rows=read_json(archive_path)
    if source is not None:
        retained,redirects,_=g.apply_source_retirement_cleanup_to_archive(rows,root/"articles",root)
        if retained!=[r for r in rows if r.get("slug")!=SOURCE] or len(redirects)!=1 or (redirects[0]["source_slug"],redirects[0]["target_slug"])!=(SOURCE,TARGET):
            raise ValueError("Unexpected source retirement policy result")
    else:
        retained,redirects=rows,[]
    cleaned,verification=g.enforce_canonical_redirects(retained,root/"articles",root,current_run_redirects=redirects)
    verify_retirement_delta(rows,cleaned,prior_redirects,redirect_map(read_json(manifest)))
    if not all(v["passed"] for v in verification):
        raise ValueError("Canonical redirect verification failed")
    archive_path.write_text(json.dumps(cleaned,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
    # Match the publication workflow's final searchable, editorial-activity-ordered archive.
    # The generator's legacy archive renderer sorts by original dates and loses material updates.
    audience.render_searchable_archive(cleaned)
    (root/"sitemap.xml").write_text(g.update_sitemap(cleaned),encoding="utf-8")
    (root/"news-sitemap.xml").write_text(g.update_news_sitemap(cleaned),encoding="utf-8")
    audience.write_story_index(cleaned)
    # Restore the site's real city, topic and event sitemap extensions.
    audience.update_sitemap()
    for name in ("archive.html","archive.json","sitemap.xml","news-sitemap.xml","data/story-index.json"):
        if SOURCE in (root/name).read_text(encoding="utf-8"):
            raise ValueError("Retired publication still listed in "+name)
    if TARGET not in (root/"archive.html").read_text(encoding="utf-8") or TARGET not in (root/"sitemap.xml").read_text(encoding="utf-8"):
        raise ValueError("Destination lost from archive discovery")
    for name in ("sitemap.xml","news-sitemap.xml"):
        ET.parse(root/name)
    sponsor=sponsor_policy(root,apply=True)
    sponsor_policy(root)
    return {"source_records_before":len(before),"source_records_after":len(cleaned),
            "historical_changed_paths":repaired["changed_paths"],
            "retirement":SOURCE,"destination":TARGET,"redirects_verified":len(verification),
            "sponsored":sponsor,"production_enabled":False}

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--disposable-checkout",action="store_true",required=True)
    parser.parse_args()
    print("TCT_MIGRATION_REHEARSAL "+json.dumps(run(),sort_keys=True),flush=True)
