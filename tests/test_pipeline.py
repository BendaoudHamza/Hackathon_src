from src.pipeline import investigate_claim


def test_claim_without_evidence():
    result = investigate_claim("CLM-SYN-001")

    assert result["claim_id"] == "CLM-SYN-001"
    assert result["decision"] == "Human review"


    from src.pipeline import investigate_claim


def test_claim_without_evidence():
    result = investigate_claim("CLM-SYN-001")

    assert result["claim_id"] == "CLM-SYN-001"
    assert result["decision"] == "Human review"