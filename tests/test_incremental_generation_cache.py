from __future__ import annotations

import importlib
import json
import os
import sys
import types
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path


def _load_generate_module():
    if "feedparser" not in sys.modules:
        feedparser = types.ModuleType("feedparser")
        feedparser.parse = lambda *args, **kwargs: types.SimpleNamespace(entries=[])
        sys.modules["feedparser"] = feedparser
    if "anthropic" not in sys.modules:
        anthropic = types.ModuleType("anthropic")

        class _Anthropic:
            def __init__(self, *args, **kwargs):
                self.messages = types.SimpleNamespace(
                    create=lambda **kwargs: (_ for _ in ()).throw(RuntimeError("unexpected Claude call"))
                )

        anthropic.Anthropic = _Anthropic
        sys.modules["anthropic"] = anthropic
    os.environ.setdefault("ANTHROPIC_API_KEY", "offline-test-key")
    return importlib.import_module("scripts.generate")


class _Response:
    def __init__(self, text: str):
        self.status_code = 200
        self.text = text
        self.content = [types.SimpleNamespace(text=text)]


def _article_text() -> str:
    sentences = []
    for index in range(20):
        sentences.append(
            f"Sentence {index} contains enough verified local reporting words to survive the article extraction cleanup filter today."
        )
    return " ".join(sentences)


def _publishable_body(words: int) -> str:
    first = " ".join(["verified"] * (words // 2)) + "."
    second = " ".join(["reported"] * (words - words // 2)) + "."
    return first + "\n\n" + second


def test_source_text_cache_avoids_second_network_fetch(tmp_path: Path, monkeypatch):
    generate = _load_generate_module()
    cache = generate.PersistentGenerationCache(tmp_path / "generation-cache.json")
    monkeypatch.setattr(generate, "GENERATION_CACHE", cache)

    calls = []
    html = f'<script type="application/ld+json">{json.dumps({"articleBody": _article_text()})}</script>'

    def fake_get(*args, **kwargs):
        calls.append((args, kwargs))
        return _Response(html)

    monkeypatch.setattr(generate.requests, "get", fake_get)
    first = generate.fetch_article_text(
        "https://example.com/story?utm_source=rss",
        content_hint="stable-feed-fingerprint",
    )
    second = generate.fetch_article_text(
        "https://example.com/story",
        content_hint="stable-feed-fingerprint",
    )

    assert len(first.split()) >= 140
    assert second == first
    assert len(calls) == 1


def test_source_hint_change_invalidates_cached_text(tmp_path: Path, monkeypatch):
    generate = _load_generate_module()
    cache = generate.PersistentGenerationCache(tmp_path / "generation-cache.json")
    monkeypatch.setattr(generate, "GENERATION_CACHE", cache)

    calls = []

    def fake_get(*args, **kwargs):
        calls.append((args, kwargs))
        html = f'<script type="application/ld+json">{json.dumps({"articleBody": _article_text()})}</script>'
        return _Response(html)

    monkeypatch.setattr(generate.requests, "get", fake_get)
    generate.fetch_article_text("https://example.com/story", content_hint="version-one")
    generate.fetch_article_text("https://example.com/story", content_hint="version-two")

    assert len(calls) == 2


def test_classification_only_sends_cache_misses_to_claude(tmp_path: Path, monkeypatch):
    generate = _load_generate_module()
    cache = generate.PersistentGenerationCache(tmp_path / "generation-cache.json")
    monkeypatch.setattr(generate, "GENERATION_CACHE", cache)

    cached_story = {"title": "Cached Stuart council story", "summary": "A Stuart council vote affected residents."}
    cached_key = generate._classification_cache_key(cached_story)
    cache.put(
        "classifications",
        cached_key,
        {"title": cached_story["title"], "categories": ["local_gov", "martin"]},
    )

    calls = []

    class _Messages:
        def create(self, **kwargs):
            calls.append(kwargs)
            return _Response('{"1": ["crime", "st_lucie"]}')

    monkeypatch.setattr(generate, "client", types.SimpleNamespace(messages=_Messages()))
    feed_cache = {
        "feed": [
            {"title": cached_story["title"], "summary": cached_story["summary"]},
            {"title": "New Fort Pierce arrest story", "summary": "Police announced an arrest in Fort Pierce."},
        ]
    }

    result = generate.classify_stories(feed_cache)

    assert result[cached_story["title"].lower()] == {"local_gov", "martin"}
    assert result["new fort pierce arrest story"] == {"crime", "st_lucie"}
    assert len(calls) == 1
    prompt = calls[0]["messages"][0]["content"]
    assert "New Fort Pierce arrest story" in prompt
    assert "Cached Stuart council story" not in prompt


def test_publishable_second_passes_skip_claude(monkeypatch):
    generate = _load_generate_module()

    class _Messages:
        def create(self, **kwargs):
            raise AssertionError("publishable copy must not trigger a second Claude rewrite")

    monkeypatch.setattr(generate, "client", types.SimpleNamespace(messages=_Messages()))
    source = {
        "title": "Local source",
        "link": "https://example.com/local",
        "source_type": "full_source",
        "source_quality": "full",
        "article_text": _article_text(),
        "summary": _article_text(),
    }
    card = {
        "headline": "Local card headline",
        "body": _publishable_body(130),
        "source_index": 1,
        "source_quality": "full",
        "source_word_count": 160,
    }
    hero = {
        "headline": "Local hero headline",
        "body": _publishable_body(140),
        "source_quality": "full",
        "source_word_count": 160,
    }

    assert generate.enhance_card(card, [], [source])["enriched"] is True
    assert generate.enhance_hero_article(hero, _article_text())["enriched"] is True


def test_full_article_depth_contract_is_identical_for_hero_and_card():
    generate = _load_generate_module()

    thin_body = _publishable_body(90)
    concise_body = _publishable_body(152)
    base = {
        "headline": "Fellsmere community profile",
        "source_quality": "full",
        "source_word_count": 507,
    }

    assert generate._article_depth_requirements(base) == (120, 2)
    for hero in (False, True):
        assert generate._publishable_article(dict(base, body=thin_body), hero=hero) is False
        assert generate._publishable_article(dict(base, body=concise_body), hero=hero) is True


def test_fresh_source_constrained_breaking_brief_is_publishable_for_hero_and_card():
    """A real breaking story must not disappear just because the first report is short."""
    generate = _load_generate_module()
    fresh_pub = format_datetime(datetime.now(timezone.utc) - timedelta(hours=2))
    brief = {
        "headline": "76-year-old man ejected after golf cart hits tractor in Martin County",
        "source_quality": "full",
        "source_type": "full_source",
        "source_word_count": 98,
        "published_raw": fresh_pub,
        "urgency_score": 6,
        "body": _publishable_body(96),
    }

    assert generate._source_constrained_breaking_brief(brief) is True
    assert generate._article_depth_requirements(brief) == (80, 2)
    for hero in (False, True):
        assert generate._publishable_article(brief, hero=hero) is True


def test_final_category_quality_gate_keeps_selected_fresh_breaking_brief(monkeypatch):
    generate = _load_generate_module()
    fresh_pub = format_datetime(datetime.now(timezone.utc) - timedelta(hours=2))
    item = {
        "headline": "Golf cart driver ejected after striking tractor in Tropical Farms",
        "source_title": "76-year-old man ejected after golf cart crashes into tractor",
        "source_quality": "full",
        "source_type": "full_source",
        "source_word_count": 98,
        "published_raw": fresh_pub,
        "urgency_score": 6,
        "body": _publishable_body(96),
    }
    monkeypatch.setattr(generate, "_hero_eligible", lambda category_key, candidate: True)

    assert generate._generated_item_passes_final_publication_quality(
        item, "martin", hero=True
    ) is True


def test_breaking_brief_exception_does_not_apply_to_stale_or_low_priority_short_sources():
    generate = _load_generate_module()
    base = {
        "headline": "Short local brief",
        "source_quality": "full",
        "source_type": "full_source",
        "source_word_count": 98,
        "body": _publishable_body(96),
        "urgency_score": 6,
    }

    stale = dict(
        base,
        published_raw=format_datetime(datetime.now(timezone.utc) - timedelta(hours=30)),
    )
    low_priority = dict(
        base,
        published_raw=format_datetime(datetime.now(timezone.utc) - timedelta(hours=2)),
        urgency_score=4,
    )

    assert generate._source_constrained_breaking_brief(stale) is False
    assert generate._publishable_article(stale, hero=True) is False
    assert generate._source_constrained_breaking_brief(low_priority) is False
    assert generate._publishable_article(low_priority, hero=True) is False


def test_fresh_developing_report_below_normal_source_floor_reaches_editor_then_requires_urgency():
    generate = _load_generate_module()
    fresh_pub = format_datetime(datetime.now(timezone.utc) - timedelta(minutes=45))
    source = {
        "title": "Developing Martin County crash",
        "headline": "Developing Martin County crash",
        "source_quality": "full",
        "source_type": "full_source",
        "source_word_count": 55,
        "published_raw": fresh_pub,
    }

    # The old 80-word source floor no longer hides a fresh developing report from
    # the assignment editor before importance can be judged.
    assert generate._source_candidate_publishable(source) is True

    selected = dict(
        source,
        urgency_score=6,
        body=_publishable_body(62),
    )
    assert generate._source_constrained_breaking_brief(selected) is True
    assert generate._article_depth_requirements(selected) == (60, 2)
    assert generate._publishable_article(selected, hero=True) is True

    unimportant = dict(selected, urgency_score=4)
    assert generate._source_constrained_breaking_brief(unimportant) is False
    assert generate._publishable_article(unimportant, hero=True) is False


def test_category_generation_key_changes_with_source_content():
    generate = _load_generate_module()
    base = [{
        "title": "Martin County meeting",
        "link": "https://example.com/meeting?utm_source=rss",
        "published": "Fri, 24 Jul 2026 10:00:00 GMT",
        "source_type": "full_source",
        "source_quality": "full",
        "hero_eligible": "yes",
        "category_match_score": 10,
        "article_text": "Original source body",
    }]
    same = [dict(base[0], link="https://example.com/meeting")]
    changed = [dict(base[0], article_text="Materially updated source body")]

    assert generate._category_generation_cache_key("martin", base) == generate._category_generation_cache_key("martin", same)
    assert generate._category_generation_cache_key("martin", base) != generate._category_generation_cache_key("martin", changed)


def test_production_workflow_restores_and_sanitizes_versioned_incremental_cache():
    workflow = Path(".github/workflows/update.yml").read_text(encoding="utf-8")
    assert "actions/cache/restore@v4" in workflow
    assert "actions/cache/save@v4" in workflow
    assert "data/generation-cache.json" in workflow
    assert "tct-generation-cache-v2-source-focus-" in workflow
    assert "tct-generation-cache-v1-" not in workflow
    assert "python scripts/sanitize_generation_cache.py" in workflow
    assert workflow.index("Restore persistent generation cache") < workflow.index(
        "Sanitize persistent generation cache"
    ) < workflow.index("Run editorial engine tests")
    assert workflow.index("Generate news") < workflow.index(
        "Save generation cache even when generation fails"
    )
    save_block = workflow[
        workflow.index("Save generation cache even when generation fails"):
        workflow.index("Upload model bake-off review")
    ]
    assert "if: always()" in save_block
    assert "actions/cache/save@v4" in save_block
    assert "timeout-minutes: 90" in workflow
    assert "ACTIVE_WORKFLOW=tct-bounded-runtime-v1.9.6" in workflow


def test_editorial_ci_sanitizes_tracked_cache_before_pytest():
    workflow = Path(".github/workflows/test-editorial-engine.yml").read_text(
        encoding="utf-8"
    )
    assert "python scripts/sanitize_generation_cache.py" in workflow
    assert '      - "data/generation-cache.json"' in workflow
    assert workflow.index("Sanitize persistent generation cache") < workflow.index(
        "Run editorial engine tests"
    )


def test_generation_cache_persists_across_process_runs(tmp_path: Path):
    generate = _load_generate_module()
    path = tmp_path / "generation-cache.json"
    first = generate.PersistentGenerationCache(path)
    first.put("classifications", "story-key", {"categories": ["martin"]})
    first.save()

    second = generate.PersistentGenerationCache(path)
    cached = second.get("classifications", "story-key")

    assert cached == {"categories": ["martin"]}
    assert path.exists()
    assert not path.with_suffix(".json.tmp").exists()


def test_classification_batches_cover_story_121_instead_of_truncating(tmp_path: Path, monkeypatch):
    generate = _load_generate_module()
    cache = generate.PersistentGenerationCache(tmp_path / "generation-cache.json")
    monkeypatch.setattr(generate, "GENERATION_CACHE", cache)

    calls = []

    class _Messages:
        def create(self, **kwargs):
            calls.append(kwargs)
            prompt = kwargs["messages"][0]["content"]
            story_lines = [line for line in prompt.splitlines() if line[:1].isdigit() and ". " in line]
            mapping = {str(i + 1): ["crime", "st_lucie"] for i in range(len(story_lines))}
            return _Response(json.dumps(mapping))

    monkeypatch.setattr(generate, "client", types.SimpleNamespace(messages=_Messages()))
    # classify_stories intentionally consumes the same first-15 slice per feed that
    # fetch_headlines consumes. Spread 121 unique rows across feeds to exercise the
    # old global 120-story cap boundary.
    feed_cache = {}
    for feed_index in range(9):
        start = feed_index * 15
        count = 15 if feed_index < 8 else 1
        feed_cache[f"feed-{feed_index}"] = [
            {"title": f"Fort Pierce arrest story {i:03d}", "summary": "Police announced an arrest in Fort Pierce."}
            for i in range(start, start + count)
        ]

    result = generate.classify_stories(feed_cache)

    assert len(result) == 121
    assert result["fort pierce arrest story 120"] == {"crime", "st_lucie"}
    assert len(calls) == 2


def test_failed_classification_batch_leaves_stories_unclassified_for_safe_blocking(tmp_path: Path, monkeypatch):
    generate = _load_generate_module()
    cache = generate.PersistentGenerationCache(tmp_path / "generation-cache.json")
    monkeypatch.setattr(generate, "GENERATION_CACHE", cache)

    class _Messages:
        def create(self, **kwargs):
            raise RuntimeError("classification unavailable")

    monkeypatch.setattr(generate, "client", types.SimpleNamespace(messages=_Messages()))
    feed_cache = {
        "feed": [
            {"title": "Fort Pierce weekend festival", "summary": "A local festival with live music in Fort Pierce."}
        ]
    }

    result = generate.classify_stories(feed_cache)
    assert result == {}


def test_final_quality_rejection_diagnostics_preserve_fail_closed_gate(monkeypatch):
    generate = _load_generate_module()
    item = {
        "headline": "Example local story",
        "source_url": "https://example.com/story",
        "source_quality": "full",
        "source_word_count": 160,
        "body": _publishable_body(140),
    }
    monkeypatch.setattr(generate, "_protected_material_update_pending_recomposition", lambda x: False)
    monkeypatch.setattr(generate, "_article_copydesk_diagnostics", lambda x: {"passed": True, "issues": []})
    monkeypatch.setattr(generate, "_hero_eligible", lambda *args: True)
    monkeypatch.setattr(generate, "_publishable_article", lambda *args, **kwargs: True)

    for hero in (False, True):
        assert generate._final_publication_quality_failure(item, "martin", hero=hero) == {}
        assert generate._generated_item_passes_final_publication_quality(item, "martin", hero=hero)

        held = dict(item, _prose_review_hold="review_unavailable")
        failure = generate._final_publication_quality_failure(held, "martin", hero=hero)
        assert failure == {
            "reason": "independent_prose_review_hold",
            "review_reason": "review_unavailable",
            "review_unavailable": True,
        }
        assert not generate._generated_item_passes_final_publication_quality(held, "martin", hero=hero)

    monkeypatch.setattr(generate, "_hero_eligible", lambda *args: False)
    assert generate._final_publication_quality_failure(item, "martin")["reason"] == "category_or_locality_ineligible"
    assert not generate._generated_item_passes_final_publication_quality(item, "martin")

    monkeypatch.setattr(generate, "_hero_eligible", lambda *args: True)
    monkeypatch.setattr(generate, "_publishable_article", lambda *args, **kwargs: False)
    failure = generate._final_publication_quality_failure(item, "martin")
    assert failure["reason"] == "article_viability_or_source_integrity"
    assert failure["source_word_count"] == 160
    assert not generate._generated_item_passes_final_publication_quality(item, "martin")

    monkeypatch.setattr(generate, "_article_copydesk_diagnostics", lambda x: {
        "passed": False, "issues": [{"field": "body", "code": "repetition", "snippet": "Repeated factual statement"}]
    })
    failure = generate._final_publication_quality_failure(item, "martin")
    assert failure == {
        "reason": "deterministic_copydesk",
        "issue_codes": ["repetition"],
        "copydesk_issues": [{"field": "body", "code": "repetition", "detail": "Repeated factual statement"}],
    }
    assert not generate._generated_item_passes_final_publication_quality(item, "martin")

    monkeypatch.setattr(generate, "_has_self_consistent_pre_generation_material_update_authority", lambda x: False)
    record = {}
    generate._record_final_publication_quality_failure(record, item, failure, surface="card")
    entry = record["final_publication_quality_rejections"][0]
    assert entry["source_url"] == item["source_url"]
    assert entry["material_update_authorized"] is False
    assert entry["reason"] == "deterministic_copydesk"
    assert generate._build_category_generation_report([record])["summary"]["final_publication_quality_rejection_count"] == 1

    # An authorized pending canonical recomposition remains subject to category
    # eligibility; diagnostics cannot authorize a new permalink.
    monkeypatch.setattr(generate, "_protected_material_update_pending_recomposition", lambda x: True)
    assert generate._generated_item_passes_final_publication_quality(item, "martin")
    monkeypatch.setattr(generate, "_hero_eligible", lambda *args: False)
    assert not generate._generated_item_passes_final_publication_quality(item, "martin")
