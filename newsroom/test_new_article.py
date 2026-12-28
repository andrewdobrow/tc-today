import json
import unittest
import new_article as n

class NewArticleTests(unittest.TestCase):
    def test_validation_and_metadata(self):
        p=n.empty_payload() | {"headline":"A new story for Stuart","category":"business","county":"martin",
                               "town":"Stuart","body_html":"<h2>Facts</h2><p><strong>Reporting</strong></p><script>alert(1)</script>",
                               "body":"forged","image_url":"/images/test.webp",
                               "carousel_json":json.dumps([{"url":"/images/test.webp","alt":"A photo","credit":"TCT","hash":"forged"}])}
        refs=[]
        p=n.validate(p,refs.extend)
        self.assertIn("Reporting",p["body"]);self.assertNotIn("forged",p["body"])
        self.assertNotIn("alert",p["body_html"])
        self.assertEqual(json.loads(p["carousel_json"])[0],{"url":"https://treasurecoast.today/images/test.webp","alt":"A photo","credit":"TCT"})
        self.assertEqual(refs,["https://treasurecoast.today/images/test.webp"])
        self.assertEqual(n.validate(p),p)
        self.assertTrue(n.proposed_slug(p).endswith("a-new-story-for-stuart"))
    def test_invalid_photo_metadata_and_dates_fail(self):
        p=n.empty_payload()|{"headline":"Local news","category":"st_lucie"}
        for bad in ({"publish_on":"2026-02-30"},{"county":"martin"},{"image_url":"javascript:bad"},
                    {"sponsor_url":"https://example.test"},{"category":"unknown"},
                    {"body_html":"<p>tct-media:sha256:abc</p>"},{"image_url":"/images/test.webp","carousel_json":'[{"url":"/images/other.webp"}]'}):
            with self.subTest(bad=bad),self.assertRaises(ValueError):n.validate(p|bad)
    def test_private_media_checked_and_preview_uses_authenticated_thumbnail(self):
        ref="tct-media:sha256:"+"a"*64
        p=n.empty_payload()|{"headline":"Local news","category":"business","teaser":"Teaser","body_html":"<p>Copy.</p>",
                             "image_url":ref,"carousel_json":json.dumps([{"url":ref,"alt":"Photo","credit":"Photographer"}])}
        with self.assertRaises(ValueError):
            n.validate(p,lambda refs: (_ for _ in ()).throw(ValueError("Unavailable")))
        checked=n.validate(p)
        record={"id":"12345678-1234-4234-8234-123456789abc","revision":1,"saved_at":"2026-12-27","payload":checked}
        markup=n.preview(n.record(record,record["id"]),True)
        self.assertIn("/media/asset/"+"a"*64,markup);self.assertNotIn(ref,markup)
        self.assertIn("already exists",markup)
        self.assertNotIn("Publish approved",markup)
