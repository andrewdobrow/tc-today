import json
from pathlib import Path
from scripts.repair_rabies_alert import repair

ROOT=Path(__file__).resolve().parents[1]

def test_recover_full_rabies_advisory_without_losing_latest_fact(tmp_path):
    cfg=json.loads((ROOT/"data/rabies-alert-restoration.json").read_text())
    (tmp_path/"data").mkdir()
    (tmp_path/"articles").mkdir()
    (tmp_path/"data/rabies-alert-restoration.json").write_text(json.dumps(cfg))
    slug=cfg["slug"]
    p=tmp_path/"articles"/(slug+".html")
    p.write_text('<link rel="canonical" href="https://treasurecoast.today/articles/'+slug+'.html"><h1 class="article-headline">'+cfg["old_headline"]+'</h1><div class="article-body">'+cfg["old_body_html"]+'</div>')
    rows=[{"slug":slug,"headline":cfg["old_headline"],"date":"2026-12-02","image_url":"original-image"},{"slug":"other","headline":"Unrelated"}]
    a=tmp_path/"archive.json"
    a.write_text(json.dumps(rows))
    assert repair(tmp_path)==2
    content=p.read_text()
    assert "60-day rabies alert" in content and "first known coyote attack" in content
    assert "772-221-4030" in content and "772-463-3211" in content
    assert "not known whether it was the same coyote" in content
    restored=json.loads(a.read_text())
    assert restored[0]["date"]=="2026-12-02" and restored[0]["image_url"]=="original-image"
    assert restored[1]==rows[1]
    assert repair(tmp_path)==0
