"""No provider calls; check the shared material-update publication transaction."""
import copy
from datetime import datetime, timezone
import unittest

from tct_engine.followup_publication import (
    FollowupRejected, apply_prepared_followup, edition_candidate, edition_family_slugs,
    prepare_followup, publication_id, valid_edition,
)

OLD = "The original incident happened. Officers were seeking witnesses."
NEW = "Officers arrested a suspect. The original incident happened. Officers had been seeking witnesses."
NOW = datetime(2026, 12, 31, 4, 30, tzinfo=timezone.utc)


def fixture():
    parent = {
        "slug": "original-incident", "canonical_slug": "original-incident",
        "publication_id": publication_id("original-incident"),
        "canonical_publication_id": publication_id("original-incident"),
        "headline": "Police seek witnesses after fatal crash", "body": OLD,
        "editorial_story_id": "story_123", "source_url": "https://example.org/original",
        "date": "2026-12-27", "first_published": "Sun, 27 Dec 2026 10:00:00 -0500",
        "image_url": "original-image.webp", "ranking_eligible": True,
    }
    composed = {
        **parent, "headline": "Police arrest suspect after fatal crash", "body": NEW,
        "source_url": "https://example.org/arrest?utm_source=feed", "category_key": "crime",
        "category_label": "Crime & Safety", "date": parent["date"], "updated_at": NOW.isoformat(),
        "latest_source_url": "https://example.org/arrest", "meaningful_update_validated": True,
        "source_history": [{"source_url": parent["source_url"]}], "image_url": "arrest-image.webp",
    }
    receipt = {"phase": "forward_publication", "target_slug": parent["slug"],
               "target_story_id": parent["editorial_story_id"], "updated_headline": composed["headline"],
               "source_url": composed["source_url"], "source_headline": composed["headline"],
               "novel_facts": ["Police arrested a suspect."], "composition": {"status": "validated"}}
    verdict = {"action": "new_article", "status": "evaluated", "confidence": .98, "novel_fact_indices": [1]}
    return dict(archive=[parent], parent_slug=parent["slug"], composed=composed, receipt=receipt,
                verdict=verdict, previous_body=OLD, composed_body=NEW, slug="new-arrest",
                published_at=NOW, context_passed=True, target_authorized=True, publishable=True)


class TestFollowupPublication(unittest.TestCase):
    def test_real_new_edition_keeps_original_identity_copy_and_media(self):
        args = fixture()
        before = copy.deepcopy(args)
        row = prepare_followup(**args)
        self.assertEqual(args, before)
        self.assertTrue(valid_edition(row))
        self.assertEqual(row["first_published"], "Wed, 30 Dec 2026 23:30:00 -0500")
        self.assertEqual(row["date"], "2026-12-30")
        self.assertEqual(row["slug"], row["canonical_slug"])
        self.assertEqual(row["related_parent_slug"], "original-incident")
        self.assertEqual(row["editorial_story_id"], args["archive"][0]["editorial_story_id"])
        self.assertNotEqual(row["publication_id"], args["archive"][0]["publication_id"])
        self.assertEqual(row["source_url"], "https://example.org/arrest")
        self.assertEqual(row["image_url"], "arrest-image.webp")
        self.assertNotIn("source_history", row)
        self.assertNotIn("updated_at", row)
        self.assertNotIn("meaningful_update_validated", row)
        applied = apply_prepared_followup(args["archive"], row, current_parent_body=OLD, rendered_body=NEW)
        self.assertEqual(applied[0], before["archive"][0])
        self.assertEqual(applied[1], row)
        self.assertEqual(edition_family_slugs({r["slug"]: r for r in applied}), {"original-incident", "new-arrest"})
        self.assertEqual(edition_candidate(applied, "story_123", "https://example.org/original")["slug"], "original-incident")
        self.assertEqual(edition_candidate(applied, "story_123", "https://example.org/arrest")["slug"], "new-arrest")
        self.assertEqual(edition_candidate(applied, "story_123")["slug"], "new-arrest")
        self.assertFalse(edition_candidate(applied, "story_123")["write_authorized"])

    def test_reject_malformed_or_unapproved_transaction(self):
        changes = (
            {"context_passed": False}, {"target_authorized": False}, {"publishable": False},
            {"slug": "original-incident"}, {"composed_body": OLD},
            {"verdict": {"action": "update_existing", "status": "evaluated", "confidence": .99, "novel_fact_indices": [1]}},
            {"verdict": {"action": "new_article", "status": "evaluated", "confidence": .84, "novel_fact_indices": [1]}},
        )
        for change in changes:
            with self.subTest(change=change), self.assertRaises(FollowupRejected):
                prepare_followup(**{**fixture(), **change})
        for field, value in (("is_custom", True), ("is_weather_alert", True), ("sponsored", True)):
            args = fixture()
            args["archive"][0][field] = value
            with self.assertRaises(FollowupRejected):
                prepare_followup(**args)
        args = fixture()
        args["receipt"]["composition"] = {"status": "held"}
        with self.assertRaises(FollowupRejected):
            prepare_followup(**args)

    def test_replay_concurrent_edit_and_wrong_render_fail_closed(self):
        args = fixture()
        row = prepare_followup(**args)
        applied = apply_prepared_followup(args["archive"], row, current_parent_body=OLD, rendered_body=NEW)
        for archive, current, render in ((applied, OLD, NEW), (args["archive"], "Changed parent", NEW),
                                         (args["archive"], OLD, "Changed render")):
            with self.assertRaises(FollowupRejected):
                apply_prepared_followup(archive, row, current_parent_body=current, rendered_body=render)
        changed = copy.deepcopy(args["archive"])
        changed[0]["headline"] = "Edited headline only"
        with self.assertRaises(FollowupRejected):
            apply_prepared_followup(changed, row, current_parent_body=OLD, rendered_body=NEW)

    def test_exact_new_source_required_even_if_development_is_major(self):
        args = fixture()
        args["receipt"]["source_url"] = args["composed"]["source_url"] = args["archive"][0]["source_url"]
        with self.assertRaisesRegex(FollowupRejected, "source_already_published"):
            prepare_followup(**args)
        args = fixture()
        args["archive"].append({"slug": "other-event", "source_history": [{"source_url": "https://example.org/arrest"}]})
        with self.assertRaisesRegex(FollowupRejected, "source_already_published"):
            prepare_followup(**args)

    def test_bare_relationship_cannot_change_canonical_projection(self):
        args = fixture()
        row = prepare_followup(**args)
        by_slug = {args["parent_slug"]: args["archive"][0], row["slug"]: row}
        corrupt = copy.deepcopy(row)
        corrupt.pop("followup_publication_receipt")
        by_slug[row["slug"]] = corrupt
        self.assertFalse(valid_edition(corrupt))
        self.assertEqual(edition_family_slugs(by_slug), set())
        by_slug[row["slug"]] = row
        by_slug[args["parent_slug"]]["source_url"] = row["source_url"]
        self.assertEqual(edition_family_slugs(by_slug), set())

    def test_no_mint_against_stale_parent_when_an_edition_exists(self):
        args = fixture()
        row = prepare_followup(**args)
        args["archive"].append(row)
        args["slug"] = "later-milestone"
        args["composed"]["source_url"] = args["receipt"]["source_url"] = "https://example.org/trial"
        args["receipt"]["novel_facts"] = ["A trial date was announced."]
        with self.assertRaisesRegex(FollowupRejected, "parent_is_not_unambiguous_latest_edition"):
            prepare_followup(**args)



def _page(row, body, related=""):
    link = f'<a href="/articles/{related}.html">Related coverage</a>' if related else ""
    return (f'<link rel="canonical" href="https://treasurecoast.today/articles/{row["slug"]}.html">'
            f'<h1 class="article-headline">{row["headline"]}</h1><div class="article-body">{body}</div>{link}')


class TestLiveForwardEdition(unittest.TestCase):
    def forward_fixture(self):
        from scripts.live_followup_publication import prepare_forward_edition
        args = fixture()
        parent = args["archive"][0]
        class Desk:
            calls = 0
            def review(self, *unused):
                self.calls += 1
                return args["verdict"]
        desk = Desk()
        kw = dict(archive=args["archive"], parent=parent, hero=args["composed"], receipt=args["receipt"],
                  prior_html=_page(parent, OLD), committed_html=_page(parent, OLD), committed_parent=copy.deepcopy(parent),
                  draft_html=_page(args["composed"], NEW), slug=args["slug"], published_at=NOW, desk=desk,
                  render=lambda row, parent: _page(row, NEW, parent["slug"]),
                  context_passed=True, target_authorized=True, publishable=True)
        return prepare_forward_edition, kw, args

    def test_writer_and_independent_final_gate(self):
        import tempfile
        from pathlib import Path
        from scripts.live_followup_publication import transition_violations, verify_forward_edition_receipts
        prepare, kw, args = self.forward_fixture()
        parent = kw["parent"]
        row, page, result = prepare(**kw)
        self.assertEqual(result["status"], "standalone_prepared")
        self.assertEqual(kw["desk"].calls, 1)
        self.assertTrue(valid_edition(row))
        self.assertEqual(args["archive"], [kw["committed_parent"]])
        combined = args["archive"] + [row]
        record = {"new_slug": row["slug"], "target_slug": parent["slug"], "source_url": row["source_url"],
                  "updated_headline": row["headline"], "transaction_id": row["followup_publication_receipt"]["transaction_id"]}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "articles").mkdir()
            old_page = _page(parent, OLD)
            parent_path = root / "articles" / (parent["slug"] + ".html")
            parent_path.write_text(_page(parent, OLD, row["slug"]))
            new_path = root / "articles" / (row["slug"] + ".html")
            new_path.write_text(page)
            for filename in ("archive.html", "feed.xml", "sitemap.xml", "news-sitemap.xml"):
                (root / filename).write_text(f"/articles/{row['slug']}.html")
            baseline = lambda path: old_page if path == f"articles/{parent['slug']}.html" else None
            self.assertEqual(verify_forward_edition_receipts(root, [record], combined), {parent["slug"]: record})
            self.assertEqual(transition_violations(root, args["archive"], combined, baseline), [])
            parent_path.write_text(_page(parent, "Original body overwritten", row["slug"]))
            self.assertTrue(transition_violations(root, args["archive"], combined, baseline))
            parent_path.write_text(_page(parent, OLD, row["slug"]))
            (root / "feed.xml").write_text("")
            self.assertTrue(transition_violations(root, args["archive"], combined, baseline))
            corrupt = copy.deepcopy(combined)
            corrupt[-1]["followup_publication_receipt"]["source_url"] = "https://example.org/different"
            self.assertTrue(transition_violations(root, combined, corrupt, baseline))

    def test_writer_authority_rejections_and_fallback(self):
        for change in ({"target_authorized": False}, {"context_passed": False}, {"publishable": False},
                       {"committed_html": '<div class="article-body">Changed parent</div>'}):
            prepare, kw, _ = self.forward_fixture()
            row, page, result = prepare(**{**kw, **change})
            self.assertIsNone(row)
            self.assertIsNone(page)
            self.assertEqual(kw["desk"].calls, 0)
        prepare, kw, args = self.forward_fixture()
        args["verdict"]["action"] = "update_existing"
        self.assertIsNone(prepare(**kw)[0])
        prepare, kw, args = self.forward_fixture()
        kw["render"] = lambda row, parent: _page(parent, NEW, row["slug"])
        self.assertIsNone(prepare(**kw)[0])
        prepare, kw, args = self.forward_fixture()
        kw["archive"].append({"slug": "source-already-used", "source_url": args["receipt"]["source_url"]})
        self.assertIsNone(prepare(**kw)[0])
        self.assertEqual(kw["desk"].calls, 0)


if __name__ == "__main__":
    unittest.main()
