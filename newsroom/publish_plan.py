"""Read-only publication preflight. It cannot write files or trigger a publish."""
from collections import defaultdict
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3

from content_contract import AUDIT_POLICY_VERSION, SOURCES, SourceReader, sha, declared_sponsored
from media_store import metadata, verified_asset

MAX_FILES = 20_000
MAX_SCAN_BYTES = 1024 * 1024 * 1024
SKIP = {"images","assets","newsroom","scripts","tests","tct_engine","supabase","node_modules",
        "venv","__pycache__","dist","build","vendor"}


def safe_path(root, rel):
    path=(root/rel).resolve()
    if not path.is_relative_to(root):
        raise ValueError("Reference path escapes checkout")
    return path


def scan_surfaces_many(root, targets):
    """Collect references for several exact publication identities in one checked scan.

    Each target is (slug, publication_id, headline). Hash every eligible file
    once, and retain the same per-target grouping and byte/stamp checks.
    """
    root=root.resolve()
    needles={}
    matches={}
    for slug,publication_id,headline in targets:
        if slug in needles:raise ValueError("Duplicate publication scan target")
        terms=[("/articles/"+slug+".html").encode(),json.dumps(slug).encode()]
        if publication_id:terms.append(json.dumps(publication_id).encode())
        headline_terms=[json.dumps(headline,ensure_ascii=False).encode(),json.dumps(headline).encode()] if headline else []
        needles[slug]=(terms,headline_terms,"articles/"+slug+".html")
        matches[slug]=defaultdict(list)
    hashes={}
    stamps={}
    total=0
    errors=[]
    truncated=False
    for base,dirs,files in os.walk(root,followlinks=False,onerror=lambda err:errors.append(str(err)[:180])):
        dirs[:]=sorted(d for d in dirs if d not in SKIP and not d.startswith(".") and not (Path(base)/d).is_symlink())
        for name in sorted(files):
            if not name.endswith((".html",".json",".xml")) or name.startswith("."):
                continue
            original=Path(base)/name
            rel=original.relative_to(root).as_posix()
            if len(stamps)>=MAX_FILES:
                truncated=True
                break
            try:
                path=safe_path(root,rel)
                if original.is_symlink():
                    errors.append(rel+" (symlink skipped)")
                    continue
                before=SourceReader.stamp(path)
                if before is None:
                    errors.append(rel+" (disappeared)")
                    continue
                if total+before[0]>MAX_SCAN_BYTES:
                    truncated=True
                    break
                data=path.read_bytes()
                if SourceReader.stamp(path)!=before:
                    errors.append(rel+" (changed while reading)")
                    continue
                stamps[rel]=before
                hashes[rel]=sha(data)
                total+=len(data)
                for slug,(terms,headline_terms,article_path) in needles.items():
                    if rel==article_path or any(term in data for term in terms):
                        if rel==article_path: group="Article page"
                        elif rel.startswith("articles/"): group="Related article pages"
                        elif rel=="index.html": group="Front page"
                        elif rel in ("feed.xml","rss.xml"): group="RSS"
                        elif "sitemap" in rel and rel.endswith(".xml"): group="Sitemaps"
                        elif rel.startswith("data/") or rel.endswith(".json"): group="Data and feed manifests"
                        else: group="Archive, county, town and topic pages"
                        matches[slug][group].append(rel)
                    elif rel.endswith(".json") and any(term in data for term in headline_terms):
                        # Some real TCT front-page data cards lack slugs. Treat
                        # exact headline-only hits as review candidates, not IDs.
                        matches[slug]["Headline-only data references (review)"].append(rel)
            except (OSError,ValueError) as err:
                errors.append(rel+" ("+str(err)[:100]+")")
        if truncated:
            break
    for rel,before in stamps.items():
        try:
            if SourceReader.stamp(safe_path(root,rel))!=before:
                errors.append(rel+" (changed during scan)")
        except (OSError,ValueError):
            errors.append(rel+" (changed during scan)")
    return {"groups_by_slug":{slug:dict(groups) for slug,groups in matches.items()},"hashes":hashes,"files_scanned":len(stamps),"bytes_scanned":total,
            "errors":errors,"truncated":truncated}



def scan_surfaces(root, slug, publication_id, headline=""):
    """Single-target preflight retains its existing return contract."""
    result=scan_surfaces_many(root,[(slug,publication_id,headline)])
    return {"groups":result.pop("groups_by_slug")[slug],**result}

def audit_gate(audit_path, scan, slug):
    if not audit_path or not audit_path.is_file():
        return {"state":"not_run","message":"Run the complete content integrity audit first."}
    try:
        with closing(sqlite3.connect(audit_path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
            db.row_factory=sqlite3.Row
            if "policy_version" not in {r["name"] for r in db.execute("PRAGMA table_info(audit_runs)")}:
                return {"state":"stale","message":"Audit uses an older integrity policy. Run a new full audit."}
            run=db.execute("SELECT id,completed_at,policy_version FROM audit_runs WHERE completed_at IS NOT NULL ORDER BY id DESC LIMIT 1").fetchone()
            if not run:
                return {"state":"not_run","message":"No completed content integrity audit exists."}
            if run["policy_version"] != AUDIT_POLICY_VERSION:
                return {"state":"stale","message":"Audit uses an older integrity policy. Run a new full audit."}
            files=db.execute("SELECT path,digest FROM run_files WHERE run_id=?",(run["id"],)).fetchall()
            rows=db.execute("SELECT status FROM article_observations WHERE run_id=? AND slug=?",(run["id"],slug)).fetchall()
            if not set(SOURCES).issubset({row["path"] for row in files}) or len(rows)!=1:
                return {"state":"incomplete","message":"Completed audit has no unique observation for this article."}
            mismatches=[row["path"] for row in files if scan["hashes"].get(row["path"])!=row["digest"]]
            if mismatches or scan["truncated"] or scan["errors"]:
                return {"state":"stale","message":"Audit does not match this complete checkout scan. Re-audit a stable current checkout.",
                        "changed_files":len(mismatches),"run":run["id"]}
            counts={row["severity"]:row["n"] for row in db.execute(
                "SELECT severity,COUNT(*) n FROM audit_issues WHERE run_id=? GROUP BY severity",(run["id"],))}
            status=rows[0]["status"]
            if status=="quarantined":
                return {"state":"excluded","message":"This historical publication is quarantined. It is preserved but cannot enter the publishing pipeline.",
                        "run":run["id"],"article_status":status,"blocks":counts.get("block",0)}
            if counts.get("block",0) or status!="candidate":
                return {"state":"review_required","message":"Resolve integrity blockers or review findings before staging publication.",
                        "run":run["id"],"article_status":status,"blocks":counts.get("block",0),"review":counts.get("review",0)}
            return {"state":"candidate","message":"Audit matches this checkout; this article is an integrity candidate, not an approved publication.",
                    "run":run["id"],"article_status":status,"review":counts.get("review",0)}
    except (sqlite3.Error,OSError,ValueError):
        return {"state":"unavailable","message":"The integrity database could not be read. Run the audit again."}


def checkout_identity(root, article, slug, scan):
    """Confirm that the source revision being edited is still in the checkout."""
    try:
        archive=safe_path(root,"archive.json").read_bytes()
        source=safe_path(root,"articles/"+slug+".html").read_bytes()
        if sha(archive)!=scan["hashes"].get("archive.json") or sha(source)!=scan["hashes"].get("articles/"+slug+".html"):
            return False
        matches=[row for row in json.loads(archive) if isinstance(row,dict) and row.get("slug")==slug]
        if len(matches)!=1:
            return False
        metadata_json=json.dumps(matches[0],ensure_ascii=False,sort_keys=True)
        return sha(metadata_json.encode("utf-8")+b"\0"+source)==article["digest"]
    except (OSError,ValueError,TypeError):
        return False


def build_plan(db, root, audit_path, article, draft, original_gallery, gallery, body_changed, gallery_warning=""):
    """Return a reproducible advisory preflight for one saved draft revision."""
    root=Path(root).resolve()
    slug=article["slug"]
    meta=json.loads(article["metadata"])
    publication_id=meta.get("publication_id")
    publication_id=publication_id if isinstance(publication_id,str) else ""
    scan=scan_surfaces(root,slug,publication_id,article["headline"])
    audit=audit_gate(audit_path,scan,slug)
    changes=[]
    for key,title in (("headline","Headline"),("teaser","Teaser"),("image_url","Featured image")):
        if draft[key]!=article[key]:
            changes.append(title)
    if body_changed:
        changes.append("Formatted article body")
    if [photo["url"] for photo in original_gallery]!=[photo["url"] for photo in gallery]:
        changes.append("Carousel photos or order")
    elif original_gallery!=gallery:
        changes.append("Carousel captions, alt text or credits")
    media_only=bool(changes) and all(change in ("Featured image","Carousel photos or order","Carousel captions, alt text or credits") for change in changes)
    blockers=["Production publishing and approved remote asset delivery are not enabled in this prototype."]
    warnings=[]
    if not article["present"] or draft["source_digest"]!=article["digest"] or not checkout_identity(root,article,slug,scan):
        blockers.append("The saved draft does not match the current source checkout. Re-import and reconcile before publishing.")
    if not publication_id or meta.get("canonical_slug")!=slug or meta.get("canonical_publication_id")!=publication_id:
        blockers.append("Canonical publication identity is missing or inconsistent. Do not create or redirect a route automatically.")
    if meta.get("identity_quarantine_reason") or meta.get("identity_quarantine_persistent") or meta.get("exclude_from_live_recovery") or meta.get("retired_custom"):
        blockers.append("Existing editorial identity exclusion must be respected.")
    if audit["state"]!="candidate":
        blockers.append(audit["message"])
    elif audit.get("review",0):
        warnings.append(f'Full audit still reports {audit["review"]:,} review findings. Reconcile the inventory before any production cutover.')
    if scan["errors"] or scan["truncated"]:
        blockers.append("Reference scan was incomplete or changed while reading; no reliable dependency inventory.")
    if not changes:
        warnings.append("No editable field differs from the imported source.")
    if gallery_warning:
        warnings.append(gallery_warning)
    if declared_sponsored(meta):
        warnings.append("Sponsor identity and ad-free treatment must remain unchanged; verify deployed ad exclusion.")
    assets=[]
    local_references=sorted({v for v in [draft["image_url"],*(p["url"] for p in gallery)] if isinstance(v,str) and v.startswith("tct-media:")})
    for ref in local_references:
        saved=verified_asset(db,ref)
        if saved:
            assets.append(metadata(saved))
        else:
            blockers.append("A selected local asset is missing or fails its byte-integrity check.")
    if assets:
        blockers.append("Local originals require verified immutable Bunny assets and approved public display/social variants before publication.")
    if media_only or any(c in ("Featured image","Carousel photos or order","Carousel captions, alt text or credits") for c in changes):
        warnings.append("Verify image rights, credits, actual image bytes, all affected surfaces and cache invalidation before publication. External social previews may remain cached.")
    required=[
      "Canonical article HTML and structured data, Open Graph and Twitter image fields",
      "Archive and editorial source metadata, image authority / overrides and carousel",
      "Existing front page, county, town, topic, archive and related story placements (keep editorial rank)",
      "RSS, native app payloads, syndicated and newsletter data, and applicable sitemap metadata",
      "Image storage and CDN cache verification; sponsor ad exclusion where applicable",
    ]
    # Deliberately no shell commands, writes, network actions, actual publication
    # status, destination guesses, or blind text substitutions are generated.
    signature=hashlib.sha256(json.dumps({"source":article["digest"],"revision":draft["revision"],
              "changes":changes,"draft":{k:draft[k] for k in ("headline","teaser","body","body_html","image_url")},"gallery":gallery,
              "hashes":scan["hashes"]},sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return {"mode":"read_only_preflight","publication_enabled":False,"slug":slug,"publication_id":publication_id,
            "revision":draft["revision"],"plan_id":signature,"changes":changes,
            "operation":"Media-only targeted update" if media_only else "Content revision" if changes else "No changed editable fields",
            "audit":audit,"blockers":blockers,"warnings":warnings,"local_assets":assets,"required_surfaces":required,
            "references":scan["groups"],"files_scanned":scan["files_scanned"],
            "scan_truncated":scan["truncated"],"scan_errors":scan["errors"][:20], "scan_error_count":len(scan["errors"])}

