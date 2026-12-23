import json
import tempfile
import unittest
from pathlib import Path
from newsroom import connect, import_archive, get_article, latest, save_draft, sanitize, plain_html, FIELDS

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

if __name__ == "__main__":
    unittest.main()

