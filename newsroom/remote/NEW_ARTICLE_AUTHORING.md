# First-publication authoring (private staging)

This increment separates new/unpublished drafts from existing canonical article
edits and connects verified new article approvals to the same **private staging
publisher**. No production publication, DNS change or live CDN delivery is enabled.

- New articles have independent UUIDs and append-only shared revisions.
- The editor reuses the existing rich text and photo library controls, and records
  intended category, county, town, byline, Eastern publication date and optional
  sponsorship. Dates are proposals, not scheduled jobs.
- Saved-draft preview verifies required fields and checks a proposed permalink
  against the frozen archive. This is not a rendered-site release preview or a
  route reservation. Raw source and unapproved media stay private.
- The staging-only SQL file is an explicit one-time migration, guarded against
  the exact predecessor staging generation. Do not run it against production.
  Authenticated RPCs also require the existing enabled operator role and
  generation-scoped editor key. No client receives that key.
- Pending publication review compares exact active approval event IDs to the
  last verified active Worker release; a rollback is not a publication.
  Earlier approvals remain active internally until the frozen source absorbs
  them. Deployed approvals are not presented as pending work.

The saved-draft preview now offers **Check with site engine**. This runs
the frozen TCT article renderer, RSS renderer, archive/search index renderer,
and sitemap renderer in a temporary directory. It validates exact identity,
route collisions (including redirects, retirements and the existing custom
queue), rich article copy, photo order/alt/captions/credits, social metadata
and RSS identity. Local image bytes or shared private upload bytes are checked.
The engine generation pipeline is never called. The subprocess has no inherited
production API credentials; a Python audit hook rejects network/process calls
and writes outside its temporary output. No generated HTML is served directly
in the CMS and only a bounded non-publishable check receipt is returned.

The rehearsal deliberately supports today's Eastern publication date, Andrew
Dobrow's byline, the engine's 12-photo limit, and a local frozen image or
verified shared private upload. External image URLs, scheduling, backdating and
arbitrary author identities remain unsupported for first publication. A passing
check does not reserve a route or approve a revision. No production or Worker
state changes and no new Supabase migration is needed for this check.

After the authoring and approval schemas have been installed in the isolated
staging project and its refreshed CMS is started with staging publishing enabled,
a publisher may reserve the exact reviewed draft for private staging. The final
release replays the existing edits and then applies the approved creation delta
in a disposable checkout, verifies the combined Git tree, artifact, gallery and
article readbacks, and uses the existing guarded Worker release. Ordinary
production authority rejects first-publication staging events.

The fixture tests cover the adapter and the real archive/search renderer. The
full engine import and article/RSS renderer can only be exercised in a complete
checkout with the engine dependencies installed. In that checkout run:

    TCT_RUN_ENGINE_REHEARSAL=1 PYTHONPATH=newsroom:newsroom/remote:scripts python -B -m unittest test_first_publication.RealEngineIntegration -v

This creates no article, database revision, approval, deployment or lasting
source file. It uses a disposable sample article and an existing frozen image.

Local tests:

    PYTHONPATH=newsroom:newsroom/remote:scripts python -B -m unittest discover -s newsroom -p 'test_*.py'
    PYTHONPATH=newsroom:newsroom/remote:scripts python -B -m unittest discover -s newsroom/remote -p 'test_*.py'

## Full candidate projection rehearsal (no publication)

After the single-article real-engine check passes, run this against the complete
reviewed branch checkout with the same engine environment:

```bash
TCT_RUN_ENGINE_REHEARSAL=1 PYTHONPATH=.:newsroom:newsroom/remote:scripts python -B -m unittest test_creation_projection.RealCreationIntegration -v
```

This creates a temporary fixture article only. The actual renderer verifies the
canonical page, rich body and image metadata, homepage Latest News chronology,
category cards, native app supplemental feed, archive and story index, RSS and
social image authority, existing county/town discovery pages, and sitemap
entries. Existing archive rows and hero/Top Stories decisions are preserved.
Nothing is written to the repository, Supabase, Cloudflare or the live site.
The temporary output is removed at the end of the test.

Success prints `TCT_FIRST_PUBLICATION_PROJECTION` with
`production_enabled: false` and `source_unchanged: true`.

## Private first-publication approval and release

1. Create and save a new article with its photo(s), individual alt text, teaser,
   rich content and today's Eastern date.
2. Open **Review saved draft**, then **Check with site engine**. In the
   publisher-enabled staging CMS, the full candidate projector rehearses the
   selected revision and prior first-publication approvals together.
3. Explicitly check the staging-only confirmation and click **Approve new
   article for staging**. The server verifies the draft, images, generation and
   approval head again. `new_article_approval.sql` reserves the UUID, revision,
   route and identity in one fenced database transaction. No deployment occurs.
4. Open **Review staging publication** and use the existing publication button.
   The pending queue separates new approval events from already deployed ones.
   The final candidate is disposable and has no Git remotes. Only the known
   Access-protected Worker can receive it.
5. Verify the article, RSS, archive, and gallery in the staging website. The
   approved draft is readable but cannot be rewritten or released by the
   ordinary editor until source integration is implemented. Use a disposable
   staging test article for this rehearsal, not a time-sensitive production
   story. The preview timestamp represents the reviewed first-publication
   proposal, not a live production release receipt.

The approval migration is a one-time, staging-only schema change guarded to the
pre-refresh editor generation. The approval procedure remains generation-scoped
after code-only refresh. Both the existing edit approval head and the prior
verified Worker release are retained. Do not apply this migration against the
production membership database. A failed/ambiguous approval must be inspected
by reopening the saved draft; do not retry blindly. A failed publication must
be reconciled with the existing release controller before another deployment.

Known staging limitation: creation locks cannot yet be withdrawn or edited
after approval. The production cutover must implement durable source absorption,
first-publication receipt timing and a safe correction/withdrawal path first.


## Current article presentation

The raw historical generator is not the deployed template. Both first-publication
rehearsals and the final candidate now run the same free-news presentation
adapter. It requires recent canonical published article chrome from the frozen
source; it removes the obsolete top banner, retains the current voluntary
reader-support appeal, Morning Brief, footer and current masthead, uses the
production design/headline helpers, and renders story-specific breadcrumbs,
Read Next and sidebar recommendations from the canonical archive. Approved
body and media remain exact; sponsorship must remain ad-free. The Worker
continues to disable payments, forms, ads and unrelated external scripts.

An older verified creation release can be rebuilt once after a code-only
generation refresh. This is an explicit publisher review of the same approval
head and Worker version, with zero additional pending approvals. The resulting
release records the current presentation contract. It does not reserve a
second route, advance the editorial ledger or modify the live site.
