"""Reviewed legacy navigation/media repair. Run only on a disposable rehearsal.

Do not regenerate historical events, rewrite editorial copy, or invent a
terms-of-service substitute. Exact dated routes and known missing references.
"""
import argparse
import json
from pathlib import Path
import re
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"newsroom"))
from public_artifact import allowed, tracked

ORIGIN="https://treasurecoast.today"
RETIRED={
    "2026-07-25-st-lucie-mets-comeback-falls-short-15-14-mighty-mussels":("sports.html","/?cat=sports"),
    "2026-08-22-indian-river-county-creates-attainable-housing-trust-to-support-development":("indian_river.html","/indian-river/"),
    "2026-10-08-vero-beach-mermaid-brandee-anthony-turns-diving-skills-into-magical-underwater-e":("indian_river.html","/indian-river/"),
}
EVENTS={
 "2026-09-15-treasure-coast-weekend-events-sep-19-20":(
 "fa38627ef8ff7a0325-marine-flea-market-and-boat-sale.html",
 "06bfa77d7c04046178-bullfrogs-butterflies-family-barn-dance.html",
 "24949dd0223ea58fb5-joe-reid-heartland-band.html",
 "241c00287ea781a22e-rock-n-riverwalk.html",
 "d4a9d6f4ce5f25c671-the-artimus-pyle-band-honoring-ronnie-van-zant-s-lynyrd-skynyrd.html"),
 "2026-10-02-treasure-coast-weekend-events-oct-3-4":(
 "ef4993b718d3c0cf0e-30th-annual-bahamian-festival.html",
 "fd35510055b6aa2cf4-florida-creatives-market.html",
 "7e0b247eefe5ca3f23-oktoberfest.html",
 "57eea6ac237042fed4-jambush.html",
 "78f236497d6ebbdc0e-cruzin-to-fall-car-show-70-s-dance-party-with-special-salute-to-journe.html"),
}
FOOTER=re.compile(r"<footer\b[^>]*>.*?</footer>",re.I|re.S)
TYPO=re.compile(r'(?<=[\s"\'=>(])((?:https://(?:www\.)?treasurecoast\.today)?/images/)rogerdeanstadum2\.png(?=[\s"\'<),?#])')


def repair(root):
    if not (root/"images/rogerdeanstadium2.png").is_file() or (root/"images/rogerdeanstadum2.png").exists():
        raise ValueError("Stadium asset evidence changed")
    homepage=(root/"index.html").read_text()
    if not (root/"indian-river/index.html").is_file() or 'href="/?cat=sports"' not in homepage:
        raise ValueError("Replacement navigation unavailable")
    if not (root/"favicon.svg").is_file():
        raise ValueError("Replacement favicon unavailable")
    active=(root/"data/events.json").read_text()
    retention=(root/"data/events-retention.json").read_text()
    changes={}
    for rel in tracked(root):
        p=root/rel
        if not allowed(rel) or p.suffix not in {".html",".json",".xml"} or not p.is_file():
            continue
        old=p.read_text(encoding="utf-8"); new=old
        new=TYPO.sub(r"\1rogerdeanstadium2.png",new)
        if rel.startswith("articles/") and p.suffix==".html":
            def footer(m):
                result=m[0]
                for file,label in (("about.html","About"),("archive.html","Archive"),("events.html","Events"),("advertise.html","Advertise"),("privacy.html","Privacy")):
                    if not (root/file).is_file():raise ValueError("Missing footer destination "+file)
                    result=result.replace(f'href="{file}">{label}</a>',f'href="/{file}">{label}</a>')
                # Only the exact obsolete generic footer link; never rewrite
                # current subscription terms or other legal-policy links.
                result=result.replace('<a href="'+ORIGIN+'/terms.html">Terms</a>','')
                return result
            new=FOOTER.sub(footer,new)
            new=new.replace('<link rel="icon" href="/favicon.ico">','<link rel="icon" href="/favicon.svg" type="image/svg+xml">')
            # Match the old navigation component, never generic story links.
            # Only use a category if the current homepage exposes it. For a
            # retired category, explicitly relabel the link to the archive
            # rather than pretending a different topic is its replacement.
            new=new.replace(f'<a href="{ORIGIN}/news.html" class="article-back">&larr; Back to Plain</a>','<a href="/" class="article-back">&larr; Back to Treasure Coast Today</a>')
            def category(m):
                route="/?cat="+m[1]
                if f'href="{route}"' in homepage:
                    return m[0].replace(f"{ORIGIN}/news.html?cat={m[1]}",route,1)
                if not (root/"archive.html").is_file():
                    raise ValueError("Missing verified archive destination")
                return '<a href="/archive.html" class="article-more-link">Browse the news archive &rarr;</a>'
            new=re.sub(r'<a href="'+re.escape(ORIGIN)+r'/news\.html\?cat=([a-z0-9_-]+)" class="article-more-link">[^<>]+</a>',category,new)
            if p.stem in RETIRED:
                route,target=RETIRED[p.stem]
                if ORIGIN+"/"+route in new:
                    if 'content="noindex,nofollow"' not in new or not re.search(r'This article has been (?:removed|retired)',new) or new.count(ORIGIN+"/"+route)!=4:
                        raise ValueError("Unexpected retirement template: "+rel)
                    new=new.replace(ORIGIN+"/"+route,ORIGIN+target)
            for event in EVENTS.get(p.stem,()):
                event_path="events/"+event
                if (root/event_path).exists() or event.split("-",1)[0] in active or event.split("-",1)[0] in retention or event in retention:
                    continue
                pat=re.compile(r'<a href="'+re.escape(ORIGIN+"/"+event_path)+r'" target="_blank" rel="noopener">([^<>]+)</a>')
                new,n=pat.subn(r'<span class="tct-expired-event-link">\1 (listing expired)</span>',new)
                if n>1:raise ValueError("Ambiguous historical event link "+event_path)
        if new!=old:
            if p.suffix==".json":json.loads(new)
            changes[rel]=new
    for rel,new in changes.items():(root/rel).write_text(new,encoding="utf-8")
    return sorted(changes)

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,default=Path.cwd())
    p.add_argument("--disposable-checkout",action="store_true",required=True)
    args=p.parse_args()
    first=repair(args.root.resolve())
    if repair(args.root.resolve()):raise ValueError("Legacy repair is not idempotent")
    print("TCT_REVIEWED_LEGACY_REFERENCES "+json.dumps(first),flush=True)
