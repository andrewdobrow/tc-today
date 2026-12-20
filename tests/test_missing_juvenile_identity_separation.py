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
