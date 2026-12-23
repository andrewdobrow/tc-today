# Phase 21 — Editorial integrity and publishing authority

Status: draft / rehearsed only. This is not a publication authorization.

## Historical evidence and narrow remediation

Three source archive/HTML mismatches were identified in the Phase 20 complete
source audit. The PR-only evidence run 51445173549 compared historical
repository snapshots with the current archive. It established the same
publication IDs across the historical/current rows.

| Publication | Original archive receipt (UTC) | Historical commit |
| --- | --- | --- |
| July 31 Port St. Lucie crash | 2026-07-31 15:50:16 | 179500067fb06f2329124ce7b6ec81a6e621d63b |
| August 26 license plate camera review | 2026-08-26 21:05:28 | ec5bcf44f986c91a5bb9cb0cb7052ba533f4399b |
| October 2 tow yard article | 2026-10-03 01:48:43 | 6ad7fe69e0c665e29a03a7baeb25469d18561532 |

The July row was subsequently recorded five hours later under a different
source/story record, but the publication ID and permalink stayed the same.
The later manual HTML date (July 28 Eastern) predates the first known
publication. Restore the original archive receipt, JSON-LD, OG and visible
byline; invalid earlier modified metadata is clamped to the known original
receipt rather than claiming an unverified material update. The August
archive is authoritative for the one-second difference. The October article
keeps its later existing modified instant; only its first-published receipt
and visible published date are repaired. No new ranking credit, material
update or artificial reporting timestamp is created.

Run `python scripts/reconcile_historical_publications.py` on the latest
disposable checkout to inspect the proposal. Use `--apply` only for the
reviewed migration; check the exact diff, rerun without flags (zero remaining
changes), then pass through the usual generation and publication guards.
Do not run a deploy-only workflow to substitute for the migration or normal
generation. The migration is deliberately not wired to auto-modify production,
and its identity guards refuse unrecognized history. A new material update
that conflicts with the repair requires review.

The stale November 6 raid preview had already been deliberately removed in
commit 2c0fecca7a1dd2d6f5de62eeb2657b06e4db72f2, but remained in archive
discovery. The existing exact-slug source retirement editor policy now records
the canonical RICO coverage as its destination. The normal generator will
remove the stale row, create the noindex redirect and regenerate discovery.
Do not run deploy-only for this repair before that generation. The PR rehearsal
verifies the exact source and destination IDs, policy and redirect renderer;
it is not a full production regeneration.

## Editorial copy and media

Search uses story-index schema v2; its teaser is HTML-unescaped and whitespace
normalized by the existing index builder. The partner public ranking consumes
top-stories-ranking-report schema v1. Stage and replay now account for both
explicit, exact-route schemas. Approved headline/teaser changes are limited to
these fields; ranking order, score, geography, identity and date remain intact.
Media stages validate the copy-only target shapes rather than silently
classifying them as unknown or rewriting them. Unknown or conflicting records
remain blocking/reviewable; other unmapped candidate references are not falsely
declared safe.

## Publication authority

The two historical workflow-dispatch repair workflows are now read-only:
they execute their focused regression tests without applying runtime patches,
committing or pushing to main. They use non-persisted checkout credentials.
Existing production generation/deploy workflows remain unchanged. Repository
settings were observed to show main unprotected and no rulesets; the
integration lacked admin permission to independently read the branch-protection
endpoint. Before cutover, explicitly configure and verify a branch policy
compatible with the approved generation bot and protected review/publication
lane. This PR does not change repository settings or enforcement flags.

Outstanding cutover gates: apply and verify the reviewed historical migration
and canonical retirement on the latest source in a controlled full-generation
rehearsal, resolve raw sponsored ad-loader blocks without weakening verified
final ad-exclusion checks, review remaining unmapped references and missing
local route/asset candidates, finish external branch/authority settings, and
repeat the complete immutable artifact + HTTP readback. No live deployment,
CMS enforcement enablement, or Cloudflare change is approved by this phase.
