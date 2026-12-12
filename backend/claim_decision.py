"""Run the decision engine on a verified extraction run and shape what Supabase stores.

The extraction run itself is never modified: the decision engine works on a copy, and its
deterministic findings, citation links and investigation result are returned separately so
the database can store them next to the immutable observations they cite.
"""

from __future__ import annotations

import sys
import time
from copy import deepcopy
from datetime import datetime, timezone

from .decision_engine import assess_claim
from .evidence import validate_run

ENGINE = "nova-rule-engine-v1"
STEP_STATUSES = {"pending", "queued", "processing", "completed", "failed", "skipped", "requires_review"}
COVERAGE = {"covered", "not_covered", "undetermined"}
ROUTES = {"automatic", "human_review", "fraud_review"}
RISKS = {"low", "medium", "high", "unknown"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Stopwatch:
    """Record one investigation stage in the shape the workspace timeline reads."""

    def __init__(self, stage: str):
        self.stage = stage
        self.started_at = now()
        self._start = time.perf_counter()

    def step(self, status: str = "completed", message: str | None = None) -> dict:
        if status not in STEP_STATUSES:
            raise ValueError(f"Invalid step status: {status}")
        step = {
            "id": self.stage, "status": status, "started_at": self.started_at,
            "completed_at": now(), "duration_ms": round((time.perf_counter() - self._start) * 1000),
        }
        if message:
            step["message"] = message
        return step


def _check_result(result: dict) -> None:
    # The workspace rejects every investigation row when one row is invalid, so fail here instead.
    if (result.get("coverage_decision") not in COVERAGE or result.get("route") not in ROUTES
            or result.get("fraud_risk") not in RISKS):
        raise ValueError("The decision engine returned an invalid recommendation.")
    score = result.get("fraud_score")
    if score is not None and not 0 <= score <= 1:
        raise ValueError("The decision engine returned an invalid fraud score.")
    for key in ("eligible_amount_eur", "deductible_eur"):
        if key in result and not (isinstance(result[key], (int, float)) and result[key] >= 0):
            raise ValueError(f"The decision engine returned an invalid {key}.")


def decide(run: dict, steps: list[dict], *, started: float | None = None) -> dict:
    """Return the decision payload for ``run`` without changing it.

    ``steps`` are the extraction stages already completed for this claim. When the decision
    engine fails, the payload records a failed investigation so the extraction can still commit.
    """
    steps = list(steps)
    clauses = sorted({item["value"]["clause_id"] for item in run["evidence"]
                      if item["field"] == "policy_clause" and isinstance(item["value"], dict)})
    policy = Stopwatch("policy")
    steps.append(policy.step(
        "completed" if clauses else "requires_review",
        f"Clauses {', '.join(clauses)} retrieved from the policy contract." if clauses
        else "No policy clauses could be retrieved from the catalog contract.",
    ))

    watch = Stopwatch("coverage")
    try:
        decided = assess_claim(deepcopy(run))
        validate_run(decided)
        result = decided["investigation"]["result"]
        _check_result(result)
    except Exception as error:  # Record the failure and keep the verified extraction.
        print(f"[DECISION] Decision engine failed ({type(error).__name__}: {error}).", file=sys.stderr, flush=True)
        steps.append(watch.step("failed", f"The decision engine could not finish ({type(error).__name__})."))
        return {"findings": [], "evidence_links": [],
                "investigation": {"status": "failed", "steps": steps, "result": None}}

    findings = [item for item in decided["evidence"] if item["kind"] == "finding"]
    links = decided["evidence_links"]
    known = {item["evidence_id"] for item in decided["evidence"]}
    unresolved = [identifier for identifier in result["citations"] if identifier not in known]
    if unresolved:
        print(f"[DECISION] Removed {len(unresolved)} citations without stored evidence.", file=sys.stderr)
        result["citations"] = [identifier for identifier in result["citations"] if identifier in known]

    comparisons = result["comparisons"]
    inconsistent = sum(item["status"] == "inconsistent" for item in comparisons)
    ambiguous = sum(item["status"] == "ambiguous" for item in comparisons)
    elapsed = watch.step()
    timing = {key: elapsed[key] for key in ("started_at", "completed_at", "duration_ms")}
    score = result["fraud_score"]
    steps += [
        {"id": "consistency", **timing,
         "status": "requires_review" if inconsistent or ambiguous else "completed",
         "message": f"{len(comparisons)} checks: {inconsistent} inconsistent, {ambiguous} ambiguous."},
        {"id": "fraud", **timing, "status": "completed",
         "message": f"Risk {result['fraud_risk']}" + (f", index {score:.2f}." if score is not None else ".")},
        {"id": "coverage", **timing, "status": "completed",
         "message": "Recommendation: " + result["coverage_decision"].replace("_", " ") + "."},
        {"id": "recommendation", **timing, "status": "requires_review",
         "message": "Routed to " + result["route"].replace("_", " ") + ". An investigator must validate it."},
        {"id": "citations", **timing, "status": "completed" if not unresolved else "requires_review",
         "message": f"{len(result['citations'])} citations resolve to stored evidence."},
        {"id": "report", **timing, "status": "completed", "message": "Investigation report and decision letter drafted."},
    ]
    if started is not None:
        result["processing_ms"] = round((time.perf_counter() - started) * 1000)
    return {
        "findings": findings,
        "evidence_links": links,
        "investigation": {"status": decided["investigation"]["status"], "steps": steps, "result": result},
    }


def extraction_steps(run: dict, documents: dict, vision: dict, evidence: dict) -> list[dict]:
    """Turn the worker's stage timings into timeline steps, with outcomes taken from the run."""
    routes = run.get("document_routes", [])
    read = [route for route in routes if route["business_category"] != "vehicle_photo"]
    photos = [route for route in routes if route["business_category"] == "vehicle_photo"]
    failed_documents = [route for route in read if route["status"] in {"extraction_failed", "retrieval_failed", "unreadable"}]
    readers = sorted({reader for route in read for reader in route["readers"]})
    documents_step = documents | {
        "status": "requires_review" if failed_documents else "completed" if read else "skipped",
        "message": (f"{len(read)} documents read with {', '.join(readers) or 'no reader'}; "
                    f"{len(failed_documents)} need review.") if read else "No documents to read.",
    }
    vision_issue = any(issue["code"] == "vehicle_analysis_failed" for issue in run["issues"])
    analyzed = [route for route in photos if route["status"] == "extracted"]
    vision_step = vision | {
        "status": "skipped" if not photos else "requires_review" if vision_issue or len(analyzed) < len(photos) else "completed",
        "message": f"{len(analyzed)} of {len(photos)} vehicle photos fully analyzed." if photos else "No vehicle photos.",
    }
    observations = sum(item["kind"] == "observation" for item in run["evidence"])
    evidence_step = evidence | {"status": "completed",
                                "message": f"{observations} observations validated, {len(run['issues'])} issues."}
    return [documents_step, vision_step, evidence_step]
