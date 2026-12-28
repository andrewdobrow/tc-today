"""Read-only diagnostic for a saved copy-only draft in private hosted staging.

Uses the exact frozen editor and a disposable private catalog. Does
not approve, publish, upload, change the staging generation, or write drafts.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys

from hosted_staging import (DEFAULT_WORKSPACE, receipt, read_private, private_dir,
                            isolated_project, safe_env)
from remote.staging_controls import STAGING_REF, validate_config
import json

CHECK = r"""
from contextlib import closing
import getpass
import json
from pathlib import Path
import sys
import tempfile
import traceback

w, slug = Path(sys.argv[1]), sys.argv[2]
source = w / "source"
runtime = w / "runtime"
sys.path.insert(0, str(source / "newsroom"))
import shared_editor as editor
from shared_media import referenced

receipt = json.loads((w / "receipt.json").read_text())
config = json.loads((w / "backend.json").read_text())
if (config.get("project_ref") != "utnmiraoegzopctpzxdg"
    or config.get("url") != "https://utnmiraoegzopctpzxdg.supabase.co"
    or receipt.get("production_enabled") is not False):
    raise SystemExit("Wrong staging project")
key = (w / "editor.key").read_text()
auth = editor.Auth(config["url"], config["public_key"], key, receipt["generation"])
email = input("Staging CMS email: ").strip()
password = getpass.getpass("Staging CMS password: ")
token, _, access = auth.login(email, password)
del password
if access.get("role") != "publisher" or access.get("actor") != config["operator_id"]:
    raise SystemExit("Staging publisher sign-in is required")
backend = auth.backend(token)
record = backend.read(slug)
if not record:
    raise SystemExit("No saved draft exists for this route")
if any(isinstance(ref, str) and ref.startswith("tct-media:")
       for ref in referenced(record["payload"])):
    raise SystemExit("Only a draft with no private image changes is eligible for this check")
try:
    with tempfile.TemporaryDirectory(prefix="review-diagnostic-", dir=runtime) as tmp:
        # An old server may have left its catalog behind. Build our own
        # temporary catalog from the exact frozen source instead of selecting
        # or changing any server's private state.
        print("Building the private diagnostic catalog...", flush=True)
        catalog = editor.Catalog(source, Path(tmp) / "catalog.sqlite3")
        with closing(editor.ui.connect(catalog.path)) as db:
            editor.ui.import_archive(db, source)
        print("Validating the exact saved draft...", flush=True)
        review, manifest, _ = editor.prepare_review(
            catalog, backend, w / "audit.sqlite3", slug, record["revision"], Path(tmp))
        print("TCT_REVIEW_CHECK_OK", json.dumps({"revision": record["revision"],
              "changed_files": len(manifest["files"]), "needs_delivery": review.needs_delivery}))
except Exception as error:
    frames = traceback.extract_tb(error.__traceback__)
    locations = " > ".join(f"{Path(frame.filename).name}:{frame.lineno}:{frame.name}"
                           for frame in frames[-12:])
    # Only known validation exception classes; credentials and raw response
    # bodies must not be printed. Frame identities are enough for diagnosis.
    print("TCT_REVIEW_CHECK_FAILED", type(error).__name__, locations, file=sys.stderr)
    if isinstance(error, (editor.PolicyError, editor.RemoteError)):
        print("TCT_REVIEW_CHECK_REASON", str(error), file=sys.stderr)
    raise SystemExit(1)
"""


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--workspace", type=Path, default=DEFAULT_WORKSPACE)
    p.add_argument("--slug", required=True)
    a = p.parse_args()
    w, _, _ = receipt(a.workspace, verify_bytes=False)
    config = json.loads(read_private(w / "backend.json"))
    validate_config(config)
    if isolated_project(config["url"], config["public_key"], w / "source") != STAGING_REF:
        raise SystemExit("Wrong staging project")
    private_dir(w / "runtime")
    if not sys.stdin.isatty():
        raise SystemExit("Use an interactive Codespace terminal")
    # Match the running Codespaces editor interpreter, including its installed
    # user-site dependencies. safe_env removes PYTHONPATH and credentials;
    # the child places the immutable newsroom package first on sys.path.
    return subprocess.run([sys.executable, "-B", "-c", CHECK, str(w), a.slug],
                          cwd=w / "source", env=safe_env()).returncode


if __name__ == "__main__":
    raise SystemExit(main())
