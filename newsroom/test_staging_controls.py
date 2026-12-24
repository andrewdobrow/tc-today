"""Credential-free tests for the private staging refresh and media gate."""
import base64
import io
import json
import unittest
from unittest.mock import patch

from remote import staging_controls as c

OPERATOR="00000000-0000-4000-8000-000000000001"
MACHINE="00000000-0000-4000-8000-000000000002"
CONFIG={"project_ref":c.STAGING_REF,"url":c.STAGING_URL,
        "public_key":"sb_publishable_"+"x"*32,"operator_id":OPERATOR}
OLD={"mode":"private-hosted-staging","production_enabled":False,
     "generation":"1"*40,"key_sha256":"2"*64,"artifact_fingerprint":"3"*64}
NEW=dict(OLD,generation="4"*40,key_sha256="5"*64)


def token(actor=MACHINE,role="authenticated",anonymous=False):
    data=base64.urlsafe_b64encode(json.dumps({"sub":actor,"role":role,"is_anonymous":anonymous}).encode()).decode().rstrip("=")
    return "header."+data+".signature"


class Response(io.BytesIO):
    status=200
    def __init__(self,data):
        super().__init__(json.dumps(data).encode())


class Opener:
    def __init__(self, *, actor=MACHINE, claims_actor=MACHINE, role="authenticated", enabled=True):
        self.responses=[{"access_token":token(claims_actor,role),"user":{"id":actor}},enabled]
        self.requests=[]
    def open(self,request,timeout):
        self.requests.append(request)
        return Response(self.responses.pop(0))


class StagingControls(unittest.TestCase):
    def test_same_artifact_refresh_compare_and_swap_only(self):
        sql=c.refresh_sql(CONFIG,OLD,NEW)
        for expected in (OPERATOR,OLD["generation"],NEW["generation"],OLD["key_sha256"],NEW["key_sha256"],
                         "get diagnostics changed = row_count","publication_backend","reviewed_approvals","commit;"):
            self.assertIn(expected,sql)
        self.assertNotIn("delete from",sql.lower())
        self.assertNotIn("draft_heads",sql)
        self.assertNotIn("draft_revisions",sql)
        self.assertNotIn(CONFIG["public_key"],sql)

    def test_refresh_rejects_changed_artifact_old_credentials_or_other_project(self):
        for invalid in (dict(NEW,artifact_fingerprint="9"*64),dict(NEW,generation=OLD["generation"]),
                        dict(NEW,key_sha256=OLD["key_sha256"]),dict(NEW,production_enabled=True),
                        dict(NEW,generation="bad")):
            with self.assertRaises(c.ControlError):
                c.refresh_sql(CONFIG,OLD,invalid)
        for config in (dict(CONFIG,project_ref="other"),dict(CONFIG,url="https://other.supabase.co"),
                       dict(CONFIG,public_key="sb_secret_"+"x"*32)):
            with self.assertRaises(c.ControlError):
                c.refresh_sql(config,OLD,NEW)

    def test_media_preflight_exact_identity_and_rpc(self):
        op=Opener()
        env=c.verify_media_machine(CONFIG,MACHINE,"machine@example.test","test password",op)
        self.assertEqual(env,{"TCT_NEWSROOM_SHARED_MEDIA":"1","TCT_NEWSROOM_MEDIA_EMAIL":"machine@example.test",
                              "TCT_NEWSROOM_MEDIA_PASSWORD":"test password"})
        self.assertEqual([q.full_url for q in op.requests],
            [c.STAGING_URL+"/auth/v1/token?grant_type=password",c.STAGING_URL+"/rest/v1/rpc/tct_newsroom_media_machine"])
        self.assertEqual(op.requests[1].get_header("Authorization"),"Bearer "+token())

    def test_wrong_identity_service_role_disabled_bucket_and_editor_rejected(self):
        for op in (Opener(actor=OPERATOR),Opener(claims_actor=OPERATOR),Opener(role="service_role"),Opener(enabled=False)):
            with self.assertRaises(c.ControlError):
                c.verify_media_machine(CONFIG,MACHINE,"machine@example.test","test password",op)
        op=Opener()
        with self.assertRaises(c.ControlError):
            c.verify_media_machine(CONFIG,OPERATOR,"machine@example.test","test password",op)
        self.assertEqual(op.requests,[])
        with self.assertRaises(c.ControlError):
            c.verify_media_machine(dict(CONFIG,url="https://production.supabase.co"),MACHINE,"x","secret",op)
        self.assertEqual(op.requests,[])

    def test_noninteractive_or_same_user_rejected_before_password_prompt(self):
        with patch("sys.stdin.isatty",return_value=False),patch("getpass.getpass") as secret:
            with self.assertRaises(c.ControlError):
                c.prompt_media_machine(CONFIG,MACHINE)
            secret.assert_not_called()
        with patch("sys.stdin.isatty",return_value=True),patch("getpass.getpass") as secret:
            with self.assertRaises(c.ControlError):
                c.prompt_media_machine(CONFIG,OPERATOR)
            secret.assert_not_called()


if __name__=="__main__":
    unittest.main()
