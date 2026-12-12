from datetime import date, datetime, timezone

from .evidence import official_evidence_store
from .fraud_engine import assess_fraud, VERSION


def assess_claim(run):

    observations = [
        e for e in run["evidence"]
        if e["kind"] == "observation"
    ]

    comparisons = []
    signals = []
    explanations = []
    missing = []
    contradictions = []

    def records(field):
        return [e for e in observations if e["field"] == field]

    def first(field):
        items = records(field)
        return items[0] if len(items) == 1 else None

    def value(record):
        return record["value"] if record else None

    def compare(key, label, left, right, status, sources):

        ids = list(dict.fromkeys(
            item["evidence_id"] for item in sources if item
        ))

        comparisons.append({
            "label": label,
            "raw_left": left,
            "raw_right": right,
            "declaration": str(left),
            "finding": str(right),
            "status": status,
            "evidence_ids": ids,
        })

        summary = f"{label}: {status}"

        if status == "inconsistent":
            contradictions.append(summary)
            signals.append({
                "label": label,
                "evidence_ids": ids,
            })

        elif status == "ambiguous":
            missing.append(summary)

        if ids:
            identifier = "ev-check-" + key

            run["evidence"].append({
                "evidence_id": identifier,
                "kind": "finding",
                # The evidence table requires snake_case field names.
                "field": key.replace("-", "_"),
                "value": {
                    "declared": left,
                    "observed": right,
                    "status": status,
                },
                "source_type": "check",
                "source_ref": "nova-rule-engine-v1",
                "attachment_id": None,
                "location": {},
                "original_text": None,
                "summary": summary,
                "method": "deterministic_rule",
                "model_version": None,
                "confidence": None,
            })

            for evidence_id in ids:
                run["evidence_links"].append({
                    "finding_evidence_id": identifier,
                    "supporting_evidence_id": evidence_id,
                })

    # 1. Compare accident dates.

    incident = first("incident_date")
    incident_date = value(incident)

    reported_dates = records("reported_accident_date")

    for i, reported in enumerate(reported_dates):
        reported_date = value(reported)

        compare(
            f"accident-date-{i}",
            "Accident date agreement",
            incident_date,
            reported_date,
            "consistent" if incident_date == reported_date
            else "inconsistent" if incident_date and reported_date
            else "ambiguous",
            [incident, reported],
        )

    if not reported_dates:
        missing.append("Independent accident date unavailable")

    # 2. Compare financial amounts.

    declared = first("declared_amount")
    estimate = first("repair_estimate_total")

    a, b = value(declared), value(estimate)

    comparable = (
        isinstance(a, dict)
        and isinstance(b, dict)
        and a.get("currency") == b.get("currency") == "EUR"
        and isinstance(a.get("amount"), (int, float))
        and isinstance(b.get("amount"), (int, float))
    )

    amount_matches = comparable and abs(
        a["amount"] - b["amount"]
    ) <= 0.01

    compare(
        "repair-amount",
        "Repair amount agreement",
        a, b,
        "consistent" if amount_matches
        else "inconsistent" if comparable
        else "ambiguous",
        [declared, estimate],
    )

    # Cross-check independent declaration amounts.

    for i, reported in enumerate(records("reported_claim_amount")):
        other = value(reported)

        valid = (
            isinstance(a, dict)
            and isinstance(other, dict)
            and a.get("currency") == other.get("currency") == "EUR"
            and isinstance(a.get("amount"), (int, float))
            and isinstance(other.get("amount"), (int, float))
        )

        status = (
            "consistent" if valid and abs(
                a["amount"] - other["amount"]
            ) <= 0.01
            else "inconsistent" if valid
            else "ambiguous"
        )

        compare(
            f"declaration-amount-{i}",
            "Reported amount agreement",
            a, other, status,
            [declared, reported],
        )

    # Cross-check policy identifiers.

    declared_policy = first("declared_policy_id")

    for i, policy_record in enumerate(
        records("reported_policy_id") + records("policy_id")
    ):
        left, right = value(declared_policy), value(policy_record)

        status = (
            "consistent" if left and right and left == right
            else "inconsistent" if left and right
            else "ambiguous"
        )

        compare(
            f"policy-id-{i}",
            "Policy identifier agreement",
            left, right, status,
            [declared_policy, policy_record],
        )

    if not records("repair_estimate_date"):
        missing.append("Repair estimate date unavailable")

    # 3. Check repair estimate chronology.

    for i, estimate_date in enumerate(
        records("repair_estimate_date")
    ):
        quoted = value(estimate_date)

        try:
            valid = date.fromisoformat(quoted) >= date.fromisoformat(
                incident_date
            )
            status = "consistent" if valid else "inconsistent"

        except (ValueError, TypeError):
            status = "ambiguous"

        compare(
            f"estimate-date-{i}",
            "Repair estimate chronology",
            incident_date, quoted, status,
            [incident, estimate_date],
        )

    # 4. Check policy validity.

    start = first("policy_effective_from")
    end = first("policy_effective_to")

    try:
        active = (
            date.fromisoformat(value(start))
            <= date.fromisoformat(incident_date)
            <= date.fromisoformat(value(end))
        )
        period_status = "consistent" if active else "inconsistent"

    except (ValueError, TypeError):
        active = None
        period_status = "ambiguous"

    compare(
        "policy-period",
        "Policy validity",
        incident_date,
        f"{value(start)} to {value(end)}",
        period_status,
        [incident, start, end],
    )

    # 5. Read the actual policy clauses.

    clauses = []

    for item in records("policy_clause"):
        v = item["value"]

        if isinstance(v, dict):
            clauses.append({
                "id": v["clause_id"],
                "excerpt": v.get("text", ""),
                "evidence_id": item["evidence_id"],
            })

    clause_ids = {c["id"] for c in clauses}

    incident_type = value(first("incident_type"))
    coverage = value(first("policy_coverage")) or []

    collision_covered = "collision_damage" in coverage

    # 6. Check visual evidence availability.

    damages = records("vehicle_damage")

    if not damages:
        missing.append("Reliable vehicle damage evidence required")

    # 7. Authenticity is an indicator, not proof.

    for item in records("image_authenticity"):
        v = item["value"]

        if isinstance(v, dict) and v.get("status") == "possible_ai_generated":
            signals.append({
                "label": "Possible AI-generated image; verification needed",
                "evidence_ids": [item["evidence_id"]],
            })

    risk = assess_fraud(comparisons, observations, missing)
    signals = risk["signals"]

    # 8. Explainable recommendation.

    decision = "undetermined"
    route = "human_review"

    material = [
        s for s in contradictions
        if not s.startswith("Policy validity:")
    ]

    if risk["level"] == "high" and "C-04" in clause_ids:
        route = "fraud_review"
        explanations.append(
            "Material contradictions require investigation under C-04."
        )

    if active is False:
        explanations.append(
            "The entered incident date falls outside the policy period."
        )

    if (
        incident_type == "mechanical_failure"
        and "C-02" in clause_ids
        and not material
    ):
        decision = "not_covered"
        explanations.append(
            "Declared mechanical failure is excluded under C-02, "
            "subject to verification that no insured collision occurred."
        )

    if (
        active is True
        and incident_type == "collision"
        and collision_covered
        and "C-01" in clause_ids
        and not contradictions
        and not missing
    ):
        decision = "covered"
        explanations.append(
            "Initial evidence supports collision coverage under C-01. "
            "Damage scope and payment eligibility require human validation."
        )

    if missing:
        explanations.append(
            "Incomplete evidence requires further review under C-03."
        )

    score = risk["score"]

    fraud = {
        "score": score,
        "signals": [s["label"] for s in signals],
        "score_type": VERSION,
        "calibrated_probability": False,
        "assessment_complete": risk["complete"],
        "score_available": risk["level"] != "unknown",
        "breakdown": risk["breakdown"],
    }

    explanations.append(
        "Fraud risk is a rule-based triage index, not a probability."
    )

    if not risk["complete"]:
        explanations.append(
            "Fraud assessment is incomplete; additional evidence is needed."
        )

    if score == 0 and risk["complete"]:
        explanations.append(
            "No material fraud indicators were detected by the available checks."
        )

    consistency = {
        "status": (
            "inconsistent" if contradictions
            else "ambiguous" if missing
            else "consistent"
        ),
        "issues": contradictions + missing,
    }

    evidence_store = official_evidence_store(
        run,
        fraud=fraud,
        consistency=consistency,
    )

    result = {
        "coverage_decision": decision,
        "route": route,
        "fraud_risk": risk["level"],
        "fraud_score": score if risk["level"] != "unknown" else None,
        "explanations": explanations,
        "comparisons": comparisons,
        "fraud_signals": signals,
        "clauses": clauses,
        "citations": list(dict.fromkeys(
            [i for c in comparisons for i in c["evidence_ids"]]
            + [c["evidence_id"] for c in clauses]
            + [i for s in signals for i in s["evidence_ids"]]
        )),
        "evidence_store": evidence_store,
        "recommended_actions": contradictions + missing + [
            "Verify the original documents and vehicle damage.",
            "An investigator must validate the recommendation.",
        ],
        "report_text": "\n".join(explanations),
        "decision_letter": (
            "Dear policyholder, your claim has undergone preliminary "
            "evidence analysis. A final decision requires investigator review."
        ),
    }

    deductible = value(first("policy_deductible_eur"))

    if isinstance(deductible, dict):
        result["deductible_eur"] = deductible["amount"]

        if decision == "covered" and comparable and amount_matches:
            result["eligible_amount_eur"] = round(
                max(0, b["amount"] - deductible["amount"]), 2
            )

    run["investigation"] = {
        "claim_id": run["claim_uuid"],
        "status": "requires_review",
        "steps": [],
        "result": result,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }

    run["fraud"] = fraud
    run["consistency"] = consistency

    return run
