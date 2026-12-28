"""Atomic, recoverable Git publication transactions in a dedicated LOCAL preview.

No origin push, production checkout write, deployment, CDN call, or workflow hook.
The sole publication pointer is refs/heads/newsroom-preview in a private bare
repository. The working tree and the approval ledger are never committed.
"""
from __future__ import annotations
import argparse
from contextlib import closing,contextmanager
from datetime import datetime,timezone
import json
import os
from pathlib import Path,PurePosixPath
import re
import shutil
import sqlite3
import subprocess
import tempfile
import uuid

from content_contract import sha
from editorial_authority import connect,state,replay,verify_replay,DEFAULT_LEDGER
from publish_plan import SKIP,MAX_FILES,MAX_SCAN_BYTES,scan_surfaces,safe_path
from stage_publish import AUTHORITY,PROTECTED,OVERRIDES,STAGE_ORIGIN,json_bytes
from public_reference_projection import INDEXES, verify_index_delta
from stage_copy import CONTENT_LEDGER

REF="refs/heads/newsroom-preview"
MARKER="tct-private-preview.json"
JOURNALS="tct-transactions"
VERSION=1
OID=re.compile(r"[0-9a-f]{40}\Z")
HASH=re.compile(r"[0-9a-f]{64}\Z")
TXID=re.compile(r"[0-9a-f]{32}\Z")
EXACT={"archive.json","data.json",AUTHORITY,"feed.xml","rss.xml"} | INDEXES


def private(path):
    p=Path(path).expanduser().resolve()
    for parent in (p,*p.parents):
        if parent.name==".git" or (parent/".git").exists() or ((parent/"archive.json").is_file() and (parent/"articles").is_dir()):
            raise ValueError("Private transaction storage must be outside website/worktree directories")
    return p


def oid(value):
    if not isinstance(value,str) or not OID.fullmatch(value):raise ValueError("Use an exact 40-character Git commit SHA")
    return value


def hash_id(value):
    if not isinstance(value,str) or not HASH.fullmatch(value):raise ValueError("Use an exact 64-character ledger or confirmation SHA-256")
    return value


def git_env(index=None):
    # Do not inherit repository selection, redirectors, credentials, config
    # injection, hooks, or a lazy-fetch promise. All Git transport is local.
    env={k:v for k,v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1",GIT_CONFIG_GLOBAL=os.devnull,
               GIT_ALLOW_PROTOCOL="file",GIT_NO_LAZY_FETCH="1",GIT_TERMINAL_PROMPT="0",
               GIT_AUTHOR_NAME="TCT Private Preview",GIT_AUTHOR_EMAIL="preview@treasurecoast.today",
               GIT_COMMITTER_NAME="TCT Private Preview",GIT_COMMITTER_EMAIL="preview@treasurecoast.today",
               GIT_NO_REPLACE_OBJECTS="1")
    if index is not None:env["GIT_INDEX_FILE"]=str(index)
    return env


def git_cmd(repo,*args,bare=True):
    return ["git","-c","core.hooksPath="+os.devnull,"-c","core.fsync=all",
            *(["--git-dir="+str(repo)] if bare else ["-C",str(repo)]),*args]


def git(repo,*args,data=None,index=None,check=True,bare=True):
    result=subprocess.run(git_cmd(repo,*args,bare=bare),input=data,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                          env=git_env(index),timeout=180)
    if check and result.returncode:
        # No remote URLs, arbitrary subprocess output, or credentials in receipts.
        raise ValueError("Local Git "+args[0]+" failed (exit "+str(result.returncode)+")")
    return result.stdout if check else result


def git_text(repo,*args,**kwargs):
    return git(repo,*args,**kwargs).decode("utf-8").strip()


def commit_id(repo,commit):
    commit=oid(commit)
    if git_text(repo,"rev-parse","--verify",commit+"^{commit}")!=commit:
        raise ValueError("Git object is not the requested commit")
    return commit


def parents(repo,commit):
    raw=git_text(repo,"cat-file","-p",commit)
    return [line[7:] for line in raw.split("\n\n",1)[0].splitlines() if line.startswith("parent ")]


def tree_id(repo,commit):
    return git_text(repo,"rev-parse",commit+"^{tree}")


def git_source(source):
    p=Path(source).expanduser().resolve()
    if not p.is_dir():raise ValueError("Choose a local Git source repository")
    if git_text(p,"rev-parse","--is-bare-repository",bare=False) not in ("true","false"):
        raise ValueError("Source is not a Git repository")
    return p


def read_marker(repo):
    repo=private(repo)
    try:m=json.loads((repo/MARKER).read_bytes())
    except (OSError,ValueError):raise ValueError("Choose a dedicated local newsroom preview initialized by this tool") from None
    if (m.get("version")!=VERSION or m.get("mode")!="offline_private_preview" or m.get("production_enabled") is not False or
        not TXID.fullmatch(m.get("id","")) or m.get("ref")!=REF or
        git_text(repo,"rev-parse","--is-bare-repository")!="true" or
        git_text(repo,"remote") or (repo/"objects/info/alternates").exists() or
        git(repo,"symbolic-ref","-q",REF,check=False).returncode==0 or
        not (repo/JOURNALS).is_dir() or (repo/JOURNALS).is_symlink()):
        raise ValueError("Preview must be a dedicated bare repository without remotes or alternate object stores")
    return repo,m


def current(repo):
    return commit_id(repo,git_text(repo,"rev-parse","--verify",REF))


def local_fetch(repo,source,commit,*,seed=False):
    source=git_source(source);commit=oid(commit)
    if git_text(source,"rev-parse","--verify",commit+"^{commit}",bare=False)!=commit:
        raise ValueError("Source commit is not available locally")
    git(repo,"fetch","--no-tags","--no-write-fetch-head","--update-shallow",*(["--depth=1"] if seed else []),
        "--",str(source),commit)
    return commit_id(repo,commit)


def initialize(destination,source,commit):
    dest=private(destination);source=git_source(source);commit=oid(commit)
    if dest.exists() or dest.is_relative_to(source) or source.is_relative_to(dest):
        raise ValueError("Choose a NEW private repository separate from the source")
    dest.parent.mkdir(parents=True,exist_ok=True)
    tmp=Path(tempfile.mkdtemp(prefix=".tct-preview-",dir=dest.parent))
    try:
        # Explicit SHA-1 matches TCT's repository. Never configure a remote.
        git(tmp,"init","--bare","--object-format=sha1","--initial-branch=newsroom-preview",bare=False)
        selected=local_fetch(tmp,source,commit,seed=True)
        git(tmp,"update-ref","--no-deref",REF,selected,"0"*40)
        (tmp/JOURNALS).mkdir(mode=0o700)
        (tmp/MARKER).write_bytes(json_bytes({"version":VERSION,"mode":"offline_private_preview",
                    "id":uuid.uuid4().hex,"ref":REF,"production_enabled":False}))
        if dest.exists():raise ValueError("Preview destination already exists")
        tmp.rename(dest)
        return {"repository":str(dest),"tip":selected,"mode":"offline_private_preview","production_enabled":False}
    except BaseException:
        shutil.rmtree(tmp,ignore_errors=True);raise


def import_candidate(repo,source,commit,expected_tip):
    repo,_=read_marker(repo);expected_tip=oid(expected_tip)
    if current(repo)!=expected_tip:raise ValueError("Preview tip moved; rebuild from the current snapshot")
    candidate=local_fetch(repo,source,commit)
    if parents(repo,candidate)!=[expected_tip]:
        raise ValueError("Engine candidate must be a single direct child of the current publication tip")
    if current(repo)!=expected_tip:raise ValueError("Preview tip moved during candidate import")
    return {"candidate":candidate,"base":expected_tip,"tip_unchanged":True}


def selected_path(path):
    p=PurePosixPath(path)
    return (not p.is_absolute() and ".." not in p.parts and all(not x.startswith(".") for x in p.parts)
            and not set(p.parts[:-1])&SKIP and p.suffix in (".html",".json",".xml"))


def inventory(repo,commit):
    result={}
    for line in git(repo,"ls-tree","-rz","--full-tree",commit).split(b"\0"):
        if not line:continue
        head,raw=line.split(b"\t",1);mode,kind,obj=head.decode("ascii").split()
        try:path=raw.decode("utf-8")
        except UnicodeDecodeError:raise ValueError("Git tree contains non-UTF-8 path") from None
        if not selected_path(path):continue
        if mode not in ("100644","100755") or kind!="blob":raise ValueError("Generated snapshot contains a non-regular file: "+path)
        if path in result:raise ValueError("Duplicate snapshot path")
        result[path]=(mode,oid(obj))
    if len(result)>MAX_FILES:raise ValueError("Generated snapshot exceeds scan file limit")
    return result


def materialize(repo,source,dest):
    files=inventory(repo,source);dest.mkdir(mode=0o700)
    count=0
    with subprocess.Popen(git_cmd(repo,"cat-file","--batch"),stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL,env=git_env()) as process:
        try:
            for rel,(_,obj) in files.items():
                process.stdin.write((obj+"\n").encode());process.stdin.flush()
                header=process.stdout.readline().decode("ascii").strip().split()
                if len(header)!=3 or header[:2]!=[obj,"blob"]:raise ValueError("Snapshot object unavailable locally: "+rel)
                size=int(header[2]);count+=size
                if size<0 or count>MAX_SCAN_BYTES:raise ValueError("Generated snapshot exceeds scan byte limit")
                data=process.stdout.read(size)
                if len(data)!=size or process.stdout.read(1)!=b"\n":raise ValueError("Incomplete snapshot object")
                p=safe_path(dest,rel);p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
        finally:
            process.stdin.close()
            if process.poll() is None:process.wait(timeout=15)
        if process.returncode:raise ValueError("Could not read all local snapshot objects")
    scan=scan_surfaces(dest,"_newsroom_transaction_","")
    if scan["errors"] or scan["truncated"] or set(scan["hashes"])!=set(files):
        raise ValueError("Private Git snapshot does not match the publication scanner")
    if "archive.json" not in files or not (dest/"articles").is_dir():raise ValueError("Source is not a TCT publication snapshot")
    return files


def permitted(rel):
    # Only already-existing rendered page/feed/selected data surfaces. Never
    # private authority, workflow, source, editorial registries or scripts.
    return selected_path(rel) and (rel in EXACT or rel.endswith(".html") or
        rel.endswith("/feed.xml")) and rel not in PROTECTED|{CONTENT_LEDGER,OVERRIDES}


def project_tree(repo,candidate,snapshot,files,overlay,index):
    m=verify_replay(overlay);git(repo,"read-tree",candidate,index=index)
    records=[]
    for item in m["files"]:
        rel=item["path"]
        if not permitted(rel) or rel not in files:raise ValueError("Replay attempted to change a non-publication path: "+rel)
        old=safe_path(snapshot,rel).read_bytes()
        new=safe_path(overlay,"rendered/"+rel).read_bytes()
        if sha(old)!=item["before_sha256"] or STAGE_ORIGIN.encode() in new:
            raise ValueError("Invalid publication baseline or reserved stage URL: "+rel)
        if rel in INDEXES:
            verify_index_delta(rel,json.loads(old),json.loads(new),m["approvals"])
        mode,old_oid=files[rel];blob=oid(git_text(repo,"hash-object","-w","--no-filters","--stdin",data=new))
        if old_oid==blob:raise ValueError("Replay contains an unchanged file")
        records.append(f"{mode} {blob}\t{rel}\0".encode())
    if records:git(repo,"update-index","-z","--index-info",data=b"".join(records),index=index)
    tree=oid(git_text(repo,"write-tree",index=index))
    changed={x.decode("utf-8") for x in git(repo,"diff-tree","--no-commit-id","--name-only","-r","-z",candidate,tree).split(b"\0") if x}
    if changed!={x["path"] for x in m["files"]}:raise ValueError("Prepared Git tree differs outside verified replay")
    return tree,m


def build(repo,db,candidate,work,*,allow_simulated=False):
    snapshot=work/"snapshot";files=materialize(repo,candidate,snapshot)
    overlay=work/"replay"
    replay(snapshot,db,overlay,allow_simulated=allow_simulated,public_presentation=True)
    tree,m=project_tree(repo,candidate,snapshot,files,overlay,work/"private-index")
    return tree,m,overlay


def tx_dir(repo,ident):
    if not isinstance(ident,str) or not TXID.fullmatch(ident):raise ValueError("Invalid transaction ID")
    path=repo/JOURNALS/ident
    if path.is_symlink():raise ValueError("Transaction journal symlink refused")
    return path


def sync_directory(path):
    # POSIX supports directory fsync; Windows does not expose it through
    # os.open. Full power-loss guarantees depend on the local filesystem.
    if os.name!="nt":
        fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(fd)
        finally:os.close(fd)


def sync_journal(path):
    for base,dirs,files in os.walk(path,topdown=False):
        for name in files:
            with open(Path(base)/name,"rb") as handle:os.fsync(handle.fileno())
        sync_directory(Path(base))


def manifest_digest(path):
    return sha((path/"transaction.json").read_bytes())


def prepare(repo,db,expected_tip,expected_head,*,candidate=None,allow_simulated=False):
    repo,marker=read_marker(repo);expected_tip=oid(expected_tip);expected_head=hash_id(expected_head)
    if current(repo)!=expected_tip:raise ValueError("Preview tip moved; review a fresh transaction")
    if state(db)[0]!=expected_head:raise ValueError("Approval ledger changed; review current approval head")
    candidate=commit_id(repo,candidate or expected_tip)
    if candidate!=expected_tip and parents(repo,candidate)!=[expected_tip]:
        raise ValueError("Engine candidate is not a direct child of the expected publication tip")
    ident=uuid.uuid4().hex;destination=tx_dir(repo,ident)
    with tempfile.TemporaryDirectory(prefix=".prepare-",dir=repo/JOURNALS) as work:
        work=Path(work)
        tree,m,overlay=build(repo,db,candidate,work,allow_simulated=allow_simulated)
        if m["ledger_head"]!=expected_head or state(db)[0]!=expected_head or current(repo)!=expected_tip:
            raise ValueError("Publication tip or approval ledger moved during preparation")
        no_change=(candidate==expected_tip and tree==tree_id(repo,expected_tip))
        result=expected_tip if no_change else oid(git_text(repo,"commit-tree",tree,"-p",candidate,
              data=("TCT private publication transaction "+ident+"\n").encode()))
        journal=work/"journal";journal.mkdir(mode=0o700);overlay.rename(journal/"replay")
        manifest={"version":VERSION,"mode":"offline_private_preview","production_enabled":False,
            "id":ident,"repository_id":marker["id"],"base":expected_tip,"candidate":candidate,"result":result,"tree":tree,
            "ledger_head":expected_head,"replay_digest":sha((journal/"replay/replay.json").read_bytes()),
            "changed_files":len(m["files"]),"diagnostics":len(m["diagnostics"]),"scan_files":m["files_scanned"],
            "no_change":no_change,"simulated_media":any(r.get("mode")!="bunny_verified" for e in state(db)[1].values() for r in e.get("receipts",[])),
            "created_at":datetime.now(timezone.utc).isoformat()}
        (journal/"transaction.json").write_bytes(json_bytes(manifest));sync_journal(journal)
        journal.rename(destination);sync_directory(repo/JOURNALS)
    return dict(manifest,confirmation=manifest_digest(destination))


def load_transaction(repo,ident):
    repo,marker=read_marker(repo);path=tx_dir(repo,ident)
    m=json.loads((path/"transaction.json").read_bytes())
    if (m.get("version")!=VERSION or m.get("mode")!="offline_private_preview" or m.get("production_enabled") is not False
        or m.get("id")!=ident or m.get("repository_id")!=marker["id"]):
        raise ValueError("Journal identity or private scope mismatch")
    for key in ("base","candidate","result"):commit_id(repo,m[key])
    oid(m["tree"]);hash_id(m["ledger_head"])
    if m["candidate"]!=m["base"] and parents(repo,m["candidate"])!=[m["base"]]:raise ValueError("Journal candidate ancestry mismatch")
    if m["no_change"]:
        if not m["base"]==m["candidate"]==m["result"] or m["tree"]!=tree_id(repo,m["base"]):raise ValueError("Invalid no-change transaction")
    elif parents(repo,m["result"])!=[m["candidate"]] or tree_id(repo,m["result"])!=m["tree"] or git_text(repo,"show","-s","--format=%s",m["result"])!="TCT private publication transaction "+ident:
        raise ValueError("Prepared result commit does not match journal")
    overlay=path/"replay";r=verify_replay(overlay)
    if (sha((overlay/"replay.json").read_bytes())!=m["replay_digest"] or r["ledger_head"]!=m["ledger_head"] or
        len(r["files"])!=m["changed_files"] or len(r["diagnostics"])!=m["diagnostics"] or r["files_scanned"]!=m["scan_files"]):
        raise ValueError("Journal replay evidence mismatch")
    return repo,path,m


def classify(repo,m):
    tip=current(repo)
    if m["no_change"]:return ("no_change" if tip==m["base"] else "stale"),tip
    if tip==m["result"]:return "committed",tip
    ancestry=git(repo,"merge-base","--is-ancestor",m["result"],tip,check=False).returncode
    if ancestry==0:return "committed_then_advanced",tip
    if ancestry!=1:raise ValueError("Unable to establish transaction ancestry")
    if tip==m["base"]:return "prepared",tip
    return "stale",tip


def status(repo,ident):
    repo,path,m=load_transaction(repo,ident);state_,tip=classify(repo,m)
    return dict(m,status=state_,tip=tip,confirmation=manifest_digest(path))


@contextmanager
def locked_ledger(path):
    # BEGIN IMMEDIATE is the same lock used by approve/release. Never create a
    # ledger, and keep the write lock only while verifying and moving the ref.
    p=private(path)
    if not p.is_file():raise ValueError("Existing private approval ledger is required")
    db=sqlite3.connect(p.as_uri()+"?mode=rw",uri=True,timeout=10)
    try:
        db.execute("BEGIN IMMEDIATE")
        yield db
    finally:
        db.rollback();db.close()


def commit(repo,ledger,ident,confirmation,*,allow_simulated=False,before_cas=None):
    repo,path,m=load_transaction(repo,ident)
    if hash_id(confirmation)!=manifest_digest(path):raise ValueError("Confirm the exact reviewed publication transaction digest")
    if m["simulated_media"] and not allow_simulated:raise ValueError("Simulated media is not eligible for ordinary publication transactions")
    current_state,tip=classify(repo,m)
    # Recovery requires no destructive repair: the single Git ref is truth,
    # and the unique result commit proves the CAS even after lost acknowledgement.
    if current_state in ("committed","committed_then_advanced"):return dict(m,status=current_state,tip=tip,recovered=True)
    if current_state=="stale":raise ValueError("Preview tip moved; prepare again from the latest snapshot")
    with locked_ledger(ledger) as db:
        if state(db)[0]!=m["ledger_head"]:raise ValueError("Approval ledger changed; prepare again")
        now,tip=classify(repo,m)
        if now in ("committed","committed_then_advanced"):return dict(m,status=now,tip=tip,recovered=True)
        if now=="stale":raise ValueError("Preview tip moved; prepare again")
        with tempfile.TemporaryDirectory(prefix=".recheck-",dir=repo/JOURNALS) as w:
            tree,rm,overlay=build(repo,db,m["candidate"],Path(w),allow_simulated=allow_simulated)
            if tree!=m["tree"] or sha((overlay/"replay.json").read_bytes())!=m["replay_digest"]:
                raise ValueError("Recomputed publication differs from reviewed transaction")
            if manifest_digest(path)!=confirmation:raise ValueError("Journal changed during confirmation")
            if m["no_change"]:
                if current(repo)!=m["base"]:raise ValueError("Publication tip moved during verification")
                return dict(m,status="no_change",tip=m["base"],recovered=False)
            # A test hook can interrupt or race exactly at the CAS boundary.
            if before_cas is not None:before_cas()
            if current(repo)!=m["base"]:raise ValueError("Publication tip moved during verification")
            git(repo,"update-ref","--no-deref",REF,m["result"],m["base"])
    return dict(m,status="committed",tip=m["result"],recovered=False)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="command",required=True)
    q=sub.add_parser("init");q.add_argument("--repo",type=Path,required=True);q.add_argument("--source",type=Path,required=True);q.add_argument("--commit",required=True)
    q=sub.add_parser("tip");q.add_argument("--repo",type=Path,required=True)
    q=sub.add_parser("import-candidate");q.add_argument("--repo",type=Path,required=True);q.add_argument("--source",type=Path,required=True);q.add_argument("--commit",required=True);q.add_argument("--expected-tip",required=True)
    q=sub.add_parser("prepare");q.add_argument("--repo",type=Path,required=True);q.add_argument("--ledger",type=Path,default=DEFAULT_LEDGER);q.add_argument("--expected-tip",required=True);q.add_argument("--expected-head",required=True);q.add_argument("--candidate")
    q=sub.add_parser("status");q.add_argument("--repo",type=Path,required=True);q.add_argument("--transaction",required=True)
    q=sub.add_parser("commit");q.add_argument("--repo",type=Path,required=True);q.add_argument("--ledger",type=Path,default=DEFAULT_LEDGER);q.add_argument("--transaction",required=True);q.add_argument("--confirm",required=True)
    a=p.parse_args()
    if a.command=="init":r=initialize(a.repo,a.source,a.commit)
    elif a.command=="tip":
        repo,_=read_marker(a.repo);r={"tip":current(repo),"production_enabled":False}
    elif a.command=="import-candidate":r=import_candidate(a.repo,a.source,a.commit,a.expected_tip)
    elif a.command=="prepare":
        with closing(connect(a.ledger)) as db:r=prepare(a.repo,db,a.expected_tip,a.expected_head,candidate=a.candidate)
    elif a.command=="status":r=status(a.repo,a.transaction)
    else:r=commit(a.repo,a.ledger,a.transaction,a.confirm)
    print(json.dumps(r,ensure_ascii=False,indent=2))

if __name__=="__main__":main()

