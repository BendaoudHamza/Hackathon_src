import hashlib
import json
import struct
import unittest
import zlib
from base64 import urlsafe_b64encode
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from zipfile import ZipFile

from backend.claim_reader import ClaimError, read_supabase, read_zip, route_evidence
from backend.supabase_client import SupabaseClient, SupabaseError


CLAIM_UUID = "10000000-0000-4000-8000-000000000001"
CLAIM_REFERENCE = "CLM-SUPA-001"
POLICY_ID = "POL-SYN-001"
OWNER = "10000000-0000-4000-8000-000000000002"
OTHER = "10000000-0000-4000-8000-000000000003"
BUCKET = "claim-attachments"
CONTRACT_REFERENCE = "data/synthetic-dataset/contracts/auto-policy-synthetic.md"
PUBLISHABLE_KEY = "sb_publishable_test"
TIMESTAMP = "2026-12-11T10:00:00+00:00"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def make_png(color: tuple[int, int, int]) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data))
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(bytes((0, *color))))
        + chunk(b"IEND", b"")
    )


def jwt(user_id: str) -> str:
    payload = json.dumps({"role": "authenticated", "sub": user_id}).encode()
    encoded = urlsafe_b64encode(payload).decode().rstrip("=")
    return f"e30.{encoded}.test-signature"


def attachment(
    attachment_id: str,
    filename: str,
    category: str,
    reference: str,
    data: bytes,
) -> dict:
    return {
        "id": attachment_id,
        "claim_id": CLAIM_UUID,
        "original_filename": filename,
        "original_reference": reference,
        "file_extension": "png",
        "detected_mime_type": "image/png",
        "declared_mime_type": "image/png",
        "category": category,
        "file_size": len(data),
        "checksum": sha256(data),
        "storage_bucket": BUCKET,
        "storage_path": f"{OWNER}/{CLAIM_UUID}/{category}/{attachment_id}.png",
        "upload_status": "uploaded",
        "created_at": TIMESTAMP,
    }


class CaseGateway:
    """Mock HTTP replay of Supabase Auth, Data API and Storage responses."""

    def __init__(self):
        self.requests = []
        self.contract_bytes = (
            (Path(__file__).resolve().parents[2] / CONTRACT_REFERENCE).read_text(encoding="utf-8")
            .encode("utf-8")
        )
        self.originals = (make_png((8, 30, 80)), make_png((248, 241, 226)))
        self.attachments = [
            attachment(
                "10000000-0000-4000-8000-000000000004", "vehicle.png",
                "vehicle_photo", "incoming/body.png", self.originals[0],
            ),
            attachment(
                "10000000-0000-4000-8000-000000000005", "repair-estimate.png",
                "repair_estimate", "estimates/photo.png", self.originals[1],
            ),
        ]
        self.storage = {
            f"/storage/v1/object/authenticated/{BUCKET}/{row['storage_path']}": data
            for row, data in zip(self.attachments, self.originals)
        }
        self.claim = {
            "id": CLAIM_UUID, "claim_id": CLAIM_REFERENCE, "user_id": OWNER, "domain": "auto",
            "declared_at": TIMESTAMP, "incident_date": "2026-12-10", "incident_location": "Demo",
            "incident_type": "collision", "incident_description": "Synthetic damage",
            "estimated_amount_eur": 950, "reported_by": "insured", "currency": "EUR",
            "policy_id": POLICY_ID, "status": "submitted",
            "original_payload": {
                "claim_id": CLAIM_REFERENCE,
                "extra_fields": {"garage_notes": ["check bumper", "keep original estimate"]},
                "attachments": [
                    {"path": "incoming/body.png", "type": "image"},
                    "estimates/photo.png",
                    {"path": "missing/accident-report.pdf", "type": "pdf"},
                ],
            },
            "validation_warnings": ["Imported attachment not linked: missing/accident-report.pdf"],
        }
        self.policy = {
            "policy_id": POLICY_ID, "product": "Auto", "coverage": ["collision"],
            "deductible_eur": 250, "effective_from": "2026-01-01",
            "effective_to": "2026-12-31", "contract_ref": CONTRACT_REFERENCE,
        }


    def open(self, request, *, timeout: int) -> BytesIO:
        url = urlsplit(request.full_url)
        key = request.get_header("Apikey")
        token = request.get_header("Authorization")
        is_owner = token == f"Bearer {jwt(OWNER)}"
        params = {name: values[0] for name, values in parse_qs(url.query).items()}
        self.requests.append((request.get_method(), url.path, params, token))
        if key != PUBLISHABLE_KEY:
            raise HTTPError(request.full_url, 401, "Project key required", {}, BytesIO())
        if request.get_method() == "POST" and (
            url.path == "/auth/v1/token" and params.get("grant_type") == "password"
        ):
            return self.sign_in_response(request)
        if not is_owner and token != f"Bearer {jwt(OTHER)}":
            raise HTTPError(request.full_url, 401, "Session required", {}, BytesIO())
        if url.path == "/rest/v1/claims":
            requested_claim = (
                params.get("id") == f"eq.{CLAIM_UUID}"
                or params.get("claim_id") == f"eq.{CLAIM_REFERENCE}"
            ) and params.get("status") == "eq.submitted"
            return self.json_response([self.claim] if requested_claim and is_owner else [])
        if url.path == "/rest/v1/policies" and params.get("policy_id") == f"eq.{POLICY_ID}":
            return self.json_response([self.policy])
        if (
            url.path == "/rest/v1/policy_contracts"
            and params.get("contract_ref") == f"eq.{CONTRACT_REFERENCE}"
        ):
            data = self.contract_bytes
            return self.json_response([{
                "contract_ref": CONTRACT_REFERENCE, "filename": "auto-policy-synthetic.md",
                "mime_type": "text/markdown", "content": "\\x" + data.hex(),
                "checksum": sha256(data), "byte_size": len(data),
            }])
        if (
            url.path == "/rest/v1/attachments"
            and params.get("claim_id") == f"eq.{CLAIM_UUID}"
            and params.get("upload_status") == "eq.uploaded"
        ):
            rows = [row for row in self.attachments if row["upload_status"] == "uploaded"]
            return self.json_response(rows if is_owner else [])
        if url.path in self.storage:
            if is_owner:
                return BytesIO(self.storage[url.path])
            raise HTTPError(request.full_url, 403, "Object is private", {}, BytesIO())
        raise HTTPError(request.full_url, 404, "No matching operation", {}, BytesIO())

    def sign_in_response(self, request) -> BytesIO:
        login = json.loads(request.data)
        user_id = {
            "owner@example.test": OWNER,
            "other@example.test": OTHER,
        }.get(login.get("email"))
        if user_id and login.get("password") == "synthetic-pass":
            return self.json_response({"access_token": jwt(user_id)})
        raise HTTPError(request.full_url, 400, "Invalid login", {}, BytesIO())

    @staticmethod
    def json_response(payload) -> BytesIO:
        return BytesIO(json.dumps(payload).encode("utf-8"))


class ClaimReaderTests(unittest.TestCase):
    def setUp(self):
        self.gateway = CaseGateway()

    def investigator(self, name: str) -> SupabaseClient:
        client = SupabaseClient("https://vericlaim.example.test", PUBLISHABLE_KEY)
        mock = patch.object(client._opener, "open", side_effect=self.gateway.open)
        mock.start()
        self.addCleanup(mock.stop)
        client.sign_in(f"{name}@example.test", "synthetic-pass")
        return client

    def test_imported_case_reopens_original_pngs_and_catalog_contract(self):
        case = read_supabase(self.investigator("owner"), CLAIM_UUID)
        self.assertEqual(self.gateway.requests[1][2]["id"], f"eq.{CLAIM_UUID}")
        self.assertEqual(case.manifest["claim_uuid"], CLAIM_UUID)
        self.assertEqual(case.manifest["claim_id"], CLAIM_REFERENCE)
        self.assertEqual(case.manifest["incident"]["description"], "Synthetic damage")
        self.assertEqual(case.manifest["original_payload"], self.gateway.claim["original_payload"])
        self.assertEqual(case.manifest["policy"], self.gateway.policy)
        self.assertEqual(case.manifest["validation_warnings"], self.gateway.claim["validation_warnings"])
        self.assertFalse(case.manifest["missing_evidence"]["repair_estimate"])
        unresolved = case.manifest["missing_evidence"]["unresolved_references"]
        self.assertEqual([item["path"] for item in unresolved], ["missing/accident-report.pdf"])
        self.assertEqual(unresolved[0]["declaredType"], "pdf")
        self.assert_recovered_files(case)

    def test_manual_case_can_be_read_by_reference_with_missing_estimate(self):
        self.gateway.claim["original_payload"] = None
        self.gateway.attachments[1]["upload_status"] = "pending"
        case = read_supabase(self.investigator("owner"), CLAIM_REFERENCE)
        self.assertEqual(self.gateway.requests[1][2]["claim_id"], f"eq.{CLAIM_REFERENCE}")
        self.assertIsNone(case.manifest["original_payload"])
        self.assertTrue(case.manifest["missing_evidence"]["repair_estimate"])
        self.assertEqual(case.manifest["missing_evidence"]["unresolved_references"], [])
        self.assertEqual(len(case.attachments), 1)

    def test_document_only_read_preserves_photo_metadata_without_downloading_photo(self):
        case = read_supabase(self.investigator("owner"), CLAIM_UUID,
                             attachment_categories=frozenset({"repair_estimate"}))
        self.assertEqual(len(case.manifest["attachments"]), 2)
        self.assertEqual([file.metadata["category"] for file in case.attachments], ["repair_estimate"])
        requests = [route for _, route, _, _ in self.gateway.requests if route.startswith("/storage/")]
        self.assertEqual(len(requests), 1)
        self.assertIn("/repair_estimate/", requests[0])

    def test_other_investigator_cannot_view_claim_or_fetch_private_png(self):
        other = self.investigator("other")
        with self.assertRaisesRegex(ClaimError, "No submitted claim"):
            read_supabase(other, CLAIM_UUID)
        self.assertEqual([request[1] for request in self.gateway.requests], ["/auth/v1/token", "/rest/v1/claims"])
        with self.assertRaises(SupabaseError) as denied:
            other.download(BUCKET, self.gateway.attachments[0]["storage_path"])
        self.assertEqual(denied.exception.status, 403)

    def test_corrupted_storage_is_rejected_even_at_same_size(self):
        path, original = next(iter(self.gateway.storage.items()))
        self.gateway.storage[path] = original[:-1] + bytes((original[-1] ^ 1,))
        with self.assertRaisesRegex(ClaimError, "SHA-256 mismatch for vehicle.png"):
            read_supabase(self.investigator("owner"), CLAIM_UUID)

    def test_portable_package_preserves_the_case_and_routes_the_same_files(self):
        live_case = read_supabase(self.investigator("owner"), CLAIM_UUID)
        manifest = dict(live_case.manifest)
        manifest["attachments"] = [
            {**document.metadata, "path": f"attachments/{document.metadata['attachment_id']}.png"}
            for document in live_case.attachments
        ]
        contract = live_case.policy_contract
        assert contract is not None
        contract_path = f"catalog/{contract.metadata['filename']}"
        manifest["policy_contract"] = {**contract.metadata, "path": contract_path}

        with TemporaryDirectory() as temp:
            path = Path(temp) / "claim.zip"
            with ZipFile(path, "w") as archive:
                archive.writestr("claim.json", json.dumps(manifest))
                archive.writestr(contract_path, contract.data)
                for entry, document in zip(manifest["attachments"], live_case.attachments):
                    archive.writestr(entry["path"], document.data)
            portable_case = read_zip(path)

        self.assertEqual(portable_case.manifest, manifest)
        self.assert_recovered_files(portable_case)

    def assert_recovered_files(self, case):
        self.assertIsNotNone(case.policy_contract)
        self.assertEqual(case.policy_contract.data, self.gateway.contract_bytes)
        self.assertTrue(case.policy_contract.sha256_verified)
        self.assertEqual(tuple(item.data for item in case.attachments), self.gateway.originals)
        self.assertTrue(all(item.sha256_verified for item in case.attachments))
        self.assertEqual([item.metadata["mime_type"] for item in case.attachments], ["image/png"] * 2)
        self.assertEqual([route_evidence(item)["route"] for item in case.attachments], ["yolo", "ocr"])
