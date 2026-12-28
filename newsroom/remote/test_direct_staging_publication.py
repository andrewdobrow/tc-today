"""Staging publication controller and authenticated browser-action regressions."""
from contextlib import contextmanager
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlencode

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parent))
import cms_cloudflare_publish as bridge
import staging_publication as pub
from staging_controls import refresh_sql, STAGING_REF, STAGING_URL
from shared_editor import App, PolicyError

HEAD="1"*64
OTHER="2"*64
GEN="3"*40
ACTOR="593c488e-099f-4bd9-99c0-7e1ade2dccfa"
VERSION="4c1ec547-c23e-46a5-b742-a68d45b5c69e"
NEXT="a1111111-0000-4000-8000-111111111111"
CONFIG={"project_ref":STAGING_REF,"url":STAGING_URL,"public_key":"sb_publishable_testtesttest","operator_id":ACTOR}
RECEIPT={"generation":GEN}
ACTIVE={"publication":{"slug":"test-article","locks":{"headline":{"desired":"New title"}},"receipts":[]}}

class FakeBackend:
    _url=STAGING_URL
    generation=GEN
    def __init__(self,actor=ACTOR,role="publisher"):
        self.actor=actor;self.role=role
    def access(self):return {"role":self.role,"actor":self.actor,"generation":GEN}
    def snapshot(self):return {"test":"snapshot"}

class FakeAuth:
    generation=GEN
    url=STAGING_URL
    def login(self,email,password):
        if password!="test-password" or email not in ("publisher","editor"):
            raise PolicyError("denied")
        b=self.backend(email)
        return email,1800,b.access()
    def backend(self,token):
        return FakeBackend(ACTOR if token=="publisher" else "editor",token)

class FakeController:
    def __init__(self):
        self.calls=[]
        self.view={"status":"ready","head":HEAD,"version":VERSION,"count":1,"url":"https://"+pub.cloud.HOST,
                   "articles":[{"slug":"test-article","headline":"New title","fields":["headline"]}]}
    def review(self,backend):return self.view
    def start(self,backend,review):
        self.calls.append((backend.actor,review["head"],review["version"]))
        self.view={"status":"running","phase":"validating"}

class BrowserPublicationTests(unittest.TestCase):
    origin="https://newsroom.example.test"
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        root=Path(self.tmp.name)
        self.app=App(FakeAuth(),None,root/"audit.sqlite3",root,self.origin)
        self.controller=FakeController();self.app.staging_publisher=self.controller
    def tearDown(self):self.tmp.cleanup()
    def request(self,path,method="GET",fields=None,cookie="",origin=None):
        payload=urlencode(fields or {}).encode()
        env={"PATH_INFO":path,"QUERY_STRING":"","REQUEST_METHOD":method,"HTTP_HOST":"newsroom.example.test",
             "HTTP_ORIGIN":origin or self.origin,"HTTP_COOKIE":cookie,"CONTENT_TYPE":"application/x-www-form-urlencoded",
             "CONTENT_LENGTH":str(len(payload)),"wsgi.input":io.BytesIO(payload)}
        out={}
        def start(status,headers):out.update(status=status,headers=dict(headers))
        out["body"]=b"".join(self.app(env,start)).decode()
        return out
    def login(self,role):
        r=self.request("/login","POST",{"email":role,"password":"test-password"})
        self.assertEqual(r["status"],"303 See Other")
        cookie=r["headers"]["Set-Cookie"].split(";")[0]
        return cookie,self.app.sessions.get(cookie.split("=",1)[1])
    def test_confirm_requires_publisher_csrf_origin_and_single_use_review(self):
        self.assertEqual(self.request("/staging-publication")["headers"]["Location"],"/login")
        editor,s=self.login("editor")
        self.assertEqual(self.request("/staging-publication",cookie=editor)["status"],"403 Forbidden")
        self.assertEqual(self.request("/staging-publication","POST",{"token":s.csrf,"publication":"fake"},editor)["status"],"403 Forbidden")
        cookie,s=self.login("publisher")
        r=self.request("/staging-publication",cookie=cookie)
        self.assertIn("Publish approved changes to staging",r["body"])
        self.assertIn("New title",r["body"])
        self.assertFalse(self.controller.calls)
        form={"token":s.csrf,"publication":s.publication_review["nonce"]}
        self.assertEqual(self.request("/staging-publication","POST",form,cookie,origin="https://evil.example")["status"],"403 Forbidden")
        self.assertEqual(self.request("/staging-publication","POST",{**form,"token":"wrong"},cookie)["status"],"403 Forbidden")
        self.assertEqual(self.request("/staging-publication","POST",{**form,"publication":"wrong"},cookie)["status"],"409 Conflict")
        self.assertEqual(self.request("/staging-publication","POST",form,cookie)["status"],"303 See Other")
        self.assertEqual(self.controller.calls,[(ACTOR,HEAD,VERSION)])
        self.assertEqual(self.request("/staging-publication","POST",form,cookie)["status"],"409 Conflict")
        self.assertIn("Validating the public artifact",self.request("/staging-publication",cookie=cookie)["body"])
        self.assertEqual(len(self.controller.calls),1)
    def test_feature_disabled_and_expired_confirmation(self):
        cookie,s=self.login("publisher")
        self.app.staging_publisher=None
        self.assertEqual(self.request("/staging-publication",cookie=cookie)["status"],"404 Not Found")
        self.app.staging_publisher=self.controller
        self.request("/staging-publication",cookie=cookie)
        s.publication_review["expires"]=0
        f={"token":s.csrf,"publication":s.publication_review["nonce"]}
        self.assertEqual(self.request("/staging-publication","POST",f,cookie)["status"],"409 Conflict")
        self.assertFalse(self.controller.calls)

def fixture_journal(folder,head=HEAD,version=VERSION):
    run=folder/("run-"+"a"*32);run.mkdir(mode=0o700)
    release={"status":"verified","production_enabled":False,"worker":pub.cloud.WORKER,"url":"https://"+pub.cloud.HOST,
             "active_version":version,"rollback_version":NEXT,"ledger_head":head,"projection_fingerprint":"4"*64,
             "candidate_commit":"5"*40,"source_generation":GEN,"changed_files":12,"approved_articles":1}
    done={"fence":1,"phase":"deploy","writer":"hotfix","head":head,"base":"5"*40,"candidate":"5"*40,"fingerprint":"4"*64}
    for path,obj in ((run/"release.json",release),(run/"finished.json",done)):
        pub.stage.write_private(path,json.dumps(obj).encode())
    return run

class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.folder=Path(self.tmp.name)
        pub.stage.write_private(self.folder/"publication.key",b"a"*64)
        self.backend=FakeBackend()
        with patch.object(pub,"staging_context",return_value=(self.folder,RECEIPT,"unused",CONFIG)), \
             patch.object(pub,"publisher_dir",return_value=self.folder), \
             patch.object(pub.cloud,"token_env"),patch.object(pub.cloud,"active_version",return_value=VERSION), \
             patch.object(pub.cloud,"access_check"):
            self.controller=pub.StagingPublisher(self.folder,"test-token")
    def tearDown(self):self.tmp.cleanup()
    @contextmanager
    def mirror(self,*args,**kwargs):yield self.folder/"ledger",HEAD
    def test_review_current_version_and_unresolved_journal(self):
        run=fixture_journal(self.folder)
        with patch.object(pub.cloud,"active_version",return_value=VERSION),patch.object(pub,"mirror",self.mirror), \
             patch.object(pub,"connect",return_value=Mock()),patch.object(pub,"state",return_value=(HEAD,ACTIVE,[])):
            self.assertEqual(self.controller.review(self.backend)["status"],"current")
        with patch.object(pub.cloud,"active_version",return_value=NEXT):
            self.assertEqual(self.controller.review(self.backend)["status"],"blocked")
        pub.stage.write_private(run/"publication.json",b"{}")
        self.assertEqual(self.controller.review(self.backend)["status"],"blocked")
        with self.assertRaises(ValueError):
            self.controller.start(self.backend,{"status":"ready","head":HEAD,"version":VERSION})
    def test_creation_layout_rebuild_requires_refreshed_generation_and_explicit_review(self):
        from article_presentation import CONTRACT
        run=fixture_journal(self.folder)
        release=json.loads((run/"release.json").read_text())
        release.update(source_generation="8"*40,readback={"approved_new_articles":1})
        (run/"release.json").write_text(json.dumps(release))
        self.assertTrue(pub.presentation_refresh_needed(release,GEN))
        self.assertFalse(pub.presentation_refresh_needed(release,"8"*40))
        self.assertFalse(pub.presentation_refresh_needed(dict(release,creation_presentation_contract=CONTRACT),GEN))
        creation={"kind":"create","id":HEAD,"slug":"new-article","publication_id":"new","draft_id":"new-id","draft":{"headline":"New article"}}
        with patch.object(pub.cloud,"active_version",return_value=VERSION),patch.object(pub,"mirror",self.mirror), \
             patch.object(pub,"connect",return_value=Mock()),patch.object(pub,"state",return_value=(HEAD,{"new":creation},[creation])), \
             patch.object(pub,"staging_approvals"),patch.object(pub,"deploy_with_backend",return_value={"status":"verified","ledger_head":HEAD,"active_version":NEXT}) as deploy:
            view=self.controller.review(self.backend)
            self.assertEqual(view["status"],"ready")
            self.assertTrue(view["presentation_refresh"])
            self.assertEqual(view["count"],0)
            self.assertEqual(view["retained_count"],1)
            with self.assertRaises(ValueError):
                self.controller.start(self.backend,dict(view,presentation_refresh=False))
            self.controller.start(self.backend,view)
            self.controller._thread.join(5)
            deploy.assert_called_once()
            self.assertEqual(self.controller._job["status"],"complete")

    def test_queue_only_includes_revisions_after_verified_deployment(self):
        def entry(pub_id,ident,kind="approve"):
            return {"slug":pub_id,"publication_id":pub_id,"id":ident,
                    "kind":kind,"locks":{"headline":{"desired":pub_id}}}
        old=entry("first","a"*64); second=entry("second","b"*64)
        revised=entry("second","c"*64); fresh=entry("third","d"*64)
        release={"status":"verified","active_version":VERSION,"ledger_head":second["id"],"approved_articles":2}
        history=[(1,self.folder,release,{})]
        active={"first":old,"second":revised,"third":fresh}
        events=[old,second,revised,fresh]
        pending,retained=pub.review_queue(active,events,history,VERSION)
        self.assertEqual([(x["slug"],x["status"]) for x in pending],[("second","revised"),("third","new")])
        self.assertEqual([x["slug"] for x in retained],["first"])
        rollback={**release,"status":"rolled_back","ledger_head":fresh["id"]}
        self.assertEqual(pub.review_queue(active,events,history+[(2,self.folder,rollback,{})],VERSION),(pending,retained))
        lost=entry("first","e"*64,"release")
        pending,_=pub.review_queue({"second":revised,"third":fresh},events+[lost],history,VERSION)
        self.assertEqual(pending[0]["status"],"released")
        with self.assertRaises(ValueError):pub.review_queue(active,events,history,NEXT)
        with self.assertRaises(ValueError):pub.review_queue(active,events[2:],history,VERSION)

    def test_audit_scope_requires_completed_head_and_matches_receipt_count(self):
        run=fixture_journal(self.folder)
        paths=["articles/test-article.html"]+["articles/related-"+str(n)+".html" for n in range(11)]
        manifest={"files":[{"path":p} for p in paths]}
        view={"status":"current","head":HEAD,"version":VERSION}
        original=(run/"release.json").read_bytes()
        with patch.object(pub.cloud,"active_version",return_value=VERSION), \
             patch.object(pub,"staging_context",return_value=(self.folder,RECEIPT,"unused",CONFIG)), \
             patch.object(pub,"mirror",self.mirror),patch.object(pub,"connect",return_value=Mock()), \
             patch.object(pub,"state",return_value=(HEAD,ACTIVE,[])),patch.object(pub,"replay"), \
             patch.object(pub,"validate_overlay",return_value=manifest), \
             patch.object(pub,"deploy_with_backend") as deploy:
            result=self.controller.audit_scope(self.backend,view)
            self.assertEqual(result["approved_article_pages"],1)
            self.assertEqual(result["linked_article_pages"],11)
            self.assertEqual(sum(result.values()),12)
            deploy.assert_not_called()
            manifest["files"].pop()
            with self.assertRaisesRegex(ValueError,"differs"):
                self.controller.audit_scope(self.backend,view)
        self.assertEqual((run/"release.json").read_bytes(),original)

    def test_background_job_receives_reviewed_cas_head_and_rejects_overlap(self):
        entered=threading.Event();release=threading.Event();calls=[]
        def work(workspace,version,backend,token,**kw):
            calls.append((version,kw["expected_head"]))
            kw["progress"]("validating");entered.set()
            if not release.wait(5):raise RuntimeError("test timed out")
            return {"status":"verified","ledger_head":HEAD,"active_version":NEXT}
        review={"status":"ready","head":HEAD,"version":VERSION}
        with patch.object(pub,"deploy_with_backend",side_effect=work):
            self.controller.start(self.backend,review)
            self.assertTrue(entered.wait(3))
            try:
                self.assertEqual(self.controller.review(self.backend),{"status":"running","phase":"validating"})
                with self.assertRaises(ValueError):self.controller.start(self.backend,review)
            finally:
                release.set();self.controller._thread.join(5)
        self.assertEqual(calls,[(VERSION,HEAD)])
        self.assertEqual(self.controller._job,{"status":"complete","version":NEXT})
    def test_bridge_rejects_changed_approval_head_before_preparation(self):
        with patch.object(bridge,"staging_context",return_value=(self.folder,RECEIPT,"unused",CONFIG)), \
             patch.object(bridge,"publisher_dir",return_value=self.folder),patch.object(bridge.cloud,"token_env",return_value={}), \
             patch.object(bridge.cloud,"require_version"),patch.object(bridge.cloud,"access_check"), \
             patch.object(bridge,"mirror",self.mirror),patch.object(bridge,"connect",return_value=Mock()), \
             patch.object(bridge,"state",return_value=(HEAD,ACTIVE,[])),patch.object(bridge,"prepare") as prepare:
            with self.assertRaisesRegex(ValueError,"Approvals changed"):
                bridge.deploy_with_backend(self.folder,VERSION,self.backend,"test-token",expected_head=OTHER)
            prepare.assert_not_called()
        self.assertFalse(list(self.folder.glob("run-*")))
    def test_retained_refresh_sql_guards_exact_completed_fence_and_head(self):
        old={"mode":"private-hosted-staging","production_enabled":False,"generation":GEN,
             "key_sha256":"8"*64,"artifact_fingerprint":"9"*64}
        new={**old,"generation":"a"*40,"key_sha256":"b"*64}
        proof={"publication_key_sha256":"c"*64,"approval_head":HEAD,"candidate_commit":"5"*40,
               "projection_fingerprint":"4"*64,"fence":1}
        sql=refresh_sql(CONFIG,old,new,proof)
        self.assertIn("finished_at is null or fence>1",sql)
        self.assertIn("approval_head='"+HEAD+"'",sql)
        self.assertIn("key_sha256='"+proof["publication_key_sha256"]+"'",sql)
        self.assertIn("and generation='"+GEN+"'",sql)
        self.assertIn("lock table",sql)
        self.assertNotIn("delete from",sql.lower())


    def test_retained_refresh_can_preserve_exact_pending_approval_head(self):
        old={"mode":"private-hosted-staging","production_enabled":False,"generation":GEN,
             "key_sha256":"8"*64,"artifact_fingerprint":"9"*64}
        new={**old,"generation":"a"*40,"key_sha256":"b"*64,"expected_approval_head":OTHER}
        proof={"publication_key_sha256":"c"*64,"approval_head":HEAD,"candidate_commit":"5"*40,
               "projection_fingerprint":"4"*64,"fence":1}
        sql=refresh_sql(CONFIG,old,new,proof,expected_approval_head=OTHER)
        self.assertIn("approval_head='"+HEAD+"'",sql)
        self.assertIn("head where digest='"+OTHER+"'",sql)
        self.assertIn("released.digest='"+HEAD+"' and pending.digest='"+OTHER+"'",sql)
        self.assertIn("pending.sequence>released.sequence",sql)
        self.assertIn("finished_at is null or fence>1",sql)
        self.assertNotIn("delete from",sql.lower())
        with self.assertRaises(ValueError):
            refresh_sql(CONFIG,old,new,proof,expected_approval_head="bad")
        with self.assertRaises(ValueError):
            refresh_sql(CONFIG,old,new,expected_approval_head=OTHER)

if __name__=="__main__":
    unittest.main()
