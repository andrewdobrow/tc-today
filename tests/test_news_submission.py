from pathlib import Path
import json
import re

from scripts import build_audience_features as builder
from scripts.news_submission import ensure_submission_footer, SUBMISSION_LINK

ROOT = Path(__file__).resolve().parents[1]


def check_submission_page(text):
    assert '<h1>Submit News Tips &amp; Press Releases</h1>' in text
    assert '<title>Submit News Tips &amp; Press Releases | Treasure Coast Today</title>' in text
    assert 'rel="canonical" href="https://treasurecoast.today/news-tip.html"' in text
    schema = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', text).group(1))
    assert schema['@type'] == 'ContactPage'
    assert schema['name'] == 'Submit News Tips & Press Releases | Treasure Coast Today'
    main = re.search(r'<main class="news-tip-page">.*?</main>', text, re.S).group()
    assert 'href="mailto:tips@treasurecoast.today">tips@treasurecoast.today</a>' in main
    assert 'href="mailto:tips@treasurecoast.today?subject=' in main
    assert 'hello@treasurecoast.today' not in main
    assert 'does not guarantee publication' in main
    assert 'href="/events.html"' in main
    assert 'href="/advertise.html"' in main
    assert not re.search(r'<form\b', main)
    assert 'Do not use email for emergencies' in main
    assert 'Avoid sending sensitive personal information' in main
    assert SUBMISSION_LINK in text
    assert 'href="/news-tip.css?v=1"' in text
    assert '<div class="news-tip-contact-checklist">' in main
    assert main.count('<section class="news-tip-section">') == 2
    assert '<div class="news-tip-editorial">' in main
    assert '<aside class="news-tip-aside">' in main


def test_checked_in_submission_page():
    check_submission_page((ROOT / 'news-tip.html').read_text(encoding='utf-8'))


def test_regenerated_submission_page(tmp_path, monkeypatch):
    monkeypatch.setattr(builder, 'ROOT', tmp_path)
    (tmp_path / 'about.html').write_text((ROOT / 'about.html').read_text(encoding='utf-8'), encoding='utf-8')
    builder.render_news_tip_page()
    check_submission_page((tmp_path / 'news-tip.html').read_text(encoding='utf-8'))


def test_footer_independent_of_other_links_and_idempotent():
    old = '<nav><a href="/news-tip.html">News Tip</a></nav><footer><a href="/contact.html">Contact</a></footer>'
    new = ensure_submission_footer(old)
    assert new.startswith(old.split('<footer>')[0])
    assert SUBMISSION_LINK in new
    assert ensure_submission_footer(new) == new
    existing = '<footer><a href="/news-tip.html">News Tip</a></footer>'
    assert ensure_submission_footer(existing) == '<footer>' + SUBMISSION_LINK + '</footer>'
    assert ensure_submission_footer('<main>Other content</main>') == '<main>Other content</main>'
