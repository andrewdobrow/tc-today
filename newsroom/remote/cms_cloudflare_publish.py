"""Explicit copy and retained-gallery CMS publication to the private Cloudflare staging Worker.

This is a rehearsal, not a cutover. No production Git, DNS, Bunny, membership,
service-role key, or production workflow access. All approvals are replayed on
the frozen, validated staging generation. No changes are made to that generation.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import fcntl
import getpass
import hashlib
import http.client
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
import secrets
import stat
import sys
import tempfile
import time
import uuid

import hosted_staging as stage
import cloudflare_release as cloud
from remote.staging_controls import STAGING_REF, validate_config
from artifact_readback import http_readback
from editorial_authority import connect, replay, state
from public_artifact import build, digest_file, inventory_hash
from publication_guard import (FenceClient, acquire, apply_overlay, confirm_aligned,
                               finish, validate_overlay, write_record)
from publish_transaction import inventory, project_tree
from remote_authority import mirror
from shared_editor import Auth

COPY_FIELDS = frozenset({"headline", "teaser", "body_html"})
RETAINED_GALLERY_FIELDS = frozenset({"carousel_images", "hero_html"})
FEATURE_FIELDS = frozenset({"featured","feature_meta","feature_schema","hero_html"})


def staging_context(workspace, *, verify_bytes=True):
    w, receipt, editor_key = stage.receipt(workspace, verify_bytes=verify_bytes)
    config = json.loads(stage.read_private(w / "backend.json"))
    validate_config(config)
    if stage.isolated_project(config["url"], config["public_key"], w / "source") != STAGING_REF:
        raise ValueError("Only the isolated newsroom staging project is permitted")
    return w, receipt, editor_key, config


def publisher_dir(w, *, initialize=False):
    p = w / "cloudflare-publisher"
    if initialize and not p.exists():
        stage.private_dir(p, create=True)
    return stage.private_dir(p)


def init(workspace):
    w, receipt, _, _ = staging_context(workspace, verify_bytes=False)
    folder = publisher_dir(w, initialize=True)
    path = folder / "publication.key"
    if not path.exists():
        stage.write_private(path, secrets.token_hex(32).encode("ascii"))
    key = stage.read_private(path).decode("ascii")
    if not stage.HASH.fullmatch(key):
        raise ValueError("Invalid staging publication credential")
    # The operator shares only the hash with the staging DB administrator.
    print("TCT_CMS_CLOUDFLARE_INIT " + json.dumps({
        "project_ref": STAGING_REF, "worker": cloud.WORKER,
        "generation": receipt["generation"],
        "publication_key_sha256": hashlib.sha256(key.encode()).hexdigest(),
        "production_enabled": False,
    }, sort_keys=True))


def retained_gallery(approval):
    """A no-delivery approval may change only existing slides and their metadata.

    The archive cover may be a hosted variant of the first slide. Retain both
    exact references independently; never treat them as interchangeable URLs.
    """
    locks=approval["locks"];gallery=locks["carousel_images"]
    accepted=gallery.get("accepted");desired=gallery.get("desired")
    if (not isinstance(accepted,list) or not accepted or not isinstance(desired,list)
            or not desired or desired not in accepted or not isinstance(approval.get("lead_url"),str)):
        raise ValueError("Invalid retained gallery approval")
    def urls(photos):
        if not isinstance(photos,list) or not 1<=len(photos)<=30:
            raise ValueError("Invalid retained gallery length")
        result=[]
        for photo in photos:
            value=photo.get("url") if isinstance(photo,dict) else None
            if not isinstance(value,str):raise ValueError("Invalid retained gallery reference")
            u=urlsplit(value)
            if (u.scheme!="https" or not u.hostname or u.username or u.password
                    or u.hostname=="newsroom-staging.invalid"):
                raise ValueError("Unapproved private or invalid gallery reference")
            result.append(value)
        if len(set(result))!=len(result):raise ValueError("Duplicate retained gallery photo")
        return result
    urls([{"url":approval["lead_url"]}])
    if accepted[0]==[]:
        # A legacy standalone hero has no archive gallery list. The exact
        # approved source hero is the only retained asset it may introduce.
        from content_contract import ArticlePage
        hero=locks.get("hero_html",{}).get("accepted",[])
        if not hero or not isinstance(hero[0],str):
            raise ValueError("Missing original standalone hero")
        page=ArticlePage(hero[0])
        if page.hero_carousel or len(page.hero_images)!=1:
            raise ValueError("Invalid original standalone hero")
        original=urls([{"url":page.hero_images[0].get("src")}])
    else:
        original=urls(accepted[0])
    lead=original[0];allowed=set(original)
    for photos in accepted[1:] if accepted[0]==[] else accepted:
        current=urls(photos)
        if current[0]!=lead or not set(current)<=allowed:
            raise ValueError("New photos or a new first slide require separate verified delivery")
    return {"slug":approval["slug"],"lead_url":approval["lead_url"],"photos":desired}


def staging_approvals(active,*,media_enabled=False,allow_empty=False):
    """Allow verified staging-only creations and existing editorial approvals."""
    if not active and not allow_empty:
        raise ValueError("Approve a saved revision first")
    galleries={}
    for approval in active.values():
        if approval.get("kind")=="create":
            from creation_authority import validate
            e=validate(approval)
            if e["receipts"] and not media_enabled:
                raise ValueError("Private media publication requires the dedicated staging media machine")
            galleries[e["slug"]]={"slug":e["slug"],"lead_url":e["photos"][0]["url"],"photos":e["photos"]}
            continue
        fields = set(approval.get("locks", {}))
        if approval.get("receipts"):
            if not media_enabled or not fields or not fields <= COPY_FIELDS | RETAINED_GALLERY_FIELDS | FEATURE_FIELDS:
                raise ValueError("Private media publication requires the dedicated staging media machine")
            from staging_media import validate_receipt
            for receipt in approval["receipts"]:validate_receipt(receipt)
            urls={r["public_url"] for r in approval["receipts"]}
            if fields & (FEATURE_FIELDS-{"hero_html"}):
                if not FEATURE_FIELDS<=fields or approval["locks"]["featured"]["desired"]["image_url"] not in urls:
                    raise ValueError("Featured image lacks an approved private receipt")
            if "carousel_images" in fields:
                if "hero_html" not in fields:raise ValueError("Gallery lacks the approved hero")
                photos=approval["locks"]["carousel_images"]["desired"]
                if photos:galleries[approval["slug"]]={"slug":approval["slug"],"lead_url":approval["lead_url"],"photos":photos}
            continue
        if not fields or not fields <= COPY_FIELDS | RETAINED_GALLERY_FIELDS:
            raise ValueError("Unverified editorial media approval")
        if fields & RETAINED_GALLERY_FIELDS:
            if not RETAINED_GALLERY_FIELDS<=fields:
                raise ValueError("Gallery metadata and rendered hero must be approved together")
            gallery=retained_gallery(approval)
            galleries[gallery["slug"]]=gallery
    return tuple(sorted({a["slug"] for a in active.values()})),galleries


def change_scope(manifest,slugs):
    """Count actual changed files relative to the frozen source, not articles edited."""
    canonical={"articles/"+slug+".html" for slug in slugs}
    counts={"approved_article_pages":0,"linked_article_pages":0,"other_html_pages":0,
            "structured_data_files":0,"feed_files":0,"other_files":0}
    for item in manifest["files"]:
        name=item["path"]
        if name in canonical:kind="approved_article_pages"
        elif name.startswith("articles/") and name.endswith(".html"):kind="linked_article_pages"
        elif name.endswith(".html"):kind="other_html_pages"
        elif name.endswith(".json"):kind="structured_data_files"
        elif name=="rss.xml" or name=="feed.xml" or name.endswith("/feed.xml"):kind="feed_files"
        else:kind="other_files"
        counts[kind]+=1
    return counts



def commit_creations(candidate,work,base,commit,manifest,creations):
    """Commit only verified first-publication outputs to a disposable candidate."""
    # Old edits converge before first publication projection adds routes.
    print("Rendering approved new article releases in the disposable candidate...",flush=True)
    import creation_projection as creation
    prior=commit
    new_manifest=creation.prepare(candidate,work/"creations",creations)
    creation.apply(candidate,work/"creations",new_manifest)
    paths=[x["path"] for x in new_manifest]
    if not paths:raise ValueError("No first-publication changes")
    stage.git(candidate,"add","-f","--",*paths)
    if set(stage.git(candidate,"diff","--cached","--name-only",prior).splitlines())!=set(paths):
        raise ValueError("First-publication index differs from verified creation delta")
    tree=stage.git(candidate,"write-tree")
    for item in new_manifest:
        data=stage.git(candidate,"rev-parse",":"+item["path"])
        if data!=stage.git(candidate,"hash-object","--no-filters",item["path"]):
            raise ValueError("Creation index bytes differ from verified output")
        if hashlib.sha256((candidate/item["path"]).read_bytes()).hexdigest()!=item["after_sha256"]:
            raise ValueError("Creation output changed before commit")
    stage.git(candidate,"commit","-qm","Private approved first-publication projection")
    commit=stage.git(candidate,"rev-parse","HEAD")
    union={x["path"] for x in manifest["files"]}|set(paths)
    if (stage.git(candidate,"rev-parse","HEAD^{tree}")!=tree
            or set(stage.git(candidate,"diff","--name-only",base,commit).splitlines())!=union
            or stage.git(candidate,"status","--porcelain","--untracked-files=all") or stage.git(candidate,"remote")):
        raise ValueError("First-publication candidate differs from the reviewed release")
    manifest={"files":[{"path":p} for p in sorted(union)]}
    return commit,tree,manifest

def prepare(work, w, receipt, db, head, active,*,media_client=None):
    _,_,events=state(db)
    withdrawals=[e for e in events if e["kind"]=="withdraw_create"]
    slugs,galleries = staging_approvals(active,media_enabled=media_client is not None,allow_empty=bool(withdrawals))
    timings={};started=time.monotonic()
    candidate = work / "source"
    stage.require_disk_space(work,4*1024**3,"staging publication")
    print("Preparing a disposable copy of the validated newsroom source...", flush=True)
    stage.clone_frozen_source(w / "source", receipt["generation"], candidate)
    timings["clone_source"]=round(time.monotonic()-started,3);started=time.monotonic()
    base = stage.git(candidate, "rev-parse", "HEAD")
    repo = Path(stage.git(candidate, "rev-parse", "--absolute-git-dir"))
    overlay = work / "replay"
    print("Replaying approved editorial changes across public surfaces...", flush=True)
    creations=[e for e in active.values() if e.get("kind")=="create"]
    creation_options={"exclude_creations":True} if creations or withdrawals else {}
    evidence = replay(candidate, db, overlay, public_presentation=True,private_staging=True,**creation_options)
    # Only file paths from the verified private manifest, never draft or report
    # contents, appear in local diagnostics. The guard below remains mandatory.
    for diagnostic in evidence.get("diagnostics", []):
        path=diagnostic.get("path")
        if isinstance(path,str) and len(path)<=256 and all(ch.isalnum() or ch in "._/-" for ch in path):
            print("TCT_STAGING_REFERENCE_BLOCKED", path, flush=True)
    manifest = validate_overlay(candidate, overlay, head,private_staging=True)
    if not manifest["files"] and not creations and not withdrawals:
        raise ValueError("No approved publication changes relative to the frozen staging source")
    tree, _ = project_tree(repo, base, candidate, inventory(repo, base), overlay, work / "verify-index")
    apply_overlay(candidate, overlay, manifest)
    stage.git(candidate, "add", "-u", "--", ".")
    if stage.git(candidate, "write-tree") != tree:
        raise ValueError("Candidate tree differs from the reviewed replay")
    if manifest["files"]:stage.git(candidate, "commit", "-qm", "Private CMS Cloudflare rehearsal")
    commit = stage.git(candidate, "rev-parse", "HEAD")
    if (stage.git(candidate, "rev-parse", "HEAD^{tree}") != tree
            or stage.git(candidate, "status", "--porcelain", "--untracked-files=all")
            or stage.git(candidate, "remote")):
        raise ValueError("Candidate is not an isolated, exact clean tree")
    timings["replay_and_tree"]=round(time.monotonic()-started,3);started=time.monotonic()
    confirm_aligned(candidate, db, work, head,private_staging=True,**creation_options)
    if creations:
        commit,tree,manifest=commit_creations(candidate,work,base,commit,manifest,creations)
    timings["convergence_check"]=round(time.monotonic()-started,3);started=time.monotonic()
    print("Verifying the full public artifact and changed article HTTP readbacks...", flush=True)
    bundle = work / "bundle"
    artifact = build(candidate, bundle)
    features={e["slug"]:e["locks"]["featured"]["desired"] for e in active.values() if "featured" in e.get("locks",{})}
    readback = http_readback(bundle / "site", artifact,
                             extra_paths=tuple("articles/" + slug + ".html" for slug in slugs),
                             **({"approved_galleries":galleries} if galleries else {}),
                             **({"approved_features":features} if features else {}))
    if creations:readback["approved_new_articles"]=len(creations)
    if withdrawals:
        # Rebuilding from the frozen source must not leave any article or
        # discoverable reference to a withdrawn creation.
        site=bundle/"site"
        for e in withdrawals:
            slug=e["slug"]
            if (site/"articles"/(slug+".html")).exists():raise ValueError("Withdrawn article route still exists")
            needle=slug.encode()
            for path in site.rglob("*"):
                if path.is_file() and path.suffix in (".html",".json",".xml") and needle in path.read_bytes():
                    raise ValueError("Withdrawn article reference still exists: "+str(path.relative_to(site)))
        readback["withdrawn_new_articles"]=len(withdrawals)
    timings["artifact_and_readback"]=round(time.monotonic()-started,3);started=time.monotonic()
    projection = work / "projection"
    projection.mkdir(mode=0o700)
    summary = cloud.copy_projection(projection, bundle / "site", artifact)
    summary.update(cloud.render_archive_preview(projection, candidate))
    from staging_media import collect,add_projection
    receipts=collect(active)
    if receipts:
        media_paths=add_projection(projection,receipts,media_client,max_files=cloud.MAX_FILES,max_file=cloud.MAX_FILE)
        readback["private_media_assets"]=len(media_paths)
        summary["private_media_files"]=len(media_paths)
        summary["private_media_bytes"]=sum(r["size"] for r in receipts.values())
    # Only public projection metadata enters the Worker; approval records,
    # credentials, journal, and reviewed article identities stay private.
    (projection / "assets" / cloud.RELEASE_PATH).write_text(
        json.dumps(summary, sort_keys=True) + "\n", encoding="utf-8")
    timings["cloudflare_projection"]=round(time.monotonic()-started,3)
    details = {"base_commit": base, "candidate_commit": commit,
               "candidate_tree": tree, "ledger_head": head,
               "source_generation": receipt["generation"], "approved_articles": len(slugs),
               "changed_files": len(manifest["files"]), "change_scope": change_scope(manifest,slugs),
               "timings_seconds":timings, "readback": readback, **summary}
    if any(e.get("kind")=="create" for e in active.values()):
        from article_presentation import CONTRACT
        details["creation_presentation_contract"]=CONTRACT
    return projection, details


def projection_fingerprint(projection):
    paths = [projection / "worker.js", projection / "wrangler.json"]
    paths += sorted(p for p in (projection / "assets").rglob("*") if not p.is_dir())
    rows = []
    for path in paths:
        if path.is_symlink() or not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError("Unsafe deployment projection entry")
        rows.append({"path": path.relative_to(projection).as_posix(), **digest_file(path)})
    return inventory_hash(sorted(rows, key=lambda row: row["path"]))


def verify_publisher(backend, config, receipt):
    # The browser session and CLI both use the same exact staging binding. No
    # arbitrary backend, service-role credential or non-publisher can deploy.
    if getattr(backend, "_url", None) != config["url"] or getattr(backend, "generation", None) != receipt["generation"]:
        raise ValueError("Publication backend is not the configured staging generation")
    access = backend.access()
    if (access.get("role") != "publisher" or access.get("actor") != config["operator_id"]
            or access.get("generation") != receipt["generation"]):
        raise ValueError("Only the configured staging publisher may deploy")


def deploy_with_backend(workspace, expected, backend, token, *, expected_head=None, dry_run=False, progress=None,storage=None):
    """Run the same verified bridge using an already-authenticated staging publisher."""
    if not cloud.UUID.fullmatch(expected):
        raise ValueError("Supply the exact currently active staging Worker version UUID")
    if expected_head is not None and not stage.HASH.fullmatch(expected_head):
        raise ValueError("Require an exact reviewed approval head")
    env = cloud.token_env(token)
    w, receipt, editor_key, config = staging_context(workspace)
    folder = publisher_dir(w)
    secret = stage.read_private(folder / "publication.key").decode("ascii")
    if not stage.HASH.fullmatch(secret):
        raise ValueError("Invalid staging publication credential")
    lock_path = folder / "publish.lock"
    fd = os.open(lock_path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        if any(folder.glob("run-*/publication.json")):
            raise ValueError("A previous publication is unresolved; reconcile its private journal before retrying")
        verify_publisher(backend, config, receipt)
        if progress is not None:
            progress("preparing")
        cloud.require_version(env, expected)
        cloud.access_check()
        with tempfile.TemporaryDirectory(prefix="candidate-", dir=folder) as tmp:
            work = Path(tmp)
            with mirror(backend.snapshot(), work,private_staging=True) as (ledger, head), closing(connect(ledger)) as db:
                verified, active, events = state(db)
                if verified != head or (expected_head is not None and head != expected_head):
                    raise ValueError("Approvals changed since publication review; review the current head again")
                client=None
                if any(e.get("receipts") for e in active.values()):
                    from staging_media import Client
                    client=Client(backend,storage)
                projection, details = prepare(work, w, receipt, db, head, active,media_client=client)
                from staging_media import collect,validate_receipt
                media_paths=tuple("/"+validate_receipt(r) for r in collect(active).values())
                media_paths+=tuple(sorted({"/articles/"+e["slug"]+".html" for e in events if e.get("kind") in ("create","withdraw_create")}))
            if media_paths:cloud.access_check(extra_paths=media_paths)
            if progress is not None:
                progress("validating")
            fingerprint = projection_fingerprint(projection)
            started=time.monotonic()
            cloud.cli(projection, ["deploy", "--dry-run"], env)
            details["timings_seconds"]["wrangler_dry_run"]=round(time.monotonic()-started,3)
            if projection_fingerprint(projection) != fingerprint:
                raise ValueError("Prepared deployment changed during dry-run")
            details.update(projection_fingerprint=fingerprint, rollback_version=expected,
                           worker=cloud.WORKER, url="https://" + cloud.HOST)
            if dry_run:
                print("TCT_CMS_CLOUDFLARE_DRY_RUN " + json.dumps(details, sort_keys=True))
                return details

            # No fence or deployment until all expensive local checks pass.
            _, current, _, current_config = staging_context(w, verify_bytes=False)
            if current != receipt or current_config != config:
                raise ValueError("Hosted staging generation changed during preparation")
            verify_publisher(backend, config, receipt)
            with mirror(backend.snapshot(), work,private_staging=True) as (_, latest_head):
                if latest_head != head:
                    raise ValueError("Approvals changed during preparation; prepare again")
            cloud.require_version(env, expected)
            cloud.access_check()
            journal = stage.private_dir(folder / ("run-" + uuid.uuid4().hex), create=True)
            write_record(journal / "release.json", {**details, "status": "prepared"}, exclusive=True)
            fence = FenceClient(config["url"], config["public_key"], secret)
            try:
                record = acquire(fence, journal, "hotfix", "deploy", head,
                                 details["candidate_commit"], details["candidate_commit"], fingerprint)
                fence.call("check", record)
                cloud.require_version(env, expected)
                cloud.access_check()
                if progress is not None:
                    progress("uploading")
                started=time.monotonic()
                versions = cloud.cli(projection, ["deploy"], env)
                details["timings_seconds"]["wrangler_deploy"]=round(time.monotonic()-started,3)
                if len(versions) != 1:
                    raise ValueError("Deployment outcome unknown")
                new = versions[0]
                if progress is not None:
                    progress("verifying")
                write_record(journal / "release.json", {**details, "status": "submitted", "active_version": new})
                cloud.require_version(env, new)
                try:
                    cloud.access_check(**({"extra_paths":media_paths} if media_paths else {}))
                except (ValueError, OSError, http.client.HTTPException):
                    # Only roll back our own confirmed version, never a third-party change.
                    cloud.require_version(env, new)
                    cloud.cli(projection, ["rollback", expected, "--message",
                                          "Restore reviewed private Worker"], env)
                    cloud.require_version(env, expected)
                    cloud.access_check()
                    fence.call("check", record)
                    write_record(journal / "release.json", {**details, "status": "rolled_back",
                                                           "active_version": expected})
                    finish(fence, journal, record)
                    raise ValueError("Access verification failed; restored prior private version") from None
                fence.call("check", record)
                result = {**details, "status": "verified", "active_version": new,
                          "unauthenticated_access": "blocked-before-and-after",
                          "authenticated_browser_readback": "pending"}
                write_record(journal / "release.json", result)
                finish(fence, journal, record)
            except BaseException:
                if (journal / "publication.json").exists():
                    print("STOP: publication may be held or submitted. Do not retry or delete "
                          "the private journal. Reconcile staging first: " + str(journal),
                          file=sys.stderr, flush=True)
                raise
            print("TCT_CMS_CLOUDFLARE_RELEASE " + json.dumps(result, sort_keys=True))
            return result


def deploy(workspace, expected, *, dry_run=False):
    if not sys.stdin.isatty():
        raise ValueError("Use an interactive terminal for staging credentials")
    w, receipt, editor_key, config = staging_context(workspace, verify_bytes=False)
    auth = Auth(config["url"], config["public_key"], editor_key, receipt["generation"])
    token, _, _ = auth.login(input("Staging CMS email: ").strip(),
                             getpass.getpass("Staging CMS password: "))
    backend = auth.backend(token)
    deployment_token = os.environ.get("CLOUDFLARE_API_TOKEN") or getpass.getpass("Staging Cloudflare API token: ").strip()
    return deploy_with_backend(w, expected, backend, deployment_token, dry_run=dry_run)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--workspace", type=Path, default=stage.DEFAULT_WORKSPACE)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("init")
    q = sub.add_parser("publish")
    q.add_argument("--expected-current", required=True)
    q.add_argument("--dry-run", action="store_true")
    a = p.parse_args()
    try:
        if a.command == "init":
            init(a.workspace)
        else:
            deploy(a.workspace, a.expected_current, dry_run=a.dry_run)
    except (ValueError, OSError, RuntimeError, http.client.HTTPException) as error:
        print("Private staging publication stopped: " + str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

