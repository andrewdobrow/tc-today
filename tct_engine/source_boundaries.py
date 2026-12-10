"""Keep publisher recommendations out of article evidence.

HTML is cleaned before all extractors. A narrowly identified legacy footer
signature additionally protects already flattened Sinclair source snapshots.
Never use headline-token overlap to discard ordinary reporting paragraphs.
"""
from __future__ import annotations

import re

_RECIRC = re.compile(
    r"(?:^|[\s_-])(?:related[-_ ](?:articles?|stories|content|news|links|posts)|"
    r"recommended[-_ ](?:articles?|stories|content|news|posts)|"
    r"recirculation|read[-_ ]next|more[-_ ](?:stories|news|articles)|"
    r"news[-_ ]in[-_ ]photos|outbrain|taboola)(?:$|[\s_-])", re.I
)
# Exact structural fingerprint of the cross-page footer retained on Dec 10.
# Do not remove a genuine article on that subject.
_LEGACY_SINCLAIR_FOOTER = re.compile(
    r"\bMan faces forgery,\s*ID theft charges after alleged attempt to cash fraudulent\s+\$?[\d,.]+\s+check\s+"
    r"Alachua County deputies arrested\b", re.I
)

def strip_recirc_suffix(text, source=None):
    text = str(text or "").strip()
    source = source if isinstance(source, dict) else {}
    hint = " ".join(str(source.get(k) or "") for k in ("title", "source_title", "source_url", "link", "publisher_name"))
    title = str(source.get("title") or source.get("source_title") or "")
    if not re.search(r"cbs12|cw34|wpec", hint, re.I):
        return text
    if re.search(r"forgery|fraudulent\s+check|Alachua", title, re.I):
        return text
    hit = _LEGACY_SINCLAIR_FOOTER.search(text)
    if hit and hit.start() > 0:
        return text[:hit.start()].rstrip()
    return text

def remove_recirc_html(html):
    """Remove explicit recirculation subtrees using Python's standard parser.

    Do not depend on optional extractor libraries. Preserve non-widget markup,
    article paragraphs, structured JSON-LD, and character references.
    """
    from html.parser import HTMLParser

    void_tags = frozenset({
        "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
        "meta", "param", "source", "track", "wbr",
    })

    class BoundaryParser(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=False)
            self.parts = []
            self.skip = []

        def _widget(self, attrs):
            label = " ".join(value or "" for key, value in attrs
                             if key in ("class", "id", "data-testid", "aria-label"))
            return bool(_RECIRC.search(label))

        def handle_starttag(self, tag, attrs):
            if self.skip:
                if tag not in void_tags:
                    self.skip.append(tag)
            elif self._widget(attrs):
                if tag not in void_tags:
                    self.skip.append(tag)
            else:
                self.parts.append(self.get_starttag_text())

        def handle_startendtag(self, tag, attrs):
            if not self.skip and not self._widget(attrs):
                self.parts.append(self.get_starttag_text())

        def handle_endtag(self, tag):
            if self.skip:
                if tag in self.skip:
                    index = len(self.skip) - 1 - self.skip[::-1].index(tag)
                    del self.skip[index:]
            else:
                self.parts.append("</" + tag + ">")

        def handle_data(self, data):
            if not self.skip:
                self.parts.append(data)

        def handle_entityref(self, name):
            self.handle_data("&" + name + ";")

        def handle_charref(self, name):
            self.handle_data("&#" + name + ";")

        def handle_comment(self, data):
            self.handle_data("<!--" + data + "-->")

        def handle_decl(self, decl):
            self.handle_data("<!" + decl + ">")

        def handle_pi(self, data):
            self.handle_data("<?" + data + ">")

    parser = BoundaryParser()
    parser.feed(html)
    parser.close()
    return "".join(parser.parts)
