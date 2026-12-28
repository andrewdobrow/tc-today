"""Private, shared new-story drafts. No production or release authority.

Use the same rich editor and photo controls as the archive editor. An
unpublished draft UUID is intentionally NOT a canonical publication identity.
The eventual renderer must reserve the canonical identity in the engine and
pass through the normal publication guards before any first publication.
"""
from datetime import datetime, date
import json
import re
import unicodedata
from urllib.parse import urlencode, urlsplit
from uuid import UUID
from zoneinfo import ZoneInfo

import newsroom as ui
from content_contract import canonical_json

CATEGORIES = {
    "martin":"Martin County","st_lucie":"St. Lucie County","indian_river":"Indian River County",
    "local_gov":"Local Government","crime":"Crime & Safety","business":"Business & Development",
    "sports":"Sports","things_to_do":"Things To Do","florida":"Florida",
}
COUNTIES = {"":"Not specified", "martin":"Martin County","st_lucie":"St. Lucie County",
            "indian_river":"Indian River County", "regional":"Treasure Coast / multiple counties",
            "other":"Outside the Treasure Coast"}
FIELDS = ("headline","teaser","body","body_html","image_url","carousel_json","category",
          "county","town","byline","publish_on","sponsor_name","sponsor_url")
LIMITS = {"headline":350,"teaser":2000,"body":120000,"body_html":220000,"image_url":4096,
          "carousel_json":120000,"category":40,"county":40,"town":100,"byline":100,
          "publish_on":10,"sponsor_name":200,"sponsor_url":2048}
DRAFT_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\Z")


def draft_id(value):
    if not isinstance(value,str) or not DRAFT_ID.fullmatch(value):
        raise ValueError("Invalid new draft identity.")
    return str(UUID(value))


def empty_payload():
    return dict.fromkeys(FIELDS,"") | {"category":"","publish_on":datetime.now(ZoneInfo("America/New_York")).date().isoformat(),
                                        "byline":"Andrew Dobrow","carousel_json":"[]"}


def proposed_slug(p):
    # A proposal only; actual route reservation belongs to the existing engine.
    name=unicodedata.normalize("NFKD",p["headline"]).encode("ascii","ignore").decode().lower()
    name=re.sub(r"[^a-z0-9\s_-]+","",name).strip()
    name=re.sub(r"[\s_]+","-",name)
    name=re.sub(r"-+","-",name).strip("-")[:80].strip("-")
    if not name:return ""
    return p["publish_on"]+"-"+name


def validate(values, verify_refs=lambda refs:None):
    if not isinstance(values,dict) or any(k not in values for k in FIELDS):
        raise ValueError("The draft form is incomplete. Reload and try again.")
    p={k:values[k] for k in FIELDS}
    if any(not isinstance(v,str) or len(v)>LIMITS[k] or "\x00" in v for k,v in p.items()):
        raise ValueError("A draft field is invalid or exceeds its allowed length.")
    for k in ("headline","teaser","image_url","category","county","town","byline","publish_on","sponsor_name","sponsor_url"):
        p[k]=p[k].strip()
    if not p["headline"]:raise ValueError("Enter a headline before saving.")
    if p["category"] not in CATEGORIES or p["county"] not in COUNTIES:
        raise ValueError("Choose a recognized TCT category and county.")
    if p["category"] in ("martin","st_lucie","indian_river") and p["county"] not in ("",p["category"]):
        raise ValueError("The selected county and county category disagree.")
    if p["category"] in ("martin","st_lucie","indian_river") and not p["county"]:
        p["county"]=p["category"]
    try:
        if date.fromisoformat(p["publish_on"]).isoformat()!=p["publish_on"]:raise ValueError
    except ValueError:raise ValueError("Choose a valid proposed publication date.") from None
    if p["sponsor_url"]:
        v=urlsplit(p["sponsor_url"])
        if v.scheme!="https" or not v.hostname or v.username or v.password or not p["sponsor_name"]:
            raise ValueError("A sponsor link must be HTTPS and have a sponsor name.")
    if p["sponsor_url"] and any(ord(ch)<33 for ch in p["sponsor_url"]):
        raise ValueError("Invalid sponsor link.")
    # Server sanitization, not the posted plain-text field, is authoritative.
    p["body_html"]=ui.sanitize(p["body_html"])
    p["body"]=ui.text_from_html(p["body_html"])
    if any("tct-media:" in p[k] for k in ("headline","teaser","body","body_html")):
        raise ValueError("Use the photo picker for private media; do not paste private references into the article body.")
    try:
        photos=ui.update_gallery([],json.loads(p["carousel_json"]))
        if p["image_url"]:p["image_url"]=ui.image_reference(p["image_url"])
    except (ValueError,TypeError,KeyError):raise ValueError("Check the featured image and photo list.") from None
    if photos and photos[0]["url"]!=p["image_url"]:
        raise ValueError("The featured image must be the first photo.")
    if p["image_url"] and not photos:
        photos=[{"url":p["image_url"],"alt":"","caption":"","credit":""}]
    if len({x["url"] for x in photos})!=len(photos):
        raise ValueError("Remove duplicate photos before saving.")
    p["carousel_json"]=canonical_json(photos)
    verify_refs([x["url"] for x in photos])
    if (any(len(v)>LIMITS[k] for k,v in p.items()) or len(canonical_json(p).encode())>350000
            or "newsroom-staging.invalid" in canonical_json(p)
            or "tct-newsroom-staging.anjrued123.workers.dev" in canonical_json(p)
            or ".app.github.dev" in canonical_json(p)):
        raise ValueError("Draft exceeds the size limit or contains a staging-only URL.")
    return p


def record(value, ident):
    if value is None:return None
    if (not isinstance(value,dict) or value.get("id")!=ident or type(value.get("revision")) is not int
            or not 1<=value["revision"]<=500 or not isinstance(value.get("saved_at"),str)
            or not isinstance(value.get("payload"),dict) or set(value["payload"])!=set(FIELDS)):
        raise ValueError("Invalid new-story record.")
    p=validate(value["payload"])
    if p!=value["payload"]:raise ValueError("Stored draft failed validation.")
    approved=value.get("approved")
    if approved is not None:
        if (not isinstance(approved,dict) or type(approved.get("revision")) is not int or not 1<=approved["revision"]<=value["revision"]
                or not re.fullmatch(r"\d{4}-\d{2}-\d{2}-[a-z0-9][a-z0-9-]{0,79}",str(approved.get("slug","")))
                or approved["slug"][:10]!=p["publish_on"] or type(approved.get("withdrawn",False)) is not bool or not re.fullmatch(r"[a-f0-9]{64}",str(approved.get("digest","")))):
            raise ValueError("Stored creation reservation failed validation.")
    return value


def reserved_route(saved):
    return (saved.get("approved") or {}).get("slug") or proposed_slug(saved["payload"])

def withdrawn(saved):
    return bool((saved.get("approved") or {}).get("withdrawn"))

def current(saved):
    return bool(saved.get("approved") and saved["approved"]["revision"]==saved["revision"])

def status(saved):
    if withdrawn(saved):return "Withdrawn"
    if current(saved):return "Approved for staging"
    return "Unapproved edits" if saved.get("approved") else "Unpublished"

def link(ident):
    return "/new-article?"+urlencode({"id":draft_id(ident)})


def list_page(rows, role):
    if not isinstance(rows,list) or len(rows)>1000:raise ValueError("Invalid new-story draft list.")
    body='<div class="heading"><div><h1>New article drafts</h1><p class="muted">New drafts and reserved first publications.</p></div>'
    if role!="reader":body+='<a class="button" href="/new-article">New article</a>'
    body+='</div><section class="panel">'
    for r in rows:
        if (not isinstance(r,dict) or not isinstance(r.get("headline"),str)
                or not isinstance(r.get("saved_at"),str) or r.get("category") not in CATEGORIES
                or type(r.get("revision")) is not int):raise ValueError("Invalid new-story list record.")
        body+='<a class="article-row" href="'+ui.esc(link(r["id"]))+'"><div><strong>'+ui.esc(r["headline"])+'</strong><p class="muted">'+ui.esc(CATEGORIES[r["category"]])+' · Revision '+str(r["revision"])+'</p></div><span class="badge draft">'+status(r)+'</span></a>'
    if not rows:body+='<p>No new article drafts yet.</p>'
    return body+'</section>'


def editor(ident, saved, csrf, *, role, shared_media=False, notice="", submitted=None):
    p=submitted if submitted is not None else saved["payload"] if saved else empty_payload()
    revision=saved["revision"] if saved else 0
    approved=bool(saved and saved.get("approved"))
    stale=role=="reader" or bool(saved and withdrawn(saved))
    ro=" readonly" if stale else ""
    disabled=" disabled" if stale else ""
    esc=ui.esc
    def input_field(key,label,kind="text",required=False):
        return '<label for="'+key+'">'+label+'</label><input id="'+key+'" name="'+key+'" type="'+kind+'" value="'+esc(p[key])+'"'+(' readonly' if key=="publish_on" and approved else ro)+(' required' if required else '')+'>'
    def select(key,label,choices):
        return '<label for="'+key+'">'+label+'</label><select id="'+key+'" name="'+key+'" style="width:100%"'+disabled+'>'+''.join('<option value="'+esc(k)+'"'+(' selected' if p[key]==k else '')+'>'+esc(v)+'</option>' for k,v in choices.items())+'</select>'
    body='<div class="heading"><div><a href="/new-articles">All new drafts</a><h1>New article</h1><p class="muted">Private authoring · staging only</p></div><div class="editor-actions"><button type="button" id="preview" class="secondary">Preview body</button>'
    if not stale:body+='<button form="article-form">Save draft</button>'
    body+='</div></div>'
    if approved:
        body+='<p class="notice">'+esc(status(saved))+' · Reserved URL: '+esc(reserved_route(saved))+'.html. '+('Withdrawal keeps the history and permanently reserves the route.' if withdrawn(saved) else 'Saving edits does not replace the approved revision until you approve and deploy them.')+' <a href="/staging-publication">Review staging publication</a></p>' 
    if notice:body+='<p class="notice">'+esc(notice)+'</p>'
    body+='<form id="article-form" method="post" action="/new-article"><div class="editor-grid"><div class="editor-card">'
    for key,value in (("id",ident),("token",csrf),("revision",revision),("body_html",p["body_html"]),("body",p["body"])):
        body+='<input type="hidden" id="'+key+'" name="'+key+'" value="'+esc(value)+'">'
    body+='<div class="editor-field"><label for="headline">Headline</label><textarea class="headline-input" rows="2" id="headline" name="headline" required'+ro+'>'+esc(p["headline"])+'</textarea></div><div class="editor-field"><label for="teaser">Teaser</label><textarea rows="3" name="teaser" id="teaser"'+ro+'>'+esc(p["teaser"])+'</textarea></div>'
    unrendered={"metadata":"{}","source_html":"","image_url":""}
    body+=ui.media_editor(unrendered,p,stale,shared=True,shared_media=shared_media)
    body+='<div class="editor-field"><label>Article body</label></div><div id="toolbar" class="toolbar" role="toolbar" aria-label="Formatting tools">'+ui.formatting_buttons()+'</div><div id="rich-editor" class="rich-editor" role="textbox" aria-label="Article body" aria-multiline="true" data-editable="'+str(not stale).lower()+'" contenteditable="'+str(not stale).lower()+'">'+ui.sanitize(p["body_html"])+'</div></div>'
    body+='<aside><section class="panel metadata"><h3>Publication details</h3><span class="badge draft">'+(status(saved) if saved else "Unpublished")+'</span>'+select("category","Category",{"":"Choose a category",**CATEGORIES})+select("county","County / coverage",COUNTIES)+input_field("town","Town or location")+input_field("byline","Byline",required=True)+input_field("publish_on","Proposed Eastern publication date","date",True)+'<p class="muted">A proposed date does not schedule publication.</p><h3>Sponsorship</h3>'+input_field("sponsor_name","Sponsor name (optional)")+input_field("sponsor_url","Sponsor website (optional)","url")+'</section><section class="panel"><h3>Draft status</h3><p id="edit-status" class="muted">'+("Saved revision "+str(revision) if saved else "Not saved yet")+'</p>'
    if saved:
        body+='<a class="button secondary" href="/new-article-preview?'+esc(urlencode({"id":ident,"revision":revision}))+'">Review saved draft</a><p><a href="/new-article-export?'+esc(urlencode({"id":ident,"revision":revision}))+'">Download private draft JSON</a></p>'
    body+='</section></aside></div></form>'
    if approved and not stale and role=="publisher":
        body+='<section class="panel"><h3>Withdraw article</h3><p>Remove this article from the next private staging release. The draft and permalink reservation are retained.</p><form method="post" action="/new-article-withdraw-review"><input type="hidden" name="id" value="'+esc(ident)+'"><input type="hidden" name="revision" value="'+str(revision)+'"><input type="hidden" name="token" value="'+esc(csrf)+'"><button type="submit" class="secondary">Review withdrawal</button></form></section>'
    return body


def preview(saved, collision=False, *, csrf="", can_check=False, rehearsal=None, error="",creation_review=None):
    p=saved["payload"]; ident=saved["id"]; photos=json.loads(p["carousel_json"]);approved=current(saved) or withdrawn(saved)
    issues=[]
    if not p["teaser"]:issues.append("Add a teaser.")
    if not p["body"].strip():issues.append("Write the article body.")
    if not p["byline"]:issues.append("Enter a byline.")
    if not photos:issues.append("Choose a featured image.")
    for i,photo in enumerate(photos,1):
        if not photo.get("alt","").strip():issues.append("Add alternative text to photo "+str(i)+".")
    if not reserved_route(saved):issues.append("The headline cannot produce a canonical route.")
    if collision:issues.append("Proposed route already exists in the frozen archive.")
    e=ui.esc
    body='<div class="heading"><div><a href="'+e(link(ident))+'">Back to draft</a><h1>Saved draft preview</h1><p class="muted">Revision '+str(saved["revision"])+' · '+status(saved)+'</p></div></div><section class="panel"><h2>Preflight</h2>'
    if issues:body+='<ul>'+''.join('<li>'+e(x)+'</li>' for x in issues)+'</ul>'
    elif approved:body+='<p class="notice success">'+e(status(saved))+'. <a href="/staging-publication">Review staging publication</a></p>'
    else:body+='<p>Editorial fields are ready for review.</p>' 
    if not issues and not approved and can_check and csrf:
        body+='<form method="post" action="/new-article-engine-check"><input type="hidden" name="token" value="'+e(csrf)+'"><input type="hidden" name="id" value="'+e(ident)+'"><input type="hidden" name="revision" value="'+str(saved["revision"])+'"><button type="submit" class="secondary">Check with site engine</button></form><p class="muted">Read-only rehearsal of the exact saved revision. No approval, deployment or public upload.</p>'
    if error:body+='<p class="notice">'+e(error)+'</p>'
    if rehearsal:
        body+='<h3>Site-engine rehearsal passed</h3><ul>'+''.join('<li>'+e(check)+'</li>' for check in rehearsal["checks"])+'</ul><p>Proposed route: '+e(rehearsal["slug"])+'.html</p><p class="muted">Archive rows: '+str(rehearsal["archive_count_before"])+' → '+str(rehearsal["archive_count_after"])+' (disposable output only). '+str(rehearsal["photo_count"])+' verified photos.</p>'+('' if creation_review else '<p><strong>Still required before publication:</strong> '+e("; ".join(rehearsal["not_ready"]))+'.</p>')
    if creation_review and not approved and not issues:
        body+='<h3>Private article revision review</h3><p>The complete candidate projection passed. '+str(creation_review["projected_files"])+' files in the creation projection. The live website will not change.</p><form method="post" action="/new-article-approve"><input type="hidden" name="token" value="'+e(csrf)+'"><input type="hidden" name="review" value="'+e(creation_review["nonce"])+'"><label><input type="checkbox" name="private_consent" value="1" required> Approve this exact revision for private staging only.</label><p><button type="submit">'+('Approve article revision for staging' if saved.get('approved') else 'Approve new article for staging')+'</button></p></form><p class="muted">Approval locks this revision. Publishing is a separate action.</p>'
    body+='<p class="muted">'+('Reserved route: ' if saved.get('approved') else 'Suggested route: ')+e(reserved_route(saved))+('.html' if saved.get('approved') else '.html (not reserved)')+'</p></section><div class="editor-card rich-editor"><p class="muted">'+e(CATEGORIES[p["category"]])+' · '+e(p["publish_on"])+(' · '+e(p["town"]) if p["town"] else '')+'</p>'
    if p["sponsor_name"]:body+='<p><strong>Sponsored by '+e(p["sponsor_name"])+'</strong></p>'
    body+='<h1>'+e(p["headline"])+'</h1><p>'+e(p["teaser"])+'</p><p>By '+e(p["byline"])+'</p>'
    for photo in photos:
        url=photo["url"]; parts=urlsplit(url)
        if url.startswith("tct-media:"):src="/media/asset/"+url.removeprefix("tct-media:sha256:")
        elif parts.scheme=="https" and parts.hostname in ("treasurecoast.today","images.treasurecoast.today"):src=url
        else:src=""
        body+='<figure style="margin:20px 0">'+('<img style="max-width:100%;max-height:420px" src="'+e(src)+'" alt="'+e(photo.get("alt",""))+'">' if src else '<p class="muted">External photo preview unavailable.</p>')+'<figcaption>'+e(photo.get("caption",""))+' '+e(photo.get("credit",""))+'</figcaption></figure>'
    return body+ui.sanitize(p["body_html"])+'</div>'

def recovery_fields(values):
    """Never render submitted rich markup as HTML on a failed save."""
    body={k:values[k] for k in FIELDS if k in values}
    return '<section class="panel"><h2>Recover unsaved draft</h2><p>Copy your text or save this JSON before leaving this page. The last saved revision is unchanged.</p><textarea readonly rows="16" style="width:100%">'+ui.esc(json.dumps(body,ensure_ascii=False,indent=2))+'</textarea></section>'
