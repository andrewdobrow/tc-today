"""Deploy a read-only, Access-protected TCT snapshot to the isolated Worker.

No production Git, database, DNS, CDN writes or publishing credentials.
The hosted staging receipt and exact public artifact are verified before copy.
Only the staging Worker can be changed; the prior version is a rollback target.
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

from cloudflare_staging import (ACCOUNT, ACCESS_HOST, HOST, WORKER, WRANGLER,
                                MAX_FILES, MAX_FILE, config, prepare_canary)
from hosted_staging import receipt
from public_artifact import verify, digest_file, allowed

EXCLUDED = frozenset({
    "CNAME", "_redirects", "robots.txt", "ads.txt", "app-ads.txt",
    "membership-config.js", "membership.js", "member-ad-gate.js",
})
RELEASE_PATH = "_tct/release.json"
UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z")
ACCESS_PATHS = ("/", "/archive.json", "/feed.xml", "/data/top-news-app-feed.json",
                "/articles/access-check.html", "/membership-config.js", "/" + RELEASE_PATH)
ROBOTS = b"User-agent: *\nDisallow: /\n"
WORKER_SOURCE = r"""const HOST = "tct-newsroom-staging.anjrued123.workers.dev";
const LIVE = new Set(["treasurecoast.today", "www.treasurecoast.today"]);
const OMIT = new Set(["/membership-config.js", "/membership.js", "/member-ad-gate.js",
  "/CNAME", "/_redirects", "/ads.txt", "/app-ads.txt"]);
const HEADERS = {
  "Cache-Control": "private, no-store",
  "X-Robots-Tag": "noindex, nofollow, noarchive",
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "no-referrer",
  "Cross-Origin-Resource-Policy": "same-origin",
  "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
  "Content-Security-Policy": "default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; img-src 'self' data: https://images.treasurecoast.today; connect-src 'self'; form-action 'self'; base-uri 'none'; object-src 'none'; frame-src 'none'; frame-ancestors 'none'; worker-src 'none'; media-src 'self'",
};
const MORNING_BRIEF_PREVIEW = `<div class="formkit-form tct-staging-morning-brief" role="group" aria-label="Treasure Coast Morning Brief signup preview" style="box-sizing:border-box;padding:clamp(18px,3vw,30px);background:#f1f7f3;color:#143d2e;text-align:center;">
  <h2 style="margin:0 0 8px;font:650 clamp(21px,2.7vw,29px)/1.2 Georgia,serif;letter-spacing:-.02em;color:#143d2e;">The Treasure Coast Morning Brief</h2>
  <p style="margin:0 0 16px;font:400 14px/1.5 'DM Sans',sans-serif;color:#334c41;">Get the day's top local stories delivered to your inbox.</p>
  <div style="display:flex;flex-wrap:wrap;gap:10px;max-width:540px;margin:0 auto;align-items:stretch;">
    <input type="email" placeholder="Email address" aria-label="Email address (preview only)" disabled style="flex:1 1 210px;min-width:0;width:100%;box-sizing:border-box;min-height:46px;padding:10px 14px;border:1px solid #b8c9bf;border-radius:6px;background:white;color:#334c41;font:400 14px/1.3 'DM Sans',sans-serif;opacity:1;">
    <button type="button" disabled style="flex:1 0 125px;min-height:46px;padding:10px 18px;border:0;border-radius:6px;background:#174f3d;color:white;font:700 14px/1.3 'DM Sans',sans-serif;opacity:1;cursor:default;">Subscribe</button>
  </div>
  <small style="display:block;margin-top:10px;font:500 11px/1.4 'DM Sans',sans-serif;color:#4c685b;">Staging preview only · Signup disabled</small>
</div>`;
const STAGING_GUARD = `<script>(function(){
  function safe(value) {
    try {
      var u = new URL(value, location.href);
      if (!/^https?:$/.test(u.protocol)) return null;
      if (u.pathname.startsWith('//')) return null;
      if (u.hostname === 'treasurecoast.today' || u.hostname === 'www.treasurecoast.today')
        return u.pathname + u.search + u.hash;
      if (u.origin === location.origin) return u.pathname + u.search + u.hash;
    } catch (_) {}
    return null;
  }
  function intercept(e) {
    var a = e.target.closest && e.target.closest('a[href],area[href]');
    if (!a) return;
    var href = a.getAttribute('href'), mapped = safe(href);
    if (!mapped) { e.preventDefault(); e.stopImmediatePropagation(); return; }
    if (!href.startsWith('#')) a.setAttribute('href', mapped);
  }
  document.addEventListener('click', intercept, true);
  document.addEventListener('auxclick', intercept, true);
  document.addEventListener('submit', function(e) {
    var form = e.target, action = safe(form.action);
    if (form.method.toLowerCase() !== 'get' || !action || action.split('?')[0] !== '/search.html') {
      e.preventDefault(); e.stopImmediatePropagation();
    }
  }, true);
  var originalOpen = window.open;
  window.open = function(url, ...args) {
    var mapped = safe(url);
    return mapped ? originalOpen.call(window, mapped, ...args) : null;
  };
})();</script>`;
function parse(value, base) {
  try { return new URL(value, base); } catch (_) { return null; }
}
function relative(u) { return u.pathname.startsWith("//") ? null : u.pathname + u.search + u.hash; }
function mapping(value, base) {
  const u = parse(value, base);
  if (!u || !["https:", "http:"].includes(u.protocol)) return null;
  if (LIVE.has(u.hostname) && !u.username && !u.password && !u.port) return relative(u);
  if (u.origin === base.origin) return relative(u);
  return null;
}
function htmlPreview(response, base) {
  const rewriter = new HTMLRewriter();
  const on = (selectors, handler) => { for (const selector of selectors.split(", ")) rewriter.on(selector, handler); };
  on("head", {element(e) {e.prepend(STAGING_GUARD, {html: true});}});
  on("base, iframe, object, embed, meta[http-equiv=\"refresh\" i]", {element(e) { e.remove(); }});
  on("script[src]", {element(e) {
    const embed = parse(e.getAttribute("src"), base);
    // Only replace the existing, reviewed inline Morning Brief embed.
    // No executable Kit script, form action, enabled input or submission.
    if (embed && embed.origin === "https://treasure-coast-today.kit.com" &&
        embed.pathname === "/30e15672d3/index.js" && e.getAttribute("data-uid") === "30e15672d3") {
      e.replace(MORNING_BRIEF_PREVIEW, {html: true});
      return;
    }
    const value = mapping(e.getAttribute("src"), base);
    if (!value || OMIT.has(new URL(value, base).pathname)) e.remove();
    else e.setAttribute("src", value);
  }});
  on("a[href], area[href]", {element(e) {
    const href = e.getAttribute("href");
    const value = mapping(href, base);
    e.removeAttribute("ping");
    if (!value) { e.removeAttribute("href"); e.setAttribute("aria-disabled", "true"); }
    else if (!href.startsWith("#")) e.setAttribute("href", value);
  }});
  on("form", {element(e) {
    const action = mapping(e.getAttribute("action") || "", base);
    if (action && new URL(action, base).pathname === "/search.html" &&
        (e.getAttribute("method") || "get").toLowerCase() === "get")
      e.setAttribute("action", action);
    else { e.setAttribute("action", "/_tct/disabled"); e.setAttribute("method", "post"); }
  }});
  on("link[href]", {element(e) {
    const rel = (e.getAttribute("rel") || "").toLowerCase();
    const href = e.getAttribute("href");
    const url = parse(href, base);
    // Canonical and feed metadata remains production-canonical; no indexing.
    if (["canonical", "alternate"].includes(rel)) return;
    const value = mapping(href, base);
    if (value && ["stylesheet", "icon", "shortcut icon", "apple-touch-icon", "preload"].includes(rel))
      e.setAttribute("href", value);
    else if (rel === "stylesheet" && url && url.origin === "https://fonts.googleapis.com") return;
    else e.remove();
  }});
  on("img[src], source[src]", {element(e) {
    const value = mapping(e.getAttribute("src"), base);
    if (value) e.setAttribute("src", value);
  }});
  on("img[srcset], source[srcset]", {element(e) {
    e.setAttribute("srcset", e.getAttribute("srcset")
      .replace(/(?:https?:)?\/\/(?:www\.)?treasurecoast\.today(?=\/)/gi, ""));
  }});
  return rewriter.transform(response);
}
function reply(status) { return new Response(null, {status, headers: HEADERS}); }
async function asset(env, url, method, path) {
  const target = new URL(url.origin);
  target.pathname = path;
  return env.ASSETS.fetch(new Request(target, {method}));
}
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.hostname !== HOST || url.protocol !== "https:") return reply(403);
    if (!["GET", "HEAD"].includes(request.method)) return reply(405);
    const path = url.pathname;
    if (path.startsWith("//") || OMIT.has(path) || path.startsWith("/_tct/") && path !== "/_tct/release.json")
      return reply(404);
    let route = path.endsWith("/") ? path + "index.html" : path;
    let res = await asset(env, url, request.method, route);
    if (res.status === 404 && !path.endsWith("/") && !path.split("/").pop().includes(".")) {
      route = path + ".html";
      res = await asset(env, url, request.method, route);
      if (res.status === 404) {
        route = path + "/index.html";
        res = await asset(env, url, request.method, route);
      }
    }
    if (res.status !== 200) return reply(res.status === 404 ? 404 : 502);
    const headers = new Headers(res.headers);
    for (const [k,v] of Object.entries(HEADERS)) headers.set(k,v);
    headers.delete("Set-Cookie");
    headers.delete("Location");
    const html = route.endsWith(".html");
    if (html) { headers.delete("Content-Length"); headers.delete("ETag"); }
    const out = new Response(res.body, {status: 200, headers});
    return html && request.method === "GET" ? htmlPreview(out, url) : out;
  },
};
"""

def token_env(token=None):
    token = token if token is not None else os.environ.get("CLOUDFLARE_API_TOKEN")
    if not token:
        raise ValueError("Enter the short-lived deployment token in the terminal")
    if os.environ.get("CLOUDFLARE_ACCOUNT_ID", ACCOUNT) != ACCOUNT:
        raise ValueError("Refusing a different Cloudflare account")
    env = {k: os.environ[k] for k in ("PATH", "HOME", "USER", "LOGNAME", "LANG", "TERM", "TMPDIR") if k in os.environ}
    env.update(CLOUDFLARE_ACCOUNT_ID=ACCOUNT, CLOUDFLARE_API_TOKEN=token, WRANGLER_SEND_METRICS="false")
    return env

def access_check(*,extra_paths=()):
    for path in extra_paths:
        if not (re.fullmatch(r"/images/newsroom-private/[0-9a-f]{64}\.(?:jpg|png|webp)",path)
                or re.fullmatch(r"/articles/[0-9]{4}-[0-9]{2}-[0-9]{2}-[a-z0-9][a-z0-9-]{0,79}\.html",path)):
            raise ValueError("Unexpected private staging access-check path")
    for path in (*ACCESS_PATHS,*extra_paths):
        conn = http.client.HTTPSConnection(HOST, timeout=20)
        try:
            conn.request("GET", path, headers={"Cache-Control": "no-cache"})
            res = conn.getresponse()
            dest = urlsplit(res.getheader("Location", ""))
            if (res.status not in (302, 303, 307, 308) or dest.scheme != "https"
                    or dest.hostname != ACCESS_HOST or dest.username or dest.password
                    or dest.port not in (None, 443)
                    or dest.path != "/cdn-cgi/access/login/" + HOST):
                raise ValueError(f"Unauthenticated access check failed on {path} (HTTP {res.status})")
        finally:
            conn.close()

def active_version(token):
    conn = http.client.HTTPSConnection("api.cloudflare.com", timeout=30)
    try:
        conn.request("GET", f"/client/v4/accounts/{ACCOUNT}/workers/scripts/{WORKER}/deployments",
                     headers={"Authorization": "Bearer " + token, "Accept": "application/json"})
        res = conn.getresponse()
        if res.status != 200:
            raise ValueError(f"Cloudflare deployment inventory returned HTTP {res.status}")
        raw = res.read(2 * 1024**2 + 1)
        if len(raw) > 2 * 1024**2:
            raise ValueError("Unexpectedly large deployment inventory")
        result = json.loads(raw)
        if result.get("success") is not True:
            raise ValueError("Cloudflare deployment inventory did not succeed")
        versions = result["result"]["deployments"][0]["versions"]
        if (len(versions) != 1 or versions[0]["percentage"] != 100
                or not UUID.fullmatch(versions[0]["version_id"])):
            raise ValueError("Expected exactly one active Worker version serving 100%")
        return versions[0]["version_id"]
    finally:
        conn.close()

def write_config(directory):
    directory = Path(directory)
    (directory / "worker.js").write_text(WORKER_SOURCE, encoding="utf-8")
    (directory / "wrangler.json").write_text(json.dumps(config(), indent=2) + "\n", encoding="utf-8")

# Execute only the immutable prepared source's real public archive renderer.
# A separate scratch directory protects the reviewed source and all feed bytes.
ARCHIVE_RENDER = r"""
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

source, scratch = map(Path, sys.argv[1:])
sys.path.insert(0, str(source))
from scripts import build_audience_features as audience
from scripts import apply_design_v8 as design
audience.ROOT = scratch
archive = json.loads((scratch / "archive.json").read_bytes())
expected = []
for row in sorted(archive, key=audience._archive_activity_sort_key, reverse=True):
    if not str(row.get("slug") or "").strip():
        continue
    activity, updated = audience._archive_editorial_activity(row)
    published = audience._entry_date(row)
    date = activity.astimezone(ZoneInfo("America/New_York")).date().isoformat() if activity else published
    expected.append((audience._entry_url(row), date, published, updated))

class ArchiveRows(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.current = None
    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()
        if tag == "li" and "data-archive-item" in attrs:
            self.current = [None, attrs.get("data-date"), attrs.get("data-published"), False]
        if self.current is not None:
            if tag == "a" and "archive-link" in classes:
                self.current[0] = attrs.get("href")
            if "archive-update-flag" in classes:
                self.current[3] = True
    def handle_endtag(self, tag):
        if tag == "li" and self.current is not None:
            self.rows.append(tuple(self.current))
            self.current = None

def read_rows():
    parser = ArchiveRows()
    parser.feed((scratch / "archive.html").read_text(encoding="utf-8"))
    parser.close()
    return parser.rows

archive_path = scratch / "archive.html"
original_bytes = archive_path.read_bytes()
regenerated = read_rows() != expected
if regenerated:
    audience.render_searchable_archive(archive)

# A freshly rendered archive has not yet passed the final public V8 presentation
# pass. Apply exactly that pass and synchronize shared chrome to the *already
# rendered* staged homepage, not a raw repository template.
homepage = (scratch / "index.html").read_text(encoding="utf-8")
if design.MARK not in homepage or not design.HEADER.search(homepage):
    raise ValueError("Staged homepage lacks the approved V8 masthead")
before_chrome = archive_path.read_text(encoding="utf-8")
after_chrome = design.transform(before_chrome, "archive.html")
after_chrome = design.normalize_shared_masthead(after_chrome, "archive.html", homepage)
archive_path.write_text(after_chrome, encoding="utf-8")
if (design.MARK not in after_chrome
        or design.normalize_shared_masthead(after_chrome, "archive.html", homepage) != after_chrome):
    raise ValueError("Archive masthead failed final V8 presentation parity")
for asset in ("style.css", *design.SHARED_STACK):
    if not design._stylesheet(homepage, asset) or design._stylesheet(after_chrome, asset) != design._stylesheet(homepage, asset):
        raise ValueError("Archive masthead stylesheet differs from homepage: " + asset)
if read_rows() != expected:
    raise ValueError("Archive chronology, published date or validated-update flags differ from production rules")
print(json.dumps({
    "archive_preview_regenerated": regenerated,
    "archive_preview_masthead_normalized": True,
    "archive_preview_modified": archive_path.read_bytes() != original_bytes,
    "archive_preview_rows": len(expected),
    "archive_preview_validated_updates": sum(x[3] for x in expected),
    "archive_preview_sha256": hashlib.sha256((scratch / "archive.html").read_bytes()).hexdigest(),
}, sort_keys=True))
"""

def render_archive_preview(directory, source):
    directory = Path(directory)
    assets = directory / "assets"
    print("Checking archive chronology against the production renderer...", flush=True)
    scratch = directory / "archive-render"
    scratch.mkdir()
    for name in ("archive.json", "archive.html", "about.html", "newsroom.html", "contact.html", "index.html"):
        path = assets / name
        if path.is_file():
            shutil.copyfile(path, scratch / name)
    env = {k: os.environ[k] for k in ("PATH", "HOME", "USER", "LANG", "TMPDIR") if k in os.environ}
    result = subprocess.run([sys.executable, "-I", "-B", "-c", ARCHIVE_RENDER,
                            str(source.resolve()), str(scratch.resolve())],
                            cwd=scratch, env=env, text=True, stdout=subprocess.PIPE, check=True)
    evidence = json.loads(result.stdout)
    if evidence["archive_preview_rows"] < 1:
        raise ValueError("Archive preview has no published rows")
    archive_bytes = (scratch / "archive.html").read_bytes()
    if len(archive_bytes) > MAX_FILE or hashlib.sha256(archive_bytes).hexdigest() != evidence["archive_preview_sha256"]:
        raise ValueError("Invalid derived archive preview")
    if (scratch / "archive.json").read_bytes() != (assets / "archive.json").read_bytes():
        raise ValueError("Archive renderer unexpectedly modified structured article data")
    if evidence["archive_preview_modified"]:
        (assets / "archive.html").write_bytes(archive_bytes)
    return evidence

def project(directory, workspace, fingerprint):
    root, reviewed, _ = receipt(workspace, verify_bytes=False)
    manifest = verify(root / "source", root / "bundle")
    if not (manifest["fingerprint"] == reviewed["artifact_fingerprint"] == fingerprint):
        raise ValueError("Staging artifact does not match the reviewed fingerprint")
    summary = copy_projection(directory, root / "bundle" / "site", manifest)
    summary.update(render_archive_preview(Path(directory), root / "source"))
    (Path(directory) / "assets" / RELEASE_PATH).write_text(
        json.dumps(summary, sort_keys=True) + "\n", encoding="utf-8")
    return summary

def copy_projection(directory, source, manifest):
    directory = Path(directory)
    assets = directory / "assets"
    assets.mkdir()
    files = [e for e in manifest["files"] if e["path"] not in EXCLUDED]
    if len(files) + 2 > MAX_FILES or any(e["size"] > MAX_FILE for e in files):
        raise ValueError("Staging projection exceeds Free Workers asset limits")
    print(f"Copying and verifying {len(files)} staged public files...", flush=True)
    for entry in files:
        name = entry["path"]
        if not allowed(name):
            raise ValueError("Unapproved public artifact path")
        dest = assets / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        if digest_file(source / name, dest) != {k:entry[k] for k in ("size","sha256")}:
            raise ValueError("Artifact bytes changed during staging projection")
    summary = {"mode":"private-cloudflare-readonly-preview", "production_enabled":False,
               "source_artifact_fingerprint":manifest["fingerprint"],
               "copied_files":len(files), "copied_bytes":sum(e["size"] for e in files),
               "excluded_production_files":sorted(EXCLUDED),
               "html_response_transformed":True, "structured_payloads_unchanged":True}
    (assets / "robots.txt").write_bytes(ROBOTS)
    (assets / RELEASE_PATH).parent.mkdir()
    (assets / RELEASE_PATH).write_text(json.dumps(summary,sort_keys=True)+"\n", encoding="utf-8")
    write_config(directory)
    return summary

def cli(directory, args, env):
    command = WRANGLER + args + ["--config", "wrangler.json"]
    process = subprocess.Popen(command, cwd=directory, env=env, stdout=subprocess.PIPE,
                               text=True, errors="replace")
    versions = []
    with process.stdout:
        for line in process.stdout:
            print(line, end="", flush=True)
            found = re.search(r"Current Version ID:\s*([0-9a-f-]+)", line)
            if found and UUID.fullmatch(found.group(1)):
                versions.append(found.group(1))
    if process.wait():
        raise ValueError("Wrangler did not complete successfully")
    return versions

def require_version(env, expected):
    current = active_version(env["CLOUDFLARE_API_TOKEN"])
    if current != expected:
        raise ValueError(f"Worker active version differs from expected ({current}); stop for review")

def deploy(workspace, fingerprint, expected, *, dry_run=False):
    env = token_env()
    require_version(env, expected)
    access_check()
    with tempfile.TemporaryDirectory(prefix="tct-cloudflare-release-") as directory:
        summary = project(directory, workspace, fingerprint)
        cli(directory, ["deploy","--dry-run"], env)
        if dry_run:
            print("TCT_CLOUDFLARE_DRY_RUN " + json.dumps(summary,sort_keys=True))
            return
        require_version(env, expected)
        access_check()
        versions = cli(directory, ["deploy"], env)
        if len(versions) != 1:
            raise ValueError("Deployment version not captured; inspect Cloudflare before retrying")
        new = versions[0]
        require_version(env, new)
        try:
            access_check()
        except (ValueError, OSError, http.client.HTTPException):
            require_version(env, new)
            cli(directory, ["rollback",expected,"--message","Restore previously reviewed private Worker"], env)
            require_version(env, expected)
            print("Rolled back to the prior Worker version; investigate Access before retrying",file=sys.stderr)
            raise
        print("TCT_CLOUDFLARE_RELEASE " + json.dumps({
            **summary, "url":"https://"+HOST, "active_version":new,
            "rollback_version":expected, "unauthenticated_access":"blocked-before-and-after",
            "authenticated_browser_readback":"pending",
        },sort_keys=True))

def rollback(expected, target):
    env = token_env()
    require_version(env, expected)
    access_check()
    with tempfile.TemporaryDirectory(prefix="tct-cloudflare-rollback-") as directory:
        prepare_canary(directory)
        cli(directory, ["rollback",target,"--message","TCT private staging rollback"], env)
    require_version(env, target)
    access_check()
    print("TCT_CLOUDFLARE_ROLLBACK " + json.dumps({"active_version":target,"production_enabled":False}))

def main():
    p = argparse.ArgumentParser(description=__doc__)
    commands = p.add_subparsers(dest="command", required=True)
    d = commands.add_parser("deploy")
    d.add_argument("--workspace", type=Path, required=True)
    d.add_argument("--expected-fingerprint", required=True)
    d.add_argument("--expected-current", required=True)
    d.add_argument("--confirm-worker", choices=[WORKER], required=True)
    d.add_argument("--dry-run", action="store_true")
    r = commands.add_parser("rollback")
    r.add_argument("--expected-current", required=True)
    r.add_argument("--target", required=True)
    r.add_argument("--confirm-worker", choices=[WORKER], required=True)
    a = p.parse_args()
    try:
        if not UUID.fullmatch(a.expected_current):
            raise ValueError("Expected current version must be a Cloudflare version UUID")
        if a.command == "deploy":
            if not re.fullmatch(r"[a-f0-9]{64}", a.expected_fingerprint):
                raise ValueError("Expected fingerprint must be the reviewed SHA-256")
            deploy(a.workspace, a.expected_fingerprint, a.expected_current, dry_run=a.dry_run)
        else:
            if not UUID.fullmatch(a.target):
                raise ValueError("Rollback target must be a Cloudflare version UUID")
            rollback(a.expected_current, a.target)
    except (ValueError, OSError, KeyError, IndexError, subprocess.CalledProcessError, http.client.HTTPException) as exc:
        print(f"Cloudflare staging stopped: {exc}",file=sys.stderr)
        return 1
    return 0

if __name__ == "__main__":
    raise SystemExit(main())

