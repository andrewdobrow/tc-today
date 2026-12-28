# Phase 7 staging verification — 2026-12-23

## Actual archive smoke test

- [Successful isolated GitHub Actions run](https://github.com/andrewdobrow/tc-today/actions/runs/51257445119).
- Audited checkout `c8146606288de6a72a3346e47c9eb4128c0ef96c`, zero commits behind production-source `5950ade750270ed1ae09f121b8c5cc0ec12f4575`; only newsroom and the temporary audit workflow differed. The workflow was removed after the run.
- Read-only repository permission, no production credentials, no AI/discovery/generator run, no CDN upload or deployment. The runner discarded the editor DB, audit DB, synthetic image, stage and rollback output. `git diff --exit-code` passed. Full audit status remained 809 candidate, 697 review, 26 quarantined, 8 blocked, 1 retired; 1,540 readable editor records, one skipped missing/retired route.
- Selected a real individually audited December 22 Martin County article with homepage, RSS and native app references. Uploaded a synthetic, privately generated 1200×630 PNG as a test fixture, saved a single featured-image-only revision, ran the stage adapter, verified checksums and reconstructed rollback. No actual news photo or published story changed.

| Measurement | Result |
| --- | ---: |
| Source files scanned | 3,283 |
| Staged files (including new private asset) | 359 |
| Exact route-linked card files changed | 352 |
| Article HTML (featured image, OG/Twitter and structured data) | 1 |
| Archive (native app) | 1 |
| Homepage/category data | 1 |
| RSS feed | 1 |
| Editorial image override | 1 |
| RSS/social image authority | 1 |
| Immutable staged asset | 1 |
| Adapter elapsed time | 1.39 seconds |
| Original files reconstructed in rollback | 358 |
| New test asset omitted from rollback | 1 |
| Unmapped references (review only) | 23 |

Elapsed staging time is one runner measurement **after** the full audit, draft import and media upload. It includes the bounded source scan, targeted output rendering and stage checksum checks, not a full site build, Bunny transfer, cache purge, final delivery or subsequent rollback. It is not a production publishing latency promise.

## Regression and local interface

45 automated tests passed locally and on the runner. The first real-source run caught a shared JavaScript selector that falsely classified single-image stories as carousels. Gallery detection now checks actual article hero markup rather than strings in shared scripts; the regression fixture includes the selector and passes. A localhost HTTP smoke test submitted the real token-guarded preflight form and verified creation of the private manifest. The test does not constitute a visual browser review.

The private stage uses a reserved `.invalid` asset URL, stores only the changed outputs and exact original bytes, refuses stale/ambiguous/non-candidate input and never modifies the checkout. An unrelated row-level audit blocker is permitted **only** for an isolated offline test; full cutover remains blocked. Every staged file has before/after digests, while an original hash does not exist for the newly created asset. The rollback reconstructs bytes rather than rerendering them. It is not a live website rollback or a remote transactional write.

## Remaining gates

- 23 unmapped reference files in the real selected case include image registry and mirror reports, story index, generation cache, editorial ranking, identity and navigation reports. Inventory their authority and regeneration paths before declaring real publication complete. Do not replace text or images based solely on a coincident URL/headline, overwrite ranking decisions, or revive removed/rights-flagged media.
- Preserve the intentional no-ads sponsored policy; this first stage supports only **non-sponsored single-image** edits from local uploads. Carousel, sponsored, existing locked images and formatted text revisions remain separately blocked.
- Stage bytes and checksums are not independent proof of final website/app/feed delivery. Verify final publisher presentation transforms, actual deploy targets, remote Bunny asset rights/bytes and immutable URL selection, newsletter/feed consumers, caches and external-preview behavior. No staged output can be deployed because it uses reserved staging URLs.
- Complete the outstanding archive reconciliation and authentication, concurrency, backup/restore and transactional publishing gates before any production writer or Cloudflare cutover.

**Decision:** successful first local/private staging publication slice against actual production-source files; no production cutover authorization.
