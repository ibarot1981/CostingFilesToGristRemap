"""Preview/apply additive Safari Team access setup to one exact Grist target."""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from dotenv import load_dotenv
from app.authorization import ACCESS_COLUMNS, PERMISSIONS, GristAuthorization
from app.grist import GristClient
from app.grist_admin import GristAdminClient
from app.grist_parts import GristPartRegistry
from app.part_identity import request_fingerprint


def setup(client, registry, *, issuer, user_id, email, name, request_key, apply=False, backup_dir=None):
    client.validate_safari_write_target()
    registry._verify_writer()
    admin = GristAdminClient(client.api_key, client.base_url)
    existing = {str(row["id"]) for row in admin.list_tables(client.doc_id, include_columns=False)}
    plans = []
    for table, fields in ACCESS_COLUMNS.items():
        if table not in existing:
            plans.append({"create": table, "columns": [{"id": key, "type": kind} for key, kind in fields.items()]})
        else:
            columns = {row["id"]: row.get("fields", {}) for row in admin.list_columns(client.doc_id, table)}
            if any(key in columns and columns[key].get("type") != kind for key, kind in fields.items()):
                raise RuntimeError(f"Existing {table} columns conflict with the reviewed access schema")
            missing = [{"id": key, "type": kind} for key, kind in fields.items() if key not in columns]
            if missing: plans.append({"add": table, "columns": missing})
    columns = {row["id"] for row in admin.list_columns(client.doc_id, "PartEngineeringChangeRequest")}
    extra = [{"id": key, "type": kind} for key, kind in {"SubmittedByAuthentikId":"Text", "ApprovedByAuthentikId":"Text", "AuthorizationEvidence":"Any"}.items() if key not in columns]
    if extra: plans.append({"add": "PartEngineeringChangeRequest", "columns": extra})
    fingerprint = request_fingerprint([client.doc_id, issuer, str(user_id), email.strip().lower(), name])
    if not apply:
        return {"documentId": client.doc_id, "schemaPlan": plans, "adminName": name, "adminAuthentikId": str(user_id), "issuer": issuer,
            "defaultRoles": ["Admin", "Engineer", "Approver", "Viewer"], "approval": "single approval; initial Admin/Approver; submitter approval allowed", "writes": False}
    if not backup_dir: raise RuntimeError("An explicit backup directory is required before access setup")
    target = Path(backup_dir)
    target.mkdir(parents=True, exist_ok=True)
    backup = target / (client.doc_id + "-before-access.grist")
    if not backup.exists(): backup.write_bytes(client.download_document_backup())
    with sqlite3.connect(backup) as db:
        if db.execute("pragma integrity_check").fetchone()[0] != "ok": raise RuntimeError("Native backup integrity failed")
    native = {"path": str(backup), "sha256": hashlib.sha256(backup.read_bytes()).hexdigest(), "integrity": "ok"}
    for plan in plans:
        client.validate_safari_write_target()
        if "create" in plan: admin.create_table(client.doc_id, {"id": plan["create"], "columns": plan["columns"]})
        else: admin.add_columns(client.doc_id, plan["add"], plan["columns"])
    store = GristAuthorization(registry, issuer)
    with registry.lock:
        audits = store._rows("SafariAccessAudit")
        prior = [row for row in audits if row.get("RequestKey") == request_key]
        if prior:
            if len(prior) != 1 or prior[0].get("RequestFingerprint") != fingerprint: raise RuntimeError("Original access setup request differs")
            return {"configured": True, "idempotent": True, "backup": native, "snapshot": store.snapshot()}
        data = {table: store._rows(table) for table in (*ACCESS_COLUMNS,)}
        if any(data.values()): raise RuntimeError("Access tables already contain data; use the app to maintain permissions, never rerun initial setup")
        role_grants = {"Admin": list(PERMISSIONS), "Engineer": ["app.read", "mapping.write", "parts.write", "engineering.submit"],
            "Approver": ["app.read", "engineering.approve"], "Viewer": ["app.read"]}
        actions = []
        def add(table, fields): actions.append(["AddRecord", table, None, fields])
        add("Team", {"Name": name, "Username": name, "Email": email.strip().lower(), "AuthentikUserId": str(user_id), "Role": ["L", "Admin", "Approver"], "Active": True})
        for role, grants in role_grants.items():
            add("SafariRoles", {"RoleKey": role, "Name": role, "Enabled": True})
            for permission in grants: add("SafariRolePermissions", {"RoleKey": role, "Permission": permission, "Allowed": True})
        add("SafariApprovalPolicy", {"PolicyKey": "engineering_change", "ApproverRoles": ["L", "Admin", "Approver"], "ApproverUsers": ["L"], "AllowSubmitterApproval": True, "Enabled": True})
        add("SafariAccessState", {"StateKey": "global", "Version": 1})
        resources = client.fetch_table_records_with_ids("_grist_ACLResources")
        rules = client.fetch_table_records_with_ids("_grist_ACLRules")
        resource_id = max([row["id"] for row in resources] or [0])
        for table in ACCESS_COLUMNS:
            existing_resource = next((row for row in resources if row["fields"].get("tableId") == table and row["fields"].get("colIds") == "*"), None)
            if existing_resource: rid = existing_resource["id"]
            else:
                resource_id += 1; rid = resource_id
                actions.append(["AddRecord", "_grist_ACLResources", rid, {"tableId": table, "colIds": "*"}])
            position = min([row["fields"].get("rulePos", 0) for row in rules if row["fields"].get("resource") == rid] or [0]) - 1
            add("_grist_ACLRules", {"resource": rid, "aclFormula": "user.Access != OWNER",
                "aclFormulaParsed": json.dumps(["NotEq", ["Attr", ["Name", "user"], "Access"], ["Name", "OWNER"]]), "permissionsText": "-CRUD", "rulePos": position})
        add("SafariAccessAudit", {"ChangedAt": datetime.now(timezone.utc).timestamp(), "Actor": name, "AuthentikUserId": str(user_id),
            "Action": "initial-access-setup", "Before": "{}", "After": json.dumps({"issuer": issuer, "adminSubject": str(user_id), "roles": list(role_grants)}),
            "RequestKey": request_key, "RequestFingerprint": fingerprint})
        client.validate_safari_write_target()
        client.apply_user_actions(actions)
        snapshot = store.read()
        store.validate(snapshot)
        access = store.resolve({"issuer": issuer, "sub": str(user_id), "email": email}, snapshot)
        if "access.manage" not in access["permissions"]: raise RuntimeError("Initial Admin readback failed")
        return {"configured": True, "idempotent": False, "backup": native, "schemaPlanApplied": plans, "snapshot": store.snapshot()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--doc-id", required=True)
    parser.add_argument("--workspace-id", required=True)
    parser.add_argument("--issuer", required=True)
    parser.add_argument("--admin-authentik-id", required=True)
    parser.add_argument("--admin-email", required=True)
    parser.add_argument("--admin-name", default="Irshad")
    parser.add_argument("--coordinator", type=Path, required=True)
    parser.add_argument("--backup-dir", type=Path)
    parser.add_argument("--qa-label")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    load_dotenv(args.env_file)
    if args.doc_id == os.getenv("GRIST_DOC_ID"): raise SystemExit("Refusing legacy document")
    os.environ.update(SAFARI_MANUFACTURING_GRIST_DOC_ID=args.doc_id, SAFARI_MANUFACTURING_GRIST_WORKSPACE_ID=args.workspace_id)
    if args.qa_label:
        if args.doc_id == "bAPdkEDn7brbqTrfVsRmXZ": raise SystemExit("Production cannot be a QA target")
        os.environ.update(SAFARI_QA_TARGET_DOC_ID=args.doc_id, SAFARI_QA_TARGET_WORKSPACE_ID=args.workspace_id, SAFARI_QA_TARGET_LABEL=args.qa_label)
    client = GristClient.from_safari_environment()
    registry = GristPartRegistry(client, path=args.coordinator)
    result = setup(client, registry, issuer=args.issuer, user_id=args.admin_authentik_id, email=args.admin_email, name=args.admin_name,
        request_key="safari-initial-access-20261216", apply=args.apply, backup_dir=args.backup_dir)
    print(json.dumps(result, indent=2))


if __name__ == "__main__": main()
