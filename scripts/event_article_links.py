"""Reciprocal crawlable links based on explicit article-to-event links."""
import html
import re
from collections import defaultdict
from html.parser import HTMLParser
from urllib.parse import urlsplit

START = "<!-- TCT_EVENT_ARTICLE_LINKS_START -->"
END = "<!-- TCT_EVENT_ARTICLE_LINKS_END -->"
DETAIL = re.compile(r"/events/[0-9a-f]{18}-[^/]+\.html")
BLOCK = re.compile(re.escape(START) + r".*?" + re.escape(END), re.S)

def detail_path(url):
    p = urlsplit(url)
    if (p.scheme or p.netloc) and (p.scheme != "https" or p.netloc != "treasurecoast.today"):
        return None
    return p.path if DETAIL.fullmatch(p.path) else None

class ArticleEventLinks(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.links = set()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "div":
            if self.depth:
                self.depth += 1
            elif "article-body" in (attrs.get("class") or "").split():
                self.depth = 1
        elif tag == "a" and self.depth:
            path = detail_path(attrs.get("href") or "")
            if path:
                self.links.add(path)

    def handle_endtag(self, tag):
        if tag == "div" and self.depth:
            self.depth -= 1

def sync_event_article_links(root, archive, events):
    active = {e.get("detail_url") for e in events if isinstance(e, dict) and DETAIL.fullmatch(str(e.get("detail_url") or ""))}
    if not active:
        return {"linked_events": 0, "updated": 0}
    references = defaultdict(list)
    seen = set()
    for row in sorted(archive, key=lambda r: str(r.get("date") or ""), reverse=True):
        if row.get("sponsored") or row.get("is_sponsored"):
            continue
        slug = str(row.get("canonical_slug") or row.get("slug") or "")
        title = str(row.get("headline") or "").strip()
        if not re.fullmatch(r"[a-zA-Z0-9-]+", slug) or not title or slug in seen:
            continue
        seen.add(slug)
        path = root / "articles" / (slug + ".html")
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "article-headline" not in text or re.search(r'<meta\b[^>]*name=["\'](?:robots|googlebot)["\'][^>]*content=["\'][^"\']*noindex', text, re.I):
            continue
        parser = ArticleEventLinks()
        parser.feed(text)
        for target in parser.links & active:
            references[target].append((slug, title))
    updated = 0
    for target in sorted(active):
        path = root / target.lstrip("/")
        if not path.is_file():
            continue
        original = path.read_text(encoding="utf-8")
        text = BLOCK.sub("", original)
        rows = references[target][:5]
        if rows:
            items = "".join('<li><a href="/articles/' + html.escape(slug, quote=True) + '.html">' + html.escape(title) + "</a></li>" for slug, title in rows)
            block = START + '<section class="event-related-coverage" aria-label="Related local reporting"><h2>Featured in Treasure Coast Today</h2><ul>' + items + "</ul></section>" + END
            anchor = '<h2>More Treasure Coast events</h2>'
            if anchor not in text:
                continue
            text = text.replace(anchor, block + anchor, 1)
        if text != original:
            path.write_text(text, encoding="utf-8")
            updated += 1
    return {"linked_events": len(references), "updated": updated}

def roundup_link_errors(item, root):
    identity = " ".join(str(item.get(k) or "") for k in ("headline", "slug", "custom_id")).lower()
    if "weekend" not in identity or not any(term in identity for term in ("top 5", "events", "things to do")):
        return []
    body = str(item.get("body") or "")
    # Require an explicit first-party link within each numbered event section.
    sections = re.split(r"(?im)^(?:#{1,4}\s*|\*\*)?\s*\d+[.)]\s+", body)
    if len(sections) < 2:
        return ["weekend event guide requires numbered event sections with TCT detail links"]
    errors = []
    used = set()
    for number, section in enumerate(sections[1:], 1):
        urls = re.findall(r'\[[^\]\n]+\]\(([^)\s]+)\)|href=["\']([^"\']+)["\']', section)
        paths = {p for a, b in urls if (p := detail_path(a or b))}
        if not paths:
            errors.append(f"event {number}: missing individual TCT event detail link")
        elif not any((root / p.lstrip("/")).is_file() for p in paths):
            errors.append(f"event {number}: linked TCT event page does not exist")
        elif paths <= used:
            errors.append(f"event {number}: repeats another event's detail link")
        used.update(paths)
    return errors
