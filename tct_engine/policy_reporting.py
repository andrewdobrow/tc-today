"""Source-grounded public-policy reporting standard shared by newsroom stages."""
import re

POLICY_RESEARCH_STANDARD = """For government proposals, ordinances, budgets, contracts, regulations and major public programs, investigate the specific problem or documented motivation, evidence that it exists, what changes from current practice, who benefits or bears burdens, costs/funding/payer, enforcement or success measures and reconsideration conditions, documented objections or alternatives, and the decision/participation timeline. Distinguish an official's stated rationale from demonstrated evidence and from a reporter's inference. Seek staff reports, earlier proceedings, fiscal analyses, existing rules and public comments where available. These are research questions, not required article sections. Never assume a cost, complaint, remedy, review mechanism or position from silence. Never imply an interview or independent verification that did not occur. A future hearing or proposal is not approval."""

POLICY_WRITING_STANDARD = """For substantive public-policy reporting, explain the actual documented reason for the proposal and the problem it is intended to address, not merely the proposed mechanism or hypothetical benefits. Compare the existing rule or condition with the proposed change. Include material documented costs, funding and payer, affected groups, enforcement/accountability, objections or alternatives and next steps when supported. Attribute disputed claims and official rationale. Never invent motives, costs, consequences, opposition, sunset clauses or evaluation criteria. Do not pad with a checklist of missing facts or require every dimension in every article. A brief public notice can stand alone if its narrow public-service purpose is explicit; do not present it as a comprehensive policy explanation. Preserve timely breaking news and genuinely new developments."""

POLICY_REVIEW_STANDARD = """For substantive government policy stories, independently check whether the reader can understand the documented problem or reason for action, current versus proposed practice, material impacts, costs and funding, accountability, documented objections and next steps to the extent relevant and supported. Hold when the draft omits a material documented rationale or substitutes a hypothetical benefit for the actual reason, or promises a broad policy explanation without evidence of its central rationale. Hold invented causal claims, costs, objections or review mechanisms. A narrow, clearly framed, actionable public notice or timely verified development need not answer every question; do not hold it solely because an immaterial detail is unavailable. Never demand source-silence filler, speculation, artificial length or a fixed checklist."""

# Candidate retrieval is not proof of identity, motive or a decision.
_GENERIC = frozenset("the and for with from into city county commission council board public proposed proposal ordinance resolution amendment agreement consideration approval consider discussion hearing meeting input notice changes change update staff report agenda adoption second first reading local fort pierce martin lucie indian river".split())

def _terms(title):
    return {w for w in re.findall(r"[a-z][a-z0-9]{2,}", str(title or "").lower()) if w not in _GENERIC}

def related_policy_records(item, candidates, limit=2):
    """Find tightly overlapping official leads in the same jurisdiction.
    Earlier records are background only; no action or current status is inferred.
    """
    if limit <= 0 or not item.get("jurisdiction"):
        return []
    terms = _terms(item.get("title"))
    if len(terms) < 2:
        return []
    ranked = []
    for candidate in candidates:
        if candidate.get("jurisdiction") != item.get("jurisdiction") or candidate.get("url") == item.get("url") or not candidate.get("url"):
            continue
        other = _terms(candidate.get("title"))
        common = terms & other
        if len(common) < 2 or len(common) / min(len(terms), len(other)) < .60:
            continue
        ranked.append((len(common), len(common) / len(terms | other), str(candidate.get("url")), candidate))
    ranked.sort(key=lambda row: (-row[0], -row[1], row[2]))
    result, seen = [], set()
    for _, _, url, candidate in ranked:
        if url not in seen:
            result.append(candidate)
            seen.add(url)
        if len(result) >= limit:
            break
    return result
