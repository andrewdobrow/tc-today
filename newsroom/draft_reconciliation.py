"""Conservative source equivalence and explicit conflict review for shared drafts."""
import json
import newsroom as ui
from content_contract import ArticlePage, SITE, canonical_json,sha
from editorial_authority import hero

GROUPS=("headline","teaser","body","media")


def baseline(article):
    """Keep the exact archive row and editorial evidence, not related cards or
    surrounding HTML layout. Any change to known or unknown row fields blocks
    automatic transfer. The full checkout digest remains the staging identity.
    """
    row=json.loads(article["metadata"])
    evidence=ArticlePage(article["source_html"]).evidence()
    if (evidence["canonical_links"]!=[SITE+"/articles/"+article["slug"]+".html"]
        or evidence["body_count"]!=1 or not evidence["body_html"] or evidence["unclosed_body"]):
        raise ValueError("Ambiguous article source")
    gallery,warning=ui.source_gallery(article)
    if len(gallery)>ui.MAX_SLIDES:raise ValueError("Gallery source requires review")
    # Capture the entire hero structure as well as extracted captions/alt.
    hero_html=hero(article["source_html"]).group() if evidence["hero_images"] else None
    fingerprint=sha(canonical_json({"version":1,"archive":row,"evidence":evidence,"hero":hero_html}).encode())
    if len(canonical_json(gallery).encode())>120000:raise ValueError("Source gallery too large")
    return {"fingerprint":fingerprint,"source_gallery":gallery}


def valid(record):
    b=record.get("baseline")
    if b is None:return
    if not isinstance(b,dict) or not isinstance(b.get("fingerprint"),str) or len(b["fingerprint"])!=64 or any(c not in "0123456789abcdef" for c in b["fingerprint"]):
        raise ValueError("Invalid source baseline")
    if not isinstance(b.get("source_gallery"),list) or len(b["source_gallery"])>ui.MAX_SLIDES:
        raise ValueError("Invalid source baseline gallery")
    ui.normalize_gallery(b["source_gallery"])


def equivalent(record,article,current):
    return bool(record and record["publication_id"]==json.loads(article["metadata"])["publication_id"]
                and record.get("baseline") and record["baseline"]["fingerprint"]==current["fingerprint"]
                and not record.get("approved_digest") and not ui.source_gallery(article)[1])


def effective_gallery(record):
    p=record["payload"]
    if p["carousel_json"] is not None:return ui.normalize_gallery(json.loads(p["carousel_json"]))
    b=record.get("baseline")
    return b["source_gallery"] if b is not None else None


def merge_values(article,record,choices):
    """Always require explicit field selection from the refreshed source or
    preserved saved revision. Never manufacture a merge of article prose.
    """
    if set(choices)!=set(GROUPS) or any(x not in ("source","draft") for x in choices.values()):
        raise ValueError("Select source or draft for each editorial field")
    p=record["payload"]
    v={k:article[k] for k in ui.FIELDS}
    v["body_html"]=ui.sanitize(article["source_html"],extract=True) or ui.plain_html(article["body"])
    v["carousel"]=ui.source_gallery(article)[0]
    for k in ("headline","teaser"):
        if choices[k]=="draft":v[k]=p[k]
    if choices["body"]=="draft":
        v["body"]=p["body"];v["body_html"]=p["body_html"]
    if choices["media"]=="draft":
        gallery=effective_gallery(record)
        if gallery is None:raise ValueError("Old gallery baseline unavailable; use current source media")
        v["image_url"]=p["image_url"];v["carousel"]=gallery
    return v


def review_html(article,record,csrf,field):
    p=record["payload"];gallery=effective_gallery(record)
    def show(name,source,saved,allow=True):
        return ('<section class="panel"><h2>'+ui.esc(name.title())+'</h2><div class="overview-grid">'
          '<div><h3>Current published source</h3><pre style="white-space:pre-wrap;overflow-wrap:anywhere">'+ui.esc(source)+'</pre></div>'
          '<div><h3>Preserved saved draft</h3><pre style="white-space:pre-wrap;overflow-wrap:anywhere">'+ui.esc(saved)+'</pre></div></div>'
          '<label for="choice-'+name+'">Use in new draft</label><select id="choice-'+name+'" name="'+name+'" required>'
          '<option value="" selected disabled>Choose a version</option><option value="source">Current source</option>'
          +('<option value="draft">Saved draft</option>' if allow else '')+'</select></section>')
    photos=ui.source_gallery(article)[0]
    message='<p class="notice">The published article changed. Review each field before creating a new draft. The previous revision and any prior approval remain intact.</p>'
    body=message+'<form method="post" action="/reconcile">'+field("token",csrf)+field("slug",record["slug"])+field("revision",record["revision"])+field("old_digest",record["source_digest"])+field("new_digest",article["digest"])
    body+=show("headline",article["headline"],p["headline"])+show("teaser",article["teaser"],p["teaser"])
    body+=show("body",article["body"],p["body"])
    body+=show("media",json.dumps({"featured":article["image_url"],"gallery":photos},ensure_ascii=False,indent=2),
               json.dumps({"featured":p["image_url"],"gallery":gallery},ensure_ascii=False,indent=2) if gallery is not None else "Previous gallery unavailable. Download the saved draft if needed.",gallery is not None)
    return body+'<label><input type="checkbox" name="confirm" value="1" required> I reviewed the current reporting and selected the content for a new draft.</label><button>Create reconciled draft</button></form>'
