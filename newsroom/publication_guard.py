"""Opt-in fail-closed publication boundary for the existing generator/renderer.

Only hosted publisher jobs use this module. Tests supply an isolated bare Git
origin and an in-memory fence; normal production remains disabled by default.
"""
from __future__ import annotations
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile

from content_contract import sha, canonical_json
from editorial_authority import connect, replay, verify_replay
from engine_shadow import delta, snapshot_fingerprint, create_receipt
from publish_transaction import (git, git_text, oid, parents, materialize,
    project_tree, permitted, private, hash_id)
from publish_plan import safe_path
from remote_authority import Remote, mirror, URL, HEX, jwt_role, NoRedirect
from urllib.request import build_opener, ProxyHandler
from stage_publish import STAGE_ORIGIN
from public_artifact import build as build_artifact, verify as verify_artifact


class GuardError(ValueError):
    pass


class FenceClient(Remote):
    """Fixed, independently scoped RPC, never receives a service-role key."""
    def __init__(self, url, public_key, key, opener=None):
        if not isinstance(url,str) or not URL.fullmatch(url):
            raise GuardError("Invalid publication project")
        if not public_key or not (public_key.startswith("sb_publishable_") or jwt_role(public_key)=="anon"):
            raise GuardError("Invalid public project key")
        if not HEX.fullmatch(key or ""):
            raise GuardError("Missing scoped publication credential")
        self._url=url
        self._headers={"apikey":public_key}
        if jwt_role(public_key)=="anon":self._headers["Authorization"]="Bearer "+public_key
        self._opener=opener or build_opener(ProxyHandler({}),NoRedirect())
        self._key=key

    def snapshot(self):raise GuardError("Publication fence cannot read drafts")
    def append(self,*a,**kw):raise GuardError("Publication fence cannot append approvals")

    def call(self,action,record):
        data={"p_key":self._key,"p_action":action,**{"p_"+k:v for k,v in record.items()}}
        result=self._post("/rest/v1/rpc/tct_newsroom_publication_fence",data)
        if (not isinstance(result,dict) or result.get("status")!=("finished" if action=="finish" else "held")
            or type(result.get("fence")) is not int or result["fence"]<=0
            or (action!="acquire" and result["fence"]!=record["fence"])
            or result.get("head")!=record["head"] or result.get("fingerprint")!=record["fingerprint"]):
            raise GuardError("Unverified publication acknowledgement")
        return result


def private_dir(root,directory):
    path=private(directory)
    if path.is_relative_to(root) or root.is_relative_to(path):
        raise GuardError("Publication journal must be outside checkout")
    path.mkdir(mode=0o700,parents=True,exist_ok=True)
    if path.stat().st_mode & 0o077:raise GuardError("Publication journal must be private (0700)")
    return path


def local(root,*args):
    return git_text(root,*args,bare=False)


def external_git(root,*args):
    # This is the existing publisher's configured origin and credentials.
    # No remote input from a draft and no captured Git output in public logs.
    env=dict(os.environ,GIT_TERMINAL_PROMPT="0",GIT_NO_REPLACE_OBJECTS="1")
    out=subprocess.run(["git","-C",str(root),*args],env=env,capture_output=True,timeout=120)
    if out.returncode:raise GuardError("Git publication result uncertain or rejected; reconcile before retry")
    return out.stdout.decode().strip()


def remote_main(root):
    out=external_git(root,"ls-remote","--exit-code","origin","refs/heads/main").split()
    if len(out)!=2 or out[1]!="refs/heads/main":raise GuardError("Cannot verify main tip")
    return oid(out[0])


def validate_overlay(snapshot,overlay,head,*,private_staging=False):
    manifest=verify_replay(overlay)
    if manifest["ledger_head"]!=head or manifest["diagnostics"]:
        raise GuardError("Unmapped editorial references or changed head require review")
    for item in manifest["files"]:
        rel=item["path"]; old=safe_path(snapshot,rel); new=safe_path(overlay,"rendered/"+rel)
        if (not permitted(rel) or old.is_symlink() or not old.is_file() or sha(old.read_bytes())!=item["before_sha256"] or STAGE_ORIGIN.encode() in new.read_bytes()
                or not private_staging and b"https://tct-newsroom-staging.anjrued123.workers.dev/images/newsroom-private/" in new.read_bytes()):
            raise GuardError("Unapproved overlay path or baseline")
    return manifest


def reconcile(snapshot,db,work,head):
    overlay=work/"overlay"
    replay(snapshot,db,overlay,public_presentation=True)
    return overlay,validate_overlay(snapshot,overlay,head)


def apply_overlay(root,overlay,manifest):
    # Validate all paths first; the caller never publishes a partial candidate.
    for item in manifest["files"]:
        p=safe_path(root,item["path"]);data=safe_path(overlay,"rendered/"+item["path"]).read_bytes()
        if sha(p.read_bytes())!=item["before_sha256"] or sha(data)!=item["after_sha256"]:
            raise GuardError("Candidate changed during reconciliation")
    for item in manifest["files"]:
        p=safe_path(root,item["path"]);data=safe_path(overlay,"rendered/"+item["path"]).read_bytes()
        fd,tmp=tempfile.mkstemp(prefix=".tct-publication-",dir=p.parent)
        try:
            with os.fdopen(fd,"wb") as handle:handle.write(data)
            os.chmod(tmp,p.stat().st_mode & 0o777)
            os.replace(tmp,p)
        finally:
            if os.path.exists(tmp):os.unlink(tmp)


def confirm_aligned(snapshot,db,work,head,*,private_staging=False,exclude_creations=False):
    overlay=work/"confirm"
    replay(snapshot,db,overlay,public_presentation=True,private_staging=private_staging,exclude_creations=exclude_creations)
    m=validate_overlay(snapshot,overlay,head,private_staging=private_staging)
    if m["files"]:raise GuardError("Reconciliation did not converge")


def write_record(path,record,exclusive=False):
    if exclusive:
        fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,"w") as f:f.write(canonical_json(record));f.flush();os.fsync(f.fileno())
    else:
        fd,tmp=tempfile.mkstemp(prefix=".fence-",dir=path.parent)
        with os.fdopen(fd,"w") as f:f.write(canonical_json(record));f.flush();os.fsync(f.fileno())
        os.replace(tmp,path)


def acquire(client,directory,writer,phase,head,base,candidate,fingerprint):
    path=directory/"publication.json"
    record={"token":secrets.token_hex(32),"fence":0,"writer":writer,"phase":phase,
            "head":hash_id(head),"base":oid(base),"candidate":oid(candidate),"fingerprint":hash_id(fingerprint)}
    # Persist before request; ambiguous acquires must not be retried blindly.
    write_record(path,record,exclusive=True)
    ack=client.call("acquire",record)
    record["fence"]=ack["fence"];write_record(path,record)
    return record


def get_record(directory,writer,phase):
    path=directory/"publication.json"
    if path.is_symlink() or path.stat().st_mode & 0o077:raise GuardError("Insecure publication journal")
    r=json.loads(path.read_text())
    if r["writer"]!=writer or r["phase"]!=phase or type(r["fence"]) is not int or r["fence"]<=0:raise GuardError("Invalid publication journal")
    return r


def finish(client,directory,record):
    client.call("finish",record)
    # Private journal does not contain approval content. Retain completed
    # identity outside checkout without retaining the per-run secret.
    write_record(directory/"finished.json",{k:v for k,v in record.items() if k!="token"})
    (directory/"publication.json").unlink()


def prepare_push(root,db,work,head,writer):
    if local(root,"status","--porcelain","--untracked-files=all"):
        raise GuardError("Generated candidate must be committed and clean")
    repo=Path(local(root,"rev-parse","--absolute-git-dir"))
    candidate=oid(local(root,"rev-parse","HEAD"));base=oid(local(root,"rev-parse","refs/remotes/origin/main"))
    if remote_main(root)!=base or (candidate!=base and parents(repo,candidate)!=[base]):
        raise GuardError("Generated candidate is not based on current main")
    _,review=delta(repo,base,candidate,writer)
    if review:raise GuardError("Generated delta contains unreviewed paths")
    snapshot=work/"source";files=materialize(repo,candidate,snapshot)
    overlay,m=reconcile(snapshot,db,work,head)
    tree,_=project_tree(repo,candidate,snapshot,files,overlay,work/"index")
    result=candidate
    if m["files"]:
        # Build one direct child rather than a second parent/merge or a force
        # replacement of main. Only the verified replay can alter the tree.
        result=oid(git_text(repo,"commit-tree",tree,"-p",base,data=b"TCT generated update with reviewed editorial authority\n"))
        final=work/"final";materialize(repo,result,final)
        confirm_aligned(final,db,work,head)
    else:final=snapshot
    fingerprint=snapshot_fingerprint(final)[0]
    if local(root,"rev-parse","HEAD")!=candidate or remote_main(root)!=base:
        raise GuardError("Candidate/main changed during reconciliation")
    return base,result,fingerprint


def push(root,reader,client,directory,writer):
    with tempfile.TemporaryDirectory(prefix="push-",dir=directory) as tmp:
        with mirror(reader.snapshot(),directory) as (ledger,head):
            with closing(connect(ledger)) as db:
                base,candidate,fingerprint=prepare_push(root,db,Path(tmp),head,writer)
            record=acquire(client,directory,writer,"push",head,base,candidate,fingerprint)
            client.call("check",record)
            if remote_main(root)!=base:raise GuardError("Main changed after fence; reconciliation required")
            if candidate!=base:
                # Exact remote-base CAS, and only the verified child of base.
                # No arbitrary force push or non-fast-forward candidate.
                external_git(root,"push","--force-with-lease=refs/heads/main:"+base,"origin",candidate+":refs/heads/main")
                if remote_main(root)!=candidate:raise GuardError("Pushed commit not confirmed")
            finish(client,directory,record)
            return candidate!=base


def deploy_fingerprint(root,artifact_bundle):
    # Bind the exact public stage (all file types) as well as the prior
    # editorial surface contract, including non-public authority evidence.
    try:
        m=verify_artifact(root,artifact_bundle)
    except (ValueError,OSError,subprocess.SubprocessError) as exc:
        raise GuardError("Public artifact manifest or source changed") from exc
    return sha(canonical_json({"rendered":snapshot_fingerprint(root)[0],
                               "public_artifact":m["fingerprint"]}).encode())


def begin_deploy(root,reader,client,directory,writer,artifact_bundle):
    base=oid(local(root,"rev-parse","HEAD"))
    if remote_main(root)!=base:raise GuardError("Rendered checkout is no longer main")
    with tempfile.TemporaryDirectory(prefix="deploy-",dir=directory) as tmp:
        with mirror(reader.snapshot(),directory) as (ledger,head):
            with closing(connect(ledger)) as db:
                work=Path(tmp);overlay,m=reconcile(root,db,work,head)
                apply_overlay(root,overlay,m)
                confirm_aligned(root,db,work,head)
                build_artifact(root,artifact_bundle)
                fingerprint=deploy_fingerprint(root,artifact_bundle)
            if local(root,"rev-parse","HEAD")!=base or remote_main(root)!=base:
                raise GuardError("Rendered checkout changed")
            record=acquire(client,directory,writer,"deploy",head,base,base,fingerprint)
    check_deploy(root,client,directory,writer,artifact_bundle)
    return record


def check_deploy(root,client,directory,writer,artifact_bundle):
    r=get_record(directory,writer,"deploy")
    if (local(root,"rev-parse","HEAD")!=r["candidate"] or remote_main(root)!=r["base"]
        or deploy_fingerprint(root,artifact_bundle)!=r["fingerprint"]):
        raise GuardError("Render/main changed after fence; publication blocked")
    # Artifact verification can take time on the full archive. Recheck the
    # Git tip after hashing, not only before. A privileged non-participant
    # still requires the separate all-writer protection gate.
    if local(root,"rev-parse","HEAD")!=r["candidate"] or remote_main(root)!=r["base"]:
        raise GuardError("Main advanced during artifact verification")
    client.call("check",r)
    return r


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=("push","begin-deploy","check-deploy","finish-deploy"))
    p.add_argument("writer",choices=("news","events","hotfix"))
    p.add_argument("--root",type=Path,default=Path.cwd())
    a=p.parse_args();directory=None
    try:
        root=a.root.resolve();directory=private_dir(root,os.environ["TCT_NEWSROOM_PUBLICATION_DIR"])
        client=FenceClient(os.environ.get("TCT_NEWSROOM_SUPABASE_URL"),os.environ.get("TCT_NEWSROOM_SUPABASE_PUBLIC_KEY"),os.environ.get("TCT_NEWSROOM_PUBLICATION_KEY"))
        artifact_bundle=None if a.action=="push" else Path(os.environ["TCT_PUBLIC_ARTIFACT_BUNDLE"])
        if a.action in ("push","begin-deploy"):
            reader=Remote.from_env(engine=True)
            if a.action=="push":push(root,reader,client,directory,a.writer)
            else:begin_deploy(root,reader,client,directory,a.writer,artifact_bundle)
        else:
            r=check_deploy(root,client,directory,a.writer,artifact_bundle)
            if a.action=="finish-deploy":finish(client,directory,r)
        print("TCT_NEWSROOM_PUBLICATION "+a.action+" verified",flush=True)
        return 0
    except Exception as exc:
        if directory is not None:
            try:create_receipt(directory,{"mode":"publication_guard","action":a.action,"writer":a.writer,"status":"blocked","private_detail":str(exc)[:500]})
            except Exception:pass
        # No paths, draft content, tokens or upstream response in public logs.
        print("TCT_NEWSROOM_PUBLICATION blocked; inspect private journal and shared fence before retrying",flush=True)
        return 2

if __name__=="__main__":raise SystemExit(main())

