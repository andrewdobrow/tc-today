"""Regional and topical listing chronology follows verified newsroom activity."""

import re

from scripts import build_audience_features as features


def _row(slug, date, **extra):
    return {
        "slug": slug,
        "headline": f"Fort Pierce road closure: {slug}",
        "teaser": "Latest road closure information.",
        "category_key": "st_lucie",
        "category_label": "St. Lucie County",
        "county_keys": ["st_lucie"],
        "date": date,
        "first_published": date,
        **extra,
    }


def _cards(page):
    return re.findall(r'<a class="city-story-link" href="/articles/([^"]+)\.html">', page)


def test_verified_update_reenters_city_county_and_topic_lists(tmp_path, monkeypatch):
    monkeypatch.setattr(features, "ROOT", tmp_path)
    monkeypatch.setattr(features, "_page_header", lambda **kwargs: "")
    monkeypatch.setattr(features, "_page_footer", lambda: "")
    (tmp_path / "articles").mkdir()
    update = _row(
        "old-material-update",
        "2026-10-12",
        meaningful_update_validated=True,
        canonical_last_material_update_at="2026-12-22T01:44:34Z",
    )
    edit = _row(
        "old-copy-edit",
        "2026-10-13",
        lastmod="2026-12-22",
        updated_at="2026-12-22T03:00:00Z",
        canonical_last_material_update_at="2026-12-22T03:00:00Z",
        meaningful_update_validated=False,
    )
    newer = [_row(f"new-{i:02d}", "2026-12-20") for i in range(42)]
    rows = [update, edit, *newer]
    for row in rows:
        slug = row["slug"]
        (tmp_path / "articles" / f"{slug}.html").write_text(
            f'<html><head><link rel="canonical" href="https://treasurecoast.today/articles/{slug}.html">'
            f'</head><body><h1 class="article-headline">{row["headline"]}</h1></body></html>',
            encoding="utf-8",
        )
    features.render_city_pages(rows)
    features.render_discovery_hubs(rows)
    for path, limit in (("fort-pierce", 30), ("st-lucie", 40), ("traffic", 40)):
        page = (tmp_path / path / "index.html").read_text(encoding="utf-8")
        cards = _cards(page)
        assert len(cards) == limit
        assert cards[0] == update["slug"]
        assert cards.count(update["slug"]) == 1
        assert edit["slug"] not in cards
        assert '<time datetime="2026-12-21" title="Originally published Oct 12, 2026">Updated Dec 21, 2026</time>' in page
        assert "<time>Dec 20, 2026</time>" in page
    assert update["date"] == "2026-10-12"
    assert update["first_published"] == "2026-10-12"


def test_story_card_never_marks_a_copy_edit_or_invalid_receipt_as_update():
    for fields in (
        {"lastmod": "2026-12-21", "updated_at": "2026-12-21T22:00:00Z"},
        {"meaningful_update_validated": False, "canonical_last_material_update_at": "2026-12-21T22:00:00Z"},
        {"meaningful_update_validated": True, "canonical_last_material_update_at": "not-a-timestamp"},
        {"meaningful_update_validated": True, "canonical_last_material_update_at": "2026-10-11T22:00:00Z"},
    ):
        row = _row("copy-edit", "2026-10-12", **fields)
        assert "<time>Oct 12, 2026</time>" in features._render_story_card(row)
        assert "Updated " not in features._render_story_card(row)
