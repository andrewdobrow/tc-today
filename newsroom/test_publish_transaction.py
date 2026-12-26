"""Atomic preview Git boundary and failure recovery; no network access."""
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
import test_stage_copy
import test_stage_publish
from editorial_authority import connect,approve,release,stage_hash,GENESIS
from publish_transaction import (git,git_text,initialize,current,prepare,commit,status,import_candidate,
                                 REF,JOURNALS,MARKER,tree_id,parents)
from test_bunny_delivery import fake_bunny
from bunny_delivery import deliver,stage_digest

def source_git(path,*args):
    return git_text(path,*args,bare=False)

def seed_source(root):
    source_git(root,"init","-q","--initial-branch=main")
    source_git(root,"add","-A")
    source_git(root,"commit","-qm","Immutable test source")
    return source_git(root,"rev-parse","HEAD")

def change_in_source(root,rel,text):
    p=root/rel;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(text)
    source_git(root,"add","-A");source_git(root,"commit","-qm","Concurrent engine candidate")
    return source_git(root,"rev-parse","HEAD")

class TransactionTests(unittest.TestCase):
    def setUp(self):
        self.f=test_stage_copy.CopyTests();self.f.setUp();self.root=self.f.root;self.base=self.f.f.base
        self.f.save(rich='<p>Durable <strong>published</strong> copy.</p>')
        self.f.stage()
        self.ledger=self.base/"ledger.sqlite3";self.db=connect(self.ledger,create=True)
        self.approval=approve(self.db,self.f.dest,GENESIS,stage_hash(self.f.dest));self.head=self.approval["id"]
        (self.root/"images").mkdir();(self.root/"images"/"original.bin").write_bytes(b"preserved")
        (self.root/"scripts").mkdir();(self.root/"scripts"/"source.py").write_text("unchanged\n")
        self.tip=seed_source(self.root);self.repo=self.base/"preview.git"
        initialize(self.repo,self.root,self.tip)
    def tearDown(self):self.db.close();self.f.tearDown()
    def planned(self,**kw):
        return prepare(self.repo,self.db,current(self.repo),self.head,**kw)
    def finish(self,t,**kw):
        return commit(self.repo,self.ledger,t["id"],t["confirmation"],**kw)
    def show(self,rel):
        return git_text(self.repo,"show",current(self.repo)+":"+rel)
    def engine_candidate(self,change):
        # A real local generator clone, never a remote. Build from the exact
        # current preview tip and import without changing its visible ref.
        clone=self.base/("engine-"+str(len(list(self.base.glob("engine-*")))))
        source_git(self.base,"clone","-q","--local",str(self.repo),str(clone))
        change(clone)
        source_git(clone,"add","-A");source_git(clone,"commit","-qm","Engine output")
        candidate=source_git(clone,"rev-parse","HEAD")
        import_candidate(self.repo,clone,candidate,current(self.repo))
        return candidate
    def test_single_pointer_publication_and_zero_change_repeat(self):
        t=self.planned()
        self.assertEqual(current(self.repo),self.tip)
        self.assertEqual(status(self.repo,t["id"])["status"],"prepared")
        self.assertEqual(source_git(self.root,"rev-parse","HEAD"),self.tip)
        self.assertEqual(self.finish(t)["status"],"committed")
        self.assertEqual(current(self.repo),t["result"])
        self.assertEqual(parents(self.repo,t["result"]),[self.tip])
        self.assertIn("Revised headline",self.show("feed.xml"))
        self.assertIn("Durable <strong>published</strong>",self.show("articles/"+self.f.slug+".html"))
        self.assertEqual(self.show("images/original.bin"),"preserved")
        self.assertEqual(self.show("scripts/source.py"),"unchanged")
        self.assertTrue(self.finish(t)["recovered"])
        second=self.planned();self.assertTrue(second["no_change"]);self.assertEqual(second["changed_files"],0)
        self.assertEqual(self.finish(second)["status"],"no_change")
        self.assertEqual(current(self.repo),t["result"])
        self.assertEqual(source_git(self.root,"status","--porcelain"),"")
    def test_search_and_ranking_are_committed_with_approved_copy(self):
        from public_reference_projection import SEARCH,RANKING,RANK_FIELDS
        row=json.loads((self.root/"archive.json").read_text())[0]
        slug=self.f.slug
        search={"schema_version":2,"stories":{slug:{"url":"/articles/"+slug+".html",
            "headline":row["headline"],"teaser":row["teaser"],"category":"News",
            "date":"2026-12-20","cities":[],"counties":[]}}}
        item={k:None for k in RANK_FIELDS}
        item.update(slug=slug,headline=row["headline"],rank=1,priority_score=17)
        ranking={"schema_version":1,"selected":[item],"excluded":[]}
        for rel,doc in ((SEARCH,search),(RANKING,ranking)):
            f=self.root/rel;f.parent.mkdir(exist_ok=True);f.write_text(json.dumps(doc))
        source_git(self.root,"add","-A")
        source_git(self.root,"commit","-qm","Indexes consumed by readers")
        self.tip=source_git(self.root,"rev-parse","HEAD")
        self.repo=self.base/"indexed-preview.git"
        initialize(self.repo,self.root,self.tip)
        t=self.planned()
        self.assertEqual(self.finish(t)["status"],"committed")
        self.assertEqual(json.loads(self.show(SEARCH))["stories"][slug]["headline"],"Revised headline")
        result=json.loads(self.show(RANKING))["selected"][0]
        self.assertEqual(result["headline"],"Revised headline")
        self.assertEqual(result["priority_score"],17)
        self.assertEqual(result["rank"],1)
        self.assertTrue(self.planned()["no_change"])
    def test_stale_confirmation_and_journal_tamper(self):
        t=self.planned()
        with self.assertRaisesRegex(ValueError,"Confirm"):commit(self.repo,self.ledger,t["id"],"0"*64)
        (self.repo/JOURNALS/t["id"]/"replay/rendered/feed.xml").write_text("tamper")
        with self.assertRaisesRegex(ValueError,"checksum"):self.finish(t)
        self.assertEqual(current(self.repo),self.tip)
    def test_competing_transactions_cannot_overwrite(self):
        first=self.planned();second=self.planned()
        self.finish(first)
        with self.assertRaisesRegex(ValueError,"tip moved"):self.finish(second)
        self.assertEqual(status(self.repo,second["id"])["status"],"stale")
        self.assertEqual(current(self.repo),first["result"])
    def test_approval_change_invalidates_transaction(self):
        t=self.planned()
        release(self.db,self.approval["publication_id"],self.head,self.head)
        with self.assertRaisesRegex(ValueError,"Approval ledger changed"):self.finish(t)
        self.assertEqual(current(self.repo),self.tip)
    def test_interruption_before_cas_and_retry(self):
        t=self.planned()
        def interrupt():raise RuntimeError("simulated process interruption")
        with self.assertRaisesRegex(RuntimeError,"interruption"):self.finish(t,before_cas=interrupt)
        self.assertEqual(current(self.repo),self.tip)
        self.assertEqual(status(self.repo,t["id"])["status"],"prepared")
        self.finish(t)
        self.assertEqual(current(self.repo),t["result"])
    def test_lost_acknowledgement_after_cas_recovers(self):
        t=self.planned()
        import publish_transaction as p
        real=p.git
        def lost_ack(repo,*args,**kw):
            out=real(repo,*args,**kw)
            if args[0]=="update-ref":raise RuntimeError("lost acknowledgement")
            return out
        with patch.object(p,"git",side_effect=lost_ack):
            with self.assertRaisesRegex(RuntimeError,"lost acknowledgement"):self.finish(t)
        self.assertEqual(status(self.repo,t["id"])["status"],"committed")
        self.assertTrue(self.finish(t)["recovered"])
    def test_engine_regeneration_and_new_article_preserved(self):
        first=self.planned();self.finish(first)
        def regenerate(clone):
            for f in ("feed.xml","index.html"):(clone/f).write_bytes((self.root/f).read_bytes())
            (clone/"events.html").write_text("<p>New generated calendar</p>")
        candidate=self.engine_candidate(regenerate)
        self.assertEqual(current(self.repo),first["result"])
        t=self.planned(candidate=candidate);self.assertEqual(t["changed_files"],2)
        self.finish(t)
        self.assertIn("Revised headline",self.show("feed.xml"));self.assertIn("Revised headline",self.show("index.html"))
        self.assertEqual(self.show("events.html"),"<p>New generated calendar</p>")
        self.assertEqual(parents(self.repo,t["result"]),[candidate])
        self.assertEqual(status(self.repo,first["id"])["status"],"committed_then_advanced")
        self.assertTrue(self.finish(first)["recovered"])
    def test_new_material_reporting_stops_engine_candidate(self):
        self.finish(self.planned());old=current(self.repo)
        def material(clone):
            p=clone/"archive.json";rows=json.loads(p.read_bytes())
            rows[0]["canonical_last_material_update_at"]="2030-01-01T00:00:00Z";p.write_text(json.dumps(rows))
        candidate=self.engine_candidate(material)
        with self.assertRaisesRegex(ValueError,"Material reporting"):self.planned(candidate=candidate)
        self.assertEqual(current(self.repo),old)
    def test_cas_race_and_stale_engine_candidate(self):
        t=self.planned()
        candidate=self.engine_candidate(lambda clone:(clone/"events.html").write_text("new"))
        def advance():git(self.repo,"update-ref","--no-deref",REF,candidate,self.tip)
        with self.assertRaisesRegex(ValueError,"tip moved"):self.finish(t,before_cas=advance)
        self.assertEqual(current(self.repo),candidate)
        with self.assertRaisesRegex(ValueError,"direct child"):self.planned(candidate=self.tip)
    def test_regular_global_repository_refuses_transaction(self):
        with self.assertRaisesRegex(ValueError,"outside|dedicated"):prepare(self.root,self.db,self.tip,self.head)
        with self.assertRaisesRegex(ValueError,"NEW|outside"):initialize(self.root,self.root,self.tip)
        source_git(self.repo,"remote","add","origin","https://invalid.example/not-used")
        with self.assertRaisesRegex(ValueError,"without remotes"):self.planned()
    def test_replay_evidence_cannot_be_bypassed_with_recomputed_journal_digest(self):
        t=self.planned();root=self.repo/JOURNALS/t["id"];p=root/"replay/replay.json";m=json.loads(p.read_bytes())
        # Remove one diagnostic and recompute the caller-visible journal digest.
        # The deterministic fresh replay during confirmation must still fail.
        m["diagnostics"].append({"slug":self.f.slug,"path":"fake.json","reason":"tamper"})
        from stage_publish import json_bytes
        from content_contract import sha
        p.write_bytes(json_bytes(m))
        j=root/"transaction.json";doc=json.loads(j.read_bytes());doc["replay_digest"]=sha(p.read_bytes());doc["diagnostics"]=len(m["diagnostics"]);j.write_bytes(json_bytes(doc))
        with self.assertRaisesRegex(ValueError,"Recomputed publication"):commit(self.repo,self.ledger,t["id"],sha(j.read_bytes()))
        self.assertEqual(current(self.repo),self.tip)

class MediaTransactionTests(unittest.TestCase):
    def setUp(self):
        self.f=test_stage_publish.StageTests();self.f.setUp()
        self.base=self.f.base;self.f.stage();self.ledger=self.base/"ledger.sqlite3";self.db=connect(self.ledger,create=True)
        client=fake_bunny();stage=self.base/"stage";dest=self.base/"delivered"
        self.delivery=deliver(stage,dest,client,stage_digest(stage))
        self.head=approve(self.db,dest,GENESIS,stage_hash(dest),delivery_client=client,allow_simulated=True)["id"]
        self.tip=seed_source(self.f.root);self.repo=self.base/"preview.git";initialize(self.repo,self.f.root,self.tip)
    def tearDown(self):self.db.close();self.f.tearDown()
    def test_simulated_media_private_test_only(self):
        with self.assertRaisesRegex(ValueError,"Simulated"):prepare(self.repo,self.db,self.tip,self.head)
        t=prepare(self.repo,self.db,self.tip,self.head,allow_simulated=True)
        with self.assertRaisesRegex(ValueError,"Simulated"):commit(self.repo,self.ledger,t["id"],t["confirmation"])
        commit(self.repo,self.ledger,t["id"],t["confirmation"],allow_simulated=True)
        for rel in ("archive.json","feed.xml","index.html","data/rss-social-image-authority.json"):
            self.assertIn(self.delivery["asset_url"],git_text(self.repo,"show",t["result"]+":"+rel))
        self.assertEqual(source_git(self.f.root,"rev-parse","HEAD"),self.tip)
        markup=git_text(self.repo,"show",t["result"]+":articles/"+self.f.slug+".html")
        from presentation_policy import public_hero
        self.assertEqual(markup,public_hero(markup))
        self.assertIn("image_credit",git_text(self.repo,"show",t["result"]+":archive.json"))
        from engine_shadow import inspect
        preview=self.base/"published-preview";source_git(self.base,"clone","-q","--local",str(self.repo),str(preview))
        observation=inspect(preview,self.ledger,self.base/"shadow-reports","deploy","news",allow_simulated=True)
        self.assertEqual(observation["would_change_files"],0,observation)

