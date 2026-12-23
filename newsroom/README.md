# TCT newsroom — Phase 1 shadow editor and Phase 2 content integrity

## Scope

This is a working **local-only prototype**. Its purpose is to decouple editorial authoring from deployment without changing the production publishing contract. No production workflows, existing pages, DNS, Supabase schemas, Bunny configuration, or secrets are changed. Do not merge or deploy the prototype as a public website. Do not expose its local HTTP port to the internet.

The existing Python generator, editorial identity registry, archive, custom queue, ranking desk, events, audience builders and downstream app feeds remain authoritative. The shadow database is an experimental projection, not a second publisher. A successful import does not establish that every archive record is currently accessible on the live site.

## Try it in a local checkout

Use Python 3.11 or later. From a checkout of this branch:

```sh
python newsroom/newsroom.py import
python newsroom/newsroom.py serve
```

Open http://127.0.0.1:8765. Use the editorial overview, searchable articles table, local drafts table, media reference catalog, and formatted article editor. Edit headline, teaser, featured image reference, or article body with section headings, bold, italic, underline, lists, quotes, links, undo/redo and body preview; save local draft revisions. No save can trigger GitHub Actions or change public articles. If the source changes after a new import, conflicting drafts are preserved and further saving is blocked. The UI lists revision metadata; historical revision comparison, reconciliation and rollback UI are later work.

The SQLite database defaults to `~/.local/share/tct-newsroom/editor.sqlite3`; use `--db PATH` before the command to override it. The database is explicitly rejected inside the source checkout because the existing Pages workflow packages the repository root. The threaded local server is intentionally bound to 127.0.0.1 and checks its Host, Origin and form token. It has no online authentication; **do not publish it or use public Codespaces port forwarding**. Run import while the server is stopped and the checkout is stable. Import reports missing pages or missing body markup; duplicate or invalid slugs fail the import, rather than silently collapsing identities. Inspect the report for gaps before relying on the catalog. Original HTML and complete archive metadata are retained by digest. Existing source text formatting is extracted through an allowlisted sanitizer; formatted draft markup is saved alongside plain text. Old local databases are upgraded in place and prior plain-text drafts remain intact, displaying as paragraphs. Unsupported embeds, inline images and arbitrary styles are not editable yet; they remain preserved in the raw snapshot. The draft editor does not yet implement production publishing, new standalone drafts, image uploading, or revision restoration.

Tests:

```sh
python -m unittest discover -s newsroom -p 'test_*.py'
```

To upgrade an existing clone of this branch, stop the local server (Ctrl+C), run `git pull --ff-only` on the branch, then run `py newsroom/newsroom.py serve` on Windows. There is no need to reimport to see the new dashboard; your existing database is migrated automatically.

## Phase 2: canonical content inventory

The separate, offline versioned content database and integrity auditor are now implemented. See [CONTENT_CONTRACT.md](CONTENT_CONTRACT.md) for the real source inventory, schema, migration invariants, sample results and outstanding gates. After pulling this branch, stop the server and run `py newsroom/content_contract.py audit`, then restart the newsroom. Select **Content integrity** to inspect the read-only audit. Existing drafts remain separate. Full archive reconciliation and authenticated managed staging are still pending; the database is not a production publishing authority.

## Proposed sequencing and production acceptance gates

1. **Shadow editorial inventory (this PR):** test the importer against the complete current archive, reconcile redirects/retirements, missing records, older page layouts and publication identity. Compare canonical URLs, headline, dates, byline, categories, image/carousel and full body content. No production write.
2. **Canonical content contract:** identify where current generator stores final article content, including editorial provenance and distinct story/publication IDs. Preserve every existing canonical URL, original date, modified date, update/follow-up relationship, sponsored status, ad exclusions, custom overrides, and editorial lock. Choose managed database/auth after evaluating the already-existing Supabase environment and Cloudflare alternatives. Require migrations, backup/restore, role-based authorization, revision history and optimistic concurrency. No consumer-facing backend change yet.
3. **Authoring and write adapter:** rich-text editing with safe links/media, preview matching current article renderer, draft/schedule (America/New_York), approval, deliberate publication, revision diffs and rollback. Initially submit edits through a validated adapter into the existing publication path. Never overwrite human edits during automated runs; preserve canonical identities and use shared publication concurrency. Test manual and automated updates and custom-article isolation. Do not bypass the editorial gate or change homepage priority.
4. **Parallel rendering:** generate cached public HTML from approved database revisions, initially on a separate preview environment with no indexing. Diff content, metadata, structured data, RSS, app payloads, lists, archive ordering, related links, ads.txt, sponsored article ad exclusion, newsletter, event pages and Mediavine behavior against the current production render. Keep images on Bunny. Test incremental updates and cache invalidation; benchmark publication duration, reader latency and operating cost. Ensure no drafts, private source data or credentials enter public assets.
5. **Cutover only after explicit approval:** preserve host and paths, sitemap and redirects; reconcile all deltas and verify backups, restore tests and monitoring. Retain current publishing system as a tested rollback, including handling edits made after cutover. Do not change repository visibility, DNS, advertising integrations, or billing as part of Phase 1.

## Image publishing and synchronization — explicit acceptance requirement

An image edit in the newsroom must be a real publishing operation, not merely a more convenient way to request a code change. Keep Bunny as TCT's media storage/delivery provider unless a measured benefit justifies changing it. Support selecting an existing asset or uploading a new one directly through a secure server-side upload endpoint (never expose Bunny credentials to a browser). Validate file type, dimensions, size and intended rights/credit, retain originals as appropriate, record alt text/credit/caption, and produce approved display/social variants. Use immutable/versioned asset URLs to avoid serving stale bytes after a replacement.

Each publication revision must have one authoritative featured-image asset reference (and ordered carousel references, when applicable). A successful, deliberate image publish must propagate that same revision through all affected surfaces, including:

- Published article hero image/carousel, captions, alt text and credits.
- Homepage cards, county/town/topic pages, archive, related/read-next and internal discovery, including any generated indexes that hold image references.
- RSS and any other syndicated feeds, API/app payloads and newsletter data.
- Open Graph and Twitter/social share metadata, JSON-LD structured data, image sitemap or other search surfaces where present.
- Any derived image/thumbnail generated from the featured image, including fallback and image licensing overrides.

Enumerate actual image consumers from the existing repository before implementation; do not assume this list is exhaustive. Update only the affected surfaces where possible, avoid rerunning news discovery, article generation or unrelated AI calls for a media-only correction, and preserve publication IDs, URLs, original dates, editorial locks and ranking decisions unless an explicit editorial operation requests a change. Automated updates must not overwrite editor-selected images without explicit approval. Retain a previous image revision for rollback. Do not report success until affected publisher-controlled surfaces have been regenerated/published and checked for the intended image revision. If a downstream publication fails, report pending/failed status, retry idempotently, and avoid leaving mismatched image versions indefinitely. Invalidate relevant website/CDN caches; external platforms may independently cache link previews and already-published posts/newsletters cannot necessarily be changed retroactively. Provide a clear status and refresh instructions for those cases.

Benchmark a media-only update against the current workflow and make routine single-image swaps measurably faster; target seconds for upload and local save, and seconds to a few minutes for synchronized publication rather than another full generation run. Validate with an actual article (including a sponsored carousel), public HTML, RSS, app payloads and social/search metadata before production cutover.

## Cost and operational context

November 2026 usage report: TCT used 6,459 GitHub Actions Linux minutes, all discounted on the public repository. The main workflow used 4,354 minutes and editorial tests used 1,071 minutes. This gives an actual baseline, not a promised savings number. The local prototype has no new service subscription. Later infrastructure costs depend on database and hosting selection, traffic, backups and auth; benchmark before committing.

A CMS is an authoring/content layer; it does not require abandoning cached or pre-rendered HTML. Our goal is editorial independence from code deployments while keeping the existing newsroom engine and editorial safeguards intact.
