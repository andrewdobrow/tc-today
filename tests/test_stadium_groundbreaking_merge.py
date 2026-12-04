import json
from pathlib import Path
from scripts.repair_stadium_groundbreaking import repair

ROOT=Path(__file__).resolve().parents[1]

def test_editor_stadium_merge_preserves_original_and_later_updates(tmp_path):
    cfg=json.loads((ROOT/"data/stadium-groundbreaking-merge.json").read_text())
    (tmp_path/"data").mkdir()
    (tmp_path/"articles").mkdir()
    (tmp_path/"data/stadium-groundbreaking-merge.json").write_text(json.dumps(cfg))
    target=cfg["target_slug"]
    url="https://treasurecoast.today/articles/"+target+".html"
    p=tmp_path/"articles"/(target+".html")
    p.write_text('<link rel="canonical" href="'+url+'"><div class="article-body">'+cfg["old_body_html"]+'</div>')
    rows=[{"slug":target,"date":"2026-11-09","first_published":"Mon, 09 Nov 2026 21:49:31 -0500","image_url":cfg["image_url"],"canonical_last_material_update_at":cfg["old_body_stamp"]},{"slug":cfg["source_slug"],"source_url":cfg["source_url"]}]
    a=tmp_path/"archive.json"
    a.write_text(json.dumps(rows))
    assert repair(tmp_path)==1
    result=json.loads(a.read_text())[0]
    assert result["date"]=="2026-11-09" and result["first_published"]==rows[0]["first_published"]
    assert result["image_url"]==cfg["image_url"]
    assert cfg["body_html"] in p.read_text()
    assert result["latest_source_url"]==cfg["source_url"]
    assert repair(tmp_path)==0
    result["canonical_last_material_update_at"]="2026-12-13T00:00:00Z"
    a.write_text(json.dumps([result,rows[1]]))
    assert repair(tmp_path)==0
