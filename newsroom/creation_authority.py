"""Immutable, staging-only approval contract for new article identities.

A draft UUID is not a route. This module validates the exact creation
event. The guarded staging RPC reserves both the draft and route atomically.
Ordinary production readers and replayers reject this event type.
"""
from __future__ import annotations
from datetime import datetime
import json
import re

import new_article as new
from content_contract import canonical_json, sha
from first_publication import check_draft, local_photo
from staging_media import validate_receipt

FIELDS = frozenset({"version","kind","sequence","previous","prior_approval","publication_id",
    "slug","approved_at","draft_id","saved_revision","draft","photos","proofs","receipts",
    "source_digest","stage_digest","source_generation"})
HASH = re.compile(r"[a-f0-9]{64}\Z")
GENERATION = re.compile(r"[a-f0-9]{40}\Z")


def digest(obj):
    return sha(canonical_json(obj).encode())


def spec(event):
    return {k:event[k] for k in sorted(FIELDS-{"stage_digest","version","kind","sequence","previous","prior_approval"})}


def payload_record(event):
    return {"id":event["draft_id"],"revision":event["saved_revision"],
            "payload":event["draft"],"saved_at":event["approved_at"]}


def validate(event, *, active=None):
    e={k:v for k,v in event.items() if k!="id"}
    if (set(e)!=FIELDS or e["kind"]!="create" or type(e["version"]) is not int or e["version"]!=1
            or type(e["sequence"]) is not int or e["sequence"]<1 or e["prior_approval"] is not None
            or not HASH.fullmatch(str(e["previous"])) or not GENERATION.fullmatch(str(e["source_generation"]))
            or not HASH.fullmatch(str(e["stage_digest"])) or e["stage_digest"]!=digest(spec(e))):
        raise ValueError("Invalid private creation approval")
    stamp=datetime.fromisoformat(e["approved_at"])
    if stamp.tzinfo is None or stamp.microsecond:raise ValueError("Invalid reviewed publication timestamp")
    new.draft_id(e["draft_id"])
    p,originals=check_draft(payload_record(e),stamp)
    slug=new.proposed_slug(p)
    pub="publication:"+sha(slug.encode())[:24]
    if not slug or e["slug"]!=slug or e["publication_id"]!=pub or e["source_digest"]!=digest(p):
        raise ValueError("Creation identity or saved draft digest mismatch")
    photos=e["photos"];proofs=e["proofs"];receipts=e["receipts"]
    if (not isinstance(photos,list) or not isinstance(proofs,list) or not isinstance(receipts,list)
            or len(photos)!=len(originals) or len(proofs)!=len(photos) or len(receipts)>len(photos)):
        raise ValueError("Creation image inventory mismatch")
    by_digest={}
    for r in receipts:
        validate_receipt(r)
        if r["digest"] in by_digest:raise ValueError("Duplicate creation media receipt")
        by_digest[r["digest"]]=r
    seen=set();used=set();total=0
    for original,photo,proof in zip(originals,photos,proofs):
        if (not isinstance(proof,dict) or set(proof)!={"url","digest","size"}
                or not HASH.fullmatch(str(proof["digest"])) or type(proof["size"]) is not int
                or not 0<proof["size"]<=16*1024*1024 or photo!=dict(original,url=proof["url"])
                or proof["url"] in seen):
            raise ValueError("Creation photo proof differs from approved draft")
        seen.add(proof["url"]);total+=proof["size"]
        if original["url"].startswith("tct-media:"):
            r=by_digest.get(proof["digest"])
            if (original["url"]!="tct-media:sha256:"+proof["digest"] or not r
                    or r["public_url"]!=proof["url"] or r["size"]!=proof["size"]):
                raise ValueError("Missing exact private media receipt")
            used.add(proof["digest"])
        elif original["url"]!=proof["url"] or not re.fullmatch(r"https://treasurecoast\.today/images/(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\.(?:webp|jpe?g|png|avif)",proof["url"],re.I):
            raise ValueError("Creation photo must be frozen first-party bytes or approved private media")
    if used!=set(by_digest) or total>128*1024*1024:raise ValueError("Unused or oversized creation image receipt")
    if active is not None:
        for other in active.values():
            if (other["publication_id"]==pub or other["slug"]==slug
                    or other.get("draft_id")==e["draft_id"]
                    or other.get("kind")=="create" and other["draft"]["headline"].casefold()==p["headline"].casefold()
                    or str(other.get("locks",{}).get("headline",{}).get("desired","")).casefold()==p["headline"].casefold()):
                raise ValueError("A new article identity or route is already reserved")
    return e


def event(saved,result,head,sequence,generation,stamp,active):
    material=result["material"]
    e={"version":1,"kind":"create","sequence":sequence,"previous":head,"prior_approval":None,
       "publication_id":result["publication_id"],"slug":result["slug"],"approved_at":stamp.isoformat(),
       "draft_id":saved["id"],"saved_revision":saved["revision"],"draft":saved["payload"],
       "photos":material["photos"],"proofs":material["proofs"],"receipts":material["receipts"],
       "source_generation":generation,"source_digest":digest(saved["payload"])}
    e["stage_digest"]=digest(spec(e))
    return validate(e,active=active)


def verify_local_media(root,e):
    validate(e)
    for proof in e["proofs"]:
        if proof["url"].startswith("https://treasurecoast.today/"):
            if local_photo(root,proof["url"])!=proof:
                raise ValueError("Approved first-publication image bytes changed")
