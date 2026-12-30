import json
from pathlib import Path
import unittest
from content_contract import ArticlePage
from newsroom import connect,import_archive,get_article,save_draft,FIELDS,preflight_page,sanitize
from stage_publish import stage_revision,verify_stage,rollback_stage
from stage_copy import render_body,patch_data_copy,patch_copy_cards
import test_stage_publish
from test_content_contract import page,SITE

class CopyTests(unittest.TestCase):
    def setUp(self):
        self.f=test_stage_publish.StageTests()
        self.f.setUp()
        self.root=self.f.root;self.slug=self.f.slug
        self.dest=self.f.base/"copy"
        self.f.write("data/article-content-overrides.json",{"version":1,"overrides":{}})
        self.r=self.f.r
        self.r.update(article_word_count=5,article_paragraph_count=2)
        self.f.write("archive.json",[self.r,self.f.other])
        self.target=self.root/"articles"/(self.slug+".html")
        self.source_body='<p>Opening <strong>bold</strong>.</p><h2 class="article-section">Details</h2><p>With <a href="https://example.org/" target="_blank" rel="noopener">link</a>.</p>'
        self.make_source()

    def tearDown(self):self.f.tearDown()

    def make_source(self,sponsor=False,body=None):
        self.r["sponsored"]=sponsor
        self.f.write("archive.json",[self.r,self.f.other])
        content=page(self.r,body=body or self.source_body,sponsor=sponsor,loader=sponsor)
        content=content.replace('<head>','<head><title>Test article | Treasure Coast Today</title><meta property="og:title" content="Test article"><meta name="description" content="Teaser"><meta property="og:description" content="Teaser">')
        content=content.replace('"headline": "Test article",','"headline": "Test article", "description": "Teaser",')
        content=content.replace('</head>','<script type="application/ld+json">'+json.dumps({"@type":"BreadcrumbList","itemListElement":[{"name":"Test article","item":self.f.url}]})+'</script></head>')
        content=content.replace('</body>','<span class="tct-breadcrumb-current">Test article</span><script>const data = { title: document.title, text: "Test article", url: window.location.href };</script></body>')
        self.target.write_text(content)
        card='<a href="'+self.f.url+'" aria-label="Read: Test article"><h2>Test article</h2><p class="card-teaser">Teaser</p></a>'
        (self.root/"index.html").write_text(card)
        other=self.root/"articles"/(self.f.other["slug"]+".html")
        other.write_text(page(self.f.other,body='<p>See <a href="'+self.f.url+'">Test article</a>.</p>')+card)
        feed=self.root/"feed.xml"
        feed.write_text(feed.read_text().replace("<item>","<item><title>Test article</title><description>Teaser</description>",1) if "<title>" not in feed.read_text() else feed.read_text())
        self.f.db.close();self.f.db=connect(":memory:");import_archive(self.f.db,self.root)
        self.article=get_article(self.f.db,self.slug)
        self.f.run_audit()

    def save(self,headline="Revised headline",teaser="Revised description",rich=None,media=None):
        v={k:self.article[k] for k in FIELDS}
        v.update(headline=headline,teaser=teaser)
        if rich is not None:v["body_html"]=rich
        if media is not None:v["image_url"]=media
        save_draft(self.f.db,self.slug,0,self.article["digest"],v)

    def stage(self):return stage_revision(self.f.db,self.root,self.f.audit_path,self.slug,1,self.dest)

    def test_copy_revision_all_surfaces_and_rollback(self):
        self.save(rich='<p>Revised <strong>bold</strong> &amp; <em>italic</em>.</p><h2>Subhead</h2><ul><li>One</li><li>Two</li></ul><p><a href="https://example.org/">link</a></p>')
        before=self.f.tree()
        self.assertIn("Create private stage",preflight_page(self.f.db,self.root,self.f.audit_path,self.slug,"1","token"))
        m=self.stage();self.assertEqual(m["operation"],"copy_only")
        self.assertEqual(verify_stage(self.dest),m)
        p=self.dest/"rendered";target=(p/"articles"/(self.slug+".html")).read_text()
        self.assertIn('<h2 class="article-section">Subhead</h2>',target)
        self.assertIn('<strong>bold</strong> &amp; <em>italic</em>',target)
        self.assertIn('target="_blank" rel="noopener noreferrer"',target)
        self.assertIn('"headline":"Revised headline"',target)
        self.assertIn('"name":"Revised headline"',target)
        self.assertIn('text: "Revised headline"',target)
        self.assertIn("Revised headline | Treasure Coast Today",target)
        self.assertIn('content="Revised description"',target)
        self.assertIn("Revised headline",(p/"feed.xml").read_text())
        self.assertIn("Revised description",(p/"index.html").read_text())
        related=(p/"articles"/(self.f.other["slug"]+".html")).read_text()
        self.assertIn('>Test article</a>.</p>',related)
        self.assertIn('>Revised headline</h2>',related)
        record=json.loads((p/"archive.json").read_bytes())[0]
        self.assertEqual(record["headline"],"Revised headline")
        self.assertEqual(record["first_published"],self.r["first_published"])
        self.assertEqual(record["image_url"],self.r["image_url"])
        self.assertEqual(json.loads((p/"data.json").read_bytes())["front_page"]["hero"]["headline"],"Revised headline")
        self.assertEqual(rollback_stage(self.dest)["restored_files"],len(m["files"]))
        self.assertEqual(self.f.tree(),before)

    def test_headline_only_preserves_exact_body(self):
        self.save(teaser="Teaser")
        self.stage()
        out=(self.dest/"rendered/articles"/(self.slug+".html")).read_text()
        self.assertEqual(ArticlePage(out).evidence()["body_html"],self.source_body)

    def test_sponsored_links_and_ad_free(self):
        self.make_source(sponsor=True)
        self.save(rich='<p>Edited <a href="https://example.org/">existing</a> and <a href="https://another.example/">new</a>.</p>')
        m=self.stage()
        self.assertTrue(m["sponsored_raw_loader_exception"])
        out=(self.dest/"rendered/articles"/(self.slug+".html")).read_text()
        self.assertIn("sponsored nofollow external",out)
        self.assertNotIn("data-tct-mediavine-src",out)
        self.assertIn("data-tct-sponsored-ad-free",out)

    def test_unsupported_body_blocked(self):
        self.make_source(body='<p>Existing article.</p><figure><img src="local.png"></figure>')
        self.save(rich="<p>Edited article.</p>")
        with self.assertRaisesRegex(ValueError,"Unsupported original editorial markup"):
            self.stage()

    def test_existing_copy_override_blocked(self):
        self.f.write("data/article-content-overrides.json",{"version":1,"overrides":{self.slug:{"headline":"Existing"}}})
        self.save()
        with self.assertRaisesRegex(ValueError,"Existing editorial copy override"):
            self.stage()

    def test_mixed_copy_and_image_fails_closed(self):
        from media_store import upload
        from test_media_publish import image_bytes
        asset=upload(self.f.db,image_bytes(),"mixed.png")
        self.save(media=asset["reference"])
        with self.assertRaisesRegex(ValueError,"copy-only"):
            self.stage()

    def test_body_only_preserves_headline_and_rss(self):
        self.save(headline="Test article",teaser="Teaser",rich="<p>New <strong>body</strong>.</p>")
        m=self.stage()
        self.assertTrue(m["body_changed"])
        self.assertNotIn("feed.xml",{f["path"] for f in m["files"]})
        self.assertEqual(m["headline"],"Test article")

    def test_stage_tamper_detected(self):
        self.save()
        self.stage()
        (self.dest/"rendered/feed.xml").write_text("tampered")
        with self.assertRaisesRegex(ValueError,"checksum"):
            verify_stage(self.dest)

    def test_generated_description_drift_explicitly_synchronized(self):
        self.target.write_text(self.target.read_text().replace('content="Teaser"','content="Generated lead excerpt"').replace('"description": "Teaser"','"description": "Generated lead excerpt"'))
        self.f.db.close();self.f.db=connect(":memory:");import_archive(self.f.db,self.root)
        self.article=get_article(self.f.db,self.slug);self.f.run_audit()
        self.save();m=self.stage()
        out=(self.dest/"rendered/articles"/(self.slug+".html")).read_text()
        self.assertNotIn("Generated lead excerpt",out)
        self.assertTrue(any("Generated description differed" in x["reason"] for x in m["diagnostics"]))

    def test_manual_edit_to_another_articles_headline_preserves_other_article(self):
        self.save(headline=self.f.other["headline"])
        before=self.f.tree()
        other=dict(self.f.other)
        self.stage()
        rows=json.loads((self.dest/"rendered/archive.json").read_text())
        self.assertEqual(rows[0]["headline"],other["headline"])
        self.assertEqual(rows[1],other)
        self.assertEqual(rows[0]["publication_id"],self.r["publication_id"])
        self.assertEqual(self.f.tree(),before)

    def test_legacy_same_headline_cards_use_exact_reference_not_title_ownership(self):
        from copy import deepcopy
        from stage_publish import patch_data_cards
        from editorial_authority import project_data
        row=self.r
        other=dict(self.f.other,headline=row["headline"],teaser="Different reporting")
        def card(r,explicit=False):
            result={"headline":r["headline"],"teaser":r["teaser"],"image_url":r["image_url"],
                    "published":r["first_published"]}
            if explicit:result.update(slug=r["slug"],publication_id=r["publication_id"])
            return result
        original=[card(row),card(other),card(other,True)]
        doc=deepcopy(original)
        revised={"headline":"Revised headline","teaser":"New description"}
        self.assertEqual(patch_data_copy(doc,row,[row,other],revised,"","",False),1)
        self.assertEqual(doc[1:],original[1:])
        self.assertEqual(doc[0]["publication_id"],row["publication_id"])
        self.assertEqual(doc[0]["slug"],row["slug"])
        doc=deepcopy(original)
        locks={k:{"accepted":[row[k],v],"desired":v} for k,v in revised.items()}
        project_data(doc,row,[row,other],locks,[])
        self.assertEqual(doc[1:],original[1:])
        self.assertEqual(doc[0]["headline"],revised["headline"])
        doc=deepcopy(original)
        self.assertEqual(patch_data_cards(doc,row,[row,other],"https://example.com/new.webp"),1)
        self.assertEqual(doc[1:],original[1:])
        # Genuine indistinguishability must stop; never guess a card's owner.
        twin=dict(other,teaser=row["teaser"],image_url=row["image_url"],first_published=row["first_published"])
        with self.assertRaisesRegex(ValueError,"permanent reference required"):
            patch_data_copy([card(row)],row,[row,twin],revised,"","",False)
        conflicting=card(row,True);conflicting["publication_id"]=other["publication_id"]
        with self.assertRaisesRegex(ValueError,"conflicting permanent"):
            patch_data_copy([conflicting],row,[row,other],revised,"","",False)

    def test_data_body_excerpt(self):
        row=self.r
        old="Opening with a long description. "*20
        new="New body. "*60
        doc={"headline":row["headline"],"teaser":row["teaser"],"image_url":row["image_url"],"published":row["first_published"],"body":old}
        revised={"headline":"New headline","teaser":"New teaser"}
        self.assertEqual(patch_data_copy(doc,row,[row],revised,old,new,True),1)
        self.assertEqual(doc["body"],new)
        markup='<a href="'+self.f.url+'"><h2>'+row["headline"]+'</h2><p class="hero-summary">'+old[:380]+'...</p></a>'
        out,count,unresolved=patch_copy_cards(markup,self.slug,row,revised,old,new,True)
        self.assertEqual((count,unresolved),(1,0))
        self.assertIn(new[:380]+"...",out)
