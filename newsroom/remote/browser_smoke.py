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
from shared_editor import App,QuietHandler,Catalog
from test_shared_media import SharedMediaTests
from test_media_publish import image_bytes
from contextlib import closing
import newsroom as ui

def run(media=False,recovery=False):
    f=SharedMediaTests() if media else SharedEditorTests();f.setUp()
    if media:
        f.f.make_gallery(sponsor=True)
        f.catalog=Catalog(f.root,f.base/"browser-gallery-source.sqlite3")
        with closing(ui.connect(f.catalog.path)) as db:ui.import_archive(db,f.root)
        f.before=f.f.tree()
    try:
        with tempfile.TemporaryDirectory(prefix="tct-https-test-") as tmp:
            cert=Path(tmp)/"c.pem";key=Path(tmp)/"k.pem"
            subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","1",
                            "-keyout",str(key),"-out",str(cert),"-subj","/CN=127.0.0.1"],
                           stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)
            with make_server("127.0.0.1",0,lambda e,s:[],handler_class=QuietHandler) as server:
                url="https://127.0.0.1:"+str(server.server_port)
                app=App(f.store,f.catalog,f.f.audit_path if media else f.f.f.audit_path,f.base,url,storage=f.storage if media else None);server.set_app(app)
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
                        if recovery:
                            editor=login("editor");editor.goto(url+"/article?slug="+f.slug)
                            editor.on("dialog",lambda dialog:dialog.accept())
                            editor.locator("#headline").fill("Unsaved headline from this browser tab")
                            editor.locator("#rich-editor").fill("Unsaved richly editable recovery content.")
                            editor.get_by_role("button",name="Download unsaved draft").wait_for(state="visible")
                            editor.reload()
                            assert editor.locator("#headline").input_value()!="Unsaved headline from this browser tab"
                            editor.get_by_role("button",name="Restore unsaved draft").click()
                            assert editor.locator("#headline").input_value()=="Unsaved headline from this browser tab"
                            assert "Unsaved richly editable recovery content." in editor.locator("#rich-editor").inner_text()
                            # Refresh source while the old editable browser remains
                            # open. Only surrounding markup is changed.
                            with app.source_lock:
                                target=f.root/"articles"/(f.slug+".html")
                                target.write_text(target.read_text()+"<!-- new unrelated presentation -->")
                                with closing(ui.connect(f.catalog.path)) as db:ui.import_archive(db,f.root)
                                f.store.generation="b"*40
                            editor.get_by_role("button",name="Save draft").click()
                            editor.wait_for_url("**saved=1")
                            assert editor.locator("#headline").input_value()=="Unsaved headline from this browser tab"
                            assert editor.get_by_role("button",name="Download unsaved draft").is_hidden()
                            # Now the source actually changes; keep unsaved text
                            # and require explicit field selection.
                            editor.locator("#headline").fill("Unsaved second change to preserve")
                            with app.source_lock:
                                target.write_text(target.read_text().replace("Opening <strong>bold</strong>.","New verified material reporting."))
                                with closing(ui.connect(f.catalog.path)) as db:ui.import_archive(db,f.root)
                                f.store.generation="c"*40
                            editor.reload()
                            assert editor.get_by_role("link",name="Review source changes").is_visible()
                            assert editor.get_by_role("button",name="Download unsaved draft").is_visible()
                            assert editor.get_by_role("button",name="Restore unsaved draft").is_hidden()
                            with editor.expect_download() as download:
                                editor.get_by_role("button",name="Download unsaved draft").click()
                            assert download.value.suggested_filename=="newsroom-unsaved-draft.json"
                            assert "Unsaved second change to preserve" in Path(download.value.path()).read_text()
                            editor.get_by_role("link",name="Review source changes").click()
                            assert "New verified material reporting." in editor.locator("body").inner_text()
                            for name in ("headline","teaser","body","media"):
                                editor.locator("#choice-"+name).select_option("draft" if name=="headline" else "source")
                            editor.locator('input[name="confirm"]').check()
                            editor.get_by_role("button",name="Create reconciled draft").click()
                            editor.wait_for_url("**saved=1")
                            assert "New verified material reporting." in editor.locator("#rich-editor").inner_text()
                            assert f.store.drafts[f.slug]["revision"]==2
                            assert not errors,errors
                            print("Chromium HTTPS recovery smoke passed: tab restore, equivalent source transfer, conflict download, explicit field reconciliation.")
                        elif media:
                            editor=login("editor");editor.goto(url+"/article?slug="+f.slug)
                            editor.locator("#choose-featured").click()
                            editor.locator("#picker-file").set_input_files({"name":"browser-gallery.png","mimeType":"image/png","buffer":image_bytes()})
                            editor.locator("#picker-upload").click()
                            editor.locator("#image-picker").wait_for(state="hidden")
                            ref=editor.locator("#image_url").input_value()
                            assert ref.startswith("tct-media:sha256:"),ref
                            assert editor.locator("#slide-1-url").input_value()==ref
                            editor.locator('[data-slide="1"] summary').click()
                            editor.locator("#slide-1-alt").fill("Browser gallery new featured photo")
                            editor.locator("#slide-1-credit").fill("Fixture photographer")
                            editor.get_by_role("button",name="Move photo 3 earlier").click()
                            editor.get_by_role("button",name="Save draft").click()
                            editor.wait_for_url("**saved=1")
                            publisher=login("publisher");publisher.goto(url+"/article?slug="+f.slug)
                            assert publisher.locator("#image_url").input_value()==ref
                            assert publisher.locator("#slide-1-alt").input_value()=="Browser gallery new featured photo"
                            publisher.get_by_text("Review saved draft for publication").click()
                            publisher.get_by_role("button",name="Create private review").click()
                            assert "Public Bunny delivery is disabled" in publisher.locator("body").inner_text()
                            assert publisher.get_by_role("button",name="Deliver images and approve revision").count()==0
                            assert publisher.locator('img[src^="/media/asset/"]').count()>0
                            reader=login("reader");reader.goto(url+"/media")
                            assert "browser-gallery.png" in reader.locator("body").inner_text()
                            assert not errors,errors
                            assert f.store.approvals==0 and f.store.writes==1 and f.storage.puts==2 and f.f.tree()==f.before
                            print("Chromium HTTPS media smoke passed: private upload, preview, carousel order, shared draft and disabled public delivery.")
                        else:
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

if __name__=="__main__":
    run()
    run(media=True)
    run(recovery=True)
