"""Explicit ODS comparison and adoption into the existing engineering draft.

Comparison captures and original-key adoption plans live in the Grist request
journal. Neither comparison nor adoption changes accepted engineering rows.
"""
from copy import deepcopy
import json

from app.domain import utc_now
from app.grist_parts import _serialized
from app.part_baseline import PartBaselineService, _family_review_rows, _requirements_for_part
from app.part_definition import _fields, _json_cell
from app.part_identity import PartIdentityError, request_fingerprint


def _plain(value):
    return json.loads(json.dumps(value, default=str))


def _content(definition):
    return deepcopy(_draft(definition).get("content") or {
        key: definition[key] for key in ("applicability", "requirements", "components", "purchases", "finalizeOnPublication")})


def _draft(definition):
    draft = definition.get("draft") or {}
    return draft if not draft.get("stale") else {}


def _label(item):
    detail = item.get("detail") or {}
    return str(detail.get("PlatePart") or detail.get("ItemName") or item.get("sourcePartName") or "Requirement")


class PartOdsAdoptionService:
    def __init__(self, definitions):
        self.definitions = definitions
        self.registry = definitions.registry

    def _capture(self, key, part_id):
        row = self.definitions._find("PartRegistryRequest", "RequestKey", key)
        if (not row or _fields(row).get("RequestType") != "part_ods_comparison"
                or _fields(row).get("EntityUUID") != part_id):
            raise PartIdentityError("PART_ODS_COMPARISON_NOT_FOUND", "The saved ODS comparison does not belong to this Part.")
        capture = self.definitions._request_result(row)
        if not capture:
            raise PartIdentityError("PART_ODS_COMPARISON_INCOMPLETE", "Retry the original comparison before adopting changes.")
        return capture

    @_serialized
    def compare(self, part_id, *, source, mapping, actor, request_key):
        self.registry._verify_writer()
        self.definitions._require_publication_schema()
        if not actor.strip() or not request_key.strip():
            raise PartIdentityError("PART_ODS_INPUT_REQUIRED", "An actor and original request key are required.")
        with self.registry.read_scope():
            definition = self.definitions.get_definition(part_id, actor=actor)
        content = _content(definition)
        fp = request_fingerprint([part_id, source, definition["revisionId"], content, actor])
        request = self.registry._begin_request(request_key, "part_ods_comparison", fp, part_id)
        previous = self.definitions._request_result(request)
        if previous:
            return previous
        incoming = _requirements_for_part(mapping, part_id)
        baseline = PartBaselineService(self.registry,
            material_weight_catalog_provider=self.definitions.material_weight_catalog_provider)
        with self.registry.read_scope():
            normalized = baseline._normalize_baseline_materials(incoming)
        families = _family_review_rows(mapping, part_id)
        current = content["requirements"]
        rows = []
        for item in incoming:
            family, fields = item["family"], item["rawFields"]
            source_id = request_fingerprint([item["sheet"], item["row"], item.get("mappingLineKey")])
            label = item["platePart"] if family == "cnc" else item["itemName"] or item["description"]
            exact = [old for old in current if old["family"] == family and _label(old).strip().casefold() == str(label).strip().casefold()]
            # Suggest only a unique exact label. All changed-label correspondence
            # requires an explicit user choice; row number is provenance only.
            target = exact[0]["requirementKey"] if len(exact) == 1 else ""
            rows.append({"id": source_id, "family": family, "label": label, "sourceRow": item["row"],
                "sheet": item["sheet"], "suggestedRequirementKey": target,
                "quantity": str(item["quantity"]) if item["quantity"] is not None else None,
                "material": item["material"], "partWeightKg": fields.get("part_weight_kg"),
                "cutLength": item["dimension"], "cutUnit": item["physical"].get("dimension_uom"),
                "raw": _plain({key: value for key, value in item.items() if key != "group"})})
        deletion_candidates = []
        for old in current:
            family = families.get(old["family"], {})
            provenance = old.get("provenance") or {}
            evidence = provenance.get("evidence") or {}
            source_path = evidence.get("workbookPath") or definition.get("source", {}).get("workbookPath")
            same_path = str(source_path or "").replace("\\", "/").casefold() == str(source["path"]).replace("\\", "/").casefold()
            complete = (family.get("sourceEvidenceStatus") == "ok" and not family.get("unmappedLineCount")
                and not family.get("pendingDeletedLineCount"))
            # Absence is not deletion for Safari-authored rows, another source,
            # missing sheets, or incomplete mappings. Removal is always opt-in.
            if (same_path and complete and provenance.get("type") in {"ods_baseline", "ods_adopted"}
                    and not any(row["suggestedRequirementKey"] == old["requirementKey"] for row in rows)):
                deletion_candidates.append(old["requirementKey"])
        result = {"comparisonKey": request_key, "partId": part_id,
            "baseRevisionId": definition["revisionId"], "revisionLabel": definition["revisionLabel"],
            "expectedSaveVersion": _draft(definition).get("saveVersion", 0),
            "draftKey": _draft(definition).get("draftKey"),
            "source": deepcopy(source), "observedAt": utc_now(), "comparedBy": actor, "content": content,
            "rows": rows, "deletionCandidates": deletion_candidates,
            "warnings": [f"{value['sheet']}: source or mapping evidence is incomplete; absent rows cannot be removed."
                for value in families.values() if value.get("sourceEvidenceStatus") != "ok"
                or value.get("unmappedLineCount") or value.get("pendingDeletedLineCount")],
            "materialExceptions": normalized["exceptions"],
            "adoptionBlocked": bool(definition.get("pendingChangeRequests"))}
        result["fingerprint"] = request_fingerprint(result)
        self.registry._complete_request(request, result)
        return result

    def _apply_row(self, old, row, source, comparison_key):
        raw, family = row["raw"], row["family"]
        fields = raw["rawFields"]
        item = deepcopy(old) if old else {"requirementKey": "ods-requirement:" + request_fingerprint([comparison_key, row["id"]]),
            "family": family, "processType": raw["processType"], "identityStatus": "safari_authored", "detail": {}}
        detail = item["detail"]
        attributes = _json_cell(detail.get("EngineeringAttributes")) or {}
        field_status = deepcopy(item.get("fieldStatus") or {})
        mappings = {"product_part_name": "PlatePart"} if family == "cnc" else {"item_name": "ItemName"}
        mappings.update({"part_weight_kg": "PartWeightKg", "length": "Length", "width": "Width", "thickness": "Thickness",
            "item_code": "ItemCode", "optional_item_group_1": "OptionGroup", "part_category": "PartCategory",
            "total_weight_kg": "WeightKg", "total_grams": "WeightGrams", "toolshop_remarks": "ToolShopRemarks"})
        for name, dest in mappings.items():
            if name in fields:
                detail[dest] = fields[name]
                field_status[dest] = "blank" if fields[name] in (None, "") else "value"
        material_label = str(raw.get("material") or "")
        if any(name in fields for name in ("material_to_cut", "material_used")):
            old_labels = [detail.get("MaterialDisplayName"), (attributes.get("baselineMaterialResolution") or {}).get("sourceLabel")]
            prior_fields = (attributes.get("odsAdoption") or {}).get("sourceFields") or {}
            old_labels.extend(prior_fields.get(name) for name in ("material_to_cut", "material_used"))
            same_material = old and (raw.get("resolvedMaterialId") == detail.get("Material") and detail.get("Material") is not None
                or any(str(old_label or "").strip().casefold() == material_label.strip().casefold() for old_label in old_labels))
            if not same_material:
                detail["Material"] = raw.get("resolvedMaterialId")
                detail["MaterialDisplayName"] = material_label
        if any(name in fields for name in ("dimension_to_cut_mm", "dimension_to_cut_inches")):
            dimension_text = raw.get("dimension")
            dimension_unit = raw["physical"].get("dimension_uom")
            if raw.get("dimensionMM") is not None and dimension_text and dimension_unit:
                dimension_text = f"{dimension_text} {dimension_unit}"
            detail.update(DimensionMM=raw.get("dimensionMM"), DimensionInches=fields.get("dimension_to_cut_inches"),
                DimensionText=dimension_text, DimensionUOM=dimension_unit)
        item.update(quantity=row["quantity"], quantityExact=row["quantity"], uom="Nos")
        # Keep eligible TS process basis; normalized per-piece material mass is
        # derived again by the existing trusted definition normalizer.
        if not old:
            detail.update(Quantity=raw.get("normalizedRateQuantity"), QuantityUOM=raw.get("normalizedRateUnit") or "Nos")
        if family == "mcl":
            item["materialConsumptionResolution"] = "mcl_kg_per_piece"
        attributes["fieldStatus"] = field_status
        evidence = {"comparisonKey": comparison_key, "sourceHash": source["sourceHash"], "workbookPath": source["path"],
            "fileId": source["fileId"], "sourceRow": row["sourceRow"], "sheet": row["sheet"],
            "mappingVersion": source["mappingVersion"], "sourceFields": fields,
            "sourceCells": raw["source"].get("sourceCells") or {}}
        attributes["odsAdoption"] = evidence
        detail["EngineeringAttributes"] = attributes
        item["fieldStatus"] = field_status
        item["provenance"] = {"type": "ods_adopted", "evidence": evidence}
        return item

    @_serialized
    def adopt(self, part_id, payload, *, actor, request_key, current_source):
        self.registry._verify_writer()
        self.definitions._require_publication_schema()
        if not request_key.strip() or not actor.strip() or not str(payload.get("reason") or "").strip():
            raise PartIdentityError("PART_ODS_INPUT_REQUIRED", "A reason, actor and original request key are required.")
        fp = request_fingerprint([part_id, payload, actor])
        existing = self.definitions._find("PartRegistryRequest", "RequestKey", request_key)
        plan = None
        if existing:
            if _fields(existing).get("RequestType") != "part_ods_adoption" or _fields(existing).get("RequestFingerprint") != fp:
                raise PartIdentityError("PART_REQUEST_CONFLICT", "Retry the original adoption with its unchanged selections and reason.")
            stored_value = _fields(existing).get("Result")
            stored = json.loads(stored_value) if isinstance(stored_value, str) and stored_value else (stored_value or {})
            if stored.get("status") == "saved":
                saved_draft = self.definitions._find("PartDefinitionDraft", "DraftKey", stored.get("draftKey") or "")
                if saved_draft and int(_fields(saved_draft).get("SaveVersion") or 0) > int(stored.get("saveVersion") or 0):
                    raise PartIdentityError("PART_ODS_ADOPTION_SUPERSEDED", "A newer draft superseded this completed adoption. Reload the current definition; the original adoption remains in history.")
                return {**stored, "idempotent": True}
            plan = stored.get("plan")
        if not plan:
            capture = self._capture(str(payload.get("comparisonKey") or ""), part_id)
            if payload.get("fingerprint") != capture["fingerprint"]:
                raise PartIdentityError("PART_ODS_COMPARISON_STALE", "Reload the saved comparison before adoption.")
            with self.registry.read_scope():
                definition = self.definitions.get_definition(part_id, actor=actor)
            if definition.get("pendingChangeRequests"):
                raise PartIdentityError("PART_ODS_APPROVAL_PENDING", "Resolve the submitted Change Request before adopting another engineering draft.")
            if (definition["revisionId"] != capture["baseRevisionId"]
                    or _draft(definition).get("saveVersion", 0) != capture["expectedSaveVersion"]
                    or request_fingerprint(_content(definition)) != request_fingerprint(capture["content"])):
                raise PartIdentityError("PART_ODS_DEFINITION_STALE", "The accepted Part or draft changed. Compare again; existing edits are retained.")
            selections = payload.get("selections")
            removals = payload.get("removeRequirementKeys", [])
            if not isinstance(selections, list) or not isinstance(removals, list) or (not selections and not removals):
                raise PartIdentityError("PART_ODS_SELECTION_REQUIRED", "Select ODS changes to adopt or explicitly select a source removal.")
            content = deepcopy(capture["content"])
            requirements = content["requirements"]
            old_by_key = {item["requirementKey"]: item for item in requirements}
            rows = {item["id"]: item for item in capture["rows"]}
            used_rows, used_targets = set(), set()
            for selection in selections:
                row = rows.get(selection.get("rowId")) if isinstance(selection, dict) else None
                target = str(selection.get("requirementKey") or "") if isinstance(selection, dict) else ""
                if not row or row["id"] in used_rows or target in used_targets:
                    raise PartIdentityError("PART_ODS_SELECTION_INVALID", "Select each source row and target requirement at most once.")
                old = old_by_key.get(target)
                if target != "__add__" and (not old or old["family"] != row["family"]):
                    raise PartIdentityError("PART_ODS_MATCH_REQUIRED", "Choose the existing requirement replaced by this ODS row, or explicitly add a new requirement.")
                used_rows.add(row["id"])
                if old:
                    used_targets.add(target)
                item = self._apply_row(old, row, capture["source"], capture["comparisonKey"])
                if old:
                    requirements[requirements.index(old)] = item
                else:
                    requirements.append(item)
                content["applicability"][row["family"]] = {"applicable": True, "status": "applicable"}
            if len(set(removals)) != len(removals) or any(key not in capture["deletionCandidates"] or key in used_targets for key in removals):
                raise PartIdentityError("PART_ODS_REMOVAL_UNSAFE", "Only explicitly reviewed absent source requirements can be removed; a replacement cannot also be removed.")
            content["requirements"] = [item for item in requirements if item["requirementKey"] not in removals]
            plan = {**content, "baseRevisionId": capture["baseRevisionId"], "expectedSaveVersion": capture["expectedSaveVersion"],
                "draftKey": capture.get("draftKey")}
            with self.registry.read_scope():
                normalized_content = self.definitions._normalize_content(part_id, capture["baseRevisionId"], plan, request_key + ":draft")
                if not self.definitions._definition_changes(capture["content"], normalized_content):
                    raise PartIdentityError("PART_ODS_NO_ENGINEERING_CHANGES", "The selected ODS rows already match the saved engineering requirements. No new engineering draft is needed.")
            if current_source() != capture["source"]:
                raise PartIdentityError("PART_ODS_SOURCE_STALE", "The workbook, association or mapping changed. Compare the latest source again.")
            existing = existing or self.registry._begin_request(request_key, "part_ods_adoption", fp, part_id)
            # Persist the exact authored payload BEFORE draft save. An uncertain
            # save resumes this original payload without re-reading mutable ODS.
            self.registry.client.update_table_records("PartRegistryRequest", [{"id": existing["id"], "fields": {
                "Result": json.dumps({"plan": plan}, default=str, sort_keys=True)}}])
        try:
            result = self.definitions._save_draft_in_scope(part_id, plan, actor=actor,
                reason=str(payload["reason"]), request_key=request_key + ":draft")
        except PartIdentityError as exc:
            if exc.code in {"PART_DEFINITION_DRAFT_STALE", "PART_DEFINITION_DRAFT_REPLAY_SUPERSEDED", "PART_DEFINITION_STALE_BASE"}:
                raise PartIdentityError("PART_ODS_ADOPTION_SUPERSEDED", "The accepted Part or draft advanced while this adoption was pending. Its captured changes remain in history. Compare again against the current definition.") from exc
            raise
        result = {**result, "comparisonKey": payload["comparisonKey"], "adoptedBy": actor,
            "reason": str(payload["reason"]), "reviewedSelections": payload.get("selections", []),
            "reviewedRemovals": payload.get("removeRequirementKeys", [])}
        self.registry._complete_request(existing, result)
        return result
