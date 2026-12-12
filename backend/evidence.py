"""Validated observations and findings shared by the local pipeline and its consumers."""

import json
import re
from collections import OrderedDict
from copy import deepcopy
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from uuid import uuid4

from jsonschema import Draft202012Validator

from .claim_reader import ClaimCase, EvidenceFile
from .document_fields import DOCUMENT_CATEGORIES, Field, extract_document_fields, extract_structured_fields
from .estimate import PDF_SCAN_SCALE, PaddleReader, SourceLine, WindowsReader, read_document_lines

CONTRACT = Path(__file__).resolve().parents[1] / "contracts" / "evidence-store.schema.json"
ID_PATTERN = re.compile(r"ev-[a-z0-9-]+")
OCR_CACHE_SIZE = 16
ACCIDENT_REQUIRED_FIELDS = {"reported_accident_date", "reported_circumstances", "reported_claim_amount"}
FAST_SCAN_FIELDS = {
    "accident_declaration": ACCIDENT_REQUIRED_FIELDS | {"reported_policy_id"},
    "repair_estimate": {"repair_estimate_total", "repair_estimate_reference", "repair_estimate_date", "repair_item"},
}
FAST_SCAN_SCALE = 1.5
_ocr_lines: OrderedDict[tuple[str, str, str, str], tuple[list[SourceLine], frozenset[str]]] = OrderedDict()


def new_run(manifest: dict) -> dict:
    return {
        "schema_version": "1.0", "run_id": str(uuid4()),
        "claim_uuid": manifest["claim_uuid"], "claim_id": manifest["claim_id"],
        "created_at": datetime.now(timezone.utc).isoformat(),
        "evidence": [], "evidence_links": [], "issues": [], "document_routes": [],
    }


def observation(run: dict, *, evidence_id: str, field: str, value,
                source_type: str, source_ref: str, summary: str, method: str,
                attachment_id: str | None = None, location: dict | None = None,
                original_text: str | None = None, confidence: float | None = None,
                model_version: str | None = None) -> dict:
    record = {
        "evidence_id": evidence_id, "kind": "observation", "field": field,
        "value": value, "source_type": source_type, "source_ref": source_ref,
        "attachment_id": attachment_id, "location": location or {},
        "original_text": original_text, "summary": summary, "method": method,
        "confidence": confidence, "model_version": model_version,
    }
    run["evidence"].append(record)
    return record


def _issue(run: dict, code: str, attachment_id: str | None = None,
           detail: str | None = None) -> None:
    run["issues"].append({"code": code, "attachment_id": attachment_id, "detail": detail})


def _claim_observations(run: dict, manifest: dict) -> None:
    incident = manifest["incident"]
    declared = manifest.get("estimated_amount_eur")
    facts = (
        ("incident_date", incident.get("date"), "/incident/date"),
        ("incident_type", incident.get("type"), "/incident/type"),
        ("incident_location", incident.get("location"), "/incident/location"),
        ("incident_description", incident.get("description"), "/incident/description"),
        ("declaration_time", manifest.get("declared_at"), "/declared_at"),
        ("reported_by", manifest.get("reported_by"), "/reported_by"),
        ("declared_policy_id", manifest.get("policy_id"), "/policy_id"),
        ("declared_amount", {"amount": declared, "currency": manifest.get("currency")}
         if declared is not None else None, "/estimated_amount_eur"),
    )
    for field, value, pointer in facts:
        if value is not None and value != "":
            observation(run, evidence_id="ev-claim-" + field.replace("_", "-"),
                        field=field, value=value, source_type="claim", source_ref=manifest["claim_id"],
                        location={"json_pointer": pointer}, summary=_statement(field, value), method="parsed_claim")


def _policy_observations(run: dict, case: ClaimCase) -> None:
    policy = case.manifest.get("policy")
    if not policy:
        _issue(run, "catalog_policy_unavailable")
        return
    policy_id = policy["policy_id"]
    for key in ("policy_id", "product", "effective_from", "effective_to", "coverage",
                "deductible_eur", "policyholder", "vehicle"):
        value = policy.get(key)
        if value is None:
            continue
        field = key if key == "policy_id" else "policy_" + key
        if key == "deductible_eur":
            value = {"amount": value, "currency": "EUR"}
        observation(run, evidence_id="ev-catalog-" + key.replace("_", "-"),
                    field=field, value=value, source_type="contract", source_ref=policy_id,
                    location={"json_pointer": "/policy/" + key}, summary=field.replace("_", " ").capitalize(),
                    method="catalog_lookup")
    if not policy.get("effective_from") or not policy.get("effective_to"):
        _issue(run, "catalog_policy_dates_incomplete")
    if not case.policy_contract:
        _issue(run, "catalog_contract_unavailable")
        return
    contract = case.policy_contract
    if contract.metadata["mime_type"] not in {"text/plain", "text/markdown"}:
        _issue(run, "catalog_clause_extraction_unavailable")
        return
    document = contract.data.decode("utf-8-sig").splitlines()
    headings = [(index, match[1], match[2]) for index, line in enumerate(document)
                if (match := re.match(r"^#{1,6}\s+(?:Clause\s+)?([A-Za-z]-[0-9]+)\s*[-–:]\s*(.+)", line))]
    for position, (index, clause, title) in enumerate(headings):
        end = headings[position + 1][0] if position + 1 < len(headings) else len(document)
        excerpt = "\n".join(document[index + 1:end]).strip()
        if excerpt:
            observation(run, evidence_id="ev-catalog-clause-" + clause.lower(), field="policy_clause",
                        value={"clause_id": clause, "title": title, "text": excerpt}, source_type="contract",
                        source_ref=contract.metadata["contract_ref"], location={"line": index + 1, "clause_id": clause},
                        summary=clause + " " + title, method="catalog_contract_text", original_text=excerpt)
    if not headings:
        _issue(run, "catalog_clause_extraction_unavailable")


@lru_cache(maxsize=2)
def get_ocr_reader(engine: str) -> PaddleReader | WindowsReader:
    return WindowsReader() if engine == "windows" else PaddleReader()


def _extract_line_fields(item: EvidenceFile, engine: str, readers: set[str]) -> tuple[list[Field], list[str]]:
    mime_type, category = item.metadata["mime_type"], item.metadata["category"]
    digest = item.metadata.get("sha256")
    key = (digest, mime_type, engine, category) if item.sha256_verified and digest else None
    if key is not None and key in _ocr_lines:
        lines, used_readers = _ocr_lines[key]
        _ocr_lines.move_to_end(key)
        readers.update(used_readers)
        return extract_document_fields(category, lines)

    def get_ocr():
        return get_ocr_reader(engine)

    target = FAST_SCAN_FIELDS.get(category) if mime_type == "application/pdf" and engine == "paddle" else None
    lines = read_document_lines(item, get_ocr, readers=readers, scan_scale=FAST_SCAN_SCALE if target else PDF_SCAN_SCALE)
    fields, issues = extract_document_fields(category, lines)
    if target and "ocr" in readers and (
        issues or not target.issubset(field.name for field in fields)
        or any(field.source.confidence is not None and field.source.confidence < 0.85 for field in fields)
    ):
        readers.clear()
        lines = read_document_lines(item, get_ocr, readers=readers)
        fields, issues = extract_document_fields(category, lines)
    if key is not None and "ocr" in readers and 0 < len(lines) <= 2000:
        _ocr_lines[key] = (lines, frozenset(readers))
        if len(_ocr_lines) > OCR_CACHE_SIZE:
            _ocr_lines.popitem(last=False)
    return fields, issues


def _statement(field: str, value) -> str:
    label = field.replace("_", " ").capitalize()
    if isinstance(value, dict) and "amount" in value:
        if field == "repair_item":
            label = value["description"]
        return f"{label}: {value['amount']:g} {value.get('currency') or '(currency unknown)'}"
    if isinstance(value, (str, int, float)):
        return f"{label}: {value}"
    return label


def extract_case_evidence(case: ClaimCase, *, ocr_engine: str = "paddle") -> dict:
    run = new_run(case.manifest)
    run["issues"].extend(case.retrieval_issues)
    _claim_observations(run, case.manifest)
    _policy_observations(run, case)

    documents = {item.metadata["attachment_id"]: item for item in case.attachments
                 if item.metadata["category"] in DOCUMENT_CATEGORIES}
    declared_uploads = case.manifest.get("attachments") or [item.metadata for item in case.attachments]
    if not any(item["category"] == "repair_estimate" for item in declared_uploads):
        _issue(run, "repair_estimate_missing")
    for upload in declared_uploads:
        attachment_id = upload["attachment_id"]
        category = upload["category"]
        mime_type = upload["mime_type"]
        route = {
            "attachment_id": attachment_id, "business_category": category,
            "mime_type": mime_type, "readers": [], "status": "skipped",
        }
        run["document_routes"].append(route)
        if category == "vehicle_photo":
            route["status"] = "vision_pending"
            route["readers"] = ["vision_handoff"]
            continue
        if category not in DOCUMENT_CATEGORIES:
            continue
        item = documents.get(attachment_id)
        if item is None:
            route["status"] = "retrieval_failed"
            continue
        route["sha256_verified"] = item.sha256_verified
        filename = item.metadata["filename"]
        source_type = ("image" if mime_type.startswith("image/") else "claim"
                       if mime_type == "application/json" else "document")
        readers: set[str] = set()
        try:
            if not item.sha256_verified:
                raise ValueError("Missing original checksum.")
            if mime_type == "application/json":
                readers.add("parsed_document_json")
                body = json.loads(item.data)
                fields = extract_structured_fields(category, body) if isinstance(body, dict) else []
                issues = [] if fields else ["document_fields_unavailable"]
                if category == "repair_estimate" and not any(field.name == "repair_estimate_total" for field in fields):
                    issues.append("repair_estimate_total_unreadable")
            else:
                fields, issues = _extract_line_fields(item, ocr_engine, readers)
            if category == "accident_declaration":
                missing_fields = ACCIDENT_REQUIRED_FIELDS - {field.name for field in fields}
                issues.extend(field + "_unavailable" for field in sorted(missing_fields))
            if ocr_engine == "windows" and any(field.source.method == "windows_ocr" for field in fields):
                issues.append("ocr_confidence_unavailable")
            for issue in dict.fromkeys(issues):
                _issue(run, issue, attachment_id)
            route["status"] = "partial" if fields and issues else "extracted" if fields else "unreadable"
            for index, field in enumerate(fields, start=1):
                source = field.source
                observation(
                    run, evidence_id=f"ev-{field.name.replace('_', '-')}-{attachment_id.lower()}-{index}",
                    field=field.name, value=field.value, source_type=source_type, source_ref=filename,
                    attachment_id=attachment_id, location=deepcopy(source.location), method=source.method,
                    original_text=source.text or None, confidence=source.confidence,
                    model_version=source.model_version, summary=_statement(field.name, field.value),
                )
        except (ImportError, OSError, RuntimeError, ValueError) as error:
            route["status"] = "extraction_failed"
            _issue(run, "document_extraction_failed", attachment_id, type(error).__name__)
        route["readers"] = sorted(
            ("windows_ocr" if ocr_engine == "windows" else "paddleocr") if reader == "ocr" else reader
            for reader in readers
        )
    validate_run(run, {file.metadata["attachment_id"] for file in case.attachments})
    return run


def add_damage_observations(run: dict, case: ClaimCase, detections: list[dict]) -> None:
    photos = {
        item.metadata["attachment_id"]: item for item in case.attachments
        if item.sha256_verified and item.metadata["category"] == "vehicle_photo"
        and item.metadata["mime_type"] in {"image/png", "image/jpeg", "image/webp"}
    }
    for index, detection in enumerate(detections, start=1):
        attachment_id = detection["attachment_id"]
        photo = photos.get(attachment_id)
        if photo is None:
            raise ValueError("A damage detection does not reference a verified vehicle photo.")
        label = detection["label"]
        if not isinstance(label, str) or not label.strip():
            raise ValueError("A damage finding must name its observed damage.")
        observation(
            run, evidence_id=f"ev-vehicle-damage-{attachment_id}-{index}",
            field="vehicle_damage", value={"label": label, "part": detection.get("part")},
            source_type="image", source_ref=photo.metadata["filename"], attachment_id=attachment_id,
            summary=label, method="vehicle_damage_detector", location={"bbox": detection["bbox"]},
            confidence=detection.get("confidence"), model_version=detection.get("model_version"),
        )
    validate_run(run, {item.metadata["attachment_id"] for item in case.attachments})


def validate_run(run: dict, attachment_ids: set[str] | None = None) -> None:
    records = {}
    for item in run["evidence"]:
        identifier = item["evidence_id"]
        if not ID_PATTERN.fullmatch(identifier) or identifier in records:
            raise ValueError(f"Invalid or duplicate evidence ID: {identifier}")
        if item["kind"] not in {"observation", "finding"}:
            raise ValueError(f"Invalid kind for {identifier}")
        if item["source_type"] not in {"claim", "image", "document", "contract", "audio", "check"}:
            raise ValueError(f"Invalid source type for {identifier}")
        if (item["kind"] == "finding") != (item["source_type"] == "check"):
            raise ValueError(f"Record kind does not match source for {identifier}")
        if item["attachment_id"] is not None and attachment_ids is not None:
            if item["attachment_id"] not in attachment_ids:
                raise ValueError(f"Unknown attachment for {identifier}")
        if item["source_type"] in {"image", "document", "audio"} and not item["attachment_id"]:
            raise ValueError(f"Missing attachment for {identifier}")
        score = item["confidence"]
        if score is not None and not 0 <= score <= 1:
            raise ValueError(f"Invalid source confidence for {identifier}")
        if "bbox" in item["location"]:
            x, y, width, height = item["location"]["bbox"]
            if not (0 <= x < 1 and 0 <= y < 1 and width > 0 and height > 0
                    and x + width <= 1.000001 and y + height <= 1.000001):
                raise ValueError(f"Invalid normalized bounding box for {identifier}")
        records[identifier] = item

    pairs = set()
    for link in run["evidence_links"]:
        finding = link["finding_evidence_id"]
        support = link["supporting_evidence_id"]
        pair = (finding, support)
        if (finding == support or pair in pairs or
                records.get(finding, {}).get("kind") != "finding" or
                records.get(support, {}).get("kind") != "observation"):
            raise ValueError(f"Invalid evidence citation: {finding} → {support}")
        pairs.add(pair)
    if {record["evidence_id"] for record in records.values() if record["kind"] == "finding"} - {
        finding for finding, _ in pairs
    }:
        raise ValueError("A finding has no supporting observations.")


@lru_cache(maxsize=1)
def _contract() -> dict:
    return json.loads(CONTRACT.read_text(encoding="utf-8"))


def official_evidence_store(run: dict, *, fraud: dict | None = None, consistency: dict | None = None) -> dict:
    """Validate observed items now and validate the full contract when later results exist."""
    validate_run(run)
    schema = _contract()
    item_validator = Draft202012Validator(schema["properties"]["evidences"]["items"])
    sources = {"claim": "form", "document": "pdf", "image": "image", "contract": "contract",
               "audio": "audio", "check": "form"}
    categories = {route["attachment_id"]: route["business_category"] for route in run.get("document_routes", [])}
    links = {}
    for link in run["evidence_links"]:
        links.setdefault(link["finding_evidence_id"], []).append(link["supporting_evidence_id"])
    items = []
    for record in run["evidence"]:
        confidence = record["confidence"]
        confidence_basis = "model"
        if confidence is None:
            direct = record["method"] in {
                "parsed_claim", "parsed_document_json", "direct_pdf_text", "direct_text",
                "catalog_lookup", "catalog_contract_text",
            }
            confidence, confidence_basis = (1, "direct_source") if direct else (0, "unavailable")
        item = {
            "evidence_id": record["evidence_id"],
            "source_type": sources[record["source_type"]],
            "source_ref": record["source_ref"],
            "claim": record["summary"],
            "confidence": confidence,
            "attributes": {
                key: record[key] for key in (
                    "kind", "field", "value", "source_type", "location", "attachment_id",
                    "method", "model_version", "original_text",
                )
            } | {
                "confidence_available": confidence_basis != "unavailable",
                "confidence_basis": confidence_basis,
                "business_category": categories.get(record["attachment_id"]),
                "supporting_ids": links.get(record["evidence_id"], []),
            },
        }
        item_validator.validate(item)
        items.append(item)
    payload = {
        "claim_id": run["claim_id"], "domain": "auto", "evidences": items,
        "fraud": fraud if fraud is not None else {"status": "pending"},
        "consistency": consistency if consistency is not None else {"status": "pending"},
    }
    if fraud is not None and consistency is not None:
        Draft202012Validator(schema).validate(payload)
    return payload
