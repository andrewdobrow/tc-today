"""Restore the actual December 2 health alert while incorporating Dec. 4 context."""
from pathlib import Path
from html import escape, unescape
from urllib.parse import quote
import json
import re

ROOT=Path(__file__).resolve().parents[1]

def repair(root=ROOT):
    root=Path(root)
    cfg=json.loads((root/"data/rabies-alert-restoration.json").read_text())
    slug=cfg["slug"]
    page=root/"articles"/(slug+".html")
    if not page.is_file():
        raise ValueError("Missing rabies alert canonical")
    before=page.read_text()
    if 'href="https://treasurecoast.today/articles/'+slug+'.html"' not in before:
        raise ValueError("Wrong rabies alert canonical")
    body=re.search(r'(<div class="article-body">)(.*?)(</div>)',before,re.S)
    h1=re.search(r'<h1 class="article-headline"[^>]*>(.*?)</h1>',before,re.S)
    if not body or not h1:
        raise ValueError("Missing rabies alert article")
    old,new=cfg["old_headline"],cfg["headline"]
    def clean(text):
        return re.sub(r'\s+',' ',unescape(re.sub(r'<!-- TCT_ARTICLE_INLINE_RECOMMENDATION_START -->.*?<!-- TCT_ARTICLE_INLINE_RECOMMENDATION_END -->','',text,flags=re.S))).strip()
    # Do not overwrite subsequent full, context-preserving updates.
    current=unescape(h1[1])
    if current not in (old,new):
        return 0
    if clean(body[2]) not in (clean(cfg["old_body_html"]),clean(cfg["body_html"])):
        return 0
    pairs=[(old,new),(escape(old),escape(new)),(quote(old,safe=""),quote(new,safe="")),(cfg["old_teaser"],cfg["teaser"]),(escape(cfg["old_teaser"]),escape(cfg["teaser"]))]
    def replace(text):
        for a,b in pairs:
            text=text.replace(a,b)
        return text
    inline=re.search(r'<!-- TCT_ARTICLE_INLINE_RECOMMENDATION_START -->.*?<!-- TCT_ARTICLE_INLINE_RECOMMENDATION_END -->',body[2],re.S)
    new_body=cfg["body_html"]
    if inline:
        new_body=new_body.replace("</p>","</p>\n"+inline[0]+"\n",1)
    after=replace(before[:body.start(2)]+new_body+before[body.end(2):])
    for key,value in (("description",cfg["teaser"]),("og:description",cfg["teaser"]),("twitter:description",cfg["teaser"]),("og:title",new),("twitter:title",new)):
        after=re.sub(r'(<meta (?:name|property)="'+re.escape(key)+r'" content=")[^"]*(")',lambda m:m[1]+escape(value,quote=True)+m[2],after,count=1)
    def schema(m):
        obj=json.loads(m[1])
        if obj.get("@type")!="NewsArticle":
            return m[0]
        obj.update(headline=new,description=cfg["teaser"])
        return '<script type="application/ld+json">'+json.dumps(obj,ensure_ascii=False,separators=(",",":"))+'</script>'
    after=re.sub(r'<script type="application/ld\+json">(.*?)</script>',schema,after,flags=re.S)
    count=0
    def write(p,a,b):
        nonlocal count
        if a!=b:
            p.write_text(b,encoding="utf-8")
            count+=1
    write(page,before,after)
    for p in (root/"archive.json",root/"data.json"):
        if not p.is_file():
            continue
        a=p.read_text()
        obj=json.loads(a)
        def patch(x):
            if isinstance(x,dict):
                identity=x.get("slug") or x.get("canonical_slug")
                if identity==slug or (not identity and x.get("headline")==old):
                    x.update(headline=new,teaser=cfg["teaser"])
                    if "body" in x:
                        x["body"]=cfg["body"]
                    if p.name=="archive.json":
                        x.update(article_word_count=len(cfg["body"].split()),article_paragraph_count=len(cfg["body"].split("\n\n")))
                for v in x.values():
                    patch(v)
            elif isinstance(x,list):
                for v in x:
                    patch(v)
        patch(obj)
        if obj!=json.loads(a):
            write(p,a,json.dumps(obj,ensure_ascii=False,indent=2)+"\n")
    for p in [*root.glob("*.html"),*root.glob("*/index.html"),*root.glob("articles/*.html"),root/"feed.xml",root/"news-sitemap.xml"]:
        if p==page or not p.is_file():
            continue
        a=p.read_text()
        if slug in a or old in a or escape(old) in a:
            write(p,a,replace(a))
    print(f"Rabies advisory restoration: {count} file(s)")
    return count

if __name__=="__main__":
    repair()
