# Phase 2 — canonical content contract and integrity inventory (v1)

## Purpose and boundaries

The production generator remains the only publisher. This is an **offline, versioned shadow database** built from a stable local checkout. No production data, credentials, website files, Actions workflows, Supabase project, DNS or Bunny files are modified. The existing Phase 1 draft database is not migrated or overwritten, and no draft is published. Neither a candidate nor a completed audit authorizes a cutover.

The existing Supabase membership backend is evidence that PostgreSQL/Supabase should be evaluated for the eventual authenticated newsroom, not permission to repurpose the live membership database. Choose a separate staging project/schema after the content inventory is reconciled. The current SQLite model and JSON contract are portable and deliberately do not require a new cloud subscription.

## Existing TCT sources and authority boundaries

| Source | What it contains | Migration rule |
|---|---|---|
| archive.json | Existing slug, publication ID, canonical ID/slug, original and update timestamps, categories/counties, editorial identity and locks, sources, byline, SEO, sponsorship, carousel, image storage and mirror metadata | Retain every row and unknown key. Never generate an identity from a current headline. Do not confuse story IDs (which can span multiple publications) with publication IDs. |
| articles/[slug].html | Exact rendered article body, full page, canonical link, social metadata, structured data, visible sponsorship/byline, gallery | Preserve whole page bytes and exact body HTML, including headings, links, and markup; capture visible metadata as evidence, not as permission to replace archive fields or run arbitrary HTML. |
| data/editorial_story_registry.json, data/editorial_state.json | Story identities, editorial/replay working set | Snapshot raw manifests. Do not merge articles by story ID. Compacted history directory and complete replay/provenance semantics must be mapped before production writes. |
| data/canonical-redirects.json, data/custom-retirements.json | Existing canonical redirects, intentional retirements and purges | Route observations kept separate from active publication candidates; never re-create purged content or infer a redirect from a title. Audit duplicate redirects, missing targets, cycles, and conflicting evidence. |
| data/article-image-overrides.json | Human-approved image selections | Preserve the override and archive override flag. Declared source/hosted pairs with a recorded SHA are evidence of mirror variants, not a byte-equivalence test. Never silently elect another image on disagreement. |
| feed.xml, data/rss-social-image-authority.json | RSS article links, GUIDs, timestamps and image authority | Preserve feed observations separately from source dates; RSS dates can legitimately reflect material updates, not a new permalink. |
| data.json, data/top-news-app-feed.json, sitemap.xml and available news sitemap | Homepage deck data, native app slug order and sitemap entries | Preserve explicit slug references and order. Exact unique headline matches in data.json are diagnostic only and never a publication identity or homepage decision. |
| custom_articles.json | Editorial queue (may contain unpublished work) | Preserve raw input offline. Do not import queued drafts as public records or consume/clear the queue. |

### Candidate schema

- `audit_runs`, `source_blobs`, `run_files`: content-addressed, deduplicated source snapshots; one transaction per scan. A source change detected during scanning rolls back the entire run.
- `article_observations`: one record per archive row per run, including invalid/duplicate records. Captures canonical/publication IDs, distinct story ID, status, candidate digest, normalized JSON and individual surface evidence. Invalid identity is not silently corrected.
- `observed_identities`: first coherent observed publication-to-route mapping; a later conflicting mapping raises a blocking finding. This is not a live canonical ledger or write authority.
- `candidate_revisions`: immutable versioned normalized contract, ID plus content digest. Preserve the exact body, original/modification/material update dates, parent and relationship fields, sponsorship, taxonomy, media, declared variants, editor override, editorial provenance and complete raw archive row. Repeated identical imports do not create another candidate revision. Raw full-page snapshots remain available even for blocked rows.
- `audit_issues`: blocking, review and informational evidence; blocked candidates are still preserved for reconciliation. No approved/current publication pointer exists yet. A global blocker prevents readiness even if some individual articles have no findings.

`candidate` = no blocker/review reported by the implemented checks; `review` = unresolved review finding; `blocked` = one or more identity/content/safety blockers. `quarantined` = explicit pre-existing editorial exclusion without an independent blocker; original bytes and row are retained but no active candidate revision or new observed identity is created. Missing identity on an explicitly quarantined row is informational, never repaired by inference. Independent blockers still apply (including duplicate identities, missing source pages and ineligible app references). `redirect` and `retired` remain distinct statuses, and can themselves have findings. None of these statuses means production-ready. All exact source fields remain in the original bytes and each row even if the normalized projection omits a field.

Media observations record publisher-controlled URLs independently. A difference between the visible carousel's first image and OG/RSS can be a declared original/mirrored pair; do not assume all different URLs are different images. A declared source/hosted SHA mapping is not an independent file hash verification. A genuine unaccounted-for difference requires review, and divergence from an editor-approved selection beyond declared variants is blocking. Multiple deliberate carousel slides are not treated as inconsistent primary images.

The audit also compares the complete ordered archive gallery against rendered hero images. Count, order or URL disagreements block acceptance; the recorded original/hosted pair is accepted only for the first photo. Explicit carousel alt-text discrepancies and rendered galleries with no archive list require review. This does not inspect original image bytes or validate all caption markup, card displays, uploads or downstream publishing.

Audit policy v2 is tracked independently of the version-1 SQLite schema. Existing audit history remains readable; preflight requires a new complete audit under the current policy. Raw sponsored HTML with an ad loader remains blocking until the final output is verified. The staged sponsored render checker requires the correct canonical, a sponsored label, the final ad-free marker, and absence of Mediavine loader or member gate scripts; this is not a claim about live delivery.

The editor's private media store uses content-addressed local original references; these are never eligible as public image URLs. Publication preflight separately checks the saved revision's source digest, local original digests, exact checkout references, headline-only data diagnostics, and audit source hashes. Even when these checks pass, it reports a candidate only: authenticated staging, authoritative dependency graph, remote immutable assets, concurrency, publication adapter, render/verification and rollback gates remain mandatory.

## Run the full snapshot audit locally

From the branch checkout, stop the Phase 1 server first, then:

```powershell
git pull --ff-only
py newsroom/content_contract.py audit
py newsroom/newsroom.py serve
```

Open `http://127.0.0.1:8765/integrity` (or select **Content integrity** in the sidebar). The database defaults to `~/.local/share/tct-newsroom/content-contract.sqlite3`. It is separate from the local draft DB. No reimport of draft workspace articles is necessary. The read-only view shows route counts, issue groups, severity and per-route details. Stop the server before repeating the audit; run on a stable checkout, not while a publisher or git pull is changing files.

The branch checkout reflects the source snapshot on which it was created, not necessarily the latest production site. To inventory current main without modifying this branch, use a separate stable up-to-date checkout and `py newsroom/content_contract.py --root PATH_TO_STABLE_CHECKOUT audit`. The script captures source files and reports progress every 250 rows; initial full inventory may take minutes and consume substantial local disk space. Keep the DB outside the checkout (enforced by CLI); do not commit/upload/share the raw DB, which includes the custom queue and internal metadata. To produce a compact report only, use `py newsroom/content_contract.py --report "$HOME/tct-integrity-report.json" report`. All detailed issues remain queryable locally. `--strict` exits nonzero on blocking findings. Review counts are not failure of the importer itself.

## Initial verification (Dec. 22, 2026 ET)

- 19 automated unit tests across Phase 1 and Phase 2 passed locally, including exact body/source bytes, idempotence, identity conflicts, distinct follow-up publications, redirect/retirement isolation, sponsorship loader, timestamps, source-change transaction rollback, media variants, stale draft protection, and read-only integrity display.
- HTTP test of the real audit dashboard checked filtering and confirmed the audit DB bytes were unchanged.
- Six real sampled archive rows paired with their actual rendered pages: two older legacy articles, the updated St. Lucie bond article, Fort Pierce growth-plan article, weekend events, and the Real Infusions sponsored article. Exact bodies extracted for all six; all five Real Infusions gallery images retained. 3 candidates, 2 review, 1 blocked. Three expected missing-manifest blockers came from the deliberately partial sample (registry, state and sitemap), not a claim that production lacks these files. This is not a full production archive audit.
- Two source/hosted image URL differences matched declared mirror metadata; one older article had an unexplained URL difference. No image bytes independently downloaded or compared.
- Real Infusions page contained a configured Mediavine member gate. Inspection of the existing gate script showed initialization for ordinary anonymous readers; actual served impressions were not browser-verified. The later full archive audit confirmed that the existing V8 final deployment pass removes the source loader and inserts an ad-free marker. Raw generated HTML alone does not establish that the served site has ads; final deployed output still requires regression verification. All sponsored pages must pass a live ad-exclusion regression before cutover.

## Next acceptance gate — do not skip

Review the completed current archive inventory ([audit report](AUDIT_REPORT.md)), repeat after policy/source changes, and investigate individual anomalies (including retained legacy content), reconcile redirect routes, missing pages, image differences and all commercial exclusions. Expand integrity coverage to exact live homepage/county/topic/article card markup, full sitemap, app payloads, newsletter, image byte equivalence, historic editorial history and protected/membership surfaces as appropriate. Compare every production field and asset dependency before writing any editor changes through a controlled adapter. Define durable authorized revisions, field locks, outbox/targeted rebuilds, audit trail and concurrency against automatic publisher updates; require secure server-side roles and staging backups. Add production-grade media uploads and per-surface publication verification per README. Only after these gates should we create and test the authenticated staging database/API and rendering pipeline. No DNS change, production DB migration, repo visibility change, billing change, or merge is part of this phase.

