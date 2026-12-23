# Phase 14 — shared editorial authority (disabled; not deployed)

Reuse TCT's existing Supabase project as the intended host, not a new paid service. The isolated package under `newsroom/remote/supabase/` is deliberately outside the membership migrations/functions and its deploy-all workflow. No configuration, keys, approvals, database changes, or remote function are installed by this PR; merging it alone does not enable this backend.

## Authority and access boundaries

- The append-only event chain uses the exact version-1 canonical JSON and SHA-256 already consumed by the editor, replay and publication transaction. PostgreSQL assigns a trusted actor and received timestamp, enforces publication ancestry/unique routes, and atomically compares and advances the single shared head. A stale concurrent writer must inspect and reapprove, never silently overwrite. A repeated exact event by the same still-authorized publisher is idempotent.
- Both read and write RPCs require an explicitly enabled operator in a private allowlist. Existing site subscribers/members have no automatic newsroom authorization. Only publishers may append; readers cannot. Private tables have RLS enabled, their schema and table grants revoked, and no direct client-write paths. Database administrators remain trusted.
- An isolated Edge Function accepts one random 256-bit engine read key; its only upstream operation is the fixed service-role snapshot RPC. It never forwards an arbitrary URL, request payload, or credential. The engine never receives the Supabase service-role key. Human operator requests use a publishable/anon project key and their own Auth token. No browser or repository holds service credentials.
- Snapshot bytes are verified again using the existing private SQLite ledger validator. A private temporary mirror is removed immediately. The existing shadow path can opt in to the remote source and verifies the full shared head again after observation. A changed or unavailable head is blocked, never presented as aligned. Shadow remains advisory; it cannot publish or mutate.
- The server trusts authorized publishers to run the existing stage validation and real Bunny revalidation before submitting an approval. It validates envelopes, receipt identity and lineage, not image bytes or proof that a human used the CLI. Treat publisher credentials as privileged. A future server-side staging/approval service must close that trust boundary before a general editor rollout.
- Shared approval storage is not yet shared draft editing. Local draft/stage storage remains private, and the remote ledger starts at genesis. Existing local approvals must be independently reviewed and migrated, not silently discarded or copied. Shared head CAS is not a distributed Git/CDN publication lock. A later enforcement phase needs a server-side publishing lease, fencing, checks at both real engine boundaries, and verified rollback. The full-snapshot implementation is bounded to 5,000 events, 512 KiB per event, 8 MiB canonical event bytes; capacity refuses new writes rather than truncate history. Design pagination/checkpoints before exceeding these limits.

## Before intentionally activating a test environment

1. Review the migration and test on an isolated disposable Supabase project/database first, including JWT, PostgREST, function grants and Edge network behavior. PostgreSQL CI tests use test Auth roles/functions, not a live Supabase gateway. Do not run the membership deploy-all workflow for this package.
2. Apply the exact reviewed migration as the project database administrator. Provision only specifically named editorial users through Supabase Auth, then privately add a verified Auth UUID to `tct_newsroom_private.operators` with role `publisher` or `reader` and `enabled=true`. No operator is enabled by default. Never grant editorial access based on an ordinary membership role or email domain.
3. Configure the Edge Function's `TCT_NEWSROOM_READ_KEY` as a cryptographically generated 32-byte hex secret. Configure/deploy **only** the isolated `newsroom-authority-reader` function with its reviewed config; the service role is exclusively inside Supabase. Disable gateway JWT verification only for that function because its own mandatory custom authorization is the engine key. Verify that anonymous/wrong-key calls fail, ordinary member JWTs fail, and the engine key cannot append. Never paste credentials into a PR, issue, public Action log, or chat. Establish secret rotation and backup/restore procedures before real content.
4. Configure operator client environment securely: `TCT_NEWSROOM_SUPABASE_URL` (exact project HTTPS URL), `TCT_NEWSROOM_SUPABASE_PUBLIC_KEY` (anon/publishable), `TCT_NEWSROOM_OPERATOR_TOKEN` (individual short-lived Auth access token). Inspect first; approval of a validated externally stored stage requires both its exact digest and the remote head. Release requires the exact active approval ID and head. If the response is lost, inspect before any retry.
   ```sh
   python newsroom/remote_authority.py inspect
   python newsroom/remote_authority.py approve --stage PRIVATE_STAGE --expected-head HEAD --confirm STAGE_SHA
   python newsroom/remote_authority.py release --publication PUBLICATION_ID --expected-head HEAD --confirm ACTIVE_APPROVAL_SHA
   ```
5. For an intentional **private shadow rehearsal only**, configure `TCT_NEWSROOM_SUPABASE_URL`, `TCT_NEWSROOM_READ_KEY`, `TCT_NEWSROOM_SHADOW=1`, `TCT_NEWSROOM_SHADOW_SOURCE=remote`, and `TCT_NEWSROOM_SHADOW_REPORT_DIR` (outside the whole checkout, access controlled). Do not provide the operator token or service role to the engine. No secrets/run variables are configured by this PR. No production activation is authorized.

Local tests: `cd newsroom && python -B -m unittest discover -q`; reader: `node --test newsroom/remote/test_reader.mjs` from repo root. The path-limited PR check also tests the migration on disposable PostgreSQL 16 with simulated Auth roles, no production credentials. Review audit blockers and validate the full staging-to-production process before cutover.

## Phase 15 — actual shared editor preview

Apply the second migration only after Phase 14 in an isolated, disposable database. It adds explicit `editor` access (reader = view; editor = save; publisher = save and approve), durable append-only draft revisions, source-generation fencing and a scoped validation credential. It **revokes direct access to the old approval append RPC**; the Phase 14 operator CLI can still inspect the ledger, but its direct approve/release commands intentionally fail after this migration. The local SQLite editor and local approval commands are unchanged. A trusted reviewed release RPC exists for a later explicit server-side release UI; release never publishes or reverts site bytes.

The shared browser preview reuses the exact existing newsroom overview, archive, search, responsive rich-text editor, ordered gallery and review screens. The server retains the operator's short-lived Supabase Auth access token only in bounded process memory; cookies contain random opaque session identifiers, not the token. Each request rechecks operator access and source generation. POST requests require exact HTTPS origin and a session-bound CSRF token; all responses are no-store and frame-denied. No service role, database-validation secret, or Bunny credentials enter the browser.

Draft edits are sanitized and validated with the existing local editor against a clean, pinned source checkout; PostgreSQL then compares the expected draft revision, source digest and canonical publication ID atomically, including simultaneous first saves. Drafts are scoped to the shared newsroom, not personal subscriber accounts. Missing or stale source drafts remain accessible for manual recovery, but cannot be silently reattached to a different publication. A publisher reviews an actual private staged revision; the server discards temporary stage files, then rebuilds and verifies the exact manifest digest before confirming. Approval is single-use and expires; the database locks the current draft revision and appends to the existing authority ledger in one transaction, rejecting a competing draft save or changed ledger head. The old direct browser-token append path is revoked. Database administrators and holders of the scoped editor validation credential plus a publisher's token remain trusted; the server itself, not SQL, validates the stage bytes.

### Private preview configuration (not performed by this PR)

1. Use a disposable project/database, provision only named test operators, and verify regular member accounts are rejected. Require production SSO/MFA design and penetration/access-control review before real publication; the proof of concept uses password Auth without an MFA challenge/refresh flow.
2. Generate a separate 256-bit random hex validation secret, not the engine reader key. Store only its SHA-256 of the UTF-8 hex text in the private singleton `tct_newsroom_private.editor_backend` row, with `enabled=true` and the exact clean source checkout commit SHA as `generation`. Configure the raw secret as `TCT_NEWSROOM_EDITOR_KEY` only on the trusted server. No row is enabled by the migration. Restrict database and proxy logging of RPC bodies/headers; never add the secret to git or a URL. To suspend work, disable the row (or specific operator). Changing generation intentionally blocks older preview servers; existing stale drafts require manual reconciliation.
3. Set `TCT_NEWSROOM_SUPABASE_URL`, `TCT_NEWSROOM_SUPABASE_PUBLIC_KEY` and `TCT_NEWSROOM_EDITOR_KEY` in the server environment. The individual operator signs in through the private browser UI; no static operator token is configured on the server.
4. Use a dedicated clean checkout of the chosen generation, a fresh matching integrity audit DB, and a private directory outside the entire checkout. Start the single-process loopback rehearsal behind an access-controlled HTTPS reverse proxy that preserves the exact Host and Origin; do not expose the WSGI development server or port directly.
   ```sh
   python newsroom/shared_editor.py --root PRIVATE_SOURCE_CHECKOUT \
     --audit-db PRIVATE_AUDIT.sqlite3 --private-dir PRIVATE_WORK_DIRECTORY \
     --origin https://PRIVATE_NEWSROOM_HOST --port 8766
   ```
5. Verify sign-in, independent browsers, role denial, stale revision rejection and real private stage approval. No public deployment is invoked. The UI does not yet support shared uploads, mixed copy/media staging, changed featured-image approval, or real Bunny delivery. Existing gallery order and retained photos can be staged when the prior adapter's gates permit. Local media library remains available in local mode. The next media phase must persist originals securely in shared storage and integrate actual Bunny verification/immutable delivery with the authenticated review. Do not silently migrate local approvals/drafts; preserve them and review exact identities first.

Limitations: shared preview uses bounded single-process sessions (restart logs users out), a pinned source catalog rebuilt at startup, and a maximum of 500 revisions per article / 5,000 entries in the current draft index; no automatic source reconciliation, live deployment, live Auth/REST gateway exercise, production TLS proxy, SSO/MFA, distributed publish lease, backup/restore rehearsal or Cloudflare cutover. Operator access and generation checks are tested against real PostgreSQL test Auth roles, not deployed credentials. Local web-route tests use a simulated RPC server, real TCT staging/replay code and fixture source, rather than a live Supabase project.

## Phase 16 — private shared media and explicitly reviewed Bunny delivery

The opt-in shared editor has the existing image picker, ordered gallery, preview thumbnails and private shared media library. Images are uploaded to a separate **private** Supabase Storage bucket using the existing project; Bunny remains TCT's public CDN. No bucket, machine user, secret, public image, billing change or deployment is created by this change. Create the bucket and machine account only during an explicitly authorized rehearsal.

- Individual editor/publisher sessions reserve validated immutable original and thumbnail hashes, byte lengths, dimensions and MIME types. The server reuses Pillow validation, rejects unsupported/animated/corrupt images and embedded EXIF GPS details, and independently downloads and hashes both private objects before marking a reservation ready. SQL checks the objects exist with expected lengths. A pending or corrupt asset cannot be saved as a shared image. Exact duplicates reuse the original, including a stable existing preview. No upsert, overwrite or browser-accessible private Storage URLs.
- Use a separate non-editor Supabase Auth machine account and private bucket named `tct-newsroom-private` with a 16 MiB object limit and JPEG, PNG and WebP MIME allowlist. Provision through Storage administration, not by writing storage metadata manually. The migration adds restrictive RLS guards for this bucket and the machine identity, and allows only its reserved object paths. A disabled machine is blocked from other buckets too. Test existing project Storage policies for compatibility, especially any broad grants; direct service-role/admin accesses remain inherently privileged. Never change the bucket to public.
- After applying the three reviewed migrations in an isolated environment, configure `tct_newsroom_private.media_backend` with the verified **separate** Auth UUID, enabled flag, and reviewed byte ceiling (default 512 MiB, includes pending reservations and thumbnail bytes; max 1 GiB, 5,000 assets). Do not add the machine to the editorial allowlist. Disable rather than delete its configuration when suspending it, disable/revoke the machine Auth account, and review existing project usage/quota before any activation. Pending reservations are retryable by digest; no automated deletion or garbage collection yet. Audit and explicitly reconcile abandoned reservations rather than deleting referenced originals.
- Set `TCT_NEWSROOM_SHARED_MEDIA=1`, `TCT_NEWSROOM_MEDIA_EMAIL`, and `TCT_NEWSROOM_MEDIA_PASSWORD` on the private application server. The machine obtains and renews short-lived authenticated tokens, never a Supabase service-role or S3 key. The server proxies tiny verified previews to signed-in editorial viewers; password and bearer tokens never enter the browser or logs. Normal saves validate ready identities, not image downloads; full originals are fetched and checked only for preflight and exact staging. Standard immutable uploads support up to 16 MiB, and the staging memory cap is 128 MiB across referenced originals and previews. For very large/unreliable uploads, resumable transport is future work; retry is safe by immutable identity.
- By default **Bunny delivery is disabled**. A publisher can create a private review of the exact shared photo revision, including new lead, gallery order and affected surfaces; the user must enter alt text and credits where applicable. After a reviewed private rehearsal with verified zone credentials, set `TCT_NEWSROOM_ENABLE_BUNNY_DELIVERY=1` and the existing server-only Bunny environment variables. The real client rechecks the exact source/draft/head, requires explicit public-image rights/delivery confirmation, then uploads immutable bytes to Bunny and verifies origin and CDN content. Real delivery makes the images publicly retrievable even while the article remains unpublished. It rebuilds and verifies the delivery package, revalidates Bunny, and atomically records approval against the exact shared draft and both the reviewed private-stage and delivered-package digests. A competing save/head or uncertain response blocks the approval; unreferenced immutable CDN objects may remain. The direct old reviewed-append RPC is revoked; the v2 RPC binds each referenced shared asset to verified receipts. No website deployment or cache invalidation is triggered yet.
- New image, carousel and retained-gallery edits use the existing targeted cross-surface adapter and its audit/identity gates (article, linked cards, archive/native app, RSS, social/JSON-LD). The existing mixed copy/media and already-locked image gates remain explicit; reconciliation and final publication enforcement are still pending. Third-party social previews may remain cached. No automatic fetch of arbitrary external images occurs.

Tests use real PostgreSQL with disposable Storage tables/RLS and simulated Auth roles, test storage byte responses, a fake Bunny HTTP transport at the actual client boundary, and Chromium with a fake backend. None constitute live Supabase Storage or Bunny verification, and neither production keys nor live uploads should be used in CI.

## Phase 17 — opt-in unified publication fence (not activated)

The normal news push, Events push, and the final renderer for news/deploy-only,
Events and safe hotfix share a DB-backed, non-expiring publication fence. The
database approval head row is the serialization point. Ordinary saves remain
available; a new approval or release cannot advance the head while an external
publication is unresolved. The fence's monotonically increasing number, per-run
secret, exact approval head, Git base/candidate, writer/phase and scanned-surface
fingerprint are bound together. A late completion cannot unlock a newer run.
No migration, key, repo variable, branch protection, or production operation is
performed by the PR.

### Exact publication boundaries

- With `TCT_NEWSROOM_ENFORCE=0` (default), the existing automated publisher and
  advisory shadow behave as before. If explicitly set to `1`, all configured
  boundaries fail closed, including missing credentials, stale/unavailable
  snapshots, uncertain Git/Pages results, unreviewed generated paths, material
  reporting conflicts, existing legacy authority conflicts, or **any unmapped**
  references. Invalid settings are errors, not a downgrade. No fallback to
  legacy push or blind Pages retry is allowed in enforcement mode.
- The news/events push compares the actual remote main tip to the observed
  candidate base, checks direct-child ancestry and writer-specific delta, and
  replays the verified shared approval chain into a private temporary snapshot.
  A corrected commit is built with the exact old/new overlay hashes and no
  other modifications. Only the verified direct child of the exact main tip is
  eligible for the Git compare-and-swap push. A separate follow-up with its own
  publication identity is not replaced by a lock on the earlier article.
  Unknown material changes to the original require editorial review; no AI
  rewriting or forcing the prior story over later facts. Even a no-change news
  run can reconcile an outstanding approved revision when enforcement is on.
- The final Pages job checks out current main and runs existing renderers. Then
  it reapplies verified authority to the actual rendered worktree instead of
  assuming the committed archive is enough. It verifies replay convergence,
  runs the existing final homepage validator again, and checks the same
  surface fingerprint and current main both before artifact upload and before
  the first Pages attempt. The lease stays held across upload/deployment; only
  the acknowledged success can complete it. Guard data never enters the
  checkout/artifact or publicly printed logs.
- The Git and Pages operations are still performed by GitHub, not a database
  transaction. The fence protects participating writers, not direct human
  pushes, administrative overrides, already-running older workflow versions,
  or alternate deploy paths. The render fingerprint covers the existing
  HTML/JSON/XML publication scanner, **not** a byte-for-byte tarball of all
  assets or Pages' final public readback. Actual branch protection, tightly
  scoped deploy credentials, all-writer inventory, artifact hash/readback,
  rollback rehearsal, audit blocker/unmapped classification, and isolated
  live gateway/CDN rehearsals remain cutover gates. Do not enable on main yet.

### Private setup and recovery

1. Apply migration `202612230004_newsroom_publication_fence.sql` only in the
   previously described disposable rehearsal database. Generate a separate
   random 32-byte hex publication key; store SHA-256 of its UTF-8 hex text in
   `tct_newsroom_private.publication_backend`, enable that singleton only for
   rehearsal. Keep the reader and editor validation keys separate. RPC is
   granted only to the project anonymous role and requires the independent
   key; no service-role credentials on runners. Treat the RPC request body as
   secret and restrict logging. Test actual PostgREST publishable-key routing.
2. Use the same scoped reader configuration and project URL; configure
   `TCT_NEWSROOM_SUPABASE_URL`, `TCT_NEWSROOM_SUPABASE_PUBLIC_KEY`,
   `TCT_NEWSROOM_READ_KEY`, `TCT_NEWSROOM_PUBLICATION_KEY` as protected GitHub
   secrets in the **isolated fixture publisher**. Workflow steps set a private
   external runner directory. All workflow-call callers must provide the
   required secrets. Do not set the repo variable `TCT_NEWSROOM_ENFORCE=1`
   in the production repository at this stage.
3. Successful fence completion is idempotent for the matching fence/token.
   A timeout, failed upload/deploy attempt, runner cancellation, lost response
   or failed post-check leaves a pending fence. It does not expire, even if
   days pass; disabling the key does not unlock it. This intentionally favors
   preservation over availability. An administrator must first suspend all
   publishers/deployers, identify the exact pending fence and Git ref/Pages
   deployment from the private DB and Actions audit, prove no external
   operation remains in flight, reconcile any already-applied output and
   restore a verified publication state. Only then explicitly close the exact
   pending fence as an administrator (compare its fence number and full
   identity; never delete history or reset the sequence). Resume with a
   fresh snapshot and new fence. Hosted runner temp journals are ephemeral;
   the DB retains the non-secret operation identity and hashed token.
4. Shared editorial source catalogs are still pinned to their generation.
   After an engine advance, old preview processes must be replaced with a
   fresh clean catalog and audit. Unchanged publication IDs and digest
   references may be evaluated for safe draft transfer in the next phase;
   never retarget stale drafts or release approval locks automatically.

CI exercises actual local bare Git operations, exact replay after render,
stale-source detection, unavailable authority, ambiguous push, and opt-out,
plus real PostgreSQL permission / concurrency / rollback tests with disposable
Auth/Storage fixtures. No live GitHub Pages deployment is attempted.

## Phase 18 — draft/source reconciliation and optional source refresh

The editor now distinguishes exact source bytes from editorial equivalence.
The original source digest remains the staging, review and approval identity.
Every new revision stores a server-observed editorial fingerprint (complete
archive row, parsed headline/body/byline/canonical/SEO/media/ad evidence and
exact hero markup) and the published gallery baseline alongside the immutable
revision. A surrounding related-card/layout change can alter the exact page
digest without altering the editorial fingerprint. Unknown archive metadata or
hero/evidence changes are intentionally **not** assumed irrelevant. A separate
follow-up whose publication ID is independent does not change the prior
article's draft baseline.

- Existing matching-digest drafts can be edited, even after an unrelated main
  advance. A saved, unapproved draft with a different source digest but the
  same trusted fingerprint is editable, with an explicit notice; the next save
  automatically transfers the exact prior revision to the current digest via
  one atomic CAS and creates a new revision. An unsaved tab opened by the same
  server/session may also save across equivalent source refresh when its
  server-observed publication identity, fingerprint and revision agree. The
  browser cannot authorize a stale transfer with a hidden hash.
- A changed article, unknown legacy baseline, or already-approved revision
  is not automatically transferred. The source-review page displays current
  published content and the preserved saved draft and requires the editor to
  choose current source or saved draft for headline, teaser, body and media,
  plus explicit confirmation. It does not attempt an AI rewrite or merge
  competing reporting. If old gallery metadata is unavailable, only current
  media can be selected. Missing, quarantined, duplicated or changed canonical
  publication identities remain blocked from reattachment. No prior revision
  or approval is deleted or modified; old approval protection remains in the
  ledger until the existing explicit approval/release process. Reconciliation
  creates a draft, not an approval, publication or image delivery.
- Unsaved edits are held in per-tab, actor/slug-scoped browser session storage.
  Only a matching editorial fingerprint and saved revision may restore into
  an editable page. Otherwise the operator can download the recovery JSON for
  manual comparison; it is not applied over new reporting. An acknowledged
  exact submission clears its matching backup; reauthentication as the same
  operator in the same tab can recover it. No password, Auth token or CSRF
  token is stored with the recovery copy. Tab closure, browser clearing,
  storage limits/private browsing or disabling JavaScript can remove/prevent
  local recovery. Download crucial edits before leaving; shared draft saving
  remains the durable cross-device mechanism.
- Apply migration `202612230005_newsroom_source_reconciliation.sql` only
  after the first four in a disposable project; it revokes the obsolete
  draft-save RPC grant and installs the compatible validated v2 and
  reconciliation RPCs. Do not guess baselines for older records. The source
  switch key is separate from editor, publication, reader and media keys.

### Optional automatic source refresh (off by default)

The existing single-process server may poll a trusted full Git clone's current
main every 60 seconds. It fetches (never pushes) from one explicitly configured
origin, verifies the exact main commit and fast-forward ancestry, and builds
a clean detached worktree and fresh private content audit/catalog using the
already-running reviewed code, not scripts from the fetched source. A scoped
generation CAS updates the database only after preparation; the server swaps
the source, audit and generation together under a request lock and invalidates
old reviews. Independent sign-in sessions remain valid across successful
switches. Generation changes serialize with operator RPCs and reject old
servers. Enabled preview review/approval checks main freshness again before
approval/delivery, so outages or delayed refreshes prevent approval. This is
not a replacement for the Phase 17 publication fence or branch protection.

1. Provision a dedicated random 32-byte hex source credential in
   `tct_newsroom_private.source_backend` (store only SHA-256 of the hex text),
   enabled only in the isolated rehearsal. The anonymous RPC requires that
   independent secret and can advance only the generation, never draft or
   approval contents. It trusts the verified source refresher for Git ancestry.
2. Set `TCT_NEWSROOM_SOURCE_REFRESH=1`, `TCT_NEWSROOM_SOURCE_KEY` and
   `TCT_NEWSROOM_SOURCE_ORIGIN` to the exact configured origin of the dedicated
   clean full checkout. Use read-only Git credentials, no production write
   token or service role. Keep initial source and private refresh directory
   separate. The existing loopback invocation is otherwise unchanged.
3. Allow enough private disk for the initial clone plus up to four prepared
   checkouts/audits. The two recent acknowledged generations are retained,
   older acknowledged clean worktrees can be pruned. Failed preparations
   remain for inspection and capacity blocks rather than silently deleting
   them. A private pending pointer is persisted before the source CAS; the
   exact transition can be retried after lost acknowledgement. On restart,
   the last acknowledged current pointer is loaded from that same private
   directory. If multiple processes have diverged, stop and inspect generation
   history before recovery; only one refresh worker/server is supported.
4. No new migration, keys, Git origin configuration or source poller has been
   activated on production. PostgreSQL CI uses disposable Auth/Storage
   fixtures, browser CI uses fixture backends, and refresh tests use a real
   isolated local Git origin. Actual gateway testing, protected all-writer
   paths, artifact/public readback, audit cleanup, disaster recovery and
   Cloudflare migration remain separate cutover gates.

## Phase 19 — production-readiness observation

See [the measured readiness report](../PRODUCTION_READINESS.md) for the latest
full archive and offline final-render evidence, writer inventory, artifact exposure
candidates and cutover gates. All live enablement remains off. The readiness
observation is intentionally separate from a publication acceptance decision.

## Phase 20 — isolated public deployment artifact

See [the artifact report](../PUBLIC_ARTIFACT_REPORT.md) for the exact policy, real archive/browser readback evidence and remaining rollout gates. In the draft workflows, isolation is required even when remote authority is disabled; only the private run-specific bundle's `site/` is handed to Pages. The manifest is outside the site and the enabled fence binds its complete byte fingerprint. Do not merge/activate without the planned rollout review.
