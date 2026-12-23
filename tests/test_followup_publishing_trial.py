import json
import subprocess
from types import SimpleNamespace

from scripts.followup_publishing_trial import (
    EDITORIAL_POLICY, article_text, eligibility, run, validate_response,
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
