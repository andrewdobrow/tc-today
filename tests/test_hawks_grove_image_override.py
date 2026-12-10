"""Keep the editor-selected Hawks Grove image on the canonical story."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SLUG = "2026-12-09-indian-river-county-hawks-grove-96-home-development"
IMAGE = "https://treasurecoast.today/images/hawks-grove.png"
OLD = "https://images.treasurecoast.today/articles/d4/d4810d68381eb7e203fcb3cc35c7ff8fa0e39819c485d141bfb8fc1380a9fa90.png"


def test_hawks_grove_editorial_image_authority():
    assert (ROOT / "images/hawks-grove.png").is_file()
    overrides = json.loads((ROOT / "data/article-image-overrides.json").read_text())["overrides"]
    assert overrides[SLUG]["image_url"] == IMAGE
    custom = json.loads((ROOT / "custom_articles.json").read_text())
    assert all(row["image_url"] == IMAGE for row in custom if row.get("slug") == SLUG)
    page = (ROOT / "articles" / (SLUG + ".html")).read_text()
    assert OLD not in page
    assert f'<meta property="og:image" content="{IMAGE}">' in page
    assert f'<meta name="twitter:image" content="{IMAGE}">' in page
    assert f'<figure class="article-hero-image"><img src="{IMAGE}"' in page
    for item in re.findall(r"<item>.*?</item>", (ROOT / "feed.xml").read_text(), re.S):
        if SLUG in item:
            assert IMAGE in item
    home = (ROOT / "index.html").read_text()
    for link in re.findall(r'<a\b[^>]*href="[^"]*/articles/' + re.escape(SLUG) + r'\.html"[^>]*>.*?</a>', home, re.S):
        if "<img " in link:
            assert IMAGE in link


def test_hawks_grove_archive_override(tmp_path):
    from scripts.sync_editorial_image_archive import sync_archive
    (tmp_path / "data").mkdir()
    (tmp_path / "data/article-image-overrides.json").write_text(json.dumps({"overrides": {SLUG: {"image_url": IMAGE}}}))
    (tmp_path / "archive.json").write_text(json.dumps([{"slug": SLUG, "image_url": OLD}, {"slug": "other", "image_url": OLD}]))
    assert sync_archive(tmp_path) == (1, 1)
    rows = json.loads((tmp_path / "archive.json").read_text())
    assert rows[0]["image_url"] == rows[0]["rss_social_image_url"] == IMAGE
    assert rows[1]["image_url"] == OLD
