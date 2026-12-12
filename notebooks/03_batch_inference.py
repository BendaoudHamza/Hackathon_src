
from ultralytics import YOLO
from huggingface_hub import hf_hub_download
from pathlib import Path
import torch
import json
import csv

ROOT = Path(__file__).resolve().parents[1]

# Load the pretrained model from the local cache
model_path = hf_hub_download(
    repo_id="vineetsarpal/yolov11n-car-damage",
    filename="best.pt",
    local_files_only=True
)

model = YOLO(model_path)

device = "mps" if torch.backends.mps.is_available() else "cpu"

# Input and output directories
input_dir = ROOT / "data/vision/vehide_samples"
output_dir = ROOT / "outputs/vision/baseline"

output_dir.mkdir(parents=True, exist_ok=True)

# Collect photographs
images = sorted(
    p for p in input_dir.iterdir()
    if p.suffix.lower() in [".jpg", ".jpeg", ".png"]
)

assert images, "No images found!"

print("Total images:", len(images))
print("Device:", device)

records = []
evidence = []

# Perform inference
for image_path in images:

    result = model.predict(
        source=str(image_path),
        imgsz=640,
        conf=0.25,
        device=device,
        verbose=False
    )[0]

    detections = []

    for box in result.boxes:

        class_id = int(box.cls.item())

        detection = {
            "damage_type": result.names[class_id],
            "confidence": round(box.conf.item(), 4),
            "bounding_box": box.xyxy[0].tolist()
        }

        detections.append(detection)

        records.append({
            "image": image_path.name,
            "damage_type": detection["damage_type"],
            "confidence": detection["confidence"],
            "inference_ms": result.speed["inference"]
        })

    if not detections:
        records.append({
            "image": image_path.name,
            "damage_type": "No detection",
            "confidence": None,
            "inference_ms": result.speed["inference"]
        })

    evidence.append({
        "image": image_path.name,
        "detections": detections
    })

    result.save(
        filename=str(output_dir / f"{image_path.stem}_pred.jpg")
    )

    print(image_path.name, len(detections), "detections")

# Export CSV
with open(output_dir / "results.csv", "w", newline="") as f:

    writer = csv.DictWriter(
        f,
        fieldnames=[
            "image",
            "damage_type",
            "confidence",
            "inference_ms"
        ]
    )

    writer.writeheader()
    writer.writerows(records)

# Export JSON
with open(output_dir / "evidence.json", "w") as f:
    json.dump(evidence, f, indent=4)

print("Analysis completed successfully!")
