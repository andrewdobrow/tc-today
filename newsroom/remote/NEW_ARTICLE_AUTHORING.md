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

Before enabling first publication, integrate a controlled, deterministic
custom-article rendering path with the existing engine, authority/identity
reservation, verified media, canonical route and all discovery/feed surfaces.
Approve and replay an explicit creation event, bind the candidate to the
current ledger head, and verify the release through the existing guarded
private publisher. Until then the new-story UI intentionally offers only draft
saving, private preview and recovery export.

Local tests:

    PYTHONPATH=newsroom:newsroom/remote:scripts python -B -m unittest discover -s newsroom -p 'test_*.py'
    PYTHONPATH=newsroom:newsroom/remote:scripts python -B -m unittest discover -s newsroom/remote -p 'test_*.py'
