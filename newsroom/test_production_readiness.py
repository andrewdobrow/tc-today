"""Regression tests for read-only production readiness evidence."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from production_readiness import archive_evidence, visible_tracked_inventory, workflow_inventory
import test_content_contract


class ReadinessTests(unittest.TestCase):
    def test_sponsored_source_and_delivery_distinguished(self):
        fixture = test_content_contract.ContractTests()
        fixture.setUp()
        try:
            with tempfile.TemporaryDirectory() as temp:
                scratch = Path(temp)
                fixture.r["sponsored"] = True
                fixture.write_articles([fixture.r])
                path = fixture.root / "articles" / (fixture.r["slug"] + ".html")
                path.write_text(test_content_contract.page(fixture.r, sponsor=True, loader=True))
                original = fixture.tree_hashes()
                source = archive_evidence(fixture.root, scratch / "source.db", False)
                self.assertIn("sponsored_ad_loader_present", {x["code"] for x in source["blocking_routes"]})
                self.assertIsNone(source["sponsored_render"])
                failed_render = archive_evidence(fixture.root, scratch / "failed.db", True)
                self.assertEqual(failed_render["sponsored_render"]["checked"], 1)
                self.assertIn("ad_loader_present", failed_render["sponsored_render"]["failures"][0]["errors"])
                self.assertEqual(original, fixture.tree_hashes())
                path.write_text(test_content_contract.page(fixture.r, sponsor=True).replace(
                    "</head>", "<style data-tct-sponsored-ad-free></style></head>"))
                passed_render = archive_evidence(fixture.root, scratch / "passed.db", True)
                self.assertEqual(passed_render["sponsored_render"], {"checked":1,"failures":[]})
        finally:
            fixture.tearDown()

    def test_inventory_is_conservative_and_does_not_read_file_contents(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            files = {
                "newsroom/private-module.py":"test",
                "articles/story.html":"public",
                "data/suspicious.db":"synthetic",
                ".hidden":"excluded from approximation",
                ".github/workflows/legacy.yml":"""permissions:
  contents: write
jobs:
  deploy:
    steps:
      - run: git push origin HEAD:main
      - uses: actions/upload-pages-artifact@v3
        with:
          path: '.'
      - uses: actions/deploy-pages@v4
""",
                ".github/workflows/read-only.yml":"permissions:\n  contents: read\n",
            }
            for name, body in files.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(body)
            subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
            r = visible_tracked_inventory(root)
            self.assertEqual(r["visible_tracked_file_count"], 3)
            self.assertEqual(r["review_classes"], {"implementation_or_test_files":1,
                                                   "sensitive_extension_candidates":1})
            signals = workflow_inventory(root)
            self.assertEqual(len(signals), 1)
            self.assertEqual(signals[0]["workflow"], "legacy.yml")
            self.assertTrue(signals[0]["push_command"])
            self.assertTrue(signals[0]["root_upload_candidate"])
            self.assertFalse(signals[0]["publication_guard_reference"])


if __name__ == "__main__":
    unittest.main()
