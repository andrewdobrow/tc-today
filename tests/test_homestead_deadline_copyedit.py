import json
from pathlib import Path
from scripts.repair_homestead_deadline_copyedit import repair

ROOT=Path(__file__).resolve().parents[1]

def test_regional_homestead_copyedit_preserves_canonical_and_publisher_lock(tmp_path):
    cfg=json.loads((ROOT/"data/homestead-deadline-copyedit.json").read_text())
    (tmp_path/"data").mkdir()
    (tmp_path/"articles").mkdir()
    (tmp_path/"data/homestead-deadline-copyedit.json").write_text(json.dumps(cfg))
    slug=cfg["slug"]
    page=tmp_path/"articles"/(slug+".html")
    url="https://treasurecoast.today/articles/"+slug+".html"
    source='<link rel="canonical" href="'+url+'"><h1 class="article-headline">'+cfg["old_headline"]+'</h1><div class="article-body">'+''.join("<p>"+p+"</p>" for p in cfg["old_body"].split("\n\n"))+"</div>"
    page.write_text(source)
    archive=tmp_path/"archive.json"
    archive.write_text(json.dumps([{"slug":slug,"headline":cfg["old_headline"],"category_keys":["florida","indian_river"],"date":"2026-11-19"},{"slug":"unrelated","headline":"Unrelated"}]))
    assert repair(tmp_path)==2
    assert cfg["headline"] in page.read_text()
    assert "Task Force 3" in page.read_text() and url in page.read_text()
    rows=json.loads(archive.read_text())
    assert rows[0]["county_keys"]==["martin","st_lucie","indian_river"]
    assert rows[0]["date"]=="2026-11-19"
    assert rows[1]=={"slug":"unrelated","headline":"Unrelated"}
    assert repair(tmp_path)==0
    page.write_text(page.read_text().replace(cfg["headline"],"Indian River County deadline update").replace(cfg["body_html"],"<p>New source restores the narrow angle.</p>"))
    assert repair(tmp_path)==1
    assert cfg["headline"] in page.read_text()
    assert cfg["body_html"] in page.read_text()
    assert "New source restores the narrow angle" not in page.read_text()
    assert repair(tmp_path)==0
