"""Strict loopback proxy adapter for a private, verified Codespaces port.

The reviewed source snapshot stays immutable. The control launcher checks the
private forwarded port separately, including throughout the child's lifetime.
Only the exact observed Codespaces hostname and HTTPS forwarding tuple pass.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit
from wsgiref.simple_server import make_server

PORT = 8766
HOST = re.compile(r"https://([a-z0-9][a-z0-9-]{2,100}-8766\.app\.github\.dev)\Z")


def expected_host(origin):
    match = HOST.fullmatch(origin)
    if not match:
        raise ValueError("An exact private Codespaces HTTPS origin is required")
    return match[1]


def same_origin_referer(raw, host):
    # The browser's HTTPS Referer must remain unambiguous, with no credentials
    # or alternate ports. Reject malformed/multiple values before URL parsing.
    if not isinstance(raw, str) or not raw or len(raw) > 8192:
        return False
    if "," in raw or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in raw):
        return False
    try:
        p = urlsplit(raw)
        return p.scheme == "https" and p.netloc == host and not p.fragment
    except ValueError:
        return False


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
        # Codespaces also rewrites browser POST Origin to its local HTTP
        # listener. Translate that exact observed value only when the original
        # HTTPS Referer and browser-controlled Fetch Metadata both establish
        # same-origin. Missing, malformed, cross-site, or unexpected evidence
        # stays unchanged and fails the frozen editor's exact Origin check.
        if (
            env.get("REQUEST_METHOD") == "POST"
            and env.get("HTTP_ORIGIN") == f"http://localhost:{PORT}"
            and env.get("HTTP_SEC_FETCH_SITE") == "same-origin"
            and same_origin_referer(env.get("HTTP_REFERER"), host)
        ):
            effective["HTTP_ORIGIN"] = origin
        # No session, cookie, credential, or other browser header is rewritten.
        return app(effective, start)

    return guarded


def diagnostic_application(app):
    """Observe validation exceptions in the frozen editor, without changing it.

    Record only the exception class and Python frame locations on a blocked
    response. Never log exception messages, request values, source text,
    secrets, local directory names or draft identities.
    """
    targets = {getattr(type(app).__call__, "__code__", None),
               getattr(getattr(type(app), "handle", None), "__code__", None)} - {None}

    def traced(env, start):
        path = env.get("PATH_INFO", "")
        if (path not in ("/article", "/preflight", "/review", "/approve", "/staging-publication")
                or not targets or sys.gettrace() is not None):
            return app(env, start)
        failure = None
        status = ""

        def local_trace(frame, event, arg):
            nonlocal failure
            if event == "exception":
                kind, _, tb = arg
                locations = []
                while tb is not None:
                    code = tb.tb_frame.f_code
                    locations.append(f"{Path(code.co_filename).name}:{tb.tb_lineno}:{code.co_name}")
                    tb = tb.tb_next
                failure = (kind.__name__, " > ".join(locations[-8:]))
            return local_trace

        def global_trace(frame, event, arg):
            if event == "call" and frame.f_code in targets:
                frame.f_trace_lines = False
                frame.f_trace_opcodes = False
                return local_trace
            return None

        def observed_start(value, headers, exc_info=None):
            nonlocal status
            status = value
            return start(value, headers, exc_info)

        try:
            sys.settrace(global_trace)
            result = app(env, observed_start)
        finally:
            sys.settrace(None)
        if status.startswith("409 ") and failure is not None:
            print("TCT_STAGING_VALIDATION", path, *failure, file=sys.stderr, flush=True)
        return result

    return traced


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
    publisher = None
    descriptor = os.environ.pop("TCT_NEWSROOM_STAGING_PUBLISH_FD", None)
    if descriptor is not None:
        if not descriptor.isdigit() or int(descriptor) < 3:
            raise SystemExit("Invalid private publication credential channel")
        with os.fdopen(int(descriptor), "rb") as channel:
            token = channel.read(513).decode("ascii")
        if not re.fullmatch(r"[!-~]{16,512}", token):
            raise SystemExit("Invalid staging publication credential")
        sys.path.insert(0, str(a.root.resolve() / "newsroom" / "remote"))
        from staging_publication import StagingPublisher
        publisher = StagingPublisher(a.root.resolve().parent, token)
        publisher.retire_previous = os.environ.pop("TCT_NEWSROOM_RETIRE_PREVIOUS",None)
        del token
        print("Verified private Cloudflare staging publication enabled.", flush=True)

    def private_server(host, port, app, **kwargs):
        if host != "127.0.0.1" or port != PORT:
            raise ValueError("Refusing unexpected staging listener")
        if publisher is not None:
            app.staging_publisher = publisher
            publisher.storage = app.storage
        return make_server(host, port, proxy_application(diagnostic_application(app), a.origin), **kwargs)

    shared_editor.make_server = private_server
    shared_editor.main()


if __name__ == "__main__":
    main()

