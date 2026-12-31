"""Keep the newsroom submission link clear on every public footer."""
import re

SUBMISSION_LINK = '<a href="/news-tip.html">News Tips &amp; Press Releases</a>'
_FOOTER = re.compile(r'<footer\b[^>]*>.*?</footer>', re.I | re.S)
_TIP = re.compile(r'(<a\b[^>]*\bhref=["\']/news-tip\.html["\'][^>]*>).*?(</a>)', re.I | re.S)
_CONTACT = re.compile(r'<a\b[^>]*\bhref=["\']/?contact\.html["\'][^>]*>\s*Contact\s*</a>', re.I)


def ensure_submission_footer(text: str) -> str:
    """Rename an existing footer link or insert one immediately before Contact."""
    def update(match):
        footer = match.group(0)
        if _TIP.search(footer):
            return _TIP.sub(r'\g<1>News Tips &amp; Press Releases\g<2>', footer)
        return _CONTACT.sub(lambda link: SUBMISSION_LINK + '\n          ' + link.group(0), footer, count=1)

    return _FOOTER.sub(update, text)
