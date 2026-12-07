from tct_engine.public_event_details import public_event_detail_errors

HEADLINE = "Free Stuart menorah lighting set for Dec. 9 as Hanukkah celebrations continue"
BAD = (
    "The free Stuart Chanukah Menorah Lighting is set for 7 p.m. Wednesday, "
    "Dec. 9, following a public menorah lighting at Tradition Square at "
    "4:30 p.m. Sunday, Dec. 6.\n\n"
    "The Tradition Square event is also free.\n\n"
    "In Wellington, a Grand Menorah Lighting is scheduled for 5:30 p.m. "
    "Friday beside the Wellington Amphitheater."
)
GOOD = (
    "A free public menorah lighting will take place at 7 p.m. Wednesday, "
    "Dec. 9, at the RiverWalk Stage in downtown Stuart.\n\n"
    "The Chabad Jewish Center is organizing the event."
)


def test_original_stuart_regression_does_not_borrow_another_venue():
    assert "public_event_venue_missing" in public_event_detail_errors(HEADLINE, BAD)


def test_corrected_stuart_story_passes():
    assert public_event_detail_errors(HEADLINE, GOOD, source_text=GOOD) == []


def test_headline_alone_or_unrelated_event_cannot_supply_location():
    assert public_event_detail_errors(HEADLINE, "A lighting is planned at Tradition Square.")
    assert public_event_detail_errors(HEADLINE, GOOD, source_text=BAD) == [
        "public_event_venue_not_supported_for_headline_event"
    ]


def test_missing_time_or_date_fails():
    assert "public_event_start_time_missing" in public_event_detail_errors(
        HEADLINE, "A Stuart menorah lighting is set for Wednesday at RiverWalk Stage."
    )
    assert "public_event_date_missing" in public_event_detail_errors(
        HEADLINE, "A Stuart menorah lighting is set for 7 p.m. at RiverWalk Stage."
    )


def test_other_public_event_and_address():
    headline = "Fort Pierce parade scheduled for Saturday"
    body = "The Fort Pierce parade is scheduled for 10 a.m. Saturday at 123 Main Street."
    assert public_event_detail_errors(headline, body, source_text=body) == []


def test_non_event_news_and_cancelled_events_not_held():
    assert public_event_detail_errors("Stuart police announce arrest", "An arrest was made.") == []
    assert public_event_detail_errors("Stuart parade cancelled for Saturday", "It was cancelled.") == []
    assert public_event_detail_errors("Stuart parade road closures planned for Saturday", "Roads will close.") == []


def test_multicity_roundup_not_treated_as_one_event():
    assert public_event_detail_errors("Stuart and Fort Pierce parades set for Saturday", "Roundup.") == []
