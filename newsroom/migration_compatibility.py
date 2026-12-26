"""Private diagnostic report for the migration's public-reference boundary.

No unknown reference is waived. Distinguish actual structured references
from broad literal candidates without inventing replacement assets or routes.
"""
from collections import defaultdict, Counter
import argparse
import json
from pathlib import Path

from publish_plan import scan_surfaces
from public_artifact import allowed, refs_for, local_target, MarkupRefs, verify

RETIRED = "articles/2026-11-06-st-lucie-county-search-warrant-operation-includes-two-fort-pierce-homes.html"
EXAMPLES = (
    "2026-12-23-st-lucie-county-sheriff-warns-of-jury-duty-payment-scam",
    "2026-12-22-real-infusions-brings-a-more-comfortable-approach-to-infusion-therapy-to-stuart",
)
MAPPED_DATA = {"archive.json","data.json","data/top-news-app-feed.json",
               "data/story-index.json","data/top-stories-ranking-report.json",
               "feed.xml","rss.xml"}


def observe(root, bundle):
    manifest=verify(root,bundle)
    stage=bundle/"site"
    included={x["path"] for x in manifest["files"]}
    missing=defaultdict(dict)
    retired_refs=[]
    for name in sorted(included):
        path=stage/name
        refs=refs_for(path,name)
        structured=set()
        if path.suffix==".html":
            parser=MarkupRefs()
            parser.feed(path.read_text(encoding="utf-8"))
            parser.close()
            structured=parser.refs
        elif path.suffix in (".json",".xml"):
            structured=refs
        for raw in refs:
            target=local_target(name,raw)
            if not target:
                continue
            if target==RETIRED and name!=RETIRED:
                retired_refs.append(name)
            if target in included or target+"/index.html" in included:
                continue
            label="structured_reference" if raw in structured else "literal_candidate"
            if label not in missing[target]:
                missing[target][label]=name
    if retired_refs:
        raise ValueError("Retired article still referenced in public artifact: "+", ".join(sorted(set(retired_refs))))
    expected=manifest["references"]["preexisting_missing_target_candidates"]
    if len(missing)!=expected:
        raise ValueError(f"Missing target candidate count differs from artifact manifest: {len(missing)} != {expected}")
    archive=json.loads((root/"archive.json").read_text())
    rows={r["slug"]:r for r in archive}
    projections=[]
    for slug in EXAMPLES:
        row=rows.get(slug)
        if not row:
            raise ValueError("Regression example not present: "+slug)
        scan=scan_surfaces(root,slug,row["publication_id"],row["headline"])
        if scan["errors"] or scan["truncated"]:
            raise ValueError("Incomplete reference scan")
        refs={p for items in scan["groups"].values() for p in items}
        public={p for p in refs if allowed(p)}
        unmapped_public=sorted(p for p in public if not (p.endswith(".html") or p in MAPPED_DATA or ("sitemap" in p and p.endswith(".xml"))))
        projections.append({"slug":slug,"public_paths":len(public),"unmapped_public_paths":unmapped_public,
                            "nonpublic_review_candidates":sorted(refs-public)})
    return {"manifest_fingerprint":manifest["fingerprint"],"missing_candidates":dict(sorted(missing.items())),
            "missing_class_counts":dict(Counter("structured_reference" if "structured_reference" in v else "literal_candidate" for v in missing.values())),
            "projection_reference_review":projections,"cutover_allowed":False}

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,default=Path.cwd())
    parser.add_argument("--bundle",type=Path,required=True)
    parser.add_argument("--require-no-structured-missing",action="store_true")
    a=parser.parse_args()
    result=observe(a.root.resolve(),a.bundle.resolve())
    print("TCT_MIGRATION_COMPATIBILITY "+json.dumps(result,sort_keys=True),flush=True)
    if a.require_no_structured_missing and result["missing_class_counts"].get("structured_reference",0):
        raise ValueError("Structured missing public targets remain; review before staging")

