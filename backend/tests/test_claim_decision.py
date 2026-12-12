import json
import re
import unittest
from copy import deepcopy
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

from backend import evidence_worker
from backend.claim_decision import decide, extraction_steps
from backend.claim_reader import ClaimCase, EvidenceFile
from backend.evidence import extract_case_evidence
from backend.supabase_client import SupabaseError, SupabaseWorker

# The workspace timeline (frontend/src/investigations.ts) and the evidence table's field check.
STAGES = {"documents", "vision", "evidence", "policy", "consistency", "fraud", "coverage",
          "recommendation", "citations", "report"}
STEP_STATUSES = {"pending", "queued", "processing", "completed", "failed", "skipped", "requires_review"}
FIELD = re.compile(r"[a-z][a-z0-9_]*\Z")


def claim_case(amount=1850):
    manifest = {
        "claim_id": "CLM-DECISION-TEST", "claim_uuid": "67170c56-7af2-4ae2-9ef4-abd3f6cbbace",
        "incident": {"date": "2026-11-17", "type": "collision", "description": "Side impact"},
        "estimated_amount_eur": amount, "currency": "EUR", "policy_id": "POL-1",
        "policy": {"policy_id": "POL-1", "coverage": ["collision_damage"],
                   "effective_from": "2026-01-01", "effective_to": "2026-12-31", "deductible_eur": 300},
    }
    estimate = EvidenceFile({
        "attachment_id": "cf4dc329-22c2-40bb-b16f-d4a8e17a59df", "filename": "repair-estimate.txt",
        "category": "repair_estimate", "mime_type": "text/plain",
    }, Path("data/sample-claim/repair-estimate.txt").read_bytes(), True)
    contract = EvidenceFile(
        {"contract_ref": "catalog/auto-policy.md", "mime_type": "text/markdown"},
        Path("data/synthetic-dataset/contracts/auto-policy-synthetic.md").read_bytes(), True,
    )
    return ClaimCase(manifest, (estimate,), contract)


def extracted(amount=1850):
    run = extract_case_evidence(claim_case(amount))
    blank = [{"id": stage} for stage in ("documents", "vision", "evidence")]
    return run, extraction_steps(run, *blank)


class DecisionPayloadTest(unittest.TestCase):
    def test_decision_is_separate_from_the_extraction_and_fits_the_database(self):
        run, steps = extracted(9800)
        original = deepcopy(run)
        decision = decide(run, steps)
        self.assertEqual(run, original)

        investigation = decision["investigation"]
        result = investigation["result"]
        self.assertEqual(investigation["status"], "requires_review")
        self.assertEqual(result["route"], "fraud_review")
        self.assertEqual(result["fraud_risk"], "high")
        self.assertTrue(decision["findings"])
        observations = {item["evidence_id"] for item in run["evidence"]}
        findings = {item["evidence_id"] for item in decision["findings"]}
        for item in decision["findings"]:
            self.assertEqual((item["kind"], item["source_type"], item["attachment_id"]), ("finding", "check", None))
            self.assertRegex(item["field"], FIELD)
        self.assertEqual({link["finding_evidence_id"] for link in decision["evidence_links"]}, findings)
        self.assertTrue({link["supporting_evidence_id"] for link in decision["evidence_links"]} <= observations)
        self.assertTrue(set(result["citations"]) <= observations | findings)
        self.assertTrue({step["id"] for step in investigation["steps"]} <= STAGES)
        self.assertTrue({step["status"] for step in investigation["steps"]} <= STEP_STATUSES)
        json.dumps(decision, allow_nan=False)

    def test_engine_failure_keeps_the_extraction_and_records_a_failed_investigation(self):
        run, steps = extracted()
        with patch("backend.claim_decision.assess_claim", side_effect=KeyError("value")):
            decision = decide(run, steps)
        self.assertEqual(decision["findings"], [])
        self.assertEqual(decision["investigation"]["status"], "failed")
        self.assertIsNone(decision["investigation"]["result"])
        self.assertEqual(decision["investigation"]["steps"][-1]["status"], "failed")


class WorkerDecisionTest(unittest.TestCase):
    def run_worker(self, worker):
        run, _ = extracted()
        job = {"claim_id": run["claim_uuid"], "lease_token": "lease", "run_id": "1a1c7a3f-5f39-4f87-a5b3-0c06a4f1b7a2"}
        worker.take_evidence_job.return_value = job
        with patch.object(evidence_worker, "read_supabase", return_value=claim_case()), \
                patch("backend.vision_integration.analyze_vehicle_photos"):
            return evidence_worker.process_next(worker), job

    def test_worker_commits_the_extraction_with_its_decision(self):
        worker = MagicMock()
        worker.complete_evidence_job_with_decision.return_value = {"evidence": [], "decision": {}}
        stored, job = self.run_worker(worker)
        token, run, decision = worker.complete_evidence_job_with_decision.call_args.args
        self.assertEqual((token, run["run_id"]), ("lease", job["run_id"]))
        self.assertTrue(all(item["kind"] == "observation" for item in run["evidence"]))
        self.assertEqual(run["evidence_links"], [])
        self.assertEqual(decision["investigation"]["result"]["coverage_decision"], "undetermined")
        self.assertIn("total", stored["timings"])
        worker.complete_evidence_job.assert_not_called()
        worker.fail_evidence_job.assert_not_called()

    def test_worker_saves_the_extraction_until_the_decision_migration_is_applied(self):
        worker = MagicMock()
        worker.complete_evidence_job_with_decision.side_effect = SupabaseError("missing", status=404)
        worker.complete_evidence_job.return_value = {"evidence": []}
        self.run_worker(worker)
        worker.complete_evidence_job_with_decision.assert_called_once()
        worker.complete_evidence_job.assert_called_once()
        worker.fail_evidence_job.assert_not_called()


class DecisionClientTest(unittest.TestCase):
    def test_decision_rpc_sends_one_transaction_and_verifies_what_was_stored(self):
        worker = SupabaseWorker("https://vericlaim.example.test", "sb_secret_test")
        record = {"evidence_id": "ev-amount", "kind": "observation"}
        run = {"run_id": "run", "claim_uuid": "claim", "issues": [], "evidence": [record], "document_routes": []}
        result = {"coverage_decision": "undetermined", "route": "human_review", "fraud_risk": "unknown",
                  "citations": ["ev-amount"]}
        decision = {"findings": [{"evidence_id": "ev-check-x"}], "evidence_links": [],
                    "investigation": {"status": "requires_review", "steps": [], "result": result}}
        responses = [json.dumps(body).encode() for body in (
            "run", [{"run_id": "run", "claim_id": "claim", "issues": []}], [record],
            [{"status": "completed", "run_id": "run", "document_routes": []}],
            [{"status": "requires_review", "result": result | {"explanations": []}}], [{"evidence_id": "ev-check-x"}],
        )]
        with patch.object(worker._opener, "open", side_effect=[BytesIO(body) for body in responses]) as connection:
            stored = worker.complete_evidence_job_with_decision("lease", run, decision)
        request = connection.call_args_list[0].args[0]
        self.assertEqual(request.selector, "/rest/v1/rpc/complete_evidence_job_with_decision")
        self.assertEqual(json.loads(request.data), {"p_claim_id": "claim", "p_lease_token": "lease",
                                                    "p_run": run, "p_decision": decision})
        self.assertIn("kind=eq.observation", connection.call_args_list[2].args[0].full_url)
        self.assertEqual(stored["decision"]["status"], "requires_review")

    def test_missing_function_reports_http_404(self):
        worker = SupabaseWorker("https://vericlaim.example.test", "sb_secret_test")
        error = HTTPError("https://vericlaim.example.test", 404, "Not Found", {}, BytesIO(b"{}"))
        with patch.object(worker._opener, "open", side_effect=error):
            with self.assertRaises(SupabaseError) as caught:
                worker.record_claim_decision({"run_id": "run", "claim_uuid": "claim"}, {})
        self.assertEqual(caught.exception.status, 404)


if __name__ == "__main__":
    unittest.main()
