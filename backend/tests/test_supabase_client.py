import json
import unittest
from base64 import urlsafe_b64encode
from io import BytesIO
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from backend.supabase_client import SupabaseClient, SupabaseError, SupabaseWorker


def jwt_with_role(role: str) -> str:
    payload = urlsafe_b64encode(json.dumps({"role": role}).encode()).decode().rstrip("=")
    return f"e30.{payload}.signature"


class SupabaseClientTests(unittest.TestCase):
    project_url = "https://vericlaim.example.test"
    publishable_key = "sb_publishable_test"
    investigator_token = jwt_with_role("authenticated")

    def test_password_sign_in_reuses_investigator_jwt_for_data_and_storage(self):
        client = SupabaseClient(self.project_url, self.publishable_key)
        responses = [
            BytesIO(json.dumps({"access_token": self.investigator_token}).encode()),
            BytesIO(b'[{"id":"claim-test"}]'),
            BytesIO(b"original PNG bytes"),
        ]
        with patch.object(client._opener, "open", side_effect=responses) as connection:
            client.sign_in("person@example.test", "test password")
            rows = client.select("claims", columns="id", claim_id="eq.CLM+2026")
            data = client.download("claim-attachments", "owner/claim/my file#1.png")

        auth_request, query_request, file_request = (
            call.args[0] for call in connection.call_args_list
        )
        self.assertEqual(rows, [{"id": "claim-test"}])
        self.assertEqual(data, b"original PNG bytes")
        self.assertEqual(auth_request.get_method(), "POST")
        self.assertEqual(auth_request.selector, "/auth/v1/token?grant_type=password")
        self.assertIsNone(auth_request.get_header("Authorization"))
        self.assertEqual(
            json.loads(auth_request.data),
            {"email": "person@example.test", "password": "test password"},
        )
        self.assertEqual(urlsplit(query_request.full_url).path, "/rest/v1/claims")
        self.assertEqual(
            parse_qs(urlsplit(query_request.full_url).query),
            {"select": ["id"], "claim_id": ["eq.CLM+2026"]},
        )
        self.assertEqual(
            file_request.selector,
            "/storage/v1/object/authenticated/claim-attachments/owner/claim/my%20file%231.png",
        )
        for request in (auth_request, query_request, file_request):
            self.assertEqual(request.get_header("Apikey"), self.publishable_key)
        for request in (query_request, file_request):
            self.assertEqual(
                request.get_header("Authorization"), f"Bearer {self.investigator_token}"
            )

    def test_data_and_storage_require_user_session(self):
        client = SupabaseClient(self.project_url, self.publishable_key)
        with patch.object(client._opener, "open") as connection:
            with self.assertRaisesRegex(SupabaseError, "Sign in"):
                client.select("claims")
            with self.assertRaisesRegex(SupabaseError, "Sign in"):
                client.download("claim-attachments", "owner/claim/file.png")
        connection.assert_not_called()

    def test_admin_credentials_are_rejected(self):
        for key in ("sb_secret_test", jwt_with_role("service_role")):
            with self.subTest(key_type=key.split("_", 1)[0]):
                with self.assertRaisesRegex(SupabaseError, "publishable key or legacy anon"):
                    SupabaseClient(self.project_url, key)
        with self.assertRaisesRegex(SupabaseError, "investigator's access token"):
            SupabaseClient(self.project_url, self.publishable_key, jwt_with_role("service_role"))

    def test_http_is_allowed_only_for_local_dev(self):
        anon_key = jwt_with_role("anon")
        SupabaseClient("http://localhost:54321", anon_key)
        SupabaseClient("http://[::1]:54321", anon_key)
        with self.assertRaisesRegex(SupabaseError, "Use HTTPS"):
            SupabaseClient("http://vericlaim.example.test", anon_key)

    def test_storage_path_and_download_size_are_bounded(self):
        client = SupabaseClient(self.project_url, self.publishable_key, self.investigator_token)
        with patch.object(client._opener, "open", return_value=BytesIO(b"abc")) as connection:
            with self.assertRaisesRegex(SupabaseError, "path segment"):
                client.download("claim-attachments", "owner/../image.png")
            connection.assert_not_called()
            with self.assertRaisesRegex(SupabaseError, "response exceeds 2 bytes"):
                client.download("claim-attachments", "owner/claim/image.png", max_bytes=2)

    def test_http_error_body_is_not_exposed(self):
        client = SupabaseClient(self.project_url, self.publishable_key, self.investigator_token)
        error = HTTPError(self.project_url, 403, "Forbidden", {}, BytesIO(b"private response"))
        with patch.object(client._opener, "open", side_effect=error):
            with self.assertRaises(SupabaseError) as caught:
                client.download("claim-attachments", "owner/claim/file.png")
        self.assertEqual(caught.exception.status, 403)
        self.assertIn("The investigator does not have access", str(caught.exception))
        self.assertNotIn("private response", str(caught.exception))


class SupabaseWorkerTests(unittest.TestCase):
    def setUp(self):
        self.worker = SupabaseWorker("https://vericlaim.example.test", "sb_secret_test")
        self.record = {"evidence_id": "ev-amount", "field": "repair_estimate_total",
                       "value": {"amount": 1850, "currency": "EUR"}}
        self.run = {"run_id": "run", "claim_uuid": "claim", "issues": [], "evidence": [self.record]}

    def responses(self, record):
        return [BytesIO(json.dumps("run").encode()),
                BytesIO(b'[{"run_id":"run","claim_id":"claim","issues":[]}]'),
                BytesIO(json.dumps([record]).encode())]

    def test_server_key_writes_and_reads_back_exact_values(self):
        with patch.object(self.worker._opener, "open", side_effect=self.responses(self.record)) as connection:
            self.worker.publish_evidence(self.run)
        request = connection.call_args_list[0].args[0]
        self.assertEqual(request.selector, "/rest/v1/rpc/publish_evidence_run")
        self.assertEqual(request.get_header("Apikey"), "sb_secret_test")
        self.assertIsNone(request.get_header("Authorization"))
        self.assertEqual(json.loads(request.data), {"p_claim_id": "claim", "p_run": self.run})
        self.assertEqual(connection.call_count, 3)

    def test_worker_rejects_different_returned_observations(self):
        mismatch = {**self.record, "value": {"amount": 1, "currency": "EUR"}}
        with patch.object(self.worker._opener, "open", side_effect=self.responses(mismatch)):
            with self.assertRaisesRegex(SupabaseError, "do not match"):
                self.worker.publish_evidence(self.run)
