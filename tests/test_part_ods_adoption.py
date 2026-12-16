from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.grist_parts import GristPartRegistry
from app.part_definition import GristPartDefinitionService
from app.part_identity import PartIdentityError
from app.part_ods_adoption import PartOdsAdoptionService
from test_part_definition import DefinitionMemoryGrist


class PartOdsAdoptionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.client = DefinitionMemoryGrist()
        self.path = Path(self.temp.name) / "journal.sqlite3"
        self.client.tables["LineMaster"][0]["fields"]["ProcessType"] = "cnc"
        self.client.tables["PartRevisionLine"][0]["fields"]["ProcessType"] = "cnc"
        self.client.tables["LineDetail"][0]["fields"].update(ProcessType="cnc", PlatePart="Cover_[1.2]",
            MaterialDisplayName="Steel", ItemName="", Quantity=.74, QuantityUOM="kg", PartWeightKg=.74,
            EngineeringAttributes={"fieldStatus": {"PartWeightKg": "value", "ToolShopRemarks": "missing"}})
        self.client.tables["PartBaselineFamily"][0]["fields"]["ApplicabilityStatus"] = "not_applicable"
        self.client.tables["PartBaselineFamily"][2]["fields"]["ApplicabilityStatus"] = "applicable"
        self.source = {"path": "Original.ods", "fileId": "file-1", "sourceHash": "version-1.3", "mappingVersion": 4,
            "associationKey": "association", "associationVersion": 1, "mappingPolicyVersion": "policy"}
        self.mapping = {"sourceSheets": {"5. Material Cut List Price": {"status": "ok"}, "Tool Shop Items": {"status": "ok"}, "CNC Cut List": {"status": "ok"}},
            "groups": [{"sheet": "CNC Cut List", "key": "yoke", "description": "Yoke", "reviewed": True,
                "part": {"id": "p-1"}, "rows": [{"row": 32, "lineKey": "source-line-1.3", "reviewed": True,
                    "part": {"id": "p-1"}, "sourceCells": {"product_part_name": "B32"},
                    "fields": {"product_part_name": "Cover_[1.3]", "material_used": "Steel", "qty": "1", "part_weight_kg": ".74", "total_weight_kg": ".74"}}]}]}
        self.restart()

    def restart(self):
        registry = GristPartRegistry(self.client, path=self.path)
        registry._verify_writer = lambda: None
        self.definitions = GristPartDefinitionService(registry)
        self.service = PartOdsAdoptionService(self.definitions)

    def compare(self, key="compare"):
        return self.service.compare("p-1", source=self.source, mapping=self.mapping, actor="operator", request_key=key)

    def payload(self, capture, target="requirement:p-1:1"):
        return {"comparisonKey": capture["comparisonKey"], "fingerprint": capture["fingerprint"], "reason": "CNC geometry changed for grease cup clearance",
            "selections": [{"rowId": capture["rows"][0]["id"], "requirementKey": target}], "removeRequirementKeys": []}

    def adopt(self, payload, key="adopt", current_source=None):
        return self.service.adopt("p-1", payload, actor="operator", request_key=key, current_source=current_source or (lambda: self.source))

    def test_changed_label_requires_match_and_publishes_same_identity_through_approval(self):
        self.client.tables["CostSnapshot"] = [{"id": 9, "fields": {"Total": 1234.56, "CapturedAt": "2026-11-28", "Fingerprint": "frozen"}}]
        self.client.tables["CostSnapshotLine"] = [{"id": 10, "fields": {"Snapshot": 9, "Quantity": 1, "Cost": 1234.56}}]
        frozen = deepcopy({table: self.client.tables[table] for table in ("CostSnapshot", "CostSnapshotLine")})
        original = deepcopy(self.client.tables["LineDetail"])
        capture = self.compare()
        self.assertEqual(capture["rows"][0]["suggestedRequirementKey"], "")
        self.assertEqual(self.client.tables["LineDetail"], original)
        with self.assertRaises(PartIdentityError):
            self.adopt(self.payload(capture, ""))
        saved = self.adopt(self.payload(capture))
        row = saved["content"]["requirements"][0]
        self.assertEqual(row["requirementKey"], "requirement:p-1:1")
        self.assertEqual(row["detail"]["PlatePart"], "Cover_[1.3]")
        self.assertEqual(row["family"], "cnc")
        self.assertAlmostEqual(float(row["detail"]["Quantity"]), .74)
        self.assertEqual(self.definitions.get_definition("p-1")["requirements"][0]["detail"]["PlatePart"], "Cover_[1.2]")
        self.restart()
        self.assertEqual(self.definitions.get_definition("p-1")["draft"]["content"]["requirements"][0]["detail"]["PlatePart"], "Cover_[1.3]")
        cr = self.definitions.submit_change_request("p-1", {"draftKey": saved["draftKey"]}, actor="operator", reason="ODS CNC change", request_key="submit")
        with self.assertRaises(PartIdentityError):
            self.definitions.approve_and_publish(cr["changeRequestKey"], actor="local-development", request_key="wrong-approver")
        published = self.definitions.approve_and_publish(cr["changeRequestKey"], actor="Irshad", request_key="approval")
        self.assertEqual(published["publishedRevisionLabel"], "B")
        current = self.definitions.get_definition("p-1")
        self.assertEqual(current["requirements"][0]["detail"]["PlatePart"], "Cover_[1.3]")
        self.assertEqual(current["requirements"][0]["provenance"]["evidence"]["sourceHash"], "version-1.3")
        self.assertEqual(self.client.tables["LineDetail"][0], original[0])
        self.assertEqual({table: self.client.tables[table] for table in frozen}, frozen)

    def test_stale_source_and_draft_and_pending_approval_are_rejected(self):
        capture = self.compare()
        payload = self.payload(capture)
        with self.assertRaises(PartIdentityError) as error:
            self.adopt(payload, current_source=lambda: {**self.source, "sourceHash": "changed"})
        self.assertEqual(error.exception.code, "PART_ODS_SOURCE_STALE")
        self.assertFalse(self.client.tables["PartDefinitionDraft"])
        content = {**capture["content"], "baseRevisionId": 20, "expectedSaveVersion": 0}
        saved = self.definitions.save_draft("p-1", content, actor="operator", reason="another edit", request_key="other-draft")
        with self.assertRaises(PartIdentityError) as error:
            self.adopt(payload)
        self.assertEqual(error.exception.code, "PART_ODS_DEFINITION_STALE")
        self.definitions.submit_change_request("p-1", {"draftKey": saved["draftKey"]}, actor="operator", reason="pending", request_key="other-cr")
        fresh = self.compare("fresh")
        self.assertTrue(fresh["adoptionBlocked"])
        with self.assertRaises(PartIdentityError) as error:
            self.adopt(self.payload(fresh))
        self.assertEqual(error.exception.code, "PART_ODS_APPROVAL_PENDING")

    def test_original_key_recovers_committed_loss_after_restart_without_source(self):
        capture = self.compare()
        payload = self.payload(capture)
        self.client.lose_after_create_table = "PartDefinitionDraft"
        with self.assertRaises(TimeoutError):
            self.adopt(payload)
        self.restart()
        def offline():
            raise AssertionError("Recovery must not read ODS")
        result = self.adopt(payload, current_source=offline)
        self.assertEqual(result["saveVersion"], 1)
        self.assertEqual(len(self.client.tables["PartDefinitionDraft"]), 1)
        self.assertTrue(self.adopt(payload, current_source=offline)["idempotent"])
        with self.assertRaises(PartIdentityError):
            self.adopt({**payload, "reason": "changed payload"}, current_source=offline)

    def test_existing_draft_values_and_safari_authored_rows_are_preserved(self):
        content = self.compare()["content"]
        content["requirements"][0]["detail"]["ToolShopRemarks"] = "Keep local engineering note"
        saved = self.definitions.save_draft("p-1", {**content, "baseRevisionId": 20, "expectedSaveVersion": 0}, actor="operator", reason="draft note", request_key="note")
        capture = self.compare("with-draft")
        adopted = self.adopt(self.payload(capture))
        self.assertEqual(adopted["saveVersion"], saved["saveVersion"] + 1)
        self.assertEqual(adopted["content"]["requirements"][0]["detail"]["ToolShopRemarks"], "Keep local engineering note")
        self.client.tables["PartRevisionLine"][0]["fields"]["ProvenanceType"] = "safari_authored"
        self.assertEqual(self.compare("authored")["deletionCandidates"], [])

    def test_explicit_additions_removals_and_superseded_retry(self):
        capture = self.compare()
        payload = self.payload(capture, "__add__")
        payload["removeRequirementKeys"] = ["requirement:p-1:1"]
        saved = self.adopt(payload)
        self.assertEqual(len(saved["content"]["requirements"]), 1)
        self.assertNotEqual(saved["content"]["requirements"][0]["requirementKey"], "requirement:p-1:1")
        self.assertEqual(saved["content"]["requirements"][0]["detail"]["PlatePart"], "Cover_[1.3]")
        self.definitions.save_draft("p-1", {**saved["content"], "baseRevisionId": 20, "expectedSaveVersion": 1},
            actor="operator", reason="later draft", request_key="newer-draft")
        with self.assertRaises(PartIdentityError) as error:
            self.adopt(payload)
        self.assertEqual(error.exception.code, "PART_ODS_ADOPTION_SUPERSEDED")

    def test_repeated_unchanged_source_does_not_create_another_engineering_draft(self):
        saved = self.adopt(self.payload(self.compare()))
        capture = self.compare("unchanged")
        with self.assertRaises(PartIdentityError) as error:
            self.adopt(self.payload(capture), key="no-change")
        self.assertEqual(error.exception.code, "PART_ODS_NO_ENGINEERING_CHANGES")
        self.assertEqual(self.definitions.get_definition("p-1")["draft"]["saveVersion"], saved["saveVersion"])

    def test_material_and_process_family_quantities_are_applied_once(self):
        catalog = {"status": "available", "source": "Costing-New", "sourceDocumentId": "qa-source", "records": [{
            "canonicalName": "Steel", "masterMaterialId": 8, "kgPerMeter": "5.8", "sourceDate": "2026-11-24",
            "source": "Costing-New", "sourceDocumentId": "qa-source", "sourceTable": "MasterMaterial", "sourceField": "KGsPerMeter",
            "factorUnit": "kg/m", "factorStatus": "available"}]}
        self.definitions.material_weight_catalog_provider = lambda: catalog
        self.mapping["groups"] = []
        for family, sheet in (("mcl", "5. Material Cut List Price"), ("toolshop", "Tool Shop Items")):
            for cut, qty in (("75", "2"), (None, "3")) if family == "toolshop" else (("75", "2"),):
                fields = {"product_part_name": family + str(cut), "item_name": family + str(cut), "material_to_cut": "Steel", "qty": qty}
                if cut: fields["dimension_to_cut_mm"] = cut
                self.mapping["groups"].append({"key": family + str(cut), "sheet": sheet, "description": fields["item_name"], "reviewed": True,
                    "part": {"id": "p-1"}, "rows": [{"row": len(self.mapping["groups"]) + 10, "lineKey": family + str(cut), "reviewed": True,
                        "part": {"id": "p-1"}, "fields": fields}]})
        capture = self.compare()
        payload = self.payload(capture, "__add__")
        payload["selections"] = [{"rowId": row["id"], "requirementKey": "__add__"} for row in capture["rows"]]
        saved = self.adopt(payload)
        added = [row for row in saved["content"]["requirements"] if row["family"] != "cnc"]
        self.assertEqual(len(added), 3)
        for row in added:
            if row["detail"].get("DimensionMM"):
                self.assertAlmostEqual(float(row["detail"]["Quantity"]), .435)
                self.assertEqual(float(row["quantity"]), 2)
            else:
                self.assertEqual(float(row["detail"]["Quantity"]), 1)
                self.assertEqual(float(row["quantity"]), 3)
                self.assertEqual(row["detail"]["QuantityUOM"], "Nos")

    def test_ambiguous_duplicate_rows_are_not_matched_by_position_and_cannot_share_target(self):
        row = self.mapping["groups"][0]["rows"][0]
        self.mapping["groups"][0]["rows"].append({**deepcopy(row), "row": 33, "lineKey": "duplicate"})
        capture = self.compare()
        self.assertTrue(all(not row["suggestedRequirementKey"] for row in capture["rows"]))
        payload = self.payload(capture)
        payload["selections"].append({"rowId": capture["rows"][1]["id"], "requirementKey": "requirement:p-1:1"})
        with self.assertRaises(PartIdentityError):
            self.adopt(payload)

    def test_incomplete_or_other_workbook_cannot_remove_requirements(self):
        self.mapping["sourceSheets"]["CNC Cut List"]["status"] = "missing"
        capture = self.compare()
        self.assertFalse(capture["deletionCandidates"])
        payload = self.payload(capture)
        payload.update(selections=[], removeRequirementKeys=["requirement:p-1:1"])
        with self.assertRaises(PartIdentityError):
            self.adopt(payload)
        self.source["path"] = "Another.ods"
        self.mapping["sourceSheets"]["CNC Cut List"]["status"] = "ok"
        self.assertFalse(self.compare("other-file")["deletionCandidates"])

    def test_real_ods_normal_mapping_and_baseline_to_adopted_revision(self):
        from collections import OrderedDict
        from pyexcel_ods3 import save_data
        from app import web
        from app.repository import sha256_file
        from app.part_mapping import MemoryPartStore, PartRegistryMappingStore, mapping_detail, save_mapping, MAPPING_POLICY_VERSION
        from app.part_baseline import PartBaselineService
        from test_grist_parts_recovery import MemoryGrist
        from starlette.requests import Request

        workbook = Path(self.temp.name) / "Fresh.ods"
        def write_source(version):
            save_data(str(workbook), OrderedDict([
                ("5. Material Cut List Price", [[]] * 7 + [["Machine Piece Description", "Material to Cut", "Qty", "In Use"]]),
                ("Tool Shop Items", [[]] * 8 + [["Machine Piece Description", "Material", "Qty", "In Use"]]),
                ("CNC Cut List", [[]] * 7 + [["Part Category", "Plate Part to Cut", "Material used", "Per Part Weight (Kg)", "Qty Of Part Used", "Total Weight (Kgs)", "In Use"],
                    ["Yoke", f"Cover_[{version}]", "Steel", .74, 1, .74, "Yes"]]),
            ]))
        client = MemoryGrist()
        registry = GristPartRegistry(client, path=Path(self.temp.name) / "fresh.sqlite3")
        registry._verify_writer = lambda: None
        registry.mapping_evidence_schema_available = lambda: True
        part = registry.create_part(scope_type="product", target_id="17", target_label="Safari 1000",
            description="Cover", variant="Standard", expected_name="S1K — Cover — Standard", actor="operator",
            reason="Fresh normal baseline", request_key="fresh-part", revision_assertion="A")["part"]
        store = PartRegistryMappingStore(MemoryPartStore(), registry)
        association = SimpleNamespace(id="fresh-association", version=1)
        def current_mapping():
            digest = sha256_file(workbook)
            groups = web._cached_part_groups(str(workbook), digest, MAPPING_POLICY_VERSION)
            before = mapping_detail(store, file_id="fresh", source_hash=digest, association=association, groups=groups)
            save_mapping(store, file_id="fresh", source_hash=digest, association=association, groups=groups,
                decisions={group["key"]: part["id"] for group in groups}, group_reasons={group["key"]: "Genuine CNC source update" for group in groups},
                expected_hash=digest, expected_version=before["version"], expected_association=association.id,
                expected_association_version=1, actor="operator", request_key="mapping:" + digest)
            return digest, groups, mapping_detail(store, file_id="fresh", source_hash=digest, association=association, groups=groups)
        write_source("1.2")
        digest, groups, mapped = current_mapping()
        baseline = PartBaselineService(registry)
        baseline.establish(part_id=part["id"], file_id="fresh", workbook_name=workbook.name,
            workbook_path=str(workbook), source_hash=digest, association=association, groups=groups, mapping_store=store,
            source_families={family: {"status": "applicable" if family == "cnc" else "not_applicable", "confirmedComplete": True} for family in ("mcl", "toolshop", "cnc")},
            actor="operator", reason="Initial CNC baseline", request_key="fresh-baseline", expected_hash=digest,
            expected_association=association.id, expected_association_version=1, expected_mapping_version=mapped["version"])
        definitions = GristPartDefinitionService(registry)
        original = definitions.get_definition(part["id"])
        self.assertEqual(original["requirements"][0]["detail"]["PlatePart"], "Cover_[1.2]")
        write_source("1.3")
        digest, groups, mapped = current_mapping()
        request = Request({"type": "http", "headers": [(b"x-authentik-username", b"operator")]})
        repository = SimpleNamespace(part_store=store)
        with patch.object(web, "_part_definition_service", return_value=definitions), patch.object(web, "_part_context", return_value=(repository, "fresh", association, digest, groups)), patch.object(web, "_part_mapping_store", return_value=store):
            capture = web.compare_part_definition_ods(part["id"], request, {"path": str(workbook)}, "fresh-comparison")
            payload = self.payload(capture, original["requirements"][0]["requirementKey"])
            saved = web.adopt_part_definition_ods(part["id"], request, payload, "fresh-adoption")
        with patch.object(web, "_part_definition_service", return_value=definitions), patch.object(web, "_part_ods_source", side_effect=AssertionError("ODS offline")):
            self.assertEqual(web.compare_part_definition_ods(part["id"], request, {"path": str(workbook)}, "fresh-comparison")["fingerprint"], capture["fingerprint"])
            self.assertTrue(web.adopt_part_definition_ods(part["id"], request, payload, "fresh-adoption")["idempotent"])
        self.assertEqual(saved["content"]["requirements"][0]["detail"]["PlatePart"], "Cover_[1.3]")
        self.assertEqual(definitions.get_definition(part["id"])["revisionLabel"], "A")
        cr = definitions.submit_change_request(part["id"], {"draftKey": saved["draftKey"]}, actor="operator", reason="Genuine source geometry change", request_key="fresh-cr")
        published = definitions.approve_and_publish(cr["changeRequestKey"], actor="Irshad", request_key="fresh-approval")
        self.assertEqual(published["publishedRevisionLabel"], "B")
        self.assertEqual(definitions.get_definition(part["id"])["requirements"][0]["requirementKey"], original["requirements"][0]["requirementKey"])


if __name__ == "__main__":
    unittest.main()
