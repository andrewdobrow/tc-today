"""Grounded composition for semantic same-event material updates.

The semantic publication gate decides *identity* and *materiality*.  This module
performs the narrower editorial job that follows a validated material-update
decision: combine the existing canonical TCT article with the incoming report into
one self-contained update while preserving the canonical permalink.

The model receives only the two supplied article texts and the gate's explicit novel
facts.  It never searches, chooses a permalink, or writes files.  The caller validates
the result again and performs all publication mutations deterministically.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any, Mapping

from .semantic_publication_gate import (
    _is_cross_impact_weather_takeover,
    _is_distinct_school_day_decision,
)

from .headline_desk import HEADLINE_EDITORIAL_STANDARD, polish_headline

SEMANTIC_MATERIAL_UPDATE_VERSION = "1.8"

_STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "being", "by",
    "for", "from", "has", "have", "in", "into", "is", "it", "its", "of",
    "on", "or", "that", "the", "this", "to", "was", "were", "will", "with",
    "after", "before", "about", "over", "under", "near", "said", "says",
    "county", "local", "news", "update", "officials", "florida",
}

_TOKEN_CANONICAL = {
    "directed": "directive", "directs": "directive", "direction": "directive",
    "directions": "directive",
    "aligned": "align", "aligning": "align", "alignment": "align",
    "recovered": "recover", "recovery": "recover", "recovering": "recover",
    "found": "find", "finding": "find",
    "receives": "receive", "received": "receive", "receiving": "receive",
}



_HEADLINE_GEOGRAPHY_PATTERNS = {
    "florida": r"\bflorida\b",
    "martin county": r"\bmartin county\b",
    "st. lucie county": r"\bst[.]? lucie county\b",
    "indian river county": r"\bindian river county\b",
    "port st. lucie": r"\bport st[.]? lucie\b",
    "fort pierce": r"\bfort pierce\b",
    "stuart": r"\bstuart\b",
    "vero beach": r"\bvero beach\b",
    "sebastian": r"\bsebastian\b",
    "hobe sound": r"\bhobe sound\b",
    "jensen beach": r"\bjensen beach\b",
    "palm city": r"\bpalm city\b",
    "fellsmere": r"\bfellsmere\b",
    "indiantown": r"\bindiantown\b",
    "florida's turnpike": r"\bflorida['’]s turnpike\b",
    "i-95": r"\b(?:i[- ]?95|interstate 95)\b",
}


def _headline_geography_anchors(value: object) -> set[str]:
    """Return meaningful named geography explicitly present in a headline.

    Material-update headlines are allowed to change their angle, but dropping the
    only place anchor can make the replacement incomprehensible to a reader who did
    not see the original story. This is intentionally headline-only and conservative.
    """
    text = _plain(value).casefold()
    return {name for name, pattern in _HEADLINE_GEOGRAPHY_PATTERNS.items() if re.search(pattern, text, re.I)}


# Generic "suspect" updates must retain the original incident, not just
# a location and new procedural development.
_INCIDENT_CONTEXT_PATTERNS = {
    "threat": r"\bthreat(?:s|en(?:ed|ing|s)?)?\b",
    "shooting": r"\b(?:shoot(?:ing|ings|er|ers)?|shot|gunfire)\b",
    "stabbing": r"\b(?:stab(?:s|bed|bing|bings)?|knife attack)\b",
    "crash": r"\b(?:crash(?:es|ed)?|collision|collid(?:ed|es))\b",
    "fire": r"\b(?:fire|fires|blaze|arson)\b",
    "robbery": r"\b(?:robbery|robber(?:y|ies)?|robbed)\b",
    "burglary": r"\b(?:burglary|burglar(?:y|ies|ized)?)\b",
    "assault": r"\b(?:assault(?:s|ed)?|battery)\b",
    "fraud": r"\b(?:fraud|scam(?:s|med)?|embezzl(?:ed|ement))\b",
    "kidnapping": r"\b(?:kidnap(?:ped|ping|pings)?|abduct(?:ed|ion)?)\b",
    "dui": r"\b(?:dui|impaired driving|drunk driving)\b",
}


def _headline_missing_original_event_context(
    updated_headline: object, canonical_headline: object
) -> bool:
    """Reject 'Suspect released...' without the original alleged offense."""
    updated = _plain(updated_headline)
    original = _plain(canonical_headline)
    if not re.match(
        r"^(?:(?:the|a|an)\s+)?(?:suspect|defendant|person of interest)\b",
        updated, re.I,
    ):
        return False
    patterns = [
        pattern for pattern in _INCIDENT_CONTEXT_PATTERNS.values()
        if re.search(pattern, original, re.I)
    ]
    return bool(
        patterns and not any(re.search(pattern, updated, re.I) for pattern in patterns)
    )


def _plain(value: object) -> str:
    text = str(value or "")
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _tokens(value: object) -> set[str]:
    tokens = set()
    for raw in re.findall(r"[a-z0-9]+", _plain(value).casefold()):
        if len(raw) < 3 or raw in _STOP_WORDS:
            continue
        tokens.add(_TOKEN_CANONICAL.get(raw, raw))
    return tokens


def _paragraphs(value: object) -> list[str]:
    text = str(value or "").strip()
    if not text:
        return []
    return [
        re.sub(r"\s+", " ", part).strip()
        for part in re.split(r"\n\s*\n+", text)
        if re.sub(r"\s+", " ", part).strip()
    ]


def _headline_progression(
    headline: object,
    *,
    canonical: Mapping[str, Any],
    incoming: Mapping[str, Any],
    decision: Mapping[str, Any],
) -> dict[str, Any]:
    """Verify that a material update's display headline advances the story state.

    A canonical permalink is intentionally immutable, but its visible headline is
    not.  If the semantic gate has already determined that new facts are material
    enough to replace the canonical article, preserving the old headline makes the
    update effectively invisible to readers.  Require the replacement headline to
    differ from the old canonical wording and surface at least one fact-token that
    was genuinely novel to the canonical article.
    """
    updated = _plain(headline)
    canonical_headline = _plain(canonical.get("headline"))
    canonical_headline_tokens = _tokens(canonical_headline)
    explicit_novelty = " ".join(str(value) for value in decision.get("novel_facts") or [])
    novelty_tokens = _tokens(explicit_novelty) - canonical_headline_tokens
    if not novelty_tokens:
        incoming_headline = str(
            incoming.get("headline") or incoming.get("source_headline") or ""
        )
        novelty_tokens = _tokens(incoming_headline) - canonical_headline_tokens
    updated_tokens = _tokens(updated)
    novelty_hits = sorted(updated_tokens & novelty_tokens)
    same_as_canonical = bool(
        updated
        and canonical_headline
        and updated.casefold() == canonical_headline.casefold()
    )
    return {
        "same_as_canonical": same_as_canonical,
        "novelty_tokens": sorted(novelty_tokens)[:80],
        "novelty_hits": novelty_hits[:40],
        "passed": bool(updated and not same_as_canonical and (not novelty_tokens or novelty_hits)),
    }


def _json_object(raw: str) -> dict[str, Any]:
    text = str(raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
        text = re.sub(r"\s*```$", "", text)
    try:
        from json_repair import repair_json

        parsed = json.loads(repair_json(text))
    except Exception:
        try:
            parsed = json.loads(text)
        except Exception:
            start, end = text.find("{"), text.rfind("}")
            if start < 0 or end <= start:
                raise ValueError("material-update composer returned no JSON object")
            parsed = json.loads(text[start : end + 1])
    if not isinstance(parsed, dict):
        raise ValueError("material-update composer response was not a JSON object")
    return parsed


def _response_text(response: Any) -> str:
    chunks: list[str] = []
    for block in getattr(response, "content", []) or []:
        value = getattr(block, "text", None)
        if value:
            chunks.append(str(value))
    return "\n".join(chunks).strip()


def source_constrained_update(canonical, incoming, decision):
    """A verified brief is not a standalone long-form assignment.

    Only independently validated same-event updates with an actual short source
    extract and short canonical context qualify. Raw feed blurbs, missing
    provenance, and unrelated or unvalidated stories retain the normal contract.
    """
    source = str(incoming.get("article_text") or "").strip()
    prior = str(canonical.get("body") or canonical.get("teaser") or "").strip()
    source_words = len(re.findall(r"\b\w+\b", _plain(source)))
    prior_words = len(re.findall(r"\b\w+\b", _plain(prior)))
    return bool(
        decision.get("status") == "validated"
        and decision.get("action") == "update_existing_canonical"
        and decision.get("same_real_world_event") is True
        and decision.get("material_new_update") is True
        and canonical.get("slug")
        and decision.get("selected_candidate_slug") == canonical.get("slug")
        and decision.get("novel_facts")
        and str(incoming.get("source_quality") or "").lower() in {"full", "summary"}
        and str(incoming.get("source_type") or "").lower() != "discovery_only"
        and 50 <= source_words <= 180
        and 1 <= prior_words <= 180
    )


def _sentencing_outcome_coverage_errors(headline, lead, canonical, incoming, decision):
    """Keep the sentence and consequential adjudication status together.

    Trigger only on explicit new withheld-adjudication evidence in a report
    whose headline concerns sentencing, with an actual sentence in the supplied
    reporting. This is a framing check, not a requirement for unavailable facts.
    """
    novel = " ".join(str(value) for value in decision.get("novel_facts") or [])
    incoming_title = _plain(incoming.get("source_headline") or incoming.get("headline"))
    context = " ".join(_plain(row.get(key)) for row in (canonical, incoming)
                       for key in ("headline", "teaser", "body", "article_text"))
    status = r"\b(?:withhold(?:s|ing)? adjudication|withheld adjudication|adjudication (?:was |is )?withheld|no formal (?:felony )?conviction|(?:avoid(?:s|ed)?|without) (?:a )?(?:formal )?(?:felony )?conviction|(?:will|does) not have a (?:formal )?(?:felony )?conviction)\b"
    penalty = r"\b(?:sentenc(?:e|ed|ing)|house arrest|community control|probation|avoids? prison|no prison)\b"
    imposed_penalty = r"\b(?:house arrest|community control|probation|(?:days?|months?|years?) (?:in|of) prison)\b"
    if not (re.search(status, novel, re.I)
            and re.search(r"\bsentenc(?:e|ed|ing)\b", incoming_title, re.I)
            and re.search(imposed_penalty, context, re.I)):
        return []
    errors = []
    for field, value in (("headline", headline), ("lead", lead)):
        if not (re.search(status, value, re.I) and re.search(penalty, value, re.I)):
            errors.append(field + "_missing_complete_sentencing_outcome")
    return errors


def validate_material_update(
    payload: Mapping[str, Any],
    *,
    canonical: Mapping[str, Any],
    incoming: Mapping[str, Any],
    decision: Mapping[str, Any],
) -> dict[str, Any]:
    """Validate a proposed merged update before the caller may publish it."""
    headline = polish_headline(_plain(payload.get("headline")))
    teaser = _plain(payload.get("teaser"))
    body = str(payload.get("body") or "").strip()
    paragraphs = _paragraphs(body)
    lead = paragraphs[0] if paragraphs else ""
    errors: list[str] = []
    errors.extend(_sentencing_outcome_coverage_errors(headline, lead, canonical, incoming, decision))
    # Composition is a second independent authority boundary: even if an
    # earlier gate or cached decision allowed an overbroad merge, never write
    # a school-closure/polling-place permalink as a residential flood report.
    if _is_cross_impact_weather_takeover(incoming, canonical):
        errors.append("distinct_weather_impact_not_same_canonical_event")
    if _is_distinct_school_day_decision(incoming, canonical):
        errors.append("different_school_operating_day_not_same_canonical_event")

    words = re.findall(r"\b\w+\b", _plain(body))
    if not headline or len(headline.split()) < 5:
        errors.append("headline_missing_or_too_short")
    if len(headline) > 110:
        errors.append("headline_too_long")
    if not teaser or len(teaser.split()) < 12:
        errors.append("teaser_missing_or_too_short")
    concise = source_constrained_update(canonical, incoming, decision)
    if len(paragraphs) < (2 if concise else 3):
        errors.append("insufficient_paragraphs")
    if len(words) < (40 if concise else 170):
        errors.append("body_too_short")
    if len(words) > 700:
        errors.append("body_too_long")
    if len(lead.split()) < (18 if concise else 24):
        errors.append("lead_too_short")

    canonical_context = " ".join(
        [
            str(canonical.get("headline") or ""),
            str(canonical.get("teaser") or ""),
            str(canonical.get("body") or ""),
        ]
    )
    incoming_context = " ".join(
        [
            str(incoming.get("headline") or incoming.get("source_headline") or ""),
            str(incoming.get("teaser") or ""),
            str(incoming.get("body") or ""),
            " ".join(str(value) for value in decision.get("novel_facts") or []),
        ]
    )
    canonical_headline_tokens = _tokens(canonical.get("headline"))
    canonical_context_tokens = _tokens(canonical_context)
    incoming_tokens = _tokens(incoming_context)
    novelty_tokens = incoming_tokens - canonical_context_tokens
    lead_tokens = _tokens(lead)
    body_tokens = _tokens(body)

    baseline_hits = sorted(canonical_headline_tokens & lead_tokens)
    novelty_hits = sorted(novelty_tokens & lead_tokens)
    body_baseline_hits = sorted(canonical_context_tokens & body_tokens)
    body_incoming_hits = sorted(incoming_tokens & body_tokens)

    headline_progression = _headline_progression(
        headline, canonical=canonical, incoming=incoming, decision=decision
    )
    if headline_progression["same_as_canonical"]:
        errors.append("headline_not_refreshed_for_material_update")
    if headline_progression["novelty_tokens"] and not headline_progression["novelty_hits"]:
        errors.append("headline_missing_material_development")

    canonical_geography = _headline_geography_anchors(canonical.get("headline"))
    updated_geography = _headline_geography_anchors(headline)
    geography_hits = sorted(canonical_geography & updated_geography)
    if canonical_geography and not geography_hits:
        errors.append("headline_missing_canonical_geography")
    if _headline_missing_original_event_context(headline, canonical.get("headline")):
        errors.append("headline_missing_original_incident_context")

    baseline_required = min(2, len(canonical_headline_tokens))
    if baseline_required and len(baseline_hits) < baseline_required:
        errors.append("lead_missing_original_event_context")
    # A material update must state at least one source-distinctive fact in the lead.
    # When token subtraction produces no unique terms, fall back to requiring broad
    # incoming overlap rather than allowing an unsupported generic lead.
    if novelty_tokens:
        if not novelty_hits:
            errors.append("lead_missing_new_development")
    elif len(incoming_tokens & lead_tokens) < min(2, len(incoming_tokens)):
        errors.append("lead_missing_incoming_context")
    if len(body_baseline_hits) < min(5, len(canonical_context_tokens)):
        errors.append("body_missing_canonical_context")
    if len(body_incoming_hits) < min(5, len(incoming_tokens)):
        errors.append("body_missing_incoming_update")

    return {
        "status": "validated" if not errors else "invalid_composition",
        "headline": headline,
        "teaser": teaser,
        "body": "\n\n".join(paragraphs),
        "lead": lead,
        "source_constrained_brief": concise,
        "word_count": len(words),
        "paragraph_count": len(paragraphs),
        "baseline_lead_hits": baseline_hits,
        "novelty_lead_hits": novelty_hits,
        "headline_changed": not headline_progression["same_as_canonical"],
        "headline_novelty_hits": headline_progression["novelty_hits"],
        "headline_novelty_tokens": headline_progression["novelty_tokens"],
        "headline_canonical_geography": sorted(canonical_geography),
        "headline_geography_hits": geography_hits,
        "validation_errors": errors,
    }


def _prompt(
    canonical: Mapping[str, Any],
    incoming: Mapping[str, Any],
    decision: Mapping[str, Any],
) -> str:
    canonical_payload = {
        "headline": canonical.get("headline", ""),
        "teaser": canonical.get("teaser", ""),
        "body": canonical.get("body", ""),
        "source_url": canonical.get("source_url", ""),
        "first_published": canonical.get("first_published", ""),
    }
    incoming_payload = {
        "headline": incoming.get("headline", ""),
        "source_headline": incoming.get("source_headline", ""),
        "teaser": incoming.get("teaser", ""),
        "body": incoming.get("body", ""),
        "source_url": incoming.get("source_url", ""),
        "published_at": incoming.get("published_at", ""),
    }
    gate_payload = {
        "shared_anchors": list(decision.get("shared_anchors") or []),
        "novel_facts": list(decision.get("novel_facts") or []),
        "reason": decision.get("reason", ""),
    }
    length_contract = (
        "This is a verified short-source update. Two concise paragraphs and at least 40 words "
        "are sufficient if they fully explain the development and its context."
        if source_constrained_update(canonical, incoming, decision)
        else "For a substantial update, include the necessary context and distinct verified facts."
    )
    return f"""You are updating an existing Treasure Coast Today article after a final semantic gate confirmed that a newer report covers the same continuing real-world story and contains a material development.

Write one complete replacement article for the EXISTING CANONICAL PAGE. Use ONLY facts present in the supplied canonical article and incoming update. Do not infer, speculate, add generic context, or use outside knowledge.

Editorial requirements:
{HEADLINE_EDITORIAL_STANDARD}
Editorial relevance and completeness: material means useful to the verified scope of the story, established from the evidence before choosing the headline, not every fact in the source. A narrow headline must never exclude another major development within that scope. Preserve relevant local facts; statewide articles retain their statewide focus. Exclude unrelated teams, unrelated policy/budget digressions, generic statistics and background that does not explain this event. Check paraphrases of speakers' positions, votes, allegations, qualifications and chronology against their actual meaning. A true quote does not excuse a misleading introduction.
Consider, when relevant and supported: breaking news (location, timing, consequences); crime (allegation status, charges, chronology); public assistance (eligibility, address, hours, documents, deadlines, contact and application instructions); government (exact action, vote, status, consequences); sports (local result, significance, next contest); community features (central human story); consumer news (affected people, conditions, practical next steps). These are optional evidence checks, NEVER required fields, length targets, or reasons to hold an otherwise valid article. Include material details that actually exist in the evidence. Silently omit unavailable or inapplicable details; never write a sentence about missing eligibility, instructions, dates, contacts, or other absent information. Preserve verified uncertainty, actual denials and substantive procedural status when material; do not turn source silence into news.
Media attribution is exceptional: only attach a concise outlet credit directly to a retained direct quotation explicitly identified by the source as given in its own interview or exclusively to that outlet. Do not infer exclusivity from quotation marks, publication byline or the presence of a quote. Do not call an interview exclusive unless the source says it was. No outlet credits on routine facts, public statements, hearings, press conferences, releases or ordinary quotes; no blanket source notes, repeated credits or outreach boilerplate. Never imply TCT conducted another outlet's interview. Prefer a supported paraphrase or omit a nonessential quote rather than create unsupported attribution.
For updates, reconcile the prior canonical article with incoming evidence: retain every still-relevant material fact, add verified new facts, correct or supersede obsolete facts and remove only genuinely irrelevant or duplicative context. Pay particular attention to practical instructions, addresses, hours, deadlines, contact details, numbers and legal status. Preserve the prior article if reconciliation fails. A new detail may belong in the body without changing the central event; never manufacture a headline-worthy change.
- Frame the whole current news development, not merely the newest isolated fact. When a later source adds a consequential detail to the same decision, outcome or event, retain the central outcome and integrate the new detail in the headline and first paragraph when both are essential to understanding the news. For example, if sentencing imposes house arrest and probation and the judge also withholds adjudication, communicate the sentencing and adjudication together; neither alone conveys the complete outcome. Do not require details absent from the evidence or elevate minor details into the headline.
- Lead with the most consequential verified current news and identify the material new action; preserve the broader event and surface other major developments early. Preserve necessary prior context, but put yesterday\'s chronology in a later sentence or paragraph unless it is essential to understand the news.
- The FIRST paragraph must identify the new development and supply enough original incident context for someone who missed the earlier article. Do NOT open by recapping yesterday and then tacking today\'s action onto the end of the sentence.
- {length_contract}
- Write a complete article of whatever length the distinct verified facts warrant. Lead with the central current news, then arrange other major developments, consequences, supporting details and background in descending editorial importance. Never repeat facts or pad to a length target.
- Use direct, neutral local-news language. No markdown, section headings, datelines, bullet lists, or commentary.
- Do not use direct quotes unless the exact quote appears in the supplied text.
- The headline MUST be refreshed to foreground the material development. Do not reuse or lightly paraphrase the old canonical headline when the story state has changed. It must remain accurate and locally specific.
- Every refreshed headline must stand alone for readers who missed the original story. Identify the underlying incident and the new development. Never start with a generic label like "Suspect released" without explaining what the person is suspected of.
- If the existing canonical headline names a meaningful place (for example Martin County, Fort Pierce, Port St. Lucie, I-95 or Florida's Turnpike), retain at least one of those original geographic anchors in the refreshed headline. A reader seeing only the new headline must still know what/where the underlying incident is.
- Keep the refreshed headline concise and newspaper-style. Use the shortest natural complete headline; a headline above about 110 characters should normally be rewritten more tightly instead of becoming a sentence-length summary. Preserve meaningful source-supported geographic proper names such as "Florida's Turnpike", "I-95", "Fort Pierce", or "Martin County", including meaningful possessives; do not normalize "Florida's Turnpike" to "Florida Turnpike". Keep the core development and meaningful named geography, then cut or compress secondary chronology, causal clauses, routine attribution, and granular locator details such as mile markers, exit numbers, block numbers, or street addresses unless those coordinates are themselves central to the news. Do not add formulaic labels such as "Deputies:" or "Police:" just to shorten it. Never mechanically truncate or sacrifice accuracy, clarity, or meaningful geographic specificity for length.
- Every specific city, county, or monetary claim stated in the headline must also be explicitly stated in the FIRST paragraph.
- The teaser must be one or two complete sentences and explain the new development in context.

Return ONLY this JSON object:
{{
  "headline": "updated headline",
  "teaser": "one- or two-sentence contextual summary",
  "body": "paragraph 1\\n\\nparagraph 2\\n\\nparagraph 3"
}}

EXISTING CANONICAL ARTICLE:
{json.dumps(canonical_payload, ensure_ascii=False, indent=2)}

INCOMING MATERIAL UPDATE:
{json.dumps(incoming_payload, ensure_ascii=False, indent=2)}

SEMANTIC GATE FINDINGS:
{json.dumps(gate_payload, ensure_ascii=False, indent=2)}
"""


def compose_material_update(
    client: Any,
    *,
    model: str,
    canonical: Mapping[str, Any],
    incoming: Mapping[str, Any],
    decision: Mapping[str, Any],
    timeout_seconds: float = 60.0,
) -> dict[str, Any]:
    """Request and validate one grounded canonical-page update.

    Any unavailable client, malformed output, or validation failure returns a
    fail-closed result.  The caller must preserve both current pages in that case.
    """
    if client is None or not getattr(client, "messages", None):
        return {
            "status": "model_unavailable",
            "validation_errors": ["model_unavailable"],
            "reason": "Material-update composer unavailable; publication held.",
        }

    request_client = client
    if hasattr(client, "with_options"):
        request_client = client.with_options(
            timeout=max(1.0, float(timeout_seconds)), max_retries=0
        )

    def _request(prompt_text: str) -> dict[str, Any]:
        kwargs = {
            "model": model,
            "max_tokens": 1800,
            "messages": [{"role": "user", "content": prompt_text}],
        }
        if str(model or "").strip().lower().startswith("claude-sonnet-5"):
            kwargs["thinking"] = {"type": "disabled"}
        if not hasattr(client, "with_options"):
            kwargs["timeout"] = max(1.0, float(timeout_seconds))
        response = request_client.messages.create(**kwargs)
        parsed = _json_object(_response_text(response))
        return validate_material_update(
            parsed,
            canonical=canonical,
            incoming=incoming,
            decision=decision,
        )

    try:
        result = _request(_prompt(canonical, incoming, decision))
        headline_errors = {
            "headline_not_refreshed_for_material_update",
            "headline_missing_material_development",
            "headline_missing_canonical_geography",
            "headline_missing_original_incident_context",
            "headline_too_long",
        }
        errors = set(result.get("validation_errors") or [])
        # A headline-only miss is repairable without weakening any content or
        # identity contract. Give the composer one explicit correction attempt; if
        # it still cannot advance the headline, the caller fails closed.
        if errors and errors.issubset(headline_errors):
            retry_prompt = _prompt(canonical, incoming, decision) + (
                "\n\nREVISION REQUIRED: Your previous article body passed validation, but "
                "the headline did not clearly explain the original incident and material development. "
                f"Rejected headline: {result.get('headline','')!r}. "
                "Return the complete JSON object again with a NEW headline that "
                "identifies the original incident (not merely an unexplained suspect), "
                "foregrounds at least one of the semantic gate's novel facts, reads "
                "like a concise newspaper headline, and is at or below 110 characters "
                "without removing meaningful named geography. Preserve at least one "
                "meaningful named geographic anchor from the existing canonical headline "
                "when it contains one, and preserve official proper names such as "
                "Florida's Turnpike exactly. Do not reuse the existing "
                "canonical headline."
            )
            retry = _request(retry_prompt)
            retry["headline_retry"] = True
            result = retry
        elif errors and result.get("status") == "invalid_composition" and not errors.intersection({
            "distinct_weather_impact_not_same_canonical_event",
            "different_school_operating_day_not_same_canonical_event",
        }):
            # A context-poor or incomplete draft deserves one grounded correction,
            # not publication or an unbounded retry. Identity conflicts never retry.
            retry_prompt = _prompt(canonical, incoming, decision) + (
                "\n\nREVISION REQUIRED: The previous draft failed these copy validation checks: "
                + ", ".join(sorted(errors)) + ". Recompose the entire article using only the "
                "supplied canonical and incoming source facts. Put the verified new development "
                "and the original incident context together in the first paragraph. Preserve "
                "attribution, allegation status, uncertainty, chronology and named geography. "
                "Correct unsupported claims, do not invent facts or pad, and return complete JSON."
            )
            retry = _request(retry_prompt)
            retry["context_retry"] = True
            result = retry
        result["composer_version"] = SEMANTIC_MATERIAL_UPDATE_VERSION
        return result
    except Exception as exc:
        return {
            "status": "model_error",
            "validation_errors": ["model_error"],
            "reason": f"Material-update composer failed; publication held: {exc}",
            "composer_version": SEMANTIC_MATERIAL_UPDATE_VERSION,
        }
