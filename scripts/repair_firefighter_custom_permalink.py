#!/usr/bin/env python3
"""Restore only the Dec 5 misbound July 18 hazing publication.

The snapshot is from the last pre-corruption commit 20543a7309a66e868f324561732669e2e2d626ca.
This is idempotent and does not restore stale versions over later editorial edits.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SLUG = "2026-07-18-st-lucie-county-fire-district-says-3-fired-2-suspended-after-hazing-investigatio"
BAD_HEADLINE = "St. Lucie County Fire District reverses firings in hazing case"
BAD_ID = "st-lucie-fire-district-hazing-reinstatements-dec-2026"
ORIGINAL = json.loads(r'''{
  "slug": "2026-07-18-st-lucie-county-fire-district-says-3-fired-2-suspended-after-hazing-investigatio",
  "headline": "St. Lucie County Fire District says 3 fired, 2 suspended after hazing investigation",
  "teaser": "The St. Lucie County Fire District says it terminated three employees and suspended two others following an independent investigation into allegations that senior personnel used a",
  "category_key": "st_lucie",
  "category_label": "St. Lucie County",
  "date": "2026-07-18",
  "lastmod": "2026-07-19",
  "first_published": "Sat, 18 Jul 2026 13:41:16 -0400",
  "image_url": "https://treasurecoast.today/images/stluciefire.png",
  "feed_url": "",
  "source_url": "https://treasurecoast.today/",
  "is_weather_alert": false,
  "is_custom": true,
  "ranking_eligible": true,
  "legacy_identity_status": "identified",
  "category_keys": [
    "st_lucie"
  ],
  "county_keys": [
    "st_lucie"
  ],
  "publication_id": "publication:01b746c161dc7ac570e03146",
  "canonical_slug": "2026-07-18-st-lucie-county-fire-district-says-3-fired-2-suspended-after-hazing-investigatio",
  "canonical_publication_id": "publication:01b746c161dc7ac570e03146",
  "editorial_story_id": "custom:1f03da7df8df935adc1277bc5e995626",
  "identity_origin": "authoritative_custom_archive_backfill",
  "_event_identity_snapshot": {
    "schema_version": "1.0",
    "origin": "legacy_archive_derived",
    "source_url": "",
    "source_headline": "St. Lucie County Fire District says 3 fired, 2 suspended after hazing investigation",
    "source_published": "2026-07-18",
    "incident_anchor": "",
    "known_event_key": "2026-07-st-lucie-firefighter-hazing-discipline",
    "locality": [
      "st-lucie",
      "st-lucie-county"
    ],
    "event_families": [],
    "people": [],
    "precise_locations": [],
    "agencies": [],
    "subject_phrases": [
      "district-fired-suspend",
      "district-fired-suspend-hazing",
      "fire-district-fired",
      "fire-district-fired-suspend",
      "fired-suspend-hazing",
      "fired-suspend-hazing-investigation",
      "suspend-hazing-investigation"
    ],
    "headline_topic_tokens": [
      "district",
      "fire",
      "fired",
      "hazing",
      "investigation",
      "suspend"
    ],
    "distinctive_tokens": [
      "allegation",
      "district",
      "employe",
      "fire",
      "fired",
      "follow",
      "hazing",
      "independent",
      "investigation",
      "other",
      "personnel",
      "senior",
      "suspend",
      "terminat",
      "three",
      "two",
      "used"
    ]
  }
}''')


def repair(root=ROOT, snapshot=None):
    root = Path(root)
    archive_path = root / "archive.json"
    page = root / "articles" / (SLUG + ".html")
    archive = json.loads(archive_path.read_text(encoding="utf-8"))
    rows = [i for i, row in enumerate(archive) if row.get("slug") == SLUG]
    if len(rows) != 1:
        raise RuntimeError("Expected exactly one original July 18 firefighter archive row")
    idx = rows[0]
    row = archive[idx]
    if row.get("headline") != BAD_HEADLINE:
        return False
    if row.get("custom_id") != BAD_ID:
        raise RuntimeError("Unexpected firefighter archive identity; refusing destructive repair")
    source = Path(snapshot or ROOT / "scripts/fixtures/firefighter-july-18-original.html.txt")
    original_html = source.read_text(encoding="utf-8")
    if ORIGINAL["headline"] not in original_html or BAD_HEADLINE in original_html:
        raise RuntimeError("Invalid July 18 firefighter recovery snapshot")
    archive[idx] = dict(ORIGINAL)
    page.write_text(original_html, encoding="utf-8")
    archive_path.write_text(json.dumps(archive, indent=2, ensure_ascii=False), encoding="utf-8")
    print("Restored original July 18 firefighter article and archive metadata")
    return True


if __name__ == "__main__":
    repair()
