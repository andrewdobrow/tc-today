# Full archive integrity audit — 2026-12-23

## Scope and reproducibility

- Production-source commit: `5950ade750270ed1ae09f121b8c5cc0ec12f4575` (main at time of audit).
- Audited PR merge snapshot: `1ec5de5bf8349566b2664b2e33e470c51a2de352`. GitHub compare confirmed it was zero commits behind the production-source commit and differed only in the newsroom prototype and the temporary audit workflow. Archive blob: `03b46b6b8a215da857c2c20df08ae11af241e13d`.
- [One-time read-only Actions run](https://github.com/andrewdobrow/tc-today/actions/runs/51253393837). The runner used a separate temporary SQLite database, read-only repository permissions, no production credentials, and did not deploy, generate articles, or publish the database. The temporary workflow was removed on completion.
- Reproduce locally with `python newsroom/content_contract.py --db /path/to/new-shadow.sqlite3 audit`, from a current checkout. The audit completing successfully is **not** an integrity acceptance pass.

## Results

| Route status | Records |
| --- | ---: |
| Candidate (eligible for review, not publication approval) | 809 |
| Review | 697 |
| Blocked | 34 |
| Retired | 1 |
| Total | 1,541 |

1,777 source files snapshotted. There were 57 blocking findings across 34 records; multiple findings can belong to one record.

| Finding | Severity | Count |
| --- | --- | ---: |
| Editorial quarantine | Block | 26 |
| Missing canonical identity | Block | 23 |
| Sponsored ad loader in source HTML | Block | 4 |
| First-published disagreement | Block | 3 |
| Missing article file | Block | 1 |
| Legacy identity unresolved | Review | 528 |
| Image URL variation | Review | 465 |
| Declared mirrored image variants | Info | 5 |

## Reconciliation policy

- The 26 explicitly quarantined records are intentionally held, not a reason to revive their URLs or rewrite the historical record. Missing canonical identity overlaps the quarantine category; verify the full relationship before reclassifying. Preserve explicit exclusions and their history; never manufacture identities.
- Four sponsored pages have ad-loader markers in the **raw generated source**, not necessarily in served HTML. Main's `scripts/apply_design_v8.py` applies `enforce_sponsored_ad_free` after the regular presentation pass, asserts loader removal, and asserts that sponsored entries have an ad-free page. The actual function was separately tested offline on three of the flagged source pages (including Real Infusions, Packard Roofing, and Xfinity); all three passed removal and idempotence assertions. The fourth page and end-to-end served/deployed artifact still need verification. Do not weaken the ad-free policy; distinguish pre-transform source from final delivery output in the next audit.
- Compare the three first-publication date disagreements with the original source, canonical record, and revision history before any correction. Never update an original publication date merely to match another manifest.
- Investigate the archive route `2026-11-06-st-lucie-county-search-warrant-operation-includes-two-fort-pierce-homes` against identity and retirement/redirect rules; do not blindly regenerate a missing URL.
- The legacy identity and image variation findings are review queues, not proven corruption. Separate known equivalent image variants from genuine divergence using explicit evidence; retain existing URLs, image rights/credits, and manual overrides.
- Re-run the full audit and validate actual deployment output before any live writer or cutover. Continue the existing production publisher unchanged until migration and rollback acceptance criteria pass.

**Decision:** full archive coverage verified for this dated snapshot; integrity/cutover gate remains closed. No production data or site configuration was changed.
