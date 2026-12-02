from pathlib import Path
import json
import re

from scripts.repair_port_plan_editorial_consistency import repair, normalize_social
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


def test_port_plan_migration_is_idempotent_and_keeps_original(tmp_path):
    old, alias = CFG["canonical"], CFG["alias"]
    data = tmp_path / "data"
    data.mkdir()
    articles = tmp_path / "articles"
    articles.mkdir()
    (data / "port-plan-editorial-repair.json").write_text(json.dumps(CFG))
    (data / "canonical-redirects.json").write_text('{"redirects":[]}')
    old_url = f"https://treasurecoast.today/articles/{old}.html"
    image = CFG["original_image"]
    original = (f'<html><head><title>{CFG["original_headline"]}</title>'
                f'<link rel="canonical" href="{old_url}">'
                f'<meta property="og:image" content="{image}"></head><body>'
                f'<h1 class="article-headline">{CFG["original_headline"]}</h1>'
                '<span class="article-published">Published August 11</span>'
                f'<img src="{image}"><div class="article-body"><p>Original report.</p></div></body></html>')
    (articles / f"{old}.html").write_text(original)
    (articles / f"{alias}.html").write_text("<html>duplicate</html>")
    (tmp_path / "_redirects").write_text("")
    old_row = dict(slug=old, headline=CFG["original_headline"], lastmod="2026-08-12",
                   date="2026-08-12", first_published="Tue, 11 Aug 2026 20:21:20 -0400",
                   image_url=image, editorial_story_id="original")
    alias_row = dict(slug=alias, headline=CFG["alias_headline"], lastmod="2026-12-01",
                     image_url=CFG["alias_image"], editorial_story_id="duplicate")
    extras = [dict(slug=e["slug"], headline=e["headline"], source_url=e["source_url"],
                   editorial_story_id="another-duplicate") for e in CFG["additional_aliases"]]
    (tmp_path / "archive.json").write_text(json.dumps([old_row, alias_row, *extras]))
    (tmp_path / "data.json").write_text(json.dumps({"cards":[alias_row, old_row, *extras]}))
    (tmp_path / "news-sitemap.xml").write_text(f"<urlset><url><loc>https://treasurecoast.today/articles/{alias}.html</loc></url></urlset>")
    repair(tmp_path)
    rows = json.loads((tmp_path / "archive.json").read_text())
    assert len(rows) == 1 and rows[0]["slug"] == old
    assert rows[0]["image_url"] == image
    assert rows[0]["first_published"] == old_row["first_published"]
    assert rows[0]["editorial_story_id"] == "original"
    page = (articles / f"{old}.html").read_text()
    assert CFG["headline"] in page and "Museum Pointe" in page
    assert "Original report." not in page
    redirect = (articles / f"{alias}.html").read_text()
    assert old_url in redirect and "noindex,follow" in redirect
    for entry in extras:
        assert old_url in (articles / (entry["slug"] + ".html")).read_text()
        assert any(h["source_url"] == entry["source_url"] for h in rows[0]["source_history"])
    manifest = json.loads((data / "canonical-redirects.json").read_text())
    assert {x["source_slug"] for x in manifest["redirects"]} == {alias, *(e["slug"] for e in extras)}
    assert alias not in (tmp_path / "news-sitemap.xml").read_text()
    assert len(json.loads((tmp_path / "data.json").read_text())["cards"]) == 1
    snapshot = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    repair(tmp_path)
    assert all(p.read_bytes() == v for p, v in snapshot.items())
