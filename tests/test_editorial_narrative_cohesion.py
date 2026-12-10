import json
from pathlib import Path

from scripts.sync_approved_copy_rewrites import render_body, _patch_page, _patch_json
from tct_engine.prose_quality import REVIEW_PROMPT, REPAIR_PROMPT, REVIEW_VERSION

ROOT = Path(__file__).resolve().parents[1]
SLUG = "2026-12-10-six-arrested-in-martin-county-burglary-child-sex-crime-and-prison-contraband-inv"


def test_editor_approved_rewrite_is_coherent_and_preserves_canonical_dates():
    ov = json.loads((ROOT / "data/article-content-overrides.json").read_text())["overrides"][SLUG]
    assert ov["mark_meaningful_update"] is False
    assert ov["approved_copy_rewrite"] is True
    assert ov["body"].index("## Attempted prison smuggling") < ov["body"].index("## Palm City burglary investigation") < ov["body"].index("## Undercover child solicitation investigation")
    assert render_body(ov["body"]).count('<h2 class="article-section">') == 3
    page = (ROOT / "articles" / (SLUG + ".html")).read_text()
    assert ov["headline"] in page
    assert "2026-12-10T06:58:41-05:00" in page
    assert 'class="article-updated"' not in page
    assert render_body(ov["body"]) in page
    assert _patch_page(page, SLUG, ov) == _patch_page(_patch_page(page, SLUG, ov), SLUG, ov)
    row = {"slug": SLUG, "headline": ov["original_headline"], "first_published": "original", "lastmod": "original"}
    other = {"slug": "unrelated", "headline": ov["original_headline"]}
    assert _patch_json([row, other], SLUG, ov, archive=True) == 1
    assert row["headline"] == ov["headline"]
    assert row["first_published"] == row["lastmod"] == "original"
    assert other["headline"] == ov["original_headline"]


def test_narrative_rule_is_in_writer_reviewer_and_repair_and_cache_versions():
    gen = (ROOT / "scripts/generate.py").read_text()
    assert "Choose the article structure on editorial merit" in gen
    assert "narrative-cohesion" in gen
    assert "Hold fact-dump prose" in REVIEW_PROMPT
    assert "Choose the article structure on editorial merit" in REPAIR_PROMPT
    assert "narrative-cohesion" in REVIEW_VERSION


def test_cohesion_never_justifies_dropping_relevant_facts():
    gen = (ROOT / "scripts/generate.py").read_text()
    for prompt in (gen, REPAIR_PROMPT):
        assert "Preserve every distinct, relevant, source-supported fact" in prompt
        assert "do not use cohesion or concision as a reason to drop relevant facts" in prompt
        assert "including secondary details useful to readers" in prompt
    assert "Hold the draft for its composition, never reject a relevant source-supported fact" in REVIEW_PROMPT
    assert "identify the missing fact and require its integration during repair" in REVIEW_PROMPT
    assert "restore relevant facts omitted by the draft" in REPAIR_PROMPT
    assert "narrative-cohesion-fact-preservation" in gen
    assert "narrative-cohesion-fact-preservation" in REVIEW_VERSION


def test_effective_source_structure_is_retained_and_restructuring_requires_editorial_benefit():
    gen = (ROOT / "scripts/generate.py").read_text()
    for prompt in (gen, REVIEW_PROMPT, REPAIR_PROMPT):
        assert "Retain a source\'s effective structure" in prompt
        assert "reorganize only where doing so improves clarity, chronology, emphasis or reader understanding" in prompt
        assert "Never change structure merely to differ from the source" in prompt
        assert "Write independently rather than copying source wording" in prompt
        assert "source structure is never article structure" not in prompt
    assert "Do not hold a draft merely because it follows the source\'s effective organization" in REVIEW_PROMPT
    assert "structure-judgment" in gen
    assert "structure-judgment" in REVIEW_VERSION
