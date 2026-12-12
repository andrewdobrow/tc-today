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
