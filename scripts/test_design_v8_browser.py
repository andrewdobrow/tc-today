"""Release gate: smoke-test real production HTML after the V8 adapter."""
from pathlib import Path
import os
import json
from functools import partial
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from threading import Thread
from playwright.sync_api import sync_playwright

ROOT = Path(os.environ.get('TCT_DESIGN_ROOT', Path(__file__).resolve().parents[1])).resolve()
server = ThreadingHTTPServer(('127.0.0.1',0),partial(SimpleHTTPRequestHandler,directory=str(ROOT)))
Thread(target=server.serve_forever,daemon=True).start()
origin=f'http://127.0.0.1:{server.server_port}'
with sync_playwright() as p:
    browser=p.chromium.launch()
    page=browser.new_page(viewport={'width':1440,'height':900})
    # Do not load external advertising, subscriptions, tracking or payment.
    page.route('**/*', lambda route: route.continue_() if route.request.url.startswith(origin+'/') else route.abort())
    page.goto(origin+'/',wait_until='domcontentloaded')
    page.locator('.homepage-v2.tct-v8-ready').wait_for()
    def assert_paragraph_gap(paragraphs, width):
        assert paragraphs.count() >= 2, width
        for i in range(1, paragraphs.count()):
            previous = paragraphs.nth(i - 1).bounding_box()
            current = paragraphs.nth(i).bounding_box()
            assert previous and current, (width, previous, current)
            gap = current['y'] - (previous['y'] + previous['height'])
            assert gap >= 9, (width, gap)
    for width in (1440, 1024, 900, 430, 390, 320):
        page.set_viewport_size({'width':width,'height':900})
        assert page.locator('.tct-v8-section-heading').count() == 0
        assert page.locator('.homepage-v2 > .lead-layout:first-child').count() == 1
        assert page.locator('h1:visible').count() == 1
        assert page.locator('[data-cat-hero="all"] h1.hero-v3-headline').is_visible()
        assert_paragraph_gap(page.locator('.tct-v8-support > p'), width)
    page.set_viewport_size({'width':1440,'height':900})
    # The legacy hero fadeUp animation translates the hero by 10px before
    # settling. Measure the actual final layout, not an intermediate frame.
    page.wait_for_function("""() => {
        const hero = document.querySelector('[data-cat-hero="all"]');
        return hero && hero.getAnimations().every(a => a.playState === 'finished' || a.playState === 'idle');
    }""")
    assert page.locator('.tct-v8-rail-story').count() > 0
    assert page.locator('.tct-v8-county-lead').count()==3
    assert page.locator('.tct-v8-support').is_visible()
    assert page.locator('.homepage-v2 .hero-v3-summary:visible').count() == 0
    ranked = page.locator('#articlesGrid a.grid-card[data-topnews="true"]:not([data-section-owner]):not([data-support-card])')
    promoted = page.locator('.tct-v8-rail-story')
    assert promoted.count() == min(4, ranked.count())
    assert promoted.evaluate_all('(nodes) => nodes.map(a => a.href)') == ranked.evaluate_all('(nodes) => nodes.slice(0,4).map(a => a.href)')
    assert page.locator('#articlesGrid a.grid-card[data-topnews="true"].tct-v8-promoted:not([data-support-card])').count() == promoted.count()
    # Mock the late-loading external Kit embed without changing its DOM slot.
    # Verify both edges at multiple desktop widths and after the form expands.
    for width in (1440, 1024):
        page.set_viewport_size({'width':width,'height':900})
        page.locator('.newsletter-inline-slot--category-hero').evaluate("""(slot) => {
            let form = slot.querySelector('[data-tct-test-form]');
            if (!form) {
                form = document.createElement('div');
                form.dataset.tctTestForm = '';
                slot.append(form);
            }
            form.style.height = '340px';
        }""")
        newsletter = page.locator('.newsletter-inline-slot--category-hero').bounding_box()
        support = page.locator('.tct-v8-support').bounding_box()
        hero = page.locator('[data-cat-hero="all"] .hero-v3-link').bounding_box()
        rail = page.locator('.tct-v8-rail-stories').bounding_box()
        assert abs(hero['y']-rail['y'])<1, (width,hero,rail)
        assert abs(hero['y']+hero['height']-rail['y']-rail['height'])<2, (width,hero,rail)
        assert abs(newsletter['y']-support['y'])<1, (width,newsletter,support)
        assert abs(newsletter['y']+newsletter['height']-support['y']-support['height'])<1, (width,newsletter,support)
    page.locator('[data-tct-test-form]').evaluate('(e) => e.remove()')
    page.set_viewport_size({'width':1440,'height':900})
    # Approved V8 values were measured directly in Chromium from the preview.
    assert page.locator('.tct-v8-advertise').evaluate("(e)=>getComputedStyle(e).backgroundColor") == 'rgb(237, 130, 111)'
    assert page.locator('.tct-v8-advertise').evaluate("(e)=>getComputedStyle(e).borderRadius") == '12px'
    nav = page.locator('.masthead-nav-row').bounding_box()
    tabs = page.locator('.category-nav--primary > .cat-btn, .nav-sections-toggle')
    assert abs(nav['height']-44.25)<1, nav
    for tab in tabs.all():
        r = tab.bounding_box()
        assert abs(r['y']-nav['y'])<1 and abs(r['height']-nav['height'])<1, (tab.inner_text(),r,nav)
    active = page.locator('.category-nav--primary > .cat-btn.active')
    assert active.evaluate("(e)=>getComputedStyle(e).borderBottomWidth") == '3px'
    assert active.evaluate("(e)=>getComputedStyle(e).borderBottomColor") == 'rgb(255, 255, 255)'
    for legacy in page.locator('.membership-header-signin,.membership-header-welcome').all():
        assert not legacy.is_visible()
    if os.environ.get('TCT_DESIGN_SCREENSHOTS'):
        page.screenshot(path=str(Path(os.environ['TCT_DESIGN_SCREENSHOTS'])/'v8-desktop-verification.png'))
    for key in ['martin','st_lucie','indian_river','sports','things_to_do']:
        page.goto(origin+'/?cat='+key,wait_until='domcontentloaded')
        page.locator('.homepage-v2.tct-v8-ready').wait_for()
        assert page.locator('.tct-v8-section-heading h1').inner_text().endswith('News')
        assert page.locator('h1:visible').count() == 1
        assert page.locator('[data-cat-hero="'+key+'"] h2.hero-v3-headline').is_visible()
        assert page.locator('[data-cat-hero="'+key+'"]').is_visible()
        assert page.locator('[data-cat-hero="'+key+'"] .hero-v3-summary:visible').count() == 0
        assert not page.locator('.county-panels-grid').is_visible()
    for path in ['/events.html','/advertise.html','/podcast/','/archive.html']:
        page.goto(origin+path,wait_until='domcontentloaded')
        assert page.locator('.tct-v8-advertise').is_visible()
    articles=sorted((ROOT/'articles').glob('*.html'),reverse=True)
    chosen=next(x for x in articles if 'class="tct-v8-author-photo"' in x.read_text(encoding='utf-8'))
    page.goto(origin+'/articles/'+chosen.name,wait_until='domcontentloaded')
    page.locator('.tct-v8-author-photo').wait_for()
    assert page.locator('.tct-v8-author-photo').get_attribute('src')=='/images/andrew-dobrow.png'
    page.wait_for_function("document.querySelector('.tct-v8-author-photo').naturalWidth > 0")
    # Regular articles have no generated deck. Keep the headline and byline aligned.
    page.goto(origin+'/articles/2026-12-07-fort-pierce-billboard-height-ordinance.html',wait_until='domcontentloaded')
    assert page.locator('.tct-v8-article-deck').count() == 0
    assert page.locator('meta[name="tct:article-deck"]').count() == 0
    assert page.locator('.article-headline + .tct-v8-compact-byline').count() == 1
    assert page.locator('.tct-v8-compact-byline > .article-times').count() == 1
    ad = page.locator('.mv-headline-ad')
    assert ad.count() == 1
    target = ad.locator('.mv_slot_target_desktop[data-slot="SidebarAtf"][data-hint-slot-sizes="d300x250"]')
    assert target.count() == 1
    for width in (1920, 1440, 1024, 901, 900, 390):
        page.set_viewport_size({'width': width, 'height': 900})
        assert page.locator('.tct-article-top-ask,.tct-returning-reader-ask').count() == 0
        support = page.locator('.tct-article-reader-support')
        assert support.count() == 1
        assert_paragraph_gap(support.locator('.tct-article-reader-support__copy > p'), width)
        signature = support.locator('.tct-support-signature')
        assert signature.locator('strong').inner_text() == 'Andrew Dobrow'
        assert signature.locator('span').inner_text() == 'Founder & Publisher'
        copy = support.locator('.tct-article-reader-support__copy').bounding_box()
        button = support.locator('.tct-article-reader-support__button')
        action = button.bounding_box()
        assert action['y'] >= copy['y'] + copy['height'] - 1, (width, copy, action)
        assert abs(action['x'] - copy['x']) < 2 and abs(action['width'] - copy['width']) < 2, (width, copy, action)
        assert button.evaluate("e => getComputedStyle(e).backgroundColor") == 'rgb(189, 80, 62)'
        assert button.evaluate("e => getComputedStyle(e).color") == 'rgb(255, 255, 255)'
        assert action['height'] >= 56
        # Only the editorial reading text changes; headline and UI retain DM Sans.
        body_font = page.locator('.article-body p').first.evaluate("""e => {
            const s = getComputedStyle(e);
            return {family:s.fontFamily,size:parseFloat(s.fontSize),line:parseFloat(s.lineHeight)};
        }""")
        assert body_font['family'].split(',')[0].strip(' "').lower() == 'georgia', (width, body_font)
        assert body_font['size'] == (19 if width > 900 else 18), (width, body_font)
        assert abs(body_font['line'] / body_font['size'] - 1.75) < .01, (width, body_font)
        assert 'DM Sans' in page.locator('.article-headline').evaluate('e => getComputedStyle(e).fontFamily')
        wrap = page.locator('.article-headline').evaluate("e => getComputedStyle(e).textWrap")
        assert wrap in ('pretty', 'wrap'), (width, wrap)
        photo = page.locator('.tct-v8-compact-byline > .tct-v8-author-photo').bounding_box()
        author = page.locator('.tct-v8-compact-byline > .article-byline').bounding_box()
        date = page.locator('.tct-v8-compact-byline > .article-times').bounding_box()
        assert abs(author['x'] - date['x']) < 1, (width, author, date)
        assert author['x'] >= photo['x'] + photo['width'] + 8
        assert date['y'] >= author['y'] + author['height'] - 1
        # The portrait is centered beside the name and stacked publication timestamps,
        # not top-aligned to the author's first text line.
        meta = page.locator('.tct-v8-compact-byline').bounding_box()
        assert abs((photo['y'] + photo['height'] / 2) - (meta['y'] + meta['height'] / 2)) <= 10, (width, photo, meta)
        column = page.locator('.article-main-column').bounding_box()
        rect = page.locator('.article-headline').bounding_box()
        assert abs(rect['x'] - column['x']) < 2, (width, rect, column)
        assert abs(rect['width'] - column['width']) < 2, (width, rect, column)
        if width > 900:
            rail = page.locator('.article-side-rail').bounding_box()
            assert abs(rail['x'] - column['x'] - column['width'] - 32) < 2, (width, rail, column)
            assert rail['width'] >= 300, (width, rail)
            slot = ad.bounding_box()
            assert slot and abs(slot['width'] - 300) < 1 and slot['height'] >= 250, (width, slot)
            assert slot['x'] >= rect['x'] + rect['width'] - 1, (width, slot, rect)
            assert abs(slot['x'] - rail['x']) < 2, (width, slot, rail)
            assert abs(slot['y'] - rect['y']) < 4, (width, slot, rect)
            date = page.locator('.article-times').bounding_box()
            hero_image = page.locator('.article-hero-image').bounding_box()
            assert 0 <= hero_image['y'] - date['y'] - date['height'] <= 40, (width, hero_image, date)
            related = page.locator('.article-side-rail .related-section').first.bounding_box()
            assert related['y'] >= slot['y'] + slot['height'] - 1, (width, related, slot)
            # Enlarging the reserved right-column box must not shift the image.
            ad.evaluate("(e) => e.style.minHeight = '420px'")
            assert abs(page.locator('.article-hero-image').bounding_box()['y'] - hero_image['y']) < 1
            ad.evaluate("(e) => e.removeAttribute('style')")
            # A filled ad of the specified size must not shift the story down.
            target.evaluate("(e) => { e.style.height = '250px'; e.style.width = '300px'; }")
            assert abs(page.locator('.article-main-column').bounding_box()['y'] - column['y']) < 1
            target.evaluate("(e) => e.removeAttribute('style')")
        else:
            assert not ad.is_visible() and ad.bounding_box() is None, width
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 2'), width
    page.set_viewport_size({'width': 1440, 'height': 900})
    page.evaluate("document.body.classList.add('mv-no-ads')")
    assert not ad.is_visible()
    page.evaluate("document.body.classList.remove('mv-no-ads')")
    # Sponsored pages must never initialize Mediavine, even for anonymous
    # readers. The normal article above retains its monetized desktop slot.
    sponsored_slugs = (
        '2026-10-04-three-generations-later-packard-roofing-remains-rooted-on-the-treasure-coast',
        '2026-10-21-new-xfinity-store-opens-in-stuart-comcast-announces-35000-grant-for-martin-county-pal',
        'florida-roof-age-law-roof-inspection-treasure-coast-homeowners',
    )
    ad_requests = []
    def track_ad_request(request):
        if 'mediavine.com' in request.url or '/member-ad-gate.js' in request.url:
            ad_requests.append(request.url)
    page.on('request', track_ad_request)
    for slug in sponsored_slugs:
        for width in (1440, 390):
            page.set_viewport_size({'width':width,'height':900})
            ad_requests.clear()
            page.goto(origin+'/articles/'+slug+'.html',wait_until='load')
            assert page.locator('style[data-tct-sponsored-ad-free]').count() == 1, slug
            assert page.locator('script[data-tct-mediavine-src],script[src*="scripts.mediavine.com"],script[src*="/member-ad-gate.js"]').count() == 0, slug
            assert not ad_requests, (slug,width,ad_requests)
            assert page.locator('.tct-article-top-ask').count() == 0, slug
            assert page.locator('.article-sponsored-byline').is_visible(), slug
            assert page.locator('.article-body').is_visible(), slug
            assert page.locator('.mv-headline-ad:visible,.mv-leader:visible,.article-ad-banner:visible,.article-banner-slot:visible,.article-house-banner:visible').count() == 0, slug
    page.remove_listener('request', track_ad_request)
    page.set_viewport_size({'width':1440,'height':900})
    # Use an actual article with both publication and update timestamps.
    page.goto(origin+'/articles/2026-12-07-search-continues-for-boy-pulled-into-drainage-system-near-rosarita-road-in-st-lu.html',wait_until='domcontentloaded')
    for width in (1440, 1024, 390):
        page.set_viewport_size({'width':width,'height':900})
        byline = page.locator('.tct-v8-compact-byline > .article-byline')
        published = page.locator('.tct-v8-compact-byline .article-published')
        updated = page.locator('.tct-v8-compact-byline .article-updated')
        assert byline.count() == published.count() == updated.count() == 1
        for timestamp in (published, updated):
            assert abs(timestamp.bounding_box()['x'] - byline.bounding_box()['x']) < 1
            assert timestamp.evaluate("e => ['none','normal'].includes(getComputedStyle(e,'::before').content)")
            assert timestamp.evaluate("e => parseFloat(getComputedStyle(e).paddingLeft) === 0 && parseFloat(getComputedStyle(e).textIndent) === 0")
        assert updated.bounding_box()['y'] >= published.bounding_box()['y'] + published.bounding_box()['height'] - 1
    page.set_viewport_size({'width':1440,'height':900})
    # Regression for the exact headline whose balanced lines left excessive
    # whitespace beside the ad. Measure the rendered text, not just its H1 box.
    page.goto(origin+'/articles/2026-12-12-martin-county-tropical-farms-water-treatment-expansion.html',wait_until='domcontentloaded')
    assert page.locator('script[data-tct-headline-fit]').count() == 1
    for width in (1920, 1440, 1365, 1024, 768, 430, 390, 375, 320):
        page.set_viewport_size({'width':width,'height':900})
        page.evaluate("() => document.fonts.ready.then(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))))")
        metrics = page.locator('.article-headline').evaluate("""e => {
            const style = getComputedStyle(e), box = e.getBoundingClientRect();
            const range = document.createRange();
            range.selectNodeContents(e);
            const lines = [...range.getClientRects()].filter(r => r.width > 0);
            return {width:box.width,font:parseFloat(style.fontSize),wrap:style.textWrap,
                    fill:Math.max(...lines.map(r => r.right-box.left))/box.width,
                    count:Math.round(box.height/parseFloat(style.lineHeight)),
                    fit:e.style.getPropertyValue('--v8-headline-fit'),
                    overflow:e.scrollWidth>e.clientWidth+1};
        }""")
        assert not metrics['overflow'], (width,metrics)
        assert abs(metrics['width']-page.locator('.article-main-column').bounding_box()['width']) < 2, (width,metrics)
        if width >= 1365:
            assert metrics['fill'] >= .82, (width,metrics)
            assert 36.9 <= metrics['font'] <= 42, (width,metrics)
        if width <= 900:
            assert metrics['wrap'] in ('pretty', 'wrap'), (width,metrics)
            assert metrics['font'] >= 24, (width,metrics)
            # Temporarily restore the responsive CSS baseline. A reduction
            # must save a whole line and stay within the approved 12% cap.
            baseline = page.locator('.article-headline').evaluate("""e => {
                const prop = '--v8-headline-fit';
                const value = e.style.getPropertyValue(prop);
                e.style.removeProperty(prop);
                const s = getComputedStyle(e);
                const result = {font:parseFloat(s.fontSize),
                    lines:Math.round(e.getBoundingClientRect().height/parseFloat(s.lineHeight))};
                if (value) e.style.setProperty(prop, value);
                return result;
            }""")
            assert metrics['font'] >= baseline['font'] * .88 - .05, (width,metrics,baseline)
            assert metrics['font'] <= baseline['font'] + .05, (width,metrics,baseline)
            if metrics['fit']:
                assert metrics['count'] < baseline['lines'], (width,metrics,baseline)
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 2'), width
    page.set_viewport_size({'width':1440,'height':900})
    # Long headlines must use a compact, width-aware size without overflow.
    page.goto(origin+'/articles/2026-12-07-property-insurance-rates-fall-up-to-116-for-more-than-177100-florida-policyholde.html',wait_until='domcontentloaded')
    long_headline = page.locator('.article-headline')
    assert long_headline.get_attribute('data-v8-headline-size') in ('long','extended')
    for width in (1440, 1024, 390):
        page.set_viewport_size({'width':width,'height':900})
        metrics = long_headline.evaluate("""e => {
            const s = getComputedStyle(e);
            return {font:parseFloat(s.fontSize),lines:e.getBoundingClientRect().height/parseFloat(s.lineHeight),
                    overflow:e.scrollWidth>e.clientWidth+1};
        }""")
        assert metrics['font'] <= (42 if width>900 else 31), (width,metrics)
        assert not metrics['overflow'], (width,metrics)
    page.set_viewport_size({'width':1440,'height':900})
    # The real GA loader is blocked above, but its local gtag queue remains.
    # Exercise the actual delegated analytics listener without sending test data.
    tracked = next(x for x in articles if all(
        marker in x.read_text(encoding='utf-8') for marker in (
            'data-tct-recirculation-link="inline"',
            'data-tct-recirculation-link="read_next"',
            'data-tct-recirculation-link="sidebar"',
        )
    ))
    page.goto(origin+'/articles/'+tracked.name,wait_until='domcontentloaded')
    assert page.evaluate("""() => window.dataLayer.some(e =>
        e[0] === 'config' && e[1] === 'G-GLJY7M6F3G')""")
    page.evaluate("""() => sessionStorage.removeItem('tct_article_paths_in_session')""")
    page.reload(wait_until='domcontentloaded')
    for placement in ('inline','read_next','sidebar'):
        link = page.locator('a[data-tct-recirculation-link="'+placement+'"]').first
        assert link.is_visible(), placement
        destination = link.get_attribute('href')
        assert destination.startswith('/articles/'), destination
        assert link.evaluate("""(a) => {
            const before = window.dataLayer.length;
            a.addEventListener('click', e => e.preventDefault(), {once:true});
            a.dispatchEvent(new MouseEvent('click', {bubbles:true,cancelable:true}));
            const events = window.dataLayer.slice(before).filter(e =>
                e[0] === 'event' && e[1] === 'article_recirculation_click');
            return events.length === 1 &&
                events[0][2].placement === a.dataset.tctRecirculationLink &&
                events[0][2].source_article === location.pathname.split('/').pop().replace(/\\.html$/i,'') &&
                events[0][2].destination_article === a.getAttribute('href').split('/').pop().replace(/\\.html$/i,'');
        }"""), placement
    page.goto(origin+destination,wait_until='domcontentloaded')
    assert page.evaluate("""() => window.dataLayer.filter(e =>
        e[0] === 'event' && e[1] === 'article_second_view').length === 1""")
    page.reload(wait_until='domcontentloaded')
    assert page.evaluate("""() => !window.dataLayer.some(e =>
        e[0] === 'event' && e[1] === 'article_second_view')""")
    # Verify real scroll behavior on both homepage and article pages.
    # A computed sticky declaration alone is insufficient if an ancestor clips it.
    for width in (1440, 1024, 390, 320):
        page.set_viewport_size({'width':width,'height':844})
        for path in ('/', '/articles/2026-12-07-fort-pierce-billboard-height-ordinance.html'):
            page.goto(origin+path,wait_until='domcontentloaded')
            masthead = page.locator('header.site-masthead')
            assert masthead.evaluate("e => getComputedStyle(e).position") == 'sticky', (width,path)
            page.evaluate("window.scrollTo(0, Math.min(650, document.documentElement.scrollHeight - innerHeight))")
            page.wait_for_function("window.scrollY > 100")
            page.wait_for_function("Math.abs(document.querySelector('header.site-masthead').getBoundingClientRect().top - parseFloat(getComputedStyle(document.querySelector('header.site-masthead')).top)) <= 2")
            if width <= 900:
                page.locator('.mobile-nav-toggle-button').click()
                assert page.locator('#tct-mobile-nav').is_visible()
                assert page.locator('#tct-mobile-nav a[href="/advertise.html"]').is_visible()
                page.locator('.mobile-nav-toggle-button').click()
            assert masthead.evaluate("e => { const r=e.getBoundingClientRect(); const hit=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2); return !!hit && e.contains(hit); }"), (width,path)
            page.evaluate("window.scrollTo(0,0)")
    # Town-page titles must scroll away behind the site masthead, not inherit
    # the legacy global sticky header rule and cover navigation.
    for width in (1440, 390):
        page.set_viewport_size({'width':width,'height':844})
        for path in ('/fort-pierce/', '/stuart/', '/vero-beach/'):
            page.goto(origin+path,wait_until='domcontentloaded')
            masthead = page.locator('header.site-masthead')
            title = page.locator('.city-page > header.city-page-hero')
            assert title.count() == 1, (width,path)
            assert title.evaluate("e => getComputedStyle(e).position") == 'static', (width,path)
            assert masthead.evaluate("e => getComputedStyle(e).position") == 'sticky', (width,path)
            page.evaluate("window.scrollTo(0, Math.min(650, document.documentElement.scrollHeight - innerHeight))")
            page.wait_for_function("window.scrollY > 100")
            page.wait_for_function("Math.abs(document.querySelector('header.site-masthead').getBoundingClientRect().top - parseFloat(getComputedStyle(document.querySelector('header.site-masthead')).top)) <= 2")
            assert title.evaluate("e => e.getBoundingClientRect().bottom <= document.querySelector('header.site-masthead').getBoundingClientRect().bottom"), (width,path)
            assert masthead.evaluate("e => { const r=e.getBoundingClientRect(); return [0.25,0.5,0.75].every(f => { const hit=document.elementFromPoint(r.left+r.width*f,r.top+r.height/2); return !!hit && e.contains(hit); }); }"), (width,path)
            page.evaluate("window.scrollTo(0,0)")
    for width in [390,320]:
        page.set_viewport_size({'width':width,'height':844})
        page.goto(origin+'/',wait_until='domcontentloaded')
        page.locator('.homepage-v2.tct-v8-ready').wait_for()
        assert not page.locator('.tct-v8-advertise').is_visible()
        assert page.locator('.homepage-v2 .hero-v3-summary:visible').count() == 0
        assert page.locator('.mobile-nav-toggle-button').is_visible()
        assert not page.locator('.masthead-nav-row').is_visible()
        assert page.locator('.tct-donate-header').evaluate("(e)=>getComputedStyle(e).backgroundColor") == 'rgb(237, 130, 111)'
        if width == 390 and os.environ.get('TCT_DESIGN_SCREENSHOTS'):
            page.screenshot(path=str(Path(os.environ['TCT_DESIGN_SCREENSHOTS'])/'v8-mobile-verification.png'))
        page.locator('.mobile-nav-toggle-button').click()
        assert page.locator('#tct-mobile-nav').is_visible()
        assert page.locator('#tct-mobile-nav a[href="/advertise.html"]').is_visible()
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 2')
    # Compare the actual masthead against the homepage, not merely its sticky
    # declaration. Include every generated topic/county hub and existing towns.
    hub_paths = [
        "/" + slug + "/" for slug in (
            "development", "traffic", "housing", "property-taxes", "hurricane-guide",
            "martin", "st-lucie", "indian-river", "stuart", "fort-pierce", "vero-beach",
        ) if (ROOT / slug / "index.html").is_file()
    ]
    assert "/property-taxes/" in hub_paths, "Property tax hub missing from deployment"
    comparison_paths = hub_paths + [
        "/articles/2026-12-07-fort-pierce-billboard-height-ordinance.html",
        "/archive.html", "/about.html", "/news-tip.html",
    ]

    def masthead_signature():
        return page.locator("header.site-masthead").evaluate("""header => {
            const selectors = ['.masthead-top-row', '.wordmark', '.wordmark-tct',
                '.wordmark-full', '.header-actions', '.tct-donate-header',
                '.tct-donate-header .membership-subscribe-label',
                '.tct-donate-header svg', '.tct-v8-advertise',
                '.tct-search-toggle--desktop', '.mobile-nav-toggle-button', '.masthead-nav-row'];
            return Object.fromEntries(selectors.map(selector => {
                const el = header.querySelector(selector);
                if (!el) return [selector, null];
                const style = getComputedStyle(el), rect = el.getBoundingClientRect();
                return [selector, {display:style.display, background:style.backgroundColor,
                    color:style.color, font:style.fontFamily, fontSize:style.fontSize,
                    weight:style.fontWeight, padding:style.padding, radius:style.borderRadius,
                    width:Math.round(rect.width), height:Math.round(rect.height)}];
            }));
        }""")

    for width in (1440, 390, 320):
        page.set_viewport_size({"width":width,"height":844})
        page.goto(origin + "/", wait_until="domcontentloaded")
        page.locator(".homepage-v2.tct-v8-ready").wait_for()
        expected = masthead_signature()
        nav = page.locator("header.site-masthead nav a").evaluate_all("links => links.map(a => [a.getAttribute('href'), a.textContent.trim()])")
        for path in comparison_paths:
            page.goto(origin + path, wait_until="domcontentloaded")
            actual = masthead_signature()
            for selector, signature in expected.items():
                assert actual[selector] is not None, (width, path, selector)
                for prop, value in signature.items():
                    if prop in ("width", "height"):
                        assert abs(actual[selector][prop] - value) <= 2, (width, path, selector, prop, actual[selector][prop], value)
                    else:
                        assert actual[selector][prop] == value, (width, path, selector, prop, actual[selector][prop], value)
            assert page.locator("header.site-masthead nav a").evaluate_all("links => links.map(a => [a.getAttribute('href'), a.textContent.trim()])") == nav, (width, path)
            assert page.locator("#tct-site-search").count() == 1, (width, path)
            assert page.locator("header.site-masthead").evaluate("e => getComputedStyle(e).position") == "sticky", (width, path)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 2"), (width, path)
            if width <= 900:
                page.locator(".mobile-nav-toggle-button").click()
                assert page.locator("#tct-mobile-nav").is_visible(), (width, path)
                assert page.locator('#tct-mobile-nav a[href="/advertise.html"]').is_visible()
                page.locator(".mobile-nav-toggle-button").click()
            else:
                page.locator(".tct-search-toggle--desktop").click()
                assert page.locator("#tct-site-search").is_visible(), (width, path)
                page.locator(".tct-search-close").click()
                assert not page.locator("#tct-site-search").is_visible(), (width, path)

    # Mediavine placeholders track rendered story cards, never hidden/support cards.
    page.set_viewport_size({'width':320,'height':844})
    page.goto(origin+'/',wait_until='domcontentloaded')
    page.locator('.homepage-v2.tct-v8-ready').wait_for()
    def grid_ad_state():
        return page.locator('#articlesGrid').evaluate("""grid => {
            const children = [...grid.children];
            const visible = children.filter(e => e.matches('a.grid-card:not([data-support-card]):not(.support-grid-card):not(.tct-donation-card):not(.tct-advertise-card)') && getComputedStyle(e).display !== 'none' && getComputedStyle(e).visibility !== 'hidden' && e.getClientRects().length)
                .sort((a,b)=>Number(getComputedStyle(a).order)-Number(getComputedStyle(b).order));
            const slots = children.filter(e=>e.matches('.mv-grid-ad'))
                .sort((a,b)=>Number(getComputedStyle(a).order)-Number(getComputedStyle(b).order));
            const cat = new URLSearchParams(location.search).get('cat') || 'all';
            const expected = children.filter(e=>e.matches('a.grid-card:not([data-support-card]):not(.support-grid-card):not(.tct-donation-card):not(.tct-advertise-card)') &&
                (cat === 'all' ? !e.dataset.sectionOwner && e.dataset.topnews === 'true' : e.dataset.sectionOwner === cat))
                .slice(cat === 'all' ? 4 : 3)
                .filter(e=>e.style.display !== 'none' && !e.hidden);
            const sequence = children.filter(e=>visible.includes(e) || slots.includes(e))
                .sort((a,b)=>Number(getComputedStyle(a).order)-Number(getComputedStyle(b).order));
            let seen=0;
            const visualPositions=[];
            for (const e of sequence) {if (slots.includes(e)) visualPositions.push(seen); else seen++;}
            return {count:visible.length, expected:expected.length,
                correctDeck:visible.every((e,i)=>e===expected[i]),
                positions:slots.map(e=>visible.indexOf(e.previousElementSibling)+1),
                visualPositions, empty:slots.every(e=>!e.childNodes.length)};
        }""")
    def assert_grid_ads():
        state = grid_ad_state()
        assert state['count'] == state['expected'] and state['correctDeck'], state
        assert state['positions'] == state['visualPositions'] == list(range(6,state['count']+1,6)), state
        assert state['empty'], state
    page.set_viewport_size({'width':390,'height':844})
    for cat in ('all','martin','st_lucie','indian_river'):
        page.goto(origin+('/' if cat=='all' else '/?cat='+cat),wait_until='domcontentloaded')
        page.locator('.homepage-v2.tct-v8-ready').wait_for()
        assert_grid_ads()
    # Force a long county deck so the sixth-card case remains tested even when
    # the current newsroom has fewer than six visible cards after promotion.
    page.locator('#articlesGrid').evaluate("""grid => {
        const card = [...grid.children].find(e=>e.matches('a.grid-card') && e.dataset.sectionOwner==='indian_river');
        if (!card) throw Error('No county card fixture');
        for(let i=0;i<13;i++){
            const clone=card.cloneNode(true);
            clone.dataset.tctAdTest='true';
            clone.classList.remove('tct-v8-promoted','tct-v8-filtered');
            clone.style.display='flex';
            clone.style.order='99';
            if(i===2)clone.style.display='none';
            grid.append(clone);
        }
    }""")
    page.wait_for_function("document.querySelectorAll('#articlesGrid > .mv-grid-ad').length >= 2")
    assert_grid_ads()
    page.locator('#articlesGrid > .mv-grid-ad').first.evaluate("e=>{e.dataset.testFilled='yes'; e.append(document.createElement('span'))}")
    page.locator('#articlesGrid a[data-tct-ad-test]').last.evaluate("e=>e.style.color='red'")
    assert page.locator('#articlesGrid > .mv-grid-ad[data-test-filled="yes"] span').count()==1
    page.set_viewport_size({'width':1440,'height':900})
    page.wait_for_function("document.querySelectorAll('#articlesGrid > .mv-grid-ad').length === 0")
    page.set_viewport_size({'width':390,'height':844})
    page.wait_for_function("document.querySelectorAll('#articlesGrid > .mv-grid-ad').length >= 2")
    assert_grid_ads()
    page.locator('.mobile-nav-toggle-button').click()
    page.locator('#tct-mobile-nav [data-cat="martin"]').click()
    page.wait_for_function("location.search === '?cat=martin' && document.querySelector('.tct-v8-section-heading h1').textContent === 'Martin County News'")
    assert_grid_ads()
    page.locator('.mobile-nav-toggle-button').click()
    page.locator('#tct-mobile-nav [data-cat="all"]').click()
    page.wait_for_function("!document.querySelector('.tct-v8-section-heading') && document.querySelector('[data-cat-hero=all] h1.hero-v3-headline')")
    assert page.locator('h1:visible').count() == 1
    assert page.locator('[data-cat-hero="all"] h1.hero-v3-headline').is_visible()
    page.goto(origin+'/?cat=sports',wait_until='domcontentloaded')
    page.locator('.homepage-v2.tct-v8-ready').wait_for()
    assert page.locator('#articlesGrid > .mv-grid-ad').count()==0
    if os.environ.get("TCT_DESIGN_ROOT"):
        # Artifact-specific compatibility: this older partner landing page
        # deliberately consumes the existing ranking report, not the app feed.
        ranking = json.loads((ROOT/"data/top-stories-ranking-report.json").read_text())
        expected = ["/articles/"+row["slug"]+".html" for row in ranking["selected"][:4]
                    if row.get("slug") and row.get("headline")]
        assert expected
        page.goto(origin+"/partners/treasure-coast-community-news.html",wait_until="domcontentloaded")
        links=page.locator("[data-membership-top-stories] .membership-story-card-link")
        links.first.wait_for()
        assert links.evaluate_all("(nodes) => nodes.map(a => new URL(a.href).pathname)") == expected
    browser.close()
server.shutdown()
print('PASS: production V8 browser smoke test, article photo, category navigation, mobile drawer and utility pages.')
