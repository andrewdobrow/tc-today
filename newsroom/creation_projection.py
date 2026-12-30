"""Private candidate delta rehearsal for proposed first publications.

Use the frozen production article/RSS/search/discovery renderers, never the
networked generator main(). Existing edit replay runs first. New article
pages are the only allowed new paths; all other changes must be existing
allowlisted publication surfaces. No production source or release writes.
"""
from __future__ import annotations
from contextlib import redirect_stdout
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import html
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0,str(Path(__file__).resolve().parent))
from content_contract import SITE, canonical_json, sha
from first_publication import engine_row, rendered_page, verify_page, read_json, sandbox
import article_presentation
from creation_authority import validate, payload_record, verify_local_media
from public_artifact import allowed, ROUTE_DIRS

REQUIRED = {"index.html","archive.html","archive.json","data.json","data/story-index.json",
            "data/top-news-app-feed.json","feed.xml","data/rss-social-image-authority.json",
            "sitemap.xml","news-sitemap.xml"}
NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
MAX_INPUT=8*1024*1024
MAX_FILES=150
MAX_FILE=24*1024*1024


class ProjectionError(ValueError):pass


def require(ok,message):
    if not ok:raise ProjectionError(message)


def encoded(obj):
    return (json.dumps(obj,ensure_ascii=False,indent=2)+"\n").encode()


def route(row):
    return SITE+"/articles/"+row["slug"]+".html"


def append_xml(old, added, *, item_pattern, closing, key):
    """Preserve existing XML markup, adding only checked entries."""
    previous=ET.fromstring(old)
    candidate=ET.fromstring(added)
    old_keys={key(x) for x in previous}
    # Sitemap is a flat urlset; the caller supplies only article entries.
    require(None not in old_keys,"Malformed existing XML entry")
    matches=list(re.finditer(item_pattern,added,re.S))
    require(len(matches)==len(candidate),"Generated XML entries are ambiguous")
    parts=[]
    for item,match in zip(candidate,matches):
        ident=key(item)
        require(ident and ident not in old_keys,"New sitemap route collides")
        old_keys.add(ident);parts.append(match.group())
    require(old.count(closing)==1,"Existing XML closing tag is ambiguous")
    result=old.replace(closing,"\n"+"\n".join(parts)+"\n"+closing,1) if parts else old
    require({key(x) for x in ET.fromstring(result)}==old_keys,"XML merge failed")
    return result


def merge_rss(old, generated, existing_authority, generated_authority):
    previous=ET.fromstring(old).findall("./channel/item")
    new=ET.fromstring(generated).findall("./channel/item")
    pattern=r"<item\b[^>]*>.*?</item>"
    old_matches=list(re.finditer(pattern,old,re.S));new_matches=list(re.finditer(pattern,generated,re.S))
    require(len(old_matches)==len(previous) and len(new_matches)==len(new) and old_matches,"Unsupported RSS item layout")
    links=[i.findtext("guid") for i in new+previous]
    require(None not in links and len(set(links))==len(links),"Duplicate RSS identity")
    out_links=links[:100]
    # Exact legacy RSS item bytes remain unchanged, apart from feed cap.
    items=[m.group() for m in new_matches+old_matches][:100]
    result=old[:old_matches[0].start()]+"\n  ".join(items)+old[old_matches[-1].end():]
    # Feed and authority always have the same exact article ordering and image URL.
    latest_build=ET.fromstring(generated).findtext("./channel/lastBuildDate")
    require(latest_build and len(re.findall(r"<lastBuildDate>[^<]*</lastBuildDate>",result))==1,"RSS build time missing")
    result=re.sub(r"<lastBuildDate>[^<]*</lastBuildDate>",lambda _: "<lastBuildDate>"+html.escape(latest_build)+"</lastBuildDate>",result,count=1)
    observed=ET.fromstring(result).findall("./channel/item")
    require([i.findtext("guid") for i in observed]==out_links,"RSS item merge diverged")
    old_map={x["article_url"]:x for x in existing_authority["items"]}
    new_map={x["article_url"]:x for x in generated_authority["items"]}
    require(set(old_map)==set(links[len(new):]) and set(new_map)==set(links[:len(new)]),"RSS image authority is out of sync")
    combined=dict(old_map,**new_map)
    report=dict(existing_authority,generated_at=generated_authority["generated_at"],
                item_count=len(out_links),items=[combined[url] for url in out_links])
    media_ns="{http://search.yahoo.com/mrss/}content"
    for item,proof in zip(observed,report["items"]):
        node=item.find(media_ns)
        require(node is not None and node.get("url")==proof["image_url"],"RSS image authority mismatch")
    return result,report


def homepage(engine,markup,archive,rows):
    # Use actual Latest News chronology; never force the new article into
    # editorially ranked hero/Top Stories or change the ranking report.
    latest=engine._select_latest_news_entries(archive,limit=5)
    parts=[]
    for entry in latest:
        url=route(entry)
        name=entry["headline"];label=entry.get("category_label") or engine.CATEGORIES.get(entry.get("category_key"),{}).get("label","Local News")
        badge=""
        urgency=(label+" "+name).lower().strip()
        if entry.get("is_breaking") or urgency.startswith("breaking"):
            badge='<span class="latest-status breaking">Breaking</span>'
        elif urgency.startswith("developing"):badge='<span class="latest-status developing">Developing</span>'
        parts.append('<a class="latest-item" href="'+html.escape(url,quote=True)+'"><div class="latest-item-top"><span class="latest-time">'+
                     html.escape(engine._latest_news_display_timestamp(entry,archive))+'</span>'+badge+'</div><h3>'+
                     html.escape(name)+'</h3><span class="latest-county">'+html.escape(label)+'</span></a>')
    markup,n=re.subn(r'(<div class="latest-list">).*?(</div>\s*<a class="latest-more")',
                     lambda m:m[1]+"\n"+"\n".join(parts)+"\n"+m[2],markup,flags=re.S)
    require(n==1,"Homepage Latest News layout changed")
    require(markup.count('<div class="articles-grid" id="articlesGrid">')==1,"Homepage category grid layout changed")
    cards=[]
    for row in sorted(rows,key=lambda r:(parsedate_to_datetime(r["first_published"]),r["slug"]),reverse=True):
        keys=list(dict.fromkeys([row["category_key"],*row["county_keys"]]))
        for k in keys:
            ts=int(engine._parse_any_datetime(row["first_published"]).timestamp())
            date=datetime.fromisoformat(row["date"]).strftime("%b %-d, %Y")
            cards.append('<a href="'+html.escape(route(row),quote=True)+'" class="grid-card fade-in section-grid-card" data-cat="'+k+
                         '" data-cats="'+" ".join(keys)+'" data-section-owner="'+k+'" data-section-ts="'+str(ts)+'" style="display:none">'+
                         '<div class="grid-card-image-wrap"><img class="grid-card-image" src="'+html.escape(row["image_url"],quote=True)+
                         '" alt="" loading="lazy"></div><div class="grid-card-body"><span class="grid-card-tag">'+html.escape(row["category_label"])+
                         '</span><h2 class="grid-card-headline">'+html.escape(row["headline"])+'</h2><span class="grid-card-time">'+date+'</span></div></a>')
    marker='<div class="articles-grid" id="articlesGrid">'
    return markup.replace(marker,marker+"\n"+"\n".join(cards),1)


def project_data(doc,app,rows,archive,app_builder):
    require(isinstance(doc.get("categories"),list) and isinstance(app.get("more_news"),list),"Unsupported app/category data format")
    existing={x["slug"] for x in [app["hero"],*app["top_stories"],*app["more_news"]]}
    ordered=sorted(rows,key=lambda r:(parsedate_to_datetime(r["first_published"]),r["slug"]),reverse=True)
    for row in ordered:
        require(row["slug"] not in existing,"New story is already present in app ranking")
    new_app=app_builder(hero_slug=app["hero"]["slug"],top_story_slugs=[x["slug"] for x in app["top_stories"]],
                        homepage_other_slugs=[r["slug"] for r in ordered]+[x["slug"] for x in app["more_news"]],
                        archive=archive)
    require(new_app["hero"]==app["hero"] and new_app["top_stories"]==app["top_stories"],"Native primary editorial selection changed")
    app=new_app
    # The existing app hero/top_stories and front_page ranking remain intact.
    expected={k for row in ordered for k in [row["category_key"],*row["county_keys"]]}
    require(expected <= {cat.get("key") for cat in doc["categories"]},"Missing selected category surface")
    for cat in doc["categories"]:
        added=[]
        for row in ordered:
            if cat.get("key") not in {row["category_key"],*row["county_keys"]}:continue
            require(isinstance(cat.get("cards"),list),"Category cards not found")
            added.append({"slug":row["slug"],"publication_id":row["publication_id"],
                          "headline":row["headline"],"teaser":row["teaser"],"body":row["body"],
                          "published":row["first_published"],"cat_label":row["category_label"],
                          "urgency_score":0,"image_url":row["image_url"]})
        if added:cat["cards"]=(added+cat["cards"])[:6]
    return doc,app


def render(root,work,events,*,engine,audience,design):
    output=work/"rendered";scratch=work/"engine"
    output.mkdir();scratch.mkdir();(scratch/"articles").mkdir();(scratch/"data").mkdir()
    archive=read_json(root/"archive.json",list)
    before=canonical_json(archive)
    engine.OUTPUT_DIR=scratch
    rows=[];bodies={};pages={};identities={}
    presentation = article_presentation.shared_reference(root, archive)
    for event in sorted(events,key=lambda e:e["sequence"]):
        e=validate(event);require(e["publication_id"] not in identities and e["slug"] not in {x["slug"] for x in identities.values()},"Duplicate creation identity");identities[e["publication_id"]]=e;verify_local_media(root,e)
        from creation_authority import first_stamp,identity
        saved=payload_record(e);stamp=datetime.fromisoformat(first_stamp(e))
        row=engine_row(engine,root,archive+rows,saved,e["photos"],stamp,identity=identity(e) if e.get("prior_approval") else None)
        require(row["slug"]==e["slug"] and row["publication_id"]==e["publication_id"],"Engine route differs from approved creation")
        row["ranking_eligible"]=True
        markup,body=rendered_page(engine,e["draft"],row)
        markup=article_presentation.render(root,markup,row,archive,body,audience=audience,design=design,reference=presentation)
        verify_page(markup,row,e["draft"],body)
        pages[row["slug"]]=markup;bodies[row["slug"]]=body;rows.append(row)
    # Only new rows are fed to the RSS renderer. It cannot rewrite old rows.
    engine.OUTPUT_DIR=scratch
    (scratch/"archive.json").write_bytes(encoded(rows))
    for slug,page in pages.items():(scratch/"articles"/(slug+".html")).write_text(page,encoding="utf-8")
    engine.CURRENT_RUN_CUSTOM_PUBLICATION_BINDINGS=[{"slug":r["slug"],"action":"created"} for r in rows]
    feed=engine.render_rss_feed([],None)
    authority=read_json(scratch/"data/rss-social-image-authority.json",dict)
    items=ET.fromstring(feed).findall("./channel/item")
    by_route={route(r):r for r in rows}
    require(len(items)==len(rows) and {i.findtext("guid") for i in items}==set(by_route),"RSS creation inventory differs")
    for item in items:
        row=by_route[item.findtext("guid")]
        media=item.find("{http://search.yahoo.com/mrss/}content")
        require(item.findtext("link")==route(row) and item.findtext("title")==row["headline"]
                and item.findtext("description")==row["teaser"][:1200]
                and parsedate_to_datetime(item.findtext("pubDate"))==parsedate_to_datetime(row["first_published"])
                and media is not None and media.get("url")==row["image_url"],"New article feed readback differs")
    new_rows=read_json(scratch/"archive.json",list)
    require(len(new_rows)==len(rows) and all(all(x.get(k)==v for k,v in y.items()) for x,y in zip(new_rows,rows)),
            "RSS renderer changed an approved creation row")
    whole=sorted(new_rows,key=lambda r:(parsedate_to_datetime(r["first_published"]),r["slug"]),reverse=True)+archive
    require(canonical_json(archive)==before,"Unrelated archive rows changed")
    def write(rel,data):
        path=output/rel
        require(not path.exists() and (allowed(rel) or rel=="data/rss-social-image-authority.json"),"Unapproved creation surface: "+rel)
        path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data if isinstance(data,bytes) else data.encode())
    source_home=(root/"index.html").read_text(encoding="utf-8")
    if design.MARK not in source_home:source_home=design.transform(source_home,"index.html")
    require(design.MARK in source_home and design.HEADER.search(source_home),"Candidate lacks the reviewed homepage masthead")
    new_home=homepage(engine,source_home,whole,new_rows)
    write("index.html",new_home)
    for e,row in zip(sorted(events,key=lambda e:e["sequence"]),new_rows):
        slug=row["slug"];rel="articles/"+slug+".html"
        page=(scratch/rel).read_text(encoding="utf-8")
        verify_page(page,row,e["draft"],bodies[slug]);write(rel,page)
        (scratch/rel).write_text(page,encoding="utf-8")
    write("archive.json",encoded(whole))
    merged,report=merge_rss((root/"feed.xml").read_text(encoding="utf-8"),feed,
                           read_json(root/"data/rss-social-image-authority.json",dict),authority)
    write("feed.xml",merged);write("data/rss-social-image-authority.json",encoded(report))
    from tct_engine.top_news_app_feed import build_top_news_app_feed
    doc,app=project_data(read_json(root/"data.json",dict),read_json(root/"data/top-news-app-feed.json",dict),new_rows,whole,build_top_news_app_feed)
    write("data.json",encoded(doc));write("data/top-news-app-feed.json",encoded(app))
    # Existing sitemap includes event/city URLs. Take only the engine-rendered
    # new article nodes and retain the exact old entries.
    art_urls={route(r) for r in new_rows}
    xml=engine.update_sitemap(new_rows)
    matches=[m.group() for m in re.finditer(r"<url>.*?</url>",xml,re.S)
             if (node:=ET.fromstring(m.group())).findtext("loc") in art_urls]
    require(len(matches)==len(new_rows),"Missing new sitemap URL")
    addition='<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'+"\n".join(matches)+"</urlset>"
    write("sitemap.xml",append_xml((root/"sitemap.xml").read_text(encoding="utf-8"),addition,item_pattern=r"<url>.*?</url>",closing="</urlset>",key=lambda n:n.findtext(NS+"loc")))
    # News sitemap uses the current rolling 48-hour policy from the TCT engine.
    # Preserve old entries in the frozen preview; append eligible new ones only.
    news=engine.update_news_sitemap(new_rows)
    write("news-sitemap.xml",append_xml((root/"news-sitemap.xml").read_text(encoding="utf-8"),news,item_pattern=r"<url>.*?</url>",closing="</urlset>",key=lambda n:n.findtext(NS+"loc")))
    for name in ("about.html","newsroom.html","contact.html"):
        if (root/name).is_file():(scratch/name).write_bytes((root/name).read_bytes())
    (scratch/"index.html").write_text(new_home,encoding="utf-8")
    audience.ROOT=scratch
    # A deliberately selected town is a location fact even if the headline
    # and teaser omit it. Use the existing city matching and county guard.
    prior_cities=audience._entry_cities
    new_slugs={r["slug"] for r in new_rows}
    def entry_cities(row):
        if row.get("slug") in new_slugs and row.get("town"):
            return prior_cities(dict(row,teaser=row.get("teaser","")+" "+row["town"]))
        return prior_cities(row)
    audience._entry_cities=entry_cities
    audience.render_searchable_archive(whole);audience.write_story_index(whole)
    archive_html=(scratch/"archive.html").read_text(encoding="utf-8")
    archive_html=design.normalize_shared_masthead(design.transform(archive_html,"archive.html"),"archive.html",source_home)
    for row in new_rows:require(archive_html.count('href="/articles/'+row["slug"]+'.html"')==1,"Archive missing exact new story")
    write("archive.html",archive_html)
    old_index=read_json(root/"data/story-index.json",dict)
    generated_index=read_json(scratch/"data/story-index.json",dict)
    for row in new_rows:
        slug=row["slug"];entry=generated_index["stories"].get(slug)
        require(entry and slug not in old_index["stories"] and entry["url"]=="/articles/"+slug+".html"
                and entry["headline"]==row["headline"],"New story search index failed")
        old_index["stories"][slug]=entry
    write("data/story-index.json",encoded(old_index))
    # Reuse the canonical discovery checker with existing pages in the read-only
    # candidate and new pages in the scratch tree; never copy/rewrite old articles.
    discovery=audience.discovery
    prior_targets=discovery.public_targets
    discovery.public_targets=lambda _root,entries:dict(prior_targets(root,archive),**prior_targets(scratch,new_rows))
    try:
        audience.render_city_pages(whole)
        audience.render_discovery_hubs(whole)
    finally:discovery.public_targets=prior_targets
    affected=[]
    for directory in sorted(ROUTE_DIRS):
        rel=directory+"/index.html";generated=scratch/rel
        if generated.is_file() and (root/rel).is_file():
            markup=generated.read_text(encoding="utf-8")
            if any("/articles/"+r["slug"]+".html" in markup for r in new_rows):
                write(rel,design.normalize_shared_masthead(design.transform(markup,rel),rel,source_home));affected.append(rel)
    # News county hubs exclude sponsorship by existing policy; categories still
    # display approved sponsored articles. Editorial county stories must surface.
    county_paths={"martin":"martin/index.html","st_lucie":"st-lucie/index.html","indian_river":"indian-river/index.html"}
    for row in new_rows:
        if not row.get("sponsored"):
            for key in row["county_keys"]:
                rel=county_paths[key]
                require(rel in affected and "/articles/"+row["slug"]+".html" in (output/rel).read_text(),"Editorial county hub omitted the new story")
    require(canonical_json(archive)==before,"Discovery changed unrelated archive rows")
    return new_rows,output


def prepare(root,work,events):
    root=Path(root).resolve();work=Path(work).resolve()
    require(not work.exists() and not work.is_relative_to(root),"Creation output must be a new private directory")
    work.mkdir(mode=0o700)
    raw=canonical_json(events).encode()
    require(0<len(events)<=100 and len(raw)<=MAX_INPUT,"Creation release exceeds size limit")
    env={k:os.environ[k] for k in ("PATH","LANG","LC_ALL","LC_CTYPE","TZ") if k in os.environ}
    env.update(HOME=str(work),TMPDIR=str(work),TCT_CUSTOM_ONLY="1",TCT_ARTICLE_IMAGE_MODE="external",
               PYTHONDONTWRITEBYTECODE="1",GIT_CONFIG_NOSYSTEM="1",GIT_CONFIG_GLOBAL=os.devnull,GIT_ALLOW_PROTOCOL="")
    entry=root/"newsroom/creation_projection.py"
    require(entry.read_bytes()==Path(__file__).read_bytes(),"Frozen creation projector differs from the running code")
    result=subprocess.run([sys.executable,"-I","-B",str(entry),str(root),str(work)],input=raw,cwd=work,env=env,
                          stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=120)
    if len(result.stdout)>65536:raise ValueError("Creation projection receipt is oversized")
    try:receipt=json.loads(result.stdout)
    except ValueError:raise ValueError("Creation projection failed without a receipt") from None
    if result.returncode:
        print("TCT_FIRST_PUBLICATION_PROJECTION_FAILED",receipt.get("error","Unknown engine failure"),flush=True)
        raise ValueError("First-publication projection did not pass")
    manifest=receipt["files"]; paths={x["path"] for x in manifest}
    pages={"articles/"+e["slug"]+".html" for e in events}
    require(receipt["production_enabled"] is False and len(manifest)==len(paths)<=MAX_FILES and REQUIRED|pages<=paths,
            "Incomplete creation projection")
    require({p.relative_to(work/"rendered").as_posix() for p in (work/"rendered").rglob("*") if p.is_file()}==paths,
            "Unexpected creation output")
    for item in manifest:
        rel=item["path"];before=root/rel;after=work/"rendered"/rel
        require(rel in REQUIRED or rel in pages or rel in {d+"/index.html" for d in ROUTE_DIRS},"Unexpected creation path")
        require(after.resolve()==after and before.resolve()==before and after.is_file() and after.stat().st_size<=MAX_FILE,
                "Unsafe creation delta path")
        require((not before.exists() if rel in pages else before.is_file()) and
                item["before_sha256"]==(sha(before.read_bytes()) if before.is_file() else None)
                and item["after_sha256"]==sha(after.read_bytes()),"Creation delta baseline changed")
    return [item for item in manifest if item["before_sha256"]!=item["after_sha256"]]


def apply(root,work,manifest):
    for item in manifest:
        path=root/item["path"];rendered=work/"rendered"/item["path"]
        require(item["before_sha256"]==(sha(path.read_bytes()) if path.is_file() else None)
                and item["after_sha256"]==sha(rendered.read_bytes()),"Creation candidate changed during apply")
    for item in manifest:
        path=root/item["path"]
        path.write_bytes((work/"rendered"/item["path"]).read_bytes())


if __name__=="__main__":
    try:
        root=Path(sys.argv[1]).resolve();work=Path(sys.argv[2]).resolve()
        raw=sys.stdin.buffer.read(MAX_INPUT+1);require(len(raw)<=MAX_INPUT,"Oversized approval input")
        events=json.loads(raw)
        sys.path[:0]=[str(root),str(root/"scripts")]
        sandbox(work)
        with redirect_stdout(sys.stderr):
            from scripts import generate as engine,build_audience_features as audience,apply_design_v8 as design
            rows,output=render(root,work,events,engine=engine,audience=audience,design=design)
        files=[]
        for p in sorted(output.rglob("*")):
            if p.is_file():
                rel=p.relative_to(output).as_posix();old=root/rel
                files.append({"path":rel,"before_sha256":sha(old.read_bytes()) if old.is_file() else None,"after_sha256":sha(p.read_bytes())})
        print(canonical_json({"production_enabled":False,"files":files}))
    except Exception as exc:
        import traceback
        frames=traceback.extract_tb(exc.__traceback__)[-4:]
        detail=str(exc)[:200] if type(exc) is ProjectionError else ""
        print(canonical_json({"error":type(exc).__name__+" "+detail+" "+" > ".join(Path(f.filename).name+":"+str(f.lineno)+":"+f.name for f in frames)}))
        raise SystemExit(1)
