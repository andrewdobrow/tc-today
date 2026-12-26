# Phase 12 — verified private Git publication transactions

## Intent and integration finding

The current production `scripts/push_generated_update.sh` rebases after long generation runs and resolves many generated conflicts in favor of just-produced output. This is not a safe authority boundary for independently approved CMS edits. In particular, winning the Git conflict does not establish editorial recency or preserve a CMS approval. The new private transaction path tests the inverse contract: the CMS and engine candidate use the same immutable source tip and the same current editorial approval ledger before either can become visible. A stale publication tip is never automatically rebased or overwritten.

## Implementation

- A dedicated, local-only bare Git preview repository without remotes or alternates, seeded from an explicitly selected local SHA. The current publication is a single preview ref. Git is invoked with file-only transport, no inherited Git config/injection, no proxy credential transfer or lazy promised-object fetch, and hooks disabled. Source snapshots are read from Git objects, not from a mutable working tree. A partial source with missing required objects fails closed.
- A private transaction journal records expected tip, input/candidate commit, approval head, proposed tree/result commit, verified replay manifest checksum and diagnostic count. The private overlay is checksummed; the generated tree must change only the exact verified existing display/feed/data surfaces. Journal files are synced before making the prepared transaction available. No private ledger, stage binary, generation code, existing override config or workflow is inserted by the replay. A candidate is a locally trusted direct child of the expected tip; production must also independently authorize its full generated-file delta.
- At confirmation, the approval ledger receives the same SQLite write reservation used by approve/release. A fresh Git snapshot and replay reproduce the exact reviewed tree and manifest, then a single Git compare-and-swap updates the preview ref. Neither independently competing Git transactions nor stale ledger approvals can win by overwriting the current state. No changes produce no new publication commit.
- A unique result commit gives a durable recovery identity. An interruption before CAS leaves the old pointer untouched; loss of acknowledgement after CAS resolves via the current ref or ancestry without advancing it again. Retrying a stale transaction is rejected; the operator must prepare against a new current tip. The old commit remains in history. Release or correction of approved editorial fields is a separate explicit editorial act, not an automatic reset. Process-interruption behavior is tested, but filesystem-wide power-loss guarantees and public deployment atomicity are not claimed.

## Verification

[GitHub one-time smoke 51389915543](https://github.com/andrewdobrow/tc-today/actions/runs/51389915543), December 23, 2026. Checkout merge SHA `69af6fed3f701e013bd2c8c2211c7524cc1f6d3b`. **94 local and GitHub tests passed**; the GitHub unit suite took 11.354 seconds. Twelve transaction tests added covering ordinary and simulated media preview, no-op, competing commits, stale approvals, bad confirmation, package tampering, recomputation after altered journal evidence, interrupted CAS, lost acknowledgement, independent generator candidate, material conflict, ref race and refusing a regular source worktree or a preview with remotes.

The actual-source smoke constructed a local Git fixture from the sparse-checked-out TCT generated website files, newsroom code, and V8 transform. It did not clone the full site history or use an actual production Git ref. The commit fixture's generated snapshot scanner counted 3,284 eligible tracked files (not the prior filesystem scan's 3,288). The ordinary Martin County article used synthetic private copy changes; Real Infusions used a synthetic five-slide gallery with two fake immutable deliveries.

| Verification | Observed result |
| --- | --- |
| Prepare two protected revisions into one exact commit | 449 changed files / 3,284 scanned, 11.56 s; pointer unchanged |
| Recompute under ledger lock and advance preview ref | 10.68 s; committed |
| Repeat transaction preparation and confirm | 0 changed files; no new commit |
| Import a generated candidate with stale homepage/RSS plus independent calendar update | Repaired only 2 files; 18.57 s prepare and confirm; calendar change retained |
| Recover earlier receipt after subsequent publication | Proven by result commit ancestry |
| Later material reporting in same publication | Blocked; pointer unchanged |

Actual resulting Git objects preserved canonical identity, article text (apart from deliberate headline/teaser), material dates, image-source provenance, source code, original override ledger, five-slide gallery order, the original V8 ad-free sponsored transform, RSS and OG/Twitter media values. The source checkout and local seed ref remained unchanged. Two fake-only media PUTs, zero live CDN transactions. The tests exercised an engine-like local candidate, not the real scheduled workflow or a live publication.

The audit remains 811 candidate, 697 review, 26 quarantined, 8 blocked, 1 retired. Joint transaction replay emitted 52 unmapped-reference diagnostics. These are explicit unresolved cutover findings; do not infer full dependency coverage from the successful preview. Timings exclude initial fixture creation and seed transfer, network deployment, CDN verification, cache refresh, authentication, and actual engine generation.

## Remaining gates

- Verify one deliberately authorized actual Bunny upload and readback with the real regional zone configuration.
- Shared authenticated authority and transaction persistence (not a SQLite file in the public repo); choose the remote deployment design, access roles, backup and recovery procedure.
- Shadow integration of the final renderer and engine's push path, including generated-vs-source delta authorization, actual rebase/race policy and consistent approval head; ensure every writer uses the same final guard. Do not add a CMS push to the current conflict auto-resolution path or assume a Git commit is equivalent to live serving.
- Close/classify outstanding unmapped references and audit blockers; validate real public HTTP, RSS/app/social surfaces, cache timing, sponsor exclusion and post-deploy version.
- Implement and test authenticated live publication and verified deployment recovery. The current transaction only advances an offline, dedicated private preview snapshot.

No production repository ref, publishing workflow, CDN, Cloudflare or DNS change was made. The temporary PR-only regression workflow is removed from the final branch.
