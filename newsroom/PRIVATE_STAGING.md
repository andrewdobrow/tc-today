# Phase 23 — compatibility and private release rehearsal

This is a PR-only experiment, not a production CMS release. It does not
activate CMS enforcement, change GitHub Pages, configure Cloudflare or Bunny,
or provision a user/authentication account. GitHub Actions checkout persists
no credentials and the workflow has read-only repository permission.

* Exact public search and partner ranking index changes now pass the private
  Git projection only for approved headline/teaser fields at the exact canonical
  route. Rank, score, order, route, dates and unrelated records remain unchanged.
* Exact versioned private engine reports, identity registries and caches remain
  byte-for-byte unchanged. An unknown path or changed shape stays unresolved,
  not silently whitelisted. This classification grants no editing authority.
* The reviewed repair script runs against disposable final render: current
  footer paths and favicon, verified legacy category/county navigation (unavailable categories are explicitly
  relabelled to browse the archive), two retired stubs,
  ten known expired event listing links, and the exact existing stadium
  filename. The obsolete generic Terms link has no verified equivalent;
  do not redirect it to the subscription-specific policy. Preserve event
  prose and mark only the old listing unavailable; respect retained/live IDs.
  Two retirement configuration paths point to the current county route.
  The repair script is not automatically run on the production workflows. The
  PR-only compatibility gate rejects any remaining structured missing target;
  non-URL JavaScript/CSS literals remain reported separately.
* The release rehearsal uses real archive records, private local SQLite
  approvals, verified public-only artifacts and a local atomic pointer. Its
  private test headlines must never be deployed. No actual hosting rollback
  is implied. The store requires local exclusive-write access; after a crash
  leaving switch.lock, stop and inspect the pointer and both exact manifests
  before a manual lock recovery. Filesystem power-loss behavior depends on
  the storage implementation.

## Before any real cutover

1. Confirm a clean final migration gate; reconcile new generator updates
   against the same editorial authority. Re-run after any change to main.
2. Provision an authenticated, private staging host including restricted
   preview URLs and storage; test real account authorization, direct URL
   access denial, membership, upload/purge, and real Bunny receipts.
3. Review GitHub branch protection/rulesets with the repository owner.
   Require the appropriate publishing/test checks, prohibit force pushes
   and deletion, and do not allow a human's broad personal token or arbitrary
   job to bypass approvals. Validate the dedicated publisher identity,
   required checks and compare-and-swap fast-forward on a disposable branch
   before applying any production rule. Existing live publisher automation
   must remain functional; admin rule changes require a separate decision.
4. Stage the reviewed exact public artifact on the chosen hosting provider,
   verify direct origin/CDN bytes and RSS/social/SEO/native-app paths, and
   exercise the provider's real rollback with the preceding verified
   artifact. Do not change DNS or live traffic until explicit approval.
5. Enable the shared backend and publisher authority only after a private
   editor acceptance exercise. Keep the old engine/deploy route available
   until a validated rollback and monitoring window are complete.
