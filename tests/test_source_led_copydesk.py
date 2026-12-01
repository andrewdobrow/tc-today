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
