# TCT newsroom — Phase 1: isolated shadow editor

## Scope

This is a working **local-only prototype**. Its purpose is to decouple editorial authoring from deployment without changing the production publishing contract. No production workflows, existing pages, DNS, Supabase schemas, Bunny configuration, or secrets are changed. Do not merge or deploy the prototype as a public website. Do not expose its local HTTP port to the internet.

The existing Python generator, editorial identity registry, archive, custom queue, ranking desk, events, audience builders and downstream app feeds remain authoritative. The shadow database is an experimental projection, not a second publisher. A successful import does not establish that every archive record is currently accessible on the live site.

## Try it in a local checkout

Use Python 3.11 or later. From a checkout of this branch:

```sh
python newsroom/newsroom.py import
python newsroom/newsroom.py serve
```

Open http://127.0.0.1:8765. Search published archive records, inspect the published URL, edit draft headline, teaser, body text or image reference, and save local draft revisions. No save can trigger GitHub Actions or change public articles. If the source changes after a new import, conflicting drafts are preserved and further saving is blocked. The UI lists revision metadata; historical revision comparison, reconciliation and rollback UI are later work.

The SQLite database defaults to `~/.local/share/tct-newsroom/editor.sqlite3`; use `--db PATH` before the command to override it. The database is explicitly rejected inside the source checkout because the existing Pages workflow packages the repository root. The local server is intentionally bound to 127.0.0.1 and checks its Host, Origin and form token. It has no online authentication; **do not publish it or use public Codespaces port forwarding**. Run import while the server is stopped and the checkout is stable. Import reports missing pages or missing body markup; duplicate or invalid slugs fail the import, rather than silently collapsing identities. Inspect the report for gaps before relying on the catalog. Original HTML and complete archive metadata are retained by digest, so formatting, links, media and identity metadata are not discarded from the snapshot; the editable body is plain text only and is not yet a production-safe rich-text representation.

Tests:

```sh
python -m unittest discover -s newsroom -p 'test_*.py'
```

## Proposed sequencing and production acceptance gates

1. **Shadow editorial inventory (this PR):** test the importer against the complete current archive, reconcile redirects/retirements, missing records, older page layouts and publication identity. Compare canonical URLs, headline, dates, byline, categories, image/carousel and full body content. No production write.
2. **Canonical content contract:** identify where current generator stores final article content, including editorial provenance and distinct story/publication IDs. Preserve every existing canonical URL, original date, modified date, update/follow-up relationship, sponsored status, ad exclusions, custom overrides, and editorial lock. Choose managed database/auth after evaluating the already-existing Supabase environment and Cloudflare alternatives. Require migrations, backup/restore, role-based authorization, revision history and optimistic concurrency. No consumer-facing backend change yet.
3. **Authoring and write adapter:** rich-text editing with safe links/media, preview matching current article renderer, draft/schedule (America/New_York), approval, deliberate publication, revision diffs and rollback. Initially submit edits through a validated adapter into the existing publication path. Never overwrite human edits during automated runs; preserve canonical identities and use shared publication concurrency. Test manual and automated updates and custom-article isolation. Do not bypass the editorial gate or change homepage priority.
4. **Parallel rendering:** generate cached public HTML from approved database revisions, initially on a separate preview environment with no indexing. Diff content, metadata, structured data, RSS, app payloads, lists, archive ordering, related links, ads.txt, sponsored article ad exclusion, newsletter, event pages and Mediavine behavior against the current production render. Keep images on Bunny. Test incremental updates and cache invalidation; benchmark publication duration, reader latency and operating cost. Ensure no drafts, private source data or credentials enter public assets.
5. **Cutover only after explicit approval:** preserve host and paths, sitemap and redirects; reconcile all deltas and verify backups, restore tests and monitoring. Retain current publishing system as a tested rollback, including handling edits made after cutover. Do not change repository visibility, DNS, advertising integrations, or billing as part of Phase 1.

## Cost and operational context

November 2026 usage report: TCT used 6,459 GitHub Actions Linux minutes, all discounted on the public repository. The main workflow used 4,354 minutes and editorial tests used 1,071 minutes. This gives an actual baseline, not a promised savings number. The local prototype has no new service subscription. Later infrastructure costs depend on database and hosting selection, traffic, backups and auth; benchmark before committing.

A CMS is an authoring/content layer; it does not require abandoning cached or pre-rendered HTML. Our goal is editorial independence from code deployments while keeping the existing newsroom engine and editorial safeguards intact.
