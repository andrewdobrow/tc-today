from pathlib import Path
from types import SimpleNamespace
import json

from tct_engine.prose_quality import repeated_fact_issue, review_copy_batch
from scripts import generate

FIXTURE = json.loads((Path(__file__).parent / "fixtures/stuart_ups_pokemon_padding_nov30_2026.json").read_text())


class Client:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.calls = []
        self.messages = SimpleNamespace(create=self.create)

    def create(self, **kwargs):
        self.calls.append(kwargs)
        response = next(self.replies)
        if isinstance(response, Exception):
            raise response
        return SimpleNamespace(content=[SimpleNamespace(text=json.dumps(response))])


def article():
    return {"headline": FIXTURE["headline"], "teaser": FIXTURE["teaser"],
            "body": FIXTURE["original_generated_body"], "article_text": FIXTURE["source"],
            "source_title": FIXTURE["source_title"], "source_quality": "full",
            "source_word_count": 231}


def repaired():
    return {"repairs": [{"index": 0, "headline": FIXTURE["headline"],
                         "teaser": FIXTURE["teaser"], "body": FIXTURE["corrected_body"]}]}


def verdict(result, reason):
    return {"reviews": [{"index": 0, "verdict": result, "reason": reason}]}


def test_real_padded_article_rejected_and_concise_rewrite_accepted():
    bad = article()
    assert generate._article_padding_issue(bad["body"]) is not None
    good = dict(bad, body=FIXTURE["corrected_body"])
    assert repeated_fact_issue(good["body"]) is None
    assert generate._article_copydesk_diagnostics(good)["passed"]
    assert generate._publishable_article(good, hero=True)


def test_semantic_rejection_repaired_and_rechecked():
    item = article()
    client = Client([verdict("hold", "Repeated sale and recovery; unclear chronology"),
                     repaired(), verdict("pass", "Distinct facts, clear sequence")])
    assert review_copy_batch([item], client=client, model="test")
    assert item["body"] == FIXTURE["corrected_body"]
    assert "Repeated sale and recovery" in client.calls[1]["messages"][0]["content"]
    assert FIXTURE["source"][:100] in client.calls[1]["messages"][0]["content"]
    assert len(client.calls) == 3
    assert review_copy_batch([item], client=client, model="test")
    assert len(client.calls) == 3


def test_deterministic_rejection_also_repaired_then_reviewed():
    item = article()
    client = Client([repaired(), verdict("pass", "Clear verified sequence")])
    validate = lambda candidate: "Repeated facts" if candidate["body"] == FIXTURE["original_generated_body"] else ""
    assert review_copy_batch([item], client=client, model="test", validate=validate)
    assert item["body"] == FIXTURE["corrected_body"]
    assert len(client.calls) == 2


def test_rejected_revision_not_published_and_no_unbounded_retry():
    item = article()
    client = Client([verdict("hold", "Repetitive"), repaired(), verdict("hold", "Still unclear")])
    assert not review_copy_batch([item], client=client, model="test")
    assert item["body"] == FIXTURE["original_generated_body"]
    assert "Still unclear" in item["_prose_review_hold"]
    assert not review_copy_batch([item], client=client, model="test")
    assert len(client.calls) == 3


def test_review_unavailable_retried_once_never_publishes_unverified():
    item = article()
    client = Client([RuntimeError("network"), RuntimeError("network")])
    assert not review_copy_batch([item], client=client, model="test")
    assert item["_prose_review_hold"] == "review_unavailable"
    assert len(client.calls) == 2


def test_inline_source_link_removed_without_cutting_later_facts():
    text = generate._focus_extracted_source_text(FIXTURE["source"], {"title": FIXTURE["source_title"], "source_url": FIXTURE["source_url"]})
    assert "See also:" not in text
    assert "$40,000 bond" in text
    assert "sold a few packs" in text


def test_production_copydesk_repairs_real_story(monkeypatch):
    item = article()
    client = Client([repaired(), verdict("pass", "Clear and complete")])
    monkeypatch.setattr(generate, "_PRODUCTION_PROSE_REVIEW", True)
    monkeypatch.setattr(generate, "client", client)
    assert generate._review_production_copy([item])
    assert item["body"] == FIXTURE["corrected_body"]
    assert generate._publishable_article(item, hero=True)
    assert len(client.calls) == 2
    assert generate._review_production_copy([item])
    assert len(client.calls) == 2


def test_copyedit_preserves_recommendation_and_future_updates(tmp_path):
    from scripts.repair_stuart_ups_copyedit import repair, CONFIG
    config = json.loads((Path(__file__).parents[1] / CONFIG).read_text())
    (tmp_path / "data").mkdir()
    (tmp_path / CONFIG).write_text(json.dumps(config), encoding="utf-8")
    (tmp_path / "articles").mkdir()
    page = tmp_path / "articles" / (config["slug"] + ".html")
    recommendation = '<!-- TCT_ARTICLE_INLINE_RECOMMENDATION_START --><aside>Read next</aside><!-- TCT_ARTICLE_INLINE_RECOMMENDATION_END -->'
    body = "".join("<p>" + p + "</p>" for p in config["old_body"].split("\n\n"))
    page.write_text('<div class="article-body">' + body + recommendation + '</div>', encoding="utf-8")
    archive = tmp_path / "archive.json"
    archive.write_text(json.dumps([{"slug":config["slug"], "headline":config["headline"],
                                    "teaser":config["old_teaser"], "article_word_count":388}]), encoding="utf-8")
    assert repair(tmp_path) == 2
    assert recommendation in page.read_text()
    assert "That contact brought cards" not in page.read_text()
    assert json.loads(archive.read_text())[0]["article_word_count"] < 170
    assert repair(tmp_path) == 0
    updated = '<div class="article-body"><p>A later substantive update.</p></div>'
    page.write_text(updated, encoding="utf-8")
    assert repair(tmp_path) == 0
    assert page.read_text() == updated
    page.write_text('<meta http-equiv="refresh" content="0;url=/other">', encoding="utf-8")
    assert repair(tmp_path) == 0


PALM_OLD = "Palm City house fire that burned homeowner ruled accidental"
PALM_NEW = "Palm City house fire that injured homeowner ruled accidental"


def palm_city_draft():
    body = (
        "Martin County Fire Rescue’s fire prevention team and the State Fire Marshal "
        "determined that a Palm City house fire that left a homeowner with minor hand "
        "burns Saturday night was accidental.\n\n"
        "The fire appeared to have started in the garage, where firefighters were able "
        "to largely contain the flames."
    )
    return {"headline": PALM_OLD, "teaser": "The homeowner suffered minor hand burns.",
            "body": body, "article_text": body, "canonical_slug": "palm-city-fire",
            "_canonical_context_headline": "Palm City house fire leaves homeowner with minor burns"}


def test_independent_copydesk_accepts_and_rechecks_headline_repair():
    item = palm_city_draft()
    repair = {"repairs": [{"index": 0, "headline": PALM_NEW,
                           "body": item["body"], "teaser": item["teaser"]}]}
    client = Client([verdict("hold", "Awkward headline wording"), repair,
                     verdict("pass", "Natural and accurate headline")])
    checked = []
    def validate(candidate):
        checked.append(candidate["headline"])
        return ""
    assert review_copy_batch([item], client=client, model="test", validate=validate)
    assert item["headline"] == PALM_NEW
    assert item["canonical_slug"] == "palm-city-fire"
    assert item["body"] == palm_city_draft()["body"]
    assert checked == [PALM_OLD, PALM_NEW]
    final_payload = json.loads(client.calls[-1]["messages"][0]["content"].rsplit("\n\n", 1)[1])
    assert final_payload[0]["headline"] == PALM_NEW
    assert len(client.calls) == 3
    assert review_copy_batch([item], client=client, model="test", validate=validate)
    assert len(client.calls) == 3


def test_headline_repair_that_fails_validation_never_changes_original():
    item = palm_city_draft()
    repair = {"repairs": [{"index": 0, "headline": "Palm City homeowner killed in deliberate fire",
                           "body": item["body"], "teaser": item["teaser"]}]}
    client = Client([verdict("hold", "Awkward headline"), repair])
    validate = lambda candidate: "Unsupported fatality and cause" if "killed" in candidate["headline"] else ""
    assert not review_copy_batch([item], client=client, model="test", validate=validate)
    assert item["headline"] == PALM_OLD
    assert "Unsupported fatality" in item["_prose_review_hold"]
    assert len(client.calls) == 2


def test_headline_repair_that_fails_independent_review_never_changes_original():
    item = palm_city_draft()
    repair = {"repairs": [{"index": 0, "headline": PALM_NEW,
                           "body": item["body"], "teaser": item["teaser"]}]}
    client = Client([verdict("hold", "Awkward wording"), repair,
                     verdict("hold", "Headline still needs work")])
    assert not review_copy_batch([item], client=client, model="test")
    assert item["headline"] == PALM_OLD
    assert "Headline still needs work" in item["_prose_review_hold"]
