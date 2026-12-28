"""Prepare a disposable TCT staging source and run its authenticated editor.

No remote Git writes, production credentials, publishing, CDN delivery, or
automatic live-source refresh. Private Codespaces is a temporary test host.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import getpass
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tarfile
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from content_contract import audit, connect, report
from production_readiness import archive_evidence
from public_artifact import build, verify, allowed, MAX_TOTAL
from migration_compatibility import observe
from artifact_readback import http_readback
from remote.staging_controls import STAGING_REF, refresh_sql, prompt_media_machine, validate_config

REPO = "andrewdobrow/tc-today"
PORT = 8766
PRODUCTION_REF = "pbvhdbmgqvoumcytvwyq"
OID = re.compile(r"[0-9a-f]{40}\Z")
HASH = re.compile(r"[0-9a-f]{64}\Z")
PROJECT = re.compile(r"https://([a-z0-9]{20})\.supabase\.co\Z")
SPACE = re.compile(r"[a-z0-9][a-z0-9-]{2,100}\Z")
PUBLISHABLE = re.compile(r"sb_publishable_[A-Za-z0-9_-]{10,512}\Z")
DEFAULT_WORKSPACE = Path.home()/".local/share/tct-newsroom-hosted-staging"

# Same reviewed final-render recipe as Phase 23, no engine generation run.
PRESENTATION = (
    ("python", "scripts/replace_header_app_store.py"),
    ("python", "scripts/repair_headline_copyedits.py"),
    ("python", "scripts/repair_stuart_ups_copyedit.py"),
    ("python", "scripts/repair_homestead_deadline_copyedit.py"),
    ("python", "scripts/repair_rabies_alert.py"),
    ("python", "scripts/repair_voltaire_resolution.py"),
    ("python", "scripts/repair_port_plan_editorial_consistency.py"),
    ("python", "scripts/enforce_editorial_crash_image.py"),
    ("python", "scripts/reconcile_editorial_image_surfaces.py"),
    ("python", "scripts/clean_public_image_attributions.py"),
    ("python", "scripts/clean_public_image_attributions.py", "--check"),
    ("python", "scripts/sync_article_reader_support.py"),
    ("python", "scripts/sync_search_identity.py"),
    ("python", "scripts/sync_search_identity.py", "--check"),
    ("node", "--check", "main.js"),
    ("python", "scripts/sync_approved_copy_rewrites.py"),
    ("python", "scripts/build_audience_features.py", "--article-recirculation-only"),
    ("python", "scripts/apply_design_v8.py"),
    ("node", "--check", "tct-v8.js"),
    ("python", "scripts/sync_article_update_timestamps.py"),
    ("python", "scripts/sync_article_update_timestamps.py", "--check"),
    ("python", "scripts/reconcile_editorial_image_surfaces.py"),
    ("python", "-c", 'import json; from pathlib import Path; p=Path("data/article-image-overrides.json"); d=json.loads(p.read_text()); [v.pop("blocked_image_urls", None) for v in d["overrides"].values()]; p.write_text(json.dumps(d, indent=2)+"\\n")'),
    ("python", "scripts/validate_final_homepage.py"),
    ("python", "scripts/enforce_sponsored_source_policy.py"),
    ("python", "-B", "scripts/repair_newsroom_legacy_references.py", "--disposable-checkout"),
)

class StageError(ValueError):
    pass

def safe_env():
    # Never inherit GitHub, Supabase production, Bunny, model/API credentials,
    # or a credential-bearing proxy. Only the parent port monitor uses gh.
    env = {k:v for k,v in os.environ.items() if k in {
        "PATH","HOME","LANG","LC_ALL","LC_CTYPE","TZ","SYSTEMROOT","TMPDIR","TMP","TEMP"
    }}
    env.update(PYTHONDONTWRITEBYTECODE="1",GIT_CONFIG_NOSYSTEM="1",
               GIT_CONFIG_GLOBAL=os.devnull,GIT_ALLOW_PROTOCOL="file",
               GIT_TERMINAL_PROMPT="0",GIT_NO_REPLACE_OBJECTS="1",
               GIT_AUTHOR_NAME="TCT private staging",GIT_AUTHOR_EMAIL="staging@treasurecoast.today",
               GIT_COMMITTER_NAME="TCT private staging",GIT_COMMITTER_EMAIL="staging@treasurecoast.today",
               TCT_NEWSROOM_ENFORCE="0",TCT_NEWSROOM_SHADOW="0",
               TCT_NEWSROOM_SOURCE_REFRESH="0",TCT_NEWSROOM_ENABLE_BUNNY_DELIVERY="0",
               TCT_NEWSROOM_SHARED_MEDIA="0")
    return env

def git_cmd(root,*args):
    return ["git","-c","core.hooksPath="+os.devnull,"-C",str(root),*args]

def git(root,*args):
    return subprocess.check_output(git_cmd(root,*args),env=safe_env(),stderr=subprocess.DEVNULL).decode().strip()

def run(root,cmd):
    command = [sys.executable,*cmd[1:]] if cmd[0]=="python" else list(cmd)
    print("Staging step:",cmd[0],cmd[1] if len(cmd)>1 else "",flush=True)
    subprocess.run(command,cwd=root,env=safe_env(),check=True)

def private_dir(path,*,create=False):
    path=Path(path).expanduser().absolute()
    if path.resolve()!=path:raise StageError("Private staging path must not be symbolic")
    for parent in (path,*path.parents):
        if parent.name==".git" or (parent/".git").exists() or ((parent/"archive.json").is_file() and (parent/"articles").is_dir()):
            raise StageError("Private staging state must be outside any publication checkout")
    if create:
        path.parent.mkdir(parents=True,exist_ok=True)
        path.mkdir(mode=0o700)
    s=path.lstat()
    if not stat.S_ISDIR(s.st_mode) or s.st_mode & 0o077:
        raise StageError("Private staging directory must be real and owner-only (0700)")
    return path

def write_private(path,raw):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,"wb") as f:
        f.write(raw);f.flush();os.fsync(f.fileno())

def private_file_stat(path):
    s=path.lstat()
    if not stat.S_ISREG(s.st_mode) or s.st_nlink!=1 or s.st_mode & 0o077:
        raise StageError("Private state must be an independent owner-only file")
    return s

def read_private(path):
    private_file_stat(path)
    return path.read_bytes()

def private_digest(path):
    private_file_stat(path)
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()

def json_write(path,obj):
    write_private(path,(json.dumps(obj,sort_keys=True,indent=2)+"\n").encode())

def snapshot(repo,commit,dest):
    if not OID.fullmatch(commit) or git(repo,"rev-parse","HEAD")!=commit:
        raise StageError("Expected source must equal the checked-out exact commit")
    if git(repo,"status","--porcelain","--untracked-files=all"):
        raise StageError("Check out the reviewed draft cleanly before staging")
    dest.mkdir(mode=0o700)
    # Extract only the tracked snapshot. No .git history, remotes, credentials,
    # symlinks, or untracked local draft/editor data are copied.
    process=subprocess.Popen(git_cmd(repo,"archive","--format=tar",commit),
                             stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env=safe_env())
    total=0;count=0
    try:
        with tarfile.open(fileobj=process.stdout,mode="r|") as archive:
            for m in archive:
                p=PurePosixPath(m.name)
                if (p.is_absolute() or ".." in p.parts or ".git" in p.parts
                    or not (m.isfile() or m.isdir())):
                    raise StageError("Unsafe entry in tracked source archive")
                count+=1;total+=m.size
                if count>30000 or total>MAX_TOTAL:
                    raise StageError("Source snapshot exceeds staging limits")
                archive.extract(m,dest,filter="data")
        if process.wait()!=0:raise StageError("Git archive failed")
    finally:
        if process.poll() is None:process.kill();process.wait()
        process.stdout.close()
    git(dest,"init","-q","--initial-branch=staging")
    git(dest,"add","-f","--",".")
    git(dest,"commit","-qm","Private exact-source snapshot")
    if git(dest,"rev-parse","HEAD^{tree}")!=git(repo,"rev-parse",commit+"^{tree}"):
        raise StageError("Tracked source snapshot differs from the reviewed Git tree")
    if git(dest,"remote"):raise StageError("Staging source must have no git remote")

def require_disk_space(path,minimum,operation):
    available=shutil.disk_usage(path).free
    if available<minimum:
        print("TCT_STAGING_DISK_SPACE",json.dumps({"operation":operation,"available_mib":available//(1024**2),"required_mib":minimum//(1024**2)}),flush=True)
        raise StageError("Insufficient staging disk space; retire obsolete snapshot copies before retrying")


def clone_frozen_source(repo,commit,dest):
    """Copy the already verified, isolated snapshot without archive/recompression.

    Only a private staging snapshot is eligible. Git object files are copied,
    not hard-linked or borrowed via alternates, and the worktree is independent.
    """
    repo=Path(repo).resolve();dest=Path(dest).absolute()
    if (not OID.fullmatch(commit) or git(repo,"rev-parse","HEAD")!=commit
            or git(repo,"rev-parse","--show-toplevel")!=str(repo)
            or git(repo,"symbolic-ref","--short","HEAD")!="staging"
            or git(repo,"remote") or git(repo,"status","--porcelain","--untracked-files=all")
            or not (repo/".git").is_dir() or (repo/".git").is_symlink()
            or (repo/".git"/"objects"/"info"/"alternates").exists()
            or (repo/".git"/"objects"/"info"/"http-alternates").exists()):
        raise StageError("Only an exact clean isolated staging source may be cloned")
    if dest.exists() or dest.is_symlink() or dest.is_relative_to(repo) or repo.is_relative_to(dest):
        raise StageError("Choose a new disposable candidate outside the staging source")
    tree=git(repo,"rev-parse",commit+"^{tree}")
    # Keep the initial preparation's regular tracked-file constraints. No
    # executable checkout hooks, credentials, network protocol, or source remote.
    inventory=git(repo,"ls-tree","-r",commit)
    for descriptor in inventory.splitlines():
        if not descriptor.startswith(("100644 blob ","100755 blob ")):
            raise StageError("Non-regular staging source entry")
    dest.mkdir(mode=0o700)
    git(dest.parent,"clone","--local","--no-hardlinks","--no-checkout","--no-tags",
        "--single-branch","--branch","staging","--",str(repo),str(dest))
    git(dest,"remote","remove","origin")
    git(dest,"checkout","-q","-B","staging",commit)
    if (git(dest,"rev-parse","HEAD")!=commit or git(dest,"rev-parse","HEAD^{tree}")!=tree
            or git(dest,"status","--porcelain","--untracked-files=all") or git(dest,"remote")
            or (dest/".git"/"objects"/"info"/"alternates").exists()
            or (dest/".git"/"objects"/"info"/"http-alternates").exists()
            or git(repo,"rev-parse","HEAD")!=commit or git(repo,"status","--porcelain","--untracked-files=all")):
        raise StageError("Independent candidate differs from the frozen staging source")


def require_ready(root,db_path):
    evidence=archive_evidence(root,db_path,True)
    if evidence["blocking_routes"] or evidence["sponsored_render"]["failures"]:
        raise StageError("Archive or sponsored-page audit has blockers")
    return evidence

def prepare(repo,workspace,expected):
    repo=Path(repo).resolve()
    if Path(git(repo,"rev-parse","--show-toplevel")).resolve()!=repo:
        raise StageError("Choose the complete reviewed TCT checkout")
    workspace=Path(workspace).expanduser().absolute()
    if workspace.is_relative_to(repo) or repo.is_relative_to(workspace):
        raise StageError("Staging workspace must be separate from the code checkout")
    workspace=private_dir(workspace,create=True)
    root=workspace/"source"
    snapshot(repo,expected,root)
    run(root,("python","-B","scripts/rehearse_newsroom_migration.py","--disposable-checkout"))
    git(root,"add","-N","--","articles/2026-11-06-st-lucie-county-search-warrant-operation-includes-two-fort-pierce-homes.html")
    for cmd in PRESENTATION:run(root,cmd)
    git(root,"add","-A")
    git(root,"commit","--allow-empty","-qm","Reviewed rendered staging source")
    return finalize_prepared(root,workspace,expected)


def finalize_prepared(root,workspace,expected,extras=None):
    generation=git(root,"rev-parse","HEAD")
    if git(root,"status","--porcelain","--untracked-files=all") or git(root,"remote"):
        raise StageError("Prepared staging repository is not clean or isolated")
    audit_path=workspace/"audit.sqlite3"
    evidence=require_ready(root,audit_path)
    os.chmod(audit_path,0o600)
    bundle=workspace/"bundle"
    m=build(root,bundle)
    compatibility=observe(root,bundle)
    if compatibility["missing_class_counts"].get("structured_reference",0):
        raise StageError("Structured missing public references remain")
    readback=http_readback(bundle/"site",m)
    if verify(root,bundle)["fingerprint"]!=m["fingerprint"]:
        raise StageError("Prepared source changed during artifact readback")
    key=secrets.token_hex(32)
    write_private(workspace/"editor.key",key.encode())
    result={"mode":"private-hosted-staging","source_commit":expected,"generation":generation,
            "key_sha256":hashlib.sha256(key.encode()).hexdigest(),"artifact_fingerprint":m["fingerprint"],
            "archive":evidence["summary"]["route_status"],"readback":readback,
            "structured_missing_targets":0,"audit_sha256":private_digest(audit_path),"production_enabled":False}
    if extras:result.update(extras)
    json_write(workspace/"receipt.json",result)
    print("TCT_HOSTED_STAGING "+json.dumps(result,sort_keys=True),flush=True)
    return result

def receipt(workspace,*,verify_bytes=True):
    w=private_dir(workspace)
    data=json.loads(read_private(w/"receipt.json"))
    generation=data.get("generation","")
    key=read_private(w/"editor.key").decode()
    if (data.get("mode")!="private-hosted-staging" or data.get("production_enabled") is not False
        or not OID.fullmatch(generation) or not HASH.fullmatch(key)
        or hashlib.sha256(key.encode()).hexdigest()!=data.get("key_sha256")
        or git(w/"source","rev-parse","HEAD")!=generation
        or git(w/"source","status","--porcelain","--untracked-files=all") or git(w/"source","remote")):
        raise StageError("Prepared staging source, key, or receipt changed; stop for review")
    if private_digest(w/"audit.sqlite3")!=data.get("audit_sha256"):
        raise StageError("Staging audit catalog differs from reviewed source")
    if verify_bytes and verify(w/"source",w/"bundle")["fingerprint"]!=data.get("artifact_fingerprint"):
        raise StageError("Staging artifact differs from reviewed source")
    return w,data,key

def isolated_project(url,public_key,root):
    match=PROJECT.fullmatch(url or "")
    if not match or not PUBLISHABLE.fullmatch(public_key or ""):
        raise StageError("Use the isolated Supabase HTTPS project URL and sb_publishable_ key only")
    config=(root/"membership-config.js").read_text()
    production_refs=set(re.findall(r"https://([a-z0-9]{20})\.supabase\.co",config))
    if not production_refs or PRODUCTION_REF not in production_refs:
        raise StageError("Production membership project identity cannot be verified")
    if match[1] in production_refs|{PRODUCTION_REF}:
        raise StageError("Production membership project is forbidden")
    if match[1]!=STAGING_REF:
        raise StageError("Only the verified, isolated TCT newsroom staging project is permitted")
    return match[1]

def activation_sql(project_ref,operator,stage):
    if project_ref!=STAGING_REF:raise StageError("Only the isolated staging project may be activated")
    actor=str(uuid.UUID(operator))
    g=stage["generation"];digest=stage["key_sha256"]
    if not OID.fullmatch(g) or not HASH.fullmatch(digest):raise StageError("Invalid staging receipt")
    # Deliberately only first activation. No upsert, no operator replacement.
    return f"""-- Run only in the separately created staging project {project_ref}.
begin;
do $$ begin
  if not exists (select 1 from auth.users where id = '{actor}'::uuid) then
    raise exception 'Verified staging Auth user missing';
  end if;
  if exists (select 1 from tct_newsroom_private.editor_backend)
     or exists (select 1 from tct_newsroom_private.operators) then
    raise exception 'Staging authority already configured; manual review required';
  end if;
end $$;
insert into tct_newsroom_private.operators (user_id,role,enabled)
values ('{actor}'::uuid,'publisher',true);
insert into tct_newsroom_private.editor_backend (singleton,enabled,key_sha256,generation)
values (true,true,'{digest}','{g}');
commit;
"""

def configure(workspace,url,public_key,operator):
    w,data,_=receipt(workspace)
    ref=isolated_project(url,public_key,w/"source")
    sql=activation_sql(ref,operator,data)
    # A new workspace is required to change the project/identity; no secret
    # or public key is placed in the source repository or activation SQL.
    json_write(w/"backend.json",{"url":url,"public_key":public_key,"project_ref":ref,"operator_id":str(uuid.UUID(operator))})
    write_private(w/"activate.sql",sql.encode())
    print(f"Staging project {ref}; review and apply only the private activate.sql in {w}.")
    print("It binds the verified test operator and only the hash of the local validation key.")

def private_code_delta(repo,old_commit,expected):
    if not OID.fullmatch(old_commit or "") or not OID.fullmatch(expected or ""):
        raise StageError("Choose exact reviewed source commits")
    if old_commit==expected or git(repo,"rev-parse","HEAD")!=expected or git(repo,"status","--porcelain","--untracked-files=all"):
        raise StageError("Refresh requires a new clean reviewed control checkout")
    subprocess.run(git_cmd(repo,"merge-base","--is-ancestor",old_commit,expected),
                   env=safe_env(),check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    raw=subprocess.check_output(git_cmd(repo,"diff","--name-only","--no-renames","-z",old_commit,expected),env=safe_env())
    paths=[x for x in raw.decode("utf-8").split("\0") if x]
    if not paths or len(paths)>100:
        raise StageError("Refresh requires a bounded private code-only change set")
    for path in paths:
        parts=PurePosixPath(path).parts
        if (not re.fullmatch(r"[A-Za-z0-9._/-]+",path) or ".." in parts or "." in parts
            or not path.startswith(("newsroom/","scripts/","tests/",".github/workflows/",".devcontainer/"))
            or allowed(path)):
            raise StageError("A public or unreviewed source path changed; prepare a new source instead")
        for commit in (old_commit,expected):
            descriptor=git(repo,"ls-tree",commit,"--",path)
            if descriptor and not descriptor.startswith(("100644 blob ","100755 blob ")):
                raise StageError("Non-regular code refresh source is forbidden")
    delta=subprocess.check_output(git_cmd(repo,"diff","--binary","--no-renames","--no-ext-diff","--no-textconv",old_commit,expected),env=safe_env())
    if not delta or len(delta)>8*1024*1024:
        raise StageError("Code refresh patch is empty or exceeds bounds")
    return paths,delta


def retained_publication(old, previous):
    # Read only completed, verified release receipts and the independent
    # publisher key. Never transfer an unresolved fence or a bearer token.
    from staging_publication import completed_journals
    folder=private_dir(old/"cloudflare-publisher")
    key=read_private(folder/"publication.key")
    if not HASH.fullmatch(key.decode("ascii")):
        raise StageError("Invalid previous staging publication credential")
    history=completed_journals(folder)
    if not history:raise StageError("A verified staging release is required to retain publication authority")
    fence,_,release,done=history[-1]
    if release["status"]!="verified":
        raise StageError("Latest completed release must be verified")
    proof={"publication_key_sha256":hashlib.sha256(key).hexdigest(),
           "approval_head":release["ledger_head"],"candidate_commit":release["candidate_commit"],
           "projection_fingerprint":release["projection_fingerprint"],
           "active_version":release["active_version"],"fence":fence}
    if release.get("source_generation")!=previous["generation"] and previous.get("retained_publication")!=proof:
        raise StageError("Latest completed release must belong to the verified staging lineage")
    return proof,folder,history,key


def transfer_publication(w, retained):
    proof,folder,history,key=retained
    # Verify no journal or key changed during source preparation.
    from staging_publication import completed_journals
    if completed_journals(folder)!=history or read_private(folder/"publication.key")!=key:
        raise StageError("Previous publication state changed during refresh")
    target=private_dir(w/"cloudflare-publisher",create=True)
    write_private(target/"publication.key",key)
    for _,path,_,_ in history:
        dest=private_dir(target/path.name,create=True)
        for name in ("release.json","finished.json"):
            write_private(dest/name,read_private(path/name))
    return proof


def refresh(repo,workspace,expected,previous_workspace,retain_publication=False,expected_approval_head=None):
    # Refresh only private code on top of the exact prior rendered source.
    # Re-running live presentation scripts could change date-sensitive output.
    # The earlier workspace and verified public artifact remain untouched.
    old,previous,_=receipt(previous_workspace)
    repo=Path(repo).resolve()
    if Path(git(repo,"rev-parse","--show-toplevel")).resolve()!=repo:
        raise StageError("Choose the complete reviewed TCT checkout")
    target=Path(workspace).expanduser().absolute()
    if target==old or target.is_relative_to(old) or old.is_relative_to(target) or target.is_relative_to(repo) or repo.is_relative_to(target):
        raise StageError("Choose a new, separate private refresh workspace")
    config=json.loads(read_private(old/"backend.json"))
    validate_config(config)
    if isolated_project(config["url"],config["public_key"],old/"source")!=STAGING_REF:
        raise StageError("Previous staging configuration is invalid")
    paths,delta=private_code_delta(repo,previous["source_commit"],expected)
    if expected_approval_head is not None and (not retain_publication or not isinstance(expected_approval_head,str) or not HASH.fullmatch(expected_approval_head)
            or expected_approval_head=="0"*64):raise StageError("Require the exact pending approval head and retained publication")
    retained=retained_publication(old,previous) if retain_publication else None
    require_disk_space(old,3*1024**3,"private code refresh")
    w=private_dir(target,create=True)
    root=w/"source"
    print("Staging refresh: copying the reviewed rendered generation",flush=True)
    clone_frozen_source(old/"source",previous["generation"],root)
    for args in (("apply","--index","--check","--binary","-"),("apply","--index","--binary","-")):
        subprocess.run(git_cmd(root,*args),input=delta,env=safe_env(),check=True)
    git(root,"commit","-qm","Private newsroom code-only refresh")
    for path in paths:
        if git(root,"ls-tree","HEAD","--",path)!=git(repo,"ls-tree",expected,"--",path):
            raise StageError("Private code refresh does not exactly match the reviewed commit")
    if verify(root,old/"bundle")["fingerprint"]!=previous["artifact_fingerprint"]:
        raise StageError("Private code update changed the public artifact")
    print("Staging refresh: verified unchanged public bytes; auditing the new editor",flush=True)
    extras={"refresh_kind":"private-code-only","previous_generation":previous["generation"]}
    if retained is not None:extras["retained_publication"]=retained[0]
    if expected_approval_head is not None:extras["expected_approval_head"]=expected_approval_head
    current=finalize_prepared(root,w,expected,extras)
    proof=transfer_publication(w,retained) if retained is not None else None
    if expected_approval_head is not None:
        sql=refresh_sql(config,previous,current,proof,expected_approval_head=expected_approval_head)
    else:sql=refresh_sql(config,previous,current,proof) if proof is not None else refresh_sql(config,previous,current)
    json_write(w/"backend.json",config)
    write_private(w/"refresh.sql",sql.encode())
    result={"previous":previous,"current":current}
    if proof is not None:result["retained_publication"]=proof
    print("TCT_HOSTED_REFRESH "+json.dumps(result,sort_keys=True),flush=True)
    print("Refresh is prepared but not activated. Apply the guarded refresh SQL only to staging.",flush=True)


def codespace_identity(env):
    name=env.get("CODESPACE_NAME","")
    if (env.get("CODESPACES")!="true" or env.get("GITHUB_REPOSITORY")!=REPO
        or not SPACE.fullmatch(name) or env.get("GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN")!="app.github.dev"):
        raise StageError("Run this launcher inside the dedicated GitHub Codespace only")
    return name,f"https://{name}-{PORT}.app.github.dev"

def private_port(rows,origin):
    if not isinstance(rows,list):raise StageError("Invalid forwarded-port inventory")
    matches=[r for r in rows if isinstance(r,dict) and r.get("sourcePort")==PORT]
    if len(matches)!=1 or matches[0].get("visibility")!="private" or not isinstance(matches[0].get("browseUrl"),str) or matches[0]["browseUrl"].rstrip("/")!=origin:
        raise StageError("Port 8766 must be explicitly forwarded as Private with the exact HTTPS origin")
    return origin

def check_port(name,origin):
    try:
        raw=subprocess.check_output(["gh","codespace","ports","-c",name,
            "--json","sourcePort,visibility,browseUrl"],stderr=subprocess.DEVNULL,timeout=15)
        return private_port(json.loads(raw),origin)
    except (OSError,subprocess.SubprocessError,ValueError,TypeError) as error:
        raise StageError("Cannot verify private Codespaces forwarding. Check the Ports panel and gh authorization.") from None

def retire_previous_snapshot(workspace,previous_workspace):
    """After verified publisher access, remove only the copied predecessor's generated bytes."""
    w,current,_=receipt(workspace)
    old=private_dir(previous_workspace)
    if (old==w or old.parent!=w.parent or not old.name.startswith(DEFAULT_WORKSPACE.name)
            or not w.name.startswith(DEFAULT_WORKSPACE.name)):
        raise StageError("Choose the exact prior staging workspace")
    previous=json.loads(read_private(old/"receipt.json"))
    if (previous.get("mode")!="private-hosted-staging" or previous.get("production_enabled") is not False
            or current.get("previous_generation")!=previous.get("generation")
            or current["artifact_fingerprint"]!=previous.get("artifact_fingerprint")):
        raise StageError("Previous workspace is not the exact reviewed predecessor")
    proof,_,history,_=retained_publication(old,previous)
    if current.get("retained_publication")!=proof:
        raise StageError("Previous release was not retained")
    from staging_publication import completed_journals
    copied=completed_journals(w/"cloudflare-publisher")
    old_records=[(f,r,d) for f,_,r,d in history]
    new_records=[(f,r,d) for f,_,r,d in copied]
    if new_records[:len(old_records)]!=old_records:
        raise StageError("Previous publication journals were not retained")
    paths=(old/"source",old/"bundle"/"site")
    for path in paths:
        if path.exists() and (path.is_symlink() or not path.is_dir() or path.resolve()!=path):
            raise StageError("Unsafe retired snapshot path")
    for path in paths:
        if path.exists():shutil.rmtree(path)
    print("TCT_STAGING_RETIRED_PREVIOUS",json.dumps({"generation":previous["generation"],"available_mib":shutil.disk_usage(w).free//(1024**2)}),flush=True)


def serve(workspace,media_machine_id=None,enable_staging_publish=False,retire_previous_workspace=None):
    name,origin=codespace_identity(os.environ)
    check_port(name,origin)
    w,data,key=receipt(workspace)
    config=json.loads(read_private(w/"backend.json"))
    if config["project_ref"]!=isolated_project(config["url"],config["public_key"],w/"source"):
        raise StageError("Configured staging project identity changed")
    runtime=w/"runtime";runtime.mkdir(mode=0o700,exist_ok=True);private_dir(runtime)
    env=safe_env();env.update(TCT_NEWSROOM_SUPABASE_URL=config["url"],
        TCT_NEWSROOM_SUPABASE_PUBLIC_KEY=config["public_key"],TCT_NEWSROOM_EDITOR_KEY=key)
    if media_machine_id is not None:
        env.update(prompt_media_machine(config,media_machine_id))
        # Credentials may have taken time to enter; recheck private forwarding.
        check_port(name,origin)
        print("Verified dedicated staging media machine; private uploads enabled.",flush=True)
    if retire_previous_workspace is not None:
        if not enable_staging_publish:raise StageError("Retire a previous snapshot only in authenticated staging publication mode")
        old=private_dir(retire_previous_workspace)
        if old==w or old.parent!=w.parent:raise StageError("Choose the exact previous staging workspace")
        env["TCT_NEWSROOM_RETIRE_PREVIOUS"]=str(old)
    publish_fd=None
    if enable_staging_publish:
        validate_config(config)
        folder=private_dir(w/"cloudflare-publisher")
        publication_key=read_private(folder/"publication.key").decode("ascii")
        if not HASH.fullmatch(publication_key):raise StageError("Missing scoped staging publication credential")
        if not sys.stdin.isatty():raise StageError("Enter the Cloudflare token in an interactive terminal")
        token=getpass.getpass("Staging Cloudflare API token: ").strip()
        if not re.fullmatch(r"[!-~]{16,512}",token):raise StageError("Invalid staging Cloudflare API token")
        check_port(name,origin)
        # Pass only a descriptor number in the child's environment. The token
        # travels through an anonymous pipe, never argv, disk, or environment.
        publish_fd,write_fd=os.pipe()
        try:
            os.write(write_fd,token.encode("ascii"))
        except BaseException:
            os.close(publish_fd);raise
        finally:
            os.close(write_fd)
        del token,publication_key
        env["TCT_NEWSROOM_STAGING_PUBLISH_FD"]=str(publish_fd)
    args=[sys.executable,"-B",str(Path(__file__).resolve().with_name("codespace_proxy.py")),"--root",str(w/"source"),
          "--audit-db",str(w/"audit.sqlite3"),"--private-dir",str(runtime),
          "--port",str(PORT),"--origin",origin]
    try:
        child=(subprocess.Popen(args,env=env,cwd=w/"source") if publish_fd is None else
               subprocess.Popen(args,env=env,cwd=w/"source",pass_fds=(publish_fd,)))
    finally:
        if publish_fd is not None:os.close(publish_fd)
        env.pop("TCT_NEWSROOM_STAGING_PUBLISH_FD",None)
    env.pop("TCT_NEWSROOM_MEDIA_PASSWORD",None)
    env.pop("TCT_NEWSROOM_MEDIA_EMAIL",None)
    print("Private staging address:",origin,flush=True)
    try:
        while child.poll() is None:
            time.sleep(10)
            check_port(name,origin)
        if child.returncode:raise StageError("Private editor exited; inspect its local status")
    finally:
        if child.poll() is None:
            child.terminate()
            try:child.wait(timeout=10)
            except subprocess.TimeoutExpired:child.kill();child.wait()

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--workspace",type=Path,default=DEFAULT_WORKSPACE)
    s=p.add_subparsers(dest="command",required=True)
    pre=s.add_parser("prepare");pre.add_argument("--root",type=Path,default=Path.cwd());pre.add_argument("--expected-source",required=True)
    c=s.add_parser("configure");c.add_argument("--project-url",required=True);c.add_argument("--public-key",required=True);c.add_argument("--operator-id",required=True)
    ref=s.add_parser("refresh");ref.add_argument("--root",type=Path,default=Path.cwd());ref.add_argument("--expected-source",required=True);ref.add_argument("--previous-workspace",type=Path,default=DEFAULT_WORKSPACE)
    ref.add_argument("--retain-publication",action="store_true",help="Carry a completed private staging release and scoped publication key; no held fence")
    ref.add_argument("--expected-approval-head",help="Exact current shared approval head, if approved edits are awaiting publication")
    s.add_parser("status")
    serve_parser=s.add_parser("serve");serve_parser.add_argument("--media-machine-id",help="Enable private staging upload after verifying the separate media account")
    serve_parser.add_argument("--enable-staging-publish",action="store_true",help="Opt in to publisher-only Cloudflare staging release; prompts for token")
    serve_parser.add_argument("--retire-previous-workspace",type=Path,help="After verified publisher access, retire the exact predecessor generated snapshots only")
    a=p.parse_args()
    try:
        if a.command=="prepare":prepare(a.root,a.workspace,a.expected_source)
        elif a.command=="configure":configure(a.workspace,a.project_url,a.public_key,a.operator_id)
        elif a.command=="status":print(json.dumps(receipt(a.workspace)[1],sort_keys=True,indent=2))
        elif a.command=="refresh":
            if a.expected_approval_head is None:refresh(a.root,a.workspace,a.expected_source,a.previous_workspace,a.retain_publication)
            else:refresh(a.root,a.workspace,a.expected_source,a.previous_workspace,a.retain_publication,a.expected_approval_head)
        else:serve(a.workspace,a.media_machine_id,a.enable_staging_publish,a.retire_previous_workspace)
    except (StageError,ValueError,OSError,subprocess.SubprocessError) as error:
        p.exit(1,"Staging stopped: "+str(error)+"\n")

if __name__=="__main__":main()



