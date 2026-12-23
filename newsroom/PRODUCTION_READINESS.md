# Phase 19 — production-readiness evidence

**Cutover remains closed.** This is an observational review of the existing public-site source and offline deployment rendering, not an activation of shared authority or a declaration that production is ready.

## Reproducible checks

The observation script `newsroom/production_readiness.py` runs the existing complete archive contract, lists blocking route identifiers and finding codes, checks sponsored output when given a rendered checkout, and inventories declared workflow capabilities plus tracked-file exposure candidates. It prints no article bodies, drafts, credentials, service responses, or private authority evidence. Its scratch SQLite data is temporary, in a private directory outside the checkout. It intentionally emits `cutover_allowed: false` even when an observation completes.

Run in a clean disposable Git checkout:

```sh
scratch="$(mktemp -d)"
chmod 700 "$scratch"
python -B newsroom/production_readiness.py --root . --scratch "$scratch"
# Apply the existing offline deploy-only rendering commands to the disposable checkout.
python -B newsroom/production_readiness.py --root . --scratch "$scratch" --rendered
rm -rf "$scratch"
```

The workflow inventory is textual discovery of possible write/deploy operations, not a formal proof of authorization or execution coverage. The root inventory counts visible tracked paths only; it does not inspect sensitive file contents, include newly generated untracked output, or reproduce the actual Pages archive. Neither is an allowlist or an assertion that a specific file is currently reachable over HTTP.

## Cutover acceptance sequence

1. **Archive and routing:** reconcile genuine source blocks using original editorial evidence, not guessed first-publication dates or regenerated retired pages. Keep explicit quarantine preserved and non-publishable; classify review queues separately from actual corruption. Verify every final sponsored page for canonical URL, visible disclosure and ad exclusion.
2. **Publication artifact isolation:** public deploys must use an independently constructed and inspected site artifact; CMS code, private storage/workspace, database backups, credentials, and draft receipts must not be deployable. Preserve each intentional public HTML/CSS/JS/media/feed/manifest route. Build and test an actual artifact manifest, including content hashes, with a bounded allowlist and explicit treatment of generated/untracked files and symlinks. Do not blindly delete existing data needed by the website, app, events, or newsletters. Phase 17 currently fingerprints selected HTML/JSON/XML production surfaces, not the actual complete Pages artifact.
3. **All-writer authority:** inventory each main-writing/deploying workflow (including old/manual repairs), human pushes/merges, other API callers and any non-Git public writer. Retire or fence each path, with GitHub protections and controlled service identities that are compatible with the engine. The currently opt-in shared lease is not a repository-wide security boundary and does not prevent a privileged bypass. Do not configure it live until every path is accounted for.
4. **Reference compatibility:** rerun controlled source-to-render projection for approved text, headline, featured photo, and carousel in the current checkout. Classify all unmapped references: historical provenance vs required public surface vs ambiguous identity. An unmapped reference remains an enforcement blocker unless evidence supports a narrowly tested policy. Historical Phase 13's 27 final unmapped diagnostics are not assumed to be current.
5. **Private staging service and recovery:** provision/authorize isolated authenticated staging only, with real scoped Supabase Auth/REST/Storage access, least-privilege writer identities and backup/recovery. Test actual media delivery/readback only using authorized staging storage; do not upload production assets or change real DNS/CDN/settings as part of the readiness observation.
6. **Publish and restore rehearsal:** exercise a synthetic edit, concurrent automated new-story/follow-up generation, final artifact validation and public-like private readback (HTML, article URL, image and carousel order, RSS, social metadata, iOS, homepage, archive, topic/local pages; sponsored exclusions). Verify the content/asset bytes and timestamp invariants against the exact approved revision. Test restoration against a known prior artifact and approved authority history, not merely a successful Git revert; distinguish ambiguous partial deploy from definitive failure. Record exact version/receipt and verify readback before release. A failed or incomplete readback must not silently release the publication fence.
7. **Controlled activation:** only after all gates are recorded as passing, obtain separate authorization for limited live rollout and a rollback window. Do not combine a CMS cutover with CDN/DNS migration. Preserve the currently functioning publisher until rehearsed, reversible activation is approved.

## Measured observation

[Read-only full-site CI run](https://github.com/andrewdobrow/tc-today/actions/runs/51427150129), successful on PR merge snapshot `d5cde2fafc56a0d244e095e155cdab7c6eb2975d`. GitHub compare confirmed zero commits behind main `3708474cdcddb855ebf56a33b1d3b78890191b18`; the 68 differences were restricted to newsroom implementation, workflows and authorized integration scripts. The runner had contents-read permissions, no persistent Git credentials, no configured services, and no deploy/upload step. It executed the actual news deploy-only renderer commands through final homepage validation, excluding Configure Pages, the production-credential-dependent authority hooks, browser step and actual upload/deployment.

| Archive route state | Source | Offline final render |
| --- | ---: | ---: |
| Records | 1,543 | 1,543 |
| Candidate (not approved for publication) | 811 | 815 |
| Review | 697 | 697 |
| Blocked | 8 | 4 |
| Quarantined | 26 | 26 |
| Retired | 1 | 1 |
| Source files snapshotted | 1,779 | 1,779 |

All four declared-sponsored articles (Real Infusions, Packard Roofing, Xfinity and roof-age-law) passed final HTML canonical/disclosure/ad-exclusion checks; the four raw-source ad-loader blocks were absent after the actual offline renderer. This is **not** confirmation of served HTML, actual ads or CDN/cache behavior. The 528 legacy identity and 465 image-URL variation findings remain review findings and can overlap; do not assume they are 993 distinct invalid records.

The four final blocks reproduce the unresolved findings from the earlier [archive audit](AUDIT_REPORT.md):
- First publication: July 31 Port St. Lucie crash; August 26 license-plate-camera review; October 2 Martin County tow-yard story. The earlier audit recorded the evidence; verify original publication history and preserve modification dates separately. No archive date was chosen or changed in this phase.
- Missing article: November 6 Fort Pierce search-warrant preview, deliberately superseded by RICO arrests coverage; reconcile the stale identity/route via existing retirement and redirect rules. Do not republish the old preview.

The complete deploy-only render commands succeeded, including canonical timestamp reconciliation/check, final image reconciliation, and final rendered homepage integrity validation, yet all four unrelated archive problems remain. Thus a successful legacy renderer is not equivalent to a complete archive acceptance pass.

### Actual workflow inventory

| Entry | Verified disposition at this snapshot |
| --- | --- |
| `update.yml` | News, deploy-only, custom-capable; opt-in guard referenced at push and final-render boundaries. |
| `publish-custom-articles.yml` | Callable `update.yml` wrapper with `custom_only: true`; inherits that path, not an independently fenced writer. |
| `update-events.yml` | Event commit and Pages deploy; opt-in guard referenced. |
| `deploy-site-hotfix.yml` | Manual/main-path-triggered deploy; opt-in guard referenced; no direct commit. |
| `update-missing-persons.yml` | Contains unfenced commit/deploy/root upload but update job is unconditionally disabled; downstream deploy depends on committed output. Preserve retirement and prevent reactivation outside future authority. |
| `tct-custom-hosted-rss-image-repair.yml` | Manual legacy generator-code repair; direct Git push to main, separate concurrency group, no shared guard. |
| `tct-hodge-canonical-repair.yml` | Manual legacy generator-code repair; direct Git push to main, separate concurrency group, no shared guard. |
| `deploy-ios-push-device.yml`, `deploy-ios-push-dispatch.yml`, `deploy-membership-backend.yml` | Separate backend deployment capabilities; not observed Git/Pages writers; review service boundaries before activation. |
| Human/direct API writes and external service settings | Not resolved by a repository scan; must be inventoried and protected separately. |

The observation found **4,801 visible tracked paths**, including **522 implementation/test paths** (60 newsroom, 67 scripts, 316 tests, 58 engine, 21 Supabase). The three active Pages pathways use the checkout root as upload input; the dormant missing-person workflow has the same configuration. This is potential inclusion in a root-based artifact, not a measured served-file exposure or evidence of leaked credentials. No private database extension candidates were found among visible tracked paths; this is not a security clearance. Root upload is the wrong boundary for the expanded CMS and requires explicit artifact staging and manifest verification before cutover.

### Verification and disposition

- [Shared-authority GitHub suite](https://github.com/andrewdobrow/tc-today/actions/runs/51427149888) and [event SEO regression](https://github.com/andrewdobrow/tc-today/actions/runs/51427149848) passed on the audit commit; 140 existing local newsroom tests passed. Two additional local regression tests cover read-only sponsored source/final distinction and the conservative workflow/tracked-file inventory.
- The one-time full-site workflow is removed after observation rather than adding a recurring expensive full-site PR/production job. Retained script and tests enable reproducible observations in an isolated checkout.
- Actual Pages archive bytes, live Auth/REST/Bunny/public readback, rollback, reference classification and protection of alternate writers are still unverified; no deployment, configuration, secret, CDN, live database, approval, or production content changes.

**Next implementation:** establish a deliberately staged public artifact boundary with exact manifest validation and an offline equivalence/readback rehearsal; reconcile the four source-route blockers with evidence and close legacy write paths before isolated staging activation.


## Phase 21 integrity follow-up

See [EDITORIAL_INTEGRITY.md](EDITORIAL_INTEGRITY.md) for the historical
publication migration, exact public index projection, legacy read-only
workflow changes, and outstanding production cutover gates.
