#!/usr/bin/env python3
"""Read-only rehearsal of the ledger against the actual committed archive."""
import os
from pathlib import Path
import tempfile

os.environ.setdefault("ANTHROPIC_API_KEY", "offline-test-key")
from scripts import generate as g


def main():
    root = Path(__file__).resolve().parents[1]
    g.OUTPUT_DIR = root
    rows = g.load_archive(root / "archive.json")
    if not rows:
        raise RuntimeError("Production archive baseline is missing")
    slugs = frozenset(row["slug"] for row in rows if row.get("slug"))
    g.CURRENT_RUN_COMMITTED_PERMALINKS = slugs
    index = g._load_publication_identity_index(root / "data" / "editorial_story_registry.json")
    with tempfile.TemporaryDirectory() as temp:
        cleaned, redirects, ledger, report = g._reconcile_canonical_publication_ledger(rows, index, Path(temp))
    if not report["passed"] or report["remaining_identity_conflicts"] or redirects:
        raise RuntimeError("Committed archive ledger preflight failed")
    if frozenset(row["slug"] for row in cleaned if row.get("slug")) != slugs:
        raise RuntimeError("Committed archive ledger preflight lost prior URLs")
    if any(key in ledger["key_to_slug"] for key in ledger["ambiguous_identity_keys"]):
        raise RuntimeError("Ambiguous key has an arbitrary publication owner")
    print(f"Committed archive ledger preflight PASSED: {len(slugs)} URLs preserved; "
          f"{len(report['protected_historical_conflicts_for_review'])} historical shared authoritative keys flagged.")


if __name__ == "__main__":
    main()
