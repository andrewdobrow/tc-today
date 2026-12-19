#!/usr/bin/env python3
"""Place a voluntary reader-support appeal after Read Next and before the newsletter.

Run after article generation and after the existing newsletter-normalization
pass. Only the article's presentation is changed; source copy, URLs, event
identity, and subscription state are untouched. Works with retained pages.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
START = "<!-- TCT_ARTICLE_READER_SUPPORT_START -->"
END = "<!-- TCT_ARTICLE_READER_SUPPORT_END -->"
# Older rendered pages may attach START directly to the article's closing div.
# Consume indentation/newline only for standalone blocks, preserving adjacent HTML.
EXISTING = re.compile(
    r"(?m)(?P<line>^[ \t]*)?" + re.escape(START) + r"[\s\S]*?" + re.escape(END)
    + r"(?(line)[ \t]*(?:\r?\n)?)",
    re.I,
)
ARTICLE_NEWSLETTER = re.compile(
    r'(?P<indent>^[ \t]*)<aside\b(?=[^>]*\bnewsletter-inline-slot--article\b)[^>]*>',
    re.I | re.M,
)
REDIRECT = re.compile(r'<meta\s+[^>]*http-equiv=["\']refresh["\']', re.I)
DONATE_HTML = """<!-- TCT_ARTICLE_READER_SUPPORT_START -->
<section class="tct-article-reader-support" aria-label="Support free local news">
  <div class="tct-article-reader-support__copy">
    <span class="tct-article-reader-support__eyebrow">A NOTE FROM THE PUBLISHER</span>
    <h2>Local news is free to read. It isn't free to produce.</h2>
    <p>I started Treasure Coast Today to give everyone access to local news without a paywall. Advertising covers only a small portion of our operating costs. Reader contributions are essential to keeping our local reporting free and independent.</p>
    <p>If TCT helps you stay informed, please consider contributing $5, $10, $25 or any amount. Thank you for reading.</p>
    <div class="tct-support-signature"><strong>Andrew Dobrow</strong><span>Founder &amp; Publisher</span></div>
  </div>
  <div class="tct-article-reader-support__action">
    <a href="https://donate.stripe.com/4gM5kw9LWfRb7uV6P34ZG01" class="tct-article-reader-support__button"><span aria-hidden="true">&#9829;</span> Make a contribution <span aria-hidden="true">&rarr;</span></a>
    <small>One-time gift of any amount. Secure Stripe checkout.</small>
  </div>
</section>
<!-- TCT_ARTICLE_READER_SUPPORT_END -->"""


def update_article(html: str) -> str:
    if REDIRECT.search(html) or 'name="robots" content="noindex,follow"' in html:
        return html
    # Remove the old appeal (including its indentation), but keep the next
    # module’s indentation and its surrounding article content.
    without_old = EXISTING.sub("", html)
    candidates = list(ARTICLE_NEWSLETTER.finditer(without_old))
    if len(candidates) != 1:
        if not candidates and START not in html:
            return html  # pages not carrying a newsletter are out of scope
        raise ValueError(f"Expected exactly one article newsletter slot, found {len(candidates)}")
    # Prefer the end of Read Next and any topic links; otherwise use the end of a simple body.
    # Fall back to the newsletter for nested/custom layouts.
    match = candidates[0]
    marker = re.search(r'<!-- TCT_ARTICLE_RECIRCULATION_END -->(?:<!-- TCT_ARTICLE_TOPIC_LINKS_START -->.*?<!-- TCT_ARTICLE_TOPIC_LINKS_END -->)?', without_old, re.S)
    if marker and marker.end() < match.start():
        offset = marker.end()
        if without_old[offset:offset+1] == '\n':
            offset += 1
        indent = ''
    else:
        body = re.search(r'<div\b(?=[^>]*class=["\']article-body["\'])[^>]*>.*?</div>', without_old, re.I | re.S)
        if body and body.end() < match.start() and not re.search(r'<div\b', body.group(0).split('>', 1)[1], re.I):
            offset = body.end()
            # Use the existing newline, if any, to keep reruns idempotent.
            if without_old[offset:offset+1] == '\n':
                offset += 1
            indent = ''
        else:
            offset = match.start()
            indent = match.group('indent')
    appeal = "\n".join(indent + line if line else "" for line in DONATE_HTML.split("\n"))
    prefix = without_old[:offset]
    if prefix and not prefix.endswith('\n'):
        prefix += '\n'
    result = prefix + appeal + '\n' + without_old[offset:]
    if result.count(START) != 1 or result.count(END) != 1:
        raise ValueError("Expected exactly one reader-support marker pair")
    return result


def normalize(root: Path = ROOT) -> dict[str, int]:
    directory = root / "articles"
    if not directory.is_dir():
        raise FileNotFoundError(directory)
    scanned = updated = 0
    for path in directory.glob("*.html"):
        scanned += 1
        before = path.read_text(encoding="utf-8")
        after = update_article(before)
        if after != before:
            path.write_text(after, encoding="utf-8")
            updated += 1
    print(f"Article reader-support appeal: scanned={scanned}, updated={updated}")
    return {"scanned": scanned, "updated": updated}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    normalize(args.root)
