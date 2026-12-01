"""Project the verified Voltaire resolution to retained public surfaces."""
from pathlib import Path
from html import escape
from urllib.parse import quote
import json
import re

ROOT = Path(__file__).resolve().parents[1]
SLUG = "2026-11-30-indian-river-county-deputies-seek-help-finding-jnaya-voltaire-missing-since-sept"
OLD = "Indian River County deputies seek help finding J'Naya Voltaire, missing since September"
PREFIX = "The Indian River County Sheriff's Office is asking for help finding J'Naya Voltaire, a girl who has been missing since September. Voltaire was last seen"
VARIANTS = [PREFIX + suffix for suffix in (" September 16 at about 6 p.m...", " September 16 at about 6 p.m", " Se", "")]

def repair(root=ROOT):
    root = Path(root)
    cfg = json.loads((root / "data/article-content-overrides.json").read_text(encoding="utf-8"))["overrides"][SLUG]
    headline, teaser = cfg["headline"], cfg["teaser"]
    pairs = [(OLD, headline), (escape(OLD), escape(headline)), (quote(OLD, safe=""), quote(headline, safe=""))]
    for v in VARIANTS:
        pairs += [(v, teaser), (escape(v), escape(teaser))]
    page = root / "articles" / (SLUG + ".html")
    if not page.is_file():
        raise ValueError("Missing canonical for verified resolution")
    for path in [*root.glob("*.html"), *root.glob("*/index.html"), *root.glob("articles/*.html"), root / "feed.xml", root / "news-sitemap.xml", root / "data.json", root / "archive.json"]:
        if not path.is_file():
            continue
        before = path.read_text(encoding="utf-8")
        after = before
        if SLUG not in before and OLD not in before and escape(OLD) not in before:
            continue
        if path == page:
            if OLD in before or "Anyone with information about her whereabouts" in before:
                replacement = "".join("<p>" + escape(p) + "</p>" for p in cfg["body"].split("\n\n"))
                after, n = re.subn(r'(<div class="article-body">).*?(</div>)', lambda m: m[1] + replacement + m[2], after, count=1, flags=re.S)
                if n != 1:
                    raise ValueError("Missing article body for resolution")
            after = re.sub(r'("dateModified":")2026-11-30T15:52:45-05:00"', lambda m: m[1]+cfg["date_modified"]+'"', after)
            after = re.sub(r'(property="article:modified_time" content=")2026-11-30T15:52:45-05:00"', lambda m: m[1]+cfg["date_modified"]+'"', after)
            if 'class="article-updated"' not in after:
                after = after.replace('Published November 30, 2026 at 3:52 PM ET</span>', 'Published November 30, 2026 at 3:52 PM ET</span>\n        <span class="article-updated">Updated November 30, 2026 at 7:35 PM ET</span>')
        if path.name == "archive.json":
            rows = json.loads(after)
            for row in rows:
                if row.get("slug") == SLUG and row.get("headline") in (OLD, headline):
                    row.update(headline=headline, teaser=teaser, updated=cfg["updated"], date_modified=cfg["date_modified"], meaningful_update_at=cfg["meaningful_update_at"], update_status="resolved", article_word_count=len(cfg["body"].split()), article_paragraph_count=2)
                    if "body" in row:
                        row["body"] = cfg["body"]
            after = json.dumps(rows, ensure_ascii=False, indent=2) + "\n"
        else:
            for old, new in pairs:
                after = after.replace(old, new)
        if before != after:
            path.write_text(after, encoding="utf-8")
    final = page.read_text(encoding="utf-8")
    if OLD in final or "Anyone with information about her whereabouts" in final or "found safe" not in final:
        raise ValueError("Stale missing-person appeal remains")
    print("Verified Voltaire resolution projected to public surfaces")

if __name__ == "__main__":
    repair()
