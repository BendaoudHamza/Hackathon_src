"""Read and verify claims before passing evidence to investigation processors."""

import hashlib
import json
import re
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path, PurePosixPath
from uuid import UUID
from xml.etree import ElementTree
from zipfile import ZipFile

from .supabase_client import SupabaseClient, SupabaseError, SupabaseWorker

MAX_FILE_BYTES = 20 * 1024 * 1024
RASTER_TYPES = {"image/jpeg", "image/png", "image/webp"}
MIME_BY_EXTENSION = {
    "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
    "webp": "image/webp", "svg": "image/svg+xml", "pdf": "application/pdf",
    "txt": "text/plain", "json": "application/json", "md": "text/markdown",
}
CATEGORIES = {
    "vehicle_photo", "repair_estimate", "accident_declaration",
    "supporting_document", "policy_document",
}


class ClaimError(ValueError):
    """The case or one of its files could not be retrieved or verified."""


@dataclass(frozen=True)
class EvidenceFile:
    metadata: dict
    data: bytes
    sha256_verified: bool


@dataclass(frozen=True)
class ClaimCase:
    manifest: dict
    attachments: tuple[EvidenceFile, ...]
    policy_contract: EvidenceFile | None
    retrieval_issues: tuple[dict, ...] = ()


def _verify_file(metadata: dict, data: bytes) -> EvidenceFile:
    filename = metadata["filename"]
    size = metadata["file_size"]
    if type(size) is not int or not 0 < size <= MAX_FILE_BYTES or len(data) != size:
        raise ClaimError(f"File size mismatch for {filename}.")
    expected_hash = metadata["sha256"]
    if expected_hash is not None and hashlib.sha256(data).hexdigest() != expected_hash:
        raise ClaimError(f"SHA-256 mismatch for {filename}.")
    if "category" in metadata and metadata["category"] not in CATEGORIES:
        raise ClaimError(f"Unrecognized evidence category for {filename}.")
    extension = metadata.get("file_extension") or PurePosixPath(filename).suffix.lstrip(".")
    expected_type = metadata["mime_type"]
    if MIME_BY_EXTENSION.get(extension.lower()) != expected_type or _detect_type(data, expected_type) != expected_type:
        raise ClaimError(f"File content does not match the detected format for {filename}.")
    return EvidenceFile(metadata, data, expected_hash is not None)


def _detect_type(data: bytes, expected_type: str) -> str | None:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    try:
        document = data.decode("utf-8-sig")
        if "\0" in document:
            return None
        if expected_type == "application/json":
            json.loads(document)
            return expected_type
        if expected_type == "image/svg+xml":
            root = ElementTree.fromstring(document)
            return expected_type if root.tag == "{http://www.w3.org/2000/svg}svg" else None
        if re.match(r"\s*(?:<!doctype\s+html|<html\b|<script\b)", document, re.IGNORECASE):
            return None
        if expected_type in {"text/plain", "text/markdown"}:
            return expected_type
    except (UnicodeError, ValueError, RecursionError, ElementTree.ParseError):
        return None
    return None


def route_evidence(evidence: EvidenceFile) -> dict:
    """Choose a processor for an already verified file without running a model."""
    mime_type = evidence.metadata["mime_type"]
    category = evidence.metadata["category"]
    if not evidence.sha256_verified:
        return {"route": "manual_review", "reason": "No original SHA-256 checksum was recorded."}
    if mime_type in RASTER_TYPES:
        return {"route": "yolo" if category == "vehicle_photo" else "ocr"}
    if mime_type == "application/pdf":
        if category == "vehicle_photo":
            return {"route": "manual_review", "reason": "A vehicle photo was submitted as a PDF."}
        return _route_pdf(evidence.data)
    if mime_type == "text/plain":
        return {"route": "direct_text"}
    if mime_type == "application/json":
        return {"route": "direct_json"}
    return {"route": "manual_review", "reason": "No processor is configured for this format."}


def _route_pdf(data: bytes) -> dict:
    try:
        from pypdf import PdfReader
        from pypdf.errors import PyPdfError
    except ImportError as exc:
        raise ClaimError("Install backend/requirements.txt to inspect PDF text layers.") from exc

    try:
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted:
            return {"route": "manual_review", "reason": "The PDF is encrypted."}
        text_pages = []
        ocr_pages = []
        for page_number, page in enumerate(reader.pages, start=1):
            (text_pages if page.extract_text().strip() else ocr_pages).append(page_number)
    except (PyPdfError, OSError, ValueError, RecursionError):
        return {"route": "manual_review", "reason": "The PDF could not be read."}
    if not text_pages and not ocr_pages:
        return {"route": "manual_review", "reason": "The PDF has no pages."}
    if not ocr_pages:
        return {"route": "direct_text"}
    if not text_pages:
        return {"route": "ocr"}
    return {"route": "direct_text_and_ocr", "text_pages": text_pages, "ocr_pages": ocr_pages}


def _one(rows: list[dict], error: str) -> dict:
    if len(rows) != 1:
        raise ClaimError(error)
    return rows[0]


def _uuid(value: str) -> bool:
    try:
        return str(UUID(value)) == value.lower()
    except (AttributeError, ValueError):
        return False


def _attachment_metadata(row: dict) -> dict:
    mime_type = row["detected_mime_type"]
    return {
        "attachment_id": row["id"], "filename": row["original_filename"],
        "category": row["category"], "mime_type": mime_type,
        "declared_mime_type": row["declared_mime_type"] or None,
        "file_extension": row["file_extension"], "file_size": row["file_size"],
        "sha256": row["checksum"], "original_reference": row["original_reference"],
        "type": "image" if mime_type.startswith("image/") else row["file_extension"],
        "path": row["storage_path"], "storage_provider": "supabase",
        "storage_bucket": row["storage_bucket"], "storage_path": row["storage_path"],
        "uploaded_at": row["created_at"],
    }


def _reference_category(filename: str, declared_type: str | None) -> str:
    name = filename.lower()
    if re.search(r"estimate|devis|quote|invoice|facture", name):
        return "repair_estimate"
    if re.search(r"declaration|constat|accident[-_ ]report|^claim\.json$", name):
        return "accident_declaration"
    if re.search(r"(?:^|[^a-z])(?:policy|police|contracts?|contrats?|assurance|attestation)(?:[^a-z]|$)", name):
        return "policy_document"
    if declared_type == "image" or re.search(r"\.(?:png|jpe?g|webp|svg)$", name):
        return "vehicle_photo"
    return "supporting_document"


def _missing_evidence(payload: dict | None, attachments: list[dict]) -> dict:
    linked = {entry["original_reference"] for entry in attachments}
    references = payload.get("attachments", []) if isinstance(payload, dict) else []
    unresolved = []
    if isinstance(references, list):
        for entry in references:
            path = entry.get("path") if isinstance(entry, dict) else entry
            if isinstance(path, str) and path.strip() and path.strip() not in linked:
                path = path.strip()
                filename = path.replace("\\", "/").split("/")[-1] or path
                declared_type = entry.get("type") if isinstance(entry, dict) else None
                unresolved.append({
                    "path": path, "filename": filename, "declaredType": declared_type,
                    "category": _reference_category(filename, declared_type),
                })
    return {
        "repair_estimate": not any(entry["category"] == "repair_estimate" for entry in attachments),
        "unresolved_references": unresolved,
    }


def _fetch_contract(client: SupabaseClient | SupabaseWorker, contract_ref: str) -> EvidenceFile:
    row = _one(
        client.select("policy_contracts", "contract_ref,filename,mime_type,content,checksum,byte_size",
                      contract_ref=f"eq.{contract_ref}"),
        "The linked policy contract is missing from the catalog.",
    )
    content = row["content"]
    try:
        if not isinstance(content, str) or not content.startswith("\\x"):
            raise ValueError
        data = bytes.fromhex(content[2:])
    except ValueError as exc:
        raise ClaimError("The catalog returned an invalid contract document.") from exc
    metadata = {
        "contract_ref": row["contract_ref"], "filename": row["filename"],
        "mime_type": row["mime_type"], "file_size": row["byte_size"],
        "sha256": row["checksum"], "path": None,
    }
    return _verify_file(metadata, data)


def read_supabase(
    client: SupabaseClient | SupabaseWorker, claim_id: str, *, by_reference: bool = False,
    attachment_categories: frozenset[str] | None = None,
    allow_partial: bool = False,
) -> ClaimCase:
    """Read a submitted case, with optional selective retrieval of its original bytes."""
    if isinstance(client, SupabaseWorker) and (not _uuid(claim_id) or by_reference):
        raise ClaimError("The server evidence worker requires the submitted claim's internal UUID.")
    key = "id" if _uuid(claim_id) and not by_reference else "claim_id"
    claim = _one(
        client.select("claims", **{key: f"eq.{claim_id}", "status": "eq.submitted"}),
        "No submitted claim with that ID is available to this investigator.",
    )
    policy = _one(
        client.select("policies", policy_id=f"eq.{claim['policy_id']}"),
        "The submitted claim's linked policy is unavailable.",
    )
    try:
        contract = _fetch_contract(client, policy["contract_ref"]) if policy["contract_ref"] else None
    except (ClaimError, SupabaseError):
        if not allow_partial:
            raise
        contract = None
    rows = client.select(
        "attachments", claim_id=f"eq.{claim['id']}", upload_status="eq.uploaded",
        order="created_at.asc,id.asc",
    )
    attachments = [_attachment_metadata(row) for row in rows]
    originals = []
    retrieval_issues = []
    for entry in attachments:
        if attachment_categories is not None and entry["category"] not in attachment_categories:
            continue
        try:
            data = client.download(entry["storage_bucket"], entry["storage_path"])
            originals.append(_verify_file(entry, data))
        except (ClaimError, SupabaseError):
            if not allow_partial:
                raise
            retrieval_issues.append({
                "code": "document_retrieval_failed", "attachment_id": entry["attachment_id"],
                "detail": "The original could not be downloaded or its size, hash, or format did not match.",
            })
    payload = claim["original_payload"]
    manifest = {
        "schema_version": "1.1", "claim_uuid": claim["id"], "claim_id": claim["claim_id"],
        "domain": claim["domain"], "declared_at": claim["declared_at"],
        "incident": {
            "date": claim["incident_date"], "location": claim["incident_location"],
            "type": claim["incident_type"], "description": claim["incident_description"],
            "estimated_amount_eur": claim["estimated_amount_eur"],
        },
        "estimated_amount_eur": claim["estimated_amount_eur"], "currency": claim["currency"],
        "reported_by": claim["reported_by"], "policy_id": claim["policy_id"], "policy": policy,
        "original_payload": payload, "policy_contract": contract.metadata if contract else None,
        "submission_status": claim["status"], "validation_warnings": claim["validation_warnings"],
        "missing_evidence": _missing_evidence(payload, attachments), "attachments": attachments,
    }
    return ClaimCase(manifest, tuple(originals), contract, tuple(retrieval_issues))


def _archive_member(archive: ZipFile, member: str, prefix: str | None = None) -> bytes:
    path = PurePosixPath(member)
    if (path.as_posix() != member or path.is_absolute() or "\\" in member or ":" in member
            or ".." in path.parts or prefix is not None and not member.startswith(prefix)):
        raise ClaimError("Unsafe file path in the claim ZIP.")
    info = archive.getinfo(member)
    if info.is_dir() or info.file_size > MAX_FILE_BYTES:
        raise ClaimError("Invalid file size in the claim ZIP.")
    with archive.open(info) as file:
        data = file.read(MAX_FILE_BYTES + 1)
    if len(data) != info.file_size:
        raise ClaimError("Invalid file size in the claim ZIP.")
    return data


def read_zip(path: Path) -> ClaimCase:
    """Read a portable 1.0 or 1.1 ZIP without extracting its paths to disk."""
    with ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise ClaimError("The claim ZIP contains duplicate file paths.")
        manifest = json.loads(_archive_member(archive, "claim.json"))
        if (manifest["schema_version"] not in {"1.0", "1.1"}
                or manifest["submission_status"] != "submitted"):
            raise ClaimError("Expected a submitted claim package of version 1.0 or 1.1.")
        entries = manifest["attachments"]
        if len(entries) > 20 or len({entry["path"] for entry in entries}) != len(entries):
            raise ClaimError("Invalid attachment manifest in the claim ZIP.")
        originals = tuple(
            _verify_file(entry, _archive_member(archive, entry["path"], "attachments/"))
            for entry in entries
        )
        contract = manifest.get("policy_contract")
        contract_ref = (manifest.get("policy") or {}).get("contract_ref")
        if contract and contract["contract_ref"] != contract_ref:
            raise ClaimError("The catalog contract does not match the linked policy.")
        if manifest["schema_version"] == "1.1" and contract_ref and not contract:
            raise ClaimError("The claim ZIP is missing the linked catalog contract.")
        catalog = (
            _verify_file(contract, _archive_member(archive, contract["path"], "catalog/"))
            if contract else None
        )
    return ClaimCase(manifest, originals, catalog)
