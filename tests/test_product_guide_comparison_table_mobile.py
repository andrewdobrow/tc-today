import ast
import hashlib
import json
from pathlib import Path


def _source():
    return (Path(__file__).resolve().parents[1] / "scripts" / "generate.py").read_text(encoding="utf-8")


def test_comparison_table_scrolls_instead_of_crushing_mobile_columns():
    source = _source()
    assert (
        ".pg-comparison {{ box-sizing:border-box; width:100%; max-width:100%; "
        "overflow-x:auto; -webkit-overflow-scrolling:touch;"
    ) in source
    assert (
        ".pg-comparison table {{ width:100%; min-width:760px; "
        "border-collapse:collapse; table-layout:auto;"
    ) in source


def test_comparison_cells_never_break_words_into_fragments():
    source = _source()
    assert "overflow-wrap:normal!important" in source
    assert "word-break:normal!important" in source
    assert "hyphens:none!important" in source
    assert (
        ".pg-comparison th:nth-child(1),.pg-comparison td:nth-child(1) {{ min-width:190px; }}"
    ) in source
    assert (
        ".pg-comparison th:nth-child(2),.pg-comparison td:nth-child(2) {{ min-width:260px; }}"
    ) in source


def test_comparison_layout_change_forces_existing_guides_to_republish():
    # Test cache invalidation behavior rather than freezing a historical version.
    tree = ast.parse(_source())
    version = next(
        node for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "PRODUCT_GUIDE_TEMPLATE_VERSION"
                for t in node.targets)
    )
    function = next(node for node in tree.body
                    if isinstance(node, ast.FunctionDef) and node.name == "_product_guide_hash")
    scope = {"json": json, "hashlib": hashlib}
    exec(compile(ast.Module(body=[version, function], type_ignores=[]),
                 "<product-guide-signature>", "exec"), scope)
    guide = {"article_type": "product_guide", "products": [{"name": "Example"}]}
    original = scope["_product_guide_hash"](guide)
    assert original and scope["_product_guide_hash"](guide) == original
    scope["PRODUCT_GUIDE_TEMPLATE_VERSION"] += "-next"
    assert scope["_product_guide_hash"](guide) != original


def test_editor_comparison_preserves_two_columns_without_changing_legacy_guides():
    tree = ast.parse(_source())
    renderer = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                    and node.name == "_render_product_guide_body")
    scope = {"make_paragraphs": lambda value, **kwargs: value,
             "DEFAULT_AFFILIATE_DISCLOSURE": "Disclosure"}
    exec(compile(ast.Module(body=[renderer], type_ignores=[]),
                 "<product-guide-renderer>", "exec"), scope)
    product = {
        "name": "Full product name", "label": "Best pick",
        "image_url": "https://example.com/item.jpg",
        "affiliate_url": "https://example.com/item",
        "summary": "Approved product summary.",
        "why_we_chose_it": ["Approved bullet."],
        "comparison_name": "Short product name",
        "comparison_best_for": "Approved comparison text",
    }
    render = scope["_render_product_guide_body"]
    html = render({"products": [product]})
    assert '<section class="pg-comparison pg-comparison-compact">' in html
    assert '<th>Product</th><th>Best for</th></tr>' in html
    assert '<td>Short product name</td><td>Approved comparison text</td>' in html
    assert '<h2>1. Full product name</h2>' in html
    assert 'Approved product summary.' in html
    assert 'Approved bullet.' in html
    assert '<th>Key feature</th>' not in html
    assert '<th>Price</th>' not in html
    legacy = dict(product)
    legacy.pop("comparison_name")
    legacy.pop("comparison_best_for")
    legacy.update(best_for="Legacy pick", key_feature="Legacy feature",
                  price_note="Check current price")
    html = render({"products": [legacy]})
    assert '<section class="pg-comparison">' in html
    assert '<th>Key feature</th><th>Price</th>' in html
    assert '<td>Full product name</td><td>Legacy pick</td>' in html
    assert '<td>Legacy feature</td><td>Check current price</td>' in html
