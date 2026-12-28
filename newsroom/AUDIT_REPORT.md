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

## Policy v2 reconciliation — December 23, 2026

[Full reconciliation run](https://github.com/andrewdobrow/tc-today/actions/runs/51254825158): checkout `8bf3d248a37146c6eddab6fbd771dce1f08dbbb6`, confirmed zero commits behind the same production-source commit; only newsroom files and the temporary workflow differed. The workflow was removed after successful execution. All 1,541 rows and 1,777 files were inventoried again.

| Route status | Policy v1 | Policy v2 |
| --- | ---: | ---: |
| Candidate | 809 | 809 |
| Review | 697 | 697 |
| Blocked | 34 | 8 |
| Quarantined (preserved, never a live candidate) | — | 26 |
| Retired | 1 | 1 |
| Blocking findings | 57 | 8 |

All 23 missing canonical identities were among the explicitly quarantined records. They now retain original evidence and exclusions without creating new candidate revisions/observed identities. Independent blockers (duplicate identities, missing HTML, conflicting aliases, ineligible app references, etc.) still block. The quarantine is not a repair, an authorization to recover historical content, or a deletion. Prior-policy audit databases remain readable but cannot support publication preflight until re-audited. 38 local regression tests passed.

### Eight remaining strict source findings

**Four sponsored source pages:** the existing final ad-exclusion function was applied in memory to each declared sponsored page (Packard Roofing, Xfinity, Real Infusions, and the Florida roof-age-law sponsored article). All four passed the explicit rendered-output checks: correct canonical, sponsored label, ad-free marker, no Mediavine/member-gate script, and idempotent transformation. This verifies the ad-exclusion function on these actual source pages, not the entire deployment artifact or live browser behavior. Keep the four raw-source findings pending final end-to-end render verification.

**Three original-publication date mismatches** (UTC; no source dates changed):

| Article (permalink date) | Archive first published | Rendered structured-data first published | Evidence / next action |
| --- | --- | --- | --- |
| July 31 Port St. Lucie crash | Jul 31 20:49:46 | Jul 29 01:51:37 | Archive source-event snapshot has July 31; the HTML OG and schema both have July 29. Establish TCT's actual first publication from history rather than treating an external source date as publication authority. |
| Aug 26 license-plate-camera review | Aug 26 21:05:28 | Aug 26 21:05:27 | One-second skew, no day shift. Preserve both observations and reconcile the source timestamp; not an equivalent multi-day discrepancy. |
| Oct 2 Martin County tow-yard article | Oct 3 01:48:43 | Oct 3 22:49:58 | Canonical archive first agrees exactly with archive first; page published and modified timestamps both use the later instant. This is evidence of an original-date render defect. Preserve first publication on a controlled repair and verify modification date independently. |

**One missing route:** the November 6 search-warrant preview was deliberately [deleted as superseded by RICO arrests coverage](https://github.com/andrewdobrow/tc-today/commit/2c0fecca7a1dd2d6f5de62eeb2657b06e4db72f2), with separate cleanup of [homepage](https://github.com/andrewdobrow/tc-today/commit/ccebbefec28582e69fecf4f4c244289cf87c3eab), [Fort Pierce hub](https://github.com/andrewdobrow/tc-today/commit/75340be6a4da8709199ac07953d3f9d7658e3fcd), [app](https://github.com/andrewdobrow/tc-today/commit/0778a6f6445d1fdb1c83cd6183f06640f75d2c69) and [news sitemap](https://github.com/andrewdobrow/tc-today/commit/9de0147037781378d524a6e8440cd493d80f1b2b) references. The existing RICO arrests article (`2026-11-05-40-arrested-in-rico-investigation-targeting-fort-pierces-23rd-street-gang`) has a real canonical page. The old preview still has a valid canonical archive identity, ranking eligibility, and one current sitemap entry, but no article HTML or retirement/redirect ledger entry. Do **not** restore the preview or generate a fresh version. Reconcile the stale route through the existing retirement/redirect policy in a separately reviewed production fix, verifying destination and all generated surfaces.

### Review queues and scope

The 528 legacy identity and 465 image URL variation review findings remain open; no identity or image reference was rewritten. Among all inconsistent URL sets, 253 used only the TCT host and 138 included both TCT and an external Scripps image host; these are diagnostic URL groups, not proof of equivalence. In particular, do not reverse image licensing replacements or editorial overrides to make a historical URL match. Review actual surfaces and existing declared authority; preserve old image references as historical provenance where appropriate.

The strict **production cutover gate remains closed**. The next implementation step can be an isolated, disposable staging publication adapter against an individually verified candidate, without promoting the full archive or bypassing these global unresolved findings. No production data or workflows were modified.
