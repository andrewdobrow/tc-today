import json
from datetime import datetime, timedelta, timezone
import pytest
from tct_engine.homepage_editorial_desk import urgency, packet_for, parse_decision, update_badge

def test_neutral_packet_and_full_permutation():
    rows=[dict(slug="b", headline="Road closes", summary="Traffic diverted", age_hours=3, categories=["crime"], material_update=False, is_custom=True, urgency_score=9),
          dict(slug="a", headline="Meeting time", summary="Evening meeting", age_hours=1, categories=["local_gov"], material_update=False)]
    packet, slugs=packet_for(rows)
    assert slugs==["a","b"]
    assert "is_custom" not in json.dumps(packet) and "urgency_score" not in json.dumps(packet)
    result=parse_decision('{"order":[2,1],"rationale":"Immediate impact","reasons":{"2":"Traffic","1":"Schedule"}}',slugs)
    assert result["order"]==["b","a"]
    for invalid in ([1,1],[2],[1,3],[True,2]):
        with pytest.raises(ValueError):
            parse_decision(json.dumps({"order":invalid,"rationale":"x","reasons":{"1":"x","2":"y"}}),slugs)

def test_urgency_and_update_marker():
    assert urgency({"urgency_score":9,"_archive_only":True})==9
    assert urgency({"is_custom":True})==urgency({})==4
    now=datetime(2026,12,10,tzinfo=timezone.utc)
    row={"first_published":(now-timedelta(days=5)).isoformat(),
         "canonical_last_material_update_at":(now-timedelta(hours=3)).isoformat(),
         "meaningful_update_validated":True}
    assert "UPDATED" in update_badge(row,now)
    assert update_badge(row,now+timedelta(hours=48))==""
    assert update_badge(dict(row,meaningful_update_validated=False),now)==""
    assert update_badge(dict(row,first_published=row["canonical_last_material_update_at"]),now)==""

def test_hero_selection_uses_model_order_across_provenance(monkeypatch):
    from scripts import generate as g
    now=datetime.now(timezone.utc)
    def card(slug,headline,score,archive=False,custom=False):
        return {"slug":slug,"canonical_slug":slug,"headline":headline,"body":headline+" "+("local details "*30),
                "teaser":headline,"first_published":(now-timedelta(hours=2)).isoformat(),
                "urgency_score":score,"ranking_eligible":True,"enriched":True,
                "_archive_only":archive,"is_custom":custom,"_custom_active_queue":custom}
    def cat(item):
        return {"category_key":"st_lucie","category_label":"St. Lucie County","hero":item,"cards":[]}
    older=card("prior-safety","Fort Pierce major public safety warning",9,archive=True)
    new=card("new-custom","Port St. Lucie council changes meeting hours",6,custom=True)
    selected=g.select_front_page_hero([cat(new),cat(older)],deterministic_only=True,
                                     editorial_order={"prior-safety":0,"new-custom":1})
    assert selected["hero"]["slug"]=="prior-safety"
    assert g.FRONT_PAGE_HERO_AUDIT["selection_reason"]=="editorial_desk_validated_order"
    other=card("equal","Other local story",9,archive=False,custom=True)
    g.select_front_page_hero([cat(older),cat(other)],deterministic_only=True)
    scores={r["headline"]:r["priority_score"] for r in g.FRONT_PAGE_HERO_AUDIT["candidates"]}
    assert scores[older["headline"]]==scores[other["headline"]]
    new["force_hero"]=True
    assert g.select_front_page_hero([cat(new),cat(older)],deterministic_only=True,
             editorial_order={"prior-safety":0,"new-custom":1})["hero"]["slug"]=="new-custom"

def test_model_order_controls_deck_and_county_without_stale_resurrection(monkeypatch):
    from scripts import generate as g
    now=datetime.now(timezone.utc)
    def card(slug,age,score):
        return {"slug":slug,"headline":"Story "+slug,"first_published":(now-timedelta(hours=age)).isoformat(),
                "urgency_score":score,"category_key":"st_lucie","enriched":True}
    a,b,c=card("a",1,9),card("b",2,2),card("c",200,10)
    monkeypatch.setattr(g,"HOMEPAGE_DESK_ORDER",{"c":0,"b":1,"a":2})
    ranked,_=g._select_top_story_cards([a,b,c],now=now,limit=3)
    assert [row["slug"] for row in ranked]==["b","a"]
    ranked,_=g._rank_section_editorial_candidates([a,b],now=now,category_key="st_lucie",limit=2)
    assert [row["slug"] for row in ranked]==["b","a"]

def test_publisher_update_receipt_is_fixed_and_idempotent():
    from scripts import generate as g
    now=datetime.now(timezone.utc)
    row={"headline":"Changed story","first_published":(now-timedelta(days=4)).isoformat()}
    ov={"expected_headline":"Changed story","mark_meaningful_update":True,
        "update_status":"material_update","meaningful_update_at":(now-timedelta(hours=3)).isoformat()}
    assert g._apply_publisher_override_update_receipt(row,ov)
    stamp=row["canonical_last_material_update_at"]
    assert row["meaningful_update_validated"]
    assert not g._apply_publisher_override_update_receipt(row,ov)
    assert row["canonical_last_material_update_at"]==stamp
    assert not g._apply_publisher_override_update_receipt({"headline":"Different story"},ov)
    assert not g._apply_publisher_override_update_receipt({},dict(ov,mark_meaningful_update=False))

def test_final_desk_one_structured_provider_call():
    from types import SimpleNamespace
    from tct_engine.homepage_editorial_desk import rank_candidates
    class Client:
        def __init__(self):
            self.messages=self
            self.calls=[]
        def with_options(self, **kwargs):
            assert kwargs["timeout"]==75
            return self
        def create(self, **kwargs):
            self.calls.append(kwargs)
            packet=json.loads(kwargs["messages"][0]["content"])
            assert [row["headline"] for row in packet]==["Council schedule","Road emergency"]
            return SimpleNamespace(content=[SimpleNamespace(text='{"order":[2,1],"rationale":"Immediate road impact","reasons":{"2":"Closure","1":"Future meeting"}}')])
    client=Client()
    rows=[dict(slug="b",headline="Road emergency",summary="Closure",age_hours=2,categories=["crime"],material_update=False),
          dict(slug="a",headline="Council schedule",summary="New hours",age_hours=0,categories=["local_gov"],material_update=False)]
    decision=rank_candidates(client,"configured-model",rows)
    assert decision["order"]==["b","a"]
    assert len(client.calls)==1
    assert client.calls[0]["model"]=="configured-model"


def test_restored_canonical_receipt_reopens_hero_competition_once(tmp_path, monkeypatch):
    from scripts import generate as g
    now = datetime.now(timezone.utc)
    slug = "existing-material-update"
    row = {"slug": slug, "headline": "New verified development",
           "first_published": (now - timedelta(days=12)).isoformat()}
    override = {"expected_headline": row["headline"], "mark_meaningful_update": True,
                "update_status": "material_update",
                "meaningful_update_at": (now - timedelta(minutes=5)).isoformat()}
    archive_path = tmp_path / "archive.json"
    archive_path.write_text(json.dumps([row]))
    monkeypatch.setattr(g, "_load_article_content_overrides", lambda *args: {slug: override})
    monkeypatch.setattr(g, "load_archive", lambda path: json.loads(path.read_text()))
    refreshed = set()
    monkeypatch.setattr(g, "CANONICAL_HERO_REFRESHED_SLUGS_THIS_RUN", refreshed)
    g._apply_article_content_overrides_to_outputs(tmp_path)
    saved = json.loads(archive_path.read_text())[0]
    assert saved["first_published"] == row["first_published"]
    assert saved["meaningful_update_validated"] is True
    assert g._latest_news_effective_datetime(saved) > now - timedelta(hours=1)
    assert "UPDATED" in update_badge(saved, now)
    assert refreshed == {slug}
    refreshed.clear()
    g._apply_article_content_overrides_to_outputs(tmp_path)
    assert not refreshed
    assert json.loads(archive_path.read_text())[0]["canonical_last_material_update_at"] == saved["canonical_last_material_update_at"]
