import unittest
from copy import deepcopy
from public_reference_projection import SEARCH, RANKING, RANK_FIELDS, project_index

ROW={"slug":"test-article"}
LOCKS={"headline":{"accepted":["Old","New"],"desired":"New"},
       "teaser":{"accepted":["A &amp; B\nC","D"],"desired":"D"}}


class PublicIndexes(unittest.TestCase):
    def setUp(self):
        self.search={"schema_version":2,"stories":{"test-article":{
            "url":"/articles/test-article.html","headline":"Old","teaser":"A & B C",
            "category":"News","date":"2026-12-20","cities":[],"counties":[]},"unrelated":{"headline":"Old"}}}
        item={k:None for k in RANK_FIELDS}
        item.update(slug="test-article",headline="Old",rank=2,priority_score=56)
        self.rank={"schema_version":1,"selected":[item],"excluded":[]}
    def test_search(self):
        expected=deepcopy(self.search)
        expected["stories"]["test-article"].update(headline="New",teaser="D")
        self.assertEqual(project_index(SEARCH,self.search,ROW,LOCKS),expected)
        self.assertEqual(project_index(SEARCH,expected,ROW,LOCKS),expected)
        self.assertEqual(self.search["stories"]["test-article"]["headline"],"Old")
    def test_rank_does_not_change_order_or_score(self):
        expected=deepcopy(self.rank)
        expected["selected"][0]["headline"]="New"
        self.assertEqual(project_index(RANKING,self.rank,ROW,LOCKS),expected)
        self.assertEqual(project_index(RANKING,expected,ROW,LOCKS),expected)
    def test_media_only(self):
        self.assertEqual(project_index(SEARCH,self.search,ROW,{}),self.search)
        self.search["stories"]["test-article"]["image_url"]="new.png"
        with self.assertRaises(ValueError):
            project_index(SEARCH,self.search,ROW,{})
    def test_conflicting_copy(self):
        self.search["stories"]["test-article"]["headline"]="Third"
        with self.assertRaises(ValueError):
            project_index(SEARCH,self.search,ROW,LOCKS)
    def test_wrong_route(self):
        self.search["stories"]["test-article"]["url"]="/articles/other.html"
        with self.assertRaises(ValueError):
            project_index(SEARCH,self.search,ROW,LOCKS)
    def test_duplicate_rank(self):
        self.rank["excluded"].append({k:v for k,v in self.rank["selected"][0].items() if k!="rank"})
        with self.assertRaises(ValueError):
            project_index(RANKING,self.rank,ROW,LOCKS)


    def test_transaction_exact_copy_only(self):
        from public_reference_projection import verify_index_delta
        approvals=[{"slug":ROW["slug"],"fields":["headline","teaser"]}]
        for path, old in ((SEARCH,self.search),(RANKING,self.rank)):
            new=project_index(path,old,ROW,LOCKS)
            verify_index_delta(path,old,new,approvals)
            with self.assertRaises(ValueError):
                verify_index_delta(path,old,new,[])
            if path==SEARCH:
                new["stories"]["unrelated"]["headline"]="tamper"
            else:
                new["selected"][0]["priority_score"]+=1
            with self.assertRaises(ValueError):
                verify_index_delta(path,old,new,approvals)
