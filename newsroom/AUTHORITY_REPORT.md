# Phase 10 — durable private approval and generated-source replay

**Result:** 73 automated tests passed locally and on GitHub. The [read-only full source smoke](https://github.com/andrewdobrow/tc-today/actions/runs/51384852120) ran against PR merge checkout `b454a0a5172e4767a161eb56d769e1b3ee41b844`. The test workflow was removed; the existing production branch and workflows were not changed by this phase.

## Real-source proof

Synthetic private edits were made to the actual ordinary Martin County publication and Real Infusions, never to the actual public material. The approval ledger was closed and reopened before replay. A third test approved the existing five-photo Real Infusions gallery order in a separate temporary ledger. All data, copied source and test ledgers were cleaned up by the temporary runner; no approval for real publication exists.

| Check | Result |
|---|---:|
| Source files scanned | 3,288 |
| Two active copy approvals (headline/teaser and sponsored formatted body) | 448 files staged |
| Offline replay and verification time | 4.57 s |
| Repeat replay on already reconciled private checkout | 0 files changed |
| Replay after both homepage and RSS revert to generated copies | 2 files repaired |
| Simulated material update on the same canonical route | Blocked, no output |
| Retained-lead sponsored gallery reorder | 2 files staged; zero new assets |

Canonical routes, article timestamps, retained photos, author and sponsor identity, publisher link policy, and existing V8 sponsored ad exclusion stayed intact. The ordinary original body was preserved exactly; the approved sponsored rich body was reapplied. The current full audit is 811 candidate, 697 review, 26 quarantined, 8 blocked, 1 retired (1,543 rows). There are 54 unmapped reference diagnostics across the two copy approvals (not necessarily 54 unique files); live cutover is still blocked. The time is offline replay only, not generation, CDN transfer or deployment.

## Authority model

- The private SQLite file is separate from the site, draft database and Git repository. Lock acquisition uses a transaction and expected ledger-head comparison; SHA-256 chain and stage checksums detect accidental corruption/stale input, not malicious replacement of the whole local trust store. Explicit approval of the exact stage digest is required. No real article was approved.
- Locks store exact prior and desired values, by canonical publication ID and slug. Successive approval must start from the latest applied protected state; earlier protected fields carry forward. Releasing an approval records a new event; it does not edit or restore published copy. There is no automatic expiry or automatic conflict overwrite. A newly published follow-up with a separate identity is not blocked by another route's approval; a changed material revision on the same route requires editorial review.
- Replay composes supported edits on current generated surfaces without copying the whole original article or stale archive over newer untouched fields. For rich copy, exact body HTML conflicts fail closed. For gallery-only authority, already-published URLs, the same featured lead, and the known approved gallery/hero values are mandatory. New featured/media bytes require the next immutable-delivery phase; no reserved staging URLs can enter the ledger.
- Checksummed private output contains original and rendered changed files only. Conflicts in any active approval abort the package before any source writes. Existing production copy/image overrides, retired/redirected/quarantined routes and unsafe or unknown layouts are not overridden. Unresolved downstream diagnostic files remain explicit.

## Production integration boundary

The existing engine has `scripts/sync_approved_copy_rewrites.py` (plain-copy authority), `scripts/prepare_membership_paywall.py`, existing image reconciliation and final V8 presentation. We did not modify the existing ledger or these scripts. The future approved-authority gate must consume a private authenticated ledger, check its expected version, project onto a temporary generated snapshot and verify the output before any transaction writes. Integrate before commit/push after existing editorial copy transforms in `update.yml`, and verify/reconcile after final presentation on **all** deploy paths including `update.yml`, `update-events.yml`, and `deploy-site-hotfix.yml`. Revalidate retirement, route and source hashes on a concurrent rebase; block rather than publish a conflict. No ledger or shadow artifact can enter a Pages upload.

The actual AI engine was not run by this smoke; recovery was tested against authentic generated source plus controlled regenerated/mixed source copies. A production hook, transactional write/push, final rendered browser verification, authenticated approval interface, durable remote backup, complete dependency mapping, immutable Bunny asset delivery, and Cloudflare migration remain gated. Do not merge or deploy the draft as a production CMS yet.
