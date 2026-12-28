"""Read-only readiness evidence for a public-site checkout, never an enablement gate.

Only aggregate inventory and existing published route identifiers are printed.
No draft ledger, credentials, service calls, Git writes or Pages uploads.
Run again against a disposable rendered checkout to distinguish source defects
from delivery defects. A completed report is NOT permission to cut over.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import tempfile

from content_contract import audit, connect, report, sponsored_render_check, valid_slug


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args])


def workflow_inventory(root):
    """Conservative textual discovery, not a proof of permissions or reachability."""
    rows = []
    for p in sorted((root / ".github/workflows").iterdir()):
        if p.suffix not in (".yml", ".yaml") or not p.is_file():
            continue
        raw = p.read_text(encoding="utf-8")
        signals = {
            "contents_write": bool(re.search(r"(?m)^\s*contents:\s*write\b", raw)),
            "pages_write": bool(re.search(r"(?m)^\s*pages:\s*write\b", raw)),
            "push_command": bool(re.search(r"\bgit\s+push\b|push_generated_update\.sh", raw)),
            "commit_command": bool(re.search(r"\bgit\s+commit\b", raw)),
            "pages_upload": "actions/upload-pages-artifact@" in raw,
            "pages_deploy": "actions/deploy-pages@" in raw,
            "root_upload_candidate": bool(re.search(r"""(?m)^\s*path:\s*['"]?\.(?:/)?['"]?\s*$""", raw)),
            "publication_guard_reference": "newsroom_publication_guard.sh" in raw or "TCT_NEWSROOM_ENFORCE" in raw,
            "supabase_deploy": bool(re.search(r"\bsupabase\s+(?:functions\s+deploy|db\s+push)\b", raw)),
        }
        if any(signals.values()):
            rows.append({"workflow": p.name, **signals})
    return rows


def visible_tracked_inventory(root):
    """Approximate root upload exposure, NOT the Pages action's actual tar manifest."""
    counts = Counter()
    classes = Counter()
    for name in git(root, "ls-files", "-z").decode("utf-8").split("\0"):
        if not name:
            continue
        p = PurePosixPath(name)
        if any(part.startswith(".") for part in p.parts):
            continue
        counts[p.parts[0] if len(p.parts) > 1 else "(root files)"] += 1
        if p.parts[0] in {"newsroom", "scripts", "tests", "supabase", "tct_engine"}:
            classes["implementation_or_test_files"] += 1
        if p.suffix.lower() in {".sqlite", ".sqlite3", ".db", ".pem", ".key"}:
            classes["sensitive_extension_candidates"] += 1
    return {"visible_tracked_file_count": sum(counts.values()),
            "root_groups": dict(sorted(counts.items())),
            "review_classes": dict(sorted(classes.items()))}


def archive_evidence(root, db_path, rendered):
    with closing(connect(db_path)) as db:
        run = audit(root, db)
        result = report(db, run)
        blockers = []
        for r in db.execute("SELECT slug,code FROM audit_issues WHERE run_id=? AND severity='block' ORDER BY code,slug", (run,)):
            blockers.append({"slug": r["slug"] if valid_slug(r["slug"]) else None, "code":r["code"]})
        sponsor_count = 0
        sponsor_errors = []
        if rendered:
            for r in db.execute("SELECT slug,contract_json FROM article_observations WHERE run_id=? ORDER BY ordinal", (run,)):
                evidence = json.loads(r["contract_json"])
                commercial = evidence["normalized"]["commercial"]
                if commercial.get("required_ad_policy") != "no_ads":
                    continue
                sponsor_count += 1
                slug = r["slug"]
                if not valid_slug(slug):
                    sponsor_errors.append({"slug":None, "errors":["invalid_slug"]})
                    continue
                page = root / "articles" / (slug + ".html")
                if not page.is_file():
                    sponsor_errors.append({"slug":slug,"errors":["missing_page"]})
                    continue
                result_check = sponsored_render_check(page.read_text(encoding="utf-8"), slug)
                if not result_check["passed"]:
                    sponsor_errors.append({"slug":slug,"errors":result_check["errors"]})
        result.pop("examples", None)
        return {"summary":result,"blocking_routes":blockers,
                "sponsored_render": {"checked":sponsor_count,"failures":sponsor_errors} if rendered else None}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--scratch", type=Path, required=True, help="Existing private directory outside checkout")
    p.add_argument("--rendered", action="store_true")
    a = p.parse_args()
    root = a.root.resolve()
    scratch = a.scratch.resolve()
    if scratch == root or scratch.is_relative_to(root) or root.is_relative_to(scratch):
        p.error("Scratch and website must be separate directories")
    if not scratch.is_dir() or scratch.stat().st_mode & 0o077:
        p.error("Scratch must already exist with private permissions")
    with tempfile.TemporaryDirectory(dir=scratch) as temp:
        evidence = archive_evidence(root, Path(temp) / "audit.sqlite3", a.rendered)
    print(json.dumps({"mode":"readiness_observation_only","cutover_allowed":False,
                      "source_commit":git(root,"rev-parse","HEAD").decode().strip(),
                      "rendered":a.rendered,"archive":evidence,
                      "workflow_signals":workflow_inventory(root),
                      "approximate_root_upload":visible_tracked_inventory(root)}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
