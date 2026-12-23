"""Preserve known, private engine evidence; unknown schemas require review.

This is a *read-only* classification: no permission to edit, upload or ignore
a public reference is granted. Persistent identity, image and cache inputs
remain owned by the engine, not the copy/media approval adapter.
"""
import json
from public_artifact import allowed

# Exact filenames, version fields, required shape and invariant flags.
SCHEMAS = {
    "article-image-overrides.json": ("version", "1.0", {"description": str, "overrides": dict}, {}),
    "article-image-registry.json": ("schema_version", 1, {"storage_provider": str, "articles": dict, "objects": dict}, {}),
    "category-generation-report.json": ("schema_version", 7, {"summary": dict, "categories": list, "policy": dict}, {}),
    "county-membership-authority-report.json": ("schema_version", 1, {"summary": dict, "archive_assessments": list}, {"contract_version": "1.1-source-derived-with-safe-legacy-migration", "passed": True}),
    "editorial-image-rotation.json": ("schema_version", 2, {"story_assignments": dict, "pool_cursors": dict, "pool_last_image": dict}, {}),
    "editorial_observability.json": ("schema_version", 44, {"audit": dict, "engine": dict, "stories": dict}, {"mode": "enforce", "publication_behavior_changed": False, "status": "healthy"}),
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


def recognized_private_reference(path, raw):
    if not path.startswith("data/") or allowed(path):
        return False
    spec = SCHEMAS.get(path[5:])
    if spec is None:
        return False
    try:
        doc = json.loads(raw)
    except (ValueError, UnicodeError, TypeError):
        return False
    if not isinstance(doc, dict):
        return False
    version_key, version, fields, flags = spec
    return (type(doc.get(version_key)) is type(version)
            and doc.get(version_key) == version
            and all(type(doc.get(key)) is kind for key, kind in fields.items())
            and all(type(doc.get(key)) is type(value) and doc.get(key) == value
                    for key, value in flags.items()))
