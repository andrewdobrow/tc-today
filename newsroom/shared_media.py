"""Private shared media: verified immutable storage, no public delivery on upload.

Only the dedicated machine identity ever contacts the private Storage bucket.
The editorial operator's own token and scoped editor key govern reservations,
metadata and draft revision references. Browser gets verified thumbnails only.
"""
from __future__ import annotations
import io
import json
import re
import threading
import time
from urllib.request import Request,build_opener,ProxyHandler
from urllib.error import HTTPError,URLError
from urllib.parse import quote

from content_contract import canonical_json,sha
from remote_authority import URL,jwt_role,NoRedirect
import media_store

BUCKET="tct-newsroom-private"
MAX_PREVIEW=2*1024*1024
EXT={"image/jpeg":"jpg","image/png":"png","image/webp":"webp"}
HEX=media_store.DIGEST


class MediaError(ValueError):pass


def keys(digest,mime,preview_digest):
    if not isinstance(digest,str) or not HEX.fullmatch(digest) or not isinstance(preview_digest,str) or not HEX.fullmatch(preview_digest) or mime not in EXT:
        raise MediaError("Invalid private media identity.")
    return ("original/"+digest[:2]+"/"+digest+"."+EXT[mime],
            "preview/"+digest[:2]+"/"+digest+"/"+preview_digest+".webp")


def validate_asset(a,*,ready=True):
    if not isinstance(a,dict):raise MediaError("Shared image is not available.")
    try:
        original,preview=keys(a["digest"],a["mime"],a["preview_digest"])
        if (a["original_key"]!=original or a["preview_key"]!=preview or type(a["ready"]) is not bool or
            (ready and not a["ready"]) or type(a["size"]) is not int or not 0<a["size"]<=media_store.MAX_FILE_BYTES or
            type(a["preview_size"]) is not int or not 0<a["preview_size"]<=MAX_PREVIEW or
            type(a["width"]) is not int or type(a["height"]) is not int or
            not 0<a["width"]<=media_store.MAX_DIMENSION or not 0<a["height"]<=media_store.MAX_DIMENSION or
            a["width"]*a["height"]>media_store.MAX_PIXELS or not isinstance(a["filename"],str) or
            not isinstance(a["created_at"],str)):
            raise MediaError("Invalid shared image metadata.")
    except (KeyError,TypeError):raise MediaError("Invalid shared image metadata.") from None
    return a


def public_metadata(a):
    a=validate_asset(a)
    # Never disclose the private object keys or private storage credentials.
    return {k:a[k] for k in ("digest","filename","mime","width","height","size","created_at")}|{
        "reference":media_store.reference_for_digest(a["digest"]),"preview":"/media/asset/"+a["digest"]}


def verify_bytes(data,digest,size):
    if not isinstance(data,bytes) or len(data)!=size or sha(data)!=digest:
        raise MediaError("Private image bytes failed integrity verification; refusing replacement.")
    return data


class MachineSession:
    """Refresh a dedicated, narrowly scoped Auth account; no service-role key."""
    def __init__(self,url,public_key,email,password,opener=None):
        if not URL.fullmatch(url or "") or not(public_key and (public_key.startswith("sb_publishable_") or jwt_role(public_key)=="anon")) or not email or not password:
            raise MediaError("Private media machine configuration is invalid.")
        self.url=url;self.public_key=public_key;self._email=email;self._password=password
        self.opener=opener or build_opener(ProxyHandler({}),NoRedirect())
        self._token=None;self._expires=0;self._lock=threading.Lock()
    def token(self):
        with self._lock:
            if self._token and time.monotonic()<self._expires:return self._token
            request=Request(self.url+"/auth/v1/token?grant_type=password",
              data=canonical_json({"email":self._email,"password":self._password}).encode(),
              headers={"apikey":self.public_key,"Content-Type":"application/json","Accept":"application/json"},method="POST")
            try:
                with self.opener.open(request,timeout=20) as response:
                    raw=response.read(512*1024+1)
                    if response.status!=200 or len(raw)>512*1024:raise MediaError("Media machine sign-in failed.")
                result=json.loads(raw);token=result["access_token"];expires=result["expires_in"]
                if jwt_role(token)!="authenticated" or type(expires) is not int or expires<45:raise MediaError("Media machine sign-in failed.")
                self._token=token;self._expires=time.monotonic()+min(expires-30,3300);return token
            except HTTPError as err:
                err.close();raise MediaError("Media machine sign-in failed.") from None
            except (ValueError,KeyError,TypeError,OSError,URLError):
                raise MediaError("Media machine sign-in failed.") from None


class Storage:
    def __init__(self,machine,opener=None):
        self.machine=machine;self.opener=opener or build_opener(ProxyHandler({}),NoRedirect())
    def verify_identity(self):
        # An ordinary operator or service-role key is never an acceptable machine.
        req=Request(self.machine.url+"/rest/v1/rpc/tct_newsroom_media_machine",data=b"{}",
          headers={"apikey":self.machine.public_key,"Authorization":"Bearer "+self.machine.token(),"Content-Type":"application/json"},method="POST")
        try:
            with self.opener.open(req,timeout=15) as r:
                if r.status!=200 or json.loads(r.read(128)) is not True:raise MediaError("Media machine not enabled.")
        except (HTTPError,URLError,OSError,ValueError):raise MediaError("Media machine not enabled.") from None
    def _request(self,method,key,mime=None,data=None):
        if not re.fullmatch(r"(original/[0-9a-f]{2}/[0-9a-f]{64}\.(?:jpg|png|webp)|preview/[0-9a-f]{2}/[0-9a-f]{64}/[0-9a-f]{64}\.webp)",key):
            raise MediaError("Invalid immutable storage key.")
        path=("/storage/v1/object/authenticated/" if method=="GET" else "/storage/v1/object/")+BUCKET+"/"+quote(key,safe="/")
        headers={"apikey":self.machine.public_key,"Authorization":"Bearer "+self.machine.token(),"Accept-Encoding":"identity","Cache-Control":"no-store"}
        if method=="POST":headers.update({"Content-Type":mime,"x-upsert":"false"})
        req=Request(self.machine.url+path,data=data,headers=headers,method=method)
        try:
            with self.opener.open(req,timeout=35) as r:
                kind=(r.headers.get("Content-Type") or "").split(";",1)[0].strip().lower()
                raw=r.read(media_store.MAX_FILE_BYTES+1) if method=="GET" and r.status==200 else b""
                if len(raw)>media_store.MAX_FILE_BYTES:raise MediaError("Private media response exceeds the size limit.")
                return r.status,kind,raw
        except HTTPError as err:
            code=err.code;err.close();return code,"",b""
        except (URLError,TimeoutError,OSError):
            raise MediaError("Private media storage unavailable; retry the upload safely.") from None
    def get(self,key,digest,size,mime):
        status,kind,data=self._request("GET",key)
        if status!=200 or kind not in (mime,"application/octet-stream"):
            raise MediaError("Private image is missing or unavailable.")
        return verify_bytes(data,digest,size)
    def ensure(self,key,data,digest,size,mime):
        verify_bytes(data,digest,size)
        status,kind,existing=self._request("GET",key)
        if status==200:
            if kind not in (mime,"application/octet-stream"):raise MediaError("Private image has unexpected MIME.")
            verify_bytes(existing,digest,size);return
        if status not in (400,404):raise MediaError("Private storage refused the read.")
        # A conflict or interrupted upload can mean the immutable object exists.
        # Never upsert and always independently read the exact bytes after POST.
        try:self._request("POST",key,mime,data)
        except MediaError:pass
        self.get(key,digest,size,mime)


def upload(backend,storage,data,filename):
    mime,w,h,preview=media_store.inspect_image(data)
    # Existing Bunny policy forbids publishing EXIF GPS data. Catch it while
    # still private and before a reservation or upload is made.
    from PIL import Image
    with Image.open(io.BytesIO(data)) as im:
        if 34853 in im.getexif():raise MediaError("Remove GPS location metadata from this image before uploading.")
    digest=sha(data);pd=sha(preview)
    if len(preview)>MAX_PREVIEW:raise MediaError("Private image preview exceeds its size limit.")
    storage.verify_identity()
    a=validate_asset(backend.media_reserve(digest,media_store.clean_filename(filename),mime,w,h,len(data),pd,len(preview)),ready=False)
    if a["digest"]!=digest or a["mime"]!=mime or a["size"]!=len(data) or (a["width"],a["height"])!=(w,h):
        raise MediaError("Shared asset reservation disagrees with the original.")
    if a["ready"]:
        # A duplicate is a read/reuse, not a new write; don't regenerate an
        # existing immutable preview when encoder versions change.
        storage.get(a["original_key"],digest,len(data),mime)
        storage.get(a["preview_key"],a["preview_digest"],a["preview_size"],"image/webp")
        return public_metadata(a)
    if a["preview_digest"]!=pd or a["preview_size"]!=len(preview):raise MediaError("Shared preview reservation changed.")
    storage.ensure(a["original_key"],data,digest,len(data),mime)
    storage.ensure(a["preview_key"],preview,pd,len(preview),"image/webp")
    final=validate_asset(backend.media_finalize(digest,pd))
    if final["digest"]!=digest or final["preview_digest"]!=pd:raise MediaError("Unverified media completion.")
    return public_metadata(final)


def referenced(payload):
    refs=[payload["image_url"]]
    if payload.get("carousel_json") is not None:
        gallery=json.loads(payload["carousel_json"])
        if not isinstance(gallery,list) or len(gallery)>30:raise MediaError("Invalid saved carousel.")
        refs.extend(p["url"] for p in gallery)
    return refs


def require_refs(backend,storage,refs):
    for ref in set(refs):
        if isinstance(ref,str) and ref.startswith("tct-media:"):
            digest=media_store.digest_of_reference(ref)
            if not digest or storage is None:raise MediaError("Shared image storage is unavailable.")
            a=validate_asset(backend.media_read(digest))
            if a["digest"]!=digest:raise MediaError("Shared image identity mismatch.")


def hydrate(db,backend,storage,payload):
    """Materialize verified bytes only in the ephemeral stage SQLite mirror."""
    refs=referenced(payload)
    digests={media_store.digest_of_reference(ref) for ref in refs if isinstance(ref,str) and ref.startswith("tct-media:")}
    if not digests:return
    if None in digests or storage is None:raise MediaError("Shared image storage is unavailable.")
    # Bound total resident originals in this preview (up to 128 MiB per stage).
    assets=[validate_asset(backend.media_read(d)) for d in sorted(digests)]
    if {a["digest"] for a in assets}!=digests or sum(a["size"]+a["preview_size"] for a in assets)>128*1024*1024:
        raise MediaError("Shared staged media exceeds the safety limit or has a mismatched identity.")
    storage.verify_identity()
    with db:
        for a in assets:
            original=storage.get(a["original_key"],a["digest"],a["size"],a["mime"])
            preview=storage.get(a["preview_key"],a["preview_digest"],a["preview_size"],"image/webp")
            mime,w,h,_=media_store.inspect_image(original)
            if (mime,w,h)!=(a["mime"],a["width"],a["height"]):raise MediaError("Shared original metadata differs.")
            db.execute("INSERT INTO local_media VALUES(?,?,?,?,?,?,?,?,?)",
              (a["digest"],a["filename"],mime,w,h,a["size"],a["created_at"],original,preview))


def thumbnail(backend,storage,digest):
    if not isinstance(digest,str) or not HEX.fullmatch(digest):raise MediaError("Invalid image.")
    a=validate_asset(backend.media_read(digest))
    if a["digest"]!=digest:raise MediaError("Shared image identity mismatch.")
    # RLS authenticates the machine at the object read; no extra identity
    # request for every thumbnail. Verify bytes and dimensions.
    raw=storage.get(a["preview_key"],a["preview_digest"],a["preview_size"],"image/webp")
    from PIL import Image
    try:
        with Image.open(io.BytesIO(raw),formats=["WEBP"]) as image:
            if not 0<image.width<=640 or not 0<image.height<=480:raise MediaError("Invalid private preview dimensions.")
            image.load()
    except (OSError,ValueError):raise MediaError("Invalid private preview format.") from None
    return raw
