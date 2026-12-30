"""Creation release projection tests; never deploy or contact shared storage."""
from datetime import datetime
from email.utils import format_datetime
import json
import os
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

import creation_authority as authority
import creation_projection as projection
import first_publication as first
from test_first_publication import saved, NOW, ROOT, reference_article

HEAD="1"*64
GENERATION="2"*40
SITE="https://treasurecoast.today"


def material_event(record,stamp,proof,head=HEAD,active=None):
    import new_article
    slug=new_article.proposed_slug(record["payload"])
    result={"slug":slug,"publication_id":"publication:"+first.sha(slug.encode())[:24],
            "material":{"photos":[dict(json.loads(record["payload"]["carousel_json"])[0],url=proof["url"])],
                        "proofs":[proof],"receipts":[]}}
    return authority.event(record,result,head,1,GENERATION,stamp,active or {})


class CreationContract(unittest.TestCase):
    def sample(self):
        record=saved()
        url=json.loads(record["payload"]["carousel_json"])[0]["url"]
        return material_event(record,NOW,{"url":url,"size":20,"digest":"a"*64})

    def test_canonical_proof_and_frozen_approval(self):
        e=self.sample()
        self.assertEqual(authority.validate(e),e)
        for field,value in (("slug","wrong"),("source_digest","f"*64),("saved_revision",2),
                            ("draft_id","invalid"),("proofs",[])):
            bad=dict(e,**{field:value});bad["stage_digest"]=authority.digest(authority.spec(bad))
            if field=="saved_revision":
                # The saved revision is bound by the event digest; modifying it
                # without the original ledger event digest must fail.
                bad["stage_digest"]=e["stage_digest"]
            with self.assertRaises(ValueError):authority.validate(bad)

    def test_duplicate_identity_refused(self):
        e=self.sample()
        with self.assertRaisesRegex(ValueError,"already reserved"):
            authority.validate(e,active={e["publication_id"]:e})


    def test_manual_same_headline_distinct_identity_is_allowed(self):
        from datetime import timedelta
        first_event=self.sample()
        active={first_event["publication_id"]:dict(first_event,id=authority.digest(first_event))}
        later=NOW+timedelta(days=1)
        draft=saved(publish_on=later.date().isoformat())
        draft["id"]="22345678-1234-4234-8234-123456789abc"
        proof=first_event["proofs"][0]
        second=material_event(draft,later,proof,active=active)
        self.assertEqual(second["draft"]["headline"],first_event["draft"]["headline"])
        self.assertNotEqual(second["slug"],first_event["slug"])
        self.assertNotEqual(second["publication_id"],first_event["publication_id"])
        # An ordinary approved headline neither reserves a route nor owns the story.
        active["historic"]={"kind":"approve","publication_id":"historic","slug":"older",
                            "locks":{"headline":{"desired":second["draft"]["headline"].upper()}}}
        self.assertEqual(authority.validate(second,active=active),second)
        # Same slug is still forbidden even with a different draft UUID.
        draft["payload"]["publish_on"]=NOW.date().isoformat()
        with self.assertRaisesRegex(ValueError,"already reserved"):
            material_event(draft,NOW,proof,active=active)

    def test_private_ledger_and_queue_are_compatible_with_old_approvals(self):
        from editorial_authority import GENESIS,connect,state,release,append
        from remote_authority import mirror,RemoteError
        from staging_publication import review_queue
        from cms_cloudflare_publish import staging_approvals
        from contextlib import closing
        old={"version":1,"kind":"approve","sequence":1,"previous":GENESIS,"prior_approval":None,
             "publication_id":"historic","slug":"old-story","stage_digest":"b"*64,"source_digest":"c"*64,
             "locks":{"headline":{"accepted":["Old","Revised"],"desired":"Revised"}},"receipts":[]}
        old_id=first.sha(first.canonical_json(old).encode())
        e=self.sample();e.update(sequence=2,previous=old_id)
        ident=first.sha(first.canonical_json(e).encode())
        snapshot={"version":1,"sequence":2,"head":ident,"events":[
            {"seq":1,"event_json":first.canonical_json(old),"digest":old_id},
            {"seq":2,"event_json":first.canonical_json(e),"digest":ident}]}
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(RemoteError):
                with mirror(snapshot,tmp):pass
            with mirror(snapshot,tmp,private_staging=True) as (path,head),closing(connect(path,create=True)) as db:
                self.assertEqual(head,ident);_,active,events=state(db)
                self.assertEqual(len(active),2)
                slugs,galleries=staging_approvals(active)
                self.assertIn(e["slug"],slugs);self.assertEqual(galleries[e["slug"]]["photos"],e["photos"])
                with self.assertRaises(ValueError):release(db,e["publication_id"],head,ident)
                release1={"status":"verified","active_version":"version","ledger_head":old_id,"approved_articles":1}
                pending,retained=review_queue(active,events,[(1,None,release1)],"version")
                self.assertEqual(pending[0]["draft_id"],e["draft_id"])
                self.assertEqual(retained[0]["slug"],"old-story")
                release2={**release1,"ledger_head":ident,"approved_articles":2}
                pending,retained=review_queue(active,events,[(2,None,release2)],"version")
                self.assertFalse(pending);self.assertEqual(len(retained),2)

    def test_article_lifecycle_preserves_identity_and_rejects_reuse(self):
        from datetime import timedelta
        from editorial_authority import GENESIS,connect,state,append
        from remote_authority import mirror,RemoteError
        from staging_publication import review_queue
        from contextlib import closing
        import new_article as new
        e=self.sample();e["previous"]=GENESIS
        first_id=authority.digest(e)
        prior=dict(e,id=first_id)
        active={e["publication_id"]:prior}
        record=authority.payload_record(e)
        record.update(revision=2,approved={"revision":1,"slug":e["slug"],"digest":first_id})
        record["payload"]=dict(record["payload"],headline="A corrected headline on a later day")
        self.assertEqual(new.reserved_route(new.record(record,record["id"])),e["slug"])
        self.assertFalse(new.current(record))
        result={"slug":e["slug"],"publication_id":e["publication_id"],
                "material":{k:e[k] for k in ("photos","proofs","receipts")}}
        edited=authority.event(record,result,first_id,2,GENERATION,NOW+timedelta(days=2),active)
        self.assertEqual(authority.first_stamp(edited),e["approved_at"])
        edited_id=authority.digest(edited)
        active={e["publication_id"]:dict(edited,id=edited_id)}
        record["approved"]={"revision":2,"slug":e["slug"],"digest":edited_id}
        withdrawn=authority.withdrawal(record,edited_id,3,GENERATION,NOW+timedelta(days=2),active)
        with tempfile.TemporaryDirectory() as tmp:
            with closing(connect(Path(tmp)/"ledger.sqlite",create=True)) as db:
                append(db,e);append(db,edited)
                head,live,events=state(db)
                self.assertEqual(live[e["publication_id"]]["draft"]["headline"],record["payload"]["headline"])
                deployed={"status":"verified","active_version":"version","ledger_head":first_id,"approved_articles":1}
                pending,_=review_queue(live,events,[(1,None,deployed)],"version")
                self.assertEqual(pending[0]["status"],"revised")
                append(db,withdrawn)
                head,live,events=state(db)
                self.assertFalse(live)
                pending,_=review_queue(live,events,[(1,None,deployed)],"version")
                self.assertEqual(pending[0]["status"],"withdrawn")
                recreated=dict(e,previous=head,sequence=4)
                append(db,recreated)
                with self.assertRaises(ValueError):state(db)
        raw=[{"seq":i+1,"event_json":first.canonical_json(x),"digest":authority.digest(x)}
             for i,x in enumerate((e,edited,withdrawn))]
        snapshot={"version":1,"sequence":3,"head":raw[-1]["digest"],"events":raw}
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(RemoteError):
                with mirror(snapshot,tmp):pass
            with mirror(snapshot,tmp,private_staging=True) as (path,_),closing(connect(path)) as db:
                self.assertFalse(state(db)[1])

    def test_preserve_existing_feed_items_and_photo_authority(self):
        def rss(slug,photo,title):
            xml='<rss xmlns:media="http://search.yahoo.com/mrss/"><channel><lastBuildDate>today</lastBuildDate><item><title>'+title+'</title><guid>'+SITE+'/articles/'+slug+'.html</guid><media:content url="'+photo+'"/></item></channel></rss>'
            proof={"article_url":SITE+"/articles/"+slug+".html","image_url":photo}
            return xml,{"generated_at":"today","item_count":1,"items":[proof]}
        old,a=rss("old",SITE+"/images/old.webp","Old")
        new,b=rss("new",SITE+"/images/new.webp","New")
        merged,report=projection.merge_rss(old,new,a,b)
        self.assertIn(old[old.index("<item>"):old.index("</item>")+7],merged)
        self.assertEqual([x["article_url"] for x in report["items"]],[SITE+"/articles/new.html",SITE+"/articles/old.html"])
        with self.assertRaises(ValueError):projection.merge_rss(old,new,a,a)
        with self.assertRaises(ValueError):projection.merge_rss(old,old,a,a)

    def test_sitemap_additive_only(self):
        old='<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>old</loc></url></urlset>'
        new=old.replace("old","new")
        f=lambda text:projection.append_xml(old,text,item_pattern=r"<url>.*?</url>",closing="</urlset>",key=lambda n:n.findtext(projection.NS+"loc"))
        self.assertIn("<url><loc>old</loc></url>",f(new))
        self.assertIn("<url><loc>new</loc></url>",f(new))
        with self.assertRaises(ValueError):f(old)

    def test_data_chronology_not_weekday_order(self):
        from datetime import timedelta
        from tct_engine.top_news_app_feed import build_top_news_app_feed
        def row(slug,dt):
            return {"slug":slug,"publication_id":"publication:"+slug,"headline":slug,"teaser":"Teaser","body":"Body","first_published":format_datetime(dt),
                    "category_key":"business","county_keys":["martin"],"category_label":"Business","image_url":SITE+"/images/a.webp",
                    "date":dt.date().isoformat(),"ranking_eligible":True}
        old=row("older",NOW-timedelta(days=1));new=row("newer",NOW)
        doc={"front_page":{"hero":"KEEP"},"categories":[{"key":"business","cards":[]},{"key":"martin","cards":[]}]}
        app={"hero":{"slug":"keep"},"top_stories":[],"more_news":[{"slug":"previous"}]}
        keep=row("keep",NOW);previous=row("previous",NOW)
        builder=lambda **kw:build_top_news_app_feed(**kw,now=NOW)
        doc,app=projection.project_data(doc,app,[old,new],[old,new,keep,previous],builder)
        self.assertEqual([x["slug"] for x in app["more_news"]],["newer","older","previous"])
        self.assertEqual(doc["front_page"],{"hero":"KEEP"})
        self.assertEqual([x["headline"] for x in doc["categories"][0]["cards"]],["newer","older"])
        self.assertEqual([x["publication_id"] for x in doc["categories"][0]["cards"]],["publication:newer","publication:older"])



class FixtureCreationIntegration(unittest.TestCase):
    def setUp(self):
        from test_first_publication import RehearsalTests, ENGINE
        import shutil
        RehearsalTests.setUp(self)
        # Actual audience, design and app helpers, small engine interface fixture.
        shutil.copyfile(ROOT/"scripts/apply_design_v8.py", self.root/"scripts/apply_design_v8.py")
        (self.root/"tct_engine").mkdir()
        shutil.copyfile(ROOT/"tct_engine/top_news_app_feed.py",self.root/"tct_engine/top_news_app_feed.py")
        home='<html data-tct-design="v8"><head>'+''.join('<link rel="stylesheet" href="/'+x+'">' for x in
                ("style.css","nav.css","tct-v8.css","tct-fixes.css"))+'</head><body><header class="site-masthead">TCT</header><main><div class="latest-list"><a>old</a></div><a class="latest-more">More</a><div class="articles-grid" id="articlesGrid"></div></main><footer>TCT</footer><script src="/main.js"></script></body></html>'
        from scripts import apply_design_v8 as design
        for name in design.SHARED_STACK:
            if '/'+name+'"' not in home:home=home.replace("</head>",'<link rel="stylesheet" href="/'+name+'"></head>')
        (self.root/"index.html").write_text(home)
        (self.root/"about.html").write_text(home)
        # Real discovery requires 3 canonical stories to establish a county hub.
        self.old=[{"slug":"old-"+str(i),"headline":"Stuart past article "+str(i),"teaser":"Stuart reporting",
                   "category_key":"martin","category_label":"Martin County","ranking_eligible":True,
                   "county_keys":["martin"],"date":NOW.date().isoformat(),"first_published":format_datetime(NOW),
                   "image_url":SITE+"/images/rehearsal.webp"} for i in range(2)]
        (self.root/"archive.json").write_text(json.dumps(self.old))
        for row in self.old:
            (self.root/"articles"/(row["slug"]+".html")).write_text(reference_article(row["slug"]))
        for d in ("martin","stuart"):
            (self.root/d).mkdir();(self.root/d/"index.html").write_text(home)
        (self.root/"archive.html").write_text(home)
        (self.root/"data/story-index.json").write_text(json.dumps({"stories":{r["slug"]:{"url":"/articles/"+r["slug"]+".html"} for r in self.old}}))
        (self.root/"data.json").write_text(json.dumps({"front_page":{"hero":"KEEP"},"categories":[{"key":"business","cards":[]},{"key":"martin","cards":[]}]}))
        (self.root/"data/top-news-app-feed.json").write_text(json.dumps({"hero":{"slug":"old-0"},"top_stories":[],"more_news":[{"slug":"old-1"}]}))
        old=self.old[0];url=projection.route(old);img=old["image_url"]
        (self.root/"feed.xml").write_text('<rss xmlns:media="http://search.yahoo.com/mrss/"><channel><lastBuildDate>old</lastBuildDate><item><guid>'+url+'</guid><media:content url="'+img+'"/></item></channel></rss>')
        (self.root/"data/rss-social-image-authority.json").write_text(json.dumps({"generated_at":"old","items":[{"article_url":url,"image_url":img}]}))
        for name in ("sitemap.xml","news-sitemap.xml"):
            (self.root/name).write_text('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>'+url+'</loc></url></urlset>')
        fixture=ENGINE+"""
_old_rss=render_rss_feed
def render_rss_feed(a,b):
    result=_old_rss(a,b).replace("<channel>","<channel><lastBuildDate>new</lastBuildDate>")
    row=json.loads((OUTPUT_DIR/"archive.json").read_text())[0]
    (OUTPUT_DIR/"data/rss-social-image-authority.json").write_text(json.dumps({"generated_at":"new","items":[{"article_url":SITE+"/articles/"+row["slug"]+".html","image_url":row["image_url"]}]}))
    return result
def _select_latest_news_entries(rows,limit=5):
    return list(reversed(rows))[:limit]
def _latest_news_display_timestamp(row,archive):return row["date"]
def _parse_any_datetime(value):return parsedate_to_datetime(value)
def update_news_sitemap(rows):return update_sitemap(rows)
"""
        (self.root/"scripts/generate.py").write_text(fixture)
    def test_projection_preserves_source_and_adds_discovery(self):
        photo=SITE+"/images/rehearsal.webp"
        e=material_event(saved(photo),NOW,first.local_photo(self.root,photo))
        before={str(p.relative_to(self.root)):first.sha(p.read_bytes()) for p in self.root.rglob("*") if p.is_file()}
        work=self.runtime/"projection"
        files=projection.prepare(self.root,work,[e])
        names={item["path"] for item in files}
        self.assertTrue({"articles/"+e["slug"]+".html","martin/index.html","stuart/index.html","feed.xml","archive.json"}<=names)
        self.assertEqual(json.loads((work/"rendered/archive.json").read_text())[1:],self.old)
        page=(work/"rendered"/"articles"/(e["slug"]+".html")).read_text()
        self.assertNotIn('class="article-banner-slot',page)
        self.assertNotIn("Get first month for $1",page)
        self.assertNotIn("Old newsletter",page)
        self.assertIn("One-time contribution",page)
        self.assertIn('data-uid="30e15672d3"',page)
        self.assertIn("footer-donation-ask",page)
        self.assertIn("data-tct-headline-fit",page)
        self.assertIn("TCT_BREADCRUMB_START",page)
        self.assertIn("preferred-source-card",page)
        self.assertIn("tct-read-next",page)
        self.assertIn("Read <strong>more</strong>",page)

        self.assertEqual(before,{str(p.relative_to(self.root)):first.sha(p.read_bytes()) for p in self.root.rglob("*") if p.is_file()})



    def test_corrected_creation_projection_preserves_original_publication(self):
        from datetime import timedelta
        photo=SITE+"/images/rehearsal.webp"
        original=material_event(saved(photo),NOW,first.local_photo(self.root,photo))
        ident=authority.digest(original)
        record=authority.payload_record(original)
        record.update(revision=2,approved={"revision":1,"slug":original["slug"],"digest":ident})
        record["payload"]=dict(record["payload"],headline="Corrected news headline")
        result={"slug":original["slug"],"publication_id":original["publication_id"],
                "material":{k:original[k] for k in ("photos","proofs","receipts")}}
        revision=authority.event(record,result,ident,2,GENERATION,NOW+timedelta(days=1),
                                 {original["publication_id"]:dict(original,id=ident)})
        work=self.runtime/"corrected"
        projection.prepare(self.root,work,[revision])
        rows=json.loads((work/"rendered/archive.json").read_text())
        row=rows[0]
        self.assertEqual(row["headline"],"Corrected news headline")
        self.assertEqual(row["slug"],original["slug"])
        self.assertEqual(row["publication_id"],original["publication_id"])
        self.assertEqual(row["first_published"],format_datetime(NOW))
        self.assertEqual(len(rows),len(self.old)+1)
        self.assertEqual(rows[1:],self.old)
        feed=ET.fromstring((work/"rendered/feed.xml").read_text())
        self.assertEqual(feed.findtext("./channel/item/title"),"Corrected news headline")
        self.assertEqual(feed.findtext("./channel/item/guid"),SITE+"/articles/"+original["slug"]+".html")

    def test_git_candidate_creation_preserves_prior_edit_and_exact_delta(self):
        from cms_cloudflare_publish import commit_creations
        import hosted_staging as stage
        stage.git(self.root,"init","-q","--initial-branch=staging")
        stage.git(self.root,"add","-f","--",".")
        stage.git(self.root,"commit","-qm","Frozen fixture")
        base=stage.git(self.root,"rev-parse","HEAD")
        rel="data/story-index.json"
        doc=json.loads((self.root/rel).read_text());doc["stories"]["old-0"]["headline"]="Existing approved headline"
        (self.root/rel).write_text(json.dumps(doc))
        stage.git(self.root,"add","--",rel)
        stage.git(self.root,"commit","-qm","Existing approved change")
        prior=stage.git(self.root,"rev-parse","HEAD")
        photo=SITE+"/images/rehearsal.webp"
        event=material_event(saved(photo),NOW,first.local_photo(self.root,photo))
        commit,tree,manifest=commit_creations(self.root,self.runtime,base,prior,{"files":[{"path":rel}]},[event])
        self.assertEqual(stage.git(self.root,"rev-parse","HEAD"),commit)
        self.assertEqual(stage.git(self.root,"rev-parse","HEAD^{tree}"),tree)
        self.assertEqual(set(stage.git(self.root,"diff","--name-only",base,commit).splitlines()),{x["path"] for x in manifest["files"]})
        self.assertEqual(json.loads((self.root/rel).read_text())["stories"]["old-0"]["headline"],"Existing approved headline")
        self.assertFalse(stage.git(self.root,"status","--porcelain"))


class RealCreationIntegration(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("TCT_RUN_ENGINE_REHEARSAL")=="1",
                         "opt-in full frozen checkout and installed engine dependencies required")
    def test_full_creation_projection(self):
        archive=json.loads((ROOT/"archive.json").read_text(encoding="utf-8"))
        proof=None
        for row in reversed(archive):
            try:proof=first.local_photo(ROOT,row.get("image_url") or "")
            except (ValueError,OSError):continue
            break
        self.assertIsNotNone(proof,"Need a real frozen local image")
        now=datetime.now(ZoneInfo("America/New_York")).replace(microsecond=0)
        record=saved(proof["url"],headline="Stuart TCT unpublished release rehearsal fixture",publish_on=now.date().isoformat())
        def digest_surfaces():
            return {str(p.relative_to(ROOT)):first.sha(p.read_bytes())
                    for p in (ROOT/rel for rel in projection.REQUIRED) if p.is_file()}
        baseline=digest_surfaces()
        with tempfile.TemporaryDirectory() as tmp:
            with tempfile.TemporaryDirectory(dir=tmp) as rehearsal:
                evidence=first.prepare(ROOT,record,rehearsal,now=now,include_material=True)
            e=authority.event(record,evidence,HEAD,1,GENERATION,now,{})
            work=Path(tmp)/"projection"
            files=projection.prepare(ROOT,work,[e])
            paths={item["path"] for item in files}
            article="articles/"+e["slug"]+".html"
            self.assertIn(article,paths);self.assertFalse((ROOT/article).exists())
            self.assertTrue({"archive.json","archive.html","feed.xml","index.html","data/story-index.json",
                             "martin/index.html","stuart/index.html","sitemap.xml","news-sitemap.xml"}<=paths)
            output=work/"rendered"
            page=(output/article).read_text()
            self.assertNotIn('class="article-banner-slot',page)
            self.assertIn('footer-donation-ask',page)
            self.assertIn('TCT_ARTICLE_READER_SUPPORT_START',page)
            self.assertIn('data-tct-headline-fit',page)
            self.assertIn('TCT_BREADCRUMB_START',page)
            rows=json.loads((output/"archive.json").read_text())
            self.assertEqual(rows[0]["slug"],e["slug"])
            self.assertEqual(rows[1:],archive)
            self.assertEqual(rows[0]["image_url"],proof["url"])
            self.assertIn(e["slug"],(output/"feed.xml").read_text())
            home=(output/"index.html").read_text()
            self.assertIn(e["slug"],home.split('<div class="latest-list">',1)[1].split('<a class="latest-more"',1)[0])
            app=json.loads((output/"data/top-news-app-feed.json").read_text())
            old_app=json.loads((ROOT/"data/top-news-app-feed.json").read_text())
            self.assertEqual(app["hero"],old_app["hero"]);self.assertEqual(app["top_stories"],old_app["top_stories"])
            self.assertIn({"slug":e["slug"]},app["more_news"])
            self.assertEqual(json.loads((output/"data/story-index.json").read_text())["stories"][e["slug"]]["url"],"/"+article)
            # Recheck a later-day correction against the unchanged original
            # route/date using the actual engine, not the fixture renderer.
            from datetime import timedelta
            ident=authority.digest(e)
            revised=dict(record,revision=2,payload=dict(record["payload"],headline="Stuart TCT corrected release rehearsal fixture"),
                         approved={"revision":1,"slug":e["slug"],"digest":ident})
            later=now+timedelta(days=1)
            with tempfile.TemporaryDirectory(dir=tmp) as rehearsal:
                evidence=first.prepare(ROOT,revised,rehearsal,now=later,identity=authority.identity(e),include_material=True)
            revision=authority.event(revised,evidence,ident,2,GENERATION,later,{e["publication_id"]:dict(e,id=ident)})
            revised_work=Path(tmp)/"revised"
            projection.prepare(ROOT,revised_work,[revision])
            revised_rows=json.loads((revised_work/"rendered/archive.json").read_text())
            self.assertEqual(revised_rows[0]["headline"],revised["payload"]["headline"])
            self.assertEqual(revised_rows[0]["publication_id"],rows[0]["publication_id"])
            self.assertEqual(revised_rows[0]["slug"],rows[0]["slug"])
            self.assertEqual(revised_rows[0]["first_published"],rows[0]["first_published"])
            self.assertEqual(revised_rows[1:],archive)
            self.assertEqual(baseline,digest_surfaces())
            print("TCT_FIRST_PUBLICATION_PROJECTION",json.dumps({"mode":"private-rehearsal-only","production_enabled":False,
                   "archive_before":len(archive),"archive_after":len(rows),"projected_files":len(files),"source_unchanged":True},sort_keys=True))


if __name__=="__main__":
    unittest.main()
