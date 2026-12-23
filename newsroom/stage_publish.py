"""Offline, non-deployable first publishing adapter for a saved single-image edit.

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
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET

from content_contract import ArticlePage, SITE, sha, local_slug, editorially_quarantined, declared_sponsored
from newsroom import (get_article, latest, source_gallery, draft_gallery, sanitize,
                      plain_html, DEFAULT_DB)
from publish_plan import scan_surfaces, audit_gate, checkout_identity, safe_path
from media_store import verified_asset, inspect_image

STAGE_ORIGIN = "https://newsroom-staging.invalid"
OVERRIDES = "data/article-image-overrides.json"
AUTHORITY = "data/rss-social-image-authority.json"
APP = "data/top-news-app-feed.json"
VERSION = 1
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


def patch_article(markup,slug,new,width,height,alternate,credit,mime="image/png"):
    before=ArticlePage(markup).evidence()
    if before["canonical_links"]!=[SITE+"/articles/"+slug+".html"] or before["body_count"]!=1 or len(before["hero_images"])!=1:
        raise ValueError("Stage supports an exact canonical article with one hero image")
    if "data-tct-carousel" in markup:
        raise ValueError("Carousel publishing is not implemented by this first adapter")
    figure_spans=[m for m in FIGURE.finditer(markup) if "article-hero-image" in (attr(opener(m.group()),"class") or "").split()]
    if len(figure_spans)!=1:
        raise ValueError("Missing or ambiguous hero figure")
    f=figure_spans[0]
    frag=f.group()
    if len(IMG.findall(frag))!=1 or re.search(r"<picture\b",frag,re.I):
        raise ValueError("Unsupported article hero structure")
    frag=IMG.sub(lambda m:patch_img(m.group(),new,alternate),frag,count=1)
    # Captions on the former image must not misattribute the replacement.
    # Refuse arbitrary caption markup; only the publisher's known credit is replaced.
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
    out=META.sub(meta,out)
    if meta_counts.get("og:image")!=1 or meta_counts.get("twitter:image")!=1 or any(n!=1 for n in meta_counts.values()):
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
    out=LD.sub(ld,out)
    if schemas!=1:
        raise ValueError("Expected one supported article structured-data object")
    # Related story cards pointing back to the article may also be present.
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
    schema_image=after["article_schemas"][0].get("image") if len(after["article_schemas"])==1 else None
    if ([x.get("src") for x in after["hero_images"]]!=[new] or after["meta"].get("og:image")!=[new]
        or after["meta"].get("twitter:image")!=[new] or schema_image not in (new,[new])):
        raise ValueError("Article image verification failed")
    for key,expected in (("og:image:width",str(width)),("og:image:height",str(height))):
        if key in after["meta"] and after["meta"][key]!=[expected]:
            raise ValueError("Article social image dimensions disagree")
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


def patch_data_cards(doc,row,rows,new):
    # Some production cards have no permalink: require unique exact headline,
    # matching teaser, publication timestamp and original image, not headline alone.
    slug=row["slug"]
    unique=sum(r.get("headline")==row.get("headline") for r in rows if isinstance(r,dict))==1
    count=0
    def visit(obj):
        nonlocal count
        if isinstance(obj,list):
            for x in obj: visit(x)
        elif isinstance(obj,dict):
            identity=obj.get("slug")==slug or route(obj.get("article_url") or obj.get("url"))==slug
            title=obj.get("headline")==row.get("headline") and "image_url" in obj
            if identity or title:
                if not identity and not (unique and obj.get("teaser")==row.get("teaser") and obj.get("published")==row.get("first_published") and obj.get("image_url")==row.get("image_url")):
                    raise ValueError("Headline-only card cannot be safely matched to a publication")
                if "image_url" in obj:
                    obj["image_url"]=new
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


def stage_media(db,root,audit_path,slug,revision,dest,alternate,credit):
    root=Path(root).resolve(); dest=Path(dest).resolve()
    if dest.exists() or dest.is_relative_to(root) or root.is_relative_to(dest):
        raise ValueError("Choose a new private stage directory outside the source checkout")
    if not alternate.strip() or len(alternate)>600 or len(credit)>500:
        raise ValueError("Provide accurate image alt text and optional credit")
    article=get_article(db,slug); draft=latest(db,slug)
    if not article or not draft or draft["revision"]!=revision or draft["source_digest"]!=article["digest"] or not article["present"]:
        raise ValueError("Saved revision is stale, missing, or not the latest")
    row=json.loads(article["metadata"])
    if row.get("canonical_slug")!=slug or not row.get("publication_id") or row.get("canonical_publication_id")!=row["publication_id"] or editorially_quarantined(row) or row.get("retired_custom"):
        raise ValueError("Article has no active coherent canonical identity")
    if declared_sponsored(row):
        raise ValueError("Sponsored output requires a separate final ad-exclusion and carousel staging gate")
    original,warning=source_gallery(article)
    gallery,_=draft_gallery(article,draft)
    source_rich=sanitize(article["source_html"],extract=True) or plain_html(article["body"])
    body_changed=(sanitize(draft["body_html"])!=source_rich if draft["body_html"] is not None else draft["body"]!=article["body"])
    if original or gallery or warning or body_changed or any(draft[k]!=article[k] for k in ("headline","teaser")) or draft["image_url"]==article["image_url"]:
        raise ValueError("This first stage requires a single featured-image edit only; keep body, headline, teaser and gallery unchanged")
    asset=verified_asset(db,draft["image_url"])
    if not asset:
        raise ValueError("Select a verified local uploaded image for the offline staging proof")
    mime,width,height,_=inspect_image(asset["original"])
    if mime!=asset["mime"] or width!=asset["width"] or height!=asset["height"]:
        raise ValueError("Local asset metadata disagrees with actual image")
    ext={"image/jpeg":"jpg","image/png":"png","image/webp":"webp"}[mime]
    asset_rel="images/newsroom-stage/"+asset["digest"]+"."+ext
    new=STAGE_ORIGIN+"/"+asset_rel
    scan=scan_surfaces(root,slug,row["publication_id"],row["headline"])
    gate=audit_gate(audit_path,scan,slug)
    # An individually verified candidate may be tested in a disposable stage
    # despite unrelated row-level blockers. Global manifest integrity failures
    # or stale audits still forbid staging. Production approvals remain false.
    if gate.get("article_status")!="candidate" or gate["state"] not in ("candidate","review_required") or not checkout_identity(root,article,slug,scan):
        raise ValueError("An exact fresh candidate audit and source revision are required: "+gate["message"])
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
    record.update(image_url=new,rss_social_image_url=new,article_image_override=True,
                  image_credit=credit,rss_social_image_source="manual_article_image_override",
                  social_image_source="manual_article_image_override",social_image_is_source=False)
    save("archive.json",old_archive,json_bytes(rows),"Archive/native app",1)
    old_ledger=read(OVERRIDES);ledger=json.loads(old_ledger)
    overrides=ledger["overrides"]
    if slug in overrides:
        raise ValueError("Existing editorial image lock requires separate authorized reconciliation")
    overrides[slug]={"image_url":new,"reason":"newsroom_private_stage_only","stage_only":True}
    save(OVERRIDES,old_ledger,json_bytes(ledger),"Editorial override",1)
    old_authority=read(AUTHORITY);authority=json.loads(old_authority)
    auth=[r for r in authority["items"] if r.get("slug")==slug]
    if len(auth)>1:
        raise ValueError("Duplicate image authority rows")
    if auth:
        auth[0]["image_url"]=new
        save(AUTHORITY,old_authority,json_bytes(authority),"RSS/social authority",1)
    old=read(target);out,n=patch_article(old.decode("utf-8"),slug,new,width,height,alternate,credit,mime)
    save(target,old,out.encode("utf-8"),"Article hero + social + JSON-LD",n)
    diagnostic=[]
    for rel in sorted(refs-{target,"archive.json",OVERRIDES,AUTHORITY}):
        raw=read(rel)
        if rel.endswith(".html"):
            out,n=patch_cards(raw.decode("utf-8"),slug,new)
            save(rel,raw,out.encode("utf-8"),"Article-linked cards",n)
        elif rel=="feed.xml" or rel.endswith("/feed.xml") or rel=="rss.xml":
            out,n=patch_rss(raw.decode("utf-8"),slug,new)
            save(rel,raw,out.encode("utf-8"),"RSS media",n)
        elif rel=="data.json":
            obj=json.loads(raw)
            n=patch_data_cards(obj,row,[row]+[r for r in rows if r.get("slug")!=slug],new)
            if n: save(rel,raw,json_bytes(obj),"Homepage/category data",n)
        elif rel==APP:
            app=json.loads(raw)
            for obj in [app.get("hero"),*app.get("top_stories",[]),*app.get("more_news",[])]:
                if isinstance(obj,dict) and obj.get("slug")==slug and any("image" in k or "thumbnail" in k for k in obj):
                    raise ValueError("App feed embeds images; the slug-only adapter cannot verify it")
            diagnostic.append({"path":rel,"reason":"Slug-only app ranking unchanged; native photo uses archive.json"})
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
    if (root/asset_rel).exists():
        raise ValueError("Stage asset path collides with source")
    changes[asset_rel]=(None,asset["original"],"Immutable local asset",1)
    dest.parent.mkdir(parents=True,exist_ok=True)
    temporary=Path(tempfile.mkdtemp(prefix=".tct-stage-",dir=dest.parent))
    try:
        files=[]
        for rel,(old,newdata,kind,count) in sorted(changes.items()):
            for prefix,data in (("before",old),("rendered",newdata)):
                if data is None: continue
                p=safe_path(temporary,prefix+"/"+rel);p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
            files.append({"path":rel,"before_sha256":sha(old) if old is not None else None,"after_sha256":sha(newdata),"kind":kind,"count":count})
        manifest={"version":VERSION,"mode":"private_non_deployable_stage","production_enabled":False,"cutover_allowed":False,
                  "slug":slug,"publication_id":row["publication_id"],"revision":revision,"source_digest":article["digest"],
                  "audit_run":gate["run"],"global_blocking_findings":gate.get("blocks",0),
                  "asset_url":new,"asset_digest":asset["digest"],"files":files,
                  "files_scanned":scan["files_scanned"],"diagnostics":diagnostic,
                  "unmapped_reference_count":sum(x["reason"].startswith("Unmapped") for x in diagnostic),
                  "limitations":["Only single featured-image edits using verified local uploads",
                                 "Reserved .invalid asset URL; not an approved public image",
                                 "No live deploy, remote upload, external previews, or cache changes",
                                 "Unmapped references and final presentation output require separate review"]}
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
    if m.get("version")!=VERSION or m.get("production_enabled") is not False or m.get("cutover_allowed") is not False or not m.get("asset_url","").startswith(STAGE_ORIGIN+"/"):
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
    asset_rel=m["asset_url"].removeprefix(STAGE_ORIGIN+"/")
    required={"archive.json",OVERRIDES,"articles/"+m["slug"]+".html",asset_rel}
    if not required.issubset(seen) or sha(safe_path(dest,"rendered/"+asset_rel).read_bytes())!=m["asset_digest"]:
        raise ValueError("Stage mandatory outputs or asset identity missing")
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


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="command",required=True)
    s=sub.add_parser("stage")
    s.add_argument("--root",type=Path,required=True)
    s.add_argument("--editor-db",type=Path,default=DEFAULT_DB)
    s.add_argument("--audit-db",type=Path,default=DEFAULT_DB.with_name("content-contract.sqlite3"))
    s.add_argument("--slug",required=True);s.add_argument("--revision",type=int,required=True)
    s.add_argument("--output",type=Path,required=True);s.add_argument("--alt",required=True);s.add_argument("--credit",default="")
    for command in ("verify","rollback"):
        sub.add_parser(command).add_argument("output",type=Path)
    a=p.parse_args()
    if a.command=="stage":
        dbpath=a.editor_db.expanduser().resolve()
        with closing(sqlite3.connect(dbpath.as_uri()+"?mode=ro",uri=True)) as db:
            db.row_factory=sqlite3.Row
            result=stage_media(db,a.root,a.audit_db.expanduser().resolve(),a.slug,a.revision,a.output,a.alt,a.credit)
    elif a.command=="verify": result=verify_stage(a.output)
    else: result=rollback_stage(a.output)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
