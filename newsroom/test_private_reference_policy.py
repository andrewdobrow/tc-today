import json
import unittest
from private_reference_policy import recognized_private_reference

def audience_report_fixture(slug):
    discovery=dict(eligible_canonical_articles=1,contextual_links=0,
                   no_incoming_article_recommendation=[slug],missing_from_sitemap=[],
                   long_headline_review=[],description_review=[])
    return dict(city_pages={},archive={},article_search=True,news_tip=True,events={},
                story_index=1,discovery_hubs={},articles={},preferred_static={},homepage={},
                navigation={},sitemap={},discovery_sitemap={},discovery_audit=discovery,
                event_lifecycle={"failures":0},assets={},validation={"checked_articles":1,"failures":0})


class PrivateReferenceTests(unittest.TestCase):
    def test_generated_audience_reports_are_private_diagnostics_only(self):
        from public_artifact import allowed
        doc=audience_report_fixture("2026-12-21-road-closures")
        audit=doc["discovery_audit"]
        paths={"data/audience-features-report.json":doc,"data/discovery-audit.json":audit}
        for path,record in paths.items():
            self.assertFalse(allowed(path))
            self.assertTrue(recognized_private_reference(path,json.dumps(record)))
        self.assertFalse(recognized_private_reference("data/story-index.json",json.dumps(audit)))
        self.assertFalse(recognized_private_reference("data/unknown-report.json",json.dumps(audit)))
        for bad in (dict(audit,unexpected="value"),dict(audit,contextual_links=True),
                    dict(audit,missing_from_sitemap=["https://example.test"]),
                    dict(audit,no_incoming_article_recommendation=["a","a"])):
            self.assertFalse(recognized_private_reference("data/discovery-audit.json",json.dumps(bad)))
            self.assertFalse(recognized_private_reference("data/audience-features-report.json",json.dumps(dict(doc,discovery_audit=bad))))
        self.assertFalse(recognized_private_reference("data/audience-features-report.json",json.dumps(dict(doc,validation={"checked_articles":1,"failures":1}))))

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


    def test_reviewed_media_reference_reports_are_excluded_and_versioned(self):
        contract=dict(allowed_write_outcome="same_event_verified",candidate_outcome="possible_relationship",
                      candidate_write_authority=False,confidence_is_probability=False)
        identity=dict(schema_version=2,policy="candidate_retrieval_is_not_canonical_write_authority",
                      passed=True,summary={},authority_contract=contract,violations=[],matches=[])
        reports={
            "canonical-hero-freshness-contract.json":dict(version="1.2",passed=True,action="reselected",
                before={},after={},fresh_candidates=[],same_run_material_update_candidates=[],full_archive_candidate_pool={}),
            "cross-source-update-identity.json":identity,
            "event-identity-authority.json":identity,
            "editorial_activation.json":dict(activation_version="1.1",requested_mode="enforce",
                effective_mode="enforce",preflight_passed=True,preflight_reasons=[],kill_switch=False,
                circuit_breaker_tripped=False,current_regression_gate_passed=True,
                publication_behavior_changed=False,applied_action_count=0,recommendations=[],
                applied_actions=[],enforcement_allowlist=[],observe_only_capabilities=[]),
            "front-page-hero-selection.json":dict(version="1.11.3.4",selection_reason="reviewed",selected={},candidates=[]),
            "semantic-publication-gate-cache.json":dict(schema_version=1,gate_version="2.0",entries={}),
            "story-suppression-report.json":dict(schema_version=5,report_type="actual_guarded_suppressions_only",
                minimum_confidence=95,suppressions_this_run=0,retained_suppressions=0,suppressions=[]),
        }
        for path,report in reports.items():
            with self.subTest(path=path):
                self.assertTrue(recognized_private_reference("data/"+path,json.dumps(report)))
                self.assertFalse(recognized_private_reference("data/unknown-"+path,json.dumps(report)))
                version=next(k for k in ("version","schema_version","activation_version") if k in report)
                self.assertFalse(recognized_private_reference("data/"+path,json.dumps(dict(report,**{version:"unknown"}))))
        for path in ("cross-source-update-identity.json","event-identity-authority.json"):
            self.assertFalse(recognized_private_reference("data/"+path,json.dumps(dict(identity,violations=[{}]))))
            forged=dict(contract,candidate_write_authority=0)
            self.assertFalse(recognized_private_reference("data/"+path,json.dumps(dict(identity,authority_contract=forged))))
            self.assertFalse(recognized_private_reference("data/"+path,json.dumps(dict(identity,authority_contract=dict(contract,candidate_write_authority=True)))))
        a=reports["editorial_activation.json"]
        self.assertFalse(recognized_private_reference("data/editorial_activation.json",json.dumps(dict(a,applied_action_count=1))))
        self.assertFalse(recognized_private_reference("data/editorial_activation.json",json.dumps(dict(a,publication_behavior_changed=True))))
        r=reports["story-suppression-report.json"]
        self.assertFalse(recognized_private_reference("data/story-suppression-report.json",json.dumps(dict(r,retained_suppressions=1))))


    def test_material_update_invariant_is_private_passed_source_bound_evidence(self):
        path="data/material-update-publication-invariant.json"
        doc=dict(schema_version=3,policy="every_selected_validated_material_update_must_commit_and_advance_headline_unless_explicitly_source_bound_held",passed=True,
                 selected_canonical_count=1,waived_canonical_count=1,partial_waiver_count=0,
                 expected_canonical_count=0,applied_canonical_count=0,missing_canonical_count=0,
                 stale_headline_count=0,retained_advanced_headline_count=0,
                 retained_advanced_headlines=[],expected=[],partial_waivers=[],applied_target_slugs=[],
                 missing_target_slugs=[],stale_headlines=[],
                 waived=[dict(canonical_slug="2026-12-21-example",
                             selected_source_urls=["https://example.com/source"],
                             waived_source_urls=["https://example.com/source"],
                             reasons=["editorial_hold"])])
        def check(d=doc,p=path):return recognized_private_reference(p,json.dumps(d))
        self.assertTrue(check())
        self.assertFalse(check(p="data/unknown-material-update-publication-invariant.json"))
        for k,bad in (("schema_version",4),("passed",False),("passed",1),("policy","unknown"),
                      ("selected_canonical_count",2),("waived_canonical_count",0),
                      ("missing_canonical_count",1),("stale_headline_count",1),
                      ("waived",[dict(doc["waived"][0],waived_source_urls=[])]),
                      ("waived",[dict(doc["waived"][0],selected_source_urls=["a","b"],waived_source_urls=["a"])])):
            with self.subTest(field=k):
                self.assertFalse(check(dict(doc,**{k:bad})))
        applied=dict(doc,waived=[],waived_canonical_count=0,expected_canonical_count=1,
                     expected=[{"canonical_slug":"2026-12-21-example"}],
                     applied_canonical_count=1,applied_target_slugs=["2026-12-21-example"])
        self.assertTrue(check(applied))
        self.assertFalse(check(dict(applied,applied_target_slugs=["unrelated"])))
