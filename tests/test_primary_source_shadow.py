from datetime import date
from types import SimpleNamespace
import pytest
from scripts.primary_source_shadow import Budget, calendar_meetings, meeting_items, evidence_ok, allowed

def test_calendar_rejects_old_cancelled_external():
    html = """<table>
    <tr><td>City Council 11/23/2026</td><td><a href="MeetingDetail.aspx?ID=1">Meeting details</a></td></tr>
    <tr><td>City Council 11/23/2026 Canceled</td><td><a href="MeetingDetail.aspx?ID=2">Meeting details</a></td></tr>
    <tr><td>City Council 8/23/2026</td><td><a href="MeetingDetail.aspx?ID=3">Meeting details</a></td></tr>
    <tr><td>City Council 11/24/2026</td><td><a href="https://example.com/MeetingDetail.aspx">Meeting details</a></td></tr></table>"""
    rows = calendar_meetings(html, "https://psl.legistar.com/Calendar.aspx", "psl", date(2026, 11, 28))
    assert len(rows) == 1 and rows[0]["url"].endswith("ID=1")
    assert not allowed("https://psl.legistar.com.example.com/", "psl")

def test_meeting_items_select_substantive_records():
    meeting = {"url":"https://psl.legistar.com/MeetingDetail.aspx?ID=1", "date":"2026-11-23"}
    html = """<table><tr><td><a href="LegislationDetail.aspx?ID=1">2026-1</a></td><td>Award contract for road intersection improvements</td></tr>
    <tr><td><a href="LegislationDetail.aspx?ID=2">2026-2</a></td><td>Approval of minutes and agenda</td></tr></table>"""
    rows = meeting_items(html, meeting, "psl")
    assert len(rows) == 1 and rows[0]["file"] == "2026-1"

def test_claim_requires_literal_document_evidence():
    docs = [{"id":"record","text":"Staff recommends a contract of $100,000 for road work."}]
    draft = {"headline":"Road project proposed","paragraphs":[{"text":"Staff proposes a contract.","evidence":[{"source_id":"record","quote":"Staff recommends a contract of $100,000"}]}]}
    assert evidence_ok(draft, docs)
    draft["paragraphs"][0]["evidence"][0]["quote"] = "Council approved a contract of $100,000"
    assert not evidence_ok(draft, docs)

def test_budget_reserves_before_call_and_never_calls_when_over_limit():
    class Responses:
        def create(self, **kwargs):
            raise AssertionError("must not call model")
    budget = Budget(SimpleNamespace(responses=Responses()), cap=0.01)
    with pytest.raises(RuntimeError, match="Budget preflight"):
        budget.ask("draft", "instructions", {"text":"x"*10000}, 1000)
    assert not budget.calls

def test_actual_usage_is_reported():
    class Responses:
        def create(self, **kwargs):
            return SimpleNamespace(status="completed", output_text='{"ok":true}', usage=SimpleNamespace(input_tokens=1000,output_tokens=100))
    budget = Budget(SimpleNamespace(responses=Responses()))
    assert budget.ask("selection", "instructions", {}, 1000) == {"ok":True}
    assert budget.spent == pytest.approx(0.003)
    assert budget.calls[0]["input_tokens"] == 1000


def test_json_mode_instruction_is_in_input_and_not_only_system():
    class Responses:
        def create(self, **kwargs):
            assert kwargs["text"]["format"]["type"] == "json_object"
            assert "json" in kwargs["input"].lower()
            assert kwargs["input"].startswith("Return a valid JSON object")
            return SimpleNamespace(status="completed", output_text='{"assignments":[]}', usage=SimpleNamespace(input_tokens=1000,output_tokens=100))
    budget = Budget(SimpleNamespace(responses=Responses()))
    assert budget.ask("assignment", "Choose assignments", {"candidates":[]}, 1000) == {"assignments":[]}


def test_invalid_request_not_counted_as_completed_model_spend():
    class InvalidRequest(Exception):
        status_code = 400
    class Responses:
        def create(self, **kwargs):
            raise InvalidRequest("invalid request")
    budget = Budget(SimpleNamespace(responses=Responses()))
    with pytest.raises(InvalidRequest):
        budget.ask("assignment", "Select", {}, 1000)
    assert budget.spent == pytest.approx(0.0)
    assert budget.calls[0]["status"] == "rejected"
    assert budget.calls[0]["estimated_usd"] == 0.0


def test_ambiguous_transport_error_preserves_budget_reservation():
    class Responses:
        def create(self, **kwargs):
            raise TimeoutError("unknown usage")
    budget = Budget(SimpleNamespace(responses=Responses()))
    with pytest.raises(TimeoutError):
        budget.ask("assignment", "Select", {}, 1000)
    assert budget.spent > 0.0
    assert budget.calls[0]["status"] == "usage_unknown_reservation_retained"
