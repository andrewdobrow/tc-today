"""Optional trusted, read-only main-branch refresh for a single preview server.

Fetches Git objects but never pushes, executes fetched code, updates live site
files or changes editorial approval. A new clean worktree, catalog and audit
are prepared before advancing the scoped database source generation.
"""
from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
from urllib.request import build_opener,ProxyHandler

import content_contract as cc
import newsroom as ui
from publish_transaction import private,git,git_text,oid
from publication_guard import FenceClient
from remote_authority import HEX
from shared_editor import Catalog,PolicyError

class SourceClient(FenceClient):
    def call(self,*args):raise PolicyError("Source credential cannot operate publication fences.")
    def switch(self,prior,generation):
        r=self._post("/rest/v1/rpc/tct_newsroom_source_switch",{"p_key":self._key,"p_expected_generation":oid(prior),"p_generation":oid(generation)})
        if not isinstance(r,dict) or r.get("status") not in ("advanced","already_current") or r.get("generation")!=generation:
            raise PolicyError("Unverified source transition.")
        return r


def git_network(repo,*args):
    # Retain normal Git auth configuration but never share app/API/CDN keys.
    env={k:v for k,v in os.environ.items() if not k.startswith(("TCT_NEWSROOM_","SUPABASE_","BUNNY_"))}
    env.update(GIT_TERMINAL_PROMPT="0",GIT_NO_REPLACE_OBJECTS="1")
    r=subprocess.run(["git","-c","core.hooksPath="+os.devnull,"-C",str(repo),*args],capture_output=True,env=env,timeout=120)
    if r.returncode:raise PolicyError("Source Git remote unavailable.")
    return r.stdout.decode().strip()


def exact_main(repo,expected_origin):
    if git_network(repo,"remote","get-url","origin")!=expected_origin:
        raise PolicyError("Source origin changed.")
    parts=git_network(repo,"ls-remote","--exit-code","origin","refs/heads/main").split()
    if len(parts)!=2 or parts[1]!="refs/heads/main":raise PolicyError("Cannot resolve verified main.")
    return oid(parts[0])


def atomic_json(path,value):
    fd,tmp=tempfile.mkstemp(prefix=".source-",dir=path.parent)
    try:
        with os.fdopen(fd,"w") as f:json.dump(value,f);f.flush();os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)


def pointer(directory,name):
    p=directory/name
    if not p.exists():return None
    if p.is_symlink() or p.stat().st_mode & 0o077:raise PolicyError("Insecure source pointer.")
    value=json.loads(p.read_text())
    if not isinstance(value,dict) or set(value)!={"prior","generation"}:raise PolicyError("Invalid source pointer.")
    oid(value["prior"]);oid(value["generation"])
    return value


def prepared(directory,generation):
    container=directory/oid(generation)
    root=container/"source";catalog_path=container/"catalog.sqlite3";audit_path=container/"audit.sqlite3"
    if container.is_symlink() or any(p.is_symlink() for p in (root,catalog_path,audit_path)) or not catalog_path.is_file() or not audit_path.is_file():
        raise PolicyError("Incomplete prepared source generation.")
    if git_text(root,"rev-parse","HEAD",bare=False)!=generation or git_text(root,"status","--porcelain","--untracked-files=all",bare=False):
        raise PolicyError("Prepared source no longer clean.")
    with closing(ui.connect(catalog_path)) as db:
        if not db.execute("select 1 from catalog where present=1 limit 1").fetchone():raise PolicyError("Prepared source catalog empty.")
    with closing(cc.connect(audit_path)) as db:
        if not db.execute("select 1 from audit_runs where root=? and completed_at is not null limit 1",(str(root.resolve()),)).fetchone():
            raise PolicyError("Prepared source audit incomplete.")
    return Catalog(root,catalog_path),audit_path


class Refresher:
    def __init__(self,app,repo,directory,client,origin):
        self.app=app;self.repo=Path(repo).resolve();self.directory=private(directory);self.client=client
        if not origin or self.directory.is_relative_to(self.repo) or self.repo.is_relative_to(self.directory):
            raise PolicyError("Choose a separate private source refresh directory and exact trusted Git origin.")
        self.origin=origin;self.directory.mkdir(mode=0o700,parents=True,exist_ok=True)
        if self.directory.stat().st_mode & 0o077:raise PolicyError("Source refresh directory must be private.")
        self.lock=threading.Lock()
        self.app.source_current=lambda:exact_main(self.repo,self.origin)==self.app.auth.generation

    def prepare(self,generation):
        folder=self.directory/generation
        if folder.exists():return prepared(self.directory,generation)
        folder.mkdir(mode=0o700)
        root=folder/"source"
        try:
            git(self.repo,"worktree","add","--detach",str(root),generation,bare=False)
            with closing(ui.connect(folder/"catalog.sqlite3")) as db:ui.import_archive(db,root)
            with closing(cc.connect(folder/"audit.sqlite3")) as db:cc.audit(root,db)
            result=prepared(self.directory,generation)
            return result
        except BaseException:
            # Preserve the failed source for diagnosis; never activate it.
            # A private operator can remove/rebuild an incomplete generation.
            raise

    def refresh(self):
        with self.lock:
            prior=self.app.auth.generation
            pending=pointer(self.directory,"pending.json")
            if pending:
                if pending["prior"]!=prior:
                    # Crash after recording current.json but before removing pending.
                    if pending["generation"]==prior and pointer(self.directory,"current.json")==pending:
                        (self.directory/"pending.json").unlink();return False
                    raise PolicyError("Pending source transition requires inspection.")
                generation=pending["generation"]
                catalog,audit=self.prepare(generation)
            else:
                if git_network(self.repo,"remote","get-url","origin")!=self.origin:raise PolicyError("Source origin changed.")
                git_network(self.repo,"fetch","--no-tags","origin","refs/heads/main:refs/remotes/origin/main")
                generation=oid(git_text(self.repo,"rev-parse","refs/remotes/origin/main",bare=False))
                if generation!=exact_main(self.repo,self.origin):raise PolicyError("Main advanced during fetch.")
                if generation==prior:return False
                if git(self.repo,"merge-base","--is-ancestor",prior,generation,bare=False,check=False).returncode!=0:
                    raise PolicyError("Non-fast-forward source history requires review.")
                # Bound disk space. A failed checkout is preserved, never
                # silently deleted or replaced with unreviewed content.
                managed=[p for p in self.directory.iterdir() if p.is_dir()]
                if len(managed)>=4:raise PolicyError("Source generation capacity reached; inspect retained worktrees.")
                catalog,audit=self.prepare(generation)
                if generation!=exact_main(self.repo,self.origin):raise PolicyError("Main advanced during catalog preparation.")
                pending={"prior":prior,"generation":generation};atomic_json(self.directory/"pending.json",pending)
            # Keep request/source generation atomic within the single app.
            # Pending exact transition can be safely retried if ack was lost.
            with self.app.source_lock:
                if self.app.auth.generation!=prior:raise PolicyError("Another source generation is active.")
                self.client.switch(prior,generation)
                atomic_json(self.directory/"current.json",pending)
                atomic_json(self.directory/generation/"activated.json",pending)
                self.app.catalog=catalog;self.app.audit_path=audit;self.app.auth.generation=generation
                # Outstanding old reviews compare exact source and stage SHA.
                # Explicitly invalidate them before the new source serves.
                with self.app.sessions.lock:
                    for session in self.app.sessions.values.values():session.review=None
                (self.directory/"pending.json").unlink()
            self.prune(generation,prior)
            return True

    def prune(self,generation,prior):
        # Only acknowledged, clean, manager-created generation worktrees.
        # Never remove the initial source or a failed/ambiguous preparation.
        for folder in self.directory.iterdir():
            if not folder.is_dir() or folder.name in (generation,prior) or folder.is_symlink():continue
            try:
                oid(folder.name);prepared(self.directory,folder.name)
                marker=pointer(folder,"activated.json")
                if not marker or marker["generation"]!=folder.name:continue
                root=folder/"source"
                git(self.repo,"worktree","remove",str(root),bare=False)
                for name in ("catalog.sqlite3","audit.sqlite3","activated.json"):
                    (folder/name).unlink()
                folder.rmdir()
            except Exception:continue

    def run(self,stop,interval=60):
        while not stop.is_set():
            try:
                if self.refresh():print("Private newsroom source refreshed.",flush=True)
                self.app.source_status=""
            except Exception:
                self.app.source_status="Source refresh is delayed. Saved drafts are retained; review requires verified current source."
                print("Private newsroom source refresh blocked; retained prior source or pending transition.",flush=True)
            stop.wait(interval)
