/* Fit article headlines to their actual reading column on phones and desktop.
 * CSS remains the no-JS fallback. Never change or truncate headline text. */
(() => {
  'use strict';
  const h = document.querySelector('.tct-v8-article-heading > .article-headline, .article-wrap > .article-headline');
  if (!h) return;
  const desktop = window.matchMedia('(min-width:901px)');
  const prop = '--v8-headline-fit';
  let frame = 0;
  let lastWidth = -1;

  function lineCount() {
    const lineHeight = parseFloat(getComputedStyle(h).lineHeight);
    return Math.round(h.getBoundingClientRect().height / lineHeight);
  }

  function fit() {
    frame = 0;
    h.style.removeProperty(prop);
    lastWidth = h.clientWidth;
    // Preserve the existing narrow-desktop behavior; phones and tablets fit
    // against their own full reading column, not a desktop width threshold.
    if (lastWidth <= 0 || (desktop.matches && lastWidth < 640)) return;
    const base = parseFloat(getComputedStyle(h).fontSize);
    const original = lineCount();
    if (!Number.isFinite(base) || original < 3) return;
    // Only reduce the size if doing so saves a whole line. Cap the reduction
    // at 12%; never force a very long headline into a fixed number of lines.
    const floor = Math.max(desktop.matches ? 32 : 24, base * .88);
    if (base <= floor) return;
    for (let size = base - .5; size >= floor; size -= .5) {
      h.style.setProperty(prop, size + 'px');
      if (lineCount() < original) return;
    }
    h.style.setProperty(prop, floor + 'px');
    if (lineCount() >= original) h.style.removeProperty(prop);
  }

  function schedule() {
    if (!frame) frame = requestAnimationFrame(fit);
  }
  fit();
  window.addEventListener('resize', schedule, {passive:true});
  if (document.fonts) {
    document.fonts.ready.then(schedule);
    document.fonts.addEventListener('loadingdone', schedule);
  }
  if (typeof ResizeObserver !== 'undefined') {
    new ResizeObserver(() => {
      if (h.clientWidth !== lastWidth) schedule();
    }).observe(h);
  }
})();
