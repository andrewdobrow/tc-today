"""Regression coverage for December 9 editorial policy and archive evidence."""
from tct_engine.article_prose_policy import sanitize_article_text
from tct_engine.prose_quality import REVIEW_PROMPT, REPAIR_PROMPT
from scripts import generate

def test_optional_details_are_not_negative_copy():
    text = ("The center opens Friday. No eligibility specifics were announced. "
            "The website provided no application instructions. "
            "Operating hours were not provided. The center is on Main Street.")
    assert sanitize_article_text(text) == "The center opens Friday. The center is on Main Street."

def test_substantive_negative_is_not_gap_filler():
    text = "The commission did not approve the measure. No injuries were reported."
    assert sanitize_article_text(text) == text

def test_exception_is_direct_quote_bound():
    url = "https://www.wpbf.com/article/example/123"
    quote = '“We will reopen Friday,” the owner told WPBF.'
    assert sanitize_article_text(quote, source_url=url) == quote
    assert sanitize_article_text("WPBF reported that the store reopened.", source_url=url) == ""
    assert sanitize_article_text("The owner told WPBF the store reopened.", source_url=url) == ""

def test_review_and_repair_both_enforce_optional_evidence_and_preservation():
    for prompt in (REVIEW_PROMPT, REPAIR_PROMPT):
        assert "NEVER required fields" in prompt
        assert "Silently omit unavailable" in prompt
        assert "retain every still-relevant material fact" in prompt
        assert "Do not infer exclusivity" in prompt

def test_modern_archive_body_and_full_update_context(tmp_path, monkeypatch):
    monkeypatch.setattr(generate, "OUTPUT_DIR", tmp_path)
    (tmp_path / "articles").mkdir()
    page = tmp_path / "articles" / "example.html"
    page.write_text('<div class="article-body"><p>The center opens Friday.</p>'
                    '<p>Bring identification.</p><p>Hours are 8 to 5.</p>'
                    '<!-- TCT_ARTICLE_INLINE_RECOMMENDATION_START -->'
                    '<aside>Unrelated story</aside><!-- TCT_ARTICLE_INLINE_RECOMMENDATION_END -->'
                    '<p>Apply at the center on Main Street.</p></div>'
                    '<section>Read Next</section>', encoding="utf-8")
    entry = {"slug": "example", "teaser": "A short teaser."}
    assert "Main Street" in generate._canonical_update_context_excerpt(entry)
    assert "Unrelated story" not in generate._archive_article_body(entry)
    assert "short teaser" not in generate._archive_article_body(entry)

def test_search_slug_is_not_a_search_page():
    from tct_engine.editorial_eligibility import EditorialEligibilityEngine, EligibilityStatus
    engine = EditorialEligibilityEngine()
    entry = {"title": "Search continues for missing swimmer off Fort Pierce",
             "link": "https://www.wpbf.com/article/search-continues-for-missing-swimmer/123456"}
    assert engine.evaluate(entry).status != EligibilityStatus.SEARCH_PAGE
    for url in ("https://www.wpbf.com/search?q=swimmer",
                "https://www.wpbf.com/search.html?q=swimmer",
                "https://www.wpbf.com/news/search/results"):
        assert engine.evaluate(dict(entry, link=url)).status == EligibilityStatus.SEARCH_PAGE

def test_fort_pierce_fireworks_official_reason_is_durable(tmp_path):
    import json
    from pathlib import Path

    slug = "2026-12-09-fort-pierce-cancels-new-years-eve-fireworks-at-downtown-marina-square"
    root = Path(__file__).resolve().parents[1]
    payload = json.loads((root / "data/article-content-overrides.json").read_text(encoding="utf-8"))
    override = payload["overrides"][slug]
    assert override["mark_meaningful_update"] is True
    assert override["replace_body_without_update_banner"] is True
    assert "Amendment 3" in override["headline"]
    assert "essential municipal services" in override["body"]
    assert "projected" in override["body"]
    assert any("nextdoor.com/agency-post/" in url for url in override["verification_sources"])
    assert "image_url" not in override
    (tmp_path / "data").mkdir()
    (tmp_path / "articles").mkdir()
    (tmp_path / "data/article-content-overrides.json").write_text(json.dumps({"overrides": {slug: override}}))
    (tmp_path / "archive.json").write_text(json.dumps([{"slug": slug, "headline": "Original fireworks report", "date": "2026-12-09", "image_url": "https://example.com/original.jpg"}]))
    page = tmp_path / "articles" / (slug + ".html")
    page.write_text('<h1 class="article-headline">Original fireworks report</h1><div class="article-body"><p>Old report.</p></div><div class="article-share">Share</div>')
    assert generate._apply_article_content_overrides_to_outputs(tmp_path) == 1
    row = json.loads((tmp_path / "archive.json").read_text())[0]
    assert row["slug"] == slug
    assert row["image_url"] == "https://example.com/original.jpg"
    assert row["headline"] == override["headline"]
    assert "essential municipal services" in page.read_text()
    assert "Old report." not in page.read_text()
