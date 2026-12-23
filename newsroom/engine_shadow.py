"""Observe the actual generator push and final-render boundaries without writes.

The adapter never pushes, publishes, mutates a candidate, reads credentials from
the environment, or exports draft content. All replay bytes are temporary and
outside the checkout; only a private receipt remains. The public hook prints
aggregate status, not unpublished content, identifiers, paths or exceptions.
"""
from __future__ import annotations
import argparse
from contextlib import closing
from datetime import datetime, timezone
import fnmatch
import json
import os
from pathlib import Path, PurePosixPath
import tempfile
import uuid

from content_contract import sha,canonical_json
from editorial_authority import connect,state,replay,verify_replay
from publish_plan import scan_surfaces
from publish_transaction import private,git,git_text,oid,commit_id,parents,materialize,hash_id
from stage_publish import json_bytes,STAGE_ORIGIN

VERSION=1
WRITERS={"news","events","hotfix"}
PHASES={"push","deploy"}
EVENT_EXACT={"events.html","sitemap.xml","data/events.json","data/events-source-cache.json",
             "data/events-source-status.json","data/events-retention.json"}
NEWS_EXACT=EVENT_EXACT|{
    "archive.json","archive.html","feed.xml","rss.xml","data.json","index.html","story-registry.json",
    "search.html","subscribe.html","account.html","weather.html",
    "data/editorial_story_registry.json","data/editorial_story_registry.preflight.json",
    "data/editorial_story_history.jsonl","data/editorial_state.json","data/editorial_audit.jsonl",
    "data/generation-cache.json","data/stories.json","data/story-registry.json",
    "data/story-processed-articles.json","data/story-shadow-log.json","data/top-news-app-feed.json",
    "data/trusted-source-recovery.json","data/canonical-cleanup-history.jsonl",
    "data/canonical-publication-ledger.json","data/canonical-redirects.json",
    "data/editorial-image-rotation.json","data/editorial_activation.json",
    "data/editorial_activation_history.jsonl","data/editorial_observability.json","data/story-index.json"}
NEWS_PATTERNS=("data/*-report.json","data/*_report.json","data/*identity*.json","data/*ranking*.json",
    "data/*observability*.json","data/*-contract.json","data/*-dedup.json","data/*-dedupe.json",
    "data/*-repair.json","data/*-reconciliation.json","data/*-integrity.json","data/*-invariant.json",
    "data/*-purge.json","data/*-suppression.json","data/*-authority.json","data/*-gate.json",
    "data/*-selection.json","data/*-audit.json","data/*-rebind.json","data/*-migration.json","data/*-review.md")
NEWS_DIRS={"articles","missing-persons","martin","st-lucie","indian-river","port-st-lucie",
           "jensen-beach","stuart","vero-beach","fellsmere","sebastian","partners"}
# Explicit input-source controls outrank diagnostic wildcard patterns.
EDITOR_INPUTS={"custom_articles.json","data/custom_articles.json","data/manual_events.json",
               "data/events-sources.json","data/article-image-overrides.json","data/article-content-overrides.json",
               "data/custom-retirements.json"}

class ShadowBlocked(ValueError):
    def __init__(self,code,message):
        super().__init__(message);self.code=code


def generated_path(writer,rel):
    p=PurePosixPath(rel)
    if p.is_absolute() or ".." in p.parts or not p.parts or any(x.startswith(".") for x in p.parts) or rel in EDITOR_INPUTS:return False
    if rel in EVENT_EXACT or (p.parts[0]=="events" and p.suffix in (".html",".xml",".json")):return writer in ("news","events")
    if writer!="news":return False
    if rel in NEWS_EXACT:return True
    if len(p.parts)>1 and p.parts[0] in NEWS_DIRS and p.suffix in (".html",".json",".xml"):return True
    if rel.startswith("data/editorial_story_history/") and p.suffix in (".json",".jsonl"):return True
    return len(p.parts)==2 and any(fnmatch.fnmatchcase(rel,pattern) for pattern in NEWS_PATTERNS)


def delta(repo,base,candidate,writer):
    """Conservative initial generated-path policy, not blanket authorization."""
    raw=git(repo,"diff-tree","--no-commit-id","--no-renames","-r","--raw","-z",base,candidate)
    fields=raw.split(b"\0");changed=[];review=[]
    if fields[-1]!=b"" or (len(fields)-1)%2:raise ShadowBlocked("candidate_delta_unavailable","Unexpected Git delta format")
    for n in range(0,len(fields)-1,2):
        meta=fields[n].decode("ascii").split()
        rel=fields[n+1].decode("utf-8")
        if len(meta)!=5 or not meta[0].startswith(":"):raise ShadowBlocked("candidate_delta_unavailable","Unexpected Git file mode")
        old,new=meta[0][1:],meta[1];changed.append(rel)
        if old not in ("000000","100644") or new not in ("000000","100644") or not generated_path(writer,rel):
            review.append(rel)
    return changed,review


def snapshot_fingerprint(root):
    m=scan_surfaces(root,"_tct_shadow_fingerprint_","")
    if m["errors"] or m["truncated"]:raise ShadowBlocked("incomplete_snapshot","Generated source scan is incomplete")
    return sha(canonical_json(m["hashes"]).encode()),m["files_scanned"]


def code_for(error):
    if isinstance(error,ShadowBlocked):return error.code
    s=str(error).lower()
    checks=(("material reporting","material_reporting_conflict"),("retired","retired_or_redirected"),
            ("redirected","retired_or_redirected"),("quarantined","retired_or_redirected"),
            ("existing production","legacy_authority_conflict"),("simulated","simulated_media"),
            ("approval ledger changed","approval_head_changed"),("chain is corrupt","ledger_integrity"),
            ("conflicting","editorial_field_conflict"),("conflict","editorial_field_conflict"),
            ("source changed","snapshot_changed"),("scan incomplete","incomplete_snapshot"),
            ("missing","required_surface_unavailable"),("ambiguous","ambiguous_surface"))
    return next((c for term,c in checks if term in s),"replay_requires_review")


def create_receipt(directory,report):
    # A random name, exclusive creation, private mode, and no content bytes.
    dest=directory/("shadow-"+uuid.uuid4().hex+".json")
    fd=os.open(dest,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    with os.fdopen(fd,"wb") as f:
        f.write(json_bytes(report));f.flush();os.fsync(f.fileno())
    return dest


def inspect(root,ledger,report_dir,phase,writer,*,expected_head=None,allow_simulated=False,persist=True):
    """Read exact pushed commit (push) or actual rendered working copy (deploy).

    allow_simulated is an internal test-only argument, not a command-line switch.
    The caller must configure a private existing ledger and an external directory.
    """
    root=Path(root).resolve()
    if phase not in PHASES or writer not in WRITERS or (phase=="push" and writer=="hotfix"):
        raise ValueError("Unsupported shadow boundary")
    ledger=private(ledger);directory=private(report_dir)
    if ledger.is_relative_to(root) or directory.is_relative_to(root) or directory==root or root.is_relative_to(directory):
        raise ValueError("Shadow files must be outside the complete website checkout")
    if not ledger.is_file():raise ValueError("An existing external private ledger is required")
    directory.mkdir(mode=0o700,parents=True,exist_ok=True)
    # Existing directory may be intentionally shared by a service account,
    # but never include the private ledger itself as a persisted artifact.
    report={"version":VERSION,"mode":"read_only_shadow","production_enabled":False,"cutover_allowed":False,
            "phase":phase,"writer":writer,"presentation_policy":"public_photo_credit_cleanup_v1","timestamp":datetime.now(timezone.utc).isoformat(),
            "status":"blocked","reason":"unverified","candidate":None,"base":None,
            "approval_head":None,"approval_count":0,"files_scanned":0,"would_change_files":0,
            "unmapped":0,"candidate_delta_files":0,"candidate_review_paths":[],"proposed_paths":[],"diagnostics":[]}
    try:
        # Local Git only. Never read from origin or update any ref or index.
        repo=Path(git_text(root,"rev-parse","--absolute-git-dir",bare=False)).resolve()
        candidate=oid(git_text(root,"rev-parse","HEAD",bare=False));report["candidate"]=candidate
        if phase=="push":
            base=oid(git_text(root,"rev-parse","--verify","refs/remotes/origin/main",bare=False));report["base"]=base
            commit_id(repo,candidate);commit_id(repo,base)
            if candidate!=base and parents(repo,candidate)!=[base]:
                raise ShadowBlocked("candidate_base_mismatch","Candidate is not a single direct child of observed origin/main")
            changed,review=delta(repo,base,candidate,writer);report["candidate_delta_files"]=len(changed)
            report["candidate_review_paths"]=review
        with closing(connect(ledger)) as db:
            head,active,_=state(db);report["approval_head"]=head;report["approval_count"]=len(active)
            if expected_head is not None and head!=hash_id(expected_head):
                raise ShadowBlocked("approval_head_changed","Expected approval snapshot does not match current ledger")
            if not allow_simulated and any(r.get("mode")!="bunny_verified" for e in active.values() for r in e.get("receipts",[])):
                raise ShadowBlocked("simulated_media","Simulated media is not eligible for ordinary shadow inspection")
            with tempfile.TemporaryDirectory(prefix=".tct-shadow-",dir=directory) as tmp:
                work=Path(tmp)
                if phase=="push":
                    snapshot=work/"snapshot";materialize(repo,candidate,snapshot)
                else:snapshot=root
                fingerprint,count=snapshot_fingerprint(snapshot)
                report["snapshot_sha256"]=fingerprint;report["files_scanned"]=count
                if active:
                    overlay=work/"replay";m=replay(snapshot,db,overlay,allow_simulated=allow_simulated,public_presentation=True);verify_replay(overlay)
                    if m["ledger_head"]!=head:raise ShadowBlocked("approval_head_changed","Ledger changed during replay")
                    for item in m["files"]:
                        if STAGE_ORIGIN.encode() in (overlay/"rendered"/item["path"]).read_bytes():
                            raise ShadowBlocked("reserved_stage_url","Reserved private image URL in replay")
                    report["would_change_files"]=len(m["files"]);report["unmapped"]=len(m["diagnostics"])
                    report["proposed_paths"]=[f["path"] for f in m["files"]];report["diagnostics"]=m["diagnostics"]
                    report["replay_sha256"]=sha((overlay/"replay.json").read_bytes())
                if snapshot_fingerprint(snapshot)[0]!=fingerprint:
                    raise ShadowBlocked("snapshot_changed","Publication changed while shadow inspected it")
            if state(db)[0]!=head:raise ShadowBlocked("approval_head_changed","Approval ledger changed during inspection")
        if oid(git_text(root,"rev-parse","HEAD",bare=False))!=candidate:
            raise ShadowBlocked("snapshot_changed","Candidate ref changed during inspection")
        if phase=="push" and oid(git_text(root,"rev-parse","--verify","refs/remotes/origin/main",bare=False))!=report["base"]:
            raise ShadowBlocked("candidate_base_mismatch","Observed origin/main changed during inspection")
        if report["candidate_review_paths"]:
            report.update(status="blocked",reason="candidate_delta_requires_review")
        elif not report["approval_count"]:
            report.update(status="no_active_approvals",reason="no_authority_to_test")
        elif report["would_change_files"]:
            report.update(status="would_repair",reason="approved_fields_differ")
        elif report["unmapped"]:
            report.update(status="aligned_with_unmapped",reason="unmapped_references_remain")
        else:
            report.update(status="aligned",reason="checked_fields_aligned")
    except Exception as e:
        # Details can contain article identifiers and pathnames; retain only
        # bounded text privately and never emit it into a public Action log.
        report.update(status="blocked",reason=code_for(e),private_detail=str(e)[:500])
    if persist:create_receipt(directory,report)
    return report


def public_summary(report):
    return {k:report[k] for k in ("mode","phase","writer","status","reason","approval_count",
                  "files_scanned","would_change_files","unmapped","candidate_delta_files")}|{
                    "candidate_review_count":len(report["candidate_review_paths"]),
                    "production_enabled":False,"cutover_allowed":False}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,required=True);p.add_argument("--ledger",type=Path,required=True)
    p.add_argument("--report-dir",type=Path,required=True);p.add_argument("--phase",choices=sorted(PHASES),required=True)
    p.add_argument("--writer",choices=sorted(WRITERS),required=True);p.add_argument("--expected-head")
    a=p.parse_args()
    try:
        r=inspect(a.root,a.ledger,a.report_dir,a.phase,a.writer,expected_head=a.expected_head)
        print("TCT_NEWSROOM_SHADOW "+json.dumps(public_summary(r),sort_keys=True),flush=True)
        # Nonzero conveys observation to local operators; shell integration
        # explicitly ignores status in this shadow-only phase.
        return 2 if r["status"]=="blocked" else 0
    except Exception:
        print("TCT_NEWSROOM_SHADOW "+json.dumps({"status":"unavailable","reason":"private_configuration_or_report_error","production_enabled":False}),flush=True)
        return 2

if __name__=="__main__":raise SystemExit(main())
