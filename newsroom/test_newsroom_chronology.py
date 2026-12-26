"""The CMS uses the same validated editorial activity ordering as the archive."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

import newsroom as ui
from scripts.editorial_chronology import _archive_activity_sort_key


def entry(slug,date,first_published="",**updates):
    return dict(slug=slug,date=date,first_published=first_published,
                headline=slug,teaser="Local news",image_url="/images/example.webp",
                category_label="Martin County",**updates)


class NewsroomChronology(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        (self.root/"articles").mkdir()
        self.db_path=self.root/"catalog.sqlite3"
        self.rows=[
            entry("validated","2026-12-19","2026-12-19T10:00:00-05:00",
                meaningful_update_validated=True,
                canonical_last_material_update_at="2026-12-24T01:15:00Z",
                last_meaningful_update_at="2026-12-23T19:00:00Z"),
            entry("newer","2026-12-23","Wed, 23 Dec 2026 11:41:00 -0500"),
            entry("earlier","2026-12-23","2026-12-23T12:00:00Z"),
            entry("old-correction","2026-12-20","2026-12-20T09:00:00-05:00",
                updated_at="2026-12-24T04:15:00Z",lastmod="2026-12-24"),
            entry("unvalidated","2026-12-21","2026-12-21T10:00:00-05:00",
                meaningful_update_validated=False,canonical_last_material_update_at="2026-12-24T00:00:00Z"),
            entry("before-publication","2026-12-22","2026-12-22T12:00:00-05:00",
                meaningful_update_validated=True,canonical_last_material_update_at="2026-12-22T10:00:00-05:00"),
            entry("tie-a","2026-12-21","2026-12-21T10:00:00-05:00"),
            entry("tie-z","2026-12-21","2026-12-21T15:00:00Z"),
            entry("date-only","2026-12-19",meaningful_update_validated=True,updated_at="2026-12-24T04:00:00Z"),
        ]
        # Deliberately import out of chronological order.
        (self.root/"archive.json").write_text(json.dumps(self.rows))
        for row in self.rows:
            (self.root/"articles"/(row["slug"]+".html")).write_text(
                '<div class="article-body"><p>Published local coverage.</p></div>')
        self.db=ui.connect(self.db_path)
        self.addCleanup(self.db.close)
        self.assertEqual(ui.import_archive(self.db,self.root),(len(self.rows),[]))

    def expected(self):
        return [row["slug"] for row in sorted(self.rows,key=_archive_activity_sort_key,reverse=True)]

    def test_articles_exact_archive_order_and_pagination(self):
        n,rows=ui.article_query(self.db,"articles")
        self.assertEqual(n,len(self.rows))
        self.assertEqual([r["slug"] for r in rows],self.expected())
        self.assertEqual([r["slug"] for r in rows[:3]],["validated","newer","earlier"])
        self.assertEqual([r["slug"] for r in ui.article_query(self.db,"articles",offset=3,limit=3)[1]],self.expected()[3:6])
        self.assertEqual([r["slug"] for r in ui.article_query(self.db,"articles",q="validated")[1]],["validated","unvalidated"])
        self.assertLess(self.expected().index("tie-z"),self.expected().index("tie-a"))

    def test_only_validated_update_shows_badge_and_eastern_date(self):
        rows={r["slug"]:r for r in ui.article_query(self.db,"articles")[1]}
        self.assertEqual(ui.update_date(rows["validated"]),"2026-12-23")
        self.assertIn("2026-12-19",ui.publication_cell(rows["validated"]))
        self.assertIn("Updated",ui.publication_cell(rows["validated"]))
        for slug in ("old-correction","before-publication","unvalidated","date-only"):
            self.assertEqual(ui.update_date(rows[slug]),"")
            self.assertNotIn("Updated",ui.publication_cell(rows[slug]))
        page=ui.listing(self.db,"articles",{},shared=True)
        self.assertLess(page.index('>validated</a>'),page.index('>newer</a>'))
        overview=ui.overview(self.db,shared=True)
        self.assertLess(overview.index(">validated</strong>"),overview.index(">newer</strong>"))
        self.assertIn("Updated 2026-12-23 · Published 2026-12-19",overview)

    def test_readonly_shared_draft_index_sorts_by_save_not_publication(self):
        # Match the shared editor's temporary draft overlay on a read-only catalog.
        with closing(sqlite3.connect(self.db_path.as_uri()+"?mode=ro",uri=True)) as db:
            db.row_factory=sqlite3.Row
            db.execute("CREATE TEMP TABLE drafts(slug TEXT PRIMARY KEY,revision INTEGER,headline TEXT,saved_at TEXT,source_digest TEXT)")
            db.executemany("INSERT INTO temp.drafts VALUES(?,?,?,?,?)",[
                ("validated",1,"Edited validated","2026-12-22T21:00:00Z","digest"),
                ("old-correction",2,"Test draft","2026-12-24T01:58:00Z","digest"),
            ])
            self.assertEqual([r["slug"] for r in ui.article_query(db,"drafts")[1]],["old-correction","validated"])
            self.assertEqual([r["slug"] for r in ui.article_query(db,"articles")[1]],self.expected())
            self.assertIn("Shared draft",ui.listing(db,"drafts",{},shared=True))

    def test_public_renderer_imports_exact_same_function(self):
        # In the full repo the production presentation module imports the
        # chronology contract by identity; it must not implement a new rule.
        from scripts import build_audience_features as public
        from scripts import editorial_chronology
        self.assertIs(public._archive_activity_sort_key,editorial_chronology._archive_activity_sort_key)
        self.assertIs(public._archive_editorial_activity,ui._archive_editorial_activity)


class NewsroomSearch(unittest.TestCase):
    def test_and_search_separated_words_and_shared_drafts(self):
        with tempfile.TemporaryDirectory() as tmp, closing(ui.connect(":memory:")) as db:
            root=Path(tmp)
            (root/"articles").mkdir()
            rows=[entry("summer-reading","2026-07-30"),entry("reading-only","2026-12-01"),
                  entry("list-only","2026-12-02"),entry("both-reversed","2026-12-03"),
                  entry("category-match","2026-12-04"),entry("draft-match","2026-12-05"),
                  entry("substring-only","2026-12-06")]
            rows[0]["headline"]="TCT’s 2026 Summer Reading Picks: 12 Books to Add to Your List"
            rows[1]["headline"]="Reading at the park"
            rows[2]["headline"]="A weekend list"
            rows[3]["headline"]="List of reading cafés"
            rows[4]["headline"]="Reading club"
            rows[4]["category_label"]="Local list"
            rows[5]["headline"]="Newsletter report"
            rows[6]["headline"]="Spreading news to journalists"
            (root/"archive.json").write_text(json.dumps(rows))
            for row in rows:
                (root/"articles"/(row["slug"]+".html")).write_text('<div class="article-body"><p>Article text.</p></div>')
            ui.import_archive(db,root)
            def slugs(query,route="articles"):
                return [r["slug"] for r in ui.article_query(db,route,q=query)[1]]
            expected=["category-match","both-reversed","summer-reading"]
            for query in ("reading list","list reading","READING   LIST","reading-list"):
                self.assertEqual(slugs(query),expected)
            self.assertEqual(slugs("reading list parks"),[])
            self.assertIn("summer-reading",slugs("readin"))
            self.assertEqual(slugs("cafes reading"),["both-reversed"])
            self.assertEqual(slugs("tct’s reading list"),["summer-reading"])
            # Shared draft headline is another searchable field, while the
            # article list still follows published chronology.
            db.execute("CREATE TEMP TABLE drafts(slug TEXT PRIMARY KEY,revision INTEGER,headline TEXT,saved_at TEXT,source_digest TEXT)")
            db.execute("INSERT INTO temp.drafts VALUES(?,?,?,?,?)",("draft-match",1,"Reading project list","2026-12-24T01:00:00Z","digest"))
            self.assertEqual(slugs("reading list"),["draft-match"]+expected)
            self.assertEqual(slugs("reading list","drafts"),["draft-match"])
            self.assertEqual(slugs("reading missing"),[])


class FullArchiveChronology(unittest.TestCase):
    def test_actual_archive_matches_all_imported_article_positions(self):
        root=Path(__file__).resolve().parents[1]
        if os.environ.get("TCT_NEWSROOM_FULL_ARCHIVE_TEST") != "1":
            self.skipTest("Full archive parity runs in the dedicated full-checkout hosted staging workflow")
        self.assertTrue((root/"archive.json").is_file() and (root/"articles").is_dir(),
                        "Full-archive workflow requires actual archived articles")
        with closing(ui.connect(":memory:")) as db:
            count,_=ui.import_archive(db,root)
            rows=[json.loads(r[0]) for r in db.execute("SELECT s.metadata FROM catalog c JOIN snapshots s USING(slug,digest) WHERE present=1")]
            expected=[r["slug"] for r in sorted(rows,key=_archive_activity_sort_key,reverse=True)]
            n,actual=ui.article_query(db,"articles",limit=count)
            self.assertEqual(n,count)
            self.assertEqual([r["slug"] for r in actual],expected)
            self.assertTrue(any(ui.update_date(r) for r in actual),"No validated material updates detected")
            print(f"Chronology parity: {n} actual archived articles")
            # Regression from the user's real newsroom search.
            target="2026-07-30-tcts-2026-summer-reading-picks-12-books-to-add-to-your-list"
            self.assertIn(target,expected,"Reading Picks article unexpectedly missing from catalog")
            matches=ui.article_query(db,"articles",q="reading list",limit=count)[1]
            self.assertIn(target,[r["slug"] for r in matches])
            print(f"Reading AND list: {len(matches)} real matching articles; requested article found")


if __name__=="__main__":
    unittest.main()
