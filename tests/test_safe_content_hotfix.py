"""Regression for the safe content deployment preflight."""
from pathlib import Path

import pytest

from scripts.verify_safe_content_hotfix import verify, verify_page


def page(body, extra=""):
    return '<div class="article-body"><p>' + body + '</p></div>' + extra


OLD = "Four men from Jacksonville are in custody after an overnight burglary at the Evergreen Club in Palm City."
CURRENT = ("One of four people arrested after a reported attempted home invasion at Palm City's Evergreen Club "
           "also faces other charges. All four suspects, who are from Jacksonville, face attempted home invasion charges.")


@pytest.mark.parametrize("body", [OLD, CURRENT, CURRENT.replace("four", "4")])
def test_valid_editorial_rewording(body):
    verify_page(page(body))


@pytest.mark.parametrize("extra", ["<p>Bradley Martin</p>", '<meta content="BRADLEY MARTIN">', "<p>Bradley&nbsp;Martin</p>"])
def test_contamination_remains_blocked(extra):
    with pytest.raises(ValueError, match="Unrelated criminal allegation"):
        verify_page(page(CURRENT, extra))


def test_unrelated_article_is_blocked_even_if_metadata_mentions_correct_story():
    with pytest.raises(ValueError, match="missing incident facts"):
        verify_page(page("A local school opened.", "<p>" + OLD + "</p>"))


def test_actual_retained_article_and_permanent_guard():
    verify(Path(__file__).resolve().parents[1])
