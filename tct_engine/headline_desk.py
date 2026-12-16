"""Shared newsroom headline judgment and conservative, lossless copy cleanup."""
from __future__ import annotations

import re

INVERTED_PYRAMID_STANDARD = """NEWSROOM STRUCTURE — mandatory inverted pyramid for hard news:
- Establish the complete scope of the verified event or reporting assignment before choosing a headline or writing. Rank distinct developments by consequence, urgency, public impact and relevance to the local reader, not source order or novelty alone.
- Begin with a self-contained lead communicating the central news and the major developments necessary to understand the whole story. For a multi-topic address, meeting, decision or briefing, lead with the most consequential announcement(s) in the context of the broader event; signal other major outcomes early. Do not reduce a broad event to one isolated announcement merely because it is the strongest headline angle. A single-event story can have a concise single-focus lead. Do not force all facts into one sentence or cram secondary details into the headline.
- Follow with the next most important facts, consequences and essential explanation; then supporting details, quotations and less important background. Group related facts and preserve intelligible chronology within each topic. A reader who stops after the first few paragraphs should understand the main news, its significance and the principal other developments. Preserve effective source organization when it already meets these requirements.
- The story scope determines relevance and the headline, never the reverse. Choose a headline that reflects the main news without misleadingly shrinking the scope; do not discard other material developments because they are not in the headline. For updates, reassess the hierarchy of the entire canonical article using prior and incoming evidence, preserve still-relevant facts, and integrate new developments proportionally. Newest is not automatically most important; do not bury or replace the underlying story with one new detail.
- Use inverted pyramid for hard news; genuine features, profiles and narrative formats may use a more appropriate structure by editorial judgment. No rigid paragraph count, artificial list of topics, padding, mechanical source reordering or unsupported facts.
"""

HEADLINE_EDITORIAL_STANDARD = INVERTED_PYRAMID_STANDARD + "\n\n" + """HEADLINE DESK — the headline is the reader's first encounter with the story:
- Write a compelling, clear, self-contained newspaper headline, not a source-summary label or a search-keyword string. Choose the most consequential verified development, not the first fact in the source, routine procedure, background, a quote, or the easiest detail to fit.
- Silently consider two or three genuinely different accurate angles, including the main outcome and the consequence for local readers when supported. Choose the strongest angle consistent with the whole verified story; a broad event may need a broader headline. Then read it aloud mentally: would a professional editor publish it on the front page as written? Prefer direct, idiomatic phrasing, concrete nouns and precise verbs over stiff, compressed or generic language.
- Name the relevant local place and the specific action, person, institution, result or consequence when it matters. Explain what an unfamiliar ordinance, proposal, acronym or dispute actually concerns; never make readers open the article to discover the basic news. Use a shorter headline when it is already complete; no minimum character target. Avoid cramming unrelated details together.
- Every word must earn its place. Do not append a generic clause such as "police investigate", "investigation ongoing", "officials respond", or "details emerge" after an otherwise complete news event. A semicolon or colon is acceptable when the second clause delivers a genuinely consequential, specific fact. If the investigation, appeal, search, denial, vote or other procedure IS the material news, retain and explain that action precisely.
- Prefer "Man struck and killed by Brightline train in Vero Beach" to "Man killed by Brightline train in Vero Beach; police investigate" when the strike is verified. Prefer "Port St. Lucie moves City Council meetings to evenings" to "City Council discusses meeting schedule" when the change is approved. Prefer a verified specific outcome or impact to "Officials discuss next steps". These are examples of editorial judgment, not templates or permission to invent details.
- Use sentence case and natural headline tense. Preserve meaningful geographic names, quantities, allegation status, uncertainty, pending versus completed actions, and legally important distinctions. Do not make a proposal sound approved, an accusation sound proven, or a scheduled event sound completed. Avoid clickbait, curiosity gaps, sensational adjectives and manufactured urgency.
- The headline and first paragraph must communicate the same central news. If the first paragraph contains a more consequential supported development, revise the headline to reflect it; if the headline claims more than the evidence supports, correct the headline. For updates, foreground the material development while retaining the underlying event and necessary context. Do not change a good headline just for variety.
"""

# This deliberately narrow edit only deletes a generic investigation tail from a
# complete, unqualified casualty/collision headline. It cannot add facts, and it
# never touches quotes, questions, attribution or a specific investigative step.
_ROUTINE_TAIL = re.compile(
    r";\s*(?:police|deputies|authorities|investigators)\s+(?:investigate|are investigating)"
    r"\s*[.]?$|;\s*(?:the\s+)?investigation\s+(?:continues|is ongoing|remains ongoing|remains active)\s*[.]?$",
    re.I,
)
_CASUALTY = re.compile(r"\b(?:killed|dies|died|dead|injured)\b", re.I)
_COLLISION = re.compile(r"\b(?:train|collision|crash|wreck|vehicle)\b", re.I)
_QUALIFIER = re.compile(r"\b(?:allegedly|suspected|possible|possibly|may|might|reportedly|unconfirmed|whether|if|said|says|according)\b", re.I)


def polish_headline(headline: object) -> str:
    original = str(headline or "")
    match = _ROUTINE_TAIL.search(original)
    if not match:
        return original
    lead = original[:match.start()].rstrip()
    if (len(lead.split()) < 5 or not _CASUALTY.search(lead)
            or not _COLLISION.search(lead) or _QUALIFIER.search(lead)
            or any(mark in lead for mark in ('"', '“', '”', '?', ';', ':'))):
        return original
    return lead


def polish_generated_item(item: dict) -> None:
    """Only edit mutable generated copy, never a publisher custom or retained archive."""
    if not isinstance(item, dict) or any(item.get(key) for key in (
        "is_custom", "authoritative_custom", "_archive_only", "is_weather_alert",
        "sponsored", "is_sponsored",
    )):
        return
    if item.get("headline"):
        item["headline"] = polish_headline(item["headline"])
