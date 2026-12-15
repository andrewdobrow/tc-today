// -- NEXTDOOR iOS IN-APP BROWSER COMPATIBILITY --
// Nextdoor's iOS WKWebView currently exposes page content through its native
// translucent toolbar above a sticky site header. Keep the workaround tightly
// scoped: only the Nextdoor iOS app loses sticky masthead behavior.
(function applyNextdoorIosMastheadCompatibility() {
  const ua = navigator.userAgent || "";
  const platform = navigator.platform || "";
  const touchPoints = Number(navigator.maxTouchPoints || 0);
  const isIOS = /iPhone|iPad|iPod/i.test(ua) ||
    (platform === "MacIntel" && touchPoints > 1);
  const isNextdoor = /\bNextdoor(?:\/|\s|$)/i.test(ua);

  if (isIOS && isNextdoor) {
    document.documentElement.classList.add("tct-nextdoor-ios");
  }
})();

// -- HERO EXPAND / COLLAPSE (grid cards link out, only heroes expand) --
function toggleExpand(btn) {
  const container = btn.closest(".hero");
  if (container) expandContainer(container);
}

function expandContainer(container) {
  const expand = container.querySelector(".article-expand");
  if (!expand) return;
  const summary = container.querySelector(".hero-summary");
  const foot    = container.querySelector(".hero-foot");
  const btn     = container.querySelector(".expand-btn");
  const isOpen  = expand.classList.contains("open");

  if (isOpen) {
    collapseContainer(container);
  } else {
    container.dataset.scrollTarget = window.pageYOffset + container.getBoundingClientRect().top - 70;
    expand.classList.add("open");
    if (summary) summary.style.display = "none";
    if (foot)    foot.style.display    = "none";
    if (btn)     btn.innerHTML = "Close &uarr;";
    setTimeout(() => expand.scrollIntoView({ behavior: "smooth", block: "nearest" }), 50);
  }
}

function collapseContainer(container) {
  const expand  = container.querySelector(".article-expand");
  const summary = container.querySelector(".hero-summary");
  const foot    = container.querySelector(".hero-foot");
  const btn     = container.querySelector(".expand-btn");

  expand.classList.remove("open");
  if (summary) summary.style.display = "";
  if (foot)    foot.style.display    = "";
  if (btn)     btn.innerHTML = "Continue reading &darr;";

  const target = parseFloat(container.dataset.scrollTarget);
  if (!isNaN(target)) {
    requestAnimationFrame(() => {
      window.scrollTo({ top: Math.max(0, target), behavior: "auto" });
    });
  }
}

function collapseThis(collapseBtn) {
  collapseContainer(collapseBtn.closest(".hero"));
}

// Clicking a hero (not a button/link) toggles it. Grid cards are <a> links so
// they navigate normally.
document.addEventListener("click", e => {
  if (e.target.closest("button, a")) return;
  const container = e.target.closest(".hero");
  if (!container) return;
  expandContainer(container);
});

// -- SHARE --
async function shareArticle(btn) {
  const headline = btn.dataset.headline || document.title;
  const url      = btn.dataset.url || window.location.href;
  const shareData = { title: headline, text: headline, url };
  try {
    if (navigator.share) {
      await navigator.share(shareData);
    } else {
      await navigator.clipboard.writeText(url);
      const orig = btn.innerHTML;
      btn.innerHTML = "Copied &#10003;";
      setTimeout(() => { btn.innerHTML = orig; }, 1500);
    }
  } catch (e) {}
}

// -- EDITORIAL RECIRCULATION ANALYTICS --
// One delegated listener covers the in-story link, Read Next and sidebar links.
// Ordinary links retain their natural navigation and all Mediavine ad slots.
document.addEventListener("click", (event) => {
  const target = event.target && typeof event.target.closest === "function"
    ? event.target.closest("a[data-tct-recirculation-link]")
    : null;
  if (!target) return;
  const placement = target.getAttribute("data-tct-recirculation-link");
  const href = target.getAttribute("href") || "";
  if (!href.startsWith("/articles/")) return;
  if (typeof window.gtag !== "function") return;
  try {
    window.gtag("event", "article_recirculation_click", {
      placement,
      source_article: window.location.pathname.split("/").pop().replace(/\.html$/i, ""),
      destination_article: href.split("/").pop().replace(/\.html$/i, ""),
      transport_type: "beacon"
    });
  } catch (_) { /* Never block article navigation for analytics. */ }
});

// Count genuine second distinct article views within this tab/session. This
// complements link clicks, which alone cannot prove the next story loaded.
// No persistent identifier or personal data is stored.
(function trackSecondArticleView() {
  const path = window.location.pathname;
  if (!/^\/articles\/[^/]+\.html$/i.test(path)) return;
  try {
    const key = "tct_article_paths_in_session";
    const previous = JSON.parse(window.sessionStorage.getItem(key) || "[]");
    const visited = Array.isArray(previous) ? previous.filter(p =>
      typeof p === "string" && /^\/articles\/[^/]+\.html$/i.test(p)
    ).slice(-19) : [];
    if (visited.includes(path)) return;
    visited.push(path);
    window.sessionStorage.setItem(key, JSON.stringify(visited));
    if (visited.length === 2 && typeof window.gtag === "function") {
      window.gtag("event", "article_second_view", {
        article_path: path,
        transport_type: "beacon"
      });
    }
  } catch (_) { /* Analytics must never interfere with reading. */ }
})();

// -- CATEGORY FILTER --
// County-first navigation uses ordinary links so it remains fully functional
// without JavaScript. On the homepage only, links carrying data-cat switch the
// existing client-side news view instead of navigating away.
document.querySelectorAll(".category-nav [data-cat], .mobile-nav-panel [data-cat]").forEach(btn => {
  btn.addEventListener("click", (event) => {
    try {
      const homepageGrid = document.getElementById("articlesGrid");
      if (!homepageGrid) return;
      const cat = btn.dataset.cat;
      if (!cat) return;
      event.preventDefault();

      document.querySelectorAll(".nav-sections-toggle").forEach(b => b.classList.remove("active"));
      document.querySelectorAll(".category-nav [data-cat], .mobile-nav-panel [data-cat]").forEach(b => {
        const active = b.dataset.cat === cat;
        b.classList.toggle("active", active);
        if (active) {
          b.setAttribute("aria-current", "page");
          const sections = b.closest(".nav-sections");
          if (sections) {
            const toggle = sections.querySelector(".nav-sections-toggle");
            if (toggle) toggle.classList.add("active");
            sections.removeAttribute("open");
          }
        } else {
          b.removeAttribute("aria-current");
        }
      });

      const titles = {
        "all":          "Treasure Coast Today | Local News",
        "local_gov":    "Local Government — Treasure Coast Today",
        "crime":        "Crime & Safety — Treasure Coast Today",
        "business":     "Business — Treasure Coast Today",
        "sports":       "Sports — Treasure Coast Today",
        "things_to_do": "Things To Do — Treasure Coast Today",
        "florida":      "Florida — Treasure Coast Today",
        "martin":       "Martin County — Treasure Coast Today",
        "st_lucie":     "St. Lucie County — Treasure Coast Today",
        "indian_river": "Indian River County — Treasure Coast Today",
      };
      document.title = titles[cat] || "Treasure Coast Today";

      try {
        const newUrl = cat && cat !== "all"
          ? `${window.location.pathname}?cat=${cat}`
          : window.location.pathname;
        history.replaceState(null, "", newUrl);
      } catch (e) {}

      // Switch hero sections
      document.querySelectorAll("[data-cat-hero]").forEach(hero => {
        hero.style.display = hero.dataset.catHero === cat ? "block" : "none";
      });

      window.scrollTo({ top: 0, behavior: "smooth" });

      // Filter grid cards
      document.querySelectorAll(".grid-card").forEach(card => {
        if (card.classList.contains("support-grid-card")) return;
        const sectionOwner = card.dataset.sectionOwner || "";
        let show;
        if (cat === "all") {
          // Top News uses the globally deduped editorial deck only.
          show = !sectionOwner && card.dataset.topnews === "true";
        } else {
          // County/category views use their own dedicated server-built deck.
          // Never reconstruct a section from cross-category membership tags.
          show = sectionOwner === cat;
        }
        card.style.display = show ? "flex" : "none";
      });

      // Show only the active category's Older section. Top News shows none.
      document.querySelectorAll(".older-section").forEach(section => {
        section.style.display = (cat !== "all" && section.dataset.olderCat === cat)
          ? "block" : "none";
      });

      // County/category decks arrive from the server in editorial order: freshness
      // eligibility first, then urgency/importance + recency. Never re-sort them in
      // the browser by timestamp or they collapse back into blog chronology.
      const grid        = document.getElementById("articlesGrid");
      const supportCard = grid ? grid.querySelector(".support-grid-card") : null;
      const allStoryCards = grid
        ? Array.from(grid.querySelectorAll(".grid-card:not(.support-grid-card)"))
        : [];
      allStoryCards.forEach(card => { card.style.order = ""; });
      if (supportCard) supportCard.style.order = "";

      const visible = allStoryCards.filter(c => c.style.display !== "none");
      if (cat !== "all" && visible.length) {
        visible.forEach((card, index) => {
          // Preserve server editorial rank while leaving visual slot five open for
          // the membership/support card.
          card.style.order = String(index < 4 ? index : index + 1);
        });
        if (supportCard) supportCard.style.order = String(Math.min(4, visible.length));
      }

      // Reposition support card to 5th visible slot for DOM/accessibility order too.
      if (supportCard && grid) {
        const insertAfter = visible.length >= 4 ? visible[3] : visible[visible.length - 1];
        if (insertAfter) insertAfter.insertAdjacentElement("afterend", supportCard);
        supportCard.style.display = "flex";
      }
    } catch (e) {
      console.error("Category filter error:", e);
    }
  });
});

// -- INITIAL STATE: show only Top News hero + deduped grid on load --
document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll(".grid-card").forEach(card => {
    if (card.classList.contains("support-grid-card")) return;
    const sectionOwner = card.dataset.sectionOwner || "";
    card.style.display = (!sectionOwner && card.dataset.topnews === "true") ? "flex" : "none";
  });

  const params = new URLSearchParams(window.location.search);
  const catParam = params.get("cat");
  if (catParam) {
    const btn = Array.from(document.querySelectorAll(".category-nav [data-cat], .mobile-nav-panel [data-cat]")).find(b => b.dataset.cat === catParam);
    if (btn) btn.click();
  }
});


// -- MOBILE HAMBURGER NAVIGATION --
// Mobile uses a dedicated drawer instead of the horizontal category row.
// The desktop nav remains in the DOM and functional above 900px.
(() => {
  const mobileQuery = window.matchMedia("(max-width: 900px)");
  const toggle = document.querySelector(".mobile-nav-toggle-button");
  const panel = document.getElementById("tct-mobile-nav");
  if (!toggle || !panel) return;

  function setOpen(open, { restoreFocus = false } = {}) {
    const shouldOpen = Boolean(open && mobileQuery.matches);
    panel.hidden = !shouldOpen;
    toggle.setAttribute("aria-expanded", shouldOpen ? "true" : "false");
    toggle.setAttribute("aria-label", shouldOpen ? "Close navigation menu" : "Open navigation menu");
    document.documentElement.classList.toggle("mobile-nav-open", shouldOpen);
    if (!shouldOpen && restoreFocus) toggle.focus();
  }

  toggle.addEventListener("click", event => {
    event.preventDefault();
    setOpen(panel.hidden);
  });

  panel.addEventListener("click", event => {
    if (event.target.closest("a")) setOpen(false);
  });

  document.addEventListener("click", event => {
    if (panel.hidden || !mobileQuery.matches) return;
    if (panel.contains(event.target) || toggle.contains(event.target)) return;
    setOpen(false);
  });

  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && !panel.hidden) setOpen(false, { restoreFocus: true });
  });

  const syncViewport = () => {
    if (!mobileQuery.matches) setOpen(false);
  };
  if (mobileQuery.addEventListener) mobileQuery.addEventListener("change", syncViewport);
  else mobileQuery.addListener(syncViewport);
})();


// -- MOBILE MORE MENU --
// iOS Safari can require a second tap when :hover/:focus-within reveals a
// submenu before the native <details> click completes. On mobile, toggle the
// disclosure explicitly and preserve the horizontal category-strip position.
(() => {
  const mobileMoreQuery = window.matchMedia("(max-width: 900px)");
  const menus = Array.from(document.querySelectorAll(".nav-sections"));
  if (!menus.length) return;

  function positionMobileMenu(details) {
    const menu = details.querySelector(".nav-sections-menu");
    const row = details.closest(".masthead-nav-row");
    if (!menu) return;
    if (!mobileMoreQuery.matches || !details.open || !row) {
      menu.style.removeProperty("--mobile-more-top");
      return;
    }
    const rowBottom = Math.ceil(row.getBoundingClientRect().bottom);
    menu.style.setProperty("--mobile-more-top", `${rowBottom}px`);
  }

  menus.forEach(details => {
    const summary = details.querySelector(":scope > summary");
    if (!summary) return;

    summary.addEventListener("click", event => {
      if (!mobileMoreQuery.matches) return;

      event.preventDefault();
      const scroller = details.closest(".category-nav--primary");
      const savedScrollLeft = scroller ? scroller.scrollLeft : 0;
      const shouldOpen = !details.open;

      menus.forEach(other => {
        if (other !== details) other.removeAttribute("open");
      });

      details.open = shouldOpen;
      if (shouldOpen) positionMobileMenu(details);

      requestAnimationFrame(() => {
        if (scroller) scroller.scrollLeft = savedScrollLeft;
        if (details.open) positionMobileMenu(details);
      });
    });

    details.addEventListener("toggle", () => {
      if (details.open) positionMobileMenu(details);
    });
  });

  const repositionOpenMenu = () => {
    if (!mobileMoreQuery.matches) return;
    menus.forEach(details => {
      if (details.open) positionMobileMenu(details);
    });
  };

  window.addEventListener("resize", repositionOpenMenu, { passive: true });
  if (window.visualViewport) {
    window.visualViewport.addEventListener("resize", repositionOpenMenu, { passive: true });
    window.visualViewport.addEventListener("scroll", repositionOpenMenu, { passive: true });
  }
})();

// Close the Sections menu when focus moves away by pointer or Escape. Native
// <details>/<summary> retains keyboard and no-JS behavior; these are progressive
// enhancements only.
document.addEventListener("click", (event) => {
  document.querySelectorAll(".nav-sections[open]").forEach(menu => {
    if (!menu.contains(event.target)) menu.removeAttribute("open");
  });
});

document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  document.querySelectorAll(".nav-sections[open]").forEach(menu => {
    menu.removeAttribute("open");
    const toggle = menu.querySelector("summary");
    if (toggle) toggle.focus();
  });
});


// -- LOW-FRICTION DONATION LINKS --
// Direct every website donation CTA to the Stripe-hosted contribution page,
// including cached article and event HTML from before this change. This does
// not rewrite the /donate.html document URL or its canonical metadata.
(() => {
  const STRIPE_DONATION_URL = "https://donate.stripe.com/4gM5kw9LWfRb7uV6P34ZG01";

  function isDonationPageLink(link) {
    if (!(link instanceof HTMLAnchorElement)) return false;
    try {
      const url = new URL(link.getAttribute("href") || "", document.baseURI);
      return url.origin === window.location.origin &&
        url.pathname.replace(/\/+$/, "") === "/donate.html";
    } catch (_) {
      return false;
    }
  }

  function directDonationLink(link) {
    if (!isDonationPageLink(link)) return;
    link.href = STRIPE_DONATION_URL;
    link.rel = [link.rel, "noopener", "noreferrer"].filter(Boolean).join(" ");
  }

  function directAllDonationLinks() {
    document.querySelectorAll('a[href*="donate.html"]').forEach(directDonationLink);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", directAllDonationLinks, { once: true });
  } else {
    directAllDonationLinks();
  }

  // Handles dynamically inserted links and clicks before DOMContentLoaded,
  // without changing how normal navigation or middle-clicking works.
  document.addEventListener("click", (event) => {
    const link = event.target.closest?.("a[href]");
    if (link) directDonationLink(link);
  }, true);
})();

// Sitewide Kit popup disabled during the SEO experiment; inline signups remain.

// -- SITEWIDE ARTICLE SEARCH --
// Lazy-load the compact story index only after the reader opens/searches. The
// same index powers the masthead overlay and the dedicated /search.html page.
(() => {
  const INDEX_URL = '/data/story-index.json';
  let indexPromise = null;

  const escapeHtml = value => String(value == null ? '' : value).replace(/[&<>"']/g, char => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[char]));

  const normalize = value => String(value == null ? '' : value)
    .toLowerCase()
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/[^a-z0-9]+/g, ' ')
    .trim();

  function expandCommonTerms(query) {
    const raw = normalize(query);
    const aliases = {
      'psl': 'port st lucie',
      'irc': 'indian river county'
    };
    return aliases[raw] || raw;
  }

  async function loadIndex() {
    if (!indexPromise) {
      indexPromise = fetch(INDEX_URL, { cache: 'no-store', credentials: 'same-origin' })
        .then(response => {
          if (!response.ok) throw new Error('search index unavailable');
          return response.json();
        })
        .then(payload => payload && payload.stories ? Object.values(payload.stories) : [])
        .catch(error => {
          indexPromise = null;
          throw error;
        });
    }
    return indexPromise;
  }

  function scoreStories(stories, rawQuery) {
    const phrase = expandCommonTerms(rawQuery);
    if (phrase.length < 2) return [];
    const terms = phrase.split(/\s+/).filter(Boolean);

    return stories.map(meta => {
      const headline = normalize(meta.headline);
      const teaser = normalize(meta.teaser);
      const category = normalize(meta.category);
      const places = normalize([...(meta.cities || []), ...(meta.counties || [])].join(' '));
      const haystack = [headline, teaser, category, places].join(' ');
      if (!terms.every(term => haystack.includes(term))) return null;

      let score = 0;
      if (headline === phrase) score += 160;
      else if (headline.includes(phrase)) score += 90;
      else if (haystack.includes(phrase)) score += 30;
      terms.forEach(term => {
        if (headline.startsWith(term)) score += 18;
        else if (headline.includes(term)) score += 12;
        if (places.includes(term)) score += 6;
        if (category.includes(term)) score += 4;
        if (teaser.includes(term)) score += 2;
      });
      return { meta, score };
    }).filter(Boolean).sort((a, b) => {
      if (b.score !== a.score) return b.score - a.score;
      return String(b.meta.date || '').localeCompare(String(a.meta.date || ''));
    });
  }

  function formatDate(raw) {
    if (!raw) return '';
    const match = String(raw).match(/^(\d{4})-(\d{2})-(\d{2})/);
    if (!match) return String(raw);
    const date = new Date(`${match[1]}-${match[2]}-${match[3]}T12:00:00`);
    try {
      return new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', year: 'numeric' }).format(date);
    } catch (_) {
      return String(raw);
    }
  }

  function resultHtml(item, compact = false) {
    const meta = item.meta;
    const places = [...(meta.cities || []), ...(meta.counties || [])].filter(Boolean);
    const metaLine = [meta.category || 'Local News', places[0] || '', formatDate(meta.date)].filter(Boolean).join(' · ');
    const teaser = String(meta.teaser || '').trim();
    return `<a class="tct-search-result${compact ? ' tct-search-result--compact' : ''}" href="${escapeHtml(meta.url || '#')}">
      <span class="tct-search-result-meta">${escapeHtml(metaLine)}</span>
      <strong class="tct-search-result-title">${escapeHtml(meta.headline || 'Untitled story')}</strong>
      ${!compact && teaser ? `<span class="tct-search-result-teaser">${escapeHtml(teaser)}</span>` : ''}
    </a>`;
  }

  async function renderInto({ query, resultsEl, statusEl, limit, compact = false, fullResultsLink = false }) {
    const clean = String(query || '').trim();
    if (clean.length < 2) {
      if (resultsEl) resultsEl.innerHTML = '';
      if (statusEl) statusEl.textContent = clean ? 'Type at least two characters to search.' : 'Start typing to search TCT articles.';
      return;
    }
    if (statusEl) statusEl.textContent = 'Searching…';
    try {
      const stories = await loadIndex();
      const matches = scoreStories(stories, clean);
      const visible = matches.slice(0, limit);
      if (resultsEl) {
        let html = visible.map(item => resultHtml(item, compact)).join('');
        if (fullResultsLink && matches.length > visible.length) {
          html += `<a class="tct-search-view-all" href="/search.html?q=${encodeURIComponent(clean)}">View all ${matches.length} results →</a>`;
        }
        resultsEl.innerHTML = html;
      }
      if (statusEl) {
        if (!matches.length) statusEl.textContent = `No TCT articles found for “${clean}.”`;
        else if (matches.length === 1) statusEl.textContent = '1 article found';
        else statusEl.textContent = `${matches.length} articles found`;
      }
    } catch (_) {
      if (resultsEl) resultsEl.innerHTML = '';
      if (statusEl) statusEl.textContent = 'Search is temporarily unavailable. You can still browse the archive.';
    }
  }

  // Masthead search overlay.
  const overlay = document.querySelector('[data-tct-search-overlay]');
  const toggles = Array.from(document.querySelectorAll('[data-tct-search-toggle]'));
  if (overlay && toggles.length) {
    const input = overlay.querySelector('[data-tct-search-input]');
    const results = overlay.querySelector('[data-tct-search-results]');
    const status = overlay.querySelector('[data-tct-search-status]');
    const form = overlay.querySelector('[data-tct-search-form]');
    const closers = Array.from(overlay.querySelectorAll('[data-tct-search-close]'));
    let previousFocus = null;
    let timer = null;

    function openSearch() {
      previousFocus = document.activeElement;
      overlay.hidden = false;
      document.documentElement.classList.add('tct-search-open');
      toggles.forEach(button => button.setAttribute('aria-expanded', 'true'));
      window.setTimeout(() => {
        if (input) input.focus();
        loadIndex().catch(() => {});
      }, 0);
    }

    function closeSearch() {
      overlay.hidden = true;
      document.documentElement.classList.remove('tct-search-open');
      toggles.forEach(button => button.setAttribute('aria-expanded', 'false'));
      if (previousFocus && typeof previousFocus.focus === 'function') previousFocus.focus();
    }

    toggles.forEach(button => button.addEventListener('click', event => {
      event.preventDefault();
      openSearch();
    }));
    closers.forEach(button => button.addEventListener('click', closeSearch));
    document.addEventListener('keydown', event => {
      if (event.key === 'Escape' && !overlay.hidden) closeSearch();
    });

    if (input) input.addEventListener('input', () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => renderInto({
        query: input.value,
        resultsEl: results,
        statusEl: status,
        limit: 7,
        compact: true,
        fullResultsLink: true
      }), 110);
    });

    if (form) form.addEventListener('submit', event => {
      const query = input ? input.value.trim() : '';
      if (!query) {
        event.preventDefault();
        if (input) input.focus();
      }
    });
  }

  // Dedicated full search results page.
  const pageForm = document.querySelector('[data-tct-search-page-form]');
  if (pageForm) {
    const pageInput = pageForm.querySelector('[data-tct-search-page-input]');
    const pageResults = document.querySelector('[data-tct-search-page-results]');
    const pageStatus = document.querySelector('[data-tct-search-page-status]');
    let pageTimer = null;

    const runPageSearch = query => renderInto({
      query,
      resultsEl: pageResults,
      statusEl: pageStatus,
      limit: 100,
      compact: false,
      fullResultsLink: false
    });

    const initial = new URLSearchParams(window.location.search).get('q') || '';
    if (pageInput) pageInput.value = initial;
    if (initial) runPageSearch(initial);

    if (pageInput) pageInput.addEventListener('input', () => {
      window.clearTimeout(pageTimer);
      pageTimer = window.setTimeout(() => runPageSearch(pageInput.value), 130);
    });

    pageForm.addEventListener('submit', event => {
      event.preventDefault();
      const query = pageInput ? pageInput.value.trim() : '';
      const url = query ? `/search.html?q=${encodeURIComponent(query)}` : '/search.html';
      try { history.replaceState(null, '', url); } catch (_) {}
      if (query && typeof window.gtag === 'function') {
        try { window.gtag('event', 'search', { search_term: query }); } catch (_) {}
      }
      runPageSearch(query);
    });
  }
})();


// Keep the podcast in the shared navigation, including pages regenerated by editorial workflows.
(function(){
  function addPodcastLinks(){
    document.querySelectorAll('.category-nav--primary').forEach(function(nav){
      if(nav.querySelector('a[href="/podcast/"]')) return;
      var advertise=nav.querySelector('a[href="/advertise.html"]');
      if(!advertise) return;
      var link=document.createElement('a');link.href='/podcast/';link.className='cat-btn';link.style.textDecoration='none';link.textContent='Podcast';
      if(location.pathname.replace(/index\\.html$/,'')==='/podcast/') {link.classList.add('active');link.setAttribute('aria-current','page');}
      advertise.insertAdjacentElement('afterend',link);
    });
    document.querySelectorAll('.mobile-nav-panel').forEach(function(nav){
      if(nav.querySelector('a[href="/podcast/"]'))return;
      var advertise=nav.querySelector('a[href="/advertise.html"]');if(!advertise)return;
      var link=document.createElement('a');link.href='/podcast/';link.className='mobile-nav-link';link.textContent='Podcast';
      if(location.pathname.replace(/index\\.html$/,'')==='/podcast/') {link.classList.add('active');link.setAttribute('aria-current','page');}
      advertise.insertAdjacentElement('afterend',link);
    });
  }
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',addPodcastLinks);else addPodcastLinks();
})();

// Reader contribution measurement. No personal identifiers or payment details.
(() => {
  const payment = 'https://donate.stripe.com/4gM5kw9LWfRb7uV6P34ZG01';
  const placements = [ ['.tct-article-reader-support','article_end'], ['.tct-v8-support','homepage_rail'], ['[data-support-card]','homepage_card'], ['.tct-donate-header','header'], ['.footer-donation-ask','footer'], ['.tct-donate-panel','donation_page'], ['.tct-returning-reader-ask','returning_reader'] ];
  const seen = new Set();
  const emit = (name, placement) => { try { if (typeof window.gtag === 'function') window.gtag('event', name, {contribution_placement: placement, transport_type:'beacon'}); } catch (_) {} };
  const placementFor = node => placements.find(([selector]) => node.closest(selector))?.[1] || 'other';
  const checkout = a => { try { const u = new URL(a.href); return u.origin + u.pathname === payment; } catch (_) { return false; } };
  const tag = a => { if (!checkout(a)) return; const u = new URL(a.href); const source = placementFor(a); u.searchParams.set('client_reference_id','tct_' + source); a.href = u.href; };
  const observer = 'IntersectionObserver' in window ? new IntersectionObserver(entries => entries.forEach(e => { if (!e.isIntersecting || e.intersectionRatio < .5) return; const source = placementFor(e.target); if (!seen.has(source) && typeof window.gtag === 'function') { seen.add(source); emit('contribution_impression',source); } observer.unobserve(e.target); }), {threshold:.5}) : null;
  function scan() { document.querySelectorAll('a[href]').forEach(tag); for (const [selector] of placements) document.querySelectorAll(selector).forEach(el => { if (!seen.has(placementFor(el))) observer?.observe(el); }); }
  document.addEventListener('click', e => { const a = e.target.closest?.('a[href]'); if (a && checkout(a)) { tag(a); emit('contribution_click',placementFor(a)); } }, true);
  function returningAsk() {
    if (!location.pathname.startsWith('/articles/') || !location.pathname.endsWith('.html') || location.pathname.slice(10).includes('/')) return;
    const body = document.querySelector('.article-body');
    if (!body || !document.querySelector('.tct-article-reader-support') || document.querySelector('[data-sponsored="true"],.sponsored-label,.community-spotlight')) return;
    try {
      const now = Date.now(), day = Math.floor(now / 86400000), last = Number(localStorage.getItem('tct_contribution_last_day') || '-1');
      localStorage.setItem('tct_contribution_last_day',String(day));
      const previousPrompt = Number(localStorage.getItem('tct_contribution_prompt_at') || '0');
      if (last < 0 || last >= day || now - previousPrompt < 7*86400000) return;
      const p = document.createElement('p'); p.className = 'tct-returning-reader-ask';
      p.style.cssText = 'font: 14px/1.5 Georgia,serif; border-left: 3px solid #df6c58; padding: 6px 10px; margin: 12px 0;';
      p.append('Thank you for reading TCT again. ');
      const a = document.createElement('a'); a.href = payment; a.textContent = 'Help keep local news free with a $5 contribution.'; p.append(a);
      body.before(p); localStorage.setItem('tct_contribution_prompt_at',String(now));
    } catch (_) { /* Storage unavailable: no returning-reader prompt. */ }
  }
  function init() { returningAsk(); scan(); const grid = document.querySelector('.homepage-v2'); if(grid) new MutationObserver(records => { if(records.some(r=>[...r.addedNodes].some(n=>n.nodeType===1&&(n.matches?.('.tct-v8-support')||n.querySelector?.('.tct-v8-support'))))) scan(); }).observe(grid,{childList:true,subtree:true}); }
  if(document.readyState==='loading') document.addEventListener('DOMContentLoaded',init,{once:true}); else init();
})();
