"""Headline desk regression coverage: strong prose without deleting real news."""
import json
from pathlib import Path

import pytest

from tct_engine.headline_desk import (
    HEADLINE_EDITORIAL_STANDARD,
    polish_headline,
    polish_generated_item,
)
from scripts.repair_headline_copyedits import repair


ROOT = Path(__file__).resolve().parents[1]
SLUG = "2026-12-12-man-killed-by-brightline-train-in-vero-beach-police-investigate"
OLD = "Man killed by Brightline train in Vero Beach; police investigate"
NEW = "Man struck and killed by Brightline train in Vero Beach"


@pytest.mark.parametrize("headline,expected", [
    (OLD, "Man killed by Brightline train in Vero Beach"),
    ("Two injured in Fort Pierce vehicle crash; deputies are investigating",
     "Two injured in Fort Pierce vehicle crash"),
    ("Woman dies in Martin County crash; investigation continues",
     "Woman dies in Martin County crash"),
    ("Man killed in Vero Beach train crash; police identify driver",
     "Man killed in Vero Beach train crash; police identify driver"),
    ("Man killed in Vero Beach train crash; police investigate possible sabotage",
     "Man killed in Vero Beach train crash; police investigate possible sabotage"),
    ("Police investigate fatal collision in Vero Beach",
     "Police investigate fatal collision in Vero Beach"),
    ("Former Fort Pierce city manager sentenced to house arrest; adjudication withheld",
     "Former Fort Pierce city manager sentenced to house arrest; adjudication withheld"),
    ("Man reportedly killed by a train in Vero Beach; police investigate",
     "Man reportedly killed by a train in Vero Beach; police investigate"),
    ("Man killed in train crash, police say",
     "Man killed in train crash, police say"),
    ("Was a man killed in the Vero Beach train crash?; police investigate",
     "Was a man killed in the Vero Beach train crash?; police investigate"),
    ("ARC proposes residential home for people with disabilities in Port St. Lucie",
     "ARC proposes residential home for people with disabilities in Port St. Lucie"),
    ("Man struck and killed by Brightline train in Vero Beach",
     "Man struck and killed by Brightline train in Vero Beach"),
])
def test_polish_is_narrow_and_idempotent(headline, expected):
    assert polish_headline(headline) == expected
    assert polish_headline(expected) == expected


@pytest.mark.parametrize("flag", ["is_custom", "authoritative_custom", "_archive_only",
                                  "is_weather_alert", "sponsored", "is_sponsored"])
def test_generated_cleanup_respects_explicit_editorial_authority(flag):
    item = {"headline": OLD, flag: True, "body": "Body unchanged"}
    polish_generated_item(item)
    assert item == {"headline": OLD, flag: True, "body": "Body unchanged"}


def test_generated_cleanup_never_changes_body_or_identity():
    item = {"headline": OLD, "body": "Complete reporting.", "slug": "existing"}
    polish_generated_item(item)
    assert item == {"headline": "Man killed by Brightline train in Vero Beach",
                    "body": "Complete reporting.", "slug": "existing"}


def test_headline_standard_covers_judgment_not_just_length():
    for phrase in ("most consequential verified development", "two or three",
                   "Every word must earn its place", "genuinely consequential",
                   "allegation status", "Do not change a good headline"):
        assert phrase in HEADLINE_EDITORIAL_STANDARD
    generator = (ROOT / "scripts/generate.py").read_text()
    composer = (ROOT / "tct_engine/semantic_material_update.py").read_text()
    assert "LEAD_AND_HEADLINE_INTEGRITY_STANDARD = HEADLINE_EDITORIAL_STANDARD" in generator
    assert "{HEADLINE_EDITORIAL_STANDARD}" in composer
    assert 'headline = polish_headline(_plain(payload.get("headline")))' in composer
    assert "polish_generated_item(_headline_item)" in generator


def test_brightline_copyedit_keeps_permalink_dates_and_body(tmp_path):
    config = json.loads((ROOT / "data/headline-copyedits.json").read_text())
    entry = next(row for row in config["corrections"]
                 if row["slug"] == SLUG and row["from"] == OLD)
    assert entry["to"] == NEW
    # Verify the retained article lead actually supports the stronger phrasing.
    source = (ROOT / "articles" / (SLUG + ".html")).read_text()
    assert "A man was struck and killed by a Brightline train" in source

    (tmp_path / "data").mkdir()
    (tmp_path / "articles").mkdir()
    (tmp_path / "data/headline-copyedits.json").write_text(
        json.dumps({"corrections": [entry]}))
    original = {"slug": SLUG, "headline": OLD, "date": "2026-12-12",
                "body": "A man was struck and killed by a Brightline train."}
    archive = tmp_path / "archive.json"
    archive.write_text(json.dumps([original]))
    page = tmp_path / "articles" / (SLUG + ".html")
    page.write_text(f'<h1>{OLD}</h1><p>{original["body"]}</p>')
    for filename in ("story-index.json", "top-news-app-feed.json"):
        (tmp_path / "data" / filename).write_text(json.dumps([original]))
    repair(tmp_path)
    assert json.loads(archive.read_text()) == [dict(original, headline=NEW)]
    assert page.read_text() == f'<h1>{NEW}</h1><p>{original["body"]}</p>'
    for filename in ("story-index.json", "top-news-app-feed.json"):
        assert json.loads((tmp_path / "data" / filename).read_text())[0]["headline"] == NEW
    assert repair(tmp_path)["updated"] == 0

    future = "Police identify man struck by Brightline train in Vero Beach"
    archive.write_text(json.dumps([dict(original, headline=future)]))
    repair(tmp_path)
    assert json.loads(archive.read_text())[0]["headline"] == future


def test_inverted_pyramid_is_shared_by_writer_update_and_copy_desk():
    from tct_engine.headline_desk import INVERTED_PYRAMID_STANDARD
    from tct_engine.prose_quality import REVIEW_PROMPT, REPAIR_PROMPT, REVIEW_VERSION

    assert "Put the most important verified information at the top of the article" in INVERTED_PYRAMID_STANDARD
    assert "not a rigid template" in INVERTED_PYRAMID_STANDARD
    assert "Do not hold merely for a departure from a textbook inverted pyramid" in REVIEW_PROMPT
    assert "The story scope determines relevance and the headline, never the reverse" in INVERTED_PYRAMID_STANDARD
    assert "Newest is not automatically most important" in INVERTED_PYRAMID_STANDARD
    assert INVERTED_PYRAMID_STANDARD in HEADLINE_EDITORIAL_STANDARD
    assert INVERTED_PYRAMID_STANDARD in REVIEW_PROMPT
    assert INVERTED_PYRAMID_STANDARD in REPAIR_PROMPT
    assert "lead materially narrows a multi-development event" in REVIEW_PROMPT
    assert "inverted-pyramid" in REVIEW_VERSION
    generator = (ROOT / "scripts/generate.py").read_text()
    composer = (ROOT / "tct_engine/semantic_material_update.py").read_text()
    assert "NEWSROOM_COPY_DESK_STANDARD = INVERTED_PYRAMID_STANDARD" in generator
    assert "{HEADLINE_EDITORIAL_STANDARD}" in composer
    for prompt in (generator, composer, REVIEW_PROMPT, REPAIR_PROMPT):
        assert "material means useful to the specific story promised by the headline" not in prompt


def test_state_of_city_rewrite_retains_material_receipt_and_broad_lead():
    slug = "2026-12-03-port-st-lucie-state-of-the-city-giordano"
    config = json.loads((ROOT / "data/article-content-overrides.json").read_text())
    ov = config["overrides"][slug]
    queue = json.loads((ROOT / "custom_articles.json").read_text())
    current = [item for item in queue if item.get("slug") == slug]
    # The editor queue may later be replaced by a different assignment.
    # The retained receipt must never compete with the active submission for copy.
    assert not {"headline", "teaser", "body", "body_replacements", "update_text"} & ov.keys()
    assert ov["mark_meaningful_update"] is True
    assert ov["meaningful_update_at"] == "2026-12-16T03:26:18Z"
    if current:
        assert len(current) == 1
        art = current[0]
        assert art["headline"] == ov["expected_headline"]
        assert art["custom_id"] == "port-st-lucie-state-of-the-city-giordano"
        assert art["unique_slug"] is True
        assert art["material_update"] is False
        lead = art["body"].split("\n\n")[0]
        assert "State of the City address" in lead
        for topic in ("charter", "flooding", "crime", "jobs"):
            assert topic in lead
        for detail in ("three stormwater ponds", "18%", "10%", "36%", "45,499", "2029 through 2038"):
            assert detail in art["body"]


def test_headline_desk_preserves_subject_and_survey_denominator():
    from tct_engine.prose_quality import REVIEW_PROMPT, REPAIR_PROMPT
    for prompt in (HEADLINE_EDITORIAL_STANDARD, REVIEW_PROMPT, REPAIR_PROMPT):
        assert "homeowners insurance to insurance" in prompt
        assert "surveyed subgroup to all residents" in prompt
        assert "actual question measured" in prompt
    corrections = json.loads((ROOT / "data/headline-copyedits.json").read_text())["corrections"]
    row = next(r for r in corrections if r["from"] == "61% of Florida residents say finding insurance coverage is difficult")
    assert row["to"] == "61% of Florida home insurance shoppers report difficulty finding coverage"
    assert row["all_html"] is True
