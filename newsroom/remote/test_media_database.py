"""Real PostgreSQL after Phase 14/15 with a disposable Storage metadata/RLS stub."""
import contextlib
import copy
import json
from pathlib import Path
import unittest
import psycopg
from psycopg.types.json import Jsonb
from test_database import db,role,PUBLISHER,READER,MEMBER,OTHER
from test_shared_database import EDITOR,KEY,GENERATION,rpc
from content_contract import canonical_json,sha
from editorial_authority import approve,connect,stage_hash,GENESIS
from bunny_delivery import deliver
from test_bunny_delivery import fake_bunny
from test_media_publish import image_bytes
from shared_editor import PAYLOAD
import newsroom as ui
import media_store
import shared_media as sm
import test_stage_publish
import test_stage_copy

MACHINE="00000000-0000-4000-8000-000000000007"
BUCKET=sm.BUCKET

class MediaDatabaseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with db() as c:
            c.execute("""
              create schema storage;
              create table storage.buckets(id text primary key,public boolean not null);
              create table storage.objects(bucket_id text not null references storage.buckets(id), name text not null,
                 metadata jsonb not null,primary key(bucket_id,name));
              alter table storage.objects enable row level security;
              grant usage on schema storage to anon,authenticated,service_role;
              grant select,insert,update,delete on storage.objects to anon,authenticated,service_role;
              -- Deliberately permissive pre-existing policies: new restrictive
              -- guards must not allow this to expose the new private bucket.
              create policy fixture_broad on storage.objects for all to anon,authenticated using(true) with check(true);
            """)
            c.execute("insert into storage.buckets values(%s,false),('other-bucket',false)",(BUCKET,))
            c.execute("insert into auth.users values(%s)",(MACHINE,))
            c.execute(Path(__file__).parent.joinpath("supabase/migrations/202612230003_newsroom_shared_media.sql").read_text())
        f=test_stage_publish.StageTests();f.setUp()
        try:
            draft=ui.latest(f.db,f.slug);cls.payload={k:draft[k] for k in PAYLOAD}
            f.stage();source=f.base/"stage";dest=f.base/"delivery";client=fake_bunny()
            deliver(source,dest,client,stage_hash(source));cls.source_stage_digest=stage_hash(source)
            with contextlib.closing(connect(f.base/"ledger.sqlite3",create=True)) as ledger:
                event=approve(ledger,dest,GENESIS,stage_hash(dest),delivery_client=client,allow_simulated=True)
                event.pop("id")
                cls.simulated=copy.deepcopy(event)
                # Synthetic DB fixture ONLY: SQL validates receipt shape but cannot
                # independently contact Bunny. No actual public object is created.
                for r in event["receipts"]:r["mode"]="bunny_verified"
                cls.media_event=event
            cls.original=image_bytes()
            mime,w,h,preview=media_store.inspect_image(cls.original)
            cls.identity={"digest":sha(cls.original),"mime":mime,"w":w,"h":h,"size":len(cls.original),"pd":sha(preview),"ps":len(preview)}
        finally:f.tearDown()

    def setUp(self):
        with db() as c:
            c.execute("truncate tct_newsroom_private.reviewed_approvals,tct_newsroom_private.draft_revisions,tct_newsroom_private.draft_heads,tct_newsroom_private.active,tct_newsroom_private.events,tct_newsroom_private.media_assets")
            c.execute("update tct_newsroom_private.head set sequence=0,digest=repeat('0',64),bytes=0")
            c.execute("delete from storage.objects")
            c.execute("insert into storage.objects values('other-bucket','existing', '{}')")
            c.execute("delete from tct_newsroom_private.media_backend")
            c.execute("delete from tct_newsroom_private.editor_backend")
            c.execute("insert into tct_newsroom_private.editor_backend values(true,true,%s,%s)",(sha(KEY.encode()),GENERATION))
    def enable(self,quota=512*1024*1024):
        with db() as c:c.execute("insert into tct_newsroom_private.media_backend values(true,%s,true,%s)",(MACHINE,quota))
    def reserve(self,c,digest=None):
        i=self.identity
        return rpc(c,"media_reserve",digest or i["digest"],"photo.png",i["mime"],i["w"],i["h"],i["size"],i["pd"],i["ps"])
    def insert_objects(self,a):
        with role("authenticated",MACHINE) as c:
            for key,size in ((a["original_key"],a["size"]),(a["preview_key"],a["preview_size"])):
                c.execute("insert into storage.objects values(%s,%s,%s)",(BUCKET,key,Jsonb({"size":size})))
    def save(self,c,payload=None,rev=0):
        e=self.media_event
        return rpc(c,"draft_save",e["slug"],e["publication_id"],e["source_digest"],rev,Jsonb(payload or self.payload))
    def reviewed(self,c,event=None,mode="bunny_verified",source=None):
        e=event or self.media_event;raw=canonical_json(e)
        return rpc(c,"reviewed_append_v2",e["previous"],raw,sha(raw.encode()),e["slug"],e["saved_revision"],
                   e["source_digest"],e["stage_digest"],source or self.source_stage_digest,mode)
    def test_bucket_permissions_reservation_and_finalize(self):
        with role("authenticated",PUBLISHER) as c:
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):rpc(c,"media_access")
        self.enable()
        with role("authenticated",EDITOR) as c:
            a=self.reserve(c);self.assertFalse(a["ready"])
            self.assertEqual(rpc(c,"media_list",""),[])
            self.assertIsNone(rpc(c,"media_read",a["digest"]))
            with self.assertRaises(psycopg.errors.InvalidParameterValue):rpc(c,"media_finalize",a["digest"],a["preview_digest"])
            with self.assertRaises(psycopg.errors.InvalidParameterValue):self.save(c)
        with role("authenticated",READER) as c:
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):self.reserve(c)
        for name,uid in (("anon",None),("authenticated",MEMBER),("authenticated",EDITOR),("authenticated",PUBLISHER)):
            with role(name,uid) as c:
                self.assertEqual(c.execute("select count(*) from storage.objects where bucket_id=%s",(BUCKET,)).fetchone()[0],0)
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    c.execute("insert into storage.objects values(%s,%s,'{}')",(BUCKET,a["original_key"]))
        with role("authenticated",MACHINE) as c:
            self.assertTrue(c.execute("select public.tct_newsroom_media_machine()").fetchone()[0])
            self.assertEqual(c.execute("select count(*) from storage.objects where bucket_id='other-bucket'").fetchone()[0],0)
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):c.execute("insert into storage.objects values(%s,'unreserved','{}')",(BUCKET,))
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):rpc(c,"media_list","")
        self.insert_objects(a)
        with role("authenticated",MACHINE) as c:
            self.assertEqual(c.execute("select count(*) from storage.objects where bucket_id=%s",(BUCKET,)).fetchone()[0],2)
            self.assertEqual(c.execute("update storage.objects set metadata='{}' where bucket_id=%s",(BUCKET,)).rowcount,0)
            self.assertEqual(c.execute("delete from storage.objects where bucket_id=%s",(BUCKET,)).rowcount,0)
        with role("authenticated",EDITOR) as c:
            done=rpc(c,"media_finalize",a["digest"],a["preview_digest"]);self.assertTrue(done["ready"])
            self.assertEqual(self.reserve(c)["digest"],done["digest"])
            self.assertEqual(self.save(c)["revision"],1)
        # Even after actual metadata exists, regular accounts must not read blobs.
        with role("authenticated",PUBLISHER) as c:
            self.assertEqual(c.execute("select count(*) from storage.objects where bucket_id=%s",(BUCKET,)).fetchone()[0],0)
        with role("authenticated",READER) as c:
            self.assertEqual(rpc(c,"media_read",a["digest"])["digest"],a["digest"])
        with db() as c:c.execute("update tct_newsroom_private.media_backend set enabled=false")
        with role("authenticated",MACHINE) as c:
            self.assertFalse(c.execute("select public.tct_newsroom_media_machine()").fetchone()[0])
            self.assertEqual(c.execute("select count(*) from storage.objects").fetchone()[0],0)
    def test_quota_counts_pending_and_reuses_identity(self):
        i=self.identity;self.enable(i["size"]+i["ps"])
        with role("authenticated",EDITOR) as c:
            a=self.reserve(c);self.assertEqual(self.reserve(c)["digest"],a["digest"])
            with self.assertRaises(psycopg.errors.ProgramLimitExceeded):self.reserve(c,"f"*64)
    def test_delivery_binding_requires_ready_draft_and_verified_receipt(self):
        self.enable()
        with role("authenticated",EDITOR) as c:a=self.reserve(c)
        self.insert_objects(a)
        with role("authenticated",EDITOR) as c:rpc(c,"media_finalize",a["digest"],a["preview_digest"]);self.save(c)
        with role("authenticated",PUBLISHER) as c:
            e=self.media_event;raw=canonical_json(e)
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                rpc(c,"reviewed_append",e["previous"],raw,sha(raw.encode()),e["slug"],e["saved_revision"],e["source_digest"],e["stage_digest"])
            with self.assertRaises(psycopg.errors.InvalidParameterValue):self.reviewed(c,self.simulated)
            with self.assertRaises(psycopg.errors.InvalidParameterValue):self.reviewed(c,mode="none",source=e["stage_digest"])
            with self.assertRaises(psycopg.errors.InvalidParameterValue):self.reviewed(c,source=e["stage_digest"])
            result=self.reviewed(c);self.assertEqual(result["status"],"committed")
            self.assertEqual(self.reviewed(c)["status"],"already_committed")
        with db() as c:
            row=c.execute("select stage_digest,source_stage_digest,delivery_mode from tct_newsroom_private.reviewed_approvals").fetchone()
            self.assertEqual(row,(self.media_event["stage_digest"],self.source_stage_digest,"bunny_verified"))
    def test_copy_approval_retains_existing_phase15_behavior(self):
        # Copy-only approvals must work with media backend disabled.
        f=test_stage_copy.CopyTests();f.setUp()
        try:
            f.save(rich="<p>Copy remains independent of media.</p>");f.stage()
            row=ui.latest(f.f.db,f.slug);payload={k:row[k] for k in PAYLOAD}
            with contextlib.closing(connect(f.f.base/"media-copy.sqlite3",create=True)) as ledger:
                event=approve(ledger,f.dest,GENESIS,stage_hash(f.dest));event.pop("id")
            with role("authenticated",EDITOR) as c:
                rpc(c,"draft_save",event["slug"],event["publication_id"],event["source_digest"],0,Jsonb(payload))
            with role("authenticated",PUBLISHER) as c:
                self.assertEqual(self.reviewed(c,event,mode="none",source=event["stage_digest"])["status"],"committed")
        finally:f.tearDown()

if __name__=="__main__":unittest.main()
