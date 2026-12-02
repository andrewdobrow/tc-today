"""Exact editorial copyedits and final social headline reconciliation.

The Nov. 23 port-plan article is a legitimate material update and remains at
its existing permalink. Image selection is handled by the editorial ledger.
"""
from pathlib import Path
import html
import json
import re

ROOT = Path(__file__).resolve().parents[1]
H1 = re.compile(r'<h1 class="article-headline"[^>]*>(.*?)</h1>', re.S)
BODY = re.compile(r'<div class="article-body">.*?</div>', re.S)


def set_meta(page, key, value, prop="property"):
    pattern = rf'<meta {prop}="{re.escape(key)}" content="[^"]*"\s*/?>'
    tag = f'<meta {prop}="{key}" content="{html.escape(value, quote=True)}">'
    if re.search(pattern, page):
        return re.sub(pattern, lambda _: tag, page)
    return page.replace("</head>", "  " + tag + "\n</head>", 1)


def normalize_social(page):
    match = H1.search(page)
    if not match or not BODY.search(page):
        return page
    title = html.unescape(re.sub(r"<[^>]+>", "", match[1])).strip()
    if not title:
        raise ValueError("Empty article headline")
    return set_meta(set_meta(page, "og:title", title), "twitter:title", title, "name")


def clean_copy(text, cuts):
    for cut in cuts:
        text = text.replace(" " + cut, "").replace(cut, "")
    return text


def repair(root=ROOT):
    root = Path(root)
    cfg = json.loads((root / "data/port-plan-editorial-repair.json").read_text(encoding="utf-8"))
    for path in sorted((root / "articles").glob("*.html")):
        before = path.read_text(encoding="utf-8")
        after = BODY.sub(lambda m: clean_copy(m[0], cfg["copyedits"]), before, count=1)
        after = normalize_social(after)
        if after != before:
            path.write_text(after, encoding="utf-8")
    for name in ("archive.json", "data.json"):
        path = root / name
        if not path.is_file():
            continue
        before = path.read_text(encoding="utf-8")
        after = clean_copy(before, cfg["copyedits"])
        if after != before:
            json.loads(after)
            path.write_text(after, encoding="utf-8")


if __name__ == "__main__":
    repair()
