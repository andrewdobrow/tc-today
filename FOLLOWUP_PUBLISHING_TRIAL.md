# Standalone follow-up publishing trial (shadow only)

## Editorial contract

The existing update writer must retain full original context, lead with the new development, reconcile superseded facts, and pass all current grounding and preservation checks. When we later enable live publishing, that same composition should receive a new permalink only for an independently newsworthy development. Minor developments remain canonical updates.

## Trial and rollback

Ordinary Update runs produce a review artifact named `tct-followup-trial-<run id>` by default. No new AI calls. It contains the before and exact composed-after public article HTML and a JSON report for conservative milestone candidates from the successful forward material-update receipts. The previews retain their original metadata; they are not new publishable URLs. A report of zero candidates is valid. This heuristic is for editorial review, not permission to create a permalink.

To turn off the trial without reverting a merge, set repository Actions variable `TCT_FOLLOWUP_TRIAL_MODE=off`. To restart it set `shadow`. Custom-only and deploy-only runs are unaffected. Errors in the review step cannot block normal publication. Remove the variable or revert the PR to remove the trial.

## Live activation is not included

The production engine currently requires one canonical URL across event identity, registry, selected-update receipts, the terminal new-permalink gate, duplicate reconciliation and archive verification. Before enabling actual standalone URLs, add explicit stage-level identity, persistence of predecessor and successor links, a latest-edition selection rule, and end-to-end replay and redirect tests. Public safety status corrections must remain visible on older reports. Verify these protections with the kill switch off and on. Never remove the normal duplicate or context-preservation safeguards.

The trial deliberately leaves current article publication, ranking, archive, RSS, sitemap, and app data unchanged. Compare candidate precision over ordinary runs before opening live activation.
