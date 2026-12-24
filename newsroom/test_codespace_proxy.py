"""Regression coverage for the exact observed Codespaces forwarding tuple."""
import http.client
import threading
import unittest
from wsgiref.simple_server import make_server

from remote.codespace_proxy import expected_host, proxy_application

ORIGIN = "https://private-test-space-8766.app.github.dev"
HOST = "private-test-space-8766.app.github.dev"
GOOD = {
    "REMOTE_ADDR": "127.0.0.1",
    "HTTP_HOST": "localhost:8766",
    "HTTP_X_FORWARDED_HOST": HOST,
    "HTTP_X_FORWARDED_PROTO": "https",
    "REQUEST_METHOD": "POST",
    "HTTP_ORIGIN": ORIGIN,
}


class CodespaceProxyTest(unittest.TestCase):
    def setUp(self):
        self.seen = []

        def editor(env, start):
            self.seen.append(env)
            # Model the immutable editor's exact host + POST origin gate.
            ok = env["HTTP_HOST"] == HOST and (
                env.get("REQUEST_METHOD") != "POST" or env.get("HTTP_ORIGIN") == ORIGIN
            )
            start("200 OK" if ok else "403 Forbidden", [("Content-Type", "text/plain")])
            return [b"editor" if ok else b"invalid origin"]

        self.app = proxy_application(editor, ORIGIN)

    def call(self, env):
        statuses = []
        body = b"".join(self.app(env, lambda status, headers: statuses.append(status)))
        return statuses[0], body

    def test_observed_headers_normalize_only_host_and_scheme(self):
        env = dict(GOOD, HTTP_COOKIE="session=opaque")
        env["wsgi.url_scheme"] = "http"
        original = dict(env)
        self.assertEqual(self.call(env), ("200 OK", b"editor"))
        self.assertEqual(env, original)
        self.assertEqual(self.seen[-1]["HTTP_HOST"], HOST)
        self.assertEqual(self.seen[-1]["wsgi.url_scheme"], "https")
        self.assertEqual(self.seen[-1]["HTTP_ORIGIN"], ORIGIN)
        self.assertEqual(self.seen[-1]["HTTP_COOKIE"], "session=opaque")

    def test_rejects_wrong_or_absent_forwarding_fields(self):
        for key, val in [
            ("REMOTE_ADDR", "192.0.2.1"),
            ("HTTP_HOST", "localhost:8000"),
            ("HTTP_HOST", HOST),
            ("HTTP_X_FORWARDED_HOST", HOST + ".invalid"),
            ("HTTP_X_FORWARDED_HOST", "evil.invalid," + HOST),
            ("HTTP_X_FORWARDED_PROTO", "http"),
            ("HTTP_X_FORWARDED_PROTO", "http,https"),
        ]:
            with self.subTest(key=key, val=val):
                self.assertEqual(self.call(dict(GOOD, **{key: val}))[0], "403 Forbidden")
        for key in ("REMOTE_ADDR", "HTTP_HOST", "HTTP_X_FORWARDED_HOST", "HTTP_X_FORWARDED_PROTO"):
            env = dict(GOOD)
            env.pop(key)
            self.assertEqual(self.call(env)[0], "403 Forbidden")
        self.assertEqual(self.seen, [])

    def test_post_origin_never_rewritten(self):
        for origin in ("https://other.app.github.dev", "", None):
            with self.subTest(origin=origin):
                env = dict(GOOD, HTTP_ORIGIN=origin)
                self.assertEqual(self.call(env)[0], "403 Forbidden")
                self.assertEqual(self.seen[-1]["HTTP_ORIGIN"], origin)

    def test_invalid_origin_config(self):
        for origin in ("http://" + HOST, ORIGIN + "/path", ORIGIN + ".invalid", "https://evil.invalid"):
            with self.assertRaises(ValueError):
                expected_host(origin)

    def test_real_loopback_wsgi_request(self):
        with make_server("127.0.0.1", 0, self.app) as server:
            t = threading.Thread(target=server.handle_request, daemon=True)
            t.start()
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                conn.request("GET", "/", headers={"Host": "localhost:8766",
                    "X-Forwarded-Host": HOST, "X-Forwarded-Proto": "https"})
                resp = conn.getresponse()
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.read(), b"editor")
            finally:
                conn.close()
                t.join(timeout=5)
        self.assertEqual(self.seen[-1]["REMOTE_ADDR"], "127.0.0.1")


if __name__ == "__main__":
    unittest.main()
