"""Identity verification, live grants, atomic access edits and approval policy."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.requests import Request

from app.authentication import AuthConfig, AuthenticationMiddleware, OidcSessions, safe_return
from app.authorization import ACCESS_COLUMNS, PERMISSIONS, AccessError, GristAuthorization, can_approve, current_access, permission_for
from app.grist_parts import GristPartRegistry
from app.part_definition import GristPartDefinitionService
import test_part_definition as definition_tests
from test_part_definition import DefinitionMemoryGrist

ISSUER = "https://login.example/application/o/safari/"
IDENTITY = {"issuer": ISSUER, "sub": "6", "email": "owner@example.com", "username": "irshad"}


class AccessGrist(DefinitionMemoryGrist):
    def __init__(self):
        super().__init__()
        for table in ACCESS_COLUMNS: self.tables[table] = []
        def rows(table, fields):
            self.tables[table] = [{"id": i+1, "fields": f} for i, f in enumerate(fields)]
        rows("Team", [{"Name":"Irshad", "Username":"Irshad", "Email":"owner@example.com", "AuthentikUserId":"6", "Role":["L","Admin"], "Active":True},
            {"Name":"Reviewer", "Username":"Reviewer", "Email":"reviewer@example.com", "AuthentikUserId":"7", "Role":["L","Approver"], "Active":True}])
        rows("SafariRoles", [{"RoleKey": key, "Name":key, "Enabled":True} for key in ["Admin","Approver"]])
        rows("SafariRolePermissions", [{"RoleKey":"Admin", "Permission":p,"Allowed":True} for p in PERMISSIONS] +
            [{"RoleKey":"Approver", "Permission":p,"Allowed":True} for p in ["app.read","engineering.approve"]])
        rows("SafariApprovalPolicy", [{"PolicyKey":"engineering_change", "ApproverRoles":["L","Approver","Admin"], "ApproverUsers":["L"], "AllowSubmitterApproval":True, "Enabled":True}])
        rows("SafariAccessState", [{"StateKey":"global", "Version":1}])
        self.lose_apply = False

    def apply_user_actions(self, actions):
        before = deepcopy(self.tables)
        try:
            for action, table, row_id, fields in actions:
                if action == "AddRecord": self.create_table_records(table, [{"fields":fields}])
                elif action == "UpdateRecord": self.update_table_records(table,[{"id":row_id,"fields":fields}])
                else: raise AssertionError(action)
        except Exception:
            self.tables = before
            raise
        if self.lose_apply:
            self.lose_apply = False
            raise TimeoutError("response lost after committed atomic apply")


class AccessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.client = AccessGrist()
        self.registry = GristPartRegistry(self.client, path=Path(self.temp.name)/"coordinator.db")
        self.registry._verify_writer = lambda: None
        self.store = GristAuthorization(self.registry, ISSUER)

    def test_membership_requires_unique_active_id_and_email_and_correct_issuer(self):
        self.assertTrue(can_approve(self.store.resolve(IDENTITY)))
        for identity in [{**IDENTITY,"sub":"99"},{**IDENTITY,"email":"other@example.com"},{**IDENTITY,"issuer":"https://other/"}]:
            with self.assertRaises(AccessError): self.store.resolve(identity)
        self.client.tables["Team"][0]["fields"]["Active"] = False
        with self.assertRaises(AccessError): self.store.resolve(IDENTITY)
        self.client.tables["Team"][0]["fields"]["Active"] = True
        self.client.tables["Team"].append(deepcopy(self.client.tables["Team"][0]))
        with self.assertRaises(AccessError): self.store.resolve(IDENTITY)

    def test_revocations_are_read_each_time_and_grist_failure_denies(self):
        self.assertIn("engineering.approve", self.store.resolve(IDENTITY)["permissions"])
        grant = next(r for r in self.client.tables["SafariRolePermissions"] if r["fields"]["RoleKey"] == "Admin" and r["fields"]["Permission"] == "engineering.approve")
        grant["fields"]["Allowed"] = False
        self.assertFalse(can_approve(self.store.resolve(IDENTITY)))
        with patch.object(self.client,"fetch_table_records_with_ids",side_effect=TimeoutError):
            with self.assertRaises(AccessError) as error: self.store.resolve(IDENTITY)
        self.assertEqual(error.exception.status,503)

    def test_single_approval_named_users_and_immutable_subject(self):
        access = self.store.resolve(IDENTITY)
        policy = access["approvalPolicy"]
        policy["AllowSubmitterApproval"] = False
        self.assertFalse(can_approve(access,{"SubmittedByAuthentikId":"6","InitiatedBy":"old-name"}))
        self.assertFalse(can_approve(access,{"InitiatedBy":"local-development"}))
        self.assertTrue(can_approve(access,{"SubmittedByAuthentikId":"7","InitiatedBy":"other"}))
        self.assertFalse(can_approve(access,{"ApprovedByAuthentikId":"7","InitiatedBy":"other"}))
        policy["ApproverRoles"] = ["L"]
        self.assertFalse(can_approve(access))
        policy["ApproverUsers"] = ["L",1]
        self.assertTrue(can_approve(access))
        policy["Enabled"] = False
        self.assertFalse(can_approve(access))

    def payload(self, table="Team", row_id=2, fields=None):
        return {"table":table,"id":row_id,"fields":fields or {"Name":"Engineering Reviewer"},"reason":"Access review","version":self.store.snapshot()["version"]}

    def test_atomic_lost_response_retries_once_with_audit_and_stale_edits_rejected(self):
        payload = self.payload()
        self.client.lose_apply = True
        with self.assertRaises(TimeoutError): self.store.update(IDENTITY,payload,"edit-1")
        self.assertEqual(self.store.read()["state"]["Version"],2)
        result = self.store.update(IDENTITY,payload,"edit-1")
        self.assertTrue(result["idempotent"])
        self.assertEqual(len(self.client.tables["SafariAccessAudit"]),1)
        self.assertEqual(self.client.tables["SafariAccessAudit"][0]["fields"]["AuthentikUserId"],"6")
        with self.assertRaises(AccessError) as error: self.store.update(IDENTITY,payload,"edit-2")
        self.assertEqual(error.exception.code,"ACCESS_SETTINGS_STALE")

    def test_last_admin_and_last_approver_protection_and_unknown_fields(self):
        for payload in [self.payload(row_id=1,fields={"Active":False}),self.payload(fields={"Password":"not-allowed"})]:
            before = deepcopy(self.client.tables)
            with self.assertRaises(AccessError): self.store.update(IDENTITY,payload,"bad")
            self.assertEqual(self.client.tables,before)
        with self.assertRaises(AccessError) as error:
            self.store.update(IDENTITY,self.payload("SafariApprovalPolicy",1,{"ApproverRoles":["L"],"ApproverUsers":["L"]}),"no-approver")
        self.assertEqual(error.exception.code,"APPROVER_REQUIRED")

    def test_non_irshad_configured_approver_publishes_and_records_subject(self):
        reviewer = {**IDENTITY,"sub":"7","email":"reviewer@example.com","username":"reviewer"}
        def authorize(actor, cr):
            access = self.store.resolve(reviewer)
            return actor == access["actor"] and can_approve(access,cr)
        service = GristPartDefinitionService(self.registry,approval_authorizer=authorize,
            submission_identity_provider=lambda:{"SubmittedByAuthentikId":"6"},
            approval_evidence_provider=lambda cr:{"ApprovedByAuthentikId":"7","AuthorizationEvidence":json.dumps({"policyVersion":1})})
        _, submitted = definition_tests.PartDefinitionMaintenanceTests().draft_and_submit(service,request_suffix="access")
        self.assertEqual(self.client.tables["PartEngineeringChangeRequest"][0]["fields"]["SubmittedByAuthentikId"],"6")
        result = service.approve_and_publish(submitted["changeRequestKey"], actor="Reviewer",request_key="approve-access")
        self.assertEqual(result["status"],"published")
        fields = self.client.tables["PartEngineeringChangeRequest"][0]["fields"]
        self.assertEqual(fields["ApprovedByAuthentikId"],"7")
        self.assertEqual(fields["ApprovedBy"],"Reviewer")

    def test_every_mutation_route_has_explicit_permission(self):
        from app.web import app
        missing = [(m,r.path) for r in app.routes for m in getattr(r,"methods",set()) & {"POST","PUT","PATCH","DELETE"}
            if not r.path.startswith("/api/auth/") and permission_for(m,r.path) is None]
        self.assertEqual(missing,[])


def request(path="/", cookie=None, headers=None):
    from urllib.parse import urlsplit
    url = urlsplit(path)
    values = {"host":"app.example", **(headers or {})}
    if cookie: values["cookie"] = cookie
    return Request({"type":"http","method":"GET","path":url.path,"query_string":url.query.encode(),"scheme":"https","server":("app.example",443),"headers":[(k.encode(),v.encode()) for k,v in values.items()]})


class OidcTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.private = rsa.generate_private_key(public_exponent=65537,key_size=2048)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.config = AuthConfig(ISSUER,"safari-client","private-client-secret","https://app.example","a"*48,Path(self.temp.name)/"sessions.db")
        self.sessions = OidcSessions(self.config)
        self.sessions._metadata = {"issuer":ISSUER,"authorization_endpoint":"https://login.example/authorize","token_endpoint":"https://login.example/token","userinfo_endpoint":"https://login.example/userinfo","jwks_uri":"https://login.example/keys"}
        self.sessions._keys = SimpleNamespace(get_signing_key_from_jwt=lambda token:SimpleNamespace(key=self.private.public_key()))

    def claims(self, **changes):
        now = int(time.time())
        return {"iss":ISSUER,"sub":"6","aud":"safari-client","exp":now+300,"iat":now,"nonce":"nonce","email":"owner@example.com",**changes}

    def signed(self, claims, key=None): return jwt.encode(claims,key or self.private,algorithm="RS256",headers={"kid":"test"})

    def test_real_signature_issuer_audience_expiry_nonce_and_authorized_party(self):
        self.assertEqual(self.sessions.validate_token(self.signed(self.claims()),"nonce",self.sessions._metadata)["sub"],"6")
        for changes in [{"iss":"https://other/"},{"aud":"other"},{"exp":1},{"nonce":"wrong"},{"aud":["safari-client","other"],"azp":"other"}]:
            with self.subTest(changes=changes), self.assertRaises(Exception):
                self.sessions.validate_token(self.signed(self.claims(**changes)),"nonce",self.sessions._metadata)
        other = rsa.generate_private_key(public_exponent=65537,key_size=2048)
        with self.assertRaises(jwt.InvalidSignatureError): self.sessions.validate_token(self.signed(self.claims(),other),"nonce",self.sessions._metadata)

    def test_pkce_one_time_state_verified_profile_persistent_session_and_logout(self):
        response = self.sessions.login(request("/api/auth/login?returnTo=/parts"))
        query = parse_qs(urlsplit(response.headers["location"]).query)
        self.assertEqual(query["code_challenge_method"],["S256"])
        login_cookie = response.headers["set-cookie"].split(";",1)[0]
        self.assertIn("HttpOnly",response.headers["set-cookie"])
        self.assertNotIn("private-client-secret",response.headers["location"])
        def post(url, **kwargs):
            self.assertGreaterEqual(len(kwargs["data"]["code_verifier"]),43)
            return SimpleNamespace(raise_for_status=lambda:None,json=lambda:{"id_token":self.signed(self.claims(nonce=query["nonce"][0])),"access_token":"short-lived"})
        self.sessions.http = SimpleNamespace(post=post,get=lambda *a,**k:SimpleNamespace(raise_for_status=lambda:None,json=lambda:{"sub":"6","email":"owner@example.com","preferred_username":"irshad"}))
        callback = request("/api/auth/callback?code=code&state="+query["state"][0],login_cookie)
        response = self.sessions.callback(callback)
        self.assertEqual(response.headers["location"],"https://app.example/parts")
        cookie = next(v for v in response.headers.getlist("set-cookie") if v.startswith("safari_session=")).split(";",1)[0]
        restarted = OidcSessions(self.config)
        session = restarted.current(request(cookie=cookie))
        self.assertEqual(session["identity"]["sub"],"6")
        with self.assertRaises(AccessError): self.sessions.callback(callback)
        with self.assertRaises(AccessError): restarted.check_csrf(request(headers={"origin":"https://evil.example","x-csrf-token":session["csrf"]}),session)
        restarted.logout(request(cookie=cookie,headers={"origin":"https://app.example","x-csrf-token":session["csrf"]}))
        self.assertIsNone(restarted.current(request(cookie=cookie)))

    def test_wrong_state_cookie_and_profile_cannot_create_session(self):
        response = self.sessions.login(request("/api/auth/login"))
        cookie = response.headers["set-cookie"].split(";",1)[0]
        with self.assertRaises(AccessError): self.sessions.callback(request("/api/auth/callback?code=x&state=wrong",cookie))
        self.assertIsNone(self.sessions._cookie_id("value.é"))
        for value in ["//evil.example","/\\evil","/\r\nevil","https://evil.example"]: self.assertEqual(safe_return(value),"/")
        self.assertEqual(safe_return("/parts?part=1"),"/parts?part=1")

    def test_discovery_rejects_foreign_endpoints_and_unapproved_http(self):
        with self.assertRaises(AccessError): self.sessions._trusted_url("https://evil.example/keys")
        with self.assertRaises(AccessError): self.sessions._trusted_url("http://login.example/keys")


class MiddlewareTests(unittest.TestCase):
    setUp = AccessTests.setUp
    def test_authenticated_sync_context_csrf_header_spoof_and_revocation(self):
        config = AuthConfig(ISSUER,"client","secret","https://app.example","a"*48,Path(self.temp.name)/"sessions.db")
        sessions = OidcSessions(config)
        with sessions._db() as db:
            db.execute("INSERT INTO sessions VALUES (?,?,?,?)",(sessions._digest("session"),time.time()+1000,json.dumps(IDENTITY),"csrf"))
        app = FastAPI()
        app.add_middleware(AuthenticationMiddleware,sessions=lambda:sessions,authorization=lambda:self.store)
        @app.get("/api/parts")
        def read(): return {"actor":current_access.get()["actor"]}
        @app.post("/api/parts")
        def write(): return {"saved":True}
        @app.post("/api/unclassified")
        def unknown(): return {"saved":True}
        with patch.dict("os.environ",{"SAFARI_AUTH_ENABLED":"true"}), TestClient(app,base_url="https://app.example") as client:
            self.assertEqual(client.get("/api/parts",headers={"x-authentik-username":"Irshad"}).status_code,401)
            client.cookies.set("safari_session",sessions._cookie_value("session"))
            self.assertEqual(client.get("/api/parts").json(),{"actor":"Irshad"})
            self.assertEqual(client.post("/api/parts").status_code,403)
            self.assertEqual(client.post("/api/parts",headers={"x-csrf-token":"csrf","origin":"https://evil.example"}).status_code,403)
            self.assertEqual(client.post("/api/parts",headers={"x-csrf-token":"csrf","origin":"https://app.example"}).status_code,200)
            self.assertEqual(client.post("/api/unclassified",headers={"x-csrf-token":"csrf"}).status_code,403)
            self.client.tables["Team"][0]["fields"]["Active"] = False
            self.assertEqual(client.get("/api/parts").status_code,403)


if __name__ == "__main__": unittest.main()
