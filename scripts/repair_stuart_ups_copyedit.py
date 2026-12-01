"""Exact, idempotent editorial copy correction; never replace a later material update."""
from __future__ import annotations
import html
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = "data/stuart-ups-copyedit.json"
INLINE = re.compile(r"<!-- TCT_ARTICLE_INLINE_RECOMMENDATION_START -->.*?<!-- TCT_ARTICLE_INLINE_RECOMMENDATION_END -->", re.S)
BODY = re.compile(r'(<div class="article-body">)(.*?)(</div>)', re.S)


def _normalized(text):
    return " ".join(str(text).split())


def _write(path, original, edited):
    if edited != original:
        path.write_text(edited, encoding="utf-8")
        return 1
    return 0


def repair(root=ROOT):
    root = Path(root)
    cfg = json.loads((root / CONFIG).read_text(encoding="utf-8"))
    page = root / "articles" / (cfg["slug"] + ".html")
    if not page.exists():
        print("UPS copyedit skipped: target no longer exists")
        return 0
    original = page.read_text(encoding="utf-8")
    match = BODY.search(original)
    if not match:
        print("UPS copyedit skipped: target is no longer an article page")
        return 0
    current = _normalized(" ".join(html.unescape(re.sub(r"<[^>]+>", "", p)) for p in
                                  re.findall(r"<p>(.*?)</p>", INLINE.sub("", match.group(2)), re.S)))
    if current not in (_normalized(cfg["old_body"]), _normalized(cfg["body"])):
        print("UPS copyedit skipped: body has changed since correction")
        return 0
    replacement = ""
    inline = INLINE.search(match.group(2))
    for i, para in enumerate(cfg["body"].split("\n\n")):
        replacement += "<p>" + html.escape(para, quote=False) + "</p>"
        if i == 1 and inline:
            replacement += "\n" + inline.group(0) + "\n"
    edited = original[:match.start(2)] + replacement + original[match.end(2):]
    for prop in ('name="description"', 'property="og:description"', 'name="twitter:description"'):
        edited = re.sub(r'(<meta ' + prop + r' content=")[^"]*(">)',
                        lambda m: m[1] + html.escape(cfg["teaser"], quote=True) + m[2],
                        edited, count=1)
    def json_ld(m):
        try:
            payload = json.loads(m[1])
        except ValueError:
            return m[0]
        if isinstance(payload, dict) and payload.get("headline") == cfg["headline"]:
            payload["description"] = cfg["teaser"]
            return '<script type="application/ld+json">' + json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + '</script>'
        return m[0]
    edited = re.sub(r'<script type="application/ld\+json">(.*?)</script>', json_ld, edited, flags=re.S)
    count = _write(page, original, edited)
    archive = root / "archive.json"
    if archive.exists():
        before = archive.read_text(encoding="utf-8")
        rows = json.loads(before)
        changed = False
        for row in rows:
            if row.get("slug") == cfg["slug"] and row.get("headline") == cfg["headline"]:
                desired = {"teaser": cfg["teaser"],
                           "article_word_count": len(re.findall(r"\b[\w'-]+\b", cfg["body"])),
                           "article_paragraph_count": len(cfg["body"].split("\n\n"))}
                if row.get("teaser") in (cfg["old_teaser"], cfg["teaser"]):
                    changed = any(row.get(k) != v for k, v in desired.items())
                    row.update(desired)
        if changed:
            count += _write(archive, before, json.dumps(rows, ensure_ascii=False, indent=2) + "\n")
    for path in (root / "data.json", root / "feed.xml", root / "stuart/index.html", root / "index.html"):
        if not path.exists():
            continue
        before = path.read_text(encoding="utf-8")
        if path.suffix == ".json":
            after = before.replace(json.dumps(cfg["old_teaser"], ensure_ascii=False),
                                   json.dumps(cfg["teaser"], ensure_ascii=False))
        else:
            after = before.replace(cfg["old_teaser"], html.escape(cfg["teaser"], quote=False) if path.suffix == ".html" else cfg["teaser"])
        count += _write(path, before, after)
    print(f"UPS copyedit: {count} changed file(s)")
    return count


if __name__ == "__main__":
    repair()
