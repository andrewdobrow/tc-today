"""Canonical material-update receipts must survive every publishing path."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from scripts.sync_article_update_timestamps import reconcile_article, run
from scripts.build_audience_features import _ensure_newsarticle_schema

NOW = datetime(2026, 12, 10, 3, tzinfo=timezone.utc)
SLUG = "2026-12-02-fort-pierce-kings-landing-development-agreement-assignment"
PUB = "2026-12-02T17:19:31-05:00"
MOD = "2026-12-09T21:20:23-05:00"
ROW = {"slug": SLUG, "canonical_slug": SLUG, "headline": "Example",
       "canonical_first_published_at": "Wed, 02 Dec 2026 17:19:31 -0500",
       "canonical_last_material_update_at": "2026-12-10T02:20:23Z",
       "meaningful_update_validated": True}


def page(slug=SLUG):
    schema = {"@type": "NewsArticle", "datePublished": PUB, "dateModified": PUB,
              "headline": "Example", "author": {"name": "Andrew Dobrow"}}
    return ('<html><head><link rel="canonical" href="https://treasurecoast.today/articles/'
            + slug + '.html"><meta property="article:published_time" content="' + PUB
            + '"><meta property="article:modified_time" content="' + PUB
            + '"><script type="application/ld+json">' + json.dumps(schema)
            + '</script></head><body><div class="article-times">\n'
            '        <span class="article-published">Published December 2, 2026 at 5:19 PM ET</span>\n'
            '      </div><div class="article-body">Keep this copy exactly.</div></body></html>')


def test_validated_receipt_repairs_all_surfaces_and_is_idempotent():
    before = page()
    after = reconcile_article(before, ROW, now=NOW)
    assert f'<meta property="article:modified_time" content="{MOD}">' in after
    assert f'<meta property="article:published_time" content="{PUB}">' in after
    schema = json.loads(re.search(r'<script[^>]+>(.*?)</script>', after).group(1))
    assert schema["datePublished"] == PUB and schema["dateModified"] == MOD
    assert schema["author"] == {"name": "Andrew Dobrow"}
    assert '<span class="article-updated">Updated December 9, 2026 at 9:20 PM ET</span>' in after
    assert after.count('class="article-updated"') == 1
    assert after.split('<div class="article-body">')[1] == before.split('<div class="article-body">')[1]
    assert reconcile_article(after, ROW, now=NOW) == after


def test_no_fabricated_updates_or_redirect_rewrites():
    before = page()
    for row in [
        {**ROW, "meaningful_update_validated": False, "lastmod": "2026-12-09"},
        {**ROW, "canonical_last_material_update_at": "", "updated_at": MOD},
        {**ROW, "canonical_last_material_update_at": "2026-12-01T00:00:00Z"},
        {**ROW, "canonical_last_material_update_at": "2026-12-11T00:00:00Z"},
        {**ROW, "canonical_slug": "another-story"},
    ]:
        assert reconcile_article(before, row, now=NOW) == before
    assert reconcile_article(page("another-story"), ROW, now=NOW) == page("another-story")


def test_archive_wide_reconciliation_and_final_check(tmp_path):
    import pytest
    (tmp_path / "articles").mkdir()
    other = "2026-12-02-another-story"
    ordinary = "2026-12-02-ordinary-story"
    rows = [ROW, {**ROW, "slug": other, "canonical_slug": other},
            {**ROW, "slug": ordinary, "canonical_slug": ordinary, "meaningful_update_validated": False}]
    (tmp_path / "archive.json").write_text(json.dumps(rows))
    for row in rows:
        (tmp_path / "articles" / (row["slug"] + ".html")).write_text(page(row["slug"]))
    with pytest.raises(RuntimeError, match="metadata/byline drift"):
        run(tmp_path, check=True, now=NOW)
    assert set(run(tmp_path, now=NOW)["changed"]) == {SLUG, other}
    assert run(tmp_path, check=True, now=NOW)["changed"] == []
    assert (tmp_path / "articles" / (ordinary + ".html")).read_text() == page(ordinary)


def test_audience_schema_prefers_validated_archive_receipt():
    # Dates are fixed historical receipts, not the test's execution time.
    after = _ensure_newsarticle_schema(page(), ROW)
    schema = json.loads(re.search(r'<script[^>]+>(.*?)</script>', after).group(1))
    assert schema["datePublished"] == PUB
    assert schema["dateModified"] == MOD


def test_all_workflows_reconcile_after_final_rendering():
    root = Path(__file__).resolve().parents[1]
    update = (root / ".github/workflows/update.yml").read_text()
    deploy = (root / ".github/workflows/deploy-site-hotfix.yml").read_text()
    script = "python scripts/sync_article_update_timestamps.py"
    assert update.index(script) < update.index("name: Commit and push")
    for content in (update, deploy):
        assert content.index(script, content.index("name: Apply approved TCT V8 presentation")) < content.index("name: Browser smoke test")
        assert script + " --check" in content
