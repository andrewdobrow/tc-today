# TCT newsroom — shadow editor, integrity, local media and publication preflight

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

## Phase 3 (local draft media)

Open an existing article and use **Article media** above the body editor. The featured image reference and individual ordered gallery slides are editable. The Real Infusions article loads all five actual gallery references. Add a photo by pasting an HTTP(S) image URL or a TCT `/images/...` path. Use the up/down controls, **Make first**, or **Remove**, and expand **Alt text, caption and credit** for each photo. TCT-hosted HTTPS media thumbnails load directly from the two TCT-owned hostnames; third-party image URLs are not automatically loaded. This is a local reference editor, not a file uploader.

Changing the first carousel photo or the featured image explicitly synchronizes the proposed first-slide and featured URLs. Changing only another slide, its caption, or the article text retains the existing featured URL, including declared original/Bunny mirrors. Removing the final slide leaves the featured image available as a single-image draft. Replacing a URL does not carry old asset-specific hashes or storage metadata into the replacement. Review alt text and captions when replacing an image. Unexplained archive/rendered differences are flagged; unsupported legacy gallery records remain preserved rather than silently discarded.

The SQLite schema adds a nullable ordered carousel field to existing drafts without altering old revisions. Save changes as a new local revision; the published page, archive and image bytes are unchanged. The media references index includes archived carousel photos as well as featured images. The integrity auditor now flags missing, reordered or mismatched archived/rendered galleries, and reviews alternative-text discrepancies. A passing local edit is not confirmation of asset rights, availability, CDN mirroring or publication across any downstream surface.

Upgrade as before: stop the local server, pull this branch, restart it. Your existing local draft database is upgraded automatically. If a newly published article is missing from the catalog, import from a newer stable source checkout after stopping the server. The full archive scan is complete as of December 23, 2026; see [AUDIT_REPORT.md](AUDIT_REPORT.md). Reconciliation and the authenticated publishing adapter remain pending. On Windows, if a separate up-to-date production checkout is not already available, from the newsroom branch:

```powershell
git fetch origin main:refs/remotes/origin/main
git worktree add --detach "$env:USERPROFILE\tct-audit-main" origin/main
py newsroom/content_contract.py --root "$env:USERPROFILE\tct-audit-main" audit
```

The worktree command is needed only once; if the directory already exists, use that stable checkout instead of overwriting it. The audit prints a compact summary with counts (not article bodies); detailed results are shown under Content integrity once you restart the editor. Do not share the raw SQLite database.

Verification: 25 automated Python tests pass, including gallery order, legacy migration, revisions, invalid URLs, explicit lead consistency, source immutability, and gallery integrity mismatches. The actual Real Infusions archive row and rendered page were paired in an isolated local sample: all five photos matched in order; an unrelated save retained its Bunny mirror; moving the fifth photo first saved a new local draft revision via the token-protected HTTP endpoint without changing the source. JavaScript syntax passed; an end-to-end visual browser test remains outstanding.

## Phase 4 (private original uploads and publishing preflight)

From your existing newsroom checkout, stop the local server, then:

```powershell
git pull --ff-only
py -m pip install -r newsroom/requirements.txt
py newsroom/newsroom.py serve
```

In an article, select **Choose or upload image** beside the featured image or an individual carousel photo. Choose a previously uploaded original or select a still JPEG, PNG or WebP from your computer. Uploading validates file structure and full pixel decoding, limits each file to 16 MB and 40 megapixels, and creates a small metadata-free local preview. The original is retained exactly once in the private editor SQLite database by SHA-256 (a 1 GB original-byte library limit applies). A local media identifier is deliberately not a public URL. The upload route requires the existing loopback host, same origin, and session form token. Original image bytes are never served as the thumbnail or sent to an external service. The thumbnail endpoint returns the local WebP preview.

The media picker is searchable and the Media library now includes local assets and archived references. Choosing a local asset in the first slide or featured slot synchronizes the two draft references; selecting another carousel slide leaves the featured image alone. The editor checks that referenced local media exists before saving. Save the draft and select **Review saved draft for publication**. The read-only preflight compares the draft to its imported source, verifies the original asset digest, inventories exact article route/publication-ID matches in generated files, and labels exact headline-only JSON matches as diagnostic (some TCT cards have no slug). It distinguishes media-only changes from editorial content edits, checks the integrity audit against the scanned source hashes, and exposes all unresolved gates. The local scan is bounded to 20,000 candidate files/1 GB and aborts readiness if incomplete or unstable. It may take time on the full checkout; reference hits are candidates, not a complete authoritative rebuild manifest.

There is **no Publish button**, remote Bunny connection, deployment, cache purge, credential handling, role-based auth or production mutation at this stage. New local originals have to be reviewed for rights and credits, transferred to an approved immutable remote asset with valid variants, and verified before any future publishing. Public metadata and variants must strip sensitive original metadata; the exact local original stays private. No media is deliberately deleted by this stage. Keep the draft database private and backed up; it now contains uploaded originals.

### Required full-current-source gate

Use a single stable, up-to-date source checkout for the editor import, integrity audit and preflight. A draft branch's older snapshot cannot establish that current main is ready. If you already created the separate worktree described above, update it to a new detached commit only while the server is stopped and after preserving any local changes. For a first-time separate checkout:

```powershell
git fetch origin main:refs/remotes/origin/main
git worktree add --detach "$env:USERPROFILE\tct-audit-main" origin/main
py newsroom/newsroom.py --root "$env:USERPROFILE\tct-audit-main" import
py newsroom/content_contract.py --root "$env:USERPROFILE\tct-audit-main" audit
py newsroom/newsroom.py --root "$env:USERPROFILE\tct-audit-main" serve
```

Use the worktree command only once. Re-importing detects drafts based on changed source revisions and blocks their saving; it never overwrites historical drafts. The audit summary reports actual counts and must be reviewed before staging publication. No automatic production changes or AI calls result from any of these commands.

32 automated Python regression tests passed with Pillow installed, plus JavaScript and Python syntax checks. A token-protected HTTP smoke test used the actual Real Infusions archive row, article page, homepage, Stuart hub, RSS, app and editorial data snapshots: a test PNG uploaded locally, generated a thumbnail, was searchable, was saved as the new proposed first photo/featured image, and yielded a blocked media-only preflight with the affected references, including a headline-only data.json hit. Source hashes were unchanged. This HTTP smoke test used a partial source fixture, not a staging or visual browser test. The subsequent full-source audit is recorded in [AUDIT_REPORT.md](AUDIT_REPORT.md); it has unresolved findings and is not a cutover approval.

## Proposed sequencing and production acceptance gates

1. **Shadow editorial inventory (this PR):** test the importer against the complete current archive, reconcile redirects/retirements, missing records, older page layouts and publication identity. Compare canonical URLs, headline, dates, byline, categories, image/carousel and full body content. No production write.
2. **Canonical content contract:** identify where current generator stores final article content, including editorial provenance and distinct story/publication IDs. Preserve every existing canonical URL, original date, modified date, update/follow-up relationship, sponsored status, ad exclusions, custom overrides, and editorial lock. Choose managed database/auth after evaluating the already-existing Supabase environment and Cloudflare alternatives. Require migrations, backup/restore, role-based authorization, revision history and optimistic concurrency. No consumer-facing backend change yet.
3. **Authoring and write adapter:** rich-text editing with safe links/media, preview matching current article renderer, draft/schedule (America/New_York), approval, deliberate publication, revision diffs and rollback. Initially submit edits through a validated adapter into the existing publication path. Never overwrite human edits during automated runs; preserve canonical identities and use shared publication concurrency. Test manual and automated updates and custom-article isolation. Do not bypass the editorial gate or change homepage priority.
4. **Parallel rendering:** generate cached public HTML from approved database revisions, initially on a separate preview environment with no indexing. Diff content, metadata, structured data, RSS, app payloads, lists, archive ordering, related links, ads.txt, sponsored article ad exclusion, newsletter, event pages and Mediavine behavior against the current production render. Keep images on Bunny. Test incremental updates and cache invalidation; benchmark publication duration, reader latency and operating cost. Ensure no drafts, private source data or credentials enter public assets.
5. **Cutover only after explicit approval:** preserve host and paths, sitemap and redirects; reconcile all deltas and verify backups, restore tests and monitoring. Retain current publishing system as a tested rollback, including handling edits made after cutover. Do not change repository visibility, DNS, advertising integrations, or billing as part of Phase 1.

## Phase 5–6: archive inventory and reconciliation

The [full archive audit report](AUDIT_REPORT.md) records the dated production-source snapshot. The newer audit policy retains explicitly quarantined records as historical exclusions, not active migration candidates, while continuing to block genuine identity, file, date, commercial and media conflicts. Repeat the audit once after upgrading: earlier evidence stays readable but cannot authorize publication preflight. The sponsored-render check is a separate assertion on actual transformed HTML. No production publishing or cutover is enabled.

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


## Phase 7: private staging publication adapter (single featured image)

This is the first executable publication slice, not a live deploy. See [STAGING_REPORT.md](STAGING_REPORT.md) for the successful actual-archive staging and rollback run. Pull the draft branch locally, stop and restart the editor, and use a stable up-to-date source checkout with a current policy-v2 audit. Choose an individually audited **candidate** with a single featured image (no carousel or sponsored presentation), upload a new local photo, select it and save the draft. Open **Review saved draft for publication**, provide alt text/credit, and choose **Create private stage**. The form appears for an eligible local image-only revision; the server revalidates the entire source scan and saved revision before creating a new stage.

The stage is a private directory beside the editor database, containing `before/`, `rendered/` (only changed files and test asset), and a checksummed `manifest.json`. It is NOT a complete deployable website. Its test image URL uses the reserved `.invalid` domain; do not copy staged files into the publication repository or upload a stage. The adapter uses the actual archive/native app, override and RSS authority contracts, exact route-scoped HTML image cards, RSS item links, structured data, social image metadata, and corroborated unique-title data cards. At Phase 7, a source hash change, ambiguous card, existing editor image lock, unsupported gallery, missing manifest, or non-candidate route failed closed. Phase 8 adds the narrow gallery and sponsored cases below. Unmapped references remain explicitly listed. Related article copy, publication IDs, original dates, app ranking and unrelated articles must remain unchanged. Unrelated row-level audit blockers still prohibit cutover but do not prohibit a safe offline candidate test.

Verify or materialize the rollback overlay (outside the source repository):

```powershell
py newsroom/stage_publish.py verify "PATH_TO_PRIVATE_STAGE"
py newsroom/stage_publish.py rollback "PATH_TO_PRIVATE_STAGE"
```

Rollback reconstructs exact original bytes for every changed file and omits the new test asset; it never writes the source checkout. The CLI also supports an exact saved draft revision using `stage --root PATH --slug SLUG --revision N --output NEW_PRIVATE_DIRECTORY --alt "Accurate description" --credit "Credit"`. The temporary overlay cannot be treated as proof of downstream delivery or permission to use a photo. Remaining as of Phase 8: formatted-copy staging, full final-render verification, authoritative dependency mapping, immutable Bunny upload, transactional write adapter and remote authenticated staging. Production publication remains disabled.


## Phase 8: ordered galleries and sponsored media

The same private staging UI now accepts saved media-only gallery revisions, including adding, removing, reordering, and replacing photos, and changing per-slide captions, credit, and alt text. A new photo requires a verified local upload. An already-published secondary photo can retain its existing URL; promoting one to featured requires verified local original bytes (or a local re-upload). Where the source uses distinct gallery and Bunny featured URLs, retaining the first slide preserves that relationship. The first newly selected slide becomes the featured image across the archive, RSS, social metadata and linked cards. Secondary-only edits do not rewrite featured metadata, RSS, ranking or cards.

For a declared sponsored page, the private adapter applies the exact existing V8 sponsored ad-exclusion transform, asserts the sponsor marker and no ad loader, and retains the publication body and identity. A blocked raw page is eligible only when the known sponsored ad loader is the sole target-level blocking/review issue, with a fresh source audit and otherwise valid original metadata. The raw audit finding and all global blockers remain; this is not an exemption for live publication.

Upload/select photos in the editor, save the ordered carousel and review the saved draft. Choose **Create private stage** if eligible. Gallery text is taken from the saved slides rather than re-entered. A single replacement photo requires alt text. Version 2 manifests include all new immutable assets, featured-change state, gallery count, and sponsor verification. Verify/rollback still support version 1 stages.

See [GALLERY_STAGING_REPORT.md](GALLERY_STAGING_REPORT.md). The stage remains private and non-deployable. Existing image locks, ambiguous original captions, unsupported layouts, unverified new remote assets, unresolved migration findings, and source changes must not be bypassed. No approval to use an image or actual remote delivery is implied.


## Phase 9: copy-only staging

The same **Review saved draft for publication → Create private stage** flow accepts saved headline, teaser and formatted-body revisions. For copy edits, it does not change media, canonical route, publication ID, original publication date, existing modification date, rank or story relationship. The adapter updates the exact canonical article, SEO/social copy, schema and breadcrumb/share copy, route-linked headline and summary cards, corroborated homepage/category data and RSS title/description. Native app ranking is slug-only and remains unchanged; archive metadata is synchronized. A deliberate teaser change synchronizes generated description variants, while a distinct explicitly authored SEO description/title is protected. Existing editorial context links in unrelated articles are never rewritten.

Supported editorial formatting includes paragraphs, headings, emphasis, lists, blockquotes and safe links. Original body embeds, unrecognized attributes, conflicting source link policies and existing copy overrides fail closed rather than being silently discarded. Retained links preserve approved destination and policy; the sponsored path also enforces outbound sponsored/nofollow link treatment and the existing V8 ad-exclusion transform. An unchanged article body remains byte-exact.

See [COPY_STAGING_REPORT.md](COPY_STAGING_REPORT.md). Copy-only packages use version 3 manifests and the same verify/rollback commands as earlier media packages. Mixed media and copy revisions are explicitly gated for now. The stage is intentionally not durable engine authority and preserves the existing content-override/custom-source manifests: before enabling public publish, reconcile durable editorial revision authority so tomorrow's generation or deployment cannot undo an approved edit. There is no live publish, image transfer, engine run or Cloudflare cutover in this phase.


## Phase 10: durable private editorial authority

The private SQLite approval ledger is separate from the draft database, the website checkout, and public artifacts. Local approval requires an explicitly inspected, verified private stage manifest SHA-256 and the expected latest ledger head; the append-only sequence records each approved revision, prior approval, source digest, canonical publication identity and material-update baseline. It survives editor restart. The local sequence is checksummed and concurrency-checked, not an authenticated remote signature or permission to publish.

The replay adapter reads regenerated files and creates a private, checksummed before/rendered overlay. It enforces approved headline, teaser and rich body fields and existing retained-lead gallery order/captions; known prior variants converge to the approved value, and unrelated fields remain untouched. Conflicting content, newer material reporting on the same canonical route, quarantined/retired/redirected publications, duplicate identities and older production editorial locks stop replay with no partial output. A distinct new follow-up retains its own identity. Previously approved fields remain protected across successive stages; release is explicit and removes protection without reverting an article. New uploads and featured-image changes remain ineligible for authority until verified immutable public delivery exists.

Local CLI (PowerShell syntax; use actual private paths, revision hashes and IDs printed by the command):

```powershell
py newsroom/editorial_authority.py inspect-stage "PATH_TO_PRIVATE_STAGE"
py newsroom/editorial_authority.py list
py newsroom/editorial_authority.py approve "PATH_TO_PRIVATE_STAGE" --expected-head "LEDGER_HEAD" --confirm "STAGE_DIGEST"
py newsroom/editorial_authority.py replay --root "PATH_TO_REGENERATED_CHECKOUT" --output "NEW_PRIVATE_REPLAY_DIRECTORY"
py newsroom/editorial_authority.py verify-replay "PRIVATE_REPLAY_DIRECTORY"
py newsroom/editorial_authority.py release --publication-id "PUBLICATION_ID" --expected-head "LEDGER_HEAD" --confirm "ACTIVE_APPROVAL_ID"
```

The initial head is 64 zeroes (shown by list). The default ledger lives beside the local editor DB, and the CLI rejects a ledger inside a website/worktree. Do not copy the ledger or private overlay into a public checkout. Approval is explicit but still local-only; it is **not** production authorization. See [AUTHORITY_REPORT.md](AUTHORITY_REPORT.md). No live generator hooks, publishing, network transfer or DNS changes were enabled.


## Phase 11: immutable Bunny delivery (explicit opt-in, private publication)

New-media stages can now be promoted into a separate **private** delivery package using the same content-addressed image key convention as the existing TCT Bunny mirror (`articles/<first two SHA-256 characters>/<SHA-256>.<extension>`). Original bytes are inspected and hashed; the adapter refuses a mismatched existing storage object, sends Bunny's upload checksum header and verifies the exact bytes and MIME from both storage and the public CDN before it constructs the delivery package. Existing identical objects are reused. Interrupted writes are checked before retrying. Storage credentials are never included in public requests, stage files or receipts. The original staged files are preserved for rollback, and encoded image binaries are not added to the website overlay.

**There is a real public side effect if you choose to run delivery:** successfully transferred originals become accessible by URL even while the article remains a private draft. Check the image rights, content, alt text, credit, and embedded metadata first. EXIF GPS metadata is rejected; other embedded metadata is not automatically stripped. A failed delivery can leave a public, unreferenced object (no automatic deletion or cache purge). This step does not edit or publish articles. Never put credentials in source control or paste them into a chat.

The adapter uses the existing Bunny configuration names: `BUNNY_STORAGE_ZONE_NAME`, `BUNNY_STORAGE_ZONE_PASSWORD`, `BUNNY_CDN_BASE_URL` (exactly `https://images.treasurecoast.today`), and `BUNNY_STORAGE_REGION` or `BUNNY_STORAGE_API_HOST` for the zone's regional HTTPS storage endpoint. Supply these locally through a secure secret mechanism. The commands below are for a deliberately approved asset only; use actual private paths and printed digests.

```powershell
py newsroom/bunny_delivery.py inspect "PATH_TO_PRIVATE_MEDIA_STAGE"
py newsroom/bunny_delivery.py deliver "PATH_TO_PRIVATE_MEDIA_STAGE" "NEW_PRIVATE_DELIVERY_DIRECTORY" --confirm-stage "STAGE_DIGEST" --allow-public-upload
py newsroom/bunny_delivery.py verify "PRIVATE_DELIVERY_DIRECTORY" --remote
py newsroom/editorial_authority.py inspect-stage "PRIVATE_DELIVERY_DIRECTORY"
py newsroom/editorial_authority.py list
py newsroom/editorial_authority.py approve "PRIVATE_DELIVERY_DIRECTORY" --expected-head "LEDGER_HEAD" --confirm "DELIVERY_STAGE_DIGEST"
```

Version 4 packages preserve a verified copy of the original private stage, receipts for every new asset, a mapped set of publication surfaces, and byte-exact rollback originals. Approval re-verifies delivery remotely; simulated receipts are rejected by the ordinary CLI. Durable authority now protects delivered featured image metadata, structured data, hero content, gallery references and associated known card, RSS and app/archive surfaces. Replay never writes the existing production image-override ledger or changes input-source image provenance; new conflicting media or later material reporting stop it rather than being overwritten. Retained lead gallery edits need no delivery if they introduce no new originals.

See [BUNNY_DELIVERY_REPORT.md](BUNNY_DELIVERY_REPORT.md) for the test scope and limitations. **The actual zone/credentials, live transfer, CDN propagation, production integration and authenticated transaction are not yet tested or enabled.** Do not copy a version 4 private package or ledger into the production repository. No change to Bunny hosting, Cloudflare, DNS, production workflows, or public content is required for this stage.


## Phase 12: transactional private publication

This implements the publication boundary as one compare-and-swap (CAS) of a dedicated **local bare Git preview repository** ref. It does not push to GitHub, touch the deployed branch, or trigger the existing publishing workflows. The local preview is separate from the website checkout, draft database and editorial ledger. Only an exact tracked Git snapshot is materialized; the private replay must pass all current approval checks, and the Git tree must differ from its input only at verified existing publication surfaces. The resulting commit and recovery journal remain private.

There are two entry paths: publish an approved editorial revision against the current preview tip, or import an engine-generated candidate that is a single direct child of that tip and apply every active approval before advancing the same preview ref. The candidate remains invisible until the final transaction. The old commit and journal remain available. This protects unrelated candidate-generated output (for example calendar changes) while reapplying known approved variants; a material reporting conflict stops the whole transaction. A direct-child candidate is a locally trusted input; the future production adapter must independently enforce the exact generated-path/source-config authorization rules of each actual workflow.

The review step records the source and candidate commits, expected ledger head, proposed tree, replay package checksum and exact proposed commit. Confirmation replays again from the immutable input while holding the existing SQLite approval write lock. It checks the result against the reviewed tree and before/after checksums, then moves only the preview ref using the exact expected tip. Competing transactions or stale approvals fail closed rather than rebasing automatically. An unchanged result does not create a new publication commit. Interruption before the CAS leaves the old snapshot visible; interruption after the CAS is recovered by checking the unique prepared commit against the current preview tip and its ancestry. This is process-interruption recovery, not an assertion about power-loss behavior for every filesystem or public CDN deployment. Do not manually reset the preview ref as a substitute for editorial release/review.

PowerShell examples (replace paths and hashes with the actual output of the relevant commands; use a NEW local private repository path OUTSIDE the source checkout):

```powershell
git -C "PATH_TO_SOURCE_CHECKOUT" rev-parse HEAD
py newsroom/publish_transaction.py init --repo "NEW_PRIVATE_PREVIEW_REPO" --source "PATH_TO_SOURCE_CHECKOUT" --commit "SOURCE_SHA"
py newsroom/publish_transaction.py tip --repo "PRIVATE_PREVIEW_REPO"
py newsroom/editorial_authority.py list
py newsroom/publish_transaction.py prepare --repo "PRIVATE_PREVIEW_REPO" --expected-tip "CURRENT_TIP" --expected-head "LEDGER_HEAD"
py newsroom/publish_transaction.py status --repo "PRIVATE_PREVIEW_REPO" --transaction "TRANSACTION_ID"
py newsroom/publish_transaction.py commit --repo "PRIVATE_PREVIEW_REPO" --transaction "TRANSACTION_ID" --confirm "TRANSACTION_CONFIRMATION_SHA"
```

Optional engine-preview route: create a local candidate commit based on the current preview tip, import it with `import-candidate --repo ... --source LOCAL_CANDIDATE_CHECKOUT --commit CANDIDATE_SHA --expected-tip CURRENT_TIP`, and then pass `--candidate CANDIDATE_SHA` to prepare. There is no remote transport, no live deploy, no automatic rebase and no integration with the existing production engine yet. Simulated media is refused by normal CLI operations. The preview may need considerable disk space for the current Git snapshot, even though seeding is shallow; the full-source regression used a local fixture of actual materialized generated surfaces, not a full duplicated site history.

See [TRANSACTION_REPORT.md](TRANSACTION_REPORT.md) for verification and the remaining production integration gates. Do not merge this draft expecting a live publish button; production publishing remains disabled.


## Phase 13: actual engine and final-render shadow integration

The newsroom does not replace the news engine. The draft integration observes the **actual post-rebase Git candidate** immediately before each news/event push, and the **actual rendered working copy** immediately before Pages artifact upload on the update (including deploy-only), events and safe-hotfix paths. These are separate boundaries because final rendering can rewrite headline, related coverage, media, and other publication surfaces after Git commit. The old missing-person publishing workflow is retired and not activated. Separate manual generator-repair/source-only workflows and direct human pushes remain outside this shadow adapter.

The shadow deliberately does not stage, commit, push, deploy, call Bunny, make an AI request, or modify the observed checkout. It uses the same approval ledger and deterministic projection as the transaction layer. Before a push, it reads the exact candidate Git tree, checks the locally observed `origin/main` base and a conservative generated-file delta policy, and records if replay would protect an approved field. Before artifact upload, it scans the actual rendered files rather than assuming the committed tree is what will be served. Unknown material reporting, competing legacy authority, unexpected source/config changes, stale approval head, ambiguous references and other conflicts are recorded as review findings. Unmapped references remain diagnostics and prevent this from being a cutover approval.

The actual publisher removes public credit-only image markup while retaining archive provenance. The shared transaction/shadow projection admits only the exact original or exactly publisher-cleaned approved hero, and renders the publisher-cleaned form. Credit fields and descriptive gallery captions remain in authority; an unknown URL, alt text, caption, or hero structure still conflicts. Raw stage/replay packages remain usable for review; new private publication transactions use the public-presentation policy. Previously prepared, unconfirmed Phase 12 transactions may need to be prepared again because confirmation rechecks the exact transaction manifest and policy.

### Opt-in locally

The hook is deliberately disabled by default. It requires an explicit `TCT_NEWSROOM_SHADOW=1` and both paths below, on a machine with a trusted existing private authority ledger. The optional expected-head value pins that run to an exact inspected ledger revision. Do not set these values in source control, do not put the ledger or report directory anywhere in or above a site checkout, and do not upload the report directory as a GitHub or Pages artifact.

```bash
export TCT_NEWSROOM_SHADOW=1
export TCT_NEWSROOM_SHADOW_LEDGER=/private/path/editorial-authority.sqlite3
export TCT_NEWSROOM_SHADOW_REPORT_DIR=/private/path/shadow-reports
# Optional: export TCT_NEWSROOM_SHADOW_EXPECTED_HEAD=ACTUAL_LEDGER_SHA256
bash scripts/newsroom_shadow_report.sh deploy news
```

The shell wrapper is advisory (including timeout and failure); it emits only aggregate counts and a status/reason code. Private JSON receipts hold precise commit/snapshot hashes, approval head, reviewed paths and diagnostic references. Replay files are ephemeral outside the checkout and are removed. No active approvals is explicitly not a pass. A dry-run `blocked` or `would_repair` is a signal for investigation, not a claim the live engine prevented the change. No real shared remote ledger is provisioned and no actual scheduled production run receives these paths. The guarded shell call and workflow steps exist only on the draft until deliberate review/merge; changing the safe-hotfix workflow itself has a main-branch push deployment trigger, so do not merge without coordinated review.

See [ENGINE_SHADOW_REPORT.md](ENGINE_SHADOW_REPORT.md). Remaining before enforcement: one authenticated private shared authority service/snapshot, all writers and deployers using one final guard, exact generated-path authorization (including new engine artifacts), transactional publication and deployment receipts, actual Bunny readback and complete downstream/cutover checks.

## Phase 14: shared authenticated editorial authority

The proposed shared ledger uses the existing Supabase backend with a separate private schema, explicit newsroom operator access, serialized approval revisions and a dedicated read-only engine credential. Its deployment package is intentionally isolated; no live database, membership behavior, editor drafts, renderer or site deployment changes on merge. See [the shared authority setup and constraints](remote/README.md). Both local and remote shadow paths remain opt-in and advisory.

## Phase 15: authenticated shared editor

The browser preview now uses the existing newsroom interface with named reader/editor/publisher roles, private durable shared draft revisions, server-validated exact-revision review and atomic approval recording. It is a separate opt-in loopback application configured for a private HTTPS rehearsal. Local workspace behavior remains available; no shared uploads or production publication is enabled. See [shared editor configuration and safety boundaries](remote/README.md#phase-15--actual-shared-editor-preview).

## Phase 16: private shared media

The authenticated newsroom editor now supports a private shared media library, validated/deduplicated original and thumbnail uploads, gallery selection, exact-revision image staging and explicitly consented Bunny delivery/approval. The private Storage bucket and scoped machine account must be intentionally configured; Bunny delivery is independently disabled by default. Neither public images nor website publication changes on merge. See [the shared media design and setup](remote/README.md#phase-16--private-shared-media-and-explicitly-reviewed-bunny-delivery).

## Phase 17: unified publication fence

The opt-in publisher reconciles verified editorial authority at the existing Git
push and final Pages renderer boundaries, with an exact-base Git CAS and a
durable shared fence that prevents competing approvals. It stops rather than
overwriting unknown material reporting or unmapped references. The production
default is unchanged; no live keys, database or deployment have been enabled.
See [setup, recovery and remaining cutover gates](remote/README.md#phase-17--opt-in-unified-publication-fence-not-activated).

## Phase 18: automatic draft/source reconciliation

A draft's immutable editorial baseline distinguishes unchanged reporting from
a refreshed surrounding page. Equivalent drafts transfer on save; real
conflicts require field-by-field review. Unsaved input can be recovered within
the same browser tab. A separately enabled, read-only Git source refresher
builds the new catalog/audit before switching generations. Neither draft
reconciliation nor source polling publishes to the live site. See
[setup and boundaries](remote/README.md#phase-18--draftsource-reconciliation-and-optional-source-refresh).
