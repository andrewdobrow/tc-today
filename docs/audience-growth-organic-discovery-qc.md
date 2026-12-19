# Audience growth and organic discovery — QC

## Scope and deployment
Presentation-only branch, no change to the newsroom generator, story identity, update detection, front-page rank or archive dates. Do not merge until CI and visual QC pass. Run the usual deploy-only workflow after merge; the existing audience build and recirculation-only entry point generate the new surfaces. No publication workflow or deployment was run from this branch.

## Implemented
- Tighten the shared newsroom headline standard for verified proper project/place names and concise, natural search-friendly phrasing (no keyword stuffing or URL changes). Existing published headlines are not rewritten.
- Rank recurring named developments/infrastructure and substantive topics above incidental shared words and location alone.
- Normalize development vocabulary; stop rewarding “breaks ground,” generic project/approval and dollar magnitude matches.
- Search historical archive for topic and named-subject matches, in addition to the existing 300 recent items and identity index.
- Separate genuine Related Coverage from More Local News in mixed sidebar lists.
- Add conservative contextual anchors wrapping exact existing unquoted article text, after the lead, at most three, only to verified public canonical editorial article pages dated no later than the source article. Skip complex bodies and sponsored articles. No new article text.
- Reuse existing article_recirculation_click GA4 event with placement=contextual; existing inline, read_next, sidebar events and article_second_view remain. Register placement as event-scoped custom dimension in GA4 if not already registered; this cannot be changed in code.
- Read Next before contribution appeal; contribution remains before newsletter. Both recirculation builder and contribution normalizer use the new order.
- Generate stable county news hubs at /martin/, /st-lucie/, /indian-river/ and topic hubs /development/, /traffic/, /housing/, /property-taxes/, /hurricane-guide/ when at least three canonical editorial articles exist. Include useful descriptions, chronological coverage, CollectionPage/ItemList metadata, and crosslinks to existing city hubs and homepage. Add relevant topic links below article recommendations, local topical navigation on city pages, and direct links to stable county hubs from breadcrumbs where available. No empty/thin new hubs.
- Include generated hubs in main sitemap; deploy-only sitemap updates affect only generated discovery URLs, leaving existing event entries alone. Retain canonical article URLs and news sitemap.
- Refresh article search/social/schema descriptions using complete, factual existing lead sentences when safe. Leave unsafe/overlong or complex descriptions as-is. Report long headlines for editorial review rather than silently rewriting published headlines.
- Local audit reports canonical eligible pages, contextual link count, pages without inbound article recommendations, missing sitemap entries, headline and description review lists. This is a local crawlability audit, not Google's indexing report. Normal build includes discovery_audit in data/audience-features-report.json; recirculation-only writes data/discovery-audit.json.

## QC checklist
1. Review Rio Marine Village, ICE detention and short/long stories, a sponsored article, a retained redirect, and a story with explicit ad markup. Compare article text, canonical, dates and ad slots against main. Confirm no new editorial update, no re-ranking and no archive duplication.
2. Desktop/mobile: check related vs more local headings, topic links, Read Next before contribution before newsletter, masthead and footer; test no overflow and links navigate. Check contribution conversion after rollout.
3. Open all eight proposed hubs, confirm at least three legitimate canonical stories and sitemap inclusion; topic pages only appear if enough material exists. Check city and homepage directory links.
4. Confirm GA4 DebugView article_recirculation_click placement contextual/inline/read_next/sidebar, then article_second_view; do not infer GA4 sessions from browser tab sessionStorage.
5. Examine audit JSON for pages missing sitemap or inbound links; distinguish orphaned article recommendations from overall crawlability (archive links may still exist). Check Search Console indexing and actual Google rankings manually; connector does not provide URL Inspection.
6. Compare 14- and 28-day pages/session, organic-search sessions, Google clicks, CTR and contribution conversions. Baseline Nov 20–Dec 17: 1.1877 pages/session, 935 organic-search sessions, 45,902 views. Search Console Nov 20–Dec 15: 321 clicks, 11,955 impressions.
7. New tests: tests/test_audience_discovery_upgrade.py; existing recirculation, reader-support and SEO tests remain relevant. Run full CI, including article identity and publication validation. Do not deploy until green.

## Explicit limitations
No live URL Inspection or GA4 admin setting change. Contextual links intentionally favor precision, so some articles will have zero. Named-entity recognition is deterministic and limited, and topic classification is conservative headline-based rather than a semantic model. Headlines are flagged rather than rewritten; further editorial improvements require factual review. Topic hubs are reporting collections, not live traffic or hurricane advisories. No claim of guaranteed search rankings or revenue.
