#!/usr/bin/env python3
"""Build TCT owned-audience, discovery, recirculation and local SEO features.

Runs after the core newsroom generator and event refresh.  This module deliberately
stays out of publication identity and article generation: it operates only on final
public presentation surfaces and deterministic archive/event metadata.
"""
from __future__ import annotations

import argparse
import html as html_lib
import json
import os
import re
import shutil
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import audience_discovery as discovery
from scripts.news_submission import ensure_submission_footer

SITE_URL = "https://treasurecoast.today"
NEWSLETTER_URL = "https://treasure-coast-today.kit.com/cb848255f8"
PREFERRED_SOURCE_URL = "https://www.google.com/preferences/source?q=treasurecoast.today"
PREFERRED_SOURCE_SCRIPT = "https://news.google.com/swg/js/v1/publisher.js"
COMMUNITY_PARTNER_URL = "https://www.facebook.com/groups/188814797289161"
COMMUNITY_PARTNER_IMAGE = "/images/tccn-circle.png"
COMMUNITY_PARTNER_NAME = "Treasure Coast Community News"
ASSET_VERSION = "1.13.9.129"

MEDIAVINE_SCRIPT_SRC = "//scripts.mediavine.com/tags/31bba1e2-0cf0-4381-8d83-ea54f9aa3bbf.js"
MEDIAVINE_SCRIPT_TAG = (
    '<script type="text/javascript" async="async" data-noptimize="1" data-cfasync="false" '
    f'src="{MEDIAVINE_SCRIPT_SRC}"></script>'
)


def _page_head(title: str, description: str, canonical_path: str = "", structured_data=None) -> str:
    canonical = f"{SITE_URL}{canonical_path}" if canonical_path else SITE_URL
    schema = ""
    if structured_data:
        schema = '<script type="application/ld+json">' + json.dumps(
            structured_data, ensure_ascii=False, separators=(",", ":")
        ) + '</script>'
    esc = html_lib.escape
    return f'''<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{esc(title)}</title>
<meta name="description" content="{esc(description, quote=True)}">
<link rel="canonical" href="{esc(canonical, quote=True)}">
<meta property="og:type" content="website">
<meta property="og:title" content="{esc(title, quote=True)}">
<meta property="og:description" content="{esc(description, quote=True)}">
<meta property="og:url" content="{esc(canonical, quote=True)}">
<meta property="og:site_name" content="Treasure Coast Today">
<meta property="og:image" content="{SITE_URL}/og-image.png">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:image" content="{SITE_URL}/og-image.png">
<meta name="geo.region" content="US-FL">
<meta name="geo.placename" content="Treasure Coast, Florida">
<link rel="icon" href="/favicon.png" type="image/png">
<link rel="stylesheet" href="/style.css?v={ASSET_VERSION}">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Fraunces:ital,opsz,wght@0,9..144,300;0,9..144,500;0,9..144,600;1,9..144,300&family=DM+Sans:opsz,wght@9..40,300;9..40,400;9..40,500;9..40,600;9..40,700;9..40,800&display=swap" rel="stylesheet">
{schema}
<script async src="https://www.googletagmanager.com/gtag/js?id=G-GLJY7M6F3G"></script>
<script>window.dataLayer=window.dataLayer||[];function gtag(){{dataLayer.push(arguments);}}gtag('js',new Date());gtag('config','G-GLJY7M6F3G');</script>'''


def _chrome_source() -> str:
    for name in ("about.html", "newsroom.html", "contact.html", "index.html"):
        path = ROOT / name
        if path.exists():
            text = path.read_text(encoding="utf-8", errors="ignore")
            if "site-masthead" in text and "<footer" in text:
                return text
    raise RuntimeError("No current TCT chrome page is available")


def _page_header(active: str = "") -> str:
    text = _chrome_source()
    match = re.search(
        r'<header\b[^>]*class=["\'][^"\']*site-masthead[^"\']*["\'][^>]*>.*?</header>',
        text,
        re.I | re.S,
    )
    if not match:
        raise RuntimeError("Current TCT masthead could not be extracted")
    header = match.group(0)
    header = re.sub(r'\s+active(?=["\'])', '', header)
    header = re.sub(r'\s+aria-current=["\']page["\']', '', header)
    if active:
        href = f'/?cat={active}'
        header = header.replace(
            f'href="{href}" class="cat-btn"',
            f'href="{href}" class="cat-btn active"',
            1,
        )
        header = header.replace(
            f'href="{href}" class="mobile-nav-link"',
            f'href="{href}" class="mobile-nav-link active"',
            1,
        )
    return header


def _page_footer() -> str:
    text = _chrome_source()
    match = re.search(
        r'<footer\b.*?</footer>\s*(?:<script\s+src=["\']/main\.js[^>]*></script>)?',
        text,
        re.I | re.S,
    )
    if not match:
        raise RuntimeError("Current TCT footer could not be extracted")
    footer = match.group(0)
    if '/main.js' not in footer:
        footer += f'\n<script src="/main.js?v={ASSET_VERSION}"></script>'
    # Direct official Kit embed; Kit controls all popup settings.
    kit_tag = ('<script async data-uid="bdf645fbde" '
               'src="https://treasure-coast-today.kit.com/bdf645fbde/index.js"></script>')
    if 'data-uid="bdf645fbde"' not in footer:
        footer = footer.replace('<script src="/main.js', kit_tag + '\n<script src="/main.js', 1)
    return ensure_submission_footer(footer)


def _normalize_mediavine_script(text: str) -> str:
    pattern = re.compile(
        r'<script\b[^>]*src=["\'](?:https?:)?//scripts\.mediavine\.com/'
        r'tags/31bba1e2-0cf0-4381-8d83-ea54f9aa3bbf\.js["\'][^>]*>\s*</script>\s*',
        re.I,
    )
    text = pattern.sub('', text)
    close = re.search(r'</head\s*>', text, re.I)
    if not close:
        return text
    return text[:close.start()] + MEDIAVINE_SCRIPT_TAG + '\n' + text[close.start():]


def _apply_mediavine_sitewide(root: Path) -> dict:
    scanned = updated = 0
    for path in root.rglob('*.html'):
        original = path.read_text(encoding='utf-8', errors='ignore')
        if '</head' not in original.lower():
            continue
        scanned += 1
        text = _normalize_mediavine_script(original)
        if text != original:
            path.write_text(text, encoding='utf-8')
            updated += 1
    return {"scanned": scanned, "updated": updated}


CITY_CONFIG = [
    {"name": "Stuart", "slug": "stuart", "county": "Martin", "county_key": "martin", "aliases": ["stuart"]},
    {"name": "Jensen Beach", "slug": "jensen-beach", "county": "Martin", "county_key": "martin", "aliases": ["jensen beach"]},
    {"name": "Palm City", "slug": "palm-city", "county": "Martin", "county_key": "martin", "aliases": ["palm city"]},
    {"name": "Hobe Sound", "slug": "hobe-sound", "county": "Martin", "county_key": "martin", "aliases": ["hobe sound"]},
    {"name": "Port St. Lucie", "slug": "port-st-lucie", "county": "St. Lucie", "county_key": "st_lucie", "aliases": ["port st. lucie", "port st lucie", "port saint lucie"]},
    {"name": "Fort Pierce", "slug": "fort-pierce", "county": "St. Lucie", "county_key": "st_lucie", "aliases": ["fort pierce"]},
    {"name": "Vero Beach", "slug": "vero-beach", "county": "Indian River", "county_key": "indian_river", "aliases": ["vero beach"]},
    {"name": "Sebastian", "slug": "sebastian", "county": "Indian River", "county_key": "indian_river", "aliases": ["sebastian"]},
    {"name": "Fellsmere", "slug": "fellsmere", "county": "Indian River", "county_key": "indian_river", "aliases": ["fellsmere"]},
]
CITY_BY_SLUG = {row["slug"]: row for row in CITY_CONFIG}
COUNTY_KEY_LABEL = {"martin": "Martin County", "st_lucie": "St. Lucie County", "indian_river": "Indian River County"}
COUNTY_LABEL_KEY = {v: k for k, v in COUNTY_KEY_LABEL.items()}

STOPWORDS = {
    "the","a","an","and","or","but","of","for","to","in","on","at","by","with","from","after","before","over","under","as","is","are","was","were","be","been","being","this","that","these","those","its","it","their","his","her","they","he","she","will","would","could","should","new","news","florida","county","treasure","coast","today","says","said"
}

PREFERRED_MARKER_START = "<!-- TCT_PREFERRED_SOURCE_START -->"
PREFERRED_MARKER_END = "<!-- TCT_PREFERRED_SOURCE_END -->"
BREADCRUMB_MARKER_START = "<!-- TCT_BREADCRUMB_START -->"
BREADCRUMB_MARKER_END = "<!-- TCT_BREADCRUMB_END -->"
BREADCRUMB_JSONLD_START = "<!-- TCT_BREADCRUMB_JSONLD_START -->"
BREADCRUMB_JSONLD_END = "<!-- TCT_BREADCRUMB_JSONLD_END -->"
MOST_READ_HOME_START = "<!-- TCT_MOST_READ_HOME_START -->"
MOST_READ_HOME_END = "<!-- TCT_MOST_READ_HOME_END -->"
LEGACY_RECIRC_START = "<!-- TCT_LEGACY_RECIRC_START -->"
LEGACY_RECIRC_END = "<!-- TCT_LEGACY_RECIRC_END -->"


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return
    path.write_text(text, encoding="utf-8")


def _replace_marker(text: str, start: str, end: str, replacement: str) -> str:
    pattern = re.compile(re.escape(start) + r".*?" + re.escape(end), re.I | re.S)
    if pattern.search(text):
        return pattern.sub(replacement, text, count=1)
    return text


def _clean_text(value) -> str:
    return re.sub(r"\s+", " ", html_lib.unescape(str(value or ""))).strip()


def _entry_county_keys(entry: dict) -> set[str]:
    keys: set[str] = set()
    for field in ("county_keys", "category_keys"):
        value = entry.get(field)
        if isinstance(value, list):
            keys.update(str(x).strip() for x in value if str(x).strip() in COUNTY_KEY_LABEL)
        elif isinstance(value, str):
            keys.update(x for x in re.split(r"[\s,]+", value) if x in COUNTY_KEY_LABEL)
    category_key = str(entry.get("category_key") or "")
    if category_key in COUNTY_KEY_LABEL:
        keys.add(category_key)
    category_label = str(entry.get("category_label") or "")
    if category_label in COUNTY_LABEL_KEY:
        keys.add(COUNTY_LABEL_KEY[category_label])
    return keys


def _word_match(text: str, alias: str) -> bool:
    pattern = r"(?<![A-Za-z0-9])" + re.escape(alias) + r"(?![A-Za-z0-9])"
    return bool(re.search(pattern, text, re.I))


def _entry_cities(entry: dict) -> list[dict]:
    text = " ".join([_clean_text(entry.get("headline")), _clean_text(entry.get("teaser"))])
    county_keys = _entry_county_keys(entry)
    found: list[dict] = []
    for city in CITY_CONFIG:
        if county_keys and city["county_key"] not in county_keys:
            # Avoid place-name false positives across counties, while still allowing
            # records that predate county metadata to be discovered by text.
            continue
        if any(_word_match(text, alias) for alias in city["aliases"]):
            found.append(city)
    return found


def _primary_city(entry: dict) -> dict | None:
    cities = _entry_cities(entry)
    if not cities:
        return None
    headline = _clean_text(entry.get("headline"))
    for city in cities:
        if any(_word_match(headline, alias) for alias in city["aliases"]):
            return city
    return cities[0]


def _entry_url(entry: dict) -> str:
    slug = str(entry.get("canonical_slug") or entry.get("slug") or "").strip()
    return f"/articles/{slug}.html" if slug else "#"


def _entry_date(entry: dict) -> str:
    return str(entry.get("date") or entry.get("first_published") or "")[:10]


def _date_label(raw: str) -> str:
    try:
        return datetime.strptime(raw[:10], "%Y-%m-%d").strftime("%b %-d, %Y")
    except Exception:
        return raw[:10]


def _render_story_card(entry: dict, *, compact: bool = False) -> str:
    esc = html_lib.escape
    image = str(entry.get("image_url") or "").strip()
    image_html = f'<img src="{esc(image, quote=True)}" alt="" loading="lazy">' if image else ""
    cls = "city-story-card city-story-card--compact" if compact else "city-story-card"
    activity_at, updated = _archive_editorial_activity(entry)
    original_date = _entry_date(entry)
    if updated and activity_at is not None:
        activity_date = activity_at.astimezone(ZoneInfo("America/New_York")).date().isoformat()
        date_html = (f'<time datetime="{esc(activity_date, quote=True)}" '
                     f'title="Originally published {esc(_date_label(original_date), quote=True)}">'
                     f'Updated {esc(_date_label(activity_date))}</time>')
    else:
        date_html = f"<time>{esc(_date_label(original_date))}</time>"
    return f'''<article class="{cls}">
  <a class="city-story-link" href="{esc(_entry_url(entry), quote=True)}">
    <div class="city-story-image">{image_html}</div>
    <div class="city-story-copy"><span class="city-story-category">{esc(str(entry.get("category_label") or "Local News"))}</span><h2>{esc(str(entry.get("headline") or ""))}</h2><p>{esc(_clean_text(entry.get("teaser")))}</p>{date_html}</div>
  </a>
</article>'''


def render_city_pages(archive: list[dict]) -> dict:
    rendered = 0
    skipped = 0
    counts = {}
    for city in CITY_CONFIG:
        matches = [e for e in archive if city["slug"] in {c["slug"] for c in _entry_cities(e)} and str(e.get("slug") or "")]
        matches.sort(key=_archive_activity_sort_key, reverse=True)
        counts[city["slug"]] = len(matches)
        if len(matches) < 3:
            skipped += 1
            continue
        latest = matches[:30]
        schema = {
            "@context": "https://schema.org",
            "@type": "CollectionPage",
            "name": f"{city['name']} News | Treasure Coast Today",
            "url": f"{SITE_URL}/{city['slug']}/",
            "description": f"Latest local news and updates from {city['name']}, Florida, from Treasure Coast Today.",
            "about": {"@type": "Place", "name": f"{city['name']}, Florida"},
            "mainEntity": {
                "@type": "ItemList",
                "itemListElement": [
                    {"@type": "ListItem", "position": i + 1, "url": f"{SITE_URL}{_entry_url(row)}", "name": row.get("headline", "")}
                    for i, row in enumerate(latest[:20])
                ],
            },
        }
        head = _page_head(
            f"{city['name']} News | Treasure Coast Today",
            f"Latest breaking news, government, crime, business, community and events coverage for {city['name']}, Florida.",
            f"/{city['slug']}/",
            structured_data=schema,
        )
        header = _page_header(active=city["county_key"])
        footer = _page_footer()
        sibling_links = " · ".join(
            f'<a href="/{other["slug"]}/">{html_lib.escape(other["name"])}</a>'
            for other in CITY_CONFIG if other["county_key"] == city["county_key"] and other["slug"] != city["slug"] and counts.get(other["slug"], 3) >= 3
        )
        cards = "\n".join(_render_story_card(row) for row in latest)
        page = f'''<!DOCTYPE html>
<html lang="en"><head>
{head}
</head><body>
{header}
<main class="city-page">
  <nav class="tct-breadcrumb" aria-label="Breadcrumb"><a href="/">Home</a><span aria-hidden="true">›</span><a href="/?cat={city['county_key']}">{city['county']} County</a><span aria-hidden="true">›</span><span aria-current="page">{html_lib.escape(city['name'])}</span></nav>
  <header class="city-page-hero"><span class="city-page-eyebrow">{city['county']} County</span><h1>{html_lib.escape(city['name'])} News</h1><p>Latest reporting and updates from {html_lib.escape(city['name'])}, Florida.</p></header>
  <div class="city-page-grid">{cards}</div>
  <nav class="city-sibling-links" aria-label="More {city['county']} County communities"><strong>More {city['county']} County:</strong> {sibling_links}</nav>
  <a class="city-county-more" href="/?cat={city['county_key']}">View all {city['county']} County news →</a>
</main>
{footer}
</body></html>'''
        out = ROOT / city["slug"] / "index.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(page, encoding="utf-8")
        rendered += 1
    return {"rendered": rendered, "skipped": skipped, "counts": counts}



def _archive_parse_datetime(raw) -> datetime | None:
    """Interpret persisted publication and verified update receipts in UTC."""
    if not raw:
        return None
    value = str(raw).strip()
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = parsedate_to_datetime(value)
        except (TypeError, ValueError, IndexError):
            return None
    if parsed.tzinfo is None:
        # A date-only record represents the original calendar date in Florida.
        parsed = parsed.replace(tzinfo=ZoneInfo("America/New_York"))
    return parsed.astimezone(timezone.utc)


def _archive_editorial_activity(entry: dict) -> tuple[datetime | None, bool]:
    """Match Latest News: original publication or a *validated* material update.

    Ignore lastmod, updated_at and ordinary corrections. A newer article body or
    changed headline alone is not evidence of a material update; only the
    explicit validation receipt can promote an existing story in chronology.
    """
    published = (
        _archive_parse_datetime(entry.get("first_published"))
        or _archive_parse_datetime(entry.get("date"))
    )
    if entry.get("meaningful_update_validated") is not True:
        return published, False
    updates = [
        timestamp
        for key in ("canonical_last_material_update_at", "last_meaningful_update_at")
        if (timestamp := _archive_parse_datetime(entry.get(key))) is not None
    ]
    if not updates:
        return published, False
    updated = max(updates)
    if published is not None and updated <= published:
        return published, False
    return updated, True


def _archive_activity_sort_key(entry: dict):
    activity, _ = _archive_editorial_activity(entry)
    return (
        activity or datetime.min.replace(tzinfo=timezone.utc),
        str(entry.get("slug") or ""),
    )

def render_searchable_archive(archive: list[dict]) -> dict:
    by_month: dict[tuple[str, str], list[dict]] = defaultdict(list)
    rows = []
    for e in sorted(archive, key=_archive_activity_sort_key, reverse=True):
        if not str(e.get("slug") or "").strip():
            continue
        activity_at, updated = _archive_editorial_activity(e)
        activity_date = (
            activity_at.astimezone(ZoneInfo("America/New_York")).date().isoformat()
            if activity_at is not None else _entry_date(e)
        )
        try:
            key = activity_date[:7]
            label = datetime.strptime(key, "%Y-%m").strftime("%B %Y")
        except Exception:
            key, label = "recent", "Recent"
        cities = _entry_cities(e)
        city_slugs = " ".join(c["slug"] for c in cities)
        county_keys = " ".join(sorted(_entry_county_keys(e)))
        record = dict(e)
        record["_city_slugs"] = city_slugs
        record["_county_keys"] = county_keys
        record["_archive_activity_date"] = activity_date
        record["_archive_updated"] = updated
        by_month[(key, label)].append(record)
        rows.append(record)
    month_html = []
    for (_, label), entries in sorted(by_month.items(), reverse=True):
        items = []
        for e in entries:
            search = _clean_text(" ".join([str(e.get("headline") or ""), str(e.get("teaser") or ""), e.get("_city_slugs", ""), e.get("_county_keys", "")])).lower()
            original_date = _entry_date(e)
            activity_date = e["_archive_activity_date"]
            update_label = f"Updated {activity_date}" if e["_archive_updated"] else original_date
            original_title = f' title="Originally published {html_lib.escape(original_date, quote=True)}"' if e["_archive_updated"] else ""
            update_flag = '<span class="archive-update-flag">Updated</span> ' if e["_archive_updated"] else ""
            items.append(f'''<li class="archive-item" data-archive-item data-search="{html_lib.escape(search, quote=True)}" data-category="{html_lib.escape(str(e.get('category_key') or ''), quote=True)}" data-counties="{html_lib.escape(e.get('_county_keys',''), quote=True)}" data-cities="{html_lib.escape(e.get('_city_slugs',''), quote=True)}" data-date="{html_lib.escape(activity_date, quote=True)}" data-published="{html_lib.escape(original_date, quote=True)}">
<a href="{html_lib.escape(_entry_url(e), quote=True)}" class="archive-link"><span class="archive-cat">{html_lib.escape(str(e.get('category_label') or 'Local News'))}</span><span class="archive-story-headline">{update_flag}{html_lib.escape(str(e.get('headline') or ''))}</span><span class="archive-date"{original_title}>{html_lib.escape(update_label)}</span></a></li>''')
        month_html.append(f'<section class="archive-month" data-archive-month><h2 class="archive-month-label">{html_lib.escape(label)}</h2><ul class="archive-list">{"".join(items)}</ul></section>')

    category_options = sorted({(str(e.get("category_key") or ""), str(e.get("category_label") or "")) for e in rows if e.get("category_key") and e.get("category_label")})
    city_options = "".join(f'<option value="{c["slug"]}">{html_lib.escape(c["name"])}</option>' for c in CITY_CONFIG)
    category_option_html = "".join(f'<option value="{html_lib.escape(k, quote=True)}">{html_lib.escape(v)}</option>' for k,v in category_options)
    head = _page_head("Article Archive | Treasure Coast Today", "Search and browse Treasure Coast Today local news by keyword, county, city, category and date.", "/archive.html")
    page = f'''<!DOCTYPE html><html lang="en"><head>{head}
<style>.archive-update-flag{{display:inline-block;margin-right:.35em;font-family:inherit;font-size:.7em;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:var(--accent);white-space:nowrap}}</style></head><body>
{_page_header(active='archive')}
<main><div class="archive-wrap archive-wrap--searchable">
<span class="archive-eyebrow">Archive</span><h1 class="archive-page-title">Search TCT News</h1><p class="archive-sub">Search every published Treasure Coast Today story, or browse new stories and verified substantive updates in chronological order.</p>
<form class="archive-search-panel" data-archive-form onsubmit="return false">
<label class="archive-search-keyword"><span>Keyword</span><input type="search" data-archive-query placeholder="Search headlines and story summaries" autocomplete="off"></label>
<label><span>County</span><select data-archive-county><option value="">All counties</option><option value="martin">Martin County</option><option value="st_lucie">St. Lucie County</option><option value="indian_river">Indian River County</option></select></label>
<label><span>City</span><select data-archive-city><option value="">All cities</option>{city_options}</select></label>
<label><span>Category</span><select data-archive-category><option value="">All categories</option>{category_option_html}</select></label>
<label><span>From</span><input type="date" data-archive-from></label><label><span>To</span><input type="date" data-archive-to></label>
<div class="archive-search-actions"><strong><span data-archive-count>{len(rows)}</span> stories</strong><button type="button" data-archive-reset>Reset</button></div>
</form>
<div class="archive-no-results" data-archive-empty hidden>No stories match those filters.</div>
<div data-archive-results>{''.join(month_html)}</div>
</div></main>
{_page_footer()}
<script data-tct-archive-search>
(() => {{
 const q=document.querySelector('[data-archive-query]'), county=document.querySelector('[data-archive-county]'), city=document.querySelector('[data-archive-city]'), cat=document.querySelector('[data-archive-category]'), from=document.querySelector('[data-archive-from]'), to=document.querySelector('[data-archive-to]'), count=document.querySelector('[data-archive-count]'), empty=document.querySelector('[data-archive-empty]'), reset=document.querySelector('[data-archive-reset]');
 const items=[...document.querySelectorAll('[data-archive-item]')], months=[...document.querySelectorAll('[data-archive-month]')];
 function apply() {{ const needle=(q.value||'').trim().toLowerCase(); let visible=0; items.forEach(item=>{{ const ok=(!needle||item.dataset.search.includes(needle))&&(!county.value||(item.dataset.counties||'').split(/\\s+/).includes(county.value))&&(!city.value||(item.dataset.cities||'').split(/\\s+/).includes(city.value))&&(!cat.value||item.dataset.category===cat.value)&&(!from.value||item.dataset.date>=from.value)&&(!to.value||item.dataset.date<=to.value); item.hidden=!ok; if(ok) visible++; }}); months.forEach(m=>m.hidden=!m.querySelector('[data-archive-item]:not([hidden])')); count.textContent=String(visible); empty.hidden=visible!==0; }}
 [q,county,city,cat,from,to].forEach(el=>el.addEventListener(el===q?'input':'change',apply)); reset.addEventListener('click',()=>{{q.value='';county.value='';city.value='';cat.value='';from.value='';to.value='';apply();q.focus();}}); apply();
}})();
</script>
</body></html>'''
    (ROOT / "archive.html").write_text(page, encoding="utf-8")
    return {"stories": len(rows), "months": len(by_month)}


def render_news_tip_page() -> None:
    title = "Submit News Tips & Press Releases | Treasure Coast Today"
    description = "Submit news tips, press releases, community announcements and story ideas to Treasure Coast Today in Martin, St. Lucie and Indian River counties."
    schema = {"@context": "https://schema.org", "@type": "ContactPage", "name": title, "url": f"{SITE_URL}/news-tip.html", "description": description}
    head = _page_head(title, description, "/news-tip.html", structured_data=schema)
    page = f'''<!DOCTYPE html><html lang="en"><head>{head}
<link rel="stylesheet" href="/news-tip.css?v=1"></head><body>
{_page_header(active='')}
<main class="news-tip-page"><div class="news-tip-shell">
<nav class="tct-breadcrumb" aria-label="Breadcrumb"><a href="/">Home</a><span aria-hidden="true">›</span><a href="/newsroom.html">Newsroom</a><span aria-hidden="true">›</span><span aria-current="page">News Tips &amp; Press Releases</span></nav>
<header class="news-tip-hero"><span class="news-tip-eyebrow">TCT Newsroom</span><h1>Submit News Tips &amp; Press Releases</h1><p>Treasure Coast Today welcomes news tips, press releases, community announcements and story ideas from residents, businesses, nonprofit organizations and government agencies across Martin, St. Lucie and Indian River counties.</p></header>
<section class="news-tip-contact-card" aria-labelledby="news-tip-contact-title">
  <div class="news-tip-contact-action">
    <h2 id="news-tip-contact-title">Email the TCT newsroom</h2>
    <p>Send your news tip or press release directly to <a href="mailto:tips@treasurecoast.today">tips@treasurecoast.today</a>.</p>
    <a class="news-tip-email-button" href="mailto:tips@treasurecoast.today?subject=News%20tip%20or%20press%20release%20for%20Treasure%20Coast%20Today">Email a news tip or press release</a>
  </div>
  <div class="news-tip-contact-checklist">
    <h3>What to include</h3>
    <ul>
      <li>Include relevant dates, locations, contact information and supporting links.</li>
      <li>Attach photos, documents or other materials to your email and include photo credits and permission to publish.</li>
    </ul>
  </div>
</section>
<div class="news-tip-layout">
  <div class="news-tip-editorial">
    <section class="news-tip-section">
      <h2>News tips and story ideas</h2>
      <p>Tell us about breaking news, public safety issues, local government decisions, potential investigations or other stories that matter to your community.</p>
      <p>Explain what happened, where and when, why it matters and how you know about it.</p>
      <div class="news-tip-useful">
        <h3>What makes a useful tip?</h3>
        <p>Specific details help: names, dates, locations, public documents, photos and how you learned about the situation.</p>
      </div>
    </section>
    <section class="news-tip-section">
      <h2>Press releases and community announcements</h2>
      <p>We welcome local business openings and developments, nonprofit initiatives, government announcements and other newsworthy developments.</p>
      <p>Include the full release, its relevance to the Treasure Coast and a contact for follow-up questions.</p>
      <p class="news-tip-policy">Editorial submissions are reviewed independently. Sending a tip or press release does not guarantee publication.</p>
    </section>
  </div>
  <aside class="news-tip-aside">
    <section class="news-tip-secondary">
      <h2>Community events</h2>
      <p>To submit an upcoming public event for calendar consideration, visit our <a href="/events.html">Events page</a> for submission instructions.</p>
    </section>
    <section class="news-tip-secondary">
      <h2>Advertising &amp; sponsored content</h2>
      <p>For paid promotional coverage, including Community Spotlight articles and event promotions, please visit our <a href="/advertise.html">Advertising page</a>.</p>
      <p>Paid placements are separate from editorial submissions.</p>
    </section>
    <section class="news-tip-secondary news-tip-safety">
      <h2>Emergency?</h2>
      <p>Do not use email for emergencies. Call 911 or the appropriate local agency.</p>
      <p class="news-tip-privacy">Avoid sending sensitive personal information unless it is necessary to understand the tip. Your email is sent through your own email provider directly to Treasure Coast Today.</p>
    </section>
  </aside>
</div>
</div></main>
{_page_footer()}
</body></html>'''
    (ROOT / "news-tip.html").write_text(page, encoding="utf-8")


# Ignore general geography and newsroom vocabulary when identifying a *subject*
# match. County/city proximity is useful for ordering meaningful candidates, but
# must never create a recommendation by itself.
RECIRCULATION_TOPIC_NOISE = frozenset({
    "martin", "lucie", "indian", "river", "stuart", "jensen", "vero", "beach",
    "port", "palm", "fort", "pierce", "hobe", "sound", "florida", "county",
    "residents", "resident", "officials", "official", "local", "area",
    "police", "deputies", "sheriff", "city", "man", "woman", "year", "years",
    "old", "new", "news", "report", "reports", "updated", "today",
    "details", "latest", "update", "updates", "announces", "announced",
    "family", "families", "seeks", "seeking", "seek", "questions", "question",
    "calls", "call", "urges", "urge", "says", "said", "concerns", "concern",
    "following", "prompts", "push", "pushes", "demands", "demand",
    "breaks", "ground", "million", "billion", "project", "projects", "approves", "approved",
})
RECIRCULATION_NORMALIZATION = {
    "sidewalks": "sidewalk", "streets": "street", "roads": "road",
    "pedestrians": "pedestrian", "walking": "walk", "walks": "walk",
    "crashes": "crash", "crashed": "crash", "drivers": "driver",
    "schools": "school", "students": "student", "flooding": "flood",
    "flooded": "flood", "closures": "closure", "closed": "closure",
    "homes": "home", "families": "family", "injuries": "injury",
    "apartments": "apartment", "townhouses": "townhouse", "developments": "development", "developers": "developer",
    "killed": "death", "deaths": "death", "fatal": "death",
}
# These are *secondary* signals: a shared topic helps connect stories that
# describe the same issue using different headlines. County/category recency
# provides the safety net when no truly related story is available.
RECIRCULATION_TOPICS = {
    "flood": {"flood", "drainage", "stormwater", "runoff", "waterlogged", "storm"},
    "roads": {"road", "sidewalk", "pedestrian", "walk", "traffic", "crosswalk",
              "street", "intersection", "speeding", "lighting", "crossing"},
    "housing": {"housing", "zoning", "landuse", "development", "developer",
                "subdivision", "residential", "affordable", "apartment"},
    "school": {"school", "student", "teacher", "classroom", "district", "education"},
    "weather": {"hurricane", "tornado", "storm", "erosion", "beach", "coastal"},
    "government": {"commission", "council", "ordinance", "budget", "tax", "vote"},
    "health": {"hospital", "health", "medical", "patient", "clinic"},
    "fire": {"firefighter", "firefighters", "fire", "rescue", "department"},
}


def _token_set(entry: dict) -> set[str]:
    text = _clean_text(" ".join([str(entry.get("headline") or ""), str(entry.get("teaser") or "")])).lower()
    return {t for t in re.findall(r"[a-z0-9']+", text) if len(t) >= 4 and t not in STOPWORDS}


def _recirculation_subject_tokens(entry: dict) -> set[str]:
    if "_tct_subject_tokens" in entry:
        return entry["_tct_subject_tokens"]
    # Headlines, not boilerplate teasers, drive relatedness. Normalize before
    # filtering so "families" is also recognized as generic "family".
    tokens = _token_set({"headline": entry.get("headline"), "teaser": ""})
    return {
        normalized
        for token in tokens
        if (normalized := RECIRCULATION_NORMALIZATION.get(token, token))
        not in RECIRCULATION_TOPIC_NOISE
    }


def _recirculation_topics(entry: dict) -> set[str]:
    if "_tct_topics" in entry:
        return entry["_tct_topics"]
    tokens = _recirculation_subject_tokens(entry)
    return {topic for topic, keywords in RECIRCULATION_TOPICS.items() if tokens & keywords}


# A specific news subject outranks incidental setting (school, road, etc.).
# ICE must be recognized as an acronym, not the common word ice.
RECIRCULATION_SPECIFIC = {
    "immigration": re.compile(r"\b(?:immigration|immigrant[s]?|deport(?:ed|ation|ing)?|migrant[s]?)\b|\bICE\b(?=\s+(?:custody|agent[s]?|detention|arrest[s]?|officer[s]?|raid[s]?))|\b(?:U\.S\.\s+)?Immigration and Customs Enforcement\b", re.I),
    "school_disruption": re.compile(r"\b(?:school[s]?|district|student[s]?)\b.*\b(?:clos(?:e[sd]?|ing|ure[s]?)|dismiss(?:al|ed|ing)?|cancel(?:s|ed|led|lation[s]?)?|flood(?:ing|ed)?|rain|storm)\b|\b(?:flood(?:ing|ed)?|rain|storm)\b.*\b(?:school[s]?|student[s]?)\b", re.I),
}

def _specific_recirculation_topics(entry: dict) -> set[str]:
    if "_tct_specific_topics" in entry:
        return entry["_tct_specific_topics"]
    text = str(entry.get("headline") or "")
    # Avoid entertainer/weather references to ice, even if capitalization varies.
    return {key for key, pattern in RECIRCULATION_SPECIFIC.items() if pattern.search(text)}

def _followup_edition_pair(entry: dict, candidate: dict) -> bool:
    # Calendar and sitemap-only invocations do not require the editorial engine.
    # Import the edition contract only when real receipt-bearing coverage exists.
    if not (entry.get("followup_publication_receipt") or candidate.get("followup_publication_receipt")):
        return False
    from tct_engine.followup_publication import edition_pair

    return edition_pair(entry, candidate)


def _related_strength(entry: dict, candidate: dict) -> tuple[bool, bool, int, bool]:
    """Identity, series, number of shared meaningful terms, shared topic."""
    event = str(entry.get("editorial_event_key") or "").strip()
    anchor = str(entry.get("incident_anchor_key") or "").strip()
    series = str(entry.get("custom_series_key") or "").strip()
    same_story = bool(
        _followup_edition_pair(entry, candidate) or (event and event == str(candidate.get("editorial_event_key") or "").strip())
        or (anchor and anchor == str(candidate.get("incident_anchor_key") or "").strip())
    )
    same_series = bool(series and series == str(candidate.get("custom_series_key") or "").strip())
    overlap = len(_recirculation_subject_tokens(entry) & _recirculation_subject_tokens(candidate))
    left, right = _specific_recirculation_topics(entry), _specific_recirculation_topics(candidate)
    if left or right:
        # A generic school connection cannot override a different core subject.
        same_topic = bool(left & right)
        overlap = max(overlap, 2) if same_topic else 0
    else:
        same_topic = bool(_recirculation_topics(entry) & _recirculation_topics(candidate))
    return same_story, same_series, overlap, same_topic


def _strong_related_match(entry: dict, candidate: dict) -> bool:
    """A mid-story link needs an actual topical connection, not mere geography."""
    if _followup_edition_pair(entry, candidate):
        return True
    story, series, overlap, topic = _related_strength(entry, candidate)
    if discovery.same_incident(entry, candidate):
        return True
    # A short-lived disruption or isolated crash is never substantive
    # background for an unrelated article, even while the alert is fresh.
    if discovery.recommendation_kind(candidate) != 'durable':
        return False
    if discovery.transport_background(entry):
        return discovery.transport_background(candidate) or story or series
    if discovery.education_outcomes(entry):
        return discovery.education_background(candidate) or story or series
    named = bool({s.casefold() for s in discovery.named_subjects(entry)} & {s.casefold() for s in discovery.named_subjects(candidate)})
    substantive = bool(discovery.recommendation_topics(entry) & discovery.recommendation_topics(candidate))
    specific_conflict = bool(_specific_recirculation_topics(entry) | _specific_recirculation_topics(candidate)) and not bool(_specific_recirculation_topics(entry) & _specific_recirculation_topics(candidate))
    return story or series or (not specific_conflict and (named or substantive or overlap >= 2 or (topic and overlap >= 1)))


def _related_entries(entry: dict, candidates: list[dict], limit: int = 5, *, now=None, expiry_by_slug=None) -> tuple[str, list[dict]]:
    """Genuine story connections first; otherwise choose the same city/county.

    In particular, *never* leave the sidebar and Read Next empty merely because
    no headline shares two words. Fall back to geographic relevance rather than
    arbitrary same-category stories from other parts of Florida.
    """
    now = now or datetime.now(timezone.utc)
    current_slug = str(entry.get("canonical_slug") or entry.get("slug") or "")
    current_cities = entry["_tct_cities"] if "_tct_cities" in entry else {c["slug"] for c in _entry_cities(entry)}
    current_counties = entry["_tct_counties"] if "_tct_counties" in entry else _entry_county_keys(entry)
    current_dt = entry.get("_tct_date_dt")
    if "_tct_date_dt" not in entry:
        try:
            current_dt = datetime.strptime(_entry_date(entry), "%Y-%m-%d")
        except (ValueError, TypeError):
            current_dt = None
    current_category = str(entry.get("category_key") or "")
    strongly_related = []
    geographic_fallback = []
    regional_fallback = []
    seen: set[str] = set()
    for candidate in candidates:
        slug = str(candidate.get("canonical_slug") or candidate.get("slug") or "")
        if not slug or slug == current_slug or slug in seen:
            continue
        if candidate.get("sponsored") or candidate.get("is_sponsored"):
            continue
        if not str(candidate.get("headline") or "").strip() or not _entry_date(candidate):
            continue
        if expiry_by_slug is not None and slug in expiry_by_slug:
            deadline = expiry_by_slug[slug]
            eligible = deadline is None or now < deadline or discovery.same_incident(entry, candidate)
        else:
            eligible = discovery.recommendation_eligible(entry, candidate, now)
        direct_edition = _followup_edition_pair(entry, candidate)
        if not eligible and not direct_edition:
            continue
        candidate_cities = candidate["_tct_cities"] if "_tct_cities" in candidate else {c["slug"] for c in _entry_cities(candidate)}
        candidate_counties = candidate["_tct_counties"] if "_tct_counties" in candidate else _entry_county_keys(candidate)
        same_city = bool(current_cities & candidate_cities)
        same_county = bool(current_counties & candidate_counties)
        same_category = bool(current_category and current_category == candidate.get("category_key"))
        same_story, same_series, overlap, topic = _related_strength(entry, candidate)
        specific_match = bool(_specific_recirculation_topics(entry) & _specific_recirculation_topics(candidate))
        if not (same_story or same_series or specific_match) and (
            ("immigration" in _specific_recirculation_topics(entry) and "school_disruption" in _specific_recirculation_topics(candidate))
            or ("school_disruption" in _specific_recirculation_topics(entry) and "immigration" in _specific_recirculation_topics(candidate))
        ):
            continue
        dt = candidate.get("_tct_date_dt")
        if "_tct_date_dt" not in candidate:
            try:
                dt = datetime.strptime(_entry_date(candidate), "%Y-%m-%d")
            except (ValueError, TypeError):
                dt = None
        timestamp = dt.toordinal() if dt else 0
        named = bool({s.casefold() for s in discovery.named_subjects(entry)} & {s.casefold() for s in discovery.named_subjects(candidate)})
        substantive = bool(discovery.recommendation_topics(entry) & discovery.recommendation_topics(candidate))
        if _strong_related_match(entry, candidate):
            # A real follow-up always outranks merely geographic suggestions.
            strength = (20000 if direct_edition else 0) + (10000 if same_story else 0) + (5000 if same_series else 0)
            strength += min(overlap, 6) * 80 + (20 if topic else 0)
            strength += 300 if specific_match else 0
            strength += 450 if named else 0
            strength += 180 if substantive else 0
            strength += 50 if substantive and same_county else 0
            if discovery.transport_background(entry) and discovery.transport_background(candidate):
                strength += 450 if same_county else 100
                strength += 150 if same_city else 0
            if discovery.education_outcomes(entry) and discovery.education_background(candidate):
                strength += 650 if same_county else 100
                strength += 350 if discovery.education_outcomes(candidate) else 0
            # Prefer recent coverage when relevance is otherwise comparable.
            age = abs((current_dt - dt).days) if current_dt and dt else 0
            if not (same_story or same_series):
                strength -= min(age, 180) * (1 if (specific_match or named or substantive) else 3)
            strength += (12 if same_city else 0) + (6 if same_county else 0)
            strongly_related.append((-strength, -timestamp, slug, candidate))
        elif same_city or same_county:
            # Pure location fallback: city first, then county; recent before
            # older headlines. Category is only a tie-breaker, not permission
            # to recommend stories from unrelated counties.
            geographic_fallback.append((
                0 if same_city else 1,
                -timestamp,
                0 if same_category else 1, slug, candidate,
            ))
        else:
            # Last-resort regional discovery when locality metadata is missing
            # or the recent candidate pool lacks enough same-county stories.
            # Never label these items as the same developing news event.
            regional_fallback.append((-timestamp, 0 if same_category else 1, slug, candidate))
        seen.add(slug)

    strongly_related.sort(key=lambda row: row[:3])
    geographic_fallback.sort(key=lambda row: row[:4])
    regional_fallback.sort(key=lambda row: row[:3])
    selected = [row[3] for row in strongly_related[:limit]]
    selected.extend(row[4] for row in geographic_fallback[:max(0, limit - len(selected))])
    selected.extend(row[3] for row in regional_fallback[:max(0, limit - len(selected))])
    if strongly_related and selected:
        first = selected[0]
        story, series, _, _ = _related_strength(entry, first)
        title = "More on this story" if story or series else "Related Coverage"
    elif len(current_counties) == 1:
        county = next(iter(current_counties))
        title = f"More from {COUNTY_KEY_LABEL[county]}"
    elif len(current_cities) == 1:
        city = next(iter(current_cities))
        title = f"More from {CITY_BY_SLUG[city]['name']}"
    else:
        title = "More Local News"
    return title, selected



def _render_related_section(title: str, rows: list[dict]) -> str:
    items = "".join(
        f'<li class="related-item"><a class="related-link" data-tct-recirculation-link="sidebar" href="{html_lib.escape(_entry_url(row), quote=True)}"><span class="related-headline">{html_lib.escape(str(row.get("headline") or ""))}</span><span class="related-date">{html_lib.escape(_entry_date(row))}</span></a></li>'
        for row in rows
    )
    # An empty panel is a UI defect. Hide it rather than render a border,
    # heading and lonely filler text when the archive is genuinely empty.
    if not items:
        return ""
    return f'<section class="related-section related-section--smart"><h2 class="related-title">{html_lib.escape(title)}</h2><ul class="related-list">{items}</ul><a class="related-more-link" href="/archive.html">Search all TCT stories →</a></section>'


RECIRCULATION_START = "<!-- TCT_ARTICLE_RECIRCULATION_START -->"
RECIRCULATION_END = "<!-- TCT_ARTICLE_RECIRCULATION_END -->"


def _recirculation_image(entry: dict) -> str:
    image = str(entry.get("image_url") or "").strip()
    if image.startswith(("https://", "http://", "/images/")):
        return (
            f'<img src="{html_lib.escape(image, quote=True)}" alt="" '
            'loading="lazy" decoding="async">'
        )
    return ""


RECIRCULATION_INLINE_START = "<!-- TCT_ARTICLE_INLINE_RECOMMENDATION_START -->"
RECIRCULATION_INLINE_END = "<!-- TCT_ARTICLE_INLINE_RECOMMENDATION_END -->"


def _render_inline_recirculation(row: dict, label: str = "ALSO READ") -> str:
    """One clearly editorial text link; no ad controls, images or paragraph splitting."""
    href = html_lib.escape(_entry_url(row), quote=True)
    headline = html_lib.escape(str(row.get("headline") or ""))
    return (
        RECIRCULATION_INLINE_START
        + '<aside class="tct-related-inline" data-tct-recirculation="inline" '
          'aria-label="Related local reporting">'
          f'<span class="tct-related-inline-label">{html_lib.escape(label)}</span>'
        + f'<a href="{href}" data-tct-recirculation-link="inline">{headline}'
          '<span aria-hidden="true"> &rarr;</span></a></aside>'
        + RECIRCULATION_INLINE_END
    )


def _render_article_recirculation(rows: list[dict]) -> str:
    """Render at most three Read Next cards after the article body.

    The mid-story link, when eligible, is handled separately. No link appears
    twice across the mid-story and post-story modules.
    """
    if not rows:
        return ""
    cards = []
    for row in rows[:3]:
        target = html_lib.escape(_entry_url(row), quote=True)
        title = html_lib.escape(str(row.get("headline") or ""))
        category = html_lib.escape(str(row.get("category_label") or "Local News"))
        image = _recirculation_image(row)
        media = f'<span class="tct-read-next-image">{image}</span>' if image else ""
        cards.append(
            f'<a class="tct-read-next-card" href="{target}" data-tct-recirculation-link="read_next">'
            f'{media}<span class="tct-read-next-content">'
            f'<span class="tct-read-next-category">{category}</span>'
            f'<strong class="tct-read-next-headline">{title}</strong>'
            '<span class="tct-read-next-action">Read story <span aria-hidden="true">&rarr;</span></span>'
            '</span></a>'
        )
    section = (
        '<section class="tct-read-next" aria-label="More local stories">'
        '<div class="tct-read-next-heading"><span class="tct-read-next-eyebrow">KEEP READING</span>'
        '<h2>Read Next</h2></div><div class="tct-read-next-grid">'
        + "".join(cards) + '</div></section>'
    )
    return RECIRCULATION_START + section + RECIRCULATION_END


def _mid_article_anchor(body: str) -> int | None:
    """Return the byte-safe insertion offset after a natural paragraph break.

    Guard against custom/nested HTML and embedded ads. We never change existing
    paragraphs or Mediavine markup; for uncertain layouts the in-story link is
    simply omitted. Dynamic Mediavine ads remain entirely provider-managed.
    """
    # A conservative approach: don't alter complex editor-authored bodies or
    # existing explicit ad components. The Read Next module still appears below.
    if re.search(
        r'<(?:div|aside|figure|table|iframe|ins|script|section|blockquote)\b',
        body, re.I,
    ):
        return None
    paragraphs = list(re.finditer(r'<p(?:\s[^>]*)?>.*?</p\s*>', body, re.I | re.S))
    substantive = []
    for match in paragraphs:
        plain = _clean_text(re.sub(r'<[^>]*>', ' ', match.group(0)))
        if len(plain) >= 70:
            substantive.append(match)
    # Avoid cluttering brief reports and one-paragraph updates.
    if len(substantive) < 6:
        return None
    # Approximately 40-45% through the substantial paragraphs; normally after
    # paragraph 3 or 4, slightly later for exceptionally long articles.
    position = max(3, min(7, round(len(substantive) * 0.43)))
    anchor = substantive[position - 1]
    # Require a normal paragraph on both sides. No injection into a paragraph.
    return anchor.end()


def _insert_article_recirculation(
    text: str, rows: list[dict], *, allow_inline: bool = True,
    inline_label: str = "ALSO READ",
) -> str:
    """Reconcile both modules without altering articles or moving ad slots."""
    # Remove our *own* earlier modules, including the older post-story inline
    # placement. Remove their surrounding spacing so reruns are fixed-point.
    for start, end in (
        (RECIRCULATION_INLINE_START, RECIRCULATION_INLINE_END),
        (RECIRCULATION_START, RECIRCULATION_END),
    ):
        text = re.sub(
            r'\s*' + re.escape(start) + r'.*?' + re.escape(end) + r'\s*',
            '', text, flags=re.S,
        )
    if not rows:
        return text
    match = re.search(
        r'<div\b(?=[^>]*class=["\']article-body["\'])[^>]*>.*?</div>',
        text, re.I | re.S,
    )
    if not match:
        return text
    # The simple regex deliberately refuses nested div layouts rather than
    # risking truncating the article body or shifting an in-content ad.
    raw_body = match.group(0)
    if re.search(r'<div\b', raw_body.split('>', 1)[1], re.I):
        return text
    # Inline only on ordinary, text-led articles with enough substance.
    # Read Next remains available even for shorter/custom articles.
    selected = False
    # Never let the mid-article link consume the sole recommendation.
    # Require enough distinct stories for one inline link AND a complete
    # three-card Read Next section; otherwise reserve links for the bottom.
    if allow_inline and len(rows) >= 4:
        inner_start = raw_body.index('>') + 1
        inner_end = raw_body.lower().rfind('</div>')
        if inner_end > inner_start:
            inner = raw_body[inner_start:inner_end]
            anchor = _mid_article_anchor(inner)
            if anchor is not None:
                offset = match.start() + inner_start + anchor
                inline = _render_inline_recirculation(rows[0], inline_label)
                text = text[:offset] + '\n' + inline + '\n' + text[offset:]
                selected = True
    # Locate the entire (simple) body again after the optional inline insertion.
    match = re.search(
        r'<div\b(?=[^>]*class=["\']article-body["\'])[^>]*>.*?</div>',
        text, re.I | re.S,
    )
    remainder = rows[1:] if selected else rows
    block = _render_article_recirculation(remainder)
    if not block:
        return text
    end = match.end()
    # Reader discovery immediately follows the story; support remains below it.
    return text[:end] + '\n' + block + '\n' + text[end:].lstrip()


def _preferred_source_module(compact: bool = True) -> str:
    cls = "preferred-source-card preferred-source-card--compact" if compact else "preferred-source-card"
    return f'''{PREFERRED_MARKER_START}<section class="{cls}" aria-label="Follow Treasure Coast Today in Google"><span class="preferred-source-kicker">Google News</span><h2>See more TCT in Google</h2><p>Choose Treasure Coast Today as a preferred source for local coverage.</p><div google-add-preferred-source-btn data-lang="en"></div><a class="preferred-source-fallback" href="{PREFERRED_SOURCE_URL}" target="_blank" rel="noopener">Manage preferred sources →</a></section>{PREFERRED_MARKER_END}'''


def _community_partner_module() -> str:
    """Article-sidebar community partner card.

    Keep this deliberately presentation-only: the image is constrained by site CSS,
    the entire logo is the external link target, and the module follows the Google
    Preferred Sources card on both desktop and stacked mobile article layouts.
    """
    return (
        '<section class="community-partner-card" aria-label="Visit our partner, Treasure Coast Community News">'
        '<h2>Visit Our Partner</h2>'
        f'<a class="community-partner-link" href="{COMMUNITY_PARTNER_URL}" target="_blank" rel="noopener noreferrer" '
        f'aria-label="Visit {COMMUNITY_PARTNER_NAME} on Facebook">'
        f'<img class="community-partner-logo" src="{COMMUNITY_PARTNER_IMAGE}" alt="{COMMUNITY_PARTNER_NAME}" loading="lazy">'
        '</a></section>'
    )


def _most_read_module(compact: bool = True) -> str:
    # Retired: keep existing enhancement call sites inert.
    return ""


def _ensure_preferred_script(text: str) -> str:
    if PREFERRED_SOURCE_SCRIPT in text:
        return text
    close = re.search(r"</head\s*>", text, re.I)
    if not close:
        return text
    tag = f'<script async src="{PREFERRED_SOURCE_SCRIPT}"></script>\n'
    return text[:close.start()] + tag + text[close.start():]


def _breadcrumb_for(entry: dict) -> tuple[str, dict]:
    city = _primary_city(entry)
    counties = _entry_county_keys(entry)
    category_key = str(entry.get("category_key") or "")
    category_label = str(entry.get("category_label") or "Local News")
    items = [("Home", "/")]
    if city:
        items.append((f"{city['county']} County", discovery.county_path(ROOT, city["county_key"])))
        items.append((city["name"], f"/{city['slug']}/"))
    elif category_key in COUNTY_KEY_LABEL:
        items.append((COUNTY_KEY_LABEL[category_key], discovery.county_path(ROOT, category_key)))
    else:
        items.append((category_label, f"/?cat={category_key}" if category_key else "/"))
    visible = BREADCRUMB_MARKER_START + '<nav class="tct-breadcrumb tct-breadcrumb--article" aria-label="Breadcrumb">' + ''.join(
        f'<a href="{html_lib.escape(url, quote=True)}">{html_lib.escape(label)}</a><span aria-hidden="true">›</span>' for label,url in items
    ) + f'<span class="tct-breadcrumb-current" aria-current="page">{html_lib.escape(str(entry.get("headline") or "Story"))}</span></nav>' + BREADCRUMB_MARKER_END
    schema_items = []
    for pos, (label, url) in enumerate(items, 1):
        schema_items.append({"@type": "ListItem", "position": pos, "name": label, "item": f"{SITE_URL}{url}"})
    schema_items.append({"@type": "ListItem", "position": len(schema_items)+1, "name": str(entry.get("headline") or "Story"), "item": f"{SITE_URL}{_entry_url(entry)}"})
    schema = {"@context":"https://schema.org","@type":"BreadcrumbList","itemListElement":schema_items}
    return visible, schema


def _iso8601_article_date(value: str) -> str:
    """Normalize persisted news dates without changing the represented instant.

    Source records may be RFC 2822 or ISO 8601. Google Article structured data
    should consistently use ISO 8601 with an explicit UTC offset.
    """
    parsed = _archive_parse_datetime(value)
    if parsed is None:
        raise ValueError(f"Missing or unparseable article publication date: {value!r}")
    return parsed.astimezone(ZoneInfo("America/New_York")).isoformat(timespec="seconds")


def _ensure_newsarticle_schema(text: str, entry: dict) -> str:
    pattern = re.compile(r'(<script\s+type=["\']application/ld\+json["\'][^>]*>)(.*?)(</script>)', re.I | re.S)
    desired_author = {"@type":"Person","name":"Andrew Dobrow","url":f"{SITE_URL}/author/andrew-dobrow.html"}
    slug = str(entry.get("canonical_slug") or entry.get("slug") or "").strip()
    url = f"{SITE_URL}/articles/{slug}.html"
    published = str(entry.get("canonical_first_published_at") or entry.get("first_published") or entry.get("date") or "").strip()
    modified = str(entry.get("canonical_last_material_update_at") or entry.get("lastmod") or published or entry.get("date") or "").strip()
    from scripts.sync_article_update_timestamps import canonical_iso_dates
    authoritative_dates = canonical_iso_dates(entry, text)
    paywalled = bool(re.search(r'(?<![\w-])data-tct-paywall(?![\w-])|tct-paywalled-content', text, re.I))
    found = False
    for match in list(pattern.finditer(text)):
        try:
            data = json.loads(match.group(2).strip())
        except Exception:
            continue
        objects = data if isinstance(data, list) else [data]
        target = next((obj for obj in objects if isinstance(obj, dict) and obj.get("@type") in {"NewsArticle","Article"}), None)
        if target is None:
            continue
        found = True
        target["@context"] = target.get("@context") or "https://schema.org"
        target["@type"] = "NewsArticle"
        target["headline"] = str(entry.get("headline") or target.get("headline") or "")
        target["description"] = _clean_text(entry.get("teaser")) or target.get("description") or ""
        image = str(entry.get("image_url") or "").strip()
        if image and not target.get("image"):
            target["image"] = [image]
        if authoritative_dates:
            target["datePublished"], target["dateModified"] = authoritative_dates
        else:
            target["datePublished"] = _iso8601_article_date(target.get("datePublished") or published or _entry_date(entry))
            target["dateModified"] = _iso8601_article_date(target.get("dateModified") or modified or target["datePublished"])
        target["author"] = desired_author
        target["publisher"] = target.get("publisher") or {"@type":"Organization","name":"Treasure Coast Today","url":SITE_URL,"logo":{"@type":"ImageObject","url":f"{SITE_URL}/logo.png","width":1200,"height":120}}
        target["articleSection"] = target.get("articleSection") or str(entry.get("category_label") or "Local News")
        target["url"] = url
        target["mainEntityOfPage"] = {"@type":"WebPage","@id":url}
        if paywalled:
            target["isAccessibleForFree"] = False
            target["hasPart"] = {"@type":"WebPageElement","isAccessibleForFree":False,"cssSelector":".tct-paywalled-content"}
        elif "isAccessibleForFree" not in target:
            target["isAccessibleForFree"] = True
        rendered = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        text = text[:match.start()] + match.group(1) + rendered + match.group(3) + text[match.end():]
        break
    if found:
        return text
    data = {
        "@context":"https://schema.org","@type":"NewsArticle","headline":str(entry.get("headline") or ""),
        "description":_clean_text(entry.get("teaser")),"datePublished":_iso8601_article_date(published or _entry_date(entry)),
        "dateModified":_iso8601_article_date(modified or published or _entry_date(entry)),"author":desired_author,
        "publisher":{"@type":"Organization","name":"Treasure Coast Today","url":SITE_URL,"logo":{"@type":"ImageObject","url":f"{SITE_URL}/logo.png","width":1200,"height":120}},
        "articleSection":str(entry.get("category_label") or "Local News"),"url":url,
        "mainEntityOfPage":{"@type":"WebPage","@id":url},"isAccessibleForFree":not paywalled,
    }
    image = str(entry.get("image_url") or "").strip()
    if image:
        data["image"] = [image]
    if paywalled:
        data["hasPart"] = {"@type":"WebPageElement","isAccessibleForFree":False,"cssSelector":".tct-paywalled-content"}
    if authoritative_dates:
        data["datePublished"], data["dateModified"] = authoritative_dates
    tag = '<script type="application/ld+json">' + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + '</script>'
    close = re.search(r'</head\s*>', text, re.I)
    return text[:close.start()] + tag + '\n' + text[close.start():] if close else text

def _prepare_recirculation_features(archive: list[dict]) -> None:
    """Cache the exact existing scoring inputs, including legitimately empty sets.

    Refresh per invocation, never persist cached values to the archive. This
    avoids repeated regex/geographic/date work for every candidate pair.
    """
    for e in archive:
        for key in ("_tct_subject_tokens", "_tct_topics", "_tct_specific_topics"):
            e.pop(key, None)
        e["_tct_tokens"] = _token_set(e)
        e["_tct_subject_tokens"] = _recirculation_subject_tokens(e)
        e["_tct_topics"] = _recirculation_topics(e)
        e["_tct_specific_topics"] = _specific_recirculation_topics(e)
        e["_tct_cities"] = {c["slug"] for c in _entry_cities(e)}
        e["_tct_counties"] = _entry_county_keys(e)
        try:
            e["_tct_date_dt"] = datetime.strptime(_entry_date(e), "%Y-%m-%d")
        except Exception:
            e["_tct_date_dt"] = None


def enhance_articles(archive: list[dict]) -> dict:
    now = datetime.now(timezone.utc)
    _prepare_recirculation_features(archive)
    expiry_by_slug = {discovery.slug_for(row): discovery.recommendation_expiry(row) for row in archive}
    ranked_archive = sorted(archive, key=lambda e: _entry_date(e), reverse=True)
    candidates = ranked_archive[:300]
    historical = discovery.historical_index(ranked_archive)
    public_targets = discovery.public_targets(ROOT, ranked_archive)
    # Do not lose directly related older coverage merely because it falls
    # outside the recent fallback pool.
    specific_index = defaultdict(list)
    identity_index = defaultdict(list)
    for row in ranked_archive:
        for topic in _specific_recirculation_topics(row):
            specific_index[topic].append(row)
        for key in ("editorial_event_key", "incident_anchor_key", "custom_series_key"):
            if row.get(key):
                identity_index[(key, str(row[key]))].append(row)
    index = {str(e.get("slug") or ""): e for e in archive if str(e.get("slug") or "")}
    edition_neighbors = defaultdict(list)
    for row in ranked_archive:
        if not row.get("followup_publication_receipt"):
            continue
        from tct_engine.followup_publication import edition_parent

        parent = edition_parent(row, index)
        if parent is not None:
            edition_neighbors[row["slug"]].append(parent)
            edition_neighbors[parent["slug"]].append(row)
    # Canonical slugs can differ from retained row slugs after historical migrations.
    for e in archive:
        canonical = str(e.get("canonical_slug") or "")
        if canonical:
            index.setdefault(canonical, e)
    scanned = updated = skipped = 0
    for path in sorted((ROOT / "articles").glob("*.html")):
        slug = path.stem
        entry = index.get(slug)
        if not entry:
            skipped += 1; continue
        original = path.read_text(encoding="utf-8", errors="ignore")
        # Skip pure redirect shells and other non-article retained pages.
        if "article-headline" not in original or "article-meta" not in original:
            skipped += 1; continue
        scanned += 1
        text = original
        # Article pages should not inherit the generic page-level top padding;
        # the article wrapper owns its spacing. Normalize retained shells too.
        text = re.sub(r'<main(?![^>]*\bclass=)([^>]*)>', r'<main class="article-page-main"\1>', text, count=1, flags=re.I)
        text = re.sub(
            r'<main\b([^>]*\bclass=["\'])([^"\']*)(["\'][^>]*)>',
            lambda m: m.group(0) if "article-page-main" in m.group(2).split() else '<main' + m.group(1) + (m.group(2) + ' article-page-main').strip() + m.group(3) + '>',
            text, count=1, flags=re.I,
        )
        visible_breadcrumb, breadcrumb_schema = _breadcrumb_for(entry)
        text = _replace_marker(text, BREADCRUMB_MARKER_START, BREADCRUMB_MARKER_END, visible_breadcrumb)
        if BREADCRUMB_MARKER_START not in text:
            marker = re.search(r'<div\s+class=["\']article-meta["\']', text, re.I)
            if marker:
                text = text[:marker.start()] + visible_breadcrumb + "\n      " + text[marker.start():]
        breadcrumb_json = BREADCRUMB_JSONLD_START + '<script type="application/ld+json" data-tct-breadcrumb-jsonld>' + json.dumps(breadcrumb_schema, ensure_ascii=False, separators=(",", ":")) + '</script>' + BREADCRUMB_JSONLD_END
        text = _replace_marker(text, BREADCRUMB_JSONLD_START, BREADCRUMB_JSONLD_END, breadcrumb_json)
        if BREADCRUMB_JSONLD_START not in text:
            close = re.search(r"</head\s*>", text, re.I)
            if close:
                text = text[:close.start()] + breadcrumb_json + "\n" + text[close.start():]
        text = _ensure_newsarticle_schema(text, entry)
        relevant_pool = discovery.historical_candidates(entry, historical)
        for topic in _specific_recirculation_topics(entry):
            relevant_pool.extend(specific_index[topic])
        for key in ("editorial_event_key", "incident_anchor_key", "custom_series_key"):
            if entry.get(key):
                relevant_pool.extend(identity_index[(key, str(entry[key]))])
        pool = candidates + relevant_pool + edition_neighbors.get(slug, [])
        if discovery.slug_for(entry) in public_targets:
            pool = [row for row in pool if discovery.slug_for(row) in public_targets]
        title, related = _related_entries(entry, pool, now=now, expiry_by_slug=expiry_by_slug)
        has_strong_match = bool(related and _strong_related_match(entry, related[0]))
        text = discovery.context_links(text, entry, pool + discovery.context_candidates(text, historical), public_targets, now=now)
        text = _insert_article_recirculation(
            text, related,
            allow_inline=bool(related and not (entry.get("sponsored") or entry.get("is_sponsored"))),
            inline_label="ALSO READ" if has_strong_match else "MORE LOCAL NEWS",
        )
        text = discovery.article_topic_links(text, entry, ROOT)
        if not (entry.get("sponsored") or entry.get("is_sponsored")):
            text = discovery.refresh_description(text)
        genuine = [row for row in related if _strong_related_match(entry, row)]
        fallback = [row for row in related if not _strong_related_match(entry, row)]
        sidebar = (_render_related_section(title, genuine) + _render_related_section("More Local News", fallback)) if genuine and fallback else _render_related_section(title, related)
        side = '<aside class="article-side-rail">' + sidebar + _most_read_module(True) + _preferred_source_module(True) + _community_partner_module() + '</aside>'
        text, side_replacements = re.subn(r'<aside\s+class=["\']article-side-rail["\']>.*?</aside>', side, text, count=1, flags=re.I | re.S)
        if side_replacements == 0:
            # Earliest retained article shells predate the editorial two-column rail.
            # Normalize any prior unmarked rollout copies, then keep exactly one
            # marker-bounded recirculation block so reruns are fixed-point stable.
            # Remove only pre-marker rollout copies. Marker-bounded copies are
            # replaced in place below so whitespace cannot accumulate across runs.
            text = re.sub(
                r'(?<!TCT_LEGACY_RECIRC_START -->)<div\s+class=["\']legacy-article-recirculation["\']>.*?'
                + re.escape(PREFERRED_MARKER_END) + r'\s*</div>(?!<!-- TCT_LEGACY_RECIRC_END -->)',
                '', text, flags=re.I | re.S,
            )
            legacy_module = LEGACY_RECIRC_START + '<div class="legacy-article-recirculation">' + sidebar + _most_read_module(True) + _preferred_source_module(True) + _community_partner_module() + '</div>' + LEGACY_RECIRC_END
            if LEGACY_RECIRC_START in text:
                text = _replace_marker(text, LEGACY_RECIRC_START, LEGACY_RECIRC_END, legacy_module)
            else:
                main_close = re.search(r'</div>\s*</main>', text, re.I)
                if main_close:
                    text = text[:main_close.start()] + '\n      ' + legacy_module + text[main_close.start():]
        # Older page shells can have a second generic related list after the editorial grid.
        # Keep one authoritative smart module in the side rail and remove only that duplicate.
        grid_end = re.search(r'</div>\s*<a href=["\'][^"\']+["\'] class=["\']article-more-link["\']', text, re.I)
        if grid_end:
            tail = text[grid_end.end():]
            tail2 = re.sub(r'\s*<section\s+class=["\']related-section["\']>.*?</section>', '', tail, count=1, flags=re.I | re.S)
            text = text[:grid_end.end()] + tail2
        text = _ensure_preferred_script(text)
        if text != original:
            path.write_text(text, encoding="utf-8")
            updated += 1
    return {"scanned": scanned, "updated": updated, "skipped": skipped}


def write_story_index(archive: list[dict]) -> int:
    rows = {}
    for e in archive:
        slug = str(e.get("canonical_slug") or e.get("slug") or "").strip()
        if not slug:
            continue
        cities = [city["name"] for city in _entry_cities(e)]
        counties = [COUNTY_KEY_LABEL[key] for key in sorted(_entry_county_keys(e)) if key in COUNTY_KEY_LABEL]
        rows[slug] = {
            "url": f"/articles/{slug}.html",
            "headline": str(e.get("headline") or ""),
            "teaser": _clean_text(e.get("teaser") or e.get("summary") or ""),
            "category": str(e.get("category_label") or "Local News"),
            "date": _entry_date(e),
            "cities": cities,
            "counties": counties,
        }
    _write_json(ROOT / "data" / "story-index.json", {"schema_version":2,"stories":rows})
    return len(rows)


EVENT_DETAIL_GRACE_DAYS = 30
EVENT_TZ = ZoneInfo("America/New_York")
def _event_now() -> datetime:
    forced = str(os.environ.get("TCT_EVENTS_NOW", "")).strip()
    if forced:
        parsed = datetime.fromisoformat(forced.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=EVENT_TZ)
        return parsed.astimezone(EVENT_TZ)
    return datetime.now(EVENT_TZ)


def _parse_event_datetime(raw: object) -> datetime | None:
    value = _clean_text(raw)
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=EVENT_TZ)
    return parsed.astimezone(EVENT_TZ)


def _event_effective_end(event: dict) -> datetime | None:
    start = _parse_event_datetime(event.get("starts_at"))
    end = _parse_event_datetime(event.get("ends_at"))
    if event.get("all_day") and start is not None:
        if end is not None and end > start:
            return end
        return start.replace(hour=23, minute=59, second=59, microsecond=0)
    if event.get("time_known") is False and start is not None:
        return start.replace(hour=23, minute=59, second=59, microsecond=0)
    if end is not None and (start is None or end >= start):
        return end
    if start is not None:
        return start + timedelta(hours=4)
    return None


def _event_slug(title: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "-", _clean_text(title).lower()).strip("-")
    return value[:70].rstrip("-") or "event"


def _event_detail_path(event: dict) -> str:
    existing = _clean_text(event.get("detail_url"))
    event_id = str(event.get("id") or "")
    if re.fullmatch(r"[0-9a-f]{18}", event_id) and re.fullmatch(r"/events/" + event_id + r"-[a-z0-9-]+\.html", existing):
        return existing
    return f"/events/{event['id']}-{_event_slug(str(event.get('title') or 'event'))}.html"


def _event_detail_eligible(event: dict) -> bool:
    if not (_clean_text(event.get("title")) and _clean_text(event.get("starts_at"))):
        return False
    if not (_clean_text(event.get("venue")) or _clean_text(event.get("city"))):
        # Some trusted organizers publish a precise official event URL and full
        # event description but omit city/venue metadata. Such events can still
        # have truthful TCT detail pages using the verified county as location.
        county = _clean_text(event.get("county"))
        description = _clean_text(event.get("description"))
        official_url = _event_absolute_url(event.get("event_url"))
        source_url = _event_absolute_url(event.get("source_url"))
        if not (
            county in {"Martin", "St. Lucie", "Indian River"}
            and len(description) >= 50
            and official_url
            and official_url != source_url
        ):
            return False
    substantive = any(_clean_text(event.get(field)) for field in ("description","price","ticket_url","address"))
    event_url = _clean_text(event.get("event_url")); source_url = _clean_text(event.get("source_url"))
    if event_url and source_url and event_url != source_url:
        substantive = True
    return substantive


def _event_share_block(title: str, detail_path: str) -> str:
    '''Render the same share controls used on article pages for an event.'''
    share_url = f"{SITE_URL}{detail_path}"
    share_url_enc = quote(share_url, safe="")
    title_enc = quote(title, safe="")
    title_js = json.dumps(title, ensure_ascii=False).replace("</", "<\\/")
    return f'''<div class="article-share event-share">
  <span class="article-share-label">Share this event</span>
  <div class="article-share-btns">
    <button class="share-native" onclick="tctShare()" aria-label="Share">
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/><line x1="8.59" y1="13.51" x2="15.42" y2="17.49"/><line x1="15.41" y1="6.51" x2="8.59" y2="10.49"/></svg>
      Share
    </button>
    <a class="share-fb" href="https://www.facebook.com/sharer/sharer.php?u={share_url_enc}" target="_blank" rel="noopener" aria-label="Share on Facebook">
      <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor"><path d="M24 12.07C24 5.4 18.63 0 12 0S0 5.4 0 12.07C0 18.1 4.39 23.1 10.13 24v-8.44H7.08v-3.49h3.05V9.41c0-3.02 1.79-4.69 4.53-4.69 1.31 0 2.69.24 2.69.24v2.97h-1.51c-1.49 0-1.96.93-1.96 1.89v2.25h3.33l-.53 3.49h-2.8V24C19.61 23.1 24 18.1 24 12.07z"/></svg>
      Facebook
    </a>
    <a class="share-x" href="https://twitter.com/intent/tweet?url={share_url_enc}&amp;text={title_enc}" target="_blank" rel="noopener" aria-label="Share on X">
      <svg width="15" height="15" viewBox="0 0 24 24" fill="currentColor"><path d="M18.9 1.15h3.68l-8.04 9.19L24 22.85h-7.41l-5.8-7.58-6.64 7.58H.47l8.6-9.83L0 1.15h7.6l5.24 6.93zM17.6 20.64h2.04L6.49 3.24H4.3z"/></svg>
      X
    </a>
    <button class="share-copy" onclick="tctCopyLink(this)" aria-label="Copy link">
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/></svg>
      Copy link
    </button>
  </div>
</div>
<script>
function tctShare() {{
  const data = {{ title: document.title, text: {title_js}, url: window.location.href }};
  if (navigator.share) {{ navigator.share(data).catch(function(){{}}); }}
  else {{ tctCopyLink(document.querySelector('.event-share .share-copy')); }}
}}
function tctCopyLink(btn) {{
  navigator.clipboard.writeText(window.location.href).then(function() {{
    if (!btn) return;
    const orig = btn.innerHTML;
    btn.innerHTML = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg> Copied';
    setTimeout(function() {{ btn.innerHTML = orig; }}, 1500);
  }}).catch(function(){{}});
}}
</script>'''


def _event_share_styles() -> str:
    return '''<style>
.event-share { margin:36px 0 8px; padding:20px 0; border-top:1px solid var(--border); border-bottom:1px solid var(--border); }
.event-share .article-share-label { display:block; font-size:13px; font-weight:600; color:var(--text); margin-bottom:12px; text-transform:uppercase; letter-spacing:.05em; }
.event-share .article-share-btns { display:flex; flex-wrap:wrap; gap:10px; }
.event-share .article-share-btns button, .event-share .article-share-btns a { display:inline-flex; align-items:center; gap:7px; padding:9px 15px; font-size:14px; font-weight:500; font-family:inherit; border-radius:8px; cursor:pointer; text-decoration:none; border:1px solid var(--border); background:var(--bg); color:var(--text); transition:all .15s; }
.event-share .article-share-btns button:hover, .event-share .article-share-btns a:hover { border-color:var(--accent); color:var(--accent); }
.event-share .article-share-btns .share-fb:hover { background:#1877F2; border-color:#1877F2; color:#fff; }
.event-share .article-share-btns .share-x:hover { background:#000; border-color:#000; color:#fff; }
.event-share .article-share-btns .share-native { background:var(--accent); border-color:var(--accent); color:#fff; }
.event-share .article-share-btns .share-native:hover { background:#08595d; border-color:#08595d; color:#fff; }
</style>'''


def _format_event_datetime(raw: str) -> str:
    if not raw:
        return ""
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt.strftime("%A, %B %-d, %Y at %-I:%M %p")
    except Exception:
        return raw


def _format_event_date(raw: str) -> str:
    if not raw:
        return ""
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt.strftime("%A, %B %-d, %Y")
    except Exception:
        return str(raw)[:10]


def _event_schema_start(event: dict) -> str:
    raw = _clean_text(event.get("starts_at"))
    if event.get("all_day") or event.get("time_known") is False:
        return raw[:10]
    return raw


def _event_retention_overrides() -> tuple[set[str], set[str]]:
    payload = _read_json(ROOT / "data" / "events-retention.json", {})
    if not isinstance(payload, dict):
        return set(), set()
    ids = {_clean_text(value) for value in payload.get("retain_ids", []) if _clean_text(value)}
    paths = set()
    for value in payload.get("retain_paths", []):
        value = _clean_text(value)
        if not value:
            continue
        if not value.startswith("/"):
            value = "/" + value
        if value.startswith("/events/") and value.endswith(".html"):
            paths.add(value)
    return ids, paths


def _event_page_id(path: Path, text: str) -> str:
    meta = re.search(r'<meta\s+name=["\']tct-event-id["\']\s+content=["\']([^"\']+)["\']\s*/?>', text, re.I)
    if meta:
        return _clean_text(meta.group(1))
    match = re.match(r"([a-f0-9]{18,})-", path.name, re.I)
    return match.group(1) if match else ""


def _event_page_lifecycle_end(text: str) -> datetime | None:
    meta = re.search(r'<meta\s+name=["\']tct-event-lifecycle-end["\']\s+content=["\']([^"\']+)["\']\s*/?>', text, re.I)
    if meta:
        parsed = _parse_event_datetime(meta.group(1))
        if parsed is not None:
            return parsed
    for match in re.finditer(r'<script\s+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', text, re.I | re.S):
        try:
            payload = json.loads(html_lib.unescape(match.group(1)).strip())
        except Exception:
            continue
        candidates = payload.get("@graph", []) if isinstance(payload, dict) and isinstance(payload.get("@graph"), list) else [payload]
        for candidate in candidates:
            if not isinstance(candidate, dict):
                continue
            kinds = candidate.get("@type")
            kinds = kinds if isinstance(kinds, list) else [kinds]
            if "Event" not in kinds:
                continue
            parsed_end = _parse_event_datetime(candidate.get("endDate"))
            if parsed_end is not None:
                return parsed_end
            parsed_start = _parse_event_datetime(candidate.get("startDate"))
            if parsed_start is not None:
                return parsed_start + timedelta(hours=4)
    return None


def _remove_event_jsonld(text: str) -> str:
    pattern = re.compile(r'<script\s+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.I | re.S)

    def repl(match: re.Match) -> str:
        try:
            payload = json.loads(html_lib.unescape(match.group(1)).strip())
        except Exception:
            return match.group(0)
        candidates = payload.get("@graph", []) if isinstance(payload, dict) and isinstance(payload.get("@graph"), list) else [payload]
        for candidate in candidates:
            if not isinstance(candidate, dict):
                continue
            kinds = candidate.get("@type")
            kinds = kinds if isinstance(kinds, list) else [kinds]
            if "Event" in kinds:
                return ""
        return match.group(0)

    return pattern.sub(repl, text)


def _mark_event_page_unconfirmed(text: str) -> str:
    """An absent future occurrence may be canceled or changed; do not claim either."""
    end_at = _event_page_lifecycle_end(text)
    if end_at is not None and not re.search(r'name=["\']tct-event-lifecycle-end["\']', text, re.I):
        lifecycle = html_lib.escape(end_at.isoformat(timespec="seconds"), quote=True)
        text = text.replace('</head>', f'<meta name="tct-event-lifecycle-end" content="{lifecycle}">\n</head>', 1)
    text = _remove_event_jsonld(text)
    text = re.sub(r'\s*<meta\s+name=["\']robots["\'][^>]*>', '', text, flags=re.I)
    text = text.replace('</head>', '<meta name="robots" content="noindex,follow">\n</head>', 1)
    if 'data-tct-event-unconfirmed' not in text:
        notice = '<p class="event-detail-ended" data-tct-event-unconfirmed><strong>This listing is no longer in our current calendar.</strong> Check the official organizer for current details.</p>'
        text, count = re.subn(r'(<p\s+class="event-detail-when"[^>]*>.*?</p>)', r'\1' + notice, text, count=1, flags=re.I | re.S)
        if count == 0:
            text = text.replace('</body>', notice + '</body>', 1)
    return text


def _mark_event_page_ended(text: str, end_at: datetime, *, retained: bool) -> str:
    text = _remove_event_jsonld(text)
    text = re.sub(r'<p\b[^>]*data-tct-event-unconfirmed[^>]*>.*?</p>', '', text, flags=re.I | re.S)
    text = re.sub(r'\s*<meta\s+name=["\']robots["\'][^>]*>', '', text, flags=re.I)
    lifecycle = end_at.isoformat(timespec="seconds")
    if not re.search(r'name=["\']tct-event-lifecycle-end["\']', text, re.I):
        text = text.replace('</head>', f'<meta name="tct-event-lifecycle-end" content="{html_lib.escape(lifecycle, quote=True)}">\n</head>', 1)
    if not retained:
        text = text.replace('</head>', '<meta name="robots" content="noindex,follow">\n</head>', 1)
    if 'data-tct-event-ended' not in text:
        notice = '<p class="event-detail-ended" data-tct-event-ended><strong>This event has ended.</strong> Browse current Treasure Coast events below.</p>'
        text, count = re.subn(r'(<p\s+class="event-detail-when"[^>]*>.*?</p>)', r'\1' + notice, text, count=1, flags=re.I | re.S)
        if count == 0:
            text, count = re.subn(r'</header\s*>', lambda m: notice + m.group(0), text, count=1, flags=re.I)
            if count == 0:
                text = re.sub(r'</body\s*>', lambda m: notice + m.group(0), text, count=1, flags=re.I)
    return text


def _retained_event_paths() -> set[str]:
    retain_ids, retain_paths = _event_retention_overrides()
    event_dir = ROOT / "events"
    if event_dir.exists() and retain_ids:
        for path in event_dir.glob("*.html"):
            text = path.read_text(encoding="utf-8", errors="ignore")
            if _event_page_id(path, text) in retain_ids:
                retain_paths.add("/" + path.relative_to(ROOT).as_posix())
    return retain_paths


def _event_absolute_url(value: object) -> str:
    raw = _clean_text(value)
    if not raw:
        return ""
    if raw.startswith("//"):
        return "https:" + raw
    if raw.startswith(("https://", "http://")):
        return raw
    return ""


def _event_schema_organizer(event: dict) -> dict | None:
    """Return a truthful organizer when the source supplies or owns the event.

    Tourism calendars are aggregators, so their brand is not promoted to organizer.
    A venue's first-party event feed is safe to identify as the hosting organization
    when no explicit organizer was supplied by source schema.
    """
    name = _clean_text(event.get("organizer_name"))
    url = _event_absolute_url(event.get("organizer_url"))
    if name:
        row = {"@type":"Organization", "name":name}
        if url:
            row["url"] = url
        return row
    if _clean_text(event.get("source_kind")) == "venue":
        source_name = _clean_text(event.get("source_name"))
        source_url = _event_absolute_url(event.get("source_url"))
        if source_name:
            row = {"@type":"Organization", "name":source_name}
            if source_url:
                row["url"] = source_url
            return row
    return None


def _event_schema_performers(event: dict) -> list[dict]:
    names = event.get("performer_names") or []
    if not isinstance(names, list):
        return []
    seen = set()
    rows = []
    for value in names:
        name = _clean_text(value)
        key = name.lower()
        if not name or key in seen:
            continue
        seen.add(key)
        rows.append({"@type":"PerformingGroup", "name":name})
    return rows


def _event_schema_offer(event: dict) -> dict | None:
    """Emit Offer only for an explicit machine-safe price.

    Some feeds currently put descriptive prose into their ``price`` field.  Those
    values must never become Schema.org prices. Explicit source offer metadata wins;
    otherwise accept only Free/no-cost or one unambiguous dollar amount.
    """
    explicit = _clean_text(event.get("offer_price"))
    currency = _clean_text(event.get("offer_currency")) or "USD"
    price = ""
    if explicit and re.fullmatch(r"\d+(?:\.\d{1,2})?", explicit):
        price = explicit
    else:
        display = _clean_text(event.get("price"))
        if re.fullmatch(r"(?i)(?:free|free admission|no cost)", display):
            price = "0"
            currency = "USD"
        else:
            match = re.fullmatch(r"\$\s*(\d+(?:\.\d{1,2})?)", display)
            if match:
                price = match.group(1)
                currency = "USD"
    if not price:
        return None
    detail_url = _clean_text(event.get("detail_url"))
    internal_detail_url = f"{SITE_URL}{detail_url}" if detail_url.startswith("/") else ""
    url = (
        _event_absolute_url(event.get("offer_url"))
        or _event_absolute_url(event.get("ticket_url"))
        or _event_absolute_url(event.get("event_url"))
        or internal_detail_url
    )
    row = {
        "@type":"Offer",
        "price":price,
        "priceCurrency":currency,
        "availability":"https://schema.org/InStock",
    }
    if url:
        row["url"] = url
    return row


def _event_schema_image(event: dict) -> str:
    # Only a source-supplied event image qualifies.  A generic TCT/category image
    # does not represent the event and is intentionally omitted.
    return _event_absolute_url(event.get("image_url"))


def _event_venue_key(event: dict) -> tuple[str, str, str] | None:
    # Exact venue/city/county matching only; never infer addresses across cities.
    values = tuple(re.sub(r"\s+", " ", _clean_text(event.get(k)).casefold()).strip()
                   for k in ("venue", "city", "county"))
    return values if all(values) else None


def _enrich_event_venues(events: list[dict]) -> int:
    addresses = defaultdict(dict)
    for event in events:
        if not isinstance(event, dict):
            continue
        key = _event_venue_key(event)
        address = _clean_text(event.get("address"))
        if key and address and re.search(r"\d", address):
            normalized = re.sub(r"[\s,.]+", "", address.casefold())
            addresses[key][normalized] = address
    count = 0
    for event in events:
        if not isinstance(event, dict) or _clean_text(event.get("address")):
            continue
        candidates = addresses.get(_event_venue_key(event), {})
        if len(candidates) == 1:
            event["address"] = next(iter(candidates.values()))
            count += 1
    return count


def _event_location_schema(event: dict) -> dict | None:
    venue = _clean_text(event.get("venue"))
    city = _clean_text(event.get("city"))
    raw = _clean_text(event.get("address"))
    if not (venue or city or raw):
        return None
    address = {"@type": "PostalAddress", "addressRegion": "FL", "addressCountry": "US"}
    if city:
        address["addressLocality"] = city
    if raw:
        # Many sources provide the complete address rather than the street field.
        # Extract a trailing ZIP and remove an exact city/state suffix if present.
        match = re.search(r"\b(\d{5}(?:-\d{4})?)\s*$", raw)
        if match:
            address["postalCode"] = match.group(1)
            raw = raw[:match.start()].rstrip(" ,")
        raw = re.sub(r"(?:,\s*|\s+)(?:FL|Florida)\s*$", "", raw, flags=re.I).rstrip(" ,")
        if city:
            raw = re.sub(r"(?:,\s*|\s+)" + re.escape(city) + r"\s*$", "", raw, flags=re.I).rstrip(" ,")
        if raw and raw.casefold() != city.casefold():
            address["streetAddress"] = raw
    location = {"@type": "Place", "address": address}
    if venue:
        location["name"] = venue
    return location


def render_event_detail_pages(*, now: datetime | None = None) -> dict:
    path = ROOT / "data" / "events.json"
    payload = _read_json(path, {})
    events = payload.get("events") if isinstance(payload, dict) else []
    if not isinstance(events, list):
        return {"rendered":0,"eligible":0,"recently_ended":0,"removed":0,"retained":0}
    enriched_venues = _enrich_event_venues(events)
    event_dir = ROOT / "events"
    event_dir.mkdir(exist_ok=True)
    expected_paths: set[Path] = set()
    rendered = 0
    now = now if now is not None else _event_now()
    retain_ids, retain_paths = _event_retention_overrides()
    for event in events:
        if not isinstance(event, dict) or not _event_detail_eligible(event):
            event.pop("detail_url", None)
            continue
        detail_path = _event_detail_path(event)
        event["detail_url"] = detail_path
        expected_paths.add((ROOT / detail_path.lstrip("/")).resolve())
        all_day = bool(event.get("all_day"))
        time_known = event.get("time_known") is not False
        if all_day:
            start = _format_event_date(str(event.get("starts_at") or ""))
            end = ""
            when_display = f"{start} · All day"
        elif time_known:
            start = _format_event_datetime(str(event.get("starts_at") or ""))
            end = _format_event_datetime(str(event.get("ends_at") or ""))
            when_display = start
        else:
            start = _format_event_date(str(event.get("starts_at") or ""))
            end = ""
            when_display = f"{start} · See official event for time"
        location = ", ".join(x for x in [_clean_text(event.get("venue")), _clean_text(event.get("address")), _clean_text(event.get("city"))] if x)
        title = _clean_text(event.get("title"))
        source_description = _clean_text(event.get("description"))
        description = source_description or f"{title} — {when_display}" + (f" at {location}." if location else ".")
        schema = {"@context":"https://schema.org","@type":"Event","name":title,"startDate":_event_schema_start(event),"url":f"{SITE_URL}{detail_path}","eventStatus":"https://schema.org/EventScheduled","eventAttendanceMode":"https://schema.org/OfflineEventAttendanceMode"}
        if event.get("ends_at") and (time_known or str(event["ends_at"])[:10] > str(event["starts_at"])[:10]):
            if all_day or not time_known:
                schema["endDate"] = str(event["ends_at"])[:10]
            else:
                schema["endDate"] = event["ends_at"]
        if description: schema["description"] = description
        location_schema = _event_location_schema(event)
        if location_schema:
            schema["location"] = location_schema
        if event.get("event_url"): schema["sameAs"] = event.get("event_url")
        organizer = _event_schema_organizer(event)
        if organizer:
            schema["organizer"] = organizer
        performers = _event_schema_performers(event)
        if performers:
            schema["performer"] = performers[0] if len(performers) == 1 else performers
        offer = _event_schema_offer(event)
        if offer:
            schema["offers"] = offer
        event_image = _event_schema_image(event)
        if event_image:
            schema["image"] = [event_image]
        event_photo = (
            '<figure class="event-detail-photo"><img src="'
            + html_lib.escape(event_image, quote=True)
            + '" alt="" loading="lazy" decoding="async" onerror="this.parentNode.remove()"></figure>'
            if event_image else ''
        )
        lifecycle_end = _event_effective_end(event)
        lifecycle_meta = ''
        if lifecycle_end is not None:
            lifecycle_meta += f'\n<meta name="tct-event-lifecycle-end" content="{html_lib.escape(lifecycle_end.isoformat(timespec="seconds"), quote=True)}">'
        lifecycle_meta += f'\n<meta name="tct-event-id" content="{html_lib.escape(_clean_text(event.get("id")), quote=True)}">'
        head = _page_head(f"{title} | Treasure Coast Events", description[:155], detail_path, structured_data=schema) + lifecycle_meta + "\n" + _event_share_styles()
        if event_image:
            # Align event-specific social previews with the source image instead
            # of showing the generic site artwork on every event detail page.
            head = head.replace(
                f'<meta property="og:image" content="{SITE_URL}/og-image.png">',
                f'<meta property="og:image" content="{html_lib.escape(event_image, quote=True)}">', 1,
            ).replace(
                f'<meta name="twitter:image" content="{SITE_URL}/og-image.png">',
                f'<meta name="twitter:image" content="{html_lib.escape(event_image, quote=True)}">', 1,
            )
        head += """<style data-tct-event-detail-images>
.event-detail-photo { margin:0 0 22px; border-radius:12px; overflow:hidden; background:var(--bg-secondary); }
.event-detail-photo img { display:block; width:100%; max-height:420px; aspect-ratio:16/9; object-fit:cover; }
</style>"""
        source_url = _clean_text(event.get("source_url")); event_url = _clean_text(event.get("event_url")); ticket_url = _clean_text(event.get("ticket_url"))
        source_link = f'<a href="{html_lib.escape(source_url, quote=True)}" target="_blank" rel="noopener noreferrer external">{html_lib.escape(_clean_text(event.get("source_name")) or "Official source")}</a>' if source_url else "Official source"
        official = event_url or source_url
        official_link = f'<a class="event-detail-primary" href="{html_lib.escape(official, quote=True)}" target="_blank" rel="noopener noreferrer external">Official event page →</a>' if official else ""
        tickets = f'<a class="event-detail-secondary" href="{html_lib.escape(ticket_url, quote=True)}" target="_blank" rel="noopener noreferrer external">Tickets →</a>' if ticket_url and ticket_url != official else ""
        page = f'''<!DOCTYPE html><html lang="en"><head>{head}</head><body data-tct-event-detail data-event-id="{html_lib.escape(_clean_text(event.get('id')), quote=True)}">
{_page_header(active='events')}
<main class="event-detail-page"><div class="event-detail-shell">
<nav class="tct-breadcrumb" aria-label="Breadcrumb"><a href="/">Home</a><span aria-hidden="true">›</span><a href="/events.html">Events</a><span aria-hidden="true">›</span><span aria-current="page">{html_lib.escape(title)}</span></nav>
<header class="event-detail-hero"><span class="event-detail-category">{html_lib.escape(_clean_text(event.get('category')))}</span><h1>{html_lib.escape(title)}</h1><p class="event-detail-when">{html_lib.escape(when_display)}</p></header>
<div class="event-detail-grid"><article class="event-detail-main">
{event_photo}
<dl class="event-detail-facts"><div><dt>When</dt><dd>{html_lib.escape(when_display)}{(' – ' + html_lib.escape(end)) if time_known and end and end != start else ''}</dd></div><div><dt>Where</dt><dd>{html_lib.escape(location or _clean_text(event.get('county')) + ' County')}</dd></div>{f'<div><dt>Price</dt><dd>{html_lib.escape(_clean_text(event.get("price")))}</dd></div>' if event.get('price') else ''}</dl>
<p class="event-detail-description">{html_lib.escape(description)}</p><div class="event-detail-actions">{official_link}{tickets}</div>
{_event_share_block(title, detail_path)}
<p class="event-detail-source">Event information from {source_link}. Details can change; verify with the organizer before attending.</p>
</article><aside class="event-detail-aside"><h2>More Treasure Coast events</h2><p>Browse concerts, community events, family activities, arts, markets and more across Martin, St. Lucie and Indian River counties.</p><a href="/events.html">Browse the full calendar →</a></aside></div>
</div></main>
{_page_footer()}
</body></html>'''
        out = ROOT / detail_path.lstrip("/")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(page, encoding="utf-8")
        rendered += 1

    recently_ended = 0
    removed = 0
    retained = 0
    future_orphans = 0
    unknown_legacy = 0
    grace = timedelta(days=EVENT_DETAIL_GRACE_DAYS)
    for out in sorted(event_dir.glob("*.html")):
        if out.resolve() in expected_paths:
            continue
        text = out.read_text(encoding="utf-8", errors="ignore")
        detail_path = "/" + out.relative_to(ROOT).as_posix()
        event_id = _event_page_id(out, text)
        keep_forever = detail_path in retain_paths or event_id in retain_ids
        end_at = _event_page_lifecycle_end(text)
        if end_at is None:
            unknown_legacy += 1
            continue
        if end_at > now:
            future_orphans += 1
            if not keep_forever:
                updated = _mark_event_page_unconfirmed(text)
                if updated != text:
                    out.write_text(updated, encoding="utf-8")
            continue
        if keep_forever:
            updated = _mark_event_page_ended(text, end_at, retained=True)
            if updated != text:
                out.write_text(updated, encoding="utf-8")
            retained += 1
            continue
        if now - end_at <= grace:
            updated = _mark_event_page_ended(text, end_at, retained=False)
            if updated != text:
                out.write_text(updated, encoding="utf-8")
            recently_ended += 1
            continue
        out.unlink()
        removed += 1

    payload["events"] = events
    _write_json(path, payload)
    _rewrite_event_listing_links(events)
    from scripts.event_article_links import sync_event_article_links
    sync_event_article_links(ROOT, _read_json(ROOT / "archive.json", []), events)
    return {
        "rendered": rendered,
        "enriched_venue_addresses": enriched_venues,
        "eligible": rendered,
        "total": len(events),
        "recently_ended": recently_ended,
        "removed": removed,
        "retained": retained,
        "future_orphans": future_orphans,
        "unknown_legacy": unknown_legacy,
        "grace_days": EVENT_DETAIL_GRACE_DAYS,
    }


def _rewrite_event_listing_links(events: list[dict]) -> None:
    page_path = ROOT / "events.html"
    if not page_path.exists():
        return
    text = page_path.read_text(encoding="utf-8", errors="ignore")
    detail_by_id = {str(e.get("id")): str(e.get("detail_url")) for e in events if e.get("detail_url")}
    # Server-rendered first page cards.
    for event_id, detail in detail_by_id.items():
        pattern = re.compile(r'(<article\s+class="event-card"[^>]*data-event-id="' + re.escape(event_id) + r'".*?</article>)', re.S)
        m = pattern.search(text)
        if not m:
            continue
        card = m.group(1)
        # Replace the title link and the Event details action, leaving source/ticket links external.
        card = re.sub(r'(<h2\s+class="event-title"><a\s+)href="[^"]+"[^>]*>', r'\1href="' + detail + r'">', card, count=1)
        card = re.sub(r'<a\s+href="[^"]+"\s+target="_blank"\s+rel="noopener noreferrer external">Event details →</a>', f'<a href="{detail}">Event details →</a>', card, count=1)
        text = text[:m.start()] + card + text[m.end():]
    # Progressive-rendering JS. Keep this exact transformation idempotent.
    text = text.replace(
        "const detailsUrl = safeUrl(event.event_url || event.source_url);",
        "const detailsUrl = event.detail_url ? String(event.detail_url) : safeUrl(event.event_url || event.source_url);\n      const detailAttrs = detailsUrl.startsWith('/') ? '' : ' target=\"_blank\" rel=\"noopener noreferrer external\"';",
    )
    text = text.replace(
        '<h2 class="event-title"><a href="${escapeHtml(detailsUrl)}" target="_blank" rel="noopener noreferrer external">${escapeHtml(event.title)}</a></h2>',
        '<h2 class="event-title"><a href="${escapeHtml(detailsUrl)}"${detailAttrs}>${escapeHtml(event.title)}</a></h2>',
    )
    text = text.replace(
        '<div class="event-card-footer"><span>Source: <a href="${escapeHtml(sourceUrl)}" target="_blank" rel="noopener noreferrer external">${escapeHtml(event.source_name)}</a></span><div class="event-actions"><a href="${escapeHtml(detailsUrl)}" target="_blank" rel="noopener noreferrer external">Event details →</a>${tickets}</div></div>',
        '<div class="event-card-footer"><span>Source: <a href="${escapeHtml(sourceUrl)}" target="_blank" rel="noopener noreferrer external">${escapeHtml(event.source_name)}</a></span><div class="event-actions"><a href="${escapeHtml(detailsUrl)}"${detailAttrs}>Event details →</a>${tickets}</div></div>',
    )
    # The calendar is a collection page, not an Event rich-result landing page.
    # Keep Event entities on the unique leaf URLs and make this page a plain ItemList
    # of those canonical detail pages.
    items = []
    for event in events[:10]:
        detail = _clean_text(event.get("detail_url"))
        url = f"{SITE_URL}{detail}" if detail.startswith("/") else (
            _event_absolute_url(event.get("event_url"))
            or _event_absolute_url(event.get("source_url"))
        )
        if not url:
            continue
        items.append({
            "@type":"ListItem",
            "position":len(items)+1,
            "name":_clean_text(event.get("title")),
            "url":url,
        })
    listing_schema = {"@context":"https://schema.org","@type":"ItemList","name":"Treasure Coast Events","itemListElement":items}
    marker_pattern = re.compile(r'<!-- TCT_EVENTS_JSONLD_START -->.*?<!-- TCT_EVENTS_JSONLD_END -->', re.I | re.S)
    listing_json = '<!-- TCT_EVENTS_JSONLD_START -->\n<script type="application/ld+json" data-tct-events-jsonld>' + json.dumps(listing_schema, ensure_ascii=False, separators=(",", ":")) + '</script>\n<!-- TCT_EVENTS_JSONLD_END -->'
    if marker_pattern.search(text):
        text = marker_pattern.sub(listing_json, text, count=1)
    elif re.search(r'</head\s*>', text, flags=re.I):
        # Legacy/minimal event pages may predate the marker block. Insert it once
        # rather than silently leaving stale nested Event markup or no collection schema.
        text = re.sub(r'</head\s*>', listing_json + '\n</head>', text, count=1, flags=re.I)
    else:
        text = listing_json + '\n' + text
    page_path.write_text(text, encoding="utf-8")


def _site_search_button(placement: str = "universal") -> str:
    placement = placement if placement in {"desktop", "mobile", "universal"} else "universal"
    return f'''<button type="button" class="tct-search-toggle tct-search-toggle--{placement}" data-tct-search-toggle aria-label="Search Treasure Coast Today" aria-controls="tct-site-search" aria-expanded="false">
  <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><circle cx="11" cy="11" r="6.5"></circle><path d="m16 16 5 5"></path></svg>
</button>'''


def _site_search_overlay() -> str:
    return '''<div id="tct-site-search" class="tct-search-overlay" data-tct-search-overlay hidden>
  <button type="button" class="tct-search-backdrop" data-tct-search-close aria-label="Close search"></button>
  <section class="tct-search-dialog" role="dialog" aria-modal="true" aria-labelledby="tct-search-title">
    <div class="tct-search-dialog-head">
      <div><span class="tct-search-kicker">Treasure Coast Today</span><h2 id="tct-search-title">Search TCT News</h2></div>
      <button type="button" class="tct-search-close" data-tct-search-close aria-label="Close search">&times;</button>
    </div>
    <form class="tct-search-form" data-tct-search-form action="/search.html" method="get" role="search">
      <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><circle cx="11" cy="11" r="6.5"></circle><path d="m16 16 5 5"></path></svg>
      <input type="search" name="q" data-tct-search-input placeholder="Search local news, cities, people and topics" autocomplete="off" spellcheck="false" aria-label="Search Treasure Coast Today articles">
      <button type="submit">Search</button>
    </form>
    <div class="tct-search-status" data-tct-search-status>Start typing to search TCT articles.</div>
    <div class="tct-search-results" data-tct-search-results></div>
    <div class="tct-search-dialog-foot"><a href="/archive.html">Browse the full archive</a></div>
  </section>
</div>'''


def render_article_search_page() -> None:
    head = _page_head(
        "Search TCT News | Treasure Coast Today",
        "Search Treasure Coast Today articles covering Martin, St. Lucie and Indian River counties.",
        "/search.html",
    )
    head += '\n<meta name="robots" content="noindex,follow">'
    page = f'''<!DOCTYPE html><html lang="en"><head>{head}</head><body>
{_page_header(active='')}
<main class="site-search-page"><div class="site-search-page-shell">
<nav class="tct-breadcrumb" aria-label="Breadcrumb"><a href="/">Home</a><span aria-hidden="true">›</span><span aria-current="page">Search</span></nav>
<header class="site-search-page-hero"><span class="archive-eyebrow">Search</span><h1>Search TCT News</h1><p>Find reporting from across Martin, St. Lucie and Indian River counties.</p></header>
<form class="tct-search-page-form" data-tct-search-page-form role="search" action="/search.html" method="get">
  <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><circle cx="11" cy="11" r="6.5"></circle><path d="m16 16 5 5"></path></svg>
  <input type="search" name="q" data-tct-search-page-input placeholder="Search headlines, places, people or topics" autocomplete="off" spellcheck="false" aria-label="Search Treasure Coast Today articles">
  <button type="submit">Search</button>
</form>
<div class="tct-search-page-status" data-tct-search-page-status>Enter a search above, or <a href="/archive.html">browse the full archive</a>.</div>
<div class="tct-search-page-results" data-tct-search-page-results></div>
</div></main>
{_page_footer()}
</body></html>'''
    (ROOT / "search.html").write_text(page, encoding="utf-8")


def _normalize_quick_links_columns(text: str) -> str:
    """Split the modern Quick Links footer group into two real columns.

    Older retained pages may still have one flat footer-links list.  Migrate only
    the footer-v2 Quick Links group and leave unrelated legacy/simple footers alone.
    """
    if "footer-v2" not in text or "Quick Links" not in text or "footer-links-column" in text:
        return text
    pattern = re.compile(
        r'(<div\b[^>]*class=["\'][^"\']*\bfooter-column\b[^"\']*["\'][^>]*>\s*'
        r'<strong>\s*Quick Links\s*</strong>\s*'
        r'<div\b[^>]*class=["\'][^"\']*\bfooter-links\b[^"\']*["\'][^>]*>)'
        r'(.*?)'
        r'(</div>\s*</div>)',
        re.I | re.S,
    )
    match = pattern.search(text)
    if not match:
        return text
    links = re.findall(r'<a\b[^>]*>.*?</a>', match.group(2), re.I | re.S)
    if len(links) < 2:
        return text
    split = (len(links) + 1) // 2
    left = "\n".join(f"          {link.strip()}" for link in links[:split])
    right = "\n".join(f"          {link.strip()}" for link in links[split:])
    replacement = (
        match.group(1)
        + '\n        <div class="footer-links-column">\n' + left + '\n        </div>'
        + '\n        <div class="footer-links-column">\n' + right + '\n        </div>\n      '
        + match.group(3)
    )
    return text[:match.start()] + replacement + text[match.end():]


def inject_site_navigation() -> dict:
    updated = scanned = 0
    for path in ROOT.rglob("*.html"):
        # Generated event/detail/search pages are included and should receive the same chrome.
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "site-masthead" not in text and "<footer" not in text:
            continue
        scanned += 1
        original = text
        # Public-service directory: keep it in More on both desktop/mobile and
        # in Quick Links without promoting it to a primary top-level section.
        # Check each surface independently. A footer/breadcrumb link must not
        # suppress a missing masthead link on the same page.
        mobile_match = re.search(r'<nav\s+id=["\']tct-mobile-nav["\'][^>]*>.*?</nav>', text, re.I | re.S)
        if mobile_match and '/missing-persons.html' not in mobile_match.group(0):
            mobile = mobile_match.group(0).replace(
                '<a href="/weather.html" class="mobile-nav-link">Weather</a>',
                '<a href="/weather.html" class="mobile-nav-link">Weather</a>\n          <a href="/missing-persons.html" class="mobile-nav-link">Missing Persons</a>',
                1,
            )
            text = text[:mobile_match.start()] + mobile + text[mobile_match.end():]

        desktop_match = re.search(
            r'<nav\s+class=["\'][^"\']*\bcategory-nav\b[^"\']*["\'][^>]*>.*?</nav>',
            text, re.I | re.S,
        )
        if desktop_match and '/missing-persons.html' not in desktop_match.group(0):
            desktop = desktop_match.group(0).replace(
                '<a href="/weather.html" class="nav-section-link">Weather</a>',
                '<a href="/weather.html" class="nav-section-link">Weather</a>\n              <a href="/missing-persons.html" class="nav-section-link">Missing Persons</a>',
                1,
            )
            text = text[:desktop_match.start()] + desktop + text[desktop_match.end():]

        footer_match = re.search(r'<footer\b.*?</footer>', text, re.I | re.S)
        if footer_match and '/missing-persons.html' not in footer_match.group(0):
            footer = footer_match.group(0).replace(
                '<a href="/weather.html">Weather</a>',
                '<a href="/weather.html">Weather</a>\n          <a href="/missing-persons.html">Missing Persons</a>',
                1,
            )
            text = text[:footer_match.start()] + footer + text[footer_match.end():]

        if '/news-tip.html' not in text:
            # Mobile More menu: place before Contact.
            text = text.replace('<a href="/contact.html" class="mobile-nav-link">Contact</a>', '<a href="/news-tip.html" class="mobile-nav-link">News Tip</a>\n          <a href="/contact.html" class="mobile-nav-link">Contact</a>')
            # Desktop More menu: place after Archive.
            text = text.replace('<a href="/archive.html" class="nav-section-link">Archive</a>', '<a href="/archive.html" class="nav-section-link">Archive</a>\n              <a href="/news-tip.html" class="nav-section-link">News Tip</a>')
        # The footer is independent of masthead and body links.
        text = ensure_submission_footer(text)
        text = _normalize_quick_links_columns(text)

        # Sitewide article search: keep a desktop trigger with account controls
        # and a separate mobile trigger beside the hamburger. Both target the
        # same accessible overlay. Rebuild the trigger pair every run so pages
        # from the previous one-button rollout migrate cleanly and idempotently.
        if 'site-masthead' in text:
            text = re.sub(
                r'\s*<button\b(?=[^>]*\bclass=["\'][^"\']*\btct-search-toggle\b[^"\']*["\'])[^>]*>.*?</button>',
                '', text, flags=re.I | re.S,
            )
            # Previous fallback markup wraps its trigger; removing the button
            # can leave an empty wrapper, so normalize that before reinserting.
            text = re.sub(
                r'\s*<div\b[^>]*class=["\'][^"\']*\btct-search-legacy-slot\b[^"\']*["\'][^>]*>\s*</div>',
                '', text, flags=re.I | re.S,
            )
            actions = re.search(r'(<div\b[^>]*class=["\'][^"\']*header-actions[^"\']*["\'][^>]*>)', text, re.I)
            hamburger = re.search(
                r'(<button\b(?=[^>]*\bclass=["\'][^"\']*\bmobile-nav-toggle-button\b[^"\']*["\'])[^>]*>.*?</button>)',
                text, re.I | re.S,
            )
            if actions:
                desktop_button = _site_search_button("desktop" if hamburger else "universal")
                text = text[:actions.end()] + '\n          ' + desktop_button + text[actions.end():]
            else:
                weather = re.search(r'<a\b[^>]*class=["\'][^"\']*masthead-live-weather[^"\']*["\']', text, re.I)
                if weather:
                    text = text[:weather.start()] + _site_search_button("universal") + '\n        ' + text[weather.start():]
                else:
                    masthead_open = re.search(r'<header\b[^>]*class=["\'][^"\']*site-masthead[^"\']*["\'][^>]*>', text, re.I)
                    if masthead_open:
                        text = text[:masthead_open.end()] + '\n    <div class="tct-search-legacy-slot">' + _site_search_button("universal") + '</div>' + text[masthead_open.end():]
            if hamburger:
                # Re-find after the desktop insertion because string offsets changed.
                hamburger = re.search(
                    r'(<button\b(?=[^>]*\bclass=["\'][^"\']*\bmobile-nav-toggle-button\b[^"\']*["\'])[^>]*>.*?</button>)',
                    text, re.I | re.S,
                )
                if hamburger:
                    text = text[:hamburger.end()] + '\n          ' + _site_search_button("mobile") + text[hamburger.end():]
        if 'data-tct-search-overlay' not in text and 'site-masthead' in text:
            masthead = re.search(r'<header\b[^>]*class=["\'][^"\']*site-masthead[^"\']*["\'][^>]*>.*?</header>', text, re.I | re.S)
            if masthead:
                text = text[:masthead.end()] + '\n  ' + _site_search_overlay() + text[masthead.end():]

        if text != original:
            path.write_text(text, encoding="utf-8"); updated += 1
    return {"scanned": scanned, "updated": updated}


def enhance_homepage() -> dict:
    path = ROOT / "index.html"
    if not path.exists(): return {"updated":False}
    original = path.read_text(encoding="utf-8")
    text = original
    replacements = {
        "Stuart · Jensen Beach · Palm City · Hobe Sound": '<a href="/stuart/">Stuart</a> · <a href="/jensen-beach/">Jensen Beach</a> · <a href="/palm-city/">Palm City</a> · <a href="/hobe-sound/">Hobe Sound</a>',
        "Port St. Lucie · Fort Pierce": '<a href="/port-st-lucie/">Port St. Lucie</a> · <a href="/fort-pierce/">Fort Pierce</a>',
        "Vero Beach · Sebastian · Fellsmere": '<a href="/vero-beach/">Vero Beach</a> · <a href="/sebastian/">Sebastian</a> · <a href="/fellsmere/">Fellsmere</a>',
    }
    for old,new in replacements.items(): text = text.replace(old,new)
    module = MOST_READ_HOME_START + MOST_READ_HOME_END
    text = _replace_marker(text, MOST_READ_HOME_START, MOST_READ_HOME_END, module)
    if MOST_READ_HOME_START not in text:
        county = re.search(r'<div\s+class="county-panels-grid">', text, re.I)
        if county:
            text = text[:county.start()] + module + "\n    " + text[county.start():]
    if text != original:
        path.write_text(text, encoding="utf-8")
    return {"updated": text != original}


def inject_preferred_source_static_pages() -> dict:
    updated = 0
    for name in ("about.html", "newsroom.html"):
        path = ROOT / name
        if not path.exists(): continue
        original = path.read_text(encoding="utf-8")
        text = _replace_marker(original, PREFERRED_MARKER_START, PREFERRED_MARKER_END, _preferred_source_module(False))
        if PREFERRED_MARKER_START not in text:
            close = re.search(r"</main\s*>", text, re.I)
            if close: text = text[:close.start()] + _preferred_source_module(False) + "\n" + text[close.start():]
        text = _ensure_preferred_script(text)
        if text != original:
            path.write_text(text, encoding="utf-8"); updated += 1
    return {"updated":updated}


def _upsert_meta(text: str, name: str, content: str) -> str:
    tag = f'<meta name="{name}" content="{html_lib.escape(content, quote=True)}">'
    pattern = re.compile(r'<meta\s+name=["\']' + re.escape(name) + r'["\'][^>]*>', re.I)
    if pattern.search(text): return pattern.sub(tag, text, count=1)
    close = re.search(r"</head\s*>", text, re.I)
    return text[:close.start()] + tag + "\n" + text[close.start():] if close else text


def normalize_assets_and_analytics() -> dict:
    supabase_url = os.getenv("TCT_SUPABASE_URL", "").strip().rstrip("/")
    updated = scanned = 0
    for path in ROOT.rglob("*.html"):
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "</head" not in text.lower(): continue
        scanned += 1; original = text
        text = re.sub(r'/style\.css\?v=[^"\']+', f'/style.css?v={ASSET_VERSION}', text)
        text = re.sub(r'/main\.js\?v=[^"\']+', f'/main.js?v={ASSET_VERSION}', text)
        # Migrate retained/static pages from the old SVG favicon to the current PNG.
        text = re.sub(
            r'<link\b(?=[^>]*\brel=["\'][^"\']*\bicon\b[^"\']*["\'])'
            r'(?=[^>]*\bhref=["\'](?:https://treasurecoast\.today)?/favicon\.svg(?:\?[^"\']*)?["\'])[^>]*>',
            '<link rel="icon" href="/favicon.png" type="image/png">',
            text,
            flags=re.I,
        )
        if text != original:
            path.write_text(text, encoding="utf-8"); updated += 1
    # New pages and postprocessed pages must keep the Mediavine loader contract.
    mv = _apply_mediavine_sitewide(ROOT)
    return {"scanned": scanned, "updated": updated, "mediavine": mv}


def _build_event_discovery(events: list[dict], *, now: datetime | None = None) -> dict:
    """Generate crawlable month/county collections and a scoped XML sitemap."""
    base = ROOT / "events" / "calendar"
    base.mkdir(parents=True, exist_ok=True)
    active = []
    for event in events:
        if not isinstance(event, dict):
            continue
        detail = _clean_text(event.get("detail_url"))
        if not re.fullmatch(r"/events/[0-9a-f]{18}-[^/]+\.html", detail):
            continue
        if not (ROOT / detail.lstrip("/")).is_file():
            continue
        active.append(event)
    groups = defaultdict(list)
    labels = {"martin": "Martin County", "st-lucie": "St. Lucie County", "indian-river": "Indian River County"}
    today = (now if now is not None else _event_now()).date()
    saturday = today + timedelta(days=(5 - today.weekday()) % 7)
    if today.weekday() == 6:
        saturday = today - timedelta(days=1)
    sunday = saturday + timedelta(days=1)
    for event in active:
        month = str(event.get("starts_at") or "")[:7]
        if re.fullmatch(r"\d{4}-(?:0[1-9]|1[0-2])", month):
            groups[month].append(event)
        county = {"Martin": "martin", "St. Lucie": "st-lucie", "Indian River": "indian-river"}.get(event.get("county"))
        if county:
            groups[county].append(event)
        city = _clean_text(event.get("city"))
        if city:
            city_key = "city-" + _event_slug(city)
            groups[city_key].append(event)
            labels[city_key] = city
        start = _parse_event_datetime(event.get("starts_at"))
        end = _event_effective_end(event)
        if start and end and start.date() <= sunday and end.date() >= max(today, saturday):
            groups["this-weekend"].append(event)
            labels["this-weekend"] = "This weekend on the Treasure Coast"
    for key in groups:
        if key not in labels:
            labels[key] = datetime.strptime(key, "%Y-%m").strftime("%B %Y")
    esc = html_lib.escape
    nav = "".join(f'<li><a href="/events/calendar/{key}.html">{esc(labels[key])} events</a> ({len(groups[key])})</li>'
                  for key in sorted(groups))
    expected = {"index.html"}
    try:
        chrome_header, chrome_footer = _page_header(active="events"), _page_footer()
    except RuntimeError:
        chrome_header, chrome_footer = "", ""
    def write_page(name, title, body):
        path = f"/events/calendar/{name}"
        head = _page_head(title + " | Treasure Coast Today", title + ". Browse upcoming local events and official event details.", path)
        markup = f'<!doctype html><html lang="en"><head>{head}</head><body>{chrome_header}<main class="event-detail-page"><div class="event-detail-shell"><nav aria-label="Calendar"><a href="/events.html">Events</a> · <a href="/events/calendar/index.html">Browse by month, city or county</a></nav><h1>{esc(title)}</h1>{body}</div></main>{chrome_footer}</body></html>'
        (base / name).write_text(markup, encoding="utf-8")
    # The overview also links every leaf, so even records with incomplete group
    # metadata have a crawlable path; month and county pages are useful filters.
    def event_list(rows):
        return "<ul>" + "".join(
            f'<li><a href="{esc(e["detail_url"], quote=True)}">{esc(_clean_text(e.get("title")))}</a> — {esc(_format_event_date(str(e.get("starts_at") or "")))}'
            + (f' · {esc(_clean_text(e.get("city")))}' if _clean_text(e.get("city")) else "") + "</li>"
            for e in sorted(rows, key=lambda x: (str(x.get("starts_at") or ""), str(x.get("title") or "")))
        ) + "</ul>"
    write_page("index.html", "Upcoming Treasure Coast events by month, city and county", "<h2>Browse the calendar</h2><ul>" + nav + "</ul><h2>All upcoming events</h2>" + event_list(active))
    for key, rows in groups.items():
        name = key + ".html"
        expected.add(name)
        title = "Things to do this weekend on the Treasure Coast" if key == "this-weekend" else labels[key] + " events"
        write_page(name, title, event_list(rows))
    for old in base.glob("*.html"):
        if old.name not in expected:
            old.unlink()
    listing = ROOT / "events.html"
    if listing.exists():
        text = listing.read_text(encoding="utf-8")
        marker = '<!-- TCT_EVENT_DISCOVERY_START --><p class="event-discovery-nav"><a href="/events/calendar/index.html">Browse all events by month, city or county</a></p><!-- TCT_EVENT_DISCOVERY_END -->'
        pattern = r"<!-- TCT_EVENT_DISCOVERY_START -->.*?<!-- TCT_EVENT_DISCOVERY_END -->"
        if re.search(pattern, text, re.S):
            text = re.sub(pattern, lambda _: marker, text, count=1, flags=re.S)
        else:
            text = re.sub(r"</main\s*>", lambda m: marker + m.group(0), text, count=1, flags=re.I)
        listing.write_text(text, encoding="utf-8")
    ns = "http://www.sitemaps.org/schemas/sitemap/0.9"
    ET.register_namespace("", ns)
    root = ET.Element(f"{{{ns}}}urlset")
    urls = sorted({e["detail_url"] for e in active} | {"/events/calendar/" + n for n in expected})
    for url in urls:
        node = ET.SubElement(root, f"{{{ns}}}url")
        ET.SubElement(node, f"{{{ns}}}loc").text = SITE_URL + url
    tree = ET.ElementTree(root)
    ET.indent(tree, space="  ")
    tree.write(ROOT / "events" / "sitemap.xml", encoding="utf-8", xml_declaration=True)
    report = {"event_urls": len(active), "hub_pages": len(expected),
              "missing_address": sum(not _clean_text(e.get("address")) for e in active),
              "missing_description": sum(not _clean_text(e.get("description")) for e in active),
              "missing_image": sum(not _clean_text(e.get("image_url")) for e in active)}
    by_source = defaultdict(lambda: {"pages": 0, "missing_address": 0, "missing_description": 0, "missing_image": 0,
                                    "generic_source_link": 0, "missing_location_name": 0})
    for event in active:
        row = by_source[_clean_text(event.get("source_id")) or "unknown"]
        row["pages"] += 1
        for field in ("address", "description", "image"):
            key = "image_url" if field == "image" else field
            row["missing_" + field] += not bool(_clean_text(event.get(key)))
        row["generic_source_link"] += not bool(event.get("event_url")) or event.get("event_url") == event.get("source_url")
        row["missing_location_name"] += not bool(_clean_text(event.get("venue")))
    report["sources"] = dict(sorted(by_source.items()))
    _write_json(ROOT / "events" / "seo-report.json", report)
    return report


def update_sitemap(*, now: datetime | None = None) -> dict:
    path = ROOT / "sitemap.xml"
    if not path.exists(): return {"added":0,"removed_event_urls":0}
    ET.register_namespace("", "http://www.sitemaps.org/schemas/sitemap/0.9")
    tree = ET.parse(path); root = tree.getroot(); ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"

    # Event leaf URLs are workflow-owned and temporary. Reconcile them instead of
    # append-only growth so ended events leave the sitemap immediately and a page
    # deleted after the grace period cannot remain advertised to crawlers.
    removed_event_urls = 0
    event_prefix = f"{SITE_URL}/events/"
    for node in list(root.findall(f"{ns}url")):
        loc = node.find(f"{ns}loc")
        value = loc.text if loc is not None else ""
        if value and value.startswith(event_prefix) and value.endswith(".html"):
            root.remove(node); removed_event_urls += 1

    existing = {node.text for node in root.findall(f"{ns}url/{ns}loc") if node.text}
    additions = []
    for static, priority, change in [("/events.html","0.8","daily"),("/missing-persons.html","0.7","daily"),("/news-tip.html","0.6","monthly")]:
        if static != "/missing-persons.html" or (ROOT / static.lstrip("/")).exists():
            additions.append((f"{SITE_URL}{static}", priority, change, ""))
    for city in CITY_CONFIG:
        if (ROOT / city["slug"] / "index.html").exists(): additions.append((f"{SITE_URL}/{city['slug']}/","0.8","daily",""))
    for slug in discovery.hub_paths(ROOT):
        additions.append((f"{SITE_URL}/{slug}/", "0.8", "daily", ""))
    events = _read_json(ROOT / "data" / "events.json", {}).get("events", [])
    for e in events if isinstance(events,list) else []:
        detail = e.get("detail_url") if isinstance(e,dict) else None
        if detail: additions.append((f"{SITE_URL}{detail}","0.5","weekly",""))

    missing_payload = _read_json(ROOT / "data" / "missing-persons.json", {})
    missing_people = missing_payload.get("people", []) if isinstance(missing_payload, dict) else []
    missing_lastmod = str(missing_payload.get("updated_at") or "")[:10] if isinstance(missing_payload, dict) else ""
    for person in missing_people if isinstance(missing_people, list) else []:
        detail = person.get("detail_url") if isinstance(person, dict) else None
        if detail and (ROOT / str(detail).lstrip("/")).exists():
            additions.append((f"{SITE_URL}{detail}", "0.5", "weekly", missing_lastmod))

    for retained in sorted(_retained_event_paths()):
        if (ROOT / retained.lstrip("/")).exists():
            additions.append((f"{SITE_URL}{retained}","0.3","monthly",""))

    added = 0
    for loc, priority, change, lastmod in additions:
        if loc in existing: continue
        u=ET.SubElement(root,f"{ns}url"); ET.SubElement(u,f"{ns}loc").text=loc
        ET.SubElement(u,f"{ns}changefreq").text=change; ET.SubElement(u,f"{ns}priority").text=priority
        if lastmod: ET.SubElement(u,f"{ns}lastmod").text=lastmod
        existing.add(loc); added += 1
    ET.indent(tree, space="  ")
    tree.write(path, encoding="utf-8", xml_declaration=True)
    event_discovery = _build_event_discovery(events if isinstance(events, list) else [], now=now)
    return {"added":added,"removed_event_urls":removed_event_urls,"total":len(existing),"event_discovery":event_discovery}


def prune_expired_event_detail_pages() -> dict:
    """Reconcile inactive event pages that crossed a lifecycle cutoff during a long run.

    The initial audience build already retires expired pages. But after that build,
    membership preparation and final quality checks can take long enough for a
    recently ended page to pass the 30-day boundary, or a future orphan to end.
    Run this deterministic sweep immediately before final validation; it never
    rebuilds active event content.

    Unknown legacy pages and explicit retention overrides must never be guessed
    away. All other event lifecycle checks remain strict and independent.
    """
    payload = _read_json(ROOT / "data" / "events.json", None)
    if not isinstance(payload, dict) or not isinstance(payload.get("events"), list):
        raise RuntimeError("Event lifecycle finalization requires a valid events.json events list")

    active_paths = {
        str(event.get("detail_url"))
        for event in payload["events"]
        if isinstance(event, dict) and event.get("detail_url")
    }
    retained_paths = _retained_event_paths()
    now = _event_now()
    grace = timedelta(days=EVENT_DETAIL_GRACE_DAYS)
    scanned = 0
    removed = 0
    newly_ended = 0
    preserved_without_lifecycle = 0
    event_dir = ROOT / "events"
    if event_dir.exists():
        for path in sorted(event_dir.glob("*.html")):
            detail = "/" + path.relative_to(ROOT).as_posix()
            if detail in active_paths:
                continue
            retained = detail in retained_paths
            scanned += 1
            text = path.read_text(encoding="utf-8", errors="ignore")
            end_at = _event_page_lifecycle_end(text)
            if end_at is None:
                preserved_without_lifecycle += 1
                continue
            if end_at > now:
                continue
            if not retained and now - end_at > grace:
                path.unlink()
                removed += 1
            elif 'data-tct-event-ended' not in text:
                updated = _mark_event_page_ended(text, end_at, retained=retained)
                if updated != text:
                    path.write_text(updated, encoding="utf-8")
                    newly_ended += 1

    # Reconciliation is idempotent and also evicts any now-retired URLs from
    # sitemap.xml. It does not change articles, archive identities or event data.
    sitemap = update_sitemap(now=now)
    return {
        "checked_inactive": scanned,
        "removed": removed,
        "newly_ended": newly_ended,
        "preserved_unknown_legacy": preserved_without_lifecycle,
        "sitemap": sitemap,
        "grace_days": EVENT_DETAIL_GRACE_DAYS,
    }


def validate_event_detail_lifecycle(*, now: datetime | None = None) -> dict:
    failures: list[str] = []
    now = now if now is not None else _event_now()
    grace = timedelta(days=EVENT_DETAIL_GRACE_DAYS)
    events_payload = _read_json(ROOT / "data" / "events.json", {})
    events = events_payload.get("events", []) if isinstance(events_payload, dict) else []
    active_paths = {
        str(event.get("detail_url"))
        for event in events if isinstance(event, dict) and event.get("detail_url")
    }
    retained_paths = _retained_event_paths()

    sitemap_path = ROOT / "sitemap.xml"
    sitemap_locs: set[str] = set()
    if sitemap_path.exists():
        try:
            tree = ET.parse(sitemap_path); root = tree.getroot(); ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
            sitemap_locs = {node.text for node in root.findall(f"{ns}url/{ns}loc") if node.text}
        except Exception as exc:
            failures.append(f"sitemap parse: {exc}")

    for detail in sorted(active_paths):
        path = ROOT / detail.lstrip("/")
        if not path.exists():
            failures.append(f"active event page missing {detail}")
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if '"@type":"Event"' not in text:
            failures.append(f"active event schema missing {detail}")
        if "data-tct-event-ended" in text:
            failures.append(f"active event marked ended {detail}")
        if re.search(r'<meta\b[^>]*name=["\'](?:robots|googlebot)["\'][^>]*content=["\'][^"\']*noindex', text, re.I):
            failures.append(f"active event noindex {detail}")
        if f'<link rel="canonical" href="{SITE_URL}{detail}">' not in text:
            failures.append(f"active event canonical mismatch {detail}")
        if f"{SITE_URL}{detail}" not in sitemap_locs:
            failures.append(f"active event missing sitemap {detail}")

    # Cross-check independent event discovery against real rendered pages.
    discovery_sitemap = ROOT / "events" / "sitemap.xml"
    if discovery_sitemap.exists():
        try:
            ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
            urls = {n.text for n in ET.parse(discovery_sitemap).getroot().findall(f"{ns}url/{ns}loc") if n.text}
            leaf_urls = {u for u in urls if re.fullmatch(re.escape(SITE_URL) + r"/events/[0-9a-f]{18}-[^/]+\.html", u)}
            expected_urls = {SITE_URL + p for p in active_paths if re.fullmatch(r"/events/[0-9a-f]{18}-[^/]+\.html", p)}
            if leaf_urls != expected_urls:
                failures.append("dedicated event sitemap does not match active detail pages")
            hub = ROOT / "events" / "calendar" / "index.html"
            if not hub.exists():
                failures.append("crawlable calendar index missing")
            else:
                markup = hub.read_text(encoding="utf-8")
                for url in expected_urls:
                    if f'href="{url[len(SITE_URL):]}"' not in markup:
                        failures.append(f"event missing from crawlable calendar {url}")
            for url in urls:
                if not url.startswith(SITE_URL + "/events/") or not (ROOT / url[len(SITE_URL):].lstrip("/")).is_file():
                    failures.append(f"invalid event sitemap URL {url}")
        except Exception as exc:
            failures.append(f"dedicated event sitemap parse: {exc}")

    checked = 0
    event_dir = ROOT / "events"
    if event_dir.exists():
        for path in sorted(event_dir.glob("*.html")):
            detail = "/" + path.relative_to(ROOT).as_posix()
            if detail in active_paths:
                continue
            checked += 1
            text = path.read_text(encoding="utf-8", errors="ignore")
            end_at = _event_page_lifecycle_end(text)
            retained = detail in retained_paths
            if end_at is None:
                # Legacy pages without machine-readable lifecycle data are preserved
                # fail-closed rather than guessed/deleted.
                continue
            if end_at > now:
                if f"{SITE_URL}{detail}" in sitemap_locs and not retained:
                    failures.append(f"orphan future event remains in sitemap {detail}")
                continue
            if retained:
                if '"@type":"Event"' in text:
                    failures.append(f"retained ended event still exposes Event schema {detail}")
                if "data-tct-event-ended" not in text:
                    failures.append(f"retained ended event missing ended notice {detail}")
                if f"{SITE_URL}{detail}" not in sitemap_locs:
                    failures.append(f"retained event missing sitemap {detail}")
                continue
            age = now - end_at
            if age <= grace:
                if "data-tct-event-ended" not in text:
                    failures.append(f"recently ended event missing ended notice {detail}")
                if '"@type":"Event"' in text:
                    failures.append(f"recently ended event still exposes Event schema {detail}")
                if '<meta name="robots" content="noindex,follow">' not in text:
                    failures.append(f"recently ended event missing noindex {detail}")
                if f"{SITE_URL}{detail}" in sitemap_locs:
                    failures.append(f"recently ended event remains in sitemap {detail}")
            else:
                failures.append(f"expired event page still exists after grace period {detail}")

    allowed_sitemap = active_paths | retained_paths
    for loc in sitemap_locs:
        if loc.startswith(f"{SITE_URL}/events/") and loc.endswith(".html"):
            detail = loc[len(SITE_URL):]
            if detail not in allowed_sitemap:
                failures.append(f"unmanaged event sitemap URL {detail}")

    if failures:
        raise RuntimeError("Event detail lifecycle contract FAILED: " + "; ".join(failures[:20]))
    return {"active":len(active_paths),"checked_inactive":checked,"retained":len(retained_paths),"failures":0,"grace_days":EVENT_DETAIL_GRACE_DAYS}


def validate_features(archive: list[dict]) -> dict:
    failures=[]
    # City hubs must be substantive and crawlable.
    for city in CITY_CONFIG:
        p=ROOT/city["slug"]/"index.html"
        count=sum(1 for e in archive if city["slug"] in {c["slug"] for c in _entry_cities(e)})
        if count >= 3:
            if not p.exists(): failures.append(f"missing city page {city['slug']}")
            else:
                text=p.read_text(encoding="utf-8")
                if f'<link rel="canonical" href="{SITE_URL}/{city["slug"]}/">' not in text: failures.append(f"city canonical {city['slug']}")
                if text.count('class="city-story-card') < min(3,count): failures.append(f"thin city page {city['slug']}")
    archive_text=(ROOT/"archive.html").read_text(encoding="utf-8")
    for token in ("data-archive-query","data-archive-county","data-archive-city","data-archive-category","data-archive-from","data-archive-to"):
        if token not in archive_text: failures.append(f"archive missing {token}")
    tip=(ROOT/"news-tip.html").read_text(encoding="utf-8")
    if 'mailto:tips@treasurecoast.today' not in tip or 'mailto:hello@treasurecoast.today' in tip.split('<main class="news-tip-page">', 1)[-1].split('</main>', 1)[0]:
        failures.append("news tip missing newsroom email link")
    for forbidden in ('news-tip-form', 'formspree.io', 'multipart/form-data', 'name="attachment"', 'name="form_type"'):
        if forbidden.lower() in tip.lower(): failures.append(f"news tip contains forbidden form token {forbidden}")
    story_index=_read_json(ROOT/"data"/"story-index.json",{})
    stories = story_index.get("stories",{}) if isinstance(story_index,dict) else {}
    if len(stories) < 10: failures.append("story-index too small")
    elif not all(key in next(iter(stories.values())) for key in ("headline","teaser","category","date","cities","counties")): failures.append("story-index missing search fields")
    search_path=ROOT/"search.html"
    if not search_path.exists(): failures.append("missing search page")
    else:
        search_text=search_path.read_text(encoding="utf-8",errors="ignore")
        for token in ('data-tct-search-page-input','data-tct-search-page-results','name="robots" content="noindex,follow"'):
            if token not in search_text: failures.append(f"search page missing {token}")
    chrome_text=(ROOT/"about.html").read_text(encoding="utf-8",errors="ignore") if (ROOT/"about.html").exists() else ""
    if 'data-tct-search-toggle' not in chrome_text or 'data-tct-search-overlay' not in chrome_text: failures.append("sitewide search chrome missing")
    # Check a representative sample plus every current-month article.
    current_articles=[]
    for row in archive:
        p=ROOT/_entry_url(row).lstrip("/")
        if p.exists() and (_entry_date(row).startswith("2026-09") or len(current_articles)<20): current_articles.append((row,p))
    for row,p in current_articles[:160]:
        text=p.read_text(encoding="utf-8",errors="ignore")
        if "article-headline" not in text: continue
        if BREADCRUMB_MARKER_START not in text or "data-tct-breadcrumb-jsonld" not in text: failures.append(f"breadcrumb {p.name}")
        if PREFERRED_SOURCE_SCRIPT not in text or "google-add-preferred-source-btn" not in text: failures.append(f"preferred source {p.name}")
        if "community-partner-card" not in text or COMMUNITY_PARTNER_URL not in text or COMMUNITY_PARTNER_IMAGE not in text: failures.append(f"community partner {p.name}")
    if failures:
        raise RuntimeError("Audience/SEO feature contract FAILED: " + "; ".join(failures[:20]))
    return {"checked_articles":min(160,len(current_articles)),"failures":0}


def render_discovery_hubs(archive: list[dict]) -> dict:
    # The event-only/sitemap entry point must remain independent of the
    # newsroom engine. Only real receipt-bearing article hubs need this rule.
    prioritize = None
    if any(isinstance(row, dict) and row.get("followup_publication_receipt") for row in archive):
        from tct_engine.followup_publication import superseded_editions

        def prioritize(matches):
            superseded = superseded_editions(archive, (discovery.slug_for(row) for row in matches))
            if not superseded:
                return matches
            # Prioritize the current 40-story front without burying earlier
            # editions at the end of cumulative multi-year topic collections.
            front = [row for row in matches if discovery.slug_for(row) not in superseded][:40]
            front_slugs = {discovery.slug_for(row) for row in front}
            return front + [row for row in matches if discovery.slug_for(row) not in front_slugs]

    return discovery.render_hubs(ROOT, archive, page_head=_page_head, page_header=_page_header, page_footer=_page_footer,
                                 story_card=_render_story_card, county_keys=_entry_county_keys, cities=CITY_CONFIG, entry_date=_entry_date, entry_cities=_entry_cities,
                                 activity_sort_key=_archive_activity_sort_key,
                                 **({"prioritize_editions": prioritize} if prioritize is not None else {}))


def build() -> dict:
    archive = _read_json(ROOT / "archive.json", [])
    if not isinstance(archive, list):
        raise RuntimeError("archive.json must be a top-level array")
    report = {}
    report["city_pages"] = render_city_pages(archive)
    report["archive"] = render_searchable_archive(archive)
    render_article_search_page(); report["article_search"] = True
    render_news_tip_page(); report["news_tip"] = True
    # Rendering, discovery and validation must agree on the same instant.
    event_now = _event_now()
    report["events"] = render_event_detail_pages(now=event_now)
    report["story_index"] = write_story_index(archive)
    report["discovery_hubs"] = render_discovery_hubs(archive)
    report["articles"] = enhance_articles(archive)
    report["preferred_static"] = inject_preferred_source_static_pages()
    report["homepage"] = enhance_homepage()
    report["navigation"] = inject_site_navigation()
    report["sitemap"] = update_sitemap(now=event_now)
    report["discovery_sitemap"] = discovery.append_hub_sitemap(ROOT)
    report["discovery_audit"] = discovery.discovery_audit(ROOT, archive)
    report["event_lifecycle"] = validate_event_detail_lifecycle(now=event_now)
    report["assets"] = normalize_assets_and_analytics()
    report["validation"] = validate_features(archive)
    _write_json(ROOT / "data" / "audience-features-report.json", report)
    print("Audience/SEO features built:", json.dumps(report, ensure_ascii=False))
    return report


def main(argv=None) -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--validate-only", action="store_true")
    parser.add_argument("--article-recirculation-only", action="store_true", help="Refresh article recommendations and existing article presentation metadata without rebuilding events or generating news.")
    parser.add_argument("--events-only", action="store_true", help="Render and retire event detail pages, reconcile event sitemap URLs, and validate the event lifecycle.")
    parser.add_argument("--validate-events-only", action="store_true", help="Validate only the event-detail lifecycle contract.")
    parser.add_argument("--prune-expired-events", action="store_true", help="Final prevalidation pass: reconcile newly ended and expired inactive event pages and the sitemap.")
    args=parser.parse_args(argv)
    archive=_read_json(ROOT/"archive.json",[])
    if args.article_recirculation_only:
        render_city_pages(archive)
        print("Discovery hubs:", json.dumps(render_discovery_hubs(archive), ensure_ascii=False))
        print("Article recommendations refreshed:", json.dumps(enhance_articles(archive), ensure_ascii=False))
        from scripts.event_article_links import sync_event_article_links
        print("Event article links:", json.dumps(sync_event_article_links(ROOT, archive, _read_json(ROOT / "data/events.json", {}).get("events", []))))
        print("Discovery sitemap:", json.dumps(discovery.append_hub_sitemap(ROOT), ensure_ascii=False))
        _write_json(ROOT / "data" / "discovery-audit.json", discovery.discovery_audit(ROOT, archive))
        return 0
    if args.prune_expired_events:
        report = prune_expired_event_detail_pages()
        print("Late event expiration cleanup:", json.dumps(report, ensure_ascii=False))
        return 0
    if args.validate_events_only:
        report = validate_event_detail_lifecycle()
        print("Event detail lifecycle validation PASSED:", json.dumps(report, ensure_ascii=False)); return 0
    if args.events_only:
        event_now = _event_now()
        report = {"events": render_event_detail_pages(now=event_now), "sitemap": update_sitemap(now=event_now)}
        report["validation"] = validate_event_detail_lifecycle(now=event_now)
        print("Event detail pages built:", json.dumps(report, ensure_ascii=False)); return 0
    if args.validate_only:
        validate_features(archive); validate_event_detail_lifecycle(); print("Audience/SEO feature validation PASSED"); return 0
    build(); return 0


if __name__ == "__main__":
    raise SystemExit(main())
