"""Integration test against an expendable PostgreSQL 16 database, no live Supabase.

Run only with the dedicated CI postgres database and test auth fixtures.
"""
import concurrent.futures
import contextlib
import copy
import json
import os
from pathlib import Path
import sys
import threading
import unittest

import psycopg
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from content_contract import canonical_json,sha
from editorial_authority import approve,connect,stage_hash,GENESIS
from remote_authority import mirror
import test_stage_copy

DSN=os.environ.get("TCT_NEWSROOM_TEST_DSN")
PUBLISHER="00000000-0000-4000-8000-000000000001"
READER="00000000-0000-4000-8000-000000000002"
MEMBER="00000000-0000-4000-8000-000000000003"
OTHER="00000000-0000-4000-8000-000000000004"
DISABLED="00000000-0000-4000-8000-000000000005"

def db():
    if not DSN or not DSN.startswith("postgresql://postgres:postgres@127.0.0.1:5432/tct_newsroom_test"):
        raise RuntimeError("Dedicated disposable CI database required")
    return psycopg.connect(DSN,autocommit=True)

@contextlib.contextmanager
def role(name,uid=None):
    with db() as c:
        # All roles/identities here are fixed test fixtures.
        assert name in ("anon","authenticated","service_role")
        c.execute("SET ROLE "+name)
        if uid:c.execute("select set_config('request.jwt.claim.sub',%s,false)",(uid,))
        yield c

def append(c,event,expected=None,digest=None):
    raw=canonical_json(event);ident=sha(raw.encode())
    return c.execute("select public.tct_newsroom_append(%s,%s,%s)",
                     (expected or event["previous"],raw,digest or ident)).fetchone()[0]

class DatabaseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with db() as c:
            c.execute("""
              create role anon nologin;
              create role authenticated nologin;
              create role service_role nologin bypassrls;
              create schema auth;
              create table auth.users(id uuid primary key);
              create function auth.uid() returns uuid language sql stable as
              $$ select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid $$;
              grant usage on schema auth to anon, authenticated, service_role;
              grant execute on function auth.uid() to anon, authenticated, service_role;
            """)
            c.execute(Path(__file__).parent.joinpath("supabase/migrations/202612230001_newsroom_authority.sql").read_text())
            for uid in (PUBLISHER,READER,MEMBER,OTHER,DISABLED):
                c.execute("insert into auth.users values(%s)",(uid,))
            for uid,level,enabled in ((PUBLISHER,"publisher",True),(OTHER,"publisher",True),(READER,"reader",True),(DISABLED,"publisher",False)):
                c.execute("insert into tct_newsroom_private.operators values(%s,%s,%s)",(uid,level,enabled))
        f=test_stage_copy.CopyTests();f.setUp()
        try:
            f.save(rich="<p>Approved café and résumé — <strong>copy</strong>.</p>");f.stage()
            with contextlib.closing(connect(f.f.base/"sql-fixture.sqlite3",create=True)) as ledger:
                cls.event=approve(ledger,f.dest,GENESIS,stage_hash(f.dest))
                cls.event.pop("id")
        finally:f.tearDown()

    def setUp(self):
        with db() as c:
            c.execute("truncate tct_newsroom_private.active,tct_newsroom_private.events")
            c.execute("update tct_newsroom_private.head set sequence=0,digest=repeat('0',64),bytes=0")
        self.e=copy.deepcopy(self.event)
    def test_permissions_and_exact_unicode_chain(self):
        for name,uid in (("anon",None),("authenticated",MEMBER),("authenticated",DISABLED)):
            with role(name,uid) as c:
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):c.execute("select public.tct_newsroom_snapshot()")
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):append(c,self.e)
        with role("authenticated",READER) as c:
            self.assertEqual(c.execute("select public.tct_newsroom_snapshot()").fetchone()[0]["head"],GENESIS)
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):append(c,self.e)
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):c.execute("select public.tct_newsroom_engine_snapshot()")
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):c.execute("select * from tct_newsroom_private.events")
        with role("authenticated",PUBLISHER) as c:
            result=append(c,self.e);self.assertEqual(result["status"],"committed")
            self.assertEqual(append(c,self.e)["status"],"already_committed")
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):c.execute("update tct_newsroom_private.head set sequence=0")
        with role("authenticated",OTHER) as c:
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):append(c,self.e)
        with role("service_role") as c:
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):append(c,self.e)
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):c.execute("select * from tct_newsroom_private.events")
            snapshot=c.execute("select public.tct_newsroom_engine_snapshot()").fetchone()[0]
        self.assertEqual(snapshot["events"][0]["event_json"],canonical_json(self.e))
        with mirror(snapshot) as (_,head):self.assertEqual(head,result["digest"])
        with db() as c:
            self.assertEqual(str(c.execute("select actor from tct_newsroom_private.events").fetchone()[0]),PUBLISHER)
    def test_concurrent_cas(self):
        other=copy.deepcopy(self.e)
        other["stage_digest"]="a"*64
        barrier=threading.Barrier(2)
        def attempt(event,uid):
            with role("authenticated",uid) as c:
                barrier.wait(timeout=10)
                try:return append(c,event)["status"]
                except psycopg.errors.SerializationFailure:return "stale"
        with concurrent.futures.ThreadPoolExecutor(2) as ex:
            a=ex.submit(attempt,self.e,PUBLISHER);b=ex.submit(attempt,other,OTHER)
            self.assertEqual(sorted((a.result(),b.result())),["committed","stale"])
        with role("service_role") as c:
            snapshot=c.execute("select public.tct_newsroom_engine_snapshot()").fetchone()[0]
            self.assertEqual(snapshot["sequence"],1)
    def test_invalid_events_do_not_advance_and_release_requires_ancestry(self):
        with role("authenticated",PUBLISHER) as c:
            for k,v in (("sequence",2),("stage_digest","bad"),("receipts",[{"mode":"simulated"}]),("prior_approval","a"*64),("locks",{})):
                bad=copy.deepcopy(self.e);bad[k]=v
                with self.assertRaises(psycopg.errors.InvalidParameterValue,msg=k):append(c,bad)
            with self.assertRaises(psycopg.errors.InvalidParameterValue):append(c,self.e,digest="a"*64)
            result=append(c,self.e)
            head=result["head"]
            successor=copy.deepcopy(self.e);successor.update(previous=head,sequence=2,prior_approval=head,stage_digest="c"*64)
            successor["anchor"]["date"]="changed"
            with self.assertRaises(psycopg.errors.InvalidParameterValue):append(c,successor)
            successor["anchor"]=self.e["anchor"]
            successor["locks"]={"headline":self.e["locks"]["headline"]}
            with self.assertRaises(psycopg.errors.InvalidParameterValue):append(c,successor)
            release={k:self.e[k] for k in ("version","approved_at","publication_id","slug")}
            release.update(kind="release",sequence=2,previous=head,prior_approval="a"*64)
            with self.assertRaises(psycopg.errors.InvalidParameterValue):append(c,release)
            release["prior_approval"]=head
            r=append(c,release);self.assertEqual(r["sequence"],2)
            self.assertEqual(append(c,self.e)["status"],"already_committed")
        with db() as c:self.assertEqual(c.execute("select count(*) from tct_newsroom_private.active").fetchone()[0],0)
        with role("service_role") as c:
            snapshot=c.execute("select public.tct_newsroom_engine_snapshot()").fetchone()[0]
            self.assertEqual(snapshot["head"],r["head"])
            with mirror(snapshot):pass

if __name__=="__main__":unittest.main()
