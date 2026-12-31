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


def test_committed_editor_overlay_exact_archive_handoff():
    # Real git baseline, not a mocked policy loader. Reproduce the Dec. 31
    # publication push and prove that the working tree cannot authorize itself.
    import json
    import subprocess
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from scripts.verify_automatic_publication_transition import verify

    retired = "2026-12-31-family-friendly-new-years-events-across-the-treasure-coast-and-palm-beach-county"
    other = "2027-01-01-family-friendly-new-years-events-across-the-treasure-coast-and-palm-beach-county"
    destination = "https://treasurecoast.today/archive.html"
    original_html = '<h1 class="article-headline">Original article</h1><div class="article-body">Reporting</div>'
    handoff = (
        f'<link rel="canonical" href="{destination}">'
        '<meta name="robots" content="noindex,nofollow">'
        f'<meta http-equiv="refresh" content="0; url={destination}">'
        f'<script>window.location.replace("{destination}");</script>'
    )
    policy = {"retirements": [{
        "slug": retired, "action": "retire", "target_path": "/archive.html",
        "source_domain": "wpbf.com", "reason": "Editor directed removal of exact duplicate",
        "block_date_shifted_republication": True, "republish_window_days": 3,
    }]}
    rows = [article(slug, source_url="https://www.wpbf.com/article/example") for slug in (retired, other)]

    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        def git(*args):
            return subprocess.check_output(["git", "-C", tmp, *args], text=True, stderr=subprocess.DEVNULL).strip()
        def write(path, data):
            p = root / path
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
        def commit(message):
            git("add", ".")
            git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-m", message)
            return git("rev-parse", "HEAD")
        def rejected(base, slug):
            try:
                verify(root, base)
            except RuntimeError as exc:
                assert "PUBLICATION OWNERSHIP GATE BLOCKED AUTOMATION" in str(exc)
                assert slug in str(exc)
            else:
                raise AssertionError("Unapproved retirement accepted: " + slug)

        git("init")
        write("archive.json", rows)
        write("data/canonical-redirects.json", {"redirects": []})
        write("_redirects", "")
        for slug in (retired, other):
            write(f"articles/{slug}.html", original_html)
        unapproved = commit("Existing articles")
        write("data/source-retirement-editor-overrides.json", policy)
        base = commit("Editor approves exact retirement")
        write("archive.json", [rows[1]])
        write(f"articles/{retired}.html", handoff)

        verify(root, base)
        rejected(unapproved, retired)  # Policy merely present in the working tree.
        # Matching redirect metadata must not disguise an actual article.
        for markup in (
            '<h1 class="article-headline">Replacement story</h1><div class="article-body">Replacement reporting</div>',
            '<div class="ARTICLE-BODY">Replacement reporting</div>',
            '<h1 class="article-headline">Replacement story</h1>',
            '<article>Replacement reporting</article>',
            '<script type="application/ld+json">{"@type":"NewsArticle"}</script>',
        ):
            write(f"articles/{retired}.html", handoff + markup)
            rejected(base, retired)
        write(f"articles/{retired}.html", handoff.replace(destination, "https://treasurecoast.today/articles/unrelated.html"))
        rejected(base, retired)
        write(f"articles/{retired}.html", handoff.replace("noindex,nofollow", "index,follow"))
        rejected(base, retired)
        write(f"articles/{retired}.html", handoff)
        write("_redirects", f"/articles/{retired}.html /articles/unrelated.html 301!")
        rejected(base, retired)
        write("_redirects", "")
        write("archive.json", [])
        write(f"articles/{other}.html", handoff)
        rejected(base, other)  # No permission to erase an already-published date-shifted URL.

        git("reset", "--hard", base)
        wrong_source = [dict(rows[0], source_url="https://wpbf.com.example.org/article"), rows[1]]
        write("archive.json", wrong_source)
        mismatched = commit("Unexpected source on existing article")
        write("archive.json", [rows[1]])
        write(f"articles/{retired}.html", handoff)
        rejected(mismatched, retired)
