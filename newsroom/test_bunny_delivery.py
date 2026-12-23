"""No-network tests: all HTTP responses are supplied by a local fake."""
import json
from pathlib import Path
import shutil
import unittest
from urllib.parse import urlsplit
from bunny_delivery import Bunny,Config,Response,PUBLIC_BASE,asset_identity,deliver,stage_digest,verify_delivery
from editorial_authority import connect,approve,replay,verify_replay,GENESIS,stage_hash
from stage_publish import verify_stage,rollback_stage
from test_media_publish import image_bytes
import test_stage_publish

class FakeTransport:
    def __init__(self):
        self.objects={};self.calls=[];self.cdn_bad=False;self.cdn_mime=None;self.cdn_missing=0
        self.storage_code=None;self.uncertain=False
    @property
    def puts(self):return sum(m=="PUT" for m,_,_ in self.calls)
    def request(self,method,url,headers,body=None):
        self.calls.append((method,url,dict(headers)))
        u=urlsplit(url);storage=u.hostname.endswith("storage.bunnycdn.com")
        if storage:
            assert headers["AccessKey"]=="fake-test-only"
            key=u.path.split("/",2)[2]
        else:
            assert u.hostname=="images.treasurecoast.today" and "AccessKey" not in headers
            key=u.path.lstrip("/")
        if method=="PUT":
            identity=asset_identity(body)
            assert storage and key==identity["storage_key"] and headers["Checksum"]==identity["digest"].upper()
            assert headers["Content-Type"]==identity["mime"]
            self.objects[key]=(identity["mime"],body)
            if self.uncertain:
                self.uncertain=False;raise ConnectionError("test interruption")
            return Response(201)
        if storage and self.storage_code:return Response(self.storage_code)
        if not storage and self.cdn_missing:
            self.cdn_missing-=1;return Response(404)
        if key not in self.objects:return Response(404)
        mime,data=self.objects[key]
        return Response(200,self.cdn_mime or mime if not storage else mime,
                        b"wrong" if not storage and self.cdn_bad else data)

def fake_bunny(transport=None):
    return Bunny(Config("storage.bunnycdn.com","test-zone","fake-test-only",PUBLIC_BASE),
                 transport or FakeTransport(),sleep=lambda _:None)

class TransportTests(unittest.TestCase):
    def test_immutable_reuse_and_credentials(self):
        client=fake_bunny();data=image_bytes();a=client.ensure(data);b=client.ensure(data)
        self.assertEqual(a["public_url"],b["public_url"]);self.assertEqual(a["origin_sha256"],a["cdn_sha256"])
        self.assertEqual(a["disposition"],"uploaded");self.assertEqual(b["disposition"],"reused")
        self.assertEqual(client.transport.puts,1)
        self.assertNotIn("fake-test-only",json.dumps(a))
    def test_corrupt_origin_no_overwrite(self):
        client=fake_bunny();data=image_bytes()
        client.transport.objects[asset_identity(data)["storage_key"]]=("image/png",b"wrong")
        with self.assertRaisesRegex(ValueError,"Storage bytes or MIME"):client.ensure(data)
        self.assertEqual(client.transport.puts,0)
    def test_cdn_bytes_and_mime_fail(self):
        for setting,value in (("cdn_bad",True),("cdn_mime","text/html")):
            client=fake_bunny();setattr(client.transport,setting,value)
            with self.assertRaisesRegex(ValueError,"CDN bytes or MIME"):client.ensure(image_bytes())
            self.assertEqual(client.transport.puts,1)
    def test_replication_retry_and_interrupted_put(self):
        client=fake_bunny();client.transport.cdn_missing=2;client.transport.uncertain=True
        a=client.ensure(image_bytes())
        self.assertEqual(a["disposition"],"recovered_after_uncertain_put");self.assertEqual(client.transport.puts,1)
    def test_auth_and_redirect_fail_before_writes(self):
        for code in (401,302):
            client=fake_bunny();client.transport.storage_code=code
            with self.assertRaisesRegex(ValueError,"HTTP "+str(code)):client.ensure(image_bytes())
            self.assertEqual(client.transport.puts,0)
    def test_restrict_endpoints(self):
        for host,zone,base in (("storage.bunnycdn.com.evil.example","zone",PUBLIC_BASE),
          ("storage.bunnycdn.com","../zone",PUBLIC_BASE),("storage.bunnycdn.com","zone","https://example.org")):
            with self.assertRaises(ValueError):Config(host,zone,"fake-test-only",base)

class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.f=test_stage_publish.StageTests();self.f.setUp()
        self.base=self.f.base;self.source=self.base/"stage";self.dest=self.base/"delivery"
        self.client=fake_bunny();self.db=connect(self.base/"authority.sqlite3",create=True)
    def tearDown(self):self.db.close();self.f.tearDown()
    def delivery(self):return deliver(self.source,self.dest,self.client,stage_digest(self.source))
    def approval(self):
        return approve(self.db,self.dest,GENESIS,stage_hash(self.dest),delivery_client=self.client,allow_simulated=True)
    def test_full_delivery_approval_and_idempotent_replay(self):
        before=self.f.tree();self.f.stage();m=self.delivery()
        self.assertEqual(verify_stage(self.dest),m);self.assertEqual(verify_delivery(self.dest),m)
        self.assertEqual(rollback_stage(self.dest)["restored_files"],len(m["files"]))
        self.assertEqual(self.f.tree(),before);self.assertFalse((self.dest/"rendered/images").exists())
        for r in m["files"]:
            self.assertNotIn(b"newsroom-staging.invalid",(self.dest/"rendered"/r["path"]).read_bytes())
        with self.assertRaisesRegex(ValueError,"Simulated|simulated"):
            approve(self.db,self.dest,GENESIS,stage_hash(self.dest),delivery_client=self.client)
        a=self.approval();self.assertIn("featured",a["locks"])
        with self.assertRaisesRegex(ValueError,"Simulated|simulated"):
            replay(self.f.root,self.db,self.base/"denied")
        out=self.base/"replay";p=replay(self.f.root,self.db,out,allow_simulated=True)
        self.assertEqual(verify_replay(out),p)
        self.assertNotIn("data/article-image-overrides.json",{r["path"] for r in p["files"]})
        row=json.loads((out/"rendered/archive.json").read_bytes())[0]
        self.assertEqual(row["image_url"],m["asset_url"])
        for rel in ("feed.xml","index.html","data.json","data/rss-social-image-authority.json","articles/"+self.f.slug+".html"):
            self.assertIn(m["asset_url"],(out/"rendered"/rel).read_text())
        clone=self.base/"clone";shutil.copytree(self.f.root,clone)
        for f in p["files"]:(clone/f["path"]).write_bytes((out/"rendered"/f["path"]).read_bytes())
        self.assertEqual(replay(clone,self.db,self.base/"again",allow_simulated=True)["files"],[])
        for rel in ("feed.xml","index.html"):(clone/rel).write_bytes((self.f.root/rel).read_bytes())
        repair=replay(clone,self.db,self.base/"repair",allow_simulated=True)
        self.assertEqual({x["path"] for x in repair["files"]},{"feed.xml","index.html"})
        (clone/"index.html").write_text((clone/"index.html").read_text().replace(self.f.r["image_url"],"https://example.org/independent.png",1))
        with self.assertRaisesRegex(ValueError,"Conflict|conflict"):
            replay(clone,self.db,self.base/"conflict",allow_simulated=True)
        self.assertFalse((self.base/"conflict").exists())
        self.assertEqual(self.f.tree(),before)
    def test_sponsored_gallery_delivery(self):
        photos=self.f.make_gallery(sponsor=True)
        from media_store import upload
        second=upload(self.f.db,image_bytes(color=(20,40,90)),"second.png")
        self.f.gallery_draft([{"url":self.f.asset["reference"],"alt":"Lead"},photos[2],
                              {"url":second["reference"],"alt":"New interior"}],self.f.asset["reference"])
        self.f.stage();m=self.delivery();self.assertEqual(len(m["assets"]),2)
        self.approval();out=self.base/"replay";replay(self.f.root,self.db,out,allow_simulated=True)
        row=json.loads((out/"rendered/archive.json").read_bytes())[0]
        self.assertEqual(row["carousel_images"][1],photos[2])
        self.assertEqual(row["carousel_images"][0]["url"],m["asset_url"])
        self.assertIn(row["carousel_images"][2]["url"],[a["public_url"] for a in m["assets"]])
        self.assertIn("data-tct-sponsored-ad-free",(out/"rendered/articles"/(self.f.slug+".html")).read_text())
    def test_bad_confirmation_and_remote_failure_not_promoted(self):
        self.f.stage()
        with self.assertRaisesRegex(ValueError,"Confirm"):deliver(self.source,self.dest,self.client,"wrong")
        self.assertEqual(self.client.transport.puts,0)
        self.client.transport.cdn_bad=True
        with self.assertRaisesRegex(ValueError,"CDN bytes"):self.delivery()
        self.assertFalse(self.dest.exists())
        self.client.transport.cdn_bad=False
        m=self.delivery();self.assertEqual(m["assets"][0]["disposition"],"reused")
        (self.dest/"rendered/index.html").write_text("tampered")
        with self.assertRaisesRegex(ValueError,"checksum"):verify_delivery(self.dest)
