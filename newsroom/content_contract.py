"""Read-only TCT canonical content inventory and candidate revision database.

This module never writes to the website checkout or connects to production.
Imported records are evidence, not publish authorization.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import html
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import urljoin, urlsplit
import xml.etree.ElementTree as ET

VERSION = 1
AUDIT_POLICY_VERSION = 2
SITE = "https://treasurecoast.today"
SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,250}\Z")
DEFAULT_DB = Path.home() / ".local/share/tct-newsroom/content-contract.sqlite3"
SOURCES = {
    "archive.json": True,
    "data/canonical-redirects.json": True,
    "data/custom-retirements.json": True,
    "data/article-image-overrides.json": True,
    "data/editorial_story_registry.json": True,
    "data/editorial_state.json": True,
    "data.json": True,
    "feed.xml": True,
    "sitemap.xml": True,
    "data/top-news-app-feed.json": True,
    "data/rss-social-image-authority.json": True,
    "custom_articles.json": True,
    "news-sitemap.xml": False,
    "sitemap-news.xml": False,
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS audit_runs(
  id INTEGER PRIMARY KEY, schema_version INTEGER NOT NULL, root TEXT NOT NULL,
  started_at TEXT NOT NULL, completed_at TEXT, policy_version INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS source_blobs(
  digest TEXT PRIMARY KEY, bytes BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS run_files(
  run_id INTEGER NOT NULL REFERENCES audit_runs(id), path TEXT NOT NULL,
  digest TEXT REFERENCES source_blobs(digest), PRIMARY KEY(run_id,path));
CREATE TABLE IF NOT EXISTS article_observations(
  run_id INTEGER NOT NULL REFERENCES audit_runs(id), ordinal INTEGER NOT NULL,
  slug TEXT, publication_id TEXT, canonical_slug TEXT, canonical_publication_id TEXT,
  story_id TEXT, status TEXT NOT NULL, revision_digest TEXT,
  contract_json TEXT NOT NULL, PRIMARY KEY(run_id,ordinal));
CREATE INDEX IF NOT EXISTS observations_slug ON article_observations(slug,run_id);
CREATE TABLE IF NOT EXISTS observed_identities(
  publication_id TEXT PRIMARY KEY, slug TEXT NOT NULL UNIQUE,
  first_run INTEGER NOT NULL REFERENCES audit_runs(id));
CREATE TABLE IF NOT EXISTS candidate_revisions(
  publication_id TEXT NOT NULL, digest TEXT NOT NULL, contract_json TEXT NOT NULL,
  first_run INTEGER NOT NULL REFERENCES audit_runs(id),
  PRIMARY KEY(publication_id,digest));
CREATE TABLE IF NOT EXISTS audit_issues(
  run_id INTEGER NOT NULL REFERENCES audit_runs(id), ordinal INTEGER,
  slug TEXT, severity TEXT NOT NULL CHECK(severity IN ('block','review','info')),
  code TEXT NOT NULL, detail TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS issues_run ON audit_issues(run_id,severity,code);
"""


def canonical_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def string(value):
    return value if isinstance(value, str) else None


def valid_slug(value):
    return isinstance(value, str) and bool(SLUG.fullmatch(value))


def local_slug(url):
    if not isinstance(url, str):
        return None
    try:
        p = urlsplit(url)
    except ValueError:
        return None
    if p.scheme not in ("", "https") or p.netloc not in ("", "treasurecoast.today"):
        return None
    if p.query or p.fragment or not p.path.startswith("/articles/") or not p.path.endswith(".html"):
        return None
    slug = p.path[len("/articles/"):-5]
    return slug if valid_slug(slug) else None


def image_url(value):
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip()
    try:
        p = urlsplit(urljoin(SITE + "/", value))
    except ValueError:
        return None
    if p.scheme not in ("http", "https") or not p.netloc:
        return None
    return p.geturl()


def datetime_value(value):
    """Only compare known timezone-aware instants; do not invent precision."""
    if not isinstance(value, str):
        return None
    try:
        val = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            val = parsedate_to_datetime(value)
        except (ValueError, TypeError, OverflowError):
            return None
    return val.astimezone(timezone.utc).isoformat() if val.tzinfo is not None else None


def schema_objects(value):
    if isinstance(value, list):
        for item in value:
            yield from schema_objects(item)
    elif isinstance(value, dict):
        types = value.get("@type")
        if isinstance(types, str):
            types = [types]
        if isinstance(types, list) and any(t in ("NewsArticle", "Article", "BlogPosting") for t in types):
            yield value
        if "@graph" in value:
            yield from schema_objects(value["@graph"])


class ArticlePage(HTMLParser):
    """Extract evidence without sanitizing or rewriting the published HTML."""
    def __init__(self, markup):
        super().__init__(convert_charrefs=True)
        self.markup = markup
        self.offsets = [0]
        for newline in re.finditer("\n", markup):
            self.offsets.append(newline.end())
        self.body_depth = 0
        self.body_start = None
        self.bodies = []
        self.hero_depth = 0
        self.hero_carousel = False
        self.hero_images = []
        self.captions = []
        self.caption = None
        self.in_headline = False
        self.headline_parts = []
        self.byline = None
        self.byline_text = []
        self.sponsored_markup = False
        self.sponsored_ad_free_marker = False
        self.ad_loaders = []
        self.canonicals = []
        self.meta = defaultdict(list)
        self.schemas = []
        self.bad_schema = 0
        self.ld = None
        self.feed(markup)
        self.close()

    def absolute_position(self):
        line, col = self.getpos()
        return self.offsets[line-1] + col

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes = (a.get("class") or "").split()
        if tag == "div":
            if self.body_depth:
                self.body_depth += 1
            elif "article-body" in classes:
                self.body_depth = 1
                self.body_start = self.absolute_position() + len(self.get_starttag_text())
        if tag == "figure":
            if self.hero_depth:
                self.hero_depth += 1
            elif "article-hero-image" in classes:
                self.hero_depth = 1
                if "data-tct-carousel" in a or "article-image-carousel" in classes:
                    self.hero_carousel = True
        if tag == "img" and self.hero_depth:
            self.hero_images.append({k:a.get(k) for k in ("src","alt","title","srcset","loading") if k in a})
        if tag == "figcaption" and self.hero_depth:
            self.caption = []
        if tag == "h1" and "article-headline" in classes:
            self.in_headline = True
        if "article-byline" in classes:
            self.byline = tag
        if "article-sponsored-byline" in classes or "article-sponsored-partnership" in classes:
            self.sponsored_markup = True
        if tag == "link" and "canonical" in (a.get("rel") or "").split():
            self.canonicals.append(a.get("href"))
        if tag == "meta":
            key = (a.get("property") or a.get("name") or "").lower()
            if key:
                self.meta[key].append(a.get("content"))
        if tag == "style" and "data-tct-sponsored-ad-free" in a:
            self.sponsored_ad_free_marker = True
        if tag == "script":
            for attribute in ("src","data-tct-mediavine-src","data-tct-mediavine-member-gate"):
                value=a.get(attribute) or ""
                try:
                    url=urlsplit(urljoin(SITE+"/",value))
                    is_mediavine=url.hostname=="scripts.mediavine.com"
                    is_gate=url.hostname=="treasurecoast.today" and url.path=="/member-ad-gate.js"
                except ValueError:
                    is_mediavine=is_gate=False
                if attribute in a and (attribute!="src" or is_mediavine or is_gate):
                    self.ad_loaders.append({"attribute":attribute,"url":value})
        if tag == "script" and (a.get("type") or "").lower() == "application/ld+json":
            self.ld = []

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag,attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == "div" and self.body_depth:
            self.body_depth -= 1
            if not self.body_depth:
                self.bodies.append(self.markup[self.body_start:self.absolute_position()])
        if tag == "figure" and self.hero_depth:
            self.hero_depth -= 1
        if tag == "figcaption" and self.caption is not None:
            self.captions.append("".join(self.caption).strip())
            self.caption = None
        if tag == "h1":
            self.in_headline = False
        if tag == self.byline:
            self.byline = None
        if tag == "script" and self.ld is not None:
            try:
                self.schemas.extend(schema_objects(json.loads("".join(self.ld))))
            except (ValueError, TypeError):
                self.bad_schema += 1
            self.ld = None

    def handle_data(self, data):
        if self.ld is not None:
            self.ld.append(data)
        if self.in_headline:
            self.headline_parts.append(data)
        if self.byline is not None:
            self.byline_text.append(data)
        if self.caption is not None:
            self.caption.append(data)

    def evidence(self):
        return {
            "canonical_links": self.canonicals,
            "headline": "".join(self.headline_parts).strip(),
            "byline": "".join(self.byline_text).strip(),
            "body_html": self.bodies[0] if len(self.bodies) == 1 else None,
            "body_count": len(self.bodies),
            "unclosed_body": bool(self.body_depth),
            "hero_images": self.hero_images,
            "hero_carousel": self.hero_carousel,
            "captions": self.captions,
            "sponsored_markup": self.sponsored_markup,
            "sponsored_ad_free_marker": self.sponsored_ad_free_marker,
            "ad_loaders": self.ad_loaders,
            "meta": {key:val for key,val in self.meta.items() if key.startswith(("og:","twitter:","article:")) or key=="description"},
            "article_schemas": self.schemas,
            "invalid_jsonld_count": self.bad_schema,
        }


def connect(path):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version not in (0,VERSION):
        db.close()
        raise ValueError("Unsupported content-contract database version")
    db.executescript(SCHEMA)
    if "policy_version" not in {r["name"] for r in db.execute("PRAGMA table_info(audit_runs)")}:
        # Existing evidence remains readable; old runs must not authorize the
        # new policy. New scans use the explicit current policy version.
        db.execute("ALTER TABLE audit_runs ADD COLUMN policy_version INTEGER NOT NULL DEFAULT 1")
    db.execute(f"PRAGMA user_version={VERSION}")
    return db


class SourceReader:
    def __init__(self, db, run, root):
        self.db, self.run, self.root = db, run, root.resolve()
        self.stamps = {}

    def resolve(self, rel):
        p = (self.root / rel).resolve()
        if not p.is_relative_to(self.root):
            raise ValueError("Source escapes checkout: " + rel)
        return p

    @staticmethod
    def stamp(path):
        try:
            s = path.stat()
        except FileNotFoundError:
            return None
        if not path.is_file():
            raise ValueError("Source is not a regular file: " + str(path))
        return (s.st_size, s.st_mtime_ns, s.st_ino)

    def read(self, rel):
        path = self.resolve(rel)
        before = self.stamp(path)
        if rel in self.stamps:
            if before != self.stamps[rel]:
                raise ValueError("Source changed during import: " + rel)
            saved = self.db.execute("""SELECT b.bytes,f.digest
                FROM run_files f LEFT JOIN source_blobs b ON b.digest=f.digest
                WHERE run_id=? AND path=?""",(self.run,rel)).fetchone()
            return saved["bytes"],saved["digest"]
        data = path.read_bytes() if before is not None else None
        if self.stamp(path) != before:
            raise ValueError("Source changed while being read: " + rel)
        self.stamps[rel] = before
        digest = sha(data) if data is not None else None
        if data is not None:
            self.db.execute("INSERT OR IGNORE INTO source_blobs VALUES (?,?)",(digest,data))
        self.db.execute("INSERT INTO run_files VALUES (?,?,?)",(self.run,rel,digest))
        return data,digest

    def verify(self):
        for rel, stamp in self.stamps.items():
            if self.stamp(self.resolve(rel)) != stamp:
                raise ValueError("Checkout changed during import; try again from a stable checkout: "+rel)


def as_list(value):
    return value if isinstance(value,list) else []


def as_dict(value):
    return value if isinstance(value,dict) else {}


def slug_index(rows, key):
    index=defaultdict(list)
    for row in as_list(rows):
        if isinstance(row,dict) and valid_slug(row.get(key)):
            index[row[key]].append(row)
    return index


def add_json_source(reader, issue, rel, required):
    data,_ = reader.read(rel)
    if data is None:
        if required:
            issue(None,None,"block","missing_source_file",rel)
        return None
    try:
        return json.loads(data)
    except (UnicodeError,ValueError):
        issue(None,None,"block","invalid_json_source",rel)
        return None


def xml_source(reader, issue, rel, required):
    data,_=reader.read(rel)
    if data is None:
        if required:
            issue(None,None,"block","missing_source_file",rel)
        return None
    try:
        return ET.fromstring(data)
    except ET.ParseError:
        issue(None,None,"block","invalid_xml_source",rel)
        return None


def rss_records(root):
    out=defaultdict(list)
    if root is not None:
        for item in root.findall("./channel/item"):
            slug=local_slug(item.findtext("link"))
            if not slug:
                continue
            images=[el.attrib.get("url") for el in item.iter()
                    if el.tag in ("{http://search.yahoo.com/mrss/}content","{http://search.yahoo.com/mrss/}thumbnail")
                    or (el.tag=="enclosure" and el.attrib.get("type","").startswith("image/"))]
            out[slug].append({"title":item.findtext("title"),"link":item.findtext("link"),
                 "guid":item.findtext("guid"),"pubDate":item.findtext("pubDate"),
                 "description":item.findtext("description"),"category":item.findtext("category"),"image_urls":images})
    return out


def sitemap_records(root):
    out=defaultdict(list)
    if root is not None:
        for node in root.findall(".//{*}url"):
            url=node.findtext("{*}loc")
            slug=local_slug(url)
            if slug:
                out[slug].append({"url":url,"lastmod":node.findtext("{*}lastmod")})
    return out


def media_observations(row,page,override,rss,social,home):
    items=[]
    def add(surface, value):
        normalized=image_url(value)
        if normalized:
            items.append({"surface":surface,"url":normalized,"observed":value})
    add("archive.image_url",row.get("image_url"))
    add("archive.rss_social_image_url",row.get("rss_social_image_url"))
    for key in ("og:image","twitter:image"):
        for val in page.get("meta",{}).get(key,[]):
            add("article."+key,val)
    for schema in page.get("article_schemas",[]):
        images=schema.get("image")
        values=images if isinstance(images,list) else [images]
        if values:
            value=values[0]
            add("article.schema.first_image",value.get("url") if isinstance(value,dict) else value)
    if page.get("hero_images"):
        add("article.visible.first_image",page["hero_images"][0].get("src"))
    if override:
        add("editorial_override",override.get("image_url"))
    for record in rss:
        for val in record["image_urls"][:1]:
            add("rss.first_image",val)
    for record in social:
        add("rss_social_authority",record.get("image_url"))
    for record in home:
        add("homepage_data."+record["match_method"],record.get("image_url"))
    return items


def declared_media_group(row):
    # A mirrored asset has a declared source/hosted pair and SHA in existing
    # publisher metadata. This is evidence of equivalence, not a byte check.
    source=image_url(row.get("source_image_url"))
    hosted=image_url(row.get("hosted_image_url"))
    digest=row.get("image_sha256")
    if source and hosted and isinstance(digest,str) and re.fullmatch(r"[0-9a-fA-F]{64}",digest):
        return {source,hosted}
    return set()


def homepage_records(data, rows):
    index=defaultdict(list)
    titles=defaultdict(list)
    for row in rows:
        if isinstance(row,dict) and valid_slug(row.get("slug")) and isinstance(row.get("headline"),str):
            titles[html.unescape(row["headline"]).strip()].append(row["slug"])
    front=as_dict(as_dict(data).get("front_page"))
    cards=[("hero",front.get("hero"))]+[("card",card) for card in as_list(front.get("cards"))]
    for role,card in cards:
        if not isinstance(card,dict):
            continue
        slug=card.get("slug")
        method="explicit_slug"
        if not valid_slug(slug):
            slug=local_slug(card.get("url") or card.get("article_url"))
            method="explicit_permalink"
        if not valid_slug(slug):
            matched=titles.get(html.unescape(str(card.get("headline") or "")).strip(),[])
            if len(matched)!=1:
                continue
            slug=matched[0]
            method="unique_headline_diagnostic_only"
        index[slug].append({"role":role,"match_method":method,"headline":card.get("headline"),
                "image_url":card.get("image_url"),"published":card.get("published")})
    return index


def declared_sponsored(row):
    return row.get("sponsored") is True or row.get("is_sponsored") is True


def editorially_quarantined(row):
    """Existing exclusions prohibit recovery/writes, not archival retention."""
    return bool(row.get("identity_quarantine_reason") or row.get("identity_quarantine_persistent")
                or row.get("exclude_from_live_recovery"))


def sponsored_render_check(markup, slug):
    """Check actual staged HTML; this is not a claim about live ad delivery."""
    if not valid_slug(slug):
        raise ValueError("Invalid sponsored route")
    page=ArticlePage(markup).evidence()
    errors=[]
    if page["canonical_links"] != [SITE+"/articles/"+slug+".html"]:
        errors.append("canonical_mismatch")
    if not page["sponsored_markup"]:
        errors.append("missing_sponsored_label")
    if not page["sponsored_ad_free_marker"]:
        errors.append("missing_ad_free_marker")
    if page["ad_loaders"]:
        errors.append("ad_loader_present")
    return {"passed":not errors,"errors":errors}


def audit(root, db, progress=None):
    root=Path(root).resolve()
    if not (root/"archive.json").is_file():
        raise ValueError("Source checkout has no archive.json")
    with db:
        db.execute("BEGIN IMMEDIATE")
        run=db.execute("INSERT INTO audit_runs(schema_version,root,started_at,policy_version) VALUES (?,?,?,?)",
                       (VERSION,str(root),utcnow(),AUDIT_POLICY_VERSION)).lastrowid
        def issue(ordinal,slug,severity,code,detail):
            db.execute("INSERT INTO audit_issues VALUES (?,?,?,?,?,?)",(run,ordinal,slug,severity,code,str(detail)[:1500]))
        reader=SourceReader(db,run,root)
        parsed={}
        xml={}
        for rel,required in SOURCES.items():
            if rel.endswith(".json"):
                parsed[rel]=add_json_source(reader,issue,rel,required)
            else:
                xml[rel]=xml_source(reader,issue,rel,required)
        rows=parsed["archive.json"]
        shapes={
          "data/canonical-redirects.json":("redirects",list),
          "data/custom-retirements.json":("slugs",list),
          "data/article-image-overrides.json":("overrides",dict),
          "data/editorial_story_registry.json":("stories",dict),
          "data.json":("front_page",dict),
          "data/top-news-app-feed.json":("top_stories",list),
          "data/rss-social-image-authority.json":("items",list),
        }
        for rel,(key,kind) in shapes.items():
            value=parsed[rel]
            if value is not None and (not isinstance(value,dict) or not isinstance(value.get(key),kind)):
                issue(None,None,"block","unexpected_source_shape",rel+" requires "+key)
        if parsed["custom_articles.json"] is not None and not isinstance(parsed["custom_articles.json"],list):
            issue(None,None,"block","unexpected_source_shape","custom_articles.json must be a list")
        if not isinstance(rows,list) or not rows:
            raise ValueError("Archive must be a nonempty JSON list; database unchanged")
        redirect_doc=as_dict(parsed["data/canonical-redirects.json"])
        redirects=slug_index(redirect_doc.get("redirects"),"source_slug")
        retirement_doc=as_dict(parsed["data/custom-retirements.json"])
        retirements=slug_index(retirement_doc.get("slugs"),"slug")
        retired_headlines={r.get("headline") for r in as_list(retirement_doc.get("headlines")) if isinstance(r,dict) and isinstance(r.get("headline"),str)}
        overrides=as_dict(as_dict(parsed["data/article-image-overrides.json"]).get("overrides"))
        social=slug_index(as_dict(parsed["data/rss-social-image-authority.json"]).get("items"),"slug")
        feed=rss_records(xml["feed.xml"])
        sitemap={}
        for rel,tree in xml.items():
            if rel!="feed.xml":
                for slug,refs in sitemap_records(tree).items():
                    sitemap.setdefault(slug,[]).extend({"surface":rel,**ref} for ref in refs)
        home=homepage_records(parsed["data.json"],rows)
        app_doc=as_dict(parsed["data/top-news-app-feed.json"])
        app=defaultdict(list)
        for role,items in (("hero",[app_doc.get("hero")]),("top_stories",as_list(app_doc.get("top_stories"))),("more_news",as_list(app_doc.get("more_news")))):
            for pos,item in enumerate(items):
                if isinstance(item,dict) and valid_slug(item.get("slug")):
                    app[item["slug"]].append({"role":role,"position":pos})
        # Preserve all unknown fields exactly in source blobs and each row. The
        # registry is deliberately *not* used to merge editions by story ID.
        slug_counts=Counter(row["slug"] for row in rows if isinstance(row,dict) and valid_slug(row.get("slug")))
        id_counts=Counter(row["publication_id"] for row in rows if isinstance(row,dict)
                          and isinstance(row.get("publication_id"),str) and row["publication_id"])
        for slug, records in redirects.items():
            if len(records)!=1:
                issue(None,slug,"block","duplicate_redirect_source",len(records))
            for red in records:
                target=red.get("target_slug")
                if not valid_slug(target) or target==slug:
                    issue(None,slug,"block","invalid_redirect_target",target)
                elif target not in slug_counts and target not in redirects:
                    issue(None,slug,"block","redirect_target_not_in_archive",target)
            visited={slug}
            target=records[0].get("target_slug")
            while valid_slug(target) and target in redirects:
                if target in visited:
                    issue(None,slug,"block","redirect_cycle","Cycle in existing redirect ledger")
                    break
                visited.add(target)
                target=redirects[target][0].get("target_slug")
            # Redirect-only pages are a separate route surface, not articles.
            reader.read("articles/"+slug+".html")
        for slug in retirements:
            reader.read("articles/"+slug+".html")
        for slug in app:
            if slug not in slug_counts or slug in redirects or slug in retirements:
                issue(None,slug,"block","app_route_not_canonical","App references absent, redirected or retired slug")
        for ordinal,raw in enumerate(rows):
            row=raw if isinstance(raw,dict) else {}
            slug=row.get("slug") if valid_slug(row.get("slug")) else None
            pub=string(row.get("publication_id"))
            canon_pub=string(row.get("canonical_publication_id"))
            canon_slug=string(row.get("canonical_slug"))
            story=string(row.get("editorial_story_id"))
            quarantined=editorially_quarantined(row)
            sponsored=declared_sponsored(row)
            local=[]
            def flag(severity,code,detail):
                local.append((severity,code))
                issue(ordinal,slug,severity,code,detail)
            page={}
            digest=None
            if not slug:
                flag("block","invalid_slug","Archive row is not a valid route")
            elif slug_counts[slug]>1:
                flag("block","duplicate_archive_slug","No rows selected over one another")
            if slug and pub and id_counts[pub]>1:
                flag("block","duplicate_publication_id","Publication ID occurs in multiple archive rows")
            retired=retirements.get(slug,[])
            alias=redirects.get(slug,[])
            if retired and alias:
                flag("block","retirement_redirect_conflict","Route is in both ledgers")
            if slug:
                pagebytes,digest=reader.read("articles/"+slug+".html")
                if pagebytes is not None:
                    try:
                        page=ArticlePage(pagebytes.decode("utf-8")).evidence()
                    except (ValueError,UnicodeError):
                        flag("block","invalid_article_html","Original bytes preserved")
                elif not retired:
                    flag("block","missing_article_file","No article page in checkout")
            if retired or row.get("retired_custom"):
                status="retired"
            elif alias:
                status="redirect"
                targets={r.get("target_slug") for r in alias if valid_slug(r.get("target_slug"))}
                if page and len(targets)==1 and page.get("canonical_links") not in ([SITE+"/articles/"+next(iter(targets))+".html"],[]):
                    flag("review","redirect_page_canonical_disagreement","Ledger target and rendered canonical differ")
            else:
                status="article"
                if quarantined:
                    flag("info","editorial_quarantine","Preserve original history and exclusion; never migrate as an active candidate")
                if not pub or not canon_pub or not canon_slug:
                    if quarantined:
                        flag("info","quarantined_identity_absent","Excluded historical record; do not manufacture a canonical identity")
                    else:
                        flag("block","missing_canonical_identity","Do not synthesize publication IDs or routes")
                elif pub!=canon_pub or canon_slug!=slug:
                    flag("block","unresolved_alias","Archive points elsewhere without explicit redirect")
                if quarantined and (feed.get(slug) or any(r["match_method"] != "unique_headline_diagnostic_only" for r in home.get(slug,[]))):
                    flag("review","quarantined_active_surface_reference",
                         "Excluded record still referenced by RSS or an explicit homepage card; preserve and reconcile, never revive automatically")
                if row.get("legacy_identity_status")=="legacy_unresolved":
                    flag("review","legacy_identity_unresolved","Canonical identity kept; no automatic story matching")
                if string(row.get("headline")) in retired_headlines:
                    flag("block","retired_headline_match","Requires editorial reconciliation, no automatic recovery")
                if isinstance(row.get("sponsored"),bool) and isinstance(row.get("is_sponsored"),bool) and row["sponsored"]!=row["is_sponsored"]:
                    flag("block","sponsorship_flags_conflict","Explicit sponsorship flags disagree; preserve ad-free policy until reconciled")
                if page:
                    if page.get("body_count")!=1 or page.get("unclosed_body") or not (page.get("body_html") or "").strip():
                        flag("block","missing_or_ambiguous_body","Full original page preserved; no body guessed")
                    if page.get("canonical_links")!=[SITE+"/articles/"+str(slug)+".html"]:
                        flag("block","page_canonical_mismatch","Canonical URL differs or is missing")
                    if page.get("headline") and html.unescape(str(row.get("headline") or "")).strip()!=page["headline"]:
                        flag("review","headline_surface_variation","Archive and visible headline differ")
                    if len(page.get("article_schemas",[]))!=1:
                        flag("review","article_schema_count",len(page.get("article_schemas",[])))
                    if page.get("invalid_jsonld_count"):
                        flag("review","invalid_jsonld",page["invalid_jsonld_count"])
                    for schema in page.get("article_schemas",[]):
                        first=datetime_value(row.get("first_published"))
                        published=datetime_value(schema.get("datePublished"))
                        modified=datetime_value(schema.get("dateModified"))
                        if first and published and first!=published:
                            flag("block","first_published_disagreement",f"Archive {first}; structured data {published}. Preserve original evidence.")
                        if published and modified and modified<published:
                            flag("block","modified_before_published","Article schema has invalid chronology")
                    archive_first=datetime_value(row.get("first_published"))
                    canonical_first=datetime_value(row.get("canonical_first_published_at"))
                    if archive_first and canonical_first and archive_first!=canonical_first:
                        flag("block","canonical_first_published_disagreement","Two archive publication timestamps disagree")
                    if sponsored and page.get("ad_loaders"):
                        flag("block","sponsored_ad_loader_present","Raw source HTML contains a loader; require verified final rendered ad exclusion. This does not establish live ad delivery.")
                    if sponsored and not page.get("sponsored_markup"):
                        flag("block","sponsorship_disagreement","Archive says sponsored but page lacks sponsored marker")
                    if page.get("sponsored_markup") and not sponsored:
                        flag("block","sponsorship_disagreement","Page says sponsored but archive does not assert it")
            parent=row.get("related_parent_slug")
            if parent and (not valid_slug(parent) or parent==slug):
                flag("block","invalid_parent_relationship","Explicit parent route is invalid or self-referential")
            elif parent and parent not in slug_counts and parent not in redirects:
                flag("review","parent_not_in_archive","Explicit parent absent from archive and redirect ledger")
            if row.get("publication_relationship") in ("followup","follow_up","follow-up","standalone_followup") and not parent:
                flag("review","followup_missing_parent","Relationship is explicit but parent route is missing")
            override=as_dict(overrides.get(slug))
            images=media_observations(row,page,override,feed.get(slug,[]),social.get(slug,[]),home.get(slug,[]))
            urls={i["url"] for i in images}
            declared_group=declared_media_group(row)
            if status=="article" and page:
                declared=row.get("carousel_images")
                observed=page.get("hero_images",[])
                if declared is not None and not isinstance(declared,list):
                    flag("block","invalid_archive_gallery","Carousel is not an ordered list; raw metadata retained")
                elif declared:
                    photos=[item if isinstance(item,dict) else {"url":item} for item in declared]
                    expected=[image_url(item.get("url")) for item in photos]
                    actual=[image_url(item.get("src")) for item in observed]
                    if any(not url for url in expected):
                        flag("block","invalid_archive_gallery","One or more archived slides have no valid image URL")
                    elif len(expected)!=len(actual) or any(
                        a!=b and not (i==0 and a in declared_group and b in declared_group)
                        for i,(a,b) in enumerate(zip(expected,actual))
                    ):
                        flag("block","gallery_order_or_url_disagreement",
                             f"Archive describes {len(expected)} ordered photos; rendered hero has {len(actual)}. Review order and references.")
                    elif len(expected)>1 and any(
                        isinstance(photo.get("alt"),str) and photo["alt"].strip()
                        and photo["alt"].strip()!=str(visible.get("alt") or "").strip()
                        for photo,visible in zip(photos,observed)
                    ):
                        flag("review","gallery_alt_text_disagreement","Archive and rendered carousel alternative text differ")
                elif len(observed)>1:
                    flag("review","rendered_gallery_missing_archive_list",
                         "Multiple rendered hero photos have no explicit ordered archive gallery")
            if len(urls)>1 and status=="article":
                if urls.issubset(declared_group):
                    flag("info","declared_mirrored_image_variants","URLs match the declared source/hosted pair; bytes not independently verified")
                else:
                    flag("review","image_url_variation","Different observed URLs outside a declared source/hosted pair; no automatic choice")
            approved=image_url(override.get("image_url"))
            if not approved and row.get("article_image_override") is True:
                approved=image_url(row.get("image_url"))
            allowed=(declared_group | {approved}) if approved in declared_group else {approved}
            if approved and any(i["url"] not in allowed for i in images if i["surface"] not in ("editorial_override","homepage_data.unique_headline_diagnostic_only")) and status=="article":
                flag("block","editor_approved_image_disagreement","An approved image conflicts with observed surface(s) beyond declared variants")
            if len(feed.get(slug,[]))>1:
                flag("review","duplicate_rss_item","Multiple RSS items for permalink")
            if status=="article" and app.get(slug) and (row.get("ranking_eligible") is not True or pub!=canon_pub or canon_slug!=slug or row.get("identity_quarantine_reason") or row.get("identity_quarantine_persistent") or row.get("exclude_from_live_recovery")):
                flag("block","app_article_not_eligible","Native feed references an ineligible or inconsistent archive row")
            if pub and slug and status=="article" and pub==canon_pub and slug==canon_slug:
                existing=db.execute("SELECT publication_id,slug FROM observed_identities WHERE publication_id=? OR slug=?",(pub,slug)).fetchall()
                if any(r["publication_id"]!=pub or r["slug"]!=slug for r in existing):
                    flag("block","historical_identity_conflict","Existing observed mapping retained; no automatic rebind")
                elif not quarantined and not any(sev=="block" for sev,_ in local) and not existing:
                    db.execute("INSERT INTO observed_identities VALUES (?,?,?)",(pub,slug,run))
            # Keep revision candidate independent of placement/feed snapshots so
            # publishing another story does not create a content revision.
            normalized={
                "schema_version":VERSION,
                "publication":{"id":pub,"slug":slug,"canonical_slug":canon_slug,"canonical_id":canon_pub,"story_id":story,
                    "url":SITE+"/articles/"+slug+".html" if slug else None,
                    "relationship":row.get("publication_relationship"),"parent_slug":parent,
                    "parent_story_id":row.get("related_parent_story_id"),"permalink_origin_headline":row.get("permalink_origin_headline"),
                    "permalink_origin_date":row.get("permalink_origin_date")},
                "content":{"headline":row.get("headline"),"teaser":row.get("teaser"),"body_html":page.get("body_html"),"byline":page.get("byline"),
                           "archive_byline":row.get("byline"),"subhead":row.get("subhead"),"author_name":row.get("author_name"),"seo_title":row.get("seo_title"),"meta_description":row.get("meta_description")},
                "dates":{"archive_date":row.get("date"),"first_published":row.get("first_published"),"lastmod":row.get("lastmod"),
                         "canonical_first_published_at":row.get("canonical_first_published_at"),"canonical_last_material_update_at":row.get("canonical_last_material_update_at"),
                         "last_meaningful_update_at":row.get("last_meaningful_update_at"),"updated_at":row.get("updated_at"),
                         "article_schemas":page.get("article_schemas",[]),"article_meta":{k:v for k,v in page.get("meta",{}).items() if k.startswith("article:")}},
                "taxonomy":{"primary":row.get("category_key"),"label":row.get("category_label"),
                            "categories":row.get("category_keys"),"counties":row.get("county_keys")},
                "commercial":{"sponsored":row.get("sponsored"),"sponsor_name":row.get("sponsor_name"),"sponsor_url":row.get("sponsor_url"),"visible_sponsored_marker":page.get("sponsored_markup"),"observed_ad_loaders":page.get("ad_loaders",[]),
                              "required_ad_policy":"no_ads" if sponsored else "existing_policy"},
                "media":{"archive_image_url":row.get("image_url"),"image_credit":row.get("image_credit"),"archive_carousel":row.get("carousel_images"),
                         "rendered_gallery":page.get("hero_images",[]),"captions":page.get("captions",[]),"editor_override":override,
                         "archive_override_flag":row.get("article_image_override"),"source_image_url":row.get("source_image_url"),
                         "hosted_image_url":row.get("hosted_image_url"),"image_sha256":row.get("image_sha256"),
                         "storage_provider":row.get("image_storage_provider"),"storage_key":row.get("image_storage_key"),
                         "archive_social_url":row.get("rss_social_image_url"),"declared_variant_urls":sorted(declared_group),
                         "page_meta":{k:v for k,v in page.get("meta",{}).items() if k in ("og:image","twitter:image")}},
                "editorial":{"ranking_eligible":row.get("ranking_eligible"),"identity_status":row.get("legacy_identity_status"),
                            "is_custom":row.get("is_custom"),"identity_origin":row.get("identity_origin"),"meaningful_update_validated":row.get("meaningful_update_validated"),
                            "last_meaningful_update_at":row.get("last_meaningful_update_at"),"authoritative_custom":row.get("authoritative_custom"),
                            "source_url":row.get("source_url"),"feed_url":row.get("feed_url")},
                "archive_row":raw,
            }
            revision=sha(canonical_json(normalized).encode("utf-8"))
            if pub and slug and status=="article" and pub==canon_pub and slug==canon_slug and not quarantined:
                # Retain even blocked candidate revisions for diagnosis, but do
                # not mark them accepted/published or update an authoritative pointer.
                db.execute("INSERT OR IGNORE INTO candidate_revisions VALUES (?,?,?,?)",(pub,revision,canonical_json(normalized),run))
            evidence={"normalized":normalized,"page_digest":digest,"page_evidence":{k:v for k,v in page.items() if k!="body_html"},
                      "observed_media":images,"unambiguous_observed_image_url":next(iter(urls)) if len(urls)==1 else None,
                      "redirects":alias,"retirements":retired,"rss":feed.get(slug,[]),"social_ledger":social.get(slug,[]),
                      "sitemaps":sitemap.get(slug,[]),"homepage":home.get(slug,[]),"app":app.get(slug,[])}
            if status=="article":
                # Genuine conflicting evidence still blocks. Otherwise the
                # existing quarantine is a separate non-publishable status,
                # regardless of any advisory findings.
                status="blocked" if any(sev=="block" for sev,_ in local) else "quarantined" if quarantined else "review" if any(sev=="review" for sev,_ in local) else "candidate"
            db.execute("INSERT INTO article_observations VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (run,ordinal,slug,pub,canon_slug,canon_pub,story,status,revision,canonical_json(evidence)))
            if progress and ((ordinal+1)%250==0 or ordinal+1==len(rows)):
                progress(ordinal+1,len(rows))
        reader.verify()
        db.execute("UPDATE audit_runs SET completed_at=? WHERE id=?",(utcnow(),run))
    return run


def report(db, run=None):
    if run is None:
        row=db.execute("SELECT MAX(id) FROM audit_runs WHERE completed_at IS NOT NULL").fetchone()
        run=row[0]
    if run is None:
        raise ValueError("No completed audit")
    summary={r["status"]:r["n"] for r in db.execute("SELECT status,COUNT(*) AS n FROM article_observations WHERE run_id=? GROUP BY status",(run,))}
    issues=[dict(r) for r in db.execute("SELECT severity,code,COUNT(*) AS count FROM audit_issues WHERE run_id=? GROUP BY severity,code ORDER BY CASE severity WHEN 'block' THEN 0 WHEN 'review' THEN 1 ELSE 2 END,count DESC,code",(run,))]
    policy=1
    if "policy_version" in {r["name"] for r in db.execute("PRAGMA table_info(audit_runs)")}:
        policy=db.execute("SELECT policy_version FROM audit_runs WHERE id=?",(run,)).fetchone()[0]
    return {"schema_version":VERSION,"audit_policy_version":policy,"run":run,"mode":"shadow_no_publication","archive_rows":sum(summary.values()),
            "route_status":summary,"issues":issues,
            "blocks":sum(r["count"] for r in issues if r["severity"]=="block"),
            "files_snapshotted":db.execute("SELECT COUNT(*) FROM run_files WHERE run_id=? AND digest IS NOT NULL",(run,)).fetchone()[0],
            "examples":[dict(r) for r in db.execute("SELECT severity,code,slug,detail FROM audit_issues WHERE run_id=? ORDER BY CASE severity WHEN 'block' THEN 0 WHEN 'review' THEN 1 ELSE 2 END,code,slug LIMIT 30",(run,))]}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,default=Path(__file__).resolve().parents[1])
    p.add_argument("--db",type=Path,default=DEFAULT_DB)
    p.add_argument("--report",type=Path,help="Optional detailed JSON report outside the checkout")
    p.add_argument("--strict",action="store_true",help="Return nonzero when review blockers are found")
    p.add_argument("command",choices=("audit","report"))
    a=p.parse_args()
    root=a.root.resolve()
    dbpath=a.db.expanduser().resolve()
    out=a.report.expanduser().resolve() if a.report else None
    if dbpath.is_relative_to(root) or (out and (out.is_relative_to(root) or out==dbpath)):
        p.error("Database and report must be separate files outside the site checkout")
    if not dbpath.exists() and a.command=="report":
        p.error("No existing audit database")
    dbpath.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    if not dbpath.exists():
        dbpath.touch(mode=0o600)
    db=connect(dbpath)
    try:
        if a.command=="audit":
            print("Reading source manifests and building separate shadow content database...",flush=True)
            run=audit(root,db,lambda n,total:print(f"Audited {n:,} / {total:,} archive rows",flush=True))
        else:
            run=None
        result=report(db,run)
        if out:
            out.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
            out.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        print(json.dumps({k:v for k,v in result.items() if k!="examples"},ensure_ascii=False,indent=2))
        print("Separate content database:",dbpath)
        print("No production changes. Candidates require review.")
        return 2 if a.strict and result["blocks"] else 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())

