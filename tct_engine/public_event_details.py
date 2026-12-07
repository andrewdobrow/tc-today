"""Fail-closed reader-service check for single scheduled public-event articles.

A regional listing is not proof of the location of the event in the headline.
Check the event's own clause/paragraph, not the aggregate body or metadata.
This is intentionally scoped to announced public gatherings, not incident news,
post-event reports, cancellations, traffic advisories or manually authored copy.
"""
from __future__ import annotations

import html
import re

EVENT_DETAIL_RULE = (
    "For a scheduled public event, the lead or an immediately following "
    "event-specific paragraph must tell readers the actual venue or street address, "
    "date and start time (when applicable). Match these facts to the event named "
    "in the headline, not another entry in a regional roundup. If the source "
    "does not establish the venue, do not invent it or borrow another event's "
    "location: choose a fully supported angle or hold the story."
)

_EVENT = re.compile(
    r"\b(?:menorah lighting|tree lighting|parade|concert|festival|fair|"
    r"ceremony|public meeting|town hall|open house|fireworks|community celebration)\b",
    re.I,
)
_SCHEDULE = re.compile(
    r"\b(?:set for|scheduled|slated|planned|will (?:host|hold|take place|return|be held)|"
    r"to (?:host|hold|take place|return|be held)|returns?|this weekend|"
    r"today|tonight|tomorrow|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|"
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\.?\s+\d{1,2})\b",
    re.I,
)
_EXCLUDE = re.compile(
    r"\b(?:cancell?ed|cancels?|cancellation|postponed|postpones?|road closures?|"
    r"traffic advisory|arrested|injured|recap|photos|draws|drew|attended|"
    r"after the (?:parade|concert|festival|fair|ceremony)|"
    r"roundup|round-up|top \d+|events (?:across|around))\b",
    re.I,
)
_CITIES = re.compile(
    r"\b(?:Port St\.? Lucie|Fort Pierce|Vero Beach|Jensen Beach|Hobe Sound|"
    r"Palm City|Indiantown|Stuart|Sebastian|Fellsmere|Tradition|"
    r"Lakewood Park|White City|Fort Lauderdale|Jupiter|Boca Raton|"
    r"Wellington|Juno Beach|Palm Beach Gardens|West Palm Beach)\b",
    re.I,
)
_DATE = re.compile(
    r"\b(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|"
    r"today|tonight|tomorrow|"
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|"
    r"Nov(?:ember)?|Dec(?:ember)?)\.?\s+\d{1,2}|\d{1,2}/\d{1,2})\b",
    re.I,
)
_TIME = re.compile(
    r"\b(?:\d{1,2}(?::[0-5]\d)?\s*(?:a\.?\s*m\.?|p\.?\s*m\.?)|"
    r"noon|midnight|sundown|sunset)\b", re.I,
)
# A named facility, street or explicit address, not just "downtown Stuart".
_VENUE = re.compile(
    r"\b(?:at|in|inside|outside|near|on|from|beside)\s+(?:the\s+)?"
    r"(?P<name>(?:[A-Z][\w’'.-]*\s+){1,7}"
    r"(?:Stage|Square|Park|Center|Centre|Theatre|Theater|Amphitheater|"
    r"Amphitheatre|Auditorium|Hall|Stadium|Arena|Library|School|"
    r"Church|Synagogue|Temple|Museum|Pier|Pavilion|Plaza|Mall|"
    r"Fairgrounds|Field|Garden|Gardens|Beach|Street|Road|Avenue|Boulevard|"
    r"Drive|Lane|Way|Trail|Court|Circle|Marina|Campus|Club|Resort|Hotel))\b"
    r"|\b(?P<address>\d{1,6}\s+(?:[A-Za-z][\w’'.-]*\s+){1,6}"
    r"(?:St\.?|Street|Rd\.?|Road|Ave\.?|Avenue|Blvd\.?|Boulevard|"
    r"Dr\.?|Drive|Lane|Way|Trail|Court|Circle))\b"
)
# Split chronology/comparison clauses so the Tradition Square venue cannot
# satisfy a Stuart announcement merely by appearing in the same paragraph.
_BOUNDARY = re.compile(
    r"\n+|(?<=[.!?])\s+(?=[A-Z])|"
    r"[,;]?\s+\b(?:following|followed by|after|before|while|whereas|"
    r"separately|meanwhile)\b\s+", re.I,
)
_MULTI_DAY = re.compile(r"\b(?:festival|fair)\b", re.I)


def _plain(value):
    return html.unescape(re.sub(r"<[^>]+>", " ", str(value or ""))).strip()


def _norm(value):
    return " ".join(re.findall(r"[a-z0-9]+", _plain(value).casefold()))


def _cities(value):
    return {_norm(m.group()) for m in _CITIES.finditer(value)}


def _event_names(value):
    return {_norm(m.group()) for m in _EVENT.finditer(value)}


def _clauses(value):
    # Preserve paragraph boundaries, avoid splitting "p.m." into a sentence.
    text = _plain(value)
    text = re.sub(r"\b([ap])\.m\.", r"\1m", text, flags=re.I)
    return [part.strip() for part in _BOUNDARY.split(text) if part.strip()]


def _venues(value):
    return [m.group("name") or m.group("address") for m in _VENUE.finditer(value)]


def _focus_clauses(value, cities, events):
    for clause in _clauses(value):
        if cities and not cities.intersection(_cities(clause)):
            continue
        if events.intersection(_event_names(clause)):
            yield clause


def public_event_detail_errors(headline, body, *, source_text="", prior_text=""):
    """Return stable reason codes; only actual copy can satisfy the body check.

    If source evidence is supplied, the selected venue must also occur in the
    event-specific source/prior context. A missing detail is a hold, not license
    for a model to invent a venue or transfer it from a neighboring event.
    """
    headline = _plain(headline)
    if not (_EVENT.search(headline) and _SCHEDULE.search(headline)) or _EXCLUDE.search(headline):
        return []
    cities = _cities(headline)
    events = _event_names(headline)
    # Multiple named cities or event families are likely an explicit roundup.
    if len(cities) > 1 or len(events) > 1:
        return []
    # Only the lead and one immediately following paragraph can satisfy the
    # focal announcement. Repeated out-of-area listings later do not count.
    early = "\n\n".join(re.split(r"\n\s*\n+", _plain(body))[:2])
    focus = list(_focus_clauses(early, cities, events))
    if not focus:
        return ["public_event_headline_subject_missing_from_lead"]
    venues = [venue for clause in focus for venue in _venues(clause)]
    # A separate sentence may give the address, but only if it identifies
    # the same city and same event, not an unrelated entry in a roundup.
    errors = []
    if not venues:
        errors.append("public_event_venue_missing")
    if not any(_DATE.search(clause) for clause in focus):
        errors.append("public_event_date_missing")
    if not _MULTI_DAY.search(headline) and not any(_TIME.search(clause) for clause in focus):
        errors.append("public_event_start_time_missing")
    evidence = "\n\n".join(v for v in (str(source_text or "").strip(), str(prior_text or "").strip()) if v)
    if venues and evidence:
        grounded = list(_focus_clauses(evidence, cities, events))
        if not any(_norm(venue) in _norm(clause) for venue in venues for clause in grounded):
            errors.append("public_event_venue_not_supported_for_headline_event")
    return errors
