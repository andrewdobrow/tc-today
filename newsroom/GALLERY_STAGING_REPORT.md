# Phase 8 — private carousel and sponsored-media staging

**Result:** 53 automated tests passed locally and on GitHub. The [actual-source smoke](https://github.com/andrewdobrow/tc-today/actions/runs/51259813641) passed for Real Infusions, using the PR merge checkout `f0fc3ba8f1764ad388d56fe4ae9f8339dc6d61d6`. The temporary test workflow was removed. The actual article, image assets, site and CDN were never modified.

## Real Infusions regression

The imported article has five original gallery photos; the archive's featured image is a Bunny mirror of the first photo. The audit observed exactly one target-level blocking finding (`sponsored_ad_loader_present`), plus an informational mirror observation. The source audit remains unchanged. Both tests used an isolated, read-only source checkout and private temporary databases, with no production credentials.

| Test | Two new synthetic photos, reorder, removal | Secondary reorder only |
|---|---:|---:|
| Ordered gallery photos | 5 | 5 |
| Files scanned | 3,283 | 3,283 |
| Staged files | 10 | 2 |
| New content-addressed assets | 2 | 0 |
| Original files restored byte-for-byte | 8 | 2 |
| Stage creation (after audit/import and upload) | 1.09 s | 1.00 s |
| Existing V8 sponsor policy parity | Pass | Pass |
| Unmapped reference diagnostics | 22 | 22 |

The first test stages the article gallery, OG/Twitter image and structured-data image, archive/native-app data, homepage/category data, RSS, RSS/social authority, image override and two linked card files. The second only stages the article gallery and archive; the existing featured/Bunny image and social/JSON-LD metadata remain unchanged. Both preserve canonical URL, publication identity, date fields, headline, exact body, sponsor labeling, editorial ranking and unrelated content. Rollback recreates original bytes without touching source. Test photos were synthetic and used reserved `.invalid` URLs, **not actual replacement photos**. The elapsed durations are measured for offline staging only; they do not include remote delivery, network, final view rendering or live publication.

## Guards and residual work

The full audit (1,541 records) remained 809 candidate, 697 review, 26 quarantined, 8 blocked, 1 retired. The sponsored raw-loader issue is a narrowly scoped *offline* staging exception only; the adapter runs the exact V8 removal/CSS guard and tests it against the actual V8 transform. The final deployed page and live ad exclusion still require verification.

Only media-only revisions without unresolved source discrepancies or existing editorial image locks are supported. New photos need locally verified originals. Retained gallery URLs are not independently fetched or verified; promoting a retained photo requires local verified bytes. New gallery creation requires publisher carousel controls and compatible original caption structure. The manifest checks staged asset byte identity, archive and ordered gallery agreement, feature/social metadata, sponsor status and exact file inventory. No remote transfer or production write adapter is enabled; the 22 unmapped references and 8 global blockers are not silently cleared. Formatted copy staging, final render, Bunny delivery, authoritative dependency reconciliation, authentication, and actual publication remain pending.
