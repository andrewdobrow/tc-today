from scripts.verify_automatic_publication_transition import violations, _is_stub, alias_surface_violations, _host_redirects, _stub_target, _orphan_page_violation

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

def test_existing_host_alias_cannot_change_even_if_manifest_is_unchanged():
    prior={"old":"correct"}
    old={"/articles/old.html":"/articles/correct.html"}
    wrong={"/articles/old.html":"/articles/wrong.html"}
    assert alias_surface_violations(prior,old,wrong,{}, {}, {})
    assert not alias_surface_violations(prior,old,old,{}, {}, {})

def test_existing_html_alias_cannot_change_even_if_manifest_is_unchanged():
    original='<meta http-equiv="refresh"><link rel="canonical" href="https://treasurecoast.today/articles/correct.html">'
    wrong=original.replace("correct","wrong")
    assert alias_surface_violations({"old":"correct"}, {}, {}, {"old":_stub_target(original)}, {"old":_stub_target(wrong)}, {})
    assert not alias_surface_violations({"old":"correct"}, {}, {}, {"old":_stub_target(original)}, {"old":_stub_target(original)}, {})

def test_conflicting_host_redirect_lines_fail_closed():
    try:
        _host_redirects("/articles/old.html /articles/first.html 301!\n/articles/old.html /articles/second.html 301!\n")
    except RuntimeError:
        pass
    else:
        raise AssertionError("duplicate conflicting redirects accepted")

def test_orphaned_article_outside_archive_still_owns_its_url():
    old='<h1 class="article-headline">Original story</h1><div class="article-body">Original reporting</div>'
    new='<meta http-equiv="refresh" content="0;url=wrong">'
    assert _orphan_page_violation("articles/orphan.html",old,new)
    assert not _orphan_page_violation("articles/orphan.html",old,old)
