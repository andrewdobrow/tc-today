"""Regression checks for route-less public cards of updated, CDN-mirrored articles."""
import copy
import unittest

from stage_copy import patch_data_copy
from stage_publish import patch_data_cards
from editorial_authority import project_data


class CardPublicationIdentityTests(unittest.TestCase):
    def setUp(self):
        h="a"*64
        key="articles/aa/"+h+".png"
        self.row={"slug":"2026-12-21-example","publication_id":"publication:example",
                  "headline":"Original headline","teaser":"Exact source teaser",
                  "first_published":"Mon, 21 Dec 2026 11:53:47 -0500",
                  "last_meaningful_update_at":"2026-12-23T16:54:48Z",
                  "canonical_last_material_update_at":"2026-12-23T16:54:48Z",
                  "meaningful_update_validated":True,
                  "updated_at":"2026-12-24T00:00:00Z",
                  "image_url":"https://treasurecoast.today/images/example.png",
                  "source_image_url":"https://treasurecoast.today/images/example.png",
                  "hosted_image_url":"https://images.treasurecoast.today/"+key,
                  "article_image_mirror_status":"mirrored","image_storage_provider":"bunny",
                  "image_sha256":h,"image_storage_key":key}
        self.card={"headline":self.row["headline"],"teaser":self.row["teaser"],
                   "image_url":self.row["hosted_image_url"],"published":"2026-12-23T11:54:48-05:00",
                   "body":"Original body"}
        self.revised={"headline":"Revised headline","teaser":self.row["teaser"]}
        self.locks={"headline":{"accepted":[self.row["headline"],self.revised["headline"]],
                                "desired":self.revised["headline"]}}

    def run_stage(self,doc,row=None,rows=None):
        row=self.row if row is None else row
        return patch_data_copy(doc,row,[row] if rows is None else rows,self.revised,
                               "Original body","Original body",False)

    def run_replay(self,doc,row=None,rows=None):
        row=self.row if row is None else row
        return project_data(doc,row,[row] if rows is None else rows,self.locks,[])

    def test_updated_mirrored_cards_review_and_replay(self):
        doc={"front_page":{"hero":copy.deepcopy(self.card)},
             "categories":[{"cards":[copy.deepcopy(self.card)]}]}
        staged=copy.deepcopy(doc);replayed=copy.deepcopy(doc)
        self.assertEqual(self.run_stage(staged),2)
        self.run_replay(replayed)
        self.assertEqual(staged,replayed)
        for card in [staged["front_page"]["hero"],staged["categories"][0]["cards"][0]]:
            self.assertEqual(card,{**self.card,"headline":self.revised["headline"]})
        self.run_replay(replayed)
        self.assertEqual(replayed,staged)

    def test_original_timestamp_and_source_image_still_work(self):
        card={**self.card,"published":"2026-12-21T16:53:47Z","image_url":self.row["image_url"]}
        self.assertEqual(self.run_stage(card),1)
        self.run_replay(card)
        self.assertEqual(card["headline"],self.revised["headline"])

    def test_updated_media_staging_uses_same_identity(self):
        doc=copy.deepcopy(self.card)
        self.assertEqual(patch_data_cards(doc,self.row,[self.row],"https://newsroom-staging.invalid/new.png"),1)
        self.assertEqual(doc,{**self.card,"image_url":"https://newsroom-staging.invalid/new.png"})

    def test_ambiguous_or_unverified_cards_remain_blocked(self):
        cases=[
            ("not validated",{"meaningful_update_validated":False},{}),
            ("unreconciled date",{"last_meaningful_update_at":"2026-12-22T00:00:00Z"},{}),
            ("ordinary save",{},{"published":self.row["updated_at"]}),
            ("hash mismatch",{"image_sha256":"b"*64},{}),
            ("not mirrored",{"article_image_mirror_status":"pending"},{}),
            ("different source",{"source_image_url":"https://example.org/other.png"},{}),
            ("wrong host",{},{"image_url":"https://example.org/unrelated.png"}),
            ("different teaser",{},{"teaser":"Unrelated"}),
        ]
        for name,row_delta,card_delta in cases:
            row={**self.row,**row_delta};card={**self.card,**card_delta}
            for run in (self.run_stage,self.run_replay):
                with self.subTest(name=name,operation=run.__name__):
                    with self.assertRaisesRegex(ValueError,"[Hh]eadline-only|headline-only"):
                        run(copy.deepcopy(card),row)
            with self.subTest(name=name,operation="media"):
                with self.assertRaisesRegex(ValueError,"Headline-only"):
                    patch_data_cards(copy.deepcopy(card),row,[row],"new")

    def test_duplicate_headline_remains_blocked(self):
        rows=[self.row,{**self.row,"slug":"2026-12-21-other","publication_id":"publication:other"}]
        for run in (self.run_stage,self.run_replay):
            with self.assertRaisesRegex(ValueError,"[Hh]eadline-only|headline-only"):
                run(copy.deepcopy(self.card),self.row,rows)


if __name__=="__main__":
    unittest.main()
