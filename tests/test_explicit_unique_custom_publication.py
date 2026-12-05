"""Regression: a shared incident key cannot steal a distinct custom publication."""
import copy
import json

import pytest

from scripts import generate as g
from scripts import repair_firefighter_custom_permalink as recovery


def _items():
    old = {
        "slug": recovery.SLUG,
        "headline": "St. Lucie County Fire District says 3 fired, 2 suspended after hazing investigation",
        "date": "2026-07-18",
        "is_custom": True,
        "editorial_story_id": "custom:old",
        "custom_event_key": "2026-07-st-lucie-firefighter-hazing-discipline",
    }
    slug = "2026-12-05-st-lucie-county-fire-district-reverses-firings-in-hazing-case"
    new = {
        "slug": slug, "_custom_requested_slug": slug,
        "unique_slug": True, "_custom_active_queue": True,
        "headline": recovery.BAD_HEADLINE,
        "body": "Three firefighters will return to the district following the hazing investigation.",
        "custom_id": recovery.BAD_ID,
        "is_custom": True, "authoritative_custom": True,
    }
    return old, new


@pytest.mark.parametrize("unique", [True, False])
def test_known_event_backfill_cannot_steal_explicit_identity(monkeypatch, unique):
    old, new = _items()
    new["unique_slug"] = unique
    before = copy.deepcopy(old)
    monkeypatch.setattr(g, "_known_event_key", lambda text: old["custom_event_key"])
    assert g._backfill_active_custom_archive_authority([old], [new]) == 0
    assert old == before
    target, slug, story_id = g._resolve_custom_publication_target(new, [old], old, new["headline"])
    assert target is None and slug == new["slug"]
    assert story_id != old["editorial_story_id"]


def test_unique_custom_slug_survives_incident_pair_and_ledger():
    old, new = _items()
    assert not g._custom_publication_identity_match(new, old)
    assert not g._published_pair_can_share_permalink(old, new)[0]
    assert not g._publication_ledger_candidate_safe(new)
    assert g._custom_publication_ledger_key(new).startswith("custom-event:")
    published = {**new, "date": "2026-12-05"}
    assert g._custom_publication_identity_match(new, published)


def test_final_gate_checks_original_queue_even_without_writer_receipt(tmp_path):
    _, new = _items()
    (tmp_path / "archive.json").write_text("[]", encoding="utf-8")
    with pytest.raises(RuntimeError, match="Explicit custom publication missing"):
        g.validate_explicit_custom_publications([new], tmp_path)


def test_repair_restores_only_corrupted_july_record_and_is_idempotent(tmp_path):
    (tmp_path / "articles").mkdir()
    page = tmp_path / "articles" / (recovery.SLUG + ".html")
    archive = tmp_path / "archive.json"
    snapshot = tmp_path / "original.txt"
    snapshot.write_text("<h1>" + recovery.ORIGINAL["headline"] + "</h1>", encoding="utf-8")
    page.write_text("<h1>" + recovery.BAD_HEADLINE + "</h1>", encoding="utf-8")
    unrelated = {"slug": "unrelated", "headline": "Unrelated article"}
    corrupt = dict(recovery.ORIGINAL, headline=recovery.BAD_HEADLINE, custom_id=recovery.BAD_ID)
    archive.write_text(json.dumps([unrelated, corrupt]), encoding="utf-8")
    assert recovery.repair(tmp_path, snapshot)
    assert json.loads(archive.read_text(encoding="utf-8")) == [unrelated, recovery.ORIGINAL]
    assert page.read_text(encoding="utf-8") == snapshot.read_text(encoding="utf-8")
    assert not recovery.repair(tmp_path, snapshot)


def test_two_distinct_custom_publications_do_not_share_live_event_identity(monkeypatch):
    old, new = _items()
    monkeypatch.setattr(g, "_known_event_key", lambda text: old["custom_event_key"])
    assert not g._same_event_items(old, new)


def test_final_surface_respects_editor_locked_slug_even_with_shared_incident():
    old, new = _items()
    context = {
        "archive_by_slug": {old["slug"]: old, new["slug"]: new},
        "redirect_map": {},
        "custom_event_canonical_slugs": {g._custom_publication_key(new): old["slug"]},
    }
    result = g._final_canonical_surface_identity(
        new, g._canonical_article_permalink(new["slug"]), context
    )
    assert result["canonical_slug"] == new["slug"]
    assert result["identity_basis"] == "editor_locked_publication"


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_custom_only_import_does_not_initialize_editorial_api_client(provider):
    import os
    import subprocess
    import sys

    env = dict(os.environ, TCT_CUSTOM_ONLY="true", TCT_LLM_PROVIDER=provider,
               OPENAI_API_KEY="", ANTHROPIC_API_KEY="")
    result = subprocess.run(
        [sys.executable, "-c", "from scripts import generate as g; assert g.CUSTOM_ONLY_MODE and g.client is None"],
        env=env, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
