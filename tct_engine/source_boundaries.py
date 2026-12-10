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
    """Remove explicitly identified recommendation containers, not article sections.

    lxml is already a dependency of trafilatura. If parsing fails, retain the
    source for the precision extractor; never manufacture or append evidence.
    """
    try:
        from lxml import html as lhtml
        root = lhtml.fromstring(html)
        for node in list(root.iter()):
            if not isinstance(node.tag, str) or node.getparent() is None:
                continue
            label = " ".join(node.get(k, "") for k in ("class", "id", "data-testid", "aria-label"))
            if _RECIRC.search(label):
                node.drop_tree()
        return lhtml.tostring(root, encoding="unicode", method="html")
    except Exception:
        return html
