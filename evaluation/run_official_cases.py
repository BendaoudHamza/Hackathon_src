import hashlib
import json
import math
import time
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

from backend.claim_reader import read_zip
from backend.evidence import extract_case_evidence
from backend.vision_integration import analyze_vehicle_photos
from backend.decision_engine import assess_claim

ROOT = Path.cwd()
DATA = ROOT / "data/synthetic-dataset"
OUTPUT = ROOT / "outputs/evaluation"

OUTPUT.mkdir(parents=True, exist_ok=True)

claims = json.loads((DATA / "claims.json").read_text())
policies = {
    p["policy_id"]: p
    for p in json.loads((DATA / "policies.json").read_text())
}

expected = {
    e["claim_id"]: e
    for e in json.loads(
        (DATA / "expected-results.json").read_text()
    )
}

contract_path = DATA / "contracts/auto-policy-synthetic.md"

mime_types = {
    ".svg": "image/svg+xml",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".pdf": "application/pdf",
}


def metadata(path, archive_path):
    data = path.read_bytes()

    return {
        "filename": path.name,
        "file_size": len(data),
        "file_extension": path.suffix[1:],
        "mime_type": mime_types[path.suffix.lower()],
        "sha256": hashlib.sha256(data).hexdigest(),
        "path": archive_path,
    }


def make_package(claim):
    policy = dict(policies[claim["policy_id"]])

    policy["contract_ref"] = str(
        contract_path.relative_to(ROOT)
    )

    contract = metadata(
        contract_path,
        "catalog/auto-policy-synthetic.md"
    )

    contract["contract_ref"] = policy["contract_ref"]

    manifest = {
        **claim,
        "schema_version": "1.1",
        "claim_uuid": str(uuid4()),
        "submission_status": "submitted",
        "currency": "EUR",
        "policy": policy,
        "policy_contract": contract,
        "attachments": [],
    }

    destination = OUTPUT / (claim["claim_id"] + ".zip")

    with ZipFile(destination, "w") as archive:

        archive.write(contract_path, contract["path"])

        for reference in claim["attachments"]:

            path = (DATA / reference).resolve()
            aid = str(uuid4())

            entry = metadata(
                path,
                f"attachments/{aid}{path.suffix}"
            )

            entry["attachment_id"] = aid
            entry["category"] = (
                "vehicle_photo"
                if entry["mime_type"].startswith("image/")
                else "repair_estimate"
            )

            manifest["attachments"].append(entry)
            archive.write(path, entry["path"])

        archive.writestr(
            "claim.json",
            json.dumps(manifest)
        )

    return destination


rows = []

for claim in claims:

    identifier = claim["claim_id"]

    print("\n" + "=" * 60)
    print("EVALUATING:", identifier, flush=True)

    started = time.perf_counter()

    try:
        package = make_package(claim)
        case = read_zip(package)

        run = extract_case_evidence(case)
        analyze_vehicle_photos(run, case)
        assess_claim(run)

        elapsed = time.perf_counter() - started
        result = run["investigation"]["result"]
        target = expected[identifier]

        ids = {
            e["evidence_id"]
            for e in result["evidence_store"]["evidences"]
        }

        citations = result["citations"]

        cited_clauses = {
            c["id"]
            for c in result["clauses"]
            if c["evidence_id"] in citations
        }

        row = {
            "claim_id": identifier,
            "expected_decision": target["coverage_decision"],
            "actual_decision": result["coverage_decision"],
            "expected_route": target["route"],
            "actual_route": result["route"],
            "expected_risk": target["fraud_risk"],
            "actual_risk": result["fraud_risk"],
            "fraud_score": result["fraud_score"],
            "decision_match": (
                result["coverage_decision"]
                == target["coverage_decision"]
            ),
            "route_match": (
                result["route"] == target["route"]
            ),
            "risk_match": (
                result["fraud_risk"] == target["fraud_risk"]
            ),
            "citation_count": len(citations),
            "valid_citation_count": sum(
                c in ids for c in citations
            ),
            "required_clauses_present": set(
                target["required_citations"]
            ).issubset(cited_clauses),
            "processing_seconds": round(elapsed, 3),
            "issues": run["issues"],
        }

        (OUTPUT / f"{identifier}-run.json").write_text(
            json.dumps(run, indent=2, ensure_ascii=False)
        )

    except Exception as error:
        row = {
            "claim_id": identifier,
            "error": str(error),
            "decision_match": False,
            "route_match": False,
            "risk_match": False,
        }

    rows.append(row)
    print(json.dumps(row, indent=2))


successful = [r for r in rows if "error" not in r]

latencies = sorted(
    r["processing_seconds"] for r in successful
)

total_citations = sum(
    r["citation_count"] for r in successful
)

valid_citations = sum(
    r["valid_citation_count"] for r in successful
)

summary = {
    "total_cases": len(rows),
    "successful_cases": len(successful),
    "decision_accuracy": sum(
        r["decision_match"] for r in rows
    ) / len(rows),
    "routing_accuracy": sum(
        r["route_match"] for r in rows
    ) / len(rows),
    "risk_accuracy": sum(
        r["risk_match"] for r in rows
    ) / len(rows),
    "citation_reference_validity": (
        valid_citations / total_citations
        if total_citations else None
    ),
    "mean_latency_seconds": (
        sum(latencies) / len(latencies)
        if latencies else None
    ),
    "p95_latency_seconds": (
        latencies[math.ceil(0.95 * len(latencies)) - 1]
        if latencies else None
    ),
    "cases": rows,
}

Path("results/official_evaluation.json").write_text(
    json.dumps(summary, indent=2)
)

print("\n===== FINAL EVALUATION =====")
print(json.dumps(
    {k: v for k, v in summary.items() if k != "cases"},
    indent=2
))

print("\nSaved: results/official_evaluation.json")
