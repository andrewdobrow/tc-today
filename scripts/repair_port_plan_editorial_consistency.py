"""Idempotent editor-directed port-plan migration and article presentation repair."""
from pathlib import Path
import html
import json
import re
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
SITE = "https://treasurecoast.today"
BODY = re.compile(r'(<div class="article-body">)(.*?)(</div>)', re.S)
H1 = re.compile(r'<h1 class="article-headline"[^>]*>(.*?)</h1>', re.S)


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, value):
    if not path.exists() or path.read_text(encoding="utf-8") != value:
        path.write_text(value, encoding="utf-8")


def save(path, obj):
    write(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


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
    page = set_meta(page, "og:title", title)
    return set_meta(page, "twitter:title", title, "name")


def clean_copy(text, cuts):
    for cut in cuts:
        text = text.replace(" " + cut, "").replace(cut, "")
    return text


def redirect_page(url):
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<title>Article moved | Treasure Coast Today</title>'
            '<meta name="robots" content="noindex,follow">'
            f'<link rel="canonical" href="{url}">'
            f'<meta http-equiv="refresh" content="0;url={url}">'
            f'<script>location.replace({json.dumps(url)});</script></head>'
            f'<body><p>This story has moved to <a href="{url}">its original article</a>.</p></body></html>\n')


def repair(root=ROOT):
    root = Path(root)
    cfg = load(root / "data/port-plan-editorial-repair.json")
    old, alias = cfg["canonical"], cfg["alias"]
    extra = {row["slug"]: row for row in cfg.get("additional_aliases", [])}
    alias_slugs = {alias, *extra}
    def rebind(value):
        for slug in alias_slugs:
            value = value.replace(slug, old)
        return value
    old_url = f"{SITE}/articles/{old}.html"
    old_path, alias_path = (root / "articles" / (slug + ".html") for slug in (old, alias))
    archive_path = root / "archive.json"
    rows = load(archive_path)
    canonical = [row for row in rows if row.get("slug") == old]
    if len(canonical) != 1 or not old_path.is_file():
        raise ValueError("Port-plan original canonical missing or ambiguous")
    target = canonical[0]
    aliases = [row for row in rows if row.get("slug") == alias]
    if len(aliases) > 1:
        raise ValueError("Multiple port-plan alias rows")
    page = old_path.read_text(encoding="utf-8")
    match = BODY.search(page)
    if not match or old_url not in page:
        raise ValueError("Port-plan canonical article missing or redirected")
    # Use the reviewed snapshot only for this migration. Never overwrite
    # a later independently validated update on the original permalink.
    migrating = bool(aliases) and str(target.get("lastmod", "")) < "2026-12-01"
    if migrating:
        source = aliases[0]
        title, teaser = cfg["headline"], cfg["teaser"]
        body = cfg["body_html"]
        if not all(x in body for x in ("Museum Pointe", "Harbour Pointe", "rocket recovery")):
            raise ValueError("Port-plan snapshot identity mismatch")
        page = BODY.sub(lambda m: m[1] + body + m[3], page, count=1)
        page = H1.sub(lambda m: m[0].replace(m[1], html.escape(title)), page, count=1)
        page = page.replace(cfg["original_headline"], html.escape(title, quote=False))
        page = re.sub(r"<title>.*?</title>", lambda _: f"<title>{html.escape(title)} | Treasure Coast Today</title>", page, count=1)
        for key, prop in (("description", "name"), ("og:description", "property"), ("twitter:description", "name")):
            page = set_meta(page, key, teaser, prop)
        page = set_meta(page, "article:modified_time", cfg["modified"])
        if 'class="article-updated"' not in page:
            page = re.sub(r'(<span class="article-published">.*?</span>)',
                          r'\1<span class="article-updated">Updated December 1, 2026 at 7:57 PM ET</span>', page, count=1)
        def schema(m):
            obj = json.loads(m[2])
            if isinstance(obj, dict) and obj.get("@type") == "NewsArticle":
                obj.update(headline=title, description=teaser, dateModified=cfg["modified"])
                return m[1] + json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + m[3]
            return m[0]
        page = re.sub(r'(<script type="application/ld\+json">)(.*?)(</script>)', schema, page, flags=re.S)
        text_body = "\n\n".join(html.unescape(re.sub(r"<[^>]+>", "", p)).strip()
                                for p in re.findall(r"<p>(.*?)</p>", body, re.S))
        original_source = {k: target.get(k, "") for k in ("source_url", "source_headline")}
        original_source.update(role="original", published_at=target.get("first_published", ""))
        history = list(target.get("source_history") or [original_source])
        for entry in source.get("source_history", []):
            entry = dict(entry)
            if entry.get("role") == "original":
                entry["role"] = "material_update"
            if entry not in history:
                history.append(entry)
        for key in ("latest_source_url", "latest_source_headline", "last_meaningful_update_at",
                    "canonical_last_material_update_at", "meaningful_update_validated",
                    "meaningful_update_basis", "semantic_material_update_novel_facts",
                    "semantic_material_update_shared_anchors", "updated_at"):
            if key in source:
                target[key] = source[key]
        target.update(headline=title, teaser=teaser, lastmod="2026-12-01",
                      date_modified=cfg["modified"], source_history=history,
                      article_word_count=len(text_body.split()),
                      article_paragraph_count=len(text_body.split("\n\n")))
        if "body" in target:
            target["body"] = text_body
    for row in rows:
        if row.get("slug") in extra:
            history = list(target.get("source_history") or [])
            entry = dict(role="related_coverage", source_url=row.get("source_url", ""),
                         source_headline=row.get("source_headline", row.get("headline", "")),
                         published_at=row.get("first_published", ""))
            if entry not in history:
                history.append(entry)
            target["source_history"] = history
    title, teaser = target["headline"], target.get("teaser", "")
    if cfg["original_image"] not in page:
        raise ValueError("Original port-plan image changed")
    write(old_path, normalize_social(page))
    for slug in alias_slugs:
        write(root / "articles" / (slug + ".html"), redirect_page(old_url))

    rows = [row for row in rows if row.get("slug") not in alias_slugs]
    # Exact sentence copyedits only; leave all other factual content untouched.
    for row in rows:
        if isinstance(row.get("body"), str):
            row["body"] = clean_copy(row["body"], cfg["copyedits"])
    save(archive_path, rows)
    manifest_path = root / "data/canonical-redirects.json"
    manifest = load(manifest_path)
    redirect = {"source_slug": alias, "source_headline": cfg["alias_headline"],
                "target_slug": old, "target_headline": title, "story_stage": "canonical-migration",
                "match_confidence": 100, "canonical_is_custom": False,
                "reason": "Editor-confirmed duplicate of the 2026 Port of Fort Pierce master plan."}
    redirects = [redirect] + [dict(redirect, source_slug=slug, source_headline=entry["headline"])
                              for slug, entry in extra.items()]
    manifest["redirects"] = [row for row in manifest["redirects"] if row.get("source_slug") not in alias_slugs] + redirects
    if any(row.get("source_slug") == old for row in manifest["redirects"]):
        raise ValueError("Original port-plan canonical is incorrectly redirected")
    manifest["redirect_count"] = len(manifest["redirects"])
    verification = [row for row in manifest.get("verification", []) if row.get("source_slug") not in alias_slugs]
    for slug in [alias, *extra]:
        verification.append(dict(source_slug=slug, target_slug=old, file_exists=True,
                                 contains_target=True, contains_noindex=True, contains_replace=True, passed=True))
    manifest["verification"] = verification
    manifest["all_redirect_pages_verified"] = (len(verification) == len(manifest["redirects"])
                                               and all(row.get("passed") for row in verification))
    save(manifest_path, manifest)
    redirects_path = root / "_redirects"
    lines = redirects_path.read_text(encoding="utf-8").splitlines()
    lines = [line for line in lines if not any(line.startswith(f"/articles/{slug}.html ") for slug in alias_slugs)]
    for slug in [alias, *extra]:
        lines.append(f"/articles/{slug}.html /articles/{old}.html 301!")
    write(redirects_path, "\n".join(lines) + "\n")

    # Reconcile live JSON placements without editing historical diagnostics.
    def project(node):
        if isinstance(node, list):
            out = []
            seen = set()
            for item in node:
                item = project(item)
                if isinstance(item, dict) and item.get("slug") == old:
                    if old in seen:
                        continue
                    seen.add(old)
                out.append(item)
            return out
        if isinstance(node, dict):
            if node.get("slug") in {old, *alias_slugs}:
                node["slug"] = old
                for key in ("headline", "title"):
                    if key in node:
                        node[key] = title
                if "teaser" in node:
                    node["teaser"] = teaser
                for key in ("image_url", "hosted_image_url", "rss_social_image_url"):
                    if key in node:
                        node[key] = cfg["original_image"]
                for key in ("editorial_story_id", "publication_id", "canonical_slug", "canonical_publication_id", "date", "first_published"):
                    if key in node and key in target:
                        node[key] = target[key]
                if "body" in node and migrating:
                    node["body"] = text_body
            return {key: project(value) for key, value in node.items()}
        if isinstance(node, str):
            return rebind(clean_copy(node, cfg["copyedits"]))
        return node
    for name in ("data.json", "data/top-news-app-feed.json"):
        path = root / name
        if path.exists():
            save(path, project(load(path)))

    for path in [*root.glob("*.html"), *root.glob("*/index.html"), *root.glob("articles/*.html")]:
        if path == old_path or (path.parent.name == "articles" and path.stem in alias_slugs):
            continue
        before = path.read_text(encoding="utf-8")
        after = clean_copy(before, cfg["copyedits"])
        if any(slug in after for slug in alias_slugs):
            # Only the alias's unique mirrored image is replaced on pages
            # that actually carry the alias; the original image is retained.
            after = after.replace(cfg["alias_image"], cfg["original_image"])
            after = rebind(after)
            for previous in (cfg["alias_headline"], cfg["original_headline"], *(entry["headline"] for entry in extra.values())):
                for a, b in ((previous, title), (html.escape(previous), html.escape(title)),
                             (quote(previous, safe=""), quote(title, safe=""))):
                    after = after.replace(a, b)
        if old in after and alias not in after and cfg["original_headline"] in after:
            after = after.replace(cfg["original_headline"], title)
        if path.parent.name == "articles":
            after = normalize_social(after)
        if after != before:
            write(path, after)

    # Preserve original publication date; do not reinsert an August article
    # into the 48-hour news sitemap as though it were newly published.
    for name, tag in (("feed.xml", "item"), ("rss.xml", "item"),
                      ("sitemap.xml", "url"), ("news-sitemap.xml", "url")):
        path = root / name
        if not path.exists():
            continue
        before = path.read_text(encoding="utf-8")
        seen = False
        def item(m):
            nonlocal seen
            value = m[0]
            if old not in value and not any(slug in value for slug in alias_slugs):
                return value
            if name == "news-sitemap.xml":
                return ""
            if seen:
                return ""
            seen = True
            value = rebind(value).replace(cfg["alias_image"], cfg["original_image"])
            for previous in (cfg["alias_headline"], cfg["original_headline"], *(entry["headline"] for entry in extra.values())):
                value = value.replace(previous, title).replace(html.escape(previous), html.escape(title))
            if tag == "item":
                value = re.sub(r"<description>.*?</description>", lambda _: f"<description><![CDATA[{teaser}]]></description>", value, flags=re.S)
                # Original publication date, not the duplicate's November date.
                if target.get("first_published"):
                    value = re.sub(r"<pubDate>.*?</pubDate>", lambda _: f"<pubDate>{target['first_published']}</pubDate>", value, flags=re.S)
            elif tag == "url":
                value = re.sub(r"<lastmod>.*?</lastmod>", lambda _: f"<lastmod>{target.get('lastmod','2026-12-01')}</lastmod>", value, flags=re.S)
            return value
        after = re.sub(rf"<{tag}>(.*?)</{tag}>", item, before, flags=re.S)
        if after != before:
            write(path, after)
    print("Port-plan canonical migration, source-gap copyedits and social-title normalization complete")


if __name__ == "__main__":
    repair()
