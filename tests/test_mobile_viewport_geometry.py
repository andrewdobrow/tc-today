"""Exercise actual public pages at mobile widths with installed Chromium.
Third-party scripts are intentionally excluded; this isolates first-party layout.
"""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import subprocess
import threading

import pytest
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
PAGES = ["index.html", "events.html", "news-tip.html", "weather.html",
         "articles/2026-12-03-port-st-lucie-state-of-the-city-giordano.html"]
WIDTHS = [320, 375, 393, 430, 768]

def _probe_html():
    frames = "".join(f'<iframe width="{width}" height="860" style="display:block;border:0" src="/{page}" data-width="{width}" data-page="{page}"></iframe>'
                     for page in PAGES for width in (WIDTHS + [900, 901, 960, 961, 1024, 1440, 1600] if page == "events.html" else WIDTHS) if (ROOT/page).exists())
    return """<!doctype html><meta charset="utf-8"><body>""" + frames + """
<pre id="result">pending</pre>
<script>
window.addEventListener('load', () => {
 const out = [];
 for (const frame of document.querySelectorAll('iframe')) {
   const d=frame.contentDocument, w=frame.contentWindow, v=d.documentElement.clientWidth;
   const rows=[];
   for (const e of d.querySelectorAll('body *')) {
     const r=e.getBoundingClientRect(), s=w.getComputedStyle(e);
     if (!r.width || !r.height || s.visibility==='hidden' || s.display==='none') continue;
     if (r.right <= v+1 && r.left >= -1) continue;
     let clipped=false;
     for (let p=e.parentElement; p && p!==d.body && p!==d.documentElement; p=p.parentElement) {
       const ps=w.getComputedStyle(p), pr=p.getBoundingClientRect();
       if (['auto','scroll','hidden','clip'].includes(ps.overflowX) && pr.left>=-1 && pr.right<=v+1) {
         clipped=true; break;
       }
     }
     if (clipped) continue;
     rows.push({tag:e.tagName,id:e.id,cls:typeof e.className==='string'?e.className.slice(0,100):'',left:Math.round(r.left),right:Math.round(r.right),width:Math.round(r.width)});
   }
   out.push({page:frame.dataset.page,width:frame.dataset.width,viewport:v,root:d.documentElement.scrollWidth,body:d.body.scrollWidth,overflow:rows.slice(0,20)});
 }
 document.getElementById('result').textContent=JSON.stringify(out);
});
</script></body>"""

class _Handler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        name=self.path.split("?",1)[0].lstrip("/")
        if name=="__mobile_probe__":
            raw=_probe_html()
        elif name.endswith(".html") and (ROOT/name).is_file():
            soup=BeautifulSoup((ROOT/name).read_text(encoding="utf-8"),"html.parser")
            for tag in soup.find_all("script"):
                tag.decompose()
            for link in soup.find_all("link", href=True):
                if not link["href"].startswith("/") or link["href"].startswith("//"):
                    link.decompose()
            for tag in soup.find_all(["iframe","img","video","source"],src=True):
                if tag["src"].startswith(("http:","https:","//")):
                    tag["src"]="/favicon.png"
            raw=str(soup)
        else:
            return super().do_GET()
        b=raw.encode()
        self.send_response(200)
        self.send_header("Content-Type","text/html; charset=utf-8")
        self.send_header("Content-Length",str(len(b)))
        self.end_headers()
        self.wfile.write(b)

def test_mobile_public_page_widths():
    chrome=next((p for n in ("google-chrome","chromium","chromium-browser") if (p:=shutil.which(n))),None)
    if not chrome:
        pytest.skip("Chromium not installed")
    server=ThreadingHTTPServer(("127.0.0.1",0),partial(_Handler,directory=str(ROOT)))
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    try:
        proc=subprocess.run([chrome,"--headless","--no-sandbox","--disable-dev-shm-usage",
            "--disable-gpu","--disable-background-networking","--no-first-run",
            "--virtual-time-budget=7000","--dump-dom",
            f"http://127.0.0.1:{server.server_port}/__mobile_probe__"],
            capture_output=True,text=True,timeout=90)
        assert proc.returncode==0,proc.stderr[-1000:]
        pre=BeautifulSoup(proc.stdout,"html.parser").find(id="result")
        assert pre and pre.text!="pending",proc.stdout[-1000:]
        rows=json.loads(pre.text)
        assert rows and len(rows)>=20
        bad=[r for r in rows if r["root"]>r["viewport"]+1 or r["body"]>r["viewport"]+1 or r["overflow"]]
        assert not bad, json.dumps(bad,indent=1)
    finally:
        server.shutdown()
        server.server_close()
