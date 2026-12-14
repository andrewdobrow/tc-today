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


def test_freshness_requires_real_recent_hook():
    from scripts.primary_source_shadow import freshness
    today = date(2026, 11, 28)
    assert freshness({"meeting":{"date":"2026-11-17"}}, today)["kind"] == "background_only"
    assert freshness({"meeting":{"date":"2026-11-25"}}, today)["kind"] == "recent_meeting"
    assert freshness({"meeting":{"date":"2026-11-23"}}, today)["kind"] == "recent_meeting"
    assert freshness({"meeting":{"date":"2026-11-22"}}, today)["kind"] == "background_only"
    assert freshness({"meeting":{"date":"2026-12-02"}}, today)["kind"] == "upcoming_or_today"
    assert freshness({"meeting":{"date":"2026-11-17"}}, today, [date(2026,11,27)])["kind"] == "recent_record_change"
    assert freshness({"meeting":{"date":"2026-11-17"}}, today, [date(2026,11,29)])["kind"] == "background_only"


def test_official_dates_exclude_file_creation_and_future_dates():
    from bs4 import BeautifulSoup
    from scripts.primary_source_shadow import official_record_dates
    soup = BeautifulSoup("<table><tr><td>File created:</td><td>11/28/2026</td></tr><tr><td>Final Action:</td><td>11/27/2026</td></tr><tr><td>Last updated:</td><td>12/01/2026</td></tr></table>", "html.parser")
    assert official_record_dates(soup, date(2026,11,28)) == [date(2026,11,27)]


def test_attachment_discovery_includes_bulletin_and_full_text_and_blocks_external():
    from bs4 import BeautifulSoup
    from scripts.primary_source_shadow import attachment_choices
    soup = BeautifulSoup('<a href="View.ashx?ID=1">2026 Population Technical Bulletin</a><a href="LegislationText.aspx?ID=2">Legislation Text</a><a href="View.ashx?ID=3">Appendix A</a><a href="https://example.com/View.ashx?ID=4">Staff report</a>', "html.parser")
    result = attachment_choices(soup, "https://martin.legistar.com/LegislationDetail.aspx", "martin", "2026 Population Technical Bulletin")
    assert len(result) == 3
    assert any("Bulletin" in label for _, label in result)
    assert any("LegislationText.aspx" in url for url, _ in result)
    assert all("example.com" not in url for url, _ in result)


def test_expanded_sources_and_municipal_freshness():
    from scripts.primary_source_shadow import SOURCES, municipal_packets, AGENDA_SOURCES, allowed
    assert SOURCES["ircgov"] == "Indian River County"
    base = AGENDA_SOURCES["vero"][1]
    html = '<a href="/AgendaCenter/ViewFile/Agenda/_12012026-22">Council agenda</a><a href="/AgendaCenter/ViewFile/Agenda/_11172026-21">Old agenda</a><a href="https://example.org/AgendaCenter/ViewFile/Agenda/_12012026-22">Fake</a>'
    rows = municipal_packets(html, base, "vero", date(2026,11,28))
    assert len(rows) == 1
    assert rows[0]["meeting"]["date"] == "2026-12-01"
    assert not allowed("https://www.covb.org:444/AgendaCenter", "vero")


def test_routine_public_record_is_not_a_story():
    from scripts.primary_source_shadow import substantial_candidate, packet_items
    assert not substantial_candidate("Utility box artwork selection")
    assert not substantial_candidate("Approval of minutes for budget meeting")
    assert substantial_candidate("Proposed water utility rate increase affecting residential customers")
    packet = {"url":"https://www.covb.org/AgendaCenter/ViewFile/Agenda/_12012026-22", "meeting":{"date":"2026-12-01"}}
    rows = packet_items("1. Approval of minutes for the budget meeting\n2. Proposed water utility rate increase affecting all residential customers. Staff recommends phased increases beginning January.", packet)
    assert len(rows) == 1
    assert "rate increase" in rows[0]["title"]


def test_shadow_duplicate_uses_production_adjudication(monkeypatch):
    from scripts.primary_source_shadow import duplicate_review
    from tct_engine import semantic_publication_gate as gate
    captured = {}
    def review(client, *, incoming, candidates, **kwargs):
        captured["candidates"] = candidates
        return {"action": gate.ACTION_DUPLICATE, "reason":"same official item"}
    monkeypatch.setattr(gate, "adjudicate_candidates", review)
    item = {"title":"Bridge Road purchase", "url":"https://martin.legistar.com/LegislationDetail.aspx?ID=42"}
    draft = {"headline":"County considers buying Bridge Road land","paragraphs":[{"text":"The county considers a purchase."}]}
    archive = [{"slug":"existing", "headline":"Bridge Road purchase", "date":"2026-11-20","source_url":"https://martin.legistar.com/LegislationDetail.aspx?GUID=x&ID=42"}]
    result = duplicate_review(item,draft,archive,None,date(2026,11,28))
    assert result["action"] == gate.ACTION_DUPLICATE
    assert captured["candidates"][0]["slug"] == "existing"


def test_shadow_related_followup_stays_held(monkeypatch):
    from scripts.primary_source_shadow import duplicate_review
    from tct_engine import semantic_publication_gate as gate
    monkeypatch.setattr(gate, "adjudicate_candidates", lambda *args, **kwargs: {"action":gate.ACTION_NEW,"same_real_world_event":True})
    item = {"title":"Bridge Road purchase", "url":"https://martin.legistar.com/LegislationDetail.aspx?ID=42"}
    draft = {"headline":"County considers buying land","paragraphs":[{"text":"The county considers a purchase."}]}
    assert duplicate_review(item,draft,[],None,date(2026,11,28))["action"] == gate.ACTION_HOLD

def test_civicclerk_uses_dated_official_packets_and_minutes():
    import json
    from scripts.primary_source_shadow import civicclerk_packets, civicclerk_url, allowed
    today = date(2026,11,28)
    events = {"value":[
        {"eventName":"County Commission","startDateTime":"2026-11-23T18:00:00Z","publishedFiles":[{"type":"Agenda Packet","fileId":11},{"type":"Minutes","fileId":12}]},
        {"eventName":"Planning Commission","startDateTime":"2026-12-02T18:00:00Z","publishedFiles":[{"type":"Agenda Packet","fileId":13}]},
        {"eventName":"Canceled meeting","startDateTime":"2026-12-02T18:00:00Z","publishedFiles":[{"type":"Agenda","fileId":14}]},
        {"eventName":"Old meeting","startDateTime":"2026-11-22T18:00:00Z","publishedFiles":[{"type":"Minutes","fileId":15}]},
        {"eventName":"Untrusted link","startDateTime":"2026-12-02T18:00:00Z","publishedFiles":[{"type":"Agenda","fileId":"https://example.org"}]}
    ]}
    rows = civicclerk_packets(json.dumps(events), "slc_clerk", today)
    assert len(rows) == 2
    assert rows[0]["document_type"] == "agenda packet"
    assert rows[1]["document_type"] == "minutes"
    assert "fileId=12" in rows[1]["url"]
    assert all(allowed(row["url"], "slc_clerk") for row in rows)
    assert not allowed("https://stluciecofl.api.civicclerk.com.example.org/", "slc_clerk")
    assert "2026-11-22" in civicclerk_url("https://stluciecofl.api.civicclerk.com", today)


def test_notice_date_is_item_specific_and_bounded():
    from scripts.primary_source_shadow import notice_items, freshness, NOTICE_SOURCES
    base = NOTICE_SOURCES["irc_notices"][1]
    html = """<article>Nov 24, 2026 <a href="/notice/1">Public hearing on new water utility fees</a></article>
    <article>Nov 21, 2026 <a href="/notice/2">Public hearing on housing development</a></article>
    <article>Nov 29, 2026 <a href="/notice/3">Public hearing on sewer rates</a></article>
    <article>Nov 28, 2026 <a href="https://example.org/4">Public hearing on road expansion</a></article>
    <article><a href="/notice/5">Proposed road expansion and utility funding</a> Hearing date Nov 28, 2026</article>"""
    rows = notice_items(html, base, "irc_notices", date(2026,11,28))
    assert len(rows) == 1 and rows[0]["url"].endswith("/notice/1")
    assert freshness(rows[0], date(2026,11,28))["kind"] == "recent_notice"
    assert freshness(rows[0], date(2026,11,30))["kind"] == "background_only"


def test_packet_parser_stops_before_contracts_and_old_minutes():
    from scripts.primary_source_shadow import packet_items, packet_support
    packet = {"client":"sebastian","url":"https://www.cityofsebastian.org/agenda.pdf","meeting":{"date":"2026-12-02"},"document_type":"agenda packet"}
    pages = ["CITY COUNCIL MEETING AGENDA\n1. Call to Order\n2. Consideration of selecting Tigris Aquatic Services to complete ditch bank erosion repair, not to exceed $39,000.\n3. Adjournment",
             "STAFF REPORT\nTigris Aquatic Services ditch bank erosion repair. Staff recommends repairing the eroded ditch bank to restore drainage and prevent further damage. Funding is $39,000. " + "The project has an impact on drainage. "*8,
             "1. Form of Contract. Contractor work and road maintenance funding.\n2. Commencement of Work. Utility infrastructure funding. "*10]
    items = packet_items("",packet,pages=pages)
    assert len(items) == 1
    assert "Tigris" in items[0]["title"]
    support = packet_support(items[0], pages)
    assert any(x["page"] == 2 for x in support)
    assert all(x["page"] != 3 for x in support)
    assert not packet_items("",packet,pages=["1. Procurement justification and road funding\n2. Form of Contract and road funding"])


def test_assignment_decisions_require_every_index_and_fail_closed():
    from scripts.primary_source_shadow import assignment_decisions
    rows = assignment_decisions({"assignments":[{"index":1,"reason":"Verified local impact"},{"index":2,"reason":"Potential benefit"}],
                                 "rejections":[{"index":2,"reason":"Conflicting decision"},{"index":3,"reason":"No new facts"}]},
                                [{"index":1},{"index":2},{"index":3},{"index":4}])
    by = {r["index"]:r for r in rows}
    assert by[1]["status"] == "selected"
    assert all(by[i]["status"] == "rejected" for i in (2,3,4))
    assert "conflicting" in by[2]["reason"]
    assert by[3]["reason"] == "No new facts"


def test_research_prioritizes_impact_and_balances_jurisdiction():
    from scripts.primary_source_shadow import research_order
    items = [{"index":1,"jurisdiction":"Port St. Lucie","title":"Award intersection improvements","score":4,"meeting":{"date":"2026-11-23"}},
             {"index":2,"jurisdiction":"Port St. Lucie","title":"Mowing contract","score":8,"meeting":{"date":"2026-11-23"}},
             {"index":3,"jurisdiction":"Sebastian","title":"Drainage and flood repair","score":2,"meeting":{"date":"2026-12-02"}}]
    assert [r["index"] for r in research_order(items,date(2026,11,28))] == [1,3,2]


def test_selection_evidence_includes_action_and_support():
    from scripts.primary_source_shadow import selection_evidence
    item = {"index":2,"title":"Road project","meeting":{"date":"2026-11-23"},"freshness":{"kind":"recent_meeting"},"jurisdiction":"Martin","prior":[]}
    docs = [{"id":"record","text":"boilerplate "*300},{"id":"action_history","text":"Motion passed 4-1"},{"id":"attachment1","text":"Staff report estimates 300 households affected"}]
    result = selection_evidence(item,docs)
    assert any("Motion passed" in d["text"] for d in result["documents"])
    assert any("300 households" in d["text"] for d in result["documents"])
    assert len(result["documents"][0]["text"]) <= 1200


def test_consequential_proposal_and_accurate_status_editorial_rules():
    from scripts.primary_source_shadow import SELECT, DRAFT, VERIFY, substantial_candidate
    assert substantial_candidate("Petition for Voluntary Annexation of 404 acres")
    for prompt in (SELECT,DRAFT,VERIFY):
        assert "substantial pending proposal" in prompt
        assert "Do not require evidence of realized consequences" in prompt
        assert "Routine agenda previews remain ineligible" in prompt
    assert "do not reject solely" in VERIFY
    assert "Do not infer votes" in DRAFT


def test_parallel_plan_meetings_consolidate_before_research():
    from scripts.primary_source_shadow import dedup_research_candidates
    def make(title, day, jurisdiction="Indian River County", support=0):
        return {"title":title,"jurisdiction":jurisdiction,"meeting":{"date":day},"url":"https://example.org/"+day,
                "freshness":{"kind":"upcoming_or_today"},"packet_support":[{"text":"x"*support}]}
    title = "Consideration of an Amendment to the 2050 Long Range Transportation Plan"
    a = make(title+r" Action Required F:\Community Development\MPO\1 - AGENDA.docx 2","2026-12-04",support=200)
    b = make(title+" Action Required","2026-12-01",support=400)
    c = make(title,"2026-12-04","Martin County")
    d = make("Ratification of declaration of emergency for second rain event","2026-12-01")
    e = make("Ratification of declaration of emergency for second rain event","2026-12-03")
    kept, excluded = dedup_research_candidates([a,b,c,d,e])
    assert len(kept) == 4 and len(excluded) == 1
    assert b in kept and a not in kept
    assert b["related_meetings"][0]["date"] == "2026-12-04"


def test_packet_title_and_support_exclude_unrelated_documents():
    from scripts.primary_source_shadow import clean_agenda_title, packet_support
    title = "Consideration of an Amendment to the 2050 Long Range Transportation Plan"
    assert clean_agenda_title(title+r" Action Required F:\Community Development\MPO\1 - AGENDA.docx 2") == title
    item = {"title":title,"agenda_row":title,"url":"https://example.org/packet.pdf"}
    pages = [
        "1. "+title+"\n2. Other business\n3. Road project\n"+("Funding and transportation plan "*20),
        r"F:\MPO\4 - lrtp amendment staff report.docx 1"+"\nSUBJECT: "+title+"\nBACKGROUND "+("The long range transportation plan amendment revises project costs. "*10),
        r"F:\MPO\4 - lrtp amendment staff report.docx 2"+"\nANALYSIS "+("Aviation Boulevard construction moves forward and funding changes. "*10),
        r"F:\MPO\3 - TWP Staff Report.docx 2"+"\nANALYSIS "+("Long range transportation plan amendment is mentioned here. "*15)]
    support = packet_support(item,pages)
    assert {x["page"] for x in support} == {2,3}


def test_selection_sees_specific_changes_beyond_first_850_characters():
    from scripts.primary_source_shadow import selection_evidence
    item = {"index":1,"title":"Plan amendment","meeting":{"date":"2026-12-01"},"freshness":{"kind":"upcoming_or_today"},"jurisdiction":"Indian River","prior":[]}
    docs = [{"id":"packet_page_31","text":"x"*1200+" Aviation Boulevard construction advances five years."}]
    assert "Aviation Boulevard" in selection_evidence(item,docs)["documents"][0]["text"]


def test_action_required_on_numbered_item_is_not_discarded():
    from scripts.primary_source_shadow import packet_items
    packet = {"client":"irc_clerk","url":"https://example.org/agenda","meeting":{"date":"2026-12-04"}}
    rows = packet_items("CITY COUNCIL MEETING AGENDA\n1. Consideration of an Amendment to the 2050 Long Range Transportation Plan Action Required\n2. Adjournment", packet)
    assert len(rows) == 1 and rows[0]["title"].endswith("Transportation Plan")


def test_minimum_body_length_and_structure():
    from scripts.primary_source_shadow import article_length_hold, article_word_count
    draft={"headline":"Road proposal","paragraphs":[{"text":"The project is proposed. It remains pending."}]}
    assert article_word_count(draft)==7
    assert "minimum 150" in article_length_hold(draft)
    paragraphs=[{"text":("Evidence-supported facts about "+str(n)+" are described here. ")*8} for n in range(3)]
    assert not article_length_hold({"paragraphs":paragraphs})
    assert "Repeated" in article_length_hold({"paragraphs":[paragraphs[0]]*3})
    assert "paragraphs" in article_length_hold({"paragraphs":[{"text":"words "*160}]})


def test_image_fallback_uses_curated_pool_without_state_write(tmp_path):
    import json
    from scripts.primary_source_images import fallback_image
    folder=tmp_path/"images/editorial/topics/roads-transportation"
    folder.mkdir(parents=True)
    for name in ("traffic.webp","florida-road-closed.webp"):
        (folder/name).write_bytes(b"fixture")
    (tmp_path/"data").mkdir()
    manifest={"pools":{"topics/roads-transportation":["/images/editorial/topics/roads-transportation/traffic.webp","/images/editorial/topics/roads-transportation/florida-road-closed.webp"]}}
    (tmp_path/"data/editorial-image-library.json").write_text(json.dumps(manifest))
    choice=fallback_image(tmp_path,{"jurisdiction":"Indian River County"},{"headline":"Transportation plan amendment"},set())
    assert choice["url"].endswith("/traffic.webp")
    assert choice["kind"]=="categorized_fallback"
    assert not (tmp_path/"data/editorial-image-rotation.json").exists()


def test_official_image_discovery_requires_specific_caption_and_allowed_host():
    from scripts.primary_source_images import html_visuals
    from scripts.primary_source_shadow import allowed
    item={"client":"sebastian","title":"Liberty Park annexation"}
    draft={"headline":"Sebastian to consider Liberty Park annexation"}
    raw=b'<main><figure><img src="/liberty.jpg" alt="Liberty Park aerial photo"><figcaption>Liberty Park site</figcaption></figure><img src="/seal.jpg" alt="Liberty Park city seal"><img src="https://example.org/photo.jpg" alt="Liberty Park aerial photo"><img src="/random.jpg" alt="City Hall"></main>'
    found,_=html_visuals(raw,"https://www.cityofsebastian.org/project",item,draft,allowed)
    assert len(found)==1
    assert found[0]["url"].endswith("/liberty.jpg")
    assert found[0]["kind"]=="official_photo"


def test_archive_image_requires_specific_local_file_not_fallback(tmp_path):
    from scripts.primary_source_images import archive_image
    (tmp_path/"images").mkdir()
    (tmp_path/"images/liberty-park.webp").write_bytes(b"fixture")
    item={"title":"Liberty Park annexation"}
    draft={"headline":"Sebastian Liberty Park annexation"}
    rows=[{"headline":"Liberty Park development","date":"2026-11-01","image_url":"/images/liberty-park.webp"}]
    # 'Liberty' alone is not sufficient; project name should be an anchor.
    result=archive_image(tmp_path,item,draft,rows)
    assert result is not None and result["review_required"]


def test_pdf_map_visual_is_real_and_item_specific(tmp_path):
    import pymupdf
    from scripts.primary_source_images import pdf_visual_pages,render_pdf_preview
    doc=pymupdf.open()
    page=doc.new_page(width=800,height=500)
    page.insert_text((40,40),"Liberty Park Annexation Map")
    for n in range(12):
        page.draw_rect(pymupdf.Rect(30+n*30,80,55+n*30,400))
    page2=doc.new_page()
    page2.insert_text((40,40),"Staff report mentions Liberty Park annexation map in a sentence.")
    raw=doc.tobytes()
    item={"title":"Liberty Park annexation"}
    draft={"headline":"Sebastian Liberty Park annexation"}
    rows=pdf_visual_pages(raw,item,draft)
    assert len(rows)==1 and rows[0][1]==0
    render_pdf_preview(raw,0,tmp_path/"preview.png")
    assert (tmp_path/"preview.png").read_bytes().startswith(b"\x89PNG")


def test_temp_pdf_cleanup_and_late_packet_pages(monkeypatch,tmp_path):
    import pymupdf
    import tempfile
    from pathlib import Path
    from scripts.primary_source_shadow import packet_text_pages
    doc=pymupdf.open()
    for n in range(104):
        page=doc.new_page()
        page.insert_text((40,40),"Late project evidence" if n==103 else "Official record")
    raw=doc.tobytes()
    doc.close()
    class Response:
        status_code=200
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def iter_content(self,size):
            yield raw
    session=SimpleNamespace(get=lambda *args,**kwargs:Response())
    original=tempfile.TemporaryDirectory
    locations=[]
    def temporary(*args,**kwargs):
        obj=original(dir=tmp_path,*args,**kwargs)
        locations.append(Path(obj.name))
        return obj
    monkeypatch.setattr(tempfile,"TemporaryDirectory",temporary)
    url="https://stluciecofl.api.civicclerk.com/v1/Meetings/GetMeetingFileStream(fileId=12911,plainText=false)"
    pages,stats=packet_text_pages(session,url,"slc_clerk",large=True)
    assert stats["pages_scanned"]==104
    assert "Late project evidence" in pages[-1]
    assert all(not p.exists() for p in locations)
    monkeypatch.setattr("scripts.primary_source_shadow.LARGE_PACKET_BYTES",10)
    with pytest.raises(ValueError,match="download cap"):
        packet_text_pages(session,url,"slc_clerk",large=True)
    assert all(not p.exists() for p in locations)


def test_fort_pierce_month_and_agenda_discovery():
    from scripts.primary_source_shadow import destiny_months,destiny_meetings,destiny_items
    assert destiny_months(date(2026,11,28))==[(2026,11),(2026,12)]
    html='<h3>December 7, 2026: City Commission Regular Meeting</h3><a href="agenda.cfm?seq=11">Agenda</a><h3>December 8, 2026: Planning Board - CANCELED</h3><a href="agenda.cfm?seq=12">Agenda</a>'
    base="https://public.destinyhosted.com/36787/agenda/default.cfm"
    rows=destiny_meetings(html,base,date(2026,11,28))
    assert len(rows)==1 and rows[0]["url"].endswith("seq=11")
    body='<table><tr><td>A.</td><td>Consider approval of major housing development with 488 units <a href="/fortpdocs/2026/site.pdf">Staff report</a></td></tr><tr><td>Approval of minutes</td></tr></table>'
    items=destiny_items(body,rows[0])
    assert len(items)==1 and items[0]["attachments"][0]["url"].endswith("site.pdf")


def test_psl_news_requires_explicit_release_date():
    from scripts.primary_source_shadow import notice_items,NOTICE_SOURCES
    base=NOTICE_SOURCES["psl_news"][1]
    raw='<article><a href="/News-Stories/2026/road">County reopens portion of Glades Cut Off Road</a><span>Published on November 25, 2026</span></article><article><a href="/News-Stories/2026/old">Old road project funding</a><span>Published on November 2, 2026</span></article>'
    items=notice_items(raw,base,"psl_news",date(2026,11,28))
    assert len(items)==1 and items[0]["published_date"]=="2026-11-25"


def test_st_lucie_research_priority_is_not_publication_quota():
    from scripts.primary_source_shadow import county_research_order
    items=[{"index":i,"jurisdiction":j,"title":"Road funding project","score":4,"meeting":{"date":"2026-11-28"}} for i,j in enumerate(["Martin County","Indian River County","Sebastian","St. Lucie County","Port St. Lucie","Fort Pierce","St. Lucie County","Stuart","Vero Beach"])]
    result=county_research_order(items,date(2026,11,28))
    assert len(result)==len(items)
    assert sum(x["jurisdiction"] in {"St. Lucie County","Port St. Lucie","Fort Pierce"} for x in result[:8])==4
    assert result[1]["jurisdiction"] not in {"St. Lucie County","Port St. Lucie","Fort Pierce"}


def test_queued_articles_are_included_and_shared_packet_is_adjudicated(monkeypatch):
    from scripts.primary_source_shadow import merge_queued_articles,duplicate_review
    from tct_engine import semantic_publication_gate as gate
    today=date(2026,11,28)
    url="https://indianrivercofl.api.civicclerk.com/v1/Meetings/GetMeetingFileStream(fileId=3466,plainText=false)"
    queue=[{"slug":"queued-road","headline":"Indian River transportation proposal would advance Aviation Boulevard, CR 512 construction schedules","body":"Proposed Aviation Boulevard and CR 512 schedule changes.","source_url":url,"publish_on":"2026-11-28"}]
    queued=merge_queued_articles([],queue,today)
    assert queued[0]["queued_custom"] and queued[0]["date"]=="2026-11-28"
    assert not merge_queued_articles(queued,queue,today)
    monkeypatch.setattr(gate,"retrieve_recent_candidates",lambda *a,**k:[])
    def judge(*args,**kwargs):
        assert kwargs["candidates"][0]["slug"]=="queued-road"
        assert kwargs["candidates"][0]["evidence"]["shared_official_record"]
        return {"action":gate.ACTION_DUPLICATE,"reason":"Same pending plan amendment"}
    monkeypatch.setattr(gate,"adjudicate_candidates",judge)
    item={"title":"Consideration of an Amendment to the 2050 Long Range Transportation Plan","url":url}
    draft={"headline":"Indian River transportation proposal would move Aviation Boulevard, CR 512 projects earlier","paragraphs":[{"text":"Proposal to move road projects earlier."}]}
    assert duplicate_review(item,draft,queued,None,today)["action"]==gate.ACTION_DUPLICATE


def test_inline_consent_agenda_items_split():
    from scripts.primary_source_shadow import packet_items
    packet={"client":"slc_clerk","url":"https://stluciecofl.api.civicclerk.com/packet","meeting":{"date":"2026-12-01"}}
    text="COUNTY COMMISSION MEETING AGENDA\n9.A. Resolution approving road drainage funding 9.B. Approval of a housing development plan\n10. Adjournment"
    rows=packet_items(text,packet)
    assert len(rows)==2
    assert "housing" not in rows[0]["title"]


def test_fort_pierce_rss_freshness_and_allowed_host():
    from scripts.primary_source_shadow import notice_items,NOTICE_SOURCES
    raw=b'<rss><channel><item><title>Fort Pierce approves new road drainage funding</title><link>https://cityoffortpierce.com/CivicAlerts.aspx?AID=1</link><pubDate>Fri, 27 Nov 2026 12:00:00 -0500</pubDate><description>Official announcement</description></item><item><title>Fort Pierce housing project funding</title><link>https://example.org/news</link><pubDate>Fri, 27 Nov 2026 12:00:00 -0500</pubDate></item></channel></rss>'
    rows=notice_items(raw,NOTICE_SOURCES["fort_pierce_news"][1],"fort_pierce_news",date(2026,11,28))
    assert len(rows)==1 and rows[0]["published_date"]=="2026-11-27"


def test_civic_structured_agenda_only_item_attachments_and_no_signed_urls():
    import json
    from scripts.primary_source_shadow import civicclerk_packets,civic_structured_items,civic_attachment_allowed
    today=date(2026,11,28)
    event={"id":111,"agendaId":22,"eventName":"County Commission","startDateTime":"2026-12-01T18:00:00Z","publishedFiles":[{"type":"Agenda Packet","fileId":12911}]}
    packet=civicclerk_packets(json.dumps({"value":[event]}),"slc_clerk",today)[0]
    good="https://stluciecofl.blob.core.windows.net/stream/staff.pdf?sig=secret"
    raw={"id":22,"items":[{"id":1,"isSection":1,"agendaObjectItemName":"Housing section","childItems":[{"id":2,"isSection":0,"agendaObjectItemName":"Resolution approving affordable housing infrastructure grant","attachmentsList":[{"id":7,"fileName":"Staff report","pdfVersionFullPath":good},{"id":8,"fileName":"Bad","pdfVersionFullPath":"https://example.org/file.pdf"},{"id":9,"fileName":"Other tenant","pdfVersionFullPath":"https://othercity.blob.core.windows.net/stream/file.pdf"}]}]}]}
    rows=civic_structured_items(json.dumps(raw),packet)
    assert len(rows)==1 and rows[0]["civic_item_id"]=="2"
    assert rows[0]["attachment_refs"]==[{"id":"7","title":"Staff report"}]
    assert "sig=secret" not in json.dumps(rows)
    assert not civic_attachment_allowed("https://stluciecofl.blob.core.windows.net.example.org/file.pdf","slc_clerk")
    assert not civic_attachment_allowed("http://stluciecofl.blob.core.windows.net/file.pdf","slc_clerk")


def test_civic_plain_text_fallback_avoids_binary_or_fake_pages(monkeypatch):
    from scripts.primary_source_shadow import civic_plain_text
    url="https://stluciecofl.api.civicclerk.com/v1/Meetings/GetMeetingFileStream(fileId=12911,plainText=false)"
    packet={"client":"slc_clerk","url":url,"document_type":"agenda packet","meeting":{"date":"2026-12-01"}}
    monkeypatch.setattr("scripts.primary_source_shadow.get",lambda *args,**kwargs:b"%PDF-1.7")
    rows,stats=civic_plain_text(None,packet,[])
    assert not rows and "binary" in stats["error"]
    raw=("COUNTY COMMISSION MEETING AGENDA\n1. Resolution approving affordable housing infrastructure grant\n2. Adjournment\nSTAFF REPORT\nSubject: affordable housing infrastructure grant\n"+("The affordable housing infrastructure grant funds eligible homes and staff recommends approval. "*8)).encode()
    monkeypatch.setattr("scripts.primary_source_shadow.get",lambda *args,**kwargs:raw)
    rows,stats=civic_plain_text(None,packet,[])
    assert len(rows)==1 and stats["method"]=="civicclerk_plain_text"
    assert not stats["paginated"]
    assert rows[0]["packet_support"]
    assert all("page" not in d for d in rows[0]["packet_support"])


def test_civic_structured_shortlist_avoids_packet_download(monkeypatch):
    import json
    from scripts.primary_source_shadow import read_packet
    packet={"client":"slc_clerk","url":"https://stluciecofl.api.civicclerk.com/v1/Meetings/GetMeetingFileStream(fileId=12911,plainText=false)","agenda_id":"22","document_type":"agenda packet","meeting":{"date":"2026-12-01"}}
    raw={"id":22,"items":[{"id":2,"agendaObjectItemName":"Resolution approving affordable housing infrastructure grant","attachmentsList":[{"id":7,"fileName":"Staff report","pdfVersionFullPath":"https://stluciecofl.blob.core.windows.net/stream/staff.pdf?sig=secret"}]}]}
    monkeypatch.setattr("scripts.primary_source_shadow.get",lambda *args,**kwargs:json.dumps(raw).encode())
    def no_pdf(*args,**kwargs): raise AssertionError("full packet must not be downloaded")
    monkeypatch.setattr("scripts.primary_source_shadow.packet_text_pages",no_pdf)
    metrics=[]
    rows=read_packet(None,packet,[],civic_metrics=metrics)
    assert len(rows)==1 and metrics[0]["items_with_attachments"]==1


def test_shadow_history_roundtrip_and_rechecks(tmp_path):
    from scripts import shadow_research_history as rh
    from datetime import date
    today = date(2026, 11, 30)
    item = {"client":"slc_clerk","file":"item-1","url":"https://example.com",
            "meeting":{"date":"2026-12-01"},"title":"Sewer contract",
            "attachment_refs":[{"id":"1","title":"Amendment"}]}
    history = {}
    assert rh.state(item, history, today) == "new"
    rh.remember(history, rh.identity(item,today),today)
    path = tmp_path / "history.json"
    rh.save_history(path,history)
    history = rh.load_history(path,today)
    assert rh.state(item,history,today) == "deferred"
    assert rh.state(item,history,date(2026,12,1)) == "deferred"
    assert rh.state(item,history,date(2026,12,2)) == "changed"
    assert rh.state({**item,"attachment_refs":[{"id":"2"}]},history,today) == "changed"
    assert rh.state({**item,"index":999,"prior":["irrelevant"]},history,today) == "deferred"
    assert rh.state({**item,"file":"item-2"},history,today) == "new"
    assert "Sewer contract" not in path.read_text()
    assert "https://" not in path.read_text()
    assert rh.load_history(path,date(2027,1,1)) == {}
    path.write_text("not json")
    assert rh.load_history(path,today) == {}


def test_shadow_history_periodic_retry_before_meeting(tmp_path):
    from scripts import shadow_research_history as rh
    from datetime import date
    today = date(2026,11,30)
    item = {"client":"slc_clerk","file":"item","url":"url",
            "meeting":{"date":"2026-12-10"},"title":"Project"}
    history = {}
    rh.remember(history,rh.identity(item,today),today)
    assert rh.state(item,history,date(2026,12,1)) == "deferred"
    assert rh.state(item,history,date(2026,12,2)) == "due"
    assert rh.state({**item,"packet_support":[{"text":"New details"}]},history,today) == "changed"


def test_destiny_nested_and_memo_links_stay_item_scoped():
    from scripts.primary_source_shadow import destiny_items,destiny_link
    meeting={"url":"https://public.destinyhosted.com/36787/agenda/agenda.cfm?seq=4774","date":"2026-12-07","label":"Commission","document_type":"agenda"}
    raw="""<table><tr><td><table>
      <tr><td>A.</td><td><a href="/agenda_publish.cfm?id=36787&amp;dsp=agm&amp;seq=99&amp;ag=4774">Review and approval of major housing development with 488 units</a></td></tr>
      <tr><td>B.</td><td>Resolution approving road drainage improvements <a href="/fortpdocs/2026/road.pdf">Staff report</a></td></tr>
      <tr><td>Approval of minutes</td></tr>
    </table></td></tr></table>"""
    items=destiny_items(raw,meeting)
    assert len(items)==2
    assert items[0]["memo_url"].endswith("ag=4774") and not items[0]["attachments"]
    assert items[1]["attachments"][0]["url"].endswith("road.pdf")
    assert not destiny_link("https://public.destinyhosted.com/agenda_publish.cfm?id=123&dsp=agm",meeting)
    assert not destiny_link("https://public.destinyhosted.com/agenda_publish.cfm?id=36787&dsp=agm&seq=99&ag=123",meeting)
    assert not destiny_items("<h1>This meeting has been canceled</h1>"+raw,meeting)


def test_destiny_packet_fallback(monkeypatch):
    from scripts.primary_source_shadow import read_destiny_meeting
    meeting={"url":"https://public.destinyhosted.com/36787/agenda/agenda.cfm?seq=4774","date":"2026-12-07","label":"Commission","document_type":"agenda","packet_url":"https://public.destinyhosted.com/fortpdocs/2026/AGENDApacket.pdf"}
    monkeypatch.setattr("scripts.primary_source_shadow.get",lambda *a,**k:b"<html>Print agenda</html>")
    monkeypatch.setattr("scripts.primary_source_shadow.packet_text_pages",lambda *a,**k:(["CITY COMMISSION MEETING AGENDA\nA. Resolution approving affordable housing infrastructure grant\nB. Adjournment"],{"pages_scanned":1}))
    notes=[]
    metrics=[]
    rows=read_destiny_meeting(None,meeting,notes,metrics)
    assert len(rows)==1 and rows[0]["kind"]=="agenda_packet"
    assert not notes and metrics[0]["status"]=="pdf_packet"


def test_civic_numbered_project_and_html_title():
    from scripts.primary_source_shadow import packet_items,civic_structured_items
    import json
    packet={"client":"slc_clerk","url":"https://stluciecofl.api.civicclerk.com/v1/Meetings/22","agenda_id":"22","document_type":"agenda","meeting":{"date":"2026-12-01"}}
    rows=packet_items("",packet,pages=["COUNTY COMMISSION MEETING AGENDA\n1. Range Line Road Speed Limit Reduction from Glades Cut Off Road\n2. Approval of minutes\n3. Adjournment\n4. Contract project amendment"])
    assert len(rows)==1 and "Range Line" in rows[0]["title"]
    data={"id":22,"items":[{"id":2,"isSection":"false","agendaObjectItemName":"<span>Resolution approving affordable housing grant</span>"}]}
    assert civic_structured_items(json.dumps(data),packet)[0]["title"]=="Resolution approving affordable housing grant"


def test_civic_attachment_fallback_and_safe_error(monkeypatch):
    from scripts import primary_source_shadow as s
    item={"client":"slc_clerk","agenda_id":"22","civic_item_id":"2","url":"https://stluciecofl.api.civicclerk.com/v1/Meetings/22","agenda_row":"Road project","document_type":"agenda","attachment_refs":[{"id":"7","title":"Contract"}]}
    key=("slc_clerk","22","2","7")
    first="https://stluciecofl.blob.core.windows.net/stream/old.pdf?sig=secret"
    second="https://stluciecofl.blob.core.windows.net/stream/new.pdf?sig=secret"
    monkeypatch.setitem(s._CIVIC_ATTACHMENT_LINKS,key,[first,second])
    def read(session,url,client,**kwargs):
        assert kwargs["allow_civic_attachment"] and kwargs["large"] and kwargs["max_pages"]==30
        if url==first:
            raise ValueError("Source HTTP 404")
        return ["Contract supporting information. "*20],{"bytes":25_000_000,"pages_scanned":10,"pages_total":10}
    monkeypatch.setattr(s,"packet_text_pages",read)
    notes=[]
    docs=s.civic_attachment_docs(None,item,notes)
    assert len(docs)==2 and not notes and "sig=" not in str(docs)
    assert docs[1]["attachment_scan"]["bytes"]==25_000_000
    monkeypatch.setitem(s._CIVIC_ATTACHMENT_LINKS,key,[first])
    docs=s.civic_attachment_docs(None,item,notes)
    assert len(docs)==1 and "HTTP 404" in notes[0]["error"] and "sig=" not in str(notes)


def test_documented_omission_revision_reverifies_once():
    from scripts.primary_source_shadow import revise_documented_omissions,documented_omissions
    quote="The county proposes to improve Aviation Boulevard from 43rd Avenue to US 1."
    docs=[{"id":"record","text":quote}]
    review={"verdict":"hold","reason":"Missing location","revision":{"kind":"documented_omission","missing":[{"source_id":"record","quote":quote,"detail":"Road segment"}]}}
    revised={"headline":"Road work proposal","paragraphs":[{"text":" ".join(("fact"+str(i)+" "+str(j)) for j in range(30)), "evidence":[{"source_id":"record","quote":quote}]} for i in range(3)]}
    class Fake:
        def __init__(self): self.calls=[]
        def ask(self,stage,*args):
            self.calls.append(stage)
            return revised if stage.startswith("revise-") else {"verdict":"pass"}
    budget=Fake()
    draft,checked,result=revise_documented_omissions(budget,1,{},{"headline":"old"},review,docs)
    assert checked["verdict"]=="pass" and result["status"]=="passed"
    assert budget.calls==["revise-1","reverify-1"]
    review["revision"]["missing"][0]["quote"]="Unsupported missing claim in a document."
    assert not documented_omissions(review,docs)
    budget=Fake()
    assert revise_documented_omissions(budget,1,{},draft,review,docs)[2]["status"]=="not_attempted" and not budget.calls
    assert not documented_omissions({"verdict":"hold","reason":"Duplicate or stale","revision":None},docs)


def test_fpua_separate_granicus_source():
    from scripts.primary_source_shadow import fpua_packets,allowed,GRANICUS_SOURCES
    base=GRANICUS_SOURCES["fpua"][1]
    url="https://d3n9y02raazwpg.cloudfront.net/fpua/abc-def-123.pdf"
    raw=f'<table><tr><td>Fort Pierce Utilities Authority Board</td><td>Tuesday, December 1, 2026 - 4:00 PM</td><td><a href="{url}">Agenda Packet</a></td></tr><tr><td>Fort Pierce Utilities Authority Board - Canceled</td><td>Tuesday, December 8, 2026</td><td><a href="{url}">Agenda Packet</a></td></tr><tr><td>Fort Pierce Utilities Authority Board</td><td>Tuesday, December 15, 2026</td><td><a href="https://d3n9y02raazwpg.cloudfront.net/other/xyz.pdf">Agenda Packet</a></td></tr></table>'
    rows=fpua_packets(raw,base,date(2026,11,30))
    assert len(rows)==1 and rows[0]["url"]==url and rows[0]["jurisdiction"]=="Fort Pierce"
    assert not allowed("https://d3n9y02raazwpg.cloudfront.net/other/abc.pdf","fpua")
    assert not allowed("https://d3n9y02raazwpg.cloudfront.net.example.org/fpua/abc.pdf","fpua")


def test_accessible_destiny_agenda_item_information_link():
    from scripts.primary_source_shadow import destiny_items
    meeting={"url":"https://public.destinyhosted.com/36787/agenda/agenda.cfm?seq=4520","date":"2026-12-03","label":"Affordable Housing Advisory Committee","document_type":"agenda"}
    raw="""<main><section><h2>New business</h2>
    <div class="item"><span>a.</span><div>Adoption of 2026 AHAC Incentives Strategies Report</div><div><a href="/36787/agenda/agenda-item.cfm?seq=30763&amp;rev=0">View Agenda Item Information for item: Item a.</a></div></div>
    <div class="item">2027 AHAC Committee Meeting Dates</div></section></main>"""
    rows=destiny_items(raw,meeting)
    assert len(rows)==1 and rows[0]["title"]=="Adoption of 2026 AHAC Incentives Strategies Report"
    assert rows[0]["memo_url"].endswith("seq=30763&rev=0")


def test_section_only_enforcement_not_a_retrieval_failure(monkeypatch):
    import json
    from scripts import primary_source_shadow as s
    packet={"client":"slc_clerk","url":"https://stluciecofl.api.civicclerk.com/v1/Meetings/GetMeetingFileStream(fileId=12,plainText=false)","agenda_id":"22","document_type":"agenda","meeting":{"date":"2026-12-02","label":"Code Enforcement Board"}}
    data={"id":22,"items":[{"id":1,"isSection":True,"agendaObjectItemName":"VIOLATION HEARINGS"},{"id":2,"isSection":True,"agendaObjectItemName":"FINE HEARINGS"}]}
    raw=json.dumps(data).encode()
    assert s.civic_section_only(raw,packet)
    monkeypatch.setattr(s,"get",lambda *args,**kwargs:raw)
    monkeypatch.setattr(s,"civic_plain_text",lambda *args,**kwargs:([],None))
    monkeypatch.setattr(s,"packet_text_pages",lambda *args,**kwargs:(["CODE ENFORCEMENT BOARD MEETING AGENDA\nVIOLATION HEARINGS\n"+("Hearing scheduled. "*20)],{"truncated":False}))
    errors=[];metrics=[]
    assert not s.read_packet(None,packet,errors,civic_metrics=metrics)
    assert not errors and metrics[-1]["status"]=="no_qualifying_items"
    data["items"].append({"id":3,"isSection":False,"agendaObjectItemName":"Resolution approving new road improvements"})
    assert not s.civic_section_only(json.dumps(data).encode(),packet)


def test_ocr_transcription_is_not_publication_evidence():
    from scripts.primary_source_shadow import evidence_ok,documented_omissions
    quote="The proposed engineering contract would be extended through February."
    docs=[{"id":"scan","text":quote,"ocr_transcription":True}]
    draft={"headline":"Engineering contract proposed","paragraphs":[{"text":quote,"evidence":[{"source_id":"scan","quote":quote}]}]}
    assert not evidence_ok(draft,docs)
    review={"verdict":"hold","revision":{"kind":"documented_omission","missing":[{"source_id":"scan","quote":quote,"detail":"deadline"}]}}
    assert not documented_omissions(review,docs)


def test_destiny_adjacent_memo_icon_and_title():
    from scripts.primary_source_shadow import destiny_items
    meeting={"url":"https://public.destinyhosted.com/36787/agenda/agenda.cfm?seq=4520","date":"2026-12-03","label":"Affordable Housing Advisory Committee","document_type":"agenda"}
    raw="""<main><div><span>a.</span><span>Adoption of 2026 AHAC Incentives Strategies Report</span></div>
    <div><a href="/36787/agenda/agenda-item.cfm?seq=30763&amp;rev=0">View Agenda Item Information for item: Item a.</a></div>
    <div>b.</div><div>Approval of minutes</div><div><a href="/36787/agenda/agenda-item.cfm?seq=30762&amp;rev=0">View Agenda Item Information for item: Item b.</a></div></main>"""
    rows=destiny_items(raw,meeting)
    assert len(rows)==1 and rows[0]["title"]=="Adoption of 2026 AHAC Incentives Strategies Report"
    assert rows[0]["memo_url"].endswith("seq=30763&rev=0")


def test_shadow_recalls_published_transportation_plan_across_different_packets(tmp_path, monkeypatch):
    from scripts import primary_source_shadow as shadow
    from tct_engine import semantic_publication_gate as gate
    from html import escape
    existing = {"slug":"2026-11-28-indian-river-transportation-proposal-would-advance-aviation-boulevard-cr-512","headline":"Indian River transportation proposal would advance Aviation Boulevard, CR 512 construction schedules","date":"2026-11-28","teaser":"Indian River transportation advisory committees will consider changes Dec. 1 that would accelerate Aviation Boulevard and CR 512 work and delay other projects.","source_url":"https://indianrivercofl.api.civicclerk.com/v1/Meetings/GetMeetingFileStream(fileId=3466,plainText=False)","event_identity":{"schema_version":"1.0","origin":"display_copy_derived","source_url":"https://indianrivercofl.api.civicclerk.com/v1/Meetings/GetMeetingFileStream(fileId=3466,plainText=False)","source_headline":"Indian River transportation proposal would advance Aviation Boulevard, CR 512 construction schedules","source_published":"Sun, 29 Nov 2026 03:42:02 +0000","incident_anchor":"","known_event_key":"","locality":["indian-river"],"event_families":["public-policy"],"people":[],"precise_locations":["aviation-boulevard"],"agencies":[],"subject_phrases":["512-construction-schedul","advance-aviation-boulevard","advance-aviation-boulevard-512","aviation-boulevard-512","aviation-boulevard-512-construction","boulevard-512-construction","boulevard-512-construction-schedul","transportation-advance-aviation","transportation-advance-aviation-boulevard"],"headline_topic_tokens":["512","advance","aviation","boulevard","construction","schedul","transportation"],"distinctive_tokens":["512","accelerate","advance","advisory","aviation","boulevard","committe","consid","construction","dec","delay","other","project","schedul","transportation","work"]}}
    item = {"title": "Consideration of an Amendment to the 2050 Long Range Transportation Plan",
            "url": "https://indianrivercofl.api.civicclerk.com/v1/Meetings/GetMeetingFileStream(fileId=3470,plainText=false)"}
    draft = {"headline": "Indian River transportation proposal moves Aviation Boulevard projects earlier, delays 53rd Street work",
             "paragraphs": [{"text": "A proposed amendment to Indian River County’s 2050 long-range transportation plan would move two Aviation Boulevard construction projects into an earlier planning period while delaying work on part of 53rd Street. The Metropolitan Planning Organization’s Technical Advisory Committee is scheduled to consider the amendment Dec. 4. Construction for widening Aviation Boulevard from 43rd Avenue to US 1 and extending it from US 1 to 37th Street would shift from 2041–2050 to 2036–2040. Construction for the 53rd Street improvement between 66th Avenue and 58th Avenue would move in the opposite direction, from 2036–2040 to 2041–2050. For CR 512, the amendment would move all phases of four-lane widening from Willow Street to I-95 earlier, placing construction in 2036–2040. It would also add approximately $12 million in state Transportation Regional Incentive Program funding to the plan’s 2031–2035 period."}]}
    full_copy = "A proposed amendment to Indian River County’s 2050 Long Range Transportation Plan would move Aviation Boulevard and County Road 512 projects into earlier construction periods while delaying other improvements. The Metropolitan Planning Organization’s Citizens Advisory Committee and Bicycle and Pedestrian Advisory Committee are scheduled to consider the proposal together Dec. 1. Staff recommends that the committees recommend approval by the MPO; the amendment has not been approved in the records reviewed.\n\nConstruction of the Aviation Boulevard widening from 43rd Avenue to U.S. 1 and its extension from U.S. 1 to 37th Street would shift from 2041–2050 to 2036–2040. Widening CR 512 to four lanes between Willow Street and Interstate 95 would also be scheduled for construction in 2036–2040. The amendment would add approximately $12 million in state Transportation Regional Incentive Program funding corresponding to that CR 512 project, in the plan’s 2031–2035 funding period.\n\nOther changes would move projects later or leave construction without funding. Construction of the 53rd Street improvement between 66th and 58th avenues would shift from 2036–2040 to 2041–2050. Right-of-way acquisition for widening U.S. 1 to six lanes between 53rd Street and CR/SR 510 would make the same shift, while construction would remain in 2041–2050."
    folder = tmp_path / "articles"
    folder.mkdir()
    (folder / (existing["slug"] + ".html")).write_text(
        '<div class="article-body"><p>' + escape(full_copy) + '</p><aside><p>Unrelated article link</p></aside></div>',
        encoding="utf-8")
    day = date(2026, 12, 1)
    assert not shadow.prior_context(item, [existing], day)
    recalled = shadow.official_prior_candidates(item, draft["paragraphs"][0]["text"], [existing], day, root=tmp_path)
    assert recalled[0]["slug"] == existing["slug"]
    assert "Unrelated article link" not in recalled[0]["article"]["body"]
    assert recalled[0]["article"]["body"] == full_copy
    original_recall = shadow.official_prior_candidates
    monkeypatch.setattr(shadow, "official_prior_candidates", lambda *a, **kw: original_recall(*a, **kw, root=tmp_path))
    monkeypatch.setattr(gate, "retrieve_recent_candidates", lambda *a, **kw: [])
    def judge(*args, **kwargs):
        assert kwargs["candidates"][0]["slug"] == existing["slug"]
        assert kwargs["candidates"][0]["article"]["body"] == full_copy
        return {"action": gate.ACTION_DUPLICATE, "reason": "same proposed amendment"}
    monkeypatch.setattr(gate, "adjudicate_candidates", judge)
    result = shadow.duplicate_review(item, draft, [existing], None, day)
    assert result["action"] == gate.ACTION_DUPLICATE
    assert result["retrieved_candidates"][0]["evidence"]["official_proceeding_content_recall"]
    unrelated = {"slug": "other", "date": "2026-11-28", "headline": "County board approves school crossing",
                 "source_url": item["url"], "body": "An unrelated school crossing will receive a new sign."}
    assert not original_recall(item, draft["paragraphs"][0]["text"], [unrelated], day, root=tmp_path)
    assert not original_recall(item, draft["paragraphs"][0]["text"], [{**existing, "source_url": "https://stluciecofl.api.civicclerk.com/v1/Meetings/42"}], day, root=tmp_path)
    assert not original_recall(item, draft["paragraphs"][0]["text"], [{**existing, "date": "2026-08-01"}], day, root=tmp_path)


def test_explicit_meeting_outcome_links_and_exact_file_evidence():
    from scripts.primary_source_shadow import meeting_items, item_outcome_excerpt
    meeting={"url":"https://martin.legistar.com/MeetingDetail.aspx?ID=1","date":"2026-12-01"}
    html='<a href="View.ashx?M=M&ID=10">Action Summary</a><a href="https://example.com/minutes.pdf">Minutes</a><table><tr><td><a href="LegislationDetail.aspx?ID=2">27-0319</a></td><td>Fiscal impact and county budget planning</td></tr></table>'
    rows=meeting_items(html,meeting,"martin")
    assert len(rows)==1
    assert len(rows[0]["outcome_links"])==1
    assert "27-0319" in item_outcome_excerpt("27-0319 Fiscal impact Motion approved 5-0. 27-0320 Contract denied.", "27-0319")
    assert "denied" not in item_outcome_excerpt("27-0319 Fiscal impact Motion approved 5-0. 27-0320 Contract denied.", "27-0319")
    assert not item_outcome_excerpt("27-0320 Motion approved 5-0.", "27-0319")


def test_public_impact_priority_beats_routine_easement():
    from scripts.primary_source_shadow import county_research_order
    items=[{"jurisdiction":"Martin County","title":"Introduction to Amendment 3 - fiscal impacts and FY28 budget planning","score":2,"meeting":{"date":"2026-12-15"}},
           {"jurisdiction":"Martin County","title":"Port Salerno - SE Dixie Highway resurfacing","score":2,"meeting":{"date":"2026-12-10"}},
           {"jurisdiction":"Port St. Lucie","title":"Conveyance of an easement for utility service","score":6,"meeting":{"date":"2026-12-07"}}]
    assert county_research_order(items,date(2026,12,3))==items


def test_calendar_out_of_window_first_row_cannot_leak_or_reuse_outcomes():
    html = """<table>
    <tr><td>8/23/2026</td><td><a href="MeetingDetail.aspx?ID=1">Meeting details</a></td><td><a href="View.ashx?ID=11">Minutes</a></td></tr>
    <tr><td>12/1/2026</td><td><a href="MeetingDetail.aspx?ID=2">Meeting details</a></td><td><a href="View.ashx?ID=22">Action Summary</a></td></tr>
    <tr><td>12/30/2026</td><td><a href="MeetingDetail.aspx?ID=3">Meeting details</a></td></tr>
    <tr><td>12/7/2026</td><td><a href="MeetingDetail.aspx?ID=4">Meeting details</a></td></tr>
    </table>"""
    rows = calendar_meetings(html, "https://martin.legistar.com/Calendar.aspx", "martin", date(2026, 12, 3))
    assert [row["url"].split("=")[-1] for row in rows] == ["2", "4"]
    assert len(rows[0]["outcome_links"]) == 1
    assert rows[0]["outcome_links"][0]["url"].endswith("ID=22")
    assert rows[1]["outcome_links"] == []



def test_discovery_public_impact_includes_road_transfer_housing_and_rv_park():
    from scripts import primary_source_shadow as s
    from datetime import date
    titles=["Consideration of an Amendment to the Roadway Jurisdiction Transfer Agreement",
            "Approval of Revised Local Housing Assistance Plan (LHAP)",
            "Country Cove RV Park Planned Non-Residential Development Rezoning"]
    day=date(2026,12,14)
    def item(title):
        return {"title":title,"score":2,"jurisdiction":"Example","meeting":{"date":"2026-12-15"}}
    routine=item("Renewal of routine contract renewal for accounting software")
    assert all(s.public_impact_priority(item(title),day)>s.public_impact_priority(routine,day) for title in titles)
    assert s.MAX_SHORTLIST>=74 and s.MAX_RESEARCH>=24


def test_policy_pdf_focus_retrieves_later_limits():
    from scripts.primary_source_shadow import focused_document_text
    pages=["Generic program introduction "*500,
           "SHIP applicants are limited to a lifetime benefit of $95,000.",
           "Disaster Repair/Mitigation. Maximum award: $20,000. Grant funds."]
    result=focused_document_text(pages,"lifetime disaster repair maximum award",limit=2800)
    assert "$95,000" in result and "$20,000" in result


def test_assignment_batches_report_unreviewed_candidates_without_rejection():
    from scripts import primary_source_shadow as s
    from datetime import date
    class Budget:
        def ask(self,stage,system,payload,limit):
            if stage=="assignment-2":
                raise RuntimeError("Budget preflight stopped assignment-2")
            return {"assignments":[{"index":x["index"],"reason":"specific public interest"} for x in payload["candidates"]],"rejections":[]}
    rows={}
    for i in range(s.ASSIGNMENT_BATCH_SIZE+1):
        item={"index":i,"title":"Road transfer","meeting":{"date":"2026-12-15"},"freshness":{"kind":"upcoming_or_today"},"jurisdiction":"Example","prior":[]}
        rows[i]=(item,[{"id":"record","text":"Specific supporting record"}],{})
    result=s.select_in_batches(Budget(),rows,date(2026,12,14))
    assert len(result)==len(rows)
    assert result[-1]["status"]=="assignment_pending"
    assert all(x["status"]=="selected" for x in result[:-1])


def test_housing_baseline_url_is_exactly_scoped():
    from scripts.primary_source_shadow import allowed
    url="https://www.martin.fl.us/resources/ship-local-housing-assistance-plan-lhap"
    assert allowed(url,"martin")
    assert not allowed(url+"?redirect=other","martin")
    assert not allowed(url,"psl")
