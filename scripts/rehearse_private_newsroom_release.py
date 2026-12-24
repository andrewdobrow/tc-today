"""A real-data private edit → Git tree → static release → rollback rehearsal.

No remote Git, credentials, hosting service, public deployment or live edits.
Run on the disposable migration workflow checkout only.
"""
import argparse
from contextlib import closing
import io
import time
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"newsroom"))
from newsroom import connect as editor_connect, import_archive, get_article, save_draft, source_gallery, FIELDS
from content_contract import connect as audit_connect, audit
from stage_publish import stage_revision
from editorial_authority import connect, approve, stage_hash, state, replay, GENESIS
from public_artifact import verify, build
from public_reference_projection import INDEXES
from private_release import PrivateReleaseStore, valid_release
from publish_transaction import git, git_text, inventory, project_tree
from artifact_readback import http_readback
from migration_compatibility import EXAMPLES
from content_contract import ArticlePage
from media_authority import FEATURE_FIELDS, linked_images, rss_images, schema_image
from media_store import upload
from bunny_delivery import asset_identity, deliver, stage_digest
from PIL import Image

# A recent ordinary route present in RSS and homepage/county cards; it is
# deliberately not the manually image-locked headline regression example.
MEDIA_EXAMPLES=("2026-12-22-man-arrested-in-martin-county-after-allegedly-grabbing-14-year-old-in-car", EXAMPLES[1])
MEDIA_FIELDS=set(FEATURE_FIELDS)|{"carousel_images"}

def synthetic_image(editor, color, name):
    buf=io.BytesIO()
    Image.new("RGB",(640,360),color).save(buf,format="PNG")
    data=buf.getvalue()
    return upload(editor,data,name),data

def media_approval(editor, ledger, root, audit_path, scratch, slug, i, head, client):
    article=get_article(editor,slug)
    if article is None:raise ValueError("Missing real media regression: "+slug)
    values={k:article[k] for k in FIELDS}
    x,original=synthetic_image(editor,(40+40*i,100,180),"rehearsal-lead-"+str(i)+".png")
    values["image_url"]=x["reference"]
    originals=[original]
    if i:
        gallery,warning=source_gallery(article)
        if warning or len(gallery)!=5:raise ValueError("Expected exact five-image Real Infusions source gallery")
        y,secondary=synthetic_image(editor,(120,180,40),"rehearsal-secondary.png")
        originals.append(secondary)
        values["carousel"]=[{"url":x["reference"],"alt":"Synthetic private lead"},
                            gallery[3],gallery[1],{"url":y["reference"],"alt":"Synthetic private secondary"},gallery[4]]
    save_draft(editor,slug,0,article["digest"],values)
    stage=scratch/("approval-"+str(i))
    stage_revision(editor,root,audit_path,slug,1,stage,alternate="Synthetic private test image")
    delivered=scratch/("delivered-"+str(i))
    m=deliver(stage,delivered,client,stage_digest(stage))
    if len(m["assets"])!=len(originals):
        raise ValueError("Unexpected synthetic asset count")
    previous_puts=client.transport.puts
    # Repeat exact deliveries must reuse the immutable objects; all reads and
    # writes remain inside the no-network FakeTransport.
    for data in originals:
        identity=asset_identity(data)
        if client.ensure(data)["disposition"]!="reused":
            raise ValueError("Immutable synthetic media was not reused")
        client.verify(identity)
    if client.transport.puts!=previous_puts:raise ValueError("Duplicate synthetic PUT")
    row=next(r for r in json.loads((delivered/"rendered/archive.json").read_text()) if r["slug"]==slug)
    if row["image_url"]!=m["asset_url"] or row["rss_social_image_url"]!=m["asset_url"]:
        raise ValueError("Delivered lead and social image disagree")
    if i and (len(row["carousel_images"])!=5 or [row["carousel_images"][j] for j in (1,2,4)]!=[gallery[3],gallery[1],gallery[4]]):
        raise ValueError("Delivered carousel did not preserve exact retained slide metadata and order")
    event=approve(ledger,delivered,head,stage_hash(delivered),delivery_client=client,allow_simulated=True)
    if len(event["receipts"])!=len(originals) or any(r["mode"]!="simulated" for r in event["receipts"]):
        raise ValueError("Only simulated approvals are allowed in this rehearsal")
    return event["id"],row

def media_surface_checks(site, baseline_site, expected, before):
    """Inspect the actual verified release bytes, not just review-stage files."""
    rows={r["slug"]:r for r in json.loads((site/"archive.json").read_text())}
    app_path="data/top-news-app-feed.json"
    if (site/app_path).read_bytes()!=(baseline_site/app_path).read_bytes():
        raise ValueError("An image edit changed native app ranking")
    app=json.loads((site/app_path).read_text())
    app_slugs={x["slug"] for x in [app["hero"],*app["top_stories"],*app["more_news"]]}
    for slug,row in expected.items():
        prior=before[slug]
        if rows[slug]!=row or {k:v for k,v in row.items() if k not in MEDIA_FIELDS}!={k:v for k,v in prior.items() if k not in MEDIA_FIELDS}:
            raise ValueError("Media release changed non-media archive fields: "+slug)
        article_path="articles/"+slug+".html"
        ev=ArticlePage((site/article_path).read_text()).evidence()
        original_ev=ArticlePage((baseline_site/article_path).read_text()).evidence()
        if any(ev[k]!=original_ev[k] for k in ("canonical_links","body_html","byline")):
            raise ValueError("Image release modified article copy or identity")
        lead=row["image_url"]
        if ev["meta"].get("og:image")!=[lead] or ev["meta"].get("twitter:image")!=[lead] or lead not in json.dumps(schema_image(ev)):
            raise ValueError("Social or JSON-LD image differs from delivered lead: "+slug)
        if ev["hero_images"][0].get("src")!=lead:
            raise ValueError("Rendered lead differs from delivered lead: "+slug)
        if slug in app_slugs and rows[slug]["rss_social_image_url"]!=lead:
            raise ValueError("Native app archive image differs from delivered lead")
        if slug==MEDIA_EXAMPLES[1]:
            if [x.get("src") for x in ev["hero_images"]]!=[x["url"] for x in row["carousel_images"]]:
                raise ValueError("Sponsored gallery changed after delivery")
    # The ordinary regression route must actually be represented on these
    # surfaces. A zero-match extraction cannot pass.
    ordinary=MEDIA_EXAMPLES[0]
    lead=expected[ordinary]["image_url"]
    for path in ("index.html","martin/index.html"):
        if linked_images((site/path).read_text(),ordinary,set())[1]!={lead}:
            raise ValueError("Missing or stale exact-route card image: "+path)
    if rss_images((site/"feed.xml").read_text(),ordinary,set())[1]!={lead}:
        raise ValueError("Missing or stale exact-route RSS media")
    if ordinary not in app_slugs:
        raise ValueError("Ordinary regression route not in native app feed")
    # data.json mirrors some current cards by headline rather than route.
    # Compare exact-match counts with the verified baseline; do not require
    # a nonexistent card or allow an existing one to disappear.
    def data_images(doc,slug,headline):
        if isinstance(doc,list):
            return [v for item in doc for v in data_images(item,slug,headline)]
        if isinstance(doc,dict):
            direct=doc.get("slug")==slug or doc.get("article_url")=="/articles/"+slug+".html" or doc.get("url")=="/articles/"+slug+".html"
            matches=[doc["image_url"]] if "image_url" in doc and (direct or doc.get("headline")==headline) else []
            return matches+[v for item in doc.values() for v in data_images(item,slug,headline)]
        return []
    old_data=json.loads((baseline_site/"data.json").read_text())
    new_data=json.loads((site/"data.json").read_text())
    data_count=0
    for slug,row in expected.items():
        old_images=data_images(old_data,slug,row["headline"])
        new_images=data_images(new_data,slug,row["headline"])
        if len(new_images)!=len(old_images) or any(v!=row["image_url"] for v in new_images):
            raise ValueError("Homepage data card image drift: "+slug)
        data_count+=len(new_images)
    return {"article_pages":len(expected),"homepage_and_county":2,"rss":1,"native_app_archive":1,"social_and_schema":len(expected),"homepage_data_cards":data_count,"real_infusions_gallery":5}


MARKER=" — private rehearsal only"

def rehearse(root, baseline, scratch, *, media=False):
    started=time.monotonic()
    if scratch.exists() or scratch.is_relative_to(root) or root.is_relative_to(scratch):
        raise ValueError("Choose a new private scratch directory outside source")
    scratch.mkdir(mode=0o700)
    # No edits to source yet; register the actual verified, browser-tested artifact.
    original=verify(root,baseline)
    store=PrivateReleaseStore(scratch/"releases")
    base=store.register(root,baseline)
    prior=store.switch(store.pointer(),base)
    audit_path=scratch/"audit.sqlite3"
    with closing(audit_connect(audit_path)) as db:audit(root,db)
    with closing(editor_connect(scratch/"editor.sqlite3")) as editor, closing(connect(scratch/"ledger.sqlite3",create=True)) as ledger:
        count,_=import_archive(editor,root)
        head=GENESIS
        expected_media={}
        client=None
        examples=MEDIA_EXAMPLES if media else EXAMPLES
        if media:
            from test_bunny_delivery import fake_bunny
            client=fake_bunny()
        for i,slug in enumerate(examples):
            if media:
                head,expected_media[slug]=media_approval(editor,ledger,root,audit_path,scratch,slug,i,head,client)
                continue
            article=get_article(editor,slug)
            if article is None:raise ValueError("Missing real edit regression: "+slug)
            values={k:article[k] for k in FIELDS}
            values["headline"]+=MARKER
            save_draft(editor,slug,0,article["digest"],values)
            stage=scratch/("approval-"+str(i))
            stage_revision(editor,root,audit_path,slug,1,stage)
            head=approve(ledger,stage,head,stage_hash(stage))["id"]
        overlay=scratch/"replay"
        if media:
            try:
                replay(root,ledger,scratch/"denied-real-replay",public_presentation=True)
            except ValueError as e:
                if "Simulated image approval" not in str(e):raise
            else:raise ValueError("Simulated media unexpectedly eligible for real replay")
        replay(root,ledger,overlay,allow_simulated=media,public_presentation=True)
    # The private Git transaction's exact tree boundary, not a simulated
    # allowlist. Commit only the disposable rendered baseline locally.
    git(root,"add","-A",bare=False)
    git(root,"commit","--allow-empty","-qm","Private rendered migration baseline",bare=False)
    tip=git_text(root,"rev-parse","HEAD",bare=False)
    repo=Path(git_text(root,"rev-parse","--absolute-git-dir",bare=False))
    tree,m=project_tree(repo,tip,root,inventory(repo,tip),overlay,scratch/"private-index")
    paths={x["path"] for x in m["files"]}
    if not media and not INDEXES<=paths:
        raise ValueError("Actual copy replay did not exercise both public indexes: "+str(INDEXES-paths))
    if m["diagnostics"]:
        raise ValueError("Unresolved actual approval reference: "+json.dumps(m["diagnostics"]))
    # A recognized private evidence file must remain byte-identical in the
    # actual Git tree, not merely be excluded from the public artifact.
    evidence_paths=("editorial_observability.json","canonical-hero-freshness-contract.json",
                    "cross-source-update-identity.json","editorial_activation.json","event-identity-authority.json",
                    "front-page-hero-selection.json","semantic-publication-gate-cache.json","story-suppression-report.json")
    for name in evidence_paths:
        evidence_path="data/"+name
        if (root/evidence_path).is_file() and (evidence_path in paths or git(repo,"show",tip+":"+evidence_path)!=git(repo,"show",tree+":"+evidence_path)):
            raise ValueError("CMS approval altered private editorial engine evidence: "+evidence_path)
    before_rows={r["slug"]:r for r in json.loads((root/"archive.json").read_text())}
    # Apply exactly the locally verified tree to the disposable working copy;
    # the repo HEAD, private indexes and original registered release stay intact.
    for rel in paths:
        (root/rel).write_bytes((overlay/"rendered"/rel).read_bytes())
    try:
        after_rows={r["slug"]:r for r in json.loads((root/"archive.json").read_text())}
        for slug in examples:
            if media:
                expected=expected_media[slug]
                if after_rows[slug]!=expected:raise ValueError("Media replay differed from reviewed delivery "+slug)
            else:
                expected=dict(before_rows[slug])
                expected["headline"]+=MARKER
                if expected.get("seo_title")==before_rows[slug]["headline"]:
                    expected["seo_title"]+=MARKER
                if after_rows[slug]!=expected:raise ValueError("Edit altered unrelated archive fields "+slug)
        if any(after_rows[k]!=v for k,v in before_rows.items() if k not in examples) or before_rows.keys()!=after_rows.keys():
            raise ValueError("Private edit altered another article")
        candidate_bundle=scratch/"candidate"
        candidate=build(root,candidate_bundle)
        changed=store.register(root,candidate_bundle)
        if changed==base:raise ValueError("Private edit produced unchanged release")
        active=store.switch(prior,changed)
        candidate_site=store.path/changed/"site"
        extra_paths=tuple("articles/"+slug+".html" for slug in examples) if media else ()
        active_readback=http_readback(candidate_site,valid_release(store.path/changed,changed),extra_paths=extra_paths)
        media_checks=media_surface_checks(candidate_site,store.path/base/"site",expected_media,before_rows) if media else {}
        if active_readback["real_infusions_gallery"]!=5:raise ValueError("Sponsored gallery not preserved")
        restored=store.switch(active,base,rollback=True)
        restored_readback=http_readback(store.path/base/"site",valid_release(store.path/base,base),extra_paths=extra_paths)
        # Media replacement can remove local image URLs from the readback
        # inventory in favor of already-hash-verified simulated CDN URLs.
        # The complete baseline fingerprint still must be exact.
        same_readback=(restored_readback==active_readback if not media else
                       all(restored_readback[k]==active_readback[k] for k in ("sponsored_http_pages","real_infusions_gallery")))
        if restored["active"]!=original["fingerprint"] or restored["generation"]!=3 or not same_readback:
            raise ValueError("Rollback did not restore exact original release")
    finally:
        # Always return the disposable checkout to the original bytes, even
        # if readback fails. No reset, push or external repository changes.
        for rel in paths:
            (root/rel).write_bytes(git(repo,"show",tip+":"+rel))
    if verify(root,baseline)["fingerprint"]!=base:raise ValueError("Original source/artifact changed")
    if git_text(root,"status","--porcelain",bare=False):raise ValueError("Disposable source was not restored")
    return {"imported":count,"approved":len(examples),"git_tree":tree,
            "changed_paths":len(paths),"public_indexes":sorted(INDEXES&paths),
            "baseline":base,"candidate":changed,"restored":restored["active"],
            "generation":restored["generation"],"candidate_http":active_readback,
            "rollback_http":restored_readback,"production_enabled":False,
            "media_rehearsal":media,"simulated_puts":client.transport.puts if media else 0,
            "media_surface_checks":media_checks,"seconds":round(time.monotonic()-started,2)}

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,default=Path.cwd())
    p.add_argument("--baseline",type=Path,required=True)
    p.add_argument("--scratch",type=Path,required=True)
    p.add_argument("--disposable-checkout",action="store_true",required=True)
    p.add_argument("--media-rehearsal",action="store_true",help="Synthetic immutable media; no real CDN requests")
    a=p.parse_args()
    print("TCT_PRIVATE_RELEASE "+json.dumps(rehearse(a.root.resolve(),a.baseline.resolve(),a.scratch.resolve(),media=a.media_rehearsal),sort_keys=True),flush=True)
