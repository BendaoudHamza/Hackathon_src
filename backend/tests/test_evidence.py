"""Exercise extraction-only records, parsing provenance, and citation validation."""

import hashlib
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.claim_reader import ClaimCase, EvidenceFile
from backend.document_fields import extract_document_fields
from backend.evidence import extract_case_evidence, official_evidence_store
from backend.estimate import SourceLine, _join_paddle_fragments


class EvidenceTest(unittest.TestCase):
    def test_pdf_retries_at_full_resolution_then_reuses_verified_text_by_checksum(self):
        payload = b"synthetic scan"
        first = self.attachment("cf4dc329-22c2-40bb-b16f-d4a8e17a59df", "accident_declaration",
                                "first.pdf", "application/pdf", payload)
        second = self.attachment("cbf55f94-9240-4720-84fa-d1055166f037", "accident_declaration",
                                 "second.pdf", "application/pdf", payload)
        for file in (first, second):
            file.metadata["sha256"] = hashlib.sha256(payload).hexdigest()
        scales = []

        def read(file, get_ocr, *, readers, scan_scale=2.5):
            scales.append(scan_scale)
            readers.add("ocr")
            text = ["Date du sinistre : 17/11/2026", "Montant déclaré : 1850 EUR", "Police : POL-1"]
            if scan_scale == 2.5:
                text.append("Description : Collision avec un poteau.")
            return [SourceLine(line, {"page": 1, "ocr_line": index}, "paddleocr", confidence=0.95)
                    for index, line in enumerate(text, 1)]

        with patch("backend.evidence.read_document_lines", side_effect=read):
            runs = [extract_case_evidence(self.case(estimate=False, extra=(file,))) for file in (first, second)]
        self.assertEqual(scales, [1.5, 2.5])
        for run, file in zip(runs, (first, second), strict=True):
            item = next(entry for entry in run["evidence"] if entry["field"] == "reported_circumstances")
            self.assertEqual(item["value"], "Collision avec un poteau.")
            self.assertEqual(item["attachment_id"], file.metadata["attachment_id"])
            self.assertEqual(item["source_ref"], file.metadata["filename"])
            self.assertEqual(run["document_routes"][0]["readers"], ["paddleocr"])

    def test_declaration_description_under_heading_stops_before_the_amount(self):
        lines = [
            SourceLine(text, {"page": 1, "line": index}, "direct_pdf_text")
            for index, text in enumerate([
                "Circonstances déclarées",
                "En quittant ma place, j’ai heurté un poteau.",
                "La porte est enfoncée.",
                "Montant déclaré : 1 850,00 EUR",
            ], start=1)
        ]
        fields, issues = extract_document_fields("accident_declaration", lines)
        self.assertEqual(issues, [])
        parsed = {field.name: field for field in fields}
        description = parsed["reported_circumstances"]
        self.assertEqual(description.value, "En quittant ma place, j’ai heurté un poteau. La porte est enfoncée.")
        self.assertEqual(description.source.location, {"page": 1, "line": 2, "line_end": 3})
        self.assertEqual(parsed["reported_claim_amount"].value, {"amount": 1850, "currency": "EUR"})

    def test_repair_prices_align_with_rows_even_when_ocr_reads_columns_separately(self):
        def line(text, index, left, top):
            return SourceLine(text, {"page": 1, "ocr_line": index, "bbox": [left, top, 0.2, 0.02]},
                              "paddleocr", confidence=0.91)

        lines = [
            line("Atelier | Devis n° DEV-2026-017", 1, 0.08, 0.1),
            line("Travaux prévus", 2, 0.08, 0.2),
            line("Montant HT", 3, 0.7, 0.2),
            line("Remplacement panneau 2", 4, 0.08, 0.3),
            line("Peinture", 5, 0.08, 0.4),
            line("850,00 EUR", 6, 0.7, 0.3),
            line("540,00 EUR", 7, 0.7, 0.4),
            line("Total HT : 1 390,00 EUR", 8, 0.08, 0.5),
            line("TVA : 278,00 EUR", 9, 0.08, 0.55),
            line("Total TTC : 1 668,00 EUR", 10, 0.08, 0.6),
        ]
        fields, issues = extract_document_fields("repair_estimate", lines)
        self.assertEqual(issues, [])
        items = [field for field in fields if field.name == "repair_item"]
        self.assertEqual([item.value for item in items], [
            {"description": "Remplacement panneau 2", "amount": 850, "currency": "EUR", "price_basis": "before_tax"},
            {"description": "Peinture", "amount": 540, "currency": "EUR", "price_basis": "before_tax"},
        ])
        self.assertEqual([item.source.location["ocr_lines"] for item in items], [[4, 6], [5, 7]])
        self.assertEqual(next(field.value for field in fields if field.name == "repair_estimate_reference"),
                         "DEV-2026-017")
        self.assertEqual(next(field.value for field in fields if field.name == "repair_estimate_total"),
                         {"amount": 1668, "currency": "EUR"})

    def test_repair_table_accepts_inline_text_rows(self):
        lines = [
            SourceLine(text, {"line": index}, "direct_text")
            for index, text in enumerate([
                "Travaux prévus | Montant TTC",
                "Peinture 401,67 EUR",
                "Total TTC : 401,67 EUR",
            ], start=1)
        ]
        fields, issues = extract_document_fields("repair_estimate", lines)
        self.assertEqual(issues, [])
        [item] = [field for field in fields if field.name == "repair_item"]
        self.assertEqual(item.value, {"description": "Peinture", "amount": 401.67,
                                      "currency": "EUR", "price_basis": "including_tax"})
        self.assertEqual(item.source.location, {"line": 2})

    def case(self, amount=1850, *, estimate=True, extra=()):
        manifest = {
            "claim_id": "CLM-EVIDENCE-TEST",
            "claim_uuid": "67170c56-7af2-4ae2-9ef4-abd3f6cbbace",
            "incident": {"date": "2026-11-17", "type": "collision", "description": "Side impact"},
            "estimated_amount_eur": amount,
            "currency": "EUR", "policy_id": "POL-1",
            "policy": {"policy_id": "POL-1", "coverage": ["collision_damage"],
                       "effective_from": "2026-01-01", "effective_to": "2026-12-31", "deductible_eur": 300},
        }
        sample = Path("data/sample-claim/repair-estimate.txt").read_bytes()
        source = self.attachment("cf4dc329-22c2-40bb-b16f-d4a8e17a59df", "repair_estimate",
                                 "repair-estimate.txt", "text/plain", sample)
        contract = EvidenceFile(
            {"contract_ref": "catalog/auto-policy.md", "mime_type": "text/markdown"},
            Path("data/synthetic-dataset/contracts/auto-policy-synthetic.md").read_bytes(), True,
        )
        return ClaimCase(manifest, ((source,) if estimate else ()) + extra, contract)

    def attachment(self, identifier, category, name, mime, content):
        return EvidenceFile({
            "attachment_id": identifier, "filename": name, "category": category, "mime_type": mime,
        }, content, True)

    def test_form_estimate_and_catalog_are_independent_sources(self):
        run = extract_case_evidence(self.case(2000))
        observations = {item["field"]: item for item in run["evidence"] if item["field"] != "policy_clause"}
        declared, repair = observations["declared_amount"], observations["repair_estimate_total"]
        self.assertEqual(declared["value"], {"amount": 2000, "currency": "EUR"})
        self.assertEqual(repair["value"], {"amount": 1850, "currency": "EUR"})
        self.assertEqual(declared["location"], {"json_pointer": "/estimated_amount_eur"})
        self.assertEqual(repair["location"], {"line": 5})
        self.assertIn("1850 EUR", repair["original_text"])
        self.assertIsNone(repair["confidence"])
        self.assertEqual(observations["repair_estimate_date"]["value"], "2026-11-18")
        self.assertEqual(observations["repair_estimate_reference"]["value"], "DEV-001")
        self.assertEqual(observations["policy_effective_from"]["value"], "2026-01-01")
        self.assertEqual(observations["policy_deductible_eur"]["value"], {"amount": 300, "currency": "EUR"})
        clauses = [item for item in run["evidence"] if item["field"] == "policy_clause"]
        self.assertEqual([item["value"]["clause_id"] for item in clauses], [f"C-0{i}" for i in range(1, 6)])
        self.assertEqual(run["evidence_links"], [])
        self.assertTrue(all(item["kind"] == "observation" for item in run["evidence"]))
        exported = official_evidence_store(run)
        self.assertEqual(exported["consistency"], {"status": "pending"})
        self.assertEqual(exported["fraud"], {"status": "pending"})

    def test_report_and_uploaded_policy_are_distinct_and_car_photo_is_not_read(self):
        report = self.attachment("cbf55f94-9240-4720-84fa-d1055166f037", "accident_declaration",
                                 "constat.txt", "text/plain",
                                 "Date de l'accident : 17/11/2026\nLieu : Parking A\n"
                                 "Montant déclaré : 1 850,00 EUR\nNuméro de police : POL-1".encode())
        policy = self.attachment("8f09e7d1-7a66-4193-9ea4-1f80146525db", "policy_document",
                                 "police.json", "application/json",
                                 b'{"policy_id":"POL-document","effective_from":"2026-01-02","coverage":["collision_damage"]}')
        car = self.attachment("35b99508-d007-489f-9d2f-1b4a2cbdf557", "vehicle_photo", "car.png", "image/png", b"unused")
        run = extract_case_evidence(self.case(extra=(report, policy, car)))
        observations = {item["field"]: item for item in run["evidence"]}
        self.assertEqual(observations["reported_accident_date"]["value"], "2026-11-17")
        self.assertEqual(observations["reported_accident_location"]["location"], {"line": 2})
        self.assertEqual(observations["reported_claim_amount"]["value"], {"amount": 1850, "currency": "EUR"})
        self.assertEqual(observations["reported_policy_id"]["value"], "POL-1")
        self.assertEqual(run["document_routes"][-1]["status"], "vision_pending")
        self.assertEqual(observations["document_policy_id"]["value"], "POL-document")
        self.assertEqual(observations["policy_id"]["value"], "POL-1")
        self.assertNotIn(car.metadata["attachment_id"], {item["attachment_id"] for item in run["evidence"]})

    def test_missing_or_unreadable_estimate_preserves_uncertainty(self):
        missing = extract_case_evidence(self.case(estimate=False))
        self.assertIn("repair_estimate_missing", [issue["code"] for issue in missing["issues"]])
        with patch("backend.evidence.read_document_lines", side_effect=RuntimeError("OCR error")):
            failed = extract_case_evidence(self.case())
        self.assertEqual(failed["issues"][0]["code"], "document_extraction_failed")
        self.assertTrue(failed["issues"][0]["attachment_id"])
        self.assertFalse(any(item["field"] == "repair_estimate_total" for item in failed["evidence"]))

    def test_citations_to_nonexistent_evidence_are_rejected(self):
        run = extract_case_evidence(self.case())
        run["evidence_links"].append({
            "finding_evidence_id": "ev-missing-finding",
            "supporting_evidence_id": "ev-claim-incident-date",
        })
        with self.assertRaisesRegex(ValueError, "Invalid evidence citation"):
            official_evidence_store(run)

    def test_overlapping_ocr_fragments_preserve_complete_coverage_phrase(self):
        fragments = [
            SourceLine("Garanties : Dommages", {"ocr_line": 5, "bbox": [0.034, 0.621, 0.367, 0.096]}, "paddleocr", 0.98),
            SourceLine("s collision", {"ocr_line": 6, "bbox": [0.379, 0.627, 0.146, 0.088]}, "paddleocr", 0.97),
        ]
        [line] = _join_paddle_fragments(fragments, 1000, 480)
        self.assertEqual(line.text, "Garanties : Dommages collision")
        self.assertEqual(line.location["ocr_lines"], [5, 6])
        self.assertEqual(line.confidence, 0.97)
