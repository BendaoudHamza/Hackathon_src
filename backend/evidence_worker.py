"""Process the document-extraction jobs created by the Supabase Submit transaction."""

import argparse
import os
import signal
import sys
import time
from importlib.util import find_spec
from threading import Event, Thread
from uuid import UUID

from .claim_decision import Stopwatch, decide, extraction_steps
from .claim_reader import ClaimError, read_supabase
from .document_fields import DOCUMENT_CATEGORIES
from .estimate import paddle_models_cached
from .evidence import extract_case_evidence, get_ocr_reader, official_evidence_store
from .supabase_client import SupabaseError, SupabaseWorker

DECISION_MIGRATION = "supabase/migrations/202612120001_vericlaim_claim_decisions.sql"
RECORD_KEYS = ("evidence_id", "kind", "field", "value", "source_type", "source_ref", "attachment_id",
               "location", "original_text", "summary", "method", "confidence", "model_version")


def _commit(worker: SupabaseWorker, token: str, run: dict, decision: dict) -> dict:
    try:
        return worker.complete_evidence_job_with_decision(token, run, decision)
    except SupabaseError as error:
        if error.status != 404:
            raise
        print(f"[DECISION] Apply {DECISION_MIGRATION} to store decisions. Saving the extraction only.",
              file=sys.stderr, flush=True)
        return worker.complete_evidence_job(token, run)


def process_next(worker: SupabaseWorker, *, claim_id: str | None = None,
                 ocr_engine: str = "paddle") -> dict | None:
    job = worker.take_evidence_job(str(UUID(claim_id)) if claim_id else None)
    if not job:
        return None
    claim_uuid, token = job["claim_id"], job["lease_token"]
    started = time.perf_counter()
    timings: dict[str, int] = {}

    def lap(name: str, since: float) -> float:
        timings[name] = round((time.perf_counter() - since) * 1000)
        return time.perf_counter()

    try:
        mark = time.perf_counter()
        case = read_supabase(
            worker, claim_uuid, attachment_categories=DOCUMENT_CATEGORIES | {"vehicle_photo"}, allow_partial=True,
        )
        mark = lap("download", mark)
        documents = Stopwatch("documents")
        run = extract_case_evidence(case, ocr_engine=ocr_engine)
        documents = documents.step()
        mark = lap("documents", mark)
        from .vision_integration import analyze_vehicle_photos

        vision = Stopwatch("vision")
        analyze_vehicle_photos(run, case)
        vision = vision.step()
        mark = lap("vision", mark)

        evidence = Stopwatch("evidence")
        run["run_id"] = job["run_id"]
        official_evidence_store(run)
        decision = decide(run, extraction_steps(run, documents, vision, evidence.step()), started=started)
        mark = lap("decision", mark)
        try:
            stored = _commit(worker, token, run, decision)
        except SupabaseError:
            # Completion plus the evidence and decision writes is one idempotent SQL transaction.
            stored = _commit(worker, token, run, decision)
        lap("commit", mark)
        timings["total"] = round((time.perf_counter() - started) * 1000)
        print("[TIMING] " + " · ".join(f"{name} {value} ms" for name, value in timings.items()), flush=True)
        return stored | {"decision_payload": decision, "timings": timings}
    except Exception:
        try:
            worker.fail_evidence_job(claim_uuid, token)
        except SupabaseError:
            print("Unable to release the extraction lease. The queue will recover it.", file=sys.stderr)
        raise


def decide_stored(worker: SupabaseWorker, claim_id: str) -> dict:
    """Run the decision engine again on a claim's stored observations, without new extraction."""
    claim_id = str(UUID(claim_id))
    jobs = worker.select("evidence_jobs", "run_id,status,document_routes", claim_id=f"eq.{claim_id}")
    if len(jobs) != 1 or jobs[0]["status"] != "completed":
        raise ClaimError("Only a claim whose extraction completed can be decided from stored evidence.")
    run_id = jobs[0]["run_id"]
    runs = worker.select("investigation_runs", "run_id,created_at,issues", run_id=f"eq.{run_id}")
    claims = worker.select("claims", "claim_id", id=f"eq.{claim_id}")
    observations = worker.select("evidence", ",".join(RECORD_KEYS), run_id=f"eq.{run_id}",
                                 kind="eq.observation", order="created_at.asc,evidence_id.asc")
    if len(runs) != 1 or len(claims) != 1 or not observations:
        raise ClaimError("The stored extraction run is incomplete.")
    run = {
        "schema_version": "1.0", "run_id": run_id, "claim_uuid": claim_id, "claim_id": claims[0]["claim_id"],
        "created_at": runs[0]["created_at"], "evidence": observations, "evidence_links": [],
        "issues": runs[0]["issues"], "document_routes": jobs[0]["document_routes"],
    }
    blank = [{"id": stage} for stage in ("documents", "vision", "evidence")]
    decision = decide(run, extraction_steps(run, *blank))
    return {"claim_id": run["claim_id"], "stored": worker.record_claim_decision(run, decision),
            "decision_payload": decision}


def decide_all_stored(worker: SupabaseWorker) -> int:
    """Backfill decisions for every completed extraction whose investigation has no result yet."""
    completed = {row["claim_id"] for row in worker.select("evidence_jobs", "claim_id", status="eq.completed")}
    decided = {row["claim_id"] for row in worker.select("investigations", "claim_id", result="not.is.null")}
    failures = 0
    for claim_id in sorted(completed - decided):
        try:
            outcome = decide_stored(worker, claim_id)
            result = outcome["decision_payload"]["investigation"]["result"] or {}
            print(f"Decided {outcome['claim_id']}: {result.get('coverage_decision', 'failed')}, "
                  f"{result.get('route', '-')}, risk {result.get('fraud_risk', '-')}.", flush=True)
        except (SupabaseError, ClaimError, ValueError, KeyError) as error:
            failures += 1
            print(f"Could not decide {claim_id} ({type(error).__name__}: {error}).", file=sys.stderr)
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--claim-id", help="Optional internal UUID for one queued claim")
    parser.add_argument("--ocr-engine", choices=("paddle", "windows"), default="paddle")
    parser.add_argument("--stop-on-stdin-close", action="store_true", help="Stop when the development server exits")
    parser.add_argument("--decide-stored", action="store_true",
                        help="Decide completed extractions that have no decision yet, then exit")
    args = parser.parse_args()
    if args.claim_id and not args.once:
        parser.error("--claim-id requires --once")
    try:
        worker = SupabaseWorker.from_environment()
    except (SupabaseError, ImportError) as error:
        print(f"Evidence worker could not start: {error}", file=sys.stderr)
        return 1
    if args.decide_stored:
        return decide_all_stored(worker)
    if args.stop_on_stdin_close and args.ocr_engine == "paddle" and (
        find_spec("paddle") is None or find_spec("paddleocr") is None
    ):
        print("Install the Python dependencies in backend/requirements.txt and backend/requirements-ocr.txt.",
              file=sys.stderr)
        return 1

    stop = Event()
    if args.stop_on_stdin_close:
        def wait_for_parent() -> None:
            try:
                while os.read(sys.stdin.fileno(), 1):
                    pass
            except OSError:
                pass
            finally:
                stop.set()

        Thread(target=wait_for_parent, daemon=True).start()
        for signum in (signal.SIGINT, signal.SIGTERM):
            signal.signal(signum, lambda *_: stop.set())

    try:
        if not args.once:
            if args.ocr_engine == "paddle" and paddle_models_cached():
                print("[OCR] Loading cached PaddleOCR models.", flush=True)
                try:
                    get_ocr_reader("paddle")
                except (ImportError, OSError, RuntimeError, ValueError) as error:
                    print(f"[OCR] Could not warm up PaddleOCR ({type(error).__name__}).", file=sys.stderr)
            print("[OCR] Worker started. Waiting for submitted claims.", flush=True)
        while not stop.is_set():
            try:
                run = process_next(worker, claim_id=args.claim_id, ocr_engine=args.ocr_engine)
                if run:
                    print(f"Verified {len(run['evidence'])} observations for {run['claim_id']} "
                          f"(run {run['run_id']}, {len(run['issues'])} issues).", flush=True)
                    if "decision" in run:
                        result = run["decision_payload"]["investigation"]["result"] or {}
                        print(f"[DECISION] {result.get('coverage_decision', 'failed')} · "
                              f"{result.get('route', '-')} · risk {result.get('fraud_risk', '-')} · "
                              f"{len(run['decision_payload']['findings'])} findings stored.", flush=True)
                elif args.once:
                    print("No queued extraction.")
            except (SupabaseError, ClaimError, ValueError, KeyError, RuntimeError, OSError) as error:
                print(f"Extraction job did not finish ({type(error).__name__}).", file=sys.stderr)
                if isinstance(error, SupabaseError):
                    print(str(error), file=sys.stderr)
                if args.once:
                    return 1
                run = None
            if args.once:
                return 0
            if run is None:
                stop.wait(2)
        return 0
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
