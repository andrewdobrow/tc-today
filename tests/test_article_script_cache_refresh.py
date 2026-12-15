"""The deployment adapter must preserve shared scripts before refreshing their cache key."""
import re

from scripts.apply_design_v8 import refresh_article_main_script, transform


def test_article_script_cache_refresh_does_not_break_presentation_guard():
    relative = "articles/example.html"
    before = (
        '<html data-tct-design="v8"><head></head><body>'
        '<div class="article-body"><p>News text.</p></div>'
        '<script defer src="/main.js?v=1.13.9.129"></script>'
        '<script src="/unrelated.js?v=2"></script></body></html>'
    )
    after = transform(before, relative)
    pattern = r'<script[^>]+src="/main\.js[^"]*"'
    assert re.findall(pattern, before) == re.findall(pattern, after)
    refreshed = refresh_article_main_script(after, relative)
    assert refreshed == after.replace('/main.js?v=1.13.9.129', '/main.js?v=1.13.9.130')
    assert refresh_article_main_script(refreshed, relative) == refreshed
    assert refresh_article_main_script(after, "index.html") == after
    assert '<script defer src="/main.js?v=1.13.9.130">' in refreshed
    assert '<p>News text.</p>' in refreshed
