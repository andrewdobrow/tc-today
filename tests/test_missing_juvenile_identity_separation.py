"""Regression tests for the December 19, 2026 missing-juvenile false merge.

Fort Pierce police sought 13-year-old AA'Niya Wilson while the separate
11-year-old Port St. Lucie girl Brittney Ariel Miller had already been found.
The publisher's related-story sentence references both children; it is not
evidence that the incidents are the same.
"""
from __future__ import annotations

import importlib
import os
import sys
import types


def _load_generate():
    if "feedparser" not in sys.modules:
        feedparser = types.ModuleType("feedparser")
        feedparser.parse = lambda *args, **kwargs: types.SimpleNamespace(entries=[])
        sys.modules["feedparser"] = feedparser
    if "anthropic" not in sys.modules:
        anthropic = types.ModuleType("anthropic")

        class _Anthropic:
            def __init__(self, *args, **kwargs):
                self.messages = types.SimpleNamespace(create=lambda *args, **kwargs: None)

        anthropic.Anthropic = _Anthropic
        sys.modules["anthropic"] = anthropic
    os.environ.setdefault("ANTHROPIC_API_KEY", "offline-test-key")
    return importlib.import_module("scripts.generate")


def _wilson_report():
    return {
        "headline": "Fort Pierce police search for missing girl, 13 - WPBF",
        "source_headline": "Fort Pierce police search for missing girl, 13 - WPBF",
        "source_url": "https://www.wpbf.com/article/fort-pierce-police-search-missing-girl-13/74750794",
        "article_text": (
            "Fort Pierce police are searching for 13-year-old AA'Niya Wilson, "
            "last seen on North 12th Street. The alert came hours after 11-year-old "
            "Brittney Ariel Miller in Port St. Lucie was found safe after an Amber Alert."
        ),
        "date": "2026-12-19",
        "category_key": "st_lucie",
    }


def _miller_canonical():
    return {
        "slug": "2026-12-19-port-st-lucie-girl-11-found-safe-after-amber-alert",
        "headline": "Port St. Lucie girl, 11, found safe after Amber Alert",
        "source_headline": "Port St. Lucie girl, 11, found safe after Amber Alert",
        "teaser": "Brittney Ariel Miller, 11, was found safe following a search in Port St. Lucie.",
        "body": (
            "Eleven-year-old Brittney Ariel Miller was found safe by St. Lucie "
            "County deputies following a search near Northeast Solida Drive."
        ),
        "source_url": "https://example.com/brittney-miller-found-safe",
        "date": "2026-12-19",
        "category_key": "st_lucie",
        "editorial_story_id": "story_034983",
        "ranking_eligible": True,
        "legacy_identity_status": "identified",
    }


def test_missing_alert_headline_ages_distinguish_two_children():
    g = _load_generate()
    age1, _ = g._cross_source_missing_alert_subject(_wilson_report())
    age2, _ = g._cross_source_missing_alert_subject(_miller_canonical())
    assert (age1, age2) == (13, 11)


def test_generic_publisher_phrase_is_not_named_person():
    g = _load_generate()
    names = g._cross_source_person_names({
        "headline": "The girl was last seen near the school",
        "article_text": "The girl was last seen. Police said the girl was missing.",
    })
    assert "the girl was" not in names
    assert not names


def test_apostrophized_name_is_extracted_without_generic_name_match():
    g = _load_generate()
    names = g._cross_source_person_names({
        "headline": "Missing 13-year-old AA'Niya Wilson in Fort Pierce",
        "article_text": "AA'Niya Wilson was last seen Saturday.",
    })
    assert "aa niya wilson" in names
    assert "the girl was" not in names


def test_fort_pierce_wilson_never_updates_port_st_lucie_miller():
    g = _load_generate()
    report = _wilson_report()
    canonical = _miller_canonical()
    decision = g._cross_source_same_event_evidence(report, canonical)
    assert decision["matched"] is False, decision
    assert decision["write_authorized"] is False
    assert decision["identity_outcome"] == "new_story"
    assert decision["reason"] == "conflicting_missing_person_subject"
    assert decision["evidence_tier"] == "conflict"


def test_conflicting_missing_child_subjects_never_share_canonical_ledger():
    g = _load_generate()
    canonical = _miller_canonical()
    ledger = g._build_canonical_publication_ledger([canonical])
    target, basis, _keys = g._canonical_publication_ledger_target(
        _wilson_report(), ledger
    )
    assert target is None, (target, basis)


def test_matching_subject_age_is_not_automatically_rejected():
    g = _load_generate()
    left = {
        "headline": "Missing 13-year-old AA'Niya Wilson in Fort Pierce",
        "source_headline": "Missing 13-year-old AA'Niya Wilson in Fort Pierce",
    }
    right = {
        "headline": "Fort Pierce police searching for missing girl, 13",
        "source_headline": "Fort Pierce police searching for missing girl, 13",
    }
    assert g._cross_source_missing_alert_subject(left)[0] == 13
    assert g._cross_source_missing_alert_subject(right)[0] == 13


def _spillway_canonical():
    return {
        "slug": "2026-12-07-search-continues-for-boy-pulled-into-drainage-system-near-rosarita-road-in-st-lu",
        "headline": "Body believed to be missing 14-year-old boy recovered at St. Lucie County spillway",
        "source_headline": "Body believed to be missing 14-year-old boy recovered at St. Lucie County spillway",
        "date": "2026-12-07",
        "editorial_story_id": "story_032662",
        "ranking_eligible": True,
        "legacy_identity_status": "identified",
    }


def test_registry_same_event_confidence_cannot_suppress_distinct_missing_child():
    g = _load_generate()
    for incoming in (_wilson_report(), _miller_canonical()):
        incoming.update({
            "_editorial_route": "skip",
            "_editorial_relationship": "same_event",
            "_editorial_relationship_confidence": 1.0,
            "editorial_story_id": "story_032662",
        })
        target, basis = g._published_skip_canonical(incoming, [_spillway_canonical()])
        assert target is None, basis
        kept, suppressed = g._filter_published_skip_candidates([incoming], [_spillway_canonical()])
        assert kept == [incoming]
        assert not suppressed


def test_corrupt_persistent_id_cannot_replace_fresh_direct_hero(tmp_path):
    g = _load_generate()
    old = _spillway_canonical()
    fresh = _miller_canonical()
    fresh["editorial_story_id"] = old["editorial_story_id"]
    index = types.SimpleNamespace(safe_story_ids={old["editorial_story_id"]})
    context = g._build_final_canonical_surface_context(
        [old, fresh], tmp_path, identity_index=index, redirect_map={}
    )
    item = dict(fresh, _archived_slug=fresh["slug"])
    identity = g._final_canonical_surface_identity(
        item, g._canonical_article_permalink(fresh["slug"]), context
    )
    assert identity["canonical_slug"] == fresh["slug"], identity
    assert identity["identity_key"] != "story:story_032662"
    g._apply_final_canonical_surface_identity(item, identity)
    assert item["headline"] == fresh["headline"]
    assert item["_archived_slug"] == fresh["slug"]


def test_registry_cannot_attach_conflicting_alert_to_even_exact_event_key(tmp_path):
    from tct_engine.story_registry import StoryRegistry

    registry = StoryRegistry(tmp_path / "registry.json")
    kwargs = dict(event_key="distinct-person-case-20261219-abc123", facts=("police search",),
                  locations=("St. Lucie County",), event_types=("missing person",))
    older = registry.resolve_article(title=_spillway_canonical()["headline"], **kwargs)
    newer = registry.resolve_article(title=_miller_canonical()["headline"], **kwargs)
    assert older != newer


def test_persisted_contaminated_registry_record_is_not_publication_authority():
    from tct_engine.registry_repair import story_quarantine_reasons

    story = {"canonical_title": _spillway_canonical()["headline"],
             "titles": [_spillway_canonical()["headline"], _miller_canonical()["headline"]],
             "events": [], "timeline": []}
    assert "conflicting_missing_person_subjects" in story_quarantine_reasons(story)


def test_genuine_missing_child_followup_not_rejected_by_subject_guard():
    from tct_engine.missing_person_identity import missing_person_headlines_conflict
    assert not missing_person_headlines_conflict(
        "Missing 11-year-old girl in Port St. Lucie",
        "Port St. Lucie girl, 11, found safe after Amber Alert",
    )



def test_exact_source_backfill_cannot_reassign_distinct_missing_child():
    from tct_engine.publication_identity import build_publication_identity_index

    older = _spillway_canonical()
    newer = _miller_canonical()
    newer["source_url"] = "https://www.wpbf.com/article/brittney-miller-found-safe/74750794"
    # Simulate the corrupted registry having the new source and permalink
    # associated with the old case but no new headline in its title history.
    index = build_publication_identity_index({"stories": {
        older["editorial_story_id"]: {
            "canonical_title": older["headline"],
            "titles": [older["headline"]],
            "sources": [newer["source_url"]],
            "article_slugs": [newer["slug"]],
            "events": [],
        },
    }})
    assert older["editorial_story_id"] in index.safe_story_ids
    assert index.resolve_source(newer) == ""
    assert index.resolve(newer) == ""
    assert index.resolve({"url": "/articles/" + newer["slug"] + ".html",
                          "headline": newer["headline"]}) == ""
    assert index.resolve_source(dict(older, source_url=newer["source_url"])) == older["editorial_story_id"]



def test_registry_repair_does_not_remerge_conflicting_missing_child_records():
    from tct_engine.registry_repair import _duplicate_components, _source_identity_components

    older = _spillway_canonical()
    newer = _miller_canonical()
    # Even an erroneously shared exact event key or URL cannot rejoin the
    # separated identities on the next deterministic registry-repair pass.
    stories = {
        row["editorial_story_id"]: {
            "canonical_title": row["headline"],
            "titles": [row["headline"]],
            "events": ["distinct-person-case-20261219-abc123"],
            "sources": ["https://www.wpbf.com/article/incorrect-shared-source/74750794"],
        } for row in (older, newer)
    }
    assert _duplicate_components(stories) == []
    assert _source_identity_components(stories) == []
