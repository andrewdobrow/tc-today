from datetime import datetime, timezone
import json

import pytest

from scripts.validate_final_homepage import validate_final_homepage


NOW = datetime(2026, 12, 20, 0, 30, tzinfo=timezone.utc)
FRESH = "2026-12-19-port-st-lucie-girl-11-found-safe-after-amber-alert"
OLD = "2026-12-07-spillway-case"


def fixture(root, *, slug=FRESH, stamp="2026-12-19T21:50:00Z", app_slug=None,
            update=None, validated=False):
    (root / "data").mkdir(exist_ok=True)
    (root / "articles").mkdir(exist_ok=True)
    headline = "News headline about a specific case"
    row = {"slug": slug, "canonical_slug": slug, "headline": headline,
           "canonical_first_published_at": stamp, "ranking_eligible": True,
           "meaningful_update_validated": validated}
    if update:
        row["canonical_last_material_update_at"] = update
    (root / "archive.json").write_text(json.dumps([row]), encoding="utf-8")
    (root / "articles" / f"{slug}.html").write_text("<article></article>", encoding="utf-8")
    (root / "data" / "top-news-app-feed.json").write_text(
        json.dumps({"hero": {"slug": app_slug or slug}}), encoding="utf-8")
    return (f'<section class="hero hero-v3" data-cat-hero="all">'
            f'<a class="hero-v3-link" href="/articles/{slug}.html">'
            f'<h1 class="hero-v3-headline">{headline}</h1></a></section>')


def test_verified_fresh_hero(tmp_path):
    html = fixture(tmp_path)
    assert validate_final_homepage(html, tmp_path, expected_slug=FRESH, now=NOW)["passed"]


def test_rendered_stale_article_rejected_even_if_headline_and_app_agree(tmp_path):
    html = fixture(tmp_path, slug=OLD, stamp="2026-12-07T20:00:00Z",
                   update="2026-12-08T11:50:34Z", validated=True)
    with pytest.raises(RuntimeError, match="stale"):
        validate_final_homepage(html, tmp_path, now=NOW)


def test_late_substitution_rejected_even_if_new_owner_fresh(tmp_path):
    html = fixture(tmp_path, slug=OLD)
    with pytest.raises(RuntimeError, match="post-selection hero substitution"):
        validate_final_homepage(html, tmp_path, expected_slug=FRESH, now=NOW)


def test_app_hero_disagreement_rejected(tmp_path):
    html = fixture(tmp_path, app_slug=OLD)
    with pytest.raises(RuntimeError, match="Top News hero disagreement"):
        validate_final_homepage(html, tmp_path, now=NOW)


def test_validated_material_update_to_old_article_remains_eligible(tmp_path):
    html = fixture(tmp_path, slug=OLD, stamp="2026-12-07T20:00:00Z",
                   update="2026-12-19T22:00:00Z", validated=True)
    assert validate_final_homepage(html, tmp_path, now=NOW)["passed"]


def test_unvalidated_update_cannot_make_old_article_fresh(tmp_path):
    html = fixture(tmp_path, slug=OLD, stamp="2026-12-07T20:00:00Z",
                   update="2026-12-19T22:00:00Z")
    with pytest.raises(RuntimeError, match="stale"):
        validate_final_homepage(html, tmp_path, now=NOW)
