/* V8 home presentation. Original ranked decks remain in their existing DOM.
   No sorting, recategorization, API calls to editorial models, or ranking edits. */
(() => {
  'use strict';
  const home = document.querySelector('.homepage-v2');
  const grid = document.getElementById('articlesGrid');
  if (!home || !grid) return;
  const labels = {all:'Today’s top stories',martin:'Martin County News',st_lucie:'St. Lucie County News',indian_river:'Indian River County News',local_gov:'Local Government News',crime:'Crime & Safety News',business:'Business & Development News',sports:'Sports News',things_to_do:'Things To Do News',florida:'Florida News'};
  const desc = {all:'The latest news from Martin, St. Lucie and Indian River counties',martin:'Stuart · Jensen Beach · Palm City · Hobe Sound · Indiantown',st_lucie:'Port St. Lucie · Fort Pierce · Tradition',indian_river:'Vero Beach · Sebastian · Fellsmere',local_gov:'Local decisions and the communities they affect',crime:'Public safety and local investigations',business:'Local business, housing and development',sports:'Teams, athletes and competitions',things_to_do:'Local events, culture and community',florida:'State news that matters on the Treasure Coast'};
  const leadLayout = home.querySelector('.lead-layout');
  if (!leadLayout) return;
  const make = (tag, cls, text) => {const n=document.createElement(tag);if(cls)n.className=cls;if(text)n.textContent=text;return n};
  const content = (el, selector) => el?.querySelector(selector)?.textContent.trim() || '';
  const support = () => {
    const source = grid.querySelector('[data-support-card],.support-grid-card');
    if (!source?.href) return null;
    const a=make('a','tct-v8-support'); a.href=source.href;
    a.append(make('span','tct-v8-story-tag','A NOTE FROM THE PUBLISHER'),make('h2','',"Local news is free to read. It isn't free to produce."));
    a.append(make('p','','I started TCT to give everyone access to independent local news without a paywall. Advertising covers only a small portion of our operating costs. Reader contributions are essential to keeping our local reporting free and independent.'),make('p','','If TCT is part of your day, please consider a one-time contribution of $5, $10 or $25.'));
    const signoff=make('div','tct-support-signature');
    signoff.append(make('strong','','Andrew Dobrow'),make('span','','Founder & Publisher'));
    a.append(signoff,make('span','tct-v8-support-cta','Make a contribution'));
    return a;
  };
  const cards = () => Array.from(grid.querySelectorAll('a.grid-card')).filter(x=>!x.matches('[data-support-card],.support-grid-card,.tct-donation-card'));
  const deck = k => cards().filter(x=>k==='all'? !x.dataset.sectionOwner&&x.dataset.topnews==='true':x.dataset.sectionOwner===k);
  function story(el, cls, hero=false){
    const a=make('a',cls);
    a.href=hero?el.querySelector('a.hero-v3-link').href:el.href;
    const info=make('div','tct-v8-story-copy');
    const tag=content(el,hero?'.hero-v3-tag':'.grid-card-tag');
    const title=content(el,hero?'.hero-v3-headline':'.grid-card-headline');
    const dt=content(el,hero?'.hero-v3-foot .meta':'.grid-card-time');
    if(tag)info.append(make('span','tct-v8-story-tag',tag));
    const updated=el.querySelector('.tct-story-updated');
    if(updated)info.append(updated.cloneNode(true));
    info.append(make('h3','',title));
    if(dt)info.append(make('span','tct-v8-story-date',dt));
    a.append(info);
    const src=el.querySelector('img')?.getAttribute('src');
    if(src){const img=make('img');img.alt='';img.loading='lazy';img.decoding='async';img.addEventListener('error',()=>{img.remove();a.style.gridTemplateColumns='1fr'},{once:true});img.src=src;a.append(img)}
    else a.style.gridTemplateColumns='1fr';
    return a;
  }
  function oldStory(el){
    const a=make('a','tct-v8-archive-link',content(el,'.older-headline'));a.href=el.href;
    const updated=el.querySelector('.tct-story-updated');if(updated)a.prepend(updated.cloneNode(true));
    a.append(make('small','',content(el,'.older-date')));return a;
  }
  const sectionTitle=make('div','tct-v8-section-heading'); const heading=make('h1');const sub=make('p');sectionTitle.append(heading,sub);
  const rail=make('aside','tct-v8-rail');rail.setAttribute('aria-label','More editorial stories');leadLayout.append(rail);
  const countyGrid=home.querySelector('.county-panels-grid');const countyHeading=make('h2','tct-v8-county-heading','County coverage');
  if(countyGrid)countyGrid.before(countyHeading);
  let eventPromise=null,seq=0;
  const current=()=>{const k=new URLSearchParams(location.search).get('cat')||'all';return labels[k]?k:'all'};
  // Mediavine mobile grid targets: count the cards that are actually rendered
  // after category filtering and V8 rail promotion. Do not count support cards,
  // hidden cards or ads. Keep existing targets in place when nothing changed.
  const mobileAds = window.matchMedia('(max-width: 900px)');
  const adSections = new Set(['all', 'martin', 'st_lucie', 'indian_river']);
  const isGridStory = el => el.matches('a.grid-card:not([data-support-card]):not(.support-grid-card):not(.tct-donation-card):not(.tct-advertise-card)');
  function syncMobileGridAds(){
    const targets = Array.from(grid.children).filter(el=>el.matches('.mv-grid-ad'));
    const active = mobileAds.matches && adSections.has(current()) &&
      !home.querySelector('.top-stories-v2')?.classList.contains('tct-v8-hidden');
    const visible = active ? Array.from(grid.children)
      .filter(el=>isGridStory(el) && getComputedStyle(el).display!=='none' &&
        getComputedStyle(el).visibility!=='hidden' && el.getClientRects().length)
      .sort((a,b)=>(Number(getComputedStyle(a).order)||0)-(Number(getComputedStyle(b).order)||0)) : [];
    const anchors = visible.filter((_,i)=>(i+1)%6===0);
    const wanted = new Set(anchors);
    const retained = new Set();
    for(const slot of targets){
      const anchor=slot.previousElementSibling;
      if(!wanted.has(anchor)||retained.has(anchor)){slot.remove();continue}
      const order=getComputedStyle(anchor).order;
      if(slot.style.order!==order)slot.style.order=order;
      retained.add(anchor);
    }
    for(const anchor of anchors){
      if(retained.has(anchor))continue;
      const slot=make('div','mv-grid-ad');
      // Category decks use CSS order as well as DOM order.
      slot.style.order=getComputedStyle(anchor).order;
      anchor.after(slot);
    }
  }
  mobileAds.addEventListener('change',syncMobileGridAds);
  // Observe only direct story-card changes. Ad creative mutations must not
  // trigger a rebuild or destroy an already filled Mediavine target.
  new MutationObserver(records=>{
    if(records.some(r=>r.type==='attributes'
      ? r.target.parentElement===grid && isGridStory(r.target)
      : r.target===grid && [...r.addedNodes,...r.removedNodes].some(n=>n.nodeType===1&&isGridStory(n))))
      syncMobileGridAds();
  }).observe(grid,{childList:true,subtree:true,attributes:true,attributeFilter:['class','style','hidden']});
  function calendar(parent,token){
    parent.append(make('h2','tct-v8-rail-title','Coming up on the events calendar'));
    const list=make('div');parent.append(list);
    const link=make('a','tct-v8-calendar-link','View all events →');link.href='/events.html';parent.append(link);
    eventPromise ||= fetch('/data/events.json',{credentials:'same-origin'}).then(r=>{if(!r.ok)throw Error('calendar');return r.json()}).catch(()=>null);
    eventPromise.then(data=>{
      if(token!==seq||!list.isConnected)return;
      const now=Date.now(),seen=new Set();
      const events=(data?.events||[]).filter(x=>Date.parse(x.starts_at)>=now&&x.title&&x.detail_url&&!seen.has(x.title)&&(seen.add(x.title),true)).slice(0,4);
      events.forEach(x=>{if(!/^\/events\/[a-zA-Z0-9-]+\.html$/.test(x.detail_url))return;const a=make('a','tct-v8-archive-link',x.title);a.href=x.detail_url;const date=new Date(x.starts_at).toLocaleString('en-US',{timeZone:'America/New_York',month:'short',day:'numeric',hour:'numeric',minute:'2-digit'});a.append(make('small','',[date,x.city||x.county].filter(Boolean).join(' · ')));list.append(a)});
    });
  }
  function render(){
    const k=current(),token=++seq;
    const ranked=deck(k);
    const hero=home.querySelector('[data-cat-hero="'+k+'"]');
    if(!hero||!hero.querySelector('a.hero-v3-link'))return;
    const railCount=k==='all'?4:3;
    const promoted=ranked.slice(0,railCount);
    const remaining=ranked.slice(railCount);
    const newRail=document.createDocumentFragment();
    const railStories=make('div','tct-v8-rail-stories');
    newRail.append(railStories);
    if(k==='things_to_do')calendar(railStories,token);
    else if(ranked.length)railStories.append(make('h2','tct-v8-rail-title','Also making news'));
    promoted.forEach(el=>railStories.append(story(el,'tct-v8-rail-story')));
    if(k!=='all'&&k!=='things_to_do'&&ranked.length<3){
      const older=home.querySelector('[data-older-cat="'+k+'"]');
      const existing=new Set([hero.querySelector('a.hero-v3-link').href,...ranked.map(x=>x.href)]);
      const archive=Array.from(older?.querySelectorAll('a.older-link')||[]).filter(a=>!existing.has(a.href)).slice(0,Math.max(0,4-ranked.length));
      if(archive.length){railStories.append(make('h2','tct-v8-rail-title',k==='sports'?'Recent sports coverage':'From the archive'),make('p','tct-v8-rail-note','Published stories with their original dates.'));archive.forEach(a=>railStories.append(oldStory(a)))}
    }
    const ask=support();if(ask)newRail.append(ask);
    rail.replaceChildren(newRail);
    const activeDeck = new Set(ranked);
    const promotedDeck = new Set(promoted);
    cards().forEach(x=>{
      x.classList.toggle('tct-v8-filtered',!activeDeck.has(x));
      x.classList.toggle('tct-v8-promoted',promotedDeck.has(x));
    });
    grid.querySelectorAll('[data-support-card],.support-grid-card').forEach(x=>x.classList.toggle('tct-v8-promoted',!!ask));
    home.querySelector('.top-stories-v2')?.classList.toggle('tct-v8-hidden',!remaining.length);
    const title=home.querySelector('.top-stories-v2 .section-kicker h2');if(title)title.textContent='More top stories';
    // Top News opens directly with the lead story. Section headings remain on county/topic fronts.
    if(k==='all')sectionTitle.remove();
    else {heading.textContent=labels[k];sub.textContent=desc[k];home.insertBefore(sectionTitle,leadLayout)}
    // Keep exactly one visible H1: the homepage lead or the active section's title.
    home.querySelectorAll('.hero-v3-headline').forEach(node=>{
      const tag=k==='all'&&hero.contains(node)?'h1':'h2';
      if(node.tagName.toLowerCase()!==tag){
        const h=make(tag,node.className);for(const attr of node.attributes)if(attr.name!=='class')h.setAttribute(attr.name,attr.value);
        h.append(...node.childNodes);node.replaceWith(h);
      }
    });
    if(k!=='all')document.title=labels[k]+' — Treasure Coast Today';
    if(countyGrid){
      countyGrid.classList.toggle('tct-v8-hidden',k!=='all');countyHeading.classList.toggle('tct-v8-hidden',k!=='all');
      if(k==='all')for(const key of ['martin','st_lucie','indian_river']){
        const panel=countyGrid.querySelector('.county-'+key+' .county-panel-list');
        const lead=home.querySelector('[data-cat-hero="'+key+'"]');
        if(!panel||!lead?.querySelector('a.hero-v3-link'))continue;
        const items=[story(lead,'tct-v8-county-story tct-v8-county-lead',true),...deck(key).slice(0,3).map(x=>story(x,'tct-v8-county-story'))];
        panel.replaceChildren(...items);
      }
    }
    home.classList.toggle('tct-v8-aligned-home',k==='all'&&!!ask);
    home.classList.add('tct-v8-ready');
    syncMobileGridAds();
  }
  const safeRender=()=>{try{render()}catch(err){console.error('TCT V8 layout:',err);home.classList.remove('tct-v8-ready','tct-v8-aligned-home');home.querySelectorAll('.tct-v8-promoted,.tct-v8-filtered,.tct-v8-hidden').forEach(x=>x.classList.remove('tct-v8-promoted','tct-v8-filtered','tct-v8-hidden'));rail.replaceChildren();sectionTitle.remove();countyHeading.remove()}};
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',safeRender,{once:true});else safeRender();
  document.addEventListener('click',e=>{if(e.target.closest('.category-nav [data-cat],.mobile-nav-panel [data-cat]'))queueMicrotask(safeRender)});
})();

/* Expire old update markers even on a retained static homepage. */
(()=>{const expire=()=>document.querySelectorAll(".tct-story-updated[data-material-updated-at]").forEach(el=>{const age=Date.now()-Date.parse(el.dataset.materialUpdatedAt);if(!Number.isFinite(age)||age<0||age>=48*3600000)el.hidden=true});expire();document.addEventListener("DOMContentLoaded",expire,{once:true});setInterval(expire,60000)})();
