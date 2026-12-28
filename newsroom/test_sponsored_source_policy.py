import json
from pathlib import Path
import sys
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from enforce_sponsored_source_policy import run

def page(slug, sponsored):
    label = '<span class="article-sponsored-byline">Sponsored</span>' if sponsored else ''
    return f'''<html><head><link rel="canonical" href="https://treasurecoast.today/articles/{slug}.html">
<script data-tct-mediavine-src="https://scripts.mediavine.com/tags/test.js"></script>
<script src="/member-ad-gate.js?v=2"></script><script src="/main.js"></script>
</head><body>{label}<h1 class="article-headline">Article</h1><div class="article-body"><p>Copy unchanged</p></div></body></html>'''

class SponsoredSourceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        (self.root/"articles").mkdir()
        self.rows=[{"slug":"sponsored","canonical_slug":"sponsored","sponsored":True},
                   {"slug":"regular","canonical_slug":"regular","sponsored":False}]
        self.path=self.root/"archive.json"
        self.path.write_text(json.dumps(self.rows))
        self.sponsor=self.root/"articles/sponsored.html"
        self.normal=self.root/"articles/regular.html"
        self.sponsor.write_text(page("sponsored",True))
        self.normal.write_text(page("regular",False))

    def test_exact_sponsor_ad_free_and_idempotent(self):
        before=self.normal.read_bytes()
        with self.assertRaises(ValueError):
            run(self.root)
        self.assertEqual(run(self.root,apply=True)["changed"],["sponsored.html"])
        self.assertEqual(run(self.root)["changed"],[])
        self.assertEqual(self.normal.read_bytes(),before)
        rendered=self.sponsor.read_text()
        self.assertIn("Copy unchanged",rendered)
        self.assertIn('src="/main.js"',rendered)
        self.assertNotIn("scripts.mediavine.com",rendered)
        self.assertNotIn("member-ad-gate.js",rendered)
        self.assertIn("data-tct-sponsored-ad-free",rendered)

    def test_missing_disclosure_fails_before_writes(self):
        self.sponsor.write_text(page("sponsored",False))
        before=self.sponsor.read_bytes()
        with self.assertRaises(ValueError):
            run(self.root,apply=True)
        self.assertEqual(self.sponsor.read_bytes(),before)

    def test_conflicting_flags_and_duplicate_fail(self):
        for changed in ([{**self.rows[0],"is_sponsored":False}],self.rows+[self.rows[0]]):
            self.path.write_text(json.dumps(changed))
            with self.assertRaises(ValueError):
                run(self.root,apply=True)

    def test_unexpected_canonical_fails(self):
        self.sponsor.write_text(page("wrong-route",True))
        with self.assertRaises(ValueError):
            run(self.root,apply=True)

    def test_all_validated_before_any_writes(self):
        initial=self.sponsor.read_bytes()
        self.path.write_text(json.dumps(self.rows+[{"slug":"missing","sponsored":True}]))
        with self.assertRaises(ValueError):
            run(self.root,apply=True)
        self.assertEqual(self.sponsor.read_bytes(),initial)
