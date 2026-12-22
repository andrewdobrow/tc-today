import json
import subprocess

from scripts.followup_publishing_trial import candidate, run


def rows(old, new):
    return (
        {"phase": "forward_publication", "target_slug": "story", "updated_headline": new, "novel_facts": ["verified development"]},
        {"slug": "story", "headline": old},
        {"slug": "story", "headline": new},
    )


def test_bond_and_arrest_are_distinct():
    assert candidate(*rows("Police search for suspect", "Suspect captured after search")) == ["arrest"]
    assert candidate(*rows("Suspect arrested in case", "$50,000 bond set for suspect")) == ["bond"]


def test_routine_and_safety_updates_stay_canonical():
    assert not candidate(*rows("Suspect arrested in case", "Police release details after suspect arrested"))
    assert not candidate(*rows("Missing girl reported", "Missing girl found safe"))
    assert not candidate(*rows("Council considers project", "Council may approve project"))
    update, before, after = rows("Police search for suspect", "Suspect arrested")
    update["novel_facts"] = []
    assert not candidate(update, before, after)


def test_read_only_preview_preserves_exact_composed_page(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "articles").mkdir()
    (repo / "data").mkdir()
    update, before, after = rows("Police search for suspect", "Suspect arrested")
    (repo / "archive.json").write_text(json.dumps([before]))
    page = repo / "articles/story.html"
    original = "<html>Original report with facts.</html>"
    composed = "<html>Suspect arrested. Original report with facts.</html>"
    page.write_text(original)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-qm", "original"], check=True)
    page.write_text(composed)
    (repo / "archive.json").write_text(json.dumps([after]))
    (repo / "data/semantic-publication-gate.json").write_text(json.dumps({"material_updates": [update, update]}))
    snapshot = {p: p.read_bytes() for p in (page, repo / "archive.json", repo / "data/semantic-publication-gate.json")}
    out = tmp_path / "preview"
    result = run(repo, out)
    assert len(result["candidates"]) == 1
    assert not result["publication_changed"]
    assert (out / "story/original.html").read_text() == original
    assert (out / "story/composed-followup-preview.html").read_text() == composed
    assert all(p.read_bytes() == contents for p, contents in snapshot.items())
