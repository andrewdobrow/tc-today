from __future__ import annotations

import importlib
import json
import os
import sys
import types
from datetime import datetime, timezone
from email.utils import format_datetime

import pytest


def _load_generate():
    if "feedparser" not in sys.modules:
        feedparser = types.ModuleType("feedparser")
        feedparser.parse = lambda *args, **kwargs: types.SimpleNamespace(entries=[])
        sys.modules["feedparser"] = feedparser
    if "anthropic" not in sys.modules:
        anthropic = types.ModuleType("anthropic")

        class _Anthropic:
            def __init__(self, *args, **kwargs):
                self.messages = types.SimpleNamespace(
                    create=lambda **kwargs: (_ for _ in ()).throw(
                        RuntimeError("unexpected model call")
                    )
                )

        anthropic.Anthropic = _Anthropic
        sys.modules["anthropic"] = anthropic
    os.environ.setdefault("ANTHROPIC_API_KEY", "offline-test-key")
    return importlib.import_module("scripts.generate")


CANONICAL = {
    "slug": "2026-07-25-3-arrested-in-death-of-3-month-old-in-st-lucie-county",
    "headline": (
        "3 arrested in death of 3-month-old in St. Lucie County from "
        "dehydration and malnutrition"
    ),
    "teaser": (
        "Three caregivers were arrested nearly a year after a 3-month-old boy "
        "died in Fort Pierce from dehydration and malnutrition."
    ),
    "body": (
        "Three people were arrested nearly a year after a 3-month-old boy died "
        "in Fort Pierce. The medical examiner ruled the death a homicide caused "
        "by dehydration and malnutrition.\n\n"
        "Nicole Maxwell, Robert Maxwell and Vikki Koon were charged with "
        "aggravated manslaughter of a child and aggravated child abuse."
    ),
    "date": "2026-07-25",
    "first_published": "Fri, 24 Jul 2026 21:09:00 -0400",
    "editorial_story_id": "story_001234",
    "legacy_identity_status": "identified",
    "ranking_eligible": True,
}

SOURCE_TITLE = (
    "Neighbor on Silverstream Circle says community worried about child before "
    "Fort Pierce baby death"
)
SOURCE_TEXT = (
    "A neighbor on Silverstream Circle said people in the community had worried "
    "about the child before the case became public. The neighbor described prior "
    "concerns about conditions around the home and the children who lived there."
)

BAD_LEAD = (
    "A neighbor on Silverstream Circle said the community had worried about the "
    "child before the case drew public attention and described concerns around "
    "the Fort Pierce home."
)
GOOD_LEAD = (
    "After a 3-month-old Fort Pierce boy died from dehydration and malnutrition "
    "and three caregivers were arrested, a Silverstream Circle neighbor said "
    "residents had worried about the child before the case became public."
)


def _source():
    return {
        "title": SOURCE_TITLE,
        "article_text": SOURCE_TEXT,
        "summary": SOURCE_TEXT,
        "published": format_datetime(datetime.now(timezone.utc)),
        "source_quality": "full",
        "source_type": "full_source",
        "hero_eligible": "yes",
        "category_match_score": 99,
        "link": "https://example.com/silverstream-neighbor-update",
        "image_url": "https://example.com/photo.jpg",
        "feed_url": "https://example.com/rss",
        "editorial_story_id": "story_001234",
        "_editorial_story_id": "story_001234",
        "_editorial_route": "generate_new",
        "_editorial_relationship": "new_story",
    }


class _Response:
    def __init__(self, text):
        self.content = [types.SimpleNamespace(text=text)]


class _Messages:
    def __init__(self, text):
        self.text = text
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return _Response(self.text)


class _Client:
    def __init__(self, text):
        self.messages = _Messages(text)


def _payload(body):
    return json.dumps({
        "hero": {
            "headline": (
                "Silverstream Circle neighbor says community worried before "
                "Fort Pierce infant death"
            ),
            "body": body + "\n\nThe neighbor described concerns around the home.",
            "urgency_score": 6,
            "published": format_datetime(datetime.now(timezone.utc)),
            "source_index": 1,
        },
        "cards": [],
    })


def test_existing_story_id_does_not_attach_update_context_without_independent_proof():
    generate = _load_generate()
    source = _source()
    identity_index = types.SimpleNamespace(safe_story_ids={"story_001234"})
    ledger = generate._build_canonical_publication_ledger(
        [dict(CANONICAL)], identity_index
    )

    bindings = generate._prepare_story_aware_update_context(
        [source], [dict(CANONICAL)], ledger, identity_index
    )

    assert bindings == []
    assert source.get("story_form") != "update"
    assert source["_canonical_identity_candidate"]["write_authorized"] is False
    assert source["_canonical_identity_candidate"]["proof_type"] == (
        "uncorroborated_persistent_story_id"
    )


def test_neighbor_reaction_lead_fails_without_original_death_and_arrest_context():
    generate = _load_generate()
    source = _source()
    generate._attach_canonical_update_context(source, dict(CANONICAL), "story")
    item = {
        "headline": SOURCE_TITLE,
        "body": BAD_LEAD,
        "story_form": "update",
    }

    diagnostics = generate._update_lead_diagnostics(item, source)

    assert diagnostics["required"] is True
    assert diagnostics["passed"] is False
    assert diagnostics["novelty_anchor"] == "community_reaction"
    assert diagnostics["novelty_present"] is True
    assert diagnostics["baseline_anchor"] == "fatality"
    assert "original_event_context_missing" in diagnostics["missing"]


def test_contextual_neighbor_reaction_lead_passes_first_time_reader_contract():
    generate = _load_generate()
    source = _source()
    generate._attach_canonical_update_context(source, dict(CANONICAL), "story")
    item = {
        "headline": SOURCE_TITLE,
        "body": GOOD_LEAD,
        "story_form": "update",
    }

    diagnostics = generate._update_lead_diagnostics(item, source)

    assert diagnostics["passed"] is True
    assert diagnostics["baseline_present"] is True
    assert diagnostics["novelty_present"] is True
    assert len(diagnostics["baseline_context_hits"]) >= 2


def test_category_prompt_receives_original_story_and_current_update_separately(monkeypatch):
    generate = _load_generate()
    source = _source()
    generate._attach_canonical_update_context(source, dict(CANONICAL), "story")
    fake = _Client(_payload(GOOD_LEAD))
    monkeypatch.setattr(generate, "client", fake)
    monkeypatch.setattr(generate, "load_archive", lambda *args, **kwargs: [])
    monkeypatch.setattr(generate, "ASSIGNMENT_EDITOR_LIVE_ENABLED", False)

    data = generate.generate_category_content("crime", "Crime & Safety", [source])

    prompt = fake.messages.calls[0]["messages"][0]["content"]
    assert "[story_form:update]" in prompt
    assert "ORIGINAL PUBLISHED STORY:" in prompt
    assert CANONICAL["headline"] in prompt
    assert "CURRENT UPDATE SOURCE:" in prompt
    assert data["hero"]["_canonical_context_slug"] == CANONICAL["slug"]


def test_write_barrier_rejects_contextless_replacement_even_when_registry_called_it_new():
    generate = _load_generate()
    item = _source()
    item.update({
        "headline": SOURCE_TITLE,
        "source_headline": SOURCE_TITLE,
        "body": BAD_LEAD,
        "story_form": "update",
    })

    diagnostics = generate._update_replacement_diagnostics(item, dict(CANONICAL))

    assert diagnostics["passed"] is False
    assert "original_event_context_missing" in diagnostics["missing"]


def test_write_barrier_accepts_contextual_replacement():
    generate = _load_generate()
    item = _source()
    item.update({
        "headline": SOURCE_TITLE,
        "source_headline": SOURCE_TITLE,
        "body": GOOD_LEAD,
        "story_form": "update",
    })

    diagnostics = generate._update_replacement_diagnostics(item, dict(CANONICAL))

    assert diagnostics["passed"] is True


def test_spillway_recovery_is_missing_person_update_not_infrastructure():
    generate = _load_generate()
    canonical = {
        "slug": "2026-12-07-search-continues-for-boy-pulled-into-drainage-system-near-rosarita-road-in-st-lu",
        "headline": "Search continues for boy pulled into drainage system near Rosarita Road in St. Lucie County",
        "body": "Deputies are searching for a 14-year-old boy pulled into the drainage system while fishing Sunday.",
    }
    decision = {"novel_facts": ["Authorities recovered a body Monday; identification was pending."]}
    item = {
        "headline": "Body recovered after search for boy swept into St. Lucie County spillway",
        "source_headline": "Body recovered after search for boy swept into St. Lucie County spillway",
        "body": "Authorities recovered a body Monday afternoon after a nearly 24-hour search for a boy swept into the Rosarita spillway in St. Lucie County while fishing Sunday. Formal identification remained pending.",
        "_semantic_material_update_decision": decision,
    }
    diagnostics = generate._update_replacement_diagnostics(item, canonical)
    assert diagnostics["baseline_anchor"] == "missing_person"
    assert diagnostics["passed"] is True

    # A geographically matching but contextless recovery still cannot overwrite.
    item["body"] = "Authorities recovered a body Monday afternoon near Rosarita Road in St. Lucie County. Officials said identification remained pending following the recovery operation."
    diagnostics = generate._update_replacement_diagnostics(item, canonical)
    assert diagnostics["passed"] is False
    assert "original_event_context_missing" in diagnostics["missing"]
