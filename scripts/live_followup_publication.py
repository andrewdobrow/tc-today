"""Forward-only standalone edition decision and publication preparation.

The caller is the existing archive writer; it owns the normal commit/rollback
boundary. This module cannot publish historical fixtures or write public files.
"""
from __future__ import annotations

import time
from pathlib import Path

from scripts.followup_publishing_trial import (
    CALL_TIMEOUT, MAX_BODY_CHARS, MAX_FACT_CHARS, MAX_SECONDS, article_text,
    eligibility, generated_placement_receipt, init_client, semantic_decision,
)
from tct_engine.followup_publication import (
    FollowupRejected, apply_prepared_followup, edition_candidate, edition_parent,
    prepare_followup, normalized_text, sha, source_identity, source_urls, valid_edition,
)

MAX_CALLS = 5


class LiveFollowupDesk:
    """One bounded desk per production run; provider errors keep canonical updates."""

    def __init__(self, *, client_factory=init_client, classify=semantic_decision, clock=time.monotonic):
        self.client_factory = client_factory
        self.classify = classify
        self.clock = clock
        self.calls = 0
        self.seconds = 0.0
        self.client = None
        self.model = None
        self.unavailable = False

    def review(self, receipt, parent, composed, prior_body, new_body):
        remaining = MAX_SECONDS - self.seconds
        if self.calls >= MAX_CALLS or remaining < 1:
            return {"action": "review_required", "status": "budget_exhausted"}
        facts = receipt.get("novel_facts") or []
        if max(len(prior_body), len(new_body)) > MAX_BODY_CHARS or sum(map(len, facts)) > MAX_FACT_CHARS:
            return {"action": "review_required", "status": "input_too_large"}
        if self.unavailable:
            return {"action": "review_required", "status": "model_unavailable"}
        started = self.clock()
        try:
            if self.client is None:
                self.client, self.model = self.client_factory()
            self.calls += 1
            return self.classify(self.client, self.model, receipt, parent, composed,
                                 prior_body, new_body, timeout=min(CALL_TIMEOUT, remaining))
        except Exception:
            self.unavailable = True
            return {"action": "review_required", "status": "model_unavailable"}
        finally:
            self.seconds += max(0, self.clock() - started)


def prepare_forward_edition(*, archive, parent, hero, receipt, prior_html, committed_html,
                            committed_parent, draft_html, slug, published_at, desk, render,
                            context_passed, target_authorized, publishable):
    """Return a candidate and final HTML or an explicit canonical fallback.

    This function only acts on a committed predecessor and a fresh, verified
    forward-update receipt supplied by the writer. A body, source or authority
    disagreement is never a second URL. The independent final renderer is
    invoked before anything is written.
    """
    def fallback(reason, verdict=None):
        return None, None, {"status": reason, "verdict": verdict or {}}

    if not all(x is True for x in (context_passed, target_authorized, publishable)):
        return fallback("missing_final_writer_authority")
    if not committed_parent or committed_parent.get("slug") != parent.get("slug"):
        return fallback("not_committed_predecessor")
    if (committed_parent.get("headline") != parent.get("headline")
            or committed_parent.get("publication_id") != parent.get("publication_id")
            or committed_parent.get("first_published") != parent.get("first_published")
            or committed_parent.get("editorial_story_id") != parent.get("editorial_story_id")):
        return fallback("predecessor_revision_changed_in_current_run")
    prior_body, new_body = article_text(prior_html), article_text(draft_html)
    if not prior_body or not new_body or prior_body != article_text(committed_html):
        return fallback("predecessor_body_changed_in_current_run")
    if normalized_text(hero.get("body")) != normalized_text(new_body):
        return fallback("rendered_draft_body_differs")
    parent_slug = parent["slug"]
    source = source_identity(receipt.get("source_url"))
    if not source or source != source_identity(hero.get("source_url")):
        return fallback("missing_exact_source")
    if any(source in source_urls(row) for row in archive):
        return fallback("source_already_published")
    if edition_candidate(archive, parent.get("editorial_story_id"))["slug"] != parent_slug:
        return fallback("predecessor_not_latest_unambiguous_edition")
    # The trial expects two successive versions of the SAME canonical as its
    # input. It is deciding the publication action, not assigning a new URL.
    composed = dict(hero, slug=parent_slug)
    rejected = eligibility(receipt, parent, composed)
    if rejected is not None:
        return fallback(rejected.get("status") or "editorial_eligibility_hold", rejected)
    verdict = desk.review(receipt, parent, composed, prior_body, new_body)
    if verdict.get("action") != "new_article":
        return fallback("canonical_update", verdict)
    try:
        row = prepare_followup(
            archive=archive, parent_slug=parent_slug, composed=composed, receipt=receipt,
            verdict=verdict, previous_body=prior_body, composed_body=new_body,
            slug=slug, published_at=published_at, context_passed=context_passed,
            target_authorized=target_authorized, publishable=publishable,
        )
        page = render(row, parent)
        verified = apply_prepared_followup(archive, row, current_parent_body=prior_body,
                                           rendered_body=article_text(page))[-1]
    except FollowupRejected as exc:
        return fallback(str(exc), verdict)
    # Fail closed on malformed output rather than accepting a redirect or
    # a renderer which still points at the old permalink.
    from bs4 import BeautifulSoup
    parsed = BeautifulSoup(page, "html.parser")
    headline = parsed.select_one("h1.article-headline")
    canonical = parsed.select_one('link[rel="canonical"]')
    if (not headline or normalized_text(headline.get_text()) != normalized_text(verified["headline"])
            or not canonical or canonical.get("href") != f"https://treasurecoast.today/articles/{slug}.html"
            or parsed.select_one('meta[http-equiv="refresh"]')
            or not any(link.get("href") in (f"/articles/{parent_slug}.html", f"https://treasurecoast.today/articles/{parent_slug}.html") for link in parsed.select("a[href]"))):
        return fallback("new_edition_render_identity_mismatch", verdict)
    return verified, page, {"status": "standalone_prepared", "verdict": verdict}


def verify_forward_edition_receipts(root, records, archive):
    """Validate writer claims against actual on-disk pages and archive ownership."""
    from bs4 import BeautifulSoup

    by_slug = {row["slug"]: row for row in archive if isinstance(row, dict) and row.get("slug")}
    verified, seen = {}, set()
    for record in records:
        slug, parent_slug = record.get("new_slug"), record.get("target_slug")
        row, parent = by_slug.get(slug), by_slug.get(parent_slug)
        def require(condition, reason):
            if not condition:
                raise RuntimeError(f"Standalone follow-up {slug}: {reason}")
        require(slug not in seen and parent_slug not in verified, "duplicate transaction")
        require(valid_edition(row) and parent is not None and edition_parent(row, by_slug) is parent,
                "invalid or unbound edition")
        receipt = row["followup_publication_receipt"]
        require(record.get("transaction_id") == receipt["transaction_id"]
                and source_identity(record.get("source_url")) == receipt["source_url"]
                and record.get("updated_headline") == row["headline"], "writer receipt disagreement")
        require(not any(other is not row and receipt["source_url"] in source_urls(other)
                        for other in by_slug.values()), "new source is not exclusively owned")
        for entry, body_hash in ((parent, receipt["prior_body_sha256"]), (row, receipt["composed_body_sha256"])):
            page = (Path(root) / "articles" / (entry["slug"] + ".html")).read_text(encoding="utf-8")
            parsed = BeautifulSoup(page, "html.parser")
            heading = parsed.select_one("h1.article-headline")
            canonical = parsed.select_one('link[rel="canonical"]')
            require(heading is not None and normalized_text(heading.get_text()) == normalized_text(entry["headline"])
                    and canonical is not None and canonical.get("href") == f"https://treasurecoast.today/articles/{entry['slug']}.html"
                    and not parsed.select_one('meta[http-equiv="refresh"]'), "page identity mismatch")
            require(sha(normalized_text(article_text(page))) == body_hash, "editorial body changed")
        require(sha(parent.get("headline")) == receipt["parent_headline_sha256"], "predecessor headline changed")
        verified[parent_slug] = dict(record)
        seen.add(slug)
    return verified


def transition_violations(root, before, after, read_baseline, approved_retirements=()):
    """Independent final push gate, using the trusted Git baseline, not writer claims."""
    old = {r["slug"]: r for r in before if isinstance(r, dict) and r.get("slug")}
    new = {r["slug"]: r for r in after if isinstance(r, dict) and r.get("slug")}
    retired = set(approved_retirements)
    issues, records = [], []
    for slug, row in old.items():
        receipt = row.get("followup_publication_receipt")
        if receipt and slug not in retired and new.get(slug, {}).get("followup_publication_receipt") != receipt:
            issues.append(f"immutable standalone follow-up receipt changed: {slug}")
    for slug, row in new.items():
        if not row.get("followup_publication_receipt"):
            continue
        receipt = row["followup_publication_receipt"]
        parent = edition_parent(row, new)
        if not valid_edition(row) or parent is None:
            issues.append(f"invalid standalone follow-up relationship: {slug}")
            continue
        if slug in old:
            if not old[slug].get("followup_publication_receipt"):
                issues.append(f"existing publication retroactively marked as independent edition: {slug}")
            continue
        parent_slug = parent["slug"]
        previous = old.get(parent_slug)
        if previous is None or sha(previous.get("headline")) != receipt["parent_headline_sha256"]:
            issues.append(f"missing original committed predecessor: {slug}")
            continue
        prior_page = read_baseline(f"articles/{parent_slug}.html")
        if not prior_page or sha(normalized_text(article_text(prior_page))) != receipt["prior_body_sha256"]:
            issues.append(f"standalone follow-up prior body not attested by baseline: {slug}")
        if read_baseline(f"articles/{slug}.html") is not None:
            issues.append(f"standalone follow-up collides with committed page: {slug}")
        if any(receipt["source_url"] in source_urls(r) for r in before):
            issues.append(f"standalone follow-up repeats a committed source: {slug}")
        records.append({"new_slug": slug, "target_slug": parent_slug, "source_url": receipt["source_url"],
                        "updated_headline": row["headline"], "transaction_id": receipt["transaction_id"]})
    try:
        verify_forward_edition_receipts(root, records, after)
        for record in records:
            slug, parent_slug = record["new_slug"], record["target_slug"]
            for filename in ("archive.html", "feed.xml", "sitemap.xml", "news-sitemap.xml"):
                if f"/articles/{slug}.html" not in (Path(root) / filename).read_text(encoding="utf-8"):
                    issues.append(f"standalone follow-up missing from {filename}: {slug}")
            from bs4 import BeautifulSoup
            for left, right in ((slug, parent_slug), (parent_slug, slug)):
                page = BeautifulSoup((Path(root) / "articles" / (left + ".html")).read_text(encoding="utf-8"), "html.parser")
                urls = {f"/articles/{right}.html", f"https://treasurecoast.today/articles/{right}.html"}
                if not any(link.get("href") in urls for link in page.select("a[href]")):
                    issues.append(f"standalone follow-up reciprocal link missing: {left} -> {right}")
    except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
        issues.append(str(exc))
    return issues
