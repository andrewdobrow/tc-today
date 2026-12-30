"""Offline, non-deployable publishing adapter for saved image and gallery edits.

Uses existing publisher archive, image-authority and override contracts. The
stage uses reserved .invalid URLs and verified local bytes; it is intentionally
not a CDN uploader, content re-generator, or production writer.
"""
from __future__ import annotations
import argparse
from contextlib import closing
import copy
import hashlib
import html
import json
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
from urllib.parse import urlsplit, unquote
import xml.etree.ElementTree as ET

from content_contract import (ArticlePage, SITE, sha, local_slug, editorially_quarantined,
                              declared_sponsored, sponsored_render_check, valid_slug, datetime_value)
from newsroom import (get_article, latest, source_gallery, draft_gallery,
                      normalize_gallery, DEFAULT_DB, editorial_body_changed, source_single_photo)
from publish_plan import scan_surfaces, audit_gate, checkout_identity, safe_path
from media_store import verified_asset, inspect_image
from public_reference_projection import INDEXES, project_index
from private_reference_policy import recognized_private_reference

STAGE_ORIGIN = "https://newsroom-staging.invalid"
OVERRIDES = "data/article-image-overrides.json"
AUTHORITY = "data/rss-social-image-authority.json"
APP = "data/top-news-app-feed.json"
VERSION = 2
IMG = re.compile(r"<img\b[^>]*>", re.I | re.S)
ANCHOR = re.compile(r"<a\b[^>]*>.*?</a\s*>", re.I | re.S)
FIGURE = re.compile(r"<figure\b[^>]*>.*?</figure\s*>", re.I | re.S)
META = re.compile(r"<meta\b[^>]*>", re.I | re.S)
LD = re.compile(r"(<script\b[^>]*>)(.*?)(</script\s*>)", re.I | re.S)
ITEM = re.compile(r"<item\b[^>]*>.*?</item\s*>", re.I | re.S)
RSS_IMAGE = re.compile(r"<(?:media:content|media:thumbnail|enclosure)\b[^>]*>", re.I | re.S)
# These are provenance/control ledgers, never public display records to edit
# via a reference search. The app payload is slug-only; it uses archive.json.
PROTECTED = {"data/editorial_story_registry.json", "data/editorial_state.json",
             "data/canonical-redirects.json", "data/custom-retirements.json",
             "data/article-content-overrides.json", "custom_articles.json", APP}


def json_bytes(value):
    return (json.dumps(value,ensure_ascii=False,indent=2)+"\n").encode("utf-8")


def attr_match(tag, key):
    return list(re.finditer(r"(?<![\w:-])"+re.escape(key)+r"\s*=\s*([\"'])(.*?)\1",tag,re.I|re.S))


def attr(tag, key):
    matches=attr_match(tag,key)
    if len(matches)>1:
        raise ValueError("Duplicate HTML attribute: "+key)
    return html.unescape(matches[0].group(2)) if matches else None


def set_attr(tag,key,value):
    m=attr_match(tag,key)
    if len(m)!=1:
        raise ValueError("Missing or ambiguous HTML attribute: "+key)
    start,end=m[0].span(2)
    return tag[:start]+html.escape(str(value),quote=True)+tag[end:]


def opener(fragment):
    return fragment[:fragment.index(">")+1]


def route(url):
    if not isinstance(url,str):
        return None
    p=urlsplit(url)
    if p.scheme not in ("","https") or p.netloc not in ("","treasurecoast.today"):
        return None
    return local_slug(p.path)


def patch_img(tag,new,alt=None):
    if any(attr(tag,k) is not None for k in ("srcset","data-src","data-srcset")):
        raise ValueError("Responsive/lazy image variants need a dedicated adapter")
    tag=set_attr(tag,"src",new)
    if alt is not None:
        tag=set_attr(tag,"alt",alt)
    return tag


def patch_cards(markup,slug,new):
    count=0
    def replace(m):
        nonlocal count
        frag=m.group()
        if route(attr(opener(frag),"href"))!=slug:
            return frag
        tags=IMG.findall(frag)
        if not tags:
            return frag       # text-only link; no image dependency
        if len(tags)!=1 or re.search(r"<picture\b",frag,re.I):
            raise ValueError("Ambiguous target card image layout")
        count+=1
        return IMG.sub(lambda x:patch_img(x.group(),new),frag,count=1)
    return ANCHOR.sub(replace,markup),count


# Matches the production V8 final paid-content exclusion. Kept as a pure
# staging transform (never execute arbitrary code from a checkout); the
# real-source regression compares this output with the actual V8 function.
SPONSORED_LOADER=re.compile(
    r'<script\b(?=[^>]*(?:\bdata-tct-mediavine-member-gate\b|'
    r'\bdata-tct-mediavine-src\s*=|'
    r'\bsrc\s*=\s*["\'](?:https?:)?//scripts\.mediavine\.com/|'
    r'\bsrc\s*=\s*["\']/member-ad-gate\.js(?:[?"\'])))[^>]*>[\s\S]*?</script>', re.I)
SPONSORED_STYLE=(
    '<style data-tct-sponsored-ad-free>'
    '.mv-headline-ad,.mv-leader,.mv_slot_target_desktop,.mv_slot_target_mobile,'
    '.article-ad-banner,.article-banner-slot,.article-house-banner,.mv-grid-ad'
    '{display:none!important;min-height:0!important;margin:0!important}'
    '</style>'
)


def sponsored_stage_transform(markup,slug):
    before=ArticlePage(markup).evidence()
    if not before["sponsored_markup"] or before["canonical_links"]!=[SITE+"/articles/"+slug+".html"]:
        raise ValueError("Sponsored stage requires the exact labeled canonical page")
    revised=SPONSORED_LOADER.sub("",markup)
    if "data-tct-sponsored-ad-free" not in revised:
        revised,n=re.subn(r"</head>",lambda m:SPONSORED_STYLE+"\n"+m.group(),revised,count=1,flags=re.I)
        if n!=1:
            raise ValueError("Sponsored page has no head for ad-free policy")
    if revised.count(SPONSORED_STYLE)!=1 or not sponsored_render_check(revised,slug)["passed"]:
        raise ValueError("Sponsored stage failed the final ad-free policy assertion")
    after=ArticlePage(revised).evidence()
    for field in ("body_html","headline","byline","canonical_links","article_schemas","hero_images","captions","sponsored_markup"):
        if before[field]!=after[field]:
            raise ValueError("Sponsored ad exclusion changed publication content: "+field)
    return revised


def esc(value):
    return html.escape(str(value),quote=True)


def gallery_figure(photos):
    if not 1<=len(photos)<=30:
        raise ValueError("A staged carousel needs 1–30 photos")
    def photo_caption(p):
        caption=p.get("caption","").strip()
        credit=p.get("credit","").strip()
        return caption+(" — " if caption and credit else "")+("Photo: "+credit if credit else "")
    if len(photos)==1:
        p=photos[0]
        cap=photo_caption(p)
        return '<figure class="article-hero-image"><img src="'+esc(p["url"])+'" alt="'+esc(p.get("alt",""))+'" loading="eager">'+(
            '<figcaption class="article-carousel-caption">'+esc(cap)+'</figcaption>' if cap else '')+'</figure>'
    parts=['<figure class="article-hero-image article-image-carousel" data-tct-carousel tabindex="0" aria-label="Photo gallery, '+str(len(photos))+' images"><div class="article-carousel-track">']
    for i,p in enumerate(photos):
        parts.append('<div class="article-carousel-slide'+(' is-active' if i==0 else '')+'" data-carousel-slide="'+str(i)+'" aria-hidden="'+('false' if i==0 else 'true')+'"><img src="'+esc(p["url"])+'" alt="'+esc(p.get("alt",""))+'" loading="'+('eager' if i==0 else 'lazy')+'">')
        caption=photo_caption(p)
        if caption:
            parts.append('<div class="article-carousel-caption">'+esc(caption)+'</div>')
        parts.append('</div>')
    parts.append('</div><button type="button" class="article-carousel-nav article-carousel-prev" data-carousel-prev aria-label="Previous image">&#8249;</button><button type="button" class="article-carousel-nav article-carousel-next" data-carousel-next aria-label="Next image">&#8250;</button><div class="article-carousel-counter" data-carousel-counter>1 / '+str(len(photos))+'</div><div class="article-carousel-dots">')
    for i in range(len(photos)):
        parts.append('<button type="button" class="article-carousel-dot'+(' is-active' if i==0 else '')+'" data-carousel-dot="'+str(i)+'" aria-label="Show image '+str(i+1)+' of '+str(len(photos))+'" aria-current="'+('true' if i==0 else 'false')+'"></button>')
    parts.append('</div></figure>')
    return "".join(parts)


def check_original_gallery(markup,photos):
    """Do not silently discard publisher caption or alt text not in the archive."""
    figure=[m.group() for m in FIGURE.finditer(markup) if "article-hero-image" in (attr(opener(m.group()),"class") or "").split()]
    if len(figure)!=1:
        raise ValueError("Missing or ambiguous original gallery")
    frag=figure[0]
    slides=list(re.finditer(r'<div\b[^>]*\bdata-carousel-slide\s*=\s*["\'](\d+)["\'][^>]*>',frag,re.I))
    images=IMG.findall(frag)
    if len(photos)==1 and len(images)==1 and not slides:
        # A one-photo revision is rendered as a single hero, not an interactive carousel.
        photo=photos[0]
        if attr(images[0],"src")!=photo["url"] or (attr(images[0],"alt") or "")!=photo.get("alt",""):
            raise ValueError("Original gallery alt text or image disagrees with archive")
        caps=re.findall(r"<figcaption\b[^>]*>(.*?)</figcaption>",frag,re.I|re.S)
        caption=photo.get("caption","").strip();credit=photo.get("credit","").strip()
        full=caption+(" — " if caption and credit else "")+("Photo: "+credit if credit else "")
        if len(caps)>1 or any(" ".join(html.unescape(re.sub(r"<[^>]+>","",c)).split()) not in {" ".join(x.split()) for x in (caption,full,credit)} for c in caps):
            raise ValueError("Original gallery caption disagrees with archive; reconcile before staging")
        return
    if len(images)!=len(photos) or len(slides)!=len(photos):
        raise ValueError("Original gallery slide structure disagrees with archive")
    for i,(image,photo,slide) in enumerate(zip(images,photos,slides)):
        if attr(image,"src")!=photo["url"] or (attr(image,"alt") or "")!=photo.get("alt","") or int(slide.group(1))!=i:
            raise ValueError("Original gallery alt text, image or order disagrees with archive")
        chunk=frag[slide.end():slides[i+1].start() if i+1<len(slides) else len(frag)]
        captions=re.findall(r'<div\b[^>]*class="[^"]*\barticle-carousel-caption\b[^"]*"[^>]*>(.*?)</div>',chunk,re.I|re.S)
        if len(captions)>1 or re.search(r"<figcaption\b",chunk,re.I):
            raise ValueError("Unsupported original gallery caption structure")
        caption=photo.get("caption","").strip()
        credit=photo.get("credit","").strip()
        full=caption+(" — " if caption and credit else "")+("Photo: "+credit if credit else "")
        if captions:
            observed=" ".join(html.unescape(re.sub(r"<[^>]+>","",captions[0])).split())
            if observed not in {" ".join(x.split()) for x in (caption,full)}:
                raise ValueError("Original gallery caption disagrees with archive; reconcile before staging")


def patch_article(markup,slug,new,width,height,alternate,credit,mime="image/png",*,gallery=None,feature_changed=True,sponsored=False):
    before=ArticlePage(markup).evidence()
    if before["canonical_links"]!=[SITE+"/articles/"+slug+".html"] or before["body_count"]!=1 or not before["hero_images"]:
        raise ValueError("Stage supports an exact canonical article with a readable hero")
    if gallery is None and (before["hero_carousel"] or len(before["hero_images"])!=1):
        raise ValueError("Existing carousel requires an explicit ordered gallery revision")
    figure_spans=[m for m in FIGURE.finditer(markup) if "article-hero-image" in (attr(opener(m.group()),"class") or "").split()]
    if len(figure_spans)!=1:
        raise ValueError("Missing or ambiguous hero figure")
    f=figure_spans[0]
    frag=f.group()
    if re.search(r"<picture\b",frag,re.I) or any(any(attr(tag,k) is not None for k in ("srcset","data-src","data-srcset")) for tag in IMG.findall(frag)):
        raise ValueError("Unsupported responsive hero structure")
    if gallery is not None:
        if not before["hero_carousel"] and len(before["hero_images"])>1:
            raise ValueError("Multiple hero images without a publisher carousel need review")
        frag=gallery_figure(gallery)
    else:
        if len(IMG.findall(frag))!=1:
            raise ValueError("Unsupported article hero structure")
        frag=IMG.sub(lambda m:patch_img(m.group(),new,alternate),frag,count=1)
        caps=re.findall(r"<figcaption\b[^>]*>.*?</figcaption\s*>",frag,re.I|re.S)
        if any("img-credit" not in (attr(opener(x),"class") or "").split() for x in caps) or len(caps)>1:
            raise ValueError("Existing non-credit caption requires explicit editorial reconciliation")
        frag=re.sub(r"<figcaption\b[^>]*>.*?</figcaption\s*>","",frag,flags=re.I|re.S)
        if credit:
            frag=re.sub(r"</figure\s*>",lambda m:'<figcaption class="img-credit">'+html.escape(credit)+'</figcaption>'+m.group(),frag,count=1,flags=re.I)
    out=markup[:f.start()]+frag+markup[f.end():]
    meta_counts={}
    def meta(m):
        tag=m.group()
        key=(attr(tag,"property") or attr(tag,"name") or "").lower()
        if key in ("og:image","twitter:image","og:image:width","og:image:height","og:image:alt","twitter:image:alt","og:image:type"):
            meta_counts[key]=meta_counts.get(key,0)+1
            return set_attr(tag,"content",{"og:image":new,"twitter:image":new,"og:image:width":width,"og:image:height":height,"og:image:alt":alternate,"twitter:image:alt":alternate,"og:image:type":mime}[key])
        if key in ("og:image:url","og:image:secure_url","twitter:image:src"):
            meta_counts[key]=meta_counts.get(key,0)+1
            return set_attr(tag,"content",new)
        return tag
    if feature_changed:
        out=META.sub(meta,out)
    if feature_changed and (meta_counts.get("og:image")!=1 or meta_counts.get("twitter:image")!=1 or any(n!=1 for n in meta_counts.values())):
        raise ValueError("Missing or duplicate social image metadata")
    schemas=0
    def ld(m):
        nonlocal schemas
        if (attr(m.group(1),"type") or "").lower()!="application/ld+json":
            return m.group()
        doc=json.loads(m.group(2))
        if not isinstance(doc,dict):
            return m.group()
        typ=doc.get("@type")
        if typ not in ("NewsArticle","Article","BlogPosting"):
            return m.group()
        if "url" in doc and route(doc["url"])!=slug:
            raise ValueError("Structured data points to another article")
        if not isinstance(doc.get("image"),(list,str)):
            raise ValueError("Unsupported structured-data image shape")
        if isinstance(doc["image"],list):
            if len(doc["image"])!=1 or not isinstance(doc["image"][0],str):
                raise ValueError("Structured-data image variants require review")
            doc["image"]=[new]
        else:
            doc["image"]=new
        schemas+=1
        return m.group(1)+json.dumps(doc,ensure_ascii=False,separators=(",",":")).replace("<","\\u003c")+m.group(3)
    if feature_changed:
        out=LD.sub(ld,out)
    if feature_changed and schemas!=1:
        raise ValueError("Expected one supported article structured-data object")
    # Related story cards pointing back to the article may also be present.
    cards=0
    if feature_changed:
        out,cards=patch_cards(out,slug,new)
    after=ArticlePage(out).evidence()
    before_schema=copy.deepcopy(before["article_schemas"])
    after_schema=copy.deepcopy(after["article_schemas"])
    for schema in before_schema+after_schema:
        schema.pop("image",None)
    if (before["body_html"]!=after["body_html"] or before["headline"]!=after["headline"]
        or before["byline"]!=after["byline"] or before["canonical_links"]!=after["canonical_links"]
        or before_schema!=after_schema or before["sponsored_markup"]!=after["sponsored_markup"]
        or before["ad_loaders"]!=after["ad_loaders"]):
        raise ValueError("Non-media article content, identity or ad policy changed")
    expected_photos=[p["url"] for p in gallery] if gallery is not None else [new]
    if [x.get("src") for x in after["hero_images"]]!=expected_photos:
        raise ValueError("Ordered gallery image verification failed")
    if gallery is not None:
        if ([x.get("alt","") for x in after["hero_images"]]!=[p.get("alt","") for p in gallery]
            or after["hero_carousel"]!=(len(gallery)>1)):
            raise ValueError("Gallery alt text or control layout mismatch")
        # Verify the reconstructed figure including controls, captions and credit.
        if gallery_figure(gallery) not in out:
            raise ValueError("Gallery figure did not survive rendering")
    if feature_changed:
        schema_image=after["article_schemas"][0].get("image") if len(after["article_schemas"])==1 else None
        if after["meta"].get("og:image")!=[new] or after["meta"].get("twitter:image")!=[new] or schema_image not in (new,[new]):
            raise ValueError("Article social image verification failed")
        for key,expected in (("og:image:width",str(width)),("og:image:height",str(height))):
            if key in after["meta"] and after["meta"][key]!=[expected]:
                raise ValueError("Article social image dimensions disagree")
    elif before["meta"]!=after["meta"] or before["article_schemas"]!=after["article_schemas"]:
        raise ValueError("Secondary gallery edit changed featured metadata")
    if sponsored:
        out=sponsored_stage_transform(out,slug)
    return out,1+cards


def patch_rss(markup,slug,new):
    ET.fromstring(markup)
    count=0
    def patch(m):
        nonlocal count
        item=m.group()
        # Namespace declarations live on the RSS root.
        root=ET.fromstring('<r xmlns:media="http://search.yahoo.com/mrss/" xmlns:atom="http://www.w3.org/2005/Atom">'+item+'</r>')[0]
        if route(root.findtext("link"))!=slug:
            return item
        tags=RSS_IMAGE.findall(item)
        images=[x for x in tags if not x.lower().startswith("<enclosure") or (attr(x,"type") or "").startswith("image/")]
        if not images:
            raise ValueError("Target RSS item has no image field")
        count+=len(images)
        return RSS_IMAGE.sub(lambda x:set_attr(x.group(),"url",new) if x.group() in images else x.group(),item)
    out=ITEM.sub(patch,markup)
    ET.fromstring(out)
    return out,count


def card_publication_time_matches(card,row):
    """A rank card may display a validated material-update instant, not its first publication."""
    shown=card.get("published");first=row.get("first_published")
    if not isinstance(shown,str) or not shown or not isinstance(first,str) or not first:
        return False
    if shown==first:return True
    shown_dt=datetime_value(shown);first_dt=datetime_value(first)
    if shown_dt is None:return False
    if shown_dt==first_dt:return True
    material=datetime_value(row.get("canonical_last_material_update_at"))
    meaningful=datetime_value(row.get("last_meaningful_update_at"))
    # Never treat a routine save timestamp as a material update. Both archive
    # fields must agree and the validated instant must be later than publication.
    return (row.get("meaningful_update_validated") is True and first_dt is not None
            and material is not None and material==meaningful and material>first_dt
            and shown_dt==material)


def archive_card_image_urls(row):
    """Only current archive image or an exact content-addressed verified mirror."""
    source=row.get("image_url")
    values={source} if isinstance(source,str) and source else set()
    digest=row.get("image_sha256");key=row.get("image_storage_key");hosted=row.get("hosted_image_url")
    if (row.get("article_image_mirror_status")=="mirrored"
            and row.get("image_storage_provider")=="bunny"
            and source and row.get("source_image_url")==source
            and isinstance(digest,str) and re.fullmatch(r"[0-9a-f]{64}",digest)
            and isinstance(key,str)
            and re.fullmatch(r"articles/"+digest[:2]+"/"+digest+r"\.(?:png|jpe?g|webp|gif|avif)",key)
            and hosted=="https://images.treasurecoast.today/"+key):
        values.add(hosted)
    return values


def card_matches_publication(card,row,rows,*,heads=None,teasers=None,images=None):
    """Reference synchronization, never a publication/deduplication rule.

    Explicit permanent keys are authoritative. For a legacy card with no key,
    require exact old copy, image and time to uniquely resolve its owner.
    An independently owned card with the same title is not an edit target.
    """
    slug=row["slug"];pub=row.get("publication_id")
    claims=[]
    if card.get("slug"):claims.append(card["slug"]==slug)
    for field in ("article_url","url"):
        key=route(card.get(field))
        if key:claims.append(key==slug)
    if card.get("publication_id"):claims.append(card["publication_id"]==pub)
    if claims:
        if any(claims) and not all(claims):
            raise ValueError("Data card has conflicting permanent publication keys")
        return all(claims)
    heads=[row.get("headline")] if heads is None else heads
    teasers=[row.get("teaser")] if teasers is None else teasers
    images=archive_card_image_urls(row) if images is None else images
    if card.get("headline") not in heads or "image_url" not in card:
        return False
    target=(card.get("teaser") in teasers and card.get("image_url") in images
            and card_publication_time_matches(card,row))
    other=any(isinstance(r,dict) and r.get("slug")!=slug
              and card.get("headline")==r.get("headline")
              and card.get("teaser")==r.get("teaser")
              and card.get("image_url") in archive_card_image_urls(r)
              and card_publication_time_matches(card,r) for r in rows)
    if target and not other:return True
    if other and not target:return False
    raise ValueError("Headline-only card cannot be safely matched to a publication; permanent reference required")


def bind_card_publication(card,row):
    """Add permanent keys only to a proven, edited display card."""
    card.setdefault("slug",row["slug"])
    if row.get("publication_id"):card.setdefault("publication_id",row["publication_id"])


def patch_data_cards(doc,row,rows,new):
    count=0
    def visit(obj):
        nonlocal count
        if isinstance(obj,list):
            for x in obj: visit(x)
        elif isinstance(obj,dict):
            if card_matches_publication(obj,row,rows) and "image_url" in obj:
                if obj["image_url"]!=new:
                    obj["image_url"]=new
                    bind_card_publication(obj,row)
                    count+=1
            for x in obj.values(): visit(x)
    visit(doc)
    return count


def read_checked(root,rel,scan):
    p=safe_path(root,rel)
    raw=p.read_bytes()
    if scan["hashes"].get(rel)!=sha(raw):
        raise ValueError("Source changed after preflight: "+rel)
    return raw


def sponsor_stage_eligible(audit_path,gate,slug):
    """Narrow offline exception for the existing raw sponsored loader only."""
    if gate.get("state")!="review_required" or gate.get("article_status")!="blocked":
        return False
    try:
        with closing(sqlite3.connect(Path(audit_path).resolve().as_uri()+"?mode=ro",uri=True)) as aq:
            issues=aq.execute("SELECT severity,code FROM audit_issues WHERE run_id=? AND slug=? AND severity IN ('block','review')",(gate["run"],slug)).fetchall()
            return issues==[("block","sponsored_ad_loader_present")]
    except (OSError,sqlite3.Error,ValueError,KeyError):
        return False


def prepare_media(db,root,article,draft,original,gallery,alternate,credit):
    """Resolve local originals and retained gallery slides without a network call."""
    feature_changed=draft["image_url"]!=article["image_url"]
    if not (feature_changed or original!=gallery):
        raise ValueError("No changed media fields")
    single=source_single_photo(article) if not original and gallery else None
    prior=original or ([single] if single else [])
    if original or gallery:
        gallery=normalize_gallery(gallery,validate=True)
        if gallery and (feature_changed or not prior or gallery[0]["url"]!=prior[0]["url"]) and draft["image_url"]!=gallery[0]["url"]:
            raise ValueError("First carousel photo must match the newly selected featured image")
    assets={}
    inputs={}
    known={p["url"] for p in prior}
    def materialize(ref,allow_existing=False):
        asset=verified_asset(db,ref)
        if asset:
            data=asset["original"];digest=asset["digest"]
            mime,w,h,_=inspect_image(data)
            if (mime,w,h)!=(asset["mime"],asset["width"],asset["height"]):
                raise ValueError("Local asset metadata disagrees with actual image")
        elif allow_existing and ref in known:
            try:
                u=urlsplit(ref)
                rel=unquote(u.path).lstrip("/")
            except ValueError:
                raise ValueError("Invalid retained gallery asset") from None
            if u.scheme!="https" or u.netloc!="treasurecoast.today" or u.query or u.fragment or not rel.startswith("images/") or ".." in Path(rel).parts or chr(92) in rel:
                raise ValueError("To promote a retained gallery image, upload its original or use a verified local first-party image")
            path=safe_path(root,rel)
            if not path.is_file() or path.stat().st_size>16*1024*1024:
                raise ValueError("Promoting a retained photo requires its local original; upload it or use a complete source checkout")
            data=path.read_bytes();digest=sha(data);mime,w,h,_=inspect_image(data)
            inputs[rel]=digest
        else:
            raise ValueError("New gallery/featured image must be a verified local upload")
        ext={"image/jpeg":"jpg","image/png":"png","image/webp":"webp"}[mime]
        rel="images/newsroom-stage/"+digest+"."+ext
        assets[rel]=(data,{"path":rel,"digest":digest,"url":STAGE_ORIGIN+"/"+rel,"mime":mime,"width":w,"height":h})
        return assets[rel][1]
    featured=None
    rendered_gallery=None
    archive_gallery=None
    if original or gallery:
        archive_gallery=[]
        for i,p in enumerate(gallery):
            selected=dict(p)
            ref=p["url"]
            if ref in known and not (i==0 and feature_changed):
                # Retain already published photo URLs and untouched metadata.
                u=urlsplit(ref)
                if u.scheme!="https" or not u.hostname or u.username or u.password:
                    raise ValueError("Retained gallery contains an unsupported URL")
            else:
                if not str(p.get("alt","")).strip():
                    raise ValueError("Provide alt text for each new or newly promoted gallery photo")
                media=materialize(ref,allow_existing=(i==0))
                # Local staged URL represents the verified bytes, not the old
                # CDN metadata or provider-specific identifiers.
                selected={k:v for k,v in selected.items() if k in ("alt","caption","credit")}
                selected["url"]=media["url"]
                if i==0:
                    featured=media
            archive_gallery.append(selected)
        if archive_gallery:
            rendered_gallery=archive_gallery
            if feature_changed:
                if not featured:
                    raise ValueError("New first slide has no verified staged asset")
                alternate=archive_gallery[0].get("alt","")
                credit=archive_gallery[0].get("credit","")
        else:
            # Explicit gallery removal leaves one featured photo.
            if feature_changed:
                featured=materialize(draft["image_url"],allow_existing=True)
                if not alternate.strip():
                    raise ValueError("Provide alt text for the replacement featured photo")
                rendered_gallery=[{"url":featured["url"],"alt":alternate,"credit":credit}]
            elif original:
                first=original[0]
                rendered_gallery=[dict(first)]
            else:
                raise ValueError("No photo remains for this gallery")
    elif feature_changed:
        if not alternate.strip():
            raise ValueError("Provide accurate image alt text")
        featured=materialize(draft["image_url"])
    if feature_changed and not featured:
        raise ValueError("New featured image has no verified staged asset")
    return {"feature_changed":feature_changed,"featured":featured,"gallery":rendered_gallery,
            "archive_gallery":archive_gallery,"assets":assets,"asset_inputs":inputs,"alt":alternate,"credit":credit}


def stage_media(db,root,audit_path,slug,revision,dest,alternate="",credit=""):
    root=Path(root).resolve(); dest=Path(dest).resolve()
    if dest.exists() or dest.is_relative_to(root) or root.is_relative_to(dest):
        raise ValueError("Choose a new private stage directory outside the source checkout")
    if not isinstance(alternate,str) or not isinstance(credit,str) or len(alternate)>600 or len(credit)>500:
        raise ValueError("Provide accurate image alt text and optional credit")
    if not valid_slug(slug):
        raise ValueError("Invalid stage article route")
    article=get_article(db,slug); draft=latest(db,slug)
    if not article or not draft or draft["revision"]!=revision or draft["source_digest"]!=article["digest"] or not article["present"]:
        raise ValueError("Saved revision is stale, missing, or not the latest")
    row=json.loads(article["metadata"])
    if row.get("canonical_slug")!=slug or not row.get("publication_id") or row.get("canonical_publication_id")!=row["publication_id"] or editorially_quarantined(row) or row.get("retired_custom"):
        raise ValueError("Article has no active coherent canonical identity")
    sponsored=declared_sponsored(row)
    original,warning=source_gallery(article)
    gallery,_=draft_gallery(article,draft)
    body_changed=editorial_body_changed(article,draft)
    if warning or body_changed or any(draft[k]!=article[k] for k in ("headline","teaser")):
        raise ValueError("Stage requires an unambiguous media-only edit; keep headline, teaser, body and identity unchanged")
    if len(gallery)>1 and not original and ("data-carousel-counter" not in article["source_html"] or ".article-carousel-slide" not in article["source_html"]):
        raise ValueError("Source page lacks the publisher's gallery controls; adding a carousel requires a compatible renderer")
    if original:
        check_original_gallery(article["source_html"],original)
    elif gallery and draft["image_url"]==article["image_url"]:
        single=source_single_photo(article)
        if not single or gallery[0]["url"]!=single["url"]:
            raise ValueError("Retained lead image requires unambiguous original metadata")
    media=prepare_media(db,root,article,draft,original,gallery,alternate,credit)
    feature_changed=media["feature_changed"]
    featured=media["featured"]
    new=featured["url"] if featured else article["image_url"]
    alternate,credit=media["alt"],media["credit"]
    scan=scan_surfaces(root,slug,row["publication_id"],row["headline"])
    gate=audit_gate(audit_path,scan,slug)
    sponsored_exception=sponsored and sponsor_stage_eligible(audit_path,gate,slug)
    # Allow only an individually clean candidate or an explicitly sponsored
    # page whose sole target-level blocker is the known raw-source loader.
    if (not (gate.get("article_status")=="candidate" and gate["state"] in ("candidate","review_required") or sponsored_exception)
        or not checkout_identity(root,article,slug,scan)):
        raise ValueError("An exact fresh candidate audit (or isolated sponsored ad-loader check) is required: "+gate["message"])
    with closing(sqlite3.connect(Path(audit_path).resolve().as_uri()+"?mode=ro",uri=True)) as aq:
        if aq.execute("SELECT COUNT(*) FROM audit_issues WHERE run_id=? AND ordinal IS NULL AND severity='block'",(gate["run"],)).fetchone()[0]:
            raise ValueError("Global audit manifest/route blockers prevent staging")
    changes={}
    refs={path for paths in scan["groups"].values() for path in paths}
    refs.update(("archive.json",OVERRIDES,AUTHORITY))
    target="articles/"+slug+".html"
    def read(rel): return read_checked(root,rel,scan)
    def save(rel,old,newdata,kind,count):
        if newdata!=old:
            changes[rel]=(old,newdata,kind,count)
    old_archive=read("archive.json")
    rows=json.loads(old_archive)
    matches=[r for r in rows if r.get("slug")==slug]
    if len(matches)!=1 or matches[0]!=row:
        raise ValueError("Archive selection changed")
    # Mirror/source fields remain provenance per existing sync_archive
    # contract; displayed and RSS URLs are explicitly pinned.
    record=matches[0]
    old_ledger=read(OVERRIDES);ledger=json.loads(old_ledger)
    overrides=ledger["overrides"]
    if slug in overrides:
        raise ValueError("Existing editorial image lock requires separate authorized reconciliation")
    if feature_changed:
        record.update(image_url=new,rss_social_image_url=new,article_image_override=True,
                      image_credit=credit,rss_social_image_source="manual_article_image_override",
                      social_image_source="manual_article_image_override",social_image_is_source=False)
        overrides[slug]={"image_url":new,"reason":"newsroom_private_stage_only","stage_only":True}
        save(OVERRIDES,old_ledger,json_bytes(ledger),"Editorial override",1)
        old_authority=read(AUTHORITY);authority=json.loads(old_authority)
        auth=[r for r in authority["items"] if r.get("slug")==slug]
        if len(auth)>1:
            raise ValueError("Duplicate image authority rows")
        if auth:
            auth[0]["image_url"]=new
            save(AUTHORITY,old_authority,json_bytes(authority),"RSS/social authority",1)
    if media["archive_gallery"] is not None:
        record["carousel_images"]=media["archive_gallery"]
    save("archive.json",old_archive,json_bytes(rows),"Archive/native app",1)
    old=read(target)
    out,n=patch_article(old.decode("utf-8"),slug,new,featured["width"] if featured else None,
                       featured["height"] if featured else None,alternate,credit,
                       featured["mime"] if featured else None,gallery=media["gallery"],
                       feature_changed=feature_changed,sponsored=sponsored)
    save(target,old,out.encode("utf-8"),"Article gallery/hero + social + JSON-LD" if feature_changed else "Article gallery only",n)
    diagnostic=[]
    for rel in sorted(refs-{target,"archive.json",OVERRIDES,AUTHORITY}):
        raw=read(rel)
        if rel.endswith(".html"):
            if feature_changed:
                text=raw.decode("utf-8");out,n=patch_cards(text,slug,new)
                if n and rel.startswith("articles/") and ArticlePage(text).evidence()["body_html"]!=ArticlePage(out).evidence()["body_html"]:
                    raise ValueError("Linked image occurs inside another article's editorial body: "+rel)
                save(rel,raw,out.encode("utf-8"),"Article-linked cards",n)
        elif rel=="feed.xml" or rel.endswith("/feed.xml") or rel=="rss.xml":
            if feature_changed:
                out,n=patch_rss(raw.decode("utf-8"),slug,new)
                save(rel,raw,out.encode("utf-8"),"RSS media",n)
        elif rel=="data.json":
            if feature_changed:
                obj=json.loads(raw)
                n=patch_data_cards(obj,row,[row]+[r for r in rows if r.get("slug")!=slug],new)
                if n: save(rel,raw,json_bytes(obj),"Homepage/category data",n)
        elif rel in INDEXES:
            project_index(rel,json.loads(raw),row,{})
            diagnostic.append({"path":rel,"reason":"Verified public copy-only index; no media fields"})
        elif rel==APP:
            app=json.loads(raw)
            for obj in [app.get("hero"),*app.get("top_stories",[]),*app.get("more_news",[])]:
                if isinstance(obj,dict) and obj.get("slug")==slug and any("image" in k or "thumbnail" in k for k in obj):
                    raise ValueError("App feed embeds images; the slug-only adapter cannot verify it")
            diagnostic.append({"path":rel,"reason":"Slug-only app ranking unchanged; native photo uses archive.json"})
        elif recognized_private_reference(rel,raw):
            diagnostic.append({"path":rel,"reason":"Verified private engine evidence; preserved unchanged"})
        elif rel in PROTECTED or ("sitemap" in rel and rel.endswith(".xml")):
            # Do not rewrite identity, dates, editorial state, ranking or URL lists.
            reason="Preserved authority, rank or route-only manifest"
            if rel.endswith(".xml") and b"image:image" in raw:
                reason="Unmapped reference; image sitemap needs separate verification"
            diagnostic.append({"path":rel,"reason":reason})
        else:
            diagnostic.append({"path":rel,"reason":"Unmapped reference; not changed; requires review"})
    # Verify source remained stable (all scanned publisher-controlled inputs).
    final_scan=scan_surfaces(root,slug,row["publication_id"],row["headline"])
    if final_scan["errors"] or final_scan["truncated"] or final_scan["hashes"]!=scan["hashes"]:
        raise ValueError("Source inventory changed during stage; retry from a stable checkout")
    for rel,digest in media["asset_inputs"].items():
        if sha(safe_path(root,rel).read_bytes())!=digest:
            raise ValueError("Retained gallery asset changed during stage")
    for asset_rel,(data,metadata) in media["assets"].items():
        if (root/asset_rel).exists():
            raise ValueError("Stage asset path collides with source")
        changes[asset_rel]=(None,data,"Immutable local asset",1)
    manifest={"version":VERSION,"mode":"private_non_deployable_stage","production_enabled":False,"cutover_allowed":False,
                  "slug":slug,"publication_id":row["publication_id"],"revision":revision,"source_digest":article["digest"],
                  "audit_run":gate["run"],"global_blocking_findings":gate.get("blocks",0),
                  "stage_origin":STAGE_ORIGIN,"asset_url":new,"asset_digest":featured["digest"] if featured else None,
                  "assets":[x[1] for x in media["assets"].values()],"featured_changed":feature_changed,
                  "gallery_count":len(media["archive_gallery"] or []),"sponsored":sponsored,
                  "sponsored_raw_loader_exception":bool(sponsored_exception),
                  "files":[],
                  "files_scanned":scan["files_scanned"],"diagnostics":diagnostic,
                  "unmapped_reference_count":sum(x["reason"].startswith("Unmapped") for x in diagnostic),
                  "limitations":["Only media edits; new photos require verified local bytes. Previously published retained slides may retain their original URLs.",
                                 "New assets use reserved .invalid URLs; not approved public images",
                                 "No live deploy, remote upload, external previews, or cache changes",
                                 "Unmapped references and final presentation output require separate review"]}
    return write_private_stage(dest,changes,manifest)


def write_private_stage(dest,changes,manifest):
    dest.parent.mkdir(parents=True,exist_ok=True)
    temporary=Path(tempfile.mkdtemp(prefix=".tct-stage-",dir=dest.parent))
    try:
        files=[]
        for rel,(old,newdata,kind,count) in sorted(changes.items()):
            for prefix,data in (("before",old),("rendered",newdata)):
                if data is None: continue
                p=safe_path(temporary,prefix+"/"+rel);p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
            files.append({"path":rel,"before_sha256":sha(old) if old is not None else None,"after_sha256":sha(newdata),"kind":kind,"count":count})
        manifest=dict(manifest,files=files)
        (temporary/"manifest.json").write_bytes(json_bytes(manifest))
        verify_stage(temporary)
        if dest.exists():
            raise ValueError("Stage directory already exists")
        temporary.rename(dest)
        return manifest
    except BaseException:
        shutil.rmtree(temporary,ignore_errors=True)
        raise


def verify_stage(dest):
    dest=Path(dest).resolve()
    m=json.loads((dest/"manifest.json").read_bytes())
    if m.get("version") in (4,5):
        from bunny_delivery import verify_delivery
        return verify_delivery(dest)
    if m.get("version") not in (1,VERSION,3) or m.get("production_enabled") is not False or m.get("cutover_allowed") is not False or not valid_slug(m.get("slug","")):
        raise ValueError("Not a private staging manifest")
    if m["version"]==1 and not m.get("asset_url","").startswith(STAGE_ORIGIN+"/"):
        raise ValueError("Not a private staging manifest")
    if m["version"]==VERSION and m.get("stage_origin")!=STAGE_ORIGIN:
        raise ValueError("Not a private staging manifest")
    seen=set()
    expected={"before":set(),"rendered":set()}
    for row in m["files"]:
        rel=row["path"]
        if rel in seen or Path(rel).is_absolute() or ".." in Path(rel).parts:
            raise ValueError("Invalid stage file record")
        seen.add(rel)
        for prefix,key in (("before","before_sha256"),("rendered","after_sha256")):
            path=safe_path(dest,prefix+"/"+rel)
            actual=sha(path.read_bytes()) if path.is_file() else None
            if actual!=row[key]:
                raise ValueError("Stage checksum mismatch: "+prefix+"/"+rel)
            if row[key] is not None:
                expected[prefix].add(rel)
    for prefix,paths in expected.items():
        actual={p.relative_to(dest/prefix).as_posix() for p in (dest/prefix).rglob("*") if p.is_file()}
        if actual!=paths:
            raise ValueError("Stage manifest file inventory mismatch")
    if m["version"]==3:
        from stage_copy import verify_copy_package
        verify_copy_package(dest,m,seen)
        return m
    required={"archive.json","articles/"+m["slug"]+".html"}
    if m["version"]==1:
        assets=[{"path":m["asset_url"].removeprefix(STAGE_ORIGIN+"/"),"digest":m["asset_digest"],"url":m["asset_url"]}]
        required.add(OVERRIDES)
    else:
        assets=m["assets"]
        if m["featured_changed"]:
            if not any(a["url"]==m["asset_url"] and a["digest"]==m["asset_digest"] for a in assets):
                raise ValueError("Featured stage asset is missing")
            required.add(OVERRIDES)
    for a in assets:
        rel=a["path"]
        if a["url"]!=STAGE_ORIGIN+"/"+rel or not re.fullmatch(r"images/newsroom-stage/[a-f0-9]{64}\.(?:jpg|png|webp)",rel):
            raise ValueError("Invalid staged asset URL")
        if not Path(rel).stem==a["digest"] or sha(safe_path(dest,"rendered/"+rel).read_bytes())!=a["digest"]:
            raise ValueError("Stage asset identity missing")
        required.add(rel)
    if not required.issubset(seen):
        raise ValueError("Stage mandatory outputs missing")
    if m["version"]==VERSION:
        article=safe_path(dest,"rendered/articles/"+m["slug"]+".html").read_text(encoding="utf-8")
        evidence=ArticlePage(article).evidence()
        rows=json.loads(safe_path(dest,"rendered/archive.json").read_bytes())
        matches=[r for r in rows if r.get("slug")==m["slug"]]
        if len(matches)!=1 or matches[0].get("publication_id")!=m["publication_id"]:
            raise ValueError("Stage publication identity disagrees with archive")
        record=matches[0]
        photos=record.get("carousel_images") or []
        if (len(photos)!=m["gallery_count"] or record["image_url"]!=m["asset_url"]
            or evidence["canonical_links"]!=[SITE+"/articles/"+m["slug"]+".html"]
            or declared_sponsored(record)!=m["sponsored"]):
            raise ValueError("Stage archive media or publication identity mismatch")
        if photos:
            if ([p["url"] for p in photos]!=[p.get("src") for p in evidence["hero_images"]]
                or [p.get("alt","") for p in photos]!=[p.get("alt","") for p in evidence["hero_images"]]
                or evidence["hero_carousel"]!=(len(photos)>1)):
                raise ValueError("Stage gallery disagrees with archive")
        if m["featured_changed"]:
            if evidence["meta"].get("og:image")!=[m["asset_url"]] or evidence["meta"].get("twitter:image")!=[m["asset_url"]]:
                raise ValueError("Stage featured social metadata disagrees with archive")
        referenced={record["image_url"],*(p["url"] for p in photos)}
        staged={a["url"] for a in assets}
        if staged!={url for url in referenced if url.startswith(STAGE_ORIGIN+"/")}:
            raise ValueError("Stage assets disagree with referenced gallery")
        if m["sponsored"] and (not sponsored_render_check(article,m["slug"])["passed"] or SPONSORED_STYLE not in article):
            raise ValueError("Staged sponsored page fails ad-free verification")
    return m


def rollback_stage(dest):
    """Reconstruct pre-stage bytes in a new private output, never source."""
    dest=Path(dest).resolve(); m=verify_stage(dest)
    target=dest/"rollback"
    if target.exists():
        raise ValueError("Rollback output already exists")
    tmp=Path(tempfile.mkdtemp(prefix=".rollback-",dir=dest))
    try:
        for r in m["files"]:
            rel=r["path"]
            if r["before_sha256"] is not None:
                path=safe_path(tmp,rel);path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(safe_path(dest,"before/"+rel).read_bytes())
                if sha(path.read_bytes())!=r["before_sha256"]:
                    raise ValueError("Rollback verification failed")
        tmp.rename(target)
        return {"restored_files":sum(r["before_sha256"] is not None for r in m["files"]),
                "new_asset_omitted":True,"source_not_touched":True}
    except BaseException:
        shutil.rmtree(tmp,ignore_errors=True)
        raise


def stage_revision(db,root,audit_path,slug,revision,dest,alternate="",credit=""):
    """Route a saved revision; mixed edit types remain explicitly gated."""
    article=get_article(db,slug);draft=latest(db,slug)
    if not article or not draft:
        raise ValueError("Saved revision is missing")
    copy_changed=(any(draft[k]!=article[k] for k in ("headline","teaser"))
                  or editorial_body_changed(article,draft))
    if copy_changed:
        from stage_copy import stage_copy
        return stage_copy(db,root,audit_path,slug,revision,dest)
    return stage_media(db,root,audit_path,slug,revision,dest,alternate,credit)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="command",required=True)
    s=sub.add_parser("stage")
    s.add_argument("--root",type=Path,required=True)
    s.add_argument("--editor-db",type=Path,default=DEFAULT_DB)
    s.add_argument("--audit-db",type=Path,default=DEFAULT_DB.with_name("content-contract.sqlite3"))
    s.add_argument("--slug",required=True);s.add_argument("--revision",type=int,required=True)
    s.add_argument("--output",type=Path,required=True);s.add_argument("--alt",default="");s.add_argument("--credit",default="")
    for command in ("verify","rollback"):
        sub.add_parser(command).add_argument("output",type=Path)
    a=p.parse_args()
    if a.command=="stage":
        dbpath=a.editor_db.expanduser().resolve()
        with closing(sqlite3.connect(dbpath.as_uri()+"?mode=ro",uri=True)) as db:
            db.row_factory=sqlite3.Row
            result=stage_revision(db,a.root,a.audit_db.expanduser().resolve(),a.slug,a.revision,a.output,a.alt,a.credit)
    elif a.command=="verify": result=verify_stage(a.output)
    else: result=rollback_stage(a.output)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()


