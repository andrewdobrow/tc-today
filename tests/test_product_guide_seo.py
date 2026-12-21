import ast
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def _functions(path, names, scope):
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), scope)
    return scope

def test_product_guide_uses_distinct_thumbnail_and_falls_back_for_legacy():
    scope = _functions("scripts/generate.py", {"_render_product_guide_body", "validate_product_guide_fidelity"},
                       {"make_paragraphs": lambda value, **kwargs: value, "DEFAULT_AFFILIATE_DISCLOSURE": "Disclosure"})
    product = {"name": "Example", "image_url": "https://example.com/detail.webp",
               "thumbnail_url": "https://example.com/thumb.webp", "affiliate_url": "https://example.com/buy"}
    guide = {"article_type": "product_guide", "products": [product]}
    html = scope["_render_product_guide_body"](guide)
    assert 'src="https://example.com/thumb.webp"' in html
    assert 'src="https://example.com/detail.webp"' in html
    assert scope["validate_product_guide_fidelity"](guide, html)
    del product["thumbnail_url"]
    assert scope["_render_product_guide_body"](guide).count('src="https://example.com/detail.webp"') == 2

def test_large_preview_only_on_indexable_article_pages():
    scope = _functions("scripts/apply_design_v8.py", {"enable_large_article_previews"},
                       {"re": re, "ARTICLE_HEADLINE": re.compile(r'<h1 class="article-headline"')})
    enable = scope["enable_large_article_previews"]
    page = '<html><head><title>Example</title></head><body><h1 class="article-headline">Example</h1></body></html>'
    updated = enable(page, "articles/example.html")
    assert 'content="max-image-preview:large"' in updated
    assert enable(updated, "articles/example.html") == updated
    assert enable(page, "index.html") == page
    for directive in ("noindex,follow", "max-image-preview:standard", "max-image-preview:none"):
        restricted = page.replace("</head>", f'<meta name="robots" content="{directive}"></head>')
        assert enable(restricted, "articles/example.html") == restricted
    redirect = page.replace("</head>", '<meta http-equiv="refresh" content="0;url=/other"></head>')
    assert enable(redirect, "articles/example.html") == redirect
