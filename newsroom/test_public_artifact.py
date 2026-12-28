"""Public artifact boundary tests use a disposable Git checkout, never Pages."""
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest

from public_artifact import ArtifactError, allowed, build, verify, inventory_hash, local_target
from artifact_readback import verify_tar


class ArtifactTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.root = self.base / "checkout"
        self.root.mkdir()
        self.bundle = self.base / "private-bundle"
        self.git("init", "-q")
        self.files = {
            "index.html": '<a href="/stuart/">Local</a><script src="/main.js"></script>'
                          '<img srcset="/images/lead.webp 1x, /images/large.webp 2x">'
                          '<a href="/old-removed.html">Preexisting missing</a>',
            "stuart/index.html": "<h1>Stuart news</h1>",
            "articles/story.html": '<meta property="og:image" content="https://treasurecoast.today/images/lead.webp">',
            "archive.json": json.dumps([{"url":"https://treasurecoast.today/articles/story.html"}]),
            "data.json": '{"hero":"/articles/story.html"}',
            "feed.xml": '<rss><channel><item><link>https://treasurecoast.today/articles/story.html</link></item></channel></rss>',
            "sitemap.xml": '<urlset><url><loc>https://treasurecoast.today/articles/story.html</loc></url></urlset>',
            "data/top-news-app-feed.json": '{"hero":{"url":"/articles/story.html"}}',
            "data/story-index.json": '{"items":[]}',
            "data/events.json": '{"events":[]}',
            "data/missing-persons.json": '{"items":[]}',
            "data/top-stories-ranking-report.json": '{"selected":[]}',
            "images/highland-beach-5-year-roof-certification-example-mike-mcgilvary-roofing.pdf": b"synthetic PDF",
            "images/other-private.pdf": b"synthetic private PDF",
            "events/calendar/index.html": "<h1>Calendar</h1>",
            "events/sitemap.xml": "<urlset/>",
            "main.js": 'fetch("/data/story-index.json");',
            "style.css": 'body {background-image:url("/images/lead.webp")}',
            "images/lead.webp": b"synthetic image bytes",
            "images/large.webp": b"synthetic large image bytes",
            "CNAME": "treasurecoast.today",
            "_redirects": "/older /articles/story.html 301",
            "ads.txt": "test",
            "newsroom/private.html": "PRIVATE SYNTHETIC",
            "scripts/publish.py": "PRIVATE SYNTHETIC",
            "supabase/migrations/001.sql": "PRIVATE SYNTHETIC",
            "data/generation-cache.json": '{"private":"SYNTHETIC"}',
            "data/editorial_story_history/revision.json": '{"private":"SYNTHETIC"}',
            "data/custom-retirements.json": '{}',
            "custom_articles.json": '[{"draft":"SYNTHETIC"}]',
            "images/editorial/README.md": "PRIVATE SYNTHETIC",
            "images/fallback/cache.json": '{"private":"SYNTHETIC"}',
            "manifest.json": '{"release":"internal source manifest"}',
            "membership-test.html": "Sandbox",
            "membership-test.js": "Sandbox",
            "preview/story.html": "Draft preview",
            ".gitignore": "*.sqlite3\narticles/ignored.html\n",
        }
        for name, value in self.files.items():
            self.write(name, value)
        self.git("add", "-A")

    def tearDown(self):
        self.temp.cleanup()

    def write(self, name, value):
        dest = self.root / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(value if isinstance(value, bytes) else value.encode())

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.root), *args], stderr=subprocess.DEVNULL)

    def test_exact_public_inventory_and_rendered_working_bytes(self):
        self.write("articles/story.html", "<p>Final rendered reporting</p>")
        m = build(self.root, self.bundle)
        names = {e["path"] for e in m["files"]}
        self.assertEqual(names, {n for n in self.files if allowed(n)})
        self.assertEqual(m["fingerprint"], inventory_hash(m["files"]))
        self.assertEqual((self.bundle / "site/articles/story.html").read_text(), "<p>Final rendered reporting</p>")
        self.assertEqual(m["references"]["preexisting_missing_target_candidates"], 1)
        self.assertFalse((self.bundle / "site/manifest.json").exists())
        self.assertEqual((self.bundle / "manifest.json").stat().st_mode & 0o077, 0)
        self.assertEqual(verify(self.root, self.bundle), m)

    def test_staged_css_media_and_additions_are_fenced(self):
        build(self.root, self.bundle)
        for name in ("style.css", "images/lead.webp"):
            p = self.bundle / "site" / name
            original = p.read_bytes()
            p.write_bytes(original+b"changed")
            with self.assertRaises(ArtifactError):
                verify(self.root, self.bundle)
            p.write_bytes(original)
        extra = self.bundle / "site" / "extra.sqlite3"
        extra.write_bytes(b"synthetic")
        with self.assertRaises(ArtifactError):
            verify(self.root, self.bundle)
        extra.unlink()
        (self.bundle / "site/empty").mkdir()
        with self.assertRaises(ArtifactError):
            verify(self.root, self.bundle)
        (self.bundle / "site/empty").rmdir()
        verify(self.root, self.bundle)

    def test_exact_tar_readback_and_unknown_member(self):
        m=build(self.root,self.bundle)
        archive=self.bundle/"rehearsal.tar"
        with tarfile.open(archive,"x") as tar:
            tar.add(self.bundle/"site",arcname=".")
        self.assertEqual(verify_tar(archive,m),m["file_count"])
        with tarfile.open(archive,"a") as tar:
            tar.add(self.root/"custom_articles.json",arcname="custom_articles.json")
        with self.assertRaises(ArtifactError):
            verify_tar(archive,m)

    def test_source_changed_after_build(self):
        build(self.root, self.bundle)
        self.write("images/lead.webp", b"new source image")
        with self.assertRaisesRegex(ArtifactError, "Source public file changed"):
            verify(self.root, self.bundle)

    def test_untracked_and_gitignored_public_candidates_refused(self):
        for name in ("articles/new.html", "articles/ignored.html"):
            self.write(name, "Not authorized")
            with self.assertRaisesRegex(ArtifactError, "Untracked"):
                build(self.root, self.bundle)
            self.assertFalse((self.bundle / "site").exists())
            (self.root / name).unlink()
            self.bundle.rmdir()

    def test_new_root_web_file_requires_explicit_policy(self):
        self.write("new-topic.html", "New page")
        self.git("add", "new-topic.html")
        with self.assertRaisesRegex(ArtifactError, "Unclassified root web"):
            build(self.root, self.bundle)

    def test_dependency_exclusion_is_blocking_not_silently_published(self):
        self.write("main.js", 'fetch("/data/generation-cache.json")')
        with self.assertRaisesRegex(ArtifactError, "Existing local dependencies excluded"):
            build(self.root, self.bundle)
        self.assertFalse((self.bundle / "site").exists())

    def test_private_links_and_unsafe_paths(self):
        p = self.root / "images/lead.webp"
        p.unlink()
        p.symlink_to(self.root / "newsroom/private.html")
        with self.assertRaises(ArtifactError):
            build(self.root, self.bundle)
        self.assertFalse((self.bundle / "site").exists())
        with self.assertRaises(ArtifactError):
            build(self.root, self.root / "artifact")

    def test_hardlinks_rejected_and_deletion_detected(self):
        p = self.root / "images/lead.webp"
        p.unlink()
        os.link(self.root / "images/large.webp", p)
        with self.assertRaises(ArtifactError):
            build(self.root, self.bundle)
        p.unlink()
        self.bundle.rmdir()
        with self.assertRaises(OSError):
            build(self.root, self.bundle)

    def test_source_unknown_directory_is_not_public(self):
        self.write("elsewhere/draft.html", "Not published")
        self.git("add", "elsewhere/draft.html")
        m = build(self.root, self.bundle)
        self.assertNotIn("elsewhere/draft.html", [e["path"] for e in m["files"]])

    def test_local_resolution_and_path_rules(self):
        self.assertEqual(local_target("articles/story.html", "../images/lead.webp?size=2"), "images/lead.webp")
        self.assertEqual(local_target("index.html", "/stuart/"), "stuart/index.html")
        self.assertIsNone(local_target("index.html", "https://other.example.com/secret"))
        self.assertFalse(allowed("images/.hidden.webp"))
        for path in ("../secret", "images/../secret", "/secret", "images/a\\b.png"):
            with self.assertRaises(ArtifactError):
                allowed(path)

    def test_disabled_remote_mode_still_builds_and_rechecks(self):
        # Use the actual shell entry point in a temporary checkout. No network
        # or credentials are needed when shared authority is off.
        code = Path(__file__).parent
        self.write("newsroom/public_artifact.py", (code / "public_artifact.py").read_bytes())
        self.write("scripts/newsroom_publication_guard.sh",
                   (code.parent / "scripts/newsroom_publication_guard.sh").read_bytes())
        env = dict(os.environ, TCT_NEWSROOM_ENFORCE="0", TCT_PUBLIC_ARTIFACT_BUNDLE=str(self.bundle))
        def call(action):
            return subprocess.run(["bash", "scripts/newsroom_publication_guard.sh", action, "news"],
                                  cwd=self.root, env=env, capture_output=True, text=True)
        self.assertEqual(call("begin-deploy").returncode, 0)
        self.assertEqual(call("check-deploy").returncode, 0)
        (self.bundle / "site/images/lead.webp").write_bytes(b"tampered")
        self.assertNotEqual(call("check-deploy").returncode, 0)


if __name__ == "__main__":
    unittest.main()
