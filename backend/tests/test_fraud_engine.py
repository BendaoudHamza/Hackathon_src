import unittest

from backend.fraud_engine import assess_fraud


def check(label, status="consistent", left=None, right=None):
    return {
        "label": label,
        "status": status,
        "evidence_ids": ["ev-test"],
        "raw_left": left,
        "raw_right": right,
    }


class FraudEngineTest(unittest.TestCase):

    def normal_checks(self):
        return [
            check("Accident date agreement"),
            check("Repair amount agreement"),
            check("Repair estimate chronology"),
            check("Policy validity"),
        ]

    def test_normal_claim(self):
        result = assess_fraud(self.normal_checks(), [], [])
        self.assertEqual(result["score"], 0)
        self.assertEqual(result["level"], "low")

    def test_missing_document(self):
        result = assess_fraud([], [], ["Missing estimate"])
        self.assertEqual(result["level"], "unknown")

    def test_temporal_contradictions_not_double_counted(self):
        result = assess_fraud([
            check("Accident date agreement", "inconsistent"),
            check("Repair estimate chronology", "inconsistent"),
        ], [], [])

        self.assertEqual(result["score"], 0.50)
        self.assertEqual(result["level"], "high")

    def test_large_amount_mismatch(self):
        result = assess_fraud([
            check(
                "Repair amount agreement",
                "inconsistent",
                {"amount": 9800},
                {"amount": 1850},
            )
        ], [], [])

        self.assertEqual(result["level"], "high")

    def test_expired_policy_is_not_proof_of_fraud(self):
        result = assess_fraud([
            check("Policy validity", "inconsistent")
        ], [], [])

        self.assertEqual(result["score"], 0)

    def test_ai_signal_alone_not_high_risk(self):
        result = assess_fraud([], [{
            "field": "image_authenticity",
            "attachment_id": "photo-1",
            "evidence_id": "ev-image-1",
            "value": {"status": "possible_ai_generated"},
        }], [])

        self.assertEqual(result["score"], 0.20)
        self.assertEqual(result["level"], "medium")


if __name__ == "__main__":
    unittest.main()
