from scripts.verify_automatic_publication_transition import violations, _is_stub

def article(slug="published", **kwargs):
    return dict(slug=slug, canonical_slug=slug, publication_id="publication:"+slug,
                first_published="Sun, 27 Dec 2026 16:52:47 -0500", **kwargs)

def test_machine_cannot_remove_or_redirect_a_published_story():
    old=[article()]
    assert any("would redirect" in x for x in violations(old, [], {}, {"published":"different-crash"}))
    assert any("would disappear" in x for x in violations(old, [], {}, {}))

def test_new_same_run_alias_and_legitimate_update_allowed():
    old=[article()]
    after=[dict(article(),headline="Updated: police seek witnesses",lastmod="2026-12-28")]
    assert violations(old,after,{},{"new-same-run-copy":"published"})==[]

def test_existing_alias_cannot_be_retargeted():
    assert any("retargeted" in x for x in violations([],[],{"old-alias":"original"},{"old-alias":"unrelated"}))

def test_explicit_exact_editor_policy_only():
    old=[article()]
    p=[{"slug":"published","action":"canonical_redirect","target_slug":"approved","reason":"editor reviewed exact pair"}]
    assert violations(old,[],{},{"published":"approved"},p)==[]
    assert violations(old,[],{},{"published":"unrelated"},p)

def test_publication_owner_and_first_timestamp_stable():
    before=[article()]
    after=[dict(article(),publication_id="new-owner",first_published="2026-12-28")]
    assert len(violations(before,after,{},{}))==2

def test_detect_actual_redirect_stub_not_article_script():
    assert _is_stub('<meta http-equiv="refresh" content="0;url=x">')
    assert not _is_stub('<h1 class="article-headline">Story</h1><script>location.replace(url)</script>')
