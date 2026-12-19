# Scheduled custom articles

TCT editorial publication dates and times use America/New_York (EST or EDT
automatically). A date-only publish_on becomes eligible at Eastern midnight.

For a timed release, retain publish_on and add publish_at:
    "publish_on": "2026-12-19",
    "publish_at": "2026-12-19T08:00"

publish_at is a local Eastern clock time, not UTC. Its date must match publish_on.
Invalid, ambiguous or nonexistent DST times fail validation. The first successful
generation run evaluating the queue on or after the target may publish the story.
Deploy-only does not run generation. Scheduling is eligibility, not a promise of
an exact public release minute; workflow duration, queue delays and failed deploys
can delay visibility. The original publication timestamp for an existing article
is retained; material updates receive the actual update timestamp.

Keep unpublished queue entries until they are published. A single approved
editorial batch can span dates when every row specifies a valid publish_at.
Internal audit/ordering timestamps may continue to use UTC.
