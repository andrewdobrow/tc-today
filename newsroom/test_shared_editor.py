"""Browser-facing shared preview tests using isolated source and fake RPC backend."""
import copy
import io
import json
import unittest
from contextlib import closing
from pathlib import Path
from urllib.parse import urlencode
from unittest.mock import patch

import newsroom as ui
import new_article as new
import test_stage_copy
from content_contract import canonical_json,sha
from editorial_authority import GENESIS
from remote_authority import RemoteError
from shared_editor import App,Auth,Catalog,PolicyError,save_values,prepare_review,commit_review,COOKIE,PAYLOAD

class FakeStore:
    generation="a"*40
    def __init__(self):
        self.drafts={};self.new_drafts={};self.chain={"version":1,"head":GENESIS,"sequence":0,"events":[]}
        self.roles={"publisher":"publisher","editor":"editor","reader":"reader"}
        self.writes=0;self.approvals=0
    def login(self,email,password):
        if email.endswith("@example.test"):email=email.removesuffix("@example.test")
        if self.roles.get(email) not in ("publisher","editor","reader") or password!="test-pass":raise PolicyError("denied")
        return email,1800,self.backend(email).access()
    def backend(self,token):return FakeBackend(self,token)

class FakeBackend:
    def __init__(self,store,actor):self.store=store;self.actor=actor;self.generation=store.generation
    def access(self):
        if self.actor not in self.store.roles:raise RemoteError("denied")
        return {"role":self.store.roles[self.actor],"actor":self.actor,"generation":self.store.generation}
    def index(self):
        return [{k:r[k] for k in ("slug","publication_id","source_digest","revision","saved_at")}|{"headline":r["payload"]["headline"]} for r in self.store.drafts.values()]
    def new_index(self):
        return [{"id":r["id"],"revision":r["revision"],"saved_at":r["saved_at"],"headline":r["payload"]["headline"],
                 "category":r["payload"]["category"]} for r in self.store.new_drafts.values()]
    def new_read(self,ident):return copy.deepcopy(self.store.new_drafts.get(ident))
    def new_save(self,ident,revision,payload):
        old=self.new_read(ident)
        if revision!=(old["revision"] if old else 0):raise RemoteError("stale")
        r={"id":ident,"revision":revision+1,"payload":payload,"saved_at":"2026-12-27T19:00:00+00:00"}
        if old and old.get("approved"):
            if old["approved"].get("withdrawn"):raise RemoteError("withdrawn")
            r["approved"]=old["approved"]
        self.store.new_drafts[ident]=r
        return copy.deepcopy(r)
    def new_approve(self,event):
        from content_contract import canonical_json,sha
        saved=self.store.new_drafts[event["draft_id"]]
        if (self.actor!="publisher" or (saved.get("approved") or {}).get("withdrawn") or (saved.get("approved") or {}).get("digest")!=event["prior_approval"] or saved["revision"]!=event["saved_revision"]
            or self.store.chain["head"]!=event["previous"]):raise RemoteError("stale")
        raw=canonical_json(event);ident=sha(raw.encode());seq=self.store.chain["sequence"]+1
        self.store.chain={"version":1,"head":ident,"sequence":seq,"events":self.store.chain["events"]+[{"seq":seq,"event_json":raw,"digest":ident}]}
        saved["approved"]={"revision":saved["revision"],"slug":event["slug"],"digest":ident,"withdrawn":event["kind"]=="withdraw_create"}
        self.store.approvals+=1
        return {"status":"committed","digest":ident,"sequence":seq}
    def read(self,slug):return copy.deepcopy(self.store.drafts.get(slug))
    def save(self,slug,pub,digest,revision,payload,baseline):
        old=self.read(slug);stamp="2026-12-23T19:00:00+00:00"
        if revision!=(old["revision"] if old else 0):raise RemoteError("stale")
        new={"slug":slug,"publication_id":pub,"source_digest":digest,"revision":revision+1,"payload":payload,
             "saved_at":stamp,"history":[{"revision":revision+1,"saved_at":stamp}]+(old["history"] if old else []),"approved_digest":None,"baseline":dict(baseline,transition="save",prior_source_digest=None)}
        self.store.drafts[slug]=new;self.store.writes+=1
        return {"revision":revision+1,"source_digest":digest,"saved_at":stamp}
    def reconcile(self,slug,pub,old_digest,digest,revision,payload,baseline,transition):
        old=self.read(slug)
        if not old or old["source_digest"]!=old_digest or old["publication_id"]!=pub or old["revision"]!=revision:raise RemoteError("stale")
        if transition=="equivalent" and (not old.get("baseline") or old["baseline"]["fingerprint"]!=baseline["fingerprint"] or old["approved_digest"]):raise RemoteError("unsafe")
        result=self.save(slug,pub,digest,revision,payload,baseline)
        self.store.drafts[slug]["baseline"].update(transition=transition,prior_source_digest=old_digest)
        return result
    def snapshot(self):return copy.deepcopy(self.store.chain)
    def reviewed_append(self,raw,ident,head,review):
        r=self.store.drafts[review.slug]
        if r["revision"]!=review.revision or self.store.chain["head"]!=head:raise RemoteError("stale")
        seq=self.store.chain["sequence"]+1
        self.store.chain={"version":1,"head":ident,"sequence":seq,"events":self.store.chain["events"]+[{"seq":seq,"event_json":raw,"digest":ident}]}
        r["approved_digest"]=ident;self.store.approvals+=1
        return {"status":"committed","digest":ident,"sequence":seq,"head":ident}

class SharedEditorTests(unittest.TestCase):
    def setUp(self):
        self.f=test_stage_copy.CopyTests();self.f.setUp()
        self.root=self.f.root;self.slug=self.f.slug;self.base=self.f.f.base
        self.catalog=Catalog(self.root,self.base/"shared-source.sqlite3")
        with closing(ui.connect(self.catalog.path)) as db:
            ui.import_archive(db,self.root);self.article=dict(ui.get_article(db,self.slug))
        self.store=FakeStore();self.app=App(self.store,self.catalog,self.f.f.audit_path,self.base,"https://newsroom.example.test")
        self.origin="https://newsroom.example.test"
        self.pub=self.store.backend("publisher")
        self.before=self.f.f.tree()
    def tearDown(self):self.f.tearDown()
    def request(self,path,method="GET",fields=None,cookie="",origin=None,host="newsroom.example.test"):
        route,_,query=path.partition("?");raw=urlencode(fields or {}).encode()
        e={"PATH_INFO":route,"QUERY_STRING":query,"REQUEST_METHOD":method,"HTTP_HOST":host,
           "HTTP_ORIGIN":origin or self.origin,"HTTP_COOKIE":cookie,"CONTENT_TYPE":"application/x-www-form-urlencoded","CONTENT_LENGTH":str(len(raw)),"wsgi.input":io.BytesIO(raw)}
        result={}
        def start(status,headers):result.update(status=status,headers=dict(headers))
        result["body"]=b"".join(self.app(e,start)).decode()
        return result
    def login(self,role):
        r=self.request("/login","POST",{"email":role,"password":"test-pass"})
        self.assertEqual(r["status"],"303 See Other",r)
        c=r["headers"]["Set-Cookie"];self.assertIn("Secure; HttpOnly; SameSite=Strict",c)
        pair=c.split(";")[0];sid=pair.split("=",1)[1]
        return pair,self.app.sessions.get(sid)
    def values(self,headline="Shared revised headline"):
        return {k:self.article[k] for k in ui.FIELDS}|{"headline":headline,"body_html":"<p>Shared <strong>copy</strong>.</p><script>evil()</script>"}
    def save_form(self,session,rev=0):
        return self.values()|{"token":session.csrf,"slug":self.slug,"revision":str(rev),"digest":self.article["digest"]}
    def test_login_authorization_and_browser_save(self):
        self.assertEqual(self.request("/articles")["headers"]["Location"],"/login")
        self.assertIn("Sign-in failed",self.request("/login","POST",{"email":"member","password":"test-pass"})["body"])
        editor,s=self.login("editor")
        r=self.request(ui.article_link(self.slug),cookie=editor)
        self.assertIn("Shared preview",r["body"]);self.assertIn('contenteditable="true"',r["body"])
        self.assertNotIn('id="image-picker"',r["body"])
        self.assertNotIn("test-pass",r["body"])
        self.assertEqual(self.request("/draft","POST",self.save_form(s),editor,origin="https://other.example")["status"],"403 Forbidden")
        self.assertEqual(self.request("/draft","POST",self.save_form(s)|{"token":"bad"},editor)["status"],"403 Forbidden")
        self.assertEqual(self.request("/draft","POST",self.save_form(s),editor)["status"],"303 See Other")
        self.assertEqual(self.store.writes,1);self.assertNotIn("evil()",self.store.drafts[self.slug]["payload"]["body_html"])
        second,s2=self.login("publisher")
        self.assertIn("Shared revised headline",self.request("/drafts",cookie=second)["body"])
        self.assertIn("Shared revised headline",self.request(ui.article_link(self.slug),cookie=second)["body"])
        self.assertEqual(self.request("/draft","POST",self.save_form(s2),second)["status"],"409 Conflict")
        self.assertEqual(self.store.writes,1)
        export=self.request("/draft-export?slug="+self.slug,cookie=second)
        self.assertEqual(export["headers"]["Content-Disposition"],'attachment; filename="newsroom-draft.json"')
        self.assertEqual(json.loads(export["body"])["payload"],self.store.drafts[self.slug]["payload"])
        reader,sr=self.login("reader")
        self.assertIn('contenteditable="false"',self.request(ui.article_link(self.slug),cookie=reader)["body"])
        self.assertEqual(self.request("/draft","POST",self.save_form(sr,1),reader)["status"],"403 Forbidden")
        self.assertEqual(self.request("/review","POST",{"token":s.csrf,"slug":self.slug,"revision":"1"},editor)["status"],"403 Forbidden")
        self.assertEqual(self.request("/logout","POST",{"token":s2.csrf},second)["status"],"303 See Other")
        self.assertEqual(self.request("/articles",cookie=second)["headers"]["Location"],"/login")
        self.assertEqual(self.f.f.tree(),self.before)
    def test_new_story_private_route_and_revision_cas(self):
        c,s=self.login("editor")
        self.assertEqual(self.request("/new-article",cookie=c)["status"],"404 Not Found")
        self.store.url="https://utnmiraoegzopctpzxdg.supabase.co"
        r=self.request("/new-article",cookie=c)
        self.assertIn('id="rich-editor"',r["body"]);self.assertIn('name="category"',r["body"])
        self.assertIn("Private authoring · staging only",r["body"])
        ident="12345678-1234-4234-8234-123456789abc"
        values=new.empty_payload()|{"headline":"New local story","category":"business","teaser":"Teaser","body_html":"<p>New <strong>reporting</strong>.</p><script>evil()</script>",
                                   "id":ident,"revision":"0","token":s.csrf}
        self.assertEqual(self.request("/new-article","POST",values,c,origin="https://evil.example")["status"],"403 Forbidden")
        self.assertEqual(self.request("/new-article","POST",values|{"token":"wrong"},c)["status"],"403 Forbidden")
        r=self.request("/new-article","POST",values,c)
        self.assertEqual(r["status"],"303 See Other",r["body"][:500]);self.assertEqual(len(self.store.new_drafts),1)
        self.assertNotIn("evil()",self.store.new_drafts[ident]["payload"]["body_html"])
        self.assertIn("New local story",self.request("/new-articles",cookie=c)["body"])
        self.assertEqual(self.request("/new-article","POST",values,c)["status"],"409 Conflict")
        reader,sr=self.login("reader")
        self.assertEqual(self.request("/new-article","POST",values|{"token":sr.csrf},reader)["status"],"403 Forbidden")
        self.assertIn('contenteditable="false"',self.request(new.link(ident),cookie=reader)["body"])
        preview="/new-article-preview?id="+ident+"&revision=1"
        self.assertIn("Choose a featured image.",self.request(preview,cookie=reader)["body"])
        self.assertEqual(self.request("/new-article","POST",values|{"revision":"1","headline":"Revised local story"},c)["status"],"303 See Other")
        self.assertEqual(self.request(preview,cookie=reader)["status"],"409 Conflict")
        self.assertEqual(self.store.approvals,0);self.assertFalse(self.store.drafts)
        self.assertEqual(self.f.f.tree(),self.before)

    def test_exact_server_review_and_single_use_confirmation(self):
        c,s=self.login("publisher")
        self.assertEqual(self.request("/draft","POST",self.save_form(s),c)["status"],"303 See Other")
        r=self.request("/review","POST",{"token":s.csrf,"slug":self.slug,"revision":"1"},c)
        self.assertEqual(r["status"],"200 OK",r["body"][:400])
        self.assertIn("Approve exact saved revision",r["body"]);self.assertIsNotNone(s.review)
        nonce=s.review.nonce
        self.assertEqual(self.request("/approve","POST",{"token":s.csrf,"review":"wrong"},c)["status"],"409 Conflict")
        r=self.request("/approve","POST",{"token":s.csrf,"review":nonce},c)
        self.assertEqual(r["status"],"200 OK",r["body"][:400])
        self.assertEqual(self.store.approvals,1);self.assertIn("No live article",r["body"])
        self.assertEqual(self.request("/approve","POST",{"token":s.csrf,"review":nonce},c)["status"],"409 Conflict")
        self.assertIn("editorial approval",self.request(ui.article_link(self.slug),cookie=c)["body"])
        self.assertEqual(self.f.f.tree(),self.before)

    def test_first_publication_requires_explicit_publisher_review(self):
        from unittest.mock import patch
        from test_first_publication import saved as fixture
        from datetime import datetime
        from zoneinfo import ZoneInfo
        self.store.url="https://utnmiraoegzopctpzxdg.supabase.co";self.app.staging_publisher=object()
        now=datetime.now(ZoneInfo("America/New_York"))
        record=fixture("https://treasurecoast.today/images/fixture.webp",publish_on=now.date().isoformat())
        ident=record["id"];self.store.new_drafts[ident]=record
        slug=new.proposed_slug(record["payload"])
        from content_contract import sha
        photo=json.loads(record["payload"]["carousel_json"])[0]
        result={"slug":slug,"publication_id":"publication:"+sha(slug.encode())[:24],
                "checks":["Test renderer"],"archive_count_before":1,"archive_count_after":2,"photo_count":1,"not_ready":["Approval"],
                "material":{"photos":[photo],"proofs":[{"url":photo["url"],"digest":"a"*64,"size":123}],"receipts":[]}}
        pc,ps=self.login("publisher");ec,es=self.login("editor")
        check={"token":ps.csrf,"id":ident,"revision":"1"}
        with patch("first_publication.prepare",return_value=result) as check_engine,patch("creation_projection.prepare",return_value=[{"path":"articles/"+slug+".html"}]):
            editor=self.request("/new-article-engine-check","POST",dict(check,token=es.csrf),ec)
            self.assertNotIn("Approve new article for staging",editor["body"])
            denied=self.request("/new-article-approve","POST",{"token":es.csrf,"review":"not","private_consent":"1"},ec)
            self.assertEqual(denied["status"],"403 Forbidden")
            review=self.request("/new-article-engine-check","POST",check,pc)
            self.assertIn("Approve new article for staging",review["body"])
            self.assertEqual(self.store.approvals,0)
            nonce=ps.new_review["nonce"]
            self.request("/new-article-approve","POST",{"token":ps.csrf,"review":nonce},pc)
            self.assertEqual(self.store.approvals,0)
            outcome=self.request("/new-article-approve","POST",{"token":ps.csrf,"review":nonce,"private_consent":"1"},pc)
            self.assertIn("New article approved for staging",outcome["body"])
            self.assertEqual(self.store.approvals,1)
            self.assertIsNone(ps.new_review)
            page=self.request(new.link(ident),cookie=pc)
            self.assertIn("Approved for staging",page["body"])
            self.assertIn('form="article-form">Save draft',page["body"])
            self.request("/new-article-approve","POST",{"token":ps.csrf,"review":nonce,"private_consent":"1"},pc)
            self.assertEqual(self.store.approvals,1)
            self.assertGreaterEqual(check_engine.call_count,3)
            # Saving into a reserved draft does not change the deployment head.
            prior=self.store.chain["head"]
            revised=dict(record["payload"],headline="Corrected published headline")
            outcome=self.request("/new-article","POST",dict(revised,token=ps.csrf,id=ident,revision="1"),pc)
            self.assertEqual(outcome["status"],"303 See Other")
            self.assertEqual(self.store.chain["head"],prior)
            self.assertIn("Unapproved edits",self.request(new.link(ident),cookie=pc)["body"])
            review=self.request("/new-article-engine-check","POST",dict(check,revision="2"),pc)
            self.assertIn("Approve article revision for staging",review["body"])
            nonce=ps.new_review["nonce"]
            self.request("/new-article-approve","POST",{"token":ps.csrf,"review":nonce,"private_consent":"1"},pc)
            self.assertEqual(self.store.approvals,2)
            self.assertEqual(self.store.new_drafts[ident]["approved"]["slug"],slug)
            denied=self.request("/new-article-withdraw-review","POST",dict(check,token=es.csrf,revision="2"),ec)
            self.assertEqual(denied["status"],"403 Forbidden")
            page=self.request("/new-article-withdraw-review","POST",dict(check,revision="2"),pc)
            self.assertIn("Approve withdrawal",page["body"])
            nonce=ps.new_review["nonce"]
            self.request("/new-article-withdraw","POST",{"token":ps.csrf,"review":nonce,"private_consent":"1"},pc)
            self.assertEqual(self.store.approvals,3)
            page=self.request(new.link(ident),cookie=pc)
            self.assertIn("Withdrawn",page["body"])
            self.assertNotIn('form="article-form">Save draft',page["body"])

    def test_review_blocks_new_draft_and_changed_source(self):
        save_values(self.catalog,self.pub,self.slug,0,self.article["digest"],self.values())
        review,_,_=prepare_review(self.catalog,self.pub,self.f.f.audit_path,self.slug,1,self.base)
        save_values(self.catalog,self.pub,self.slug,1,self.article["digest"],self.values("Another revision"))
        with self.assertRaises(PolicyError):commit_review(self.catalog,self.pub,self.f.f.audit_path,review,self.base)
        review,_,_=prepare_review(self.catalog,self.pub,self.f.f.audit_path,self.slug,2,self.base)
        target=self.root/"articles"/(self.slug+".html");target.write_text(target.read_text()+"<!-- source changed -->")
        with self.assertRaises(PolicyError):commit_review(self.catalog,self.pub,self.f.f.audit_path,review,self.base)
        self.assertEqual(self.store.approvals,0)
    def test_lost_source_and_revoked_session(self):
        c,s=self.login("editor")
        self.assertEqual(self.request("/draft","POST",self.save_form(s),c)["status"],"303 See Other")
        with closing(ui.connect(self.catalog.path)) as db:
            with db:db.execute("UPDATE catalog SET present=0 WHERE slug=?",(self.slug,))
        self.assertIn("reconciliation",self.request("/drafts",cookie=c)["body"])
        self.assertEqual(self.request("/draft","POST",self.save_form(s,1),c)["status"],"409 Conflict")
        self.store.roles.pop("editor")
        self.assertEqual(self.request("/articles",cookie=c)["headers"]["Location"],"/login")

if __name__=="__main__":unittest.main()
