"""Coverage-loss incident regression tests, with synthetic source excerpts."""
from datetime import datetime, timezone
from email.utils import format_datetime

from scripts import generate
from tct_engine.critical_source_facts import named_suspect_facts
from tct_engine.source_boundaries import remove_recirc_html, strip_recirc_suffix

FOOTER = ("Man faces forgery, ID theft charges after alleged attempt to cash fraudulent "
          "$7,374 check Alachua County deputies arrested Example Person, 50, accused of "
          "trying to cash a fraudulent $7,374.92 check at a bank.")
ICE = "St. Lucie County high school senior transferred to ICE custody in Louisiana"


def test_retained_footer_does_not_become_mandatory_evidence():
    original = "An eighteen-year-old St. Lucie County student remains in immigration custody. His family attended a rally."
    source = {"title": ICE, "link": "https://cbs12.com/news/local/student"}
    assert strip_recirc_suffix(original + " " + FOOTER, source) == original
    assert generate._focus_extracted_source_text(original + " " + FOOTER, source) == original
    packet = generate._build_assignment_editor_packet(
        category_key="st_lucie", category_label="St. Lucie County",
        headlines=[dict(source, article_text=original + " " + FOOTER)],
    )
    assert not packet["source_inputs"][0]["_critical_named_suspects"]
    assert "Example Person" not in packet["source_inputs"][0]["article_text"]


def test_structural_recommendation_removal_preserves_real_article():
    html = ('<html><body><article><p>Police arrested Jordan Example after a burglary.</p>'
            '<div class="related-stories"><p>Police arrested Another Person in an unrelated fraud.</p></div>'
            '<p>Investigators said the burglary happened on Tuesday.</p></article></body></html>')
    clean = remove_recirc_html(html)
    assert "Another Person" not in clean
    assert "Jordan Example" in clean
    assert "happened on Tuesday" in clean
    assert named_suspect_facts("Police arrested Jordan Example after a burglary.")
    assert strip_recirc_suffix(FOOTER, {"title": "Alachua check forgery", "link": "https://cbs12.com/news/local/fraud"}) == FOOTER


def test_original_event_headline_beats_incidental_death_or_facility():
    source = {"story_form": "update", "title": "St. Lucie County family rallies for detained student",
              "_canonical_context_headline": ICE,
              "_canonical_context_body": "The student lost his mother years ago after she died."}
    item = {"story_form": "update", "headline": source["title"],
            "body": "A St. Lucie County high school senior in ICE custody in Louisiana is the focus of a rally organized by family and classmates."}
    result = generate._update_lead_diagnostics(item, source)
    assert result["baseline_anchor"] == "immigration_detention"
    assert result["baseline_present"]


def test_burglary_not_classified_as_infrastructure():
    source = {"story_form": "update", "title": "Four Palm City burglary defendants held without bond",
              "_canonical_context_headline": "Four men arrested in alleged Palm City armed burglary plot",
              "_canonical_context_body": "They were stopped on a road near a facility."}
    item = {"story_form": "update", "headline": source["title"],
            "body": "Four men arrested in an alleged Palm City armed burglary plot are being held without bond following a court hearing Thursday."}
    result = generate._update_lead_diagnostics(item, source)
    assert result["baseline_anchor"] == "criminal_case"
    assert result["baseline_present"]


def test_complete_source_event_evidence_beyond_preview_is_used():
    article = ("A Stuart dance studio has been rehearsing for its annual holiday show. " * 18
               + "The Cracked Nutcracker dance performance takes place Saturday, December 12, at 6 p.m. at the Sunrise Theatre in Fort Pierce.")
    item = {"title": "Stuart dance studio brings its holiday tradition to the stage",
            "headline": "Stuart dance studio brings its holiday tradition to the stage",
            "summary": "Students have been rehearsing.", "body": "Students have been rehearsing.",
            "article_text": article, "source_type": "full_source", "source_quality": "full",
            "link": "https://publisher.example/stuart/dance"}
    assert generate._category_eligibility_contract_assessment("things_to_do", item)["eligible"]


def test_verified_local_public_service_brief_not_blocked_by_low_hero_urgency():
    source = ("The Martin County sheriff's office says its non-emergency phone lines have been restored "
              "after an outage on Thursday. The disruption affected incoming and outgoing calls to its communications center. "
              "The agency had asked residents to use a temporary line while its regular non-emergency telephone service was unavailable.")
    row = {"title": "Martin County Sheriff's Office phone lines restored after outage",
           "headline": "Martin County Sheriff's Office phone lines restored after outage",
           "article_text": source, "source_word_count": len(source.split()), "source_quality": "full",
           "source_type": "full_source", "published_raw": format_datetime(datetime.now(timezone.utc)),
           "urgency_score": 4,
           "body": "The Martin County Sheriff's Office says its non-emergency phone lines were restored Thursday after an outage.\n\nThe agency said incoming and outgoing calls to its communications center were affected. Residents had been directed to a temporary line during the disruption."}
    assert generate._source_constrained_breaking_brief(row)
    assert generate._publishable_article(row)
    assert not generate._source_constrained_breaking_brief(dict(row, source_type="discovery_only"))


def test_writer_failure_does_not_discard_unrelated_valid_assignments(monkeypatch):
    packet = {"source_inputs": [{"source_index": 1, "title": "Bad source", "link": "https://example.com/1"},
                                {"source_index": 2, "title": "Good source", "link": "https://example.com/2"}]}
    monkeypatch.setattr(generate, "_build_assignment_editor_packet", lambda **kwargs: packet)
    monkeypatch.setattr(generate, "_run_assignment_editor", lambda *args, **kwargs: (
        {"hero": {"source_index": 1}, "cards": [{"source_index": 2}]}, {}, "editor", 0.1))
    def writer(packet, assignment, **kwargs):
        if assignment["source_index"] == 1:
            raise ValueError("source fact failure")
        return {"headline": "Good article", "source_index": 2, "body": "Valid copy."}, "writer", 0.1
    monkeypatch.setattr(generate, "_run_assignment_writer", writer)
    result = generate._run_live_assignment_editor_category("martin", "Martin County", [])
    assert result["hero"]["source_index"] == 2
    assert result["_coverage_writer_holds"][0]["source_index"] == 1


def test_coverage_recovery_invalidates_old_category_cache_independently(monkeypatch):
    source = {"title": "Martin County phone service restored", "article_text": "Verified source."}
    old_key = generate._category_generation_cache_key("martin", [source])
    source_key = generate._source_text_cache_key("https://example.com/article", 2500)
    monkeypatch.setattr(generate, "COVERAGE_RECOVERY_CONTRACT_VERSION", "older-contract")
    assert generate._category_generation_cache_key("martin", [source]) != old_key
    assert generate._source_text_cache_key("https://example.com/article", 2500) == source_key


def test_nested_recommendation_removal_preserves_following_reporting_and_json_ld():
    html = ('<article><p>First &amp; second.</p><aside class="related-stories">'
            '<div><img src="image.jpg"><p>Unrelated.</p></div></aside>'
            '<p>Keep this paragraph.</p></article>'
            '<script type="application/ld+json">{"articleBody":"Keep structured reporting."}</script>')
    cleaned = remove_recirc_html(html)
    assert "Unrelated" not in cleaned
    assert "First &amp; second." in cleaned
    assert "Keep this paragraph." in cleaned
    assert '{"articleBody":"Keep structured reporting."}' in cleaned
