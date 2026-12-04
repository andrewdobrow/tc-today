"""Project the editor's regional homestead deadline correction onto retained surfaces.
The explicit, slug-scoped publisher lock also restores copy after automated rewrites.
"""
from pathlib import Path
from html import escape, unescape
from urllib.parse import quote
import json
import re

ROOT = Path(__file__).resolve().parents[1]
CONFIG = "data/homestead-deadline-copyedit.json"

def repair(root=ROOT):
    root = Path(root)
    cfg = json.loads((root / CONFIG).read_text(encoding="utf-8"))
    slug = cfg["slug"]
    page = root / "articles" / (slug + ".html")
    if not page.is_file():
        return 0
    old, new = cfg["old_headline"], cfg["headline"]
    before = page.read_text(encoding="utf-8")
    h1 = re.search(r'<h1 class="article-headline"[^>]*>(.*?)</h1>', before, re.S)
    body = re.search(r'<div class="article-body">(.*?)</div>', before, re.S)
    if not h1 or not body:
        return 0
    def norm(value):
        value = re.sub(r'<!-- TCT_ARTICLE_INLINE_RECOMMENDATION_START -->.*?<!-- TCT_ARTICLE_INLINE_RECOMMENDATION_END -->', '', value, flags=re.S)
        return " ".join(unescape(re.sub(r"<[^>]+>", " ", value)).split())
    current = unescape(h1[1])
    locked = cfg.get("lock_editorial_copy") is True
    canonical = re.search(r'<link rel="canonical" href="([^"]+)"', before)
    if locked and (not canonical or canonical[1] != "https://treasurecoast.today/articles/" + slug + ".html"):
        raise ValueError("Locked homestead article is not its own canonical")
    if not locked and (current not in (old, new) or norm(body[1]) not in (norm(cfg["old_body"]), norm(cfg["body_html"]))):
        print("Homestead deadline copyedit skipped: newer editorial version")
        return 0
    pairs = [(old,new),(escape(old),escape(new)),(quote(old,safe=""),quote(new,safe="")),
             (cfg["old_teaser"],cfg["teaser"]),(escape(cfg["old_teaser"]),escape(cfg["teaser"]))]
    def text_replacements(value):
        for a,b in pairs:
            value=value.replace(a,b)
        return value
    after=before[:body.start(1)]+cfg["body_html"]+before[body.end(1):]
    after=text_replacements(after).replace(cfg["old_image_url"],cfg["image_url"])
    if locked:
        # Restore the exact approved article, not a different story with a
        # similar headline. Canonical identity above is mandatory.
        after=re.sub(r'(<h1 class="article-headline"[^>]*>).*?(</h1>)', lambda m:m[1]+escape(new)+m[2], after, count=1, flags=re.S)
        after=re.sub(r'<title>.*?</title>', lambda m:"<title>"+escape(new)+" | Treasure Coast Today</title>", after, count=1, flags=re.S)
        for key, value in (("og:title",new),("twitter:title",new),("description",cfg["teaser"]),("og:description",cfg["teaser"]),("twitter:description",cfg["teaser"]),("og:image",cfg["image_url"]),("twitter:image",cfg["image_url"])):
            after=re.sub(r'(<meta (?:name|property)="'+re.escape(key)+r'" content=")[^"]*(")',lambda m:m[1]+escape(value,quote=True)+m[2],after,count=1)
        after=re.sub(r'(<figure class="article-hero-image"><img src=")[^"]*(" alt=")[^"]*(")',lambda m:m[1]+cfg["image_url"]+m[2]+escape(new,quote=True)+m[3],after,count=1)
        def structured(m):
            ld=json.loads(m[1])
            if not isinstance(ld,dict) or ld.get("@type")!="NewsArticle":
                return m[0]
            ld.update(headline=new,description=cfg["teaser"],image=[cfg["image_url"]])
            return '<script type="application/ld+json">'+json.dumps(ld,ensure_ascii=False,separators=(",",":"))+'</script>'
        after=re.sub(r'<script type="application/ld\+json">(.*?)</script>',structured,after,flags=re.S)
    changed=0
    def write(path, a, b):
        nonlocal changed
        if a!=b:
            path.write_text(b,encoding="utf-8")
            changed+=1
    write(page,before,after)
    for path in (root/"archive.json",root/"data.json"):
        if not path.is_file():
            continue
        a=path.read_text(encoding="utf-8")
        payload=json.loads(a)
        def patch(node):
            if isinstance(node,dict):
                node_id=node.get("slug") or node.get("canonical_slug")
                matches = node_id==slug or (not node_id and node.get("headline") in (old,new,current))
                if matches:
                    node.update(headline=new,teaser=cfg["teaser"],image_url=cfg["image_url"])
                    if "body" in node:
                        node["body"]=cfg["body"]
                    if "image_credit" in node:
                        node["image_credit"]=""
                    if node.get("slug")==slug and path.name=="archive.json":
                        node.update(article_word_count=len(cfg["body"].split()),article_paragraph_count=len(cfg["body"].split("\n\n")),rss_social_image_url=cfg["image_url"],article_image_override=True,rss_social_image_source="manual_article_image_override")
                        node["category_keys"]=list(dict.fromkeys(node.get("category_keys",[])+["martin","st_lucie","indian_river"]))
                        node["county_keys"]=["martin","st_lucie","indian_river"]
                for v in node.values():
                    patch(v)
            elif isinstance(node,list):
                for v in node:
                    patch(v)
        patch(payload)
        if payload!=json.loads(a):
            write(path,a,json.dumps(payload,ensure_ascii=False,indent=2)+"\n")
    for path in [*root.glob("*.html"),*root.glob("*/index.html"),*root.glob("articles/*.html"),root/"feed.xml",root/"news-sitemap.xml"]:
        if not path.is_file() or path==page:
            continue
        a=path.read_text(encoding="utf-8")
        if slug not in a and old not in a and escape(old) not in a:
            continue
        b=text_replacements(a)
        if locked and current not in (old,new):
            # Only replace the drifted headline on links to this exact article
            # (or the RSS item with that exact permalink).
            anchor=re.compile(r'<a\b[^>]*href="[^"]*/articles/'+re.escape(slug)+r'\.html(?:[?#][^"]*)?"[^>]*>.*?</a>',re.S)
            b=anchor.sub(lambda m:m[0].replace(escape(current),escape(new)).replace(current,new),b)
            if path.name in ("feed.xml","news-sitemap.xml"):
                def fix_item(m):
                    item=m[0]
                    if "/articles/"+slug+".html" not in item:
                        return item
                    return item.replace(escape(current),escape(new)).replace(current,new)
                b=re.sub(r'<(?:item|url)\b[^>]*>.*?</(?:item|url)>',fix_item,b,flags=re.S)
        write(path,a,b)
    print(f"Regional homestead deadline copyedit: {changed} changed file(s)")
    return changed

if __name__=="__main__":
    repair()
