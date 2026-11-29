"""Read-only image recommendations for the primary-source shadow desk.

Actual source visuals are saved only to the isolated review directory. No production
image mirror, rotation state, archive, or site asset is written. The editor's
permission assumption applies to discovered relevant official photos and records;
provenance and accurate proposed/existing/file-photo labeling are still required.
"""
from __future__ import annotations
import hashlib
import json
import re
import time
from pathlib import Path
from urllib.parse import urljoin, urlsplit

MAX_IMAGE_BYTES = 8_000_000
MAX_PDF_BYTES = 32_000_000
MAX_SCAN_PAGES = 90
MAX_IMAGE_SECONDS = 45
MAX_DOCUMENT_FETCHES = 4
MAX_PREVIEWS = 3
SITE = "https://treasurecoast.today"
GOV_HOSTS = {
    "martin":{"martin.fl.us","www.martin.fl.us"},
    "psl":{"cityofpsl.com","www.cityofpsl.com"},
    "ircgov":{"indianriver.gov","www.indianriver.gov"},
    "irc_clerk":{"indianriver.gov","www.indianriver.gov"},
    "irc_notices":{"indianriver.gov","www.indianriver.gov"},
    "slc_clerk":{"stlucieco.gov","www.stlucieco.gov"},
    "sebastian":{"cityofsebastian.org","www.cityofsebastian.org"},
    "stuart":{"stuartfl.gov","www.stuartfl.gov"},
    "vero":{"covb.org","www.covb.org"},
}
STOP = set("about approval consideration proposed project projects amendment plan request official county city council commission meeting public staff report development ordinance resolution transportation annexation construction florida indian river saint lucie sebastian stuart road roads street avenue boulevard parkway residential commercial land use funding first second reading agenda district service services grant agreement program improvement improvements local state".split())
VISUAL = re.compile(r"\b(?:location map|vicinity map|parcel map|annexation map|site plan|concept plan|conceptual plan|master plan map|proposed (?:site|land use|zoning|boundary|alignment|development)|rendering|aerial (?:photo|view|map)|project (?:map|photo|rendering)|photograph|photo of|existing conditions)\b",re.I)
BAD = re.compile(r"\b(?:logo|seal|signature|letterhead|icon|avatar|banner|advertisement|qr code|social media|headshot|portrait|mugshot|arrest|victim|suspect|fatal|crash|missing person|obituary)\b",re.I)
CITIES = {"Port St. Lucie":"port-st-lucie","Sebastian":"sebastian","Stuart":"stuart","Vero Beach":"vero-beach","Fort Pierce":"fort-pierce"}
def clean(x):
    return " ".join(str(x or "").split())

def terms(text):
    return set(re.findall(r"[a-z0-9]{4,}", str(text).lower())) - STOP

def story_terms(item,draft):
    return terms(item["title"]+" "+draft["headline"])

def specific_match(text, anchors):
    matched = terms(text) & anchors
    return len(matched)>=2 or (len(matched)==1 and any(len(x)>=8 for x in matched))

def visual_kind(text):
    if re.search(r"\b(?:rendering|conceptual|concept plan|site plan)\b",text,re.I):
        return "official_plan_or_rendering"
    if re.search(r"\b(?:map|proposed (?:land use|zoning|boundary|alignment))\b",text,re.I):
        return "official_map"
    if re.search(r"\b(?:photo|photograph|aerial view|existing conditions)\b",text,re.I):
        return "official_photo"
    return "official_visual"

def image_allowed(url,item,allowed):
    try:
        u=urlsplit(url)
        return (u.scheme=="https" and not u.username and not u.password and u.port in (None,443)
                and (allowed(url,item["client"]) or u.hostname in GOV_HOSTS.get(item["client"],set())))
    except ValueError:
        return False

def official_get(session,url,item,allowed,get,cap):
    if not image_allowed(url,item,allowed):
        raise ValueError("Unapproved image source URL")
    if allowed(url,item["client"]):
        return get(session,url,item["client"],max_bytes=cap)
    with session.get(url,timeout=(5,10),stream=True,allow_redirects=False) as r:
        if r.status_code!=200:
            raise ValueError("Image source HTTP "+str(r.status_code))
        data=bytearray()
        for chunk in r.iter_content(16384):
            data.extend(chunk)
            if len(data)>cap:
                raise ValueError("Image source exceeds byte cap")
        return bytes(data)

def local_image_url(root,value):
    u=urlsplit(str(value or ""))
    if u.netloc and (u.scheme!="https" or u.hostname!="treasurecoast.today" or u.username or u.password or u.port not in (None,443)):
        return ""
    path=u.path
    if not path.startswith("/images/") or ".." in Path(path).parts or Path(path).suffix.lower() not in {".jpg",".jpeg",".png",".webp",".avif"}:
        return ""
    if not (root/path.lstrip("/")).is_file():
        return ""
    return SITE+path

def fallback_image(root,item,draft,used=()):
    """Read the same curated pool manifest as production; no rotation writes."""
    try:
        pools=json.loads((root/"data/editorial-image-library.json").read_text())["pools"]
    except (OSError,ValueError,KeyError,TypeError):
        pools={}
    text=draft["headline"]
    specific=[]
    if re.search(r"\b(?:school|campus|student|classroom)\b",text,re.I):
        specific.append("topics/schools")
    if re.search(r"\b(?:road|bridge|intersection|traffic|transportation|highway|boulevard|parkway)\b",text,re.I):
        specific.append("topics/roads-transportation")
    if re.search(r"\b(?:hospital|health|clinic)\b",text,re.I):
        specific.append("topics/health")
    if re.search(r"\b(?:flood|hurricane|storm|erosion|stormwater)\b",text,re.I):
        specific.append("topics/weather-environment")
    city=CITIES.get(item["jurisdiction"],"")
    order=specific+([f"cities/{city}"] if city else [])+["topics/local-government","general/treasure-coast"]
    for pool in order:
        urls=[url for p in pools.get(pool,[]) if (url:=local_image_url(root,p))]
        # Avoid misleading closure imagery when the story concerns a future plan.
        if pool=="topics/roads-transportation":
            urls=[u for u in urls if "closed" not in u.lower()]
        if urls:
            choices=[u for u in urls if u not in used] or urls
            index=int(hashlib.sha256(draft["headline"].encode()).hexdigest()[:8],16)%len(choices)
            return {"kind":"categorized_fallback","url":choices[index],"pool":pool,
                    "caption":"Illustrative file image; not a photograph of the specific proposed project.",
                    "credit":"Treasure Coast Today image library","review_required":False}
    category={"Martin County":"martin","St. Lucie County":"st_lucie","Indian River County":"indian_river"}.get(item["jurisdiction"],"local_gov")
    for name in (category,"local_gov","all"):
        for i in (1,2,3):
            if url:=local_image_url(root,f"/images/fallback/{name}-{i}.jpg"):
                return {"kind":"categorized_fallback","url":url,"caption":"Illustrative file image.","credit":"Treasure Coast Today image library","review_required":False}
    return {"kind":"no_usable_image","url":"","caption":"No verified local fallback found","credit":"","review_required":True}

def archive_image(root,item,draft,archive):
    anchors=story_terms(item,draft)
    for row in sorted((r for r in archive if isinstance(r,dict)),key=lambda r:str(r.get("date","")),reverse=True):
        headline=clean(row.get("headline"))
        if BAD.search(headline) or not specific_match(headline,anchors):
            continue
        value=row.get("image_url") or row.get("image") or row.get("imageUrl")
        try:
            url=local_image_url(root,value)
        except ValueError:
            continue
        if not url or "/editorial/" in url or "/fallback/" in url or not specific_match(urlsplit(url).path.replace("-"," ").replace("_"," "),anchors):
            continue
        return {"kind":"related_tct_file_photo","url":url,"caption":"File image from earlier TCT coverage; not a photograph of a new or completed proposal.",
                "credit":clean(row.get("image_credit")) or "Treasure Coast Today archive","prior_headline":headline,
                "prior_slug":row.get("slug"),"review_required":True}
    return None

def html_visuals(raw,base,item,draft,allowed):
    from bs4 import BeautifulSoup
    soup=BeautifulSoup(raw,"html.parser")
    anchors=story_terms(item,draft)
    results=[]
    for img in soup.select("main img, article img, #content img, figure img, img[alt]"):
        figure=img.find_parent("figure")
        caption=clean(" ".join([img.get("alt",""),img.get("title",""),figure.get_text(" ",strip=True) if figure else ""]))
        url=urljoin(base,img.get("src") or img.get("data-src") or "")
        if not caption or BAD.search(caption+" "+urlsplit(url).path) or not specific_match(caption,anchors) or not image_allowed(url,item,allowed):
            continue
        results.append({"url":url,"caption":caption[:400],"kind":visual_kind(caption),"source_url":base})
    # Follow only clearly item-specific official project pages, not generic menus.
    related=[]
    for a in soup.select("a[href]"):
        title=clean(a.get_text(" ",strip=True))
        url=urljoin(base,a["href"])
        if url!=base and image_allowed(url,item,allowed) and specific_match(title,anchors) and not BAD.search(title) and not re.search(r"\.(?:pdf|docx?|xlsx?|zip)$",urlsplit(url).path,re.I):
            related.append(url)
    return results[:5],list(dict.fromkeys(related))[:2]

def pdf_visual_pages(raw,item,draft,preferred=()):
    """Inspect actual PDF page text and visual geometry, not just attachment names."""
    import pymupdf
    anchors=story_terms(item,draft)
    results=[]
    with pymupdf.open(stream=raw,filetype="pdf") as doc:
        for n in range(min(len(doc),MAX_SCAN_PAGES)):
            page=doc[n]
            text=clean(page.get_text())
            # A reference to a map inside a prose report isn't a map caption.
            lines=[clean(x) for x in page.get_text().splitlines() if clean(x)]
            label=next((x for x in lines if 3<=len(x)<=160 and VISUAL.search(x) and not BAD.search(x)), "")
            if not label or not specific_match(text,anchors):
                continue
            images=page.get_image_info()
            has_large=any(i.get("width",0)>=480 and i.get("height",0)>=260 and pymupdf.Rect(i["bbox"]).get_area()>=page.rect.get_area()*.18 for i in images)
            # Vector plans/maps may contain no embedded raster image.
            vector_map=visual_kind(label) in {"official_map","official_plan_or_rendering"} and len(text)<2200 and len(page.get_drawings())>=10
            if not (has_large or vector_map):
                continue
            rank=(3 if specific_match(label,anchors) else 0)+(2 if n+1 in preferred else 0)+(2 if has_large else 0)
            results.append((rank,n,label,visual_kind(label)))
        return sorted(results,reverse=True)[:MAX_PREVIEWS]

def render_pdf_preview(raw,index,path):
    import pymupdf
    with pymupdf.open(stream=raw,filetype="pdf") as doc:
        page=doc[index]
        scale=min(2.0,1600/max(page.rect.width,page.rect.height))
        page.get_pixmap(matrix=pymupdf.Matrix(scale,scale),alpha=False).save(str(path))

def save_photo(raw,path):
    from PIL import Image
    from io import BytesIO
    with Image.open(BytesIO(raw)) as im:
        if im.width<480 or im.height<260 or im.width*im.height>24_000_000:
            raise ValueError("Image too small or oversized")
        im.thumbnail((1600,1600))
        im.convert("RGB").save(path,"JPEG",quality=86)

def recommend_images(session,item,draft,docs,archive,root,out,idx,used,allowed,get):
    fallback=fallback_image(root,item,draft,used)
    result={"status":"fallback_only","recommended":fallback,"fallback":fallback,"candidates":[],"errors":[],"permission_assumption":"Editor authorizes reuse of available official visuals; review relevance and attribution."}
    deadline=time.monotonic()+MAX_IMAGE_SECONDS
    urls=list(dict.fromkeys([item["url"]]+[d["url"] for d in docs if d.get("url") and d.get("id")!="meeting_item"]))
    official=[]; photos=[]; fetched=set()
    while urls and len(fetched)<MAX_DOCUMENT_FETCHES and time.monotonic()<deadline:
        url=urls.pop(0)
        if url in fetched or not image_allowed(url,item,allowed):
            continue
        fetched.add(url)
        try:
            raw=official_get(session,url,item,allowed,get,MAX_PDF_BYTES)
            if raw.startswith(b"%PDF"):
                preferred={d.get("page") for d in docs if d.get("url")==url}
                for _,page,label,kind in pdf_visual_pages(raw,item,draft,preferred):
                    if len(official)>=MAX_PREVIEWS or time.monotonic()>=deadline:
                        break
                    name=f"image-{idx}-document-{len(official)+1}.png"
                    render_pdf_preview(raw,page,out/name)
                    official.append({"kind":kind,"url":url,"page":page+1,"preview":name,
                                     "caption":label+" — official document visual; proposed or existing status must be confirmed.",
                                     "credit":item["jurisdiction"]+" official records","review_required":True})
            else:
                found,related=html_visuals(raw,url,item,draft,allowed)
                photos.extend(found)
                urls.extend(u for u in related if u not in fetched)
        except Exception as exc:
            result["errors"].append(f"{url}: {str(exc)[:150]}")
    government=[]
    for candidate in photos[:3]:
        if time.monotonic()>=deadline or len(government)>=2:
            break
        try:
            raw=official_get(session,candidate["url"],item,allowed,get,MAX_IMAGE_BYTES)
            name=f"image-{idx}-official-{len(government)+1}.jpg"
            save_photo(raw,out/name)
            government.append({**candidate,"preview":name,"credit":item["jurisdiction"]+" official website","review_required":True})
        except Exception as exc:
            result["errors"].append(f"{candidate['url']}: {str(exc)[:150]}")
    related=archive_image(root,item,draft,archive)
    result["candidates"]=official+government+([related] if related else [])
    if result["candidates"]:
        result["status"]="recommended_pending_visual_review"
        result["recommended"]=result["candidates"][0]
    return result
