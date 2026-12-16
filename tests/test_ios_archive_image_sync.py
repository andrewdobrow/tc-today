"""Regression checks: editorial image corrections also reach the native app.

The app uses archive.json.image_url. Correcting only the article HTML and RSS
does not update the image visible in its native story cards.
"""
from __future__ import annotations

import json
from pathlib import Path

from scripts.sync_editorial_image_archive import sync_archive

ROOT = Path(__file__).resolve().parents[1]
BURGLARY_SLUG = "2026-11-13-sheriff-seeks-help-identifying-suspect-in-fort-pierce-store-burglary"
APPROVED = "https://treasurecoast.today/images/fort-pierce-mlk.jpg"


def _fixture(root: Path) -> Path:
    (root / "data").mkdir()
    (root / "data" / "article-image-overrides.json").write_text(json.dumps({
        "overrides": {
            BURGLARY_SLUG: {"image_url": APPROVED},
            "another": {"image_url": "https://treasurecoast.today/images/other.jpg"},
        },
    }), encoding="utf-8")
    archive = root / "archive.json"
    archive.write_text(json.dumps([
        {"slug": BURGLARY_SLUG, "canonical_slug": BURGLARY_SLUG,
         "image_url": "https://example.com/old.jpg",
         "source_image_url": "https://example.com/original-source.jpg",
         "rss_social_image_url": "https://example.com/old.jpg"},
        {"slug": "another", "canonical_slug": "another",
         "image_url": "https://treasurecoast.today/images/other.jpg",
         "rss_social_image_url": "https://example.com/outdated-social.jpg"},
        {"slug": "unrelated", "image_url": "https://example.com/untouched.jpg"},
    ]), encoding="utf-8")
    return archive


def test_iOS_archive_sync_changes_photo_without_changing_original_source(tmp_path):
    archive = _fixture(tmp_path)
    found, changed = sync_archive(tmp_path)
    assert (found, changed) == (2, 1)
    rows = json.loads(archive.read_text(encoding="utf-8"))
    assert rows[0]["image_url"] == APPROVED
    assert rows[0]["rss_social_image_url"] == APPROVED
    assert rows[0]["source_image_url"] == "https://example.com/original-source.jpg"
    assert rows[0]["article_image_override"] is True
    assert rows[1]["rss_social_image_url"] == "https://treasurecoast.today/images/other.jpg"
    assert rows[2]["image_url"] == "https://example.com/untouched.jpg"
    after = archive.read_bytes()
    assert sync_archive(tmp_path) == (2, 0)
    assert archive.read_bytes() == after


def test_image_sync_updates_stale_social_data_even_if_primary_image_matches(tmp_path):
    archive = _fixture(tmp_path)
    rows = json.loads(archive.read_text(encoding="utf-8"))
    rows[0]["image_url"] = APPROVED
    archive.write_text(json.dumps(rows), encoding="utf-8")
    assert sync_archive(tmp_path) == (2, 0)
    updated = json.loads(archive.read_text(encoding="utf-8"))
    assert updated[0]["rss_social_image_url"] == APPROVED
    assert updated[0]["article_image_override"] is True


def test_burglary_override_exists_and_deploy_only_updates_ios_archive():
    ledger = json.loads((ROOT / "data/article-image-overrides.json").read_text(encoding="utf-8"))
    assert ledger["overrides"][BURGLARY_SLUG]["image_url"] == APPROVED

    workflow = (ROOT / ".github/workflows/update.yml").read_text(encoding="utf-8")
    # Archive-only repair still runs before commit; the new unified repair
    # also corrects retained article HTML, social metadata, city cards and RSS.
    assert workflow.count("python scripts/sync_editorial_image_archive.py") == 1
    assert workflow.count("python scripts/reconcile_editorial_image_surfaces.py") == 4
    final_repair = workflow.index("Final withdrawn-image reconciliation before public upload")
    assert workflow.index("  deploy:") < final_repair < workflow.index("      - name: Upload artifact", final_repair)
    assert "python scripts/reconcile_editorial_image_surfaces.py" in workflow[final_repair:workflow.index("      - name: Upload artifact", final_repair)]
    assert workflow.index("Reconcile editor-approved images for deploy-only pages and iOS") > workflow.index("  deploy:")
    repair = (ROOT / "scripts/reconcile_editorial_image_surfaces.py").read_text(encoding="utf-8")
    assert "sync_archive(root)" in repair


def test_real_published_archive_sync_changes_native_app_image(tmp_path):
    """Integration: exercise the exact live article record in a local archive copy."""
    from shutil import copyfile

    (tmp_path / "data").mkdir()
    copyfile(ROOT / "data" / "article-image-overrides.json",
             tmp_path / "data" / "article-image-overrides.json")
    copyfile(ROOT / "archive.json", tmp_path / "archive.json")
    sync_archive(tmp_path)
    rows = json.loads((tmp_path / "archive.json").read_text(encoding="utf-8"))
    matches = [row for row in rows if row.get("slug") == BURGLARY_SLUG]
    assert len(matches) == 1
    assert matches[0]["image_url"] == APPROVED
    assert matches[0]["rss_social_image_url"] == APPROVED
    assert matches[0]["article_image_override"] is True


def test_rights_removal_clears_original_public_image_references(tmp_path):
    archive = _fixture(tmp_path)
    ledger_path = tmp_path / "data" / "article-image-overrides.json"
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    ledger["overrides"][BURGLARY_SLUG]["reason"] = "replace_rights_flagged_image_catalog_fixture_with_site_fallback"
    ledger_path.write_text(json.dumps(ledger), encoding="utf-8")
    rows = json.loads(archive.read_text(encoding="utf-8"))
    rows[0]["hosted_image_url"] = "https://example.com/mirror.jpg"
    rows[0]["carousel_images"] = ["https://example.com/old.jpg"]
    rows[0]["social_image_is_source"] = True
    archive.write_text(json.dumps(rows), encoding="utf-8")
    sync_archive(tmp_path)
    row = json.loads(archive.read_text(encoding="utf-8"))[0]
    assert row["image_url"] == APPROVED
    assert row["rss_social_image_url"] == APPROVED
    assert row["is_fallback_image"] is True
    assert row["social_image_is_source"] is False
    assert not any(key in row for key in ("source_image_url", "hosted_image_url", "carousel_images"))
    before = archive.read_bytes()
    assert sync_archive(tmp_path) == (2, 0)
    assert archive.read_bytes() == before
