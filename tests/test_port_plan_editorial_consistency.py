from pathlib import Path
import json
import re

from scripts.repair_port_plan_editorial_consistency import repair, normalize_social
from scripts.reconcile_editorial_image_surfaces import reconcile
from tct_engine.article_prose_policy import sentence_violates_article_prose_policy

ROOT = Path(__file__).resolve().parents[1]
CFG = json.loads((ROOT / "data/port-plan-editorial-repair.json").read_text())


def test_document_silence_is_not_reader_facing_information():
    for text in (CFG["copyedits"][0], CFG["copyedits"][1], CFG["copyedits"][3]):
        assert sentence_violates_article_prose_policy(text)
    for text in (
        "Commissioners did not approve the site plan.",
        "The application would require a separate commercial site-plan approval.",
        "The records reviewed do not establish that the water supply has been contaminated.",
    ):
        assert not sentence_violates_article_prose_policy(text)


def test_social_titles_use_visible_headline_and_escape_entities():
    page = ('<html><head><meta property="og:title" content="Stale title">'
            '</head><body><h1 class="article-headline">Fire &amp; rescue</h1>'
            '<div class="article-body"><p>Text.</p></div></body></html>')
    result = normalize_social(page)
    assert 'property="og:title" content="Fire &amp; rescue"' in result
    assert 'name="twitter:title" content="Fire &amp; rescue"' in result
    assert normalize_social(result) == result
    assert normalize_social("<head></head>") == "<head></head>"


def test_photo_restoration_preserves_updated_reporting_and_permalink(tmp_path):
    slug = "2026-11-23-st-lucie-county-to-consider-port-of-fort-pierce-master-plan-dec-1"
    ledger = json.loads((ROOT / "data/article-image-overrides.json").read_text())
    image = ledger["overrides"][slug]["image_url"]
    assert image.endswith("cd9a982884f0892815c57cae09a89bdca6e9c1bd8a533c5779562e1dd45e79f7.webp")
    (tmp_path / "data").mkdir()
    (tmp_path / "articles").mkdir()
    (tmp_path / "data/article-image-overrides.json").write_text(json.dumps({"overrides": {slug: ledger["overrides"][slug]}}))
    (tmp_path / "data/port-plan-editorial-repair.json").write_text(json.dumps(CFG))
    page = tmp_path / "articles" / (slug + ".html")
    updated = '<div class="article-body"><p>Updated master-plan reporting.</p></div>'
    previous_image = "https://example.com/new-image.jpg"
    canonical = f'<link rel="canonical" href="https://treasurecoast.today/articles/{slug}.html">'
    page.write_text(f'<html><head>{canonical}<meta property="og:image" content="{previous_image}"></head><body>'
                    f'<h1 class="article-headline">Updated headline</h1><figure class="article-hero-image"><img src="{previous_image}"></figure>{updated}</body></html>')
    (tmp_path / "archive.json").write_text(json.dumps([{"slug": slug, "headline": "Updated headline", "body": "Updated master-plan reporting.", "image_url": previous_image}]))
    repair(tmp_path)
    reconcile(tmp_path)
    result = page.read_text()
    assert updated in result and canonical in result and image in result
    assert previous_image not in result
    assert 'property="og:title" content="Updated headline"' in result
    row = json.loads((tmp_path / "archive.json").read_text())[0]
    assert row["slug"] == slug and row["body"] == "Updated master-plan reporting."
    assert row["image_url"] == image
    repair(tmp_path)
    assert reconcile(tmp_path) == []
