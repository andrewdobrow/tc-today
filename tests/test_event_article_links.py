from scripts.event_article_links import sync_event_article_links, roundup_link_errors

def test_event_article_links_are_reciprocal_exact_and_idempotent(tmp_path):
    articles = tmp_path / "articles"
    events = tmp_path / "events"
    articles.mkdir()
    events.mkdir()
    target = "/events/0123456789abcdef01-first.html"
    other = "/events/0123456789abcdef02-second.html"
    for path in (target, other):
        (tmp_path / path.lstrip("/")).write_text('<aside><h2>More Treasure Coast events</h2></aside>')
    article = articles / "guide.html"
    article.write_text('<h1 class="article-headline">Guide</h1><div class="article-body"><p><a href="https://treasurecoast.today'+target+'">Details</a></p></div><a href="'+other+'">Unrelated footer link</a>')
    archive = [{"slug":"guide","headline":"Weekend & events","date":"2026-12-08"}]
    inventory = [{"detail_url":target},{"detail_url":other}]
    assert sync_event_article_links(tmp_path, archive, inventory)["updated"] == 1
    assert '/articles/guide.html' in (tmp_path / target.lstrip("/")).read_text()
    assert "Weekend &amp; events" in (tmp_path / target.lstrip("/")).read_text()
    assert '/articles/guide.html' not in (tmp_path / other.lstrip("/")).read_text()
    assert sync_event_article_links(tmp_path, archive, inventory)["updated"] == 0
    article.write_text('<h1 class="article-headline">Guide</h1><div class="article-body">No link</div>')
    assert sync_event_article_links(tmp_path, archive, inventory)["updated"] == 1

def test_roundup_requires_individual_existing_event_links(tmp_path):
    (tmp_path / "events").mkdir()
    a = "/events/0123456789abcdef01-first.html"
    b = "/events/0123456789abcdef02-second.html"
    for path in (a,b):
        (tmp_path / path.lstrip("/")).touch()
    item = {"headline":"Top 5 weekend events","body":f"## 1. First\n[Event details]({a})\n## 2. Second\n[Event details](https://organizer.example/)"}
    assert roundup_link_errors(item,tmp_path)
    item["body"] = item["body"].replace("https://organizer.example/",b)
    assert roundup_link_errors(item,tmp_path) == []
    item["body"] = item["body"].replace(b,a)
    assert roundup_link_errors(item,tmp_path)
