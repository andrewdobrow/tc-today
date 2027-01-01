import json
from urllib.parse import quote

from scripts.repair_headline_copyedits import repair
from scripts.verify_automatic_publication_transition import violations


SLUG = "2026-12-31-fort-pierce-police-report-cocaine-fentanyl-and-more-than-194000-seized"
OLD = "Fort Pierce police report cocaine, fentanyl and more than $194,000 seized"
NEW = "Fort Pierce police report cocaine, fentanyl and more than $194,000 seized during traffic stop"


def test_headline_extension_is_idempotent_and_retires_on_later_update(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "articles").mkdir()
    config = {"version": 1, "corrections": [{"slug": SLUG, "from": OLD, "to": NEW,
              "all_html": True, "require_current_headline": True}]}
    (tmp_path / "data/headline-copyedits.json").write_text(json.dumps(config), encoding="utf-8")
    archive = tmp_path / "archive.json"
    row = {"slug": SLUG, "canonical_slug": SLUG, "headline": OLD,
           "permalink_origin_headline": OLD, "permalink_origin_date": "2026-12-31",
           "date": "2026-12-31", "image_url": "unchanged.webp",
           "publication_id": "publication:" + SLUG}
    archive.write_text(json.dumps([row]), encoding="utf-8")
    page = tmp_path / "articles" / (SLUG + ".html")
    page.write_text(f'<h1>{OLD}</h1><p>Unchanged body.</p><a href="?title={quote(OLD, safe="")}">Share</a>', encoding="utf-8")
    index = tmp_path / "index.html"
    index.write_text(f"<h2>{OLD}</h2><h2>{NEW}</h2>", encoding="utf-8")

    assert repair(tmp_path)["updated"] == 3
    updated_rows = json.loads(archive.read_text(encoding="utf-8"))
    assert violations([row], updated_rows, {}, {}) == []
    assert updated_rows == [dict(row, headline=NEW)]
    assert page.read_text(encoding="utf-8") == f'<h1>{NEW}</h1><p>Unchanged body.</p><a href="?title={quote(NEW, safe="")}">Share</a>'
    assert index.read_text(encoding="utf-8") == f"<h2>{NEW}</h2><h2>{NEW}</h2>"
    assert repair(tmp_path)["updated"] == 0

    later = OLD + " as investigation widens"
    archive.write_text(json.dumps([dict(row, headline=later)]), encoding="utf-8")
    page.write_text(f"<h1>{later}</h1>", encoding="utf-8")
    assert repair(tmp_path)["updated"] == 0
    assert page.read_text(encoding="utf-8") == f"<h1>{later}</h1>"
