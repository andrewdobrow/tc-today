"""Fast custom publishing must preserve canonical gates and exact recirculation."""
from copy import deepcopy
from pathlib import Path

from scripts import build_audience_features as audience
from scripts import clean_public_image_attributions as credits


def test_custom_activation_does_not_replay_reporting(monkeypatch):
    from scripts import generate as g

    def unexpected(*args, **kwargs):
        raise AssertionError("automated activation must not run in custom mode")

    monkeypatch.setattr(g, "_prepare_editorial_activation", unexpected)
    monkeypatch.setattr(g, "_apply_editorial_activation", unexpected)
    monkeypatch.setattr(g, "_write_editorial_activation_report", unexpected)
    categories = [{"hero": {"headline": "Retained story"}, "cards": []}]
    original = deepcopy(categories)
    assert g._run_publication_activation(
        object(), [], categories, published_archive=[], current_customs=[],
        custom_only=True,
    ) == (None, [])
    assert categories == original


def test_regular_publication_keeps_full_activation(monkeypatch):
    from scripts import generate as g

    calls = []
    plan = object()
    applied = object()
    categories = []
    archive = [{"slug": "old"}]
    customs = [{"slug": "new"}]
    def prepare(engine, rows):
        calls.append("prepare")
        return plan
    def apply(cats, run, **kwargs):
        assert cats is categories and run is plan
        assert kwargs == {"published_archive": archive, "current_customs": customs}
        calls.append("apply")
        return applied, [{"action": "duplicate"}]
    def report(run):
        assert run is applied
        calls.append("report")
    monkeypatch.setattr(g, "_prepare_editorial_activation", prepare)
    monkeypatch.setattr(g, "_apply_editorial_activation", apply)
    monkeypatch.setattr(g, "_write_editorial_activation_report", report)
    assert g._run_publication_activation(
        object(), [], categories, published_archive=archive,
        current_customs=customs, custom_only=False,
    ) == (applied, [{"action": "duplicate"}])
    assert calls == ["prepare", "apply", "report"]


def test_custom_path_still_reaches_publication_gates_and_final_desk():
    source = (Path(__file__).resolve().parents[1] / "scripts/generate.py").read_text()
    main = source.split("def main():", 1)[1]
    start = main.index("_run_publication_activation(")
    for required in (
        "build_story_shadow(", "write_archives(",
        "_validate_persistent_story_identity_integrity(",
        "_final_homepage_editorial_desk(",
        "validate_explicit_custom_publications(",
        "validate_custom_rss_publication_contract(",
        "validate_rss_social_image_contract(",
        "validate_nonstory_publication_contract(",
    ):
        assert main.index(required, start) > start
    assert "suppress_authoritative_custom_incidents_from_live(" in main[:start]


def _row(slug, headline, county="", date="2026-12-11", **kwargs):
    return dict(slug=slug, headline=headline, teaser=headline, date=date,
                county_keys=[county] if county else [],
                category_key="local_gov", **kwargs)


def test_recirculation_cache_preserves_scores_order_and_empty_geography(monkeypatch):
    rows = [
        _row("main", "Port St. Lucie school closures after flooding", "st_lucie"),
        _row("related", "Schools close after flooding", "st_lucie", "2026-12-10"),
        _row("ice", "ICE agents detain student at school", "st_lucie"),
        _row("followup", "Council approves funding", "martin", editorial_event_key="case"),
        _row("origin", "New road safety study", editorial_event_key="case"),
        _row("bad-date", "Road safety improvements", date="bad-date"),
        _row("regional", "Library opens new reading room"),
        _row("sponsored", "School closures after flooding", sponsored=True),
    ]
    def projection(entries):
        return [
            (title, [r["slug"] for r in recs],
             [audience._strong_related_match(entry, r) for r in recs])
            for entry in entries
            for title, recs in [audience._related_entries(entry, entries)]
        ]
    expected = projection(rows)
    cached = deepcopy(rows)
    audience._prepare_recirculation_features(cached)
    def unexpected(*args, **kwargs):
        raise AssertionError("pair scoring recomputed cached features")
    monkeypatch.setattr(audience, "_entry_cities", unexpected)
    monkeypatch.setattr(audience, "_entry_county_keys", unexpected)
    monkeypatch.setattr(audience, "_token_set", unexpected)
    assert projection(cached) == expected


def test_recirculation_recomputes_features_after_editorial_change():
    row = _row("a", "Road safety improvements")
    audience._prepare_recirculation_features([row])
    assert "roads" in audience._recirculation_topics(row)
    row["headline"] = "Hospital opens clinic"
    audience._prepare_recirculation_features([row])
    assert "health" in audience._recirculation_topics(row)
    assert "roads" not in audience._recirculation_topics(row)


def test_credit_clean_and_verify_scans_once_and_rechecks_only_rewritten_pages(tmp_path, monkeypatch):
    dirty = tmp_path / "dirty.html"
    clean = tmp_path / "clean.html"
    dirty.write_text('<figcaption class="img-credit">Photo: test</figcaption>')
    clean.write_text("<p>Reporting attribution remains.</p>")
    reads = []
    original_read = Path.read_text
    def tracked_read(path, *args, **kwargs):
        reads.append(path.name)
        return original_read(path, *args, **kwargs)
    monkeypatch.setattr(Path, "read_text", tracked_read)
    assert credits.clean(tmp_path, verify=True) == (2, 1)
    assert reads.count("dirty.html") == 2
    assert reads.count("clean.html") == 1
    assert credits.clean(tmp_path, check=True) == (2, 0)
