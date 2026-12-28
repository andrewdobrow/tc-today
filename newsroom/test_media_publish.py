import hashlib
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import media_store
from newsroom import (connect, import_archive, get_article, latest, save_draft, FIELDS,
                      source_gallery, draft_gallery, preflight_page, editor_page, media_listing)
from content_contract import connect as audit_connect, audit
from publish_plan import build_plan, scan_surfaces
from test_content_contract import row, page, SITE

try:
    from PIL import Image
except ImportError:
    Image=None


def image_bytes(fmt="PNG", size=(900,600), color=(30,80,150), **kw):
    b=io.BytesIO()
    Image.new("RGB",size,color).save(b,format=fmt,**kw)
    return b.getvalue()


@unittest.skipIf(Image is None,"Install newsroom/requirements.txt to test validated uploads")
class LocalMediaTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)/"site"
        (self.root/"articles").mkdir(parents=True)
        self.r=row()
        (self.root/"archive.json").write_text(json.dumps([self.r]))
        (self.root/"articles"/(self.r["slug"]+".html")).write_text(page(self.r))
        self.db=connect(":memory:")
        import_archive(self.db,self.root)

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def test_immutable_original_and_small_preview_deduplication(self):
        original=image_bytes()
        one=media_store.upload(self.db,original,"../../photo.png")
        self.assertEqual(one["filename"],"photo.png")
        self.assertEqual(one["reference"],media_store.PREFIX+hashlib.sha256(original).hexdigest())
        self.assertEqual(one["width"],900)
        self.assertEqual(one["height"],600)
        self.assertEqual(one["mime"],"image/png")
        self.assertNotIn("original",one)
        self.assertNotIn("preview_webp",one)
        two=media_store.upload(self.db,original,"new filename.png")
        self.assertEqual(one,two)
        self.assertEqual(len(media_store.listing(self.db)),1)
        asset=media_store.verified_asset(self.db,one["reference"])
        self.assertEqual(asset["original"],original)
        with Image.open(io.BytesIO(media_store.thumbnail(self.db,one["digest"]))) as thumb:
            self.assertLessEqual(thumb.width,640)
            self.assertLessEqual(thumb.height,480)
            self.assertEqual(thumb.format,"WEBP")
        self.assertIsNone(media_store.thumbnail(self.db,"../archive.json"))
        self.assertEqual(len(media_store.listing(self.db,"photo")),1)

    def test_format_size_corruption_and_budget(self):
        for fmt in ("JPEG","WEBP"):
            data=image_bytes(fmt)
            self.assertEqual(media_store.upload(self.db,data,"wrong-extension.txt")["mime"],media_store.FORMATS[fmt])
        for data in (b"<svg xmlns='http://www.w3.org/2000/svg'/>",b"",b"not an image",image_bytes("PNG")[:50]):
            with self.assertRaises(ValueError):
                media_store.upload(self.db,data,"fake.webp")
        with patch.object(media_store,"MAX_FILE_BYTES",5):
            with self.assertRaises(ValueError):
                media_store.upload(self.db,image_bytes(),"oversize.png")
        with patch.object(media_store,"MAX_PIXELS",100):
            with self.assertRaises(ValueError):
                media_store.upload(self.db,image_bytes(),"oversize-dimensions.png")
        with patch.object(media_store,"MAX_STORE_BYTES",1):
            with self.assertRaises(ValueError):
                media_store.upload(self.db,image_bytes(),"library-full.png")
        anim=io.BytesIO()
        Image.new("RGB",(8,8),"red").save(anim,format="WEBP",save_all=True,append_images=[Image.new("RGB",(8,8),"blue")])
        with self.assertRaisesRegex(ValueError,"Animated"):
            media_store.upload(self.db,anim.getvalue(),"animation.webp")

    def test_saved_upload_and_unknown_local_ref(self):
        a=get_article(self.db,self.r["slug"])
        values={k:a[k] for k in FIELDS}
        values["image_url"]=media_store.PREFIX+"f"*64
        with self.assertRaisesRegex(ValueError,"missing or invalid"):
            save_draft(self.db,a["slug"],0,a["digest"],values)
        uploaded=media_store.upload(self.db,image_bytes(),"new.png")
        values.update(image_url=uploaded["reference"],carousel=[{"url":uploaded["reference"],"alt":"Photo"}])
        save_draft(self.db,a["slug"],0,a["digest"],values)
        d=latest(self.db,a["slug"])
        self.assertEqual(d["image_url"],uploaded["reference"])
        self.assertEqual(draft_gallery(a,d)[0][0]["url"],uploaded["reference"])
        self.assertIn("Choose or upload image",editor_page(self.db,a["slug"],"test"))
        self.assertIn(uploaded["preview"],media_listing(self.db,{}))
        self.assertEqual(get_article(self.db,a["slug"])["image_url"],self.r["image_url"])
        self.db.execute("UPDATE local_media SET original=? WHERE digest=?",(b"corrupt",uploaded["digest"]))
        self.db.commit()
        self.assertIsNone(media_store.verified_asset(self.db,uploaded["reference"]))


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.base=Path(self.temp.name)
        self.root=self.base/"site"
        (self.root/"articles").mkdir(parents=True)
        (self.root/"data").mkdir()
        (self.root/"stuart").mkdir()
        self.r=row()
        slug=self.r["slug"]
        self.write("archive.json",[self.r])
        for rel,obj in {
            "data/canonical-redirects.json":{"redirects":[]},
            "data/custom-retirements.json":{"slugs":[],"headlines":[]},
            "data/article-image-overrides.json":{"overrides":{}},
            "data/editorial_story_registry.json":{"stories":{}},
            "data/editorial_state.json":{},
            "data.json":{"front_page":{"hero":{"headline":self.r["headline"],"image_url":self.r["image_url"]},"cards":[]}},
            "data/top-news-app-feed.json":{"hero":{"slug":slug},"top_stories":[],"more_news":[]},
            "data/rss-social-image-authority.json":{"items":[]},
            "custom_articles.json":[],
        }.items():
            self.write(rel,obj)
        for rel in ["index.html","stuart/index.html","articles/other.html"]:
            (self.root/rel).write_text(f'<a href="/articles/{slug}.html">Link</a>')
        (self.root/"feed.xml").write_text("<rss><channel></channel></rss>")
        (self.root/"sitemap.xml").write_text('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"/>')
        (self.root/"articles"/(slug+".html")).write_text(page(self.r))
        self.audit_path=self.base/"audit.sqlite3"
        self.db=connect(":memory:")
        import_archive(self.db,self.root)
        a=get_article(self.db,slug)
        v={k:a[k] for k in FIELDS}
        v["image_url"]=SITE+"/images/replacement.webp"
        save_draft(self.db,slug,0,a["digest"],v)
    
    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def write(self,rel,obj):
        (self.root/rel).write_text(json.dumps(obj),encoding="utf-8")

    def plan(self):
        a=get_article(self.db,self.r["slug"])
        d=latest(self.db,a["slug"])
        return build_plan(self.db,self.root,self.audit_path,a,d,source_gallery(a)[0],draft_gallery(a,d)[0],False)

    def test_scope_and_read_only_preflight(self):
        before={p:hashlib.sha256(p.read_bytes()).hexdigest() for p in self.root.rglob("*") if p.is_file()}
        plan=self.plan()
        self.assertFalse(plan["publication_enabled"])
        self.assertEqual(plan["operation"],"Media-only targeted update")
        self.assertEqual(plan["changes"],["Featured image"])
        self.assertEqual(plan["audit"]["state"],"not_run")
        self.assertIn("index.html",plan["references"]["Front page"])
        self.assertIn("stuart/index.html",plan["references"]["Archive, county, town and topic pages"])
        self.assertIn("articles/other.html",plan["references"]["Related article pages"])
        self.assertIn("data/top-news-app-feed.json",plan["references"]["Data and feed manifests"])
        self.assertIn("data.json",plan["references"]["Headline-only data references (review)"])
        self.assertEqual(plan["plan_id"],self.plan()["plan_id"])
        self.assertEqual(before,{p:hashlib.sha256(p.read_bytes()).hexdigest() for p in self.root.rglob("*") if p.is_file()})
        slug=self.r["slug"]
        self.assertIn("Publishing disabled",preflight_page(self.db,self.root,self.audit_path,slug,"1"))
        self.assertIn("revision changed",preflight_page(self.db,self.root,self.audit_path,slug,"0"))

    def test_audit_gate_stale_and_source_conflict(self):
        db=audit_connect(self.audit_path)
        try:
            audit(self.root,db)
        finally:
            db.close()
        plan=self.plan()
        self.assertEqual(plan["audit"]["state"],"candidate")
        self.assertFalse(plan["publication_enabled"])
        # An edited unrelated manifest invalidates the full checkout audit.
        self.write("data/editorial_state.json",{"changed":True})
        self.assertEqual(self.plan()["audit"]["state"],"stale")
        # Article/source identity is also verified independently of the audit.
        self.r["headline"]="New source headline"
        self.write("archive.json",[self.r])
        self.assertTrue(any("does not match" in x for x in self.plan()["blockers"]))

    def test_older_audit_policy_cannot_authorize_preflight(self):
        db=audit_connect(self.audit_path)
        try:
            run=audit(self.root,db)
            db.execute("UPDATE audit_runs SET policy_version=1 WHERE id=?",(run,))
            db.commit()
        finally:
            db.close()
        self.assertEqual(self.plan()["audit"]["state"],"stale")

    def test_local_asset_requires_real_staging(self):
        if Image is None:
            self.skipTest("Pillow not available")
        a=get_article(self.db,self.r["slug"])
        image=media_store.upload(self.db,image_bytes(),"photo.png")
        d=latest(self.db,a["slug"])
        v={k:d[k] for k in FIELDS}
        v["image_url"]=image["reference"]
        save_draft(self.db,a["slug"],1,a["digest"],v)
        plan=self.plan()
        self.assertEqual(plan["local_assets"][0]["reference"],image["reference"])
        self.assertTrue(any("immutable Bunny assets" in item for item in plan["blockers"]))
        self.assertFalse(plan["publication_enabled"])

    def test_incomplete_scan_blocks_and_skips_binary_assets(self):
        (self.root/"images").mkdir()
        (self.root/"images"/"some.json").write_text('{"slug":"'+self.r["slug"]+'"}')
        scan=scan_surfaces(self.root,self.r["slug"],self.r["publication_id"])
        self.assertNotIn("images/some.json",scan["hashes"])
        with patch("publish_plan.MAX_FILES",1):
            plan=self.plan()
        self.assertTrue(plan["scan_truncated"])
        self.assertTrue(any("incomplete" in x for x in plan["blockers"]))


if __name__=="__main__":
    unittest.main()

