"""Private web newsroom preview. Supabase Auth + shared draft/approval RPCs.

The browser never receives the database-validation secret, access token,
password after login, private source files, or a publication credential.
No production render, push, CDN upload or deployment is available here.
"""
from __future__ import annotations
import argparse
from contextlib import closing, contextmanager
from dataclasses import dataclass,field
from http.cookies import SimpleCookie
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import sys
import traceback
import time
import tempfile
from urllib.request import Request,build_opener,ProxyHandler
from urllib.error import HTTPError,URLError
from urllib.parse import parse_qs,urlencode,urlsplit,unquote
from uuid import uuid4
from wsgiref.simple_server import make_server,WSGIRequestHandler

import newsroom as ui
import new_article as new
import shared_media as sm
import draft_reconciliation as dr
from bunny_delivery import Bunny,Config as BunnyConfig,deliver,asset_identity
from content_contract import canonical_json,sha,editorially_quarantined
from editorial_authority import approve as approve_stage,connect as ledger_connect,state,stage_hash
from remote_authority import Remote,RemoteError,NoRedirect,URL,jwt_role,mirror
from publish_transaction import private,git_text,oid,hash_id
from stage_publish import stage_revision,verify_stage,STAGE_ORIGIN
from publish_plan import checkout_identity,safe_path

COOKIE="__Host-tct_newsroom"
SESSION_SECONDS=1800
REVIEW_SECONDS=600
MAX_SESSIONS=64
MAX_LOGIN_RESPONSE=512*1024
PAYLOAD=(*ui.FIELDS,"body_html","carousel_json")
HEX=re.compile(r"[0-9a-f]{64}\Z")
SESSION_ID=re.compile(r"[A-Za-z0-9_-]{43}\Z")


class PolicyError(ValueError):
    """Safe, user-visible validation error (never upstream response content)."""


def publication(article):
    if article is None or not article["present"]:raise PolicyError("Article is no longer in the active source.")
    row=json.loads(article["metadata"])
    pub=row.get("publication_id")
    if (not isinstance(pub,str) or not 0<len(pub)<=512 or row.get("canonical_publication_id")!=pub
        or row.get("canonical_slug")!=article["slug"] or editorially_quarantined(row) or row.get("retired_custom")):
        raise PolicyError("This article does not have an eligible canonical publication identity.")
    return pub


def source_is_current(root,article):
    try:
        slug=article["slug"]
        paths=("archive.json","articles/"+slug+".html")
        scan={"hashes":{name:sha(safe_path(root,name).read_bytes()) for name in paths}}
        return checkout_identity(root,article,slug,scan)
    except (OSError,ValueError,TypeError):return False


class Backend(Remote):
    """Fixed RPCs, individual user token + scoped validation secret; no service key."""
    def __init__(self, *, url, public_key, token, key, generation, opener=None):
        super().__init__(url=url,public_key=public_key,operator_token=token,opener=opener)
        if not HEX.fullmatch(key):raise PolicyError("Invalid editor validation credential.")
        self._key=key;self.generation=oid(generation)
    def rpc(self,name,**args):
        return self._post("/rest/v1/rpc/tct_newsroom_"+name,{"p_key":self._key,"p_generation":self.generation,**args})
    def access(self):return self.rpc("editor_access")
    def index(self):return self.rpc("draft_index")
    def new_index(self):return self.rpc("new_draft_index")
    def new_read(self,ident):return self.rpc("new_draft_read",p_id=ident)
    def new_save(self,ident,revision,payload):
        return self.rpc("new_draft_save",p_id=ident,p_expected_revision=revision,p_payload=payload)
    def new_approve(self,event):
        from creation_authority import validate
        event=validate(event)
        if self._url!="https://utnmiraoegzopctpzxdg.supabase.co" or event["source_generation"]!=self.generation:
            raise PolicyError("New article approval requires the isolated staging generation.")
        raw=canonical_json(event);ident=sha(raw.encode())
        result=self.rpc("new_draft_withdraw" if event["kind"]=="withdraw_create" else "new_draft_approve",p_expected_head=event["previous"],p_event_json=raw,p_digest=ident)
        if (not isinstance(result,dict) or result.get("digest")!=ident
                or result.get("sequence")!=event["sequence"] or result.get("status") not in ("committed","already_committed")):
            raise RemoteError("Approval acknowledgement uncertain; reopen the draft before retrying.")
        return result

    def read(self,slug):return self.rpc("draft_read",p_slug=slug)
    def save(self,slug,pub,digest,revision,payload,baseline):
        result=self.rpc("draft_save_v2",p_slug=slug,p_publication_id=pub,p_source_digest=digest,
                        p_expected_revision=revision,p_payload=payload,p_fingerprint=baseline["fingerprint"],
                        p_source_gallery=baseline["source_gallery"])
        if not isinstance(result,dict) or result.get("revision")!=revision+1 or result.get("source_digest")!=digest:
            raise RemoteError("Unverified draft acknowledgement; reload before retrying")
        return result
    def reconcile(self,slug,pub,old_digest,digest,revision,payload,baseline,transition):
        result=self.rpc("draft_reconcile",p_slug=slug,p_publication_id=pub,p_prior_source_digest=old_digest,
                        p_source_digest=digest,p_expected_revision=revision,p_payload=payload,
                        p_fingerprint=baseline["fingerprint"],p_source_gallery=baseline["source_gallery"],p_transition=transition)
        if not isinstance(result,dict) or result.get("revision")!=revision+1 or result.get("source_digest")!=digest:
            raise RemoteError("Unverified reconciliation acknowledgement; reload before retrying")
        return result
    def append(self,*args,**kwargs):
        raise PolicyError("Approval requires a reviewed shared revision.")
    def media_access(self):return self.rpc("media_access")
    def media_list(self,query):return self.rpc("media_list",p_query=query)
    def media_read(self,digest):return self.rpc("media_read",p_digest=digest)
    def media_reserve(self,digest,filename,mime,w,h,size,pd,ps):
        return self.rpc("media_reserve",p_digest=digest,p_filename=filename,p_mime=mime,p_width=w,p_height=h,p_size=size,
                        p_preview_digest=pd,p_preview_size=ps)
    def media_finalize(self,digest,pd):return self.rpc("media_finalize",p_digest=digest,p_preview_digest=pd)
    def reviewed_append(self,raw,ident,head,review,*,delivery_digest=None,delivery_mode="none"):
        result=self.rpc("reviewed_append_v2",p_expected_head=head,p_event_json=raw,p_digest=ident,
                        p_slug=review.slug,p_revision=review.revision,p_source_digest=review.source_digest,
                        p_stage_digest=delivery_digest or review.stage_digest,p_source_stage_digest=review.stage_digest,
                        p_delivery_mode=delivery_mode)
        if not isinstance(result,dict) or result.get("digest")!=ident or result.get("status") not in ("committed","already_committed"):
            raise RemoteError("Unverified approval acknowledgement; reload before retrying")
        return result


class Auth:
    def __init__(self,url,public_key,key,generation,opener=None):
        if not URL.fullmatch(url or "") or not (public_key and (public_key.startswith("sb_publishable_") or jwt_role(public_key)=="anon")) or not HEX.fullmatch(key or ""):
            raise PolicyError("Invalid shared editor configuration; use only a publishable project key.")
        self.url=url;self.public_key=public_key;self._key=key;self.generation=oid(generation)
        self.opener=opener or build_opener(ProxyHandler({}),NoRedirect())
    def backend(self,token):
        return Backend(url=self.url,public_key=self.public_key,token=token,key=self._key,generation=self.generation,opener=self.opener)
    def login(self,email,password):
        if not isinstance(email,str) or not isinstance(password,str) or not (0<len(email)<=320 and 0<len(password)<=1024):
            raise PolicyError("Sign-in failed.")
        req=Request(self.url+"/auth/v1/token?grant_type=password",data=canonical_json({"email":email,"password":password}).encode(),
                    headers={"apikey":self.public_key,"Content-Type":"application/json","Accept":"application/json"},method="POST")
        try:
            with self.opener.open(req,timeout=20) as response:
                if response.status!=200:raise PolicyError("Sign-in failed.")
                raw=response.read(MAX_LOGIN_RESPONSE+1)
            if len(raw)>MAX_LOGIN_RESPONSE:raise PolicyError("Sign-in failed.")
            data=json.loads(raw);token=data["access_token"];expires=data["expires_in"]
            if jwt_role(token)!="authenticated" or type(expires) is not int or expires<=0:raise PolicyError("Sign-in failed.")
            access=self.backend(token).access()
            if access.get("role") not in ("reader","editor","publisher") or not access.get("actor") or access.get("generation")!=self.generation:
                raise PolicyError("Sign-in failed.")
            # Refresh token and password are intentionally discarded. Short
            # sessions force reauthentication rather than persisting bearer tokens.
            return token,min(expires,SESSION_SECONDS),access
        except HTTPError as error:
            error.close();raise PolicyError("Sign-in failed or newsroom access not granted.") from None
        except (ValueError,KeyError,TypeError,OSError,URLError):
            raise PolicyError("Sign-in failed or newsroom access not granted.") from None


@dataclass(frozen=True)
class Review:
    nonce:str
    slug:str
    revision:int
    source_digest:str
    stage_digest:str
    head:str
    expires:float
    alt:str=""
    credit:str=""
    needs_delivery:bool=False


@dataclass
class Session:
    token:str=field(repr=False)
    actor:str
    csrf:str=field(repr=False)
    expires:float
    review:Review|None=None
    publication_review:dict|None=field(default=None,repr=False)
    new_review:dict|None=field(default=None,repr=False)
    opened:dict=field(default_factory=dict,repr=False)
    lock:threading.RLock=field(default_factory=threading.RLock,repr=False)


class Sessions:
    def __init__(self):self.values={};self.lock=threading.Lock()
    def prune(self):
        now=time.monotonic()
        for sid,s in list(self.values.items()):
            if s.expires<=now:self.values.pop(sid,None)
    def create(self,token,expires,actor):
        with self.lock:
            self.prune()
            if len(self.values)>=MAX_SESSIONS:raise PolicyError("Too many active sessions. Try again later.")
            sid=secrets.token_urlsafe(32)
            self.values[sid]=Session(token,actor,secrets.token_urlsafe(32),time.monotonic()+expires)
            return sid
    def get(self,sid):
        with self.lock:self.prune();return self.values.get(sid)
    def drop(self,sid):
        with self.lock:self.values.pop(sid,None)


def read_only(path):
    db=sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True);db.row_factory=sqlite3.Row
    return db


def validated_record(record,slug):
    if record is None:return None
    if (not isinstance(record,dict) or record.get("slug")!=slug or not isinstance(record.get("publication_id"),str)
        or not isinstance(record.get("payload"),dict) or set(record["payload"])!=set(PAYLOAD) or
        type(record.get("revision")) is not int or not 1<=record["revision"]<=500 or not isinstance(record.get("saved_at"),str)
        or not isinstance(record.get("history"),list) or len(record["history"])!=record["revision"]):
        raise RemoteError("Invalid shared draft record")
    hash_id(record["source_digest"])
    if any(not isinstance(record["payload"][k],str) for k in ui.FIELDS) or any(record["payload"][k] is not None and not isinstance(record["payload"][k],str) for k in ("body_html","carousel_json")):
        raise RemoteError("Invalid shared draft fields")
    for i,h in enumerate(record["history"]):
        if not isinstance(h,dict) or h.get("revision")!=record["revision"]-i or not isinstance(h.get("saved_at"),str):
            raise RemoteError("Incomplete shared revision history")
    dr.valid(record)
    return record


class Catalog:
    def __init__(self,root,path):
        self.root=Path(root).resolve();self.path=private(path)
    @contextmanager
    def article(self,slug,record):
        if not isinstance(slug,str) or not ui.SLUG.fullmatch(slug):raise PolicyError("Invalid article.")
        record=validated_record(record,slug)
        with closing(read_only(self.path)) as src,closing(ui.connect(":memory:")) as db:
            cat=src.execute("SELECT * FROM catalog WHERE slug=?",(slug,)).fetchone()
            if cat is None:
                yield db,None
                return
            snap=src.execute("SELECT * FROM snapshots WHERE slug=? AND digest=?",(slug,cat["digest"])).fetchone()
            with db:
                db.execute("INSERT INTO snapshots VALUES(?,?,?,?,?)",tuple(snap))
                db.execute("INSERT INTO catalog VALUES(?,?,?,?,?,?,?,?)",tuple(cat))
                if record:
                    if record["source_digest"]!=cat["digest"]:
                        # Placeholder only for displaying a stale draft. Never
                        # treated as a source snapshot for staging or saving.
                        db.execute("INSERT INTO snapshots VALUES(?,?,?,?,?)",(slug,record["source_digest"],"","{}",""))
                    p=record["payload"]
                    db.execute("INSERT INTO drafts(slug,revision,source_digest,headline,teaser,body,image_url,saved_at,body_html,carousel_json) VALUES(?,?,?,?,?,?,?,?,?,?)",
                      (slug,record["revision"],record["source_digest"],*(p[k] for k in ui.FIELDS),record["saved_at"],p["body_html"],p["carousel_json"]))
            yield db,ui.get_article(db,slug)
    @contextmanager
    def index(self,records):
        if not isinstance(records,list) or len(records)>5000:raise RemoteError("Invalid shared draft index")
        with closing(read_only(self.path)) as db:
            db.execute("CREATE TEMP TABLE drafts(slug TEXT PRIMARY KEY,revision INTEGER,headline TEXT,saved_at TEXT,source_digest TEXT)")
            rows=[]
            for r in records:
                if (not isinstance(r,dict) or not ui.SLUG.fullmatch(str(r.get("slug",""))) or
                    type(r.get("revision")) is not int or not isinstance(r.get("headline"),str) or not isinstance(r.get("saved_at"),str)):
                    raise RemoteError("Invalid shared draft index record")
                hash_id(r["source_digest"])
                rows.append((r["slug"],r["revision"],r["headline"],r["saved_at"],r["source_digest"]))
            db.executemany("INSERT INTO temp.drafts VALUES(?,?,?,?,?)",rows)
            missing=db.execute("SELECT d.* FROM temp.drafts d LEFT JOIN catalog c ON c.slug=d.slug WHERE c.slug IS NULL OR c.present=0 OR c.digest<>d.source_digest").fetchall()
            yield db,missing


def checked_article(root,article,record=None):
    pub=publication(article)
    if not source_is_current(root,article):raise PolicyError("Published source changed. Refresh the server source before editing.")
    if record and (record["source_digest"]!=article["digest"] or record["publication_id"]!=pub):
        raise PolicyError("This draft is based on an older source. Preserve it for manual reconciliation.")
    return pub


def current_baseline(catalog,article):
    pub=checked_article(catalog.root,article)
    with closing(read_only(catalog.path)) as db:
        count=db.execute("SELECT count(*) FROM catalog c JOIN snapshots s USING(slug,digest) WHERE c.present=1 AND json_extract(s.metadata,'$.publication_id')=?",(pub,)).fetchone()[0]
    if count!=1:raise PolicyError("Publication identity is ambiguous.")
    try:return pub,dr.baseline(article)
    except (ValueError,TypeError):raise PolicyError("Source content or gallery requires review before editing.") from None


def save_values(catalog,backend,slug,expected,digest,values,storage=None,*,opened=None,reviewed=None):
    record=validated_record(backend.read(slug),slug)
    with catalog.article(slug,None) as (_,article):
        pub,baseline=current_baseline(catalog,article)
        target=article["digest"]
        if expected!=(record["revision"] if record else 0):
            raise PolicyError("Another editor saved a new revision. Your input is preserved in this tab; review before saving.")
        if record and record["publication_id"]!=pub:raise PolicyError("Canonical publication identity changed. Draft cannot be retargeted.")
        if digest!=target:
            # Old open tab: only a server-observed, still-identical editorial
            # baseline can move to newer bytes; never trust a hidden hash.
            if opened!=(pub,baseline["fingerprint"]):
                raise PolicyError("The article changed while you were editing. Recover your unsaved input and review the new source.")
        transition=None;virtual=record
        if record and record["source_digest"]!=target:
            if reviewed is not None:
                if reviewed!=record["source_digest"] or digest!=target:
                    raise PolicyError("Reviewed source or saved revision changed.")
                transition="reviewed"
            elif dr.equivalent(record,article,baseline):transition="equivalent"
            else:raise PolicyError("This draft conflicts with newer reporting. Review the source and saved revision.")
            virtual=dict(record,source_digest=target)
            # A saved gallery with no explicit override inherits the OLD
            # source gallery, not whatever the new source happens to show.
            if transition=="reviewed" and record["payload"]["carousel_json"] is None:
                old_gallery=dr.effective_gallery(record)
                if old_gallery is not None:virtual=dict(virtual,payload=dict(record["payload"],carousel_json=json.dumps(old_gallery,ensure_ascii=False)))
        elif reviewed is not None:raise PolicyError("Source conflict no longer matches this review.")
    with catalog.article(slug,virtual) as (db,article):
        if len(values.get("headline",""))>350 or len(values.get("teaser",""))>2000:
            raise PolicyError("Headline or teaser exceeds the supported length.")
        try:ui.save_draft(db,slug,expected,target,values,verify_references=lambda refs:sm.require_refs(backend,storage,refs))
        except ValueError:raise PolicyError("Draft content is invalid or references an unavailable shared asset.") from None
        row=ui.latest(db,slug);payload={k:row[k] for k in PAYLOAD}
        # A reviewed choice of exactly the current source gallery should retain
        # its authoritative metadata instead of carrying stale asset metadata.
        if transition=="reviewed" and values.get("carousel")==baseline["source_gallery"] and values["image_url"]==article["image_url"]:
            payload["carousel_json"]=None
        raw=canonical_json(payload)
        if len(raw.encode())>480000 or "tct-media:" in canonical_json({k:payload[k] for k in ("headline","teaser","body","body_html")}) or STAGE_ORIGIN in raw:
            raise PolicyError("Draft exceeds the size limit or contains a private/unshared image reference.")
        if transition:return backend.reconcile(slug,pub,record["source_digest"],target,expected,payload,baseline,transition)
        return backend.save(slug,pub,target,expected,payload,baseline)


def create_stage(catalog,backend,audit_path,slug,revision,dest,storage=None,alt='',credit=''):
    record=backend.read(slug)
    with catalog.article(slug,record) as (db,article):
        checked_article(catalog.root,article,record)
        if record is None or record["revision"]!=revision:
            raise PolicyError("Saved draft revision changed. Review it again.")
        if record.get("approved_digest"):raise PolicyError("This exact draft revision has already been approved.")
        issue=ui.media_review_issue(article,ui.latest(db,slug))
        if issue:raise PolicyError(issue)
        if alt or credit:raise PolicyError("Photo metadata must be saved in the article editor.")
        sm.hydrate(db,backend,storage,record["payload"])
        m=stage_revision(db,catalog.root,audit_path,slug,revision,dest)
        # Check GPS, format, dimensions and bytes before asking for public media
        # consent; Bunny repeats this verification immediately before delivery.
        for asset in m.get("assets",[]):
            asset_identity(safe_path(dest,"rendered/"+asset["path"]).read_bytes())
        if m.get("featured_changed") and not m.get("assets"):
            raise PolicyError("Featured image delivery requires verified original bytes.")
        return verify_stage(dest),record


def prepare_review(catalog,backend,audit_path,slug,revision,directory,storage=None,alt='',credit='',*,private_staging=False):
    with tempfile.TemporaryDirectory(prefix="review-",dir=directory) as tmp:
        dest=Path(tmp)/"stage";m,record=create_stage(catalog,backend,audit_path,slug,revision,dest,storage,alt,credit)
        with mirror(backend.snapshot(),directory,private_staging=private_staging) as (_,head):
            review=Review(secrets.token_urlsafe(32),slug,revision,record["source_digest"],stage_hash(dest),head,time.monotonic()+REVIEW_SECONDS,alt,credit,bool(m.get("assets")))
        # The rendered archive stage is verified; show exact proposed image
        # order/captions and lead, not a client-supplied gallery on confirmation.
        from editorial_authority import article_row
        old=article_row((dest/"before/archive.json").read_bytes(),slug)
        new=article_row((dest/"rendered/archive.json").read_bytes(),slug)
        from content_contract import ArticlePage
        from inline_presentation import editorial_html
        reviewed_body=ArticlePage((dest/"rendered"/"articles"/(slug+".html")).read_text()).evidence()["body_html"]
        m=dict(m,review_body_html=ui.sanitize(editorial_html(reviewed_body)),review_media={"old_lead":old.get("image_url"),"lead":new.get("image_url"),
                               "old_gallery":old.get("carousel_images") or [],"gallery":new.get("carousel_images") or []})
        return review,m,record


def commit_review(catalog,backend,audit_path,review,directory,storage=None,delivery_client=None,public_consent=False,source_current=None,*,private_staging=False,private_media_consent=False):
    if time.monotonic()>review.expires:raise PolicyError("Review expired. Create a new private review.")
    with tempfile.TemporaryDirectory(prefix="confirm-",dir=directory) as tmp:
        dest=Path(tmp)/"stage";m,record=create_stage(catalog,backend,audit_path,review.slug,review.revision,dest,storage,review.alt,review.credit)
        if record["source_digest"]!=review.source_digest or stage_hash(dest)!=review.stage_digest:
            raise PolicyError("Reviewed draft or rendered output changed. Review it again.")
        if bool(m.get("assets"))!=review.needs_delivery:
            raise PolicyError("Review delivery requirement changed. Review again.")
        with mirror(backend.snapshot(),directory,private_staging=private_staging) as (ledger,head):
            if head!=review.head:raise PolicyError("Editorial approvals changed. Review this draft again.")
            approved=dest;delivery_mode="none";delivery_attempted=False
            try:
                if source_current and not source_current():raise PolicyError("Newer source is available. Refresh and review again.")
                if review.needs_delivery:
                    if private_staging:
                        if not private_media_consent or storage is None or delivery_client is not None:
                            raise PolicyError("Private staging media requires verified storage and explicit staging-only approval.")
                        from staging_media import Client
                        delivery_client=Client(backend,storage)
                    elif not public_consent or delivery_client is None or delivery_client.mode!="bunny_verified":
                        raise PolicyError("Public media delivery requires an enabled real Bunny client and explicit consent.")
                    # A competing save during delivery is rejected by database CAS;
                    # immutable unreferenced CDN objects may remain.
                    approved=Path(tmp)/"delivery";delivery_attempted=True
                    deliver(dest,approved,delivery_client,review.stage_digest)
                    delivery_mode=delivery_client.mode
                final_digest=stage_hash(approved)
                with closing(ledger_connect(ledger,create=True)) as db:
                    event=approve_stage(db,approved,head,final_digest,delivery_client=delivery_client if review.needs_delivery else None,private_staging=private_staging)
                    raw,ident=db.execute("SELECT event,digest FROM events WHERE seq=?",(event["sequence"],)).fetchone()
                if source_current and not source_current():raise PolicyError("Newer source is available. Refresh and review again.")
                if review.needs_delivery:
                    return backend.reviewed_append(raw,ident,head,review,delivery_digest=final_digest,delivery_mode=delivery_mode)
                return backend.reviewed_append(raw,ident,head,review)
            except Exception:
                if delivery_attempted:
                    if private_staging:
                        raise PolicyError("Private image verification or approval could not be confirmed. No public image or site deployment occurred. Inspect the revision before retrying.") from None
                    raise PolicyError("Delivery or approval could not be confirmed. Some immutable public CDN images may remain unreferenced. No site deployment was triggered; inspect the saved revision before retrying.") from None
                raise



def creation_state(backend,directory):
    with mirror(backend.snapshot(),directory,private_staging=True) as (ledger,head),closing(ledger_connect(ledger)) as db:
        verified,active,events=state(db)
        if verified!=head:raise PolicyError("Approval chain changed; review again.")
        return head,active,len(events)+1


def creation_identity(saved,active):
    from creation_authority import identity
    if not saved.get("approved"):return None
    reservation=saved["approved"]
    prior=next((e for e in active.values() if e.get("id")==reservation["digest"]),None)
    if not prior or prior.get("kind")!="create" or prior["draft_id"]!=saved["id"] or new.withdrawn(saved):
        raise PolicyError("Reserved article changed. Reopen the draft.")
    return identity(prior)


def prepare_creation_review(root,backend,saved,directory,storage):
    from first_publication import prepare, ET_ZONE
    from creation_authority import event
    from creation_projection import prepare as project
    from datetime import datetime
    if new.current(saved) or new.withdrawn(saved):raise PolicyError("This draft is already approved or withdrawn.")
    stamp=datetime.now(ET_ZONE).replace(microsecond=0)
    head,active,sequence=creation_state(backend,directory)
    result=prepare(root,saved,directory,backend=backend,storage=storage,now=stamp,include_material=True,identity=creation_identity(saved,active))
    approval=event(saved,result,head,sequence,backend.generation,stamp,active)
    # Rehearse all immutable new article identities together before adding
    # another to the chain. Existing edit replay runs again at deployment.
    with tempfile.TemporaryDirectory(prefix="creation-review-",dir=directory) as tmp:
        paths=project(root,Path(tmp)/"projection",[e for e in active.values() if e.get("kind")=="create" and e["draft_id"]!=saved["id"]]+[approval])
    if creation_state(backend,directory)[0]!=head or new.record(backend.new_read(saved["id"]),saved["id"])!=saved:
        raise PolicyError("The saved draft or approval queue changed during review. Review again.")
    return {k:v for k,v in result.items() if k!="material"},{
        "nonce":secrets.token_urlsafe(32),"event":approval,"projected_files":len(paths),
        "expires":time.monotonic()+REVIEW_SECONDS}


def commit_creation_review(root,backend,directory,storage,review):
    from first_publication import prepare,ET_ZONE
    from creation_authority import event
    from datetime import datetime
    if time.monotonic()>review["expires"]:raise PolicyError("Review expired. Run the site-engine check again.")
    expected=review["event"];stamp=datetime.fromisoformat(expected["approved_at"])
    if stamp.astimezone(ET_ZONE).date()!=datetime.now(ET_ZONE).date():
        raise PolicyError("Publication date changed. Review the draft again.")
    ident=expected["draft_id"];saved=new.record(backend.new_read(ident),ident)
    if not saved or new.current(saved) or new.withdrawn(saved) or saved["revision"]!=expected["saved_revision"]:
        raise PolicyError("Draft changed or was already approved. Reopen it.")
    head,active,sequence=creation_state(backend,directory)
    if head!=expected["previous"] or sequence!=expected["sequence"] or backend.generation!=expected["source_generation"]:
        raise PolicyError("Approval queue or generation changed. Review the draft again.")
    result=prepare(root,saved,directory,backend=backend,storage=storage,now=stamp,include_material=True,identity=creation_identity(saved,active))
    actual=event(saved,result,head,sequence,backend.generation,stamp,active)
    if actual!=expected:raise PolicyError("Reviewed draft or photo bytes changed. Review again.")
    # The RPC atomically compares the saved revision, approval head and
    # reserved route. An ambiguous response is never blindly retried.
    return backend.new_approve(actual)


def form(e):
    if e.get("HTTP_TRANSFER_ENCODING") or e.get("CONTENT_TYPE","").split(";")[0]!="application/x-www-form-urlencoded":
        raise PolicyError("Unsupported request type.")
    try:size=int(e.get("CONTENT_LENGTH","0"))
    except ValueError:raise PolicyError("Invalid request length.") from None
    if not 0<size<=ui.LIMIT:raise PolicyError("Request exceeds the size limit.")
    data=e["wsgi.input"].read(size)
    if len(data)!=size:raise PolicyError("Incomplete request.")
    try:fields=parse_qs(data.decode("utf-8"),keep_blank_values=True,max_num_fields=24,strict_parsing=True)
    except (UnicodeError,ValueError):raise PolicyError("Invalid form.") from None
    if any(len(v)!=1 for v in fields.values()):raise PolicyError("Duplicate form field.")
    return {k:v[0] for k,v in fields.items()}


def recovery_markup(actor,slug,record,article,baseline,q):
    ack=q.get("recovery",[""])[0] if q.get("saved")==["1"] else ""
    if not re.fullmatch(r"[0-9a-f]{32}",ack):ack=""
    return ('<section id="draft-recovery" class="panel" data-key="'+sha((actor+"|"+slug).encode())+'" data-fingerprint="'+(baseline["fingerprint"] if baseline else "")+
            '" data-revision="'+str(record["revision"] if record else 0)+'" data-digest="'+(article["digest"] if article else "")+
            '" data-ack="'+ack+'"><h3>Unsaved work</h3><p id="recovery-status" class="muted">Changes can be recovered in this browser tab until saved, discarded or the tab is closed.</p>'
            '<button type="button" id="restore-draft" class="secondary" hidden>Restore unsaved draft</button> <button type="button" id="download-recovery" class="secondary" hidden>Download unsaved draft</button> '
            '<button type="button" id="discard-recovery" class="secondary" hidden>Discard recovery copy</button></section>')


def slug_value(s):
    if not isinstance(s,str) or not ui.SLUG.fullmatch(s):raise PolicyError("Invalid article.")
    return s


def revision_value(s,zero=False):
    if not isinstance(s,str) or not re.fullmatch(r"[0-9]{1,3}",s) or not (0 if zero else 1)<=int(s)<=500:
        raise PolicyError("Invalid revision.")
    return int(s)


def field(name,value):
    return '<input type="hidden" name="'+ui.esc(name)+'" value="'+ui.esc(value)+'">'


class App:
    def __init__(self,auth,catalog,audit_path,directory,origin,*,storage=None,delivery_client=None):
        p=urlsplit(origin)
        if p.scheme!="https" or not p.hostname or p.username or p.password or p.path or p.query or p.fragment or p.netloc!=p.netloc.lower():
            raise PolicyError("Set the exact HTTPS newsroom origin (no path).")
        self.origin=origin;self.host=p.netloc;self.auth=auth;self.catalog=catalog
        self.audit_path=private(audit_path);self.directory=private(directory);self.sessions=Sessions()
        self.storage=storage;self.delivery_client=delivery_client;self.source_lock=threading.RLock();self.source_current=None;self.source_status=""
        # Only the isolated Codespaces launcher can attach a publication controller.
        self.staging_publisher=None

    def __call__(self,e,start):
        with self.source_lock:return self.handle(e,start)

    def handle(self,e,start):
        def send(status,body="",typ="text/html; charset=utf-8",extra=()):
            if isinstance(body,str):body=body.encode()
            headers=[("Content-Type",typ),("Content-Length",str(len(body))),("Cache-Control","no-store"),
              ("X-Content-Type-Options","nosniff"),("Referrer-Policy","same-origin"),("X-Frame-Options","DENY"),
              ("Content-Security-Policy","default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; img-src 'self' https://treasurecoast.today https://images.treasurecoast.today; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")]
            start(status,headers+list(extra));return [body]
        def redirect(path,cookie=None):return send("303 See Other",extra=[("Location",path)]+([("Set-Cookie",cookie)] if cookie else []))
        def login_page(message=""):
            return send("200 OK", '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Sign in | TCT Newsroom</title><style>'+ui.STYLE+'</style></head><body><main style="max-width:460px;margin:8vh auto"><section class="panel"><h1>Treasure Coast Today</h1><p>Newsroom sign in</p>'+('<p class="notice">'+ui.esc(message)+'</p>' if message else '')+'<form method="post" action="/login"><label for="email">Email</label><input id="email" name="email" type="email" autocomplete="username" required style="width:100%;margin-bottom:16px"><label for="pass">Password</label><input id="pass" name="password" type="password" autocomplete="current-password" required style="width:100%;margin-bottom:16px"><button style="width:100%">Sign in</button></form><p class="muted">Access is restricted to authorized editorial staff.</p></section></main></body></html>')
        def cookie(sid,max_age):return COOKIE+"="+sid+"; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age="+str(max_age)
        if e.get("HTTP_HOST")!=self.host:return send("403 Forbidden","Invalid host.","text/plain")
        method=e.get("REQUEST_METHOD");path=e.get("PATH_INFO","")
        if method not in ("GET","POST"):return send("405 Method Not Allowed")
        if method=="POST" and e.get("HTTP_ORIGIN")!=self.origin:return send("403 Forbidden","Invalid origin.","text/plain")
        try:
            c=SimpleCookie();c.load(e.get("HTTP_COOKIE",""));sid=c[COOKIE].value if COOKIE in c else ""
        except Exception:sid=""
        session=self.sessions.get(sid) if SESSION_ID.fullmatch(sid) else None
        if path=="/login":
            if method=="GET":return login_page()
            try:
                f=form(e);token,expires,access=self.auth.login(f["email"],f["password"])
                self.sessions.drop(sid);sid=self.sessions.create(token,expires,access["actor"])
                return redirect("/",cookie(sid,expires))
            except (PolicyError,KeyError):return login_page("Sign-in failed or newsroom access not granted.")
        if session is None:
            return redirect("/login") if method=="GET" else send("403 Forbidden","Sign in again.","text/plain")
        with session.lock:
            if session.expires<=time.monotonic() or self.sessions.get(sid) is not session:
                return redirect("/login",cookie("",0))
            try:
                backend=self.auth.backend(session.token);access=backend.access()
                role=access["role"]
                if role not in ("reader","editor","publisher") or access["actor"]!=session.actor or access["generation"]!=self.auth.generation:
                    raise RemoteError("Access changed")
            except Exception:
                self.sessions.drop(sid);return redirect("/login",cookie("",0))
            new_enabled=getattr(self.auth,"url",None)=="https://utnmiraoegzopctpzxdg.supabase.co"
            creation_enabled=new_enabled and self.staging_publisher is not None and role=="publisher"
            def page(title,body,active="articles",status="200 OK"):
                return send(status,ui.page(title,('<p class="notice">'+ui.esc(self.source_status)+'</p>' if self.source_status else "")+body,active,shared=True,session={"role":role,"csrf":session.csrf},shared_media=self.storage is not None,new_articles=new_enabled))
            def json_response(value,status="200 OK"):
                return send(status,json.dumps(value,ensure_ascii=False),"application/json; charset=utf-8")
            def media_permission():
                if self.storage is None:raise PolicyError("Shared image storage is not enabled.")
                result=backend.media_access()
                if not isinstance(result,dict) or result.get("enabled") is not True:
                    raise PolicyError("Shared image storage is not enabled.")
            try:
                if method=="GET":
                    q=parse_qs(e.get("QUERY_STRING",""),max_num_fields=12)
                    if path=="/editor.js":return send("200 OK",ui.EDITOR_JS,"text/javascript; charset=utf-8")
                    if path in ("/new-articles","/new-article","/new-article-preview","/new-article-export"):
                        if not new_enabled:return send("404 Not Found","New article drafts are private staging only.","text/plain")
                        if path=="/new-articles":
                            return page("New article drafts",new.list_page(backend.new_index(),role),"new-articles")
                        raw_id=q.get("id",[""])[0]
                        if not raw_id and path=="/new-article":
                            if role=="reader":return send("403 Forbidden","Read-only account.","text/plain")
                            return page("New article",new.editor(str(uuid4()),None,session.csrf,role=role,shared_media=self.storage is not None),"new-articles")
                        ident=new.draft_id(raw_id)
                        saved=new.record(backend.new_read(ident),ident)
                        if saved is None:return page("Not found","<h1>New article draft not found</h1>","new-articles","404 Not Found")
                        if path=="/new-article":
                            return page("New article",new.editor(ident,saved,session.csrf,role=role,shared_media=self.storage is not None,
                                notice="Shared draft saved. Nothing was published." if q.get("saved")==["1"] else ""),"new-articles")
                        if revision_value(q.get("revision",[""])[0])!=saved["revision"]:raise PolicyError("This draft changed. Review its latest saved revision.")
                        if path=="/new-article-export":
                            return send("200 OK",json.dumps(saved,ensure_ascii=False,indent=2),"application/json; charset=utf-8",
                                [("Content-Disposition",'attachment; filename="new-article-draft.json"')])
                        route=new.reserved_route(saved)
                        collision=False
                        if route:
                            with self.catalog.article(route,None) as (_,article):
                                collision=article is not None or (self.catalog.root/"articles"/(route+".html")).exists()
                        return page("Saved new article preview",new.preview(saved,collision,csrf=session.csrf,can_check=role!="reader"),"new-articles")

                    if path=="/staging-publication":
                        if self.staging_publisher is None:return send("404 Not Found","Private staging publishing is not enabled.","text/plain")
                        if role!="publisher":return send("403 Forbidden","Publisher required.","text/plain")
                        view=self.staging_publisher.review(backend);kind=view["status"]
                        session.publication_review=None
                        body='<div class="heading"><div><h1>Publish to staging</h1><p class="muted">Private Cloudflare preview only. The production website will not change.</p></div></div>'
                        if kind=="running":
                            stages={"preparing":"Preparing approved edits","validating":"Validating the public artifact","uploading":"Deploying to Cloudflare staging","verifying":"Verifying deployment and private access"}
                            body+='<section class="panel"><h2>'+ui.esc(stages.get(view.get("phase"),"Publishing"))+'</h2><p>Keep the Codespace running while publication is in progress.</p><a class="button secondary" href="/staging-publication">Refresh status</a></section>'
                        elif kind=="current":
                            body+='<section class="panel"><h2>Approved edits are deployed</h2><p><strong>No pending approvals.</strong></p><p>'+str(view["count"])+' approved articles · '+str(view["changed_files"])+' changed files</p>'+ (('<p>'+str(view["gallery_count"])+' approved gallery revisions verified</p>') if view.get("gallery_count") else '') + (('<p>'+str(view["feature_count"])+' featured image revisions verified · '+str(view["media_count"])+' private image assets included</p>') if view.get("feature_count") else (('<p>'+str(view["media_count"])+' private image assets included</p>') if view.get("media_count") else '')) + (('<p>'+str(view["creation_count"])+' approved new articles verified</p>') if view.get("creation_count") else '')+'<p>Active Worker version: '+ui.esc(view["version"])+'</p><a class="button" href="'+ui.esc(view["url"])+'" target="_blank" rel="noopener noreferrer">Open staging website</a></section>'
                            scope=view.get("change_scope")
                            audited=False
                            if scope is None and q.get("scope")==["1"]:
                                scope=self.staging_publisher.audit_scope(backend,view);audited=True
                            if scope is None:
                                body+='<section class="panel"><h2>Publication scope</h2><p>Inspect which types of files changed without publishing again. The audit may take a moment.</p><a class="button secondary" href="/staging-publication?scope=1">Audit changed files</a></section>'
                            else:
                                labels={"approved_article_pages":"Approved article pages" if view.get("creation_count") else "Edited article pages","linked_article_pages":"Other article pages with linked display copy","other_html_pages":"Homepage, archive and other page files","structured_data_files":"Structured data files","feed_files":"RSS feed files","other_files":"Other files"}
                                if (set(scope)!=set(labels) or any(type(v) is not int or v<0 for v in scope.values())
                                        or sum(scope.values())!=view["changed_files"]):
                                    raise ValueError("Invalid publication scope evidence")
                                body+='<section class="panel"><h2>Publication scope</h2><p class="muted">Compared with the frozen source, including all active approvals.'+(' Replayed scope matches the completed release total.' if audited else '')+'</p><ul>'
                                for key,label in labels.items():
                                    if scope[key]:body+='<li>'+str(scope[key])+' '+ui.esc(label)+'</li>'
                                body+='</ul></section>'
                            timings=view.get("timings_seconds")
                            if timings:
                                seconds=sum(timings.values())
                                body+='<section class="panel"><h2>Measured publishing time</h2><p>'+str(round(seconds,1))+' seconds across measured preparation and deployment phases.</p></section>'
                        elif kind=="ready":
                            nonce=secrets.token_urlsafe(32)
                            session.publication_review={"nonce":nonce,"expires":time.monotonic()+REVIEW_SECONDS,"view":view}
                            if view.get("previous_failed"):body+='<p class="notice">The previous attempt stopped. Review this release again before retrying.</p>'
                            if view.get("presentation_refresh"):
                                body+='<section class="panel"><h2>Rebuild staging article presentation</h2><p>The published new article used an older layout. Rebuild the same approved revisions with the current free-news template. No editorial changes or new approvals.</p></section>'
                            body+='<section class="panel"><h2>Review pending approvals</h2><p><strong>'+str(view["count"])+' pending article changes</strong> · '+str(view.get("retained_count",0))+' already published and retained.</p><p class="muted">Previously deployed edits stay protected and are replayed internally from the frozen source. They are not new work. The existing Worker version remains available for rollback.</p><ul>'
                            for article in view["articles"]:
                                label="Withdraw new article" if article.get("status")=="withdrawn" else "Restore frozen source" if article.get("status")=="released" else ", ".join(article["fields"])
                                body+='<li><a href="'+ui.esc((new.link(article["draft_id"]) if article.get("draft_id") else ui.article_link(article["slug"])))+'">'+ui.esc(article["headline"])+'</a> — '+ui.esc(label)+'</li>'
                            body+='</ul><p class="muted">Expected current version: '+ui.esc(view["version"])+'</p><form action="/staging-publication" method="post">'+field("token",session.csrf)+field("publication",nonce)+'<button>'+('Rebuild staging presentation' if view.get('presentation_refresh') else 'Publish approved changes to staging')+'</button></form></section>'
                            if view.get("retained_articles"):
                                body+='<section class="panel"><details><summary>Previously published ('+str(view["retained_count"])+')</summary><ul>'+''.join('<li><a href="'+ui.esc((new.link(a["draft_id"]) if a.get("draft_id") else ui.article_link(a["slug"])))+'">'+ui.esc(a["headline"])+'</a></li>' for a in view["retained_articles"])+'</ul></details></section>'
                        else:
                            body+='<section class="panel"><p class="notice">'+ui.esc(view["reason"])+'</p><a class="button secondary" href="/drafts">Return to drafts</a></section>'
                        return page("Publish to staging",body,"drafts")
                    if path in ("/","/articles","/drafts"):
                        route=path[1:] or "overview"
                        with self.catalog.index(backend.index()) as (db,missing):
                            body=ui.overview(db,shared=True) if route=="overview" else ui.listing(db,route,q,shared=True)
                            if missing and route in ("overview","drafts"):
                                body+='<section class="panel"><h2>Drafts needing source reconciliation</h2>'+''.join('<a class="article-row" href="'+ui.esc(ui.article_link(r["slug"]))+'">'+ui.esc(r["headline"])+'</a>' for r in missing)+'</section>'
                        if self.staging_publisher is not None and role=="publisher" and route in ("overview","drafts"):
                            body='<section class="panel"><h2>Cloudflare staging</h2><a class="button secondary" href="/staging-publication">Review or publish approved edits</a></section>'+body
                        if new_enabled and role!="reader":
                            body='<div style="display:flex;justify-content:flex-end;gap:10px;margin-bottom:14px"><a class="button secondary" href="/new-articles">New article drafts</a><a class="button" href="/new-article">New article</a></div>'+body
                        return page(route.title(),body,route)
                    if path in ("/media","/media/assets"):
                        media_permission()
                        query=q.get("q",[""])[0][:200];items=backend.media_list(query)
                        if not isinstance(items,list) or len(items)>100:raise PolicyError("Invalid media library response.")
                        assets=[sm.public_metadata(x) for x in items]
                        if path=="/media/assets":return json_response({"assets":assets})
                        body='<div class="heading"><div><h1>Shared media library</h1><p class="muted">Private originals available to authorized newsroom staff.</p></div></div><form action="/media" class="search"><input name="q" aria-label="Search images" placeholder="Search image names" value="'+ui.esc(query)+'"><button>Search</button></form>'
                        if role!="reader":
                            body+='<section class="panel"><h2>Upload from an article</h2><p>Open an article and use Choose or upload image to upload, preview and select a photo. Uploaded originals remain private until an explicit delivery approval.</p><a class="button secondary" href="/articles">Browse articles</a></section>'
                        body+='<div class="local-assets">'+''.join('<div class="local-asset"><img loading="lazy" src="'+ui.esc(a["preview"])+'" alt=""><div class="asset-copy"><strong>'+ui.esc(a["filename"])+'</strong><br><small>'+str(a["width"])+'×'+str(a["height"])+'</small></div></div>' for a in assets)+'</div>'
                        if not assets:body+='<p class="muted">No matching private images.</p>'
                        return page("Shared media library",body,"media")
                    if path.startswith("/media/asset/"):
                        media_permission()
                        return send("200 OK",sm.thumbnail(backend,self.storage,path.removeprefix("/media/asset/")),"image/webp")
                    if path=="/draft-export":
                        slug=slug_value(q.get("slug",[""])[0])
                        record=validated_record(backend.read(slug),slug)
                        if not record:return page("Not found","<h1>No saved draft</h1>",status="404 Not Found")
                        return send("200 OK",json.dumps(record,ensure_ascii=False,indent=2),"application/json; charset=utf-8",
                                    [("Content-Disposition",'attachment; filename="newsroom-draft.json"')])
                    if path=="/reconcile":
                        if role=="reader":return send("403 Forbidden","Read-only account.","text/plain")
                        slug=slug_value(q.get("slug",[""])[0]);record=validated_record(backend.read(slug),slug)
                        with self.catalog.article(slug,None) as (_,article):
                            pub,_=current_baseline(self.catalog,article)
                            if not record or record["publication_id"]!=pub or record["source_digest"]==article["digest"]:
                                raise PolicyError("No eligible source conflict to review.")
                            return page("Review source changes",'<h1>Review source changes</h1>'+dr.review_html(article,record,session.csrf,field))
                    if path in ("/article","/preflight"):
                        slug=slug_value(q.get("slug",[""])[0]);record=backend.read(slug)
                        with self.catalog.article(slug,record) as (db,article):
                            if article is None:
                                if not record:return page("Not found","<h1>Article not found</h1>"+(recovery_markup(session.actor,slug,None,None,None,q) if role!="reader" else ""),status="404 Not Found")
                                return page("Source reconciliation",'<h1>Source removed</h1><p>Draft preserved; saving and approval are blocked.</p><h2>'+ui.esc(record["payload"]["headline"])+'</h2><p>'+ui.esc(record["payload"]["teaser"])+'</p><textarea readonly rows="16" style="width:100%">'+ui.esc(record["payload"]["body"])+'</textarea><p><a class="button secondary" href="/draft-export?'+ui.esc(urlencode({"slug":slug}))+'">Download saved draft for reconciliation</a></p>'+ (recovery_markup(session.actor,slug,record,None,None,q) if role!='reader' else ''))
                            eligible=True;safe_transfer=False;baseline=None
                            try:
                                pub,baseline=current_baseline(self.catalog,article)
                                if record and (record["source_digest"]!=article["digest"] or record["publication_id"]!=pub):
                                    eligible=False
                                    safe_transfer=dr.equivalent(record,article,baseline)
                            except PolicyError:eligible=False
                            if path=="/article":
                                if safe_transfer and role!="reader":
                                    virtual=dict(record,source_digest=article["digest"])
                                    with self.catalog.article(slug,virtual) as (vdb,_):
                                        body=ui.editor_page(vdb,slug,session.csrf,False,shared=True,history=record["history"],shared_media=self.storage is not None)
                                    body='<p class="notice success">Only surrounding presentation changed. Your draft is intact; the next save transfers it to the current source automatically.</p>'+body
                                else:
                                    body=ui.editor_page(db,slug,session.csrf,q.get("saved")==["1"],shared=True,read_only=role=="reader" or not eligible,history=record["history"] if record else [],shared_media=self.storage is not None)
                                if not eligible and not safe_transfer:
                                    body='<p class="notice">Source requires reconciliation; saving and approval are blocked.</p>'+body
                                    if record and baseline and record["publication_id"]==pub and record["source_digest"]!=article["digest"] and role!="reader":
                                        body='<p><a class="button secondary" href="/reconcile?'+ui.esc(urlencode({"slug":slug}))+'">Review source changes</a></p>'+body
                                if (eligible or safe_transfer) and baseline and role!="reader":
                                    revision=record["revision"] if record else 0
                                    session.opened[(slug,article["digest"],revision)]=(pub,baseline["fingerprint"])
                                    while len(session.opened)>64:session.opened.pop(next(iter(session.opened)))
                                if role!="reader":body+=recovery_markup(session.actor,slug,record,article,baseline,q)

                                if record:body+='<p><a href="/draft-export?'+ui.esc(urlencode({"slug":slug}))+'">Download saved revision for recovery</a></p>' 
                                if record and record.get("approved_digest"):body='<p class="notice success">This saved revision has an editorial approval. Production publishing remains disabled.</p>'+body
                                return page("Edit article",body)
                            revision=revision_value(q.get("revision",[""])[0])
                            if not eligible or not record or record["revision"]!=revision:raise PolicyError("Source or saved revision changed. Reload and review.")
                            sm.hydrate(db,backend,self.storage,record["payload"])
                            body=ui.preflight_page(db,self.catalog.root,self.audit_path,slug,revision,None)
                            draft=ui.latest(db,slug)
                            if role=="publisher" and not record.get("approved_digest") and not ui.media_review_issue(article,draft):
                                body+='<section class="panel"><h2>Review for editorial approval</h2><p>Build and validate the exact revision on the server. This is not a publication action.</p><form action="/review" method="post">'+field("token",session.csrf)+field("slug",slug)+field("revision",revision)+'<button>Create private review</button></form></section>'
                            return page("Publication preflight",body)
                    return page("Not found","<h1>Page not found</h1>",status="404 Not Found")
                if path=="/media/upload":
                    if role=="reader" or not secrets.compare_digest(e.get("HTTP_X_TCT_TOKEN",""),session.csrf):
                        return json_response({"error":"Upload not authorized."},"403 Forbidden")
                    try:
                        media_permission()
                        if e.get("CONTENT_TYPE")!="application/octet-stream" or e.get("HTTP_TRANSFER_ENCODING"):
                            raise PolicyError("Upload must be one raw still image.")
                        size=int(e.get("CONTENT_LENGTH","0"))
                        if not 0<size<=ui.media_store.MAX_FILE_BYTES:raise PolicyError("Choose an image no larger than 16 MB.")
                        data=e["wsgi.input"].read(size)
                        if len(data)!=size:raise PolicyError("Upload was interrupted.")
                        asset=sm.upload(backend,self.storage,data,unquote(e.get("HTTP_X_TCT_FILENAME","")[:1000]))
                        return json_response({"asset":asset},"201 Created")
                    except (PolicyError,sm.MediaError) as error:
                        return json_response({"error":str(error)},"409 Conflict")
                    except (ValueError,RemoteError,OSError):
                        return json_response({"error":"Image validation or private storage rejected the upload. Retry safely."},"409 Conflict")
                f=form(e)
                if not secrets.compare_digest(f.get("token",""),session.csrf):return send("403 Forbidden","Invalid form token.","text/plain")
                if path=="/logout":
                    self.sessions.drop(sid);return redirect("/login",cookie("",0))
                if role=="reader":return send("403 Forbidden","Read-only account.","text/plain")
                if path=="/new-article-engine-check":
                    if not new_enabled:return send("404 Not Found","New article drafts are private staging only.","text/plain")
                    from first_publication import prepare as check_first_publication, PreflightError
                    ident=new.draft_id(f.get("id")); revision=revision_value(f.get("revision"))
                    saved=new.record(backend.new_read(ident),ident)
                    if not saved or saved["revision"]!=revision:raise PolicyError("This draft changed. Review its latest saved revision.")
                    session.new_review=None
                    if new.current(saved) or new.withdrawn(saved):raise PolicyError("This draft is already approved or withdrawn.")
                    try:
                        if creation_enabled:
                            result,session.new_review=prepare_creation_review(self.catalog.root,backend,saved,self.directory,self.storage)
                        else:
                            _,active,_=creation_state(backend,self.directory)
                            result=check_first_publication(self.catalog.root,saved,self.directory,backend=backend,storage=self.storage,identity=creation_identity(saved,active))
                    except PreflightError as error:
                        return page("Site-engine rehearsal blocked",new.preview(saved,csrf=session.csrf,can_check=True,error=str(error)),"new-articles","409 Conflict")
                    if new.record(backend.new_read(ident),ident)!=saved:
                        raise PolicyError("The draft changed during rehearsal. Run the check again.")
                    return page("Site-engine rehearsal",new.preview(saved,csrf=session.csrf,can_check=True,rehearsal=result,creation_review=session.new_review),"new-articles")
                if path=="/new-article-withdraw-review":
                    if not creation_enabled:return send("403 Forbidden","Private staging publisher required.","text/plain")
                    from creation_authority import withdrawal
                    from first_publication import ET_ZONE
                    from datetime import datetime
                    ident=new.draft_id(f.get("id"));saved=new.record(backend.new_read(ident),ident)
                    if not saved or saved["revision"]!=revision_value(f.get("revision")):raise PolicyError("Draft changed; reopen it.")
                    head,active,sequence=creation_state(backend,self.directory)
                    approved=withdrawal(saved,head,sequence,backend.generation,datetime.now(ET_ZONE).replace(microsecond=0),active)
                    nonce=secrets.token_urlsafe(32)
                    session.new_review={"nonce":nonce,"event":approved,"expires":time.monotonic()+REVIEW_SECONDS}
                    return page("Review withdrawal",'<h1>Withdraw article from private staging</h1><p>'+ui.esc(approved["slug"])+'.html</p><p>The next verified release removes this article and its listing/feed references. Its history and permalink are permanently reserved. Pending edits will not be published.</p><form method="post" action="/new-article-withdraw"><input type="hidden" name="token" value="'+ui.esc(session.csrf)+'"><input type="hidden" name="review" value="'+ui.esc(nonce)+'"><label><input type="checkbox" required name="private_consent" value="1"> Withdraw this exact article from private staging only.</label><p><button>Approve withdrawal</button></p></form>',"new-articles")
                if path=="/new-article-withdraw":
                    if not creation_enabled:return send("403 Forbidden","Private staging publisher required.","text/plain")
                    review=session.new_review
                    if (not review or review["event"]["kind"]!="withdraw_create" or time.monotonic()>review["expires"]
                        or not secrets.compare_digest(f.get("review",""),review["nonce"]) or f.get("private_consent")!="1"):
                        raise PolicyError("Review and confirm the exact withdrawal.")
                    session.new_review=None
                    expected=review["event"];ident=expected["draft_id"];saved=new.record(backend.new_read(ident),ident)
                    head,active,sequence=creation_state(backend,self.directory)
                    from creation_authority import withdrawal
                    from datetime import datetime
                    if not saved or withdrawal(saved,head,sequence,backend.generation,datetime.fromisoformat(expected["approved_at"]),active)!=expected:
                        raise PolicyError("Draft, approval, or generation changed. Review again.")
                    backend.new_approve(expected)
                    return page("Withdrawal approved",'<h1>Withdrawal approved</h1><p>The current site is unchanged until the next staging deployment.</p><a class="button" href="/staging-publication">Review staging publication</a>',"new-articles")
                if path=="/new-article-approve":
                    if not creation_enabled:return send("403 Forbidden","Private staging publisher required.","text/plain")
                    review=session.new_review
                    if (not review or review["event"]["kind"]!="create" or not secrets.compare_digest(f.get("review",""),review["nonce"])
                            or f.get("private_consent")!="1"):
                        raise PolicyError("Confirm the exact private first-publication review.")
                    session.new_review=None
                    commit_creation_review(self.catalog.root,backend,self.directory,self.storage,review)
                    ident=review["event"]["draft_id"]
                    return page("New article approved",'<h1>New article approved for staging</h1><p>The exact saved revision and route are reserved. Nothing has been deployed or published to the live site.</p><a class="button secondary" href="'+ui.esc(new.link(ident))+'">Return to article</a> <a class="button" href="/staging-publication">Review staging publication</a>',"new-articles")
                if path=="/new-article":
                    if not new_enabled:return send("404 Not Found","New article drafts are private staging only.","text/plain")
                    ident=new.draft_id(f.get("id")); revision=revision_value(f.get("revision"),zero=True)
                    # Explicit CAS for the *new draft UUID*; no legacy article identity or approval rows.
                    prior=new.record(backend.new_read(ident),ident)
                    if prior and new.withdrawn(prior):raise PolicyError("Withdrawn article drafts are locked.")
                    session.new_review=None
                    if revision!=(prior["revision"] if prior else 0):
                        return page("Draft changed",'<h1>Another editor saved this draft</h1><p><a href="'+ui.esc(new.link(ident))+'">Open latest revision</a></p>'+new.recovery_fields(f),"new-articles","409 Conflict")
                    try:
                        p=new.validate(f,lambda refs:sm.require_refs(backend,self.storage,refs))
                        if prior and prior.get("approved") and p["publish_on"]!=prior["payload"]["publish_on"]:raise ValueError("The original publication date cannot change.")
                    except (ValueError,TypeError,KeyError) as error:
                        # No unsanitized submitted HTML is rendered on the error page.
                        return page("Draft not saved",'<h1>Draft not saved</h1><p class="notice">'+ui.esc(str(error))+'</p>'+new.recovery_fields(f),"new-articles","409 Conflict")
                    saved=new.record(backend.new_save(ident,revision,p),ident)
                    if not saved or saved["revision"]!=revision+1 or saved["payload"]!=p:
                        raise PolicyError("Save acknowledgement uncertain. Reopen the draft before retrying.")
                    return redirect(new.link(ident)+"&saved=1")
                if path=="/draft":
                    slug=slug_value(f.get("slug"));revision=revision_value(f.get("revision"),zero=True);digest=hash_id(f.get("digest"))
                    v={k:f[k] for k in ui.FIELDS};v["body_html"]=f["body_html"]
                    if "carousel_json" in f:v["carousel"]=json.loads(f["carousel_json"])
                    save_values(self.catalog,backend,slug,revision,digest,v,self.storage,opened=session.opened.get((slug,digest,revision)));session.review=None
                    recovery=f.get("recovery_id","")
                    ack="&recovery="+recovery if re.fullmatch(r"[0-9a-f]{32}",recovery) else ""
                    return redirect(ui.article_link(slug)+ack+"&saved=1")
                if path=="/reconcile":
                    slug=slug_value(f.get("slug"));revision=revision_value(f.get("revision"))
                    old_digest=hash_id(f.get("old_digest"));digest=hash_id(f.get("new_digest"))
                    record=validated_record(backend.read(slug),slug)
                    if f.get("confirm")!="1" or not record or record["revision"]!=revision or record["source_digest"]!=old_digest:
                        raise PolicyError("Review changed; confirm the latest conflict.")
                    with self.catalog.article(slug,None) as (_,article):
                        pub,_=current_baseline(self.catalog,article)
                        if pub!=record["publication_id"] or digest!=article["digest"]:raise PolicyError("Source changed again. Review the current source.")
                        try:v=dr.merge_values(article,record,{k:f[k] for k in dr.GROUPS})
                        except (ValueError,KeyError):raise PolicyError("Choose a version for every field.") from None
                    save_values(self.catalog,backend,slug,revision,digest,v,self.storage,reviewed=old_digest);session.review=None
                    return redirect(ui.article_link(slug)+"&saved=1")
                if role!="publisher":return send("403 Forbidden","Publisher required.","text/plain")
                if path=="/staging-publication":
                    if self.staging_publisher is None:return send("404 Not Found","Private staging publishing is not enabled.","text/plain")
                    reviewed=session.publication_review
                    if (not reviewed or time.monotonic()>reviewed["expires"]
                            or not secrets.compare_digest(f.get("publication",""),reviewed["nonce"])):
                        raise PolicyError("Review the current staging publication before confirming.")
                    session.publication_review=None
                    self.staging_publisher.start(backend,reviewed["view"])
                    return redirect("/staging-publication")
                if path=="/review":
                    if self.source_current and not self.source_current():raise PolicyError("Newer source is available. Wait for the refreshed source and review again.")
                    slug=slug_value(f.get("slug"));revision=revision_value(f.get("revision"))
                    session.review=None
                    private_staging=self.staging_publisher is not None and self.auth.url=="https://utnmiraoegzopctpzxdg.supabase.co"
                    review,m,record=prepare_review(self.catalog,backend,self.audit_path,slug,revision,self.directory,self.storage,private_staging=private_staging);session.review=review
                    p=record["payload"]
                    media=m["review_media"]
                    preview_media=""
                    if media["old_lead"]!=media["lead"] or media["old_gallery"]!=media["gallery"]:
                        refs=sm.referenced(record["payload"])
                        available={ui.media_store.digest_of_reference(ref) for ref in refs}
                        def photo_preview(url):
                            # Only verified staged image IDs or TCT public
                            # images, never arbitrary external image fetches.
                            for asset in m.get("assets",[]):
                                if asset["url"]==url and asset["digest"] in available:
                                    return '<img class="media-thumb" loading="lazy" alt="" src="/media/asset/'+asset["digest"]+'">'
                            u=urlsplit(url or "")
                            if u.scheme=="https" and u.netloc in ("treasurecoast.today","images.treasurecoast.today"):
                                return '<img class="media-thumb" loading="lazy" alt="" src="'+ui.esc(url)+'">'
                            return ''
                        preview_media='<section class="panel"><h2>Reviewed photos and their saved details</h2>'+photo_preview(media["lead"])+'<p>Featured image: '+ui.esc(media["lead"])+'</p><ol>'
                        for photo in media["gallery"]:
                            if isinstance(photo,str):photo={"url":photo}
                            preview_media+='<li>'+photo_preview(photo.get("url"))+'<p><strong>Alternative text:</strong> '+ui.esc(photo.get("alt") or "Not provided")+'</p><p><strong>Caption:</strong> '+ui.esc(photo.get("caption") or "None")+'</p><p><strong>Credit:</strong> '+ui.esc(photo.get("credit") or "None")+'</p><small>'+ui.esc(photo.get("url",""))+'</small></li>'
                        preview_media+='</ol></section>'
                    if review.needs_delivery:
                        if private_staging and self.storage is not None and self.delivery_client is None:
                            confirmation='<p class="notice">The original will be verified in private storage. Only an approved staging release can include it in the Access-protected preview. Nothing is delivered to Bunny or the live site.</p><form action="/approve" method="post">'+field("token",session.csrf)+field("review",review.nonce)+'<label><input type="checkbox" name="private_media_consent" value="1" required> I have rights to use these images and approve private staging delivery.</label><button>Approve private images and revision</button></form>'
                        elif self.delivery_client is not None and self.delivery_client.mode=="bunny_verified":
                            confirmation='<p class="notice">Approval uploads these exact new image bytes to the public Bunny CDN. The article itself is not published. Verify rights and credits first.</p><form action="/approve" method="post">'+field("token",session.csrf)+field("review",review.nonce)+'<label><input type="checkbox" name="public_consent" value="1" required> I am authorized to publish these images and approve public CDN delivery.</label><button>Deliver images and approve revision</button></form>'
                        else:
                            confirmation='<p class="notice">Public Bunny delivery is disabled in this preview. The staged photos remain private. Restart with the private media machine and staging publisher enabled to approve new staging images.</p>'
                    else:
                        confirmation='<form action="/approve" method="post">'+field("token",session.csrf)+field("review",review.nonce)+'<button>Approve exact saved revision</button></form>'
                    body='<div class="heading"><div><h1>Review editorial approval</h1><p>Saved revision '+str(revision)+' · '+str(len(m["files"]))+' verified staged files</p></div><span class="badge warn">Not published</span></div><section class="panel"><h2>'+ui.esc(p["headline"])+'</h2><p>'+ui.esc(p["teaser"])+'</p><div class="rich-editor">'+m["review_body_html"]+'</div></section>'+preview_media+'<section class="panel"><h2>Approval checks</h2><p>'+ui.esc(m.get("operation","Retained gallery"))+' · '+str(len(m.get("diagnostics",[])))+' reference diagnostics</p><p>Only this exact source, revision and approval head can be confirmed. No changes go live.</p><details><summary>Staged publication surfaces</summary><ul>'+''.join('<li>'+ui.esc(x["path"])+'</li>' for x in m["files"][:100])+'</ul></details>'+confirmation+'</section><a href="'+ui.esc(ui.article_link(slug))+'">Return to article</a>'
                    return page("Review editorial approval",body)
                if path=="/approve":
                    review=session.review
                    if not review or not secrets.compare_digest(f.get("review",""),review.nonce):
                        raise PolicyError("No matching private review. Review the saved draft first.")
                    # A confirmation is single-use even after an uncertain response.
                    session.review=None
                    private_staging=self.staging_publisher is not None and self.auth.url=="https://utnmiraoegzopctpzxdg.supabase.co"
                    commit_review(self.catalog,backend,self.audit_path,review,self.directory,self.storage,self.delivery_client,f.get("public_consent")=="1",self.source_current,private_staging=private_staging,private_media_consent=f.get("private_media_consent")=="1")
                    body='<h1>Editorial approval recorded</h1><p>The shared ledger protects this exact saved revision. '+("Verified images remain in private storage, ready for the protected staging release. No live article or feed has changed." if review.needs_delivery and private_staging else "Verified new images are now available on the CDN. No live article or feed has changed." if review.needs_delivery else "No live article, feed or image has changed.")+'</p><a class="button secondary" href="'+ui.esc(ui.article_link(review.slug))+'">Return to article</a>'
                    if self.staging_publisher is not None:body+=' <a class="button" href="/staging-publication">Review staging publication</a>'
                    return page("Editorial approval recorded",body)
                return page("Not found","<h1>Page not found</h1>",status="404 Not Found")
            except PolicyError as error:
                return page("Action blocked",'<h1>Action blocked</h1><p class="notice">'+ui.esc(str(error))+'</p><p>Return to the article to recover the unsaved copy in this tab. Your last saved revision is intact. No site deployment was triggered.</p>',status="409 Conflict")
            except (ValueError,KeyError,OSError,TypeError,sqlite3.Error) as error:
                # Staging-only local diagnostics: never include exception text,
                # request data, user identities, tokens, paths or draft content.
                if (getattr(self.auth,"url",None)=="https://utnmiraoegzopctpzxdg.supabase.co"
                        and path in ("/preflight","/review","/approve","/staging-publication")):
                    frames=traceback.extract_tb(error.__traceback__)
                    locations=" > ".join(f"{Path(frame.filename).name}:{frame.lineno}:{frame.name}"
                                         for frame in frames[-8:])
                    print(f"TCT_STAGING_VALIDATION {path} {type(error).__name__} {locations}",
                          file=sys.stderr,flush=True)
                return page("Action blocked",'<h1>Action blocked</h1><p class="notice">Validation, source integrity or shared storage rejected this request. Reload the saved draft before retrying. If approval status is uncertain, inspect the revision.</p><p>No site deployment was triggered.</p>',status="409 Conflict")


class QuietHandler(WSGIRequestHandler):
    def log_message(self,*args):pass  # Never log query strings, cookies or draft identifiers.


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,required=True);p.add_argument("--audit-db",type=Path,required=True)
    p.add_argument("--private-dir",type=Path,required=True);p.add_argument("--origin",required=True)
    p.add_argument("--port",type=int,default=8766)
    a=p.parse_args()
    root=a.root.resolve();directory=private(a.private_dir);directory.mkdir(mode=0o700,parents=True,exist_ok=True)
    generation=oid(git_text(root,"rev-parse","HEAD",bare=False))
    if git_text(root,"status","--porcelain","--untracked-files=all",bare=False):
        raise SystemExit("Choose a clean, pinned source checkout for the shared preview.")
    refresh_enabled=os.environ.get("TCT_NEWSROOM_SOURCE_REFRESH","0")=="1"
    source_dir=directory/"source-generations"
    initial_repo=root
    prepared_catalog=None;audit_path=a.audit_db
    if refresh_enabled:
        from source_refresh import Refresher,SourceClient,pointer,prepared
        source_dir.mkdir(mode=0o700,exist_ok=True)
        if source_dir.stat().st_mode & 0o077:raise SystemExit("Source refresh directory must be private.")
        current=pointer(source_dir,"current.json")
        if current:
            generation=current["generation"];prepared_catalog,audit_path=prepared(source_dir,generation)
    auth=Auth(os.environ.get("TCT_NEWSROOM_SUPABASE_URL"),os.environ.get("TCT_NEWSROOM_SUPABASE_PUBLIC_KEY"),
              os.environ.get("TCT_NEWSROOM_EDITOR_KEY"),generation)
    with tempfile.TemporaryDirectory(prefix="shared-catalog-",dir=directory) as tmp:
        catalog=prepared_catalog or Catalog(root,Path(tmp)/"catalog.sqlite3")
        if prepared_catalog is None:
            with closing(ui.connect(catalog.path)) as db:ui.import_archive(db,root)
        storage=None;delivery_client=None
        if os.environ.get("TCT_NEWSROOM_SHARED_MEDIA")=="1":
            machine=sm.MachineSession(auth.url,auth.public_key,os.environ.get("TCT_NEWSROOM_MEDIA_EMAIL"),os.environ.get("TCT_NEWSROOM_MEDIA_PASSWORD"))
            storage=sm.Storage(machine);storage.verify_identity()
        if os.environ.get("TCT_NEWSROOM_ENABLE_BUNNY_DELIVERY")=="1":
            delivery_client=Bunny(BunnyConfig.from_env())
        app=App(auth,catalog,audit_path,directory,a.origin,storage=storage,delivery_client=delivery_client)
        stop=threading.Event();worker=None
        if refresh_enabled:
            client=SourceClient(auth.url,auth.public_key,os.environ.get("TCT_NEWSROOM_SOURCE_KEY"))
            refresher=Refresher(app,initial_repo,source_dir,client,os.environ.get("TCT_NEWSROOM_SOURCE_ORIGIN"))
            worker=threading.Thread(target=refresher.run,args=(stop,),daemon=True);worker.start()
        print("Private shared newsroom preview listening on loopback; configure a trusted HTTPS proxy.",flush=True)
        try:
            with make_server("127.0.0.1",a.port,app,handler_class=QuietHandler) as server:server.serve_forever()
        finally:
            stop.set()
            if worker:worker.join(timeout=5)


if __name__=="__main__":main()

