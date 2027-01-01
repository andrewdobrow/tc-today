"""Exercise the real standalone edition transaction on historical snapshots.

This workflow produces isolated, non-deployable artifacts only. Run no AI calls:
the already measured historical editorial outcomes are fixed test fixtures.
Never use these historical decisions as live article-publication instructions.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bs4 import BeautifulSoup
from scripts.followup_publishing_trial import HISTORICAL_CASES, article_text, eligibility, git_text
from tct_engine.followup_publication import (
    FollowupRejected, apply_prepared_followup, edition_candidate, edition_family_slugs, normalized_text,
    prepare_followup, source_identity, valid_edition,
)

# These are explicit TEST verdicts for the three previously calibrated cases.
# Confidence and index values below are synthetic fixture inputs, not provider
# measurement or replay of the actual confidence scores.
EXPECTED = {
    "solar-farm-identification": "update_existing",
    "second-infant-death-case-arrest": "new_article",
    "fatal-port-st-lucie-crash-arrest": "new_article",
}


def read_case(repo, commit, slug):
    baseline = subprocess.check_output(
        ["git", "-C", str(repo), "rev-parse", commit + "^1"], text=True).strip()
    before = json.loads(git_text(repo, baseline, "archive.json"))
    after = json.loads(git_text(repo, commit, "archive.json"))
    old = [r for r in before if r.get("slug") == slug]
    new = [r for r in after if r.get("slug") == slug]
    gate = json.loads(git_text(repo, commit, "data/semantic-publication-gate.json"))
    receipts = [r for r in gate.get("material_updates", []) if r.get("target_slug") == slug]
    if len(old) != 1 or len(new) != 1 or len(receipts) != 1:
        raise ValueError("Ambiguous historical archive or receipt")
    old, new, receipt = old[0], new[0], receipts[0]
    if eligibility(receipt, old, new) is not None:
        raise ValueError("Historical receipt no longer meets calibration contract")
    old_html = git_text(repo, baseline, f"articles/{slug}.html")
    new_html = git_text(repo, commit, f"articles/{slug}.html")
    for row, html in ((old, old_html), (new, new_html)):
        heading = BeautifulSoup(html, "html.parser").select_one("h1.article-headline")
        if heading is None or normalized_text(heading.get_text()) != normalized_text(row["headline"]):
            raise ValueError("Archive headline differs from committed HTML")
    # Older composition receipts predating #241 lack source_url. Bind from
    # the same committed archive's explicit material-update source trail,
    # not from a guessed search, URL title, or the present working archive.
    source = source_identity(receipt.get("source_url"))
    latest = source_identity(new.get("latest_source_url"))
    if not source:
        matches = {source_identity(r.get("source_url")) for r in (new.get("source_history") or [])
                   if isinstance(r, dict) and r.get("role") == "material_update"
                   and normalized_text(r.get("source_headline")) == normalized_text(receipt.get("source_headline"))}
        matches.discard("")
        if len(matches) == 1 and latest in matches:
            source = latest
        elif latest and normalized_text(new.get("latest_source_headline")) == normalized_text(receipt.get("source_headline")):
            # Committed writer's explicit latest-source receipt is itself
            # target-bound; never use the original source as a replacement.
            source = latest
    if not source or (latest and source != latest):
        raise ValueError("Committed forward receipt has no exact update source")
    receipt = dict(receipt, source_url=source)
    body = article_text(new_html)
    # Use the exact rendered paragraphs, retaining paragraph breaks. Refuse a
    # non-paragraph layout if it cannot reproduce the entire approved body.
    soup = BeautifulSoup(new_html, "html.parser")
    article = soup.select_one(".article-body")
    for node in article.select("aside, script, style, nav, figure, .tct-related-inline, .tct-article-reader-support, [data-tct-recirculation], [data-ad]"):
        node.decompose()
    paragraphs = "\n\n".join(p.get_text(" ", strip=True) for p in article.find_all(["p", "blockquote", "h2", "h3"]) if p.get_text(strip=True))
    if normalized_text(paragraphs) != normalized_text(body):
        raise ValueError("Historical copy is not unambiguously paragraph-renderable")
    composed = dict(new, body=paragraphs, source_url=source)
    return before, old, composed, receipt, old_html, new_html, baseline


def assert_page(html, slug, headline):
    soup = BeautifulSoup(html, "html.parser")
    h1 = soup.select_one("h1.article-headline")
    canonical = soup.select_one('link[rel="canonical"]')
    url = f"https://treasurecoast.today/articles/{slug}.html"
    if not h1 or normalized_text(h1.get_text()) != normalized_text(headline) or not canonical or canonical.get("href") != url:
        raise ValueError("New page headline or canonical identity mismatch")
    if soup.select_one('meta[http-equiv="refresh"]'):
        raise ValueError("Publication is a redirect, not an article")


def run(repo, out):
    repo, out = Path(repo).resolve(), Path(out).resolve()
    if out == repo or repo in out.parents or out.exists():
        raise ValueError("Use a new staging directory outside the repository")
    # No provider, cloud storage, deployment, or production secrets are used.
    os.environ["TCT_ARTICLE_IMAGE_MODE"] = "external"
    os.environ["TCT_LLM_PROVIDER"] = "anthropic"
    os.environ.pop("ANTHROPIC_API_KEY", None)
    os.environ.pop("OPENAI_API_KEY", None)
    from scripts import generate as g
    from scripts.verify_automatic_publication_transition import violations
    from scripts.live_followup_publication import prepare_forward_edition, verify_forward_edition_receipts
    from tct_engine.top_news_app_feed import build_top_news_app_feed
    out.mkdir()
    findings = []
    original_root = g.OUTPUT_DIR
    try:
        for label, commit, slug in HISTORICAL_CASES:
            before, parent, composed, report, old_html, new_html, baseline = read_case(repo, commit, slug)
            expected = EXPECTED[label]
            fixture = {"action": expected, "status": "evaluated", "confidence": .99, "novel_fact_indices": [1]}
            previous_body, composed_body = article_text(old_html), article_text(new_html)
            # A simulated NEW publication time is deliberately not backdated.
            # These URLs exist only in the artifact, never on the public website.
            clock = datetime.now(timezone.utc)
            root = out / label
            root.mkdir()
            (root / "articles").mkdir()
            (root / "data").mkdir()
            candidate = g._generated_custom_publication_slug({}, g._today_eastern_iso(clock), composed["headline"])
            candidate = g._allocate_new_publication_slug(candidate, before, repo)
            # Reject even a committed orphan or alias not listed in archive.json.
            existing_path = subprocess.run(["git", "-C", str(repo), "cat-file", "-e",
                                            f"{baseline}:articles/{candidate}.html"], capture_output=True)
            if existing_path.returncode == 0:
                raise ValueError("Standalone permalink collides with committed HTML")
            args = dict(archive=before, parent_slug=slug, composed=composed, receipt=report, verdict=fixture,
                        previous_body=previous_body, composed_body=composed_body, slug=candidate,
                        published_at=clock, context_passed=True, target_authorized=True, publishable=True)
            if expected != "new_article":
                try:
                    prepare_followup(**args)
                except FollowupRejected as exc:
                    if str(exc) != "no_high_confidence_distinct_development":
                        raise
                else:
                    raise AssertionError("Ordinary update acquired a new URL")
                findings.append({"case": label, "status": "passed", "result": "no_new_edition"})
                continue
            g.OUTPUT_DIR = root
            prior_bytes = json.dumps(before, sort_keys=True)
            parent_path = root / "articles" / (slug + ".html")
            parent_path.write_text(old_html, encoding="utf-8")
            # Same renderer as the live archive writer. No edited copy or
            # metadata string replacement of the historical article page.
            class FixtureDesk:
                def review(self, *args):
                    return fixture

            row, page, result = prepare_forward_edition(
                archive=before, parent=parent, hero=composed, receipt=report, prior_html=old_html,
                committed_html=old_html, committed_parent=parent, draft_html=new_html, slug=candidate,
                published_at=clock, desk=FixtureDesk(),
                render=lambda row, original: g.render_article_page(row, row["category_label"], row["category_key"],
                                                                    row["date"], row["slug"], related=[original]),
                context_passed=True, target_authorized=True, publishable=True)
            if row is None:
                raise AssertionError(f"Forward writer did not prepare the isolated edition: {result}")
            assert_page(page, row["slug"], row["headline"])
            combined = apply_prepared_followup(before, row, current_parent_body=article_text(parent_path.read_text()),
                                               rendered_body=article_text(page))
            if json.dumps(before, sort_keys=True) != prior_bytes or combined[:-1] != before:
                raise AssertionError("Existing archive mutated")
            if parent_path.read_text(encoding="utf-8") != old_html:
                raise AssertionError("Original HTML was overwritten")
            (root / "articles" / (row["slug"] + ".html")).write_text(page, encoding="utf-8")
            verify_forward_edition_receipts(root, [{
                "new_slug": row["slug"], "target_slug": slug, "source_url": row["source_url"],
                "updated_headline": row["headline"], "transaction_id": row["followup_publication_receipt"]["transaction_id"],
            }], combined)
            if violations(before, combined, {}, {}):
                raise AssertionError("Existing ownership contract failed")
            try:
                apply_prepared_followup(combined, row, current_parent_body=previous_body, rendered_body=article_text(page))
            except FollowupRejected:
                pass
            else:
                raise AssertionError("Exact replay was accepted")
            if not valid_edition(row) or not {slug, row["slug"]} <= edition_family_slugs({r["slug"]: r for r in combined}):
                raise AssertionError("Missing publication relationship")
            if edition_candidate(combined, row["editorial_story_id"], row["source_url"])["slug"] != row["slug"]:
                raise AssertionError("Exact source replay would not retrieve its own edition")
            if edition_candidate(combined, row["editorial_story_id"])["slug"] != row["slug"]:
                raise AssertionError("Later development would retrieve a stale edition")
            if f"/articles/{slug}.html" not in page:
                raise AssertionError("Follow-up has no original-coverage link")
            # Exercise the same projection functions on the two real article
            # records. This is a deliberately small nonproduction fixture,
            # not a full site run or a substitute for CMS round-trip tests.
            pair = [copy.deepcopy(parent), copy.deepcopy(row)]
            (root / "archive.json").write_text(json.dumps(pair, indent=2), encoding="utf-8")
            context = g._build_final_canonical_surface_context(pair, root, redirect_map={})
            for entry in pair:
                identity = g._final_canonical_surface_identity(entry, f"https://treasurecoast.today/articles/{entry['slug']}.html", context)
                if identity["canonical_slug"] != entry["slug"]:
                    raise AssertionError("Final surface remapped an independent publication")
            for file, content in (
                ("archive.html", g.render_archive_page(pair)),
                ("sitemap.xml", g.update_sitemap(pair)),
                ("feed.xml", g.render_rss_feed([], {})),
            ):
                for entry in pair:
                    if f"/articles/{entry['slug']}.html" not in content:
                        raise AssertionError(f"{file} lost a publication")
                (root / file).write_text(content, encoding="utf-8")
            news_sitemap = g.update_news_sitemap(pair)
            if f"/articles/{row['slug']}.html" not in news_sitemap:
                raise AssertionError("News sitemap lost new publication")
            (root / "news-sitemap.xml").write_text(news_sitemap, encoding="utf-8")
            app = build_top_news_app_feed(hero_slug=row["slug"], top_story_slugs=[slug], homepage_other_slugs=[],
                                             archive=pair, now=clock)
            app_json = json.dumps(app, indent=2)
            if not all(entry["slug"] in app_json for entry in pair):
                raise AssertionError("App feed lost a publication")
            (root / "app-preview.json").write_text(app_json, encoding="utf-8")
            # The normal RSS metadata synchronizer may change social metadata,
            # but the predecessor's editorial body and canonical remain intact.
            assert_page(parent_path.read_text(encoding="utf-8"), slug, parent["headline"])
            if normalized_text(article_text(parent_path.read_text(encoding="utf-8"))) != normalized_text(previous_body):
                raise AssertionError("Existing editorial copy changed")
            findings.append({"case": label, "status": "passed", "result": "standalone_preview",
                             "parent_slug": slug, "new_slug": row["slug"], "checks": [
                                 "distinct_permalink_and_publication_id", "unchanged_parent_editorial_copy",
                                 "source_replay_rejected", "archive_rss_sitemaps_app_projection", "canonical_surface_identity"]})
            print(f"PASS: {label} -> {row['slug']}")
    finally:
        g.OUTPUT_DIR = original_root
    result = {"mode": "isolated_staging_transaction", "publication_changed": False, "model_calls": 0,
              "fixture_verdicts": True, "cases": findings}
    (out / "staging-report.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--repo", default=".")
    p.add_argument("--out", required=True)
    args = p.parse_args()
    run(args.repo, args.out)
