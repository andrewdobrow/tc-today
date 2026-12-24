"""Regression coverage of read-only actual engine-hook integration."""
import contextlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest.mock import patch
import test_stage_copy
import test_stage_publish
from test_publish_transaction import source_git,seed_source
from test_bunny_delivery import fake_bunny
from bunny_delivery import deliver,stage_digest
from editorial_authority import connect,approve,stage_hash,GENESIS,replay
from engine_shadow import inspect,public_summary,generated_path
from publish_transaction import git_env,git_text
from presentation_policy import public_hero

CODE=Path(__file__).resolve().parent
PROJECT=CODE.parent

def install_hook_fixture(root):
    (root/"scripts").mkdir(exist_ok=True)
    for n in ("push_generated_update.sh","newsroom_shadow_report.sh","editorial_chronology.py"):
        shutil.copy2(PROJECT/"scripts"/n,root/"scripts"/n)
    shutil.copytree(CODE,root/"newsroom",ignore=shutil.ignore_patterns("__pycache__"))

def apply_overlay(stage,root):
    for file in (stage/"rendered").rglob("*"):
        if file.is_file():shutil.copy2(file,root/file.relative_to(stage/"rendered"))

class ShadowTests(unittest.TestCase):
    def setUp(self):
        self.f=test_stage_copy.CopyTests();self.f.setUp();self.root=self.f.root;self.base=self.f.f.base
        self.f.save(rich='<p>Private approved <strong>copy</strong>.</p>');self.f.stage()
        self.ledger=self.base/"private-ledger.sqlite3";self.db=connect(self.ledger,create=True)
        self.head=approve(self.db,self.f.dest,GENESIS,stage_hash(self.f.dest))["id"]
        install_hook_fixture(self.root)
        self.tip=seed_source(self.root)
        self.remote=self.base/"local-origin.git"
        source_git(self.base,"clone","-q","--bare","--local",str(self.root),str(self.remote))
        self.clone=self.base/"candidate";source_git(self.base,"clone","-q","--local",str(self.remote),str(self.clone))
        self.reports=self.base/"private-reports"
    def tearDown(self):self.db.close();self.f.tearDown()
    def observe(self,phase="push",writer="news",**kw):
        return inspect(self.clone,self.ledger,self.reports,phase,writer,**kw)
    def commit_candidate(self):
        source_git(self.clone,"add","-A");source_git(self.clone,"commit","-qm","Generated local candidate")
    def test_read_only_candidate_and_public_summary(self):
        (self.clone/"events.html").write_text("private test calendar")
        self.commit_candidate();h=source_git(self.clone,"rev-parse","HEAD")
        result=self.observe(expected_head=self.head)
        self.assertEqual(result["status"],"would_repair");self.assertGreater(result["would_change_files"],0)
        self.assertEqual(result["candidate"],h);self.assertEqual(result["base"],self.tip)
        self.assertEqual(source_git(self.clone,"status","--porcelain"),"")
        self.assertEqual(git_text(self.remote,"rev-parse","refs/heads/main"),self.tip)
        public=json.dumps(public_summary(result))
        for secret in ("private-ledger","Private approved",self.f.slug,self.head,"proposed_paths"):
            self.assertNotIn(secret,public)
        files=list(self.reports.iterdir());self.assertEqual(len(files),1)
        self.assertEqual(files[0].suffix,".json")
        self.assertNotIn("Private approved",files[0].read_text())
    def test_final_worktree_detects_later_render_changes_not_committed_tree(self):
        apply_overlay(self.f.dest,self.clone)
        final=self.observe("deploy")
        self.assertEqual(final["would_change_files"],0)
        (self.clone/"feed.xml").write_bytes((self.root/"feed.xml").read_bytes())
        dirty=self.observe("deploy");self.assertEqual(dirty["proposed_paths"],["feed.xml"])
        self.assertEqual(self.observe("push")["status"],"would_repair") # HEAD remains raw
        self.assertEqual(source_git(self.clone,"rev-parse","HEAD"),self.tip)
        self.assertEqual((self.clone/"feed.xml").read_bytes(),(self.root/"feed.xml").read_bytes())
    def test_material_conflict_and_expected_head(self):
        rows=json.loads((self.clone/"archive.json").read_bytes());rows[0]["canonical_last_material_update_at"]="2030-01-01T00:00:00Z"
        (self.clone/"archive.json").write_text(json.dumps(rows));self.commit_candidate()
        r=self.observe();self.assertEqual(r["reason"],"material_reporting_conflict")
        self.assertEqual(self.observe(expected_head="0"*64)["reason"],"approval_head_changed")
        self.assertEqual(git_text(self.remote,"rev-parse","refs/heads/main"),self.tip)
    def test_engine_source_delta_not_authorized(self):
        (self.clone/"scripts/new.py").write_text("not engine output")
        self.commit_candidate();r=self.observe()
        self.assertEqual(r["status"],"blocked")
        self.assertEqual(r["reason"],"candidate_delta_requires_review")
        self.assertEqual(r["candidate_review_paths"],["scripts/new.py"])
        self.assertFalse(generated_path("news","data/article-image-overrides.json"))
        self.assertFalse(generated_path("events","archive.json"))
        self.assertTrue(generated_path("events","events/calendar/test.json"))
    def test_event_delta_and_wrong_base(self):
        (self.clone/"events.html").write_text("new");self.commit_candidate()
        self.assertEqual(self.observe(writer="events")["candidate_review_paths"],[])
        (self.clone/"events.html").write_text("newer");self.commit_candidate()
        self.assertEqual(self.observe(writer="events")["reason"],"candidate_base_mismatch")
    def test_private_paths_rejected(self):
        with self.assertRaisesRegex(ValueError,"outside"):inspect(self.clone,self.ledger,self.clone/"leak","deploy","news")
        self.assertFalse((self.clone/"leak").exists())
    def test_empty_ledger_is_not_pass(self):
        empty=self.base/"empty.sqlite3";d=connect(empty,create=True);d.close()
        r=inspect(self.clone,empty,self.reports,"push","news")
        self.assertEqual(r["status"],"no_active_approvals");self.assertFalse(r["cutover_allowed"])
    def test_actual_push_script_post_rebase_observation(self):
        # The editor and engine both begin at the same old generation. A local
        # editor commit arrives while the generator is working. The real shell
        # push script's existing resolution keeps the stale generated card.
        editor=self.base/"editor";source_git(self.base,"clone","-q","--local",str(self.remote),str(editor))
        apply_overlay(self.f.dest,editor)
        source_git(editor,"add","-A");source_git(editor,"commit","-qm","Approved local fixture");source_git(editor,"push","origin","HEAD:main")
        editor_head=source_git(editor,"rev-parse","HEAD")
        p=self.clone/"index.html";p.write_text(p.read_text().replace("<h2>","<h2 class=\"engine-test\">"))
        (self.clone/"events.html").write_text("independent calendar refresh")
        env=git_env()|{"TCT_NEWSROOM_SHADOW":"1","TCT_NEWSROOM_SHADOW_LEDGER":str(self.ledger),
             "TCT_NEWSROOM_SHADOW_REPORT_DIR":str(self.reports),"TCT_NEWSROOM_SHADOW_EXPECTED_HEAD":self.head}
        proc=subprocess.run(["bash","scripts/push_generated_update.sh"],cwd=self.clone,env=env,text=True,
             stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=45)
        self.assertEqual(proc.returncode,0,proc.stdout+proc.stderr)
        self.assertIn("Auto-resolving generated rebase conflict",proc.stdout)
        self.assertIn("TCT_NEWSROOM_SHADOW",proc.stdout)
        r=json.loads(next(self.reports.glob("*.json")).read_bytes())
        remote_head=git_text(self.remote,"rev-parse","refs/heads/main")
        self.assertEqual(r["candidate"],remote_head);self.assertEqual(r["base"],editor_head)
        self.assertEqual(r["status"],"would_repair");self.assertEqual(r["proposed_paths"],["index.html"])
        self.assertIn("engine-test",git_text(self.remote,"show",remote_head+":index.html"))
        self.assertIn("Test article",git_text(self.remote,"show",remote_head+":index.html"))
        self.assertIn("independent calendar",git_text(self.remote,"show",remote_head+":events.html"))
        self.assertNotIn("Private approved",proc.stdout)
    def test_shell_hook_disabled_and_unavailable_are_nonblocking(self):
        env=git_env()|{"TCT_NEWSROOM_SHADOW":"0"}
        p=subprocess.run(["bash","scripts/newsroom_shadow_report.sh","deploy","news"],cwd=self.clone,env=env,capture_output=True,text=True)
        self.assertEqual((p.returncode,p.stdout),(0,""));self.assertFalse(self.reports.exists())
        env["TCT_NEWSROOM_SHADOW"]="1"
        p=subprocess.run(["bash","scripts/newsroom_shadow_report.sh","deploy","news"],cwd=self.clone,env=env,capture_output=True,text=True)
        self.assertEqual(p.returncode,0);self.assertIn("unavailable",p.stdout)

class PresentationPolicyTests(unittest.TestCase):
    def test_media_cleanup_respects_existing_credit_policy_and_archive(self):
        f=test_stage_publish.StageTests();f.setUp()
        try:
            # Real stage fixture with a newly uploaded single featured image.
            f.stage();root=f.root;base=f.base;ledger=base/"ledger.sqlite3";db=connect(ledger,create=True)
            client=fake_bunny();stage=base/"stage";dest=base/"delivered";deliver(stage,dest,client,stage_digest(stage))
            approve(db,dest,GENESIS,stage_hash(dest),delivery_client=client,allow_simulated=True)
            out=base/"replay";replay(root,db,out,allow_simulated=True);apply_overlay(out,root)
            page=root/"articles"/(f.slug+".html");raw=page.read_text();cleaned=public_hero(raw)
            self.assertNotEqual(raw,cleaned);page.write_text(cleaned)
            archive=(root/"archive.json").read_bytes();self.assertIn(b"image_credit",archive)
            seed_source(root)
            report=inspect(root,ledger,base/"reports","deploy","news",allow_simulated=True)
            self.assertEqual(report["would_change_files"],0,report)
            self.assertEqual(page.read_text(),cleaned)
            self.assertEqual((root/"archive.json").read_bytes(),archive)
            self.assertEqual(inspect(root,ledger,base/"reports","deploy","news")["reason"],"simulated_media")
            page.write_text(cleaned.replace('alt="Test image"','alt="Unexpected replacement"'))
            r=inspect(root,ledger,base/"reports","deploy","news",allow_simulated=True)
            self.assertEqual(r["reason"],"editorial_field_conflict")
            db.close()
        finally:f.tearDown()


    def test_next_image_approval_can_start_from_exact_cleaned_public_hero(self):
        from newsroom import connect as editor_connect,import_archive,get_article,FIELDS,save_draft
        from media_store import upload
        from test_media_publish import image_bytes
        f=test_stage_publish.StageTests();f.setUp()
        db=None
        try:
            f.stage();root=f.root;base=f.base;ledger=base/"ledger.sqlite3";db=connect(ledger,create=True)
            client=fake_bunny();stage=base/"stage";dest=base/"delivered";deliver(stage,dest,client,stage_digest(stage))
            first=approve(db,dest,GENESIS,stage_hash(dest),delivery_client=client,allow_simulated=True)
            out=base/"first-preview";replay(root,db,out,allow_simulated=True,public_presentation=True)
            apply_overlay(out,root);page=root/"articles"/(f.slug+".html")
            self.assertNotIn('class="img-credit"',page.read_text())
            f.db.close();f.db=editor_connect(":memory:");import_archive(f.db,root);f.a=get_article(f.db,f.slug)
            asset=upload(f.db,image_bytes(color=(70,20,90)),"next.png")
            v={k:f.a[k] for k in FIELDS};v["image_url"]=asset["reference"]
            save_draft(f.db,f.slug,0,f.a["digest"],v);f.run_audit()
            stage2=base/"stage2";f.stage(stage2);dest2=base/"delivered2";deliver(stage2,dest2,client,stage_digest(stage2))
            second=approve(db,dest2,first["id"],stage_hash(dest2),delivery_client=client,allow_simulated=True)
            self.assertEqual(second["prior_approval"],first["id"])
            next_overlay=base/"second-preview";replay(root,db,next_overlay,allow_simulated=True,public_presentation=True)
            self.assertNotIn('class="img-credit"',(next_overlay/"rendered"/"articles"/(f.slug+".html")).read_text())
        finally:
            if db is not None:db.close()
            f.tearDown()

