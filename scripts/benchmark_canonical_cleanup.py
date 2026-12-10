"""Read-only production-archive benchmark for canonical cleanup.

Run against the exact same input files and compare output digests across code
revisions. No publisher calls, API credentials, commits or deployment.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def benchmark(root: Path):
    root = root.resolve()
    sys.path.insert(0, str(root))
    os.chdir(root)
    os.environ["ANTHROPIC_API_KEY"] = "offline-test-key"
    os.environ.pop("OPENAI_API_KEY", None)
    from scripts import generate

    archive = json.loads((root / "archive.json").read_text(encoding="utf-8"))
    archive_digest = digest(archive)
    results = []
    with tempfile.TemporaryDirectory(prefix="tct-canonical-benchmark-") as directory:
        scratch = Path(directory)
        shutil.copytree(root / "articles", scratch / "articles")
        shutil.copytree(root / "data", scratch / "data")
        shutil.copy2(root / "archive.json", scratch / "archive.json")
        generate.OUTPUT_DIR = scratch
        if hasattr(generate, "_archive_article_body_for_version"):
            generate._archive_article_body_for_version.cache_clear()
        # Existing cleanup is deterministic. Deny network access rather than
        # risk an API request if this function ever gains a network dependency.
        from unittest.mock import patch
        with patch("socket.socket.connect", side_effect=RuntimeError("Network disabled in benchmark")), \
             patch("socket.create_connection", side_effect=RuntimeError("Network disabled in benchmark")):
            for number in (1, 2):
                start = time.perf_counter()
                archive, redirects = generate.apply_canonical_story_cleanup(
                    archive, scratch / "articles", scratch
                )
                elapsed = time.perf_counter() - start
                pages = {
                    record["source_slug"]: hashlib.sha256(
                        (scratch / "articles" / (record["source_slug"] + ".html")).read_bytes()
                    ).hexdigest()
                    for record in redirects
                }
                results.append({
                    "pass": number, "elapsed_seconds": round(elapsed, 3),
                    "archive_rows": len(archive), "redirects": len(redirects),
                    "archive_digest": digest(archive),
                    "redirect_digest": digest(redirects),
                    "redirect_pages_digest": digest(pages),
                })
                print(json.dumps(results[-1]), flush=True)
    return {"input_archive_digest": archive_digest, "passes": results}


def compare(baseline: Path, optimized: Path):
    old = json.loads(baseline.read_text())
    new = json.loads(optimized.read_text())
    assert old["input_archive_digest"] == new["input_archive_digest"], "Archive inputs differ"
    assert len(old["passes"]) == len(new["passes"]) == 2
    keys = ("pass", "archive_rows", "redirects", "archive_digest",
            "redirect_digest", "redirect_pages_digest")
    for a, b in zip(old["passes"], new["passes"]):
        for key in keys:
            assert a[key] == b[key], f"Canonical output differs: pass {a['pass']}, {key}"
    old_time = sum(p["elapsed_seconds"] for p in old["passes"])
    new_time = sum(p["elapsed_seconds"] for p in new["passes"])
    print(f"Exact output equivalence verified. Baseline: {old_time:.1f}s; optimized: {new_time:.1f}s; saved: {old_time-new_time:.1f}s.")
    if new_time >= old_time:
        raise SystemExit("Optimization did not improve measured archive runtime.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path)
    parser.add_argument("--compare", nargs=2, type=Path)
    args = parser.parse_args()
    if args.compare:
        compare(*args.compare)
    else:
        if not args.output:
            parser.error("--output required")
        args.output.resolve().write_text(json.dumps(benchmark(args.root), indent=2))
