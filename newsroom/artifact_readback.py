"""Rehearse tar packaging and HTTP readback on a private local-only artifact.

No Pages action, artifact upload, external website/CDN, app or service calls.
"""
from __future__ import annotations

import argparse
import hashlib
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path, PurePosixPath
import tarfile
from threading import Thread
from urllib.request import build_opener, ProxyHandler
from urllib.parse import quote, urlsplit

from public_artifact import verify, clean_rel, ArtifactError
from content_contract import ArticlePage, sponsored_render_check


def verify_tar(archive, manifest):
    expected = {e["path"]: e for e in manifest["files"]}
    seen = set()
    dirs = set()
    root_seen = False
    with tarfile.open(archive, "r:*") as tar:
        for item in tar:
            name = item.name
            if name in {".", "./"} and item.isdir():
                if root_seen:
                    raise ArtifactError("Duplicate archive root")
                root_seen = True
                continue
            if name.startswith("./"):
                name = name[2:]
            if item.isdir():
                name = name.rstrip("/")
            clean_rel(name)
            if name in seen or name in dirs:
                raise ArtifactError("Duplicate archive entry")
            if item.isdir():
                dirs.add(name)
                continue
            if not item.isfile() or name not in expected:
                raise ArtifactError("Unapproved or non-regular archive entry")
            if item.size != expected[name]["size"]:
                raise ArtifactError("Archive size mismatch")
            h = hashlib.sha256()
            with tar.extractfile(item) as src:
                while data := src.read(1024 * 1024):
                    h.update(data)
            if h.hexdigest() != expected[name]["sha256"]:
                raise ArtifactError("Archive bytes mismatch")
            seen.add(name)
    expected_dirs = {str(p) for name in expected for p in PurePosixPath(name).parents if str(p) != "."}
    if seen != set(expected) or dirs != expected_dirs:
        raise ArtifactError("Archive file/directory inventory mismatch")
    return len(seen)


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def list_directory(self, path):
        self.send_error(404)
        return None


def verify_approved_galleries(archive,read,approved_galleries):
    """Verify exact approved order, alt text, unchanged cover and local image bytes."""
    total=0
    for slug,approved in sorted(approved_galleries.items()):
        matches=[row for row in archive if row.get("slug")==slug]
        if (len(matches)!=1 or matches[0].get("carousel_images")!=approved["photos"]
                or matches[0].get("image_url")!=approved["lead_url"]):
            raise ArtifactError("Approved retained gallery or archive cover differs on HTTP readback")
        markup=read("articles/"+slug+".html").decode()
        page=ArticlePage(markup).evidence()
        expected=[(p["url"],p.get("alt","")) for p in approved["photos"]]
        actual=[(p.get("src"),p.get("alt","")) for p in page["hero_images"]]
        if actual!=expected:
            raise ArtifactError("Approved gallery image order or alt text differs on HTTP readback")
        for url,_ in actual:
            u=urlsplit(url)
            if u.hostname in {"treasurecoast.today","www.treasurecoast.today"}:
                read(u.path.lstrip("/"))
        total+=len(actual)
    return total


def verify_approved_features(archive,read,features):
    from media_authority import schema_image
    for slug,desired in sorted(features.items()):
        matches=[row for row in archive if row.get("slug")==slug]
        if len(matches)!=1 or any(matches[0].get(k)!=v for k,v in desired.items()):
            raise ArtifactError("Approved feature metadata differs from archive")
        url=desired["image_url"]
        page=ArticlePage(read("articles/"+slug+".html").decode()).evidence()
        schema=schema_image(page)
        schema_value=schema[0] if isinstance(schema,list) and schema else schema
        if isinstance(schema_value,dict):schema_value=schema_value.get("url")
        if (page["meta"].get("og:image")!=[url] or page["meta"].get("twitter:image")!=[url]
                or schema_value!=url or not page["hero_images"] or page["hero_images"][0].get("src")!=url):
            raise ArtifactError("Approved featured image differs from article social or visible image")
    return len(features)


def http_readback(stage, manifest, *, extra_paths=(), approved_galleries=None,approved_features=None):
    entries = {e["path"]: e for e in manifest["files"]}
    server = ThreadingHTTPServer(("127.0.0.1",0), partial(Quiet, directory=str(stage)))
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    origin = f"http://127.0.0.1:{server.server_port}"
    opener = build_opener(ProxyHandler({}))
    tested = set()
    def read(name, route=None):
        e = entries[name]
        with opener.open(origin + (route or "/" + quote(name)), timeout=20) as res:
            if res.status != 200:
                raise ArtifactError("HTTP artifact readback failed")
            data = res.read(e["size"] + 1)
        if len(data) != e["size"] or hashlib.sha256(data).hexdigest() != e["sha256"]:
            raise ArtifactError("HTTP bytes differ from artifact manifest")
        tested.add(name)
        return data
    try:
        paths = ("index.html","archive.html","archive.json","data.json","feed.xml","sitemap.xml",
                 "news-sitemap.xml","events.html","events/sitemap.xml","events/calendar/index.html",
                 "main.js","style.css","tct-v8.css","tct-v8.js","data/story-index.json",
                 "data/events.json","data/top-news-app-feed.json","advertise.html",
                 "martin/index.html","st-lucie/index.html","indian-river/index.html","podcast/index.html",
                 "partners/treasure-coast-community-news.html","data/top-stories-ranking-report.json",
                 "images/highland-beach-5-year-roof-certification-example-mike-mcgilvary-roofing.pdf")
        for name in paths:
            route = "/" + name[:-len("index.html")] if name.endswith("index.html") else None
            read(name, route)
        for name in extra_paths:
            if name not in tested:read(name)
        app = json.loads(read("data/top-news-app-feed.json"))
        read("articles/" + app["hero"]["slug"] + ".html")
        # Real archive rehearsal: confirm every declared sponsored page and,
        # specifically, the retained Real Infusions five-image gallery.
        archive = json.loads(read("archive.json"))
        sponsors = 0
        gallery = 0
        for row in archive:
            if row.get("sponsored") is not True and row.get("is_sponsored") is not True:
                continue
            slug = row["slug"]
            markup = read("articles/" + slug + ".html").decode()
            if not sponsored_render_check(markup, slug)["passed"]:
                raise ArtifactError("Sponsored HTTP markup fails ad-exclusion contract")
            sponsors += 1
            if "real-infusions" in slug:
                photos = ArticlePage(markup).evidence()["hero_images"]
                expected = row.get("carousel_images") or []
                expected_urls = [p.get("url") if isinstance(p,dict) else p for p in expected]
                actual = [p.get("src") for p in photos]
                if not expected_urls or expected_urls != actual:
                    raise ArtifactError("Sponsored carousel differs from archive order")
                for url in actual:
                    u=urlsplit(url)
                    if u.hostname in {"treasurecoast.today","www.treasurecoast.today"}:
                        read(u.path.lstrip("/"))
                gallery = len(actual)
        result={"http_targets":len(tested), "sponsored_http_pages":sponsors, "real_infusions_gallery":gallery}
        if approved_galleries:
            total=verify_approved_galleries(archive,read,approved_galleries)
            result.update(http_targets=len(tested),approved_gallery_articles=len(approved_galleries),
                          approved_gallery_photos=total)
        if approved_features:
            result["approved_feature_articles"]=verify_approved_features(archive,read,approved_features)
            result["http_targets"]=len(tested)
        return result
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, default=Path.cwd())
    p.add_argument("--bundle", type=Path, required=True)
    a = p.parse_args()
    m = verify(a.root, a.bundle)
    stage = a.bundle / "site"
    archive = a.bundle / "rehearsal-site.tar"
    # The tar remains private and outside the upload path.
    with tarfile.open(archive, "x", format=tarfile.PAX_FORMAT) as tar:
        tar.add(stage, arcname=".")
    result = {"tar_files":verify_tar(archive,m), **http_readback(stage,m)}
    if verify(a.root,a.bundle)["fingerprint"] != m["fingerprint"]:
        raise ArtifactError("Artifact changed during rehearsal")
    print("TCT_ARTIFACT_READBACK " + json.dumps(result,sort_keys=True), flush=True)


if __name__ == "__main__":
    main()

