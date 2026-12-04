"""One-time editor-confirmed stadium canonical merge, before normal publication.
The standard source-retirement pipeline owns redirect and discovery cleanup.
"""
from pathlib import Path
import json
import re
from html import escape

ROOT=Path(__file__).resolve().parents[1]

def repair(root=ROOT):
    root=Path(root)
    cfg=json.loads((root/"data/stadium-groundbreaking-merge.json").read_text())
    archive_path=root/"archive.json"
    rows=json.loads(archive_path.read_text())
    target=next((r for r in rows if r.get("slug")==cfg["target_slug"]),None)
    if target is None:
        raise ValueError("Missing stadium canonical archive record")
    # Do not overwrite any later verified editorial update or re-bump freshness.
    if str(target.get("canonical_last_material_update_at") or "") != cfg["old_body_stamp"]:
        return 0
    source=next((r for r in rows if r.get("slug")==cfg["source_slug"]),None)
    if not source or source.get("source_url")!=cfg["source_url"]:
        raise ValueError("Expected duplicate stadium source is missing or changed")
    page=root/"articles"/(cfg["target_slug"]+".html")
    text=page.read_text()
    url="https://treasurecoast.today/articles/"+cfg["target_slug"]+".html"
    if f'<link rel="canonical" href="{url}">' not in text:
        raise ValueError("Wrong stadium canonical")
    m=re.search(r'(<div class="article-body">)(.*?)(</div>)',text,re.S)
    if not m or m[2] not in (cfg["old_body_html"],cfg["body_html"]):
        raise ValueError("Stadium article body changed unexpectedly; manual review required")
    text=text[:m.start(2)]+cfg["body_html"]+text[m.end(2):]
    for key,value in (("description",cfg["teaser"]),("og:description",cfg["teaser"]),("twitter:description",cfg["teaser"]),("article:modified_time",cfg["modified_et"])):
        text=re.sub(r'(<meta (?:name|property)="'+re.escape(key)+r'" content=")[^"]*(")',lambda m:m[1]+escape(value,quote=True)+m[2],text,count=1)
    text=re.sub(r'(<span class="article-updated">).*?(</span>)',lambda m:m[1]+cfg["visible_updated"]+m[2],text,count=1)
    def schema(m):
        obj=json.loads(m[1])
        if obj.get("@type")!="NewsArticle":
            return m[0]
        obj.update(description=cfg["teaser"],dateModified=cfg["modified_et"])
        return '<script type="application/ld+json">'+json.dumps(obj,ensure_ascii=False,separators=(",",":"))+'</script>'
    text=re.sub(r'<script type="application/ld\+json">(.*?)</script>',schema,text,flags=re.S)
    history=target.setdefault("source_history",[])
    if not any(r.get("source_url")==cfg["source_url"] for r in history):
        history.append({"role":"material_update","source_url":cfg["source_url"],"source_headline":cfg["source_headline"],"published_at":cfg["source_published"]})
    target.update(teaser=cfg["teaser"],body=cfg["body"],lastmod="2026-12-04",canonical_last_material_update_at=cfg["updated_at"],last_meaningful_update_at=cfg["updated_at"],updated_at=cfg["updated_at"],meaningful_update_validated=True,meaningful_update_basis="editor_verified_duplicate_merge",latest_source_url=cfg["source_url"],latest_source_headline=cfg["source_headline"],article_word_count=len(cfg["body"].split()),article_paragraph_count=len(cfg["body"].split("\n\n")))
    page.write_text(text,encoding="utf-8")
    archive_path.write_text(json.dumps(rows,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    return 1

if __name__=="__main__":
    print("Stadium canonical merge:",repair())
