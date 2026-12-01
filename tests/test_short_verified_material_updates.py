"""Production-shaped regression for an 81-word missing-person resolution.

The excerpt is a synthetic source fixture preserving the verified incident facts,
not a verbatim reproduction of the publisher's article.
"""
from tct_engine.semantic_material_update import validate_material_update


SLUG = "2026-11-30-indian-river-county-deputies-seek-help-finding-jnaya-voltaire-missing-since-sept"
CANONICAL = {
    "slug": SLUG,
    "headline": "Indian River County deputies seek help finding J'Naya Voltaire, missing since September",
    "body": "The Indian River County Sheriff's Office asked for help finding J'Naya Voltaire. She was last seen September 16 near 27th Avenue. Deputies asked anyone with information to contact the sheriff's office.",
}
SOURCE = (
    "The Indian River County Sheriff's Office announced Monday afternoon that J'Naya Voltaire was found safe. "
    "Deputies previously asked the public for help locating Voltaire, who had been missing since September. "
    "According to the sheriff's office, she was last seen September 16 at about 6 p.m. near 27th Avenue. "
    "The initial notice had asked residents who knew her whereabouts to contact investigators. "
    "The sheriff's office later updated that notice to report the conclusion of the search."
)
INCOMING = {
    "headline": "Indian River County deputies search for missing girl last seen in September",
    "source_quality": "full",
    "source_type": "full_source",
    "article_text": SOURCE,
    "body": SOURCE,
}
DECISION = {
    "status": "validated", "action": "update_existing_canonical",
    "same_real_world_event": True, "material_new_update": True,
    "selected_candidate_slug": SLUG,
    "novel_facts": ["The sheriff's office announced Monday afternoon that Voltaire had been found safe."],
}
COPY = {
    "headline": "Missing J'Naya Voltaire found safe, Indian River County sheriff's office says",
    "teaser": "The Indian River County Sheriff's Office confirmed Monday that J'Naya Voltaire, missing since September, had been found safe.",
    "body": (
        "J'Naya Voltaire, who had been missing since September, was found safe Monday, "
        "the Indian River County Sheriff's Office announced that afternoon.\n\n"
        "Deputies had previously sought the public's help locating Voltaire, who was last seen "
        "September 16 near 27th Avenue. The search appeal is no longer active."
    ),
}


def check(incoming=INCOMING, decision=DECISION, copy=COPY):
    return validate_material_update(copy, canonical=CANONICAL, incoming=incoming, decision=decision)


def test_short_verified_resolution_passes_without_padding():
    result = check()
    assert result["status"] == "validated", result["validation_errors"]
    assert result["source_constrained_brief"]
    assert result["word_count"] < 80


def test_thin_or_unverified_source_cannot_use_short_update_exception():
    for incoming in (dict(INCOMING, source_quality="thin"),
                     dict(INCOMING, source_type="discovery_only"),
                     dict(INCOMING, article_text="Found safe.")):
        result = check(incoming=incoming)
        assert result["status"] != "validated"
        assert not result["source_constrained_brief"]
        assert "body_too_short" in result["validation_errors"]
    result = check(decision=dict(DECISION, selected_candidate_slug="another-incident"))
    assert result["status"] != "validated"
    assert not result["source_constrained_brief"]


def test_short_update_still_requires_new_development_and_geography():
    result = check(copy=dict(COPY, headline=CANONICAL["headline"]))
    assert result["status"] != "validated"
    assert "headline_not_refreshed_for_material_update" in result["validation_errors"]
    result = check(copy=dict(COPY, headline="Missing J'Naya Voltaire found safe Monday"))
    assert "headline_missing_canonical_geography" in result["validation_errors"]
