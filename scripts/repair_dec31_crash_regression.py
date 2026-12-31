"""Exact receipt-bound repair for the Dec. 31 regression of the Dec. 27 crash.

The authoritative copy was published in 780e5a98a8fcb058d400fc1b47c54a5949e46779.
Retain the original identity and all source history, including the absorbed
WPBF version, so a replay cannot refresh this story. Do not pin future copy.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import html

SLUG = "2026-12-27-port-st-lucie-crash-kills-one-sends-two-to-hospital"
REGRESSED_HEADLINE = "Driver surrenders on homicide charge in fatal Port St. Lucie crash"
REGRESSED_RECEIPT = "2026-12-31T11:57:38Z"
REPLAY_SOURCE = "https://www.wpbf.com/article/florida-port-st-lucie-crash-speeding-police-investigation/74820135"
RESTORED = json.loads(r'''{
  "headline": "Vehicles topped 87 mph before fatal Port St. Lucie crash, police say",
  "teaser": "Investigators say two drivers were aggressively trying to pass each other before the collision that killed Rajendra Debah and injured his wife. Police are seeking the second driver; Adam Ray Watson faces six charges and is free on bond.",
  "lastmod": "2026-12-30",
  "canonical_last_material_update_at": "2026-12-31T03:06:54Z",
  "article_word_count": 544,
  "article_paragraph_count": 11,
  "last_meaningful_update_at": "2026-12-31T03:06:54Z",
  "meaningful_update_validated": true,
  "meaningful_update_basis": "semantic_material_update_gate",
  "semantic_material_update_version": "1.8",
  "semantic_material_update_confidence": 0.99,
  "semantic_material_update_novel_facts": [
    "Police identify the deceased driver as Rajendra Debah, 57.",
    "Police identify the arrested pickup driver as Adam Ray Watson, 24, and specify one vehicular homicide charge and five reckless-driving charges causing damage or injury.",
    "Investigators report speeds exceeding 87 mph in a 40 mph zone and witness accounts of the pickup and second vehicle aggressively attempting to overtake each other.",
    "Police say Watson attempted to pass as the roadway narrowed from two lanes to one, resulting in a head-on collision.",
    "Police now seek the second vehicle's driver as someone believed involved in the events leading to the crash, rather than describing its occupants only as possible witnesses.",
    "Police identify the injured passenger as Debah's 55-year-old wife and report that she is recovering."
  ],
  "semantic_material_update_shared_anchors": [
    "Fatal Sunday collision on Southwest Rosser Boulevard near Southwest Neptune Avenue in Port St. Lucie",
    "Ford pickup and Lexus collision that killed the 57-year-old Lexus driver",
    "24-year-old pickup driver and injured Lexus passenger",
    "Dark-colored second vehicle sought by Port St. Lucie police",
    "Collision involving a utility pole and resulting power outages"
  ],
  "semantic_material_update_source_slug": "",
  "latest_source_url": "https://www.wptv.com/news/local-news/our-community/port-st-lucie/driver-arrested-in-deadly-port-st-lucie-crash-involving-vehicles-traveling-over-87-mph-2nd-driver-sought",
  "latest_source_headline": "Driver arrested in deadly Port St. Lucie crash involving vehicles traveling over 87 mph; 2nd driver sought - WPTV",
  "updated_at": "2026-12-31T03:06:54Z",
  "body": "Two vehicles exceeded 87 mph in a 40 mph zone before Sunday’s Port St. Lucie crash that killed 57-year-old Rajendra Debah and injured his wife, police said. Investigators are seeking the second driver after arresting Adam Ray Watson, whose Ford pickup they say struck Debah’s Lexus head-on on Southwest Rosser Boulevard near Southwest Neptune Avenue.\n\nPolice Chief Leo Niemczyk said witnesses described the pickup and a dark-colored vehicle traveling aggressively and attempting to overtake each other. Investigators say Watson was southbound when he tried to pass as the roadway narrowed from two lanes to one, colliding with the Lexus. The impact caused the pickup to rotate and strike a utility pole.\n\nWatson, 24, faces one count of vehicular homicide and five counts of reckless driving causing damage or injury. He surrendered Tuesday after traffic homicide detectives obtained an arrest warrant, was booked into the St. Lucie County Jail and was released that day on a combined $105,000 bond, police said. The charges are allegations, and the investigation remains ongoing.\n\nDebah, a Port St. Lucie resident, was pronounced dead at the scene. His family said they had been out celebrating before the crash and remembered him as a wonderful person.\n\nHis 55-year-old wife, who was a passenger in the Lexus, is recovering. Niemczyk said she suffered significant bruising but is in relatively good condition considering the severity of the crash. Police previously said the Lexus passenger and the pickup driver, a 24-year-old Stuart resident, were taken to a local hospital with non-life-threatening injuries.\n\nInvestigators are working to identify and locate the second driver, who they believe was involved in the events leading to the collision. Police have described that vehicle as a dark-colored sedan, although they also referred to it as an SUV when discussing witness accounts. Earlier appeals sought its driver and passengers as possible witnesses, and police released an image of the vehicle.\n\nAnyone who witnessed the collision or has information about the second vehicle or its driver is asked to contact the Port St. Lucie Police Department at 772-871-5000 or call 911.\n\nOfficers and the St. Lucie Fire District responded around 12:25 p.m. Sunday to the crash in the residential 3000 block of Southwest Rosser Boulevard, east of Interstate 95. Damage to the utility pole caused power outages in portions of Port St. Lucie and brought Florida Power & Light crews to the scene. The roadway was closed at Southwest Neptune Boulevard and Southwest Meridian Avenue during the response.\n\nKathleen Gillis, who has lived on Neptune Avenue since 2002, said she was on her patio when she heard the collision and lost power. She said the pickup went through a fence. Another neighbor reported damage to his fence and said his children had been playing outside shortly before the crash.\n\nRuth Woods, a Neptune Avenue resident for 32 years, said she heard a loud boom while watching television. She went over to see whether she could help and saw a passenger get out of the badly damaged Lexus.\n\nGillis and Woods said drivers regularly speed on Rosser Boulevard, which they called the “Rosser Racetrack.” Both want the city to consider speed bumps or other measures to slow traffic. Woods also expressed concern about children waiting for the bus."
}''')


def repair(root: Path) -> bool:
    root = Path(root)
    path = root / "archive.json"
    if not path.is_file():
        return False
    rows = json.loads(path.read_text(encoding="utf-8"))
    owners = [row for row in rows if isinstance(row, dict) and row.get("slug") == SLUG]
    if len(owners) != 1:
        return False
    row = owners[0]
    if (row.get("headline") != REGRESSED_HEADLINE
            or row.get("canonical_last_material_update_at") != REGRESSED_RECEIPT):
        return False  # already restored, or genuinely newer reporting; never overwrite
    page = root / "articles" / (SLUG + ".html")
    text = page.read_text(encoding="utf-8")
    heading = re.search(r'<h1 class="article-headline">(.*?)</h1>', text, re.S)
    if not heading or html.unescape(heading.group(1)) != RESTORED["headline"]:
        raise RuntimeError("Dec. 31 crash recovery requires the restored canonical page")
    if not any(isinstance(source, dict) and source.get("source_url") == REPLAY_SOURCE
               for source in row.get("source_history", [])):
        raise RuntimeError("Dec. 31 crash recovery requires the audited replay source history")
    # Only editorial revision fields are recovered. Keep source_history (the
    # rejected replay is already absorbed), approved photo, and publication IDs.
    row.update(RESTORED)
    temp = path.with_suffix(".json.dec31-recovery.tmp")
    temp.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)
    return True
