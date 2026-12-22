"""Read-only shadow trial for standalone publication of validated material updates.

The generator still writes its ordinary canonical update. This utility compares
the committed pre-run archive with the generated archive and copies the exact
validated before/after article pages into a Actions artifact for review.
It never changes archive.json, articles, feeds, redirects or the registry.
"""
import argparse
import json
import re
import subprocess
from pathlib import Path

# Restrict the initial trial to discrete, headline-worthy events. An arrest
# already reported in the baseline does not make another arrest headline eligible.
MILESTONES = {
    "arrest": r"\b(?:arrested|captured|apprehended|taken into custody)\b",
    "bond": r"\b(?:bond|bail)\s+(?:set|denied|revoked|reduced|increased)\b|\b(?:held|ordered held)\s+on\s+(?:a\s+)?\$",
    "charge": r"\b(?:indicted|new charges?|additional charges?|charged with)\b",
    "conviction": r"\b(?:convicted|found guilty|acquitted|pleads? guilty|pleaded guilty)\b",
    "sentencing": r"\b(?:sentenced|sentence imposed|gets? (?:life|\d+ years?) in prison)\b",
    "approval": r"\b(?:approves?|approved|grants? final approval|wins? final approval|gets? final approval)\b",
    "construction": r"\b(?:breaks? ground|groundbreaking|construction begins|construction starts)\b",
    "opening": r"\b(?:opens? to the public|officially opens?|grand opening)\b",
}
SAFETY = re.compile(r"\b(?:missing (?:person|child|girl|boy|man|woman)|amber alert|silver alert|evacuation|weather alert|boil water|found safe)\b", re.I)
NEGATED = re.compile(r"\b(?:not|never|could|might|may|expected to|seeks? to|proposed|considers?)\b", re.I)
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]*$")


def milestones(headline):
    return {name for name, pattern in MILESTONES.items() if re.search(pattern, headline, re.I)}


def candidate(update, before, after):
    """Classify only a successfully applied, source-grounded update for review."""
    old = str(before.get("headline") or "")
    new = str(after.get("headline") or "")
    if not old or not new or old == new or new != update.get("updated_headline"):
        return []
    if update.get("phase") != "forward_publication" or not update.get("novel_facts"):
        return []
    if not before.get("slug") or before.get("slug") != after.get("slug"):
        return []
    if before.get("is_weather_alert") or after.get("is_weather_alert") or SAFETY.search(old + " " + new):
        return []
    if NEGATED.search(new):
        return []
    return sorted(milestones(new) - milestones(old))


def git_text(repo, revision, relpath):
    return subprocess.check_output(
        ["git", "-C", str(repo), "show", f"{revision}:{relpath}"], text=True
    )


def run(repo, out, baseline="HEAD"):
    repo, out = Path(repo).resolve(), Path(out).resolve()
    # Protect against accidentally writing into the site tree.
    if out == repo or repo in out.parents:
        raise ValueError("Trial output must be outside the repository")
    old = {row["slug"]: row for row in json.loads(git_text(repo, baseline, "archive.json")) if row.get("slug")}
    current = {row["slug"]: row for row in json.loads((repo / "archive.json").read_text()) if row.get("slug")}
    gate = json.loads((repo / "data/semantic-publication-gate.json").read_text())
    out.mkdir(parents=True, exist_ok=True)
    result = {"mode": "shadow", "publication_changed": False, "generated_at": gate.get("generated_at"), "candidates": [], "skipped": []}
    seen = set()
    for update in gate.get("material_updates", []):
        slug = str(update.get("target_slug") or "")
        if not SLUG.fullmatch(slug) or slug in seen or slug not in old or slug not in current:
            continue
        stages = candidate(update, old[slug], current[slug])
        if not stages:
            continue
        path = f"articles/{slug}.html"
        try:
            prior_html = git_text(repo, baseline, path)
            merged_html = (repo / path).read_text(encoding="utf-8")
        except (OSError, subprocess.CalledProcessError):
            result["skipped"].append({"slug": slug, "reason": "missing_before_or_after_page"})
            continue
        if prior_html == merged_html or not merged_html.strip():
            continue
        seen.add(slug)
        folder = out / slug
        folder.mkdir(exist_ok=True)
        # The exact existing composition is retained. Do not generate new copy.
        (folder / "original.html").write_text(prior_html, encoding="utf-8")
        (folder / "composed-followup-preview.html").write_text(merged_html, encoding="utf-8")
        result["candidates"].append({
            "original_slug": slug,
            "original_headline": old[slug]["headline"],
            "followup_headline": current[slug]["headline"],
            "milestones": stages,
            "novel_facts": update["novel_facts"],
            "review_required": True,
            "original_preview": f"{slug}/original.html",
            "followup_preview": f"{slug}/composed-followup-preview.html",
        })
    (out / "report.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"Follow-up shadow trial: {len(result['candidates'])} candidate(s); no publication changes.")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", default=".")
    parser.add_argument("--out", required=True)
    parser.add_argument("--baseline", default="HEAD")
    args = parser.parse_args()
    run(args.repo, args.out, args.baseline)
