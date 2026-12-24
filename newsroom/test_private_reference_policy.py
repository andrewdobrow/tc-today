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


    def test_healthy_observability_with_reviewed_activation(self):
        path = "data/editorial_observability.json"
        action = dict(action="suppress_duplicate", evidence="guarded_same_story_stage_95",
                      enforceable=True, placement="hero")
        activation = dict(activation_version="1.1", requested_mode="enforce",
                          effective_mode="enforce", preflight_passed=True,
                          preflight_reasons=[], kill_switch=False, circuit_breaker_tripped=False,
                          current_regression_gate_passed=True, publication_behavior_changed=True,
                          applied_action_count=1, maximum_actions_per_run=8,
                          placements_before=3, placements_after=2, applied_actions=[action])
        doc = dict(schema_version=44, audit={}, engine={}, stories={}, mode="enforce",
                   status="healthy", publication_behavior_changed=True, activation=activation)
        def check(): return recognized_private_reference(path, json.dumps(doc))
        self.assertTrue(check())
        for k, bad in (("schema_version", 45), ("status", "degraded"), ("mode", "shadow"),
                       ("publication_behavior_changed", 1), ("activation", None)):
            with self.subTest(top_level=k):
                value = doc[k]
                doc[k] = bad
                self.assertFalse(check())
                doc[k] = value
        for k, bad in (("activation_version", "1.2"), ("requested_mode", "shadow"),
                       ("effective_mode", "shadow"), ("preflight_passed", 1),
                       ("preflight_reasons", ["unresolved"]), ("kill_switch", True),
                       ("circuit_breaker_tripped", True), ("current_regression_gate_passed", False),
                       ("publication_behavior_changed", False), ("applied_action_count", 2),
                       ("maximum_actions_per_run", 9), ("placements_after", 3),
                       ("applied_actions", [])):
            with self.subTest(activation=k):
                value = activation[k]
                activation[k] = bad
                self.assertFalse(check())
                activation[k] = value
        for k, bad in (("action", "publish_follow_up"), ("action", []),
                       ("evidence", "unknown_rule"), ("evidence", {}),
                       ("enforceable", 1), ("placement", "article")):
            with self.subTest(action=k):
                value = action[k]
                action[k] = bad
                self.assertFalse(check())
                action[k] = value
        self.assertFalse(recognized_private_reference("data/new-report.json", json.dumps(doc)))
        doc["publication_behavior_changed"] = False
        del doc["activation"]
        self.assertTrue(check())
        doc["status"] = "degraded"
        self.assertFalse(check())
