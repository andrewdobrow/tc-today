"""Content-addressed media for the isolated, Access-protected Worker only.

The shared bucket is private. Approval verifies private originals; the later
Worker release includes only verified approved image bytes. Never use these
receipts for ordinary publication, or send a staging image to Bunny.
"""
from pathlib import Path
import re

from bunny_delivery import asset_identity
import shared_media as sm

PROJECT="utnmiraoegzopctpzxdg"
PROJECT_URL="https://"+PROJECT+".supabase.co"
HOST="tct-newsroom-staging.anjrued123.workers.dev"
BASE="https://"+HOST
MODE="staging_verified"
PROVIDER="supabase_private"
PREFIX="images/newsroom-private/"
CONFIG={"project_ref":PROJECT,"public_base":BASE,"bucket":sm.BUCKET}
MAX_TOTAL=128*1024*1024


def receipt_identity(data):
    ident=asset_identity(data)
    digest=ident["digest"];ext=sm.EXT[ident["mime"]]
    return {k:ident[k] for k in ("digest","mime","width","height","size")}|{
        "mode":MODE,"provider":PROVIDER,"storage_key":"original/"+digest[:2]+"/"+digest+"."+ext,
        "public_url":BASE+"/"+PREFIX+digest+"."+ext,"origin_sha256":digest}


def validate_receipt(r):
    if not isinstance(r,dict):raise ValueError("Invalid private staging media receipt")
    digest=r.get("digest");mime=r.get("mime")
    if (not isinstance(digest,str) or not sm.HEX.fullmatch(digest) or mime not in sm.EXT
            or r.get("mode")!=MODE or r.get("provider")!=PROVIDER or r.get("origin_sha256")!=digest
            or any(type(r.get(k)) is not int or r[k]<=0 for k in ("width","height","size"))
            or r["size"]>sm.media_store.MAX_FILE_BYTES or r["width"]>sm.media_store.MAX_DIMENSION
            or r["height"]>sm.media_store.MAX_DIMENSION or r["width"]*r["height"]>sm.media_store.MAX_PIXELS):
        raise ValueError("Invalid private staging image identity")
    ext=sm.EXT[mime];path=PREFIX+digest+"."+ext
    if (r.get("storage_key")!="original/"+digest[:2]+"/"+digest+"."+ext
            or r.get("public_url")!=BASE+"/"+path or "cdn_sha256" in r):
        raise ValueError("Private image receipt is not scoped to the staging Worker")
    return path


class Client:
    mode=MODE
    def __init__(self,backend,storage):
        if (getattr(backend,"_url",None)!=PROJECT_URL or storage is None
                or getattr(storage.machine,"url",None)!=PROJECT_URL):
            raise ValueError("Private media delivery requires the dedicated staging project and media machine")
        self.backend=backend;self.storage=storage
        self.storage.verify_identity()
        self.config=self
    def public(self):return dict(CONFIG)
    def ensure(self,data):
        r=receipt_identity(data)
        # Shared uploads already exist. A promoted first-party local image is
        # imported into the same private immutable store, not the live CDN.
        saved=sm.upload(self.backend,self.storage,data,"staging-"+r["digest"][:12]+"."+sm.EXT[r["mime"]])
        if saved["digest"]!=r["digest"]:raise ValueError("Private media import returned a different digest")
        self.verify(r)
        return r
    def verify(self,r):
        validate_receipt(r)
        a=sm.validate_asset(self.backend.media_read(r["digest"]))
        if a["digest"]!=r["digest"] or a["original_key"]!=r["storage_key"] or any(a[k]!=r[k] for k in ("mime","width","height","size")):
            raise ValueError("Private storage metadata differs from approved receipt")
        data=self.storage.get(a["original_key"],a["digest"],a["size"],a["mime"])
        if receipt_identity(data)!=r:raise ValueError("Private image bytes differ from approved receipt")
        return data


def collect(active):
    by_url={}
    for e in active.values():
        for r in e.get("receipts",[]):
            validate_receipt(r)
            url=r["public_url"]
            if url in by_url and by_url[url]!=r:raise ValueError("Conflicting private image receipt")
            by_url[url]=r
    if sum(r["size"] for r in by_url.values())>MAX_TOTAL:
        raise ValueError("Approved staging media exceeds the private release byte limit")
    return by_url


def add_projection(projection,receipts,client,*,max_files,max_file):
    """Add only approved, freshly verified originals to a private deployment."""
    root=Path(projection)/"assets"
    if len(list(p for p in root.rglob("*") if p.is_file()))+len(receipts)>max_files:
        raise ValueError("Private media exceeds the Worker asset limit")
    paths=[]
    for url,r in sorted(receipts.items()):
        rel=validate_receipt(r);dest=root/rel
        if url!=r["public_url"] or r["size"]>max_file or dest.exists() or dest.is_symlink():
            raise ValueError("Private image would collide with existing assets")
        data=client.verify(r)
        dest.parent.mkdir(parents=True,exist_ok=True)
        with dest.open("xb") as out:out.write(data)
        if receipt_identity(dest.read_bytes())!=r:raise ValueError("Private projection image differs from approval")
        paths.append("/"+rel)
    return tuple(paths)
