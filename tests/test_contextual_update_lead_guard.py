from __future__ import annotations

import importlib
import json
import os
import sys
import types
from datetime import datetime, timezone
from email.utils import format_datetime

import pytest


def _load_generate_module():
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


class _Response:
    def __init__(self, text: str):
        self.content = [types.SimpleNamespace(text=text)]


class _Messages:
    def __init__(self, text: str):
        self.text = text
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return _Response(self.text)


class _Client:
    def __init__(self, text: str):
        self.messages = _Messages(text)


SOURCE_TITLE = (
    "Investigators reveal horrific home conditions in Fort Pierce baby death "
    "case; arrests made - WPEC"
)
SOURCE_URL = (
    "https://cbs12.com/news/local/investigators-reveal-horrific-home-conditions-"
    "in-fort-pierce-baby-death-case-arrests-made-three-month-old-3-mobile-"
    "july-27-2026"
)
SOURCE_TEXT = (
    "The St. Lucie County Sheriff's Office is sharing new details about the "
    "investigation into the death of a three-month-old boy in Fort Pierce, "
    "including why it took nearly a year to make arrests and the conditions "
    "investigators say they found inside the mobile home where the child lived. "
    "The infant's mother, Nicole Maxwell, her father Robert Maxwell, and his "
    "girlfriend Vikki Koon were arrested and charged with aggravated manslaughter "
    "and child abuse. Investigators say the baby died from dehydration and "
    "malnutrition last August, and the medical examiner later ruled the death a "
    "homicide. Detective Jennifer Diaz said the home was extremely hot, had a bug "
    "infestation and lacked food."
)
BAD_BODY = (
    "Detective Jennifer Diaz of the St. Lucie County Sheriff's Office described "
    "the mobile home in the 800 block of Silverstream Circle in Fort Pierce as "
    "mostly uninhabitable. The house was extremely hot, there was a bug "
    "infestation in the home, a lack of food, and the home was unsafe for walking."
    "\n\nDiaz said it took nearly a year for charges to be brought against the caregivers."
)
GOOD_BODY = (
    "Nearly a year after a 3-month-old boy died from dehydration and malnutrition "
    "in a Fort Pierce mobile home, St. Lucie County investigators are revealing "
    "new details about the conditions inside the residence and why three caregivers "
    "were not arrested until this month."
    "\n\nDetective Jennifer Diaz said the home was extremely hot, infested with bugs and "
    "unsafe to walk through."
)


def _source(title: str = SOURCE_TITLE):
    return {
        "title": title,
        "summary": SOURCE_TEXT,
        "article_text": SOURCE_TEXT,
        "published": format_datetime(datetime.now(timezone.utc)),
        "source_quality": "full",
        "source_type": "full_source",
        "hero_eligible": "yes",
        "category_match_score": 99,
        "link": SOURCE_URL,
        "image_url": "https://example.com/story-photo.jpg",
        "feed_url": "https://example.com/rss",
    }


def _generated_payload(body: str):
    return json.dumps(
        {
            "hero": {
                "headline": (
                    "St. Lucie detective describes conditions in Fort Pierce "
                    "mobile home where infant died"
                ),
                "body": body,
                "urgency_score": 8,
                "published": format_datetime(datetime.now(timezone.utc)),
                "source_index": 1,
            },
            "cards": [],
        }
    )


def test_exact_fort_pierce_source_is_classified_as_update():
    generate = _load_generate_module()
    assert generate._source_story_form(_source()) == "update"


def test_exact_live_article_lead_fails_original_event_context():
    generate = _load_generate_module()
    item = {
        "headline": (
            "St. Lucie detective describes conditions in Fort Pierce mobile home "
            "where infant died"
        ),
        "source_title": SOURCE_TITLE,
        "article_text": SOURCE_TEXT,
        "story_form": "update",
        "body": BAD_BODY,
    }

    diagnostics = generate._update_lead_diagnostics(item, item)

    assert diagnostics["required"] is True
    assert diagnostics["passed"] is False
    assert diagnostics["baseline_anchor"] == "fatality"
    assert diagnostics["baseline_present"] is False
    assert diagnostics["novelty_present"] is True
    assert "original_event_context_missing" in diagnostics["missing"]


def test_contextual_lead_states_original_incident_and_update():
    generate = _load_generate_module()
    item = {
        "headline": (
            "St. Lucie detective describes conditions in Fort Pierce mobile home "
            "where infant died"
        ),
        "source_title": SOURCE_TITLE,
        "article_text": SOURCE_TEXT,
        "story_form": "update",
        "body": GOOD_BODY,
    }

    diagnostics = generate._update_lead_diagnostics(item, item)

    assert diagnostics["required"] is True
    assert diagnostics["passed"] is True
    assert diagnostics["baseline_present"] is True
    assert diagnostics["novelty_present"] is True


def test_generation_prompt_marks_update_and_requires_self_contained_lead(monkeypatch):
    generate = _load_generate_module()
    fake = _Client(_generated_payload(GOOD_BODY))
    monkeypatch.setattr(generate, "client", fake)
    monkeypatch.setattr(generate, "load_archive", lambda *args, **kwargs: [])
    monkeypatch.setattr(generate, "ASSIGNMENT_EDITOR_LIVE_ENABLED", False)

    data = generate.generate_category_content("crime", "Crime & Safety", [_source()])

    prompt = fake.messages.calls[0]["messages"][0]["content"]
    assert "[story_form:update]" in prompt
    assert "the FIRST paragraph must explicitly state BOTH" in prompt
    assert "The lead must make sense without the headline" in prompt
    assert data["hero"]["story_form"] == "update"
    assert data["hero"]["headline"].startswith("St. Lucie detective")


def test_contextless_update_hero_triggers_fail_closed_retry_signal(monkeypatch):
    generate = _load_generate_module()
    fake = _Client(_generated_payload(BAD_BODY))
    monkeypatch.setattr(generate, "client", fake)
    monkeypatch.setattr(generate, "load_archive", lambda *args, **kwargs: [])
    monkeypatch.setattr(generate, "ASSIGNMENT_EDITOR_LIVE_ENABLED", False)

    with pytest.raises(generate.ContextualUpdateLeadError, match="original_event_context_missing"):
        generate.generate_category_content("crime", "Crime & Safety", [_source()])


def test_error_code_is_specific_to_contextless_update_lead():
    generate = _load_generate_module()
    exc = generate.ContextualUpdateLeadError("Contextless update lead for hero")
    assert generate._category_generation_error_code(exc) == "contextless_update_lead"


def test_homepage_guard_suppresses_existing_bad_generated_article():
    generate = _load_generate_module()
    bad = {
        "headline": (
            "St. Lucie detective describes conditions in Fort Pierce mobile home "
            "where infant died"
        ),
        "body": BAD_BODY,
        "teaser": BAD_BODY,
        "category_key": "crime",
        "slug": (
            "2026-07-28-st-lucie-detective-describes-conditions-in-fort-pierce-"
            "mobile-home-where-infant"
        ),
    }
    ordinary = {
        "headline": "Fort Pierce police arrest two after traffic stop",
        "body": "Fort Pierce police arrested two people Tuesday after a traffic stop.",
        "category_key": "crime",
    }

    kept, rejected = generate._filter_contextless_update_live_placements([bad, ordinary])

    assert kept == [ordinary]
    assert len(rejected) == 1
    assert rejected[0]["reason"] == "contextless_update_lead"
    assert rejected[0]["baseline_anchor"] == "fatality"


def test_custom_article_is_never_suppressed_by_update_lead_guard():
    generate = _load_generate_module()
    custom = {
        "headline": (
            "St. Lucie detective describes conditions in Fort Pierce mobile home "
            "where infant died"
        ),
        "body": BAD_BODY,
        "is_custom": True,
        "authoritative_custom": True,
    }

    kept, rejected = generate._filter_contextless_update_live_placements([custom])

    assert kept == [custom]
    assert rejected == []


def test_category_cache_version_is_scoped_to_article_prompt_change():
    generate = _load_generate_module()
    assert generate.GENERATION_PROMPT_VERSION == "v1.9.4-incremental-generation-1"
    assert generate.CATEGORY_GENERATION_PROMPT_VERSION == "v1.13.9.87-narrative-cohesion-fact-preservation-structure-judgment-headline-desk-editorial-judgment"


def test_standard_archive_entry_does_not_read_article_body(monkeypatch):
    generate = _load_generate_module()
    monkeypatch.setattr(
        generate,
        "_archive_article_body",
        lambda entry: (_ for _ in ()).throw(AssertionError("standard story should not read HTML")),
    )
    entry = {
        "headline": "Fort Pierce police arrest two after traffic stop",
        "slug": "ordinary-story",
    }

    assert generate._archive_entry_has_contextless_update_lead(entry) is False


def test_budgeted_generation_retries_contextless_update_hero(monkeypatch):
    generate = _load_generate_module()
    calls = []

    def fake_generate(*args, **kwargs):
        calls.append(kwargs["request_timeout_seconds"])
        if len(calls) == 1:
            raise generate.ContextualUpdateLeadError(
                "Contextless update lead for hero: original_event_context_missing"
            )
        return {
            "hero": {"headline": "Corrected update", "body": GOOD_BODY},
            "cards": [],
            "_contextual_update_lead_rejections": [],
        }

    monkeypatch.setattr(generate, "generate_category_content", fake_generate)
    monkeypatch.setattr(generate, "CATEGORY_GENERATION_BUDGET_SECONDS", 30.0)
    monkeypatch.setattr(generate, "CATEGORY_MODEL_CALL_TIMEOUT_SECONDS", 20.0)
    monkeypatch.setattr(generate, "CATEGORY_GENERATION_MIN_RETRY_SECONDS", 1.0)

    data, diagnostics = generate._run_category_generation_with_budget(
        "crime", "Crime & Safety", [_source()]
    )

    assert data["hero"]["headline"] == "Corrected update"
    assert diagnostics["status"] == "success"
    assert diagnostics["attempt_count"] == 2
    assert diagnostics["attempts"][0]["result"] == "contextless_update_lead"
    assert diagnostics["attempts"][1]["result"] == "success"


def test_category_generation_report_counts_contextual_lead_rejections():
    generate = _load_generate_module()
    report = generate._build_category_generation_report(
        [
            {
                "category_key": "crime",
                "status": "generated_live",
                "attempt_count": 2,
                "model_elapsed_seconds": 12.0,
                "archive_recovery_requested": False,
                "contextual_update_lead_rejection_count": 1,
            }
        ]
    )

    assert report["summary"]["contextual_update_lead_rejection_count"] == 1


def test_release_version_and_report_schema_are_bumped():
    generate = _load_generate_module()
    observability = importlib.import_module("tct_engine.observability")

    assert generate.CATEGORY_GENERATION_REPORT_SCHEMA_VERSION == 7
    version = tuple(int(part) for part in observability.ENGINE_VERSION.split("."))
    assert version >= (1, 11, 8, 4)
    assert observability.OBSERVABILITY_SCHEMA_VERSION >= 17


def test_semantic_material_update_accepts_paraphrased_quantified_new_development():
    """Waste Pro regression: validated novel facts must outrank headline wording."""
    generate = _load_generate_module()
    canonical = {
        "slug": "2026-08-29-port-st-lucie-homeowners-to-receive-credits-on-solid-waste-bills-from-24-million",
        "headline": "Port St. Lucie homeowners to receive credits on solid waste bills from $24 million Waste Pro settlement",
        "body": (
            "Port St. Lucie reached a $24 million settlement with former trash hauler Waste Pro "
            "after a dispute over missed pickups. The city said residents would receive credits."
        ),
    }
    novel_facts = [
        "Specific credit amounts: $364 for 57,000 long-term homeowners, $64 for 38,000 other eligible properties",
        "95,000 total eligible properties",
        "Credits appearing on property tax bills (not just solid waste bills)",
        "City Council voted in June to use tax credits instead of checks",
    ]
    item = {
        "headline": "Port St. Lucie homeowners receiving Waste Pro settlement credits on property tax bills",
        "source_headline": "Port St. Lucie homeowners are getting a notice in the mail about their Waste Pro credit - WPEC",
        "body": (
            "Port St. Lucie homeowners are finding flyers in their mailboxes explaining how the city's "
            "$24 million settlement with Waste Pro will appear as credits on their property tax bills. "
            "The settlement money is being distributed over 95,000 eligible properties following the "
            "city's lawsuit against its former trash hauler for two years of unreliable service and missed pickups.\n\n"
            "About 57,000 longtime homeowners will receive an estimated $364 credit, while roughly "
            "38,000 other eligible properties will receive about $64.\n\n"
            "The City Council voted in June to return the settlement through tax credits rather than checks."
        ),
        "_editorial_new_facts": novel_facts,
        "_semantic_material_update_decision": {
            "status": "validated",
            "action": "update_existing_canonical",
            "material_new_update": True,
            "novel_facts": novel_facts,
        },
    }

    diagnostics = generate._update_replacement_diagnostics(item, canonical)

    assert diagnostics["passed"] is True
    assert diagnostics["novelty_anchor"] == "semantic_gate_novel_fact"
    assert diagnostics["novelty_present"] is True
    assert "95000" in diagnostics["semantic_novel_fact_hits"]
    assert "new_development_missing" not in diagnostics["missing"]


@pytest.mark.parametrize("lead", [
    "A $30,500 bond was set for the man accused of entering a Fort Pierce home and lying beside a sleeping child on Dec. 23.",
    "A $30,500 bond was set for the man accused in a Fort Pierce break-in in which he allegedly lay beside a sleeping child.",
    "A $30,500 bond was set for a man who police say broke into a Fort Pierce home and lay beside a sleeping child.",
])
def test_fort_pierce_burglary_bond_update_accepts_grounded_original_event_paraphrase(lead):
    generate = _load_generate_module()
    canonical = {
        "slug": "fort-pierce-burglary-original",
        "headline": "Man arrested in Fort Pierce burglary, accused of lying beside sleeping child",
        "body": "Police said a man entered a home in Fort Pierce on Dec. 23 and lay beside a sleeping child.",
    }
    item = {
        "headline": "Bond set at $30,500 for man accused in Fort Pierce break-in",
        "body": lead,
        "source_headline": "Fort Pierce police: Suspect broke in and got into bed",
        "_semantic_material_update_decision": {
            "status": "validated", "action": "update_existing_canonical", "material_new_update": True,
            "novel_facts": ["The incoming report states that the man's bond is set at $30,500."],
        },
    }
    diagnostics = generate._update_replacement_diagnostics(item, canonical)
    assert diagnostics["passed"], diagnostics
    assert diagnostics["baseline_equivalent"] == "burglary_paraphrase"
    assert diagnostics["baseline_details_present"]
    assert diagnostics["novelty_present"]


def test_burglary_equivalence_never_waives_original_details_or_new_development():
    generate = _load_generate_module()
    canonical = {
        "slug": "fort-pierce-burglary-original",
        "headline": "Man arrested in Fort Pierce burglary, accused of lying beside sleeping child",
        "body": "Police reported the man entered a Fort Pierce home on Dec. 23 and lay beside a sleeping child.",
    }
    source = {
        "headline": "Bond set at $30,500 for accused man",
        "source_headline": "New bond information in Fort Pierce burglary",
        "_semantic_material_update_decision": {"novel_facts": ["Bond set at $30,500."]},
    }
    leads = [
        ("A $30,500 bond was set for the man accused of lying beside a sleeping child in Fort Pierce, according to the latest report.",
         "original_event_context_missing"),
        ("A $30,500 bond was set in connection with a break-in reported elsewhere last week, according to an updated statement issued today.",
         "original_event_details_missing"),
        ("The man accused of entering a Fort Pierce home and lying beside a sleeping child on Dec. 23 appeared before a judge this week.",
         "new_development_missing"),
        ("A $30,500 bond was set for a man accused of entering a contest in Fort Pierce, where a child was sleeping beside a relative.",
         "original_event_context_missing"),
    ]
    for lead, missing in leads:
        diag = generate._update_replacement_diagnostics(dict(source, body=lead), canonical)
        assert not diag["passed"], diag
        assert missing in diag["missing"], diag

    # The paraphrase is scoped to a burglary baseline, not another criminal case.
    unrelated = dict(canonical, headline="Man arrested in Fort Pierce fraud case")
    diag = generate._update_replacement_diagnostics(
        dict(source, body="A $30,500 bond was set for the man accused of entering a Fort Pierce home and lying beside a sleeping child."),
        unrelated,
    )
    assert not diag["passed"]
    assert "original_event_context_missing" in diag["missing"]
