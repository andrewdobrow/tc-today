# Phase 9 — private copy-only staging

**Result:** 63 automated tests passed locally and on GitHub. The final [full-source regression](https://github.com/andrewdobrow/tc-today/actions/runs/51262054027) used PR merge checkout `eccbe395c229e9a22f592b2d0b82fc03a73903f5`. A first smoke failed closed on an ordinary page whose generated SEO description differed from the archive/RSS teaser. The final regression explicitly synchronized generated descriptions on a deliberate teaser edit, retained independent explicit SEO fields, and passed. The temporary workflow was removed.

## Actual source results

Two isolated test drafts were created from the current imported corpus, using synthetic “PRIVATE TEST” wording; nothing was published. No existing article text, photo, source, CDN, or live site was modified.

| Test | Ordinary Martin County article | Real Infusions sponsored article |
|---|---:|---:|
| Revision | Headline + teaser | Headline + teaser + rich text |
| Files scanned | 3,283 | 3,283 |
| Staged files | 461 | 7 |
| Route-linked display-copy files | 457 | 3 |
| Archive/native app, canonical article, homepage/category data, RSS | 4 | 4 |
| Exact original files restored | 461 | 7 |
| Offline stage creation (after audit/import/save) | 4.33 s | 1.41 s |
| Unmapped reference diagnostics | 23 | 22 |

Verified original canonical route, publication ID, original and modification times, author/media, ordering/rank, structured-data fields, unrelated archive records and editorial body links. The ordinary article retained its exact original body. The sponsored regression added synthetic rich-text markup, verified publisher section-heading classes, strong/emphasis, list formatting, ordered existing gallery, sponsor label and outbound sponsored link treatment, and matched the existing V8 ad-exclusion policy. Both stages were verified against their checksummed package and byte-exact rollback output. These durations are offline render/verify timings, not live publication or remote-delivery timings.

## Scope and safeguards

- Headline, teaser and formatted copy only. The original source body markup must be representable by the editor before a body replacement; unsupported embeds, source link policies or conflicting explicit SEO metadata fail closed. An unchanged body is preserved exactly. The source title/description may be independently authored, in which case explicit SEO fields remain protected; generated description variants are synchronized.
- Copy patches are canonical-route scoped; linked display text is updated without modifying contextual editorial hyperlinks. Headline-only data cards require a unique headline, matching teaser/image and matching publication instant. Existing content-override locks cannot be bypassed. No AI run, rank regeneration, material update timestamp, new article or redirect is initiated.
- Private v3 manifest has no new assets, records original and rendered checksums, and verifies archive/media/canonical/schema invariants. Earlier v1/v2 media packages remain supported. No engine write/override, custom source write, live site deploy, Bunny upload or Cloudflare change.
- Full integrity audit remains 809 candidate, 697 review, 26 quarantined, 8 blocked, 1 retired (1,541 archive rows, 1,540 imported). Unmapped diagnostic files include engine state/report manifests and other consumers; they are not a claim of complete downstream coverage. The sponsored raw-loader exception is offline only. Final deployed presentation, authoritative dependency mapping, mixed media/copy, durable approved revision integration with the news engine, production image delivery, remote authentication and publishing remain gated.
