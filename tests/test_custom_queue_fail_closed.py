from __future__ import annotations

import importlib
import json
import os
import sys
import types
from pathlib import Path

import pytest


def _load_generate():
    if "feedparser" not in sys.modules:
        feedparser = types.ModuleType("feedparser")
        feedparser.parse = lambda *args, **kwargs: types.SimpleNamespace(entries=[])
        sys.modules["feedparser"] = feedparser
    if "anthropic" not in sys.modules:
        anthropic = types.ModuleType("anthropic")

        class _Anthropic:
            def __init__(self, *args, **kwargs):
                self.messages = types.SimpleNamespace(create=lambda **kwargs: None)

        anthropic.Anthropic = _Anthropic
        sys.modules["anthropic"] = anthropic
    os.environ.setdefault("ANTHROPIC_API_KEY", "offline-test-key")
    return importlib.import_module("scripts.generate")


def test_malformed_custom_queue_fails_closed(tmp_path, monkeypatch):
    g = _load_generate()
    monkeypatch.setattr(g, "OUTPUT_DIR", tmp_path)
    (tmp_path / "custom_articles.json").write_text(
        '[{"headline":"One","body":"copy","category":"florida"}\n'
        '{"headline":"Two","body":"copy","category":"florida"}]',
        encoding="utf-8",
    )

    with pytest.raises(RuntimeError, match=r"invalid JSON at line 2, column 1"):
        g.load_custom_articles()


def test_wrong_top_level_custom_queue_fails_closed(tmp_path, monkeypatch):
    g = _load_generate()
    monkeypatch.setattr(g, "OUTPUT_DIR", tmp_path)
    (tmp_path / "custom_articles.json").write_text("{}", encoding="utf-8")

    with pytest.raises(RuntimeError, match="top-level JSON array"):
        g.load_custom_articles()


def test_invalid_custom_item_fails_instead_of_disappearing(tmp_path, monkeypatch):
    g = _load_generate()
    monkeypatch.setattr(g, "OUTPUT_DIR", tmp_path)
    (tmp_path / "custom_articles.json").write_text(
        json.dumps([{"headline": "Missing body", "category": "florida"}]),
        encoding="utf-8",
    )

    with pytest.raises(RuntimeError, match="missing non-empty body"):
        g.load_custom_articles()


def test_duplicate_exact_headline_fails_closed(tmp_path, monkeypatch):
    g = _load_generate()
    monkeypatch.setattr(g, "OUTPUT_DIR", tmp_path)
    item = {"headline": "Same headline", "body": "copy", "category": "florida"}
    (tmp_path / "custom_articles.json").write_text(
        json.dumps([item, item]), encoding="utf-8"
    )

    with pytest.raises(RuntimeError, match="exact headline more than once"):
        g.load_custom_articles()


def test_package_validator_reports_queue_parse_location(tmp_path):
    from scripts.validate_package import validate_custom_queue

    path = tmp_path / "custom_articles.json"
    path.write_text('[{"headline":"One"}\n{"headline":"Two"}]', encoding="utf-8")

    errors = validate_custom_queue(path)
    assert errors == [
        "custom_articles.json invalid JSON at line 2, column 1: "
        "Expecting ',' delimiter"
    ]


def test_repository_custom_queue_satisfies_validation_contract():
    from scripts.validate_package import validate_custom_queue

    # Editorial queue contents are expected to grow and change. CI validates the
    # queue structure instead of hard-coding an exact set of active headlines.
    assert validate_custom_queue(Path("custom_articles.json")) == []


def test_duplicate_requested_slug_fails_generator_loading(tmp_path, monkeypatch):
    g = _load_generate()
    monkeypatch.setattr(g, "OUTPUT_DIR", tmp_path)
    rows = [
        {
            "headline": "First article",
            "body": "copy",
            "category": "florida",
            "slug": "same-custom-slug",
        },
        {
            "headline": "Second article",
            "body": "copy",
            "category": "sports",
            "slug": "same-custom-slug",
        },
    ]
    (tmp_path / "custom_articles.json").write_text(
        json.dumps(rows), encoding="utf-8"
    )

    with pytest.raises(RuntimeError, match="reuses slug"):
        g.load_custom_articles()


def test_duplicate_requested_slug_fails_package_validation(tmp_path):
    from scripts.validate_package import validate_custom_queue

    rows = [
        {
            "headline": "First article",
            "body": "copy",
            "category": "florida",
            "slug": "same-custom-slug",
        },
        {
            "headline": "Second article",
            "body": "copy",
            "category": "sports",
            "slug": "same-custom-slug",
        },
    ]
    path = tmp_path / "custom_articles.json"
    path.write_text(json.dumps(rows), encoding="utf-8")

    errors = validate_custom_queue(path)
    assert len(errors) == 1
    assert "reuses slug 'same-custom-slug'" in errors[0]

def test_loader_holds_future_entries_and_releases_only_due(tmp_path, monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    g = _load_generate()
    monkeypatch.setattr(g, "OUTPUT_DIR", tmp_path)
    rows = [dict(headline=f"Scheduled article {n}", body=f"Copy {n}", category="martin",
                 slug=f"scheduled-{n}", custom_id=f"scheduled-{n}",
                 publish_on="2026-12-19", publish_at=f"2026-12-19T{hour}:00")
            for n, hour in enumerate(("08", "11", "14"))]
    (tmp_path / "custom_articles.json").write_text(json.dumps(rows))
    et = ZoneInfo("America/New_York")
    before = datetime(2026, 12, 19, 7, 59, tzinfo=et)
    noon = datetime(2026, 12, 19, 12, 0, tzinfo=et)
    assert g.load_custom_articles(now_et=before) == []
    assert {row["custom_id"] for row in g.load_custom_articles(now_et=noon)} == {"scheduled-0", "scheduled-1"}
