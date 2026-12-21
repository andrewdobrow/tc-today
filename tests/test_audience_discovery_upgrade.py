from scripts import audience_discovery as d
from scripts import build_audience_features as f


def story(slug, headline, date="2026-11-01", **extra):
    return {"slug": slug, "headline": headline, "date": date, "county_keys": ["martin"], **extra}


def test_development_beats_incidental_groundbreaking():
    current = story("rio", "Rio Marine Village breaks ground in Jensen Beach with 342 apartments and marina")
    unrelated = story("school", "Murray Middle School breaks ground on $33 million rebuild")
    related = story("housing", "Commission approves residential development with 150 townhouses")
    _, rows = f._related_entries(current, [unrelated, related])
    assert rows[0]["slug"] == "housing"
    assert not f._strong_related_match(current, unrelated)


def test_historical_named_project_found_outside_recent_pool():
    old = story("old", "Rio Marine Village receives approval")
    current = story("now", "Rio Marine Village begins construction")
    index = d.historical_index([old])
    assert old in d.historical_candidates(current, index)


def test_contextual_link_is_exact_idempotent_and_keeps_quotes_and_lead():
    old = story("old", "Rio Marine Village receives approval")
    current = story("now", "New project opens", "2026-12-01")
    page = '<div class="article-body"><p>Rio Marine Village is planned.</p><p>Work at Rio Marine Village starts this month.</p><p>“Rio Marine Village is great,” she said.</p></div>'
    updated = d.context_links(page, current, [old], {"old": old})
    assert updated.count('data-tct-recirculation-link="contextual"') == 1
    assert d.OWN_LINK.sub(lambda m: m.group(1), updated) == page
    assert d.context_links(updated, current, [old], {"old": old}) == updated
    assert d.context_links(page, current, [old], {}) == page
    assert d.context_links(page, dict(current, sponsored=True), [old], {"old": old}) == page


def test_no_future_target_or_redirect(tmp_path):
    old = story("old", "Rio Marine Village receives approval", "2026-12-02")
    current = story("now", "New project opens", "2026-12-01")
    page = '<div class="article-body"><p>Lead.</p><p>Work at Rio Marine Village starts this month.</p></div>'
    assert d.context_links(page, current, [old], {"old": old}) == page
    folder = tmp_path / "articles"
    folder.mkdir()
    (folder / "old.html").write_text('<head><meta http-equiv="refresh" content="0;url=/other"></head><h1 class="article-headline">Redirect</h1>')
    assert d.public_targets(tmp_path, [old]) == {}


def test_description_uses_complete_sentence_and_keeps_dates():
    page = '<head><meta name="description" content="Truncated wor"><script type="application/ld+json">{"@type":"NewsArticle","datePublished":"2026-12-01","dateModified":"2026-12-01","description":"Old"}</script></head><div class="article-body"><p>St. Lucie County approved a new road improvement plan on Monday. More details follow.</p></div>'
    updated = d.refresh_description(page)
    assert "St. Lucie County approved a new road improvement plan on Monday." in updated
    assert updated.count("2026-12-01") == 2
    assert d.refresh_description(updated) == updated


def test_directory_reconciliation_is_idempotent(tmp_path):
    path = tmp_path / "development"
    path.mkdir()
    (path / "index.html").write_text("hub")
    block = d.directory(tmp_path)
    result = d.insert_directory("<main>News</main>", block)
    assert 'href="/development/"' in result
    assert d.insert_directory(result, block) == result


def test_context_rebuild_ignores_existing_owned_inline_link():
    old = story("old", "Rio Marine Village receives approval")
    current = story("now", "New project opens", "2026-12-01")
    page = '<div class="article-body"><p>Lead.</p><p>Work at Rio Marine Village starts this month.</p><!-- TCT_ARTICLE_INLINE_RECOMMENDATION_START --><aside><a href="/articles/old.html">Also read</a></aside><!-- TCT_ARTICLE_INLINE_RECOMMENDATION_END --></div>'
    updated = d.context_links(page, current, [old], {"old": old})
    assert 'data-tct-recirculation-link="contextual"' in updated
    assert d.context_links(updated, current, [old], {"old": old}) == updated


def test_hub_sitemap_does_not_touch_event_entries(tmp_path):
    path = tmp_path / "development"
    path.mkdir()
    (path / "index.html").write_text("hub")
    sitemap = tmp_path / "sitemap.xml"
    sitemap.write_text('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>https://treasurecoast.today/events/example.html</loc></url></urlset>')
    assert d.append_hub_sitemap(tmp_path)["added"] == 1
    assert "https://treasurecoast.today/events/example.html" in sitemap.read_text()
    assert "https://treasurecoast.today/development/" in sitemap.read_text()
    assert d.append_hub_sitemap(tmp_path)["added"] == 0


def test_development_hub_recovers_county_articles_from_headlines_and_teasers():
    cases = [
        ("Sebastian to consider 404-acre Liberty Park annexation Dec. 2", ""),
        ("St. Lucie County approves 72-site RV park north of Fort Pierce", ""),
        ("Port St. Lucie extends Tradition Regional Park construction deadline to April 2027", ""),
        ("Fort Pierce to consider 181-townhome community off Sunrise Boulevard", ""),
        ("159-acre industrial park proposed west of Kings Highway", ""),
        ("Martin County approves Indiantown fairgrounds plan", "Commissioners approved the major final site plan."),
        ("Indian River County rejects agricultural enclave request for 35-acre property", ""),
        ("Martin County seeks conservation designation for 40 acres", "The county is changing the land-use designation and zoning."),
        ("Vero Beach ends Three Corners talks amid dispute over deposit extension", "The talks concern a waterfront redevelopment."),
        ("Martin County approves Tropical Farms water treatment plant expansion", ""),
        ("Martin County revises flood mitigation plans for eight Palm City neighborhoods", ""),
        ("Port St. Lucie approves Costco, Entertainment District, Rehab Hospital", "The council approved three major site plans for development."),
    ]
    for i, (headline, teaser) in enumerate(cases):
        row = story(str(i), headline, teaser=teaser)
        assert "development" in d.hub_topic_keys(row), headline


def test_development_hub_excludes_incidental_venues_and_nonlocal_projects():
    for headline, teaser in [
        ("Port St. Lucie man arrested at apartment complex", "Police arrested a suspect at a residential development."),
        ("Stuart warns businesses of fake city invoices", "The emails request development fees."),
        ("Fort Pierce construction truck crashes on highway", ""),
        ("Local students complete internship", "The Economic Development Council organized the internship."),
        ("Fellsmere rabies alert near Sonrise Apartments", ""),
    ]:
        assert "development" not in d.hub_topic_keys(story("incident", headline, teaser=teaser))
    nonlocal_row = dict(story("outside", "Orlando approves 400 townhomes"), county_keys=[], category_key="florida")
    assert "development" not in d.hub_topic_keys(nonlocal_row)


def test_development_hub_displays_all_public_canonical_matches(tmp_path):
    folder = tmp_path / "articles"
    folder.mkdir()
    rows = []
    for i in range(55):
        slug = f"local-project-{i}"
        row = story(slug, f"Martin County approves {i + 50} townhomes")
        rows.append(row)
        (folder / f"{slug}.html").write_text(
            f'<head><link rel="canonical" href="https://treasurecoast.today/articles/{slug}.html"></head><h1 class="article-headline">Story</h1>'
        )
    rows.append(story("sponsored", "New residential development", sponsored=True))
    (folder / "sponsored.html").write_text(
        '<head><link rel="canonical" href="https://treasurecoast.today/articles/sponsored.html"></head><h1 class="article-headline">Sponsored</h1>'
    )
    rows.append(story("redirect", "Development approved"))
    (folder / "redirect.html").write_text('<head><meta http-equiv="refresh" content="0;url=/other"></head>')
    rows.append(story("not-published", "Townhome proposal"))
    report = d.render_hubs(
        tmp_path, rows, page_head=lambda *a, **k: "", page_header=lambda **k: "",
        page_footer=lambda: "", story_card=lambda r: f'<a href="/articles/{r["slug"]}.html">{r["headline"]}</a>',
        county_keys=lambda r: r["county_keys"], cities=[], entry_date=lambda r: r["date"],
        entry_cities=lambda r: [],
    )
    assert report["development"] == {"stories": 55, "displayed": 55, "rendered": True}
    page = (tmp_path / "development" / "index.html").read_text()
    assert all(f'/articles/local-project-{i}.html' in page for i in range(55))
    assert not any(f'/articles/{slug}.html' in page for slug in ("sponsored", "redirect", "not-published"))
    assert report["martin"]["displayed"] == 40


def test_rio_marine_village_belongs_to_both_housing_and_development():
    row = story(
        "2026-11-16-rio-marine-village-breaks-ground-in-jensen-beach-with-342-apartments-and-marina",
        "Rio Marine Village breaks ground in Jensen Beach with 342 apartments and marina",
        date="2026-11-16",
        category_key="martin",
        teaser="Rio Marine Village, a 30-acre mixed-use development in Jensen Beach, broke ground after more than five years of planning.",
    )
    assert {"development", "housing"} <= d.hub_topic_keys(row)
    assert row["category_key"] == "martin"


def test_housing_hub_requires_substantive_housing_subject():
    relevant = [
        ("96-home development proposed at 74th Avenue and 33rd Street", ""),
        ("450-townhome development on Orange Avenue heads to Fort Pierce hearing", ""),
        ("St. Lucie County rejects land-use change that could allow nearly 500 homes", ""),
        ("Fort Pierce considers allowing backyard homes", "The plan would allow accessory dwelling units."),
        ("Port St. Lucie apartment residents report unanswered maintenance requests, mold", ""),
        ("Treasure Coast single-family home prices rise after two-year decline", ""),
        ("Treasure Coast renters face high costs as rental market holds flat", ""),
        ("Martin County considers raising disaster housing assistance limit to $25,000", ""),
        ("Applications open for free temporary RV housing for Martin County flood survivors", ""),
        ("Jensen Beach family seeks housing and repair funding after flooding destroys home interior", ""),
        ("Pulte Homes targets budget-conscious buyers with new St. Lucie County development", "The national homebuilder is bringing more affordable housing options to St. Lucie County."),
    ]
    for headline, teaser in relevant:
        assert "housing" in d.hub_topic_keys(story("housing", headline, teaser=teaser)), headline

    irrelevant = [
        ("Port St. Lucie apartment burglar caught after homeowner watches break-in", ""),
        ("One hospitalized after apartment fire at Peacock Run complex", ""),
        ("Vandrell Jacobs sentenced to 10 years for Vero Beach Orangewood Apartments shooting", ""),
        ("Fellsmere rabies alert issued after positive bat near Sonrise Apartments", ""),
        ("Fort Pierce women charged after neglected dog dies at Pine Creek Apartments", ""),
        ("Construction begins on 18-hole golf course at Esplanade at Solaeris", "The golf course is in a residential community."),
        ("Fort Pierce property listed on real estate market", "A residential property is available for sale."),
        ("St. Lucie County study finds public building impact fees fall short of calculated costs of growth", "The study calculates charges for new homes and businesses."),
        ("159-acre industrial park proposed west of Kings Highway", ""),
        ("Port St. Lucie extends Tradition Regional Park construction deadline", ""),
    ]
    for headline, teaser in irrelevant:
        assert "housing" not in d.hub_topic_keys(story("other", headline, teaser=teaser)), headline


def test_housing_hub_keeps_statewide_policy_but_not_nonlocal_project():
    statewide = dict(story("state", "Florida's updated Live Local Act takes effect, expanding affordable housing opportunities"), county_keys=[], category_key="florida")
    insurance = dict(story("insurance", "61% of Florida home insurance shoppers report difficulty finding coverage"), county_keys=[], category_key="florida")
    nonlocal_project = dict(story("outside", "Wellington Green's vacant Nordstrom could become 620-unit apartment complex"), county_keys=[], category_key="business")
    assert "housing" in d.hub_topic_keys(statewide)
    assert "housing" in d.hub_topic_keys(insurance)
    assert "housing" not in d.hub_topic_keys(nonlocal_project)


def test_housing_excludes_conservation_and_isolated_property_damage():
    conservation = story("land", "Indian River Land Trust seeks to protect 48 acres along lagoon from development",
                         teaser="County planners support changing residential zoning to conservation.")
    damage = dict(story("damage", "Florida Homeowner Faces Repairs After Hurricane Milton Destroys Roof Two Months After Paying Off Mortgage",
                        teaser="A Florida man faces repair costs without home insurance."), county_keys=[], category_key="florida")
    assert "housing" not in d.hub_topic_keys(conservation)
    assert "housing" not in d.hub_topic_keys(damage)



def test_topic_hub_news_titles_are_consistent_across_search_and_navigation(tmp_path, monkeypatch):
    """News hubs keep their news titles; buying guides retain distinct shopping branding."""
    import json
    from html import escape
    import re

    expected = {
        "development": "Treasure Coast Development News",
        "traffic": "Treasure Coast Traffic News & Roadwork",
        "housing": "Treasure Coast Housing News",
        "property-taxes": "Treasure Coast Property Tax News",
        "hurricane-guide": "Treasure Coast Hurricane News & Preparedness",
        "buying-guides": "Buying Guides",
    }
    assert set(d.TOPICS) == set(expected)
    rows = [story(f"{key}-{i}", f"Story {i}", topic=key) for key in expected for i in range(3)]
    monkeypatch.setattr(d, "public_targets", lambda root, archive: {r["slug"]: r for r in archive})
    monkeypatch.setattr(d, "hub_topic_keys", lambda row: {row["topic"]})
    (tmp_path / "index.html").write_text("<main>Home</main>", encoding="utf-8")
    report = d.render_hubs(
        tmp_path, rows, page_head=f._page_head, page_header=lambda **k: "",
        page_footer=lambda: "", story_card=lambda r: f'<a href="/articles/{r["slug"]}.html">{r["headline"]}</a>',
        county_keys=lambda r: r["county_keys"], cities=[], entry_date=lambda r: r["date"],
        entry_cities=lambda r: [],
    )
    home = (tmp_path / "index.html").read_text(encoding="utf-8")
    for slug, title in expected.items():
        assert report[slug]["rendered"]
        page = (tmp_path / slug / "index.html").read_text(encoding="utf-8")
        label = escape(title)
        full_title = label + " | Treasure Coast Today"
        assert f"<h1>{label}</h1>" in page
        assert f"<title>{full_title}</title>" in page
        assert f'<meta property="og:title" content="{full_title}">' in page
        description = escape(d.TOPICS[slug][2], quote=True)
        if slug == "buying-guides":
            assert "at no additional cost to you" in description
            assert "news" not in title.lower()
        else:
            assert "news" in description.lower()
        assert f'<meta name="description" content="{description}">' in page
        assert f'<meta property="og:description" content="{description}">' in page
        canonical = f"https://treasurecoast.today/{slug}/"
        assert f'<link rel="canonical" href="{canonical}">' in page
        schema = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', page).group(1))
        assert schema["name"] == title and schema["url"] == canonical
        assert schema["description"] == d.TOPICS[slug][2]
        listing_heading = "All buying guides" if slug == "buying-guides" else "Latest news"
        assert f"<h2>{listing_heading}</h2>" in page
        assert f'<a href="/{slug}/">{label}</a>' in home
        article = d.article_topic_links("<!-- TCT_ARTICLE_RECIRCULATION_END -->", rows[list(expected).index(slug) * 3], tmp_path)
        assert f'<a href="/{slug}/">{label}</a>' in article



def test_expired_incidents_are_not_recommended_even_as_fallback():
    from datetime import datetime
    now = datetime.fromisoformat("2026-12-18T21:30:00-05:00")
    current = story("link", "Proposed I-95–Turnpike link in Martin County would get $69.5 million for engineering, land", "2026-12-17")
    expired = [
        story("old-crash", "Three-vehicle crash injures seven, closes northbound I-95 in Martin County", "2026-11-05"),
        story("reopened", "Florida's Turnpike lanes reopen after Martin County crash sends five to hospitals", "2026-12-18"),
        story("old-alert", "Left lane of I-95 southbound blocked near Stuart due to roadway debris", "2026-12-16"),
        story("expired-weekly", "Treasure Coast traffic report: I-95 ramp closures, roadwork planned Dec. 4–11", "2026-12-04"),
        story("vehicle-fire", "Vehicle fire closes southbound Florida's Turnpike", "2026-10-12"),
    ]
    background = story("funding", "Martin County faces $2.1 billion transportation funding gap as needs outpace available money", "2026-07-13")
    intersection = story("intersection", "Pratt Whitney and Bridge Roads intersection backs up Martin County commuters", "2026-09-30")
    title, result = f._related_entries(current, expired + [background, intersection], now=now)
    assert title == "Related Coverage"
    assert {row["slug"] for row in result} == {"funding", "intersection"}
    assert all(f._strong_related_match(current, row) for row in result)
    assert "transportation-background" in d.recommendation_topics(background)
    assert background in d.historical_candidates(current, d.historical_index([background]))


def test_freshness_uses_publication_time_not_copy_updates():
    from datetime import datetime
    now = datetime.fromisoformat("2026-12-18T21:30:00-05:00")
    source = story("source", "New road construction plan")
    crash = story("crash", "Crash blocks right lane at Becker Road exit on Florida's Turnpike", "2026-12-17",
                  first_published="Thu, 17 Dec 2026 20:30:00 -0500", lastmod="2026-12-18",
                  updated_at="2026-12-18T23:00:00Z")
    assert not d.recommendation_eligible(source, crash, now)
    assert d.recommendation_eligible(source, dict(crash, first_published="Fri, 18 Dec 2026 10:00:00 -0500"), now)
    assert not f._strong_related_match(source, crash)
    assert d.recommendation_eligible(dict(source, incident_anchor_key="same-crash"), dict(crash, incident_anchor_key="same-crash"), now)
    assert not d.recommendation_eligible(dict(source, custom_series_key="weekly"), dict(crash, custom_series_key="weekly"), now)


def test_scheduled_and_weather_deadlines_are_eastern_and_inclusive():
    from datetime import datetime
    weekly = story("weekly", "Treasure Coast traffic report: roadwork planned Nov. 20–Dec. 4", "2026-11-20")
    assert d.recommendation_expiry(weekly).isoformat() == "2026-12-05T00:00:00-05:00"
    warning = story("warning", "Coastal flood warning covers St. Lucie County through 2 a.m. Thursday", "2026-10-26")
    assert d.recommendation_expiry(warning).isoformat() == "2026-10-29T02:00:00-04:00"
    closure = story("closed", "Road closure scheduled through Dec. 19 in Martin County", "2026-12-17")
    assert d.recommendation_expiry(closure).isoformat() == "2026-12-20T00:00:00-05:00"
    resolved = story("resolved", "I-95 lanes reopen after crash", "2026-12-18")
    assert not d.recommendation_eligible({}, resolved, datetime.fromisoformat("2026-12-18T10:00:00-05:00"))


def test_crash_lawsuits_and_safety_followups_keep_enduring_value():
    for headline in (
        "Stuart daughter files wrongful death suit after Florida Turnpike crash killed three in St. Lucie County",
        "After Fatal Crash, Neighbors Press FDOT for Lighting on Port St. Lucie Boulevard",
        "Port St. Lucie approves land transfer for Florida Turnpike interchange at Midway Road",
    ):
        assert d.recommendation_expiry(story("background", headline)) is None, headline


def test_contextual_links_do_not_recommend_expired_crash_by_road_name():
    from datetime import datetime
    current = story("now", "Bridge Road intersection improvements planned", "2026-12-17")
    crash = story("crash", "Crash shuts down Bridge Road", "2026-10-01")
    page = '<div class="article-body"><p>Lead.</p><p>Improvements on Bridge Road are planned.</p></div>'
    assert d.context_links(page, current, [crash], {"crash": crash}, now=datetime.fromisoformat("2026-12-18T20:00:00-05:00")) == page


def test_real_martin_highway_article_recommendations_have_reader_value():
    import json
    from pathlib import Path
    from datetime import datetime
    root = Path(__file__).resolve().parents[1]
    archive = json.loads((root / "archive.json").read_text(encoding="utf-8"))
    current = next(row for row in archive if row["slug"] == "2026-12-17-proposed-i-95turnpike-link-in-martin-county-would-get-695-million-for-engineerin")
    now = datetime.fromisoformat("2026-12-18T21:30:00-05:00")
    pool = sorted(archive, key=f._entry_date, reverse=True)[:300] + d.historical_candidates(current, d.historical_index(archive))
    _, rows = f._related_entries(current, pool, now=now)
    assert rows
    assert all(d.recommendation_kind(row) == "durable" for row in rows)
    assert any("transportation funding gap" in row["headline"].lower() for row in rows)
    assert any("bridge roads intersection" in row["headline"].lower() for row in rows)



def test_reopening_inflections_and_pedestrian_safety_regression():
    from datetime import datetime
    now = datetime.fromisoformat("2026-12-18T10:00:00-05:00")
    for verb in ("reopen", "reopens", "reopened"):
        row = story("cleared", f"I-95 lanes {verb} after crash", "2026-12-18")
        assert not d.recommendation_eligible({}, row, now), verb
    planned = story("scheduled", "Road closed for construction; lanes will reopen Dec. 19",
                    "2026-12-18", teaser="Road closure scheduled through Dec. 19")
    assert d.recommendation_eligible({}, planned, now)
    current = story("road", "Family seeks road safety improvements after teen killed")
    for headline in ("Family questions walking safety after teen death",
                     "Road safety improves after pedestrian collision"):
        row = story("related", headline)
        assert d.recommendation_kind(row) == "durable", headline
        assert d.recommendation_expiry(row) is None
        assert f._strong_related_match(current, row), headline
    isolated = story("collision", "Pedestrian collision blocks lanes on I-95", "2026-12-17")
    assert d.recommendation_kind(isolated) == "incident"
    assert not f._strong_related_match(current, isolated)



def test_election_results_expire_in_every_recommendation_pool():
    from datetime import datetime
    now = datetime.fromisoformat("2026-12-18T21:30:00-05:00")
    source = story("grad", "Indian River County graduation rate reaches 98%, lifting district to fifth in Florida", "2026-12-18")
    for headline, teaser in (
        ("Brian Mast wins reelection in Florida's 21st Congressional District", "Republican Brian Mast won reelection Tuesday."),
        ("Rick Meltzer wins open Port St. Lucie City Council District 1 seat", "Rick Meltzer won the open city council seat."),
        ("Roberts wins reelection to Martin County School Board District 1 with 60.14%", ""),
        ("Troy Ingersoll wins sixth term on St. Lucie County School Board, defeating Lisa Kessler", ""),
        ("David Jolly wins St. Lucie County as turnout rises despite flooding", "Democrat David Jolly received approximately 51% of the county's vote for governor."),
        ("Martin County election results: Live coverage of Florida midterm races", ""),
        ("Giordano unseats Martin as Port St. Lucie mayor; voters reject extra trash pickup", ""),
        ("Indian River County School Board District 2 candidates seek election", ""),
        ("Indian River County early voting ends Saturday ahead of Tuesday election", ""),
    ):
        row = story("old-election", headline, "2026-11-03", teaser=teaser)
        assert d.recommendation_kind(row).startswith("election-"), headline
        assert not d.recommendation_eligible(source, row, now), headline
        assert f._related_entries(source, [row], now=now)[1] == [], headline
        assert not f._strong_related_match(source, row), headline


def test_election_expiry_preserves_governance_and_unrelated_meanings():
    from datetime import datetime
    now = datetime.fromisoformat("2026-12-18T21:30:00-05:00")
    for headline in (
        "Florida Legislature Approves Property Tax Cut Plan for November Ballot",
        "Fort Pierce commission votes not to renew city attorney's contract",
        "Indian River County school board picks Jacobs as preferred superintendent candidate",
        "New mayor announces city charter proposal",
        "Orlando Health opens new primary care facility in Vero Beach",
        "Fort Pierce boxing gym wins three state titles",
        "Jensen Beach man wins lottery prize",
        "Three lawsuits challenge Florida property tax amendment ballot language before November vote",
    ):
        assert d.recommendation_expiry(story("durable", headline)) is None, headline
    old = story("result", "Brian Mast wins reelection in Florida's 21st Congressional District", "2026-11-03", editorial_event_key="race-21")
    assert d.recommendation_eligible(story("followup", "Certification challenge filed in congressional race", editorial_event_key="race-21"), old, now)
    assert not d.recommendation_eligible(story("other", "New school grades published", custom_series_key="election"), dict(old, custom_series_key="election"), now)


def test_real_graduation_story_prioritizes_local_education_over_election_results():
    import json
    from pathlib import Path
    from datetime import datetime
    archive = json.loads((Path(__file__).resolve().parents[1] / "archive.json").read_text(encoding="utf-8"))
    current = next(row for row in archive if row["slug"] == "2026-12-18-indian-river-county-graduation-rate-reaches-98-lifting-district-to-fifth-in-flor")
    pool = sorted(archive, key=f._entry_date, reverse=True)[:300] + d.historical_candidates(current, d.historical_index(archive))
    label, results = f._related_entries(current, pool, now=datetime.fromisoformat("2026-12-18T21:30:00-05:00"))
    assert label == "Related Coverage"
    assert all(not d.recommendation_kind(row).startswith("election-") for row in results)
    assert all(d.education_background(row) for row in results[:3])
    assert all("indian_river" in row.get("county_keys", []) for row in results[:3])
    assert any("rating for fourth consecutive year" in row["headline"].lower() for row in results)
    assert any("reading proficiency" in row["headline"].lower() for row in results)
    assert not f._strong_related_match(current, story("fire", "St. Lucie County Fire District reverses firings in hazing case"))



def test_vote_share_in_teaser_disambiguates_county_election_win():
    for wording in ("vote for governor", "votes for governor", "vote share for governor"):
        result = story("result", "David Jolly wins St. Lucie County as turnout rises despite flooding",
                       "2026-11-04", teaser=f"The candidate received 51% of the {wording}.")
        assert d.recommendation_kind(result) == "election-result", wording
    sports = story("sports", "Local team wins district championship as turnout rises",
                   teaser="The school welcomed a large crowd to the game.")
    assert d.recommendation_kind(sports) == "durable"
