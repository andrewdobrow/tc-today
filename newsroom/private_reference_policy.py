"""Preserve known, private engine evidence; unknown schemas require review.

This is a *read-only* classification: no permission to edit, upload or ignore
a public reference is granted. Persistent identity, image and cache inputs
remain owned by the engine, not the copy/media approval adapter.
"""
import json
import re
from public_artifact import allowed

# Exact filenames, version fields, required shape and invariant flags.
SCHEMAS = {
    "material-update-publication-invariant.json": ("schema_version", 3, {"selected_canonical_count": int, "waived_canonical_count": int, "partial_waiver_count": int, "expected_canonical_count": int, "applied_canonical_count": int, "missing_canonical_count": int, "stale_headline_count": int, "retained_advanced_headline_count": int, "retained_advanced_headlines": list, "expected": list, "waived": list, "partial_waivers": list, "applied_target_slugs": list, "missing_target_slugs": list, "stale_headlines": list}, {"policy": "every_selected_validated_material_update_must_commit_and_advance_headline_unless_explicitly_source_bound_held", "passed": True}),
    "canonical-hero-freshness-contract.json": ("version", "1.2", {"action": str, "before": dict, "after": dict, "fresh_candidates": list, "same_run_material_update_candidates": list, "full_archive_candidate_pool": dict}, {"passed": True}),
    "cross-source-update-identity.json": ("schema_version", 2, {"summary": dict, "authority_contract": dict, "violations": list, "matches": list}, {"policy": "candidate_retrieval_is_not_canonical_write_authority", "passed": True}),
    "event-identity-authority.json": ("schema_version", 2, {"summary": dict, "authority_contract": dict, "violations": list, "matches": list}, {"policy": "candidate_retrieval_is_not_canonical_write_authority", "passed": True}),
    "editorial_activation.json": ("activation_version", "1.1", {"recommendations": list, "applied_actions": list, "enforcement_allowlist": list, "observe_only_capabilities": list}, {"requested_mode": "enforce", "effective_mode": "enforce", "preflight_passed": True, "kill_switch": False, "circuit_breaker_tripped": False, "current_regression_gate_passed": True}),
    "front-page-hero-selection.json": ("version", "1.11.3.4", {"selection_reason": str, "selected": dict, "candidates": list}, {}),
    "semantic-publication-gate-cache.json": ("schema_version", 1, {"entries": dict}, {"gate_version": "2.0"}),
    "story-suppression-report.json": ("schema_version", 5, {"suppressions_this_run": int, "retained_suppressions": int, "suppressions": list}, {"report_type": "actual_guarded_suppressions_only", "minimum_confidence": 95}),
    "article-image-overrides.json": ("version", "1.0", {"description": str, "overrides": dict}, {}),
    "article-image-registry.json": ("schema_version", 1, {"storage_provider": str, "articles": dict, "objects": dict}, {}),
    "category-generation-report.json": ("schema_version", 7, {"summary": dict, "categories": list, "policy": dict}, {}),
    "county-membership-authority-report.json": ("schema_version", 1, {"summary": dict, "archive_assessments": list}, {"contract_version": "1.1-source-derived-with-safe-legacy-migration", "passed": True}),
    "editorial-image-rotation.json": ("schema_version", 2, {"story_assignments": dict, "pool_cursors": dict, "pool_last_image": dict}, {}),
    "editorial_observability.json": ("schema_version", 44, {"audit": dict, "engine": dict, "stories": dict}, {"mode": "enforce", "status": "healthy"}),
    "event-audit.json": ("schema_version", 6.2, {"decisions": list, "clustering_links": list, "summary": dict}, {"mode": "guarded", "non_destructive": True}),
    "story-shadow-log.json": ("schema_version", 6.2, {"decisions": list, "clustering_links": list, "summary": dict}, {"mode": "guarded", "non_destructive": True}),
    "final-canonical-surface-contract.json": ("schema_version", 1, {"policy": str, "resolved": list, "duplicates": list}, {"passed": True}),
    "final-canonical-surface-dedup.json": ("schema_version", 3, {"policy": str, "hero_rewrites": list, "pre_ranking": dict, "post_selection": dict, "removed_count": int}, {}),
    "homepage-permalink-dedupe.json": ("schema_version", 3, {"policy": str, "hero_rewrites": list, "pre_ranking": dict, "post_selection": dict, "removed_count": int}, {}),
    "generation-cache.json": ("schema_version", 1, {"source_text": dict, "classifications": dict, "categories": dict, "hero_enhancements": dict, "card_enhancements": dict, "cache_integrity_version": str}, {}),
    "homepage-editorial-desk-report.json": ("version", 1, {"candidates": list, "order": list, "reasons": dict, "status": str, "model": str}, {}),
    "homepage-ranking-recommendations.json": ("schema_version", 4, {"recommendations": list, "items": list}, {"mode": "recommend", "publication_behavior_changed": False}),
    "latest-news-rail-contract.json": ("schema_version", 2, {"selected_slugs": list, "expected_slugs": list}, {"passed": True}),
    "semantic-publication-gate.json": ("schema_version", 5, {"decisions": list, "material_updates": list, "policy": dict, "summary": dict}, {"gate_version": "2.0"}),
    "stories.json": ("schema_version", 7.1, {"stories": list, "registry_file": str}, {"mode": "guarded", "archive_immutable": True, "non_destructive": True, "public_urls_changed": False}),
    "story-processed-articles.json": ("schema_version", 5, {"processed": dict}, {}),
    "story-registry.json": ("schema_version", 7.1, {"article_to_story": dict, "stories": list}, {"registry_role": "authoritative-persistent-editorial-memory", "archive_immutable": True, "public_urls_changed": False}),
    "archive-identity-backfill.json": ("version", "1.10.5", {"resolved_records": list, "quarantined_records": list}, {}),
    "custom-post-publication-rebind.json": ("version", "1.12.0", {"rebound": list, "unresolved": list, "identity_contract": str}, {}),
    "forward-publication-identity.json": ("version", "1.7", {"publication_holds": list, "target_conflicts": list, "archive_identity": dict}, {"publication_behavior": "forward_identity_required"}),
    "geographic-navigation-coverage-report.json": ("schema_version", 1, {"covered": list, "violation_rows": list, "policy": str}, {"passed": True}),
    "live-category-canonical-contract.json": ("schema_version", 1, {"violations": list, "resolved": list}, {"passed": True}),
    "live-category-canonical-dedup.json": ("schema_version", 1, {"policy": str, "categories": list}, {}),
    "publication-identity.json": ("identity_version", "1.1", {"archive_identity_backfill": dict, "forward_publication_identity": dict}, {"status": "passed"}),
    "section-editorial-ranking.json": ("schema_version", 1, {"policy": str, "sections": list}, {}),
}


# A healthy enforce-mode report can record actual duplicate suppression. This
# is historical evidence of the existing engine's bounded activation, not
# permission for the CMS to run that engine or mutate the report. A new schema
# or activation action still requires review.
ACTIVATION_EVIDENCE = {
    "suppress_duplicate": {
        "exact_normalized_title_identity",
        "publisher_attribution_title_identity",
        "exact_safe_source_article_identity",
        "guarded_same_story_stage_95",
    },
    "protect_custom_canonical": {"custom_canonical_protection"},
}


def reviewed_observability_activation(doc):
    changed = doc.get("publication_behavior_changed")
    if changed is False:
        # Preserve the existing no-action contract.
        return True
    if changed is not True:
        return False
    a = doc.get("activation")
    if type(a) is not dict:
        return False
    flags = {
        "activation_version": "1.1",
        "requested_mode": "enforce",
        "effective_mode": "enforce",
        "preflight_passed": True,
        "kill_switch": False,
        "circuit_breaker_tripped": False,
        "current_regression_gate_passed": True,
        "publication_behavior_changed": True,
    }
    if any(type(a.get(k)) is not type(v) or a[k] != v for k, v in flags.items()):
        return False
    if a.get("preflight_reasons") != []:
        return False
    count, limit = a.get("applied_action_count"), a.get("maximum_actions_per_run")
    before, after = a.get("placements_before"), a.get("placements_after")
    applied = a.get("applied_actions")
    if (any(type(v) is not int for v in (count, limit, before, after))
            or not 0 < count <= limit <= 8 or not 0 <= after < before
            or before - after != count
            or type(applied) is not list or len(applied) != count):
        return False
    for action in applied:
        if (type(action) is not dict or action.get("enforceable") is not True
                or type(action.get("action")) is not str
                or type(action.get("evidence")) is not str
                or action["evidence"] not in ACTIVATION_EVIDENCE.get(action["action"], ())
                or action.get("placement") not in ("hero", "card")):
            return False
    return True


def reviewed_material_update_report(doc):
    """A passed, source-bound engine report is evidence only, never copy authority."""
    counts={"waived_canonical_count":"waived","partial_waiver_count":"partial_waivers",
            "expected_canonical_count":"expected","applied_canonical_count":"applied_target_slugs",
            "missing_canonical_count":"missing_target_slugs","stale_headline_count":"stale_headlines",
            "retained_advanced_headline_count":"retained_advanced_headlines"}
    if any(doc[count]!=len(doc[key]) for count,key in counts.items()):
        return False
    if (doc["missing_canonical_count"] or doc["stale_headline_count"]
            or doc["selected_canonical_count"]!=doc["waived_canonical_count"]+doc["expected_canonical_count"]
            or doc["partial_waiver_count"]>doc["expected_canonical_count"]):
        return False
    def strings(values):
        return isinstance(values,list) and all(isinstance(v,str) and v for v in values)
    if not strings(doc["applied_target_slugs"]) or len(set(doc["applied_target_slugs"]))!=len(doc["applied_target_slugs"]):
        return False
    expected=doc["expected"];waived=doc["waived"]
    if any(not isinstance(r,dict) or not isinstance(r.get("canonical_slug"),str)
           or not r["canonical_slug"] for r in expected+waived):
        return False
    selected=[r["canonical_slug"] for r in expected+waived]
    if len(set(selected))!=len(selected) or not {r["canonical_slug"] for r in expected}<=set(doc["applied_target_slugs"]):
        return False
    for r in waived:
        chosen=r.get("selected_source_urls");covered=r.get("waived_source_urls");reasons=r.get("reasons")
        if not (strings(chosen) and chosen and strings(covered) and set(chosen)==set(covered)
                and strings(reasons) and reasons):
            return False
    return True


def reviewed_report_invariants(path, doc):
    if path == "data/material-update-publication-invariant.json":
        return reviewed_material_update_report(doc)
    if path == "data/editorial_observability.json":
        return reviewed_observability_activation(doc)
    if path in {"data/cross-source-update-identity.json", "data/event-identity-authority.json"}:
        # These reports explicitly deny standalone retrieval/write authority.
        return (doc.get("violations") == []
                and doc.get("authority_contract") == {
                    "allowed_write_outcome": "same_event_verified",
                    "candidate_outcome": "possible_relationship",
                    "candidate_write_authority": False,
                    "confidence_is_probability": False,
                }
                and doc["authority_contract"].get("candidate_write_authority") is False
                and doc["authority_contract"].get("confidence_is_probability") is False)
    if path == "data/editorial_activation.json":
        if doc.get("publication_behavior_changed") is False:
            return (doc.get("preflight_reasons") == []
                    and type(doc.get("applied_action_count")) is int
                    and doc["applied_action_count"] == 0
                    and doc.get("applied_actions") == [])
        return reviewed_observability_activation({
            "publication_behavior_changed": doc.get("publication_behavior_changed"),
            "activation": doc,
        })
    if path == "data/story-suppression-report.json":
        return (type(doc.get("retained_suppressions")) is int
                and type(doc.get("suppressions_this_run")) is int
                and type(doc.get("suppressions")) is list
                and doc["retained_suppressions"] == len(doc["suppressions"])
                and 0 <= doc["suppressions_this_run"] <= doc["retained_suppressions"])
    return True


# These two unversioned, generated reports have exact output shapes in
# scripts/audience_discovery.py and scripts/build_audience_features.py.
# They contain historical crawlability evidence, not display or write inputs.
DISCOVERY_COUNTS = {"eligible_canonical_articles", "contextual_links"}
DISCOVERY_LISTS = {"no_incoming_article_recommendation", "missing_from_sitemap",
                   "long_headline_review", "description_review"}
AUDIENCE_FIELDS = {
    "city_pages": dict, "archive": dict, "article_search": bool, "news_tip": bool,
    "events": dict, "story_index": int, "discovery_hubs": dict, "articles": dict,
    "preferred_static": dict, "homepage": dict, "navigation": dict, "sitemap": dict,
    "discovery_sitemap": dict, "discovery_audit": dict, "event_lifecycle": dict,
    "assets": dict, "validation": dict,
}


def reviewed_discovery_report(doc):
    if type(doc) is not dict or set(doc) != DISCOVERY_COUNTS | DISCOVERY_LISTS:
        return False
    if any(type(doc[key]) is not int or doc[key] < 0 for key in DISCOVERY_COUNTS):
        return False
    for key in DISCOVERY_LISTS:
        values=doc[key]
        if (type(values) is not list or len(values)>doc["eligible_canonical_articles"]
                or any(type(v) is not str or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,250}",v) for v in values)
                or values!=sorted(set(values))):
            return False
    return True


def reviewed_audience_report(doc):
    if (type(doc) is not dict or set(doc)!=set(AUDIENCE_FIELDS)
            or any(type(doc[key]) is not kind for key,kind in AUDIENCE_FIELDS.items())
            or doc["article_search"] is not True or doc["news_tip"] is not True
            or doc["story_index"]<0):
        return False
    validation=doc["validation"]
    lifecycle=doc["event_lifecycle"]
    if (set(validation)!={"checked_articles","failures"}
            or type(validation["checked_articles"]) is not int or validation["checked_articles"]<0
            or type(validation["failures"]) is not int or validation["failures"]!=0
            or type(lifecycle.get("failures")) is not int or lifecycle["failures"]!=0):
        return False
    return reviewed_discovery_report(doc["discovery_audit"])


def recognized_private_reference(path, raw):
    if not path.startswith("data/") or allowed(path):
        return False
    spec = SCHEMAS.get(path[5:])
    report = {"data/discovery-audit.json": reviewed_discovery_report,
              "data/audience-features-report.json": reviewed_audience_report}.get(path)
    if spec is None and report is None:
        return False
    try:
        doc = json.loads(raw)
    except (ValueError, UnicodeError, TypeError):
        return False
    if not isinstance(doc, dict):
        return False
    if report is not None:
        return report(doc)
    version_key, version, fields, flags = spec
    return (type(doc.get(version_key)) is type(version)
            and doc.get(version_key) == version
            and all(type(doc.get(key)) is kind for key, kind in fields.items())
            and all(type(doc.get(key)) is type(value) and doc.get(key) == value
                    for key, value in flags.items())
            and reviewed_report_invariants(path, doc))
