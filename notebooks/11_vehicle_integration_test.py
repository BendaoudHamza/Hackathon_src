from pathlib import Path
from uuid import uuid4
import hashlib
import mimetypes
import json

from backend.claim_reader import ClaimCase, _verify_file

from backend.evidence import (
    new_run,
    official_evidence_store
)

from backend.vehicle_analyzer import add_vehicle_evidence

ROOT = Path(__file__).resolve().parents[1]

samples = ROOT / "outputs/test_images"

attachments = []

for path in sorted(samples.iterdir()):

    if path.suffix.lower() not in {
        ".jpg", ".jpeg", ".png", ".webp"
    }:
        continue

    data = path.read_bytes()

    metadata = {
        "attachment_id": str(uuid4()),
        "filename": path.name,
        "category": "vehicle_photo",
        "mime_type": mimetypes.guess_type(path.name)[0],
        "file_extension": path.suffix[1:].lower(),
        "file_size": len(data),
        "sha256": hashlib.sha256(data).hexdigest()
    }

    attachments.append(_verify_file(metadata, data))

assert attachments, "No sample images found"

manifest = {
    "claim_id": "NOVA-VISION-TEST",
    "claim_uuid": str(uuid4())
}

case = ClaimCase(
    manifest,
    tuple(attachments),
    None
)

run = new_run(manifest)

detections = add_vehicle_evidence(run, case)

store = official_evidence_store(run)

output = ROOT / "outputs/integration"
output.mkdir(parents=True, exist_ok=True)

(output / "run.json").write_text(
    json.dumps(run, indent=4, allow_nan=False)
)

(output / "evidence-store.json").write_text(
    json.dumps(store, indent=4, allow_nan=False)
)

(output / "detections.json").write_text(
    json.dumps(detections, indent=4, allow_nan=False)
)

print("\n===== NOVA INTEGRATION TEST =====")
print("Verified photographs:", len(attachments))
print("Damage detections:", len(detections))
print("Total evidence records:", len(run["evidence"]))
print("Issues:", run["issues"])

for item in detections:

    print(
        item["label"],
        "|", item["part"],
        "|", round(item["confidence"], 3),
        "|", item["bbox"]
    )

summaries = [
    e for e in run["evidence"]
    if e["field"] == "vehicle_analysis"
]

assert len(summaries) == len(attachments), (
    "Not all photos were analyzed"
)

for item in detections:
    assert item["requires_review"] is True

print("\nPASS: Vehicle attachment verification")
print("PASS: Evidence interface")
print("PASS: Official JSON schema")
print("PASS: Human review safeguards")

print("\nResults:", output)
