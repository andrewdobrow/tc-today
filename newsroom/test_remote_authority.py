import base64
import contextlib
import copy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from content_contract import canonical_json,sha
from editorial_authority import connect,state,approve,stage_hash,GENESIS,release
from remote_authority import Remote,RemoteError,mirror,read_rows,mutate,observe
import test_stage_copy
import test_engine_shadow

URL="https://abcdefghijklmnopqrst.supabase.co"
def jwt(role):
    return "a."+base64.urlsafe_b64encode(json.dumps({"role":role}).encode()).decode().rstrip("=")+".c"
def snapshot(db):
    head,_,events=state(db)
    return {"version":1,"head":head,"sequence":len(events),"events":[
        {"seq":seq,"event_json":raw,"digest":ident} for seq,raw,ident in db.execute("SELECT seq,event,digest FROM events ORDER BY seq")]}
EMPTY={"version":1,"head":GENESIS,"sequence":0,"events":[]}

class Response(io.BytesIO):
    status=200
class Transport:
    def __init__(self,result):self.result=result;self.requests=[]
    def open(self,req,timeout):
        self.requests.append(req)
        return Response(json.dumps(self.result).encode())

class ClientTests(unittest.TestCase):
    def test_engine_credential_is_scoped(self):
        t=Transport(EMPTY);key="a"*64
        c=Remote(url=URL,reader_key=key,opener=t)
        self.assertEqual(c.snapshot(),EMPTY)
        req=t.requests[0];self.assertEqual(req.full_url,URL+"/functions/v1/newsroom-authority-reader")
        self.assertEqual(req.get_header("X-tct-newsroom-key"),key)
        self.assertIsNone(req.get_header("Authorization"));self.assertIsNone(req.data)
        with self.assertRaises(RemoteError):c.append(GENESIS,"{}",sha(b"{}"))
        self.assertEqual(len(t.requests),1)
    def test_operator_credential_scope(self):
        t=Transport(EMPTY);token=jwt("authenticated")
        c=Remote(url=URL,public_key="sb_publishable_test",operator_token=token,opener=t)
        c.snapshot();req=t.requests[0]
        self.assertEqual(req.full_url,URL+"/rest/v1/rpc/tct_newsroom_snapshot")
        self.assertEqual(req.get_header("Authorization"),"Bearer "+token)
        self.assertIsNone(req.get_header("X-tct-newsroom-key"))
        for kwargs in ({"public_key":"sb_secret_test","operator_token":token},
                       {"public_key":jwt("service_role"),"operator_token":token},
                       {"public_key":jwt("anon"),"operator_token":jwt("service_role")},
                       {"reader_key":"short"}):
            with self.assertRaises(RemoteError):Remote(url=URL,**kwargs)
        for url in (URL+"/",URL+"@example.org","http://abcdefghijklmnopqrst.supabase.co","https://example.org"):
            with self.assertRaises(RemoteError):Remote(url=url,reader_key="a"*64)
    def test_append_acknowledgement_must_match(self):
        raw=canonical_json({"sequence":1});ident=sha(raw.encode())
        t=Transport({"status":"committed","digest":ident,"sequence":1,"head":ident})
        c=Remote(url=URL,public_key=jwt("anon"),operator_token=jwt("authenticated"),opener=t)
        self.assertEqual(c.append(GENESIS,raw,ident)["digest"],ident)
        self.assertEqual(json.loads(t.requests[0].data)["p_event_json"],raw)
        t.result["head"]=GENESIS
        with self.assertRaises(RemoteError):c.append(GENESIS,raw,ident)
    def test_wrong_snapshot_shape(self):
        for bad in (None,{},dict(EMPTY,sequence=1),dict(EMPTY,head="a"*64),dict(EMPTY,sequence=False)):
            with self.assertRaises(ValueError):read_rows(bad)

class RoundTrip(unittest.TestCase):
    def setUp(self):
        self.f=test_stage_copy.CopyTests();self.f.setUp()
        self.f.save(rich="<p>Approved café — résumé <strong>copy</strong>.</p>");self.f.stage()
        self.path=self.f.f.base/"ledger.sqlite3"
        self.db=connect(self.path,create=True)
        self.e=approve(self.db,self.f.dest,GENESIS,stage_hash(self.f.dest))
        self.s=snapshot(self.db)
    def tearDown(self):self.db.close();self.f.tearDown()
    def test_real_stage_exact_roundtrip_and_release(self):
        with mirror(self.s) as (p,head):
            self.assertEqual(head,self.e["id"])
            with contextlib.closing(connect(p)) as db:self.assertEqual(state(db),state(self.db))
        self.assertFalse(p.exists())
        release(self.db,self.e["publication_id"],self.e["id"],self.e["id"])
        with mirror(snapshot(self.db)) as (p,_):
            with contextlib.closing(connect(p)) as db:self.assertFalse(state(db)[1])
    def test_corruption_noncanonical_simulated_duplicate(self):
        for mod in ("hash","partial","noncanonical","simulated","stage_url","duplicate"):
            s=copy.deepcopy(self.s);item=s["events"][0];event=json.loads(item["event_json"])
            if mod=="hash":item["event_json"]+=" "
            elif mod=="partial":s["events"]=[]
            else:
                if mod=="simulated":event["receipts"]=[{"mode":"simulated"}]
                if mod=="stage_url":event["locks"]["headline"]["desired"]="https://newsroom-staging.invalid/image"
                if mod=="duplicate":
                    event.update(sequence=2,previous=item["digest"],prior_approval=item["digest"])
                    item={"seq":2};s["events"].append(item);s["sequence"]=2
                item["event_json"]=json.dumps(event) if mod=="noncanonical" else canonical_json(event)
                item["digest"]=sha(item["event_json"].encode());s["head"]=item["digest"]
            with self.assertRaises(ValueError,msg=mod):read_rows(s)
    def test_remote_approve_and_release_use_real_validation(self):
        class Fake:
            engine=False
            def __init__(self):self.s=copy.deepcopy(EMPTY);self.writes=0
            def snapshot(self):return self.s
            def append(self,head,raw,digest):
                if head!=self.s["head"]:raise RemoteError("stale")
                self.writes+=1;seq=self.s["sequence"]+1
                self.s={"version":1,"head":digest,"sequence":seq,"events":self.s["events"]+[{"seq":seq,"event_json":raw,"digest":digest}]}
                return {"status":"committed","sequence":seq,"head":digest,"digest":digest}
        r=Fake()
        with self.assertRaises(ValueError):mutate(r,GENESIS,"a"*64,stage=self.f.dest)
        self.assertEqual(r.writes,0)
        result=mutate(r,GENESIS,stage_hash(self.f.dest),stage=self.f.dest)
        with self.assertRaises(RemoteError):mutate(r,GENESIS,stage_hash(self.f.dest),stage=self.f.dest)
        self.assertEqual(r.writes,1)
        mutate(r,result["head"],result["head"],publication=self.e["publication_id"])
        with mirror(r.s) as (path,_):
            with contextlib.closing(connect(path)) as db:self.assertFalse(state(db)[1])
    def test_remote_shadow_rechecks_and_never_claims_stale_alignment(self):
        f=test_engine_shadow.ShadowTests();f.setUp()
        try:
            s=snapshot(f.db)
            class Fake:
                def __init__(self,second):self.calls=0;self.second=second
                def snapshot(self):
                    self.calls+=1
                    if self.calls==1:return s
                    if self.second is None:raise RemoteError("unavailable")
                    return self.second
            r=observe(Fake(s),f.clone,f.reports,"deploy","news")
            self.assertEqual(r["status"],"would_repair");self.assertTrue(r["head_verified_after"])
            for second,reason in ((EMPTY,"approval_head_changed"),(None,"remote_head_unavailable")):
                r=observe(Fake(second),f.clone,f.reports,"deploy","news")
                self.assertEqual((r["status"],r["reason"]),("blocked",reason))
                self.assertFalse(r["head_verified_after"])
            self.assertEqual(len(list(f.reports.iterdir())),3)
            self.assertTrue(all(p.suffix==".json" for p in f.reports.iterdir()))
        finally:f.tearDown()

if __name__=="__main__":unittest.main()
