"""Private append-only editorial approval ledger and regenerated-source replay.

No production checkout writes, network access, AI generation, or deployment.
An approval is explicit, local, and not itself permission to publish.
"""
from __future__ import annotations
import argparse
from contextlib import closing
import copy
from datetime import datetime,timezone
import os
import html
import json
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import xml.etree.ElementTree as ET

from content_contract import (ArticlePage,SITE,canonical_json,declared_sponsored,
                              datetime_value,editorially_quarantined,sha,valid_slug)
from newsroom import DEFAULT_DB,text_from_html
from publish_plan import scan_surfaces,scan_surfaces_many,safe_path
from public_reference_projection import INDEXES, project_index
from private_reference_policy import recognized_private_reference
from inline_presentation import editorial_html, inline_blocks, restore_inline
from stage_copy import (CONTENT_LEDGER,normalized,patch_article_copy,patch_copy_cards,BodyPolicy)
from stage_publish import (verify_stage,json_bytes,route,FIGURE,attr,opener,esc,ITEM,
                           OVERRIDES,AUTHORITY,APP,PROTECTED,sponsored_stage_transform,
                           STAGE_ORIGIN,card_publication_time_matches,archive_card_image_urls)

from media_authority import (MEDIA_LOCKS,FEATURE_FIELDS,featured,metadata as feature_metadata,
                             schema_image,featured_values,project_article as project_feature_article,
                             linked_images,rss_images,receipt_aliases)
GENESIS="0"*64
VERSION=1
DEFAULT_LEDGER=DEFAULT_DB.with_name("editorial-authority.sqlite3")
LOCK_FIELDS={"headline","teaser","body_html"}|MEDIA_LOCKS
MATERIAL_FIELDS=("publication_id","canonical_slug","canonical_publication_id","editorial_story_id",
                 "first_published","canonical_first_published_at","date","lastmod",
                 "canonical_last_material_update_at","meaningful_update_at","date_modified",
                 "meaningful_update_validated","sponsored","is_sponsored","sponsor_name","sponsor_url")
DATE_FIELDS={"first_published","canonical_first_published_at","canonical_last_material_update_at",
             "meaningful_update_at","date_modified"}
HEX=re.compile(r"[0-9a-f]{64}\Z")


def digest(obj):
    return sha(canonical_json(obj).encode("utf-8"))


def connect(path,create=False):
    p=Path(path).expanduser().resolve()
    if any((parent/".git").exists() or ((parent/"archive.json").is_file() and (parent/"articles").is_dir()) for parent in p.parents):
        raise ValueError("Private approval ledger must stay outside website/worktree directories")
    if create:
        p.parent.mkdir(parents=True,exist_ok=True)
        try:
            fd=os.open(p,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);os.close(fd)
        except FileExistsError:
            pass
        db=sqlite3.connect(p,timeout=10)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY, event TEXT NOT NULL, digest TEXT NOT NULL UNIQUE)")
        db.commit()
    else:
        db=sqlite3.connect(p.as_uri()+"?mode=ro",uri=True)
        db.execute("PRAGMA query_only=ON")
    return db


def stage_hash(path):
    return sha((Path(path)/"manifest.json").read_bytes())


def article_row(buf,slug):
    rows=json.loads(buf)
    if not isinstance(rows,list):raise ValueError("Invalid archive inventory")
    found=[r for r in rows if isinstance(r,dict) and r.get("slug")==slug]
    if len(found)!=1:raise ValueError("Missing or duplicate canonical archive route: "+slug)
    return found[0]


def hero(markup):
    matches=[m for m in FIGURE.finditer(markup) if "article-hero-image" in (attr(opener(m.group()),"class") or "").split()]
    if len(matches)!=1:raise ValueError("Missing or ambiguous hero structure")
    return matches[0]


def identity(row,slug,pub):
    if (not valid_slug(slug) or not isinstance(pub,str) or not pub or
        row.get("slug")!=slug or row.get("publication_id")!=pub or row.get("canonical_slug")!=slug or
        row.get("canonical_publication_id")!=pub or editorially_quarantined(row) or row.get("retired_custom")):
        raise ValueError("Publication is missing, retired, quarantined or no longer owns the approved canonical route")


def material_anchor(row,evidence):
    if len(evidence["article_schemas"])!=1:raise ValueError("Ambiguous article structured data")
    schema=evidence["article_schemas"][0]
    values={k:(datetime_value(row.get(k)) or row.get(k)) if k in DATE_FIELDS else row.get(k) for k in MATERIAL_FIELDS}
    values["schema_datePublished"]=datetime_value(schema.get("datePublished")) or schema.get("datePublished")
    values["schema_dateModified"]=datetime_value(schema.get("dateModified")) or schema.get("dateModified")
    return values


def stage_values(path,*,private_staging=False):
    """Extract authority only from a verified, explicitly selected stage."""
    path=Path(path).resolve();m=verify_stage(path);slug=m["slug"];pub=m["publication_id"]
    rel="articles/"+slug+".html"
    b=article_row((path/"before/archive.json").read_bytes(),slug)
    a=article_row((path/"rendered/archive.json").read_bytes(),slug)
    for row in (b,a):identity(row,slug,pub)
    original=(path/"before"/rel).read_bytes();rendered=(path/"rendered"/rel).read_bytes()
    expected=sha(json.dumps(b,ensure_ascii=False,sort_keys=True).encode()+b"\0"+original)
    if expected!=m["source_digest"]:raise ValueError("Stage source revision digest does not match its original archive and page")
    before=ArticlePage(original.decode()).evidence();after=ArticlePage(rendered.decode()).evidence()
    if material_anchor(b,before)!=material_anchor(a,after):raise ValueError("Approval cannot change material publication identity or timestamps")
    if before["canonical_links"]!=after["canonical_links"] or after["canonical_links"]!=[SITE+"/articles/"+slug+".html"]:
        raise ValueError("Stage canonical identity differs")
    values={};receipts=[];image_aliases=[]
    if m["version"]==3 and m.get("operation")=="copy_only":
        for k in ("headline","teaser"):
            if b[k]!=a[k]:values[k]=[b[k],a[k]]
        if inline_blocks(before["body_html"])!=inline_blocks(after["body_html"]):
            raise ValueError("Approval changed generated inline recommendation")
        prior_body=editorial_html(before["body_html"]);approved_body=editorial_html(after["body_html"])
        if prior_body!=approved_body:
            BodyPolicy(approved_body)
            values["body_html"]=[prior_body,approved_body]
    elif m["version"]==2 and not m.get("featured_changed") and m.get("assets")==[]:
        # Only already-published gallery references may be approved before
        # immutable remote delivery. Never store reserved .invalid URLs.
        old_gallery=b.get("carousel_images") or [];new_gallery=a.get("carousel_images") or []
        old_hero=hero(original.decode()).group();new_hero=hero(rendered.decode()).group()
        prior=old_gallery or ([{"url":before["hero_images"][0]["src"]}]
                              if len(before["hero_images"])==1 and not before["hero_carousel"] else [])
        if not prior or not new_gallery or b["image_url"]!=a["image_url"] or prior[0]["url"]!=new_gallery[0]["url"]:
            raise ValueError("Only an existing retained-lead gallery revision is eligible for durable approval")
        known={p["url"] for p in prior}
        if any(p["url"] not in known or p["url"].startswith(STAGE_ORIGIN) for p in new_gallery):
            raise ValueError("Gallery contains an unapproved remote asset")
        if old_gallery!=new_gallery:values["carousel_images"]=[old_gallery,new_gallery]
        if old_hero!=new_hero:values["hero_html"]=[old_hero,new_hero]
        if set(values)!={"carousel_images","hero_html"}:raise ValueError("Gallery archive and hero must change together")
    elif m["version"]==4 or (m["version"]==5 and private_staging):
        receipts=m["assets"]
        old_gallery=b.get("carousel_images") or [];new_gallery=a.get("carousel_images") or []
        old_hero=hero(original.decode()).group();new_hero=hero(rendered.decode()).group()
        if old_gallery!=new_gallery:values["carousel_images"]=[old_gallery,new_gallery]
        if old_hero!=new_hero or m["featured_changed"]:values["hero_html"]=[old_hero,new_hero]
        if m["featured_changed"]:
            values["featured"]=[featured(b),featured(a)]
            values["feature_meta"]=[feature_metadata(before),feature_metadata(after)]
            values["feature_schema"]=[schema_image(before),schema_image(after)]
            image_aliases=receipt_aliases(path,m,b,before)+[a["image_url"]]
        elif b["image_url"]!=a["image_url"]:
            raise ValueError("Secondary delivered gallery changed the featured image")
        approved_urls={r["public_url"] for r in receipts}
        gallery_urls={p["url"] for p in new_gallery}
        old_urls={p["url"] for p in old_gallery}|{b["image_url"]}
        if not old_gallery and len(before["hero_images"])==1 and not before["hero_carousel"]:
            old_urls.add(before["hero_images"][0]["src"])
        if not approved_urls<=gallery_urls|{a["image_url"]} or not gallery_urls<=old_urls|approved_urls:
            raise ValueError("Delivered gallery references unknown images")
    else:
        raise ValueError("New images or featured-image changes require verified immutable delivery before durable approval")
    if not values:raise ValueError("Stage contains no supported durable editorial differences")
    return {"stage_digest":stage_hash(path),"source_digest":m["source_digest"],"saved_revision":m["revision"],"slug":slug,
            "publication_id":pub,"anchor":material_anchor(b,before),"stage_base":{k:v[0] for k,v in values.items()},
            "stage_desired":{k:v[1] for k,v in values.items()},"lead_url":a["image_url"] if "hero_html" in values else None,"receipts":receipts,"image_aliases":image_aliases,
            "source_state":{"headline":b["headline"],"teaser":b["teaser"],"body_html":editorial_html(before["body_html"]),
                            "carousel_images":b.get("carousel_images") or [],"hero_html":hero(original.decode()).group(),
                            "featured":featured(b),"feature_meta":feature_metadata(before),"feature_schema":schema_image(before)},
            "source_lead_url":b["image_url"]}


def state(db):
    active={};head=GENESIS;events=[];slugs={};withdrawn={}
    for seq,raw,ident in db.execute("SELECT seq,event,digest FROM events ORDER BY seq"):
        e=json.loads(raw)
        if seq!=len(events)+1 or e.get("sequence")!=seq or e.get("previous")!=head or e.get("version")!=VERSION or digest(e)!=ident:
            raise ValueError("Editorial approval chain is corrupt or incomplete")
        slug=e.get("slug");pub=e.get("publication_id")
        if not valid_slug(slug) or not isinstance(pub,str) or not pub:raise ValueError("Invalid approval identity")
        current=active.get(pub)
        if e.get("prior_approval")!=(current["id"] if current else None):raise ValueError("Broken publication approval ancestry")
        if current and current.get("kind")=="create" and e.get("kind") not in ("create","withdraw_create"):
            raise ValueError("A first-publication approval is immutable until source absorption")
        if any(pub==a["publication_id"] or slug==a["slug"] or e.get("draft_id")==a["draft_id"] for a in withdrawn.values()):
            raise ValueError("Withdrawn article identity cannot be reused")
        if e.get("kind")=="withdraw_create":
            from creation_authority import validate
            validate(e,active=active);withdrawn[pub]=current
            del active[pub];slugs.pop(slug,None)
        elif e.get("kind")=="create":
            from creation_authority import validate
            validate(e,active=active)
            if slug in slugs and slugs[slug]!=pub:raise ValueError("Two approvals claim one canonical route")
            active[pub]=dict(e,id=ident);slugs[slug]=pub
        elif e.get("kind")=="approve":
            if slug in slugs and slugs[slug]!=pub:raise ValueError("Two approvals claim one canonical route")
            if not e.get("locks") or set(e["locks"])-LOCK_FIELDS:raise ValueError("Unsupported authority field")
            title=e["locks"].get("headline",{}).get("desired")
            if isinstance(title,str) and any(a.get("kind")=="create" and a["draft"]["headline"].casefold()==title.casefold() for a in active.values()):
                raise ValueError("Headline conflicts with reserved creation")
            for lock in e["locks"].values():
                if not isinstance(lock.get("accepted"),list) or lock["desired"] not in lock["accepted"]:raise ValueError("Invalid approval lock")
            active[pub]=dict(e,id=ident);slugs[slug]=pub
        elif e.get("kind")=="release":
            if not current or current["slug"]!=slug:raise ValueError("Invalid release")
            del active[pub];slugs.pop(slug,None)
        else:raise ValueError("Unknown approval event")
        head=ident;events.append(dict(e,id=ident))
    return head,active,events


def append(db,event):
    ident=digest(event)
    db.execute("INSERT INTO events VALUES (?,?,?)",(event["sequence"],canonical_json(event),ident))
    return dict(event,id=ident)


def approve(db,stage,expected_head,confirm,*,delivery_client=None,allow_simulated=False,private_staging=False):
    # Never implicitly approve a changed package, or a stale ledger view.
    v=stage_values(stage,private_staging=private_staging)
    if confirm!=v["stage_digest"]:raise ValueError("Explicit confirmation must match the verified stage manifest SHA-256")
    if v["receipts"]:
        from bunny_delivery import Bunny,Config,revalidate_delivery
        modes={r["mode"] for r in v["receipts"]}
        if ("staging_verified" in modes and (not private_staging or modes!={"staging_verified"} or delivery_client is None)
                or modes!={"bunny_verified"} and modes!={"staging_verified"} and not allow_simulated):
            raise ValueError("Simulated, unverified or staging-only delivery cannot authorize ordinary durable media")
        revalidate_delivery(stage,delivery_client or Bunny(Config.from_env()),allow_simulated=allow_simulated,private_staging=private_staging)
        if stage_hash(stage)!=confirm:raise ValueError("Delivered stage changed during revalidation")
    with db:
        db.execute("BEGIN IMMEDIATE")
        head,active,events=state(db)
        if expected_head!=head:raise ValueError("Approval ledger changed; inspect before retrying")
        if any(e.get("stage_digest")==v["stage_digest"] for e in events):raise ValueError("Stage was already approved; review current authority")
        pub=v["publication_id"];old=active.get(pub)
        if any(e["slug"]==v["slug"] and e["publication_id"]!=pub for e in active.values()):raise ValueError("Approved canonical route belongs to another publication")
        if old and old.get("kind")=="create":raise ValueError("New article identity is immutable until source absorption")
        headline=v["stage_desired"].get("headline")
        if headline and any(e.get("kind")=="create" and e["draft"]["headline"].casefold()==headline.casefold()
                            for e in active.values()):
            raise ValueError("Headline conflicts with a reserved new article")
        locks=copy.deepcopy(old["locks"]) if old else {}
        if old:
            if old["slug"]!=v["slug"] or old["anchor"]!=v["anchor"]:
                raise ValueError("Material publication revision changed; release/review before new approval")
            # Successive approved edits must be based on the last applied
            # approved state, not a stale pre-approval draft.
            for k,prior in locks.items():
                expected=prior["desired"];observed=v["source_state"][k]
                if k=="hero_html":
                    from presentation_policy import public_hero
                    # A prior published hero may have the exact known public
                    # credit-only cleanup applied; never accept an older
                    # editorial variant, altered image, alt text or caption.
                    if observed==public_hero(expected):continue
                if observed!=expected:
                    raise ValueError("New approval is based on stale protected "+k)
            if old.get("lead_url") and v["source_lead_url"]!=old["lead_url"]:
                raise ValueError("Prior approved lead image no longer matches")
        for k,baseline in v["stage_base"].items():
            accepted=list(locks.get(k,{}).get("accepted",[]))
            for value in (baseline,v["stage_desired"][k]):
                if value not in accepted:accepted.append(value)
            locks[k]={"accepted":accepted,"desired":v["stage_desired"][k]}
        event={"version":VERSION,"sequence":len(events)+1,"previous":head,"kind":"approve","prior_approval":old["id"] if old else None,
               "approved_at":datetime.now(timezone.utc).isoformat(),"slug":v["slug"],"publication_id":pub,
               "stage_digest":v["stage_digest"],"source_digest":v["source_digest"],"saved_revision":v["saved_revision"],
               "anchor":v["anchor"],"locks":locks,"lead_url":v["lead_url"] if v["lead_url"] is not None else old.get("lead_url") if old else None,
               "receipts":list({r["public_url"]:r for r in [*(old.get("receipts",[]) if old else []),*v["receipts"]]}.values()),
               "image_aliases":sorted(set(v["image_aliases"]+(old.get("image_aliases",[]) if old else [])))}
        return append(db,event)


def release(db,pub,expected_head,confirm):
    """Release protection only; never silently revert or publish article bytes."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        head,active,events=state(db);old=active.get(pub)
        if head!=expected_head or not old or old["id"]!=confirm:raise ValueError("Stale or unconfirmed release")
        if old.get("kind")=="create":raise ValueError("First-publication identity cannot be released by the ordinary editor")
        return append(db,{"version":VERSION,"sequence":len(events)+1,"previous":head,"kind":"release",
                          "prior_approval":old["id"],"publication_id":pub,"slug":old["slug"],
                          "approved_at":datetime.now(timezone.utc).isoformat()})


def known(lock,value,field):
    if value not in lock["accepted"]:raise ValueError("Conflicting generated "+field+"; editorial review required")
    return lock["desired"]


def alias_map(locks):
    return {k:v["accepted"] for k,v in locks.items() if k in ("headline","teaser")}


def project_rss(markup,row,locks):
    ET.fromstring(markup)
    def replace(m):
        item=m.group();x=ET.fromstring('<r xmlns:media="http://search.yahoo.com/mrss/" xmlns:atom="http://www.w3.org/2005/Atom" xmlns:content="http://purl.org/rss/1.0/modules/content/">'+item+'</r>')[0]
        if route(x.findtext("link"))!=row["slug"]:return item
        if x.find("{http://purl.org/rss/1.0/modules/content/}encoded") is not None:raise ValueError("Full-content RSS requires review")
        for tag,k in (("title","headline"),("description","teaser")):
            if k not in locks:continue
            current=x.findtext(tag);desired=known(locks[k],current,"RSS "+k)
            if current!=desired:
                item,n=re.subn(r"(<"+tag+r">).*?(</"+tag+r">)",lambda m:m.group(1)+esc(desired)+m.group(2),item,count=1,flags=re.S)
                if n!=1:raise ValueError("Missing RSS field")
        return item
    out=ITEM.sub(replace,markup);ET.fromstring(out);return out


def project_data(doc,row,rows,locks,body_aliases,*,image_aliases=()):
    slug=row["slug"];heads=locks.get("headline",{"accepted":[row["headline"]]})["accepted"]
    teasers=locks.get("teaser",{"accepted":[row["teaser"]]})["accepted"]
    body_values={normalized(v) for v in body_aliases}
    img_values=set(image_aliases) if "featured" in locks else archive_card_image_urls(row)
    def visit(obj):
        if isinstance(obj,list):
            for x in obj:visit(x)
        elif isinstance(obj,dict):
            direct=obj.get("slug")==slug or route(obj.get("article_url") or obj.get("url"))==slug
            candidate=obj.get("headline") in heads and "image_url" in obj
            if direct or candidate:
                if obj.get("publication_id") and obj["publication_id"]!=row["publication_id"]:
                    raise ValueError("Data card publication identity conflicts with approval")
                if not direct:
                    if (any(r.get("slug")!=slug and r.get("headline")==obj["headline"] for r in rows) or obj.get("teaser") not in teasers or
                        obj.get("image_url") not in img_values or not card_publication_time_matches(obj,row)):
                        raise ValueError("Ambiguous headline-only data card on replay")
                for k in ("headline","teaser"):
                    if k in locks and k in obj:obj[k]=known(locks[k],obj[k],"data "+k)
                if "featured" in locks and "image_url" in obj:
                    if obj["image_url"] not in img_values:raise ValueError("Conflicting generated data card image")
                    obj["image_url"]=locks["featured"]["desired"]["image_url"]
                if "body_html" in locks and "body" in obj:
                    if normalized(obj["body"]) not in body_values:raise ValueError("Conflicting generated mirrored body")
                    obj["body"]=text_from_html(locks["body_html"]["desired"])
            for x in obj.values():visit(x)
    visit(doc)


def load_json(read,rel):
    return json.loads(read(rel))


def check_exclusions(read,row,entry):
    redirects=load_json(read,"data/canonical-redirects.json")
    retired=load_json(read,"data/custom-retirements.json")
    slug=entry["slug"];heads=entry["locks"].get("headline",{"accepted":[row["headline"]]})["accepted"]
    if any(x.get("source_slug")==slug for x in redirects["redirects"]) or any(x.get("slug")==slug for x in retired["slugs"]) or any(x.get("headline") in heads for x in retired["headlines"]):
        raise ValueError("Approved route is redirected or retired; no recovery permitted")
    locks=entry["locks"]
    if set(locks)&{"headline","teaser","body_html"}:
        if slug in load_json(read,CONTENT_LEDGER)["overrides"]:raise ValueError("Existing production copy authority conflicts with newsroom approval")
    if set(locks)&MEDIA_LOCKS:
        if slug in load_json(read,OVERRIDES)["overrides"]:raise ValueError("Existing production image authority conflicts with newsroom approval")


def replay(root,db,output,*,allow_simulated=False,public_presentation=False,private_staging=False,exclude_creations=False):
    """Project all active approvals into a private overlay; fail before writing on conflict."""
    root=Path(root).resolve();output=Path(output).resolve()
    if output.exists() or output.is_relative_to(root) or root.is_relative_to(output):raise ValueError("Choose a new private replay directory outside source")
    ledger=Path(db.execute("PRAGMA database_list").fetchone()[2]).resolve()
    if ledger.is_relative_to(root):raise ValueError("Private authority ledger must stay outside publication checkout")
    head,active,events=state(db)
    if any(e.get("kind") in ("create","withdraw_create") for e in events):
        if not private_staging or not exclude_creations:
            raise ValueError("First-publication events require the isolated creation projection")
        active={pub:e for pub,e in active.items() if e.get("kind")!="create"}
    # Build the exact target list from the source archive, then bind the bytes
    # to the single checked inventory scan before using them for replay.
    archive_raw=safe_path(root,"archive.json").read_bytes()
    rows=json.loads(archive_raw)
    by_slug={r["slug"]:r for r in rows}
    if len(by_slug)!=len(rows):raise ValueError("Duplicate generated archive routes")
    targets=[]
    for pub,entry in sorted(active.items()):
        slug=entry["slug"]
        if slug not in by_slug:raise ValueError("Approved publication absent or duplicated: "+slug)
        targets.append((slug,pub,by_slug[slug]["headline"]))
    initial=scan_surfaces_many(root,targets)
    if (initial["errors"] or initial["truncated"]
            or initial["hashes"].get("archive.json")!=sha(archive_raw)):
        raise ValueError("Source scan incomplete or archive changed")
    changes={};diagnostics=[];outcomes=[]
    def original(rel):
        raw=safe_path(root,rel).read_bytes()
        if initial["hashes"].get(rel)!=sha(raw):raise ValueError("Generated source changed during replay: "+rel)
        return raw
    def read(rel):
        return changes[rel][1] if rel in changes else original(rel)
    def save(rel,new):
        old=original(rel)
        if old!=new:changes[rel]=(old,new)
        else:changes.pop(rel,None)
    # Recheck archive bytes against the inventory before projecting copy.
    if read("archive.json")!=archive_raw:raise ValueError("Archive changed during replay")
    for pub,entry in sorted(active.items()):
        slug=entry["slug"];locks=entry["locks"];rel="articles/"+slug+".html"
        for receipt in entry.get("receipts",[]):
            if receipt.get("mode")=="staging_verified":
                if not private_staging:raise ValueError("Private staging image approval cannot enter ordinary replay")
                from staging_media import validate_receipt
                validate_receipt(receipt)
            elif receipt.get("mode")!="bunny_verified" and not allow_simulated:
                raise ValueError("Simulated image approval is not eligible for real replay")
        found=[r for r in rows if r.get("slug")==slug]
        if len(found)!=1 or sum(r.get("publication_id")==pub for r in rows)!=1:raise ValueError("Approved publication absent or duplicated: "+slug)
        row=found[0];identity(row,slug,pub);check_exclusions(read,row,entry)
        markup=read(rel).decode();before=ArticlePage(markup).evidence()
        if before["canonical_links"]!=[SITE+"/articles/"+slug+".html"] or not before["body_html"] or material_anchor(row,before)!=entry["anchor"]:
            raise ValueError("Material reporting or publication identity changed; review approval: "+slug)
        new={k:row[k] for k in ("headline","teaser")}
        for k in new:
            if k in locks:new[k]=known(locks[k],row[k],"archive "+k)
        if "headline" in locks:
            if any(r.get("slug")!=slug and r.get("headline") in locks["headline"]["accepted"] for r in rows):raise ValueError("Approved headline collides with another publication")
        old_body=editorial_html(before["body_html"]);old_plain=text_from_html(old_body)
        approved_body=known(locks["body_html"],old_body,"article body") if "body_html" in locks else None
        body_aliases=[text_from_html(v) for v in locks["body_html"]["accepted"]] if approved_body is not None else [old_plain]
        new_plain=text_from_html(approved_body) if approved_body is not None else old_plain
        body=None
        if approved_body is not None:
            BodyPolicy(approved_body)
            body=before["body_html"] if approved_body==old_body else restore_inline(before["body_html"],approved_body)
        alias=alias_map(locks)
        if set(locks)&{"headline","teaser","body_html"}:
            markup=patch_article_copy(markup,row,new,body,replay_aliases=alias)
        feature=featured_values(locks["featured"],featured(row)) if "featured" in locks else None
        image_aliases=set(entry.get("image_aliases",[]))
        if feature:
            image_aliases.add(feature["image_url"])
            if not any(r["public_url"]==feature["image_url"] for r in entry.get("receipts",[])):
                raise ValueError("Featured image approval has no verified immutable receipt")
        if "hero_html" in locks:
            if feature is None and row["image_url"]!=entry["lead_url"]:raise ValueError("Featured image changed since gallery approval")
            f=hero(markup)
            if public_presentation:
                from presentation_policy import hero_projection
                desired=hero_projection(locks["hero_html"],f.group())
            else:desired=known(locks["hero_html"],f.group(),"rendered gallery/hero")
            markup=markup[:f.start()]+desired+markup[f.end():]
        gallery=known(locks["carousel_images"],row.get("carousel_images") or [],"archive carousel") if "carousel_images" in locks else None
        if feature:
            markup=project_feature_article(markup,locks)
            markup,_=linked_images(markup,slug,image_aliases,feature["image_url"])
        # Scope related-card edits to canonical route, excluding editorial body links.
        if set(locks)&{"headline","teaser","body_html"}:
            markup,_,unresolved=patch_copy_cards(markup,slug,row,new,old_plain,new_plain,body is not None,replay_aliases=alias,body_aliases=body_aliases)
            if unresolved:raise ValueError("Unresolved route-linked display copy on canonical page")
        if declared_sponsored(row):markup=sponsored_stage_transform(markup,slug)
        after=ArticlePage(markup).evidence()
        if material_anchor(row,after)!=entry["anchor"] or after["canonical_links"]!=before["canonical_links"] or after["byline"]!=before["byline"]:
            raise ValueError("Replay changed canonical publication metadata")
        if gallery and ([(p["url"],p.get("alt","")) for p in gallery]
                        !=[(img.get("src"),img.get("alt","")) for img in after["hero_images"]]):
            raise ValueError("Replay gallery and archive disagree")
        if gallery and not feature:
            if (not before["hero_images"] or before["hero_images"][0].get("src")!=after["hero_images"][0].get("src")
                    or feature_metadata(before)!=feature_metadata(after)
                    or schema_image(before)!=schema_image(after)):
                raise ValueError("Retained gallery changed the lead or social image metadata")
        if feature and (after["meta"].get("og:image")!=[feature["image_url"]] or after["meta"].get("twitter:image")!=[feature["image_url"]]):
            raise ValueError("Replayed image and social metadata disagree")
        if "hero_html" not in locks and before["hero_images"]!=after["hero_images"]:
            raise ValueError("Copy replay changed existing photos")
        save(rel,markup.encode())
        # Reuse the exact per-publication results from the checked initial
        # inventory. Each referenced file is still rehashed when read, and the
        # full final scan still rejects any source drift.
        refs={p for paths in initial["groups_by_slug"][slug].values() for p in paths}|{"feed.xml","data.json"}
        if set(locks)&{"headline","teaser","body_html","featured"}:
            if feature:refs.add(AUTHORITY)
            for path in sorted(refs-{rel,"archive.json"}):
                raw=read(path)
                if path.endswith(".html"):
                    updated=raw.decode()
                    if set(locks)&{"headline","teaser","body_html"}:
                        updated,_,bad=patch_copy_cards(updated,slug,row,new,old_plain,new_plain,body is not None,replay_aliases=alias,body_aliases=body_aliases)
                        if bad:raise ValueError("Unresolved route-linked display copy: "+path)
                    if feature:updated,_=linked_images(updated,slug,image_aliases,feature["image_url"])
                    save(path,updated.encode())
                elif path=="feed.xml" or path.endswith("/feed.xml") or path=="rss.xml":
                    updated=project_rss(raw.decode(),row,locks) if set(locks)&{"headline","teaser","body_html"} else raw.decode()
                    if feature:updated,_=rss_images(updated,slug,image_aliases,feature["image_url"])
                    save(path,updated.encode())
                elif path=="data.json":
                    doc=json.loads(raw);baseline=copy.deepcopy(doc);project_data(doc,row,rows,locks,body_aliases,image_aliases=image_aliases)
                    if doc!=baseline:save(path,json_bytes(doc))
                elif path==AUTHORITY and feature:
                    doc=json.loads(raw);matches=[x for x in doc["items"] if x.get("slug")==slug]
                    if len(matches)>1:raise ValueError("Duplicate RSS/social image authority")
                    if matches:
                        if matches[0].get("image_url") not in image_aliases:raise ValueError("Conflicting generated RSS/social authority")
                        if matches[0]["image_url"]!=feature["image_url"]:
                            matches[0]["image_url"]=feature["image_url"];save(path,json_bytes(doc))
                elif path in INDEXES:
                    doc=json.loads(raw);updated=project_index(path,doc,row,locks)
                    if updated!=doc:save(path,json_bytes(updated))
                elif path==APP:
                    app=json.loads(raw)
                    for item in [app.get("hero"),*app.get("top_stories",[]),*app.get("more_news",[])]:
                        if isinstance(item,dict) and item.get("slug")==slug and set(item)!={"slug"}:raise ValueError("App ranking embeds copy")
                elif recognized_private_reference(path,raw):
                    pass  # Known private engine evidence must remain byte-for-byte unchanged.
                elif path not in PROTECTED|{AUTHORITY,CONTENT_LEDGER} and not ("sitemap" in path and path.endswith(".xml")):
                    diagnostics.append({"slug":slug,"path":path,"reason":"Unmapped reference requires cutover review"})
        for k,v in new.items():
            if k in locks:
                seo={"headline":"seo_title","teaser":"meta_description"}[k]
                if row.get(seo) and row[seo] in locks[k]["accepted"]:row[seo]=v
                row[k]=v
        if body is not None:
            if "body" in row:row["body"]=new_plain
            if "article_word_count" in row:row["article_word_count"]=len(new_plain.split())
            if "article_paragraph_count" in row:row["article_paragraph_count"]=len([x for x in new_plain.split("\n\n") if x.strip()])
        if feature:
            for k in FEATURE_FIELDS:
                if k in feature:row[k]=feature[k]
                else:row.pop(k,None)
        if gallery is not None:row["carousel_images"]=gallery
        outcomes.append({"slug":slug,"publication_id":pub,"approval":entry["id"],"fields":sorted(locks),"status":"verified"})
    if rows!=json.loads(original("archive.json")):save("archive.json",json_bytes(rows))
    final=scan_surfaces_many(root,[])
    if final["errors"] or final["truncated"] or final["hashes"]!=initial["hashes"]:raise ValueError("Generated source changed before replay package completion")
    if state(db)[0]!=head:raise ValueError("Approval ledger changed during replay")
    manifest={"version":VERSION,"mode":"private_authority_replay","production_enabled":False,"cutover_allowed":False,
              "ledger_head":head,"files_scanned":initial["files_scanned"],"approvals":outcomes,"diagnostics":diagnostics,
              "files":[{"path":p,"before_sha256":sha(b),"after_sha256":sha(a)} for p,(b,a) in sorted(changes.items())]}
    if public_presentation:manifest["presentation_policy"]="public_photo_credit_cleanup_v1"
    output.parent.mkdir(parents=True,exist_ok=True);tmp=Path(tempfile.mkdtemp(prefix=".authority-",dir=output.parent))
    try:
        for p,(old,new) in sorted(changes.items()):
            for prefix,data in (("before",old),("rendered",new)):
                target=safe_path(tmp,prefix+"/"+p);target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(data)
        (tmp/"replay.json").write_bytes(json_bytes(manifest));verify_replay(tmp)
        if output.exists():raise ValueError("Replay output exists")
        tmp.rename(output);return manifest
    except BaseException:
        shutil.rmtree(tmp,ignore_errors=True);raise


def verify_replay(output):
    output=Path(output).resolve();m=json.loads((output/"replay.json").read_bytes())
    if m.get("version")!=VERSION or m.get("mode")!="private_authority_replay" or m.get("production_enabled") is not False or m.get("cutover_allowed") is not False or not HEX.fullmatch(m.get("ledger_head","")):raise ValueError("Invalid private replay manifest")
    if m.get("presentation_policy") not in (None,"public_photo_credit_cleanup_v1"):
        raise ValueError("Unsupported publication presentation policy")
    seen=set()
    for r in m["files"]:
        p=r["path"]
        if p in seen or Path(p).is_absolute() or ".." in Path(p).parts:raise ValueError("Invalid replay file path")
        seen.add(p)
        for prefix,k in (("before","before_sha256"),("rendered","after_sha256")):
            if sha(safe_path(output,prefix+"/"+p).read_bytes())!=r[k]:raise ValueError("Replay checksum mismatch: "+p)
    for prefix in ("before","rendered"):
        if {p.relative_to(output/prefix).as_posix() for p in (output/prefix).rglob("*") if p.is_file()}!=seen:raise ValueError("Replay file inventory differs")
    return m


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--ledger",type=Path,default=DEFAULT_LEDGER)
    sub=p.add_subparsers(dest="cmd",required=True)
    q=sub.add_parser("inspect-stage");q.add_argument("stage",type=Path)
    q=sub.add_parser("list")
    q=sub.add_parser("approve");q.add_argument("stage",type=Path);q.add_argument("--expected-head",required=True);q.add_argument("--confirm",required=True)
    q=sub.add_parser("release");q.add_argument("--publication-id",required=True);q.add_argument("--expected-head",required=True);q.add_argument("--confirm",required=True)
    q=sub.add_parser("replay");q.add_argument("--root",type=Path,required=True);q.add_argument("--output",type=Path,required=True)
    q=sub.add_parser("verify-replay");q.add_argument("output",type=Path)
    a=p.parse_args()
    if a.cmd=="inspect-stage":
        v=stage_values(a.stage);result={k:v[k] for k in ("stage_digest","publication_id","slug","saved_revision")};result["fields"]=list(v["stage_base"])
    elif a.cmd=="verify-replay":result=verify_replay(a.output)
    elif a.cmd=="list" and not a.ledger.expanduser().exists():result={"head":GENESIS,"active":[]}
    else:
        with closing(connect(a.ledger,create=a.cmd=="approve")) as db:
            if a.cmd=="list":
                head,active,_=state(db);result={"head":head,"active":[{"id":e["id"],"slug":e["slug"],"publication_id":e["publication_id"],"fields":list(e["locks"])} for e in active.values()]}
            elif a.cmd=="approve":
                e=approve(db,a.stage,a.expected_head,a.confirm);result={"id":e["id"],"slug":e["slug"],"fields":list(e["locks"]),"publication_enabled":False}
            elif a.cmd=="release":
                e=release(db,a.publication_id,a.expected_head,a.confirm);result={"id":e["id"],"released":True,"publication_enabled":False}
            else:result=replay(a.root,db,a.output)
    print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=="__main__":main()


