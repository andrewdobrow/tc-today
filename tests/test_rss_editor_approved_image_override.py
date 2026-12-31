"""Regression: editor-approved Bunny photo must not block production RSS."""
import importlib.util
import json
import os
from pathlib import Path

import pytest


SLUG = "2026-11-11-jensen-beach-family-seeks-housing-and-repair-funding-after-flooding-destroys-hom"
PHOTO = ("https://images.treasurecoast.today/articles/f9/"
         "f93c5c9afd15b72f0dc2cac4c3154fbd9f32ef756ac9e507591079dfa0a3ee46.png")


def _generate():
    os.environ.setdefault("ANTHROPIC_API_KEY", "offline-test-key")
    path = Path(__file__).resolve().parents[1] / "scripts" / "generate.py"
    spec = importlib.util.spec_from_file_location("rss_editor_override_regression", path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("case,expected_pass", [
    ("approved", True),
    ("missing_editor_flag", False),
    ("wrong_origin", False),
    ("wrong_ledger_url", False),
    ("mismatched_archive_image", False),
])
def test_manual_first_party_cdn_photo_is_valid_only_with_exact_editor_authority(
    tmp_path, monkeypatch, case, expected_pass
):
    generate = _generate()
    monkeypatch.setattr(generate, "OUTPUT_DIR", tmp_path)
    override_path = tmp_path / "article-image-overrides.json"
    monkeypatch.setattr(generate, "ARTICLE_IMAGE_OVERRIDES_PATH", override_path)

    approved_url = PHOTO
    if case == "wrong_ledger_url":
        approved_url = ("https://images.treasurecoast.today/articles/aa/"
                        + "a" * 64 + ".png")
    override_path.write_text(json.dumps({
        "overrides": {SLUG: {"image_url": approved_url}}
    }), encoding="utf-8")

    row = {
        "slug": SLUG,
        "headline": "Jensen Beach family seeks housing after flooding",
        "teaser": "A flood-affected family seeks help.",
        "category_key": "martin",
        "first_published": "Wed, 11 Nov 2026 14:17:22 -0500",
        "image_url": PHOTO,
        "source_image_url": PHOTO,
        "hosted_image_url": PHOTO,
        "image_source": "manual_article_image_override",
        "article_image_override": True,
        "is_custom": False,
    }
    if case == "missing_editor_flag":
        row["article_image_override"] = False
    elif case == "wrong_origin":
        row["image_source"] = "source_image"
    elif case == "mismatched_archive_image":
        row["image_url"] = "https://images.treasurecoast.today/articles/zz/other.png"

    (tmp_path / "archive.json").write_text(json.dumps([row]), encoding="utf-8")
    feed = generate.render_rss_feed([], {}, max_items=10)
    (tmp_path / "feed.xml").write_text(feed, encoding="utf-8")
    if expected_pass:
        report = generate.validate_rss_social_image_contract(tmp_path)
        assert report["status"] == "passed", report["issues"]
        assert report["persisted_source_images"] == 1
        assert PHOTO in feed
    else:
        with pytest.raises(RuntimeError, match="RSS social image contract FAILED"):
            generate.validate_rss_social_image_contract(tmp_path)
        report = json.loads(
            (tmp_path / "data/rss-social-image-contract.json").read_text(encoding="utf-8")
        )
        assert any(
            item["reason"] == "mirrored_source_authority_not_persisted_to_archive"
            for item in report["issues"]
        )


def test_local_editor_photo_replaces_stale_mirror_in_rss(tmp_path, monkeypatch):
    """A local editorial override must win over a previously mirrored photo."""
    generate = _generate()
    monkeypatch.setattr(generate, "OUTPUT_DIR", tmp_path)
    monkeypatch.setenv("TCT_ARTICLE_IMAGE_MODE", "mirror")
    override_path = tmp_path / "article-image-overrides.json"
    monkeypatch.setattr(generate, "ARTICLE_IMAGE_OVERRIDES_PATH", override_path)

    slug = "2026-12-26-test-conservation-update"
    photo = "https://treasurecoast.today/images/palmetto-ranch.webp"
    override_path.write_text(json.dumps({
        "overrides": {slug: {"image_url": photo}}
    }), encoding="utf-8")
    row = {
        "slug": slug,
        "headline": "County approves conservation easement",
        "teaser": "Commissioners approved an easement.",
        "category_key": "indian_river",
        "first_published": "Sat, 26 Dec 2026 16:49:08 -0500",
        "image_url": PHOTO,
        "source_image_url": "https://example.com/original-photo.jpg",
        "hosted_image_url": PHOTO,
    }
    assert generate._apply_article_image_override(row)
    # The old hosted URL may remain as delivery provenance; it must not win.
    assert row["hosted_image_url"] == PHOTO
    assert generate._social_syndication_image_url(row) == photo
    (tmp_path / "archive.json").write_text(json.dumps([row]), encoding="utf-8")
    (tmp_path / "articles").mkdir()
    page = tmp_path / "articles" / f"{slug}.html"
    page.write_text(
        f'<meta property="og:image" content="{PHOTO}">'
        f'<meta name="twitter:image" content="{PHOTO}">'
        f'<figure class="article-hero-image"><img src="{photo}"></figure>',
        encoding="utf-8",
    )

    feed = generate.render_rss_feed([], {}, max_items=10)
    (tmp_path / "feed.xml").write_text(feed, encoding="utf-8")
    assert photo in feed
    assert PHOTO not in feed
    report = generate.validate_rss_social_image_contract(tmp_path)
    assert report["status"] == "passed", report["issues"]
    assert report["article_social_metadata_matches"] == 1
    assert photo in page.read_text(encoding="utf-8")
    assert PHOTO not in page.read_text(encoding="utf-8")
    persisted = json.loads((tmp_path / "archive.json").read_text())[0]
    assert persisted["rss_social_image_url"] == photo
    assert persisted["source_image_url"] == photo

    # Merely claiming manual provenance is insufficient without exact ledger
    # agreement on the selected image; ordinary mirror priority is unchanged.
    unrelated = dict(row, slug="2026-12-26-unapproved-photo")
    assert generate._social_syndication_image_url(unrelated) == PHOTO
