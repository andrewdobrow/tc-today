"""Actual local Git push and final-render fixture; no real gateway or Pages."""
import copy
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
import test_engine_shadow
from test_remote_authority import snapshot, EMPTY, Transport, URL, jwt
from test_publish_transaction import source_git
from editorial_authority import state
from publication_guard import (FenceClient,GuardError,push,begin_deploy,check_deploy,finish,
                                private_dir,remote_main)
from publish_transaction import git_text,git_env
from test_content_contract import page

class Reader:
    def __init__(self,s):self.s=s
    def snapshot(self):return copy.deepcopy(self.s)

class Fence:
    def __init__(self,head):self.head=head;self.record=None;self.count=0;self.finished=0
    def call(self,action,r):
        if action=="acquire":
            if self.record or r["head"]!=self.head:raise GuardError("locked or stale")
            self.count+=1;self.record=dict(r,fence=self.count)
        elif self.record!=r:raise GuardError("wrong fence")
        ack={"status":"held" if action!="finish" else "finished","fence":self.record["fence"],"head":r["head"],"fingerprint":r["fingerprint"]}
        if action=="finish":self.finished+=1;self.record=None
        return ack

class GuardTests(unittest.TestCase):
    def setUp(self):
        self.f=test_engine_shadow.ShadowTests();self.f.setUp()
        self.root=self.f.clone;self.base=self.f.base;self.remote=self.f.remote
        self.reader=Reader(snapshot(self.f.db));self.fence=Fence(self.f.head)
        self.directory=private_dir(self.root,self.base/"fence")
        self.artifact=self.base/"public-bundle"
    def tearDown(self):self.f.tearDown()
    def commit(self):self.f.commit_candidate()
    def test_actual_push_retains_approved_copy_and_unrelated_reporting(self):
        # Independent new reporting on another existing publication remains intact.
        other=self.root/"articles"/(self.f.f.f.other["slug"]+".html")
        other.write_text(other.read_text().replace("See <a","Fresh independent reporting. See <a"))
        (self.root/"events.html").write_text("Independent refreshed calendar")
        self.commit()
        self.assertTrue(push(self.root,self.reader,self.fence,self.directory,"news"))
        tip=remote_main(self.root)
        self.assertEqual(git_text(self.remote,"rev-parse",tip+"^"),self.f.tip)
        self.assertIn("Revised headline",git_text(self.remote,"show",tip+":archive.json"))
        self.assertIn("Private approved",git_text(self.remote,"show",tip+":articles/"+self.f.f.slug+".html"))
        self.assertIn("Revised description",git_text(self.remote,"show",tip+":feed.xml"))
        self.assertIn("Fresh independent reporting",git_text(self.remote,"show",tip+":"+other.relative_to(self.root).as_posix()))
        self.assertEqual(git_text(self.remote,"show",tip+":events.html"),"Independent refreshed calendar")
        self.assertEqual(self.fence.finished,1)
        self.assertFalse((self.directory/"publication.json").exists())
        self.assertNotIn("token",json.loads((self.directory/"finished.json").read_text()))
    def test_separate_followup_is_not_overwritten_by_original_approval(self):
        archive=self.root/"archive.json"
        rows=json.loads(archive.read_text())
        followup=copy.deepcopy(rows[1])
        followup.update(slug="2026-12-23-distinct-followup",publication_id="new-followup-publication",headline="New material follow-up")
        rows.append(followup);archive.write_text(json.dumps(rows))
        target=self.root/"articles"/(followup["slug"]+".html")
        target.write_text(page(followup,body="<p>New material facts and context from the original story.</p>"))
        expected=target.read_text()
        self.commit()
        push(self.root,self.reader,self.fence,self.directory,"news")
        tip=remote_main(self.root)
        self.assertEqual(git_text(self.remote,"show",tip+":"+target.relative_to(self.root).as_posix()),expected.strip())
        rows=json.loads(git_text(self.remote,"show",tip+":archive.json"))
        self.assertEqual(rows[-1],followup)
        self.assertEqual(rows[0]["headline"],"Revised headline")
    def test_unknown_final_renderer_reference_stops_before_fence(self):
        (self.root/"data"/"unknown.json").write_text(json.dumps({"article":self.f.f.slug,"headline":"Test article"}))
        with self.assertRaises(ValueError):begin_deploy(self.root,self.reader,self.fence,self.directory,"news",self.artifact)
        self.assertEqual(self.fence.count,0)

    def test_unknown_material_change_stops_before_acquire_or_push(self):
        p=self.root/"articles"/(self.f.f.slug+".html")
        p.write_text(p.read_text().replace("Opening <strong>bold</strong>.","Independent material update to the approved publication."))
        self.commit()
        with self.assertRaises(ValueError):push(self.root,self.reader,self.fence,self.directory,"news")
        self.assertEqual(remote_main(self.root),self.f.tip);self.assertEqual(self.fence.count,0)
    def test_unmapped_reference_and_unreviewed_source_refuse(self):
        (self.root/"data"/"unknown.json").write_text(json.dumps({"article":self.f.f.slug,"headline":"Test article"}))
        self.commit()
        with self.assertRaises(ValueError):push(self.root,self.reader,self.fence,self.directory,"news")
        self.assertEqual(self.fence.count,0);self.assertEqual(remote_main(self.root),self.f.tip)
    def test_final_render_repairs_stale_rss_and_rechecks_before_deployment(self):
        test_engine_shadow.apply_overlay(self.f.f.dest,self.root)
        (self.root/"feed.xml").write_bytes((self.f.root/"feed.xml").read_bytes())
        r=begin_deploy(self.root,self.reader,self.fence,self.directory,"hotfix",self.artifact)
        self.assertIn("Revised headline",(self.root/"feed.xml").read_text())
        self.assertIsNotNone(self.fence.record)
        self.assertEqual(check_deploy(self.root,self.fence,self.directory,"hotfix",self.artifact),r)
        staged=self.artifact/"site/index.html"
        original=staged.read_bytes()
        staged.write_bytes(original+b"<!-- staged bytes changed -->")
        with self.assertRaises(GuardError):
            check_deploy(self.root,self.fence,self.directory,"hotfix",self.artifact)
        self.assertIsNotNone(self.fence.record)
        staged.write_bytes(original)
        (self.root/"feed.xml").write_bytes((self.f.root/"feed.xml").read_bytes())
        with self.assertRaises(GuardError):check_deploy(self.root,self.fence,self.directory,"hotfix",self.artifact)
        self.assertIsNotNone(self.fence.record)
        (self.root/"feed.xml").write_bytes((self.f.f.dest/"rendered"/"feed.xml").read_bytes())
        finish(self.fence,self.directory,check_deploy(self.root,self.fence,self.directory,"hotfix",self.artifact))
        self.assertEqual(self.fence.finished,1);self.assertEqual(remote_main(self.root),self.f.tip)
    def test_fence_rejects_rebuilt_artifact_with_changed_non_editorial_bytes(self):
        from public_artifact import build as build_artifact
        from engine_shadow import snapshot_fingerprint
        # Add a tracked public CSS asset to the isolated local origin.
        (self.f.root/"style.css").write_text("body { color: black; }")
        source_git(self.f.root,"add","style.css")
        source_git(self.f.root,"commit","-qm","Tracked public CSS fixture")
        source_git(self.f.root,"push",str(self.remote),"HEAD:main")
        source_git(self.root,"fetch","origin","main")
        source_git(self.root,"reset","--hard","origin/main")
        begin_deploy(self.root,self.reader,self.fence,self.directory,"news",self.artifact)
        original=snapshot_fingerprint(self.root)[0]
        # A new CSS version and a matching rebuilt manifest evade the older
        # HTML/JSON/XML-only fingerprint but NOT the complete artifact fence.
        (self.root/"style.css").write_text("body { color: red; }")
        self.assertEqual(snapshot_fingerprint(self.root)[0],original)
        alternate=self.base/"rebuilt-public-bundle"
        build_artifact(self.root,alternate)
        with self.assertRaises(GuardError):
            check_deploy(self.root,self.fence,self.directory,"news",alternate)
        self.assertIsNotNone(self.fence.record)
        self.assertEqual(self.fence.finished,0)

    def test_approval_race_and_ambiguous_git_failure_never_fall_back(self):
        self.fence.head="b"*64
        with self.assertRaises(GuardError):push(self.root,self.reader,self.fence,self.directory,"news")
        self.assertEqual(remote_main(self.root),self.f.tip)
        self.assertTrue((self.directory/"publication.json").exists())
        (self.directory/"publication.json").unlink()
        self.fence.head=self.f.head
        import publication_guard as pg
        original=pg.external_git
        def reject(root,*args):
            if args[0]=="push":raise GuardError("uncertain response")
            return original(root,*args)
        with patch.object(pg,"external_git",reject):
            with self.assertRaises(GuardError):push(self.root,self.reader,self.fence,self.directory,"news")
        self.assertIsNotNone(self.fence.record)
        self.assertEqual(self.fence.finished,0)
        self.assertEqual(remote_main(self.root),self.f.tip)
    def test_live_main_race_and_unavailable_authority_block(self):
        class Unavailable:
            def snapshot(self):raise GuardError("offline")
        with self.assertRaises(GuardError):push(self.root,Unavailable(),self.fence,self.directory,"news")
        self.assertEqual(self.fence.count,0)
        # A change made by another publisher after the local checkout is stale.
        (self.f.root/"events.html").write_text("New calendar")
        source_git(self.f.root,"add","-A");source_git(self.f.root,"commit","-qm","Other publisher")
        source_git(self.f.root,"push",str(self.remote),"HEAD:main")
        with self.assertRaises(GuardError):begin_deploy(self.root,self.reader,self.fence,self.directory,"events",self.artifact)
        self.assertEqual(self.fence.count,0)
    def test_empty_ledger_and_disabled_mode(self):
        self.assertFalse(push(self.root,Reader(EMPTY),Fence(EMPTY["head"]),self.directory,"news"))
        self.assertEqual(remote_main(self.root),self.f.tip)
        script=Path(__file__).parent.parent/"scripts"/"newsroom_publication_guard.sh"
        env=git_env()|{"TCT_NEWSROOM_ENFORCE":"0"}
        r=subprocess.run(["bash",str(script),"push","news"],cwd=self.root,env=env,capture_output=True)
        self.assertEqual((r.returncode,r.stdout),(0,b""))
        r=subprocess.run(["bash",str(script),"push","news"],cwd=self.root,env=env|{"TCT_NEWSROOM_ENFORCE":"typo"},capture_output=True)
        self.assertNotEqual(r.returncode,0)

class TransportTests(unittest.TestCase):
    def test_scope_and_strict_ack(self):
        record={"token":"a"*64,"fence":0,"writer":"news","phase":"push","head":"b"*64,"base":"c"*40,"candidate":"d"*40,"fingerprint":"e"*64}
        response={"status":"held","fence":1,"head":record["head"],"fingerprint":record["fingerprint"]}
        transport=Transport(response)
        c=FenceClient(URL,jwt("anon"),"f"*64,transport)
        self.assertEqual(c.call("acquire",record)["fence"],1)
        self.assertTrue(transport.requests[0].full_url.endswith("/rpc/tct_newsroom_publication_fence"))
        with self.assertRaises(GuardError):c.snapshot()
        with self.assertRaises(GuardError):c.append("x")
        transport.result=dict(response,fingerprint="a"*64)
        with self.assertRaises(GuardError):c.call("acquire",record)
        with self.assertRaises(GuardError):FenceClient(URL,jwt("service_role"),"f"*64)
