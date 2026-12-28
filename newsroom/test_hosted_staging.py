"""Fail-closed hosted staging launcher regression tests, without credentials."""
import hashlib
import os
from pathlib import Path
import tempfile
import subprocess
import unittest
from unittest.mock import patch

from remote import hosted_staging as h


class HostedStaging(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name)
        self.repo=self.base/"repo"
        self.repo.mkdir()
        h.git(self.repo,"init","-q","--initial-branch=main")
        (self.repo/"membership-config.js").write_text('url="https://'+h.PRODUCTION_REF+'.supabase.co"')
        (self.repo/".gitignore").write_text("ignored.key\n")
        (self.repo/"ignored.key").write_text("must not copy")
        h.git(self.repo,"add","-A")
        h.git(self.repo,"commit","-qm","source")
        self.commit=h.git(self.repo,"rev-parse","HEAD")
        self.key="sb_publishable_"+"x"*32
        self.url="https://"+h.STAGING_REF+".supabase.co"

    def test_snapshot_exact_tree_and_no_remote_or_ignored_secrets(self):
        h.git(self.repo,"remote","add","origin","https://example.invalid/repo")
        dest=self.base/"snapshot"
        h.snapshot(self.repo,self.commit,dest)
        self.assertEqual(h.git(dest,"rev-parse","HEAD^{tree}"),h.git(self.repo,"rev-parse","HEAD^{tree}"))
        self.assertEqual(h.git(dest,"remote"),"")
        self.assertFalse((dest/"ignored.key").exists())

    def test_snapshot_rejects_wrong_commit_dirty_and_symlink(self):
        with self.assertRaises(h.StageError):
            h.snapshot(self.repo,"0"*40,self.base/"wrong")
        (self.repo/"untracked").touch()
        with self.assertRaises(h.StageError):
            h.snapshot(self.repo,self.commit,self.base/"dirty")
        (self.repo/"untracked").unlink()
        (self.repo/"link").symlink_to("/etc/passwd")
        h.git(self.repo,"add","link")
        h.git(self.repo,"commit","-qm","unsafe link")
        with self.assertRaises(h.StageError):
            h.snapshot(self.repo,h.git(self.repo,"rev-parse","HEAD"),self.base/"link")

    def test_code_refresh_exact_overlay_and_fail_closed_for_public_or_symlink(self):
        (self.repo/"newsroom").mkdir()
        (self.repo/"newsroom"/"editor.py").write_text("original\n")
        h.git(self.repo,"add","-A")
        h.git(self.repo,"commit","-qm","editor baseline")
        old=h.git(self.repo,"rev-parse","HEAD")
        previous=self.base/"previous"
        h.snapshot(self.repo,old,previous)
        (self.repo/"newsroom"/"editor.py").write_text("new code\n")
        (self.repo/"newsroom"/"editor_test.py").write_text("new test\n")
        h.git(self.repo,"add","-A")
        h.git(self.repo,"commit","-qm","code-only update")
        expected=h.git(self.repo,"rev-parse","HEAD")
        paths,delta=h.private_code_delta(self.repo,old,expected)
        self.assertEqual(set(paths),{"newsroom/editor.py","newsroom/editor_test.py"})
        subprocess.run(h.git_cmd(previous,"apply","--index","--check","--binary","-"),
                       env=h.safe_env(),input=delta,check=True)
        subprocess.run(h.git_cmd(previous,"apply","--index","--binary","-"),
                       env=h.safe_env(),input=delta,check=True)
        h.git(previous,"commit","-qm","private update")
        for path in paths:
            self.assertEqual(h.git(previous,"ls-tree","HEAD","--",path),
                             h.git(self.repo,"ls-tree",expected,"--",path))
        self.assertEqual(h.git(previous,"remote"),"")
        (self.repo/"archive.json").write_text("[]")
        h.git(self.repo,"add","-A")
        h.git(self.repo,"commit","-qm","public change")
        with self.assertRaises(h.StageError):
            h.private_code_delta(self.repo,expected,h.git(self.repo,"rev-parse","HEAD"))
        after_public=h.git(self.repo,"rev-parse","HEAD")
        (self.repo/"newsroom"/"link").symlink_to("/etc/passwd")
        h.git(self.repo,"add","-A")
        h.git(self.repo,"commit","-qm","unsafe code link")
        with self.assertRaises(h.StageError):
            h.private_code_delta(self.repo,after_public,h.git(self.repo,"rev-parse","HEAD"))

    def test_private_state_never_inside_repo_and_rejects_unsafe_file(self):
        with self.assertRaises(h.StageError):
            h.private_dir(self.repo/"private",create=True)
        self.assertFalse((self.repo/"private").exists())
        work=h.private_dir(self.base/"private",create=True)
        target=work/"key"
        h.write_private(target,b"test")
        self.assertEqual(h.private_digest(target),hashlib.sha256(b"test").hexdigest())
        target.chmod(0o644)
        with self.assertRaises(h.StageError):
            h.read_private(target)
        target.chmod(0o600)
        (work/"symlink").symlink_to(target)
        with self.assertRaises(h.StageError):
            h.read_private(work/"symlink")

    def test_only_verified_staging_project_and_public_key(self):
        self.assertEqual(h.isolated_project(self.url,self.key,self.repo),h.STAGING_REF)
        for bad in ("https://"+h.PRODUCTION_REF+".supabase.co","https://"+"a"*20+".supabase.co",self.url+"/"):
            with self.assertRaises(h.StageError):
                h.isolated_project(bad,self.key,self.repo)
        with self.assertRaises(h.StageError):
            h.isolated_project(self.url,"sb_secret_"+"x"*32,self.repo)

    def test_first_activation_binds_hash_and_existing_test_auth_user(self):
        receipt={"generation":"1"*40,"key_sha256":"2"*64}
        actor="00000000-0000-4000-8000-000000000001"
        sql=h.activation_sql(h.STAGING_REF,actor,receipt)
        for expected in (actor,"auth.users","editor_backend","operators",receipt["generation"],receipt["key_sha256"],"commit;"):
            self.assertIn(expected,sql)
        self.assertNotIn("on conflict",sql.lower())
        self.assertNotIn(self.key,sql)
        with self.assertRaises(h.StageError):
            h.activation_sql(h.PRODUCTION_REF,actor,receipt)

    def test_env_only_allows_read_only_staging_configuration(self):
        with patch.dict(os.environ,{"GH_TOKEN":"a","GITHUB_TOKEN":"b","TCT_NEWSROOM_SUPABASE_URL":"prod",
             "SUPABASE_SERVICE_ROLE_KEY":"c","BUNNY_API_KEY":"d","TCT_NEWSROOM_ENFORCE":"1","HTTPS_PROXY":"e"}):
            env=h.safe_env()
        for key in ("GH_TOKEN","GITHUB_TOKEN","TCT_NEWSROOM_SUPABASE_URL","SUPABASE_SERVICE_ROLE_KEY","BUNNY_API_KEY","HTTPS_PROXY"):
            self.assertNotIn(key,env)
        self.assertEqual(env["TCT_NEWSROOM_ENFORCE"],"0")
        self.assertEqual(env["TCT_NEWSROOM_SHARED_MEDIA"],"0")
        self.assertEqual(env["GIT_ALLOW_PROTOCOL"],"file")

    def test_exact_codespace_identity_and_private_port(self):
        env={"CODESPACES":"true","GITHUB_REPOSITORY":h.REPO,"CODESPACE_NAME":"friendly-fox-123",
             "GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN":"app.github.dev"}
        name,origin=h.codespace_identity(env)
        self.assertEqual(origin,"https://friendly-fox-123-8766.app.github.dev")
        row={"sourcePort":8766,"visibility":"private","browseUrl":origin}
        self.assertEqual(h.private_port([row],origin),origin)
        for bad in ([],[row,row],[dict(row,visibility="public")],[dict(row,visibility="org")],
                    [dict(row,browseUrl=origin+".evil.invalid")],[dict(row,browseUrl=None)]):
            with self.assertRaises(h.StageError):
                h.private_port(bad,origin)
        with self.assertRaises(h.StageError):
            h.codespace_identity(dict(env,GITHUB_REPOSITORY="other/repo"))


if __name__=="__main__":
    unittest.main()

