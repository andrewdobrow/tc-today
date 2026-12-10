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
