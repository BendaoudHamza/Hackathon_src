"""Extract traceable evidence from a local or Supabase claim without making a decision."""

import argparse
import json
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID
from zipfile import BadZipFile

from .claim_reader import ClaimError, read_zip
from .supabase_client import SupabaseError, SupabaseWorker
from .evidence import add_damage_observations, extract_case_evidence, official_evidence_store


def _write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=True, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _resolve_case(data_dir: Path, archive: Path | None, claim_id: str | None) -> Path:
    if archive is not None:
        case = read_zip(archive)
        key = str(UUID(case.manifest["claim_uuid"]))
        case_folder = data_dir / key
        if not case_folder.exists():
            data_dir.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(prefix=".incoming-case-", dir=data_dir) as temporary:
                incoming = Path(temporary) / key
                incoming.mkdir()
                shutil.copyfile(archive, incoming / "claim.zip")
                archived = read_zip(incoming / "claim.zip")
                if archived != case:
                    raise ClaimError("The source case changed during import.")
                # Keep files directly inspectable without extracting user-supplied archive paths.
                if archived.attachments:
                    (incoming / "attachments").mkdir()
                for attachment in archived.attachments:
                    item = attachment.metadata
                    filename = f"{UUID(item['attachment_id'])}.{item['file_extension']}"
                    (incoming / "attachments" / filename).write_bytes(attachment.data)
                if archived.policy_contract:
                    (incoming / "catalog").mkdir()
                    suffix = Path(archived.policy_contract.metadata["filename"]).suffix.lower()
                    (incoming / "catalog" / f"policy-contract{suffix}").write_bytes(archived.policy_contract.data)
                _write_json(incoming / "claim.json", archived.manifest)
                try:
                    incoming.rename(case_folder)
                except OSError:
                    if not case_folder.exists():
                        raise
        saved = case_folder / "claim.zip"
        if read_zip(saved) != case:
            raise ClaimError("This claim UUID is already archived with different content.")
        return saved

    try:
        key = str(UUID(claim_id or ""))
    except ValueError:
        matches = [entry for entry in data_dir.glob("*/claim.zip")
                   if read_zip(entry).manifest["claim_id"] == claim_id]
        if len(matches) != 1:
            raise ClaimError("Use the UUID when a claim reference is unavailable or ambiguous.")
        return matches[0]
    return data_dir / key / "claim.zip"


def _save_run(runs: Path, run: dict, compatible: dict) -> Path:
    runs.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".pending-run-", dir=runs) as temporary:
        pending = Path(temporary) / run["run_id"]
        pending.mkdir()
        _write_json(pending / "run.json", run)
        _write_json(pending / "evidence-store.json", compatible)
        report = runs / run["run_id"]
        pending.rename(report)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--zip", type=Path, help="Portable ZIP exported from the browser")
    source.add_argument("--claim-id", help="Reopen a local case by unique reference or internal UUID")
    source.add_argument("--supabase-claim-id", help="Extract and save observations for a submitted Supabase claim UUID")
    source.add_argument("--publish-run", type=Path, help="Retry saving an already extracted Supabase run")
    parser.add_argument("--data-dir", type=Path, default=Path("data/raw/vericlaim"))
    parser.add_argument("--ocr-engine", choices=("paddle", "windows"), default="paddle")
    parser.add_argument("--damage-json", type=Path, help="Normalized detections for a locally archived case")
    parser.add_argument("--vision", action="store_true")
    args = parser.parse_args()

    if args.vision and (args.damage_json or args.publish_run):
        parser.error("Incompatible vision options")
    if (args.supabase_claim_id or args.publish_run) and args.damage_json:
        parser.error("--damage-json requires a local case")
    try:
        if args.publish_run:
            run = json.loads(args.publish_run.read_text(encoding="utf-8"))
            official_evidence_store(run)
            SupabaseWorker.from_environment().publish_evidence(run)
            print("Saved EvidenceStore run " + run["run_id"] + " to Supabase.")
            return 0
        if args.supabase_claim_id:
            from .evidence_worker import process_next

            run = process_next(SupabaseWorker.from_environment(), claim_id=args.supabase_claim_id,
                               ocr_engine=args.ocr_engine)
            if run is None:
                print("No queued extraction for this claim. Check Evidence explorer for its status.")
                return 0
            runs = args.data_dir / str(UUID(run["claim_uuid"])) / "runs"
            report = _save_run(runs, run, official_evidence_store(run))
            print(f"Saved and verified Supabase evidence: {report / 'evidence-store.json'}")
            return 0
        saved = _resolve_case(args.data_dir, args.zip, args.claim_id)
        case = read_zip(saved)
        runs = saved.parent / "runs"
        run = extract_case_evidence(case, ocr_engine=args.ocr_engine)
        if args.damage_json:
            detections = json.loads(args.damage_json.read_text(encoding="utf-8"))
            if not isinstance(detections, list):
                raise ValueError("Vehicle detections must be a JSON array.")
            add_damage_observations(run, case, detections)
        if args.vision:
            from .vision_integration import analyze_vehicle_photos
            analyze_vehicle_photos(run, case)

        report = _save_run(runs, run, official_evidence_store(run))
        print(json.dumps({
            "claim_id": run["claim_id"], "claim_uuid": run["claim_uuid"],
            "attachments": [{
                "filename": evidence.metadata["filename"], "category": evidence.metadata["category"],
                "mime_type": evidence.metadata["mime_type"], "sha256_verified": evidence.sha256_verified,
            } for evidence in case.attachments],
            "supabase_saved": False,
            "run": str(report / "run.json"), "evidence_store": str(report / "evidence-store.json"),
            "observations": [{"field": record["field"], "value": record["value"],
                              "source": record["source_ref"], "location": record["location"]}
                             for record in run["evidence"]],
            "issues": run["issues"],
        }, indent=2, ensure_ascii=True))
    except (BadZipFile, OSError, ValueError, KeyError, TypeError, SupabaseError, ImportError) as error:
        print(f"Could not extract or save the claim evidence: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
