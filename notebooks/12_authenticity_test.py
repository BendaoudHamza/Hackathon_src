from pathlib import Path
from backend.image_authenticity import analyze_authenticity

import json
import time

samples = (
    Path.home() /
    "Desktop/vericlaim/data/vision/samples"
)

results = []

for path in sorted(samples.iterdir()):

    if path.suffix.lower() not in {
        ".jpg", ".jpeg", ".png", ".webp"
    }:
        continue

    print("\nAnalyzing:", path.name)

    start = time.perf_counter()

    result = analyze_authenticity(path.read_bytes())

    result["filename"] = path.name

    result["processing_seconds"] = round(
        time.perf_counter() - start, 3
    )

    results.append(result)

    print("AI score:", round(result["ai_score"], 4))
    print("Human score:", round(result["human_score"], 4))
    print("Status:", result["status"])
    print("Metadata:", result["metadata"])

output = Path("outputs/authenticity")

output.mkdir(parents=True, exist_ok=True)

(output / "results.json").write_text(
    json.dumps(results, indent=4)
)

print("\nAUTHENTICITY TEST COMPLETED")
print("Results:", output)
