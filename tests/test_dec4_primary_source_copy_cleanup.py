import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def test_recent_primary_source_copy_edits_are_durable():
    queue = json.loads((ROOT / "custom_articles.json").read_text())
    overrides = json.loads((ROOT / "data/article-content-overrides.json").read_text())["overrides"]
    slugs = ["2026-12-04-martin-county-considers-fire-protection-assessment-property-tax-bills","2026-12-04-st-lucie-county-study-development-impact-fees-public-buildings","2026-12-04-range-line-road-speed-limit-reduction-st-lucie-county"]
    phrases = ["have not been independently confirmed", "The available notice does not establish", "The notice does not specify", "No rate has been announced", "The presentation does not itself adopt"]
    for slug in slugs:
        assert overrides[slug]["mark_meaningful_update"] is False
        page = (ROOT / "articles" / (slug + ".html")).read_text()
        assert all(phrase not in page for phrase in phrases)
        for row in queue:
            if row["slug"] == slug:
                assert all(phrase not in row["body"] and phrase not in row["teaser"] for phrase in phrases)
    jensen = "2026-12-01-jensen-beach-elementary-stormwater-pond-built-too-close-to-drinking-water-well"
    assert overrides[jensen]["replace_body_without_update_banner"] is True
    page = (ROOT / "articles" / (jensen + ".html")).read_text()
    assert "UPDATE — Aug. 5, 2026" not in page
    assert "do not establish that drinking water" not in page
    assert "commissioners have granted an exception" in page


def test_explicit_body_replacement_suppresses_update_banner(tmp_path):
    from scripts import generate

    slug = "test-body-replacement"
    (tmp_path / "data").mkdir()
    (tmp_path / "articles").mkdir()
    (tmp_path / "archive.json").write_text(json.dumps([{"slug": slug, "headline": "Test"}]))
    (tmp_path / "data/article-content-overrides.json").write_text(json.dumps({
        "overrides": {slug: {
            "body": "First corrected paragraph.\\n\\nSecond corrected paragraph.",
            "update_text": "An update that must not be shown.",
            "replace_body_without_update_banner": True,
            "mark_meaningful_update": False,
        }}
    }))
    article = tmp_path / "articles" / (slug + ".html")
    article.write_text('<h1 class="article-headline">Test</h1><div class="article-body"><p>Old text.</p></div><div class="article-share">share</div>')
    assert generate._apply_article_content_overrides_to_outputs(tmp_path) == 1
    rendered = article.read_text()
    assert "First corrected paragraph." in rendered
    assert "Second corrected paragraph." in rendered
    assert "An update that must not be shown." not in rendered
    assert 'class="article-update"' not in rendered
    assert "Original report:" not in rendered
    assert "Old text." not in rendered
    generate._apply_article_content_overrides_to_outputs(tmp_path)
    assert article.read_text() == rendered

