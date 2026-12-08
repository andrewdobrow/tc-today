#!/usr/bin/env python3
"""Replace the retired masthead Morning Brief promo with the official App Store badge.

Runs after article/event generation and also in deploy-only, so archived pages,
regional landing pages, and untouched pages all receive the same masthead.
Keep inline Kit newsletter signup forms, and load the sitewide Kit popup
through its official embed without any TCT-controlled display behavior.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
APP_URL = "https://apps.apple.com/us/app/treasure-coast-today/id6821545564"
BADGE_URL = "https://developer.apple.com/assets/elements/badges/download-on-the-app-store.svg"

APP_BADGE = (
    f'<a class="masthead-app-store" href="{APP_URL}" '
    'aria-label="Download Treasure Coast Today on the App Store" rel="noopener">'
    f'<img src="{BADGE_URL}" alt="Download on the App Store" '
    'width="135" height="40" decoding="async"></a>'
)
MOBILE_LINK = (
    f'<a href="{APP_URL}" class="mobile-nav-link" data-tct-app-store-link>'
    'Get the TCT iPhone App</a>'
)
LEGACY_MASTHEAD = re.compile(
    r'<a\b[^>]*\bclass="masthead-newsletter"[^>]*>.*?</a>',
    re.I | re.S,
)
MOBILE_EVENTS_LINK = re.compile(r'<a href="/events\.html" class="mobile-nav-link[^"]*"[^>]*>Events</a>', re.I)


CSS_ASSET_VERSION = re.search(
    r'ASSET_VERSION = "([^"]+)"',
    (ROOT / "scripts/build_audience_features.py").read_text(encoding="utf-8"),
)
if CSS_ASSET_VERSION is None:
    raise RuntimeError("Unable to resolve TCT shared CSS version")
CSS_ASSET_VERSION = CSS_ASSET_VERSION.group(1)
CSS_REFERENCE = re.compile(r'(/style\.css\?v=)\d+(?:\.\d+)+')
JS_REFERENCE = re.compile(r'(/main\.js\?v=)\d+(?:\.\d+)+')

# Exact Kit embed: Kit handles timing, targeting, frequency and dismissal.
# The inline Morning Brief forms use other UIDs and remain untouched.
KIT_MODAL_EMBED = (
    '<script async data-uid="bdf645fbde" '
    'src="https://treasure-coast-today.kit.com/bdf645fbde/index.js"></script>'
)
KIT_MODAL_SCRIPT = re.compile(
    r"""[ \t]*<script\b(?=[^>]*(?:\bdata-uid\s*=\s*["'](?:be625cadfe|bdf645fbde)["']|\bsrc\s*=\s*["']https://treasure-coast-today\.kit\.com/(?:be625cadfe|bdf645fbde)/index\.js["']))[^>]*>\s*</script>[ \t]*(?:\r?\n)?""",
    re.I,
)
MAIN_JS_SCRIPT = re.compile(
    r"""<script\b[^>]*src=["']/main\.js(?:\?[^"']*)?["'][^>]*></script>""",
    re.I,
)


def ensure_kit_modal_embed(html: str) -> str:
    """Insert one official Kit script per TCT page, without manual triggers."""
    if 'site-masthead' not in html or not re.search(r"</body\s*>", html, re.I):
        return html
    matches = KIT_MODAL_SCRIPT.findall(html)
    if len(matches) == 1 and KIT_MODAL_EMBED in html:
        return html
    clean = KIT_MODAL_SCRIPT.sub("", html)
    match = MAIN_JS_SCRIPT.search(clean)
    if match:
        return clean[:match.start()] + KIT_MODAL_EMBED + "\n  " + clean[match.start():]
    return re.sub(r"</body\s*>", KIT_MODAL_EMBED + "\n</body>", clean, count=1, flags=re.I)


def replace_header_promo(html: str) -> str:
    # Only replace the header promo, not the independent newsletter signups.
    updated = LEGACY_MASTHEAD.sub(APP_BADGE, html)
    if ('id="tct-mobile-nav"' in updated
            and 'data-tct-app-store-link' not in updated):
        updated = MOBILE_EVENTS_LINK.sub(
            lambda match: MOBILE_LINK + "\n          " + match.group(0),
            updated,
            count=1,
        )
    if 'class="masthead-app-store"' in updated:
        # Older archives may still reference cached CSS that doesn't know the
        # new badge. Ensure every served page gets the current mobile layout.
        updated = CSS_REFERENCE.sub(
            lambda match: match.group(1) + CSS_ASSET_VERSION, updated
        )
    # A cached syntactically invalid main.js disabled the hamburger and Kit's
    # original loader. Always advance the shared JS cache version sitewide.
    updated = JS_REFERENCE.sub(
        lambda match: match.group(1) + CSS_ASSET_VERSION, updated
    )
    return ensure_kit_modal_embed(updated)


def reconcile(root: Path = ROOT) -> dict[str, int]:
    scanned = updated = 0
    for path in root.rglob("*.html"):
        if any(part.startswith(".") or part in ("node_modules", "venv", "__pycache__")
               for part in path.relative_to(root).parts):
            continue
        scanned += 1
        before = path.read_text(encoding="utf-8")
        after = replace_header_promo(before)
        if before != after:
            path.write_text(after, encoding="utf-8")
            updated += 1
    print(f"App Store masthead: scanned={scanned}, updated={updated}")
    return {"scanned": scanned, "updated": updated}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    reconcile(args.root)
