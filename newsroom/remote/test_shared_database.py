"""Apply Phase 15 after the Phase 14 integration suite in the disposable DB."""
import concurrent.futures
import contextlib
import copy
import json
from pathlib import Path
import threading
import unittest
import psycopg
from psycopg.types.json import Jsonb
from test_database import db,role,append,PUBLISHER,READER,MEMBER,OTHER,DISABLED
from content_contract import canonical_json,sha
from editorial_authority import GENESIS,approve,connect,stage_hash
from shared_editor import PAYLOAD
import newsroom as ui
import test_stage_copy

EDITOR="00000000-0000-4000-8000-000000000006"
KEY="b"*64
GENERATION="a"*40
OTHER_GENERATION="c"*40

def rpc(c,name,*args,key=KEY,generation=GENERATION):
    return c.execute("select public.tct_newsroom_"+name+"("+",".join(["%s"]*(len(args)+2))+")",(key,generation,*args)).fetchone()[0]

class SharedDatabaseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with db() as c:
            c.execute("truncate tct_newsroom_private.active,tct_newsroom_private.events")
            c.execute("update tct_newsroom_private.head set sequence=0,digest=repeat('0',64),bytes=0")
            c.execute(Path(__file__).parent.joinpath("supabase/migrations/202612230002_newsroom_shared_editor.sql").read_text())
            c.execute("insert into auth.users values(%s)",(EDITOR,))
            c.execute("insert into tct_newsroom_private.operators values(%s,'editor',true)",(EDITOR,))
        f=test_stage_copy.CopyTests();f.setUp()
        try:
            f.save(rich="<p>Reviewed café <strong>copy</strong>.</p>");f.stage()
            draft=ui.latest(f.f.db,f.slug)
            cls.payload={k:draft[k] for k in PAYLOAD}
            with contextlib.closing(connect(f.f.base/"shared-sql-fixture.sqlite3",create=True)) as ledger:
                cls.event=approve(ledger,f.dest,GENESIS,stage_hash(f.dest));cls.event.pop("id")
        finally:f.tearDown()
    def setUp(self):
        with db() as c:
            c.execute("truncate tct_newsroom_private.reviewed_approvals,tct_newsroom_private.draft_revisions,tct_newsroom_private.draft_heads,tct_newsroom_private.active,tct_newsroom_private.events")
            c.execute("update tct_newsroom_private.head set sequence=0,digest=repeat('0',64),bytes=0")
            c.execute("delete from tct_newsroom_private.editor_backend")
        self.e=copy.deepcopy(self.event);self.p=copy.deepcopy(self.payload)
    def enable(self):
        with db() as c:c.execute("insert into tct_newsroom_private.editor_backend values(true,true,%s,%s)",(sha(KEY.encode()),GENERATION))
    def save(self,c,rev=0,**kw):
        return rpc(c,"draft_save",kw.get("slug",self.e["slug"]),kw.get("pub",self.e["publication_id"]),
                   kw.get("source",self.e["source_digest"]),rev,Jsonb(kw.get("payload",self.p)))
    def reviewed(self,c,event=None,**kw):
        e=event or self.e;raw=canonical_json(e);ident=sha(raw.encode())
        return rpc(c,"reviewed_append",e["previous"],raw,ident,e["slug"],kw.get("revision",e["saved_revision"]),
                   e["source_digest"],e["stage_digest"],key=kw.get("key",KEY),generation=kw.get("generation",GENERATION))
    def test_opt_in_permissions_and_legacy_bypass_revoked(self):
        with role("authenticated",PUBLISHER) as c:
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):rpc(c,"editor_access")
        self.enable()
        for identity in (MEMBER,DISABLED):
            with role("authenticated",identity) as c:
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):rpc(c,"editor_access")
        with role("authenticated",PUBLISHER) as c:
            for kwargs in ({"key":"d"*64},{"generation":OTHER_GENERATION}):
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):rpc(c,"editor_access",**kwargs)
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):append(c,self.e)
        with role("authenticated",READER) as c:
            self.assertEqual(rpc(c,"editor_access")["role"],"reader")
            self.assertEqual(rpc(c,"draft_index"),[])
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):self.save(c)
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):c.execute("select * from tct_newsroom_private.draft_revisions")
        with role("authenticated",EDITOR) as c:
            self.assertEqual(rpc(c,"editor_access")["role"],"editor")
            self.assertEqual(self.save(c)["revision"],1)
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):self.reviewed(c)
        with role("authenticated",PUBLISHER) as c:
            r=rpc(c,"draft_read",self.e["slug"]);self.assertEqual(r["payload"],self.p)
            self.assertEqual(rpc(c,"draft_index")[0]["headline"],self.p["headline"])
            result=self.reviewed(c);self.assertEqual(result["status"],"committed")
            self.assertEqual(self.reviewed(c)["status"],"already_committed")
            self.assertEqual(rpc(c,"draft_read",self.e["slug"])["approved_digest"],result["digest"])
        with db() as c:
            self.assertEqual(str(c.execute("select actor from tct_newsroom_private.draft_revisions").fetchone()[0]),EDITOR)
            self.assertEqual(str(c.execute("select actor from tct_newsroom_private.events").fetchone()[0]),PUBLISHER)
            self.assertEqual(c.execute("select count(*) from tct_newsroom_private.reviewed_approvals").fetchone()[0],1)
    def test_stale_revision_and_source_are_rejected(self):
        self.enable()
        with role("authenticated",EDITOR) as c:
            self.save(c)
            with self.assertRaises(psycopg.errors.SerializationFailure):self.save(c)
            with self.assertRaises(psycopg.errors.SerializationFailure):self.save(c,1,source="f"*64)
            with self.assertRaises(psycopg.errors.InvalidParameterValue):self.save(c,1,payload=self.p|{"image_url":"tct-media:sha256:"+("a"*64)})
            self.save(c,1,payload=self.p|{"headline":"Next saved revision"})
            r=rpc(c,"draft_read",self.e["slug"])
            self.assertEqual([h["revision"] for h in r["history"]],[2,1])
        with role("authenticated",PUBLISHER) as c:
            with self.assertRaises(psycopg.errors.SerializationFailure):self.reviewed(c)
            with self.assertRaises(psycopg.errors.InvalidParameterValue):self.reviewed(c,revision=2)
        with db() as c:
            self.assertEqual(c.execute("select sequence from tct_newsroom_private.head").fetchone()[0],0)
            self.assertEqual(c.execute("select count(*) from tct_newsroom_private.draft_revisions").fetchone()[0],2)
    def test_two_initial_saves_cannot_overwrite(self):
        self.enable();barrier=threading.Barrier(2)
        def run(identity):
            with role("authenticated",identity) as c:
                barrier.wait(timeout=10)
                try:self.save(c);return "committed"
                except psycopg.errors.SerializationFailure:return "stale"
        with concurrent.futures.ThreadPoolExecutor(2) as ex:
            a=ex.submit(run,EDITOR);b=ex.submit(run,OTHER)
            self.assertEqual(sorted((a.result(),b.result())),["committed","stale"])
        with db() as c:self.assertEqual(c.execute("select count(*) from tct_newsroom_private.draft_revisions").fetchone()[0],1)
    def test_reviewed_release_and_invalid_binding(self):
        self.enable()
        with role("authenticated",PUBLISHER) as c:
            self.save(c)
            bad=self.e|{"publication_id":"different"}
            with self.assertRaises(psycopg.errors.SerializationFailure):self.reviewed(c,bad)
            result=self.reviewed(c);head=result["head"]
            release={k:self.e[k] for k in ("version","approved_at","publication_id","slug")}
            release.update(kind="release",sequence=2,previous=head,prior_approval=head)
            raw=canonical_json(release)
            self.assertEqual(rpc(c,"reviewed_release",head,raw,sha(raw.encode()))["sequence"],2)
        with db() as c:self.assertEqual(c.execute("select count(*) from tct_newsroom_private.active").fetchone()[0],0)
        with role("service_role") as c:
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):rpc(c,"draft_read",self.e["slug"])
            self.assertEqual(c.execute("select public.tct_newsroom_engine_snapshot()").fetchone()[0]["sequence"],2)

if __name__=="__main__":unittest.main()
