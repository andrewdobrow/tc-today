"""Actual PostgreSQL migration and draft/source compare-and-swap tests."""
import concurrent.futures
import contextlib
import copy
from pathlib import Path
import threading
import unittest
import psycopg
from psycopg.types.json import Jsonb
from test_database import db,role,PUBLISHER,READER,MEMBER
from test_shared_database import EDITOR,KEY,GENERATION,rpc
from editorial_authority import approve,connect,stage_hash,GENESIS
from shared_editor import PAYLOAD
from content_contract import canonical_json,sha
import newsroom as ui
import test_stage_copy

SOURCE_KEY="9"*64
NEW_GEN="b"*40
NEW_DIGEST="d"*64
FINGERPRINT="a"*64
OTHER_FINGERPRINT="f"*64

def switch(c,prior=GENERATION,new=NEW_GEN,key=SOURCE_KEY):
    return c.execute("select public.tct_newsroom_source_switch(%s,%s,%s)",(key,prior,new)).fetchone()[0]

class ReconcileDatabaseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with db() as c:c.execute(Path(__file__).parent.joinpath("supabase/migrations/202612230005_newsroom_source_reconciliation.sql").read_text())
        f=test_stage_copy.CopyTests();f.setUp()
        try:
            f.save(rich="<p>Editorial baseline and preserved human copy.</p>");f.stage()
            cls.payload={k:ui.latest(f.f.db,f.slug)[k] for k in PAYLOAD}
            with contextlib.closing(connect(f.f.base/"reconcile-ledger.sqlite3",create=True)) as ledger:
                cls.event=approve(ledger,f.dest,GENESIS,stage_hash(f.dest));cls.event.pop("id")
        finally:f.tearDown()
    def setUp(self):
        with db() as c:
            c.execute("truncate tct_newsroom_private.publication_runs")
            c.execute("truncate tct_newsroom_private.draft_baselines,tct_newsroom_private.reviewed_approvals,tct_newsroom_private.draft_revisions,tct_newsroom_private.draft_heads,tct_newsroom_private.active,tct_newsroom_private.events")
            c.execute("update tct_newsroom_private.head set sequence=0,digest=repeat('0',64),bytes=0")
            c.execute("truncate tct_newsroom_private.source_generations,tct_newsroom_private.source_backend")
            c.execute("delete from tct_newsroom_private.editor_backend")
            c.execute("insert into tct_newsroom_private.editor_backend values(true,true,%s,%s)",(sha(KEY.encode()),GENERATION))
            c.execute("insert into tct_newsroom_private.source_backend values(true,true,%s)",(sha(SOURCE_KEY.encode()),))
    def save(self,c,revision=0,source=None,fingerprint=FINGERPRINT,generation=GENERATION):
        e=self.event
        return rpc(c,"draft_save_v2",e["slug"],e["publication_id"],source or e["source_digest"],revision,Jsonb(self.payload),fingerprint,Jsonb([]),generation=generation)
    def reconcile(self,c,revision=1,fingerprint=FINGERPRINT,transition="equivalent",old=None,new=NEW_DIGEST,pub=None,payload=None,generation=GENERATION):
        e=self.event
        return rpc(c,"draft_reconcile",e["slug"],pub or e["publication_id"],old or e["source_digest"],new,revision,Jsonb(payload or self.payload),fingerprint,Jsonb([]),transition,generation=generation)
    def test_baseline_and_atomic_revision_transfer(self):
        e=self.event
        with role("authenticated",EDITOR) as c:
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                rpc(c,"draft_save",e["slug"],e["publication_id"],e["source_digest"],0,Jsonb(self.payload))
            self.assertEqual(self.save(c)["revision"],1)
            old=rpc(c,"draft_read",e["slug"])
            self.assertEqual(old["baseline"]["fingerprint"],FINGERPRINT)
            with self.assertRaises(psycopg.errors.InvalidParameterValue):self.reconcile(c,fingerprint=OTHER_FINGERPRINT)
            with self.assertRaises(psycopg.errors.SerializationFailure):self.reconcile(c,pub="wrong-publication")
            self.assertEqual(rpc(c,"draft_read",e["slug"]),old)
            # Invalid payload must roll back the head digest as well.
            with self.assertRaises(psycopg.errors.InvalidParameterValue):self.reconcile(c,payload=dict(self.payload,body=""))
            self.assertEqual(rpc(c,"draft_read",e["slug"]),old)
            self.assertEqual(self.reconcile(c)["revision"],2)
            new=rpc(c,"draft_read",e["slug"])
            self.assertEqual(new["source_digest"],NEW_DIGEST)
            self.assertEqual(new["baseline"]["prior_source_digest"],e["source_digest"])
            self.assertEqual(new["history"][1]["source_digest"],e["source_digest"])
            self.assertEqual(new["payload"],old["payload"])
            with self.assertRaises(psycopg.errors.SerializationFailure):self.reconcile(c)
        with role("authenticated",READER) as c:
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):self.reconcile(c,revision=2,old=NEW_DIGEST,new="c"*64)
    def test_legacy_no_baseline_and_approved_revision_need_explicit_review(self):
        e=self.event
        with db() as c:
            c.execute("select set_config('request.jwt.claim.sub',%s,false)",(EDITOR,))
            rpc(c,"draft_save",e["slug"],e["publication_id"],e["source_digest"],0,Jsonb(self.payload))
        with role("authenticated",EDITOR) as c:
            self.assertIsNone(rpc(c,"draft_read",e["slug"])["baseline"])
            with self.assertRaises(psycopg.errors.InvalidParameterValue):self.reconcile(c)
            self.save(c,revision=1)
        # Test exact approved first revision independently; previous immutable
        # editor revisions are not overwritten in the real application.
        with db() as c:c.execute("truncate tct_newsroom_private.draft_baselines,tct_newsroom_private.reviewed_approvals,tct_newsroom_private.draft_revisions,tct_newsroom_private.draft_heads")
        with role("authenticated",EDITOR) as c:self.save(c)
        raw=canonical_json(e);ident=sha(raw.encode())
        with role("authenticated",PUBLISHER) as c:
            rpc(c,"reviewed_append_v2",e["previous"],raw,ident,e["slug"],1,e["source_digest"],e["stage_digest"],e["stage_digest"],"none")
            with self.assertRaises(psycopg.errors.InvalidParameterValue):self.reconcile(c)
            self.assertEqual(self.reconcile(c,transition="reviewed",fingerprint=OTHER_FINGERPRINT)["revision"],2)
        with db() as c:
            self.assertEqual(c.execute("select revision from tct_newsroom_private.reviewed_approvals where digest=%s",(ident,)).fetchone()[0],1)
            self.assertEqual(c.execute("select digest from tct_newsroom_private.head").fetchone()[0],ident)
    def test_source_generation_switch_fences_old_servers(self):
        with role("authenticated",EDITOR) as c:self.save(c)
        with role("anon") as c:
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):switch(c,key=KEY)
            self.assertEqual(switch(c)["status"],"advanced")
            self.assertEqual(switch(c)["status"],"already_current")
            with self.assertRaises(psycopg.errors.SerializationFailure):switch(c,prior=NEW_GEN,new=GENERATION)
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):c.execute("select * from tct_newsroom_private.source_generations")
        with role("authenticated",EDITOR) as c:
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):rpc(c,"editor_access")
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):switch(c)
            self.assertEqual(rpc(c,"editor_access",generation=NEW_GEN)["generation"],NEW_GEN)
            self.assertEqual(self.reconcile(c,generation=NEW_GEN)["revision"],2)
    def test_competing_source_reconciliations_cannot_both_write(self):
        with role("authenticated",EDITOR) as c:self.save(c)
        barrier=threading.Barrier(2)
        def attempt(uid,new):
            with role("authenticated",uid) as c:
                barrier.wait()
                try:self.reconcile(c,new=new);return "committed"
                except psycopg.errors.SerializationFailure:return "stale"
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            a=pool.submit(attempt,EDITOR,NEW_DIGEST);b=pool.submit(attempt,PUBLISHER,"c"*64)
            self.assertEqual({a.result(timeout=10),b.result(timeout=10)},{"committed","stale"})
        with db() as c:self.assertEqual(c.execute("select count(*) from tct_newsroom_private.draft_revisions").fetchone()[0],2)

if __name__=="__main__":unittest.main()
