"""Local shadow newsroom. Never modifies or publishes the source repository."""
import argparse
import hashlib
import html
import json
import re
import secrets
import sqlite3
from datetime import datetime, timezone
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,250}\Z")
FIELDS = ("headline", "teaser", "body", "image_url")
LIMIT = 512_000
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
        parser.feed(markup)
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
    return db.execute("""SELECT catalog.*, snapshots.body, snapshots.metadata
                         FROM catalog JOIN snapshots USING(slug,digest)
                         WHERE slug=?""", (slug,)).fetchone()


def latest(db, slug):
    return db.execute("SELECT * FROM drafts WHERE slug=? ORDER BY revision DESC LIMIT 1", (slug,)).fetchone()


def save_draft(db, slug, expected_revision, source_digest, values):
    if not all(isinstance(values.get(key), str) for key in FIELDS):
        raise ValueError("All draft fields must be text")
    if not values["headline"].strip() or not values["body"].strip():
        raise ValueError("Headline and article body are required")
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
        db.execute("INSERT INTO drafts VALUES (?,?,?,?,?,?,?,?)",
                   (slug, expected_revision + 1, source_digest, *(values[key] for key in FIELDS),
                    datetime.now(timezone.utc).isoformat()))


def esc(value):
    return html.escape(str(value), quote=True)


STYLE = """body{font:15px system-ui;color:#252d32;margin:0;background:#f6f5f2}
header{background:#243748;color:white;padding:18px 5%;display:flex;align-items:center;gap:20px}
header a{color:white;font:700 20px Georgia;text-decoration:none}main{max-width:1100px;margin:32px auto;padding:0 20px}
small,.muted{color:#626e75}header small{color:#dfebf2}a{color:#275775}
h1{font:700 30px Georgia;margin:12px 0}form{margin:18px 0}input,textarea{width:100%;box-sizing:border-box;border:1px solid #a5adb0;border-radius:5px;padding:10px;font:inherit;background:white}
textarea{resize:vertical}label{display:block;font-weight:600;margin:15px 0 6px}button{background:#2d536b;color:white;border:0;border-radius:5px;padding:10px 16px;font:600 14px system-ui;cursor:pointer}
article{background:white;border:1px solid #deded9;border-radius:6px;padding:14px 18px;margin:8px 0}article a{font-weight:600;text-decoration:none}
.notice{background:#fff1d8;border:1px solid #e2c490;padding:12px;border-radius:5px}nav{display:flex;gap:18px;margin-top:18px}
.search{display:flex;gap:8px} .search input{flex:1} .search button{flex:none}"""

def page(title, body):
    return '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>'+esc(title)+'</title><style>'+STYLE+'</style><header><a href="/">TCT Newsroom</a><small>Local draft workspace · No live publishing</small></header><main>'+body+'</main></html>'


def run_server(db, port):
    token = secrets.token_urlsafe(32)
    origin = f"http://127.0.0.1:{port}"

    class Handler(BaseHTTPRequestHandler):
        def send_page(self, body, status=200):
            payload = page("TCT Newsroom", body).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(payload)

        def valid_host(self):
            return self.headers.get("Host") == f"127.0.0.1:{port}"

        def do_GET(self):
            if not self.valid_host():
                self.send_error(403)
                return
            path = urlsplit(self.path)
            params = parse_qs(path.query)
            if path.path == "/":
                q = params.get("q", [""])[0][:200]
                try:
                    offset = max(0, min(int(params.get("offset", ["0"])[0]), 100000))
                except ValueError:
                    offset = 0
                term = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
                base = " FROM catalog WHERE present=1 AND (headline LIKE ? ESCAPE '\\' OR category LIKE ? ESCAPE '\\')"
                count = db.execute("SELECT COUNT(*)"+base, (term, term)).fetchone()[0]
                rows = db.execute("SELECT *"+base+" ORDER BY published DESC,slug DESC LIMIT 40 OFFSET ?", (term, term, offset)).fetchall()
                body = '<h1>Articles</h1><p class="muted">'+str(count)+' archived articles matching your search</p><form class="search"><input aria-label="Search articles" name="q" placeholder="Search headline or category" value="'+esc(q)+'"><button>Search</button></form>'
                for row in rows:
                    rev = latest(db, row["slug"])
                    link = "/article?" + urlencode({"slug": row["slug"]})
                    body += '<article><a href="'+esc(link)+'">'+esc(row["headline"])+'</a><br><small>'+esc(row["category"])+' · '+esc(row["published"])+(' · Draft revision '+str(rev["revision"]) if rev else '')+'</small></article>'
                body += "<nav>"
                if offset:
                    body += '<a href="?'+esc(urlencode({"q":q,"offset":max(0,offset-40)}))+'">Previous</a>'
                if offset+40 < count:
                    body += '<a href="?'+esc(urlencode({"q":q,"offset":offset+40}))+'">Next</a>'
                self.send_page(body+"</nav>")
                return
            if path.path != "/article":
                self.send_error(404)
                return
            slug = params.get("slug", [""])[0]
            article = get_article(db, slug)
            if not article:
                self.send_error(404)
                return
            draft = latest(db, slug)
            stale = not article["present"] or (draft and draft["source_digest"] != article["digest"])
            values = draft or article
            body = '<a href="/">← All articles</a><h1>'+esc(article["headline"])+'</h1><p class="muted">'+esc(article["category"])+' · '+esc(article["published"])+'</p>'
            body += '<p><a href="https://treasurecoast.today/articles/'+esc(slug)+'.html" target="_blank" rel="noopener noreferrer">View current public URL</a></p>'
            body += '<p class="notice">This is a local draft only. Body editing uses plain text; original HTML and metadata remain preserved in the snapshot. No changes will go live.</p>'
            if stale:
                body += '<p class="notice">Source changed or disappeared. Editing is blocked until the draft is reconciled.</p>'
            body += '<form method="post" action="/draft">'
            for key, value in (("slug",slug),("token",token),("digest",article["digest"]),("revision",draft["revision"] if draft else 0)):
                body += '<input type="hidden" name="'+key+'" value="'+esc(value)+'">'
            for key in FIELDS:
                label = {"headline":"Headline","teaser":"Teaser","body":"Article body (draft text)","image_url":"Image URL"}[key]
                body += '<label for="'+key+'">'+label+'</label>'
                if key in ("body","teaser"):
                    body += '<textarea id="'+key+'" name="'+key+'" rows="'+("20" if key=="body" else "3")+'">'+esc(values[key])+'</textarea>'
                else:
                    body += '<input id="'+key+'" name="'+key+'" value="'+esc(values[key])+'">'
            body += '<p><button'+(" disabled" if stale else "")+'>Save local draft</button></p></form>'
            revisions = db.execute("SELECT revision,saved_at FROM drafts WHERE slug=? ORDER BY revision DESC",(slug,)).fetchall()
            body += '<h2>Revision history</h2>'+("".join('<p class="muted">Revision '+str(r["revision"])+' · '+esc(r["saved_at"])+'</p>' for r in revisions) or '<p>No draft revisions yet.</p>')
            self.send_page(body)

        def do_POST(self):
            if not self.valid_host() or self.headers.get("Origin") != origin or self.path != "/draft":
                self.send_error(403)
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= LIMIT:
                    raise ValueError("Draft request exceeds size limit")
                params = parse_qs(self.rfile.read(size).decode("utf-8"), keep_blank_values=True)
                if not secrets.compare_digest(params.get("token", [""])[0], token):
                    self.send_error(403)
                    return
                slug = params["slug"][0]
                save_draft(db, slug, int(params["revision"][0]), params["digest"][0], {k:params[k][0] for k in FIELDS})
            except (KeyError, ValueError) as err:
                self.send_page('<h1>Draft not saved</h1><p>'+esc(err)+'</p><p>Use your browser back button to recover your input.</p>', 409)
                return
            self.send_response(303)
            self.send_header("Location", "/article?"+urlencode({"slug":slug}))
            self.end_headers()

    print("Local draft workspace:", origin, flush=True)
    with HTTPServer(("127.0.0.1", port), Handler) as server:
        server.serve_forever()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    cli.add_argument("--db", type=Path, default=DEFAULT_DB)
    sub = cli.add_subparsers(dest="command", required=True)
    sub.add_parser("import")
    serve = sub.add_parser("serve")
    serve.add_argument("--port", type=int, default=8765)
    args = cli.parse_args()
    root, path = args.root.resolve(), args.db.expanduser().resolve()
    if path.is_relative_to(root):
        cli.error("Draft database must be outside the public checkout")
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
            run_server(db, args.port)
    finally:
        db.close()


if __name__ == "__main__":
    main()
