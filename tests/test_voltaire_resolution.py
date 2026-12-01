from pathlib import Path
import json
from scripts.repair_voltaire_resolution import repair, SLUG, OLD

ROOT = Path(__file__).resolve().parents[1]

def test_verified_resolution_is_durable_and_idempotent(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "articles").mkdir()
    cfg = json.loads((ROOT / "data/article-content-overrides.json").read_text())
    assert cfg["overrides"][SLUG]["update_status"] == "resolved"
    (tmp_path / "data/article-content-overrides.json").write_text(json.dumps(cfg))
    p = tmp_path / "articles" / (SLUG + ".html")
    p.write_text('<h1>' + OLD + '</h1><div class="article-body"><p>Anyone with information about her whereabouts</p></div>')
    index = tmp_path / "index.html"
    index.write_text(OLD)
    repair(tmp_path)
    first = p.read_text()
    assert "found safe" in first
    assert "Anyone with information about her whereabouts" not in first
    assert OLD not in index.read_text()
    repair(tmp_path)
    assert p.read_text() == first
