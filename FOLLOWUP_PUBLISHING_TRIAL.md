# Standalone follow-up publishing trial (shadow only)

## Editorial contract

The existing update writer must retain full original context, lead with the new development, reconcile superseded facts, and pass all current grounding and preservation checks. When live publishing is eventually enabled, that same composition should receive a new permalink only for an independently newsworthy development. Minor developments remain updates to the appropriate existing article.

The semantic v2 shadow editor reads the exact before and composed-after editorial bodies, headlines, and verified novel facts from successful forward material-update receipts. Validated pre-generation updates that did not invoke the late composer may supply a separate writer attestation, bound to the exact source, target, and before/after editorial body hashes. A mismatch or missing baseline remains review-required; this does not grant publication authority. It evaluates materiality and distinct public-interest value, not keyword differences or monetary thresholds. A second defendant arrested on materially different charges is a new milestone even when both headlines say "charged with." A routine court date or extra detail is not. Apply the same editorial test to comparable bond rulings. Safety status changes remain canonical during the trial.

## Trial and rollback

Ordinary Update runs produce an artifact named `tct-followup-trial-<run id>` by default. It includes:

- `report.json` (schema version 2): one decision per material-update receipt, with action, reason, confidence, verified fact references, original slug, receipt story IDs when available, and model-call usage. Actions are `new_article`, `update_existing`, `duplicate`, or `review_required`. No action authorizes a publish.
- `candidates`: the original and exact composed-after public HTML for review-only `new_article` decisions. The previews retain existing metadata; they are not new publishable URLs.
- `upstream_decisions`: earlier materiality decisions, including promoted sources whose target did not have a validated forward receipt. These are not standalone classifications. A matching target URL does not prove the new facts from every source were included.
- Explicit reasons for missing/invalid data, safety exclusions, repeated receipts, low confidence, model failures, and shadow-budget exhaustion.

The trial uses the configured newsroom provider (`TCT_LLM_PROVIDER`), with at most five calls per run, a 30-second per-call timeout, a 150-second review budget, and no retries or alternate model fallback. This uses additional provider tokens, only for eligible validated updates. API or parsing failure is review-required, never a keyword-based approval. A zero-candidate report is valid; inspect the decisions and upstream receipts rather than treating zero as evidence of no major development.

To turn off the trial without reverting a merge, set repository Actions variable `TCT_FOLLOWUP_TRIAL_MODE=off`. To restart it set `shadow`. Custom-only and deploy-only runs remain unaffected. The review step is bounded and continues on error. No public URLs, archive rows, registry entries, rankings, feeds, sitemap, app data, or CMS state are written by the trial. It is safe to revert this PR.

## Manual historical calibration

The **Review historical follow-up decisions (shadow only)** workflow is manual only. It evaluates three pinned, committed material-update receipts: the solar-farm identification, second arrest in the Fort Pierce infant death case, and fatal Port St. Lucie crash arrest. The historical run uses each generation commit and its actual first parent, validates the exact receipt against those committed archive rows and editorial bodies, and calls the same semantic v2 assignment editor. The latest working tree cannot replace either historical body. It spends at most three model calls, sharing a bounded 150-second review window. Missing or mismatched evidence is review-required. It writes only a temporary report/artifact named `tct-followup-history-<run id>`, not production content or live activation state. The ordinary shadow workflow and publishing mode are unchanged.

## CMS / publishing architecture integration contract

Develop the shadow editorial capability and the CMS in parallel against one publication model. The shadow output is a **proposal**, not a second database or an alternative publishing path. It uses the current production canonical slug and receipt story IDs for correlation, without inventing a new article ID, slug or schema for live storage. The eventual CMS adapter should resolve those identifiers to the CMS's stable publication records. Keep the existing staged, versioned CMS migration, immutable snapshots/revisions, and editor-approved overrides intact.

Before enabling live standalone follow-up publishing, implement and verify a single authoritative publishing transaction shared by the newsroom and CMS, with the following invariants:

1. **Event identity is not publication identity.** A continuing story/case can have multiple related standalone articles. Every published article has its own immutable publication ID, canonical URL and first-publication timestamp. Ordinary edits target an existing article ID and create a revision; a standalone follow-up creates a distinct article ID without replacing or redirecting its predecessor.
2. **Explicit relationship and correct target.** Use stable event/story identity to connect reports, record predecessor/successor or related-coverage links, and route future updates to the correct edition. The CMS must expose each edition, its history, and the relationship. Distinct developments must not be accidentally pruned by a one-canonical-per-event dedup rule.
3. **Single write authority and idempotency.** The CMS and automation must use the same validated write/publish path, with revision/version conflict checks and replay protection (same source/development cannot create another article). Manual approved copy, images/carousels, sponsor attributes, and overrides cannot be reverted by an automated run. Do not allow shadow output to bypass any publication gate or write into the CMS.
4. **Public safety and corrections.** Keep status corrections visible on older safety-sensitive reporting. Preserve historic URLs, dates and editorial safeguards. Never merge unrelated events or create a misleading second URL to evade validation.
5. **One consistent distribution operation.** The new article and all affected relationships must appear consistently in archive, rankings, RSS/newsletters, sitemap/SEO, social cards, related coverage, app/iOS and CMS; media and carousel delivery must work through the existing approved image path, including Bunny/CDN and Mediavine constraints. An edit changes the appropriate article everywhere, not the entire related event.
6. **Migration and rollback.** Prove round-trip import/edit/publish of old and new article records, preservation of immutable legacy URLs, conflict detection, independent media editing, and replay safety in a nonproduction environment. Test the standalone kill switch off/on, retry/failure recovery, and rollback without removing already published legitimate URLs. Use a deliberate migration and cutover; avoid dual writers.

This document records the cross-project acceptance contract, not a CMS schema migration. The current production engine still has single-canonical constraints across event identity, registry, selected-update receipts, terminal permalink gate, duplicate reconciliation and archive verification. The CMS prototype is not modified by this shadow PR. **Do not enable live standalone publishing until the CMS-backed architecture passes the integration tests and the publisher approves cutover.**


## Standalone publication transaction (staging implementation)

The shared engine now has a side-effect-free edition transaction in `tct_engine/followup_publication.py`. It accepts the already authorized, context-checked and publishable material update, the exact semantic `new_article` verdict, the prior and composed editorial bodies, and a proposed new permalink. It produces a separate immutable publication ID, Eastern first-publication timestamp, explicit predecessor and event relationship, and source-/development-bound receipt. The compare-and-append operation checks parent revision/body, rendered body, source ownership and transaction replay again. Ordinary updates, safety-sensitive or custom articles, conflicting sources, low-confidence decisions and ambiguous edition chains never receive a new URL through this path.

The exact-slug final-surface projection honors only validated parent/child receipts with distinct source ownership. This does not modify normal publication behavior for existing articles. The source-edition retrieval helper honors the original source's edition and retrieves the latest unambiguous edition for a new source; it is candidate retrieval only, never write authorization.

**Stage standalone follow-up publication (no deploy)** exercises the actual new-edition transaction against the same three pinned historical snapshots. It uses fixed *test* dispositions based on the successful calibration (two standalone articles and one canonical update), not simulated fresh news or a new semantic-provider vote. It invokes the normal production article renderer, archive renderer, canonical-surface resolution, RSS and sitemap functions, and native app feed builder for the two-record fixture. It verifies preserved parent headline/body/ownership, new canonical URL, idempotence, future-edition retrieval and separate distribution. Staging files are confined to a new temporary directory outside the repository, use no provider or cloud secrets, and are uploaded only as preview artifacts. There are zero additional AI calls.

This is a mechanical staging implementation; automatic production promotion remains disabled. There is intentionally no live toggle in this PR: after the staging output is verified, the authoritative forward writer must invoke the transaction *before* modifying a canonical article; the existing selected-material-update receipt invariant, registry/ledger reconciliation, reciprocal related links, full homepage/category surfaces and CMS revision/publishing integration must pass before live cutover. Do not publish the historical test artifacts or use this staging runner to backfill articles.


## Forward writer opt-in (not yet enabled)

`TCT_FOLLOWUP_PUBLICATION_MODE=live` opts the normal generator into the standalone
route only after its existing source, materiality, copy, context and target
authorization checks. The default is `off`; changing it back to `off` stops
creating new editions without deleting or merging any existing editions. Custom-only,
protected public safety/editorial, and historical runs do not create editions.
The existing semantic assignment policy is reused with a per-run maximum of
five calls and 150 seconds; a held decision or provider failure stays in the
canonical writer. The final Git-based publication gate independently verifies
new edition receipts, original copy, distinct source ownership and distribution
before the normal commit. The former post-run shadow trial is skipped when live
mode is enabled, to avoid paying twice.

Keep the variable off until PR tests and isolated staging pass. Staging uses
fixed fixture verdicts and real article renderers, never provider credentials or
production publishing. CMS/editor approval round-trip and a normal live-mode
production observation remain separate rollout checks.


## Homepage and section prominence

An independently published follow-up replaces its predecessor as the current
representative of that verified edition chain when both qualify for a news
surface. The homepage lead, Top Stories, Latest News rail and county/topic
editorial decks prefer the latest eligible edition; previous editions fall to
lower-priority news placements or More Stories. County/topic hubs retain their
coverage inventory, ordering superseded editions after other current coverage.
Explicit publisher hero and Top Stories pins retain authority. A successor
that is not eligible for the relevant surface cannot suppress its predecessor.

This is a deterministic presentation policy only. It does not alter article
content, publication dates, archive/search membership, RSS, sitemap or related
coverage and adds no provider calls. Ambiguous chains, shared story IDs without
a verified publication receipt, and malformed receipts do not authorize demotion.
