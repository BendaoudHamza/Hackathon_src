def investigate_claim(claim_id):
    return {
        "claim_id": claim_id,
        "decision": "Human review",
        "reason": "Evidence has not been analyzed yet."
    }


if __name__ == "__main__":
    result = investigate_claim("CLM-SYN-001")
    print(result)