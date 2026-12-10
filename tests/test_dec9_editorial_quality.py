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
