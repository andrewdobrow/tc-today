"""Offline exact-revision copy staging. Never writes the checkout or runs the engine."""
from __future__ import annotations
from contextlib import closing
import copy
import html
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET

from content_contract import (ArticlePage,SITE,sha,valid_slug,declared_sponsored,
                              editorially_quarantined,datetime_value,sponsored_render_check)
from newsroom import (get_article,latest,source_gallery,draft_gallery,sanitize,
                      plain_html,text_from_html,safe_link,RichParser,
                      editorial_draft_html,editorial_body_changed)
from inline_presentation import editorial_html, inline_blocks, restore_inline
from publish_plan import scan_surfaces,audit_gate,checkout_identity,safe_path
from public_reference_projection import INDEXES, project_index
from private_reference_policy import recognized_private_reference
from stage_publish import (META,LD,ITEM,ANCHOR,APP,PROTECTED,OVERRIDES,AUTHORITY,esc,attr,
                           opener,set_attr,route,json_bytes,read_checked,sponsor_stage_eligible,
                           sponsored_stage_transform,write_private_stage)

CONTENT_LEDGER="data/article-content-overrides.json"
COPY_VERSION=3
TEXT_TAG=re.compile(r'(?<=>)([^<>]+)(?=<)',re.S)
TAG=re.compile(r'<[a-zA-Z][^<>]*>',re.S)
HEADLINE=re.compile(r'<h1\b[^>]*>[^<>]*</h1\s*>',re.I|re.S)
SUMMARY=re.compile(r'<p\b[^>]*>[^<>]*</p\s*>',re.I|re.S)

def normalized(s):
    return re.sub(r'\s+([.,;:!?])',r'\1'," ".join(str(s).split()))

def with_text(fragment,new):
    start=fragment.index(">")+1;end=fragment.rindex("<")
    return fragment[:start]+esc(new)+fragment[end:]

def equal(value,old):
    return isinstance(value,str) and value.strip()==old.strip()

class BodyPolicy(HTMLParser):
    """Fail closed rather than discard unsupported source markup or link policy."""
    allowed=RichParser.allowed
    void=RichParser.void
    def __init__(self,markup):
        super().__init__(convert_charrefs=True)
        self.stack=[];self.links={}
        self.feed(markup);self.close()
        if self.stack:
            raise ValueError("Unbalanced original article formatting")
    def handle_starttag(self,tag,attrs):
        if tag not in self.allowed or len(dict(attrs))!=len(attrs):
            raise ValueError("Unsupported original editorial markup: "+tag)
        p=dict(attrs)
        if tag=="a":
            href=safe_link(p.get("href") or "")
            if (not href or set(p)-{"href","target","rel"} or p.get("target") not in (None,"_blank","_self")
                or any(x not in {"noopener","noreferrer","external","sponsored","nofollow","ugc"} for x in (p.get("rel") or "").split())):
                raise ValueError("Unsupported or unsafe original link attributes")
            policy={k:v for k,v in p.items() if k!="href"}
            if href in self.links and self.links[href]!=policy:
                raise ValueError("Conflicting source link policies require review")
            self.links[href]=policy
        elif p and not (tag in ("p","h2","h3") and set(p)=={"class"} and p["class"] in ("article-section","article-subhead")):
            raise ValueError("Unsupported original editorial attributes: "+tag)
        if tag not in self.void:
            self.stack.append(tag)
    def handle_startendtag(self,tag,attrs):
        self.handle_starttag(tag,attrs)
        if tag not in self.void:self.handle_endtag(tag)
    def handle_endtag(self,tag):
        if tag in self.void:return
        if not self.stack or self.stack.pop()!=tag:
            raise ValueError("Unbalanced original article formatting")
    def handle_comment(self,data):
        raise ValueError("Original body includes an embedded editorial marker; reconcile before editing")
    def handle_decl(self,data):
        raise ValueError("Unexpected declaration in original body")

def render_body(source,draft,sponsored):
    prior=BodyPolicy(editorial_html(source))
    # Drafts are sanitized on save; verify the supported structure again.
    BodyPolicy(draft)
    if sanitize(draft)!=draft or not text_from_html(draft).strip():
        raise ValueError("Unsafe or empty saved formatted body")
    def tags(m):
        tag=m.group()
        name=re.match(r'<([a-zA-Z0-9]+)',tag).group(1).lower()
        if name in ("h2","h3"):
            return '<'+name+' class="article-'+("section" if name=="h2" else "subhead")+'">'
        if name!="a":return tag
        href=attr(tag,"href")
        if not href:raise ValueError("Article link has no safe destination")
        policy=dict(prior.links.get(href,{}))
        u=urlsplit(href)
        if u.scheme in ("http","https") and u.hostname not in ("treasurecoast.today","www.treasurecoast.today"):
            policy.setdefault("target","_blank")
            rel=(policy.get("rel") or "").split()
            for token in ("noopener","noreferrer")+(("sponsored","nofollow","external") if sponsored else ()):
                if token not in rel:rel.append(token)
            policy["rel"]=" ".join(rel)
        elif policy.get("target")=="_blank":
            rel=(policy.get("rel") or "").split()
            for token in ("noopener","noreferrer"):
                if token not in rel:rel.append(token)
            policy["rel"]=" ".join(rel)
        return '<a href="'+esc(href)+'"'+''.join(' '+k+'="'+esc(v)+'"' for k,v in policy.items())+'>'
    rendered=TAG.sub(tags,draft)
    if sanitize(rendered)!=draft:
        raise ValueError("Formatted rendering diverged from saved editorial copy")
    return restore_inline(source,rendered)

def patch_article_copy(markup,row,new,body_html=None,*,replay_aliases=None):
    slug=row["slug"];old_head=row["headline"];old_teaser=row["teaser"]
    aliases=replay_aliases or {}
    headlines=aliases.get("headline",[old_head])
    teasers=aliases.get("teaser",[old_teaser])
    change_h=new["headline"]!=old_head or "headline" in aliases
    change_t=new["teaser"]!=old_teaser or "teaser" in aliases
    parser=ArticlePage(markup);before=parser.evidence()
    if before["body_count"]!=1 or before["unclosed_body"] or before["canonical_links"]!=[SITE+"/articles/"+slug+".html"] or before["headline"] not in headlines:
        raise ValueError("Canonical article body or headline differs from the imported record")
    oldbody=before["body_html"]
    if body_html is not None:
        start=parser.body_start
        markup=markup[:start]+body_html+markup[start+len(oldbody):]
    # Explicit independent SEO title/description remains authoritative; only a
    # shared old headline/teaser may be updated automatically.
    expected_title=row.get("seo_title") or old_head
    expected_desc=row.get("meta_description") or old_teaser
    title=new["headline"] if change_h and expected_title in headlines else expected_title
    desc=new["teaser"] if change_t and expected_desc in teasers else expected_desc
    if change_h:
        count=0
        def h1(m):
            nonlocal count
            if "article-headline" not in (attr(opener(m.group()),"class") or "").split():return m.group()
            if html.unescape(m.group()[m.group().index(">")+1:m.group().rindex("<")]).strip() not in headlines:raise ValueError("Visible headline is ambiguous")
            count+=1;return with_text(m.group(),new["headline"])
        markup=HEADLINE.sub(h1,markup)
        if count!=1:raise ValueError("Missing or ambiguous visible headline")
        def title_tag(m):
            current=html.unescape(m.group(1))
            if current in [expected_title,*headlines]:return '<title>'+esc(title)+'</title>'
            if current in [v+" | Treasure Coast Today" for v in [expected_title,*headlines]]:return '<title>'+esc(title)+' | Treasure Coast Today</title>'
            raise ValueError("SEO title has an unexpected source value")
        markup,n=re.subn(r'<title>(.*?)</title>',title_tag,markup,flags=re.I|re.S)
        if n!=1:raise ValueError("Missing or ambiguous SEO title")
        def breadcrumb(m):
            if html.unescape(m.group(2)).strip() not in headlines:raise ValueError("Breadcrumb headline is ambiguous")
            return m.group(1)+esc(new["headline"])+m.group(3)
        markup=re.sub(r'(<span\b[^>]*class="[^"]*\btct-breadcrumb-current\b[^"]*"[^>]*>)([^<>]*)(</span>)',breadcrumb,markup)
        def share(m):
            if json.loads(m.group(2)) not in headlines:raise ValueError("Share text differs from headline")
            return m.group(1)+json.dumps(new["headline"],ensure_ascii=False).replace("<","\\u003c")+m.group(3)
        markup=re.sub(r'(const data = \{ title: document\.title, text: )("(?:\\.|[^"\\])*")(, url: window\.location\.href \};)',share,markup)
    seen={}
    def meta(m):
        tag=m.group();key=(attr(tag,"property") or attr(tag,"name") or "").lower()
        if key in ("og:title","twitter:title") and change_h:
            previous=attr(tag,"content")
            if previous not in [*headlines,expected_title]:raise ValueError("Social title has unexpected source value")
            value=new["headline"] if previous in headlines else title
        elif key in ("description","og:description","twitter:description") and change_t:
            previous=attr(tag,"content")
            # Some generated article descriptions are a lead excerpt rather
            # than the archive/RSS teaser. A deliberate teaser edit replaces
            # those generated descriptions; a separately authored SEO value
            # remains protected (and any third value needs reconciliation).
            if row.get("meta_description") and previous not in [*teasers,expected_desc]:
                raise ValueError("Explicit SEO description conflicts with source metadata")
            value=desc if row.get("meta_description") and previous==expected_desc else new["teaser"]
        else:return tag
        seen[key]=seen.get(key,0)+1
        return set_attr(tag,"content",value)
    markup=META.sub(meta,markup)
    if any(v!=1 for v in seen.values()) or (change_h and seen.get("og:title")!=1) or (change_t and not {"description","og:description"}<=set(seen)):
        raise ValueError("Missing or duplicated required social metadata")
    count=0
    def schema(m):
        nonlocal count
        if (attr(m.group(1),"type") or "").lower()!="application/ld+json":return m.group()
        obj=json.loads(m.group(2))
        if not isinstance(obj,dict):return m.group()
        typ=obj.get("@type");changed=False
        if typ in ("NewsArticle","Article","BlogPosting"):
            count+=1
            if obj.get("headline") not in headlines or ("url" in obj and route(obj["url"])!=slug):raise ValueError("Article structured-data source mismatch")
            if change_h:obj["headline"]=new["headline"];changed=True
            if change_t:
                previous=obj.get("description")
                if row.get("meta_description") and previous not in [*teasers,expected_desc]:
                    raise ValueError("Explicit SEO description conflicts with structured data")
                obj["description"]=desc if row.get("meta_description") and previous==expected_desc else new["teaser"];changed=True
        if change_h and typ=="BreadcrumbList":
            for item in obj.get("itemListElement",[]):
                if route(item.get("item"))==slug:
                    if item.get("name") not in headlines:raise ValueError("Structured-data breadcrumb differs from source")
                    item["name"]=new["headline"];changed=True
        return m.group(1)+json.dumps(obj,ensure_ascii=False,separators=(",",":")).replace("<","\\u003c")+m.group(3) if changed else m.group()
    markup=LD.sub(schema,markup)
    if count!=1:raise ValueError("Missing or ambiguous article structured data")
    after=ArticlePage(markup).evidence()
    for field in ("canonical_links","byline","hero_images","hero_carousel","captions","sponsored_markup","ad_loaders"):
        if before[field]!=after[field]:raise ValueError("Copy revision altered media, identity or ad policy: "+field)
    before_schema=copy.deepcopy(before["article_schemas"]);after_schema=copy.deepcopy(after["article_schemas"])
    for obj in before_schema+after_schema:
        obj.pop("headline",None);obj.pop("description",None)
    if before_schema!=after_schema or after["headline"]!=new["headline"] or after["body_html"]!=(body_html if body_html is not None else oldbody):
        raise ValueError("Copy revision failed body, headline or structured-data identity verification")
    return markup

def patch_copy_cards(markup,slug,row,new,old_body,new_body,body_changed,*,replay_aliases=None,body_aliases=None):
    """Modify exact route-linked display text, never contextual editorial links."""
    aliases=replay_aliases or {}
    heads=aliases.get("headline",[row["headline"]])
    teasers=aliases.get("teaser",[row["teaser"]])
    old_bodies=body_aliases or [old_body]
    change_h=new["headline"]!=row["headline"] or "headline" in aliases
    change_t=new["teaser"]!=row["teaser"] or "teaser" in aliases
    p=ArticlePage(markup)
    spans=[]
    if p.bodies and len(p.bodies)==1:
        spans=[(p.body_start,p.body_start+len(p.bodies[0]))]
    count=0;unresolved=0
    def replace(m):
        nonlocal count,unresolved
        frag=m.group()
        if route(attr(opener(frag),"href"))!=slug:return frag
        if any(a<=m.start()<b for a,b in spans):return frag
        revised=frag
        def summary(x):
            nonlocal unresolved
            tag=opener(x.group())
            classes=(attr(tag,"class") or "").split()
            if not any(c in ("hero-summary","hero-v3-summary","card-teaser","grid-card-teaser","article-card-teaser","card-summary","teaser") for c in classes):return x.group()
            value=html.unescape(x.group()[len(tag):x.group().rindex("<")])
            if any(equal(value,t) for t in teasers):return with_text(x.group(),new["teaser"]) if change_t else x.group()
            if body_changed:
                if any(normalized(value)==normalized(b) for b in old_bodies):return with_text(x.group(),new_body[:380]+("..." if len(new_body)>380 else "") if len(new_body)>380 else new_body)
                if value.endswith("...") and any(normalized(b).startswith(normalized(value[:-3])) for b in old_bodies):
                    return with_text(x.group(),new_body[:380]+("..." if len(new_body)>380 else ""))
                unresolved+=1
            elif change_t and not (value.endswith("...") and any(normalized(b).startswith(normalized(value[:-3])) for b in old_bodies)) and not any(normalized(value)==normalized(b) for b in old_bodies):
                unresolved+=1
            return x.group()
        revised=SUMMARY.sub(summary,revised)
        if change_h:
            def display_head(m2):
                nonlocal unresolved
                tag=opener(m2.group())
                classes=(attr(tag,"class") or "").split()
                parent=(attr(opener(frag),"class") or "").split()
                if not (any(c in ("hero-v3-headline","grid-card-headline","tct-read-next-headline","article-card-headline","card-headline","also-headline","la-card-headline") for c in classes)
                        or (m2.group().lower().startswith("<h3") and "latest-item" in parent)):
                    return m2.group()
                inner=m2.group()[len(tag):m2.group().rindex("<")]
                if "<" in inner or (replay_aliases is not None and html.unescape(inner).strip() not in heads):
                    unresolved+=1;return m2.group()
                return with_text(m2.group(),new["headline"])
            revised=re.sub(r'<(h[1-4]|strong|span)\b[^>]*>.*?</\1\s*>',display_head,revised,flags=re.I|re.S)
        def text(m2):
            raw=m2.group();value=html.unescape(raw).strip()
            for key,values,changed in (("headline",heads,change_h),("teaser",teasers,change_t)):
                if changed and value in values:
                    return raw[:len(raw)-len(raw.lstrip())]+esc(new[key])+raw[len(raw.rstrip()):]
            return raw
        revised=TEXT_TAG.sub(text,revised)
        def tag(m2):
            t=m2.group()
            for k in ("aria-label","title","alt"):
                v=attr(t,k)
                if v in heads and change_h:t=set_attr(t,k,new["headline"])
                elif v in ["Read: "+h for h in heads] and change_h:t=set_attr(t,k,"Read: "+new["headline"])
            return t
        revised=TAG.sub(tag,revised)
        if revised!=frag:count+=1
        return revised
    out=ANCHOR.sub(replace,markup)
    if spans and ArticlePage(out).evidence()["body_html"]!=p.bodies[0]:
        raise ValueError("Linked card rewrite touched another article's editorial body")
    return out,count,unresolved

def patch_rss_copy(markup,row,new):
    ET.fromstring(markup);count=0
    def replace(m):
        nonlocal count
        item=m.group();x=ET.fromstring('<r xmlns:media="http://search.yahoo.com/mrss/" xmlns:atom="http://www.w3.org/2005/Atom" xmlns:content="http://purl.org/rss/1.0/modules/content/">'+item+'</r>')[0]
        if route(x.findtext("link"))!=row["slug"]:return item
        for name,key in (("title","headline"),("description","teaser")):
            if new[key]==row[key]:continue
            if x.findtext(name)!=row[key]:raise ValueError("RSS "+name+" differs from archive")
            item,n=re.subn(r"(<"+name+r">).*?(</"+name+r">)",lambda m:m.group(1)+esc(new[key])+m.group(2),item,count=1,flags=re.S)
            if n!=1:raise ValueError("RSS copy element missing")
            count+=1
        if x.find("{http://purl.org/rss/1.0/modules/content/}encoded") is not None:
            raise ValueError("Full-content RSS requires a separate adapter")
        return item
    out=ITEM.sub(replace,markup);ET.fromstring(out)
    return out,count

def patch_data_copy(doc,row,rows,new,old_body,new_body,body_changed):
    count=0
    unique=sum(x.get("headline")==row["headline"] for x in rows)==1
    def visit(obj):
        nonlocal count
        if isinstance(obj,list):
            for x in obj:visit(x)
        elif isinstance(obj,dict):
            identity=obj.get("slug")==row["slug"] or route(obj.get("article_url") or obj.get("url"))==row["slug"]
            title=obj.get("headline")==row["headline"] and "image_url" in obj
            if identity or title:
                if not identity and not (unique and obj.get("teaser")==row["teaser"] and obj.get("image_url")==row["image_url"] and
                    (obj.get("published")==row.get("first_published") or (datetime_value(obj.get("published")) and datetime_value(obj.get("published"))==datetime_value(row.get("first_published"))))):
                    raise ValueError("Headline-only card cannot be safely matched to a publication")
                old=copy.deepcopy(obj)
                for k in ("headline","teaser"):
                    if k in obj:
                        if obj[k]!=row[k]:raise ValueError("Route-linked data copy differs from archive: "+k)
                        obj[k]=new[k]
                if body_changed and "body" in obj:
                    if normalized(obj["body"])!=normalized(old_body):raise ValueError("Mirrored data body differs from source article")
                    obj["body"]=new_body
                if old!=obj:count+=1
            for x in obj.values():visit(x)
    visit(doc);return count

def stage_copy(db,root,audit_path,slug,revision,dest):
    root=Path(root).resolve();dest=Path(dest).resolve()
    if dest.exists() or dest.is_relative_to(root) or root.is_relative_to(dest):raise ValueError("Choose a new private stage directory outside the source checkout")
    if not valid_slug(slug):raise ValueError("Invalid stage article route")
    article=get_article(db,slug);draft=latest(db,slug)
    if not article or not draft or draft["revision"]!=revision or draft["source_digest"]!=article["digest"] or not article["present"]:raise ValueError("Saved revision is stale or missing")
    row=json.loads(article["metadata"])
    if row.get("canonical_slug")!=slug or not row.get("publication_id") or row.get("canonical_publication_id")!=row["publication_id"] or editorially_quarantined(row) or row.get("retired_custom"):raise ValueError("Article has no active coherent canonical identity")
    orig,warning=source_gallery(article);gallery,_=draft_gallery(article,draft)
    if warning or orig!=gallery or draft["image_url"]!=article["image_url"]:raise ValueError("Copy staging requires a copy-only saved revision; media changes need separate staging")
    source_body=ArticlePage(article["source_html"]).evidence()["body_html"]
    if not source_body:raise ValueError("Missing or ambiguous original body")
    rich=editorial_draft_html(article,draft)
    body_changed=editorial_body_changed(article,draft)
    new={k:draft[k] for k in ("headline","teaser")}
    if not new["headline"].strip() or len(new["headline"])>350 or len(new["teaser"])>2000 or any(re.search(r'[\x00-\x1f\x7f]',v) for v in new.values()):raise ValueError("Review headline and teaser length or control characters")
    if not body_changed and all(new[k]==row[k] for k in new):raise ValueError("No changed copy fields")
    sponsored=declared_sponsored(row)
    rendered_body=render_body(source_body,rich,sponsored) if body_changed else None
    old_plain=article["body"];new_plain=text_from_html(rich) if body_changed else old_plain
    scan=scan_surfaces(root,slug,row["publication_id"],row["headline"])
    gate=audit_gate(audit_path,scan,slug)
    exception=sponsored and sponsor_stage_eligible(audit_path,gate,slug)
    if not ((gate.get("article_status")=="candidate" and gate["state"] in ("candidate","review_required") or exception) and checkout_identity(root,article,slug,scan)):raise ValueError("An exact fresh candidate audit (or isolated sponsored ad-loader check) is required: "+gate["message"])
    with closing(sqlite3.connect(Path(audit_path).resolve().as_uri()+"?mode=ro",uri=True)) as aq:
        if aq.execute("SELECT COUNT(*) FROM audit_issues WHERE run_id=? AND ordinal IS NULL AND severity='block'",(gate["run"],)).fetchone()[0]:raise ValueError("Global audit manifest/route blockers prevent staging")
    read=lambda rel:read_checked(root,rel,scan)
    # Existing editor-owned copy locks must not be silently overwritten.
    ledger=json.loads(read(CONTENT_LEDGER))
    if ledger.get("version")!=1 or not isinstance(ledger.get("overrides"),dict) or slug in ledger["overrides"]:raise ValueError("Existing editorial copy override or unsupported copy ledger; reconcile before staging")
    changes={};diagnostic=[]
    if new["teaser"]!=row["teaser"] and not row.get("meta_description"):
        source_meta=ArticlePage(article["source_html"]).evidence()["meta"]
        if any(v!=row["teaser"] for k in ("description","og:description","twitter:description") for v in source_meta.get(k,[])):
            diagnostic.append({"path":"articles/"+slug+".html","reason":"Generated description differed from archive teaser; explicitly synchronized to saved teaser"})
    def save(rel,old,newdata,kind,count):
        if old!=newdata or rel=="archive.json":changes[rel]=(old,newdata,kind,count)
    old_archive=read("archive.json");rows=json.loads(old_archive)
    matches=[r for r in rows if r.get("slug")==slug]
    if len(matches)!=1 or matches[0]!=row:raise ValueError("Archive selection changed")
    if new["headline"]!=row["headline"] and any(r.get("slug")!=slug and normalized(r.get("headline","")).casefold()==normalized(new["headline"]).casefold() for r in rows):raise ValueError("Edited headline collides with another publication")
    record=matches[0];record.update(new)
    for key,field in (("seo_title","headline"),("meta_description","teaser")):
        if record.get(key) and record[key]==row[field]:record[key]=new[field]
    if body_changed:
        if "body" in record:record["body"]=new_plain
        if "article_word_count" in record:record["article_word_count"]=len(new_plain.split())
        if "article_paragraph_count" in record:record["article_paragraph_count"]=len([x for x in new_plain.split("\n\n") if x.strip()])
    save("archive.json",old_archive,json_bytes(rows) if record!=row else old_archive,"Archive/native app",1)
    target="articles/"+slug+".html";old=read(target)
    out=patch_article_copy(old.decode(),row,new,rendered_body)
    out,n,unresolved=patch_copy_cards(out,slug,row,new,old_plain,new_plain,body_changed)
    if unresolved:diagnostic.append({"path":target,"reason":"Unmapped route-linked summary; needs review"})
    if sponsored:out=sponsored_stage_transform(out,slug)
    save(target,old,out.encode(),"Article copy + structured data + social",1+n)
    refs={p for paths in scan["groups"].values() for p in paths}
    for rel in sorted(refs-{target,"archive.json",CONTENT_LEDGER}):
        raw=read(rel)
        if rel.endswith(".html"):
            updated,n,unresolved=patch_copy_cards(raw.decode(),slug,row,new,old_plain,new_plain,body_changed)
            if unresolved:diagnostic.append({"path":rel,"reason":"Unmapped route-linked summary; needs review"})
            save(rel,raw,updated.encode(),"Route-linked headline/summary",n)
        elif rel=="feed.xml" or rel.endswith("/feed.xml") or rel=="rss.xml":
            updated,n=patch_rss_copy(raw.decode(),row,new)
            save(rel,raw,updated.encode(),"RSS title/description",n)
        elif rel=="data.json":
            doc=json.loads(raw);n=patch_data_copy(doc,row,[row]+[r for r in rows if r.get("slug")!=slug],new,old_plain,new_plain,body_changed)
            if n:save(rel,raw,json_bytes(doc),"Homepage/category copy",n)
        elif rel in INDEXES:
            doc=json.loads(raw)
            locks={k:{"accepted":[row[k],new[k]],"desired":new[k]} for k in ("headline","teaser") if row[k]!=new[k]}
            updated=project_index(rel,doc,row,locks)
            if updated!=doc:save(rel,raw,json_bytes(updated),"Public search/ranking copy",1)
        elif rel==APP:
            app=json.loads(raw)
            for item in [app.get("hero"),*app.get("top_stories",[]),*app.get("more_news",[])]:
                if isinstance(item,dict) and item.get("slug")==slug and set(item)!={"slug"}:raise ValueError("App ranking embeds copy; needs a dedicated adapter")
            diagnostic.append({"path":rel,"reason":"Slug-only native app rank unchanged"})
        elif recognized_private_reference(rel,raw):
            diagnostic.append({"path":rel,"reason":"Verified private engine evidence; preserved unchanged"})
        elif rel in PROTECTED or rel in (OVERRIDES,AUTHORITY) or ("sitemap" in rel and rel.endswith(".xml")):
            diagnostic.append({"path":rel,"reason":"Preserved editorial authority, rank, media or URL manifest"})
        else:diagnostic.append({"path":rel,"reason":"Unmapped reference; requires review"})
    final=scan_surfaces(root,slug,row["publication_id"],row["headline"])
    if final["errors"] or final["truncated"] or final["hashes"]!=scan["hashes"]:raise ValueError("Source inventory changed during staging")
    manifest={"version":COPY_VERSION,"mode":"private_non_deployable_stage","production_enabled":False,"cutover_allowed":False,
              "operation":"copy_only","slug":slug,"publication_id":row["publication_id"],"revision":revision,"source_digest":article["digest"],
              "audit_run":gate["run"],"global_blocking_findings":gate.get("blocks",0),"sponsored":sponsored,"sponsored_raw_loader_exception":bool(exception),
              "headline":new["headline"],"teaser":new["teaser"],"body_changed":body_changed,"body_digest":sha((rendered_body if body_changed else source_body).encode()),
              "assets":[],"featured_changed":False,"files_scanned":scan["files_scanned"],"diagnostics":diagnostic,
              "unmapped_reference_count":sum(x["reason"].startswith("Unmapped") for x in diagnostic),
              "limitations":["Copy-only, no material-update timestamp or ranking change","The existing generation/copy ledger is not changed; this private overlay is not durable production authority","Unmapped references and final public rendering require review"]}
    return write_private_stage(dest,changes,manifest)

def verify_copy_package(dest,m,seen):
    rel="articles/"+m["slug"]+".html"
    if m.get("operation")!="copy_only" or m.get("assets")!=[] or m.get("featured_changed") is not False or not {"archive.json",rel}<=seen or any(x["before_sha256"] is None for x in m["files"]):raise ValueError("Invalid private copy package")
    prior=json.loads(safe_path(dest,"before/archive.json").read_bytes());after=json.loads(safe_path(dest,"rendered/archive.json").read_bytes())
    if len(prior)!=len(after):raise ValueError("Copy package changed archive inventory")
    matches=0
    for old,new in zip(prior,after):
        if old.get("slug")!=m["slug"]:
            if old!=new:raise ValueError("Copy package changed unrelated archive entry")
            continue
        matches+=1
        if old.get("publication_id")!=m["publication_id"] or new["headline"]!=m["headline"] or new["teaser"]!=m["teaser"]:raise ValueError("Copy package archive identity mismatch")
        allowed={"headline","teaser","seo_title","meta_description"}|({"body","article_word_count","article_paragraph_count"} if m["body_changed"] else set())
        if any(old.get(k)!=new.get(k) for k in (old.keys()|new.keys())-allowed):raise ValueError("Copy package changed protected archive fields")
    if matches!=1:raise ValueError("Copy package has ambiguous archive target")
    original=ArticlePage(safe_path(dest,"before/"+rel).read_text()).evidence()
    rendered=safe_path(dest,"rendered/"+rel).read_text();page=ArticlePage(rendered).evidence()
    if page["headline"]!=m["headline"] or sha(page["body_html"].encode())!=m["body_digest"] or page["canonical_links"]!=[SITE+"/articles/"+m["slug"]+".html"]:raise ValueError("Copy package article mismatch")
    for field in ("canonical_links","byline","hero_images","hero_carousel","captions","sponsored_markup"):
        if original[field]!=page[field]:raise ValueError("Copy package changed article identity or photos")
    if inline_blocks(original["body_html"])!=inline_blocks(page["body_html"]):raise ValueError("Copy package changed generated inline recommendation")
    if not m["body_changed"] and original["body_html"]!=page["body_html"]:raise ValueError("Headline-only copy changed body")
    a=copy.deepcopy(original["article_schemas"]);b=copy.deepcopy(page["article_schemas"])
    for obj in a+b:
        obj.pop("headline",None);obj.pop("description",None)
    if a!=b or len(page["article_schemas"])!=1 or page["article_schemas"][0].get("headline")!=m["headline"]:
        raise ValueError("Copy package changed protected structured data")
    for key in set(original["meta"])|set(page["meta"]):
        if key not in ("description","og:title","twitter:title","og:description","twitter:description") and original["meta"].get(key)!=page["meta"].get(key):
            raise ValueError("Copy package changed non-copy metadata")
    if m["sponsored"] and not sponsored_render_check(rendered,m["slug"])["passed"]:raise ValueError("Copy package failed sponsored ad exclusion")


