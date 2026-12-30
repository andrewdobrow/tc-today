"""Fixture tests for the read-only first-publication rehearsal.

The fixture implements the engine's public rendering seam, not the real
production engine. The opt-in integration test below exercises the real
engine in a complete checkout with its normal dependencies installed.
"""
import json
from datetime import datetime
from pathlib import Path
import shutil
import tempfile
import unittest
from zoneinfo import ZoneInfo

from PIL import Image
import first_publication as check
import new_article as new

ROOT = Path(__file__).resolve().parents[1]
IDENT = "12345678-1234-4234-8234-123456789abc"
NOW = datetime(2026, 12, 27, 12, 0, tzinfo=ZoneInfo("America/New_York"))

# Interface fixture: candidate article, RSS, archive route and sitemap.
# All output validation is performed by the actual first_publication module.
ENGINE = r'''
import hashlib, html, json, re
from email.utils import format_datetime, parsedate_to_datetime
from zoneinfo import ZoneInfo
from pathlib import Path
from xml.sax.saxutils import escape
CATEGORIES={"business":{"label":"Business & Development"}}
OUTPUT_DIR=Path(__file__).parents[1]
SITE="https://treasurecoast.today"
def slugify(s):
    import unicodedata
    s=unicodedata.normalize("NFKD",s).encode("ascii","ignore").decode().lower()
    s=re.sub(r"[^a-z0-9\s_-]+","",s).strip()
    return re.sub(r"-+","-",re.sub(r"[\s_]+","-",s)).strip("-")[:80].strip("-")
def _validated_custom_requested_slug(s):return s
def _normalize_custom_slug(s):return str(s or "")
def _custom_publication_key(r):return "id:"+r["custom_id"] if r.get("custom_id") else ""
def _custom_body_hash(s):return hashlib.sha256(s.encode()).hexdigest()
def _custom_story_fingerprint(h,t):return _custom_body_hash(h+t)
def _exact_custom_headline(s):return str(s or "").casefold()
def _custom_publication_identity_match(a,b):return bool(b.get("custom_id") and a["custom_id"]==b["custom_id"])
def _ensure_publication_identity_fields(r):
    r["publication_id"]="publication:"+hashlib.sha256(r["slug"].encode()).hexdigest()[:24]
    r["canonical_publication_id"]=r["publication_id"];r["canonical_slug"]=r["slug"]
def _load_canonical_redirect_slug_map(root):
    return {r["source_slug"]:r["target_slug"] for r in json.loads((root/"data/canonical-redirects.json").read_text())["redirects"]}
def _load_custom_retired_slugs(root):return set(json.loads((root/"data/custom-retirements.json").read_text())["slugs"])
def _load_custom_retirements(root):return set(json.loads((root/"data/custom-retirements.json").read_text())["headlines"])
def _page_head(title,description,canonical_path="",structured_data=None,image_url="",article_meta=None):
    return f'<title>{title}</title><link rel="canonical" href="{SITE+canonical_path}"><meta name="description" content="{description}"><meta property="og:description" content="{description}"><meta property="og:image" content="{image_url}"><meta name="twitter:image" content="{image_url}"><meta property="og:url" content="{SITE+canonical_path}"><script type="application/ld+json">{json.dumps(structured_data)}</script>'
def render_article_page(row,label,key,date,slug):
    path="/articles/"+slug+".html"; image=row["image_url"]
    head=_page_head(row["headline"], row["teaser"],path,{"@type":"NewsArticle","url":SITE+path,"image":[image]},image,{"author":"Andrew Dobrow"})
    if row.get("sponsored"):
        byline='<span class="article-byline article-sponsored-byline">Sponsored by '+html.escape(row["sponsor_name"])+'</span>'
    else:byline='<span class="article-byline">By Andrew Dobrow</span>'
    return '<html><head>'+head+'<link rel="stylesheet" href="/style.css?v=old"></head><body><header class="site-masthead">Old</header><main class="article-page-main"><div class="article-wrap"><a class="article-banner-slot article-ad-banner" href="/subscribe.html"><img src="/images/support-banner.png"></a><div class="article-meta"><span class="article-category">'+label+'</span>'+byline+'</div><div class="article-times">Published</div><h1 class="article-headline">'+row["headline"]+'</h1><div class="article-editorial-grid"><div class="article-main-column"><figure class="article-hero-image"><img src="'+image+'"></figure><div class="article-body"><p>Stub body</p></div><aside class="newsletter-inline-slot newsletter-inline-slot--article">Old newsletter</aside></div><aside class="article-side-rail">Old related</aside></div></div></main><footer class="footer-membership-ask">Get first month for $1</footer><script src="/main.js?v=old"></script></body></html>'
def render_rss_feed(a,b):
    row=json.loads((OUTPUT_DIR/"archive.json").read_text())[0]; url=SITE+"/articles/"+row["slug"]+".html"
    return '<rss xmlns:media="http://search.yahoo.com/mrss/"><channel><item><title>'+escape(row["headline"])+'</title><description>'+escape(row["teaser"][:1200])+'</description><guid>'+url+'</guid><link>'+url+'</link><pubDate>'+row["first_published"]+'</pubDate><media:content url="'+row["image_url"]+'"/></item></channel></rss>'
def update_sitemap(rows):
    return '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'+''.join('<url><loc>'+SITE+'/articles/'+row["slug"]+'.html</loc></url>' for row in rows)+'</urlset>'
'''


def fixture_home():
    from scripts import apply_design_v8 as design
    return ('<html data-tct-design="v8"><head><link rel="stylesheet" href="/style.css?v=current">'
            + ''.join('<link rel="stylesheet" href="/'+name+'">' for name in design.SHARED_STACK)
            + '</head><body><header class="site-masthead">Current TCT</header><footer>TCT</footer><script src="/main.js?v=current"></script></body></html>')


def reference_article(slug):
    return ('<html><head><link rel="canonical" href="https://treasurecoast.today/articles/'+slug+'.html">'
            '<script data-tct-mediavine-member-gate data-tct-mediavine-src="//scripts.mediavine.com/tags/example.js" src="/member-ad-gate.js?v=current"></script>'
            '</head><body><h1 class="article-headline">Current story</h1><div class="article-body"><p>Current copy.</p></div>'
            '<!-- TCT_ARTICLE_READER_SUPPORT_START --><section class="tct-article-reader-support"><a href="https://donate.stripe.com/example">One-time contribution</a></section><!-- TCT_ARTICLE_READER_SUPPORT_END -->'
            '<aside class="newsletter-inline-slot newsletter-inline-slot--article"><script async data-uid="30e15672d3" src="https://treasure-coast-today.kit.com/30e15672d3/index.js"></script></aside>'
            '<footer><div class="footer-donation-ask">Every story stays free</div></footer>'
            '<script async data-uid="bdf645fbde" src="https://treasure-coast-today.kit.com/bdf645fbde/index.js"></script></body></html>')

def saved(image="/images/rehearsal.webp", **changes):
    p = new.empty_payload() | {
        "headline": 'Stuart & the new library: "A test"',
        "teaser": 'A quoted "teaser" & local news.',
        "body_html": '<h2>Details</h2><p>Read <strong>more</strong> <a href="https://example.org/">here</a>.</p>',
        "category": "business", "county": "martin", "town": "Stuart", "publish_on": NOW.date().isoformat(),
        "image_url": image,
        "carousel_json": json.dumps([{"url": image, "alt":"A library", "caption":"Preview caption", "credit":"TCT"}]),
    } | changes
    return {"id": IDENT, "revision": 1, "saved_at": NOW.isoformat(), "payload": new.validate(p)}


class RehearsalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / "source"
        self.runtime = self.base / "runtime"
        for p in ("scripts", "data", "articles", "images"):
            (self.root / p).mkdir(parents=True)
        self.runtime.mkdir()
        (self.root/"newsroom").mkdir()
        for module in (ROOT/"newsroom").glob("*.py"):
            if not module.name.startswith("test_"):
                shutil.copyfile(module,self.root/"newsroom"/module.name)
        (self.root / "scripts/__init__.py").touch()
        (self.root / "scripts/generate.py").write_text(ENGINE)
        for name in ("build_audience_features.py", "audience_discovery.py", "editorial_chronology.py", "apply_design_v8.py"):
            shutil.copyfile(ROOT / "scripts" / name, self.root / "scripts" / name)
        (self.root / "archive.json").write_text(json.dumps([{"slug":"existing","headline":"Existing article","date":"2026-12-26","category_key":"martin","category_label":"Martin County"}]))
        (self.root / "custom_articles.json").write_text("[]")
        (self.root / "about.html").write_text(fixture_home())
        (self.root / "index.html").write_text(fixture_home())
        (self.root / "articles/existing.html").write_text(reference_article("existing"))
        (self.root / "data/canonical-redirects.json").write_text('{"redirects":[]}')
        (self.root / "data/custom-retirements.json").write_text('{"slugs":[],"headlines":[]}')
        Image.new("RGB",(640,480),"white").save(self.root/"images/rehearsal.webp")
    def run_check(self, record=None):
        return check.prepare(self.root, record or saved(), self.runtime, now=NOW)
    def test_exact_article_and_discovery_readback(self):
        before = {str(p.relative_to(self.root)):p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        r = self.run_check()
        self.assertEqual(r["archive_count_after"],2)
        self.assertEqual(r["archive_count_before"],1)
        self.assertEqual(r["photo_count"],1)
        self.assertIn("Current free-news article presentation",r["checks"])
        self.assertEqual(r["slug"],new.proposed_slug(saved()["payload"]))
        self.assertFalse(r["production_enabled"])
        self.assertEqual(before,{str(p.relative_to(self.root)):p.read_bytes() for p in self.root.rglob("*") if p.is_file()})
        self.assertEqual(list(self.runtime.iterdir()),[])
    def test_legacy_reference_fail_closed(self):
        path=self.root/"articles/existing.html"
        path.write_text(path.read_text().replace("footer-donation-ask","footer-membership-ask"))
        with self.assertRaisesRegex(check.PreflightError,"No recent canonical free-news article"):self.run_check()

    def test_sponsored_presentation_retains_ad_free_policy(self):
        r=self.run_check(saved(sponsor_name="Example Sponsor",sponsor_url="https://example.org/"))
        self.assertIn("Current free-news article presentation",r["checks"])

    def test_collision_and_retirement_block(self):
        route = new.proposed_slug(saved()["payload"])
        path = self.root / "data/canonical-redirects.json"
        path.write_text(json.dumps({"redirects":[{"source_slug":route,"target_slug":"old"}]}))
        with self.assertRaisesRegex(check.PreflightError,"published, redirected or retired"):self.run_check()
        path.write_text('{"redirects":[]}')
        (self.root / "data/custom-retirements.json").write_text(json.dumps({"slugs":[route],"headlines":[]}))
        with self.assertRaisesRegex(check.PreflightError,"published, redirected or retired"):self.run_check()
    def test_manual_same_title_not_deduplicated(self):
        draft=saved();title=draft["payload"]["headline"]
        archive=self.root/"archive.json"
        rows=json.loads(archive.read_text())
        rows[0]["headline"]=title
        rows[0]["is_custom"]=True
        archive.write_text(json.dumps(rows))
        (self.root/"data/custom-retirements.json").write_text(json.dumps({"slugs":[],"headlines":[title]}))
        (self.root/"custom_articles.json").write_text(json.dumps([{"headline":title,"slug":"2026-12-26-other"}]))
        # A broad editorial matcher must never be called by manual creation.
        engine=self.root/"scripts/generate.py"
        engine.write_text(ENGINE+'\ndef _custom_publication_identity_match(*args):raise AssertionError("Forbidden editorial dedupe")\n')
        before=archive.read_bytes()
        result=self.run_check(draft)
        self.assertEqual(result["archive_count_after"],2)
        self.assertEqual(archive.read_bytes(),before)
        # Real collision still stops instead of selecting another publication.
        rows[0]["slug"]=new.proposed_slug(draft["payload"])
        archive.write_text(json.dumps(rows))
        with self.assertRaisesRegex(check.PreflightError,"exact publication ID, custom ID or URL"):self.run_check(draft)

    def test_future_date_and_missing_local_photo_block(self):
        with self.assertRaisesRegex(check.PreflightError,"today's Eastern date"):self.run_check(saved(publish_on="2026-12-28"))
        with self.assertRaisesRegex(check.PreflightError,"missing"):self.run_check(saved("/images/missing.webp"))
    def test_renderer_cannot_write_frozen_source(self):
        path=self.root/"scripts/generate.py"
        path.write_text(ENGINE+'\n(OUTPUT_DIR/"forbidden.txt").write_text("forbidden")\n')
        with self.assertRaisesRegex(check.PreflightError,"PermissionError"):self.run_check()
        self.assertFalse((self.root/"forbidden.txt").exists())
    def test_renderer_cannot_open_network(self):
        path=self.root/"scripts/generate.py"
        path.write_text(ENGINE+'\nimport socket\nsocket.socket()\n')
        with self.assertRaisesRegex(check.PreflightError,"PermissionError"):self.run_check()
    def test_social_mismatch_fails(self):
        path=self.root/"scripts/generate.py"
        path.write_text(ENGINE.replace('content="{image_url}"><meta name="twitter:image"', 'content="https://example.org/wrong.webp"><meta name="twitter:image"'))
        with self.assertRaisesRegex(check.PreflightError,"metadata failed"):self.run_check()
    def test_preview_rehearsal_is_not_approval(self):
        record=saved()
        markup=new.preview(record,csrf="test",can_check=True,rehearsal=self.run_check(record))
        self.assertIn("Check with site engine",markup)
        self.assertIn("Site-engine rehearsal passed",markup)
        self.assertIn("Still required before publication",markup)
        self.assertNotIn("Publish approved",markup)


class RealEngineIntegration(unittest.TestCase):
    @unittest.skipUnless(__import__("os").environ.get("TCT_RUN_ENGINE_REHEARSAL")=="1",
                         "opt-in full frozen checkout and installed engine dependencies required")
    def test_real_engine_rehearsal(self):
        # A non-publishable fixture story, using a real frozen image. Never
        # writes anything to the checkout; does not create database state.
        self.assertTrue((ROOT/"archive.json").is_file())
        archive=json.loads((ROOT/"archive.json").read_text(encoding="utf-8"))
        photo=None
        for row in reversed(archive):
            url=row.get("image_url") or ""
            if not isinstance(url,str) or not url.startswith("https://treasurecoast.today/images/"):
                continue
            try:
                check.local_photo(ROOT,url)
            except (ValueError,OSError):
                continue
            photo=url
            break
        self.assertIsNotNone(photo,"Need a real local image from the frozen archive")
        now=datetime.now(ZoneInfo("America/New_York"))
        draft=saved(photo,headline="TCT first-publication rehearsal fixture — not for publication",publish_on=now.date().isoformat())
        with tempfile.TemporaryDirectory() as tmp:
            result=check.prepare(ROOT,draft,tmp,now=now)
        self.assertEqual(result["photo_count"],1)
        self.assertFalse(result["production_enabled"])
