"""Regression tests for faster isolated staging copies and batched reference scans."""
from collections import Counter
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parent))
from publish_plan import scan_surfaces,scan_surfaces_many
from hosted_staging import clone_frozen_source,git,StageError
from cms_cloudflare_publish import change_scope


class PublicationSpeedTests(unittest.TestCase):
    def test_batched_scan_reads_each_file_once_and_keeps_exact_groups(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            files={"articles/alpha.html":"source A","articles/beta.html":"source B",
                   "articles/other.html":'<a href="/articles/alpha.html">A</a> <a href="/articles/beta.html">B</a>',
                   "index.html":'<a href="/articles/alpha.html">A</a>',
                   "data.json":json.dumps({"headline":"Héllo beta"}),
                   "data/reference.json":json.dumps({"publication":"publication:a"}),
                   "feed.xml":'<link>/articles/beta.html</link>',
                   "unrelated.html":"unrelated", "images/private.json":"excluded"}
            for rel,content in files.items():
                path=root/rel;path.parent.mkdir(parents=True,exist_ok=True);path.write_text(content)
            targets=[("alpha","publication:a","Headline alpha"),("beta","publication:b","Héllo beta")]
            old_style={slug:scan_surfaces(root,slug,pub,headline) for slug,pub,headline in targets}
            calls=Counter();read=Path.read_bytes
            def counted(path):
                calls[path.relative_to(root).as_posix()]+=1
                return read(path)
            with patch.object(Path,"read_bytes",counted):
                result=scan_surfaces_many(root,targets)
            self.assertFalse(result["errors"]);self.assertFalse(result["truncated"])
            self.assertEqual(len(calls),len(files)-1)
            self.assertTrue(all(count==1 for count in calls.values()))
            self.assertEqual(result["files_scanned"],len(calls))
            for slug,_,_ in targets:
                self.assertEqual(result["groups_by_slug"][slug],old_style[slug]["groups"])
                self.assertEqual(result["hashes"],old_style[slug]["hashes"])
            self.assertEqual(result["groups_by_slug"]["alpha"]["Front page"],["index.html"])
            self.assertEqual(result["groups_by_slug"]["beta"]["Headline-only data references (review)"],["data.json"])
            self.assertEqual(result["groups_by_slug"]["alpha"]["Data and feed manifests"],["data/reference.json"])
            with self.assertRaisesRegex(ValueError,"Duplicate"):
                scan_surfaces_many(root,targets+targets[:1])

    def test_clone_is_an_independent_exact_clean_checkout(self):
        with tempfile.TemporaryDirectory() as tmp:
            parent=Path(tmp);source=parent/"source";dest=parent/"candidate";source.mkdir()
            git(source,"init","-q","--initial-branch=staging")
            (source/"article.html").write_text("Reviewed text")
            git(source,"add","article.html");git(source,"commit","-qm","Reviewed staging source")
            oid=git(source,"rev-parse","HEAD");tree=git(source,"rev-parse","HEAD^{tree}")
            clone_frozen_source(source,oid,dest)
            self.assertEqual(git(dest,"rev-parse","HEAD"),oid)
            self.assertEqual(git(dest,"rev-parse","HEAD^{tree}"),tree)
            self.assertEqual(git(dest,"remote"),"")
            self.assertFalse((dest/".git/objects/info/alternates").exists())
            # Neither the worktree nor object files use shared inodes.
            self.assertNotEqual((source/"article.html").stat().st_ino,(dest/"article.html").stat().st_ino)
            object_path=next(p for p in (source/".git/objects").glob("[0-9a-f][0-9a-f]/*") if p.is_file())
            copy_path=dest/object_path.relative_to(source)
            self.assertTrue(copy_path.is_file())
            self.assertNotEqual(object_path.stat().st_ino,copy_path.stat().st_ino)
            (dest/"article.html").write_text("Private candidate edit")
            git(dest,"add","article.html");git(dest,"commit","-qm","Candidate edit")
            self.assertEqual((source/"article.html").read_text(),"Reviewed text")
            self.assertEqual(git(source,"rev-parse","HEAD"),oid)
            self.assertFalse(git(source,"status","--porcelain"))
            (source/"untracked.txt").write_text("Private")
            with self.assertRaises(StageError):clone_frozen_source(source,oid,parent/"rejected")

    def test_scope_is_a_file_breakdown_not_an_article_edit_count(self):
        files=["articles/alpha.html","articles/beta.html","articles/linked.html","index.html",
               "archive.html","archive.json","data.json","feed.xml"]
        result=change_scope({"files":[{"path":p} for p in files]},["alpha","beta"])
        self.assertEqual(result,{"approved_article_pages":2,"linked_article_pages":1,
                                "other_html_pages":2,"structured_data_files":2,
                                "feed_files":1,"other_files":0})
        self.assertEqual(sum(result.values()),len(files))


if __name__=="__main__":unittest.main()
