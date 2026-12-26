import unittest
from public_artifact import build, ArtifactError
from private_release import PrivateReleaseStore
import test_public_artifact

class PrivateReleaseTests(unittest.TestCase):
    def test_exact_rollback_stale_pointer_and_tamper(self):
        f=test_public_artifact.ArtifactTests();f.setUp()
        try:
            store=PrivateReleaseStore(f.base/"releases")
            old=build(f.root,f.bundle)
            a=store.register(f.root,f.bundle)
            self.assertEqual(a,old["fingerprint"])
            first=store.switch(store.pointer(),a)
            (f.root/"index.html").write_text("<h1>Private candidate</h1>")
            candidate=f.base/"candidate"
            build(f.root,candidate)
            b=store.register(f.root,candidate)
            self.assertNotEqual(a,b)
            second=store.switch(first,b)
            with self.assertRaises(ArtifactError):store.switch(first,a)
            restored=store.switch(second,a,rollback=True)
            self.assertEqual(restored["active"],a)
            self.assertEqual(restored["generation"],3)
            self.assertEqual((store.path/a/"site/index.html").read_text(),f.files["index.html"])
            with self.assertRaises(ArtifactError):store.switch(restored,"../unsafe")
            (store.path/b/"site/index.html").write_text("tampered")
            with self.assertRaises(ArtifactError):store.switch(restored,b)
            self.assertEqual(store.pointer(),restored)
        finally:f.tearDown()
