"""Performance work must preserve the existing evidence and decisions."""
from copy import deepcopy
from datetime import date
import os
from pathlib import Path

import pytest

from scripts import generate as g
from scripts.free_news_transition import write_empty_snapshot_if_public, load_snapshot
from tct_engine import custom_named_death_identity as named_death


def test_article_body_reuses_exact_file_version_and_invalidates_same_size_edit(tmp_path, monkeypatch):
    monkeypatch.setattr(g, "OUTPUT_DIR", tmp_path)
    (tmp_path / "articles").mkdir()
    path = tmp_path / "articles" / "example.html"
    template = ('<div class="article-body"><p>{}.</p>'
                '<!-- TCT_ARTICLE_RECIRCULATION_START --><div>Unrelated</div>'
                '<!-- TCT_ARTICLE_RECIRCULATION_END --><p>Additional fact.</p></div>'
                '<section>Read next</section>')
    path.write_text(template.format("Original"), encoding="utf-8")
    reads = []
    real_read = Path.read_text

    def counted_read(self, *args, **kwargs):
        if self == path:
            reads.append(self)
        return real_read(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", counted_read)
    item = {"slug": "example", "teaser": "Not the body."}
    expected = g._archive_article_body(item)
    assert "Original." in expected and "Additional fact." in expected
    assert "Unrelated" not in expected and "Not the body" not in expected
    for _ in range(50):
        assert g._archive_article_body(item) == expected
    assert len(reads) == 1

    # Preserve file length and original mtime: ctime still invalidates the cache.
    stat = path.stat()
    path.write_text(template.format("Repaired"), encoding="utf-8")
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert path.stat().st_size == stat.st_size
    updated = g._archive_article_body(item)
    assert "Repaired." in updated and "Original." not in updated
    assert len(reads) == 2

    path.unlink()
    assert g._archive_article_body(item) == ""
    path.write_text(template.format("Restored"), encoding="utf-8")
    assert "Restored." in g._archive_article_body(item)
    assert len(reads) == 3


def test_archive_body_cache_does_not_cache_failed_read(tmp_path, monkeypatch):
    monkeypatch.setattr(g, "OUTPUT_DIR", tmp_path)
    (tmp_path / "articles").mkdir()
    path = tmp_path / "articles" / "example.html"
    path.write_text('<div class="article-body"><p>Full story.</p></div>', encoding="utf-8")
    real_read = Path.read_text
    calls = []

    def flaky_read(self, *args, **kwargs):
        if self == path:
            calls.append(self)
            if len(calls) == 1:
                raise OSError("temporary read failure")
        return real_read(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", flaky_read)
    assert g._archive_article_body({"slug": "example"}) == ""
    assert "Full story." in g._archive_article_body({"slug": "example"})
    assert len(calls) == 2


def test_named_death_rejects_impossible_date_without_scanning_long_article(monkeypatch):
    def must_not_scan(_):
        pytest.fail("The existing date gate already excludes this pair")

    monkeypatch.setattr(named_death, "_source_subject", must_not_scan)
    authority = {"is_custom": True, "slug": "2026-12-09-custom", "body": "Long text " * 100}
    candidate = {"slug": "2026-08-01-unrelated", "body": authority["body"]}
    assert named_death.same_named_death_as_custom(candidate, authority) == (False, "")
    assert named_death.same_named_death_as_custom({}, authority) == (False, "")


def test_exact_subject_features_reused_but_source_and_final_copy_remain_distinct(monkeypatch):
    # Keep the original decision functions, substituting deterministic feature
    # inputs so the test measures exact call counts rather than runner speed.
    calls = {"source": 0, "final": 0, "date": 0}
    common = {"locality": {"port-st-lucie"}, "event_families": {"public-policy"},
              "headline_topic_tokens": {"assisted", "living", "petroleum", "cleanup"},
              "subject_phrases": {"assisted-living-petroleum"},
              "distinctive_tokens": {"assisted", "living", "petroleum", "cleanup",
                                     "remediation", "vapor", "engineering", "senior",
                                     "facility", "contamination", "residents"}}

    def source(row):
        calls["source"] += 1
        return dict(common, locality={row.get("locality", "port-st-lucie")})

    def final(row, *, include_archive_body=False):
        assert include_archive_body is True
        calls["final"] += 1
        return common

    def day(row):
        calls["date"] += 1
        return date.fromisoformat(row["date"])

    monkeypatch.setattr(g, "_cross_source_feature_bundle", source)
    monkeypatch.setattr(g, "_final_publication_identity_features", final)
    monkeypatch.setattr(g, "_cross_source_date_value", day)
    monkeypatch.setattr(g, "_story_match_confidence", lambda *args: 95)

    authority = {"is_custom": True, "slug": "custom", "date": "2026-12-01"}
    near = {"date": "2026-12-03"}
    later = {"date": "2026-12-10"}
    different = {"date": "2026-12-10", "locality": "martin"}
    cases = [(g._durable_custom_near_term_subject_identity_match, near),
             (g._durable_custom_extended_subject_identity_match, later),
             (g._durable_custom_extended_subject_identity_match, different)]
    expected = [fn(row, authority) for fn, row in cases]
    assert [result[0] for result in expected] == [True, True, False]

    calls.update(source=0, final=0, date=0)
    authority_cache = {}
    candidate_caches = [{}, {}, {}]
    for _ in range(20):
        actual = [fn(row, authority, precomputed={
            "candidate_subject_inputs": cache, "authority_subject_inputs": authority_cache,
        }) for (fn, row), cache in zip(cases, candidate_caches)]
        assert actual == expected
    assert calls == {"source": 4, "final": 1, "date": 4}
    assert "source_features" in authority_cache and "final_features" in authority_cache


def test_public_snapshot_shortcut_never_bypasses_locked_preview(tmp_path):
    articles = tmp_path / "articles"
    articles.mkdir()
    snapshot = tmp_path / "snapshot.json"
    assert not write_empty_snapshot_if_public(tmp_path, snapshot)
    public = articles / "public.html"
    public.write_text('<p>Full article.</p><aside data-tct-paywall-newsletter></aside>')
    assert write_empty_snapshot_if_public(tmp_path, snapshot)
    assert load_snapshot(snapshot) == {}
    snapshot.unlink()
    locked = articles / "locked.html"
    locked.write_text('<section data-tct-paywall="true">Preview</section>')
    assert not write_empty_snapshot_if_public(tmp_path, snapshot)
    assert not snapshot.exists()
