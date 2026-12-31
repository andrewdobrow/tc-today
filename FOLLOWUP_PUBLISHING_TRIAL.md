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
