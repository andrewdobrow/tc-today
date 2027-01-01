"""Prepare an independent edition from an already validated forward update.

This is a publication transaction contract, not a source classifier or an
alternative article writer. Callers provide the exact approved copy, render it
using the normal page writer, and commit the resulting archive row with all
surfaces. A plan is intentionally side-effect free. No historical replay may
be applied to the live site.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from datetime import datetime, timezone
from email.utils import format_datetime, parsedate_to_datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

VERSION = 1
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]*$")
DIGEST = re.compile(r"^[0-9a-f]{64}$")
MIN_CONFIDENCE = 0.85
RELATIONSHIP = "independent_followup"
# Only content/presentation properties. Never copy the predecessor's identity,
# source history, timestamps, overrides, custom/sponsor authority or update receipts.
COPY_FIELDS = (
    "headline", "teaser", "body", "category_key", "category_label",
    "category_keys", "county_keys", "urgency_score", "is_breaking",
    "image_url", "source_image_url", "hosted_image_url", "image_credit",
    "image_source", "is_fallback_image", "image_storage_provider",
    "image_storage_key", "image_sha256", "article_image_mirror_status",
    "feed_url", "article_word_count", "article_paragraph_count",
    "event_identity", "incident_anchor_key", "editorial_event_key",
)


class FollowupRejected(ValueError):
    """The existing canonical-update route remains the default."""


def _reject(reason):
    raise FollowupRejected(reason)


def sha(value):
    return hashlib.sha256(str(value or "").encode("utf-8")).hexdigest()


def publication_id(slug):
    return "publication:" + sha(slug)[:24]


def normalized_text(text):
    return " ".join(str(text or "").split())


def source_identity(value):
    try:
        parts = urlsplit(str(value or "").strip())
        host = (parts.hostname or "").lower()
        if (parts.scheme.lower() not in ("http", "https") or not host
                or parts.username or parts.password or not parts.path.strip("/")
                or host == "treasurecoast.today" or host.endswith(".treasurecoast.today")):
            return ""
        query = sorted((key, val) for key, val in parse_qsl(parts.query, keep_blank_values=True)
                       if not key.lower().startswith("utm_") and key.lower() not in {"gclid", "fbclid", "oc"})
        return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), urlencode(query), ""))
    except ValueError:
        return ""


def source_urls(row):
    values = [row.get(key) for key in ("source_url", "original_url", "latest_source_url")]
    values += [r.get("source_url") for r in (row.get("source_history") or []) if isinstance(r, dict)]
    return {url for value in values if (url := source_identity(value))}


def _ordinary(row):
    return not any(row.get(k) for k in (
        "is_custom", "authoritative_custom", "is_weather_alert", "sponsored",
        "is_sponsored", "retired_custom", "exclude_from_live_recovery",
        "identity_quarantine_persistent", "identity_quarantine_reason",
    )) and not re.search(
        r"\b(?:missing (?:child|person|teen|man|woman)|amber alert|silver alert|"
        r"found safe|evacuat(?:e|ion)|public safety alert|(?:tornado|hurricane|flood) (?:watch|warning))\b",
        str(row.get("headline") or ""), re.I,
    )


def _fact_fingerprint(facts):
    return sha(json.dumps(sorted({normalized_text(x).casefold() for x in facts}), ensure_ascii=False))


def valid_edition(row):
    """Validate immutable edition identity, not later editable article content.

    A bare independent_followup marker is not a receipt. This validator is only
    for rows produced by the transaction; archive ownership and source replay
    are independently checked before creating one.
    """
    if not isinstance(row, dict):
        return False
    receipt = row.get("followup_publication_receipt")
    if not isinstance(receipt, dict):
        return False
    slug = str(row.get("slug") or "")
    parent = str(receipt.get("parent_slug") or "")
    source = source_identity(receipt.get("source_url"))
    return bool(
        receipt.get("version") == VERSION and receipt.get("kind") == RELATIONSHIP
        and SLUG.fullmatch(slug) and SLUG.fullmatch(parent) and slug != parent
        and row.get("publication_relationship") == RELATIONSHIP
        and row.get("related_parent_slug") == parent
        and row.get("related_parent_story_id") == receipt.get("event_story_id")
        and row.get("editorial_story_id") == receipt.get("event_story_id")
        and receipt.get("event_story_id")
        and row.get("canonical_slug") == slug and row.get("publication_id") == publication_id(slug)
        and row.get("canonical_publication_id") == row.get("publication_id") == receipt.get("publication_id")
        and receipt.get("parent_publication_id") and receipt.get("parent_publication_id") != row.get("publication_id")
        and source and source == receipt.get("source_url")
        and source in source_urls(row)
        and row.get("first_published") == receipt.get("first_published")
        and row.get("canonical_first_published_at") == receipt.get("first_published")
        and receipt.get("decision") == "new_article"
        and type(receipt.get("confidence")) in (int, float)
        and MIN_CONFIDENCE <= receipt["confidence"] <= 1
        and isinstance(receipt.get("verified_fact_indices"), list)
        and bool(receipt["verified_fact_indices"])
        and all(type(i) is int and i > 0 for i in receipt["verified_fact_indices"])
        and all(DIGEST.fullmatch(str(receipt.get(key) or "")) for key in (
            "prior_body_sha256", "composed_body_sha256", "novel_fact_sha256", "parent_headline_sha256", "transaction_id"))
        and receipt.get("prior_body_sha256") != receipt.get("composed_body_sha256")
        and receipt.get("transaction_id") == sha("\n".join((parent, source, receipt["novel_fact_sha256"])))
    )


def edition_parent(row, archive_by_slug):
    if not valid_edition(row):
        return None
    receipt = row["followup_publication_receipt"]
    parent = archive_by_slug.get(receipt["parent_slug"])
    if not isinstance(parent, dict):
        return None
    if (parent.get("publication_id") or publication_id(parent.get("slug"))) != receipt["parent_publication_id"]:
        return None
    if parent.get("editorial_story_id") != receipt["event_story_id"]:
        return None
    if source_urls(parent) & source_urls(row):
        # Source ownership is still exclusive; relation metadata cannot allow a
        # duplicate source to become a separate publication.
        return None
    return parent


def edition_pair(left, right):
    """A validated direct relationship, not a shared story-ID shortcut."""
    if not isinstance(left, dict) or not isinstance(right, dict):
        return False
    left_slug, right_slug = left.get("slug"), right.get("slug")
    if not left_slug or not right_slug or left_slug == right_slug:
        return False
    return (edition_parent(left, {right_slug: right}) is right
            or edition_parent(right, {left_slug: left}) is left)


def edition_family_slugs(archive_by_slug):
    """Only validated parent/child edges give exact-slug projection priority."""
    slugs = set()
    for slug, row in archive_by_slug.items():
        parent = edition_parent(row, archive_by_slug)
        if parent is not None:
            slugs.update((slug, parent["slug"]))
    return slugs



def edition_candidate(archive, event_story_id, source_url=""):
    """Retrieve an edition for later independent materiality/authority checks.

    The exact source belongs to its own edition. For a new source, only an
    unambiguous chain has a latest edition; unresolved branches require review.
    This function never grants an overwrite or a new-permalink authorization.
    """
    family = {r["slug"]: r for r in archive if isinstance(r, dict)
              and r.get("slug") and r.get("editorial_story_id") == event_story_id}
    url = source_identity(source_url)
    owners = [slug for slug, row in family.items() if url and url in source_urls(row)]
    if len(owners) == 1:
        return {"slug": owners[0], "basis": "exact_source_edition", "write_authorized": False}
    if len(owners) > 1 or not family:
        return {"slug": "", "basis": "ambiguous_or_missing_event", "write_authorized": False}
    parents = {}
    for slug, row in family.items():
        if valid_edition(row):
            parent = edition_parent(row, family)
            if parent is None:
                return {"slug": "", "basis": "broken_edition_relationship", "write_authorized": False}
            parents[slug] = parent["slug"]
    roots = set(family) - set(parents)
    leaves = set(family) - set(parents.values())
    if len(roots) != 1 or len(leaves) != 1:
        return {"slug": "", "basis": "ambiguous_edition_chain", "write_authorized": False}
    leaf = next(iter(leaves))
    cursor, visited = leaf, set()
    while cursor not in visited:
        visited.add(cursor)
        if cursor not in parents:
            break
        cursor = parents[cursor]
    if visited != set(family) or cursor not in roots:
        return {"slug": "", "basis": "disconnected_edition_chain", "write_authorized": False}
    return {"slug": leaf, "basis": "latest_verified_edition_candidate", "write_authorized": False}



def superseded_editions(archive, eligible_slugs):
    """Map earlier editions to the latest *eligible* verified descendant.

    Presentation-only: never mutate an archive row, infer a relationship from
    a headline/shared event ID, or demote a story because of an unverified,
    ambiguous, retired or ineligible edition. An unavailable newer edition
    must not make its predecessor disappear from a specific news surface.
    """
    eligible = set(eligible_slugs or ())
    rows = [row for row in archive or () if isinstance(row, dict) and row.get("slug")]
    if not eligible or not any(row.get("followup_publication_receipt") for row in rows):
        return {}
    by_slug = {row["slug"]: row for row in rows}
    if len(by_slug) != len(rows):
        return {}  # Ambiguous archive ownership is not ranking authority.
    events = {row["editorial_story_id"] for row in rows if valid_edition(row)}
    families = {event: [] for event in events}
    for row in rows:
        if row.get("editorial_story_id") in families:
            families[row["editorial_story_id"]].append(row)
    result = {}
    for event, family in families.items():
        if not any(row["slug"] in eligible for row in family):
            continue
        choice = edition_candidate(family, event)
        cursor = by_slug.get(choice["slug"])
        if not valid_edition(cursor):
            continue
        newest = ""
        seen = set()
        while cursor is not None and cursor["slug"] not in seen:
            slug = cursor["slug"]
            seen.add(slug)
            if slug in eligible and cursor.get("canonical_slug", slug) == slug and not any(cursor.get(key) for key in (
                "retired_custom", "exclude_from_live_recovery",
                "identity_quarantine_reason", "identity_quarantine_persistent",
                "is_sponsored", "sponsored",
            )) and cursor.get("ranking_eligible") is not False:
                if newest:
                    result[slug] = newest
                else:
                    newest = slug
            cursor = edition_parent(cursor, by_slug)
    return result


def prepare_followup(*, archive, parent_slug, composed, receipt, verdict, previous_body,
                     composed_body, slug, published_at, context_passed, target_authorized,
                     publishable):
    """Plan a *new* publication, returning a fresh row; never mutate the parent.

    The caller supplies a validated material update, the semantic editorial
    verdict, actual original and final editorial bodies, and the exact writer
    checks. The caller must hold the normal publication transaction/version lock.
    Historical replay callers may only use this against an isolated snapshot.
    """
    if not all(x is True for x in (context_passed, target_authorized, publishable)):
        _reject("missing_writer_authority")
    if not SLUG.fullmatch(str(parent_slug)) or not SLUG.fullmatch(str(slug)) or slug == parent_slug:
        _reject("invalid_publication_identity")
    rows = [row for row in archive if isinstance(row, dict)]
    parents = [row for row in rows if row.get("slug") == parent_slug]
    if len(parents) != 1 or any(row.get("slug") == slug for row in rows):
        _reject("missing_parent_or_slug_collision")
    parent = parents[0]
    if not _ordinary(parent) or not _ordinary(composed):
        _reject("protected_editorial_or_safety_coverage")
    event = str(parent.get("editorial_story_id") or "")
    if not event or receipt.get("target_story_id") != event or receipt.get("target_slug") != parent_slug:
        _reject("material_update_target_mismatch")
    if receipt.get("phase") != "forward_publication" or receipt.get("updated_headline") != composed.get("headline"):
        _reject("not_exact_forward_receipt")
    comp = receipt.get("composition") or {}
    placement = receipt.get("generated_placement") or {}
    prev_hash, composed_hash = sha(normalized_text(previous_body)), sha(normalized_text(composed_body))
    if not normalized_text(previous_body) or not normalized_text(composed_body) or prev_hash == composed_hash:
        _reject("missing_or_unchanged_editorial_body")
    if normalized_text(composed.get("body")) != normalized_text(composed_body):
        _reject("composition_body_mismatch")
    if not (comp.get("status") == "validated" and not comp.get("validation_errors")):
        # Generated-placement receipts must attest to the actual before/after
        # HTML bodies, not merely to a successful assignment.
        if not (placement.get("kind") == "validated_generated_placement"
                and placement.get("version") == 1
                and placement.get("target_slug") == parent_slug
                and placement.get("headline") == composed.get("headline")
                and placement.get("source_url") == receipt.get("source_url")
                and all(placement.get(k) is True for k in ("context_passed", "target_authorized", "publishable", "materiality_validated"))
                and placement.get("before_body_sha256") == prev_hash
                and placement.get("after_body_sha256") == composed_hash):
            _reject("unvalidated_composition")
    if normalized_text(parent.get("headline")) == normalized_text(composed.get("headline")):
        _reject("no_distinct_followup_headline")
    facts = receipt.get("novel_facts")
    indices = verdict.get("novel_fact_indices")
    confidence = verdict.get("confidence")
    if (verdict.get("action") != "new_article" or verdict.get("status") != "evaluated"
            or type(confidence) not in (int, float) or not MIN_CONFIDENCE <= confidence <= 1
            or not isinstance(facts, list) or not facts or not all(isinstance(f, str) and f.strip() for f in facts)
            or not isinstance(indices, list) or not indices
            or any(type(i) is not int or not 1 <= i <= len(facts) for i in indices)
            or len(set(indices)) != len(indices)):
        _reject("no_high_confidence_distinct_development")
    source = source_identity(receipt.get("source_url"))
    if not source or source != source_identity(composed.get("source_url")):
        _reject("missing_exact_update_source")
    if any(source in source_urls(row) for row in rows):
        _reject("source_already_published")
    if edition_candidate(rows, event)["slug"] != parent_slug:
        _reject("parent_is_not_unambiguous_latest_edition")
    fact_hash = _fact_fingerprint(facts)
    if any(valid_edition(row) and row["followup_publication_receipt"]["event_story_id"] == event
           and row["followup_publication_receipt"]["novel_fact_sha256"] == fact_hash for row in rows):
        _reject("development_already_published")
    if not isinstance(published_at, datetime) or published_at.tzinfo is None:
        _reject("invalid_publication_time")
    parent_time = parent.get("canonical_first_published_at") or parent.get("first_published") or parent.get("date")
    try:
        try:
            prior_time = parsedate_to_datetime(str(parent_time))
        except (TypeError, ValueError):
            prior_time = datetime.fromisoformat(str(parent_time).replace("Z", "+00:00"))
        if prior_time.tzinfo is None:
            prior_time = prior_time.replace(tzinfo=ZoneInfo("America/New_York"))
        if published_at <= prior_time:
            _reject("publication_time_not_after_parent")
    except FollowupRejected:
        raise
    except (TypeError, ValueError, OverflowError) as exc:
        raise FollowupRejected("invalid_parent_publication_time") from exc
    eastern = published_at.astimezone(ZoneInfo("America/New_York"))
    timestamp = format_datetime(eastern)
    day = eastern.date().isoformat()
    new_id = publication_id(slug)
    if any(row.get("publication_id") == new_id or row.get("canonical_publication_id") == new_id for row in rows):
        _reject("publication_id_collision")
    parent_id = parent.get("publication_id") or publication_id(parent_slug)
    plan_receipt = {
        "version": VERSION, "kind": RELATIONSHIP, "decision": "new_article",
        "confidence": float(confidence), "parent_slug": parent_slug,
        "parent_publication_id": parent_id, "event_story_id": event,
        "source_url": source, "publication_id": new_id, "first_published": timestamp,
        "prior_body_sha256": prev_hash, "composed_body_sha256": composed_hash,
        "parent_headline_sha256": sha(parent.get("headline")),
        "parent_first_published": parent.get("canonical_first_published_at") or parent.get("first_published") or parent.get("date"),
        "novel_fact_sha256": fact_hash, "verified_fact_indices": list(indices),
        "transaction_id": sha("\n".join((parent_slug, source, fact_hash))),
    }
    row = {key: copy.deepcopy(composed[key]) for key in COPY_FIELDS if key in composed}
    row.update({
        "slug": slug, "canonical_slug": slug, "publication_id": new_id, "canonical_publication_id": new_id,
        "date": day, "lastmod": day, "first_published": timestamp, "canonical_first_published_at": timestamp,
        "canonical_last_material_update_at": "", "permalink_origin_headline": composed["headline"],
        "permalink_origin_date": day, "editorial_story_id": event, "editorial_route": "generate_new",
        "source_url": source, "source_headline": str(receipt.get("source_headline") or ""),
        "publication_relationship": RELATIONSHIP, "related_parent_slug": parent_slug,
        "related_parent_story_id": event, "followup_publication_receipt": plan_receipt,
        "identity_origin": "validated_followup_publication", "legacy_identity_status": "identified",
        "ranking_eligible": True, "is_custom": False, "authoritative_custom": False,
    })
    if not valid_edition(row) or edition_parent(row, {parent_slug: parent}) is None:
        _reject("invalid_edition_receipt")
    return row


def apply_prepared_followup(archive, row, *, current_parent_body, rendered_body):
    """Compare-and-append on the caller's working archive, returning a new list.

    The new page must have been rendered with its own identity and the unchanged
    approved body. The normal publisher owns the final multi-surface commit.
    """
    if not valid_edition(row):
        _reject("invalid_edition_receipt")
    snapshot = {entry.get("slug"): entry for entry in archive if isinstance(entry, dict)}
    receipt = row["followup_publication_receipt"]
    if len(snapshot) != len(archive) or edition_parent(row, snapshot) is None:
        _reject("concurrent_parent_identity_conflict")
    parent = snapshot[receipt["parent_slug"]]
    if (sha(parent.get("headline")) != receipt["parent_headline_sha256"]
            or (parent.get("canonical_first_published_at") or parent.get("first_published") or parent.get("date")) != receipt["parent_first_published"]):
        _reject("concurrent_parent_revision_conflict")
    if edition_candidate(archive, receipt["event_story_id"])["slug"] != receipt["parent_slug"]:
        _reject("concurrent_edition_chain_conflict")
    if sha(normalized_text(current_parent_body)) != receipt["prior_body_sha256"]:
        _reject("concurrent_parent_body_conflict")
    if sha(normalized_text(rendered_body)) != receipt["composed_body_sha256"]:
        _reject("rendered_body_not_approved_copy")
    if row["slug"] in snapshot or any(receipt["source_url"] in source_urls(r) for r in snapshot.values()):
        _reject("concurrent_slug_or_source_conflict")
    if any(valid_edition(r) and (r["followup_publication_receipt"]["transaction_id"] == receipt["transaction_id"]
           or (r["editorial_story_id"] == row["editorial_story_id"]
               and r["followup_publication_receipt"]["novel_fact_sha256"] == receipt["novel_fact_sha256"])) for r in snapshot.values()):
        _reject("concurrent_development_conflict")
    return [*copy.deepcopy(archive), copy.deepcopy(row)]
