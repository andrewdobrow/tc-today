"""UI-level metadata regression in the browser script, with no dependency on network."""
from pathlib import Path
import shutil
import subprocess
import unittest
from newsroom import EDITOR_JS

class PhotoEditorTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"),"Node.js is required for editor script fixture")
    def test_per_photo_metadata_and_replacements(self):
        start=EDITOR_JS.index("(() => {\n const field=document.querySelector('#carousel_json')")
        end=EDITOR_JS.index("\n})();",start)+len("\n})();")
        result=subprocess.run(["node",str(Path(__file__).with_name("test_photo_editor.js"))],
                              input=EDITOR_JS[start:end],text=True,capture_output=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stderr)
