"""Offline, content-addressed release selection with verified rollback.

A local pointer, never a CDN switch. Every release verifies its exact bytes
before selection. Only an expected pointer may advance. No network calls.
"""
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
from public_artifact import (ArtifactError, POLICY, REQUIRED, MAX_TOTAL, stage_entries,
                             inventory_hash, verify, file_stat, canonical)

FINGERPRINT=re.compile(r"[0-9a-f]{64}")

def private_dir(path):
    s=path.lstat()
    if not stat.S_ISDIR(s.st_mode) or s.st_mode & 0o077:
        raise ArtifactError("Release path must be a private real directory")

def valid_release(path, fingerprint):
    if not FINGERPRINT.fullmatch(fingerprint):raise ArtifactError("Invalid release fingerprint")
    private_dir(path)
    mf=path/"manifest.json"
    if file_stat(mf).st_mode & 0o077:raise ArtifactError("Manifest not private")
    m=json.loads(mf.read_bytes())
    entries=stage_entries(path/"site")
    if (m.get("policy")!=POLICY or m.get("fingerprint")!=fingerprint
       or inventory_hash(entries)!=fingerprint or m.get("files")!=entries
       or m.get("file_count")!=len(entries) or m.get("total_bytes")!=sum(e["size"] for e in entries)
       or m["total_bytes"]>MAX_TOTAL or not REQUIRED<={e["path"] for e in entries}):
        raise ArtifactError("Release bytes do not match manifest")
    return m

class PrivateReleaseStore:
    def __init__(self, path):
        self.path=Path(path).absolute()
        if self.path.resolve()!=self.path:raise ArtifactError("Symbolic store path")
        self.path.mkdir(mode=0o700,exist_ok=True)
        private_dir(self.path)
    def register(self, root, bundle):
        m=verify(root,bundle)
        fp=m["fingerprint"]
        dest=self.path/fp
        if dest.exists():
            valid_release(dest,fp)
            return fp
        tmp=Path(tempfile.mkdtemp(prefix=".release-",dir=self.path))
        try:
            shutil.copytree(bundle/"site",tmp/"site")
            shutil.copyfile(bundle/"manifest.json",tmp/"manifest.json")
            (tmp/"manifest.json").chmod(0o600)
            valid_release(tmp,fp)
            if verify(root,bundle)["fingerprint"]!=fp:raise ArtifactError("Source changed during registration")
            tmp.rename(dest)
        finally:
            if tmp.exists():shutil.rmtree(tmp)
        return fp
    def pointer(self):
        p=self.path/"active.json"
        if not p.exists():return {"generation":0,"active":None,"previous":None}
        if file_stat(p).st_mode & 0o077:raise ArtifactError("Pointer not private")
        obj=json.loads(p.read_bytes())
        if (set(obj)!={"generation","active","previous"} or type(obj["generation"]) is not int
           or obj["generation"]<1 or not isinstance(obj["active"],str)
           or not FINGERPRINT.fullmatch(obj["active"]) or (obj["previous"] is not None and
           (not isinstance(obj["previous"],str) or not FINGERPRINT.fullmatch(obj["previous"])))):
            raise ArtifactError("Invalid release pointer")
        return obj
    def switch(self, expected, target, *, rollback=False):
        lock=self.path/"switch.lock"
        fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
        os.close(fd)
        tmp=None
        try:
            current=self.pointer()
            if current!=expected:raise ArtifactError("Stale release pointer")
            if rollback and (target is None or current["previous"]!=target):
                raise ArtifactError("Rollback must select the exact previous release")
            if not isinstance(target,str) or not FINGERPRINT.fullmatch(target):raise ArtifactError("Invalid release fingerprint")
            valid_release(self.path/target,target)
            if current["active"]==target:return current
            if current["active"]:valid_release(self.path/current["active"],current["active"])
            updated={"generation":current["generation"]+1,"active":target,"previous":current["active"]}
            fd,name=tempfile.mkstemp(prefix=".pointer-",dir=self.path)
            tmp=Path(name)
            with os.fdopen(fd,"wb") as stream:
                stream.write(canonical(updated)+b"\n");stream.flush();os.fsync(stream.fileno())
            os.replace(tmp,self.path/"active.json")
            if os.name!="nt":
                fd=os.open(self.path,os.O_RDONLY|os.O_DIRECTORY)
                try:os.fsync(fd)
                finally:os.close(fd)
            return updated
        finally:
            if tmp and tmp.exists():tmp.unlink()
            lock.unlink()
