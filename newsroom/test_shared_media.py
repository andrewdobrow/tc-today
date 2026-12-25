"""Shared private upload and exact-image approval rehearsals, no live media."""
import copy
import io
import json
import unittest
from contextlib import closing
from pathlib import Path
from urllib.parse import urlencode
from unittest.mock import patch

import newsroom as ui
import shared_media as sm
from content_contract import sha
from shared_editor import App,Catalog,PolicyError,save_values,prepare_review,commit_review
from editorial_authority import GENESIS,replay,connect as ledger_connect
from remote_authority import mirror
from bunny_delivery import Bunny,Config,PUBLIC_BASE
from test_bunny_delivery import FakeTransport,fake_bunny
from test_shared_editor import FakeStore,FakeBackend
from test_media_publish import image_bytes
import test_stage_publish

class PrivateStorage:
    def __init__(self):self.objects={};self.puts=0;self.fail=False
    def verify_identity(self):pass
    def get(self,key,digest,size,mime):
        if key not in self.objects:raise sm.MediaError("Missing image.")
        return sm.verify_bytes(self.objects[key],digest,size)
    def ensure(self,key,data,digest,size,mime):
        if key in self.objects:self.get(key,digest,size,mime);return
        self.objects[key]=data;self.puts+=1
        if self.fail:self.fail=False;raise sm.MediaError("Interrupted upload.")

class MediaStore(FakeStore):
    def __init__(self):
        super().__init__();self.assets={};self.storage=PrivateStorage();self.delivery_binding=None
    def backend(self,token):return MediaBackend(self,token)

class MediaBackend(FakeBackend):
    def media_access(self):return {"enabled":True,"max_bytes":512*1024*1024}
    def media_reserve(self,digest,filename,mime,w,h,size,pd,ps):
        if self.actor=="reader":raise sm.MediaError("read only")
        if digest not in self.store.assets:
            ok,pk=sm.keys(digest,mime,pd)
            self.store.assets[digest]={"digest":digest,"filename":filename,"mime":mime,"width":w,"height":h,"size":size,
              "preview_digest":pd,"preview_size":ps,"original_key":ok,"preview_key":pk,"ready":False,"created_at":"2026-12-23T19:00:00Z"}
        return copy.deepcopy(self.store.assets[digest])
    def media_finalize(self,digest,pd):
        a=self.store.assets[digest]
        if a["preview_digest"]!=pd:raise sm.MediaError("wrong preview")
        self.store.storage.get(a["original_key"],digest,a["size"],a["mime"])
        self.store.storage.get(a["preview_key"],pd,a["preview_size"],"image/webp")
        a["ready"]=True;return copy.deepcopy(a)
    def media_read(self,digest):
        a=self.store.assets.get(digest)
        return copy.deepcopy(a) if a and a["ready"] else None
    def media_list(self,query):
        return [copy.deepcopy(a) for a in self.store.assets.values() if a["ready"] and query.lower() in a["filename"].lower()]
    def reviewed_append(self,raw,ident,head,review,*,delivery_digest=None,delivery_mode="none"):
        event=json.loads(raw)
        if delivery_mode=="bunny_verified":
            assert delivery_digest==event["stage_digest"] and delivery_digest!=review.stage_digest
            assert event["receipts"] and all(r["mode"]=="bunny_verified" for r in event["receipts"])
        self.store.delivery_binding=(review.stage_digest,delivery_digest,delivery_mode)
        return super().reviewed_append(raw,ident,head,review)


class SharedMediaTests(unittest.TestCase):
    def setUp(self):
        self.f=test_stage_publish.StageTests();self.f.setUp()
        self.root=self.f.root;self.base=self.f.base;self.slug=self.f.slug
        self.catalog=Catalog(self.root,self.base/"media-source.sqlite3")
        with closing(ui.connect(self.catalog.path)) as db:
            ui.import_archive(db,self.root);self.article=dict(ui.get_article(db,self.slug))
        self.store=MediaStore();self.backend=self.store.backend("publisher");self.storage=self.store.storage
        self.app=App(self.store,self.catalog,self.f.audit_path,self.base,"https://newsroom.example.test",storage=self.storage)
        self.before=self.f.tree()
    def tearDown(self):self.f.tearDown()
    def upload(self,data=None,filename="upload.png"):
        return sm.upload(self.backend,self.storage,data or image_bytes(),filename)
    def values(self,asset):
        return {k:self.article[k] for k in ui.FIELDS}|{"image_url":asset["reference"],"body_html":ui.sanitize(self.article["source_html"],extract=True),"carousel":[{"url":asset["reference"],"alt":"New featured photo","caption":"New caption","credit":"Photo owner"}]}
    def request(self,path,method="GET",fields=None,cookie="",raw=None,token="",filename="photo.png"):
        route,_,query=path.partition("?");data=urlencode(fields or {}).encode() if raw is None else raw
        e={"PATH_INFO":route,"QUERY_STRING":query,"REQUEST_METHOD":method,"HTTP_HOST":"newsroom.example.test",
           "HTTP_ORIGIN":"https://newsroom.example.test","HTTP_COOKIE":cookie,
           "CONTENT_TYPE":"application/x-www-form-urlencoded" if raw is None else "application/octet-stream",
           "CONTENT_LENGTH":str(len(data)),"wsgi.input":io.BytesIO(data),"HTTP_X_TCT_TOKEN":token,"HTTP_X_TCT_FILENAME":filename}
        result={}
        def start(status,headers):result.update(status=status,headers=dict(headers))
        result["body"]=b"".join(self.app(e,start));return result
    def login(self,role):
        r=self.request("/login","POST",{"email":role,"password":"test-pass"})
        self.assertEqual(r["status"],"303 See Other");pair=r["headers"]["Set-Cookie"].split(";")[0]
        return pair,self.app.sessions.get(pair.split("=",1)[1])
    def test_private_dedup_interruption_and_corruption(self):
        self.storage.fail=True
        with self.assertRaises(sm.MediaError):self.upload()
        self.assertEqual(self.backend.media_list(""),[])
        self.assertEqual(self.storage.puts,1)
        a=self.upload();self.assertEqual(self.storage.puts,2)
        b=self.upload(filename="renamed.png")
        self.assertEqual(a,b);self.assertEqual(self.storage.puts,2)
        self.assertNotIn("original_key",a);self.assertNotIn("preview_key",a)
        self.assertEqual(sm.thumbnail(self.backend,self.storage,a["digest"])[:4],b"RIFF")
        record=self.backend.media_read(a["digest"]);self.storage.objects[record["original_key"]]=b"wrong"
        with self.assertRaises(sm.MediaError):self.upload()
        self.assertEqual(self.storage.puts,2)
        with self.assertRaises(ValueError):self.upload(b"not an image")
        self.assertEqual(self.f.tree(),self.before)
    def test_http_routes_and_reader_protection(self):
        reader,sr=self.login("reader")
        self.assertEqual(self.request("/media/upload","POST",cookie=reader,raw=image_bytes(),token=sr.csrf)["status"],"403 Forbidden")
        editor,se=self.login("editor")
        self.assertEqual(self.request("/media/upload","POST",cookie=editor,raw=image_bytes(),token="bad")["status"],"403 Forbidden")
        r=self.request("/media/upload","POST",cookie=editor,raw=image_bytes(),token=se.csrf)
        self.assertEqual(r["status"],"201 Created",r["body"])
        a=json.loads(r["body"])["asset"]
        self.assertEqual(self.request("/media/assets",cookie=reader)["status"],"200 OK")
        self.assertEqual(self.request(a["preview"],cookie=reader)["headers"]["Content-Type"],"image/webp")
        self.assertEqual(self.request(a["preview"])["status"],"303 See Other")
        self.assertIn(b"Shared media library",self.request("/media",cookie=editor)["body"])
        self.assertIn(b'id="image-picker"',self.request(ui.article_link(self.slug),cookie=editor)["body"])
        self.assertEqual(self.store.approvals,0)
    def test_shared_new_feature_review_and_bunny_gate(self):
        a=self.upload()
        save_values(self.catalog,self.backend,self.slug,0,self.article["digest"],self.values(a),self.storage)
        review,m,_=prepare_review(self.catalog,self.backend,self.f.audit_path,self.slug,1,self.base,self.storage)
        self.assertTrue(review.needs_delivery);self.assertEqual(len(m["assets"]),1)
        self.assertEqual(m["review_media"]["gallery"][0]["credit"],"Photo owner")
        self.assertEqual(m["review_media"]["gallery"][0]["caption"],"New caption")
        self.assertEqual(m["review_media"]["gallery"][0]["alt"],"New featured photo")
        self.assertEqual(m["assets"][0]["digest"],a["digest"])
        self.assertTrue(any(x["path"]=="feed.xml" for x in m["files"]))
        self.assertTrue(any(x["path"]=="index.html" for x in m["files"]))
        fake=fake_bunny()
        for client,consent in ((None,True),(fake,True),(fake,False)):
            with self.assertRaises(PolicyError):
                commit_review(self.catalog,self.backend,self.f.audit_path,review,self.base,self.storage,client,consent)
        self.assertEqual(fake.transport.puts,0);self.assertEqual(self.store.approvals,0)
        # Exercise the production Bunny class at its HTTP transport boundary.
        # This is a fixture-only transport and a fake RPC backend: no public
        # network/real approval is used, even though the real code path runs.
        transport=FakeTransport()
        with patch("bunny_delivery.HTTPS",return_value=transport):
            client=Bunny(Config("storage.bunnycdn.com","test-zone","fake-test-only",PUBLIC_BASE),sleep=lambda _:None)
            commit_review(self.catalog,self.backend,self.f.audit_path,review,self.base,self.storage,client,True)
        self.assertEqual(transport.puts,1);self.assertEqual(self.store.approvals,1)
        source,delivery,mode=self.store.delivery_binding
        self.assertEqual(source,review.stage_digest);self.assertNotEqual(source,delivery);self.assertEqual(mode,"bunny_verified")
        with mirror(self.backend.snapshot(),self.base) as (path,_):
            with closing(ledger_connect(path)) as db:
                out=self.base/"shared-media-replay";replay(self.root,db,out)
        url=json.loads((out/"rendered/archive.json").read_bytes())[0]["image_url"]
        self.assertTrue(url.startswith(PUBLIC_BASE+"/articles/"))
        for rel in ("feed.xml","index.html","data.json","data/rss-social-image-authority.json","articles/"+self.slug+".html"):
            self.assertIn(url,(out/"rendered"/rel).read_text(),rel)
        self.assertEqual(self.f.tree(),self.before)
    def test_legacy_replacement_requires_saved_details_and_review_has_no_metadata_inputs(self):
        a=self.upload();v=self.values(a);del v["carousel"]
        save_values(self.catalog,self.backend,self.slug,0,self.article["digest"],v,self.storage)
        with self.assertRaisesRegex(PolicyError,"enter alternative text"):
            prepare_review(self.catalog,self.backend,self.f.audit_path,self.slug,1,self.base,self.storage,"Late alt","Late credit")
        publisher,session=self.login("publisher")
        preflight="/preflight?"+urlencode({"slug":self.slug,"revision":1})
        body=self.request(preflight,cookie=publisher)["body"]
        self.assertNotIn(b"Create private review",body)
        self.assertIn(b"enter alternative text",body)
        self.assertNotIn(b'name="alt"',body)
        save_values(self.catalog,self.backend,self.slug,1,self.article["digest"],self.values(a),self.storage)
        body=self.request("/preflight?"+urlencode({"slug":self.slug,"revision":2}),cookie=publisher)["body"]
        self.assertIn(b"Create private review",body)
        self.assertNotIn(b'name="alt"',body)
        self.assertNotIn(b'name="credit"',body)
        reviewed=self.request("/review","POST",{"slug":self.slug,"revision":2,"token":session.csrf},cookie=publisher)
        self.assertEqual(reviewed["status"],"200 OK",reviewed["body"][:400])
        self.assertIn(b"Photo owner",reviewed["body"])
        self.assertIn(b"New caption",reviewed["body"])
        self.assertNotIn(b'name="credit"',reviewed["body"])

    def test_no_public_delivery_if_saved_draft_changes(self):
        a=self.upload();save_values(self.catalog,self.backend,self.slug,0,self.article["digest"],self.values(a),self.storage)
        review,_,_=prepare_review(self.catalog,self.backend,self.f.audit_path,self.slug,1,self.base,self.storage)
        changed=self.upload(image_bytes(color=(10,30,90)),"replacement.png")
        save_values(self.catalog,self.backend,self.slug,1,self.article["digest"],self.values(changed),self.storage)
        transport=FakeTransport()
        with patch("bunny_delivery.HTTPS",return_value=transport):
            real_code=Bunny(Config("storage.bunnycdn.com","test-zone","fake-test-only",PUBLIC_BASE))
            with self.assertRaises(PolicyError):
                commit_review(self.catalog,self.backend,self.f.audit_path,review,self.base,self.storage,real_code,True)
        self.assertEqual(transport.puts,0);self.assertEqual(self.store.approvals,0)

class TransportTest(unittest.TestCase):
    def test_storage_is_insert_only_and_existing_wrong_bytes_fail(self):
        class T(sm.Storage):
            def __init__(self):self.calls=[];self.object=None
            def _request(self,method,key,mime=None,data=None):
                self.calls.append(method)
                if method=="GET":return (404,"",b"") if self.object is None else (200,"image/png",self.object)
                self.object=data;return (201,"",b"")
        x=T();data=image_bytes();digest=sha(data);k="original/"+digest[:2]+"/"+digest+".png"
        x.ensure(k,data,digest,len(data),"image/png");x.ensure(k,data,digest,len(data),"image/png")
        self.assertEqual(x.calls.count("POST"),1)
        x.object=b"bad"
        with self.assertRaises(sm.MediaError):x.ensure(k,data,digest,len(data),"image/png")
        self.assertEqual(x.calls.count("POST"),1)

if __name__=="__main__":unittest.main()
