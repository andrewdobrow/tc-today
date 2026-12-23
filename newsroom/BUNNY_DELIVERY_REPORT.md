# Phase 11 — private immutable Bunny delivery and durable approved media

## Scope and boundary

The first delivery adapter intentionally uses TCT's existing CDN and content-addressed Bunny storage convention, rather than creating a second image origin or changing the infrastructure. A version-2 media stage is verified and copied before any upload. Each existing object is fetched and checked, a genuinely missing object is PUT with an uppercase SHA-256 checksum, and origin and public CDN GETs must match the original digest and size (and CDN MIME). A mismatched object is not overwritten. Interrupted PUTs are reconciled before retry; CDN replication lag is retried within a bounded interval. HTTP requests use HTTPS without redirects or proxies. Credentials are used only at the storage host. Public uploads require the exact reviewed stage digest and explicit CLI opt-in. EXIF GPS metadata is refused; other encoded metadata remains intact.

A separate version-4 private package maps the reserved test URLs to verified immutable TCT URLs across precisely the existing staged surfaces. The original verified stage and byte-identical rollback originals are retained. Its rendered overlay excludes image binaries; the stage-only override is evidence, not durable production authority. The approval ledger rechecks actual origin and CDN bytes before accepting new media and protects archive feature fields, article hero and ordered gallery, social metadata, schema, route-linked image cards, RSS, and the existing RSS/social authority data. The replay respects known prior URL aliases, never rewrites another article's editorial body, preserves source-image provenance and existing material timestamps, and refuses unknown or competing editorial changes. It remains local, checksummed, explicitly approved, not a remotely authenticated workflow or transaction.

## Verified evidence

[GitHub one-time smoke run 51387883462](https://github.com/andrewdobrow/tc-today/actions/runs/51387883462), December 23, 2026. Test merge checkout `c1bb39249ef1768bc53ac74fe0b7678391bcf919`. **82 local and GitHub tests passed** (GitHub suite 4.565 seconds). Tests include content-addressed reuse, origin collision, mismatched CDN content and MIME, authorization/redirect failures, delayed replication, uncertain PUT recovery, incorrect stage confirmation, tampering, simulated-mode rejection, rollback, real-layout gallery and private authority replay.

| Actual TCT source example (synthetic private test media) | New images | Private delivered overlay files | Gallery slides |
| --- | ---: | ---: | ---: |
| December 22 ordinary Martin County article | 1 | 331 | 0 |
| Real Infusions sponsored article | 2 | 8 | 5 |

- Three unique synthetic images transferred only to an in-memory HTTP fake. A second delivery reused them without another simulated PUT. Zero real Bunny requests, uploads, cache purges, or credential accesses.
- Both packages independently verified with byte-exact rollback of all changed existing files.
- Persisted approvals replayed both articles together: **332 changed files out of 3,288 scanned, 4.14 seconds**; repeat replay 0 changed files; stale homepage and RSS repair exactly 2 files; newer material reporting rejected with no output.
- Verified real canonical URLs, unchanged article body, publication and modification timestamps, unchanged original image-source metadata, synchronized headline-image archive, OG/Twitter and RSS, five-gallery image order and the existing V8 sponsor ad-exclusion transform.
- Source checkout was unchanged. The temporary PR-only smoke workflow is removed from the final branch.
- The source audit remains 811 candidate, 697 review, 26 quarantined, 8 blocked, 1 retired. The replay logged 54 unmapped-reference diagnostics. These are not silently treated as verified; a full cutover requires resolving or explicitly classifying them.

## Remaining gates and operational risks

This does not make the CMS a live publishing system. The actual regional storage zone, credentials, CDN delivery/cache behavior and network latency are not verified. Do not run live upload without reviewing the selected asset's publication rights and metadata. An interrupted delivery may leave a public unreferenced immutable object; no deletion is performed. Test receipt injection is private to Python tests, unavailable in the normal CLI, and simulated approvals are rejected by ordinary replay. The ledger itself is a local trust boundary, not a cryptographically authenticated cross-user audit or production access-control system. Production image registry reconciliation, source/engine integration, transactional and concurrency-safe write adapter, final presentation checks, live dependency coverage, authenticated remote UI and cutover remain gated. The generated local overlay speed is not an end-to-end publishing SLA. A controlled live delivery with one explicitly authorized test image should precede enabling transactional publication.

No live site, production automation, DNS, Cloudflare, or existing Bunny configuration was changed.
