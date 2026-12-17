import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def test_recent_primary_source_copy_edits_are_durable():
    queue = json.loads((ROOT / "custom_articles.json").read_text())
    overrides = json.loads((ROOT / "data/article-content-overrides.json").read_text())["overrides"]
    slugs = ["2026-12-04-martin-county-considers-fire-protection-assessment-property-tax-bills","2026-12-04-st-lucie-county-study-development-impact-fees-public-buildings","2026-12-04-range-line-road-speed-limit-reduction-st-lucie-county"]
    phrases = ["have not been independently confirmed", "The available notice does not establish", "The notice does not specify", "No rate has been announced", "The presentation does not itself adopt"]
    for slug in slugs:
        override = overrides[slug]
        if override.get("mark_meaningful_update") is True:
            # A later substantive development may supersede a Dec. 4 copy-only
            # override, but only with a dated, headline-scoped material receipt.
            # The original copy cleanup itself must never manufacture freshness.
            from datetime import datetime, timezone
            assert override.get("update_status") == "material_update"
            assert str(override.get("expected_headline") or "").strip()
            stamp = datetime.fromisoformat(override["meaningful_update_at"].replace("Z", "+00:00"))
            assert stamp.tzinfo is not None
            assert stamp.astimezone(timezone.utc) > datetime(2026, 12, 5, 5, tzinfo=timezone.utc)
        else:
            assert override["mark_meaningful_update"] is False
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



def test_later_fire_assessment_material_receipt_does_not_refresh_original_copy_edit():
    from scripts import generate

    slug = "2026-12-04-martin-county-considers-fire-protection-assessment-property-tax-bills"
    override = json.loads((ROOT / "data/article-content-overrides.json").read_text())["overrides"][slug]
    original = {
        "slug": slug,
        "headline": "Martin County considers fire protection assessment on property tax bills following Amendment 3",
        "first_published": "Fri, 04 Dec 2026 21:23:47 -0500",
        "canonical_last_material_update_at": "",
    }
    # A future substantive revision may replace this receipt or retire the
    # override; only a dated receipt scoped to the newer headline is permitted.
    if override.get("mark_meaningful_update") is not True:
        assert override["mark_meaningful_update"] is False
        assert generate._apply_publisher_override_update_receipt(original, override) is False
        return
    assert override["expected_headline"] != original["headline"]
    assert generate._apply_publisher_override_update_receipt(original, override) is False
    assert original["canonical_last_material_update_at"] == ""
    updated = dict(original, headline=override["expected_headline"])
    assert generate._apply_publisher_override_update_receipt(updated, override) is True
    assert updated["meaningful_update_validated"] is True
    assert updated["first_published"] == original["first_published"]
    assert updated["canonical_last_material_update_at"] == updated["last_meaningful_update_at"]
    previous = updated.copy()
    assert generate._apply_publisher_override_update_receipt(updated, override) is False
    assert updated == previous
