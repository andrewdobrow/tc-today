"""Real Chromium over disposable local HTTPS. No live login or secret required."""
from pathlib import Path
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
from wsgiref.simple_server import make_server

from playwright.sync_api import sync_playwright
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from test_shared_editor import SharedEditorTests
from shared_editor import App,QuietHandler

def run():
    f=SharedEditorTests();f.setUp()
    try:
        with tempfile.TemporaryDirectory(prefix="tct-https-test-") as tmp:
            cert=Path(tmp)/"c.pem";key=Path(tmp)/"k.pem"
            subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","1",
                            "-keyout",str(key),"-out",str(cert),"-subj","/CN=127.0.0.1"],
                           stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)
            with make_server("127.0.0.1",0,lambda e,s:[],handler_class=QuietHandler) as server:
                url="https://127.0.0.1:"+str(server.server_port)
                app=App(f.store,f.catalog,f.f.f.audit_path,f.base,url);server.set_app(app)
                tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);tls.load_cert_chain(cert,key)
                server.socket=tls.wrap_socket(server.socket,server_side=True)
                thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                try:
                    with sync_playwright() as pw:
                        executable=shutil.which("google-chrome") or shutil.which("google-chrome-stable")
                        browser=pw.chromium.launch(executable_path=executable,args=["--no-sandbox","--ignore-certificate-errors"])
                        errors=[]
                        def login(role):
                            context=browser.new_context(ignore_https_errors=True,viewport={"width":1400,"height":900})
                            # Never request public images or other external resources from the fixture.
                            context.route("**/*",lambda route: route.continue_() if route.request.url.startswith(url+"/") else route.abort())
                            page=context.new_page();page.set_default_timeout(10000)
                            page.on("response",lambda response: print("Fixture browser",response.request.method,response.status,response.url.removeprefix(url).split("?")[0],flush=True) if response.request.is_navigation_request() else None)

                            page.on("pageerror",lambda e:errors.append(str(e)))
                            page.goto(url+"/login");page.locator("#email").fill(role+"@example.test")
                            page.locator("#pass").fill("test-pass");page.get_by_role("button",name="Sign in").click()
                            try:page.wait_for_url(url+"/")
                            except Exception:
                                print("Fixture sign-in page:",page.url.removeprefix(url),page.locator("body").inner_text()[:350],flush=True)
                                raise
                            return page
                        editor=login("editor");editor.goto(url+"/article?slug="+f.slug)
                        editor.locator("#headline").fill("Browser verified shared headline")
                        editor.locator("#rich-editor").fill("Browser verified rich draft.")
                        editor.get_by_role("button",name="Paragraph",exact=True).click()
                        editor.get_by_role("button",name="Save draft").click()
                        editor.wait_for_url("**saved=1")
                        assert "Shared draft saved" in editor.locator("body").inner_text()
                        publisher=login("publisher");publisher.goto(url+"/drafts")
                        publisher.get_by_text("Browser verified shared headline",exact=True).click()
                        assert publisher.locator("#headline").input_value()=="Browser verified shared headline"
                        publisher.get_by_text("Review saved draft for publication").click()
                        publisher.get_by_role("button",name="Create private review").click()
                        publisher.get_by_role("button",name="Approve exact saved revision").click()
                        assert "Editorial approval recorded" in publisher.locator("body").inner_text()
                        reader=login("reader");reader.goto(url+"/article?slug="+f.slug)
                        assert reader.locator("#rich-editor").get_attribute("contenteditable")=="false"
                        assert reader.get_by_role("button",name="Save draft").is_disabled()
                        assert not errors,errors
                        assert f.store.approvals==1 and f.store.writes==1 and f.f.f.tree()==f.before
                        print("Chromium HTTPS smoke passed: sign-in, rich editor, cross-browser draft, review, exact approval, reader restrictions, unchanged source.")
                        browser.close()
                finally:server.shutdown();thread.join(timeout=5)
    finally:f.tearDown()

if __name__=="__main__":run()
