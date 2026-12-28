#!/usr/bin/env python3
"""Verify the reviewed historical permalink audit before Pages publication."""
import json
import re
from pathlib import Path

root = Path(__file__).resolve().parents[1]
report = json.loads((root / "data/published-permalink-audit-2026-12-28.json").read_text())
archive = {r["slug"]: r for r in json.loads((root / "archive.json").read_text())}
manifest = {r["source_slug"]: r["target_slug"] for r in json.loads((root / "data/canonical-redirects.json").read_text())["redirects"]}
host = {p[0]: p[1] for line in (root / "_redirects").read_text().splitlines() if len(p := line.split()) >= 2}
index = json.loads((root / "data/story-index.json").read_text())["stories"]
sitemap = (root / "sitemap.xml").read_text()
archive_html = (root / "archive.html").read_text()

for item in report["restored"]:
    slug = item["source_slug"]
    path = f"/articles/{slug}.html"
    html = (root / path[1:]).read_text()
    assert slug in archive, f"{slug}: missing archive row"
    assert slug not in manifest and path not in host, f"{slug}: historic redirect reappeared"
    assert slug in index and path in sitemap and path in archive_html, f"{slug}: article discovery missing"
    assert f'rel="canonical" href="https://treasurecoast.today{path}"' in html, f"{slug}: wrong page canonical"
    assert not re.search(r'http-equiv=["\']refresh', html, re.I), f"{slug}: redirect stub"
    assert "<h1" in html and '<div class="article-body">' in html, f"{slug}: missing article content"
    assert archive[slug]["date"] == item["original_date"], f"{slug}: archival date changed"

for item in report["retargeted"]:
    slug, target = item["source_slug"], item["new_target"]
    path, destination = f"/articles/{slug}.html", f"/articles/{target}.html"
    html = (root / path[1:]).read_text()
    assert manifest.get(slug) == target and host.get(path) == destination, f"{slug}: mapping mismatch"
    assert target in archive and f'https://treasurecoast.today{destination}' in html, f"{slug}: incorrect target"
    assert target not in manifest, f"{slug}: destination is itself a redirect"
    assert item["old_target"] + ".html" not in html, f"{slug}: old wrong target persists"

print(f"Verified {len(report['restored'])} historic articles and {len(report['retargeted'])} corrected aliases")
