"""Field-scoped replay of delivered article media; source provenance is immutable."""
from __future__ import annotations
import copy
import json
import re
import xml.etree.ElementTree as ET
from content_contract import ArticlePage
from stage_publish import (ANCHOR,IMG,ITEM,RSS_IMAGE,META,LD,attr,opener,route,set_attr,patch_img)

FEATURE_FIELDS=("image_url","rss_social_image_url","article_image_override","image_credit",
                "rss_social_image_source","social_image_source","social_image_is_source")
IMAGE_META={"og:image","twitter:image","og:image:url","og:image:secure_url","twitter:image:src",
            "og:image:width","og:image:height","og:image:alt","twitter:image:alt","og:image:type"}
MEDIA_LOCKS={"featured","feature_meta","feature_schema","hero_html","carousel_images"}


def featured(row):
    return {k:row[k] for k in FEATURE_FIELDS if k in row}


def metadata(evidence):
    return {k:v for k,v in evidence["meta"].items() if k in IMAGE_META}


def schema_image(evidence):
    if len(evidence["article_schemas"])!=1:raise ValueError("Ambiguous article image schema")
    return evidence["article_schemas"][0].get("image")


def allowed(lock,value,label):
    if value not in lock["accepted"]:raise ValueError("Conflicting generated "+label+"; editorial review required")
    return lock["desired"]


def featured_values(lock,current):
    """Allow mixed known per-field archive states, not arbitrary new images."""
    desired=lock["desired"]
    for k in set(current)|set(desired)|{k for v in lock["accepted"] for k in v}:
        values=[(k in v,v.get(k)) for v in lock["accepted"]]
        if (k in current,current.get(k)) not in values:
            raise ValueError("Conflicting generated archive image field: "+k)
    return desired


def project_article(markup,locks):
    if "featured" not in locks:return markup
    ml=locks["feature_meta"];sl=locks["feature_schema"]
    before=ArticlePage(markup).evidence()
    desired=ml["desired"];observed=metadata(before)
    if set(observed)!=set(desired):raise ValueError("Generated social image metadata inventory changed")
    seen={}
    def meta(m):
        tag=m.group();key=(attr(tag,"property") or attr(tag,"name") or "").lower()
        if key not in IMAGE_META:return tag
        seen[key]=seen.get(key,0)+1
        old=attr(tag,"content")
        if [old] not in [v.get(key) for v in ml["accepted"]] or len(desired[key])!=1:
            raise ValueError("Conflicting generated social image metadata: "+key)
        return set_attr(tag,"content",desired[key][0]) if old!=desired[key][0] else tag
    out=META.sub(meta,markup)
    if seen!={k:1 for k in desired}:raise ValueError("Missing or duplicate image metadata")
    count=0
    def schema(m):
        nonlocal count
        if (attr(m.group(1),"type") or "").lower()!="application/ld+json":return m.group()
        obj=json.loads(m.group(2))
        if not isinstance(obj,dict) or obj.get("@type") not in ("NewsArticle","Article","BlogPosting"):return m.group()
        count+=1;new=allowed(sl,obj.get("image"),"structured data image")
        if obj.get("image")==new:return m.group()
        obj["image"]=new
        return m.group(1)+json.dumps(obj,ensure_ascii=False,separators=(",",":")).replace("<","\\u003c")+m.group(3)
    out=LD.sub(schema,out)
    if count!=1:raise ValueError("Ambiguous article image schema")
    after=ArticlePage(out).evidence()
    if metadata(after)!=desired or schema_image(after)!=sl["desired"] or before["body_html"]!=after["body_html"]:
        raise ValueError("Delivered social media projection failed")
    return out


def linked_images(markup,slug,aliases,new=None):
    """Extract or project image tags in exact route-linked non-editorial cards."""
    evidence=ArticlePage(markup)
    span=(evidence.body_start,evidence.body_start+len(evidence.bodies[0])) if len(evidence.bodies)==1 else None
    collected=set()
    def replace(m):
        frag=m.group()
        if route(attr(opener(frag),"href"))!=slug or (span and span[0]<=m.start()<span[1]):return frag
        imgs=IMG.findall(frag)
        if not imgs:return frag
        if len(imgs)!=1 or re.search(r"<picture\b",frag,re.I):raise ValueError("Ambiguous linked image card")
        url=attr(imgs[0],"src")
        if not url:raise ValueError("Missing linked image URL")
        collected.add(url)
        if new is None:return frag
        if url not in aliases:raise ValueError("Conflicting generated linked card image")
        if url==new:return frag
        return IMG.sub(lambda t:patch_img(t.group(),new),frag,count=1)
    out=ANCHOR.sub(replace,markup)
    if span and ArticlePage(out).evidence()["body_html"]!=evidence.bodies[0]:raise ValueError("Media replay altered other editorial body")
    return out,collected


def rss_images(markup,slug,aliases,new=None):
    ET.fromstring(markup);collected=set()
    def replace(m):
        item=m.group()
        x=ET.fromstring('<r xmlns:media="http://search.yahoo.com/mrss/" xmlns:atom="http://www.w3.org/2005/Atom" xmlns:content="http://purl.org/rss/1.0/modules/content/">'+item+'</r>')[0]
        if route(x.findtext("link"))!=slug:return item
        def image(t):
            tag=t.group()
            if tag.lower().startswith("<enclosure") and not (attr(tag,"type") or "").startswith("image/"):return tag
            old=attr(tag,"url")
            if not old:raise ValueError("Missing RSS media URL")
            collected.add(old)
            if new is None:return tag
            if old not in aliases:raise ValueError("Conflicting generated RSS image")
            return set_attr(tag,"url",new) if old!=new else tag
        return RSS_IMAGE.sub(image,item)
    out=ITEM.sub(replace,markup);ET.fromstring(out)
    return out,collected


def receipt_aliases(stage,sm,before_row,before):
    """Known pre-approval URLs, scoped to the stage's exact publication."""
    slug=sm["slug"];aliases=set()
    for k in ("image_url","rss_social_image_url","source_image_url","hosted_image_url"):
        if isinstance(before_row.get(k),str) and before_row[k]:aliases.add(before_row[k])
    for k in ("og:image","twitter:image","og:image:url","og:image:secure_url","twitter:image:src"):
        aliases.update(before["meta"].get(k,[]))
    for f in sm["files"]:
        p=f["path"]
        if not f["before_sha256"]:continue
        if p.endswith(".html"):
            aliases.update(linked_images((stage/"before"/p).read_text(),slug,set())[1])
        elif p=="feed.xml" or p.endswith("/feed.xml") or p=="rss.xml":
            aliases.update(rss_images((stage/"before"/p).read_text(),slug,set())[1])
        elif p=="data/rss-social-image-authority.json":
            doc=json.loads((stage/"before"/p).read_bytes())
            for r in doc.get("items",[]):
                if r.get("slug")==slug and r.get("image_url"):aliases.add(r["image_url"])
    return sorted(x for x in aliases if isinstance(x,str) and x)
