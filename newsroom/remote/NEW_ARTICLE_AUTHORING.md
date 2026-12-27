# First-publication authoring (private staging)

This increment separates new/unpublished drafts from existing canonical article
edits. It does **not** authorize new-article publication. The regular staging
publication publisher continues to work only with verified existing approvals.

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

Before enabling first publication, finish homepage/category placement, the
complete publication candidate (including all feed/discovery surfaces), atomic
route reservation and an explicit creation approval event. Bind replay to the
current ledger head and verify the complete release with the existing guarded
private publisher. Do not bypass the existing production guards.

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

The creation authority envelope is prospective only: it does not reserve a
route in shared storage, create an approval event, or enable the existing
publisher to deploy a new article. Those protections will be wired and tested
after actual release-projection compatibility is demonstrated. The existing
edit approval and private publication flow is unchanged.
