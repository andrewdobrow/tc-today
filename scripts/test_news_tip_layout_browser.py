"""Check the real submission layout at desktop and narrow viewport widths."""
from pathlib import Path
import os
import sys
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts.apply_design_v8 import transform, normalize_shared_masthead

ORIGIN = "https://preview.tct.local"
tip = transform((ROOT / "news-tip.html").read_text(encoding="utf-8"), "news-tip.html")
homepage = transform((ROOT / "index.html").read_text(encoding="utf-8"), "index.html")
tip = normalize_shared_masthead(tip, "news-tip.html", homepage)


def serve(route):
    url = urlsplit(route.request.url)
    if url.netloc != "preview.tct.local":
        return route.abort()
    if url.path == "/news-tip.html":
        return route.fulfill(status=200, body=tip, content_type="text/html")
    path = ROOT / url.path.lstrip("/")
    if path.is_file():
        return route.fulfill(path=str(path))
    return route.abort()


with sync_playwright() as p:
    browser = p.chromium.launch()
    for width in (1440, 1024, 768, 390, 320):
        page = browser.new_page(viewport={"width": width, "height": 900})
        page.route("**/*", serve)
        page.goto(ORIGIN + "/news-tip.html", wait_until="domcontentloaded")
        main = page.locator(".news-tip-page")
        assert main.is_visible()
        assert main.locator("h1").count() == 1
        assert main.locator("form").count() == 0
        assert main.locator(".news-tip-email-button").get_attribute("href").startswith("mailto:hello@treasurecoast.today")
        assert main.locator(".news-tip-email-button").is_visible()
        assert page.locator(".news-tip-hero").evaluate("(e) => getComputedStyle(e).position") == "static"
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 2"), width
        assert page.evaluate("""() => document.querySelector('.news-tip-hero').getBoundingClientRect().top >= document.querySelector('header.site-masthead').getBoundingClientRect().bottom - 2"""), width

        def box(selector):
            result = main.locator(selector).bounding_box()
            assert result, (width, selector)
            return result

        def bottom(rect):
            return rect["y"] + rect["height"]

        contact = box(".news-tip-contact-card")
        layout = box(".news-tip-layout")
        editor = box(".news-tip-editorial")
        aside = box(".news-tip-aside")
        action = box(".news-tip-contact-action")
        checklist = box(".news-tip-contact-checklist")
        assert layout["y"] - bottom(contact) >= 30, width
        if width > 760:
            assert checklist["x"] > action["x"] + action["width"], width
            assert aside["x"] > editor["x"] + editor["width"], width
        else:
            assert checklist["y"] - bottom(action) >= 18, width
            assert aside["y"] >= bottom(editor), width
        for section in main.locator(".news-tip-section").all():
            paragraphs = section.locator(":scope > p")
            assert paragraphs.count() >= 2
            first, second = paragraphs.nth(0).bounding_box(), paragraphs.nth(1).bounding_box()
            assert second["y"] - bottom(first) >= 12, (width, first, second)
        sections = main.locator(".news-tip-section")
        a = sections.nth(0).locator("p").last.bounding_box()
        b = sections.nth(1).locator("h2").bounding_box()
        assert b["y"] - bottom(a) >= 32, width
        screenshot_dir = os.environ.get("TCT_TIP_SCREENSHOTS")
        if screenshot_dir and width in (1440, 390):
            page.evaluate("window.scrollTo(0, 0)")
            page.screenshot(path=str(Path(screenshot_dir) / f"news-tip-{width}.png"), full_page=True)
        print(f"PASS: submission layout at {width}px")
        page.close()
    browser.close()
