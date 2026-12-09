"""Published-article prose policy helpers.

These guards suppress routine outlet provenance and outreach boilerplate. A narrow
exception permits direct-quote interview credit; the semantic copy desk checks
that the source explicitly identifies the quote as given to that outlet.
"""
from __future__ import annotations

import html
import re
from urllib.parse import urlsplit

# Local/source outlets that commonly appear verbatim inside source copy. The
# dynamic source-host/source-title markers below extend this beyond this list.
_KNOWN_OUTLET_RE = re.compile(
    r"\b(?:"
    r"wpbf(?:\s+(?:news\s*)?25)?|"
    r"wptv(?:\s+newschannel\s*5)?|"
    r"wpec|cbs\s*12|cbs12|"
    r"tcpalm|treasure\s+coast\s+newspapers?|"
    r"wflx|fox\s*29|"
    r"the\s+palm\s+beach\s+post"
    r")\b",
    re.IGNORECASE,
)

# Reporting/process verbs that make an outlet reference provenance rather than
# story substance. If an outlet itself is the subject, ordinary substantive verbs
# such as "acquired", "laid off", "announced" etc. do not trigger this guard.
_REPORTING_PROCESS_RE = re.compile(
    r"\b(?:"
    r"according\s+to|reported(?:\s+by)?|reports?|"
    r"told|spoke\s+(?:to|with)|said\s+to|said\s+in\s+an?\s+(?:exclusive\s+)?interview\s+(?:with|to)|confirmed\s+to|"
    r"provided\s+to|shared\s+with|obtained\s+by|reviewed\s+by|"
    r"learned\s+by|asked\s+by|interviewed\s+by|"
    r"reached\s+out\s+to|contacted"
    r")\b",
    re.IGNORECASE,
)

# Outreach/no-comment boilerplate is never useful TCT prose, regardless of
# whether the source outlet is named explicitly.
_OUTREACH_ABSENCE_RE = re.compile(
    r"(?:"
    r"\bdeclined\s+to\s+(?:comment|talk|speak|be\s+interviewed|give\s+an\s+interview)\b|"
    r"\brefused\s+to\s+(?:comment|talk|speak|be\s+interviewed|give\s+an\s+interview)\b|"
    r"\bwould\s+not\s+(?:comment|talk|speak)\b|"
    r"\bdid\s+not\s+return\s+(?:a\s+)?(?:call|calls|message|messages|email|emails|request|requests)\b|"
    r"\b(?:did\s+not|has\s+not|have\s+not)\s+respond(?:ed)?\s+to\s+"
    r"(?:a\s+|the\s+)?(?:request|requests|inquiry|inquiries|call|calls|message|messages|email|emails)"
    r"(?:\s+for\s+comment)?\b|"
    r"\b(?:reporters?|the\s+station|the\s+outlet|the\s+newsroom)\s+"
    r"(?:reached\s+out|contacted|asked)\b|"
    r"\breached\s+out\s+to\b.*\bfor\s+comment\b|"
    r"\bcontacted\b.*\bfor\s+comment\b"
    r")",
    re.IGNORECASE,
)

# Reader-facing prose should report confirmed facts, not narrate what an official
# source failed to identify, explain, specify, disclose, or clarify. These
# information-gap constructions are source-process boilerplate even when copied
# verbatim from an otherwise valid news source. Keep this subject-scoped so
# substantive negatives such as "the commission did not approve the measure" are
# not removed.
_OFFICIAL_INFORMATION_GAP_RE = re.compile(
    r"\b(?:"
    r"officials?|authorities|investigators|police|deputies|"
    r"the\s+(?:county|city|state|agency|department|office|district|"
    r"sheriff(?:'s\s+office)?|school\s+district|government|company)"
    r")\s+(?:did\s+not|has\s+not|have\s+not)\s+(?:immediately\s+)?(?:"
    r"identify|explain|specify|disclose|clarify|detail|"
    r"provide(?:\s+(?:details|information))?|say\s+whether|state\s+whether"
    r")\b",
    re.IGNORECASE,
)

# Names/charges/details omitted from source material are not news facts.
# These formulations were absent from the older policy and slipped into a
# developing arrest story alongside a newly refreshed suspect image.
# Subject- and information-scoped to preserve substantive negatives such as
# "police have not arrested anyone" or "the city rejected the proposal".
_INFORMATION_ABSENCE_RE = re.compile(
    r"(?:"
    r"\b(?:suspect|driver|victim|person|man|woman)(?:'s)?\s+"
    r"(?:name|identity)\s+(?:has|have|had|was|were|is|are)\s+"
    r"(?:not|never)\s+(?:yet\s+)?(?:been\s+)?"
    r"(?:released|disclosed|provided|confirmed|published|announced|identified|named)\b|"
    r"\b(?:name|identity)\s+of\s+(?:the\s+)?"
    r"(?:suspect|driver|victim|person|man|woman)\s+"
    r"(?:has|have|had|was|were|is|are)\s+(?:not|never)\s+"
    r"(?:yet\s+)?(?:been\s+)?"
    r"(?:released|disclosed|provided|confirmed|published|announced|identified|named)\b|"
    r"\b(?:suspect|driver|victim)\s+(?:has|have|was|were|is|are)\s+"
    r"(?:not|never)\s+(?:yet\s+)?(?:been\s+)?"
    r"(?:named|identified)\b|"
    r"\b(?:charges?|names?|identit(?:y|ies))\s+"
    r"(?:has|have|had|was|were|is|are)\s+(?:not|never)\s+"
    r"(?:yet\s+)?(?:been\s+)?"
    r"(?:released|disclosed|provided|specified|listed|announced|made\s+public)\b|"
    r"\b(?:the\s+)?(?:initial\s+|press\s+)?release\s+(?:did|does|has)\s+not\s+"
    r"(?:identify|name|list|provide|specify|disclose|release)\b|"
    r"\b(?:no|few)\s+(?:further|additional)\s+(?:details|information)\b|"
    r"\b(?:further|additional)\s+(?:details|information)\s+"
    r"(?:has|have|had|was|were)\s+not\s+(?:yet\s+)?"
    r"(?:been\s+)?(?:released|provided|disclosed|made\s+public)\b"
    r")",
    re.IGNORECASE,
)

# Information-gap filler specific to optional completeness considerations.
_COMPLETENESS_GAP_RE = re.compile(
    r"\b(?:no\s+(?:specific\s+)?(?:eligibility\s+(?:details|specifics|criteria|requirements)|"
    r"application\s+(?:instructions|details)|operating\s+hours|contact\s+(?:details|information)|"
    r"deadline(?:s)?|address(?:es)?)\s+(?:(?:was|were|has\s+been|have\s+been)\s+)?"
    r"(?:announced|provided|listed|specified|released|published|disclosed)|"
    r"(?:eligibility\s+(?:details|specifics|criteria|requirements)|application\s+(?:instructions|details)|"
    r"operating\s+hours|contact\s+(?:details|information)|deadlines?|addresses?)\s+"
    r"(?:was|were|has\s+been|have\s+been|is|are)\s+not\s+(?:yet\s+)?"
    r"(?:announced|provided|listed|specified|released|published|disclosed)|"
    r"(?:the\s+)?(?:website|release|announcement|source|report|materials)\s+"
    r"(?:provided|listed|included|gave|offered)\s+no\s+(?:application\s+instructions|"
    r"eligibility\s+(?:details|specifics|criteria|requirements)|operating\s+hours|"
    r"contact\s+(?:details|information)|deadlines?|addresses?))\b", re.I
)

# The text-level exception is intentionally quote-bound. The copy desk validates
# the actual source evidence; quote punctuation alone never establishes exclusivity.
_INTERVIEW_CREDIT_RE = re.compile(
    r'\b(?:told|said\s+in\s+an?\s+(?:exclusive\s+)?interview\s+with|'
    r'said\s+in\s+an?\s+(?:exclusive\s+)?interview\s+to)\s+', re.I
)
_DIRECT_QUOTE_RE = re.compile(r'“[^”]+”|"[^"]+"')


_TAG_RE = re.compile(r"<[^>]+>")
_P_RE = re.compile(r"<p\b([^>]*)>(.*?)</p>", re.IGNORECASE | re.DOTALL)


def _scan_direct_double_quote_state(text: str, quote_style: str | None) -> str | None:
    """Track whether reader-facing prose leaves a direct double quote open.

    Curly quotes carry explicit open/close direction. Straight double quotes are
    toggled only when the active quote is also straight, so a stray straight
    quote inside a curly quotation cannot accidentally close it. Apostrophes and
    single quotation marks are intentionally irrelevant.
    """
    state = quote_style
    for char in str(text or ""):
        if char == "“":
            if state is None:
                state = "curly"
            # A curly opening mark while a curly quotation is already open can
            # only be a continuation/nested marker; it does not close the quote.
        elif char == "”":
            if state == "curly":
                state = None
        elif char == '"':
            if state is None:
                state = "straight"
            elif state == "straight":
                state = None
    return state


_TIME_CONTINUATION_END_RE = re.compile(r"\b(?:a\.m\.|p\.m\.)\s*$", re.IGNORECASE)
_TIME_CONTINUATION_START_RE = re.compile(
    r"^(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|"
    r"January|February|March|April|May|June|July|August|September|October|November|December|"
    r"Jan\.|Feb\.|Mar\.|Apr\.|Jun\.|Jul\.|Aug\.|Sep\.|Sept\.|Oct\.|Nov\.|Dec\.|"
    r"EST|EDT|CST|CDT|MST|MDT|PST|PDT)(?=\s|$)",
    re.IGNORECASE,
)


def repair_time_continuation_paragraph_breaks(body_html: str) -> tuple[str, int]:
    """Merge a broken paragraph boundary inside a continuing time sentence.

    Generated copy can occasionally contain ``... 7 p.m.</p><p>Friday at ...``.
    The second paragraph is not a standalone sentence; it is the continuation of
    the time phrase. This repair is intentionally narrow: adjacent plain generated
    paragraphs only, a.m./p.m. at the end of the first, and a weekday/date/timezone
    at the start of the second.
    """
    raw = str(body_html or "")
    if not raw:
        return raw, 0

    # An isolated weekday is sometimes rendered as an article subheading
    # rather than a <p>. The existing adjacent-paragraph repair cannot see
    # that shape, so restore only a direct time -> weekday heading boundary.
    heading_re = re.compile(
        r'(<p\b[^>]*>)(.*?)(</p>)\s*'
        r'<h3\b(?=[^>]*\barticle-subhead\b)[^>]*>([^<>]+)</h3>',
        re.IGNORECASE | re.DOTALL,
    )
    heading_changed = 0

    def join_time_heading(match: re.Match[str]) -> str:
        nonlocal heading_changed
        first_plain = _plain(match.group(2))
        day = _plain(match.group(4))
        day_match = _TIME_CONTINUATION_START_RE.match(day)
        if (
            _TIME_CONTINUATION_END_RE.search(first_plain)
            and day_match
            and day[day_match.end():] in {"", "."}
        ):
            heading_changed += 1
            return match.group(1) + match.group(2).rstrip() + " " + day + match.group(3)
        return match.group(0)

    raw = heading_re.sub(join_time_heading, raw)
    matches = list(_P_RE.finditer(raw))
    if len(matches) < 2:
        return raw, heading_changed

    out: list[str] = []
    cursor = 0
    changed = 0
    i = 0
    while i < len(matches):
        first = matches[i]
        if i + 1 < len(matches):
            second = matches[i + 1]
            between = raw[first.end():second.start()]
            first_plain = _plain(first.group(2))
            second_plain = _plain(second.group(2))
            second_attrs = (second.group(1) or "").strip()
            if (
                not between.strip()
                and not second_attrs
                and _TIME_CONTINUATION_END_RE.search(first_plain)
                and _TIME_CONTINUATION_START_RE.match(second_plain)
            ):
                out.append(raw[cursor:first.start()])
                attrs = first.group(1) or ""
                merged_inner = first.group(2).rstrip() + " " + second.group(2).lstrip()
                out.append(f"<p{attrs}>{merged_inner}</p>")
                cursor = second.end()
                changed += 1
                i += 2
                continue
        i += 1

    if not changed:
        return raw, heading_changed
    out.append(raw[cursor:])
    return "".join(out), changed + heading_changed


def repair_multparagraph_quote_continuations(body_html: str) -> tuple[str, int]:
    """Restore journalistic opening marks on continued paragraph quotations.

    A quotation that remains open at the end of one paragraph stays semantically
    open across the paragraph break. The next paragraph therefore receives a new
    opening mark for typography, but that continuation mark must *not* toggle the
    underlying quote state. Only an actual closing mark in the continuation text
    closes the quotation.

    Returns ``(html, changed_paragraph_count)``.
    """
    raw = str(body_html or "")
    if not raw:
        return raw, 0

    quote_style: str | None = None
    changed = 0

    def repl(match: re.Match[str]) -> str:
        nonlocal quote_style, changed
        attrs = match.group(1) or ""
        inner = match.group(2) or ""
        plain = _plain(inner)
        if not plain:
            return match.group(0)

        scan_text = plain
        if quote_style is not None:
            expected = "“" if quote_style == "curly" else '"'
            # A leading opener on a continuation paragraph is typographic only;
            # skip it when updating semantic quote state.
            if scan_text.startswith(expected):
                scan_text = scan_text[1:]
            else:
                inner = html.escape(expected) + inner
                changed += 1

        quote_style = _scan_direct_double_quote_state(scan_text, quote_style)
        return f"<p{attrs}>{inner}</p>"

    return _P_RE.sub(repl, raw), changed

# Protect common abbreviations before sentence splitting. The guard only needs
# editorially safe sentence boundaries; it is not intended as a general NLP parser.
_ABBREVIATION_RE = re.compile(
    r"\b(?:St|Mt|Mr|Mrs|Ms|Dr|Gov|Sen|Rep|Lt|Sgt|Capt|No|Inc|Co|Corp|Dept|Ave|Blvd|Rd|Fla|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\.",
    re.IGNORECASE,
)
_DOTTED_ABBREVIATION_RE = re.compile(r"\b(?:U\.S|U\.S\.A|a\.m|p\.m)\.", re.IGNORECASE)
# A reporter's middle initial (e.g. "Laurie K. Blandford") is not the end of a
# sentence. Without this guard, deleting an outlet-attribution sentence leaves
# the orphaned surname and any following first name in published copy.
_PERSONAL_INITIAL_RE = re.compile(r"\b[A-Z]\.(?=\s+(?:[A-Z]\.\s+)*[A-Z][a-z])")
_DOT_SENTINEL = "\uFFF0"


def _plain(fragment: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAG_RE.sub(" ", fragment or ""))).strip()


def _protect_abbreviation_dots(text: str) -> str:
    def repl(match: re.Match[str]) -> str:
        return match.group(0).replace(".", _DOT_SENTINEL)

    text = _DOTTED_ABBREVIATION_RE.sub(repl, text)
    text = _ABBREVIATION_RE.sub(repl, text)
    return _PERSONAL_INITIAL_RE.sub(repl, text)


def _split_sentences(text: str) -> list[str]:
    raw = str(text or "").strip()
    if not raw:
        return []
    protected = _protect_abbreviation_dots(raw)
    pieces = re.split(r"(?<=[.!?])\s+(?=[\"'“‘(\[]*[A-Z0-9])", protected)
    return [piece.replace(_DOT_SENTINEL, ".").strip() for piece in pieces if piece.strip()]


def _source_marker_terms(source_url: str = "", source_headline: str = "") -> set[str]:
    """Return conservative literal outlet markers derived from source metadata."""
    markers: set[str] = set()
    try:
        host = (urlsplit(str(source_url or "")).hostname or "").lower()
    except Exception:
        host = ""
    if host.startswith("www."):
        host = host[4:]
    if host:
        first = host.split(".", 1)[0]
        if first and first not in {"news", "google", "feeds", "feed", "rss", "www"} and len(first) >= 3:
            markers.add(first)

    title = str(source_headline or "").strip()
    # Google News/local source titles commonly append the publisher after a dash.
    for separator in (" - ", " | "):
        if separator in title:
            suffix = title.rsplit(separator, 1)[-1].strip().lower()
            suffix = re.sub(r"[^a-z0-9 ]+", " ", suffix)
            suffix = re.sub(r"\s+", " ", suffix).strip()
            if 2 <= len(suffix) <= 40:
                markers.add(suffix)
    return markers


def _has_outlet_marker(sentence: str, source_url: str = "", source_headline: str = "") -> bool:
    if _KNOWN_OUTLET_RE.search(sentence or ""):
        return True
    normalized = re.sub(r"\s+", " ", str(sentence or "").lower())
    for marker in _source_marker_terms(source_url, source_headline):
        if re.search(rf"(?<![a-z0-9]){re.escape(marker)}(?![a-z0-9])", normalized):
            return True
    return False


def sentence_violates_article_prose_policy(
    sentence: str,
    *,
    source_url: str = "",
    source_headline: str = "",
) -> bool:
    """Return True for outreach boilerplate or source-outlet reporting prose."""
    sentence = str(sentence or "").strip()
    if not sentence:
        return False
    # Normalize contractions for policy matching only. The caller still returns
    # the original text for permissible sentences.
    sentence = re.sub(
        r"\b(has|have|had|was|were|is|are|did|does)n['’]t\b",
        r"\1 not",
        sentence,
        flags=re.IGNORECASE,
    )
    if _OUTREACH_ABSENCE_RE.search(sentence):
        return True
    if _OFFICIAL_INFORMATION_GAP_RE.search(sentence):
        return True
    if _COMPLETENESS_GAP_RE.search(sentence):
        return True
    if _INFORMATION_ABSENCE_RE.search(sentence):
        return True
    # Document silence is not an established event or outcome. This intentionally
    # matches document/review subjects, not factual negatives about commissions,
    # approvals, investigations, or public-health findings.
    if re.search(
        r"\b(?:the\s+)?(?:agenda(?:\s+materials|\s+documents)?|records(?:\s+reviewed)?|"
        r"report|documents|materials|source(?:\s+material)?|filings|staff\s+report)"
        r"\s+(?:do|does|did)\s+not\s+(?:establish|specify|say\s+whether|"
        r"provide|list|identify|confirm|state\s+whether)\b", sentence, re.I
    ) and not re.search(r"\b(?:contaminat\w*|causation|guilt|wrongdoing)\b", sentence, re.I):
        return True
    if _has_outlet_marker(sentence, source_url, source_headline) and _REPORTING_PROCESS_RE.search(sentence):
        # Keep a directly attached credit only; routine reporting attribution
        # remains prohibited. Source-specific interview evidence is checked by
        # the existing independent semantic reviewer.
        for credit in _INTERVIEW_CREDIT_RE.finditer(sentence):
            if _has_outlet_marker(sentence[credit.end():], source_url, source_headline) and _DIRECT_QUOTE_RE.search(sentence):
                return False
        return True
    return False


def sanitize_article_text(
    text: str,
    *,
    source_url: str = "",
    source_headline: str = "",
) -> str:
    """Remove prohibited reader-facing reporting-process sentences from plain text."""
    raw = str(text or "")
    if not raw:
        return raw

    parts = re.split(r"(\n\s*\n)", raw)
    cleaned_parts: list[str] = []
    for part in parts:
        if not part:
            continue
        if re.fullmatch(r"\n\s*\n", part):
            cleaned_parts.append("\n\n")
            continue
        sentences = _split_sentences(part)
        kept = [
            sentence
            for sentence in sentences
            if not sentence_violates_article_prose_policy(
                sentence,
                source_url=source_url,
                source_headline=source_headline,
            )
        ]
        if kept:
            cleaned_parts.append(" ".join(kept).strip())

    result = "".join(cleaned_parts)
    result = re.sub(r"\n\s*\n(?:\s*\n)+", "\n\n", result)
    return result.strip()


def sanitize_article_body_html(
    body_html: str,
    *,
    source_url: str = "",
    source_headline: str = "",
) -> tuple[str, int]:
    """Sanitize generated article paragraphs without touching surrounding page chrome.

    Returns ``(html, changed_paragraph_count)``. Generated TCT prose paragraphs are
    plain text inside ``<p>`` tags, so rebuilding only paragraphs that actually
    violate policy avoids changing unaffected HTML, links, headings, or layout.
    """
    raw = str(body_html or "")
    if not raw:
        return raw, 0

    changed = 0

    def repl(match: re.Match[str]) -> str:
        nonlocal changed
        attrs = match.group(1) or ""
        inner = match.group(2) or ""
        plain = _plain(inner)
        if not plain:
            return match.group(0)
        cleaned = sanitize_article_text(
            plain,
            source_url=source_url,
            source_headline=source_headline,
        )
        if cleaned == plain:
            return match.group(0)
        changed += 1
        if not cleaned:
            return ""
        return f"<p{attrs}>{html.escape(cleaned)}</p>"

    sanitized = _P_RE.sub(repl, raw)
    repaired_time, time_changed = repair_time_continuation_paragraph_breaks(sanitized)
    repaired, quote_changed = repair_multparagraph_quote_continuations(repaired_time)
    return repaired, changed + time_changed + quote_changed
