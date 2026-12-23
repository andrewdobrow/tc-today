"""PostgreSQL: real approval and publication transactions share one fence."""
import concurrent.futures
import contextlib
import json
from pathlib import Path
import threading
import unittest
import psycopg
from psycopg.types.json import Jsonb
from test_database import db,role,PUBLISHER,READER,OTHER,MEMBER
from test_shared_database import EDITOR,KEY,GENERATION,rpc
from content_contract import canonical_json,sha
from editorial_authority import approve,connect,stage_hash,GENESIS,release
from shared_editor import PAYLOAD
import newsroom as ui
import test_stage_copy

PUB_KEY="e"*64
TOKEN="a"*64
BASE="b"*40
CANDIDATE="c"*40
FINGERPRINT="d"*64

def fence(c,action="acquire",token=TOKEN,number=0,head=GENESIS,key=PUB_KEY,writer="news",phase="push",candidate=CANDIDATE,fingerprint=FINGERPRINT):
    return c.execute("select public.tct_newsroom_publication_fence(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (key,action,token,number,writer,phase,head,BASE,candidate,fingerprint)).fetchone()[0]

class PublicationDatabaseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with db() as c:c.execute(Path(__file__).parent.joinpath("supabase/migrations/202612230004_newsroom_publication_fence.sql").read_text())
        f=test_stage_copy.CopyTests();f.setUp()
        try:
            f.save(rich="<p>Reviewed human reporting.</p>");f.stage()
            cls.payload={k:ui.latest(f.f.db,f.slug)[k] for k in PAYLOAD}
            with contextlib.closing(connect(f.f.base/"fence-ledger.sqlite3",create=True)) as ledger:
                cls.event=approve(ledger,f.dest,GENESIS,stage_hash(f.dest));eid=cls.event.pop("id")
                cls.release=release(ledger,cls.event["publication_id"],eid,eid);cls.release.pop("id")
        finally:f.tearDown()

    def setUp(self):
        with db() as c:
            c.execute("truncate tct_newsroom_private.publication_runs,tct_newsroom_private.publication_backend")
            c.execute("truncate tct_newsroom_private.reviewed_approvals,tct_newsroom_private.draft_revisions,tct_newsroom_private.draft_heads,tct_newsroom_private.active,tct_newsroom_private.events")
            c.execute("update tct_newsroom_private.head set sequence=0,digest=repeat('0',64),bytes=0")
            c.execute("delete from tct_newsroom_private.editor_backend")
            c.execute("insert into tct_newsroom_private.editor_backend values(true,true,%s,%s)",(sha(KEY.encode()),GENERATION))
            c.execute("insert into tct_newsroom_private.publication_backend values(true,true,%s)",(sha(PUB_KEY.encode()),))
        with role("authenticated",EDITOR) as c:
            e=self.event
            rpc(c,"draft_save",e["slug"],e["publication_id"],e["source_digest"],0,Jsonb(self.payload))

    def approve(self,c):
        e=self.event;raw=canonical_json(e)
        return rpc(c,"reviewed_append_v2",e["previous"],raw,sha(raw.encode()),e["slug"],e["saved_revision"],e["source_digest"],e["stage_digest"],e["stage_digest"],"none")

    def release_event(self,c):
        e=self.release;raw=canonical_json(e)
        return rpc(c,"reviewed_release",e["previous"],raw,sha(raw.encode()))

    def test_scoped_fence_and_wrong_token(self):
        with role("anon") as c:
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):fence(c,key="f"*64)
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):c.execute("select * from tct_newsroom_private.publication_runs")
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):c.execute("select public.tct_newsroom_engine_snapshot()")
            self.assertEqual(fence(c)["status"],"held")
            n=c.execute("select 1").fetchone()[0] # normal connection still usable
        with db() as c:n=c.execute("select fence from tct_newsroom_private.publication_runs").fetchone()[0]
        with role("anon") as c:
            with self.assertRaises(psycopg.errors.LockNotAvailable):fence(c,token="f"*64)
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):fence(c,"finish",token="f"*64,number=n)
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):fence(c,"check",number=n,fingerprint="f"*64)
            self.assertEqual(fence(c,"check",number=n)["fence"],n)
            self.assertEqual(fence(c,"finish",number=n)["status"],"finished")
            second=fence(c,token="f"*64)
            self.assertGreater(second["fence"],n)
            self.assertEqual(fence(c,"finish",number=n)["status"],"finished")
            with self.assertRaises(psycopg.errors.SerializationFailure):fence(c,"check",number=n)
            self.assertEqual(fence(c,"check",token="f"*64,number=second["fence"])["status"],"held")
        for name,uid in (("authenticated",PUBLISHER),("authenticated",MEMBER),("service_role",None)):
            with role(name,uid) as c:
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):fence(c)

    def test_approval_release_are_atomic_and_saves_remain_available(self):
        with role("anon") as c:n=fence(c)["fence"]
        with role("authenticated",PUBLISHER) as c:
            with self.assertRaises(psycopg.errors.LockNotAvailable):self.approve(c)
        with db() as c:
            self.assertEqual(c.execute("select count(*) from tct_newsroom_private.events").fetchone()[0],0)
            self.assertEqual(c.execute("select count(*) from tct_newsroom_private.reviewed_approvals").fetchone()[0],0)
        with role("anon") as c:fence(c,"finish",number=n)
        with role("authenticated",PUBLISHER) as c:
            result=self.approve(c)
        head=result["head"]
        with role("anon") as c:
            with self.assertRaises(psycopg.errors.SerializationFailure):fence(c,token="f"*64)
            n=fence(c,token="f"*64,head=head,writer="hotfix",phase="deploy",candidate=BASE)["fence"]
        with role("authenticated",EDITOR) as c:
            e=self.event
            self.assertEqual(rpc(c,"draft_save",e["slug"],e["publication_id"],e["source_digest"],1,Jsonb(self.payload))["revision"],2)
        with role("authenticated",PUBLISHER) as c:
            with self.assertRaises(psycopg.errors.LockNotAvailable):self.release_event(c)
        with role("anon") as c:
            fence(c,"finish",token="f"*64,number=n,head=head,writer="hotfix",phase="deploy",candidate=BASE)
        with role("authenticated",PUBLISHER) as c:self.assertEqual(self.release_event(c)["status"],"committed")
    def test_concurrent_acquisition_and_approval_have_one_winner(self):
        barrier=threading.Barrier(2)
        def publisher():
            with role("authenticated",PUBLISHER) as c:
                barrier.wait()
                try:self.approve(c);return "approval"
                except psycopg.errors.LockNotAvailable:return "blocked"
        def engine():
            with role("anon") as c:
                barrier.wait()
                try:fence(c);return "fence"
                except psycopg.errors.SerializationFailure:return "blocked"
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            a=pool.submit(publisher);b=pool.submit(engine)
            outcomes={a.result(timeout=10),b.result(timeout=10)}
        self.assertIn("blocked",outcomes);self.assertEqual(len(outcomes),2)
        with db() as c:
            self.assertEqual(c.execute("select count(*) from tct_newsroom_private.events").fetchone()[0]+c.execute("select count(*) from tct_newsroom_private.publication_runs where finished_at is null").fetchone()[0],1)
    def test_disabled_or_abandoned_never_silently_unlocks(self):
        with role("anon") as c:n=fence(c)["fence"]
        with db() as c:
            c.execute("update tct_newsroom_private.publication_runs set started_at=now()-interval '10 days'")
            c.execute("update tct_newsroom_private.publication_backend set enabled=false")
        with role("anon") as c:
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):fence(c,"finish",number=n)
        with role("authenticated",PUBLISHER) as c:
            with self.assertRaises(psycopg.errors.LockNotAvailable):self.approve(c)
        with db() as c:c.execute("update tct_newsroom_private.publication_backend set enabled=true")
        with role("anon") as c:
            with self.assertRaises(psycopg.errors.LockNotAvailable):fence(c,token="f"*64)
            self.assertEqual(fence(c,"finish",number=n)["status"],"finished")

if __name__=="__main__":unittest.main()
