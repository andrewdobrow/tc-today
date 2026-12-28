import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from content_contract import connect as audit_connect, audit
from newsroom import connect, import_archive, get_article, save_draft, FIELDS, latest, preflight_page, source_gallery
from test_content_contract import row, page, SITE
from test_media_publish import image_bytes, Image
from media_store import upload
from stage_publish import stage_media, verify_stage, rollback_stage, patch_cards, patch_article, patch_data_cards, gallery_figure, sponsored_stage_transform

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

    def make_gallery(self,sponsor=False,extra_block=False):
        photos=[{"url":SITE+"/images/"+name+".webp","alt":"Photo "+name,"caption":"Caption "+name,"credit":"TCT"} for name in ("a","b","c")]
        self.r.update(carousel_images=photos,sponsored=sponsor)
        self.write("archive.json",[self.r,self.other])
        markup=page(self.r,sponsor=sponsor,loader=sponsor,
                    modified="2026-12-21T17:03:00Z" if extra_block else "2026-12-22T17:03:00Z")
        start=markup.index('<figure class="article-hero-image">')
        end=markup.index("</figure>",start)+len("</figure>")
        (self.root/"articles"/(self.slug+".html")).write_text(markup[:start]+gallery_figure(photos)+markup[end:],encoding="utf-8")
        self.db.close();self.db=connect(":memory:");import_archive(self.db,self.root)
        self.a=get_article(self.db,self.slug)
        self.asset=upload(self.db,image_bytes(),"stage-test.png")
        self.run_audit()
        return photos

    def gallery_draft(self,photos,featured=None):
        v={k:self.a[k] for k in FIELDS}
        v.update(carousel=photos,image_url=featured or self.a["image_url"])
        save_draft(self.db,self.slug,0,self.a["digest"],v)

    def test_media_review_ignores_only_equivalent_browser_serialization(self):
        from content_contract import ArticlePage
        from newsroom import sanitize, editorial_body_changed
        from stage_publish import stage_revision
        rich=sanitize(self.a["source_html"],extract=True)
        browser=rich.replace("</p><div>", "</p>\n<div>",1)
        self.assertNotEqual(browser,rich)
        photo={"url":self.asset["reference"],"alt":"Replacement","credit":"Photographer"}
        v={k:self.a[k] for k in FIELDS}
        v.update(image_url=photo["url"],carousel=[photo],body_html=browser)
        save_draft(self.db,self.slug,1,self.a["digest"],v)
        saved=latest(self.db,self.slug)
        self.assertNotEqual(sanitize(saved["body_html"]),rich)
        self.assertFalse(editorial_body_changed(self.a,saved))
        self.assertIn("Create private stage",preflight_page(self.db,self.root,self.audit_path,self.slug,"2","token"))
        dest=self.base/"normalized-media"
        m=stage_revision(self.db,self.root,self.audit_path,self.slug,2,dest)
        self.assertTrue(m["featured_changed"])
        rendered=(dest/"rendered/articles"/(self.slug+".html")).read_text()
        self.assertEqual(ArticlePage(rendered).evidence()["body_html"],ArticlePage(self.a["source_html"]).evidence()["body_html"])
        v["body_html"]=browser.replace("Opening","Changed reporting",1)
        save_draft(self.db,self.slug,2,self.a["digest"],v)
        self.assertTrue(editorial_body_changed(self.a,latest(self.db,self.slug)))
        with self.assertRaisesRegex(ValueError,"media-only"):
            stage_media(self.db,self.root,self.audit_path,self.slug,3,self.base/"real-copy-change")

    def test_sponsored_gallery_primary_and_secondary_upload(self):
        photos=self.make_gallery(sponsor=True)
        second=upload(self.db,image_bytes(color=(80,30,150)),"second.png")
        replacement={"url":self.asset["reference"],"alt":"New lead","caption":"New & approved","credit":"Owner"}
        revision=[replacement,photos[2],{"url":second["reference"],"alt":"New interior","caption":"Room <two>"}]
        self.gallery_draft(revision,replacement["url"])
        before=self.tree()
        self.assertIn("Create private stage",preflight_page(self.db,self.root,self.audit_path,self.slug,"1","token"))
        m=self.stage();path=self.base/"stage";out=path/"rendered"
        self.assertTrue(m["sponsored"]);self.assertTrue(m["sponsored_raw_loader_exception"])
        self.assertTrue(m["featured_changed"]);self.assertEqual(m["gallery_count"],3);self.assertEqual(len(m["assets"]),2)
        record=json.loads((out/"archive.json").read_bytes())[0]
        self.assertEqual(record["carousel_images"][0]["url"],m["asset_url"])
        self.assertEqual(record["carousel_images"][1],photos[2])
        self.assertTrue(record["carousel_images"][2]["url"].startswith("https://newsroom-staging.invalid/"))
        self.assertEqual(record["image_credit"],"Owner")
        target=(out/"articles"/(self.slug+".html")).read_text()
        self.assertIn("New &amp; approved — Photo: Owner",target)
        self.assertIn("Room &lt;two&gt;",target)
        self.assertIn("1 / 3",target)
        self.assertNotIn("data-tct-mediavine-src",target)
        self.assertIn("data-tct-sponsored-ad-free",target)
        self.assertEqual(sponsored_stage_transform(target,self.slug),target)
        self.assertIn(m["asset_url"],(out/"feed.xml").read_text())
        self.assertEqual(verify_stage(path),m)
        self.assertEqual(rollback_stage(path)["restored_files"],len(m["files"])-2)
        self.assertEqual(self.tree(),before)

    def test_secondary_only_gallery_keeps_lead_social_rss_ranking(self):
        photos=self.make_gallery()
        self.gallery_draft([photos[0],photos[2],dict(photos[1],caption="Changed")])
        m=self.stage();path=self.base/"stage"
        self.assertFalse(m["featured_changed"]);self.assertEqual(m["assets"],[])
        self.assertEqual({f["path"] for f in m["files"]},{"archive.json","articles/"+self.slug+".html"})
        record=json.loads((path/"rendered/archive.json").read_bytes())[0]
        self.assertEqual(record["image_url"],self.r["image_url"])
        self.assertEqual(record["carousel_images"][1],photos[2])
        self.assertEqual(record["carousel_images"][2]["caption"],"Changed")
        self.assertEqual(verify_stage(path),m)
        self.assertEqual(rollback_stage(path)["restored_files"],2)

    def test_promoted_existing_photo_uses_verified_local_original(self):
        photos=self.make_gallery()
        (self.root/"images").mkdir()
        (self.root/"images/b.webp").write_bytes(image_bytes(fmt="WEBP",size=(900,500)))
        self.gallery_draft([photos[1],photos[0]],photos[1]["url"])
        m=self.stage()
        self.assertTrue(m["featured_changed"]);self.assertEqual(len(m["assets"]),1)
        self.assertEqual(m["assets"][0]["mime"],"image/webp")
        self.assertEqual(m["assets"][0]["height"],500)

    def test_add_gallery_to_single_retains_lead(self):
        target=self.root/"articles"/(self.slug+".html")
        target.write_text(target.read_text().replace("</head>",'<style>.article-carousel-slide {display:none}</style></head>').replace("</body>",'<script>document.querySelectorAll("[data-carousel-counter]")</script></body>'))
        self.db.close();self.db=connect(":memory:");import_archive(self.db,self.root)
        self.a=get_article(self.db,self.slug)
        self.asset=upload(self.db,image_bytes(),"stage-test.png")
        self.run_audit()
        self.gallery_draft([{"url":self.r["image_url"],"alt":"A photo"},{"url":self.asset["reference"],"alt":"New second photo"}])
        m=self.stage()
        self.assertFalse(m["featured_changed"]);self.assertEqual(m["gallery_count"],2)
        self.assertEqual(len(m["assets"]),1)
        self.assertEqual({x["kind"] for x in m["files"]},{"Article gallery only","Archive/native app","Immutable local asset"})

    def test_collapse_to_single_lead(self):
        photos=self.make_gallery()
        self.gallery_draft([photos[0]])
        m=self.stage()
        self.assertTrue(not m["featured_changed"] and m["gallery_count"]==1)
        target=(self.base/"stage/rendered/articles"/(self.slug+".html")).read_text()
        self.assertIn("Caption a — Photo: TCT",target)
        self.assertNotIn("data-carousel-slide",target)
        self.assertEqual(verify_stage(self.base/"stage"),m)

    def test_unknown_remote_gallery_photo_blocked(self):
        photos=self.make_gallery()
        self.gallery_draft([photos[0],{"url":"https://example.com/unknown.jpg","alt":"Unverified photo"}])
        with self.assertRaisesRegex(ValueError,"verified local upload"):
            self.stage()

    def test_original_caption_conflict_blocked(self):
        photos=self.make_gallery()
        target=self.root/"articles"/(self.slug+".html")
        target.write_text(target.read_text().replace("Caption b — Photo: TCT","Unrecorded caption"))
        self.db.close();self.db=connect(":memory:");import_archive(self.db,self.root)
        self.a=get_article(self.db,self.slug);self.run_audit()
        self.gallery_draft([photos[0],photos[2],photos[1]])
        with self.assertRaisesRegex(ValueError,"caption disagrees"):
            self.stage()

    def test_sponsor_other_review_not_waived(self):
        photos=self.make_gallery(sponsor=True,extra_block=True)
        self.gallery_draft([photos[0],photos[2],photos[1]])
        with self.assertRaisesRegex(ValueError,"fresh candidate"):
            self.stage()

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
        self.assertIn("enter alternative text for the replacement photo",preflight_page(self.db,self.root,self.audit_path,self.slug,"1","token"))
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
