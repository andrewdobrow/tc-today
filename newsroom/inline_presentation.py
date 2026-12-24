"""Recognize only the renderer's exact generated inline news card."""
from __future__ import annotations
from html.parser import HTMLParser
import re

INLINE = re.compile(
    r'<!-- TCT_ARTICLE_INLINE_RECOMMENDATION_START -->\s*'
    r'<aside class="tct-related-inline" data-tct-recirculation="inline" aria-label="Related local reporting">'
    r'<span class="tct-related-inline-label">(?:ALSO READ|MORE LOCAL NEWS)</span>'
    r'<a href="(?:https://(?:www\.)?treasurecoast\.today)?/articles/[A-Za-z0-9][A-Za-z0-9_-]{0,250}\.html" '
    r'data-tct-recirculation-link="inline">[^<>]+'
    r'<span aria-hidden="true"> (?:&rarr;|&#8594;|→)</span></a></aside>\s*'
    r'<!-- TCT_ARTICLE_INLINE_RECOMMENDATION_END -->'
)

def inline_blocks(markup):
    return [m.group() for m in INLINE.finditer(markup)]

def editorial_html(markup):
    # Unrecognized comments/markup remain for the fail-closed body policy.
    return INLINE.sub("", markup)

def equivalent_rich(a, b):
    # Ignore browser serialization whitespace only between complete blocks.
    def normalize(value):
        return re.sub(
            r'(</(?:p|div|h[234]|blockquote|ul|ol|li|pre)>)\s+(?=<(?:p|div|h[234]|blockquote|ul|ol|li|pre|hr)\b)',
            r'\1', value.strip())
    return normalize(a) == normalize(b)

class Boundaries(HTMLParser):
    """Positions after balanced top-level editorial blocks."""
    def __init__(self, text):
        super().__init__(convert_charrefs=True)
        self.text = text
        self.lines = [0] + [m.end() for m in re.finditer("\n", text)]
        self.stack = []
        self.ends = []
        self.feed(text)
        self.close()
        if self.stack:
            raise ValueError("Generated recommendation is not at a balanced body boundary")

    def handle_starttag(self, tag, attrs):
        if tag not in ("br", "hr"):
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        pass

    def handle_endtag(self, tag):
        if tag in ("br", "hr"):
            return
        if not self.stack or self.stack.pop() != tag:
            raise ValueError("Unbalanced editorial body around generated recommendation")
        if not self.stack and tag in ("p", "div", "h2", "h3", "h4", "blockquote", "ul", "ol", "pre"):
            line, col = self.getpos()
            self.ends.append(self.text.index(">", self.lines[line - 1] + col) + 1)

def restore_inline(source, edited):
    cards = list(INLINE.finditer(source))
    if not cards:
        return edited
    if len(cards) != 1 or inline_blocks(edited):
        raise ValueError("Ambiguous generated inline recommendation")
    card = cards[0]
    original = Boundaries(source[:card.start()]).ends
    current = Boundaries(edited).ends
    if not original:
        at = 0
    elif current:
        at = current[min(len(original), len(current)) - 1]
    else:
        at = len(edited)
    return edited[:at] + card.group() + edited[at:]
