"""Verify the retained Evergreen correction without requiring verbatim prose."""
from html import unescape
from html.parser import HTMLParser
import json
from pathlib import Path
import re

SLUG = "2026-11-24-four-arrested-after-evergreen-club-burglary-in-palm-city-residents-asked-to-chec"


class ArticleBody(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag == "div":
            if self.depth:
                self.depth += 1
            elif "article-body" in dict(attrs).get("class", "").split():
                self.depth = 1

    def handle_endtag(self, tag):
        if tag == "div" and self.depth:
            self.depth -= 1

    def handle_data(self, data):
        if self.depth:
            self.parts.append(data)


def normalize(text):
    return " ".join(unescape(text).casefold().split())


def verify_page(page):
    # Keep the original whole-page veto, including metadata and JSON-LD.
    decoded = normalize(re.sub(r"<[^>]*>", " ", unescape(page)))
    if "bradley martin" in decoded or "bradley martin" in normalize(page):
        raise ValueError("Unrelated criminal allegation remains in public article")
    parser = ArticleBody()
    parser.feed(page)
    body = normalize(" ".join(parser.parts))
    # Check stable incident facts, not an exact sentence or lead position.
    checks = {
        "Evergreen Club": r"\bevergreen club\b",
        "Palm City": r"\bpalm city\b",
        "Jacksonville": r"\bjacksonville\b",
        "four people": r"\b(?:four|4)\s+(?:men|people|suspects|individuals|persons|defendants)\b",
        "arrest or custody": r"\b(?:arrest\w*|custody|apprehend\w*|detain\w*)\b",
        "burglary or home invasion": r"\b(?:burglar\w*|home[- ]invasion|break[- ]in)\b",
    }
    missing = [fact for fact, pattern in checks.items() if not re.search(pattern, body)]
    if missing:
        raise ValueError("Correct burglary story is missing incident facts: " + ", ".join(missing))


def verify(root):
    root = Path(root)
    verify_page((root / "articles" / (SLUG + ".html")).read_text(encoding="utf-8"))
    overrides = json.loads((root / "data/article-content-overrides.json").read_text(encoding="utf-8"))
    entry = overrides.get("overrides", {}).get(SLUG, {})
    if not any("bradley martin" in normalize(item.get("from", "")) and not item.get("to")
               for item in entry.get("body_replacements", [])):
        raise ValueError("Permanent editorial correction is missing")
    for path in ("tests/test_evergreen_cross_story_source_integrity.py", "tct_engine/critical_source_facts.py"):
        if not (root / path).is_file():
            raise ValueError("Editorial safeguard missing: " + path)


if __name__ == "__main__":
    verify(Path(__file__).resolve().parents[1])
    print("Retained Evergreen editorial correction verified")
