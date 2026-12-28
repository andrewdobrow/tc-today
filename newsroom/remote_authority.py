"""Authenticated shared approval ledger; preview only, no production writes.

Remote event bytes are verified against the original SQLite contract before use.
The engine credential can read snapshots only; editorial writes require a
separate allowlisted operator's Supabase Auth access token.
"""
from __future__ import annotations
import argparse
import base64
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler

from content_contract import canonical_json, sha
from editorial_authority import approve, connect, release, state, GENESIS, HEX
from publish_transaction import private, hash_id
from stage_publish import STAGE_ORIGIN

MAX_RESPONSE = 32 * 1024 * 1024
MAX_CHAIN = 8 * 1024 * 1024
MAX_EVENT = 512 * 1024
MAX_EVENTS = 5000
URL = re.compile(r"https://[a-z0-9]{20}\.supabase\.co\Z")


class RemoteError(ValueError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def jwt_role(token):
    try:
        _, payload, _ = token.split(".")
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))).get("role")
    except Exception:
        return None


class Remote:
    def __init__(self, *, url, reader_key=None, public_key=None, operator_token=None, opener=None):
        if not isinstance(url,str) or not URL.fullmatch(url):
            raise RemoteError("Use the exact HTTPS Supabase project URL")
        if reader_key is not None:
            if public_key is not None or operator_token is not None or not HEX.fullmatch(reader_key):
                raise RemoteError("Invalid scoped engine reader configuration")
            self._headers = {"x-tct-newsroom-key": reader_key}
            self.engine = True
        else:
            if not public_key or not (public_key.startswith("sb_publishable_") or jwt_role(public_key) == "anon"):
                raise RemoteError("An anonymous/publishable project key is required, never a service key")
            if not operator_token or jwt_role(operator_token) != "authenticated":
                raise RemoteError("An authenticated operator access token is required")
            self._headers = {"apikey": public_key, "Authorization": "Bearer " + operator_token}
            self.engine = False
        self._url = url
        self._opener = opener or build_opener(ProxyHandler({}), NoRedirect())

    @classmethod
    def from_env(cls, engine=False):
        url = os.environ.get("TCT_NEWSROOM_SUPABASE_URL")
        if engine:
            return cls(url=url, reader_key=os.environ.get("TCT_NEWSROOM_READ_KEY",""))
        return cls(url=url, public_key=os.environ.get("TCT_NEWSROOM_SUPABASE_PUBLIC_KEY"),
                   operator_token=os.environ.get("TCT_NEWSROOM_OPERATOR_TOKEN"))

    def _post(self, path, payload=None):
        headers = {**self._headers, "Accept": "application/json", "Cache-Control": "no-store"}
        data = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = canonical_json(payload).encode("utf-8")
        req = Request(self._url + path, data=data, headers=headers, method="POST")
        try:
            with self._opener.open(req, timeout=30) as response:
                if response.status != 200:
                    raise RemoteError("Shared authority unavailable")
                raw = response.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE:
                raise RemoteError("Shared authority snapshot exceeds size limit")
            return json.loads(raw)
        except HTTPError as e:
            code = e.code
            e.close()
            if code in (401,403):
                raise RemoteError("Shared newsroom access denied") from None
            if code == 409:
                raise RemoteError("Shared newsroom head or identity conflict; inspect before retrying") from None
            raise RemoteError("Shared authority rejected request (HTTP %d); inspect before retrying" % code) from None
        except (URLError,TimeoutError,OSError,UnicodeError,json.JSONDecodeError):
            raise RemoteError("Shared authority unavailable; if writing, inspect before retrying") from None

    def snapshot(self):
        if self.engine:
            return self._post("/functions/v1/newsroom-authority-reader")
        return self._post("/rest/v1/rpc/tct_newsroom_snapshot", {})

    def append(self, expected_head, raw, digest):
        if self.engine:
            raise RemoteError("Engine reader cannot append")
        hash_id(expected_head);hash_id(digest)
        if sha(raw.encode("utf-8")) != digest:
            raise RemoteError("Invalid append digest")
        result = self._post("/rest/v1/rpc/tct_newsroom_append", {"p_expected_head":expected_head,
                                   "p_event_json":raw,"p_digest":digest})
        event=json.loads(raw)
        if (not isinstance(result,dict) or result.get("status") not in ("committed","already_committed")
                or result.get("digest") != digest or result.get("sequence") != event["sequence"]
                or not HEX.fullmatch(str(result.get("head","")))
                or (result["status"]=="committed" and result["head"]!=digest)):
            raise RemoteError("Unverified append acknowledgement; inspect before retrying")
        return result


def read_rows(snapshot,*,private_staging=False):
    """Reject partial, corrupt, simulated, noncanonical or oversized snapshots."""
    if (not isinstance(snapshot,dict) or snapshot.get("version")!=1 or
        type(snapshot.get("sequence")) is not int or not isinstance(snapshot.get("events"),list)
        or snapshot["sequence"]!=len(snapshot["events"]) or snapshot["sequence"]>MAX_EVENTS):
        raise RemoteError("Invalid shared snapshot envelope")
    head=hash_id(snapshot.get("head"))
    rows=[];size=0;stages=set()
    for i,item in enumerate(snapshot["events"],1):
        if not isinstance(item,dict) or type(item.get("seq")) is not int or item["seq"]!=i:
            raise RemoteError("Incomplete shared snapshot")
        raw=item.get("event_json");ident=hash_id(item.get("digest"))
        if not isinstance(raw,str):
            raise RemoteError("Invalid shared event bytes")
        data=raw.encode("utf-8");size+=len(data)
        if len(data)>MAX_EVENT or size>MAX_CHAIN or sha(data)!=ident or STAGE_ORIGIN in raw:
            raise RemoteError("Invalid shared event integrity or size")
        e=json.loads(raw)
        if not isinstance(e,dict) or canonical_json(e)!=raw or e.get("previous")!=(rows[-1][2] if rows else GENESIS):
            raise RemoteError("Invalid shared chain")
        if e.get("kind") in ("create","withdraw_create"):
            if not private_staging:raise RemoteError("Private creation cannot enter production authority")
            from creation_authority import validate
            validate(e)
            stage=hash_id(e["stage_digest"])
            if stage in stages:raise RemoteError("Duplicate approved stage")
            stages.add(stage)
        elif e.get("kind")=="approve":
            stage=hash_id(e.get("stage_digest"));hash_id(e.get("source_digest"))
            if stage in stages:raise RemoteError("Duplicate approved stage")
            stages.add(stage)
            receipts=e.get("receipts")
            if not isinstance(receipts,list):raise RemoteError("Invalid shared media receipts")
            for receipt in receipts:
                if not isinstance(receipt,dict):raise RemoteError("Invalid shared media receipt")
                if private_staging and receipt.get("mode")=="staging_verified":
                    from staging_media import validate_receipt
                    validate_receipt(receipt)
                elif receipt.get("mode")!="bunny_verified":
                    raise RemoteError("Simulated or staging-only media in ordinary shared authority")
        rows.append((i,raw,ident))
    if head!=(rows[-1][2] if rows else GENESIS):
        raise RemoteError("Incomplete shared snapshot head")
    return head,rows


@contextmanager
def mirror(snapshot, directory=None, *, private_staging=False):
    head,rows=read_rows(snapshot,private_staging=private_staging)
    # Only private, temporary data, never the repo or static-site output.
    with tempfile.TemporaryDirectory(prefix="tct-authority-",dir=private(directory or tempfile.gettempdir())) as tmp:
        path=Path(tmp)/"authority.sqlite3"
        with closing(connect(path,create=True)) as db:
            with db:db.executemany("INSERT INTO events VALUES (?,?,?)",rows)
            if state(db)[0]!=head:raise RemoteError("Shared authority chain is inconsistent")
        yield path,head


def mutate(remote, expected_head, confirm, *, stage=None, publication=None):
    if remote.engine:raise RemoteError("Engine reader cannot append")
    hash_id(expected_head);hash_id(confirm)
    if (stage is None)==(publication is None):raise RemoteError("Choose one approval or release")
    with mirror(remote.snapshot()) as (path,head):
        if head!=expected_head:raise RemoteError("Shared newsroom head changed; inspect before retrying")
        with closing(connect(path,create=True)) as db:
            e=approve(db,private(stage),head,confirm) if stage is not None else release(db,publication,head,confirm)
            raw,ident=db.execute("SELECT event,digest FROM events WHERE seq=?",(e["sequence"],)).fetchone()
        # No blind retry. On an ambiguous response inspect the authoritative
        # chain before asking for a new approval; exact event retries are idempotent.
        return remote.append(head,raw,ident)


def observe(remote,root,report_dir,phase,writer,expected_head=None):
    from engine_shadow import inspect,create_receipt
    root=Path(root).resolve();directory=private(report_dir)
    if directory.is_relative_to(root) or root.is_relative_to(directory):
        raise RemoteError("Shared shadow reports must be outside the complete checkout")
    directory.mkdir(mode=0o700,parents=True,exist_ok=True)
    with mirror(remote.snapshot(),directory) as (path,head):
        r=inspect(root,path,directory,phase,writer,expected_head=expected_head or head,persist=False)
        r.update(authority_source="shared_snapshot",head_verified_after=False)
        # Validate a fresh, complete chain, not merely an untrusted 'head' field.
        try:
            with mirror(remote.snapshot(),directory) as (_,after):
                if after!=head:r.update(status="blocked",reason="approval_head_changed")
                else:r["head_verified_after"]=True
        except Exception:
            r.update(status="blocked",reason="remote_head_unavailable")
        create_receipt(directory,r)
        return r


def main():
    p=argparse.ArgumentParser(description=__doc__);sp=p.add_subparsers(dest="action",required=True)
    sp.add_parser("inspect")
    for action in ("approve","release"):
        sub=sp.add_parser(action)
        sub.add_argument("--stage",type=Path,required=True) if action=="approve" else sub.add_argument("--publication",required=True)
        sub.add_argument("--expected-head",required=True);sub.add_argument("--confirm",required=True)
    shadow=sp.add_parser("shadow")
    shadow.add_argument("--root",type=Path,required=True);shadow.add_argument("--report-dir",type=Path,required=True)
    shadow.add_argument("--phase",choices=("push","deploy"),required=True);shadow.add_argument("--writer",choices=("news","events","hotfix"),required=True)
    shadow.add_argument("--expected-head")
    a=p.parse_args()
    try:
        remote=Remote.from_env(engine=a.action=="shadow")
        if a.action=="shadow":
            from engine_shadow import public_summary
            r=observe(remote,a.root,a.report_dir,a.phase,a.writer,a.expected_head)
            print("TCT_NEWSROOM_SHADOW "+json.dumps(public_summary(r)|{"authority_source":"shared_snapshot","head_verified_after":r["head_verified_after"]},sort_keys=True),flush=True)
            return 2 if r["status"]=="blocked" else 0
        if a.action=="inspect":
            with mirror(remote.snapshot()) as (path,head):
                with closing(connect(path)) as db:
                    _,active,events=state(db)
                print(json.dumps({"head":head,"sequence":len(events),"active":[{"publication_id":pub,"slug":e["slug"],"approval":e["id"]} for pub,e in active.items()]},indent=2))
        else:
            result=mutate(remote,a.expected_head,a.confirm,stage=getattr(a,"stage",None),publication=getattr(a,"publication",None))
            print(json.dumps(result,sort_keys=True))
        return 0
    except Exception:
        # Never expose response payloads, tokens or draft bytes in shell logs.
        if a.action=="shadow":
            print('TCT_NEWSROOM_SHADOW {"status":"unavailable","reason":"shared_authority_or_private_configuration_error","production_enabled":false}',flush=True)
        else:
            print("Shared authority operation failed. Review configuration and current head; do not blindly retry an approval.",flush=True)
        return 2


if __name__=="__main__":raise SystemExit(main())

