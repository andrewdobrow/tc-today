#!/usr/bin/env python3
"""Independent last-mile ownership contract for machine-generated publication commits.

Compare the current working tree to the actual remote base, not a mutable model
registry. Existing public URLs are independently owned; neither an LLM score,
same story ID nor matching source URL grants authority to replace them. A human
can change an exact mapping in a reviewed commit, or explicitly retire a URL in
the checked-in retirement policy. Nothing inferred at generation time can grant
that permission.
"""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import re
import subprocess
from pathlib import Path

def _by_slug(rows):
    return {str(r["slug"]): r for r in rows if isinstance(r, dict) and r.get("slug")}

def _redirects(payload):
    result = {}
    for record in payload.get("redirects", []):
        source, target = record.get("source_slug"), record.get("target_slug")
        if source and target:
            if source in result and result[source] != target:
                raise RuntimeError(f"Conflicting manifest entries: {source}")
            result[source] = target
    return result

def _date(value):
    if not value:
        return None
    try:
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            dt = parsedate_to_datetime(str(value))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError):
        return str(value)

def violations(before, after, old_redirects, new_redirects, approved=()):
    """Return concrete issues; no heuristic story matching can replace this gate."""
    base, current = _by_slug(before), _by_slug(after)
    approvals = {str(r.get("slug")): r for r in approved if r.get("slug") and r.get("reason")}
    issues = []
    for slug, row in base.items():
        target = new_redirects.get(slug)
        policy = approvals.get(slug, {})
        if target and policy.get("action") == "canonical_redirect" and target == policy.get("target_slug"):
            continue
        if slug not in current and policy.get("action") in {"retire", "retire_corrected_record", "purge"} and not target:
            continue
        if target and old_redirects.get(slug) != target:
            issues.append(f"existing publication would redirect: {slug} -> {target}")
        if slug not in current:
            issues.append(f"existing archive row would disappear: {slug}")
            continue
        updated = current[slug]
        for key in ("publication_id", "canonical_publication_id", "permalink_origin_headline", "permalink_origin_date", "date"):
            old, new = row.get(key), updated.get(key)
            if old and old != new:
                issues.append(f"immutable {key} changed: {slug}")
        old_time = _date(row.get("canonical_first_published_at") or row.get("first_published"))
        new_time = _date(updated.get("canonical_first_published_at") or updated.get("first_published"))
        if old_time and old_time != new_time:
            issues.append(f"first publication timestamp changed: {slug}")
        if updated.get("canonical_slug") and updated["canonical_slug"] != slug and row.get("canonical_slug") == slug:
            issues.append(f"existing canonical owner changed: {slug} -> {updated['canonical_slug']}")
    for source, target in old_redirects.items():
        new = new_redirects.get(source)
        if new != target:
            policy = approvals.get(source, {})
            if not (policy.get("action") == "canonical_redirect" and policy.get("target_slug") == new):
                issues.append(f"previous redirect retargeted or removed: {source}: {target} -> {new}")
    return issues

def _git_show(root, ref, path, optional=False):
    command = ["git", "-C", str(root), "show", f"{ref}:{path}"]
    p = subprocess.run(command, capture_output=True, text=True)
    if p.returncode:
        if optional:
            return None
        raise RuntimeError(f"Cannot read trusted baseline {ref}:{path}")
    return p.stdout

def _is_stub(text):
    if not text:
        return True
    return bool(re.search(r'http-equiv\s*=\s*["\']refresh', text, re.I)
                or re.search(r'(?:window\.)?location\.replace\s*\(', text, re.I) and not re.search(r'<h1[^>]+article-headline', text, re.I))

def verify(root, base):
    archive = json.loads(_git_show(root, base, "archive.json"))
    new_archive = json.loads((root / "archive.json").read_text())
    prior = _redirects(json.loads(_git_show(root, base, "data/canonical-redirects.json")))
    new = _redirects(json.loads((root / "data/canonical-redirects.json").read_text()))
    policy = json.loads(_git_show(root, base, "data/source-retirement-cleanup.json", optional=True) or "{}")
    custom = json.loads(_git_show(root, base, "data/custom-retirements.json", optional=True) or "{}")
    approval = list(policy.get("retirements", [])) + [r for r in custom.get("slugs", []) if isinstance(r,dict) and r.get("action") == "purge"]
    issues = violations(archive, new_archive, prior, new, approval)
    approvals = {p.get("slug"): p for p in approval}
    old_rows = _by_slug(archive)
    new_rows = _by_slug(new_archive)
    changed = subprocess.check_output(["git", "-C", str(root), "diff", "--name-only", base, "--", "articles"], text=True).splitlines()
    changed_paths = set(changed)
    host_redirects = {}
    for line in (root / "_redirects").read_text().splitlines():
        columns = line.split()
        if len(columns) >= 2 and columns[0].startswith("/articles/"):
            host_redirects[columns[0]] = columns[1]
    for slug in old_rows:
        policy_row = approvals.get(slug, {})
        if slug not in new_rows and policy_row.get("action") in {"retire", "retire_corrected_record", "purge", "canonical_redirect"}:
            continue
        path = f"articles/{slug}.html"
        if f"/{path}" in host_redirects and slug not in prior:
            issues.append(f"published URL has a new host redirect: {slug}")
        if path not in changed_paths and (root / path).is_file():
            continue
        old = _git_show(root, base, path, optional=True)
        if _is_stub(old):
            continue
        current_path = root / path
        current = current_path.read_text(encoding="utf-8", errors="ignore") if current_path.is_file() else ""
        if _is_stub(current):
            issues.append(f"substantive committed article would become a redirect or disappear: {slug}")
        else:
            canonical = re.search(r'<link\b[^>]*rel=["\']canonical["\'][^>]*href=["\']([^"\']+)["\']', current, re.I)
            if canonical and not canonical.group(1).rstrip("/").endswith(f"/{path}"):
                issues.append(f"committed article would declare another canonical: {slug}")
    if issues:
        raise RuntimeError("PUBLICATION OWNERSHIP GATE BLOCKED AUTOMATION:\n" + "\n".join(dict.fromkeys(issues)))
    print(f"Published-permalink ownership verified against {base}: {len(old_rows)} prior articles, {len(prior)} prior redirects")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    args = parser.parse_args()
    verify(args.root.resolve(), args.base)
