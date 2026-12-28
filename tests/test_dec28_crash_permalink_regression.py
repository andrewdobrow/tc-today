from dataclasses import replace
from tct_engine.unified_incident_identity import build_unified_incident_evidence as evidence, compare_unified_incident_evidence as compare

def test_rfc_publication_dates_and_location_fragments():
    old = evidence(title="Port St. Lucie police arrest Eric Saint Aude in Oct. 9 hit-and-run crash", body="Police asked witnesses to find Port St. Lucie officers. Port St. Lucie", published_at="Fri, 09 Oct 2026 14:30:13 -0400")
    new = evidence(title="Police seek SUV occupants as possible witnesses to fatal Port St. Lucie crash", body="Port St. Lucie police are investigating Sunday's collision; the victim was 57 years old.", published_at="Sun, 27 Dec 2026 16:52:47 -0500")
    assert old.published_at.startswith("2026-10-09") and new.published_at.startswith("2026-12-27")
    assert "port st" not in old.people and "port st" not in new.people
    assert compare(old, new)[0] == 0.0
    assert compare(replace(new, published_at="", people=("port st",)), replace(old, published_at="", people=("port st",)))[0] == 0.0

def test_same_name_alone_does_not_join_traffic_crashes():
    a = evidence(title="Crash on Southwest Rosser Boulevard", published_at="2026-12-27")
    b = evidence(title="Hit and run on another roadway", published_at="2026-12-28")
    assert compare(replace(a, people=("donny stefani",)), replace(b, people=("donny stefani",)))[0] == 0.0

def test_valid_same_crash_retains_match():
    a=evidence(title="Port St. Lucie crash injures two on Southwest Rosser Boulevard", body="Police confirm white Lexus and Ford pickup collision.", locations=["Southwest Rosser Boulevard"], agencies=["Port St. Lucie Police"], published_at="Sun, 27 Dec 2026 16:52:47 -0500")
    b=evidence(title="Port St. Lucie crash injures two on Southwest Rosser Boulevard", body="Police confirm white Lexus and Ford pickup collision.", locations=["Southwest Rosser Boulevard"], agencies=["Port St. Lucie Police"], published_at="Mon, 28 Dec 2026 10:30:00 -0500")
    assert compare(a,b)[0] >= 0.86
