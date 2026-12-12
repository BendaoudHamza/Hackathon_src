from ultralytics import YOLO
from huggingface_hub import hf_hub_download
from pathlib import Path
import numpy as np
import torch
import json
import math

ROOT = Path(__file__).resolve().parents[1]

device = "mps" if torch.backends.mps.is_available() else "cpu"

# 1. Load both pretrained models

damage_weights = hf_hub_download(
    repo_id="shanexf/car-damage-yolo11m-ft",
    filename="damage_best.pt"
)

panel_weights = hf_hub_download(
    repo_id="shanexf/car-panel-yolo11s-seg-scratch",
    filename="panel_best.pt"
)

damage_model = YOLO(damage_weights)
panel_model = YOLO(panel_weights)

print("Damage classes:", damage_model.names)
print("Panel classes:", panel_model.names)

# 2. Prepare input and output

input_dir = ROOT / "data/vision/samples"
output_dir = ROOT / "outputs/vision/fusion"

output_dir.mkdir(parents=True, exist_ok=True)

images = sorted(
    p for p in input_dir.rglob("*")
    if p.is_file()
    and p.suffix.lower() in [".jpg", ".jpeg", ".png"]
)

assert images, "No photographs found!"

all_evidence = []

# 3. Analyze each photograph

for image in images:

    print("\nAnalyzing:", image.name)

    damage = damage_model.predict(
        source=str(image),
        conf=0.25,
        imgsz=640,
        device=device,
        verbose=False
    )[0]

    panels = panel_model.predict(
        source=str(image),
        conf=0.25,
        imgsz=768,
        retina_masks=True,
        device=device,
        verbose=False
    )[0]

    H, W = damage.orig_shape

    panel_data = []

    if panels.masks is not None:

        masks = panels.masks.data.cpu().numpy()

        assert masks.shape[1:] == (H, W)

        for box, mask in zip(panels.boxes, masks):

            panel_data.append({
                "name": panels.names[int(box.cls.item())],
                "confidence": float(box.conf.item()),
                "mask": mask
            })

    # 4. Spatial matching

    findings = []

    for box in damage.boxes:

        coords = box.xyxy[0].tolist()

        x1 = max(0, math.floor(coords[0]))
        y1 = max(0, math.floor(coords[1]))
        x2 = min(W, math.ceil(coords[2]))
        y2 = min(H, math.ceil(coords[3]))

        area = (x2 - x1) * (y2 - y1)

        if area <= 0:
            continue

        candidates = []

        for panel in panel_data:

            intersection = np.count_nonzero(
                panel["mask"][y1:y2, x1:x2]
            )

            overlap = intersection / area

            candidates.append({
                "component": panel["name"],
                "panel_confidence": panel["confidence"],
                "overlap": float(overlap)
            })

        candidates.sort(
            key=lambda p: p["overlap"],
            reverse=True
        )

        best = candidates[0] if candidates else None

        assigned = None
        status = "unassigned"

        if best and best["overlap"] >= 0.20:

            assigned = best["component"]
            status = "matched"

            if len(candidates) > 1:
                margin = (
                    best["overlap"]
                    - candidates[1]["overlap"]
                )

                if margin < 0.10:
                    assigned = None
                    status = "ambiguous"

        confidence = float(box.conf.item())

        finding = {
            "damage_type": damage.names[int(box.cls.item())],
            "damage_confidence": round(confidence, 4),
            "component": assigned,
            "bounding_box": coords,
            "spatial_overlap": round(
                best["overlap"], 4
            ) if best else 0.0,
            "panel_candidates": candidates[:3],
            "association_status": status,
            "requires_review": (
                confidence < 0.50
                or status != "matched"
            )
        }

        findings.append(finding)

        print(
            finding["damage_type"],
            "->",
            finding["component"],
            "| Confidence:", finding["damage_confidence"],
            "| Overlap:", finding["spatial_overlap"]
        )

    # 5. Save visual results

    damage.save(
        filename=str(
            output_dir / f"{image.stem}_damage.jpg"
        )
    )

    panels.save(
        filename=str(
            output_dir / f"{image.stem}_panels.jpg"
        )
    )

    all_evidence.append({
        "image": image.name,
        "image_width": W,
        "image_height": H,
        "number_of_panels": len(panel_data),
        "number_of_detections": len(findings),
        "findings": findings,
        "human_review_required": True
    })

# 6. Export structured evidence

json_path = output_dir / "fusion_evidence.json"

with open(json_path, "w") as file:
    json.dump(all_evidence, file, indent=4)

print("\nFusion completed successfully!")
print("Evidence saved:", json_path)
