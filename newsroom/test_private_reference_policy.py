import json
import unittest
from private_reference_policy import recognized_private_reference

class PrivateReferenceTests(unittest.TestCase):
    def test_exact_path_version_shape_and_public_exclusion(self):
        path = "data/story-registry.json"
        doc = dict(schema_version=7.1, article_to_story={}, stories=[],
                   registry_role="authoritative-persistent-editorial-memory",
                   archive_immutable=True, public_urls_changed=False)
        def check(p=path): return recognized_private_reference(p, json.dumps(doc))
        self.assertTrue(check())
        self.assertFalse(check("data/unknown-report.json"))
        self.assertFalse(check("data/story-index.json"))
        doc["schema_version"] = "7.1"
        self.assertFalse(check())
        doc["schema_version"] = 7.1
        doc["archive_immutable"] = 1
        self.assertFalse(check())
        doc["archive_immutable"] = True
        del doc["stories"]
        self.assertFalse(check())
        self.assertFalse(recognized_private_reference(path,b"{"))
