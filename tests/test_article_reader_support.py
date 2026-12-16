"""Reader-support message must precede the article-end Kit signup, exactly once."""
from __future__ import annotations

from pathlib import Path

from scripts.sync_article_reader_support import START, END, normalize, update_article


NEWSLETTER = (
    '<aside class="newsletter-inline-slot newsletter-inline-slot--article" '
    'aria-label="Subscribe to the Morning Brief">'
    '<script async data-uid="30e15672d3" src="https://treasure-coast-today.kit.com/30e15672d3/index.js"></script>'
    '</aside>'
)


def _article(body="Ordinary news reporting."):
    return (
        '<html><head><title>Local reporting</title></head><body>'
        '<main class="article-main-column">'
        '<div class="article-body"><p>' + body + '</p></div>\n'
        '  ' + NEWSLETTER
        + '<div class="article-share">Share story</div></main></body></html>'
    )


def test_inserts_clear_one_time_support_appeal_before_newsletter():
    before = _article()
    after = update_article(before)
    assert START in after and END in after
    assert "Local news is free to read. It isn't free to produce." in after
    assert "Make a contribution" in after
    assert '<div class="tct-support-signature"><strong>Andrew Dobrow</strong><span>Founder &amp; Publisher</span></div>' in after
    assert "One-time gift of any amount. Secure Stripe checkout." in after
    assert "No subscription required." not in after
    assert after.index(START) < after.index('newsletter-inline-slot--article')
    assert after.index('newsletter-inline-slot--article') < after.index('article-share')
    assert after.count(NEWSLETTER) == 1
    assert "Ordinary news reporting." in after
    assert update_article(after) == after


def test_replaces_outdated_appeal_without_duplication():
    old = update_article(_article()).replace(
        "Local news is free to read. It isn't free to produce.", "Old fundraising message"
    )
    updated = update_article(old)
    assert "Old fundraising message" not in updated
    assert updated.count(START) == 1
    assert updated.count(END) == 1
    assert update_article(updated) == updated


def test_redirect_and_page_without_article_newsletter_untouched():
    redirect = (
        '<html><head><meta http-equiv="refresh" content="0; url=/moved"></head>'
        '<body>' + NEWSLETTER + '</body></html>'
    )
    assert update_article(redirect) == redirect
    other = '<html><body><div class="article-body">Story</div></body></html>'
    assert update_article(other) == other


def test_sitewide_normalization_is_idempotent_and_preserves_articles(tmp_path):
    folder = tmp_path / "articles"
    folder.mkdir()
    (folder / "one.html").write_text(_article("One article."))
    (folder / "two.html").write_text(_article("Another article."))
    (folder / "redirect.html").write_text(
        '<html><head><meta http-equiv="refresh" content="0; url=/new"></head>'
        '<body>' + NEWSLETTER + '</body></html>'
    )
    assert normalize(tmp_path) == {"scanned": 3, "updated": 2}
    assert normalize(tmp_path) == {"scanned": 3, "updated": 0}
    for name in ("one", "two"):
        html = (folder / f"{name}.html").read_text()
        assert html.count('tct-article-reader-support"') == 1
        assert html.index(START) < html.index('newsletter-inline-slot--article')


def test_main_production_workflow_reconciles_after_generation_and_before_deploy():
    workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/update.yml").read_text()
    assert workflow.index("- name: Generate news") < workflow.index(
        "python scripts/sync_article_reader_support.py"
    )
    assert workflow.index("python scripts/sync_article_reader_support.py") < workflow.index(
        "- name: Commit and push"
    )


def test_deploy_only_rebuilds_article_support_assurances():
    workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/update.yml").read_text()
    deploy = workflow.split("\n  deploy:", 1)[1]
    assert "python scripts/sync_article_reader_support.py" in deploy
    assert deploy.index("python scripts/sync_article_reader_support.py") < deploy.index(
        "- name: Upload artifact"
    )


def test_current_article_styles_contain_responsive_module():
    css = (Path(__file__).resolve().parents[1] / "style.css").read_text()
    assert ".tct-article-reader-support" in css
    assert ".tct-article-reader-support__button" in css
    assert "@media (max-width: 700px)" in css


def test_support_precedes_read_next_and_survives_recirculation_rebuild():
    marker = '<!-- TCT_ARTICLE_RECIRCULATION_START -->'
    end_marker = '<!-- TCT_ARTICLE_RECIRCULATION_END -->'
    before = _article().replace('  ' + NEWSLETTER, marker + '<section>Related</section>' + end_marker + '\n  ' + NEWSLETTER)
    after = update_article(before)
    assert after.index('</p></div>') < after.index(START) < after.index(marker)
    assert update_article(after) == after


def test_removes_legacy_inline_marker_and_duplicate_appeal_before_read_next():
    marker = '<!-- TCT_ARTICLE_RECIRCULATION_START -->'
    end_marker = '<!-- TCT_ARTICLE_RECIRCULATION_END -->'
    base = _article().replace('  ' + NEWSLETTER, marker + '<section>Related</section>' + end_marker + '\n  ' + NEWSLETTER)
    current = update_article(base)
    block = current[current.index(START):current.index(END) + len(END)]
    legacy = block.replace("Local news is free to read. It isn't free to produce.", "Old fundraising message")
    duplicate = current.replace('\n' + START, legacy + '\n' + START, 1)
    assert '</div>' + START in duplicate
    assert duplicate.count(START) == 2
    repaired = update_article(duplicate)
    assert repaired == current
    assert repaired.count('class="tct-article-reader-support"') == 1
    assert "Old fundraising message" not in repaired
    assert update_article(repaired) == repaired


def test_repairs_actual_deployment_fixture():
    root = Path(__file__).resolve().parents[1]
    path = root / "articles/2026-12-07-fort-pierce-billboard-height-ordinance.html"
    before = path.read_text(encoding="utf-8")
    after = update_article(before)
    assert after.count('class="tct-article-reader-support"') == 1
    assert after.count(START) == after.count(END) == 1
    assert after.index(START) < after.index('<!-- TCT_ARTICLE_RECIRCULATION_START -->')
    assert update_article(after) == after


def test_contribution_cards_explain_the_operating_cost_gap():
    root = Path(__file__).resolve().parents[1]
    message = (
        "Advertising covers only a small portion of our operating costs. "
        "Reader contributions are essential to keeping our local reporting free and independent."
    )
    assert message in update_article(_article())
    for path in ("index.html", "tct-v8.js", "scripts/free_news_transition.py"):
        assert message in (root / path).read_text(encoding="utf-8")
