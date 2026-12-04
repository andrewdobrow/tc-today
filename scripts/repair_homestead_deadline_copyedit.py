"""Project the editor's regional homestead deadline correction onto retained surfaces.
Exact headline/body guard: a later independently updated article is not overwritten.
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
    if current not in (old, new) or norm(body[1]) not in (norm(cfg["old_body"]), norm(cfg["body_html"])):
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
                if node.get("slug")==slug or node.get("headline")==old:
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
        write(path,a,b)
    print(f"Regional homestead deadline copyedit: {changed} changed file(s)")
    return changed

if __name__=="__main__":
    repair()
