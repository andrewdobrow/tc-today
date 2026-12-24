"""Strict loopback proxy adapter for a private, verified Codespaces port.

The reviewed source snapshot stays immutable. The control launcher checks the
private forwarded port separately, including throughout the child's lifetime.
Only the exact observed Codespaces hostname and HTTPS forwarding tuple pass.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys
from wsgiref.simple_server import make_server

PORT = 8766
HOST = re.compile(r"https://([a-z0-9][a-z0-9-]{2,100}-8766\.app\.github\.dev)\Z")


def expected_host(origin):
    match = HOST.fullmatch(origin)
    if not match:
        raise ValueError("An exact private Codespaces HTTPS origin is required")
    return match[1]


def proxy_application(app, origin):
    host = expected_host(origin)

    def guarded(env, start):
        # Do not trust general forwarding headers. The original app is reached
        # only for the exact loopback/host/protocol tuple observed in Codespaces.
        if (
            env.get("REMOTE_ADDR") != "127.0.0.1"
            or env.get("HTTP_HOST") != f"localhost:{PORT}"
            or env.get("HTTP_X_FORWARDED_HOST") != host
            or env.get("HTTP_X_FORWARDED_PROTO") != "https"
        ):
            body = b"Invalid Codespaces forwarding host."
            start("403 Forbidden", [
                ("Content-Type", "text/plain; charset=utf-8"),
                ("Content-Length", str(len(body))),
                ("Cache-Control", "no-store"),
                ("X-Content-Type-Options", "nosniff"),
            ])
            return [body]
        effective = dict(env)
        effective["HTTP_HOST"] = host
        effective["wsgi.url_scheme"] = "https"
        # Never rewrite Origin, cookies, auth or any other request headers.
        # The frozen editor still enforces the exact POST Origin and sessions.
        return app(effective, start)

    return guarded


def main():
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--origin", required=True)
    p.add_argument("--port", type=int, required=True)
    a, _ = p.parse_known_args()
    expected_host(a.origin)
    if a.port != PORT:
        raise SystemExit("Private Codespaces port must be 8766")
    # Import the server from the immutable reviewed source, not the control
    # checkout. Keep its startup, audit, authentication and authorization logic.
    sys.path.insert(0, str(a.root.resolve() / "newsroom"))
    import shared_editor

    def private_server(host, port, app, **kwargs):
        if host != "127.0.0.1" or port != PORT:
            raise ValueError("Refusing unexpected staging listener")
        return make_server(host, port, proxy_application(app, a.origin), **kwargs)

    shared_editor.make_server = private_server
    shared_editor.main()


if __name__ == "__main__":
    main()
