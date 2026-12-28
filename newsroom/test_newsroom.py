import json
import tempfile
import unittest
from pathlib import Path
from newsroom import (connect, import_archive, get_article, latest, save_draft, sanitize,
                      plain_html, FIELDS, draft_gallery, source_gallery, editor_page, media_listing)

class NewsroomTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "articles").mkdir()
        self.row = {"slug":"story","headline":"Original headline","teaser":"Intro","date":"2026-12-22","category_label":"Local","publication_id":"pub:1"}
        self.write_source()
        self.db = connect(":memory:")

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def write_source(self, headline="Original headline"):
        self.row["headline"] = headline
        (self.root / "archive.json").write_text(json.dumps([self.row]))
        (self.root / "articles/story.html").write_text('<div class="article-body"><p>First <strong>paragraph</strong>.</p><div><p>Second paragraph.</p></div><script>private();</script></div><p>not body</p>')

    def test_import_draft_and_revision_conflict(self):
        self.assertEqual(import_archive(self.db,self.root),(1,[]))
        article = get_article(self.db,"story")
        self.assertEqual(article["body"],"First paragraph.\n\nSecond paragraph.")
        values = {k:article[k] for k in FIELDS}
        values["headline"] = "Edited headline"
        save_draft(self.db,"story",0,article["digest"],values)
        self.assertEqual(latest(self.db,"story")["revision"],1)
        self.assertEqual(get_article(self.db,"story")["headline"],"Original headline")
        with self.assertRaises(ValueError):
            save_draft(self.db,"story",0,article["digest"],values)
        save_draft(self.db,"story",1,article["digest"],values)
        self.assertEqual(latest(self.db,"story")["revision"],2)
        self.assertEqual(import_archive(self.db,self.root),(1,[]))
        self.assertEqual(latest(self.db,"story")["revision"],2)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0],1)

    def test_import_changed_source_preserves_old_draft(self):
        import_archive(self.db,self.root)
        article = get_article(self.db,"story")
        values = {k:article[k] for k in FIELDS}
        save_draft(self.db,"story",0,article["digest"],values)
        self.write_source("New published headline")
        import_archive(self.db,self.root)
        self.assertEqual(latest(self.db,"story")["source_digest"],article["digest"])
        with self.assertRaises(ValueError):
            save_draft(self.db,"story",1,get_article(self.db,"story")["digest"],values)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0],2)

    def test_duplicate_and_empty_import_do_not_mutate(self):
        import_archive(self.db,self.root)
        for rows in ([self.row,self.row],[]):
            (self.root / "archive.json").write_text(json.dumps(rows))
            with self.assertRaises(ValueError):
                import_archive(self.db,self.root)
            self.assertEqual(get_article(self.db,"story")["present"],1)

    def test_rich_draft_persists_and_sanitizes(self):
        import_archive(self.db,self.root)
        article=get_article(self.db,"story")
        values={k:article[k] for k in FIELDS}
        values["body_html"] = '<h2>Section</h2><p>Text <strong>bold</strong> <em>italic</em> <a onclick="evil()" href="https://example.com">link</a><a href="javascript:evil()">bad</a></p><script>evil()</script>'
        save_draft(self.db,"story",0,article["digest"],values)
        draft=latest(self.db,"story")
        self.assertIn("<strong>bold</strong>",draft["body_html"])
        self.assertIn("<em>italic</em>",draft["body_html"])
        self.assertIn('href="https://example.com"',draft["body_html"])
        self.assertNotIn("evil()",draft["body_html"])
        self.assertNotIn("javascript:",draft["body_html"])
        self.assertIn("Text bold italic linkbad",draft["body"])
        self.assertEqual(get_article(self.db,"story")["body"],article["body"])

    def test_source_formatting_extraction(self):
        import_archive(self.db,self.root)
        article=get_article(self.db,"story")
        markup=sanitize(article["source_html"],extract=True)
        self.assertIn("<strong>paragraph</strong>",markup)
        self.assertNotIn("private()",markup)
        self.assertNotIn("not body",markup)
        self.assertEqual(plain_html("A < B\n\nSecond paragraph"),"<p>A &lt; B</p><p>Second paragraph</p>")

    def test_path_traversal_rejected(self):
        self.row["slug"]="../private"
        (self.root / "archive.json").write_text(json.dumps([self.row]))
        with self.assertRaises(ValueError):
            import_archive(self.db,self.root)

    def gallery_fixture(self):
        urls = ["https://treasurecoast.today/images/photo"+str(i)+".webp" for i in range(1,6)]
        self.row.update(image_url="https://images.treasurecoast.today/articles/hosted.webp",
                        source_image_url=urls[0],hosted_image_url="https://images.treasurecoast.today/articles/hosted.webp",
                        image_sha256="e"*64,sponsored=True,sponsor_name="Local business",image_credit="Sponsor",
                        carousel_images=[{"url":url,"alt":"Photo "+str(i),"caption":"Caption "+str(i),
                                          "source_detail":{"owner":"Sponsor"}} for i,url in enumerate(urls,1)])
        self.write_source()
        page = self.root / "articles/story.html"
        page.write_text('<figure class="article-hero-image article-image-carousel" data-tct-carousel>'+
                        ''.join('<img src="'+url+'" alt="Photo">' for url in urls)+'</figure>'+page.read_text())
        import_archive(self.db,self.root)
        return get_article(self.db,"story"), urls

    def test_gallery_import_and_old_text_draft_preserve_original_mirror(self):
        article, urls = self.gallery_fixture()
        values = {k:article[k] for k in FIELDS}
        values["headline"]="Text edit"
        save_draft(self.db,"story",0,article["digest"],values)
        legacy = latest(self.db,"story")
        self.assertIsNone(legacy["carousel_json"])
        gallery, warning = draft_gallery(article,legacy)
        self.assertEqual([x["url"] for x in gallery],urls)
        self.assertEqual(gallery,self.row["carousel_images"])
        self.assertEqual(warning,"")
        values.update(carousel=gallery)
        save_draft(self.db,"story",1,article["digest"],values)
        self.assertEqual(latest(self.db,"story")["image_url"],self.row["hosted_image_url"])
        self.assertIsNone(latest(self.db,"story")["carousel_json"])
        editor = editor_page(self.db,"story","test-token")
        self.assertIn("<h3>Photos</h3>",editor)
        self.assertIn("declared hosted/original variant",editor)
        self.assertIn("photo5.webp",editor)
        self.assertIn("Photo 5",editor)
        self.assertIn("photo5.webp",media_listing(self.db,{"q":["photo5"]}))

    def test_reorder_replace_add_remove_and_revision_preservation(self):
        article, urls = self.gallery_fixture()
        values = {k:article[k] for k in FIELDS}
        gallery, _ = source_gallery(article)
        reordered = [gallery[4],gallery[0],gallery[1],gallery[2],gallery[3]]
        values["carousel"]=reordered
        with self.assertRaisesRegex(ValueError,"first carousel"):
            save_draft(self.db,"story",0,article["digest"],values)
        values["image_url"]=urls[4]
        save_draft(self.db,"story",0,article["digest"],values)
        first = latest(self.db,"story")
        self.assertEqual(json.loads(first["carousel_json"]),reordered)
        self.assertEqual(first["image_url"],urls[4])
        replacement={"url":"/images/new.webp","alt":"New photo","caption":"New caption","credit":"New credit",
                     "source_detail":{"owner":"stale or fabricated asset data"}}
        edited=[replacement,*reordered[1:4],{"url":"https://treasurecoast.today/images/extra.webp","alt":"Extra"}]
        values.update(carousel=edited,image_url="/images/new.webp")
        save_draft(self.db,"story",1,article["digest"],values)
        updated=latest(self.db,"story")
        self.assertEqual(updated["image_url"],"https://treasurecoast.today/images/new.webp")
        self.assertEqual(len(json.loads(updated["carousel_json"])),5)
        self.assertEqual(json.loads(updated["carousel_json"])[0]["caption"],"New caption")
        self.assertNotIn("source_detail",json.loads(updated["carousel_json"])[0])
        values.update(carousel=[],image_url=updated["image_url"])
        save_draft(self.db,"story",2,article["digest"],values)
        self.assertEqual(draft_gallery(article,latest(self.db,"story"))[0],[])
        self.assertEqual(json.loads(self.db.execute("SELECT carousel_json FROM drafts WHERE revision=1").fetchone()[0]),reordered)
        self.assertEqual(json.loads(get_article(self.db,"story")["metadata"])["carousel_images"],self.row["carousel_images"])

    def test_caption_change_does_not_destroy_mirror_and_bad_media_fails_closed(self):
        article, urls = self.gallery_fixture()
        values={k:article[k] for k in FIELDS}
        gallery,_=source_gallery(article)
        gallery[2]["caption"]="Updated caption"
        values["carousel"]=gallery
        save_draft(self.db,"story",0,article["digest"],values)
        self.assertEqual(latest(self.db,"story")["image_url"],self.row["image_url"])
        for bad in ("javascript:alert(1)","https://user:pass@example.com/f.png","//example.com/f.png","file:///etc/passwd"):
            values["carousel"]=[{"url":bad}]
            values["image_url"]=bad
            with self.assertRaises(ValueError):
                save_draft(self.db,"story",1,article["digest"],values)
        self.assertEqual(latest(self.db,"story")["revision"],1)

    def test_rendered_gallery_fallback_and_differing_archive_preserved(self):
        article, urls = self.gallery_fixture()
        self.row.pop("carousel_images")
        (self.root/"archive.json").write_text(json.dumps([self.row]))
        import_archive(self.db,self.root)
        gallery, warning=source_gallery(get_article(self.db,"story"))
        self.assertEqual([s["url"] for s in gallery],urls)
        self.assertIn("recovered",warning)
        self.row["carousel_images"]=[{"url":urls[2]}]
        (self.root/"archive.json").write_text(json.dumps([self.row]))
        import_archive(self.db,self.root)
        gallery, warning=source_gallery(get_article(self.db,"story"))
        self.assertEqual(gallery,[{"url":urls[2]}])
        self.assertIn("differ",warning)

    def test_old_database_schema_upgrades_without_overwriting_drafts(self):
        article, _ = self.gallery_fixture()
        dbpath=self.root/"legacy.sqlite3"
        legacy=connect(dbpath)
        import_archive(legacy,self.root)
        a=get_article(legacy,"story")
        save_draft(legacy,"story",0,a["digest"],{k:a[k] for k in FIELDS})
        legacy.execute("ALTER TABLE drafts DROP COLUMN carousel_json")
        legacy.commit()
        legacy.close()
        reopened=connect(dbpath)
        try:
            self.assertIsNone(latest(reopened,"story")["carousel_json"])
            self.assertEqual(len(draft_gallery(get_article(reopened,"story"),latest(reopened,"story"))[0]),5)
        finally:
            reopened.close()

if __name__ == "__main__":
    unittest.main()

