"""Apply exact-match headline copyedits without locking future editorial updates.

This small idempotent repair runs in both regular Update and Deploy Only, so
the archived story, its canonical HTML and the front page/news surfaces agree.
Only an exact *old* headline is replaced; a subsequent material update with a
different headline will not be overwritten.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
CONFIG = "data/headline-copyedits.json"

# These are historical publication ownership metadata, not display copy. Keep
# their original JSON bytes even when they contain the headline being changed.
# A string-token pattern also handles escaped quotes/backslashes in old titles.
_IMMUTABLE_JSON_FIELD = re.compile(
    r'("(?:slug|canonical_slug|publication_id|canonical_publication_id|'
    r'permalink_origin_headline|permalink_origin_date|date|'
    r'canonical_first_published_at|first_published)"\s*:\s*"(?:\\.|[^"\\])*")'
)


def _replace_copyedit(text: str, old: str, new: str) -> str:
    # When a headline is extended, the corrected headline still contains the
    # original. Match the corrected form first so repeat runs are idempotent.
    if old in new:
        return re.sub(f"{re.escape(new)}|{re.escape(old)}", lambda _: new, text)
    return text.replace(old, new)


def _replace_json_copyedit(text: str, old: str, new: str) -> str:
    # Splitting on the protected key/value pairs preserves serialization and
    # legacy escaped-text mappings without mutating permalink identity.
    parts = _IMMUTABLE_JSON_FIELD.split(text)
    parts[::2] = [_replace_copyedit(part, old, new) for part in parts[::2]]
    return "".join(parts)


def repair(root: Path = ROOT) -> dict[str, int]:
    root = Path(root)
    config = root / CONFIG
    if not config.is_file():
        return {"scanned": 0, "updated": 0}
    payload = json.loads(config.read_text(encoding="utf-8"))
    corrections = payload.get("corrections", [])
    # New headline-only corrections are scoped to the current canonical owner.
    # Once that headline evolves through substantive reporting, retire the old
    # copyedit rather than rewriting a substring of the new headline.
    if any(entry.get("require_current_headline") for entry in corrections):
        archive_path = root / "archive.json"
        rows = json.loads(archive_path.read_text(encoding="utf-8")) if archive_path.is_file() else []
        owners = {}
        for row in rows:
            if isinstance(row, dict):
                owners.setdefault(row.get("slug"), []).append(row.get("headline"))
        corrections = [
            entry for entry in corrections
            if not entry.get("require_current_headline")
            or (len(owners.get(entry["slug"], [])) == 1
                and owners[entry["slug"]][0] in (entry["from"], entry["to"]))
        ]
    paths = {
        root / "archive.json",
        root / "data.json",
        root / "index.html",
        root / "feed.xml",
        root / "news-sitemap.xml",
        root / "data" / "story-index.json",
        root / "data" / "top-news-app-feed.json",
    }
    for entry in corrections:
        slug = str(entry["slug"]).strip()
        if not slug or "/" in slug or "\\" in slug or ".." in slug:
            raise ValueError("Invalid article slug in headline copyedit")
        paths.add(root / "articles" / (slug + ".html"))
    primary_paths = set(paths)
    if any(entry.get("all_html") for entry in corrections):
        paths.update(root.rglob("*.html"))
    scanned = updated = 0
    for path in sorted(paths):
        if not path.is_file():
            continue
        scanned += 1
        before = path.read_text(encoding="utf-8")
        after = before
        for entry in corrections:
            if path not in primary_paths and not entry.get("all_html"):
                continue
            old = str(entry["from"])
            new = str(entry["to"])
            if not old or not new or old == new:
                raise ValueError("Invalid headline copyedit mapping")
            if path.suffix == ".json":
                after = _replace_json_copyedit(after, old, new)
            else:
                after = _replace_copyedit(after, old, new)
            if entry.get("all_html") and path.suffix == ".html":
                after = _replace_copyedit(after, quote(old, safe=""), quote(new, safe=""))
        if after != before:
            path.write_text(after, encoding="utf-8")
            updated += 1
    print(f"Headline copyedits: scanned={scanned}, updated={updated}")
    return {"scanned": scanned, "updated": updated}


if __name__ == "__main__":
    repair()
