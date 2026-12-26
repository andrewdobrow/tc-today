"""Private staging-only media authentication and same-artifact refresh fencing."""
from __future__ import annotations

import base64
import getpass
import json
import re
import sys
import uuid
import warnings
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler

STAGING_REF = "utnmiraoegzopctpzxdg"
STAGING_URL = f"https://{STAGING_REF}.supabase.co"
OID = re.compile(r"[0-9a-f]{40}\Z")
HASH = re.compile(r"[0-9a-f]{64}\Z")
PUBLIC_KEY = re.compile(r"sb_publishable_[A-Za-z0-9_-]{10,512}\Z")


class ControlError(ValueError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def actor_id(raw):
    try:
        value = str(uuid.UUID(raw))
    except (ValueError, TypeError, AttributeError):
        raise ControlError("A verified staging Auth user UUID is required") from None
    return value


def validate_config(config):
    if (config.get("project_ref") != STAGING_REF
            or config.get("url") != STAGING_URL
            or not PUBLIC_KEY.fullmatch(config.get("public_key", ""))):
        raise ControlError("Only the isolated staging URL and publishable key are permitted")
    return actor_id(config.get("operator_id"))


def validate_receipt(receipt):
    if (receipt.get("mode") != "private-hosted-staging"
            or receipt.get("production_enabled") is not False
            or not OID.fullmatch(receipt.get("generation", ""))
            or not HASH.fullmatch(receipt.get("key_sha256", ""))
            or not HASH.fullmatch(receipt.get("artifact_fingerprint", ""))):
        raise ControlError("Invalid private staging receipt")
    return receipt["generation"], receipt["key_sha256"], receipt["artifact_fingerprint"]


def refresh_sql(config, previous, current, retained=None, *, expected_approval_head=None):
    """CAS only the editor binding; preserve drafts and verified staging releases."""
    operator = validate_config(config)
    old_generation, old_digest, old_artifact = validate_receipt(previous)
    generation, digest, artifact = validate_receipt(current)
    if old_artifact != artifact or old_generation == generation or old_digest == digest:
        raise ControlError("Refresh requires new unique credentials and an identical reviewed public artifact")
    if expected_approval_head is not None and (retained is None or not isinstance(expected_approval_head,str)
            or not HASH.fullmatch(expected_approval_head) or expected_approval_head=="0"*64
            or current.get("expected_approval_head")!=expected_approval_head):
        raise ControlError("An exact pending approval head requires a retained completed staging release")
    locks=""
    reason="no publishing or approval authority" if retained is None else "unchanged publication authority"
    if retained is None:
        guards="""or exists (select 1 from tct_newsroom_private.publication_backend)
     or exists (select 1 from tct_newsroom_private.source_backend)
     or exists (select 1 from tct_newsroom_private.publication_runs)
     or exists (select 1 from tct_newsroom_private.reviewed_approvals)
     or exists (select 1 from tct_newsroom_private.events)"""
    else:
        key=retained.get("publication_key_sha256","");head=retained.get("approval_head","")
        candidate=retained.get("candidate_commit","");fingerprint=retained.get("projection_fingerprint","")
        fence=retained.get("fence")
        if (not all(HASH.fullmatch(value or "") for value in (key,head,fingerprint))
                or head=="0"*64 or not OID.fullmatch(candidate or "")
                or type(fence) is not int or not 1<=fence<=9223372036854775807):
            raise ControlError("A valid completed staging publication receipt is required")
        # The completed release binds its own head. A later explicitly reviewed
        # approval head may be retained, provided both are in the append-only ledger.
        current_head=expected_approval_head or head
        # The scoped key and last completed fence must still match exactly.
        locks="""set local lock_timeout='5s';
lock table tct_newsroom_private.editor_backend, tct_newsroom_private.operators,
 tct_newsroom_private.publication_backend, tct_newsroom_private.publication_runs,
 tct_newsroom_private.source_backend, tct_newsroom_private.reviewed_approvals,
 tct_newsroom_private.events, tct_newsroom_private.head in share row exclusive mode;
"""
        guards=f"""or (select count(*) from tct_newsroom_private.publication_backend)<>1
     or not exists (select 1 from tct_newsroom_private.publication_backend
                     where singleton and enabled and key_sha256='{key}')
     or exists (select 1 from tct_newsroom_private.source_backend)
     or exists (select 1 from tct_newsroom_private.publication_runs where finished_at is null or fence>{fence})
     or not exists (select 1 from tct_newsroom_private.publication_runs
                     where fence={fence} and finished_at is not null and writer='hotfix' and phase='deploy'
                     and approval_head='{head}' and base_commit='{candidate}' and candidate_commit='{candidate}'
                     and fingerprint='{fingerprint}')
     or not exists (select 1 from tct_newsroom_private.head where digest='{current_head}')"""
        if current_head!=head:
            guards+=f"""\n     or not exists (select 1 from tct_newsroom_private.events released
         join tct_newsroom_private.events pending on pending.sequence>released.sequence
         join tct_newsroom_private.head h on h.sequence=pending.sequence and h.digest=pending.digest
         where released.digest='{head}' and pending.digest='{current_head}')"""
    return f"""-- Apply only to isolated staging project {STAGING_REF}.
-- Stop the old staging server before switching this generation.
begin;
{locks}do $$ declare changed integer; begin
  if not exists (select 1 from auth.users where id='{operator}'::uuid
                  and email_confirmed_at is not null and not is_anonymous)
     or not exists (select 1 from tct_newsroom_private.operators where user_id='{operator}'::uuid
                     and role='publisher' and enabled)
     or (select count(*) from tct_newsroom_private.operators where enabled)<>1
     {guards}
  then raise exception 'Staging refresh requires the same sole operator and {reason}'; end if;
  update tct_newsroom_private.editor_backend
     set generation='{generation}',key_sha256='{digest}'
     where singleton and enabled and generation='{old_generation}' and key_sha256='{old_digest}';
  get diagnostics changed = row_count;
  if changed<>1 then raise exception 'Staging editor changed; stop for review'; end if;
end $$;
commit;
"""


def _post(opener, url, path, headers, body, limit):
    req = Request(url + path, data=json.dumps(body).encode(),
                  headers={**headers, "Content-Type":"application/json","Accept":"application/json"},
                  method="POST")
    try:
        with opener.open(req, timeout=20) as response:
            raw = response.read(limit+1)
            if response.status != 200 or len(raw) > limit:
                raise ControlError("Private media account verification failed")
        return json.loads(raw)
    except HTTPError as err:
        err.close()
        raise ControlError("Private media account verification failed") from None
    except (OSError, URLError, ValueError, TypeError):
        raise ControlError("Private media account verification failed") from None


def _token_claims(token):
    try:
        _, payload, _ = token.split(".")
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except Exception:
        raise ControlError("Private media Auth token was invalid") from None


def verify_media_machine(config, machine_id, email, password, opener=None):
    operator = validate_config(config)
    machine = actor_id(machine_id)
    if machine == operator:
        raise ControlError("The media machine must be separate from the editorial operator")
    if not isinstance(email, str) or not email.strip() or not isinstance(password, str) or not password:
        raise ControlError("Enter the dedicated media account credentials")
    opener = opener or build_opener(ProxyHandler({}), NoRedirect())
    key = config["public_key"]
    url = config["url"]
    headers = {"apikey":key}
    try:
        result = _post(opener,url,"/auth/v1/token?grant_type=password",headers,
                       {"email":email.strip(),"password":password},512*1024)
        token = result["access_token"]
        claims = _token_claims(token)
        if (claims.get("role") != "authenticated"
                or actor_id(claims.get("sub")) != machine
                or actor_id(result["user"]["id"]) != machine
                or claims.get("is_anonymous") is True):
            raise ControlError("The signed-in account does not match the registered media machine")
        verified = _post(opener,url,"/rest/v1/rpc/tct_newsroom_media_machine",
                         {**headers,"Authorization":"Bearer "+token},{},128)
        if verified is not True:
            raise ControlError("The media machine or private bucket is not enabled")
    except (KeyError,TypeError,AttributeError):
        raise ControlError("Media account verification returned an invalid response") from None
    # These values are only passed to the child process environment. No file,
    # command argument, public response, log or inherited shell secret.
    return {"TCT_NEWSROOM_SHARED_MEDIA":"1",
            "TCT_NEWSROOM_MEDIA_EMAIL":email.strip(),
            "TCT_NEWSROOM_MEDIA_PASSWORD":password}


def prompt_media_machine(config, machine_id):
    # Validate identity prior to requesting a password. getpass may otherwise
    # fall back to echoed input in noninteractive execution: fail closed.
    operator=validate_config(config)
    if actor_id(machine_id)==operator:
        raise ControlError("The media machine must be separate from the editorial operator")
    if not sys.stdin.isatty():
        raise ControlError("Start media in an interactive Codespace terminal")
    email=input("Dedicated staging media email: ").strip()
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error",getpass.GetPassWarning)
            password=getpass.getpass("Media machine password (hidden): ")
    except getpass.GetPassWarning:
        raise ControlError("Cannot enter password securely in this terminal") from None
    return verify_media_machine(config,machine_id,email,password)
