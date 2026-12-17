"""Safari app membership and configurable single-approval policy in Grist.

Authentik owns accounts. Team owns membership in this app, never passwords.
All requests read current grants; sessions do not cache authorization decisions.
"""
from contextvars import ContextVar
from copy import deepcopy
from datetime import datetime, timezone
import json
import re

from app.grist_parts import _serialized
from app.part_identity import request_fingerprint

PERMISSIONS = {
    "app.read": "View Safari Manufacturing",
    "mapping.write": "Maintain workbook associations and Part mappings",
    "parts.write": "Maintain Parts, assemblies and engineering drafts",
    "engineering.submit": "Submit engineering changes for approval",
    "engineering.approve": "Approve engineering changes",
    "materials.manage": "Review material bindings and normalization",
    "materials.import": "Import material masters and prices",
    "spares.write": "Maintain spares",
    "configuration.write": "Maintain products and Model Code configurations",
    "costs.write": "Maintain costing policies, rates and saved snapshots",
    "reconciliation.manage": "Manage reconciliation and identity decisions",
    "access.manage": "Manage Team, roles and approval permissions",
}
ACCESS_COLUMNS = {
    "Team": {"Name": "Text", "Username": "Text", "Email": "Text", "AuthentikUserId": "Text", "Role": "ChoiceList", "Active": "Bool"},
    "SafariRoles": {"RoleKey": "Text", "Name": "Text", "Enabled": "Bool"},
    "SafariRolePermissions": {"RoleKey": "Text", "Permission": "Text", "Allowed": "Bool"},
    "SafariApprovalPolicy": {"PolicyKey": "Text", "ApproverRoles": "ChoiceList", "ApproverUsers": "RefList:Team", "AllowSubmitterApproval": "Bool", "Enabled": "Bool"},
    "SafariAccessState": {"StateKey": "Text", "Version": "Int"},
    "SafariAccessAudit": {"ChangedAt": "DateTime", "Actor": "Text", "AuthentikUserId": "Text", "Action": "Text", "Before": "Any", "After": "Any", "RequestKey": "Text", "RequestFingerprint": "Text"},
}
DATA_TABLES = ("Team", "SafariRoles", "SafariRolePermissions", "SafariApprovalPolicy")
current_access = ContextVar("safari_authenticated_access", default=None)


class AccessError(Exception):
    def __init__(self, message, status=403, code="ACCESS_DENIED"):
        super().__init__(message)
        self.status, self.code = status, code


def choices(value):
    if isinstance(value, list):
        return value[1:] if value and value[0] == "L" else value
    return [value] if value not in (None, "") else []


def enabled(value):
    return value is True or value == 1


def permission_for(method, path):
    if method in {"GET", "HEAD"}:
        return "access.manage" if path.startswith("/api/access/") else "app.read"
    if path.startswith("/api/access/"): return "access.manage"
    if path.startswith("/api/part-definition/change-requests/") and path.endswith("/approve-and-publish"): return "engineering.approve"
    if "/definition/change-requests" in path: return "engineering.submit"
    if "/definition/material-bindings" in path or path.endswith("/manufacturing-baseline/normalize"): return "materials.manage"
    if path.startswith("/api/admin/safari-master-import"): return "materials.import"
    if path == "/api/parts/mappings" or path.startswith("/api/processing/"): return "mapping.write"
    if path.endswith(("/purchases", "/purchase-rate-evidence", "/unit-conversions", "/currency-conversions")): return "costs.write"
    if path.startswith(("/api/parts", "/api/assemblies")): return "parts.write"
    if path.startswith("/api/spares"): return "spares.write"
    if path.startswith(("/api/reconciliation", "/api/directory-product", "/api/directory-mappings")): return "reconciliation.manage"
    if path.startswith(("/api/file-associations", "/api/associations", "/api/part-mappings")): return "mapping.write"
    if any(term in path for term in ("/cost-", "/costing-", "/costing/", "/process-rates", "/snapshots")): return "costs.write"
    if path.startswith(("/api/products", "/api/models", "/api/model-codes", "/api/product-models", "/api/files")): return "configuration.write"
    if path == "/api/catalog/costing-review/accept": return "costs.write"
    if path in {"/api/catalog/preview/refresh", "/api/catalog/costing-review"}: return "app.read"
    return None  # Unknown mutation endpoints fail closed.


def can_approve(access, request=None):
    if not access or "engineering.approve" not in access["permissions"]:
        return False
    if request and request.get("ApprovedByAuthentikId") and str(request["ApprovedByAuthentikId"]) != str(access["identity"]["sub"]):
        return False
    policy = access["approvalPolicy"]
    if not enabled(policy.get("Enabled")):
        return False
    if not (set(access["roles"]) & set(choices(policy.get("ApproverRoles")))
            or access["teamId"] in choices(policy.get("ApproverUsers"))):
        return False
    if request and not enabled(policy.get("AllowSubmitterApproval")):
        subject = str(request.get("SubmittedByAuthentikId") or "")
        if subject and subject == str(access["identity"]["sub"]):
            return False
        actor = str(request.get("InitiatedBy") or request.get("Actor") or "").casefold()
        if not subject and actor in {"", "local-development"}:
            return False
        if actor in {str(access["actor"]).casefold(), str(access["identity"].get("username") or "").casefold()}:
            return False
    return True


class GristAuthorization:
    def __init__(self, registry, issuer):
        self.registry, self.client, self.issuer = registry, registry.client, issuer

    def _rows(self, table):
        return [{"id": int(row["id"]), **{name: value for name, value in row["fields"].items() if name in ACCESS_COLUMNS[table]}}
            for row in self.client.fetch_table_records_with_ids(table)]

    def read(self):
        try:
            for _ in range(2):
                before = self._rows("SafariAccessState")
                data = {table: self._rows(table) for table in DATA_TABLES}
                after = self._rows("SafariAccessState")
                if before == after and len(before) == 1 and before[0].get("StateKey") == "global":
                    data["state"] = before[0]
                    return data
        except Exception as exc:
            raise AccessError("Cannot verify Safari Team permissions in Grist. Retry when Grist is available.", 503, "ACCESS_STORE_UNAVAILABLE") from exc
        raise AccessError("Permissions changed while being read. Reload and retry.", 503, "ACCESS_STORE_CHANGING")

    def resolve(self, identity, data=None):
        if not identity:
            raise AccessError("Sign in with Authentik.", 401, "AUTHENTICATION_REQUIRED")
        if identity.get("issuer") != self.issuer or not str(identity.get("sub") or "") or not identity.get("email"):
            raise AccessError("Authentik must supply this application's configured issuer, user ID and email.")
        data = data or self.read()
        uid, email = str(identity["sub"]), str(identity["email"]).strip().casefold()
        by_id = [row for row in data["Team"] if str(row.get("AuthentikUserId") or "") == uid]
        by_email = [row for row in data["Team"] if str(row.get("Email") or "").strip().casefold() == email]
        if len(by_id) != 1 or len(by_email) != 1 or by_id[0]["id"] != by_email[0]["id"] or not enabled(by_id[0].get("Active")):
            raise AccessError("Your Authentik user ID and email need one active membership in Safari Team.", 403, "TEAM_MEMBERSHIP_REQUIRED")
        team = by_id[0]
        roles = [row["RoleKey"] for row in data["SafariRoles"] if row.get("RoleKey") in choices(team.get("Role")) and enabled(row.get("Enabled"))]
        grants = sorted({row["Permission"] for row in data["SafariRolePermissions"] if row.get("RoleKey") in roles and enabled(row.get("Allowed")) and row.get("Permission") in PERMISSIONS})
        if "app.read" not in grants:
            raise AccessError("Your Team role does not currently have Safari access.")
        policies = [row for row in data["SafariApprovalPolicy"] if row.get("PolicyKey") == "engineering_change"]
        if len(policies) != 1:
            raise AccessError("The engineering approval policy is missing or ambiguous.", 503, "APPROVAL_POLICY_UNAVAILABLE")
        return {"identity": identity, "teamId": team["id"], "name": team.get("Name") or team.get("Username"),
            "actor": team.get("Username") or team.get("Name") or identity.get("username") or uid,
            "roles": roles, "permissions": grants, "approvalPolicy": policies[0], "policyVersion": data["state"]["Version"]}

    def snapshot(self):
        data = self.read()
        return {"tables": {key: data[key] for key in DATA_TABLES}, "version": request_fingerprint(data),
            "generation": data["state"]["Version"], "permissions": PERMISSIONS}

    def validate(self, data):
        team, roles, grants = data["Team"], data["SafariRoles"], data["SafariRolePermissions"]
        for field, normalize in (("Email", lambda value: str(value).strip().casefold()), ("AuthentikUserId", str), ("Username", lambda value: str(value).strip().casefold())):
            values = [normalize(row.get(field) or "") for row in team]
            if any(not value for value in values) or len(values) != len(set(values)):
                raise AccessError(f"Team {field} values must be present and unique.", 422)
        if any(not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", str(row.get("Email") or "")) for row in team):
            raise AccessError("Enter valid Team email addresses.", 422)
        role_keys = [row.get("RoleKey") for row in roles]
        if any(not isinstance(value, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9 _-]{0,63}", value) for value in role_keys) or len(set(role_keys)) != len(role_keys):
            raise AccessError("Role keys must be unique names of up to 64 characters.", 422)
        if any(set(choices(row.get("Role"))) - set(role_keys) for row in team):
            raise AccessError("Choose existing Team roles.", 422)
        if any(row.get("RoleKey") not in role_keys or row.get("Permission") not in PERMISSIONS for row in grants):
            raise AccessError("Permission grants must use an existing role and known permission.", 422)
        keys = [(row.get("RoleKey"), row.get("Permission")) for row in grants]
        if len(set(keys)) != len(keys): raise AccessError("Each role/permission grant must be unique.", 422)
        eligible = []
        for row in team:
            if not enabled(row.get("Active")): continue
            try:
                eligible.append(self.resolve({"issuer": self.issuer, "sub": str(row["AuthentikUserId"]), "email": row["Email"]}, data))
            except AccessError: continue
        if not any("access.manage" in access["permissions"] and "Admin" in access["roles"] for access in eligible):
            raise AccessError("Cannot remove the last active Admin with access-management permission.", 409, "LAST_ADMIN_REQUIRED")
        policies = data["SafariApprovalPolicy"]
        if len(policies) != 1 or policies[0].get("PolicyKey") != "engineering_change":
            raise AccessError("Keep one engineering_change approval policy.", 422)
        policy = policies[0]
        if set(choices(policy.get("ApproverRoles"))) - set(role_keys) or set(choices(policy.get("ApproverUsers"))) - {row["id"] for row in team}:
            raise AccessError("Select existing approver roles and Team members.", 422)
        if enabled(policy.get("Enabled")) and not any(can_approve(access) for access in eligible):
            raise AccessError("An enabled engineering workflow needs at least one eligible active approver.", 409, "APPROVER_REQUIRED")

    @_serialized
    def update(self, identity, payload, request_key):
        self.registry._verify_writer()
        before = self.read()
        access = self.resolve(identity, before)
        if "access.manage" not in access["permissions"]:
            raise AccessError("You cannot manage app access.")
        if not request_key or not str(payload.get("reason") or "").strip():
            raise AccessError("A reason and request key are required for access changes.", 422)
        fingerprint = request_fingerprint([identity["sub"], payload])
        prior = [row for row in self._rows("SafariAccessAudit") if row.get("RequestKey") == request_key]
        if prior:
            if len(prior) != 1 or prior[0].get("RequestFingerprint") != fingerprint:
                raise AccessError("This access request key belongs to another change.", 409)
            return {**self.snapshot(), "idempotent": True}
        if payload.get("version") != request_fingerprint(before):
            raise AccessError("Access settings changed. Reload before saving.", 409, "ACCESS_SETTINGS_STALE")
        table, row_id = payload.get("table"), payload.get("id")
        if table not in DATA_TABLES or not isinstance(payload.get("fields"), dict):
            raise AccessError("Choose an access table and fields.", 422)
        if row_id is not None and (type(row_id) is not int or row_id <= 0):
            raise AccessError("Choose an existing row.", 422)
        fields = deepcopy(payload["fields"])
        if not fields or set(fields) - set(ACCESS_COLUMNS[table]):
            raise AccessError("Unknown or empty access fields.", 422)
        for name, field_type in ACCESS_COLUMNS[table].items():
            if name not in fields: continue
            if field_type == "Bool" and type(fields[name]) is not bool:
                raise AccessError(f"{name} must be true or false.", 422)
            if field_type in {"ChoiceList", "RefList:Team"}:
                values = choices(fields[name])
                if not isinstance(fields[name], list) or any(type(value) is not (int if field_type.startswith("RefList") else str) for value in values):
                    raise AccessError(f"{name} must contain valid selections.", 422)
                fields[name] = ["L", *values]
            if field_type == "Text" and not isinstance(fields[name], str):
                raise AccessError(f"{name} must be text.", 422)
        if table == "Team":
            if "Email" in fields: fields["Email"] = fields["Email"].strip().lower()
            if "AuthentikUserId" in fields: fields["AuthentikUserId"] = fields["AuthentikUserId"].strip()
        after = deepcopy(before)
        old = next((row for row in after[table] if row["id"] == row_id), None)
        if row_id is not None and not old:
            raise AccessError("This access row no longer exists.", 409)
        if old: old.update(fields)
        else: after[table].append({"id": -1, **fields})
        self.validate(after)
        actions = [["UpdateRecord" if row_id else "AddRecord", table, row_id, fields],
            ["UpdateRecord", "SafariAccessState", before["state"]["id"], {"Version": int(before["state"]["Version"]) + 1}],
            ["AddRecord", "SafariAccessAudit", None, {"ChangedAt": datetime.now(timezone.utc).timestamp(),
                "Actor": access["actor"], "AuthentikUserId": str(identity["sub"]), "Action": table + ":" + str(row_id or "new"),
                "Before": json.dumps(next((row for row in before[table] if row["id"] == row_id), None)),
                "After": json.dumps(fields), "RequestKey": request_key, "RequestFingerprint": fingerprint}]]
        self.client.validate_safari_write_target()
        self.client.apply_user_actions(actions)
        return {**self.snapshot(), "idempotent": False}
