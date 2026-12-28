"""Publisher-only background release controller for the isolated Codespace.

No durable browser/API token, remote scheduler, production access or implicit
deployment. A reviewed Worker version and ledger head are explicit CAS inputs.
"""
from __future__ import annotations

from contextlib import closing
import http.client
import json
from pathlib import Path
import re
import tempfile
import threading
import traceback

import cloudflare_release as cloud
import hosted_staging as stage
from cms_cloudflare_publish import (staging_approvals, deploy_with_backend,
                                    publisher_dir, staging_context, verify_publisher, change_scope)
from editorial_authority import GENESIS, connect, replay, state
from publication_guard import validate_overlay
from remote_authority import mirror

RUN = re.compile(r"run-[a-f0-9]{32}\Z")


def completed_journals(folder):
    """Recover only fully acknowledged local publication receipts."""
    items = []
    for path in sorted(folder.glob("run-*")):
        if not RUN.fullmatch(path.name):
            raise ValueError("Unexpected private publication journal name")
        stage.private_dir(path)
        if (path / "publication.json").exists():
            raise ValueError("An earlier release may still be held or submitted")
        release = json.loads(stage.read_private(path / "release.json"))
        done = json.loads(stage.read_private(path / "finished.json"))
        if (release.get("status") not in ("verified", "rolled_back")
                or release.get("production_enabled") is not False
                or release.get("worker") != cloud.WORKER
                or release.get("url") != "https://" + cloud.HOST
                or not cloud.UUID.fullmatch(release.get("active_version", ""))
                or not cloud.UUID.fullmatch(release.get("rollback_version", ""))
                or not stage.HASH.fullmatch(release.get("ledger_head", ""))
                or not stage.HASH.fullmatch(release.get("projection_fingerprint", ""))
                or not stage.OID.fullmatch(release.get("candidate_commit", ""))
                or done.get("phase") != "deploy" or done.get("writer") != "hotfix"
                or type(done.get("fence")) is not int or done["fence"] <= 0
                or done.get("head") != release["ledger_head"]
                or done.get("base") != release["candidate_commit"]
                or done.get("candidate") != release["candidate_commit"]
                or done.get("fingerprint") != release["projection_fingerprint"]
                or "token" in done):
            raise ValueError("Private publication journal requires reconciliation")
        items.append((done["fence"], path, release, done))
    if len({item[0] for item in items}) != len(items):
        raise ValueError("Duplicate completed publication fence")
    return sorted(items, key=lambda item: item[0])


def review_queue(active, events, history, version):
    """Separate pending revisions from already deployed authority locks.

    The frozen source does not absorb prior edits, so the full active set is
    still replayed. The queue is a comparison against a verified release,
    never against an attempted or rolled-back deployment.
    """
    releases = [item[2] for item in history if item[2]["status"] == "verified"]
    previous = {}
    if releases:
        last = releases[-1]
        if last["active_version"] != version:
            raise ValueError("Published approval baseline does not match the active Worker")
        target = last["ledger_head"]
        found = target == GENESIS
        if not found:
            for event in events:
                pub = event["publication_id"]
                if event["kind"] in ("approve","create"):
                    previous[pub] = event
                elif event["kind"] in ("release","withdraw_create"):
                    previous.pop(pub, None)
                else:
                    raise ValueError("Unsupported approval event")
                if event["id"] == target:
                    found = True
                    break
        if not found or len(previous) != last["approved_articles"]:
            raise ValueError("Published approval baseline is not in the verified ledger")
    def describe(entry, status):
        if entry.get("kind")=="create":
            return {"slug":entry["slug"],"fields":["new article"],"headline":entry["draft"]["headline"],
                    "draft_id":entry["draft_id"],"status":status}
        return {"slug":entry["slug"],"fields":sorted(entry["locks"]),
                "headline":entry["locks"].get("headline",{}).get("desired",entry["slug"]),
                "status":status}
    pending = [describe(entry,"new" if pub not in previous else "revised")
               for pub,entry in active.items()
               if pub not in previous or entry["id"] != previous[pub]["id"]]
    pending.extend(describe(entry,"withdrawn" if entry["kind"]=="create" else "released") for pub,entry in previous.items() if pub not in active)
    retained = [describe(entry,"published") for pub,entry in active.items()
                if pub in previous and entry["id"] == previous[pub]["id"]]
    return sorted(pending,key=lambda a:a["slug"]), sorted(retained,key=lambda a:a["slug"])


def presentation_refresh_needed(last, generation):
    """Permit one explicitly reviewed rebuild of an older creation release.

    This is a renderer migration, not a new approval; never replay a release
    with the same current contract or from the same frozen generation.
    """
    from article_presentation import CONTRACT
    return bool(last.get("status")=="verified"
                and last.get("readback",{}).get("approved_new_articles",0)>0
                and last.get("source_generation")!=generation
                and last.get("creation_presentation_contract")!=CONTRACT)


class StagingPublisher:
    """A single job at a time. The Cloudflare token stays in process memory."""
    def __init__(self, workspace, token):
        self.workspace, self.receipt, _, self.config = staging_context(workspace, verify_bytes=False)
        self.folder = publisher_dir(self.workspace)
        key = stage.read_private(self.folder / "publication.key").decode("ascii")
        if not stage.HASH.fullmatch(key):
            raise ValueError("Invalid staging publication credential")
        self._token = token
        self.storage = None
        self.retire_previous = None
        cloud.token_env(token)
        cloud.active_version(token)
        cloud.access_check()
        self._lock = threading.Lock()
        self._job = {"status": "idle"}
        self._thread = None

    def _running(self):
        return self._job.get("status") == "running"

    def review(self, backend):
        verify_publisher(backend, self.config, self.receipt)
        with self._lock:
            job = dict(self._job)
            if self._running():
                return job
            if self.retire_previous is not None:
                previous=self.retire_previous;self.retire_previous=None
                try:stage.retire_previous_snapshot(self.workspace,previous)
                except (ValueError,OSError,TypeError,KeyError):
                    print("TCT_STAGING_RETIRE_SKIPPED: retained snapshot checks did not pass; no publication state was removed.",flush=True)
            try:
                history = completed_journals(self.folder)
            except (ValueError, OSError, TypeError, KeyError):
                return {"status": "blocked", "reason": "An earlier publication needs reconciliation. Do not retry or delete its journal."}
            try:
                version = cloud.active_version(self._token)
            except (ValueError, OSError, http.client.HTTPException, KeyError, TypeError):
                return {"status": "blocked", "reason": "Cannot verify the staging Worker. Check the deployment token and restart publishing mode."}
            if history and history[-1][2]["active_version"] != version:
                return {"status": "blocked", "reason": "The active Worker changed outside this publisher. Reconcile the release before retrying."}
            with mirror(backend.snapshot(), self.folder,private_staging=True) as (ledger, head), closing(connect(ledger)) as db:
                verified, active, events = state(db)
                if verified != head:
                    raise ValueError("Approval chain changed during review")
                if not active and not any(e["kind"]=="withdraw_create" for e in events):
                    return {"status": "empty", "reason": "Approve a saved article revision before publishing."}
                try:
                    staging_approvals(active,media_enabled=self.storage is not None,allow_empty=any(e["kind"]=="withdraw_create" for e in events))
                except ValueError:
                    return {"status": "blocked", "reason": "New staging images require the dedicated private media machine and verified media approval. Restart in media-enabled publishing mode."}
                refresh = bool(history and presentation_refresh_needed(history[-1][2], self.receipt["generation"])
                               and history[-1][2]["ledger_head"] == head
                               and any(e.get("kind")=="create" for e in active.values()))
                if history and history[-1][2]["status"] == "verified" and history[-1][2]["ledger_head"] == head and not refresh:
                    released = history[-1][2]
                    return {"status": "current", "version": version, "head": head,
                            "changed_files": released["changed_files"], "count": released["approved_articles"],
                            "change_scope":released.get("change_scope"),
                            "timings_seconds":released.get("timings_seconds"),
                            "gallery_count":released.get("readback",{}).get("approved_gallery_articles",0),
                            "feature_count":released.get("readback",{}).get("approved_feature_articles",0),
                            "media_count":released.get("readback",{}).get("private_media_assets",0),
                            "creation_count":released.get("readback",{}).get("approved_new_articles",0),
                            "url": "https://" + cloud.HOST}
                try:
                    pending, retained = review_queue(active, events, history, version)
                except (ValueError,KeyError,TypeError):
                    return {"status":"blocked","reason":"Cannot verify which approvals are already deployed. Reconcile the publication history before retrying."}
                return {"status": "ready", "head": head, "version": version,
                        "count": len(pending), "articles": pending,
                        "retained_count":len(retained), "retained_articles":retained,
                        "replay_count":len(active),
                        "previous_failed": job.get("status") == "failed", "presentation_refresh":refresh,
                        "url": "https://" + cloud.HOST}

    def audit_scope(self,backend,review):
        """Read-only replay of the deployed approval set, including legacy receipts."""
        verify_publisher(backend,self.config,self.receipt)
        if review.get("status")!="current":raise ValueError("Review a completed release first")
        with self._lock:
            if self._running():raise ValueError("A staging publication is running")
            history=completed_journals(self.folder)
            if not history:raise ValueError("Missing completed release")
            last=history[-1][2]
            if (last["status"]!="verified" or last["ledger_head"]!=review.get("head")
                    or last["active_version"]!=review.get("version")
                    or cloud.active_version(self._token)!=last["active_version"]):
                raise ValueError("Completed release changed; review again")
            _,receipt,_,config=staging_context(self.workspace)
            if receipt!=self.receipt or config!=self.config:raise ValueError("Frozen source changed")
            with tempfile.TemporaryDirectory(prefix="scope-audit-",dir=self.folder) as tmp:
                w=Path(tmp)
                with mirror(backend.snapshot(),w,private_staging=True) as (ledger,head),closing(connect(ledger)) as db:
                    verified,active,events=state(db)
                    if verified!=head or head!=last["ledger_head"]:
                        raise ValueError("Approval head changed during audit")
                    slugs,_=staging_approvals(active,media_enabled=self.storage is not None,allow_empty=any(e["kind"]=="withdraw_create" for e in events))
                    if any(e.get("kind")=="create" for e in active.values()):
                        raise ValueError("Creation release scope must be present in its verified release receipt")
                    overlay=w/"overlay"
                    replay(self.workspace/"source",db,overlay,public_presentation=True,private_staging=True,exclude_creations=any(e["kind"]=="withdraw_create" for e in events))
                    manifest=validate_overlay(self.workspace/"source",overlay,head,private_staging=True)
                    if (len(manifest["files"])!=last["changed_files"]
                            or len(slugs)!=last["approved_articles"]):
                        raise ValueError("Replayed scope differs from the completed publication receipt")
                    scope=change_scope(manifest,slugs)
                with mirror(backend.snapshot(),w,private_staging=True) as (_,current_head):
                    if current_head!=last["ledger_head"]:raise ValueError("Approval head changed during audit")
            if completed_journals(self.folder)!=history or cloud.active_version(self._token)!=last["active_version"]:
                raise ValueError("Release changed during audit")
            return scope

    def start(self, backend, review):
        verify_publisher(backend, self.config, self.receipt)
        head, version = review.get("head"), review.get("version")
        if (review.get("status") != "ready" or not isinstance(head, str)
                or not stage.HASH.fullmatch(head) or not isinstance(version, str)
                or not cloud.UUID.fullmatch(version)):
            raise ValueError("Review the expected staging release before publishing")
        with self._lock:
            if self._running():
                raise ValueError("A staging publication is already running")
            history = completed_journals(self.folder)
            if history:
                last = history[-1][2]
                same_head = last["status"] == "verified" and last["ledger_head"] == head
                refresh = review.get("presentation_refresh") is True and presentation_refresh_needed(last,self.receipt["generation"])
                if last["active_version"] != version or (same_head and not refresh) or (review.get("presentation_refresh") is True and not (same_head and refresh)):
                    raise ValueError("Staging publication changed since review")
            self._job = {"status": "running", "phase": "preparing"}
            thread = threading.Thread(target=self._run, args=(backend, head, version),
                                      name="tct-private-staging-publish", daemon=True)
            self._thread = thread
            try:
                thread.start()
            except BaseException:
                self._job = {"status": "failed", "phase": "startup"}
                self._thread = None
                raise

    def _progress(self, phase):
        with self._lock:
            if self._running():
                self._job = {"status": "running", "phase": phase}

    def _run(self, backend, head, version):
        try:
            result = deploy_with_backend(self.workspace, version, backend, self._token,
                                         expected_head=head, progress=self._progress,storage=self.storage)
            if result.get("status") != "verified" or result.get("ledger_head") != head:
                raise ValueError("Publication acknowledgement was not verified")
            with self._lock:
                self._job = {"status": "complete", "version": result["active_version"]}
        except BaseException as error:
            # No exception text, credentials, draft content or upstream body in
            # browser or terminal diagnostics. The release journal is authoritative.
            frames = traceback.extract_tb(error.__traceback__)
            locations = " > ".join(f"{Path(frame.filename).name}:{frame.lineno}:{frame.name}"
                                    for frame in frames[-8:])
            print("TCT_STAGING_PUBLISH_FAILED", type(error).__name__, locations, flush=True)
            with self._lock:
                self._job = {"status": "failed", "phase": self._job.get("phase", "unknown")}
