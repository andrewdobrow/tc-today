"""Read-only first-publication rehearsal against the frozen TCT engine.

This is deliberately NOT an authority event or a release receipt. The draft
and its exact revision stay private. Only the existing staging publisher may
publish approved changes. The isolated child renders a prospective new article
and verifies discovery/metadata without running the generation pipeline,
fetching sources, invoking a model, or writing into the frozen source.
"""
from __future__ import annotations

from contextlib import redirect_stdout
from datetime import datetime
from email.utils import format_datetime, parsedate_to_datetime
import hashlib
import html
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import new_article as new
from content_contract import ArticlePage, SITE, canonical_json
from stage_copy import render_body
from stage_publish import FIGURE, attr, opener, gallery_figure, sponsored_stage_transform

ET_ZONE = ZoneInfo("America/New_York")
MAX_INPUT = 480000
MAX_MEDIA = 128 * 1024 * 1024


class PreflightError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise PreflightError(message)


def read_json(path, kind):
    value = json.loads(path.read_text(encoding="utf-8"))
    require(isinstance(value, kind), "The frozen source has an invalid required index.")
    return value


def sha(data):
    return hashlib.sha256(data).hexdigest()


def check_draft(saved, now):
    saved = new.record(saved, saved["id"])
    p = saved["payload"]
    require(p["teaser"] and p["body"].strip(), "Add a teaser and article body first.")
    require(p["byline"] == "Andrew Dobrow", "First-publication rehearsal currently supports Andrew Dobrow's byline.")
    require(bool(p["sponsor_name"]) == bool(p["sponsor_url"]), "Sponsored articles need both the sponsor name and website.")
    require(p["publish_on"] == now.astimezone(ET_ZONE).date().isoformat(),
            "Choose today's Eastern date for this rehearsal. Scheduled and backdated publication are not enabled.")
    # The legacy engine inserts raw titles in HTML and JavaScript. No markup
    # or control characters in any draft-authored plain-text metadata.
    for key in ("headline", "teaser", "byline", "sponsor_name", "town"):
        require(not any(ch in "<>" or ord(ch) < 32 for ch in p[key]),
                "Remove markup or line breaks from headline, teaser and publication metadata.")
    photos = json.loads(p["carousel_json"])
    require(1 <= len(photos) <= 12, "Choose between one and twelve article photos (the current engine limit).")
    require(all(x.get("alt", "").strip() for x in photos), "Add alternative text to each photo.")
    try:
        render_body("", p["body_html"], bool(p["sponsor_name"]))
    except (ValueError, TypeError):
        raise PreflightError("The formatting in this saved body is not supported by the publication renderer.") from None
    return p, photos


def local_photo(root, url):
    """Only exact image files in the frozen checkout are proof of local bytes."""
    u = urlsplit(url)
    require(u.scheme == "https" and u.netloc == "treasurecoast.today"
            and not u.query and not u.fragment and re.fullmatch(r"/images/(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\.(?:webp|jpe?g|png|avif)", u.path, re.I),
            "Use a photo in the frozen TCT image library or upload it to the private media library.")
    path = root / u.path.lstrip("/")
    require(path.resolve() == path and path.is_relative_to(root) and path.is_file()
            and not any(part in (".", "..") for part in u.path.split("/")),
            "A selected photo is missing from the frozen image library.")
    from PIL import Image
    require(0 < path.stat().st_size <= 16 * 1024 * 1024, "Selected image exceeds the rehearsal limit.")
    with Image.open(path) as im:
        require(im.format in {"JPEG", "PNG", "WEBP", "AVIF"} and 0 < im.width * im.height <= 40_000_000,
                "Selected image has an unsupported format or dimensions.")
        im.verify()
    return {"url": url, "digest": sha(path.read_bytes()), "size": path.stat().st_size}


def verify_photos(root, photos, backend=None, storage=None):
    from staging_media import receipt_identity
    import shared_media as sm
    mapped, proofs = [], []
    total = 0
    for photo in photos:
        url = photo["url"]
        if url.startswith("tct-media:"):
            digest = sm.media_store.digest_of_reference(url)
            require(digest and backend is not None and storage is not None,
                    "Private uploaded photo verification is unavailable.")
            require(getattr(backend, "_url", None) == "https://utnmiraoegzopctpzxdg.supabase.co"
                    and getattr(storage.machine, "url", None) == "https://utnmiraoegzopctpzxdg.supabase.co",
                    "Photo verification requires the isolated staging project.")
            storage.verify_identity()
            asset = sm.validate_asset(backend.media_read(digest))
            require(asset["digest"] == digest and total + asset["size"] <= MAX_MEDIA,
                    "Private image identity or total rehearsal byte limit failed.")
            content = storage.get(asset["original_key"], digest, asset["size"], asset["mime"])
            receipt = receipt_identity(content)
            require(receipt["digest"] == digest and receipt["storage_key"] == asset["original_key"]
                    and all(receipt[k] == asset[k] for k in ("size", "mime", "width", "height")),
                    "Private image bytes differ from the stored original.")
            proof = {"url": receipt["public_url"], "digest": digest, "size": receipt["size"], "receipt": receipt}
        else:
            proof = local_photo(root, url)
        total += proof["size"]
        require(total <= MAX_MEDIA, "Selected photos exceed the total rehearsal byte limit.")
        mapped.append(dict(photo, url=proof["url"]))
        proofs.append(proof)
    require(len({p["url"] for p in mapped}) == len(mapped), "Multiple photos resolve to the same delivery URL.")
    return mapped, proofs


def prepare(root, saved, directory, *, backend=None, storage=None, now=None, include_material=False, identity=None):
    """Run one read-only bounded engine check; return small private evidence only."""
    root = Path(root).resolve()
    directory = Path(directory).resolve()
    require(not directory.is_relative_to(root), "Use a private runtime directory outside the frozen source.")
    now = now or datetime.now(ET_ZONE)
    p, photos = check_draft(saved, datetime.fromisoformat(identity["first_published"]) if identity else now)
    mapped, proofs = verify_photos(root, photos, backend, storage)
    payload = {"saved": saved, "photos": mapped, "proofs": proofs, "now": now.isoformat()}
    if identity:payload["identity"]=identity
    raw = canonical_json(payload).encode()
    require(len(raw) <= MAX_INPUT, "First-publication rehearsal input exceeds the limit.")
    # No production credentials, Git access, or network in the renderer child.
    # stdout contains only a bounded receipt; do not log draft contents.
    env = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ") if k in os.environ}
    with tempfile.TemporaryDirectory(prefix="new-story-check-", dir=directory) as tmp:
        env.update(HOME=tmp, TMPDIR=tmp, TCT_CUSTOM_ONLY="1", TCT_ARTICLE_IMAGE_MODE="external",
                   PYTHONDONTWRITEBYTECODE="1", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0")
        entry = root / "newsroom/first_publication.py"
        require(entry.is_file() and entry.read_bytes() == Path(__file__).read_bytes(),
                "The frozen source does not contain the matching rehearsal code.")
        command = [sys.executable, "-I", "-B", str(entry), "--child", str(root), tmp]
        try:
            r = subprocess.run(command, input=raw, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               cwd=tmp, env=env, timeout=90, check=False)
        except subprocess.TimeoutExpired:
            raise PreflightError("The isolated renderer timed out. The saved draft is unchanged.") from None
        require(len(r.stdout) <= 16384, "The renderer returned an unexpected response.")
        try:
            result = json.loads(r.stdout)
        except (ValueError, UnicodeError):
            raise PreflightError("The frozen engine could not complete the rehearsal. No publication was attempted.") from None
        if r.returncode:
            # Only predefined, non-content-bearing failure reasons leave child.
            message = result.get("error") if isinstance(result, dict) else None
            raise PreflightError(message if isinstance(message, str) and len(message) <= 300
                                 else "The frozen engine could not complete the rehearsal.")
        require(isinstance(result, dict) and result.get("mode") == "private-first-publication-rehearsal"
                and result.get("draft_digest") == sha(canonical_json(saved).encode())
                and result.get("production_enabled") is False, "Rehearsal response did not match this saved revision.")
        if include_material:
            result["material"]={"photos":mapped,"proofs":[{k:v for k,v in proof.items() if k!="receipt"} for proof in proofs],
                                "receipts":[proof["receipt"] for proof in proofs if "receipt" in proof]}
        return result


def engine_row(engine, root, archive, saved, photos, stamp, identity=None):
    p = saved["payload"]
    # Use the engine's exact normalization, not the approximate draft preview.
    slug = engine._validated_custom_requested_slug(p["publish_on"] + "-" + engine.slugify(p["headline"]))
    if identity:slug=engine._validated_custom_requested_slug(identity["slug"])
    require((identity and slug==identity["slug"] and slug[:10]==p["publish_on"]) or (engine.slugify(p["headline"]) and slug == new.proposed_slug(p)), "The headline cannot form a canonical route.")
    custom_id = "cms-" + saved["id"]
    row = {
        "slug": slug, "headline": p["headline"], "teaser": p["teaser"], "body": p["body"],
        "category_key": p["category"], "category_label": engine.CATEGORIES[p["category"]]["label"],
        "category_keys": [p["category"]], "county_keys": [p["county"]] if p["county"] in ("martin", "st_lucie", "indian_river") else [],
        "town": p["town"], "date": p["publish_on"], "lastmod": p["publish_on"],
        "first_published": format_datetime(stamp), "published_raw": format_datetime(stamp),
        "image_url": photos[0]["url"], "image_credit": photos[0].get("credit", ""),
        "source_image_url": photos[0]["url"], "carousel_images": photos,
        "is_custom": True, "authoritative_custom": True, "article_type": "custom_article",
        "custom_id": custom_id, "unique_slug": True, "is_fallback_image": False,
    }
    if p["sponsor_name"]:
        row.update(sponsored=True, sponsor_name=p["sponsor_name"], sponsor_url=p["sponsor_url"])
    row["custom_publication_key"] = engine._custom_publication_key(row)
    require(row["custom_publication_key"] == "id:" + custom_id, "The engine rejected the draft's custom identity.")
    row["custom_headline_key"] = engine._exact_custom_headline(row["headline"])
    row["custom_body_hash"] = engine._custom_body_hash(row["body"])
    row["custom_fingerprint"] = engine._custom_story_fingerprint(row["headline"], row["teaser"])
    engine._ensure_publication_identity_fields(row)
    require(not identity or row["publication_id"]==identity["publication_id"], "Reserved publication identity changed.")
    # Check exact paths, both directions of redirects, retired slugs/headlines
    # and previous identities, including article rows outside the CMS catalog.
    redirects = read_json(root / "data/canonical-redirects.json", dict)
    retirements = read_json(root / "data/custom-retirements.json", dict)
    require(isinstance(redirects.get("redirects"), list) and isinstance(retirements.get("slugs", []), list),
            "Canonical route indexes have unsupported formats.")
    reserved = set(engine._load_canonical_redirect_slug_map(root).items())
    require(not any(slug in pair for pair in reserved)
            and slug not in engine._load_custom_retired_slugs(root)
            and row["custom_headline_key"] not in engine._load_custom_retirements(root)
            and not (root / "articles" / (slug + ".html")).exists(),
            "The proposed route is already published, redirected or retired. Review the existing story.")
    require(not any(isinstance(x, dict) and (
        slug in (x.get("slug"), x.get("canonical_slug"))
        or row["publication_id"] in (x.get("publication_id"), x.get("canonical_publication_id"))
        or engine._custom_publication_identity_match(row, x)
        or engine._exact_custom_headline(x.get("headline")) == row["custom_headline_key"]
    ) for x in archive), "This draft matches an existing canonical identity or headline. Edit the existing story instead.")
    # The live queue can already have a pending explicit identity or route.
    queued = read_json(root / "custom_articles.json", list)
    require(not any(isinstance(x, dict) and (engine._custom_publication_key(x) == row["custom_publication_key"]
                or engine._normalize_custom_slug(x.get("slug")) == slug
                or engine._exact_custom_headline(x.get("headline")) == row["custom_headline_key"]) for x in queued),
            "The existing custom-article queue already contains this story.")
    return row


def rendered_page(engine, p, row):
    # The legacy renderer strips quotes from description and inserts raw meta
    # attributes. Escape the existing head-renderer's attribute arguments at
    # this private seam; do not change engine identity or social-image logic.
    old_head = engine._page_head
    def safe_head(title, description, canonical_path="", structured_data=None, image_url="", article_meta=None):
        require(structured_data is not None, "Article renderer did not supply structured data.")
        structured_data = dict(structured_data)
        structured_data["description"] = p["teaser"]
        structured_data["isAccessibleForFree"] = True
        structured_data.pop("hasPart", None)
        # Use machine-readable timestamps while the archive retains engine RFC time.
        stamp = parsedate_to_datetime(row["first_published"]).isoformat()
        structured_data["datePublished"] = structured_data["dateModified"] = stamp
        return old_head(html.escape(title, quote=True), html.escape(p["teaser"], quote=True),
                        canonical_path, structured_data, html.escape(image_url, quote=True),
                        {k: html.escape(v, quote=True) for k, v in (article_meta or {}).items()})
    engine._page_head = safe_head
    try:
        # Keep original text for the engine's metadata, related and sharing code.
        hero = dict(row)
        markup = engine.render_article_page(hero, row["category_label"], row["category_key"], row["date"], row["slug"])
    finally:
        engine._page_head = old_head
    original = ArticlePage(markup).evidence()
    require(original["body_count"] == 1 and not original["unclosed_body"], "Article renderer did not produce an exact article body.")
    old_body = original["body_html"]
    require(markup.count('<div class="article-body">' + old_body + '</div>') == 1, "Article body slot is ambiguous.")
    body = render_body("", p["body_html"], bool(p["sponsor_name"]))
    markup = markup.replace('<div class="article-body">' + old_body + '</div>', '<div class="article-body">' + body + '</div>', 1)
    markup, n = re.subn(r'(<h1 class="article-headline">).*?(</h1>)',
                        lambda m: m[1] + html.escape(p["headline"]) + m[2], markup, flags=re.S)
    require(n == 1, "Article headline slot is ambiguous.")
    # Reuse the existing CMS gallery renderer, which preserves per-photo credits.
    figures = [m for m in FIGURE.finditer(markup) if "article-hero-image" in (attr(opener(m.group()), "class") or "").split()]
    require(len(figures) == 1, "Article renderer did not produce a unique photo gallery.")
    f = figures[0]
    markup = markup[:f.start()] + gallery_figure(row["carousel_images"]) + markup[f.end():]
    if p["sponsor_name"]:
        markup = sponsored_stage_transform(markup, row["slug"])
    return markup, body


def verify_page(markup, row, p, body):
    evidence = ArticlePage(markup).evidence()
    canonical = SITE + "/articles/" + row["slug"] + ".html"
    img = row["image_url"]
    require(evidence["canonical_links"] == [canonical] and evidence["headline"] == p["headline"]
            and evidence["body_count"] == 1 and evidence["body_html"] == body
            and not evidence["unclosed_body"] and not evidence["invalid_jsonld_count"],
            "Canonical article, headline or rich body failed exact readback.")
    photos = row["carousel_images"]
    require(gallery_figure(photos) in markup, "Rendered photo captions or credits differ from the saved draft.")
    require([(i.get("src"), i.get("alt")) for i in evidence["hero_images"]]
            == [(x["url"], x.get("alt", "")) for x in photos], "Rendered photo order or alternative text differs from the saved draft.")
    for field, value in (("og:image", img), ("twitter:image", img), ("og:url", canonical),
                         ("og:description", p["teaser"]), ("description", p["teaser"])):
        require(evidence["meta"].get(field) == [value], "Social or search metadata failed exact readback.")
    schemas = [x for x in evidence["article_schemas"] if x.get("@type") == "NewsArticle"]
    require(len(schemas) == 1 and schemas[0].get("image") == [img]
            and schemas[0].get("url") == canonical and schemas[0].get("description") == p["teaser"]
            and schemas[0].get("isAccessibleForFree") is True and "hasPart" not in schemas[0],
            "NewsArticle structured metadata differs from the prospective story.")
    require(evidence["sponsored_markup"] == bool(p["sponsor_name"]), "Sponsored labeling failed readback.")
    if p["sponsor_name"]:
        require(evidence["sponsored_ad_free_marker"] and not evidence["ad_loaders"], "Sponsored ad-free policy failed readback.")
    else:
        require("Andrew Dobrow" in evidence["byline"], "Article byline failed readback.")
    return canonical


def sandbox(work):
    """Python audit-hook defense in depth for the trusted frozen renderer."""
    work = Path(work).resolve()
    def allowed(path):
        if type(path) is int:
            return path in (1, 2)
        try:
            return Path(os.fsdecode(path)).resolve().is_relative_to(work)
        except (ValueError, TypeError, OSError):
            return False
    def audit(event, args):
        if event.startswith("socket.") or event in {"subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.fork", "os.forkpty"}:
            raise PermissionError("Network and subprocesses are disabled in first-publication rehearsal.")
        if event == "open":
            path, mode, flags = args
            if (any(c in (mode or "") for c in "wax+") or flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND)) and not allowed(path):
                raise PermissionError("Rehearsal writes must stay in temporary output.")
        if event in {"os.mkdir", "os.remove", "os.rmdir", "os.chmod", "os.chown", "os.utime", "os.truncate", "os.unlink"} and not allowed(args[0]):
            raise PermissionError("Rehearsal mutations must stay in temporary output.")
        if event in {"os.rename", "os.replace", "os.link", "os.symlink"} and not all(allowed(p) for p in args[:2]):
            raise PermissionError("Rehearsal mutations must stay in temporary output.")
    sys.addaudithook(audit)


def child(root, work, payload):
    saved = payload["saved"]
    stamp = datetime.fromisoformat(payload["now"]).astimezone(ET_ZONE).replace(microsecond=0)
    identity=payload.get("identity")
    if identity:stamp=datetime.fromisoformat(identity["first_published"])
    p, originals = check_draft(saved, stamp)
    photos = payload["photos"]
    proofs = payload["proofs"]
    require(len(photos) == len(proofs) == len(originals), "Photo proof count mismatch.")
    for original, photo, proof in zip(originals, photos, proofs):
        require({k:v for k,v in original.items() if k != "url"} == {k:v for k,v in photo.items() if k != "url"}
                and photo["url"] == proof["url"] and re.fullmatch(r"[0-9a-f]{64}", proof["digest"])
                and type(proof["size"]) is int and 0 < proof["size"] <= 16 * 1024 * 1024,
                "Photo proof metadata differs from the saved draft.")
        if original["url"].startswith("tct-media:"):
            require(original["url"] == "tct-media:sha256:" + proof["digest"]
                    and re.fullmatch(r"https://tct-newsroom-staging\.anjrued123\.workers\.dev/images/newsroom-private/"
                                     + proof["digest"] + r"\.(?:jpg|jpeg|png|webp)", photo["url"]),
                    "Photo proof is not scoped to private staging.")
        else:
            require(photo["url"] == original["url"], "The photo proof changed the original image URL.")
    sys.path[:0] = [str(root), str(root / "newsroom"), str(root / "scripts")]
    sandbox(work)
    from scripts import generate as engine
    from scripts import build_audience_features as audience, apply_design_v8 as design
    import article_presentation
    archive = read_json(root / "archive.json", list)
    row = engine_row(engine, root, archive, saved, photos, stamp,identity=identity)
    # No call to main(), load_custom_articles(), normal generation, archive
    # repair or publish. RSS receives ONLY the new row in isolated output.
    engine.OUTPUT_DIR = work
    (work / "articles").mkdir()
    (work / "data").mkdir()
    markup, body = rendered_page(engine, p, row)
    try:
        markup = article_presentation.render(root, markup, row, archive, body, audience=audience, design=design)
    except article_presentation.PresentationError as exc:
        raise PreflightError(str(exc)) from None
    page = work / "articles" / (row["slug"] + ".html")
    page.write_text(markup, encoding="utf-8")
    canonical = verify_page(markup, row, p, body)
    (work / "archive.json").write_text(canonical_json([row]), encoding="utf-8")
    engine.CURRENT_RUN_CUSTOM_PUBLICATION_BINDINGS = [{"slug": row["slug"], "action": "created"}]
    feed = engine.render_rss_feed([], None)
    items = ET.fromstring(feed).findall("./channel/item")
    require(len(items) == 1 and items[0].findtext("guid") == canonical and items[0].findtext("link") == canonical
            and items[0].findtext("title") == p["headline"] and items[0].findtext("description") == p["teaser"][:1200]
            and parsedate_to_datetime(items[0].findtext("pubDate")) == stamp,
            "RSS item identity, copy or publication time failed readback.")
    media = items[0].find("{http://search.yahoo.com/mrss/}content")
    require(media is not None and media.get("url") == row["image_url"], "RSS photo differs from the article.")
    after = read_json(work / "archive.json", list)
    require(len(after) == 1 and all(after[0].get(k) == v for k,v in row.items()),
            "The RSS renderer changed the approved article row.")
    verify_page(page.read_text(encoding="utf-8"), row, p, body)
    # Rehearse actual archive/search renderers with all frozen rows plus ONE new row.
    # Existing archive rows are retained verbatim, not reprocessed by the news engine.
    audience.ROOT = work
    # The actual archive renderer extracts shared masthead/footer from a
    # rendered page. Supply exact frozen chrome inputs, not a new template.
    for name in ("about.html", "newsroom.html", "contact.html", "index.html"):
        source = root / name
        if source.is_file():
            (work / name).write_bytes(source.read_bytes())
    before = canonical_json(archive)
    audience.render_searchable_archive(archive + after)
    audience.write_story_index(archive + after)
    require(canonical_json(archive) == before, "Archive renderer altered existing source rows.")
    search = read_json(work / "data/story-index.json", dict)["stories"].get(row["slug"])
    require(isinstance(search, dict) and search.get("url") == "/articles/" + row["slug"] + ".html"
            and search.get("headline") == row["headline"], "The new article is absent from the story index.")
    require((work / "archive.html").read_text(encoding="utf-8").count('href="/articles/' + row["slug"] + '.html"') == 1,
            "The searchable archive did not render exactly one new article link.")
    sitemap = ET.fromstring(engine.update_sitemap([row]))
    locs = [x.text for x in sitemap.findall(".//{http://www.sitemaps.org/schemas/sitemap/0.9}loc")]
    require(locs.count(canonical) == 1, "The sitemap renderer did not produce an exact new article URL.")
    return {"mode": "private-first-publication-rehearsal", "production_enabled": False,
            "draft_digest": sha(canonical_json(saved).encode()), "revision": saved["revision"],
            "slug": row["slug"], "publication_id": row["publication_id"], "photo_count": len(photos),
            "archive_count_before": len(archive), "archive_count_after": len(archive) + 1,
            "checks": ["Canonical identity and route", "Article body, byline and gallery", "RSS item and social metadata",
                       "Searchable archive and story index", "Sitemap entry", "Current free-news article presentation"],
            "not_ready": ["Homepage/category placement", "Atomic route reservation and approval ledger", "Private Worker release"]}


if __name__ == "__main__":
    # This entry point is internal to the authenticated CMS, not a deployment CLI.
    if len(sys.argv) != 4 or sys.argv[1] != "--child":
        raise SystemExit("Use the private CMS first-publication rehearsal.")
    try:
        raw = sys.stdin.buffer.read(MAX_INPUT + 1)
        require(len(raw) <= MAX_INPUT, "Rehearsal input exceeds the limit.")
        with redirect_stdout(sys.stderr):
            result = child(Path(sys.argv[2]).resolve(), Path(sys.argv[3]).resolve(), json.loads(raw))
        print(canonical_json(result))
    except PreflightError as exc:
        print(canonical_json({"error": str(exc)}))
        raise SystemExit(1)
    except Exception as exc:
        # Safe diagnostic: exception class and terminal code location(s), never
        # exception message, draft text, private URLs, absolute paths or secrets.
        import traceback
        frames = traceback.extract_tb(exc.__traceback__)[-3:]
        locations = " > ".join(f"{Path(frame.filename).name}:{frame.lineno}:{frame.name}"
                               for frame in frames
                               if re.fullmatch(r"[A-Za-z0-9_.-]+", Path(frame.filename).name)
                               and re.fullmatch(r"[A-Za-z0-9_<>]+", frame.name))
        reason = type(exc).__name__
        if isinstance(exc, ModuleNotFoundError) and re.fullmatch(r"[A-Za-z0-9_.]{1,80}", exc.name or ""):
            reason += ": " + exc.name
        print(canonical_json({"error": ("Isolated engine check failed (" + reason + "). " + locations)[:290]}))
        raise SystemExit(1)
