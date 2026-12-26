"""Cloudflare staging canary; never deploys newsroom or production data.

Run only from the reviewed newsroom branch in the private Codespace.
A canary exercises the same Worker/static-asset boundary without publishing
article files. The real release adapter is intentionally a separate gate.
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

ACCOUNT = "e6214ab9ff29c462865aee1e4bd8116e"
WORKER = "tct-newsroom-staging"
HOST = WORKER + ".anjrued123.workers.dev"
ACCESS_HOST = "blue-cake-8262.cloudflareaccess.com"
CANARY = "/tct-staging-canary.json"
WRANGLER = ["npx", "--yes", "wrangler@4.135.0"]
MAX_FILES = 20_000
MAX_FILE = 25 * 1024**2

def require_access():
    """No cookies, tokens, redirects followed or sensitive response logging."""
    for path in ("/", CANARY, "/articles/access-check.html"):
        conn = http.client.HTTPSConnection(HOST, timeout=20)
        try:
            conn.request("GET", path, headers={"Cache-Control": "no-cache"})
            response = conn.getresponse()
            location = urlsplit(response.getheader("Location", ""))
            if (response.status not in (302, 303, 307, 308)
                    or location.scheme != "https" or location.hostname != ACCESS_HOST
                    or location.port not in (None, 443)
                    or location.username is not None or location.password is not None
                    or location.path != "/cdn-cgi/access/login/" + HOST):
                raise ValueError(f"Unauthenticated Access check failed on {path}: HTTP {response.status}")
        finally:
            conn.close()

def check_artifact(workspace):
    """Verify the reviewed artifact, not the checkout or a guessed directory."""
    from hosted_staging import receipt
    from public_artifact import verify
    root, reviewed, _ = receipt(workspace, verify_bytes=False)
    manifest = verify(root / "source", root / "bundle")
    if manifest["fingerprint"] != reviewed["artifact_fingerprint"]:
        raise ValueError("Prepared artifact fingerprint changed")
    oversized = [e["path"] for e in manifest["files"] if e["size"] > MAX_FILE]
    if manifest["file_count"] > MAX_FILES or oversized:
        raise ValueError(f"Artifact exceeds Free Worker limits: {manifest['file_count']} files; "
                         f"{len(oversized)} exceed 25 MiB")
    return {"artifact_fingerprint": manifest["fingerprint"],
            "file_count": manifest["file_count"], "total_bytes": manifest["total_bytes"],
            "within_free_static_asset_limits": True}

def config():
    return {
        "name": WORKER, "account_id": ACCOUNT,
        "main": "worker.js", "compatibility_date": "2026-12-24",
        "workers_dev": True, "preview_urls": False,
        "assets": {"directory": "./assets", "binding": "ASSETS",
                   "run_worker_first": True, "html_handling": "none",
                   "not_found_handling": "none"},
    }

WORKER_CODE = """export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const headers = {
      "Cache-Control": "private, no-store",
      "X-Robots-Tag": "noindex, nofollow, noarchive",
      "X-Content-Type-Options": "nosniff",
      "Referrer-Policy": "no-referrer",
      "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    };
    if (url.hostname !== "tct-newsroom-staging.anjrued123.workers.dev")
      return new Response(null, {status: 403, headers});
    if (request.method !== "GET" && request.method !== "HEAD")
      return new Response(null, {status: 405, headers});
    if (url.pathname !== "/" && url.pathname !== "/tct-staging-canary.json")
      return new Response(null, {status: 404, headers});
    const target = new URL("/tct-staging-canary.json", url);
    const asset = await env.ASSETS.fetch(new Request(target, {method: request.method}));
    return new Response(asset.body, {status: asset.status, headers: {
      ...headers, "Content-Type": "application/json; charset=utf-8",
    }});
  }
};
"""

def prepare_canary(directory):
    directory = Path(directory)
    (directory / "assets").mkdir()
    (directory / "assets" / CANARY.lstrip("/")).write_text(
        '{"mode":"private-cloudflare-canary","production_enabled":false}\n', encoding="utf-8")
    (directory / "worker.js").write_text(WORKER_CODE, encoding="utf-8")
    (directory / "wrangler.json").write_text(json.dumps(config(), indent=2) + "\n", encoding="utf-8")

def deploy_canary():
    if not os.environ.get("CLOUDFLARE_API_TOKEN"):
        raise ValueError("Provide the short-lived staging deployment token securely in the environment")
    if os.environ.get("CLOUDFLARE_ACCOUNT_ID", ACCOUNT) != ACCOUNT:
        raise ValueError("Refusing a different Cloudflare account")
    require_access()
    # Never discover configuration from the real repository. The temporary
    # owner-only directory contains no TCT artifacts or credentials.
    with tempfile.TemporaryDirectory(prefix="tct-cloudflare-canary-") as directory:
        prepare_canary(directory)
        env = {k: os.environ[k] for k in ("PATH", "HOME", "USER", "LOGNAME", "LANG", "TERM", "TMPDIR") if k in os.environ}
        env.update(CLOUDFLARE_ACCOUNT_ID=ACCOUNT,
                   CLOUDFLARE_API_TOKEN=os.environ["CLOUDFLARE_API_TOKEN"],
                   WRANGLER_SEND_METRICS="false")
        cmd = WRANGLER + ["deploy", "--config", "wrangler.json"]
        subprocess.run(cmd + ["--dry-run"], cwd=directory, env=env, check=True)
        subprocess.run(cmd, cwd=directory, env=env, check=True)
    require_access()
    print("TCT_CLOUDFLARE_CANARY " + json.dumps({
        "url": "https://" + HOST, "unauthenticated_access": "blocked-before-and-after",
        "mode": "canary-only", "production_enabled": False,
    }, sort_keys=True))

def main():
    p = argparse.ArgumentParser(description=__doc__)
    commands = p.add_subparsers(dest="command", required=True)
    commands.add_parser("check-access")
    check = commands.add_parser("check-artifact")
    check.add_argument("--workspace", type=Path, required=True)
    deploy = commands.add_parser("deploy-canary")
    deploy.add_argument("--confirm-worker", required=True, choices=[WORKER])
    a = p.parse_args()
    try:
        if a.command == "check-access":
            require_access()
            print("TCT_CLOUDFLARE_ACCESS verified unauthenticated gate")
        elif a.command == "check-artifact":
            print("TCT_CLOUDFLARE_LIMITS " + json.dumps(check_artifact(a.workspace), sort_keys=True))
        else:
            deploy_canary()
    except (OSError, ValueError, subprocess.CalledProcessError, http.client.HTTPException) as exc:
        print(f"Cloudflare staging check stopped: {exc}", file=sys.stderr)
        return 1
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
