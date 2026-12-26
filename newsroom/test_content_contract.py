import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from content_contract import ArticlePage, SITE, audit, connect, report, canonical_json, sha, sponsored_render_check, AUDIT_POLICY_VERSION


def row(slug="2026-12-22-test", pub="publication:abc", **kw):
    return dict(slug=slug, publication_id=pub, canonical_slug=slug, canonical_publication_id=pub,
                editorial_story_id="story_1", headline="Test article", teaser="Teaser", date="2026-12-22",
                lastmod="2026-12-22", first_published="Tue, 22 Dec 2026 12:00:00 -0500",
                canonical_first_published_at="2026-12-22T17:00:00Z", category_key="martin",
                category_keys=["martin","crime"], county_keys=["martin"], ranking_eligible=True,
                image_url=SITE+"/images/a.webp", sponsored=False, **kw)


def page(r, body='<p>Opening <strong>bold</strong>.</p><div><h2>Details</h2><p>With <a href="/test">link</a>.</p></div>',
         image=None, sponsor=False, loader=False, modified="2026-12-22T17:03:00Z"):
    url=SITE+"/articles/"+r["slug"]+".html"
    image=image or r["image_url"]
    schema={"@type":"NewsArticle","headline":r["headline"],"datePublished":"2026-12-22T12:00:00-05:00",
            "dateModified":modified,"image":[image],"author":{"name":"Andrew Dobrow"}}
    return ('<!DOCTYPE html><html><head><link rel="canonical" href="'+url+'"><meta property="og:image" content="'+image+
            '"><meta name="twitter:image" content="'+image+'"><script type="application/ld+json">'+json.dumps(schema)+
            '</script>'+('<script data-tct-mediavine-src="//scripts.mediavine.com/tags/test.js" src="/member-ad-gate.js"></script>' if loader else "")+
            '</head><body><h1 class="article-headline">'+r["headline"]+'</h1><span class="article-byline'+
            (' article-sponsored-byline' if sponsor else '')+'">By Andrew</span><figure class="article-hero-image"><img src="'+image+'" alt="A photo"></figure>'+
            '<div class="article-body">'+body+'</div><p>Not article copy</p></body></html>')


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        (self.root/"articles").mkdir()
        (self.root/"data").mkdir()
        self.db=connect(":memory:")
        self.r=row()
        for path,value in {
            "data/canonical-redirects.json":{"redirects":[]},
            "data/custom-retirements.json":{"slugs":[],"headlines":[]},
            "data/article-image-overrides.json":{"overrides":{}},
            "data/editorial_story_registry.json":{"stories":{}},
            "data/editorial_state.json":{},
            "data.json":{"front_page":{"hero":{"headline":self.r["headline"],"image_url":self.r["image_url"]},"cards":[]}},
            "data/top-news-app-feed.json":{"hero":{"slug":self.r["slug"]},"top_stories":[],"more_news":[]},
            "data/rss-social-image-authority.json":{"items":[]},
            "custom_articles.json":[],
        }.items():
            self.write_json(path,value)
        (self.root/"feed.xml").write_text("<rss><channel></channel></rss>")
        (self.root/"sitemap.xml").write_text('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"/>')
        self.write_articles([self.r])

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def write_json(self,path,value):
        (self.root/path).write_text(json.dumps(value),encoding="utf-8")

    def write_articles(self,rows):
        self.write_json("archive.json",rows)
        for r in rows:
            (self.root/"articles"/(r["slug"]+".html")).write_text(page(r),encoding="utf-8")

    def codes(self,run):
        return {r["code"] for r in self.db.execute("SELECT code FROM audit_issues WHERE run_id=?",(run,))}

    def evidence(self,run,slug=None):
        r=self.db.execute("SELECT contract_json FROM article_observations WHERE run_id=? AND slug=?",
                          (run,slug or self.r["slug"])).fetchone()
        return json.loads(r[0])

    def tree_hashes(self):
        return {str(p.relative_to(self.root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in self.root.rglob("*") if p.is_file()}

    def test_exact_body_immutable_and_idempotent(self):
        before=self.tree_hashes()
        run=audit(self.root,self.db)
        e=self.evidence(run)
        exact=ArticlePage(page(self.r)).evidence()["body_html"]
        self.assertIn("<strong>bold</strong>",exact)
        self.assertIn("<div><h2>Details</h2>",exact)
        self.assertNotIn("Not article copy",exact)
        self.assertEqual(e["normalized"]["content"]["body_html"],exact)
        self.assertEqual(e["normalized"]["archive_row"],self.r)
        saved=self.db.execute("SELECT bytes FROM source_blobs WHERE digest=?",(e["page_digest"],)).fetchone()[0]
        self.assertEqual(saved,page(self.r).encode())
        self.assertEqual(report(self.db,run)["route_status"],{"candidate":1})
        self.assertEqual(report(self.db,run)["blocks"],0)
        second=audit(self.root,self.db)
        self.assertNotEqual(run,second)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM candidate_revisions").fetchone()[0],1)
        self.assertEqual(before,self.tree_hashes())

    def test_same_story_distinct_followup_and_original_date(self):
        original=self.r
        follow=row("2026-12-23-followup","publication:def",related_parent_slug=original["slug"],
                   related_parent_story_id=original["editorial_story_id"],publication_relationship="followup")
        self.write_articles([original,follow])
        run=audit(self.root,self.db)
        self.assertEqual(report(self.db,run)["route_status"],{"candidate":2})
        e=self.evidence(run,follow["slug"])["normalized"]
        self.assertEqual(e["publication"]["parent_slug"],original["slug"])
        self.assertEqual(e["publication"]["story_id"],original["editorial_story_id"])
        self.assertEqual(e["dates"]["first_published"],follow["first_published"])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM observed_identities").fetchone()[0],2)

    def test_identity_collision_no_rebind(self):
        audit(self.root,self.db)
        r=dict(self.r,publication_id="publication:new",canonical_publication_id="publication:new")
        self.write_articles([r])
        second=audit(self.root,self.db)
        self.assertIn("historical_identity_conflict",self.codes(second))
        self.assertEqual(self.db.execute("SELECT publication_id FROM observed_identities").fetchone()[0],self.r["publication_id"])
        self.assertEqual(report(self.db,second)["route_status"],{"blocked":1})

    def test_duplicate_id_and_slug(self):
        second=row("2026-12-22-other","publication:abc")
        self.write_articles([self.r,second,self.r])
        run=audit(self.root,self.db)
        self.assertIn("duplicate_archive_slug",self.codes(run))
        self.assertIn("duplicate_publication_id",self.codes(run))
        self.assertEqual(report(self.db,run)["route_status"],{"blocked":3})
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM observed_identities").fetchone()[0],0)

    def test_redirect_and_retirement_never_active(self):
        old=row("2026-12-01-redirect","publication:redirect")
        retired=row("2026-12-02-retired","publication:retired")
        self.write_articles([self.r,old,retired])
        self.write_json("data/canonical-redirects.json",{"redirects":[{"source_slug":old["slug"],"target_slug":self.r["slug"]}]})
        self.write_json("data/custom-retirements.json",{"slugs":[{"slug":retired["slug"],"action":"purge"}],"headlines":[]})
        run=audit(self.root,self.db)
        self.assertEqual(report(self.db,run)["route_status"],{"candidate":1,"redirect":1,"retired":1})
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM candidate_revisions").fetchone()[0],1)

    def test_media_variants_vs_editor_override(self):
        source=self.r["image_url"]
        hosted="https://images.treasurecoast.today/articles/a/abc.webp"
        self.r.update(source_image_url=source,hosted_image_url=hosted,image_sha256="a"*64,article_image_override=True)
        self.write_articles([self.r])
        self.write_json("data/article-image-overrides.json",{"overrides":{self.r["slug"]:{"image_url":source}}})
        self.write_json("data.json",{"front_page":{"hero":{"headline":self.r["headline"],"image_url":hosted},"cards":[]}})
        run=audit(self.root,self.db)
        self.assertIn("declared_mirrored_image_variants",self.codes(run))
        self.assertNotIn("editor_approved_image_disagreement",self.codes(run))
        (self.root/"articles"/(self.r["slug"]+".html")).write_text(page(self.r,image=SITE+"/images/unrelated.webp"),encoding="utf-8")
        run=audit(self.root,self.db)
        self.assertIn("editor_approved_image_disagreement",self.codes(run))
        self.assertIsNone(self.evidence(run)["unambiguous_observed_image_url"])

    def test_gallery_order_variants_and_alt_text_audit(self):
        source=self.r["image_url"]
        hosted="https://images.treasurecoast.today/articles/a/abc.webp"
        second=SITE+"/images/b.webp"
        self.r.update(source_image_url=source,hosted_image_url=hosted,image_sha256="a"*64,
                      carousel_images=[{"url":source,"alt":"First"},{"url":second,"alt":"Second"}])
        self.write_articles([self.r])
        f=self.root/"articles"/(self.r["slug"]+".html")
        original=f.read_text()
        old='<img src="'+source+'" alt="A photo">'
        gallery='<img src="'+hosted+'" alt="First"><img src="'+second+'" alt="Second">'
        f.write_text(original.replace(old,gallery))
        run=audit(self.root,self.db)
        self.assertNotIn("gallery_order_or_url_disagreement",self.codes(run))
        self.assertNotIn("gallery_alt_text_disagreement",self.codes(run))
        f.write_text(original.replace(old,gallery.replace('alt="Second"','alt="Wrong"')))
        self.assertIn("gallery_alt_text_disagreement",self.codes(audit(self.root,self.db)))
        f.write_text(original.replace(old,'<img src="'+second+'" alt="Second"><img src="'+hosted+'" alt="First">'))
        third=audit(self.root,self.db)
        self.assertIn("gallery_order_or_url_disagreement",self.codes(third))
        self.assertEqual(report(self.db,third)["route_status"],{"blocked":1})
        f.write_text(original.replace(old,gallery))
        del self.r["carousel_images"]
        self.write_json("archive.json",[self.r])
        self.assertIn("rendered_gallery_missing_archive_list",self.codes(audit(self.root,self.db)))

    def test_sponsored_ad_loader_blocks(self):
        self.r.update(sponsored=True,sponsor_name="A local business")
        self.write_articles([self.r])
        (self.root/"articles"/(self.r["slug"]+".html")).write_text(page(self.r,sponsor=True,loader=True),encoding="utf-8")
        run=audit(self.root,self.db)
        self.assertIn("sponsored_ad_loader_present",self.codes(run))
        self.assertEqual(self.evidence(run)["normalized"]["commercial"]["required_ad_policy"],"no_ads")

    def test_timestamp_and_canonical_conflict(self):
        self.r["first_published"]="2026-12-22T18:00:00+00:00"
        self.write_articles([self.r])
        f=self.root/"articles"/(self.r["slug"]+".html")
        f.write_text(f.read_text().replace('rel="canonical" href="'+SITE,'rel="canonical" href="https://elsewhere.example'),encoding="utf-8")
        run=audit(self.root,self.db)
        self.assertTrue({"first_published_disagreement","canonical_first_published_disagreement","page_canonical_mismatch"}.issubset(self.codes(run)))

    def test_source_changed_rolls_back_all(self):
        def change(n,total):
            self.write_json("archive.json",[])
        with self.assertRaises(ValueError):
            audit(self.root,self.db,change)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM audit_runs").fetchone()[0],0)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM source_blobs").fetchone()[0],0)

    def test_missing_ledger_is_blocker_and_no_body_guessing(self):
        (self.root/"data/canonical-redirects.json").unlink()
        f=self.root/"articles"/(self.r["slug"]+".html")
        f.write_text("<html><p>Not an article body</p></html>",encoding="utf-8")
        run=audit(self.root,self.db)
        self.assertTrue({"missing_source_file","missing_or_ambiguous_body"}.issubset(self.codes(run)))
        self.assertIsNone(self.evidence(run)["normalized"]["content"]["body_html"])

    def test_integrity_view_is_read_only(self):
        from newsroom import integrity_page
        with tempfile.TemporaryDirectory() as other:
            dbpath=Path(other)/"audit.sqlite3"
            database=connect(dbpath)
            try:
                self.r.update(sponsored=True)
                self.write_articles([self.r])
                (self.root/"articles"/(self.r["slug"]+".html")).write_text(page(self.r,sponsor=True,loader=True),encoding="utf-8")
                audit(self.root,database)
            finally:
                database.close()
            before=dbpath.read_bytes()
            body=integrity_page(dbpath,{"severity":["block"],"code":["sponsored_ad_loader_present"]})
            self.assertIn("Content integrity",body)
            self.assertIn("sponsored ad loader present",body)
            self.assertIn(self.r["slug"],body)
            self.assertEqual(before,dbpath.read_bytes())
            self.assertIn("No audit yet",integrity_page(Path(other)/"missing.sqlite3",{}))

    def test_app_eligibility_and_unresolved_alias(self):
        self.r.update(ranking_eligible=False,canonical_slug="elsewhere")
        self.write_articles([self.r])
        run=audit(self.root,self.db)
        self.assertTrue({"unresolved_alias","app_article_not_eligible"}.issubset(self.codes(run)))
        self.assertEqual(report(self.db,run)["route_status"],{"blocked":1})

    def test_quarantine_preserves_original_but_never_creates_candidate(self):
        held=row("2026-06-03-held","publication:held",identity_quarantine_reason="Existing exclusion")
        held.update(publication_id=None,canonical_publication_id=None,canonical_slug=None,ranking_eligible=False)
        intact=row("2026-06-04-held","publication:intact",exclude_from_live_recovery=True)
        self.write_articles([self.r,held,intact])
        before=self.tree_hashes()
        run=audit(self.root,self.db)
        self.assertEqual(report(self.db,run)["route_status"],{"candidate":1,"quarantined":2})
        self.assertEqual(report(self.db,run)["blocks"],0)
        self.assertEqual(report(self.db,run)["audit_policy_version"],AUDIT_POLICY_VERSION)
        self.assertIn("quarantined_identity_absent",self.codes(run))
        self.assertNotIn("missing_canonical_identity",self.codes(run))
        self.assertEqual(self.evidence(run,held["slug"])["normalized"]["archive_row"],held)
        self.assertEqual([r[0] for r in self.db.execute("SELECT publication_id FROM candidate_revisions")],[self.r["publication_id"]])
        self.assertEqual([r[0] for r in self.db.execute("SELECT publication_id FROM observed_identities")],[self.r["publication_id"]])
        self.assertEqual(before,self.tree_hashes())

    def test_quarantine_does_not_hide_real_blockers(self):
        self.r.update(identity_quarantine_persistent=True)
        self.write_articles([self.r])
        run=audit(self.root,self.db)
        self.assertIn("app_article_not_eligible",self.codes(run))
        self.assertEqual(report(self.db,run)["route_status"],{"blocked":1})
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM candidate_revisions").fetchone()[0],0)
        self.write_json("data/top-news-app-feed.json",{"top_stories":[]})
        (self.root/"articles"/(self.r["slug"]+".html")).unlink()
        self.assertIn("missing_article_file",self.codes(audit(self.root,self.db)))

    def test_active_missing_identity_still_blocks(self):
        self.r.update(publication_id=None,canonical_publication_id=None,canonical_slug=None)
        self.write_articles([self.r])
        run=audit(self.root,self.db)
        self.assertIn("missing_canonical_identity",self.codes(run))
        self.assertEqual(report(self.db,run)["route_status"],{"blocked":1})

    def test_legacy_sponsorship_flag_matches_deployment_policy(self):
        self.r.pop("sponsored")
        self.r["is_sponsored"]=True
        self.write_articles([self.r])
        f=self.root/"articles"/(self.r["slug"]+".html")
        f.write_text(page(self.r,sponsor=True,loader=True),encoding="utf-8")
        run=audit(self.root,self.db)
        self.assertIn("sponsored_ad_loader_present",self.codes(run))
        self.assertEqual(self.evidence(run)["normalized"]["commercial"]["required_ad_policy"],"no_ads")
        self.r["sponsored"]=False
        self.write_articles([self.r])
        f.write_text(page(self.r,sponsor=True,loader=True),encoding="utf-8")
        self.assertIn("sponsorship_flags_conflict",self.codes(audit(self.root,self.db)))

    def test_sponsored_render_check_requires_marker_and_no_loader(self):
        raw=page(self.r,sponsor=True,loader=False)
        self.assertIn("missing_ad_free_marker",sponsored_render_check(raw,self.r["slug"])["errors"])
        output=raw.replace("</head>",'<style data-tct-sponsored-ad-free></style></head>')
        self.assertTrue(sponsored_render_check(output,self.r["slug"])["passed"])
        for script in ('<script src="/member-ad-gate.js?v=2"></script>',
                       '<script data-tct-mediavine-member-gate></script>',
                       '<script src="https://scripts.mediavine.com/example.js"></script>',
                       '<script data-tct-mediavine-src=""></script>'):
            self.assertIn("ad_loader_present",sponsored_render_check(output.replace("</head>",script+"</head>"),self.r["slug"])["errors"])
        self.assertFalse(sponsored_render_check(output,"wrong-route")["passed"])
        self.assertFalse(sponsored_render_check(output.replace("article-sponsored-byline","normal-byline"),self.r["slug"])["passed"])

    def test_unusual_unicode_does_not_change_body_offsets(self):
        markup="<html>line\u2028separator\r\n"+'<div class="article-body"><p>Exact body.</p></div></html>'
        self.assertEqual(ArticlePage(markup).evidence()["body_html"],"<p>Exact body.</p>")


if __name__=="__main__":
    unittest.main()

