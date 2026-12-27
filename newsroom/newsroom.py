"""Local shadow newsroom. Never modifies or publishes the source repository."""
import argparse
import hashlib
import html
import json
import re
from inline_presentation import editorial_html, inline_blocks, equivalent_rich
import secrets
import sqlite3
import sys
import unicodedata
from datetime import datetime, timezone
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlencode, urlsplit
from zoneinfo import ZoneInfo
import media_store

# Import the same lightweight chronology contract as the public archive.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts.editorial_chronology import _archive_editorial_activity

SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,250}\Z")
FIELDS = ("headline", "teaser", "body", "image_url")
LIMIT = 512_000
MAX_SLIDES = 30
DEFAULT_DB = Path.home() / ".local/share/tct-newsroom/editor.sqlite3"


class BodyParser(HTMLParser):
    """Extract editable plain text, never execute the archived page's markup."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.found = False
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag == "div" and "article-body" in dict(attrs).get("class", "").split() and not self.found:
            self.depth = 1
            self.found = True
        elif self.depth:
            if tag == "div":
                self.depth += 1
            if tag in ("script", "style"):
                self.hidden += 1
            if tag in ("br", "p", "h2", "h3", "blockquote", "li"):
                self.parts.append("\n")

    def handle_endtag(self, tag):
        if not self.depth:
            return
        if tag == "div":
            self.depth -= 1
        if tag in ("script", "style") and self.hidden:
            self.hidden -= 1
        if tag in ("p", "h2", "h3", "blockquote", "li"):
            self.parts.append("\n")

    def handle_data(self, data):
        if self.depth and not self.hidden:
            self.parts.append(data)

    @property
    def body(self):
        return "\n\n".join(line.strip() for line in "".join(self.parts).splitlines() if line.strip())


def connect(path):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS snapshots (
            slug TEXT NOT NULL, digest TEXT NOT NULL, source_html TEXT NOT NULL,
            metadata TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY(slug,digest));
        CREATE TABLE IF NOT EXISTS catalog (
            slug TEXT PRIMARY KEY, digest TEXT NOT NULL,
            headline TEXT NOT NULL, teaser TEXT NOT NULL, image_url TEXT NOT NULL,
            published TEXT NOT NULL, category TEXT NOT NULL, present INTEGER NOT NULL,
            FOREIGN KEY(slug,digest) REFERENCES snapshots(slug,digest));
        CREATE TABLE IF NOT EXISTS drafts (
            slug TEXT NOT NULL, revision INTEGER NOT NULL, source_digest TEXT NOT NULL,
            headline TEXT NOT NULL, teaser TEXT NOT NULL, body TEXT NOT NULL,
            image_url TEXT NOT NULL, saved_at TEXT NOT NULL,
            PRIMARY KEY(slug,revision),
            FOREIGN KEY(slug,source_digest) REFERENCES snapshots(slug,digest));
    """)
    if "body_html" not in {row[1] for row in db.execute("PRAGMA table_info(drafts)")}:
        db.execute("ALTER TABLE drafts ADD COLUMN body_html TEXT")
        db.commit()
    if "carousel_json" not in {row[1] for row in db.execute("PRAGMA table_info(drafts)")}:
        db.execute("ALTER TABLE drafts ADD COLUMN carousel_json TEXT")
        db.commit()
    media_store.initialize(db)
    return db


def string(value):
    return value if isinstance(value, str) else ""


def import_archive(db, root):
    """Import a consistent local checkout into a separate DB. Fail closed on duplicates."""
    rows = json.loads((root / "archive.json").read_text(encoding="utf-8"))
    if not isinstance(rows, list):
        raise ValueError("archive.json must be a list")
    candidates, skipped, seen = [], [], set()
    for entry in rows:
        if not isinstance(entry, dict):
            raise ValueError("Archive entry is not an object")
        slug = string(entry.get("slug"))
        if not SLUG.fullmatch(slug):
            raise ValueError("Invalid archive slug")
        if slug in seen:
            raise ValueError("Duplicate archive slug: " + slug)
        seen.add(slug)
        path = root / "articles" / (slug + ".html")
        if not path.is_file():
            skipped.append((slug, "missing page"))
            continue
        if not path.resolve().is_relative_to(root.resolve()):
            raise ValueError("Article path escapes checkout")
        source = path.read_bytes()
        markup = source.decode("utf-8")
        parser = BodyParser()
        parser.feed(editorial_html(markup))
        parser.close()
        if not parser.found or not parser.body:
            skipped.append((slug, "no readable article body"))
            continue
        metadata = json.dumps(entry, ensure_ascii=False, sort_keys=True)
        digest = hashlib.sha256(metadata.encode("utf-8") + b"\0" + source).hexdigest()
        candidates.append((slug, digest, markup, metadata, parser.body, entry))
    if not candidates:
        raise ValueError("No usable archived articles; database left unchanged")
    with db:
        db.execute("UPDATE catalog SET present=0")
        for slug, digest, markup, metadata, body, entry in candidates:
            db.execute("INSERT OR IGNORE INTO snapshots VALUES (?,?,?,?,?)",
                       (slug, digest, markup, metadata, body))
            db.execute("""INSERT INTO catalog VALUES (?,?,?,?,?,?,?,1)
                         ON CONFLICT(slug) DO UPDATE SET digest=excluded.digest,
                         headline=excluded.headline, teaser=excluded.teaser,
                         image_url=excluded.image_url, published=excluded.published,
                         category=excluded.category, present=1""",
                       (slug, digest, string(entry.get("headline")), string(entry.get("teaser")),
                        string(entry.get("image_url")), string(entry.get("date")),
                        string(entry.get("category_label") or entry.get("category_key"))))
    return len(candidates), skipped


def get_article(db, slug):
    return db.execute("""SELECT catalog.*, snapshots.body, snapshots.metadata, snapshots.source_html
                         FROM catalog JOIN snapshots USING(slug,digest)
                         WHERE slug=?""", (slug,)).fetchone()


def latest(db, slug):
    return db.execute("SELECT * FROM drafts WHERE slug=? ORDER BY revision DESC LIMIT 1", (slug,)).fetchone()


def image_reference(value):
    """Validate a draft image reference, not its existence or publication rights."""
    if not isinstance(value, str) or not value or len(value) > 4096:
        raise ValueError("Enter a complete image URL (HTTP or HTTPS)")
    if any(ord(ch) < 33 or ord(ch) == 127 for ch in value) or "\\" in value:
        raise ValueError("Image URL contains an invalid character")
    if value.startswith("tct-media:"):
        if not media_store.digest_of_reference(value):
            raise ValueError("Choose a valid local media asset")
        return value
    if value.startswith("/images/"):
        value = "https://treasurecoast.today" + value
    try:
        parts = urlsplit(value)
        if parts.scheme not in ("https", "http") or not parts.hostname or parts.username or parts.password:
            raise ValueError
        _ = parts.port
    except ValueError:
        raise ValueError("Enter an HTTP/HTTPS image URL or a TCT /images/ path") from None
    return value


def normalize_gallery(raw, validate=False):
    """Keep order, caption, alt, credit and unrecognized source fields."""
    if not isinstance(raw, list) or (validate and len(raw) > MAX_SLIDES):
        raise ValueError(f"Carousel must contain a list of up to {MAX_SLIDES} photos")
    result = []
    for item in raw:
        if isinstance(item, str):
            item = {"url": item}
        if not isinstance(item, dict) or not isinstance(item.get("url"), str) or not item["url"]:
            raise ValueError("A carousel photo has an unsupported or missing URL")
        photo = dict(item)
        if validate:
            photo["url"] = image_reference(photo["url"])
            for field, limit in (("alt", 600), ("caption", 2000), ("credit", 500)):
                if field in photo and (not isinstance(photo[field], str) or len(photo[field]) > limit):
                    raise ValueError(f"Photo {field} exceeds its text limit")
        result.append(photo)
    return result


def update_gallery(previous, requested):
    """Retain server-observed metadata for the same asset, never transplant hashes."""
    checked=normalize_gallery(requested, validate=True)
    available=list(previous)
    result=[]
    for photo in checked:
        # Prefer exact source objects when duplicate URLs have different captions.
        index=next((i for i,old in enumerate(available) if old==photo), None)
        if index is None:
            index=next((i for i,old in enumerate(available) if old["url"]==photo["url"]),None)
        prior=available.pop(index) if index is not None else {}
        result.append({**prior, **{k:v for k,v in photo.items() if k in ("url","alt","caption","credit")}})
    return result


def source_gallery(article):
    """Prefer the archive's explicit gallery, and also inspect the rendered page."""
    from content_contract import ArticlePage
    raw = json.loads(article["metadata"]).get("carousel_images")
    observed = []
    parsed=ArticlePage(article["source_html"])
    if parsed.hero_carousel or len(parsed.hero_images)>1:
        observed = [{"url": image["src"], **({"alt": image["alt"]} if "alt" in image else {})}
                    for image in parsed.hero_images if image.get("src")]
    if raw is None or raw == []:
        return observed, ("Gallery recovered from the rendered article; archive has no gallery list."
                          if observed else "")
    gallery = normalize_gallery(raw)
    warning = ("Archive and rendered galleries differ. Review the photos before any future publication."
               if observed and [p["url"] for p in gallery] != [p["url"] for p in observed] else "")
    return gallery, warning


def draft_gallery(article, draft):
    gallery, warning = source_gallery(article)
    if draft and draft["carousel_json"] is not None:
        gallery = normalize_gallery(json.loads(draft["carousel_json"]))
    return gallery, warning


def source_single_photo(article):
    """Recover ordinary source photo metadata, without turning copy edits into media edits."""
    from content_contract import ArticlePage
    from stage_publish import FIGURE, attr, opener
    parsed=ArticlePage(article["source_html"])
    if parsed.hero_carousel or len(parsed.hero_images)!=1:
        return None
    image=parsed.hero_images[0]; ref=image.get("src")
    meta=json.loads(article["metadata"])
    if not ref:
        return None
    if ref!=article["image_url"]:
        variants=(meta.get("source_image_url"),meta.get("hosted_image_url"))
        if ref not in variants or article["image_url"] not in variants or not re.fullmatch(r"[a-f0-9]{64}",str(meta.get("image_sha256",""))):
            return None
    try:
        if image_reference(ref)!=ref or urlsplit(ref).scheme!="https":
            return None
    except ValueError:
        return None
    figures=[m.group() for m in FIGURE.finditer(article["source_html"]) if "article-hero-image" in (attr(opener(m.group()),"class") or "").split()]
    if len(figures)!=1:
        return None
    caps=re.findall(r"<figcaption\b[^>]*>(.*?)</figcaption\s*>",figures[0],re.I|re.S)
    if len(caps)>1 or any(re.search(r"<[^>]+>",c) for c in caps):
        return None
    credit=meta.get("image_credit") or ""
    if not isinstance(credit,str):
        return None
    caption=""
    if caps:
        cap=html.unescape(caps[0]).strip()
        tag=re.search(r"<figcaption\b[^>]*>",figures[0],re.I)
        classes=(attr(tag.group(),"class") or "").split()
        if set(classes)&{"img-credit","photo-credit"}:
            credit=re.sub(r"^(?:Photo|Image)(?: credit)?:\s*","",cap,flags=re.I)
        elif "article-carousel-caption" in classes and " — Photo: " in cap:
            caption,credit=cap.rsplit(" — Photo: ",1)
        elif "article-carousel-caption" in classes and cap.startswith("Photo: "):
            credit=cap[len("Photo: "):]
        else:
            caption=cap
    return {"url":ref,"alt":image.get("alt") or "","caption":caption,"credit":credit}


def media_review_issue(article,draft):
    """Require the saved replacement metadata, not input at approval time."""
    original,_=source_gallery(article)
    gallery,_=draft_gallery(article,draft)
    changed=draft["image_url"]!=article["image_url"]
    if changed and not gallery:
        return "Open the article editor, enter alternative text for the replacement photo, and save the draft before reviewing."
    single=source_single_photo(article) if not original and gallery else None
    known={p["url"] for p in original}
    if single: known.add(single["url"])
    for i,photo in enumerate(gallery):
        if (photo["url"] not in known or (i==0 and changed)) and not str(photo.get("alt","")).strip():
            return f"Photo {i+1} needs alternative text. Open the article editor, complete its photo details, and save the draft."
    return ""


def save_draft(db, slug, expected_revision, source_digest, values, *, verify_references=None):
    if not all(isinstance(values.get(key), str) for key in FIELDS):
        raise ValueError("All draft fields must be text")
    if not values["headline"].strip() or not values["body"].strip():
        raise ValueError("Headline and article body are required")
    rich = values.get("body_html")
    if rich is not None:
        if not isinstance(rich, str):
            raise ValueError("Formatted body must be text")
        rich = sanitize(rich)
        plain = text_from_html(rich)
        if not plain.strip():
            raise ValueError("Article body is required")
        values = dict(values, body=plain)
    with db:
        db.execute("BEGIN IMMEDIATE")
        article = get_article(db, slug)
        current = latest(db, slug)
        if not article or not article["present"] or article["digest"] != source_digest:
            raise ValueError("Published source changed or disappeared; review the current source before editing")
        if current and current["source_digest"] != source_digest:
            raise ValueError("Older draft is based on an outdated source; keep it for manual reconciliation")
        if expected_revision != (current["revision"] if current else 0):
            raise ValueError("Draft changed since you opened it; reload to avoid overwriting")
        previous_featured = (current or article)["image_url"]
        gallery_json = current["carousel_json"] if current else None
        if "carousel" in values:
            previous_gallery, _ = draft_gallery(article, current)
            requested = normalize_gallery(values["carousel"])
            # Untouched legacy URLs, mirror pairs and metadata are preserved exactly.
            implicit = (source_single_photo(article) if not previous_gallery and requested
                        and previous_featured==article["image_url"] else None)
            baseline = previous_gallery or ([implicit] if implicit else [])
            gallery = update_gallery(baseline,requested) if requested != baseline else baseline
            if implicit and gallery==[implicit] and values["image_url"]==previous_featured:
                gallery=previous_gallery
            featured = values["image_url"]
            if featured != previous_featured:
                featured = image_reference(featured) if featured else ""
                values = dict(values, image_url=featured)
            first = gallery[0]["url"] if gallery else ""
            old_first = baseline[0]["url"] if baseline else ""
            if gallery and (first != old_first or featured != previous_featured) and first != featured:
                raise ValueError("The first carousel photo must match the newly selected featured image")
            if gallery != previous_gallery:
                gallery_json = json.dumps(gallery, ensure_ascii=False, separators=(",", ":"))
        elif values["image_url"] != previous_featured:
            existing, _ = draft_gallery(article, current)
            if existing:
                raise ValueError("Use the gallery editor to change the featured photo of a carousel")
            values = dict(values, image_url=image_reference(values["image_url"]) if values["image_url"] else "")
        ref_check=verify_references or (lambda refs:media_store.require_references(db,refs))
        ref_check([values["image_url"],*(
            [photo["url"] for photo in json.loads(gallery_json)] if gallery_json is not None else [])])
        db.execute("""INSERT INTO drafts (slug,revision,source_digest,headline,teaser,body,image_url,saved_at,body_html,carousel_json) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                   (slug, expected_revision + 1, source_digest, *(values[key] for key in FIELDS),
                    datetime.now(timezone.utc).isoformat(), rich, gallery_json))


def esc(value):
    return html.escape(str(value), quote=True)


class RichParser(HTMLParser):
    """Allow only editorial markup; never copy event handlers, styles or scripts."""
    allowed = {"p", "div", "br", "h2", "h3", "h4", "strong", "b", "em", "i", "u", "s",
               "blockquote", "ul", "ol", "li", "a", "hr", "sub", "sup", "code", "pre"}
    dangerous = {"script", "style", "iframe", "object", "template", "svg", "math", "noscript"}
    void = {"br", "hr"}

    def __init__(self, extract=False):
        super().__init__(convert_charrefs=True)
        self.extract = extract
        self.depth = 0
        self.found = False
        self.skip = []
        self.stack = []
        self.output = []

    def handle_starttag(self, tag, attrs):
        props = dict(attrs)
        if self.extract:
            if not self.found and tag == "div" and "article-body" in (props.get("class") or "").split():
                self.found = True
                self.depth = 1
                return
            if not self.depth:
                return
            if tag == "div":
                self.depth += 1
        if self.skip or tag in self.dangerous:
            if tag in self.dangerous:
                self.skip.append(tag)
            return
        if tag not in self.allowed:
            return
        name = tag
        if tag == "p":
            classes = (props.get("class") or "").split()
            if "article-section" in classes:
                name = "h2"
            elif "article-subhead" in classes:
                name = "h3"
        attr = ""
        if tag == "a":
            href = safe_link(props.get("href") or "")
            if href:
                attr = ' href="'+esc(href)+'" rel="noopener noreferrer"'
        self.output.append("<"+name+attr+">")
        if name not in self.void:
            self.stack.append((tag, name))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.void:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self.extract:
            if not self.depth:
                return
            if tag == "div":
                self.depth -= 1
                if not self.depth:
                    self.close_stack()
                    return
        if self.skip:
            if tag == self.skip[-1]:
                self.skip.pop()
            return
        for index in range(len(self.stack)-1, -1, -1):
            if self.stack[index][0] == tag:
                while len(self.stack) > index:
                    self.output.append("</"+self.stack.pop()[1]+">")
                break

    def handle_data(self, data):
        if (not self.extract or self.depth) and not self.skip:
            self.output.append(esc(data))

    def close_stack(self):
        while self.stack:
            self.output.append("</"+self.stack.pop()[1]+">")

    def result(self):
        self.close()
        self.close_stack()
        return "".join(self.output)


def safe_link(href):
    href = href.strip()
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in href) or "\\" in href:
        return ""
    try:
        parts = urlsplit(href)
    except ValueError:
        return ""
    if parts.scheme in ("http", "https") and parts.hostname:
        return href
    if parts.scheme == "mailto" and parts.path:
        return href
    if href.startswith("/") and not href.startswith("//"):
        return "https://treasurecoast.today"+href
    if href.startswith("#"):
        return href
    return ""


def sanitize(markup, extract=False):
    parser = RichParser(extract)
    parser.feed(editorial_html(markup) if extract else markup)
    return parser.result()


def editorial_draft_html(article, draft):
    """Remove a unique exact flattened renderer card from legacy rich drafts."""
    if draft["body_html"] is None:
        return plain_html(draft["body"])
    rich = sanitize(draft["body_html"])
    for block in inline_blocks(article["source_html"]):
        legacy = sanitize(block)
        if legacy and rich.count(legacy) == 1:
            rich = rich.replace(legacy, "", 1)
    return rich


def editorial_body_changed(article, draft):
    if draft["body_html"] is None:
        return draft["body"] != article["body"]
    source = sanitize(article["source_html"], extract=True) or plain_html(article["body"])
    return not equivalent_rich(editorial_draft_html(article, draft), source)


def text_from_html(markup):
    parser = BodyParser()
    parser.feed('<div class="article-body">'+editorial_html(markup)+'</div>')
    parser.close()
    return parser.body


def plain_html(body):
    return "".join("<p>"+esc(part).replace("\n","<br>")+"</p>" for part in body.split("\n\n") if part.strip())


STYLE = """
#draft-recovery button[hidden]{display:none!important}

:root{color-scheme:light;--ink:#202c39;--nav:#223649;--blue:#284e69;--muted:#667584;--line:#e0e5e9;--bg:#f4f6f8;--white:#fff;--coral:#b95445}
*{box-sizing:border-box}body{margin:0;font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;color:var(--ink);background:var(--bg)}
a{color:var(--blue);text-decoration:none}a:hover{text-decoration:underline}button,input,textarea{font:inherit}button{cursor:pointer}
.shell{display:grid;grid-template-columns:238px minmax(0,1fr);min-height:100vh}.sidebar{background:var(--nav);color:#e5edf4;padding:25px 16px;position:sticky;top:0;height:100vh}
.brand{font:bold 25px/1.08 Georgia,serif;color:#fff;display:block;padding:0 12px 24px;border-bottom:1px solid #ffffff28}.brand span{font:500 12px system-ui;color:#c2d0dd;display:block;margin-top:7px;letter-spacing:.08em;text-transform:uppercase}
.nav-label{color:#b5c3cf;text-transform:uppercase;font-size:10px;letter-spacing:.12em;margin:26px 12px 8px}.nav-item{display:flex;gap:12px;align-items:center;padding:12px;border-radius:6px;color:#e8eef4;margin:3px 0;font-weight:550}.nav-item:hover,.nav-item.active{background:#36546b;text-decoration:none}.nav-icon{font-size:18px;width:22px;text-align:center}.sidebar-note{position:absolute;bottom:22px;left:28px;right:20px;font-size:12px;color:#cad6df;line-height:1.6}.sidebar-note strong{color:white;display:block}
.workspace{min-width:0}.topbar{height:66px;background:#fff;border-bottom:1px solid var(--line);padding:0 30px;display:flex;align-items:center;justify-content:space-between;gap:16px}.topbar .crumb{font-weight:650}.local{background:#fff4e6;color:#835a26;padding:5px 10px;border-radius:4px;font-size:12px;font-weight:650}
main{padding:28px 30px;max-width:1420px;margin:auto}h1{font:700 32px/1.15 Georgia,serif;margin:0 0 8px}h2{font:700 22px Georgia,serif;margin:0 0 14px}h3{font:700 16px system-ui;margin:0 0 12px}.muted,small{color:var(--muted)}.heading{display:flex;justify-content:space-between;align-items:end;gap:15px;margin-bottom:24px}.heading p{margin:0}.cards{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:16px;margin-bottom:25px}.card,.panel{background:#fff;border:1px solid var(--line);border-radius:8px;box-shadow:0 2px 7px #15233408}.card{padding:20px}.card .number{font:700 32px Georgia,serif;margin:8px 0}.card .label{font-weight:600;color:var(--muted)}.panel{padding:20px;margin-bottom:18px}
.overview-grid{display:grid;grid-template-columns:minmax(0,2fr) minmax(0,1fr);gap:18px}.section-head{display:flex;align-items:center;justify-content:space-between;margin-bottom:12px}.section-head h2{margin:0}.article-row{display:block;border-top:1px solid var(--line);padding:12px 0}.article-row strong{font-weight:650;display:block}.article-row small{display:block;margin-top:4px}
.table-wrap{overflow:auto;background:#fff;border:1px solid var(--line);border-radius:8px}.table{width:100%;border-collapse:collapse;text-align:left}.table th{background:#f9fafb;color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.025em;padding:12px 16px;border-bottom:1px solid var(--line)}.table td{padding:14px 16px;border-bottom:1px solid var(--line);vertical-align:middle}.table tr:last-child td{border-bottom:0}.table tr:hover td{background:#f7fafc}.headline{font-weight:650;color:var(--ink)}.headline:hover{color:var(--blue)}.nowrap{white-space:nowrap}.badge{display:inline-block;background:#e7f3eb;color:#25613e;font-size:11px;font-weight:650;padding:4px 8px;border-radius:4px;white-space:nowrap}.badge.draft{background:#e8eef8;color:#35567a}.badge.warn{background:#fef0dd;color:#8e5b1c}
.search{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:16px}.search input{flex:1;min-width:180px}.input,input,textarea{box-sizing:border-box;border:1px solid #cbd3da;border-radius:5px;padding:10px 12px;background:#fff;color:var(--ink);font:inherit}.input:focus,input:focus,textarea:focus{outline:2px solid #7297b5;outline-offset:1px}.button,button{border:1px solid var(--blue);background:var(--blue);color:#fff;border-radius:5px;padding:10px 16px;font-weight:600;display:inline-block;text-decoration:none}.button:hover,button:hover{background:#1d4059;text-decoration:none}.secondary{color:var(--blue);background:white;border:1px solid #cbd3da}.secondary:hover{background:#eaf0f4}.pagination{display:flex;justify-content:flex-end;gap:12px;align-items:center;margin-top:15px}.empty{padding:26px;color:var(--muted)}
.editor-grid{display:grid;grid-template-columns:minmax(0,1fr) 280px;gap:20px;align-items:start}.editor-card{background:white;border:1px solid var(--line);border-radius:8px;overflow:hidden}.editor-field{padding:20px 24px;border-bottom:1px solid var(--line)}label{display:block;font-weight:650;margin-bottom:8px;font-size:13px}.editor-field input,.editor-field textarea,.metadata input{width:100%;resize:vertical}.headline-input{font:700 29px/1.2 Georgia,serif;border:0;background:#fff;width:100%;padding:5px 0}.toolbar{position:sticky;top:0;display:flex;flex-wrap:wrap;gap:3px;padding:8px 14px;background:#f8fafb;border-top:1px solid var(--line);border-bottom:1px solid var(--line);z-index:1}.toolbar button{color:var(--ink);background:transparent;border:1px solid transparent;padding:5px 8px;min-width:30px;border-radius:4px;font-size:14px;line-height:1.4}.toolbar button:hover{background:#e8eef4;border-color:#ced9e2}.toolbar button[aria-pressed=true]{background:#dbe8f3;border-color:#a1bdd2}.toolbar .sep{width:1px;background:#d4dce2;margin:4px}.rich-editor{min-height:420px;outline:none;padding:24px 30px 40px;font:18px/1.7 Georgia,serif;overflow-wrap:anywhere;color:#263446}.rich-editor:focus{box-shadow:inset 0 0 0 2px #90b0c8}.rich-editor h2{font:700 25px/1.35 Georgia,serif;margin:1.5em 0 .6em}.rich-editor h3{font:700 21px Georgia,serif;margin:1.2em 0 .5em}.rich-editor h4{font:700 18px Georgia,serif}.rich-editor p{margin:0 0 1em}.rich-editor blockquote{border-left:3px solid var(--coral);padding-left:18px;margin:1em 0;color:#46576a}.rich-editor a{text-decoration:underline}.rich-editor ul,.rich-editor ol{padding-left:26px}.rich-editor[contenteditable=false]{background:#fafafa}.metadata label{margin-top:16px}.metadata .detail{padding:9px 0;border-bottom:1px solid var(--line);overflow-wrap:anywhere}.meta-label{font-size:12px;color:var(--muted);display:block}.revision{padding:10px 0;border-bottom:1px solid var(--line)}.revision:last-child{border-bottom:0}.notice{padding:10px 12px;background:#fff4e6;color:#76501e;border:1px solid #f0dfc5;border-radius:5px;margin:12px 0}.notice.success{background:#edf6ef;color:#285b38;border-color:#d5e5d9}.editor-actions{display:flex;gap:8px;align-items:center}.editor-actions button:disabled{opacity:.55;cursor:not-allowed}.category-row{display:flex;justify-content:space-between;padding:10px 0;border-top:1px solid var(--line)}.media-url{font-size:12px;word-break:break-all}.media-url a{text-decoration:underline}
@media(max-width:1000px){.shell{grid-template-columns:190px minmax(0,1fr)}.editor-grid,.overview-grid{grid-template-columns:1fr}.sidebar{padding:20px 12px}main{padding:22px}.topbar{padding:0 22px}.cards{gap:9px}.card{padding:14px}}
@media(max-width:700px){.shell{display:block}.sidebar{height:auto;position:static;padding:12px}.brand{padding:0 8px 10px;font-size:21px}.nav-label,.sidebar-note{display:none}.nav-list{display:flex;overflow:auto}.nav-item{white-space:nowrap;padding:8px;gap:4px}.nav-icon{display:none}.topbar{height:50px;padding:0 14px}main{padding:18px 12px}.heading{align-items:start;flex-direction:column}.cards{grid-template-columns:1fr}.editor-field{padding:16px}.rich-editor{padding:18px}.table th,.table td{padding:9px}.editor-actions{flex-wrap:wrap}}
"""
STYLE += """
.media-editor{background:#f9fbfc}.media-heading{display:flex;justify-content:space-between;align-items:start;gap:12px;margin-bottom:14px}.media-heading h3{margin:0 0 3px}.media-heading p{margin:0}.media-featured,.slide-content{display:grid;grid-template-columns:124px minmax(0,1fr);gap:12px;align-items:start}.media-thumb{width:124px;aspect-ratio:4/3;background:#e9eef2;border:1px solid var(--line);border-radius:6px;display:grid;place-items:center;text-align:center;color:var(--muted);font-size:11px;overflow:hidden}.media-thumb img{width:100%;height:100%;object-fit:cover}.media-editor input{font-size:13px}.media-editor input[readonly]{background:#f3f5f7}.media-helper{font-size:12px;margin:6px 0 0;color:var(--muted);overflow-wrap:anywhere}.media-divider{border-top:1px solid var(--line);margin:18px 0 14px}.media-slides{display:grid;gap:10px}.media-slide{padding:12px;background:#fff;border:1px solid var(--line);border-radius:7px}.slide-header{display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:10px}.slide-name{font-weight:700}.slide-actions{display:flex;flex-wrap:wrap;gap:4px}.slide-actions button,.media-heading button{font-size:12px;padding:5px 8px}.slide-actions button:disabled{opacity:.45;cursor:default}.slide-actions .remove{color:#9e4036}.slide-fields .photo-metadata{margin-top:8px;color:var(--blue);font-size:12px}.slide-fields .photo-metadata label{margin:10px 0 4px;font-size:12px}.slide-fields .photo-metadata textarea{font-size:13px}.media-featured label,.slide-fields>label{margin:0 0 5px}.media-warning{border-left:3px solid #bb8a4c;padding-left:9px;margin:10px 0;color:#735229;font-size:12px}.media-empty{padding:12px;border:1px dashed #cad3db;border-radius:6px;color:var(--muted);background:#fff}
@media(max-width:540px){.media-featured,.slide-content{grid-template-columns:88px minmax(0,1fr)}.media-thumb{width:88px}.slide-header,.media-heading{flex-wrap:wrap}.slide-actions button{padding:5px 6px}}
"""
STYLE += """
.choose-image{margin-top:7px;font-size:12px;padding:5px 10px}.asset-picker{width:min(720px,calc(100vw - 24px));max-height:88vh;border:1px solid var(--line);border-radius:12px;padding:22px;box-shadow:0 12px 50px #182a3c44;color:var(--ink)}.asset-picker::backdrop{background:#20344690}.asset-picker .heading{margin-bottom:18px;align-items:center}.asset-picker h2{margin:0}.upload-panel{padding:16px;border:1px dashed #a7b8c4;background:#f7fafb;border-radius:8px;margin-bottom:15px}.upload-panel input{max-width:100%;background:white;margin:8px 0}.upload-panel p{margin:5px 0;font-size:12px}.picker-grid,.local-assets{display:grid;grid-template-columns:repeat(auto-fill,minmax(130px,1fr));gap:10px}.asset-option{display:flex;flex-direction:column;align-items:stretch;text-align:left;border:1px solid var(--line);border-radius:6px;padding:0;overflow:hidden;background:white;color:var(--ink);font-size:12px;overflow-wrap:anywhere}.asset-option:hover{background:#eaf2f6;color:var(--ink)}.asset-option img,.local-asset img{width:100%;aspect-ratio:4/3;object-fit:cover;display:block;background:#e9eef2}.asset-option span,.local-asset .asset-copy{padding:8px}.local-asset{border:1px solid var(--line);border-radius:7px;overflow:hidden;background:#fff}.local-asset .asset-copy{font-size:12px;overflow-wrap:anywhere}.local-asset .asset-ref{font-size:10px}.picker-status{color:var(--muted);font-size:13px;margin:8px 0;min-height:1.5em}.plan-group details{border-top:1px solid var(--line);padding:8px 0}.plan-group summary{cursor:pointer;font-weight:650}.plan-path{font-size:12px;overflow-wrap:anywhere;margin:4px 0}.plan-link{display:block;text-align:center;margin:13px 0 0}.plan-summary{display:flex;gap:12px;flex-wrap:wrap}.plan-summary .badge{white-space:normal}
"""
EDITOR_JS = """(() => {
 const editor=document.querySelector('#rich-editor'); if(!editor)return;
 const form=document.querySelector('#article-form'), htmlField=document.querySelector('#body_html'), textField=document.querySelector('#body'), toolbar=document.querySelector('#toolbar'), status=document.querySelector('#edit-status'), preview=document.querySelector('#preview');
 const editable=editor.dataset.editable==='true'; let previewing=false, dirty=false;
 const update=()=>{htmlField.value=editor.innerHTML;textField.value=editor.innerText;};
 const change=()=>{update();dirty=true;status.textContent='Unsaved changes';};
 editor.addEventListener('input',change);
 form.querySelectorAll('input:not([type=hidden]),textarea,select').forEach(el=>el.addEventListener('input',change));
 document.addEventListener('selectionchange',()=>{if(!editor.contains(document.getSelection()?.anchorNode))return; toolbar.querySelectorAll('[data-toggle]').forEach(b=>b.setAttribute('aria-pressed',document.queryCommandState(b.dataset.command)?'true':'false'));});
 toolbar.addEventListener('mousedown',e=>{if(e.target.closest('button'))e.preventDefault();});
 toolbar.addEventListener('click',e=>{const b=e.target.closest('button[data-command]');if(!b||!editable||previewing)return; editor.focus();let val=b.dataset.value||null; if(b.dataset.command==='createLink'){val=window.prompt('Link URL (https://, http://, mailto: or /...)');if(!val||!(/^(https?:\\/\\/|mailto:|\\/(?!\\/))/i.test(val.trim())))return;} document.execCommand(b.dataset.command,false,val);change();});
 editor.addEventListener('paste',e=>{if(!editable||previewing)return;e.preventDefault();document.execCommand('insertText',false,e.clipboardData.getData('text/plain'));change();});
 editor.addEventListener('click',e=>{if(e.target.closest('a'))e.preventDefault();});
 preview.addEventListener('click',()=>{previewing=!previewing;editor.contentEditable=String(editable&&!previewing);toolbar.hidden=previewing;toolbar.style.display=previewing?'none':'';preview.textContent=previewing?'Return to editor':'Preview body';});
 form.addEventListener('submit',()=>{update();dirty=false;});
 window.addEventListener('beforeunload',e=>{if(dirty){e.preventDefault();e.returnValue='';}});
 update();
})();"""

# Separate script: editorial controls preserve the raw gallery snapshot and mutate only draft state.
EDITOR_JS += r"""
(() => {
 const field=document.querySelector('#carousel_json'), featured=document.querySelector('#image_url');
 if(!field||!featured)return;
 const list=document.querySelector('#carousel-list'), add=document.querySelector('#add-slide');
 const count=document.querySelector('#carousel-count'), featurePreview=document.querySelector('#featured-preview');
 const status=document.querySelector('#edit-status'), editable=field.dataset.editable==='true';
 const implicit=JSON.parse(field.dataset.implicitPhoto||'null'), sourceCover=field.dataset.sourceCover;
 let items=JSON.parse(field.value), implicitUntouched=false, lastFeatured=featured.value;
 function restorePhotos(photos){
   implicitUntouched=!photos.length&&!!implicit&&featured.value===sourceCover;
   items=implicitUntouched?[{...implicit}]:photos;
   if(!items.length&&featured.value&&featured.value!==sourceCover)
     items=[{url:normalized(featured.value),alt:'',caption:'',credit:''}];
 }
 const make=(tag,cls,text)=>{const el=document.createElement(tag);if(cls)el.className=cls;if(text)el.textContent=text;return el;};
 const normalized=value=>{let v=value.trim();if(v.startsWith('/images/'))v='https://treasurecoast.today'+v;return v;};
 const localRef=/^tct-media:sha256:([a-f0-9]{64})$/;
 function preview(target,raw){
   target.replaceChildren();
   const local=localRef.exec(raw);
   let url;
   try{url=new URL(normalized(raw));}catch{}
   if(!local&&(!url||url.protocol!=='https:'||url.username||url.password||!['treasurecoast.today','images.treasurecoast.today'].includes(url.hostname))){
     target.textContent=raw?'Preview unavailable':'No image';return;
   }
   const img=make('img');img.alt='';img.loading='lazy';img.referrerPolicy='no-referrer';
   img.addEventListener('error',()=>{target.textContent='Image unavailable';},{once:true});
   img.src=local?'/media/asset/'+local[1]:url.href;target.append(img);
 }
 function sync(){
   field.value=JSON.stringify(implicitUntouched?[]:items);lastFeatured=featured.value;
   count.textContent=items.length?items.length+' '+(items.length===1?'photo':'photos'):'No photos';
   add.disabled=!editable||items.length>=30;
 }
 function changed(){implicitUntouched=false;sync();status.textContent='Unsaved changes';featured.dispatchEvent(new Event('input',{bubbles:true}));}
 function setFirst(){
   if(items.length)featured.value=items[0].url;
   preview(featurePreview,featured.value);
 }
 function replaceUrl(photo,url){
   if(photo.url===url)return false;
   for(const key of Object.keys(photo))delete photo[key];
   Object.assign(photo,{url,alt:'',caption:'',credit:''});
   return true;
 }
 function selectFeatured(ref){
   if(ref===lastFeatured){featured.value=ref;return;}
   featured.value=ref;
   if(items.length)replaceUrl(items[0],ref);
   else if(ref)items=[{url:ref,alt:'',caption:'',credit:''}];
   preview(featurePreview,ref);render();changed();list.querySelector("#slide-1-alt")?.focus();
 }
 function button(text,action,disabled,label,cls='secondary'){
   const b=make('button',cls,text);b.type='button';b.disabled=!editable||disabled;
   b.setAttribute('aria-label',label);b.addEventListener('click',action);return b;
 }
 const picker=document.querySelector('#image-picker'), pickerGrid=document.querySelector('#picker-grid');
 const pickerStatus=document.querySelector('#picker-status'), fileInput=document.querySelector('#picker-file');
 const libraryName=picker?.dataset.shared==='true'?'shared':'local';
 const uploadButton=document.querySelector('#picker-upload'), search=document.querySelector('#picker-search');
 const token=document.querySelector('#token')?.value;
 let choose=null,pickerVersion=0;
 function selected(item,version){
   if(version!==pickerVersion||!choose||!picker.open||!localRef.test(item.reference))return;
   const callback=choose;choose=null;picker.close();callback(item.reference);
 }
 async function loadLibrary(version){
   try{
     const response=await fetch('/media/assets?q='+encodeURIComponent(search.value),{credentials:'same-origin'});
     if(!response.ok)throw Error('Could not load the '+libraryName+' library');
     const data=await response.json();if(version!==pickerVersion||!picker.open)return;
     pickerGrid.replaceChildren();
     for(const item of data.assets){
       if(!localRef.test(item.reference))continue;
       const option=make('button','asset-option');option.type='button';
       const img=make('img');img.alt='';img.loading='lazy';img.src='/media/asset/'+localRef.exec(item.reference)[1];
       option.append(img,make('span','',item.filename+' · '+item.width+'×'+item.height));
       option.addEventListener('click',()=>selected(item,version));pickerGrid.append(option);
     }
     pickerStatus.textContent=data.assets.length?'Select a '+libraryName+' upload or add a new one.':'No matching '+libraryName+' images. Upload a new one above.';
   }catch(err){if(version===pickerVersion)pickerStatus.textContent=err.message;}
 }
 function openPicker(callback){
   if(!editable||!picker||!token)return;
   choose=callback;pickerVersion++;search.value='';fileInput.value='';pickerGrid.replaceChildren();
   uploadButton.disabled=true;fileInput.disabled=false;pickerStatus.textContent='Loading '+libraryName+' library…';
   picker.showModal();loadLibrary(pickerVersion);
 }
 if(picker){
   picker.querySelector('#picker-close').addEventListener('click',()=>picker.close());
   picker.addEventListener('close',()=>{pickerVersion++;choose=null;});
   picker.querySelector('#picker-filter').addEventListener('click',()=>loadLibrary(pickerVersion));
   search.addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();loadLibrary(pickerVersion);}});
   fileInput.addEventListener('change',()=>{uploadButton.disabled=!fileInput.files.length;});
   uploadButton.addEventListener('click',async()=>{
     const file=fileInput.files[0], version=pickerVersion;if(!file)return;
     if(file.size>16*1024*1024||!file.size){pickerStatus.textContent='Choose an image up to 16 MB.';return;}
     uploadButton.disabled=true;fileInput.disabled=true;pickerStatus.textContent='Validating and saving '+libraryName+' original…';
     try{
       const response=await fetch('/media/upload',{method:'POST',credentials:'same-origin',
         headers:{'Content-Type':'application/octet-stream','X-TCT-Token':token,'X-TCT-Filename':encodeURIComponent(file.name)},body:file});
       const data=await response.json();if(!response.ok)throw Error(data.error||'Upload failed');
       selected(data.asset,version);
     }catch(err){
       if(version===pickerVersion&&picker.open){pickerStatus.textContent=err.message;fileInput.disabled=false;uploadButton.disabled=false;}
     }
   });
   document.querySelector('#choose-featured').addEventListener('click',()=>openPicker(ref=>{
     selectFeatured(ref);
   }));
 }
 function fieldFor(parent,photo,key,idx,label,multiline=false){
   const id='slide-'+(idx+1)+'-'+key, labelEl=make('label','',label);
   labelEl.htmlFor=id;parent.append(labelEl);
   const el=make(multiline?'textarea':'input');el.id=id;el.value=typeof photo[key]==='string'?photo[key]:'';
   if(multiline)el.rows=2;else el.type='text';el.readOnly=!editable;
   el.maxLength=key==='url'?4096:key==='caption'?2000:key==='alt'?600:500;
   parent.append(el);return el;
 }
 function render(focusIndex=-1){
   list.replaceChildren();
   if(!items.length)list.append(make('div','media-empty','Add photos to create a carousel. The existing featured image will stay first.'));
   items.forEach((photo,i)=>{
     const slide=make('div','media-slide');slide.dataset.slide=String(i+1);
     const head=make('div','slide-header'), actions=make('div','slide-actions');
     head.append(make('span','slide-name',i===0?'Photo 1 · Lead photo':'Photo '+(i+1)),actions);
     function move(to){
       const first=items[0]?.url;
       items.splice(to,0,items.splice(i,1)[0]);
       if(items[0]?.url!==first)setFirst();
       render(to);changed();
     }
     actions.append(button('↑',()=>move(i-1),i===0,'Move photo '+(i+1)+' earlier'),
       button('↓',()=>move(i+1),i===items.length-1,'Move photo '+(i+1)+' later'),
       button('Make first',()=>move(0),i===0,'Make photo '+(i+1)+' first'),
       button('Remove',()=>{
         items.splice(i,1);
         if(i===0&&items.length)setFirst();
         render(Math.min(i,items.length-1));changed();
       },items.length===1,'Remove photo '+(i+1),'secondary remove'));
     slide.append(head);
     const content=make('div','slide-content'), thumb=make('div','media-thumb'), fields=make('div','slide-fields');
     preview(thumb,photo.url);content.append(thumb,fields);slide.append(content);
     const url=fieldFor(fields,photo,'url',i,'Image reference');
     const chooseButton=button('Choose or upload image',()=>openPicker(ref=>{
       if(replaceUrl(photo,ref)){if(i===0)setFirst();render();changed();list.querySelector("#slide-"+(i+1)+"-alt")?.focus();}
     }),false,'Choose or upload photo '+(i+1),'secondary choose-image');
     if(picker)fields.append(chooseButton);
     const details=make('div','photo-metadata');
     for(const [key,label,multiline] of [['alt','Alternative text',false],['caption','Caption (optional)',true],['credit','Photo credit (if applicable)',false]]){
       const input=fieldFor(details,photo,key,i,label,multiline);
       input.addEventListener('input',()=>{photo[key]=input.value;changed();});
     }
     fields.append(details);
     url.addEventListener('change',()=>{
       const next=normalized(url.value);
       url.value=next;
       if(replaceUrl(photo,next)){
         for(const key of ['alt','caption','credit'])fields.querySelector('#slide-'+(i+1)+'-'+key).value='';
         if(i===0)setFirst();
         preview(thumb,photo.url);changed();
       }
     });
     list.append(slide);
   });
   sync();
   if(focusIndex>=0)list.querySelector('#slide-'+(focusIndex+1)+'-url')?.focus();
 }
 featured.addEventListener('change',()=>{
   const value=normalized(featured.value);
   if(implicitUntouched&&value===sourceCover){featured.value=value;return;}
   selectFeatured(value);
 });
 add.addEventListener('click',()=>{
   if(!editable||items.length>=30)return;
   if(!items.length&&featured.value.trim())items.push({url:normalized(featured.value)});
   items.push({url:'',alt:'',caption:'',credit:''});
   render(items.length-1);changed();
 });
 // The change event fires before submit normally; this also handles direct form submissions.
 document.querySelector('#article-form').addEventListener('submit',()=>{sync();});
 document.querySelector('#article-form').addEventListener('tct-restore-gallery',e=>{
   if(!editable||!Array.isArray(e.detail)||e.detail.length>30)return;
   restorePhotos(e.detail.map(x=>typeof x==='string'?{url:x}:{...x}));sync();render();preview(featurePreview,featured.value);
 });
 restorePhotos(items);preview(featurePreview,featured.value);render();
})();
"""


# Tab-scoped recovery is only enabled on authenticated shared edit pages.
EDITOR_JS += r"""
(() => {
 const panel=document.querySelector('#draft-recovery');if(!panel)return;
 const form=document.querySelector('#article-form'),editor=document.querySelector('#rich-editor');
 const restore=document.querySelector('#restore-draft'),download=document.querySelector('#download-recovery'),discard=document.querySelector('#discard-recovery'),status=document.querySelector('#recovery-status');
 const key='tct-newsroom-tab:'+panel.dataset.key;
 const editable=editor?.dataset.editable==='true';
 let backup=null,submission=null,changed=false;
 function load(){try{const raw=sessionStorage.getItem(key);return raw?JSON.parse(raw):null;}catch{return null;}}
 function remove(){try{sessionStorage.removeItem(key);}catch{}backup=null;render();}
 function compatible(b){return editable&&b&&b.fingerprint===panel.dataset.fingerprint&&b.revision===panel.dataset.revision&&!!panel.dataset.fingerprint;}
 function render(){
   restore.hidden=!compatible(backup);download.hidden=!backup;discard.hidden=!backup;
   if(backup)status.textContent=compatible(backup)?'An unsaved copy is available in this tab. Restore it or download it.':'Source or saved revision changed. Download your unsaved copy before reconciling; it will not overwrite the newer article.';
   else status.textContent='Changes can be recovered in this browser tab until saved, discarded or the tab is closed.';
 }
 backup=load();
 if(backup&&panel.dataset.ack&&backup.id===panel.dataset.ack&&backup.submitted){remove();}
 render();
 function capture(submitted=false){
   if(!editable||!form||!changed&&!submitted)return;
   if(backup&&!compatible(backup)){status.textContent='A conflicting recovery copy exists. Download or discard it before replacing it.';return;}
   const vals={};for(const name of ['headline','teaser','body','body_html','image_url','carousel_json']){
     const el=form.elements.namedItem(name);if(el)vals[name]=el.value;
   }
   const id=submission||(submission=Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join(''));
   const data={version:1,id,slug:form.elements.slug.value,revision:panel.dataset.revision,digest:panel.dataset.digest,fingerprint:panel.dataset.fingerprint,values:vals,submitted};
   try{
     const raw=JSON.stringify(data);if(raw.length>1000000)throw Error('too large');
     sessionStorage.setItem(key,raw);backup=data;render();
     if(submitted){let field=form.elements.recovery_id;if(!field){field=document.createElement('input');field.type='hidden';field.name='recovery_id';form.append(field);}field.value=id;}
   }catch{status.textContent='Browser recovery storage is unavailable or full. Copy your changes before leaving.';}
 }
 if(editable&&form){
   form.addEventListener('input',()=>{changed=true;queueMicrotask(()=>capture());});
   form.addEventListener('submit',()=>{changed=true;capture(true);});
 }
 // Never inject HTML taken from browser storage. Reconstruct only the allowed
 // editorial elements and a safe link href in inert parsed markup.
 function cleanHTML(value){
   const parsed=new DOMParser().parseFromString(value||'','text/html'),out=document.createDocumentFragment();
   const allowed=new Set(['P','DIV','BR','H2','H3','H4','STRONG','B','EM','I','U','S','BLOCKQUOTE','UL','OL','LI','A','HR','SUB','SUP','CODE','PRE']);
   const dangerous=new Set(['SCRIPT','STYLE','IFRAME','OBJECT','TEMPLATE','SVG','MATH','NOSCRIPT']);
   function visit(n,target){
     if(n.nodeType===3){target.append(document.createTextNode(n.textContent));return;}
     if(n.nodeType!==1||dangerous.has(n.tagName))return;
     let dest=target;
     if(allowed.has(n.tagName)){
       dest=document.createElement(n.tagName.toLowerCase());
       if(n.tagName==='A'){const href=n.getAttribute('href')||'';if(/^(https?:\/\/|mailto:|\/(?!\/))/i.test(href))dest.setAttribute('href',href);}
       target.append(dest);
     }
     for(const child of n.childNodes)visit(child,dest);
   }
   for(const child of parsed.body.childNodes)visit(child,out);
   return out;
 }
 restore.addEventListener('click',()=>{
   if(!compatible(backup))return;
   if(!confirm('Restore the unsaved copy into the editor? The saved draft is not changed until you save.'))return;
   const v=backup.values||{};
   for(const name of ['headline','teaser','image_url'])if(typeof v[name]==='string'&&form.elements[name])form.elements[name].value=v[name];
   editor.replaceChildren(cleanHTML(v.body_html||''));editor.dispatchEvent(new Event('input',{bubbles:true}));
   try{form.dispatchEvent(new CustomEvent('tct-restore-gallery',{detail:JSON.parse(v.carousel_json||'[]')}));}catch{}
   changed=true;capture();status.textContent='Unsaved copy restored. Review and save when ready.';
 });
 download.addEventListener('click',()=>{
   if(!backup)return;const url=URL.createObjectURL(new Blob([JSON.stringify(backup,null,2)],{type:'application/json'}));
   const link=document.createElement('a');link.href=url;link.download='newsroom-unsaved-draft.json';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
 });
 discard.addEventListener('click',()=>{if(backup&&confirm('Discard only this tab’s unsaved recovery copy?'))remove();});
})();
"""


def page(title, body, active="articles", crumb=None, *, shared=False, session=None, shared_media=False, new_articles=False):
    nav = [("overview", "/", "◫", "Overview"), ("articles", "/articles", "▤", "Articles"),
           ("drafts", "/drafts", "✎", "Drafts"), ("media", "/media", "▧", "Media library"), ("integrity", "/integrity", "✓", "Content integrity")]
    if shared:
        nav=[item for item in nav if item[0]!="integrity" and (item[0]!="media" or shared_media)]
        if new_articles:nav.insert(3,("new-articles","/new-articles","+","New articles"))
    note=('<strong>Shared workspace</strong>Drafts are stored privately. No changes are published.' if shared else '<strong>Local workspace</strong>Drafts are saved on this computer. No edits are published.')
    badge=('<span class="local">Shared preview · '+esc(session["role"].title())+'</span><form action="/logout" method="post" style="margin:0"><input type="hidden" name="token" value="'+esc(session["csrf"])+'"><button class="secondary">Sign out</button></form>' if shared and session else '<span class="local">Local only</span>')
    links = "".join('<a class="nav-item'+(" active" if key==active else "")+'" href="'+url+'"><span class="nav-icon" aria-hidden="true">'+icon+'</span>'+label+'</a>' for key,url,icon,label in nav)
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'+esc(title)+' | TCT Newsroom</title><style>'+STYLE+'</style><script src="/editor.js" defer></script></head><body><div class="shell"><aside class="sidebar"><a class="brand" href="/">Treasure Coast<br>Today<span>Newsroom</span></a><div class="nav-label">Editorial</div><nav class="nav-list">'+links+'</nav><div class="sidebar-note">'+note+'</div></aside><div class="workspace"><header class="topbar"><span class="crumb">'+esc(crumb or title)+'</span>'+badge+'</header><main>'+body+'</main></div></div></body></html>')


def article_link(slug):
    return "/article?"+urlencode({"slug":slug})


def status_badge(row,shared=False):
    if not row["present"]:
        return '<span class="badge warn">Source removed</span>'
    if row["revision"] is not None:
        return '<span class="badge draft">'+("Shared draft" if shared else "Local draft")+'</span>'
    return '<span class="badge">Archived</span>'


def activity_for_metadata(metadata):
    entry=json.loads(metadata)
    if not isinstance(entry,dict):
        raise ValueError("Invalid archived editorial chronology")
    return _archive_editorial_activity(entry)


def activity_sort_value(metadata):
    activity,_=activity_for_metadata(metadata)
    return activity.isoformat(timespec="microseconds") if activity is not None else ""


def update_date(row):
    activity,updated=activity_for_metadata(row["archive_metadata"])
    return activity.astimezone(ZoneInfo("America/New_York")).date().isoformat() if updated else ""


def publication_cell(row):
    updated=update_date(row)
    return (esc(row["published"]) + ('<small class="muted" style="display:block;margin-top:3px"><span class="badge">Updated</span> '+esc(updated)+'</small>' if updated else ""))


def search_normalize(value):
    folded=unicodedata.normalize("NFKD",str(value or "").casefold())
    return "".join(c for c in folded if not unicodedata.combining(c))


def search_terms(query):
    normalized=search_normalize(query).strip()
    # Treat punctuation, spacing, accents and case consistently. Preserve a
    # literal punctuation-only search rather than treating it as an empty query.
    return tuple(dict.fromkeys(re.findall(r"[^\W_]+",normalized))) or ((normalized,) if normalized else ())


def article_query(db, route, q="", offset=0, *, limit=40):
    db.create_function("tct_archive_activity", 1, activity_sort_value, deterministic=True)
    terms=search_terms(q[:200])
    where = " WHERE d.revision IS NOT NULL" if route=="drafts" else " WHERE c.present=1"
    if terms:
        def matches(headline,category,draft_headline):
            fields=search_normalize(" ".join(str(v or "") for v in (headline,category,draft_headline)))
            # Preserve the old partial-match behavior for a single term.
            # Multiword searches require each complete word independently.
            if len(terms)==1:
                return int(terms[0] in fields)
            words=set(re.findall(r"[^\W_]+",fields))
            return int(all(term in words for term in terms))
        db.create_function("tct_article_matches",3,matches,deterministic=True)
        where+=" AND tct_article_matches(c.headline,c.category,d.headline)=1"
    joins = " FROM catalog c JOIN snapshots s ON s.slug=c.slug AND s.digest=c.digest LEFT JOIN drafts d ON d.slug=c.slug AND d.revision=(SELECT MAX(revision) FROM drafts WHERE slug=c.slug)"
    count = db.execute("SELECT COUNT(*)"+joins+where).fetchone()[0]
    order = "d.saved_at DESC,c.slug DESC" if route=="drafts" else "tct_archive_activity(s.metadata) DESC,c.slug DESC"
    rows = db.execute("SELECT c.*,d.revision,d.headline AS draft_headline,d.saved_at,d.source_digest,s.metadata AS archive_metadata"+joins+where+" ORDER BY "+order+" LIMIT ? OFFSET ?",(limit,offset)).fetchall()
    return count,rows


def listing(db, route, params, *, shared=False):
    q = params.get("q",[""])[0][:200]
    try:
        offset=max(0,min(int(params.get("offset",["0"])[0]),100000))
    except ValueError:
        offset=0
    count,rows=article_query(db,route,q,offset)
    title="Drafts" if route=="drafts" else "Articles"
    body='<div class="heading"><div><h1>'+title+'</h1><p class="muted">'+str(count)+' '+(("shared drafts" if shared else "local drafts") if route=="drafts" else "imported archive articles")+'</p></div></div>'
    body+='<form class="search" action="/'+route+'"><input aria-label="Search articles" name="q" placeholder="Search titles or categories" value="'+esc(q)+'"><button>Search</button></form>'
    if not rows:
        return body+'<div class="panel empty">No matching '+title.lower()+'.</div>'
    body+='<div class="table-wrap"><table class="table"><thead><tr><th>Headline</th><th>Category</th><th>Published / updated</th><th>Status</th><th></th></tr></thead><tbody>'
    for r in rows:
        link=esc(article_link(r["slug"]))
        title=esc(r["draft_headline"] or r["headline"])
        body+='<tr><td><a class="headline" href="'+link+'">'+title+'</a></td><td>'+esc(r["category"])+'</td><td class="nowrap">'+publication_cell(r)+'</td><td>'+status_badge(r,shared)+'</td><td><a href="'+link+'" aria-label="Edit '+title+'">Edit →</a></td></tr>'
    body+='</tbody></table></div><div class="pagination">'
    if offset:
        body+='<a class="button secondary" href="/'+route+'?'+esc(urlencode({"q":q,"offset":max(0,offset-40)}))+'">Previous</a>'
    body+='<span class="muted">'+str(offset+1)+'–'+str(min(offset+40,count))+' of '+str(count)+'</span>'
    if offset+40<count:
        body+='<a class="button secondary" href="/'+route+'?'+esc(urlencode({"q":q,"offset":offset+40}))+'">Next</a>'
    return body+'</div>'


def overview(db, *, shared=False):
    count=db.execute("SELECT COUNT(*) FROM catalog WHERE present=1").fetchone()[0]
    drafts=db.execute("SELECT COUNT(DISTINCT slug) FROM drafts").fetchone()[0]
    categories=db.execute("SELECT category,COUNT(*) AS n FROM catalog WHERE present=1 GROUP BY category ORDER BY n DESC").fetchall()
    body='<div class="heading"><div><h1>Editorial overview</h1><p class="muted">Manage your imported archive and '+("shared" if shared else "local")+' editorial drafts.</p></div><a class="button" href="/articles">Browse articles</a></div><div class="cards">'
    for label,n,link,detail in [("Archived articles",count,"/articles","Browse the imported archive"),(("Shared drafts" if shared else "Local drafts"),drafts,"/drafts","Continue editing"),("Article categories",len(categories),"/articles","Search by category")]:
        body+='<a class="card" href="'+link+'"><div class="label">'+label+'</div><div class="number">'+f"{n:,}"+'</div><small>'+detail+' →</small></a>'
    body+='</div><div class="overview-grid"><div><section class="panel"><div class="section-head"><h2>Latest articles</h2><a href="/articles">View all →</a></div>'
    _,latest_rows=article_query(db,"articles",limit=8)
    for r in latest_rows:
        updated=update_date(r)
        date_label=("Updated "+updated+" · Published "+r["published"]) if updated else r["published"]
        body+='<a class="article-row" href="'+esc(article_link(r["slug"]))+'"><strong>'+esc(r["headline"])+'</strong><small>'+esc(r["category"])+' · '+esc(date_label)+'</small></a>'
    body+='</section><section class="panel"><div class="section-head"><h2>Recent drafts</h2><a href="/drafts">View all →</a></div>'
    _,rows=article_query(db,"drafts")
    for r in rows[:5]:
        body+='<a class="article-row" href="'+esc(article_link(r["slug"]))+'"><strong>'+esc(r["draft_headline"])+'</strong><small>Revision '+str(r["revision"])+' · '+esc(r["saved_at"][:10])+'</small></a>'
    if not rows:
        body+='<p class="muted">No saved revisions yet. Open an article to start editing.</p>'
    body+='</section></div><section class="panel"><h2>Categories</h2>'
    for r in categories:
        body+='<a class="category-row" href="/articles?'+esc(urlencode({"q":r["category"]}))+'"><span>'+esc(r["category"] or "Uncategorized")+'</span><strong>'+str(r["n"])+'</strong></a>'
    return body+'</section></div>'


def media_listing(db, params):
    q=params.get("q",[""])[0][:200]
    rows=db.execute("""WITH media AS (
        SELECT slug,published,image_url FROM catalog WHERE present=1
        UNION
        SELECT c.slug,c.published,CASE WHEN j.type='object' THEN json_extract(j.value,'$.url')
               WHEN j.type='text' THEN j.value END
        FROM catalog c JOIN snapshots s USING(slug,digest)
        JOIN json_each(s.metadata,'$.carousel_images') j
        WHERE c.present=1 AND json_type(s.metadata,'$.carousel_images')='array'
    ) SELECT image_url,COUNT(*) AS n,MAX(published) AS recent FROM media
    WHERE typeof(image_url)='text' AND image_url!='' AND instr(lower(image_url),lower(?))>0
    GROUP BY image_url ORDER BY recent DESC,image_url LIMIT 80""",(q,)).fetchall()
    body='<div class="heading"><div><h1>Media library</h1><p class="muted">Local originals plus published article references. Upload or choose images directly in the article editor.</p></div></div><form class="search"><input name="q" aria-label="Search image references and local filenames" placeholder="Search filename or image URL" value="'+esc(q)+'"><button>Search</button></form><section class="panel"><h2>Local uploads</h2>'
    assets=media_store.listing(db,q)
    if not assets:
        body+='<p class="muted">No matching local uploads. Choose or upload an image in any article editor.</p>'
    else:
        body+='<div class="local-assets">'
        for asset in assets:
            body+='<div class="local-asset"><img loading="lazy" alt="" src="'+esc(asset["preview"])+'"><div class="asset-copy"><strong>'+esc(asset["filename"])+'</strong><br><small>'+str(asset["width"])+'×'+str(asset["height"])+' · Local only</small><div class="asset-ref">'+esc(asset["reference"])+'</div></div></div>'
        body+='</div>'
    body+='</section><h2>Published image references</h2><div class="table-wrap"><table class="table"><thead><tr><th>Image reference</th><th>Articles</th><th>Latest use</th></tr></thead><tbody>'
    for r in rows:
        href=safe_link(r["image_url"])
        label=esc(r["image_url"])
        if href:
            label='<a href="'+esc(href)+'" target="_blank" rel="noopener noreferrer">'+label+'</a>'
        body+='<tr><td class="media-url">'+label+'</td><td>'+str(r["n"])+'</td><td>'+esc(r["recent"])+'</td></tr>'
    return body+'</tbody></table></div><p class="muted">Showing up to 80 most recently used matching references.</p>'


def media_editor(article, draft, stale, *, shared=False, shared_media=False):
    value = (draft or article)["image_url"]
    try:
        gallery, warning = draft_gallery(article, draft)
    except (ValueError, TypeError):
        # A malformed legacy gallery is never silently discarded when saving text.
        return ('<section class="editor-field media-editor"><h3>Article media</h3>'
                '<label for="image_url">Featured image URL</label><input name="image_url" id="image_url" readonly value="'+esc(value)+'">'
                '<p class="media-warning">This source has an unsupported gallery record. Media editing is disabled; source metadata is retained.</p></section>')
    meta = json.loads(article["metadata"])
    implicit = source_single_photo(article) if not gallery and value==article["image_url"] else None
    if not gallery and not implicit and value==article["image_url"] and value:
        warning=(warning+" " if warning else "")+"Existing standalone photo details cannot be recovered safely. Choose a verified replacement to enter new details."
    if gallery and value != gallery[0]["url"]:
        variants = {x for x in (meta.get("source_image_url"), meta.get("hosted_image_url")) if isinstance(x,str)}
        message = ("The featured image is a declared hosted/original variant of the first slide. Both references are preserved until you change the lead photo."
                   if {value, gallery[0]["url"]} <= variants and meta.get("image_sha256")
                   else "The current featured URL differs from the first gallery photo. Both are preserved until you choose a new lead photo.")
        warning = (warning+" " if warning else "") + message
    readonly = " readonly" if stale else ""
    body = ('<section class="editor-field media-editor" aria-label="Article media"><div class="media-heading"><div><h3>Article media</h3>'
            '<p class="muted">Featured image and individual photo details</p></div></div>'
            '<div class="media-featured"><div class="media-thumb" id="featured-preview">No preview</div><div>'
            '<label for="image_url">Featured image reference</label><input id="image_url" name="image_url"'+readonly+' value="'+esc(value)+'" placeholder="https://… or /images/…">'
            '<button class="secondary choose-image" id="choose-featured" type="button"'+(" disabled" if stale else "")+'>Choose or upload image</button>'
            '<p class="media-helper">Used for the proposed article cover and downstream cards. A new first slide becomes the featured image.</p></div></div>')
    if not implicit and not gallery and value==article["image_url"] and meta.get("image_credit"):
        body += '<p class="media-helper">Original image credit: '+esc(meta["image_credit"])+'</p>'
    if warning:
        body += '<p class="media-warning">'+esc(warning)+'</p>'
    body += ('<input type="hidden" name="carousel_json" id="carousel_json" data-editable="'+("false" if stale else "true")+'" data-implicit-photo="'+esc(json.dumps(implicit,ensure_ascii=False))+'" data-source-cover="'+esc(article["image_url"])+'" value="'+esc(json.dumps(gallery,ensure_ascii=False))+'">'
             '<div class="media-divider"></div><div class="media-heading"><div><h3>Photos</h3><p class="muted" id="carousel-count">'+str(len(gallery))+' photos</p></div>'
             '<button class="secondary" id="add-slide" type="button"'+(" disabled" if stale else "")+'>+ Add photo</button></div>'
             '<div id="carousel-list" class="media-slides"></div>'
             '<p class="media-helper">Choose a local upload or paste an image reference. Enter each photo’s alternative text, caption and credit here. New and newly promoted photos need alternative text before review. Local originals and TCT-hosted previews load automatically; external references do not. Saving changes the draft, not the website.</p>'
             '<dialog id="image-picker" class="asset-picker"'+(' data-shared="true"' if shared_media else "")+' aria-labelledby="picker-title"><div class="heading"><h2 id="picker-title">Choose an image</h2><button class="secondary" type="button" id="picker-close" aria-label="Close image picker">Close</button></div>'
             '<div class="upload-panel"><label for="picker-file">Upload from this computer</label><input type="file" id="picker-file" accept="image/jpeg,image/png,image/webp"><button type="button" id="picker-upload" disabled>Upload and select</button>'
             '<p class="muted">Still JPEG, PNG or WebP; up to 16 MB. Original is retained privately, with a small preview. Nothing is sent to Bunny or published.</p></div>'
             '<div class="search"><input id="picker-search" aria-label="Search local uploads" placeholder="Search local uploads"><button class="secondary" type="button" id="picker-filter">Search</button></div>'
             '<p id="picker-status" class="picker-status" role="status"></p><div id="picker-grid" class="picker-grid"></div></dialog>'
             '<noscript><p class="media-warning">Enable JavaScript to edit photo order.</p></noscript></section>')
    if shared and not shared_media:
        # The picker reads local SQLite assets; shared originals must have a
        # dedicated private storage backend before they are enabled here.
        body=re.sub(r'<button class="secondary choose-image"[^>]*>.*?</button>','',body,flags=re.S)
        body=re.sub(r'<dialog id="image-picker".*?</dialog>','',body,flags=re.S)
        body=body.replace("Choose a local upload or paste an image reference.","Paste an image reference. Shared uploads are not enabled yet.")
    if shared_media:
        body=body.replace("Choose a local upload or paste an image reference.","Choose a private shared upload or paste an image reference.")
        body=body.replace("Local originals and TCT-hosted previews","Private shared originals and TCT-hosted previews").replace("Search local uploads","Search shared uploads")
        body=body.replace("Original is retained privately, with a small preview. Nothing is sent to Bunny or published.","Original and preview are retained privately in shared storage. Nothing is sent to Bunny or published.")
    return body


def formatting_buttons():
    body=""
    tools=[("formatBlock","p","P","Paragraph"),("formatBlock","h2","H2","Section heading"),("formatBlock","h3","H3","Subheading"),None,("bold","","<b>B</b>","Bold"),("italic","","<i>I</i>","Italic"),("underline","","<u>U</u>","Underline"),None,("insertUnorderedList","","• List","Bulleted list"),("insertOrderedList","","1. List","Numbered list"),("formatBlock","blockquote","❝","Quote"),None,("createLink","","Link","Insert link"),("unlink","","Unlink","Remove link"),("removeFormat","","Clear","Clear formatting"),("undo","","↶","Undo"),("redo","","↷","Redo")]
    for tool in tools:
        if tool is None:
            body+='<span class="sep" aria-hidden="true"></span>'
            continue
        command,value,label,tooltip=tool
        toggle=' data-toggle="true" aria-pressed="false"' if command in ("bold","italic","underline","insertUnorderedList","insertOrderedList") else ""
        body+='<button type="button" data-command="'+command+'" data-value="'+value+'" title="'+tooltip+'" aria-label="'+tooltip+'"'+toggle+'> '+label+' </button>'
    return body


def editor_page(db, slug, token, saved=False, *, shared=False, read_only=False, history=None, shared_media=False):
    article=get_article(db,slug)
    if not article:
        return None
    draft=latest(db,slug)
    source_stale=not article["present"] or (draft and draft["source_digest"]!=article["digest"])
    stale=source_stale or read_only
    values=draft or article
    rich=editorial_draft_html(article,draft) if draft else sanitize(article["source_html"],extract=True)
    if not rich.strip():
        rich=plain_html(values["body"])
    body='<div class="heading"><div><a href="/articles">← All articles</a><h1 style="margin-top:7px">Edit article</h1><p class="muted">'+esc(article["category"])+' · '+esc(article["published"])+'</p></div><div class="editor-actions"><button id="preview" type="button" class="secondary">Preview body</button><button form="article-form"'+(" disabled" if stale else "")+'>Save draft</button></div></div>'
    if read_only:
        body+='<p class="notice">Your newsroom role is read-only.</p>'
    if source_stale:
        body+='<p class="notice">Source changed or disappeared. Saving is blocked until the draft is reconciled.</p>'
    if saved:
        body+='<p class="notice success">'+("Shared draft" if shared else "Local draft")+' saved. The live article has not changed.</p>'
    body+='<form id="article-form" action="/draft" method="post"><div class="editor-grid"><div class="editor-card">'
    for key,value in (("slug",slug),("token",token),("digest",article["digest"]),("revision",draft["revision"] if draft else 0),("body_html",rich),("body",values["body"])):
        body+='<input type="hidden" id="'+key+'" name="'+key+'" value="'+esc(value)+'">'
    body+='<div class="editor-field"><label for="headline">Headline</label><textarea rows="2" class="headline-input" id="headline" name="headline" required'+(" readonly" if stale else "")+'>'+esc(values["headline"])+'</textarea></div><div class="editor-field"><label for="teaser">Teaser</label><textarea rows="3" id="teaser" name="teaser"'+(" readonly" if stale else "")+'>'+esc(values["teaser"])+'</textarea></div>'+media_editor(article,draft,stale,shared=shared,shared_media=shared_media)+'<div class="editor-field" style="padding-bottom:10px"><label style="margin:0">Article body</label></div><div class="toolbar" id="toolbar" role="toolbar" aria-label="Formatting tools">'
    body+=formatting_buttons()
    body+='</div><div id="rich-editor" class="rich-editor" role="textbox" aria-label="Article body" aria-multiline="true" contenteditable="'+("false" if stale else "true")+'" data-editable="'+("false" if stale else "true")+'">'+rich+'</div></div><aside><section class="panel metadata"><h3>Publication details</h3><div class="detail"><span class="meta-label">Status</span>'+(('<span class="badge draft">'+("Shared draft" if shared else "Local draft")+'</span>') if draft else '<span class="badge">Archived</span>')+'</div><div class="detail"><span class="meta-label">Category</span>'+esc(article["category"])+'</div><div class="detail"><span class="meta-label">Published</span>'+esc(article["published"])+'</div><div class="detail"><span class="meta-label">Public article</span><a href="https://treasurecoast.today/articles/'+esc(slug)+'.html" target="_blank" rel="noopener noreferrer">Open live article ↗</a></div></section><section class="panel"><h3>Revision history</h3>'
    revisions=history if history is not None else db.execute("SELECT revision,saved_at FROM drafts WHERE slug=? ORDER BY revision DESC",(slug,)).fetchall()
    for r in revisions:
        body+='<div class="revision"><strong>Revision '+str(r["revision"])+'</strong><br><small>'+esc(r["saved_at"][:19].replace("T"," "))+' UTC</small></div>'
    if not revisions:
        body+='<p class="muted">No saved revisions yet.</p>'
    plan_link=('<a class="button secondary plan-link" href="/preflight?'+esc(urlencode({"slug":slug,"revision":draft["revision"]}))+'">Review saved draft for publication</a>' if draft and not stale else '')
    return body+'</section><section class="panel"><h3>Draft safety</h3><p id="edit-status" class="muted">'+(("Shared" if shared else "Local")+" revision "+str(draft["revision"]) if draft else "No saved edits")+'</p><p class="muted">'+(("Drafts and uploaded images remain private." if shared_media else "Drafts remain private. Shared image uploads are not enabled.") if shared else "Images and edits remain local.")+' Production publishing is disabled.</p>'+plan_link+'</section></aside></div></form>'


def preflight_page(db, root, audit_path, slug, revision, token=None):
    from publish_plan import build_plan
    article=get_article(db,slug)
    draft=latest(db,slug)
    if not article or not draft:
        return '<h1>No saved draft</h1><p>Save an article draft before reviewing publication.</p>'
    back='<a href="'+esc(article_link(slug))+'">← Back to article</a>'
    if str(draft["revision"])!=str(revision):
        return back+'<p class="notice">The saved draft revision changed. Open the latest revision and review again.</p>'
    try:
        original,_=source_gallery(article)
        gallery,warning=draft_gallery(article,draft)
        body_changed=editorial_body_changed(article,draft)
        plan=build_plan(db,root,audit_path,article,draft,original,gallery,body_changed,warning)
    except (ValueError,TypeError,OSError,sqlite3.Error) as err:
        return back+'<h1>Preflight unavailable</h1><p class="notice">'+esc(str(err))+'</p><p>No changes were published.</p>'
    body=(back+'<div class="heading"><div><h1 style="margin-top:10px">Publication preflight</h1><p class="muted">'+esc(draft["headline"])+'</p></div>'
          '<span class="badge warn">Publishing disabled</span></div>'
          '<div class="cards"><div class="card"><div class="label">Saved revision</div><div class="number">'+str(plan["revision"])+'</div></div>'
          '<div class="card"><div class="label">Candidate files referencing this article</div><div class="number">'+str(sum(len(v) for v in plan["references"].values()))+'</div></div>'
          '<div class="card"><div class="label">Files scanned</div><div class="number">'+f'{plan["files_scanned"]:,}'+'</div></div></div>'
          '<div class="overview-grid"><div><section class="panel"><h2>Proposed change</h2><p><strong>'+esc(plan["operation"])+'</strong></p><ul>')
    for item in plan["changes"]:
        body+='<li>'+esc(item)+'</li>'
    if not plan["changes"]:
        body+='<li>No changed editable fields</li>'
    body+='</ul><p class="muted">The existing publication ID, canonical URL, publication date and ranking authority are retained. No AI run or publication is triggered by this review.</p></section>'
    body+='<section class="panel plan-group"><h2>Discovered checkout references</h2><p class="muted">These files contain the canonical route or publication identifier. They are dependency candidates, not proof every file needs a change or that all downstream consumers are covered.</p>'
    for group,paths in plan["references"].items():
        body+='<details><summary>'+esc(group)+' · '+str(len(paths))+'</summary>'
        for path in paths[:100]:
            body+='<p class="plan-path">'+esc(path)+'</p>'
        if len(paths)>100:
            body+='<p class="muted">Showing first 100 references.</p>'
        body+='</details>'
    if not plan["references"]:
        body+='<p class="muted">No candidate references were discovered.</p>'
    if plan["scan_error_count"] or plan["scan_truncated"]:
        body+='<p class="notice">Scan incomplete; publication is blocked.</p>'
    body+='</section><section class="panel"><h2>Required downstream verification</h2><ul>'
    for item in plan["required_surfaces"]:
        body+='<li>'+esc(item)+'</li>'
    body+='</ul></section></div><div><section class="panel"><h2>Publication gates</h2><p><span class="badge warn">'+esc(plan["audit"]["state"].replace("_"," "))+'</span></p>'
    for item in plan["blockers"]:
        body+='<p class="notice">'+esc(item)+'</p>'
    if plan["warnings"]:
        body+='<h3>Review</h3><ul>'
        for item in plan["warnings"]:
            body+='<li>'+esc(item)+'</li>'
        body+='</ul>'
    body+='</section><section class="panel"><h2>Local media</h2>'
    for asset in plan["local_assets"]:
        body+='<div class="local-asset"><img loading="lazy" src="'+esc(asset["preview"])+'" alt=""><div class="asset-copy"><strong>'+esc(asset["filename"])+'</strong><br><small>Verified local original · '+str(asset["width"])+'×'+str(asset["height"])+'</small></div></div>'
    if not plan["local_assets"]:
        body+='<p class="muted">No newly uploaded local originals in this revision.</p>'
    body+='</section>'
    from content_contract import declared_sponsored
    from stage_publish import sponsor_stage_eligible
    sponsored=declared_sponsored(json.loads(article["metadata"]))
    sponsor_exception=sponsored and sponsor_stage_eligible(audit_path,plan["audit"],slug)
    media_changes={"Featured image","Carousel photos or order","Carousel captions, alt text or credits"}
    media_only=bool(plan["changes"]) and set(plan["changes"])<=media_changes
    copy_only=bool(plan["changes"]) and set(plan["changes"])<={"Headline","Teaser","Formatted article body"}
    issue=media_review_issue(article,draft)
    if issue:
        body+='<p class="notice">'+esc(issue)+'</p>'
    if (token and not issue and (copy_only or (media_only and (original or gallery or plan["local_assets"]))) and not warning
        and (plan["audit"].get("article_status")=="candidate" or sponsor_exception)):
        body+='<section class="panel"><h2>Private staging test</h2><p>Render this saved revision in an isolated, non-deployable copy. No public upload or publishing takes place.</p>'
        if sponsor_exception:
            body+='<p>The raw sponsored page has the existing ad loader. Private staging must remove it and verify the sponsor label and ad-free rendering. The production audit remains blocked.</p>'
        body+='<form action="/stage" method="post"><input type="hidden" name="token" value="'+esc(token)+'"><input type="hidden" name="slug" value="'+esc(slug)+'"><input type="hidden" name="revision" value="'+esc(revision)+'">'
        if copy_only:
            body+='<p class="muted">Copy-only stage preserves the original publication and update dates, title-independent metadata, existing photos, and ranking.</p>'
        else:
            body+='<p class="muted">The saved gallery provides photo order, alt text, captions and credits.</p>'
        body+='<button class="button" type="submit">Create private stage</button></form></section>'
    return body+'</div></div>'


def integrity_page(audit_path, params):
    import content_contract
    body='<div class="heading"><div><h1>Content integrity</h1><p class="muted">Read-only migration evidence. No article is approved for publication by this audit.</p></div></div>'
    if not audit_path.is_file():
        return body+'<section class="panel"><h2>No audit yet</h2><p>From the repository folder, stop the local server and run the command below. Restart the server afterwards.</p><p><code>py newsroom/content_contract.py audit</code></p><p class="muted">The audit builds a separate content database outside the website checkout and does not change your draft database.</p></section>'
    try:
        source=sqlite3.connect(audit_path.resolve().as_uri()+"?mode=ro",uri=True,timeout=5)
        source.row_factory=sqlite3.Row
        source.execute("PRAGMA query_only=ON")
        try:
            if source.execute("PRAGMA user_version").fetchone()[0]!=content_contract.VERSION:
                raise ValueError("Unsupported audit database version")
            result=content_contract.report(source)
            run=result["run"]
            stamp=source.execute("SELECT completed_at FROM audit_runs WHERE id=?",(run,)).fetchone()[0]
            filters=params.get("severity",["all"])
            severity=filters[0] if filters[0] in ("all","block","review","info") else "all"
            code=params.get("code",[""])[0][:100]
            try:
                offset=max(0,min(100000,int(params.get("offset",["0"])[0])))
            except ValueError:
                offset=0
            clauses=["run_id=?"]
            values=[run]
            if severity!="all":
                clauses.append("severity=?"); values.append(severity)
            if code:
                clauses.append("code=?"); values.append(code)
            where=" FROM audit_issues WHERE "+" AND ".join(clauses)
            count=source.execute("SELECT COUNT(*)"+where,values).fetchone()[0]
            findings=source.execute("SELECT severity,code,slug,detail"+where+" ORDER BY CASE severity WHEN 'block' THEN 0 WHEN 'review' THEN 1 ELSE 2 END,code,slug LIMIT 60 OFFSET ?",(*values,offset)).fetchall()
        finally:
            source.close()
    except (sqlite3.Error,ValueError) as err:
        return body+'<section class="panel"><h2>Audit unavailable</h2><p>'+esc(err)+'</p><p>Run the content audit again after the source checkout is stable.</p></section>'
    states=result["route_status"]
    if result.get("audit_policy_version")!=content_contract.AUDIT_POLICY_VERSION:
        body+='<p class="notice">This scan uses an older integrity policy. Run a new audit before trusting preflight.</p>'
    body+='<p class="muted">Audit run '+str(run)+' · '+esc(stamp)+' · '+f"{result['files_snapshotted']:,} source files captured"+'</p><div class="cards">'
    for label,value,detail in [("Archive rows",result["archive_rows"],"Including aliases and retained records"),("Candidate articles",states.get("candidate",0),"Not yet approved for production"),("Blocking findings",result["blocks"],"Requires reconciliation")]:
        body+='<div class="card"><div class="label">'+label+'</div><div class="number">'+f"{value:,}"+'</div><small>'+detail+'</small></div>'
    body+='</div><section class="panel"><h2>Route classification</h2>'
    for key in ("candidate","review","blocked","quarantined","redirect","retired"):
        body+='<div class="category-row"><span>'+esc(key.title())+'</span><strong>'+str(states.get(key,0))+'</strong></div>'
    body+='<p class="muted">Quarantined records retain their original history but cannot be recovered or published through the newsroom. Other blockers remain enforced.</p></section><section class="panel"><h2>Finding groups</h2>'
    if not result["issues"]:
        body+='<p class="muted">No findings from the checks implemented so far. Other migration gates still apply.</p>'
    for group in result["issues"]:
        link="/integrity?"+urlencode({"severity":group["severity"],"code":group["code"]})
        body+='<a class="category-row" href="'+esc(link)+'"><span><span class="badge '+("warn" if group["severity"]=="block" else "draft" if group["severity"]=="review" else "")+'">'+esc(group["severity"].upper())+'</span> '+esc(group["code"].replace("_"," "))+'</span><strong>'+str(group["count"])+'</strong></a>'
    body+='</section><div class="section-head"><h2>Findings'+(": "+esc(code.replace("_"," ")) if code else "")+'</h2><a href="/integrity">Clear filters</a></div><div class="editor-actions" style="margin-bottom:12px">'
    for option in ("all","block","review","info"):
        tail={"severity":option}
        if code:
            tail["code"]=code
        body+='<a class="button'+(" secondary" if option!=severity else "")+'" href="/integrity?'+esc(urlencode(tail))+'">'+option.title()+'</a>'
    body+='</div><div class="table-wrap"><table class="table"><thead><tr><th>Severity</th><th>Finding</th><th>Article / route</th><th>Detail</th></tr></thead><tbody>'
    for finding in findings:
        slug=finding["slug"]
        body+='<tr><td><span class="badge '+("warn" if finding["severity"]=="block" else "draft" if finding["severity"]=="review" else "")+'">'+esc(finding["severity"].upper())+'</span></td><td>'+esc(finding["code"].replace("_"," "))+'</td><td style="overflow-wrap:anywhere">'+esc(slug or "Source manifest")+'</td><td>'+esc(finding["detail"])+'</td></tr>'
    body+='</tbody></table></div>'
    if not findings:
        body+='<p class="muted">No matching findings.</p>'
    else:
        body+='<div class="pagination">'
        tail={"severity":severity,"code":code}
        if offset:
            body+='<a class="button secondary" href="/integrity?'+esc(urlencode(dict(tail,offset=max(0,offset-60))))+'">Previous</a>'
        body+='<span class="muted">'+str(offset+1)+'–'+str(min(offset+60,count))+' of '+str(count)+'</span>'
        if offset+60<count:
            body+='<a class="button secondary" href="/integrity?'+esc(urlencode(dict(tail,offset=offset+60)))+'">Next</a>'
        body+='</div>'
    return body


def run_server(db_path,port,audit_path=None,root=None):
    if audit_path is None:
        audit_path=DEFAULT_DB.with_name("content-contract.sqlite3")
    if root is None:
        root=Path(__file__).resolve().parents[1]
    token=secrets.token_urlsafe(32)
    origin=f"http://127.0.0.1:{port}"

    class Handler(BaseHTTPRequestHandler):
        timeout=20
        def setup(self):
            super().setup()
            self.db=sqlite3.connect(db_path,timeout=15)
            self.db.row_factory=sqlite3.Row
            self.db.execute("PRAGMA foreign_keys=ON")
        def finish(self):
            try:
                super().finish()
            finally:
                self.db.close()
        def response(self,payload,kind,status=200):
            self.send_response(status)
            self.send_header("Content-Type",kind)
            self.send_header("Content-Length",str(len(payload)))
            self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("Content-Security-Policy","default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; img-src 'self' https://treasurecoast.today https://images.treasurecoast.today; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(payload)
        def send_page(self,title,body,active="articles",status=200):
            self.response(page(title,body,active).encode("utf-8"),"text/html; charset=utf-8",status)
        def send_json(self,payload,status=200):
            self.response(json.dumps(payload,ensure_ascii=False).encode("utf-8"),"application/json; charset=utf-8",status)
        def valid_host(self):
            return self.headers.get("Host")==f"127.0.0.1:{port}"
        def do_GET(self):
            if not self.valid_host():
                self.send_error(403)
                return
            path=urlsplit(self.path)
            params=parse_qs(path.query)
            if path.path=="/editor.js":
                self.response(EDITOR_JS.encode("utf-8"),"text/javascript; charset=utf-8")
            elif path.path=="/":
                self.send_page("Overview",overview(self.db),"overview")
            elif path.path in ("/articles","/drafts"):
                route=path.path[1:]
                self.send_page(route.title(),listing(self.db,route,params),route)
            elif path.path=="/media":
                self.send_page("Media library",media_listing(self.db,params),"media")
            elif path.path=="/media/assets":
                self.send_json({"assets":media_store.listing(self.db,params.get("q",[""])[0])})
            elif path.path.startswith("/media/asset/"):
                saved=media_store.thumbnail(self.db,path.path.removeprefix("/media/asset/"))
                if saved is None:
                    self.send_error(404)
                else:
                    self.response(saved,"image/webp")
            elif path.path=="/preflight":
                self.send_page("Publication preflight",preflight_page(self.db,root,audit_path,
                    params.get("slug",[""])[0],params.get("revision",[""])[0],token))
            elif path.path=="/integrity":
                self.send_page("Content integrity",integrity_page(audit_path,params),"integrity")
            elif path.path=="/article":
                body=editor_page(self.db,params.get("slug",[""])[0],token,params.get("saved")==["1"])
                if body is None:
                    self.send_error(404)
                else:
                    self.send_page("Edit article",body)
            else:
                self.send_error(404)
        def do_POST(self):
            if not self.valid_host() or self.headers.get("Origin")!=origin or self.path not in ("/draft","/media/upload","/stage"):
                self.send_error(403)
                return
            if self.path=="/media/upload":
                supplied=self.headers.get("X-TCT-Token","")
                if not secrets.compare_digest(supplied.encode("utf-8"),token.encode("utf-8")):
                    self.send_json({"error":"Invalid local upload token"},403)
                    return
                try:
                    if self.headers.get("Content-Type")!="application/octet-stream" or self.headers.get("Transfer-Encoding"):
                        raise ValueError("Upload must contain a single raw image")
                    lengths=self.headers.get_all("Content-Length",[])
                    if len(lengths)!=1 or not 0<int(lengths[0])<=media_store.MAX_FILE_BYTES:
                        raise ValueError("Choose an image no larger than 16 MB")
                    length=int(lengths[0])
                    data=self.rfile.read(length)
                    if len(data)!=length:
                        raise ValueError("Upload was incomplete")
                    asset=media_store.upload(self.db,data,unquote(self.headers.get("X-TCT-Filename","")))
                    self.send_json({"asset":asset},201)
                except (ValueError,OSError,sqlite3.Error) as err:
                    self.send_json({"error":str(err)},400)
                return
            try:
                size=int(self.headers.get("Content-Length","0"))
                if not 0<size<=LIMIT:
                    raise ValueError("Draft request exceeds size limit")
                params=parse_qs(self.rfile.read(size).decode("utf-8"),keep_blank_values=True)
                if not secrets.compare_digest(params.get("token",[""])[0],token):
                    self.send_error(403)
                    return
                slug=params["slug"][0]
                if self.path=="/stage":
                    from stage_publish import stage_revision
                    revision=int(params["revision"][0])
                    if not SLUG.fullmatch(slug) or revision<1:
                        raise ValueError("Invalid stage revision")
                    dest=Path(db_path).resolve().parent/"stages"/(slug+"-r"+str(revision)+"-"+secrets.token_hex(6))
                    article=get_article(self.db,slug); draft=latest(self.db,slug)
                    if not article or not draft:raise ValueError("No saved article revision")
                    issue=media_review_issue(article,draft)
                    if issue:raise ValueError(issue)
                    manifest=stage_revision(self.db,root,audit_path,slug,revision,dest)
                    body='<h1>Private stage created</h1><p>No changes were published. New staged assets, if any, use reserved, non-public URLs. Retained photos keep their existing URLs.</p><div class="cards"><div class="card"><div class="label">Verified staged files</div><div class="number">'+str(len(manifest["files"]))+'</div></div><div class="card"><div class="label">Files scanned</div><div class="number">'+str(manifest["files_scanned"])+'</div></div></div><section class="panel"><h2>Stage directory</h2><p><code>'+esc(dest)+'</code></p><p>Original and rendered bytes, checksums and unresolved references are recorded in the manifest. Review the private files before any future production publication.</p><p>Rollback: <code>py newsroom/stage_publish.py rollback "'+esc(dest)+'"</code></p></section><a class="button secondary" href="'+esc(article_link(slug))+'">Return to article</a>'
                    self.send_page("Private stage created",body)
                    return
                values={k:params[k][0] for k in FIELDS}
                values["body_html"]=params["body_html"][0]
                if "carousel_json" in params:
                    values["carousel"]=json.loads(params["carousel_json"][0])
                save_draft(self.db,slug,int(params["revision"][0]),params["digest"][0],values)
            except (KeyError,ValueError,OSError,sqlite3.Error) as err:
                if self.path=="/stage":
                    self.send_page("Stage not created",'<h1>Stage not created</h1><p>'+esc(err)+'</p><p>No changes were published.</p>',status=409)
                    return
                self.send_page("Draft not saved",'<h1>Draft not saved</h1><p>'+esc(err)+'</p><p>Use your browser back button to recover your input.</p>',status=409)
                return
            self.send_response(303)
            self.send_header("Location",article_link(slug)+"&saved=1")
            self.end_headers()
    print("Local draft workspace:",origin,flush=True)
    with ThreadingHTTPServer(("127.0.0.1",port),Handler) as server:
        server.serve_forever()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    cli.add_argument("--db", type=Path, default=DEFAULT_DB)
    cli.add_argument("--audit-db", type=Path, default=DEFAULT_DB.with_name("content-contract.sqlite3"))
    sub = cli.add_subparsers(dest="command", required=True)
    sub.add_parser("import")
    serve = sub.add_parser("serve")
    serve.add_argument("--port", type=int, default=8765)
    args = cli.parse_args()
    root, path = args.root.resolve(), args.db.expanduser().resolve()
    audit_path=args.audit_db.expanduser().resolve()
    if path.is_relative_to(root) or audit_path.is_relative_to(root) or audit_path==path:
        cli.error("Draft and integrity databases must be separate files outside the public checkout")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not path.exists():
        path.touch(mode=0o600)
    db = connect(path)
    try:
        if args.command == "import":
            count, skipped = import_archive(db, root)
            print(f"Imported {count} archived articles; skipped {len(skipped)}")
            for slug, reason in skipped:
                print(f"SKIPPED {slug}: {reason}")
        else:
            run_server(path, args.port, audit_path, root)
    finally:
        db.close()


if __name__ == "__main__":
    main()



