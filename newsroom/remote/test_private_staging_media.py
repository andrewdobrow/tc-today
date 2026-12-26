"""Staging assets never masquerade as verified public Bunny media."""
from contextlib import closing
import copy
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parent))
from artifact_readback import verify_approved_features
from bunny_delivery import deliver
from cms_cloudflare_publish import staging_approvals
from editorial_authority import approve,connect,GENESIS,replay,state,stage_hash
from remote_authority import read_rows
from staging_media import BASE,CONFIG,MODE,PROJECT_URL,Client,receipt_identity,validate_receipt,collect,add_projection
from publication_guard import validate_overlay,confirm_aligned,apply_overlay,GuardError
import hosted_staging
import test_stage_publish

class PrivateClient:
    mode=MODE
    def __init__(self):self.config=self;self.data={}
    def public(self):return dict(CONFIG)
    def ensure(self,data):
        r=receipt_identity(data);self.data[r["digest"]]=data;return r
    def verify(self,r):
        validate_receipt(r);return self.data[r["digest"]]

class PrivateStagingMediaTests(unittest.TestCase):
    def setUp(self):
        self.f=test_stage_publish.StageTests();self.f.setUp()
        self.db=connect(self.f.base/"authority.sqlite3",create=True)
        self.client=PrivateClient()
    def tearDown(self):self.db.close();self.f.tearDown()
    def deliver(self):
        self.f.stage();stage=self.f.base/"stage";package=self.f.base/"delivery"
        deliver(stage,package,self.client,stage_hash(stage))
        return package
    def approve(self,package):
        approve(self.db,package,GENESIS,stage_hash(package),delivery_client=self.client,private_staging=True)
        return state(self.db)
    def test_private_feature_replay_projection_and_production_rejection(self):
        from test_private_reference_policy import audience_report_fixture
        report=audience_report_fixture(self.f.slug)
        self.f.write("data/audience-features-report.json",report)
        self.f.write("data/discovery-audit.json",report["discovery_audit"])
        self.f.run_audit()
        package=self.deliver()
        with self.assertRaises(ValueError):
            approve(self.db,package,GENESIS,stage_hash(package),delivery_client=self.client,allow_simulated=True)
        head,active,events=self.approve(package)
        entry=next(iter(active.values()));receipt=entry["receipts"][0];url=receipt["public_url"]
        self.assertTrue(url.startswith(BASE+"/images/newsroom-private/"))
        with self.assertRaises(ValueError):replay(self.f.root,self.db,self.f.base/"normal",allow_simulated=True)
        with self.assertRaises(ValueError):staging_approvals(active)
        self.assertEqual(staging_approvals(active,media_enabled=True)[0],(self.f.slug,))
        out=self.f.base/"replay"
        manifest=replay(self.f.root,self.db,out,private_staging=True,public_presentation=True)
        rendered=out/"rendered"
        with self.assertRaises(GuardError):validate_overlay(self.f.root,out,head)
        self.assertEqual(validate_overlay(self.f.root,out,head,private_staging=True),manifest)
        self.assertFalse(manifest["diagnostics"])
        for rel in ("data/audience-features-report.json","data/discovery-audit.json"):
            self.assertNotIn(rel,{f["path"] for f in manifest["files"]})
        archive=json.loads((rendered/"archive.json").read_bytes())
        features={self.f.slug:entry["locks"]["featured"]["desired"]}
        self.assertEqual(verify_approved_features(archive,lambda rel:(rendered/rel).read_bytes(),features),1)
        for rel in ("feed.xml","index.html","stuart/index.html","data.json","data/rss-social-image-authority.json"):
            self.assertIn(url,(rendered/rel).read_text())
        projection=self.f.base/"projection";(projection/"assets").mkdir(parents=True)
        paths=add_projection(projection,collect(active),self.client,max_files=20,max_file=16*1024*1024)
        self.assertEqual(len(paths),1)
        self.assertEqual(receipt_identity((projection/"assets"/paths[0].lstrip("/")).read_bytes()),receipt)
        bad=copy.deepcopy(receipt);bad["public_url"]="https://images.treasurecoast.today/evil.png"
        with self.assertRaises(ValueError):validate_receipt(bad)
        raw,ident=self.db.execute("select event,digest from events").fetchone()
        snapshot={"version":1,"sequence":1,"head":ident,"events":[{"seq":1,"event_json":raw,"digest":ident}]}
        with self.assertRaises(ValueError):read_rows(snapshot)
        self.assertEqual(read_rows(snapshot,private_staging=True)[0],ident)
        apply_overlay(self.f.root,out,manifest)
        confirm_aligned(self.f.root,self.db,self.f.base,head,private_staging=True)
    def test_new_secondary_keeps_cover_and_rss(self):
        photos=self.f.make_gallery(sponsor=True)
        desired=[photos[0],{"url":self.f.asset["reference"],"alt":"New private secondary"},photos[1]]
        self.f.gallery_draft(desired)
        package=self.deliver()
        head,active,_=self.approve(package)
        slugs,galleries=staging_approvals(active,media_enabled=True)
        self.assertEqual(galleries[self.f.slug]["lead_url"],self.f.r["image_url"])
        out=self.f.base/"replay"
        manifest=replay(self.f.root,self.db,out,private_staging=True,public_presentation=True)
        self.assertEqual({x["path"] for x in manifest["files"]},{"archive.json","articles/"+self.f.slug+".html"})
        self.assertEqual(len(collect(active)),1)
    def test_real_client_checks_project_private_metadata_and_bytes(self):
        data=test_stage_publish.image_bytes()
        r=receipt_identity(data);digest=r["digest"]
        original=r["storage_key"];preview_digest="a"*64
        a={**r,"original_key":original,"preview_key":"preview/"+digest[:2]+"/"+digest+"/"+preview_digest+".webp",
           "preview_digest":preview_digest,"preview_size":100,"filename":"test.png","created_at":"test","ready":True}
        backend=Mock(_url=PROJECT_URL);backend.media_read.return_value=a
        storage=Mock();storage.machine.url=PROJECT_URL;storage.get.return_value=data
        client=Client(backend,storage)
        with patch("staging_media.sm.upload",return_value={"digest":digest}):
            self.assertEqual(client.ensure(data),r)
        storage.get.assert_called_with(original,digest,r["size"],r["mime"])
        storage.get.return_value=b"wrong"
        with self.assertRaises(ValueError):client.verify(r)
        backend._url="https://wrong.supabase.co"
        with self.assertRaises(ValueError):Client(backend,storage)

    def test_retire_only_exact_predecessor_after_retained_journal_check(self):
        old=self.f.base/"tct-newsroom-hosted-staging-v9"
        current=self.f.base/"tct-newsroom-hosted-staging-v10"
        old.mkdir(mode=0o700);current.mkdir(mode=0o700)
        previous={"mode":"private-hosted-staging","production_enabled":False,"generation":"a"*40,"artifact_fingerprint":"b"*64}
        proof={"fence":3}
        active={**previous,"generation":"c"*40,"previous_generation":previous["generation"],"retained_publication":proof}
        hosted_staging.write_private(old/"receipt.json",json.dumps(previous).encode())
        for root in (old,current):
            (root/"source").mkdir()
            (root/"bundle"/"site").mkdir(parents=True)
            (root/"bundle"/"manifest.json").write_text("retained")
            (root/"cloudflare-publisher").mkdir()
        history=[(3,old/"cloudflare-publisher"/"run-1",{"status":"verified"},{"fence":3})]
        copied=[(3,current/"cloudflare-publisher"/"run-1",history[0][2],history[0][3])]
        with patch.object(hosted_staging,"receipt",return_value=(current,active,"unused")),patch.object(hosted_staging,"retained_publication",return_value=(proof,old,history,b"unused")),patch("staging_publication.completed_journals",return_value=[]):
            with self.assertRaisesRegex(ValueError,"not retained"):hosted_staging.retire_previous_snapshot(current,old)
        self.assertTrue((old/"source").exists())
        with patch.object(hosted_staging,"receipt",return_value=(current,active,"unused")),patch.object(hosted_staging,"retained_publication",return_value=(proof,old,history,b"unused")),patch("staging_publication.completed_journals",return_value=copied):
            hosted_staging.retire_previous_snapshot(current,old)
        self.assertFalse((old/"source").exists());self.assertFalse((old/"bundle"/"site").exists())
        self.assertTrue((old/"bundle"/"manifest.json").exists());self.assertTrue((old/"cloudflare-publisher").exists())
        self.assertTrue((current/"source").exists());self.assertTrue((current/"bundle"/"site").exists())

    def test_disk_preflight_before_clone(self):
        with patch.object(hosted_staging.shutil,"disk_usage",return_value=Mock(free=1)):
            with self.assertRaisesRegex(ValueError,"disk space"):
                hosted_staging.require_disk_space(self.f.base,1024,"test")
if __name__=="__main__":unittest.main()
