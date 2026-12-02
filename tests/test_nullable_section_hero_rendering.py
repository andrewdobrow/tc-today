"""Regression for production run 46996692233: a legitimate empty section hero."""
import ast
from pathlib import Path

SOURCE = (Path(__file__).resolve().parents[1] / "scripts/generate.py").read_text()
TREE = ast.parse(SOURCE)


def _function(name):
    node = next(n for n in TREE.body if isinstance(n, ast.FunctionDef) and n.name == name)
    namespace = {}
    exec(compile(ast.Module(body=[node], type_ignores=[]), "<generator function>", "exec"), namespace)
    return namespace[name]


def test_homepage_backfill_accepts_null_and_absent_section_heroes():
    collect = _function("_homepage_backfill_headlines")
    sections = [{"category_key":"sports", "hero":None},
                {"category_key":"florida"},
                {"category_key":"crime", "hero":{"headline":"  Existing CRIME story  "}},
                {"category_key":"business", "hero":{"headline":None}}]
    pool = [{"headline":"Current card"}, {"headline":""}]
    top = {"hero":{"headline":"Front page story"}}
    assert collect(pool, sections, top) == {"current card", "existing crime story", "front page story"}
    assert sections[0]["hero"] is None


def test_render_index_calls_null_safe_backfill_collector():
    node = next(n for n in TREE.body if isinstance(n, ast.FunctionDef) and n.name == "render_index")
    calls = [n for n in ast.walk(node) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)]
    assert any(n.func.id == "_homepage_backfill_headlines" for n in calls)


def test_hero_dedup_excludes_empty_sections_from_model_mapping():
    # Exercise the actual function body without making network calls.
    import re
    node = next(n for n in TREE.body if isinstance(n, ast.FunctionDef)
                and "fp_headline = top_cat" in (ast.get_source_segment(SOURCE, n) or "")
                and "Hero semantic dedup" in (ast.get_source_segment(SOURCE, n) or ""))
    ns = {"re":re, "COUNTY_KEYS":{"martin","st_lucie","indian_river"},
          "_sig_tokens":lambda h: set(h.lower().split()),
          "_same_story":lambda a,b: False, "MODEL_SELECTION":"offline"}
    calls = []
    def review(prompt, **kwargs):
        calls.append((prompt, kwargs["max_index"]))
        return [1], 1
    ns["_request_json_index_array"] = review
    exec(compile(ast.Module(body=[node], type_ignores=[]), "<hero dedup>", "exec"), ns)
    top = {"category_key":"crime", "hero":{"headline":"Front page story"}}
    empty = {"category_key":"sports","category_label":"Sports","hero":None,"cards":[]}
    other = {"category_key":"business","category_label":"Business",
             "hero":{"headline":"Business report"}, "cards":[{"headline":"Next business story"}]}
    ns[node.name]([top,empty,other],top)
    assert empty["hero"] is None
    assert calls[0][1] == 1
    assert "1. Business report" in calls[0][0]
    assert other["hero"]["headline"] == "Next business story"
