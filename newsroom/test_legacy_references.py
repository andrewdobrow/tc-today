"""Regression for reviewed legacy navigation and expired listing behavior."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from repair_newsroom_legacy_references import repair, EVENTS, ORIGIN

class LegacyReferences(unittest.TestCase):
    def test_template_links_only_and_retained_listing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            slug,events=next(iter(EVENTS.items()))
            first,second=events[:2]
            old='''<p>Editorial copy <a href="https://treasurecoast.today/news.html">archive source</a>.</p>
<a href="https://treasurecoast.today/news.html" class="article-back">&larr; Back to Plain</a>
<a href="https://treasurecoast.today/news.html?cat=local_gov" class="article-more-link">More Local Government &rarr;</a>
<a href="https://treasurecoast.today/news.html?cat=schools" class="article-more-link">More Schools &rarr;</a>
<footer><a href="https://treasurecoast.today/terms.html">Terms</a><a href="/subscription-terms.html">Subscription terms</a><a href="about.html">About</a></footer>'''
            for event in (first,second):
                old+=f'<a href="{ORIGIN}/events/{event}" target="_blank" rel="noopener">View event page</a>'
            data={"index.html":'<a href="/?cat=sports">Sports</a><a href="/?cat=local_gov">Local Government</a>',
                  "indian-river/index.html":"county","favicon.svg":"svg","images/rogerdeanstadium2.png":"asset",
                  "data/events.json":'{"events":[]}',"data/events-retention.json":json.dumps({"retain_ids":[second.split("-",1)[0]]}),
                  "articles/"+slug+".html":old,"archive.json":'[{"image_url":"/images/rogerdeanstadum2.png"}]'}
            data.update({name:"destination" for name in ("about.html","archive.html","events.html","advertise.html","privacy.html")})
            for name,value in data.items():
                path=root/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text(value)
            subprocess.run(["git","init","-q",str(root)],check=True)
            subprocess.run(["git","-C",str(root),"add","."],check=True)
            self.assertEqual(repair(root),["archive.json","articles/"+slug+".html"])
            self.assertEqual(repair(root),[])
            new=(root/"articles"/(slug+".html")).read_text()
            self.assertIn('<p>Editorial copy <a href="https://treasurecoast.today/news.html">archive source</a>.</p>',new)
            self.assertIn('href="/?cat=local_gov" class="article-more-link"',new)
            self.assertIn('href="/archive.html" class="article-more-link">Browse the news archive &rarr;',new)
            self.assertNotIn('news.html?cat=schools',new)
            self.assertIn('href="/" class="article-back"',new)
            self.assertNotIn('href="'+ORIGIN+'/terms.html"',new)
            self.assertIn('href="/subscription-terms.html"',new)
            self.assertIn('href="/about.html"',new)
            self.assertNotIn(first,new)
            self.assertIn(second,new)
            self.assertEqual(new.count("listing expired"),1)
            self.assertIn("rogerdeanstadium2.png",(root/"archive.json").read_text())
