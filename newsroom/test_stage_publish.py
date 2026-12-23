import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from content_contract import connect as audit_connect, audit
from newsroom import connect, import_archive, get_article, save_draft, FIELDS, latest, preflight_page
from test_content_contract import row, page, SITE
from test_media_publish import image_bytes, Image
from media_store import upload
from stage_publish import stage_media, verify_stage, rollback_stage, patch_cards, patch_article, patch_data_cards

@unittest.skipIf(Image is None,"Pillow required")
class StageTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.base=Path(self.temp.name);self.root=self.base/"site"
        (self.root/"articles").mkdir(parents=True);(self.root/"data").mkdir();(self.root/"stuart").mkdir()
        self.r=row();self.slug=self.r["slug"];self.url=SITE+"/articles/"+self.slug+".html"
        self.other=row("2026-12-22-other","publication:other")
        self.other.update(headline="Different article")
        self.write("archive.json",[self.r,self.other])
        for rel,obj in {
            "data/canonical-redirects.json":{"redirects":[]},
            "data/custom-retirements.json":{"slugs":[],"headlines":[]},
            "data/article-image-overrides.json":{"overrides":{}},
            "data/editorial_story_registry.json":{"stories":{}},
            "data/editorial_state.json":{},
            "data.json":{"front_page":{"hero":{"headline":self.r["headline"],"teaser":self.r["teaser"],"published":self.r["first_published"],"image_url":self.r["image_url"]},"cards":[]}},
            "data/top-news-app-feed.json":{"hero":{"slug":self.slug},"top_stories":[],"more_news":[]},
            "data/rss-social-image-authority.json":{"items":[{"slug":self.slug,"image_url":self.r["image_url"]}]},
            "custom_articles.json":[],
        }.items(): self.write(rel,obj)
        self.card=f'<a href="{self.url}"><img src="{self.r["image_url"]}" alt=""></a>'
        self.other_card=f'<a href="/articles/{self.other["slug"]}.html"><img src="{self.r["image_url"]}" alt=""></a>'
        for rel in ("index.html","stuart/index.html"):
            (self.root/rel).write_text(self.card+self.other_card,encoding="utf-8")
        # Real single-image pages include shared carousel JS selectors. A
        # string search in source would incorrectly classify these as galleries.
        (self.root/"articles"/(self.slug+".html")).write_text(page(self.r).replace("</body>",'<script>document.querySelectorAll("[data-tct-carousel]")</script></body>'),encoding="utf-8")
        (self.root/"articles"/(self.other["slug"]+".html")).write_text(page(self.other)+self.card,encoding="utf-8")
        feed='<rss xmlns:media="http://search.yahoo.com/mrss/"><channel><item><link>'+self.url+'</link><guid>'+self.url+'</guid><pubDate>'+self.r["first_published"]+'</pubDate><media:content url="'+self.r["image_url"]+'" medium="image"/></item></channel></rss>'
        (self.root/"feed.xml").write_text(feed,encoding="utf-8")
        (self.root/"sitemap.xml").write_text('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"/>')
        self.db=connect(":memory:");import_archive(self.db,self.root)
        self.a=get_article(self.db,self.slug)
        self.asset=upload(self.db,image_bytes(),"stage-test.png")
        v={k:self.a[k] for k in FIELDS};v["image_url"]=self.asset["reference"]
        save_draft(self.db,self.slug,0,self.a["digest"],v)
        self.audit_path=self.base/"audit.sqlite3"
        self.run_audit()
    def tearDown(self):
        self.db.close();self.temp.cleanup()
    def write(self,rel,obj):
        (self.root/rel).write_text(json.dumps(obj),encoding="utf-8")
    def run_audit(self):
        d=audit_connect(self.audit_path)
        try: audit(self.root,d)
        finally: d.close()
    def stage(self,dest=None):
        return stage_media(self.db,self.root,self.audit_path,self.slug,1,dest or self.base/"stage","Test image","TCT test")
    def tree(self):
        return {str(p.relative_to(self.root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in self.root.rglob("*") if p.is_file()}

    def test_full_stage_and_rollback(self):
        before=self.tree()
        m=self.stage(); location=self.base/"stage";after=location/"rendered"
        self.assertFalse(m["production_enabled"]);self.assertFalse(m["cutover_allowed"])
        url=m["asset_url"];self.assertTrue(url.startswith("https://newsroom-staging.invalid/"))
        self.assertEqual(json.loads((after/"archive.json").read_bytes())[0]["image_url"],url)
        self.assertEqual(json.loads((after/"archive.json").read_bytes())[1],self.other)
        self.assertIn(self.other_card,(after/"index.html").read_text())
        self.assertIn(url,(after/"index.html").read_text())
        self.assertIn(url,(after/"feed.xml").read_text())
        self.assertIn(url,(after/"stuart/index.html").read_text())
        self.assertIn(url,(after/"articles"/(self.other["slug"]+".html")).read_text())
        self.assertEqual(json.loads((after/"data.json").read_bytes())["front_page"]["hero"]["image_url"],url)
        self.assertFalse((after/"data/top-news-app-feed.json").exists())
        self.assertEqual(verify_stage(location),m)
        rolled=rollback_stage(location)
        self.assertEqual(rolled["restored_files"],len(m["files"])-1)
        for r in m["files"]:
            if r["before_sha256"]:
                self.assertEqual((location/"rollback"/r["path"]).read_bytes(),(self.root/r["path"]).read_bytes())
        self.assertEqual(self.tree(),before)
        self.assertEqual(latest(self.db,self.slug)["revision"],1)
        self.assertIn("Create private stage",preflight_page(self.db,self.root,self.audit_path,self.slug,"1","token"))
    def test_tamper_detected_and_source_stale(self):
        m=self.stage()
        (self.base/"stage"/"rendered"/"feed.xml").write_text("tampered")
        with self.assertRaisesRegex(ValueError,"checksum"):
            verify_stage(self.base/"stage")
        self.write("data/editorial_state.json",{"changed":True})
        with self.assertRaisesRegex(ValueError,"fresh candidate"):
            self.stage(self.base/"second")
    def test_inside_source_fails(self):
        with self.assertRaisesRegex(ValueError,"outside"):
            self.stage(self.root/"stage")
    def test_card_scope_and_ambiguity(self):
        out,count=patch_cards(self.card+self.other_card,self.slug,"https://newsroom-staging.invalid/test.png")
        self.assertEqual(count,1)
        self.assertIn(self.other_card,out)
        with self.assertRaisesRegex(ValueError,"Ambiguous"):
            patch_cards(self.card.replace("</a>","<img src='other.png'/></a>"),self.slug,"https://newsroom-staging.invalid/test.png")
    def test_headline_only_without_corroboration_refused(self):
        with self.assertRaisesRegex(ValueError,"Headline-only"):
            patch_data_cards({"headline":self.r["headline"],"image_url":self.r["image_url"]},self.r,[self.r],"https://newsroom-staging.invalid/test.png")
    def test_unrelated_row_block_does_not_disable_private_stage(self):
        (self.root/"articles"/(self.other["slug"]+".html")).unlink()
        self.run_audit()
        m=self.stage()
        self.assertGreater(m["global_blocking_findings"],0)
        self.assertFalse(m["cutover_allowed"])
    def test_global_manifest_block_prevents_stage(self):
        (self.root/"data/editorial_state.json").unlink()
        self.run_audit()
        with self.assertRaisesRegex(ValueError,"Global audit"):
            self.stage()

if __name__=="__main__":
    unittest.main()
