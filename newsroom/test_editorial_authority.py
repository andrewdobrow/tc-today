import json
from pathlib import Path
import shutil
import unittest
import test_stage_copy
import test_stage_publish
from content_contract import ArticlePage
from editorial_authority import (connect,stage_hash,approve,release,replay,state,verify_replay,GENESIS)
from newsroom import FIELDS,connect as editor_connect,import_archive,get_article,save_draft
from stage_publish import stage_revision
from stage_copy import CONTENT_LEDGER

class AuthorityTests(unittest.TestCase):
    def setUp(self):
        self.f=test_stage_copy.CopyTests()
        self.f.setUp();self.root=self.f.root;self.slug=self.f.slug
        self.base=self.f.f.base;self.ledger=self.base/"authority.sqlite3"
        self.f.save(rich='<p>Durable <strong>approved</strong> body.</p><h2>Detail</h2><p>Second paragraph.</p>')
        self.f.stage();self.stage=self.f.dest
        self.db=connect(self.ledger,create=True)
    def tearDown(self):
        self.db.close();self.f.tearDown()
    def approve(self):
        return approve(self.db,self.stage,GENESIS,stage_hash(self.stage))
    def copy_source(self,name):
        p=self.base/name;shutil.copytree(self.root,p);return p
    def overlay(self,output,source):
        for r in verify_replay(output)["files"]:
            path=source/r["path"];path.write_bytes((output/"rendered"/r["path"]).read_bytes())

    def test_restart_replay_and_idempotence(self):
        approval=self.approve()
        self.db.close();self.db=connect(self.ledger)
        head,active,_=state(self.db);self.assertEqual(head,approval["id"])
        before=self.f.f.tree()
        out=self.base/"replay";m=replay(self.root,self.db,out)
        self.assertEqual(len(m["approvals"]),1);self.assertEqual(self.f.f.tree(),before)
        self.assertEqual(verify_replay(out),m)
        self.assertEqual({f["path"] for f in m["files"]},{f["path"] for f in json.loads((self.stage/"manifest.json").read_bytes())["files"]})
        source=self.copy_source("regenerated")
        self.overlay(out,source)
        second=replay(source,self.db,self.base/"second")
        self.assertEqual(second["files"],[])
        # Engine rolls RSS and a display card back, not the canonical article.
        for rel in ("feed.xml","index.html"):
            (source/rel).write_bytes((self.root/rel).read_bytes())
        mixed=replay(source,self.db,self.base/"mixed")
        self.assertEqual({f["path"] for f in mixed["files"]},{"feed.xml","index.html"})

    def test_manual_replay_same_headline_does_not_modify_other_publication(self):
        approval=self.approve()
        source=self.copy_source("same-headline")
        rows=json.loads((source/"archive.json").read_text())
        other=rows[1]
        other["headline"]=approval["locks"]["headline"]["desired"]
        other["teaser"]="Distinct report"
        (source/"archive.json").write_text(json.dumps(rows))
        doc=json.loads((source/"data.json").read_text())
        card={"headline":other["headline"],"teaser":other["teaser"],"image_url":other["image_url"],
              "published":other["first_published"],"slug":other["slug"],"publication_id":other["publication_id"]}
        doc["front_page"]["cards"].append(card)
        (source/"data.json").write_text(json.dumps(doc))
        out=self.base/"same-headline-replay"
        replay(source,self.db,out)
        written=json.loads((out/"rendered/archive.json").read_text())
        self.assertEqual(written[1],other)
        self.assertEqual(written[0]["headline"],other["headline"])
        self.assertEqual(json.loads((out/"rendered/data.json").read_text())["front_page"]["cards"],[card])

    def test_material_change_holds_all_outputs(self):
        self.approve()
        source=self.copy_source("later")
        rows=json.loads((source/"archive.json").read_bytes())
        rows[0]["canonical_last_material_update_at"]="2026-12-23T13:00:00Z"
        (source/"archive.json").write_text(json.dumps(rows))
        with self.assertRaisesRegex(ValueError,"Material reporting"):
            replay(source,self.db,self.base/"conflict")
        self.assertFalse((self.base/"conflict").exists())

    def test_independent_body_conflict_not_overwritten(self):
        self.approve();source=self.copy_source("later")
        p=source/"articles"/(self.slug+".html")
        p.write_text(p.read_text().replace("Opening","New reporting"))
        with self.assertRaisesRegex(ValueError,"Conflicting generated article body"):
            replay(source,self.db,self.base/"conflict")
        self.assertFalse((self.base/"conflict").exists())

    def test_stale_or_duplicate_approval_and_release(self):
        with self.assertRaisesRegex(ValueError,"confirmation"):
            approve(self.db,self.stage,GENESIS,"bad")
        e=self.approve()
        with self.assertRaisesRegex(ValueError,"ledger changed"):
            approve(self.db,self.stage,GENESIS,stage_hash(self.stage))
        with self.assertRaisesRegex(ValueError,"already approved"):
            approve(self.db,self.stage,e["id"],stage_hash(self.stage))
        release(self.db,e["publication_id"],e["id"],e["id"])
        head,active,events=state(self.db)
        self.assertEqual(len(events),2);self.assertFalse(active)
        self.assertEqual(replay(self.root,self.db,self.base/"released")["files"],[])

    def test_corrupt_chain_detected(self):
        self.approve()
        self.db.execute("UPDATE events SET event='{}' WHERE seq=1");self.db.commit()
        with self.assertRaisesRegex(ValueError,"chain is corrupt"):
            state(self.db)

    def test_new_followup_not_touched(self):
        self.approve();source=self.copy_source("followup")
        rows=json.loads((source/"archive.json").read_bytes())
        from test_content_contract import row,page
        follow=row("2026-12-23-follow-up","publication:followup",related_parent_slug=self.slug)
        follow["headline"]="Later reporting";rows.append(follow)
        (source/"archive.json").write_text(json.dumps(rows))
        p=source/"articles"/(follow["slug"]+".html");p.write_text(page(follow))
        result=replay(source,self.db,self.base/"followup-replay")
        archive=json.loads((self.base/"followup-replay/rendered/archive.json").read_bytes())
        self.assertEqual(archive[-1],follow)
        self.assertNotIn("articles/"+follow["slug"]+".html",{x["path"] for x in result["files"]})

    def test_retirement_never_recovers(self):
        self.approve();source=self.copy_source("retired")
        (source/"data/custom-retirements.json").write_text(json.dumps({"slugs":[{"slug":self.slug}],"headlines":[]}))
        with self.assertRaisesRegex(ValueError,"redirected or retired"):
            replay(source,self.db,self.base/"retirement")

    def test_second_approval_retains_earlier_locks(self):
        e=self.approve();source=self.copy_source("approved")
        first=self.base/"first";replay(source,self.db,first);self.overlay(first,source)
        # Build an independent saved phase-two draft from the approved source.
        edb=editor_connect(self.base/"second-editor.sqlite3");import_archive(edb,source)
        article=get_article(edb,self.slug);v={k:article[k] for k in FIELDS};v["headline"]="Second approved headline"
        save_draft(edb,self.slug,0,article["digest"],v)
        from content_contract import connect as audit_connect,audit
        ap=self.base/"second-audit.sqlite3";adb=audit_connect(ap);audit(source,adb);adb.close()
        dest=self.base/"next-stage";stage_revision(edb,source,ap,self.slug,1,dest);edb.close()
        second=approve(self.db,dest,e["id"],stage_hash(dest))
        self.assertEqual(second["locks"]["headline"]["desired"],"Second approved headline")
        self.assertIn("body_html",second["locks"]);self.assertIn("teaser",second["locks"])
        out=self.base/"rereplay";replay(self.root,self.db,out)
        target=(out/"rendered/articles"/(self.slug+".html")).read_text()
        self.assertIn("Second approved headline",target);self.assertIn("Durable <strong>approved</strong> body.",target)

class GalleryAuthorityTests(unittest.TestCase):
    def setUp(self):
        self.f=test_stage_publish.StageTests();self.f.setUp()
        self.db=connect(self.f.base/"authority.sqlite3",create=True)
    def tearDown(self):self.db.close();self.f.tearDown()

    def test_retained_gallery_survives_regeneration(self):
        photos=self.f.make_gallery(sponsor=True)
        self.f.gallery_draft([photos[0],photos[2],photos[1]])
        self.f.stage()
        stage=self.f.base/"stage"
        e=approve(self.db,stage,GENESIS,stage_hash(stage))
        self.assertEqual(set(e["locks"]),{"carousel_images","hero_html"})
        out=self.f.base/"replay";m=replay(self.f.root,self.db,out)
        self.assertEqual({r["path"] for r in m["files"]},{"archive.json","articles/"+self.f.slug+".html"})
        row=json.loads((out/"rendered/archive.json").read_bytes())[0]
        self.assertEqual(row["carousel_images"],[photos[0],photos[2],photos[1]])
        self.assertEqual(row["image_url"],self.f.r["image_url"])

    def test_unpublished_media_cannot_be_approved(self):
        self.f.stage()
        stage=self.f.base/"stage"
        with self.assertRaisesRegex(ValueError,"immutable delivery"):
            approve(self.db,stage,GENESIS,stage_hash(stage))
