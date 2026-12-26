"""Shared editor generation changes, explicit conflict review and actual local Git refresh."""
import copy
import json
from contextlib import closing
from pathlib import Path
import unittest
from unittest.mock import patch

import newsroom as ui
import draft_reconciliation as dr
import content_contract as cc
from shared_editor import Catalog,PolicyError,save_values
import test_shared_editor as tse
from test_publish_transaction import seed_source,source_git
from source_refresh import Refresher,SourceClient
from test_remote_authority import Transport,URL,jwt

class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.f=tse.SharedEditorTests();self.f.setUp()
        self.root=self.f.root;self.slug=self.f.slug
        self.editor,self.session=self.f.login("editor")
    def tearDown(self):self.f.tearDown()
    def get(self,path=None):return self.f.request(path or ui.article_link(self.slug),cookie=self.editor)
    def post(self,path,fields):return self.f.request(path,"POST",dict(fields,token=self.session.csrf),self.editor)
    def save(self,revision=0):
        return self.post("/draft",self.f.save_form(self.session,revision))
    def refresh(self,change):
        change()
        with closing(ui.connect(self.f.catalog.path)) as db:
            ui.import_archive(db,self.root);self.article=dict(ui.get_article(db,self.slug))
        self.f.store.generation="b"*40
    def cosmetic(self):
        p=self.root/"articles"/(self.slug+".html")
        p.write_text(p.read_text()+"<!-- another article changed surrounding recommendations -->")
    def reporting(self):
        p=self.root/"articles"/(self.slug+".html")
        p.write_text(p.read_text().replace("Opening <strong>bold</strong>.","New material facts from the newsroom engine."))
    def test_open_unsaved_editor_survives_equivalent_source_and_generation(self):
        self.get()
        self.refresh(self.cosmetic)
        self.assertNotEqual(self.article["digest"],self.f.article["digest"])
        self.assertEqual(dr.baseline(self.article),dr.baseline(self.f.article))
        self.assertEqual(self.save()["status"],"303 See Other")
        r=self.f.store.drafts[self.slug]
        self.assertEqual(r["source_digest"],self.article["digest"])
        self.assertEqual(r["payload"]["headline"],"Shared revised headline")
        self.assertEqual(r["revision"],1)
    def test_saved_rebase_preserves_history_and_exact_approval_requires_new_review(self):
        self.assertEqual(self.save()["status"],"303 See Other")
        old=copy.deepcopy(self.f.store.drafts[self.slug])
        self.get()
        self.refresh(self.cosmetic)
        page=self.get()
        self.assertIn("next save transfers it",page["body"])
        self.assertIn('contenteditable="true"',page["body"])
        self.assertEqual(self.save(1)["status"],"303 See Other")
        r=self.f.store.drafts[self.slug]
        self.assertEqual(r["baseline"]["transition"],"equivalent")
        self.assertEqual(r["baseline"]["prior_source_digest"],old["source_digest"])
        self.assertEqual(r["revision"],2)
        self.assertEqual(r["payload"],old["payload"])
        self.assertEqual(len(r["history"]),2)
        # An approved revision may not be quietly converted into an unapproved revision.
        r["approved_digest"]="c"*64
        self.refresh(self.cosmetic)
        self.assertIn("Review source changes",self.get()["body"])
    def test_changed_reporting_requires_explicit_field_selection(self):
        self.assertEqual(self.save()["status"],"303 See Other")
        old=copy.deepcopy(self.f.store.drafts[self.slug]);self.get()
        self.refresh(self.reporting)
        self.assertEqual(self.save(1)["status"],"409 Conflict")
        self.assertEqual(self.f.store.drafts[self.slug],old)
        page=self.get("/reconcile?slug="+self.slug)
        self.assertIn("New material facts",page["body"]);self.assertIn("Shared copy",page["body"])
        req={"slug":self.slug,"revision":"1","old_digest":old["source_digest"],"new_digest":self.article["digest"],"headline":"draft","teaser":"source","body":"source","media":"source","confirm":"1"}
        self.assertEqual(self.post("/reconcile",dict(req,confirm="0"))["status"],"409 Conflict")
        self.assertEqual(self.post("/reconcile",req)["status"],"303 See Other")
        r=self.f.store.drafts[self.slug]
        self.assertEqual(r["baseline"]["transition"],"reviewed")
        self.assertEqual(r["payload"]["headline"],old["payload"]["headline"])
        self.assertIn("New material facts",r["payload"]["body"])
        self.assertEqual(r["revision"],2)
        self.assertEqual(self.post("/reconcile",req)["status"],"409 Conflict")
    def test_unrelated_article_update_does_not_require_rebase(self):
        self.get()
        def unrelated():
            p=self.root/"articles"/(self.f.f.f.other["slug"]+".html")
            p.write_text(p.read_text()+"<!-- follow-up context -->")
        self.refresh(unrelated)
        self.assertEqual(self.article["digest"],self.f.article["digest"])
        self.assertEqual(self.save()["status"],"303 See Other")
        self.assertEqual(self.f.store.drafts[self.slug]["baseline"]["transition"],"save")
    def test_legacy_missing_baseline_and_canonical_retarget_block(self):
        self.save()
        self.f.store.drafts[self.slug].pop("baseline")
        self.refresh(self.cosmetic)
        self.assertIn("Review source changes",self.get()["body"])
        self.assertEqual(self.save(1)["status"],"409 Conflict")
        def retarget():
            p=self.root/"archive.json";rows=json.loads(p.read_text())
            for row in rows:
                if row["slug"]==self.slug:row["publication_id"]=row["canonical_publication_id"]="different"
            p.write_text(json.dumps(rows))
        self.refresh(retarget)
        self.assertNotIn("Review source changes",self.get()["body"])
        self.assertEqual(self.get("/reconcile?slug="+self.slug)["status"],"409 Conflict")
        self.assertEqual(self.f.store.drafts[self.slug]["revision"],1)
    def test_reader_and_competing_revision_cannot_reconcile(self):
        self.save();old=copy.deepcopy(self.f.store.drafts[self.slug]);self.refresh(self.reporting)
        req={"slug":self.slug,"revision":"1","old_digest":old["source_digest"],"new_digest":self.article["digest"],"headline":"source","teaser":"source","body":"source","media":"source","confirm":"1"}
        reader,s=self.f.login("reader")
        self.assertEqual(self.f.request("/reconcile","POST",dict(req,token=s.csrf),reader)["status"],"403 Forbidden")
        self.assertEqual(self.post("/reconcile",req)["status"],"303 See Other")
        self.assertEqual(self.post("/reconcile",req)["status"],"409 Conflict")

class SourceRefreshTests(unittest.TestCase):
    def test_local_git_refresh_builds_catalog_and_audit_before_atomic_switch(self):
        f=tse.SharedEditorTests();f.setUp()
        try:
            root=f.root;tip=seed_source(root);remote=f.base/"source-origin.git"
            source_git(f.base,"clone","-q","--bare","--local",str(root),str(remote))
            clone=f.base/"source-clone";source_git(f.base,"clone","-q","--local",str(remote),str(clone))
            f.store.generation=tip
            f.catalog=Catalog(clone,f.base/"initial-catalog.sqlite3")
            with closing(ui.connect(f.catalog.path)) as db:ui.import_archive(db,clone)
            f.app.catalog=f.catalog
            c,s=f.login("editor")
            f.request(ui.article_link(f.slug),cookie=c)
            class Client:
                calls=[]
                def switch(self,prior,generation):
                    self.calls.append((prior,generation))
                    assert f.app.catalog.root==clone
                    return {"status":"advanced","generation":generation}
            client=Client();directory=f.base/"generations"
            refresher=Refresher(f.app,clone,directory,client,str(remote))
            p=root/"articles"/(f.slug+".html");p.write_text(p.read_text()+"<!-- new surround -->")
            source_git(root,"add","-A");source_git(root,"commit","-qm","Engine publishes new presentation")
            new=source_git(root,"rev-parse","HEAD");source_git(root,"push",str(remote),"HEAD:main")
            self.assertTrue(refresher.refresh())
            self.assertEqual(client.calls,[(tip,new)])
            self.assertEqual(f.store.generation,new)
            self.assertTrue(f.app.audit_path.is_file())
            self.assertEqual(f.request(ui.article_link(f.slug),cookie=c)["status"],"200 OK")
            self.assertFalse(refresher.refresh())
            self.assertFalse((directory/"pending.json").exists())
            self.assertTrue(f.app.source_current())
            # A non-fast-forward history must never swap or reset the catalog.
            source_git(root,"reset","--hard",tip);source_git(root,"push","--force",str(remote),"HEAD:main")
            with self.assertRaises(PolicyError):refresher.refresh()
            self.assertEqual(f.store.generation,new)
        finally:f.tearDown()
    def test_scoped_switch_response(self):
        prior="a"*40;new="b"*40;t=Transport({"status":"advanced","generation":new})
        c=SourceClient(URL,jwt("anon"),"e"*64,t)
        self.assertEqual(c.switch(prior,new)["generation"],new)
        self.assertTrue(t.requests[0].full_url.endswith("/rpc/tct_newsroom_source_switch"))
        with self.assertRaises(PolicyError):c.call("acquire",{})
        t.result={"status":"advanced","generation":prior}
        with self.assertRaises(PolicyError):c.switch(prior,new)
