"""Retained-gallery approval publication is separate from new media delivery."""
import copy
import json
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parent))

from artifact_readback import verify_approved_galleries, ArtifactError
from cms_cloudflare_publish import staging_approvals
from content_contract import ArticlePage, sponsored_render_check
from editorial_authority import approve, connect, GENESIS, replay, stage_hash, state
from media_authority import metadata, schema_image
import test_stage_publish

class RetainedGalleryPublicationTests(unittest.TestCase):
    def setUp(self):
        self.f=test_stage_publish.StageTests()
        self.f.setUp()
        self.db=connect(self.f.base/"authority.sqlite3",create=True)
        # Match the real sponsored gallery: CDN cover and original first
        # slide are deliberately different, already-published references.
        old=self.f.r["image_url"];cover="https://images.treasurecoast.today/articles/cover.webp"
        for path in self.f.root.rglob("*"):
            if path.is_file():
                path.write_bytes(path.read_bytes().replace(old.encode(),cover.encode()))
        self.f.r.update(image_url=cover,source_image_url=old,hosted_image_url=cover,image_sha256="a"*64)
        if self.f.other["image_url"]==old:self.f.other["image_url"]=cover
        self.photos=self.f.make_gallery(sponsor=True)
        self.expected=[self.photos[0],dict(self.photos[2],alt="Updated description",caption="Updated caption"),self.photos[1]]
        self.f.gallery_draft(self.expected)
        self.f.stage()
        stage=self.f.base/"stage"
        approve(self.db,stage,GENESIS,stage_hash(stage))
        _,self.active,_=state(self.db)
        self.entry=next(iter(self.active.values()))

    def tearDown(self):
        self.db.close()
        self.f.tearDown()

    def test_approved_gallery_replays_and_reads_back(self):
        slugs,galleries=staging_approvals(self.active)
        self.assertEqual(slugs,(self.f.slug,))
        self.assertNotEqual(self.entry["lead_url"],self.photos[0]["url"])
        self.assertEqual(galleries[self.f.slug]["photos"],self.expected)
        before=self.f.tree()
        out=self.f.base/"replay"
        manifest=replay(self.f.root,self.db,out,public_presentation=True)
        self.assertEqual({r["path"] for r in manifest["files"]},{"archive.json","articles/"+self.f.slug+".html"})
        self.assertEqual(self.f.tree(),before)
        rendered=out/"rendered"
        archive=json.loads((rendered/"archive.json").read_bytes())
        target="articles/"+self.f.slug+".html"
        original=ArticlePage((self.f.root/target).read_text()).evidence()
        page=(rendered/target).read_text()
        evidence=ArticlePage(page).evidence()
        self.assertEqual(metadata(original),metadata(evidence))
        self.assertEqual(schema_image(original),schema_image(evidence))
        self.assertIn("Updated caption",page)
        self.assertTrue(sponsored_render_check(page,self.f.slug)["passed"])
        seen=[]
        def read(path):
            seen.append(path)
            return page.encode() if path==target else b"verified original"
        self.assertEqual(verify_approved_galleries(archive,read,galleries),3)
        self.assertEqual(seen,[target,"images/a.webp","images/c.webp","images/b.webp"])
        wrong=copy.deepcopy(archive)
        wrong[0]["image_url"]=self.photos[0]["url"]
        with self.assertRaises(ArtifactError):
            verify_approved_galleries(wrong,read,galleries)
        wrong=copy.deepcopy(archive)
        wrong[0]["carousel_images"]=self.photos
        with self.assertRaises(ArtifactError):
            verify_approved_galleries(wrong,read,galleries)
        with self.assertRaises(ArtifactError):
            verify_approved_galleries(archive,lambda _:page.replace("Updated description","Incorrect").encode(),galleries)

    def test_new_photo_lead_change_or_private_receipt_rejected(self):
        for change in ("new","lead","duplicate","receipt","feature","missing_hero","private","cover"):
            with self.subTest(change=change):
                active=copy.deepcopy(self.active);entry=next(iter(active.values()))
                lock=entry["locks"]["carousel_images"]
                desired=copy.deepcopy(lock["desired"])
                if change=="new":desired[1]["url"]="https://example.test/new.webp"
                elif change=="lead":desired[0],desired[1]=desired[1],desired[0]
                elif change=="duplicate":desired.append(desired[0])
                elif change=="receipt":entry["receipts"]=[{"public_url":"https://example.test/asset.webp"}]
                elif change=="feature":entry["locks"]["featured"]={}
                elif change=="missing_hero":del entry["locks"]["hero_html"]
                elif change=="private":desired[1]["url"]="https://newsroom-staging.invalid/example.webp"
                elif change=="cover":entry["lead_url"]="tct-media:private"
                lock["desired"]=desired
                if desired not in lock["accepted"]:lock["accepted"].append(desired)
                with self.assertRaises(ValueError):staging_approvals(active)

    def test_copy_approvals_can_coexist(self):
        active=copy.deepcopy(self.active)
        active["other"]={"slug":"other","locks":{"headline":{"desired":"Another title"}},"receipts":[]}
        slugs,galleries=staging_approvals(active)
        self.assertEqual(set(slugs),{self.f.slug,"other"})
        self.assertEqual(set(galleries),{self.f.slug})

if __name__=="__main__":
    unittest.main()
