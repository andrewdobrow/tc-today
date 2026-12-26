"""Build a separate static publication tree from an explicit TCT public policy.

Only tracked published-route files enter the stage, using their *rendered*
working-copy bytes. Reject untracked candidates and unsafe file types. Keep
the manifest and everything private outside the upload root. This is an
offline boundary, not a claim about Pages/CDN public readback.
"""
from __future__ import annotations

import argparse
import hashlib
from html.parser import HTMLParser
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import re
import shutil
import stat
import subprocess
from urllib.parse import urljoin, urlsplit, unquote
import xml.etree.ElementTree as ET

POLICY = 1
HOST = "treasurecoast.today"
MEDIA = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".avif", ".svg", ".ico", ".woff", ".woff2"}
ROOT_PUBLIC = set("""
CNAME _redirects robots.txt ads.txt app-ads.txt
index.html about.html advertise.html archive.html contact.html corrections-policy.html
donate.html editorial-standards.html events.html missing-persons.html news-tip.html
newsroom.html ownership.html privacy.html search.html subscribe.html subscription-terms.html
weather.html account.html 404.html
style.css donation-model.css membership.css tct-v8.css
main.js member-ad-gate.js membership-config.js membership.js tct-article-headline.js tct-v8.js
feed.xml rss.xml sitemap.xml news-sitemap.xml sitemap-news.xml archive.json data.json
66th-ave.webp favicon.png favicon.svg florida-mine.jpeg fpl-contract.png logo.png
og-business.png og-crime.png og-florida.png og-image.png og-indian_river.png
og-local_gov.png og-martin.png og-sports.png og-st_lucie.png og-things_to_do.png
""".split())
DATA_PUBLIC = {
    "data/events.json", "data/top-news-app-feed.json", "data/story-index.json",
    # Retain the legacy public directory payload, without exposing fetch caches.
    "data/missing-persons.json",
    # Existing partner-page browser fetch; keep exact endpoint, not other reports.
    "data/top-stories-ranking-report.json",
}
PUBLIC_PDF = "images/highland-beach-5-year-roof-certification-example-mike-mcgilvary-roofing.pdf"
ROUTE_DIRS = set("""
author buying-guides development fellsmere fort-pierce hobe-sound housing
hurricane-guide indian-river jensen-beach martin missing-persons palm-city
partners podcast port-st-lucie property-taxes sebastian st-lucie stuart traffic vero-beach
""".split())
PUBLIC_DIRS = ROUTE_DIRS | {"articles", "events", "images", "data"}
ROOT_NONPUBLIC_WEB = {"membership-test.html", "membership-test.js"}
REQUIRED = {
    "index.html", "archive.json", "data.json", "feed.xml", "sitemap.xml",
    "data/top-news-app-feed.json",
}
MAX_FILES = 25000
MAX_TOTAL = 3 * 1024**3
MAX_FILE = 100 * 1024**2
LITERAL = re.compile(r"""["']((?:(?:https?:)?//(?:www\.)?treasurecoast\.today(?:/|(?=["']))|/)[^"'<>\s\\]*)["']""", re.I)
CSS_URL = re.compile(r"url\(\s*(['\"]?)([^)'\"]+)\1\s*\)", re.I)


class ArtifactError(ValueError):
    pass


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def clean_rel(path):
    if not isinstance(path, str) or not path or path.startswith("/") or "\\" in path:
        raise ArtifactError("Unsafe relative path")
    if any(ord(c) < 32 or ord(c) == 127 for c in path):
        raise ArtifactError("Unsafe filename")
    if any(p in {"", ".", ".."} for p in path.split("/")):
        raise ArtifactError("Unsafe relative path")
    return PurePosixPath(path)


def allowed(path):
    p = clean_rel(path)
    if any(x.startswith(".") for x in p.parts):
        return False
    if len(p.parts) == 1:
        return path in ROOT_PUBLIC
    if p.parts[0] == "data":
        return path in DATA_PUBLIC
    if p.parts[0] == "images":
        return p.suffix.lower() in MEDIA or path == PUBLIC_PDF
    if p.parts[0] == "articles":
        return len(p.parts) == 2 and p.suffix == ".html"
    if p.parts[0] == "events":
        return (len(p.parts) == 2 and (p.suffix == ".html" or path == "events/sitemap.xml")
                or len(p.parts) == 3 and p.parts[1] == "calendar" and p.suffix == ".html")
    return p.parts[0] in ROUTE_DIRS and len(p.parts) == 2 and (
        p.suffix == ".html" or p.suffix.lower() in MEDIA)


def unclassified_root_web(path):
    p = clean_rel(path)
    return (len(p.parts) == 1 and not p.name.startswith(".")
            and p.suffix.lower() in MEDIA | {".html", ".css", ".js", ".xml"}
            and path not in ROOT_PUBLIC and path not in ROOT_NONPUBLIC_WEB)


def tracked(root):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(root), *args], stderr=subprocess.DEVNULL)
    if Path(os.fsdecode(git("rev-parse", "--show-toplevel").strip())).resolve() != root:
        raise ArtifactError("Source must be the complete Git checkout")
    return {os.fsdecode(x) for x in git("ls-files", "-z").split(b"\0") if x}


def file_stat(path):
    s = path.lstat()
    if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1:
        raise ArtifactError("Public file is not an independent regular file")
    return s


def stamp(s):
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)


def safe_source(root, name):
    p = clean_rel(name)
    cursor = root
    for part in p.parts[:-1]:
        cursor /= part
        if not stat.S_ISDIR(cursor.lstat().st_mode):
            raise ArtifactError("Public path has non-directory or symbolic ancestor")
    path = root / name
    file_stat(path)
    return path


def walk_error(error):
    raise ArtifactError("Incomplete public filesystem inventory") from error


def source_inventory(root):
    all_tracked = tracked(root)
    selected = {p for p in all_tracked if allowed(p)}
    unknown_root = sorted(p for p in all_tracked if unclassified_root_web(p))
    if unknown_root:
        raise ArtifactError("Unclassified root web files require policy review: " + ", ".join(unknown_root[:12]))
    for name in REQUIRED - selected:
        raise ArtifactError("Required public route is not tracked: " + name)
    for name in selected:
        safe_source(root, name)
    # Even ignored/untracked eligible files are refused; a private draft or a
    # newly generated route must not silently enter or disappear from the site.
    # The existing generation job commits public outputs before deployment.
    candidates = set()
    for entry in root.iterdir():
        if allowed(entry.name) or unclassified_root_web(entry.name):
            candidates.add(entry.name)
        if entry.name not in PUBLIC_DIRS:
            continue
        if not stat.S_ISDIR(entry.lstat().st_mode):
            raise ArtifactError("Public directory is not a regular directory")
        for base, dirs, files in os.walk(entry, followlinks=False, onerror=walk_error):
            base = Path(base)
            for d in dirs:
                if (base / d).is_symlink():
                    raise ArtifactError("Symbolic directory under public routes")
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for f in files:
                rel = (base / f).relative_to(root).as_posix()
                if allowed(rel):
                    candidates.add(rel)
    untracked = sorted(candidates - selected)
    if untracked:
        raise ArtifactError("Untracked or unclassified public candidates require review: " + ", ".join(untracked[:12]))
    if len(selected) > MAX_FILES:
        raise ArtifactError("Public file count exceeds bound")
    if len({p.casefold() for p in selected}) != len(selected):
        raise ArtifactError("Case-colliding public paths")
    return sorted(selected), all_tracked


def digest_file(path, target=None):
    before = file_stat(path)
    if before.st_size > MAX_FILE:
        raise ArtifactError("Public file exceeds size ceiling")
    h = hashlib.sha256()
    count = 0
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(fd, "rb") as src:
        if stamp(os.fstat(src.fileno())) != stamp(before):
            raise ArtifactError("File changed before read")
        sink = target.open("xb") if target is not None else None
        try:
            while data := src.read(1024 * 1024):
                count += len(data)
                if count > MAX_FILE:
                    raise ArtifactError("Public file exceeds size ceiling")
                h.update(data)
                if sink:
                    sink.write(data)
        finally:
            if sink:
                sink.close()
        if stamp(os.fstat(src.fileno())) != stamp(before):
            raise ArtifactError("File changed while reading")
    if count != before.st_size or stamp(file_stat(path)) != stamp(before):
        raise ArtifactError("File changed during snapshot")
    return {"size": count, "sha256": h.hexdigest()}


def inventory_hash(entries):
    return hashlib.sha256(canonical({"policy": POLICY, "files": entries})).hexdigest()


class MarkupRefs(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.refs = set()

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        for key in ("href", "src", "poster", "data-src", "data-lazy-src"):
            if a.get(key):
                self.refs.add(a[key])
        for key in ("srcset", "data-srcset"):
            if a.get(key) and not a[key].startswith("data:"):
                for part in a[key].split(","):
                    if part.strip():
                        self.refs.add(part.strip().split()[0])
        if tag == "meta":
            k = (a.get("property") or a.get("name") or "").lower()
            if k in {"og:image", "og:image:url", "og:image:secure_url", "og:url",
                     "twitter:image", "twitter:image:src"} and a.get("content"):
                self.refs.add(a["content"])
        if a.get("style"):
            self.refs.update(m.group(2).strip() for m in CSS_URL.finditer(a["style"]))


def json_refs(value):
    if isinstance(value, str):
        if value.startswith(("/", "https://", "http://")):
            yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from json_refs(v)
    elif isinstance(value, list):
        for v in value:
            yield from json_refs(v)


def refs_for(path, name):
    suffix = PurePosixPath(name).suffix
    if suffix not in {".html", ".css", ".js", ".xml", ".json"}:
        return set()
    text = path.read_text(encoding="utf-8")
    refs = set()
    if suffix == ".html":
        parser = MarkupRefs()
        parser.feed(text)
        parser.close()
        refs.update(parser.refs)
    elif suffix == ".json":
        refs.update(json_refs(json.loads(text)))
    elif suffix == ".xml":
        for e in ET.fromstring(text).iter():
            if e.text:
                v = e.text.strip()
                if v.startswith(("/", "https://", "http://")) and not any(c.isspace() for c in v):
                    refs.add(v)
            refs.update(v for k, v in e.attrib.items() if k.rsplit("}",1)[-1] in {"url","href","src"})
    if suffix != ".json":
        refs.update(LITERAL.findall(text))
    if suffix in {".css", ".html"}:
        refs.update(m.group(2).strip() for m in CSS_URL.finditer(text))
    return refs


def local_target(source, ref):
    if not ref or ref.startswith("#") or any(c.isspace() for c in ref.strip()):
        return None
    try:
        u = urlsplit(urljoin("https://" + HOST + "/" + source, ref.strip()))
        if u.scheme not in {"http", "https"} or u.hostname not in {HOST, "www." + HOST}:
            return None
        raw = unquote(u.path)
        path = posixpath.normpath("/" + raw.lstrip("/")).lstrip("/")
        if not path or raw.endswith("/"):
            path = (path + "/" if path else "") + "index.html"
        clean_rel(path)
        return path
    except (ValueError, UnicodeError):
        return None


def reference_review(root, stage, selected, all_tracked):
    included = set(selected)
    excluded = {}
    missing = set()
    checked = set()
    memo = {}
    for name in selected:
        for raw in refs_for(stage / name, name):
            target = local_target(name, raw)
            if not target:
                continue
            if target not in memo:
                # Support directory-index URLs both with and without final slash.
                options = (target, target + "/index.html")
                hit = next((p for p in options if p in included), None)
                if hit:
                    memo[target] = ("included", hit)
                else:
                    # Test only existence, never read bytes outside the allowlist.
                    found = next((p for p in options if p in all_tracked
                                  or (root / p).is_file()), None)
                    memo[target] = ("excluded", found) if found else ("missing", target)
            status, dest = memo[target]
            if status == "excluded":
                excluded.setdefault(dest, name)
            elif status == "missing":
                missing.add(dest)
            else:
                checked.add(dest)
    if excluded:
        examples = ", ".join(f"{name} -> {dest}" for dest, name in sorted(excluded.items())[:12])
        raise ArtifactError(f"Existing local dependencies excluded ({len(excluded)}): {examples}")
    return {"included_reference_targets": len(checked), "preexisting_missing_target_candidates": len(missing)}


def bundle_location(root, bundle, *, create=False):
    root = Path(root).resolve()
    original = Path(bundle).absolute()
    bundle = original.resolve()
    if original != bundle or bundle == root or bundle.is_relative_to(root) or root.is_relative_to(bundle):
        raise ArtifactError("Artifact bundle must be a separate, non-symbolic path outside checkout")
    if create:
        bundle.mkdir(mode=0o700)
    s = bundle.lstat()
    if not stat.S_ISDIR(s.st_mode) or s.st_mode & 0o077:
        raise ArtifactError("Artifact bundle must be a private directory (0700)")
    return root, bundle


def stage_entries(stage):
    if not stat.S_ISDIR(stage.lstat().st_mode):
        raise ArtifactError("Artifact upload root must be a real directory")
    entries = []
    directories = set()
    for base, dirs, files in os.walk(stage, followlinks=False, onerror=walk_error):
        base = Path(base)
        for d in dirs:
            p = base / d
            if not stat.S_ISDIR(p.lstat().st_mode):
                raise ArtifactError("Non-directory in artifact tree")
            directories.add(p.relative_to(stage).as_posix())
        for f in files:
            p = base / f
            name = p.relative_to(stage).as_posix()
            if not allowed(name):
                raise ArtifactError("Unapproved artifact path")
            entries.append({"path": name, **digest_file(p)})
            if len(entries) > MAX_FILES:
                raise ArtifactError("Artifact count exceeds bound")
    entries.sort(key=lambda x: x["path"])
    expected_dirs = {str(parent) for e in entries for parent in PurePosixPath(e["path"]).parents if str(parent) != "."}
    if directories != expected_dirs:
        raise ArtifactError("Unexpected directory in artifact")
    return entries


def build(root, bundle):
    root, bundle = bundle_location(root, bundle, create=True)
    stage = bundle / "site"
    stage.mkdir()
    try:
        selected, all_tracked = source_inventory(root)
        entries = []
        size = 0
        for name in selected:
            dest = stage / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            digest = digest_file(safe_source(root, name), dest)
            size += digest["size"]
            if size > MAX_TOTAL:
                raise ArtifactError("Artifact exceeds byte ceiling")
            entries.append({"path": name, **digest})
        review = reference_review(root, stage, selected, all_tracked)
        manifest = {"policy": POLICY, "files": entries, "fingerprint": inventory_hash(entries),
                    "file_count": len(entries), "total_bytes": size, "references": review}
        fd = os.open(bundle / "manifest.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(canonical(manifest) + b"\n")
        return verify(root, bundle)
    except BaseException:
        # No partially staged upload path may survive a failed build.
        shutil.rmtree(stage, ignore_errors=True)
        raise


def verify(root, bundle):
    root, bundle = bundle_location(root, bundle)
    manifest_path = bundle / "manifest.json"
    if file_stat(manifest_path).st_mode & 0o077:
        raise ArtifactError("Manifest must be private")
    manifest = json.loads(manifest_path.read_bytes())
    entries = stage_entries(bundle / "site")
    if (manifest.get("policy") != POLICY or manifest.get("files") != entries
        or manifest.get("fingerprint") != inventory_hash(entries)
        or manifest.get("file_count") != len(entries)
        or manifest.get("total_bytes") != sum(e["size"] for e in entries)
        or manifest["total_bytes"] > MAX_TOTAL):
        raise ArtifactError("Staged artifact differs from its exact manifest")
    names, _ = source_inventory(root)
    if names != [e["path"] for e in entries]:
        raise ArtifactError("Source public route set changed")
    for e in entries:
        if digest_file(safe_source(root, e["path"])) != {k: e[k] for k in ("size", "sha256")}:
            raise ArtifactError("Source public file changed after stage")
    # Check again after reading to catch a route addition/removal during verification.
    if source_inventory(root)[0] != names:
        raise ArtifactError("Source routes changed during verification")
    return manifest


def summary(m):
    return {k: m[k] for k in ("policy", "fingerprint", "file_count", "total_bytes", "references")}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("build", "verify"))
    p.add_argument("--root", type=Path, default=Path.cwd())
    p.add_argument("--bundle", type=Path, required=True)
    a = p.parse_args()
    try:
        m = (build if a.action == "build" else verify)(a.root, a.bundle)
        print("TCT_PUBLIC_ARTIFACT " + json.dumps(summary(m), sort_keys=True), flush=True)
        return 0
    except (ArtifactError, OSError, ValueError, subprocess.SubprocessError) as exc:
        # Only fixed policy diagnostics and path names, never arbitrary file bytes.
        print("TCT_PUBLIC_ARTIFACT blocked: " + (str(exc) if isinstance(exc, ArtifactError) else type(exc).__name__), flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
