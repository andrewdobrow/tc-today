"""Explicit, private promotion of a verified media stage to immutable Bunny URLs.

Network writes require a deliberate CLI confirmation. No production checkout,
article, workflow, cache, DNS or legacy registry is modified.
"""
from __future__ import annotations
import argparse
from dataclasses import dataclass
from datetime import datetime,timezone
import io
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import time
from urllib.error import HTTPError,URLError
from urllib.request import Request,build_opener,HTTPRedirectHandler,ProxyHandler

from content_contract import ArticlePage,SITE,sha,sponsored_render_check
from media_store import inspect_image,MAX_FILE_BYTES
from PIL import Image
from publish_plan import safe_path
from stage_publish import STAGE_ORIGIN,json_bytes,verify_stage,OVERRIDES,AUTHORITY

VERSION=4
PUBLIC_BASE="https://images.treasurecoast.today"
EXT={"image/jpeg":"jpg","image/png":"png","image/webp":"webp"}
HEX=re.compile(r"[a-f0-9]{64}\Z")
HOST=re.compile(r"(?:[a-z]{2,4}\.)?storage\.bunnycdn\.com\Z")
ZONE=re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}\Z")
TRANSIENT={408,425,429,500,502,503,504}


def private_path(path):
    p=Path(path).expanduser().resolve()
    if any((d/".git").exists() or ((d/"archive.json").is_file() and (d/"articles").is_dir()) for d in (p,*p.parents)):
        raise ValueError("Delivery packages must remain outside website/worktree directories")
    return p


@dataclass(frozen=True,repr=False)
class Config:
    host:str
    zone:str
    password:str
    public_base:str=PUBLIC_BASE

    def __post_init__(self):
        if not HOST.fullmatch(self.host) or not ZONE.fullmatch(self.zone) or self.public_base!=PUBLIC_BASE:
            raise ValueError("Invalid Bunny regional storage host, zone name or TCT CDN origin")
        if not self.password or any(ord(c)<33 or ord(c)>126 for c in self.password):
            raise ValueError("Bunny storage-zone credential is missing or invalid")

    @classmethod
    def from_env(cls):
        host=os.getenv("BUNNY_STORAGE_API_HOST","").strip().lower()
        if not host:
            region=os.getenv("BUNNY_STORAGE_REGION","").strip().lower()
            host=("storage.bunnycdn.com" if region in ("","de","frankfurt") else region+".storage.bunnycdn.com")
        if host.startswith("https://"):host=host[8:]
        host=host.rstrip("/")
        return cls(host,os.getenv("BUNNY_STORAGE_ZONE_NAME","").strip(),os.getenv("BUNNY_STORAGE_ZONE_PASSWORD",""),
                   os.getenv("BUNNY_CDN_BASE_URL","").strip().rstrip("/"))

    def public(self):
        return {"storage_host":self.host,"zone":self.zone,"public_base":self.public_base}


@dataclass(frozen=True)
class Response:
    status:int
    mime:str=""
    data:bytes=b""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


class HTTPS:
    """Network transport: no redirects or proxy credential propagation."""
    def __init__(self):
        self.opener=build_opener(ProxyHandler({}),NoRedirect())

    def request(self,method,url,headers,body=None):
        try:
            with self.opener.open(Request(url,data=body,headers=headers,method=method),timeout=20) as response:
                status=response.status
                mime=(response.headers.get("Content-Type") or "").split(";",1)[0].strip().lower()
                if method!="GET" or status!=200:return Response(status,mime)
                declared=response.headers.get("Content-Length")
                if declared and int(declared)>MAX_FILE_BYTES:raise ValueError("Remote image exceeds the permitted size")
                data=response.read(MAX_FILE_BYTES+1)
                if len(data)>MAX_FILE_BYTES:raise ValueError("Remote image exceeds the permitted size")
                return Response(status,mime,data)
        except HTTPError as e:
            # Do not include arbitrary remote response text or credentials.
            e.close();return Response(e.code)
        except (URLError,TimeoutError,OSError) as e:
            raise ConnectionError("Bunny request failed; verify connectivity and regional storage settings") from None


def asset_identity(data):
    mime,w,h,_=inspect_image(data)
    with Image.open(io.BytesIO(data)) as image:
        if 34853 in image.getexif():
            raise ValueError("Image contains EXIF GPS metadata; remove location metadata and re-stage before public delivery")
    digest=sha(data)
    key=f"articles/{digest[:2]}/{digest}.{EXT[mime]}"
    return {"digest":digest,"storage_key":key,"public_url":PUBLIC_BASE+"/"+key,"mime":mime,"width":w,"height":h,"size":len(data)}


class Bunny:
    def __init__(self,config,transport=None,*,sleep=time.sleep,attempts=4):
        self.config=config;self.transport=HTTPS() if transport is None else transport
        self.mode="bunny_verified" if transport is None else "simulated"
        self.sleep=sleep;self.attempts=max(1,min(5,attempts))

    def storage(self,key):
        return "https://"+self.config.host+"/"+self.config.zone+"/"+key

    def get(self,url,*,storage=False):
        headers={"Accept-Encoding":"identity","Accept":"image/*"}
        if storage:headers["AccessKey"]=self.config.password
        return self.transport.request("GET",url,headers)

    def verified_get(self,identity,*,storage=False,allow_missing=False):
        target=self.storage(identity["storage_key"]) if storage else identity["public_url"]
        for n in range(self.attempts):
            try:r=self.get(target,storage=storage)
            except ConnectionError:
                if n+1==self.attempts:raise
            else:
                if r.status==200:
                    allowed={identity["mime"]}|({"application/octet-stream",""} if storage else set())
                    if r.mime not in allowed or len(r.data)!=identity["size"] or sha(r.data)!=identity["digest"]:
                        raise ValueError(("Storage" if storage else "CDN")+" bytes or MIME disagree with the immutable asset; refuse replacement")
                    return True
                if r.status==404 and allow_missing:return False
                if r.status not in TRANSIENT|{404}:
                    raise ValueError(("Storage" if storage else "CDN")+" verification returned HTTP "+str(r.status))
                if n+1==self.attempts:raise ValueError(("Storage" if storage else "CDN")+" verification did not become available (HTTP "+str(r.status)+")")
            self.sleep(min(4,2**n))
        raise ValueError("Remote verification exhausted")

    def verify(self,identity):
        self.verified_get(identity,storage=True)
        self.verified_get(identity,storage=False)

    def ensure(self,data):
        identity=asset_identity(data)
        if self.verified_get(identity,storage=True,allow_missing=True):
            disposition="reused"
        else:
            disposition="uploaded"
            for n in range(self.attempts):
                try:
                    result=self.transport.request("PUT",self.storage(identity["storage_key"]),
                        {"AccessKey":self.config.password,"Content-Type":identity["mime"],
                         "Checksum":identity["digest"].upper(),"Accept-Encoding":"identity"},data)
                except ConnectionError:
                    result=None
                if result is not None and result.status==201:
                    break
                if result is not None and result.status not in TRANSIENT:
                    raise ValueError("Bunny upload rejected (HTTP "+str(result.status)+")")
                # An interrupted PUT may have succeeded. Re-read instead of
                # blindly repeating a write to the same content-addressed key.
                if self.verified_get(identity,storage=True,allow_missing=True):
                    disposition="recovered_after_uncertain_put";break
                if n+1==self.attempts:raise ValueError("Bunny upload could not be verified")
                self.sleep(min(4,2**n))
        self.verify(identity)
        return {**identity,"provider":"bunny","origin_sha256":identity["digest"],"cdn_sha256":identity["digest"],
                "mode":self.mode,"disposition":disposition,"verified_at":datetime.now(timezone.utc).isoformat()}


def stage_digest(stage):
    return sha((Path(stage)/"manifest.json").read_bytes())


def source_media(stage):
    m=verify_stage(stage)
    if m["version"]!=2 or not m.get("assets"):raise ValueError("Choose a verified version-2 media stage with new local assets")
    return m


def mapping_for(source,receipts,mode="bunny_verified"):
    if len(receipts)!=len(source["assets"]):raise ValueError("Delivery receipts do not cover every staged original")
    by_digest={r["digest"]:r for r in receipts}
    if len(by_digest)!=len(receipts):raise ValueError("Duplicate delivered object identity")
    result={}
    for a in source["assets"]:
        r=by_digest.get(a["digest"])
        if not r:raise ValueError("Missing delivered asset")
        if mode=="staging_verified":
            from staging_media import validate_receipt
            validate_receipt(r)
            if any(r[k]!=a[k] for k in ("mime","width","height")):
                raise ValueError("Private staging receipt differs from original")
            result[a["url"]]=r["public_url"]
            continue
        key=f"articles/{a['digest'][:2]}/{a['digest']}.{EXT[a['mime']]}"
        if (r["storage_key"]!=key or r["public_url"]!=PUBLIC_BASE+"/"+key or
            r["origin_sha256"]!=a["digest"] or r["cdn_sha256"]!=a["digest"] or
            any(r[k]!=a[k] for k in ("mime","width","height")) or r["provider"]!="bunny"):
            raise ValueError("Delivery receipt disagrees with staged asset identity")
        result[a["url"]]=r["public_url"]
    return result


def mapped(data,mapping):
    for old,new in mapping.items():data=data.replace(old.encode(),new.encode())
    if STAGE_ORIGIN.encode() in data:raise ValueError("Unresolved reserved stage URL in delivered surface")
    return data


def deliver(stage,output,client,confirm):
    """Upload only a copied, verified package; no production writes."""
    stage=private_path(stage);output=private_path(output)
    if output.exists() or output.is_relative_to(stage) or stage.is_relative_to(output):
        raise ValueError("Select a new private delivery directory separate from the source stage")
    if stage_digest(stage)!=confirm:raise ValueError("Confirm the exact reviewed stage manifest digest")
    m=source_media(stage)
    output.parent.mkdir(parents=True,exist_ok=True)
    tmp=Path(tempfile.mkdtemp(prefix=".bunny-delivery-",dir=output.parent))
    try:
        source=tmp/"source";source.mkdir()
        shutil.copy2(stage/"manifest.json",source/"manifest.json")
        for prefix in ("before","rendered"):
            shutil.copytree(stage/prefix,source/prefix)
        m=source_media(source)
        if stage_digest(source)!=confirm:raise ValueError("Stage changed while preparing delivery")
        receipts=[];originals=[]
        # Validate every image locally before making the first public write.
        for a in m["assets"]:
            data=safe_path(source,"rendered/"+a["path"]).read_bytes()
            if sha(data)!=a["digest"]:raise ValueError("Private original changed")
            asset_identity(data);originals.append(data)
        for data in originals:
            receipts.append(client.ensure(data))
        mapping=mapping_for(m,receipts,client.mode)
        files=[]
        asset_paths={a["path"] for a in m["assets"]}
        for f in m["files"]:
            rel=f["path"]
            if rel in asset_paths:continue
            raw=safe_path(source,"rendered/"+rel).read_bytes();new=mapped(raw,mapping)
            if f["before_sha256"] is None:raise ValueError("Unexpected new publication file in media stage")
            prior=safe_path(source,"before/"+rel).read_bytes()
            for prefix,data in (("before",prior),("rendered",new)):
                target=safe_path(tmp,prefix+"/"+rel);target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(data)
            files.append({**f,"after_sha256":sha(new)})
        result={"version":5 if client.mode=="staging_verified" else VERSION,
                "mode":"private_cloudflare_media_delivery" if client.mode=="staging_verified" else "private_bunny_delivery",
                "production_enabled":False,"cutover_allowed":False,
                "delivery_mode":client.mode,"source_stage_digest":confirm,"delivery_config":client.config.public(),
                "slug":m["slug"],"publication_id":m["publication_id"],"revision":m["revision"],"source_digest":m["source_digest"],
                "featured_changed":m["featured_changed"],"asset_url":mapping.get(m["asset_url"],m["asset_url"]),
                "gallery_count":m["gallery_count"],"sponsored":m["sponsored"],"assets":receipts,
                "files":files,"files_scanned":m["files_scanned"],"unmapped_reference_count":m["unmapped_reference_count"],
                "limitations":["Private verified delivery package, not a deployment or an approved editorial revision",
                               "Original stage-only override record is not production authority",
                               "Remote objects can remain unreferenced after an interrupted delivery; retry safely by immutable digest"]}
        (tmp/"manifest.json").write_bytes(json_bytes(result));verify_delivery(tmp)
        if output.exists():raise ValueError("Delivery destination already exists")
        tmp.rename(output);return result
    except BaseException:
        shutil.rmtree(tmp,ignore_errors=True);raise


def verify_delivery(path):
    path=Path(path).resolve();m=json.loads((path/"manifest.json").read_bytes())
    private_staging=m.get("version")==5
    if private_staging:
        from staging_media import CONFIG
        scope=(m.get("mode")=="private_cloudflare_media_delivery" and m.get("delivery_mode")=="staging_verified"
               and m.get("delivery_config")==CONFIG)
    else:
        scope=(m.get("version")==VERSION and m.get("mode")=="private_bunny_delivery" and
               m.get("delivery_mode") in ("bunny_verified","simulated") and m.get("delivery_config",{}).get("public_base")==PUBLIC_BASE)
    if not scope or m.get("production_enabled") is not False or m.get("cutover_allowed") is not False:
        raise ValueError("Invalid private delivery manifest")
    source=path/"source";sm=source_media(source)
    if stage_digest(source)!=m["source_stage_digest"]:raise ValueError("Delivered source stage digest differs")
    for k in ("slug","publication_id","revision","source_digest","featured_changed","gallery_count","sponsored","files_scanned","unmapped_reference_count"):
        if m[k]!=sm[k]:raise ValueError("Delivery manifest source identity mismatch: "+k)
    mapping=mapping_for(sm,m["assets"],m["delivery_mode"])
    if m["asset_url"]!=mapping.get(sm["asset_url"],sm["asset_url"]):raise ValueError("Delivered feature URL disagrees with source")
    for a,r in zip(sorted(sm["assets"],key=lambda x:x["digest"]),sorted(m["assets"],key=lambda x:x["digest"])):
        data=safe_path(source,"rendered/"+a["path"]).read_bytes()
        if private_staging:
            from staging_media import receipt_identity
            ident=receipt_identity(data)
        else:ident=asset_identity(data)
        if any(r.get(k)!=v for k,v in ident.items()) or r.get("mode")!=m["delivery_mode"]:
            raise ValueError("Invalid delivered byte identity")
    asset_paths={a["path"] for a in sm["assets"]}
    expected={f["path"]:f for f in sm["files"] if f["path"] not in asset_paths}
    seen=set()
    for f in m["files"]:
        rel=f["path"]
        if rel in seen or rel not in expected:raise ValueError("Unexpected delivered surface")
        seen.add(rel);orig=expected[rel]
        if f["before_sha256"]!=orig["before_sha256"]:raise ValueError("Delivery altered rollback identity")
        old=safe_path(path,"before/"+rel).read_bytes();new=safe_path(path,"rendered/"+rel).read_bytes()
        if sha(old)!=orig["before_sha256"] or sha(new)!=f["after_sha256"] or new!=mapped(safe_path(source,"rendered/"+rel).read_bytes(),mapping):
            raise ValueError("Delivery surface checksum or URL mapping mismatch: "+rel)
    if seen!=set(expected):raise ValueError("Missing delivered publication surfaces")
    for prefix in ("before","rendered"):
        if {p.relative_to(path/prefix).as_posix() for p in (path/prefix).rglob("*") if p.is_file()}!=seen:raise ValueError("Unexpected files in delivery inventory")
    row=next(r for r in json.loads((path/"rendered/archive.json").read_bytes()) if r["slug"]==m["slug"])
    page=(path/"rendered/articles"/(m["slug"]+".html")).read_text()
    evidence=ArticlePage(page).evidence()
    if row["image_url"]!=m["asset_url"] or evidence["canonical_links"]!=[SITE+"/articles/"+m["slug"]+".html"]:
        raise ValueError("Delivered archive or canonical route mismatch")
    gallery=row.get("carousel_images") or []
    if gallery and [p["url"] for p in gallery]!=[x.get("src") for x in evidence["hero_images"]]:raise ValueError("Delivered gallery disagrees with archive")
    if m["featured_changed"] and (evidence["meta"].get("og:image")!=[m["asset_url"]] or evidence["meta"].get("twitter:image")!=[m["asset_url"]]):
        raise ValueError("Delivered social feature disagrees with archive")
    if m["sponsored"] and not sponsored_render_check(page,m["slug"])["passed"]:raise ValueError("Delivered sponsored article violates ad exclusion")
    return m


def revalidate_delivery(path,client,*,allow_simulated=False,private_staging=False):
    m=verify_delivery(path)
    if (m["delivery_mode"]!=client.mode or
            (client.mode=="staging_verified" and not private_staging) or
            (client.mode not in ("bunny_verified","staging_verified") and not allow_simulated)):
        raise ValueError("Simulated delivery cannot authorize production media")
    if m["delivery_config"]!=client.config.public():raise ValueError("Delivery configuration does not match the verified zone")
    for r in m["assets"]:client.verify(r)
    return m


def main():
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest="cmd",required=True)
    q=sub.add_parser("inspect");q.add_argument("stage",type=Path)
    q=sub.add_parser("deliver");q.add_argument("stage",type=Path);q.add_argument("output",type=Path);q.add_argument("--confirm-stage",required=True);q.add_argument("--allow-public-upload",action="store_true")
    q=sub.add_parser("verify");q.add_argument("output",type=Path);q.add_argument("--remote",action="store_true")
    args=p.parse_args()
    if args.cmd=="inspect":
        m=source_media(args.stage);result={"stage_digest":stage_digest(args.stage),"slug":m["slug"],"assets":m["assets"],"public_upload":False,"notice":"Original encoded bytes, including remaining metadata, will be public; review rights and privacy before uploading."}
    elif args.cmd=="deliver":
        if not args.allow_public_upload:raise ValueError("Public object upload requires explicit --allow-public-upload after reviewing image rights and the exact stage")
        result=deliver(args.stage,args.output,Bunny(Config.from_env()),args.confirm_stage)
    else:
        result=revalidate_delivery(args.output,Bunny(Config.from_env())) if args.remote else verify_delivery(args.output)
    print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=="__main__":main()

