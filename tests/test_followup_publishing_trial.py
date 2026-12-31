import json
import subprocess
from types import SimpleNamespace

from scripts.followup_publishing_trial import (
    EDITORIAL_POLICY, article_text, eligibility, generated_placement_receipt, run, validate_response,
)


def rows(old, new, facts=None):
    return (
        {"phase": "forward_publication", "target_slug": "story", "updated_headline": new,
         "novel_facts": facts or ["verified development"],
         "composition": {"status": "validated", "validation_errors": []}},
        {"slug": "story", "headline": old},
        {"slug": "story", "headline": new},
    )


def page(body):
    return '<html><div class="article-body"><p>' + body + '</p></div></html>'


class FakeEditor:
    def __init__(self, action="new_article", indices=(1,), confidence=.98, reason="Material court development.", fail=False):
        self.messages = self
        self.calls = []
        self.options = []
        self.answer = {"action": action, "confidence": confidence,
                       "novel_fact_indices": list(indices), "reason": reason}
        self.fail = fail

    def with_options(self, **kwargs):
        self.options.append(kwargs)
        return self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail:
            raise TimeoutError("internal provider output")
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=json.dumps(self.answer))],
                               stop_reason="end_turn", usage=SimpleNamespace(input_tokens=50, output_tokens=30))


def prepared(tmp_path, update, before, after, old_body, new_body, extra_updates=(), upstream=()):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "articles").mkdir()
    (repo / "data").mkdir()
    (repo / "archive.json").write_text(json.dumps([before]))
    article = repo / "articles/story.html"
    original, composed = page(old_body), page(new_body)
    article.write_text(original)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-qm", "original"], check=True)
    article.write_text(composed)
    (repo / "archive.json").write_text(json.dumps([after]))
    report = repo / "data/semantic-publication-gate.json"
    report.write_text(json.dumps({"material_updates": [update, *extra_updates],
                                  "pre_generation_materiality_decisions": list(upstream)}))
    snapshot = {p: p.read_bytes() for p in (article, repo / "archive.json", report)}
    return repo, tmp_path / "preview", original, composed, snapshot


def test_second_suspect_murder_charge_not_rejected_by_repeated_words(tmp_path):
    old = "Fort Pierce mother charged with child neglect after infant found in toilet dies"
    new = "Woman charged with murder in death of infant found in Fort Pierce toilet"
    facts = [
        "Police arrested a second defendant, Janayizha Jones, on second-degree murder and evidence-tampering charges.",
        "The mother was granted a $50,000 bond.",
    ]
    update, before, after = rows(old, new, facts)
    assert eligibility(update, before, after) is None
    repo, out, original, composed, snapshot = prepared(
        tmp_path, update, before, after,
        "The mother was arrested on a child-neglect charge after the infant died.",
        "Police arrested Janayizha Jones on second-degree murder charges. She is the second defendant. The mother was previously arrested on a child-neglect charge and granted a $50,000 bond.",
        extra_updates=[update],
    )
    editor = FakeEditor(reason="A second defendant and materially different charges change the case.")
    result = run(repo, out, client=editor, model="gpt-6.1-sol")
    assert len(result["candidates"]) == 1
    assert len(result["decisions"]) == 2
    assert result["decisions"][1]["status"] == "repeated_receipt"
    assert result["model_calls"] == 1
    sent = editor.calls[0]
    assert sent["system"] == EDITORIAL_POLICY
    evidence = json.loads(sent["messages"][0]["content"])
    assert evidence["previous_headline"] == old
    assert evidence["composed_headline"] == new
    assert "child-neglect" in evidence["previous_body"]
    assert "second-degree murder" in evidence["composed_body"]
    assert evidence["verified_novel_facts"][0]["fact"] == facts[0]
    assert editor.options[0]["max_retries"] == 0
    assert editor.options[0]["timeout"] <= 30
    assert not result["publication_changed"]
    assert (out / "story/original.html").read_text() == original
    assert (out / "story/composed-followup-preview.html").read_text() == composed
    assert all(p.read_bytes() == contents for p, contents in snapshot.items())


def test_bond_development_uses_same_editorial_policy(tmp_path):
    old = "Man accused of setting girlfriend on fire in St. Lucie County captured, faces attempted homicide charge"
    new = "$750,000 bond set for St. Lucie County man accused of setting girlfriend on fire"
    update, before, after = rows(old, new, ["Judge set bond at $750,000 and imposed no-contact conditions."])
    repo, out, *_ = prepared(tmp_path, update, before, after, "The man was arrested.",
                             "A judge set a $750,000 bond and imposed no-contact conditions after the arrest.")
    editor = FakeEditor()
    result = run(repo, out, client=editor, model="claude-sonnet-5")
    assert result["decisions"][0]["action"] == "new_article"
    assert editor.calls[0]["thinking"] == {"type": "disabled"}
    assert "don't use a dollar-amount threshold" in editor.calls[0]["system"]


def test_unchanged_headline_can_still_contain_a_major_development(tmp_path):
    update, before, after = rows("City considers development", "City considers development",
                                   ["Council granted final approval."])
    assert eligibility(update, before, after) is None
    repo, out, *_ = prepared(tmp_path, update, before, after, "Council will consider the proposal.",
                             "Council granted final approval for the development.")
    result = run(repo, out, client=FakeEditor(), model="gpt-6.1-sol")
    assert result["summary"] == {"new_article": 1}


def test_routine_update_and_upstream_materiality_are_visible(tmp_path):
    update, before, after = rows("Suspect arrested", "Suspect arrested; court date announced",
                                   ["Court appearance scheduled next week."])
    upstream = [
        {"canonical_slug": "another-story", "source_headline": "$50K bond set",
         "promoted": True, "action": "update_existing_canonical", "reason": "New bond ruling."},
        {"canonical_slug": "story", "promoted": False, "action": "duplicate_use_existing_canonical",
         "reason": "Repeated facts."},
    ]
    repo, out, *_ = prepared(tmp_path, update, before, after, "Suspect arrested.",
                             "Suspect arrested; next court date is next week.", upstream=upstream)
    result = run(repo, out, client=FakeEditor(action="update_existing", reason="Routine court date, no distinct lead."),
                 model="gpt-6.1-sol")
    assert result["candidates"] == []
    assert result["decisions"][0]["reason"] == "Routine court date, no distinct lead."
    assert result["summary"] == {"update_existing": 1}
    assert result["upstream_promotions_without_forward_receipt"] == 1
    assert result["upstream_decisions"][1]["target_has_validated_forward_receipt"] is True
    assert not (out / "story").exists()


def test_safety_and_unvalidated_receipts_are_not_sent_to_model():
    update, before, after = rows("Missing girl reported", "Missing girl found safe")
    assert eligibility(update, before, after)["status"] == "safety_guard"
    update["composition"]["status"] = "held"
    assert eligibility(update, before, after)["action"] == "review_required"
    update, before, after = rows("City considers project", "City approved project")
    update["novel_facts"] = []
    assert eligibility(update, before, after)["action"] == "review_required"


def test_duplicate_does_not_create_preview(tmp_path):
    update, before, after = rows("Suspect arrested", "Police report suspect arrested")
    repo, out, *_ = prepared(tmp_path, update, before, after, "Suspect arrested.", "Suspect arrested.")
    editor = FakeEditor()
    result = run(repo, out, client=editor, model="gpt-6.1-sol")
    assert result["summary"] == {"duplicate": 1}
    assert not result["candidates"]
    assert not editor.calls


def test_model_failure_is_review_required_not_keyword_fallback(tmp_path):
    update, before, after = rows("Suspect arrested", "Suspect charged with murder")
    repo, out, *_ = prepared(tmp_path, update, before, after, "Suspect arrested.", "Suspect charged with murder.")
    result = run(repo, out, client=FakeEditor(fail=True), model="gpt-6.1-sol")
    assert not result["candidates"]
    assert result["decisions"][0]["status"] == "model_error"
    assert "internal provider output" not in json.dumps(result)


def test_budget_exhaustion_reports_receipt_without_call(tmp_path):
    update, before, after = rows("Suspect arrested", "Suspect charged with murder")
    repo, out, *_ = prepared(tmp_path, update, before, after, "Suspect arrested.", "Suspect charged with murder.")
    editor = FakeEditor()
    result = run(repo, out, client=editor, model="gpt-6.1-sol", max_calls=0)
    assert not editor.calls
    assert result["decisions"][0]["status"] == "budget_exhausted"
    assert not result["candidates"]


def test_strict_response_validation_and_low_confidence():
    import pytest
    facts = ["verified fact"]
    valid = {"action": "new_article", "confidence": .9, "reason": "distinct milestone",
             "novel_fact_indices": [1]}
    assert validate_response(json.dumps(valid), facts)["action"] == "new_article"
    with pytest.raises(ValueError):
        validate_response(json.dumps({**valid, "novel_fact_indices": [2]}), facts)
    with pytest.raises(ValueError):
        validate_response(json.dumps({**valid, "novel_fact_indices": []}), facts)
    assert validate_response(json.dumps({**valid, "confidence": .5}), facts)["action"] == "review_required"


def test_only_article_body_is_read_and_decorations_excluded():
    raw = '<html><nav>Menu</nav><div class="article-body"><p>Reporting <strong>text</strong>.</p><aside><p>Other article</p></aside><section class="tct-article-reader-support">Donate</section></div><p>Footer</p></html>'
    assert article_text(raw) == "Reporting text ."
    assert article_text("<html><p>Not editorial copy</p></html>") == ""


def generated_rows():
    old_body, new_body = "Police arrested the suspect.", "A jury convicted the suspect after the arrest."
    update, before, after = rows("Suspect arrested", "Suspect convicted", ["A jury convicted the suspect."])
    update["composition"] = {}
    update["source_url"] = "https://source.example/update"
    materiality = {"status": "validated", "action": "update_existing_canonical",
                   "same_real_world_event": True, "material_new_update": True,
                   "selected_candidate_slug": "story", "novel_facts": update["novel_facts"]}
    update["generated_placement"] = generated_placement_receipt(
        slug="story", headline=after["headline"], source_url=update["source_url"],
        materiality=materiality, context_passed=True, target_authorized=True,
        publishable=True, prior_html=page(old_body), final_html=page(new_body))
    return update, before, after, old_body, new_body


def test_validated_generated_placement_reaches_editor_without_composer(tmp_path):
    update, before, after, old_body, new_body = generated_rows()
    assert update["generated_placement"]
    assert eligibility(update, before, after) is None
    repo, out, *_ = prepared(tmp_path, update, before, after, old_body, new_body)
    editor = FakeEditor()
    result = run(repo, out, client=editor, model="gpt-6.1-sol")
    assert result["model_calls"] == 1
    assert result["summary"] == {"new_article": 1}
    assert not result["publication_changed"]


def test_generated_placement_cannot_attest_to_different_final_copy(tmp_path):
    update, before, after, old_body, new_body = generated_rows()
    repo, out, *_ = prepared(tmp_path, update, before, after, old_body, "The suspect surrendered.")
    editor = FakeEditor()
    result = run(repo, out, client=editor, model="gpt-6.1-sol")
    assert result["decisions"][0]["status"] == "placement_digest_mismatch"
    assert not editor.calls


def test_generated_placement_requires_matching_source_target_and_checks():
    import copy
    update, before, after, *_ = generated_rows()
    for key, value in (("source_url", "https://other.example/update"), ("target_slug", "other"),
                       ("context_passed", False), ("target_authorized", False), ("publishable", False),
                       ("materiality_validated", False), ("before_body_sha256", "")):
        corrupt = copy.deepcopy(update)
        corrupt["generated_placement"][key] = value
        assert eligibility(corrupt, before, after)["action"] == "review_required"


def test_generated_placement_rejects_unvalidated_materiality_and_context():
    data = dict(slug="story", headline="New development", source_url="https://source.example/update",
                materiality={"status": "validated", "action": "update_existing_canonical",
                             "same_real_world_event": True, "material_new_update": True,
                             "selected_candidate_slug": "story", "novel_facts": ["new fact"]},
                context_passed=True, target_authorized=True, publishable=True,
                prior_html=page("Prior context"), final_html=page("New development and prior context"))
    assert generated_placement_receipt(**data)
    assert generated_placement_receipt(**{**data, "context_passed": False}) is None
    assert generated_placement_receipt(**{**data, "target_authorized": False}) is None
    assert generated_placement_receipt(**{**data, "materiality": {**data["materiality"], "status": "held"}}) is None
    assert generated_placement_receipt(**{**data, "materiality": {**data["materiality"], "selected_candidate_slug": "other"}}) is None


def test_historical_calibration_uses_committed_receipt_and_ignores_working_tree(tmp_path):
    from scripts.followup_publishing_trial import run_historical_cases

    update, before, after = rows("Suspect sought", "Suspect arrested", ["Police arrested the suspect."])
    repo, out, *_ = prepared(tmp_path, update, before, after, "Police sought a suspect.", "Police arrested the suspect.")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.com",
                    "commit", "-qm", "validated historical update"], check=True)
    sha = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
    (repo / "articles/story.html").write_text(page("Unrelated current working tree story."))
    (repo / "data/semantic-publication-gate.json").write_text("{}")
    editor = FakeEditor()
    result = run_historical_cases(repo, out, cases=(("fixture-arrest", sha, "story"),),
                                  client=editor, model="gpt-6.1-sol")
    assert result["mode"] == "historical_shadow_calibration"
    assert not result["publication_changed"]
    assert result["summary"] == {"new_article": 1}
    assert result["model_calls"] == 1
    evidence = json.loads(editor.calls[0]["messages"][0]["content"])
    assert evidence["previous_body"] == "Police sought a suspect."
    assert evidence["composed_body"] == "Police arrested the suspect."
    assert (repo / "articles/story.html").read_text() == page("Unrelated current working tree story.")
    assert (repo / "data/semantic-publication-gate.json").read_text() == "{}"
    missing = run_historical_cases(repo, tmp_path / "missing", cases=(("wrong-slug", sha, "wrong"),),
                                   client=editor, model="gpt-6.1-sol")
    assert missing["summary"] == {"review_required": 1}
    assert missing["model_calls"] == 0
    assert len(editor.calls) == 1
