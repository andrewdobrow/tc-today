# Phase 22 — disposable production-equivalent migration rehearsal

Draft only; no deployment or activation. The latest production-source snapshot
is integrated into this draft by preserving its tree and overlaying only the
84 reviewed draft-changed paths whose base blobs have not changed on main.

## Scope and acceptance

- The explicit, manually reviewed historical repair and exact source-retirement
  policy from Phase 21 are applied only in the disposable rehearsal. The
  generator's own retirement/enforcement and archive/sitemap/search builders
  are exercised, and unrelated archive rows and redirect destinations must
  remain unchanged. Existing recent RSS, app and rank data are preserved rather
  than re-created from speculative ranking inputs. A historical route in
  recent date-sensitive surfaces, or a retired route on active surfaces,
  blocks the rehearsal.
- `enforce_sponsored_source_policy.py` applies the existing V8 sponsored
  ad-exclusion transform before the ordinary/custom news generation commits.
  Canonical sponsorship, label and body must agree. All sponsored pages are
  validated before any write; ordinary articles, reporting, dates, media,
  structured data and other editorial evidence are not altered. It separately
  verifies every final rendered sponsored article on all three active
  publication paths. Final V8 exclusion remains in place.
- A PR-only contents-read rehearsal checks the baseline archive, source after
  migration, normal news deploy-only correction/render sequence, final full
  archive, isolated artifact, exact tar/HTTP byte readback, real Chromium and
  source/final fingerprints. The retirement is verified against the actual
  source and destination IDs; the new noindex canonical redirect must not
  remain in public discovery. No engine model/API calls, deployment action,
  credentials, Git push or changes to a production service.
- The private compatibility report distinguishes structured local references
  from literal scanner candidates. It inventories actual public and nonpublic
  references for representative ordinary and sponsored routes. It does not
  silently remap or waive stale event links, source assets, internal diagnostic
  references or unknown approval projections.

Rehearse **only inside a new disposable checkout**, with the engine dependencies
and newsroom requirements installed, using the PR-only workflow's documented
steps. Do not run the migration script in a production checkout. The actual
production migration still needs an explicitly approved, fresh reviewed
snapshot, normal-generation integration and deployment/rollback window.
The readback is loopback, not real Pages/CDN cache verification, and the
deterministic generator tail does not exercise model-based article generation.

## Measured integration rehearsal (first complete artifact)

[Run 51451440547](https://github.com/andrewdobrow/tc-today/actions/runs/51451440547)
on the PR merge snapshot `98d968ba0b83d05428353f15b4ea6ff0bb2c2ae2`
reproduced eight original blockers and reached **zero** source and final-render
archive blockers. Archive records went from 1,543 to 1,542 (only the explicitly
retired preview); 228 redirect verifications passed; four sponsored source
pages were repaired and passed the independent final check. 697 review rows,
26 quarantined rows, and one retired row remain classified, not restored
automatically. Public artifact: 3,587 exact tar entries; 35 exact loopback HTTP
responses; all four sponsored pages and five ordered Real Infusions photos
verified. Repeated artifact fingerprint:
`432820fdced33a73fabfea34e59b90cdfde198235503d864026f71a7f813b6d2`.

The representative reference inventory found no unmapped *public paths* among
422 ordinary and 12 sponsored public reference paths. This is inventory, not a
new authority replay or blanket waiver: nonpublic approval/diagnostic
references still require classification under the existing fence policy. The
missing-target candidate count dropped from 27 to 26. Five are literal-only
scanner candidates; 21 are structured references (older relative navigation,
expired event detail URLs, a legacy icon and an archive image path). No new
public dependency was excluded; the historical expired events were not
revived and unknown URLs were not redirected to unrelated pages. The remaining
structured references must be individually reviewed, not silently suppressed.

The first run stopped at Chromium startup because installed system Chrome
did not imply installed Playwright Chromium. The PR test setup now installs
the explicit bundled browser exactly as the production workflow does. All
archive, renderer, manifest, tar, HTTP and compatibility checks completed
before that runner-only failure.
