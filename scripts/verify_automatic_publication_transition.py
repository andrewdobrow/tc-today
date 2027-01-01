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
from urllib.parse import urlsplit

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

def _host_redirects(text):
    result = {}
    for line in text.splitlines():
        cols = line.split()
        if len(cols) >= 2 and cols[0].startswith("/articles/"):
            if cols[0] in result and result[cols[0]] != cols[1]:
                raise RuntimeError(f"Conflicting host redirects for {cols[0]}")
            result[cols[0]] = cols[1]
    return result

def _stub_target(html):
    if not _is_stub(html):
        return None
    match = re.search(r'<link\b[^>]*rel=["\']canonical["\'][^>]*href=["\']([^"\']+)', html or "", re.I)
    return match.group(1) if match else None

def _is_public_article(html):
    return not _is_stub(html) and bool(
        re.search(r'<h1[^>]+article-headline', html or "", re.I)
        or ("NewsArticle" in (html or "") and "article-body" in (html or ""))
    )

def _orphan_page_violation(path, before, after):
    if _is_public_article(before) and not _is_public_article(after):
        return f"previously published article outside archive would be erased or replaced: {path}"
    return None

def _approved_alias_change(source, target, approvals):
    policy = approvals.get(source, {})
    return policy.get("action") == "canonical_redirect" and target in {
        f"/articles/{policy.get('target_slug')}.html",
        f"https://treasurecoast.today/articles/{policy.get('target_slug')}.html",
    }

def alias_surface_violations(prior, before_host, after_host, before_stubs, after_stubs, approvals):
    issues = []
    for source in prior:
        path = f"/articles/{source}.html"
        old_host, new_host = before_host.get(path), after_host.get(path)
        if old_host != new_host and not _approved_alias_change(source, new_host, approvals):
            issues.append(f"existing host alias changed: {source}: {old_host} -> {new_host}")
        old_stub, new_stub = before_stubs.get(source), after_stubs.get(source)
        if old_stub and old_stub != new_stub and not _approved_alias_change(source, new_stub, approvals):
            issues.append(f"existing HTML alias changed: {source}: {old_stub} -> {new_stub}")
    return issues

def _editor_archive_retirements(root, base, old_rows, new_rows, new_redirects, host_redirects):
    """Authorize exact, committed editor retirements to a non-article archive page.

    The generator also consumes the editor overlay. Do not trust its working
    tree copy or extend this exception to article-to-article redirects.
    """
    payload = json.loads(_git_show(root, base, "data/source-retirement-editor-overrides.json", optional=True) or "{}")
    approved = []
    for row in payload.get("retirements", []):
        if not isinstance(row, dict) or row.get("action") != "retire" or not row.get("reason"):
            continue
        slug = row.get("slug")
        target = row.get("target_path")
        if not isinstance(slug, str) or not re.fullmatch(r"[a-z0-9-]+", slug):
            continue
        if target not in {"/archive.html", "/indian_river.html", "/martin.html", "/st_lucie.html"}:
            continue
        if slug in new_rows:
            continue
        expected = str(row.get("source_domain") or "").strip().lower().lstrip(".")
        if expected:
            hosts = []
            for key in ("source_url", "latest_source_url"):
                try:
                    hosts.append((urlsplit(str(old_rows.get(slug, {}).get(key) or "")).hostname or "").lower())
                except ValueError:
                    continue
            if not any(host == expected or host.endswith("." + expected) for host in hosts):
                continue
        path = f"articles/{slug}.html"
        if slug in new_redirects or f"/{path}" in host_redirects:
            continue
        current = root / path
        if not current.is_file():
            continue
        page = current.read_text(encoding="utf-8", errors="ignore")
        destination = "https://treasurecoast.today" + target
        # Match the generator's actual noindex section handoff, not merely an
        # archive deletion (or an HTML redirect to another article).
        if _stub_target(page) != destination:
            continue
        # Redirect metadata is not enough: a real article must never qualify
        # as the non-article handoff, even if its canonical/refresh match.
        if re.search(r'article-headline|article-body|<article\b|\bNewsArticle\b', page, re.I):
            continue
        if not re.search(r'<meta\b[^>]*name=["\']robots["\'][^>]*content=["\'][^"\']*\bnoindex\b', page, re.I):
            continue
        refresh = re.search(r'<meta\b[^>]*http-equiv=["\']refresh["\'][^>]*content=["\'][^"\']*?url\s*=\s*([^"\']+)', page, re.I)
        if not refresh or refresh.group(1).strip() != destination:
            continue
        replacements = re.findall(r'(?:window\.)?location\.replace\s*\(\s*["\']([^"\']+)["\']\s*\)', page, re.I)
        if any(value != destination for value in replacements):
            continue
        approved.append(row)
    return approved

def verify(root, base):
    archive = json.loads(_git_show(root, base, "archive.json"))
    new_archive = json.loads((root / "archive.json").read_text())
    prior = _redirects(json.loads(_git_show(root, base, "data/canonical-redirects.json")))
    new = _redirects(json.loads((root / "data/canonical-redirects.json").read_text()))
    policy = json.loads(_git_show(root, base, "data/source-retirement-cleanup.json", optional=True) or "{}")
    custom = json.loads(_git_show(root, base, "data/custom-retirements.json", optional=True) or "{}")
    approval = list(policy.get("retirements", [])) + [r for r in custom.get("slugs", []) if isinstance(r,dict) and r.get("action") == "purge"]
    host_redirects = _host_redirects((root / "_redirects").read_text())
    old_rows = _by_slug(archive)
    new_rows = _by_slug(new_archive)
    approval += _editor_archive_retirements(root, base, old_rows, new_rows, new, host_redirects)
    issues = violations(archive, new_archive, prior, new, approval)
    approvals = {p.get("slug"): p for p in approval}
    changed = subprocess.check_output(["git", "-C", str(root), "diff", "--name-only", base, "--", "articles"], text=True).splitlines()
    changed_paths = set(changed)
    base_host = _host_redirects(_git_show(root, base, "_redirects"))
    before_stubs, after_stubs = {}, {}
    for source in prior:
        path = f"articles/{source}.html"
        if path not in changed_paths and (root / path).is_file():
            continue
        before_stubs[source] = _stub_target(_git_show(root, base, path, optional=True))
        current_path = root / path
        after_stubs[source] = _stub_target(current_path.read_text(encoding="utf-8", errors="ignore") if current_path.is_file() else "")
    issues.extend(alias_surface_violations(prior, base_host, host_redirects, before_stubs, after_stubs, approvals))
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
    # A historical live article may already be missing from the archive. It
    # still owns its public URL, independently of all mutable index records.
    for path in changed_paths:
        if not path.startswith("articles/") or not path.endswith(".html"):
            continue
        slug = path.removeprefix("articles/").removesuffix(".html")
        if slug in old_rows or slug in prior or slug in approvals:
            continue
        old = _git_show(root, base, path, optional=True)
        new_path = root / path
        new_page = new_path.read_text(encoding="utf-8", errors="ignore") if new_path.is_file() else ""
        issue = _orphan_page_violation(path, old, new_page)
        if issue:
            issues.append(issue)
    if any(r.get("followup_publication_receipt") for r in archive + new_archive if isinstance(r, dict)):
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from scripts.live_followup_publication import transition_violations
        issues.extend(transition_violations(
            root, archive, new_archive, lambda path: _git_show(root, base, path, optional=True),
            approved_retirements={slug for slug, row in approvals.items()
                                  if row.get("action") in {"retire", "retire_corrected_record", "purge", "canonical_redirect"}}))
    if issues:
        raise RuntimeError("PUBLICATION OWNERSHIP GATE BLOCKED AUTOMATION:\n" + "\n".join(dict.fromkeys(issues)))
    print(f"Published-permalink ownership verified against {base}: {len(old_rows)} prior articles, {len(prior)} prior redirects")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    args = parser.parse_args()
    verify(args.root.resolve(), args.base)
