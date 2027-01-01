"""Presentation-only audience discovery helpers.

No archive writes, editorial date changes, LLM calls or external requests.
"""
from __future__ import annotations

import html
import json
import re
from collections import defaultdict
from functools import lru_cache
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit

TOPICS = {
    "buying-guides": ("Buying Guides", r"(?!)",
        "Explore Treasure Coast Today’s buying guides, from Florida backyard birdwatching and reading picks to hurricane preparedness and everyday essentials. We may earn a commission from qualifying purchases, at no additional cost to you."),
    "development": ("Treasure Coast Development News", r"\b(?:mixed.use|rezon(?:ing|ed)|site plan|development|developer|subdivision|land use|apartments?|townhouses?|industrial park|commerce center)\b",
        "Latest Treasure Coast development news: proposed and approved developments, rezonings, construction projects and land-use decisions in Martin, St. Lucie and Indian River counties. Reports distinguish proposals, approvals and construction progress."),
    "traffic": ("Treasure Coast Traffic News & Roadwork", r"\b(?:roadwork|road work|road widening|roadway|traffic report|lane closure|ramp closure|road closure|intersection|turnpike|i-95|bridge replacement|culvert|road repairs?)\b",
        "Latest Treasure Coast traffic news, road closures, roadwork, transportation projects and highway improvements. Check each report's date and any stated end date before relying on a closure notice."),
    "housing": ("Treasure Coast Housing News", r"\b(?:affordable housing|housing|apartments?|townhouses?|residential development|homeowners insurance|home prices|rental housing|subdivision)\b",
        "Latest Treasure Coast housing news on housing supply, affordability, residential development, homeowners insurance and policy decisions affecting local residents."),
    "property-taxes": ("Treasure Coast Property Tax News", r"\b(?:property tax(?:es)?|millage|homestead exemption|tax assessment|amendment 3|tax increment financing|fire protection assessment|ad valorem)\b",
        "Latest Treasure Coast property tax news on homestead exemptions, millage rates, assessments, tax policy and local budgets. Check each report for its jurisdiction, effective date and proposal status."),
    "hurricane-guide": ("Treasure Coast Hurricane News & Preparedness", r"\b(?:hurricane|tropical storm|storm surge|evacuation zone|hurricane preparedness)\b",
        "Latest Treasure Coast hurricane news, tropical-weather reporting, preparedness and recovery coverage. This is a reporting archive, not a live emergency warning; check official emergency management and National Hurricane Center alerts for current instructions."),
}
COUNTIES = {
    "martin": ("Martin County News", "martin", "Stuart, Jensen Beach, Palm City and Hobe Sound"),
    "st_lucie": ("St. Lucie County News", "st-lucie", "Port St. Lucie and Fort Pierce"),
    "indian_river": ("Indian River County News", "indian-river", "Vero Beach, Sebastian and Fellsmere"),
}
PATTERNS = {key: re.compile(value[1], re.I) for key, value in TOPICS.items()}
DIRECTORY_START = "<!-- TCT_DISCOVERY_DIRECTORY_START -->"
DIRECTORY_END = "<!-- TCT_DISCOVERY_DIRECTORY_END -->"
TOPIC_START = "<!-- TCT_ARTICLE_TOPIC_LINKS_START -->"
TOPIC_END = "<!-- TCT_ARTICLE_TOPIC_LINKS_END -->"
BODY = re.compile(r'(<div\b(?=[^>]*class=["\']article-body["\'])[^>]*>)(.*?)(</div>)', re.I | re.S)
OWN_LINK = re.compile(r'<a\b(?=[^>]*data-tct-recirculation-link="contextual")[^>]*>(.*?)</a>', re.I | re.S)
# Only named infrastructure/development/institution phrases, never a generic
# person's name, a city by itself, or an ambiguous one-word subject.
ENTITY = re.compile(r"\b(?:[A-Z][a-zA-Z0-9’'-]+(?:\s+|(?=-))){1,5}(?:Village|Regional Park|Park|Road|Boulevard|Avenue|Drive|Bridge|Center|Centre|School|Marina|Airport|District|Mine|Grove|Groves|Station|Canal|Project)\b")
ENTITY_NOISE = {"the", "new", "county", "city", "local", "florida", "treasure", "coast", "martin", "port", "lucie", "indian", "river", "fort", "pierce", "vero", "beach", "jensen", "stuart", "palm", "sound", "hobe", "high", "middle", "elementary", "regional"}
SLUG = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]*\Z")


@lru_cache(maxsize=8192)
def _topics_for_title(title):
    return frozenset(k for k, pattern in PATTERNS.items() if pattern.search(title))


def topic_keys(entry):
    return _topics_for_title(html.unescape(str(entry.get("headline") or "")))


# Hub membership is intentionally broader than the headline-only relationship
# signals used by article recommendations. Keep those ranking signals unchanged.
# A county-category article can belong to a topic without being reclassified.
_DEVELOPMENT_PLANNING = re.compile(
    r"\b(?:mixed[- ]use|rezon(?:e[ds]?|ing)|site plans?|"
    r"(?:re)?developments?|developers?|subdivisions?|land[- ]use|"
    r"annex(?:ation[s]?|ed|ing)|agricultural enclaves?|"
    r"impact[- ]fees?|zoning|development agreements?|"
    r"building permits?|data cent(?:er|re)s?)\b", re.I)
_DEVELOPMENT_PROJECT = re.compile(
    r"\b(?:town(?:houses?|homes?)|condos?|condominiums?|apartments?|"
    r"dwelling units?|housing (?:development|supply|construction)|"
    r"\d[\d,]*[- ](?:unit|home|acre)s?\b|"
    r"industrial parks?|commerce centers?|warehouses?|shopping centers?|"
    r"rv parks?|(?:regional|neighborhood|surf) parks?|"
    r"(?:water|wastewater) treatment plants?|"
    r"septic[- ]to[- ]sewer|drainage projects?|flood mitigation|"
    r"road restoration|fairgrounds|marinas?|stadiums?|"
    r"(?:hotel|resort|industrial|commercial|residential) (?:projects?|facilit(?:y|ies)|community|space)|"
    r"(?:construction|rebuild|redevelopment) (?:deadline|plans?|projects?|contracts?|schedules?))\b", re.I)
_DEVELOPMENT_ACTION = re.compile(
    r"\b(?:propos\w*|approv\w*|consider\w*|reject\w*|deni\w*|"
    r"plans?|planned|planning|commissioners?|council|hearing|"
    r"construction|construct\w*|groundbreaking|breaks? ground|broke ground|"
    r"build(?:ing|s)?|rebuild\w*|renovat\w*|expan[ds]\w*|"
    r"open(?:s|ed|ing)|new|deadline|extension|financ\w*|"
    r"agreement|moratorium|invest\w*|permitt\w*|permits?|"
    r"funding|design\w*|restor\w*|project|negotiat\w*|"
    r"waiv\w*|growth|development)\b", re.I)
_DEVELOPMENT_INCIDENT = re.compile(
    r"\b(?:arrest(?:s|ed)?|shoot(?:ing|ings|s)?|shot|burgl\w*|"
    r"theft|stolen|robber\w*|homicide|murder|fatal|crash(?:es|ed)?|"
    r"house fire|apartment fire|structure fire|rabies|missing (?:child|girl|boy|person)|"
    r"pleads? guilty|sentenced|scam(?:s)?|fake (?:invoices|emails)|"
    r"internship|terrorist ties)\b", re.I)
_LOCAL_DEVELOPMENT_PLACE = re.compile(
    r"\b(?:treasure coast|martin county|st\.? lucie county|indian river county|"
    r"port st\.? lucie|fort pierce|vero beach|sebastian|fellsmere|"
    r"stuart|indiantown|palm city|hobe sound|jensen beach|port salerno|"
    r"hutchinson island|tradition)\b", re.I)


def development_coverage(entry):
    """Discover local physical development and land-use coverage from archive copy.

    Use the published headline and teaser, not a stale permalink or just its
    county/business label. Require substantive project/planning evidence rather
    than matching an apartment, construction truck or hotel as an incident venue.
    """
    title = html.unescape(str(entry.get("headline") or ""))
    teaser = html.unescape(str(entry.get("teaser") or ""))
    combined = title + " " + teaser
    local_keys = {str(entry.get("category_key") or "")}
    for field in ("county_keys", "category_keys"):
        value = entry.get(field)
        if isinstance(value, (list, tuple, set)):
            local_keys.update(str(key) for key in value)
        elif isinstance(value, str):
            local_keys.update(re.split(r"[\s,]+", value))
    if not local_keys.intersection(COUNTIES) and not _LOCAL_DEVELOPMENT_PLACE.search(combined):
        return False
    if _DEVELOPMENT_INCIDENT.search(title):
        return False
    # Economic-development organizations and developmental disabilities are not
    # land-use evidence by themselves. The remaining text can still qualify.
    clean = re.sub(r"\beconomic development (?:council|organization|agency|program)\b", "", combined, flags=re.I)
    if _DEVELOPMENT_PLANNING.search(title) and _DEVELOPMENT_PLANNING.search(clean):
        return True
    if _DEVELOPMENT_PROJECT.search(clean) and _DEVELOPMENT_ACTION.search(title):
        return True
    # Some county headlines describe a decision without naming the land-use
    # mechanism; the teaser supplies that detail (e.g., Costco or fairgrounds).
    if _DEVELOPMENT_PLANNING.search(clean) and _DEVELOPMENT_ACTION.search(title):
        return True
    return False



# Housing is about housing itself: supply, affordability, tenure, conditions,
# ownership costs, assistance or policy. A residence as an incident venue is
# not housing reporting. Preserve genuinely statewide policies affecting local
# residents, but not unrelated real estate projects in other Florida counties.
_HOUSING_INCIDENT = re.compile("\\b(?:arrest\\w*|shoot\\w*|shot|burgl\\w*|break-in|theft|stolen|robber\\w*|homicide|murder|fatal|crash\\w*|fire|rabies|missing|pleads? guilty|sentenced|scam\\w*|fraud\\w*|killed|dies|dead|assault\\w*|search[- ]warrant|voter turnout|gubernatorial|governor's race|candidates?|election campaign)\\b", re.I)
_HOUSING_CORE = re.compile("\\b(?:housing (?:supply|affordability|assistance|aid|market|costs?|crisis|programs?|trust|recommendations?|development|policy|opportunities|shortage|units?)|(?:affordable|attainable|workforce|temporary|rental|family|public|disaster|emergency) (?:rv )?housing|home(?:ownership|owner(?:s|'s|s')?) (?:costs?|insurance|rates?)|home insurance|property insurance (?:rates?|premiums?|market|coverage|policyholders)|(?:home|house|condo|single-family home) (?:sales?|prices?|values?)|housing market|real estate markets?|rental market|renter(?:s|'s|s')? (?:costs?|face high costs|assistance)|rent(?:al)? (?:costs?|rates?|prices?|increases?|assistance|relief)|mortgage (?:rates?|costs?|payments?)|landlord[- ]tenant|tenant protections?|eviction (?:rates?|policy|protections?|moratorium)|live local act|backyard (?:homes|dwellings)|accessory dwelling units?|residential development|residential zoning|residential construction|residential (?:community|subdivision|units?)|homebuild(?:er|ers|ing)|residential home)\\b", re.I)
_HOUSING_PROJECT = re.compile("\\b(?:townhomes?|townhouses?|apartments?|condominiums?|condos?|dwelling units?|subdivisions?|duplex(?:es)?|mobile home parks?|manufactured homes?|residential home|residential communit(?:y|ies)|(?:new|proposed|planned|affordable|attainable|single-family) homes|[0-9][\\d,]*[- ](?:homes?|residential units?|dwelling units?|apartments?|townhomes?|townhouses?|condos?|condominiums?))\\b", re.I)
_HOUSING_ACTION = re.compile("\\b(?:propos\\w*|approv\\w*|consider\\w*|reject\\w*|deni\\w*|plans?|planned|planning|commissioners?|council|hearing|construction|construct\\w*|groundbreaking|breaks? ground|broke ground|build\\w*|renovat\\w*|expan\\w*|open\\w*|new|rezon\\w*|development|developer|land[- ]use|zoning|permitt\\w*|permits?|conver\\w*|allow\\w*|financ\\w*|waiv\\w*|funding)\\b", re.I)
_HOUSING_CONDITIONS = re.compile("\\b(?:apartment|rental|mobile home|manufactured home|condo(?:minium)?|tenant|renter)s?\\b.*\\b(?:maintenance|mold|habitability|evict\\w*|rent(?:al)? (?:increas\\w*|fees?)|housing conditions|displac\\w*|fees)\\b|\\b(?:maintenance|mold|habitability|evict\\w*|displac\\w*|rent(?:al)? (?:increas\\w*|fees?))\\b.*\\b(?:apartment|tenant|renter|condo(?:minium)?|rental)s?\\b", re.I)
_HOUSING_STATE = re.compile("\\b(?:florida(?:'s|’s)?|statewide)\\b", re.I)
_HOUSING_SCOPE = re.compile("\\b(?:statewide|across (?:the state|florida)|throughout florida|florida(?:'s|’s)? (?:housing|home|homeownership|homeowners?|property insurance|renter|renters|insurance|insurers|legislature|law|live local act)|florida (?:policyholders|homeowners|renters)|live local act)\\b", re.I)
_HOUSING_EXCLUDE = re.compile("\\b(?:listed (?:on|for)|for sale|single property listing|real estate (?:brand|brokerage|agent) expands|economic development council|homeschool|golf course|public building impact fees)\\b", re.I)
_HOUSING_ASSISTANCE = re.compile("\\b(?:housing|rent|rental|home repair|rebuilding)\\b.*\\b(?:assistance|aid|funding|relief|grants?|displac\\w*|survivors?)\\b|\\b(?:assistance|aid|funding|relief|grants?|displac\\w*)\\b.*\\b(?:housing|rent|rental|home repair)\\b", re.I)
_HOUSING_INSURANCE = re.compile("\\b(?:homeowners?|homeownership|home insurance|roof inspection|roof age|property insurance)\\b", re.I)
_HOUSING_INSURANCE_DETAIL = re.compile("\\b(?:insurance|insurer[s]?|premiums?|coverage|deductibles?)\\b", re.I)


def housing_coverage(entry):
    title = html.unescape(str(entry.get("headline") or ""))
    teaser = html.unescape(str(entry.get("teaser") or ""))
    combined = " ".join((title + " " + teaser).split())
    if _HOUSING_INCIDENT.search(title) or _HOUSING_EXCLUDE.search(title):
        return False
    # A conservation designation or isolated storm-damage report is not a
    # housing story solely because residential zoning or insurance is mentioned.
    if re.search(r"\b(?:conservation designation|protect\b.*\bfrom development|homeowner faces repairs after)\b", title, re.I):
        return False
    local_keys = {str(entry.get("category_key") or "")}
    for field in ("county_keys", "category_keys"):
        value = entry.get(field)
        if isinstance(value, (list, tuple, set)):
            local_keys.update(str(key) for key in value)
        elif isinstance(value, str):
            local_keys.update(re.split(r"[\s,]+", value))
    local = bool(local_keys.intersection(COUNTIES) or _LOCAL_DEVELOPMENT_PLACE.search(combined))
    core = bool(_HOUSING_CORE.search(title))
    insurance = bool(_HOUSING_INSURANCE.search(title) and _HOUSING_INSURANCE_DETAIL.search(combined))
    assistance = bool(_HOUSING_ASSISTANCE.search(title))
    statewide = bool(entry.get("category_key") == "florida" and _HOUSING_STATE.search(title)
                     and _HOUSING_SCOPE.search(combined) and (core or insurance or assistance))
    if not (local or statewide):
        return False
    if core or insurance or assistance:
        return True
    if _HOUSING_PROJECT.search(title) and _HOUSING_CONDITIONS.search(combined):
        return True
    if _HOUSING_ACTION.search(title) and _HOUSING_PROJECT.search(combined):
        return True
    # Teasers may identify the residential component of a named development.
    if _HOUSING_ACTION.search(title) and _HOUSING_CORE.search(teaser) and _DEVELOPMENT_PLANNING.search(title):
        return True
    return False


def is_buying_guide(entry):
    """Use the publisher-declared product guide type, not headline keywords."""
    return str(entry.get("article_type") or "").strip() == "product_guide"


def hub_topic_keys(entry):
    """Topic directory membership; do not change recommendation ranking."""
    keys = set(topic_keys(entry))
    if is_buying_guide(entry):
        keys.add("buying-guides")
    keys.difference_update(("development", "housing"))
    if development_coverage(entry):
        keys.add("development")
    if housing_coverage(entry):
        keys.add("housing")
    return frozenset(keys)


def slug_for(entry):
    slug = str(entry.get("canonical_slug") or entry.get("slug") or "")
    return slug if SLUG.fullmatch(slug) else ""


@lru_cache(maxsize=8192)
def _names_for_title(title):
    result = set()
    for match in ENTITY.finditer(title):
        phrase = match.group(0)
        words = phrase.lower().split()
        while words and words[0] in {"the", "new"}:
            phrase = phrase.split(" ", 1)[1]
            words = phrase.lower().split()
        if len(words) >= 2 and any(w not in ENTITY_NOISE for w in words[:-1]):
            result.add(phrase)
    return frozenset(result)


def named_subjects(entry):
    return _names_for_title(html.unescape(str(entry.get("headline") or "")))


def editorial(entry):
    return bool(slug_for(entry) and entry.get("headline") and not (entry.get("sponsored") or entry.get("is_sponsored")))


def public_targets(root, archive):
    """Read canonical, public article files once; reject aliases and redirects."""
    targets = {}
    for entry in archive:
        if not editorial(entry):
            continue
        slug = slug_for(entry)
        if slug in targets:
            continue
        path = root / "articles" / (slug + ".html")
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        head = text.split("</head>", 1)[0]
        if "article-headline" not in text or re.search(r'http-equiv=["\']refresh|name=["\']robots["\'][^>]*noindex', head, re.I):
            continue
        canonical = re.search(r'<link\b(?=[^>]*rel=["\']canonical["\'])[^>]*href=["\']([^"\']+)', head, re.I)
        if canonical and urlsplit(canonical.group(1)).path != "/articles/" + slug + ".html":
            continue
        # Missing canonical is not sufficient authority to link a retained page.
        if not canonical or urlsplit(canonical.group(1)).netloc != "treasurecoast.today":
            continue
        targets[slug] = entry
    return targets



# Reader value is measured at the recommendation refresh, not at the date of
# the article being read. Never reset a traffic alert's lifetime on a copy edit.
_EASTERN = ZoneInfo("America/New_York")
_CRASH = re.compile(r"\b(?:crash(?:es|ed)?|wreck(?:s|ed)?|collision[s]?|collid(?:es|ed|ing)|rollover[s]?|jackknife[sd]?)\b", re.I)
_NON_ROAD_CRASH = re.compile(r"\b(?:aircraft|helicopter|plane|gyrocopter|stock market|crypto|boat|train|computer)\b", re.I)
_VEHICLE_FIRE = re.compile(r"\b(?:vehicle|car|truck|bus|tractor[- ]trailer|semi[- ]truck|pickup|semi)\b.{0,35}\b(?:fire|flames|caught fire)\b|\b(?:fire|flames)\b.{0,35}\b(?:vehicle|truck|bus|tractor[- ]trailer)\b", re.I)
_ROAD = re.compile(r"\b(?:lanes?|ramps?|roads?|highways?|interstate|i[- ]?95|turnpike|traffic|detours?|bridges?|roadway)\b", re.I)
_DISRUPTION = re.compile(r"\b(?:clos(?:e[sd]?|ure[s]?|ing)|block(?:s|ed|ing|age)?|shut(?:s|ting)? down|reopen(?:s|ed|ing)?|snarl(?:s|ed)?|backup[s]?|backs? up|delays?|restrictions?|divert(?:s|ed|ing)?|detours?)\b", re.I)
_RESOLVED = re.compile(r"\b(?:reopen(?:s|ed)?|(?:lanes?|roads?|ramps?|traffic|scene|backup|closure|warning|watch|alert|advisory)\s+(?:(?:has|have|had|is|are|was|were|now|been)\s+)*(?:clear(?:s|ed)?|reopened|lifted|canceled|cancelled|expired|ended)|traffic (?:resumes|returns to normal)|all clear)\b", re.I)
_FOLLOWUP = re.compile(r"\b(?:lawsuit|wrongful death|civil suit|pleads? guilty|sentenc(?:ed|ing)|convict(?:ed|ion)|trial|indict(?:ed|ment)|charg(?:ed|es)|arrest report|criminal investigation|safety (?:study|audit|review|recommendations?)|crash data|crash trends|dangerous intersection|safety improvements?|(?:road|traffic|pedestrian|walking|crosswalk|cycling|bicycle) safety (?:improves?|improved|improvements?|measures?|concerns?|plans?|changes?)|calls? for|press(?:es)? (?:fdot|officials|county)|(?:lighting|crosswalk|speed limits?)\b.{0,35}\b(?:proposal|plan|improvement|funding))\b", re.I)
_WEATHER = re.compile(r"\b(?:flood|tornado|hurricane|tropical storm|severe thunderstorm|heat|wind|coastal flood|rip current|surf|freeze|frost|weather|storm surge|red flag)\b.{0,45}\b(?:watch|warning|advisory|alert)\b|\b(?:watch|warning|advisory|alert)\b.{0,45}\b(?:flood|tornado|hurricane|tropical storm|severe thunderstorm|heat|wind|rip current|surf|freeze|weather)\b", re.I)
_LONG_TRANSPORT = re.compile(r"\b(?:transportation (?:funding|proposal|plan|program|budget|project|infrastructure|study|needs|committee|advisory)|metropolitan planning organization|(?:road|highway|turnpike|interstate|bridge|corridor|intersection) (?:widening|expansion|extension|replacement|improvements?|restoration|construction project|safety improvements?|design|funding)|interchanges?|(?:road|traffic|pedestrian|walking|crosswalk|cycling|bicycle) safety|congestion (?:study|relief|plan)|(?:commute|commuters|rush.hour).{0,55}\b(?:daily|each day|every day|intersection)|(?:proposed|planned|direct)\b.{0,75}\b(?:turnpike|i[- ]?95|interstate|highway)\b.{0,30}\b(?:link|connection|connector)|(?:turnpike|i[- ]?95|interstate|highway)\b.{0,45}\b(?:link|connection|connector|widening|expansion))\b", re.I)
_WEEKLY = re.compile(r"\b(?:weekly traffic report|traffic report)\b", re.I)
_MONTH = r"Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?"
_MONTHS = {s: i for i, s in enumerate(("jan","feb","mar","apr","may","jun","jul","aug","sep","oct","nov","dec"), 1)}
_DATE_RANGE = re.compile(r"\b(" + _MONTH + r")\.?\s+(\d{1,2})\s*(?:[-–—]|to|through)\s*(?:(" + _MONTH + r")\.?\s+)?(\d{1,2})(?:,?\s+(20\d{2}))?\b", re.I)
_END_DATE = re.compile(r"\b(?:until|through|ends?|ending|expires?|expiring)\s+(?:(?:on|midnight on)\s+)?(" + _MONTH + r")\.?\s+(\d{1,2})(?:,?\s+(20\d{2}))?\b", re.I)
_WEEKDAY = re.compile(r"\b(?:until|through|expires?|ending)\s+(?:(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)\s+)?(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|today|tonight|tomorrow)\b", re.I)
_CLOCK = re.compile(r"\b(?:until|through|expires?)\s+(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)", re.I)


def _instant(value):
    value = str(value or "").strip()
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            dt = parsedate_to_datetime(value)
        except (TypeError, ValueError, OverflowError):
            return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=_EASTERN)).astimezone(_EASTERN)


def _publication_time(entry):
    for field in ("canonical_first_published_at", "first_published", "date"):
        if dt := _instant(entry.get(field)):
            return dt
    return None


def same_incident(entry, candidate):
    # Do not use a shared recurring series, location or topic as an expiry
    # exception. Only an explicit event/incident identity or direct parent link.
    for key in ("editorial_event_key", "incident_anchor_key", "editorial_story_id"):
        val = str(entry.get(key) or "").strip()
        if val and val == str(candidate.get(key) or "").strip():
            return True
    return bool(slug_for(entry) and slug_for(candidate) and (
        entry.get("related_parent_slug") == slug_for(candidate)
        or candidate.get("related_parent_slug") == slug_for(entry)
    ))



# Election-night scores have a short discovery lifespan, unlike coverage of
# what elected officials subsequently do. Require electoral evidence rather
# than treating every "wins", "votes", "district" or "primary" as an election.
_ELECTION_RESULT = re.compile(
    r"\b(?:election results?|election night|wins? (?:re[- ]?election|(?:the )?(?:democratic|republican) (?:primary|nomination)|(?:a |the )?(?:\w+ )?term)|"
    r"won (?:re[- ]?election|(?:the )?(?:democratic|republican) nomination)|"
    r"(?:unseats?|defeats?|wins?|won|elected|concedes?|projected to win)\b.{0,85}\b(?:election|runoff|primary|nomination|(?:council|commission|school board|senate|congressional|mayoral|mayor|governor)\b.{0,35}\b(?:seat|race|district|term)|mayor|governor)|"
    r"(?:voter |election )turnout\b.{0,60}\b(?:rises?|falls?|results?|percent|%)|"
    r"(?:election|runoff|primary)\b.{0,55}\b(?:results?|winner|won|wins?|turnout))\b", re.I)
_ELECTORAL_CONTEXT = re.compile(r"\b(?:election|re[- ]?election|runoff|ballots?|voter turnout|(?:votes?|vote share) for (?:governor|mayor|(?:the )?senate)|congressional district|mayoral race|governor's race|senate race|democratic nomination|republican nomination|school board|city council|county commission)\b", re.I)
_RESULT_ACTION = re.compile(r"\b(?:wins?|won|defeats?|unseats?|elected|concedes?|projected to win|heads? to (?:a |the |november )?runoff)\b", re.I)
_POLICY_ACTION = re.compile(r"\b(?:approv(?:es|ed)|adopts?|enacts?|implements?|funds?|takes office|sworn in|appoints?|budget|ordinance|legislation|lawsuit|court ruling|certification challenge|recount|investigation)\b", re.I)
_ELECTION_LOGISTICS = re.compile(r"\b(?:early voting (?:begins|starts|ends|opens|closes)|polling (?:place|location)s?|voting location|voters? head to (?:the )?polls|election day (?:guide|hours|locations)|sample ballots?|voter registration deadline)\b", re.I)
_ELECTION_CAMPAIGN = re.compile(r"\b(?:candidates? (?:seek election|vie for|outline priorities|debate)|(?:gubernatorial|mayoral|congressional|senate) (?:primary )?polling|primary polling|campaign poll|(?:primary|election) (?:poll|polling)|(?:holds?|builds?)\b.{0,45}\b(?:lead|advantage)\b.{0,70}\b(?:primary|election)|(?:primary|election)\b.{0,60}\b(?:polling|poll shows))\b", re.I)
_EDUCATION_OUTCOME = re.compile(r"\b(?:graduation rates?|reading proficiency|math proficiency|academic (?:achievement|performance|results|progress)|student (?:achievement|performance|outcomes|proficiency)|school (?:grades?|ratings?)|school district\b.{0,45}\b(?:earns?|receives?|maintains?)\b.{0,20}\b(?:rating|grade)|school ratings|(?:test|assessment) scores|school enrollment)\b", re.I)
_EDUCATION_POLICY = re.compile(r"\b(?:school district|school board|school superintendent|schools?|education)\b.{0,75}\b(?:superintendent|enrollment|academic|proficiency|curriculum|budget|funding|raises|layoffs|school choice|strategy|programs?|rating|grades?)\b|\bsuperintendent\b.{0,60}\b(?:candidate|search|appointed|selection|step down|final year)\b", re.I)
_EDUCATION_INCIDENT = re.compile(r"\b(?:arrest\w*|shoot\w*|bomb threat|lockdown|trespass\w*|abuse|killed|death|crash|sentenc\w*|football|basketball|hazing|weapon|rumor)\b", re.I)


def election_news_kind(title, teaser):
    if _ELECTION_RESULT.search(title):
        return "election-result"
    if _RESULT_ACTION.search(title) and _ELECTORAL_CONTEXT.search(title + " " + teaser) and not _POLICY_ACTION.search(title):
        # The teaser disambiguates a bare candidate win from a sports/lottery win.
        if re.search(r"\b(?:election|re[- ]?election|runoff|nomination|(?:seat|race|district|term)\b.{0,55}\b(?:votes?|defeating|ballot)|(?:votes?|vote share) for (?:governor|mayor|(?:the )?senate))\b", title + " " + teaser, re.I):
            return "election-result"
    if _ELECTION_LOGISTICS.search(title):
        return "election-logistics"
    if _ELECTION_CAMPAIGN.search(title) and not _POLICY_ACTION.search(title):
        return "election-campaign"
    return ""


def education_outcomes(entry):
    title = html.unescape(str(entry.get("headline") or ""))
    return recommendation_kind(entry) == "durable" and not _EDUCATION_INCIDENT.search(title) and bool(_EDUCATION_OUTCOME.search(title))


def education_background(entry):
    title = html.unescape(str(entry.get("headline") or ""))
    return recommendation_kind(entry) == "durable" and not _EDUCATION_INCIDENT.search(title) and bool(_EDUCATION_OUTCOME.search(title) or _EDUCATION_POLICY.search(title))


@lru_cache(maxsize=8192)
def _recommendation_kind(title, teaser, weather_flag):
    # Legal developments, safety policy and enduring congestion are distinct
    # news subjects, even if a crash is part of their background.
    text = title + " " + teaser
    if kind := election_news_kind(title, teaser):
        return kind
    if _FOLLOWUP.search(title):
        return "durable"
    if weather_flag or _WEATHER.search(title):
        return "weather"
    if (_CRASH.search(title) and not _NON_ROAD_CRASH.search(title)) or _VEHICLE_FIRE.search(title):
        return "incident"
    if _WEEKLY.search(title):
        return "weekly"
    if _ROAD.search(title) and _DISRUPTION.search(title):
        if re.search(r"\b(?:commuters|commute hours|daily congestion|recurring congestion)\b", text, re.I) and not re.search(r"\b(?:crash|wreck|collision|debris|vehicle fire)\b", text, re.I):
            return "durable"
        if re.search(r"\b(?:planned|scheduled|overnight|construction|roadwork|road work|resurfacing|repairs?|until|through)\b", text, re.I):
            return "scheduled"
        return "disruption"
    return "durable"


def recommendation_kind(entry):
    return _recommendation_kind(html.unescape(str(entry.get("headline") or "")),
                                html.unescape(str(entry.get("teaser") or "")),
                                entry.get("is_weather_alert") is True)


def transport_background(entry):
    title = html.unescape(str(entry.get("headline") or ""))
    teaser = html.unescape(str(entry.get("teaser") or ""))
    return recommendation_kind(entry) == "durable" and bool(
        _LONG_TRANSPORT.search(title)
        or (re.search(r"\b(?:intersection|road|highway|turnpike|i[- ]?95|bridge)\b", title, re.I)
            and re.search(r"\b(?:commuters|commute hours|daily congestion|recurring congestion)\b", title + " " + teaser, re.I))
        or (_CRASH.search(title) and _FOLLOWUP.search(title) and re.search(r"\b(?:lighting|crosswalk|speed limit|safety)\b", title, re.I))
    )


def recommendation_topics(entry):
    keys = set(topic_keys(entry))
    if transport_background(entry):
        keys.add("transportation-background")
    if education_background(entry):
        keys.add("education-background")
    return frozenset(keys)


def _end_of_day(dt):
    return dt.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)


def _explicit_deadline(text, published):
    # The headline/teaser may contain an inclusive calendar range, a specific
    # end date, or an alert ending at a named weekday/time. Interpret ET.
    def date_end(month, day, year):
        month = _MONTHS[month[:3].lower()]
        year = int(year) if year else published.year + int(published.month == 12 and month == 1)
        try:
            return _end_of_day(published.replace(year=year, month=month, day=int(day)))
        except ValueError:
            return None
    if m := _DATE_RANGE.search(text):
        return date_end(m[3] or m[1], m[4], m[5])
    if m := _END_DATE.search(text):
        return date_end(m[1], m[2], m[3])
    if m := _WEEKDAY.search(text):
        day = m[4].lower()
        if day in ("today", "tonight"):
            delta = 0
        elif day == "tomorrow":
            delta = 1
        else:
            delta = (("monday","tuesday","wednesday","thursday","friday","saturday","sunday").index(day) - published.weekday()) % 7
        target = published + timedelta(days=delta)
        if not m[1]:
            return _end_of_day(target)
        hour = int(m[1]) % 12 + (12 if m[3].lower().startswith("p") else 0)
        return target.replace(hour=hour, minute=int(m[2] or 0), second=0, microsecond=0)
    if m := _CLOCK.search(text):
        hour = int(m[1]) % 12 + (12 if m[3].lower().startswith("p") else 0)
        target = published.replace(hour=hour, minute=int(m[2] or 0), second=0, microsecond=0)
        return target if target >= published else None
    return None


def recommendation_expiry(entry):
    """Return the actual display deadline or None for durable reporting."""
    kind = recommendation_kind(entry)
    if kind == "durable":
        return None
    title = html.unescape(str(entry.get("headline") or ""))
    teaser = html.unescape(str(entry.get("teaser") or ""))
    text = title + " " + teaser
    published = _publication_time(entry)
    # Election results and campaign snapshots remain historical records, not
    # evergreen recommendations. Use the original publication time, never a
    # cosmetic edit. Logistics use a shorter fallback if the date is unknown.
    if kind in ("election-result", "election-campaign", "election-logistics"):
        if not published:
            return datetime.min.replace(tzinfo=timezone.utc)
        if kind == "election-logistics":
            return _explicit_deadline(title, published) or _explicit_deadline(teaser, published) or published + timedelta(days=3)
        return published + timedelta(days=7)
    # Resolved incidents are not useful recommendations even on the same day.
    def confirmed_resolution(value):
        # A notice that lanes WILL reopen is not a confirmed reopening.
        return bool(_RESOLVED.search(value) and not re.search(
            r"\b(?:expected|scheduled|planned|set|will|should|may|could)\s+(?:to\s+)?reopen\b"
            r"|\breopen(?:s|ing)?\s+(?:tomorrow|next|on\b|at\b)", value, re.I))
    if confirmed_resolution(title) or confirmed_resolution(teaser):
        return datetime.min.replace(tzinfo=timezone.utc)
    if not published:
        return datetime.min.replace(tzinfo=timezone.utc)
    if kind in ("weekly", "scheduled", "weather"):
        for field in ("alert_expires_at", "expires_at", "closure_end_at", "coverage_end_at"):
            if deadline := _instant(entry.get(field)):
                return deadline
        if deadline := _explicit_deadline(title, published) or _explicit_deadline(teaser, published):
            return deadline
    # Unspecified periods cannot be assumed to remain active. Weekly reports
    # have a bounded seven-day fallback; other transient items get 24 hours.
    return published + timedelta(days=7 if kind == "weekly" else 1)


def recommendation_eligible(entry, candidate, now=None, *, expiry=None):
    if same_incident(entry, candidate):
        return True
    if expiry is None:
        expiry = recommendation_expiry(candidate)
    return expiry is None or (now or datetime.now(timezone.utc)) < expiry



def historical_index(archive):
    by_subject = defaultdict(list)
    for entry in archive:
        if not editorial(entry):
            continue
        for key in recommendation_topics(entry):
            by_subject[("topic", key)].append(entry)
        for phrase in named_subjects(entry):
            by_subject[("name", phrase.casefold())].append(entry)
    return by_subject


def historical_candidates(entry, index):
    rows = []
    for key in sorted(recommendation_topics(entry)):
        rows.extend(index[("topic", key)])
    for phrase in sorted(named_subjects(entry)):
        rows.extend(index[("name", phrase.casefold())])
    return rows


def context_candidates(page, index):
    body = BODY.search(page)
    if not body:
        return []
    plain = html.unescape(re.sub(r"<[^>]*>", " ", body.group(2)))
    rows = []
    for phrase in _names_for_title.__wrapped__(plain):
        rows.extend(index[("name", phrase.casefold())])
    return rows


def context_links(page, entry, candidates, targets, max_links=3, *, now=None):
    """Wrap exact existing text; never add words, edit quoted copy or touch ads."""
    page = OWN_LINK.sub(lambda m: m.group(1), page)
    if not editorial(entry):
        return page
    body = BODY.search(page)
    if not body or re.search(r"<(?:div|table|script|iframe|ins|blockquote)\b", body.group(2), re.I):
        return page
    source = slug_for(entry)
    source_date = str(entry.get("date") or entry.get("first_published") or "")[:10]
    phrases = defaultdict(dict)
    for row in candidates:
        slug = slug_for(row)
        date = str(row.get("date") or row.get("first_published") or "")[:10]
        if slug == source or slug not in targets or not date or not source_date or date > source_date:
            continue
        if not recommendation_eligible(entry, row, now):
            continue
        if recommendation_kind(row) != 'durable' and not same_incident(entry, row):
            continue
        for phrase in named_subjects(row):
            phrases[phrase.casefold()][slug] = (phrase, date)
    # Prefer longer named phrases, then stable lexical order. When several prior
    # reports name the same project, select the latest one available at publication.
    choices = []
    for key, rows in phrases.items():
        # A shared street or school alone does not establish context between unrelated incidents.
        if re.search(r"\b(?:road|avenue|drive|boulevard|school|district|station|canal)\Z", key):
            rows = {slug: value for slug, value in rows.items()
                    if topic_keys(entry) & topic_keys(targets[slug])}
            if not rows:
                continue
        slug, (phrase, _) = max(rows.items(), key=lambda item: (item[1][1], item[0]))
        choices.append((phrase, slug))
    choices.sort(key=lambda item: (-len(item[0]), item[0].casefold(), item[1]))
    existing_prose = re.sub(r'<!-- TCT_ARTICLE_INLINE_RECOMMENDATION_START -->.*?<!-- TCT_ARTICLE_INLINE_RECOMMENDATION_END -->', "", body.group(2), flags=re.S)
    used = set()
    count = 0
    paragraph = 0

    def wrap(match):
        nonlocal paragraph, count
        paragraph += 1
        raw = match.group(1)
        # Keep the lead clean. Avoid inline markup, links, quotes and entities
        # whose raw representation would require rewriting article text.
        if paragraph == 1 or count >= max_links or re.search(r'<|&|["“”]', raw):
            return match.group(0)
        for phrase, slug in choices:
            if slug in used:
                continue
            needle = re.compile(r"(?<![\w-])" + re.escape(phrase) + r"(?![\w-])", re.I)
            found = needle.search(raw)
            if not found:
                continue
            href = "/articles/" + slug + ".html"
            if href in existing_prose:
                continue
            anchor = '<a href="' + href + '" data-tct-recirculation-link="contextual">' + found.group(0) + '</a>'
            changed = raw[:found.start()] + anchor + raw[found.end():]
            used.add(slug)
            count += 1
            return match.group(0).replace(raw, changed, 1)
        return match.group(0)

    changed = re.sub(r"<p>(.*?)</p>", wrap, body.group(2), flags=re.I | re.S)
    return page[:body.start(2)] + changed + page[body.end(2):]


def complete_description(page):
    """Use a factual opening sentence, not a character-truncated teaser."""
    body = BODY.search(page)
    if not body:
        return ""
    p = re.search(r"<p(?:\s[^>]*)?>(.*?)</p>", body.group(2), re.I | re.S)
    if not p:
        return ""
    text = " ".join(html.unescape(re.sub(r"<[^>]*>", "", p.group(1))).split())
    # Avoid splitting common local abbreviations such as St. and U.S.
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z])", text)
    joined = ""
    for sentence in sentences:
        joined = (joined + " " + sentence).strip()
        if re.search(r"\b(?:St|Mr|Mrs|Dr|U\.S|U\.K)\.$", joined):
            continue
        if 55 <= len(joined) <= 260 and joined.endswith((".", "!", "?")):
            return joined
        if len(joined) > 260:
            break
    # No safe complete sentence; retain existing metadata instead of inventing.
    return ""


def refresh_description(page):
    description = complete_description(page)
    if not description:
        return page
    escaped = html.escape(description, quote=True)
    for attr, name in (("name", "description"), ("property", "og:description"), ("name", "twitter:description")):
        pattern = re.compile(r'(<meta\b(?=[^>]*' + attr + r'=["\']' + re.escape(name) + r'["\'])[^>]*\bcontent=)(["\'])(.*?)\2', re.I)
        page = pattern.sub(lambda m: m.group(1) + '"' + escaped + '"', page, count=1)
    def schema(match):
        try:
            value = json.loads(match.group(2))
        except ValueError:
            return match.group(0)
        objects = value if isinstance(value, list) else [value]
        news = [obj for obj in objects if isinstance(obj, dict) and obj.get("@type") == "NewsArticle"]
        if not news:
            return match.group(0)
        for obj in news:
            obj["description"] = description
        return match.group(1) + json.dumps(value, ensure_ascii=False, separators=(",", ":")) + match.group(3)
    return re.sub(r'(<script\b[^>]*type=["\']application/ld\+json["\'][^>]*>)(.*?)(</script>)', schema, page, flags=re.I | re.S)


def county_path(root, key):
    spec = COUNTIES.get(key)
    if spec and (root / spec[1] / "index.html").is_file():
        return "/" + spec[1] + "/"
    return "/?cat=" + key


def hub_paths(root):
    paths = [v[1] for v in COUNTIES.values()] + list(TOPICS)
    return [slug for slug in paths if (root / slug / "index.html").is_file()]


def _link_list(items):
    return " · ".join('<a href="/' + html.escape(slug, quote=True) + '/">' + html.escape(label) + "</a>" for slug, label in items)


def directory(root, cities=()):
    counties = [(v[1], v[0]) for v in COUNTIES.values() if (root / v[1] / "index.html").exists()]
    topics = [(k, v[0]) for k, v in TOPICS.items() if (root / k / "index.html").exists()]
    city_links = [(c["slug"], c["name"]) for c in cities if (root / c["slug"] / "index.html").exists()]
    groups = [("County news", counties), ("Local communities", city_links), ("Explore our coverage", topics)]
    parts = ['<nav class="city-sibling-links tct-discovery-directory" aria-label="Explore local news"><h2>Explore Treasure Coast news</h2>']
    for label, links in groups:
        if links:
            parts.append("<p><strong>" + label + ":</strong> " + _link_list(links) + "</p>")
    return DIRECTORY_START + "".join(parts) + "</nav>" + DIRECTORY_END


def insert_directory(page, block):
    page = re.sub(re.escape(DIRECTORY_START) + r".*?" + re.escape(DIRECTORY_END), "", page, flags=re.S)
    match = re.search(r"</main\s*>", page, re.I)
    if not match:
        return page
    return page[:match.start()] + block + page[match.start():]


def render_hubs(root, archive, *, page_head, page_header, page_footer, story_card, county_keys, cities, entry_date, entry_cities, activity_sort_key=None, prioritize_editions=None):
    targets = public_targets(root, archive)
    # The production caller shares the archive's verified material-update chronology.
    # Retain the original-date callback for legacy standalone callers.
    sort_key = activity_sort_key or (lambda r: (entry_date(r), slug_for(r)))
    rows = sorted(targets.values(), key=sort_key, reverse=True)
    specs = []
    for key, (title, slug, places) in COUNTIES.items():
        desc = f"Independent local reporting for {places}. Follow local government, public safety, business, development and community news, with links to our original coverage."
        specs.append((slug, title, desc, [r for r in rows if key in county_keys(r)]))
    for slug, (title, _, description) in TOPICS.items():
        specs.append((slug, title, description, [r for r in rows if slug in hub_topic_keys(r)]))
    report = {}
    for slug, title, desc, matches in specs:
        if len(matches) < (1 if slug == "buying-guides" else 3):
            path = root / slug / "index.html"
            if path.is_file() and "<!-- TCT_DISCOVERY_HUB -->" in path.read_text(encoding="utf-8"):
                path.unlink()
            report[slug] = {"stories": len(matches), "rendered": False}
            continue
        url = "https://treasurecoast.today/" + slug + "/"
        if prioritize_editions is not None:
            matches = prioritize_editions(matches)
        # Development and Housing are cumulative reporting resources, not 40-story feeds.
        latest = matches if slug in {"development", "housing", "buying-guides"} else matches[:40]
        schema = {"@context": "https://schema.org", "@type": "CollectionPage", "name": title, "description": desc, "url": url,
                  "mainEntity": {"@type": "ItemList", "itemListElement": [
                      {"@type": "ListItem", "position": i, "url": "https://treasurecoast.today/articles/" + slug_for(r) + ".html", "name": r["headline"]}
                      for i, r in enumerate(latest, 1)]}}
        cards = "\n".join(story_card(r) for r in latest)
        listing_heading = "All buying guides" if slug == "buying-guides" else "Latest news"
        page = ('<!DOCTYPE html><!-- TCT_DISCOVERY_HUB --><html lang="en"><head>' + page_head(title + " | Treasure Coast Today", desc, "/" + slug + "/", structured_data=schema)
                + '</head><body>' + page_header(active="") + '<main class="city-page"><nav class="tct-breadcrumb" aria-label="Breadcrumb"><a href="/">Home</a><span aria-hidden="true">›</span><span aria-current="page">' + html.escape(title)
                + '</span></nav><header class="city-page-hero"><span class="city-page-eyebrow">Treasure Coast Today</span><h1>' + html.escape(title) + '</h1><p>' + html.escape(desc)
                + '</p></header><h2>' + listing_heading + '</h2><div class="city-page-grid">' + cards + '</div><p><a href="/archive.html">Explore the complete news archive</a></p></main>' + page_footer() + '</body></html>')
        path = root / slug / "index.html"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(page, encoding="utf-8")
        report[slug] = {"stories": len(matches), "displayed": len(latest), "rendered": True}
    block = directory(root, cities)
    # Crosslink existing town hubs and homepage to stable, crawlable resources.
    paths = [root / "index.html"] + [root / c["slug"] / "index.html" for c in cities] + [root / s / "index.html" for s in hub_paths(root)]
    for path in paths:
        if path.is_file():
            original = path.read_text(encoding="utf-8")
            city = next((c for c in cities if path == root / c["slug"] / "index.html"), None)
            city_block = block
            if city:
                local = [r for r in rows if city["slug"] in {c["slug"] for c in entry_cities(r)}]
                counts = {k: sum(k in hub_topic_keys(r) for r in local) for k in TOPICS}
                top = sorted((k for k in counts if counts[k] >= 3 and (root / k / "index.html").exists()), key=lambda k: (-counts[k], k))[:3]
                if top:
                    focus = "<p><strong>Coverage topics in " + html.escape(city["name"]) + ":</strong> " + _link_list([(k, TOPICS[k][0]) for k in top]) + "</p>"
                    city_block = block.replace("</nav>", focus + "</nav>", 1)
                county = county_path(root, city["county_key"])
                original_for_links = re.sub(r'(<nav class="tct-breadcrumb"[^>]*>.*?)href="/\?cat=' + re.escape(city["county_key"]) + r'"', lambda match: match.group(1) + 'href="' + county + '"', original, count=1, flags=re.S)
                original_for_links = original_for_links.replace('href="/?cat=' + city["county_key"] + '" class="city-county-more"', 'href="' + county + '" class="city-county-more"')
            else:
                original_for_links = original
            updated = insert_directory(original_for_links, city_block)
            if updated != original:
                path.write_text(updated, encoding="utf-8")
    return report


def article_topic_links(page, entry, root):
    page = re.sub(re.escape(TOPIC_START) + r".*?" + re.escape(TOPIC_END), "", page, flags=re.S)
    if not editorial(entry):
        return page
    items = [(k, TOPICS[k][0]) for k in sorted(hub_topic_keys(entry)) if (root / k / "index.html").exists()]
    if not items:
        return page
    anchor = page.find("<!-- TCT_ARTICLE_RECIRCULATION_END -->")
    if anchor < 0:
        return page
    anchor += len("<!-- TCT_ARTICLE_RECIRCULATION_END -->")
    block = TOPIC_START + '<p class="article-more">Explore: ' + _link_list(items) + "</p>" + TOPIC_END
    return page[:anchor] + block + page[anchor:]


def append_hub_sitemap(root):
    """Deploy-only mode: touch discovery hubs, not the event lifecycle."""
    path = root / "sitemap.xml"
    if not path.exists():
        return {"added": 0}
    ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
    ET.register_namespace("", ns[1:-1])
    tree = ET.parse(path)
    sitemap = tree.getroot()
    existing = {node.text for node in sitemap.findall(ns + "url/" + ns + "loc")}
    known = {v[1] for v in COUNTIES.values()} | set(TOPICS)
    live = set(hub_paths(root))
    removed = 0
    for node in list(sitemap.findall(ns + "url")):
        loc = node.find(ns + "loc")
        if loc is None or not loc.text:
            continue
        slug = urlsplit(loc.text).path.strip("/")
        if slug in known and slug not in live:
            sitemap.remove(node)
            removed += 1
    added = 0
    for slug in sorted(live):
        url = "https://treasurecoast.today/" + slug + "/"
        if url not in existing:
            node = ET.SubElement(sitemap, ns + "url")
            ET.SubElement(node, ns + "loc").text = url
            added += 1
    if added or removed:
        ET.indent(tree, space="  ")
        tree.write(path, encoding="utf-8", xml_declaration=True)
    return {"added": added, "removed": removed}


def discovery_audit(root, archive):
    """Local crawlability audit only; does not claim Google index status."""
    targets = public_targets(root, archive)
    incoming = defaultdict(int)
    contextual = 0
    long_headlines = []
    missing_description = []
    for slug, entry in targets.items():
        page = (root / "articles" / (slug + ".html")).read_text(encoding="utf-8", errors="ignore")
        links = re.findall(r'<a\b(?=[^>]*data-tct-recirculation-link=["\'](?:contextual|inline|sidebar|read_next)["\'])[^>]*href=["\']/articles/([^/"\']+)\.html["\']|<a\b(?=[^>]*href=["\']/articles/([^/"\']+)\.html["\'])[^>]*data-tct-recirculation-link=["\'](?:contextual|inline|sidebar|read_next)["\']', page, re.I)
        for linked in {a or b for a, b in links}:
            if linked in targets and linked != slug:
                incoming[linked] += 1
        contextual += page.count('data-tct-recirculation-link="contextual"')
        if len(str(entry.get("headline") or "")) > 115:
            long_headlines.append(slug)
        if not complete_description(page):
            missing_description.append(slug)
    sitemap = root / "sitemap.xml"
    sitemap_text = sitemap.read_text(encoding="utf-8") if sitemap.exists() else ""
    return {"eligible_canonical_articles": len(targets), "contextual_links": contextual,
            "no_incoming_article_recommendation": sorted(set(targets) - set(incoming)),
            "missing_from_sitemap": sorted(s for s in targets if "https://treasurecoast.today/articles/" + s + ".html</loc>" not in sitemap_text),
            "long_headline_review": sorted(long_headlines), "description_review": sorted(missing_description)}
