import json
import sys
from pathlib import Path

from .claim_reader import read_zip
from .evidence import extract_case_evidence, official_evidence_store
from .vision_integration import analyze_vehicle_photos


def main():
    source = Path(sys.argv[1])
    destination = Path(sys.argv[2])

    case = read_zip(source)

    print("[LOCAL] Extracting documents...", flush=True)
    run = extract_case_evidence(case, ocr_engine="paddle")

    print("[LOCAL] Running computer vision...", flush=True)
    analyze_vehicle_photos(run, case)

    from .decision_engine import assess_claim

    print("[LOCAL] Evaluating claim consistency...", flush=True)
    assess_claim(run)

    destination.write_text(
        json.dumps(run, indent=2, ensure_ascii=False),
        encoding="utf-8"
    )

    print("[LOCAL] Evidence report completed.", flush=True)


if __name__ == "__main__":
    main()
