from pathlib import Path
import json
import sys
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from reconcile_historical_publications import REPAIRS, run
from sync_article_update_timestamps import _precise, _iso, _label

class HistoricalPublicationTests(unittest.TestCase):
    def fixture(self, root):
        (root/"articles").mkdir()
        rows=[]
        for slug,pub,desired,prior,old_html,_ in REPAIRS:
            first,old=map(_precise,(desired,old_html))
            rows.append({"slug":slug,"publication_id":pub,"canonical_publication_id":pub,
                         "canonical_slug":slug,"first_published":prior,"date":_iso(first)[:10],"rank":4})
            page=f"""<html><head><link rel="canonical" href="https://treasurecoast.today/articles/{slug}.html">
<meta property="article:published_time" content="{_iso(old)}">
<meta property="article:modified_time" content="{_iso(old)}">
<script type="application/ld+json">{json.dumps({"@type":"NewsArticle","datePublished":_iso(old),"dateModified":_iso(old),"headline":"Original headline"})}</script>
</head><body><span class="article-published">Published {_label(old)}</span><p>Editorial reporting unchanged.</p></body></html>"""
            (root/"articles"/(slug+".html")).write_text(page)
        (root/"archive.json").write_text(json.dumps(rows))
    def test_reviewed_repair_and_idempotence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);self.fixture(root)
            before=(root/"archive.json").read_bytes()
            self.assertEqual(len(run(root)["changed_paths"]),4)
            self.assertEqual((root/"archive.json").read_bytes(),before)
            self.assertEqual(len(run(root,apply=True)["changed_paths"]),4)
            self.assertEqual(run(root)["changed_paths"],[])
            for row,record in zip(json.loads((root/"archive.json").read_text()),REPAIRS):
                self.assertEqual(_precise(row["first_published"]),_precise(record[2]))
                self.assertEqual(row["rank"],4)
                page=(root/"articles"/(row["slug"]+".html")).read_text()
                self.assertIn("Editorial reporting unchanged.",page)
                self.assertIn("Original headline",page)
                self.assertNotIn("Updated ",page)
    def test_unrecognized_identity_fails_before_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);self.fixture(root)
            rows=json.loads((root/"archive.json").read_text());rows[-1]["canonical_publication_id"]="different"
            (root/"archive.json").write_text(json.dumps(rows))
            state={p:p.read_bytes() for p in root.rglob("*") if p.is_file()}
            with self.assertRaises(ValueError):run(root,apply=True)
            self.assertEqual(state,{p:p.read_bytes() for p in state})
