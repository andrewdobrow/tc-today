"""Fail closed if either recovered article is again redirected or omitted."""
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
SLUGS = {
    "2026-12-27-port-st-lucie-crash-kills-one-sends-two-to-hospital",
    "2026-11-15-teen-airlifted-after-e-bike-and-vehicle-crash-on-us-highway-1-in-jensen-beach",
}

def verify():
    archive = json.loads((ROOT / "archive.json").read_text())
    manifest = json.loads((ROOT / "data/canonical-redirects.json").read_text())
    redirects = {x["source_slug"] for x in manifest["redirects"]}
    rules = (ROOT / "_redirects").read_text().splitlines()
    for slug in SLUGS:
        rows = [r for r in archive if r.get("slug") == slug]
        assert len(rows) == 1 and rows[0].get("canonical_slug") == slug, slug
        page = (ROOT / "articles" / f"{slug}.html").read_text()
        assert f'<link rel="canonical" href="https://treasurecoast.today/articles/{slug}.html">' in page, slug
        assert not re.search(r'http-equiv=["\']refresh', page, re.I), slug
        assert slug not in redirects and not any(x.startswith(f"/articles/{slug}.html ") for x in rules), slug
        assert f"/articles/{slug}.html" in (ROOT / "archive.html").read_text(), slug
        assert f"/articles/{slug}.html" in (ROOT / "sitemap.xml").read_text(), slug
    print("Both recovered permalinks verified")

if __name__ == "__main__":
    verify()
