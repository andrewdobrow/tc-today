from pathlib import Path
from scripts import primary_source_shadow as shadow
from tct_engine.policy_reporting import related_policy_records, POLICY_RESEARCH_STANDARD, POLICY_WRITING_STANDARD, POLICY_REVIEW_STANDARD
from tct_engine.prose_quality import REVIEW_PROMPT, REPAIR_PROMPT

ROOT = Path(__file__).resolve().parents[1]

def candidate(title, url, jurisdiction="Fort Pierce"):
    return {"title": title, "url": url, "jurisdiction": jurisdiction,
            "client": "fort_pierce_news", "meeting": {"date": "2026-12-01"}}

def test_related_records_are_local_specific_and_bounded():
    item = candidate("Fort Pierce seeks public input on food truck ordinance changes", "https://cityoffortpierce.com/a")
    good = candidate("Food truck ordinance discussion", "https://cityoffortpierce.com/b")
    unrelated = candidate("Billboard ordinance changes", "https://cityoffortpierce.com/c")
    outside = candidate("Food truck ordinance discussion", "https://cityoffortpierce.com/d", "Stuart")
    assert related_policy_records(item, [item, good, unrelated, outside]) == [good]
    assert related_policy_records(item, [good], limit=0) == []

def test_context_is_labeled_and_ocr_excluded(monkeypatch):
    item = candidate("Food truck ordinance changes", "https://cityoffortpierce.com/a")
    good = candidate("Food truck ordinance discussion", "https://cityoffortpierce.com/b")
    monkeypatch.setattr(shadow, "record", lambda *a, **k: [
        {"id":"staff", "url":good["url"], "text":"Documented rationale. " * 250},
        {"id":"ocr", "url":good["url"], "text":"Unverified text. " * 20, "ocr_transcription":True}])
    docs = shadow.policy_context_documents(None, item, [good], [])
    assert len(docs) == 1 and docs[0]["context_only"] is True
    assert docs[0]["id"] == "context1-staff" and len(docs[0]["text"]) <= 3000
    assert shadow.policy_context_documents(None, item, [good], [], deadline=0) == []

def test_shared_policy_standards_reach_all_editorial_stages():
    assert POLICY_RESEARCH_STANDARD in shadow.SELECT
    assert POLICY_WRITING_STANDARD in shadow.DRAFT
    assert POLICY_REVIEW_STANDARD in shadow.VERIFY
    assert POLICY_REVIEW_STANDARD in REVIEW_PROMPT
    assert POLICY_WRITING_STANDARD in REPAIR_PROMPT
    generator = (ROOT / "scripts/generate.py").read_text()
    assert '+ POLICY_WRITING_STANDARD' in generator
    assert '{POLICY_RESEARCH_STANDARD}' in generator
    assert 'policy-reporting-depth-v1' in generator
