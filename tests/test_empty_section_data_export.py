"""Regression for run 47021547640: legitimate hero-less categories in final output."""
import ast
import json
import re
from pathlib import Path

SOURCE = (Path(__file__).resolve().parents[1] / "scripts/generate.py").read_text()
TREE = ast.parse(SOURCE)


def _function(name, namespace):
    node = next(n for n in TREE.body if isinstance(n, ast.FunctionDef) and n.name == name)
    exec(compile(ast.Module(body=[node], type_ignores=[]), "<generator function>", "exec"), namespace)
    return namespace[name]


def test_data_json_preserves_empty_sections_and_real_cards(tmp_path):
    write = _function("write_data_json", {"re":re, "json":json, "OUTPUT_DIR":tmp_path,
                                          "now_et":lambda: "2026-12-02T21:52:00-05:00"})
    top = {"category_key":"crime","category_label":"Crime & Safety",
           "hero":{"headline":"Real front page","urgency_score":9},"cards":[]}
    categories = [
        top,
        {"category_key":"sports","category_label":"Sports","hero":None,"cards":[]},
        {"category_key":"business","category_label":"Business","cards":[
            {"headline":"Real business story","urgency_score":5}]},
        {"category_key":"florida","category_label":"Florida","hero":{"headline":""},"cards":[]},
        {"category_key":"martin","category_label":"Martin County",
         "hero":{"headline":"Real Martin hero","urgency_score":7},"cards":[]},
    ]
    write(categories, top)
    data = json.loads((tmp_path / "data.json").read_text())
    rows = {c["key"]:c for c in data["categories"]}
    assert rows["sports"]["hero"] is None and rows["sports"]["cards"] == []
    assert rows["business"]["hero"] is None
    assert rows["business"]["cards"][0]["headline"] == "Real business story"
    assert rows["florida"]["hero"] is None
    assert rows["martin"]["hero"]["headline"] == "Real Martin hero"
    assert data["front_page"]["hero"]["headline"] == "Real front page"
    assert [c["headline"] for c in data["front_page"]["cards"]] == ["Real Martin hero","Real business story"]
    assert categories[1]["hero"] is None
    assert "hero" not in categories[2]


def test_previous_renderer_fix_and_export_share_empty_hero_state(tmp_path):
    collect = _function("_homepage_backfill_headlines", {})
    write = _function("write_data_json", {"re":re, "json":json, "OUTPUT_DIR":tmp_path, "now_et":lambda:"now"})
    top = {"category_key":"crime","category_label":"Crime","hero":{"headline":"Real lead"},"cards":[]}
    empty = {"category_key":"sports","category_label":"Sports","hero":None,"cards":[]}
    assert collect([], [top,empty], top) == {"real lead"}
    write([top,empty],top)
    assert json.loads((tmp_path/"data.json").read_text())["categories"][1]["hero"] is None


def test_other_publication_consumers_skip_missing_category_heroes():
    assert 'if cat["category_key"] != top_cat["category_key"] and isinstance(cat.get("hero"), dict):' in SOURCE
    assert '# Final fallback images for any promoted heroes without images\n    for cat in all_categories:\n        hero = cat.get("hero")\n        if not isinstance(hero, dict):\n            continue' in SOURCE
