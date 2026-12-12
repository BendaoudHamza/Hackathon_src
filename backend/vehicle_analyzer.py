from io import BytesIO
from pathlib import Path
from PIL import Image, ImageOps

import math
import numpy as np

from .evidence import (
    observation,
    add_damage_observations,
    validate_run
)

COMPATIBILITY = {
    "shattered_glass": {
        "windshield", "back-windshield",
        "front-window", "back-window"
    },
    "broken_lamp": {"headlight", "tail-light"},
    "flat_tire": {"front-wheel", "back-wheel"}
}

RASTER_TYPES = {
    "image/jpeg", "image/png", "image/webp"
}


class VehicleAnalyzer:

    def __init__(self):

        import torch
        from ultralytics import YOLO
        from huggingface_hub import hf_hub_download

        self.device = (
            "mps" if torch.backends.mps.is_available()
            else "cpu"
        )

        damage_weights = hf_hub_download(
            repo_id="shanexf/car-damage-yolo11m-ft",
            filename="damage_best.pt",
            local_files_only=True
        )

        panel_weights = hf_hub_download(
            repo_id="shanexf/car-panel-yolo11s-seg-scratch",
            filename="panel_best.pt",
            local_files_only=True
        )

        self.damage_model = YOLO(damage_weights)
        self.panel_model = YOLO(panel_weights)

        self.version = (
            "nova-fusion-v2:"
            + Path(damage_weights).parent.name[:12]
            + ":"
            + Path(panel_weights).parent.name[:12]
        )

        print("Vehicle models loaded:", self.device)

    def analyze(self, data, attachment_id):

        with Image.open(BytesIO(data)) as original:

            if original.width * original.height > 25000000:
                raise ValueError("Image exceeds pixel limit")

            image = ImageOps.exif_transpose(original)
            image = image.convert("RGB")
            image.thumbnail((1600, 1600))

        W, H = image.size

        damage = self.damage_model.predict(
            source=image,
            conf=0.25,
            imgsz=640,
            max_det=15,
            device=self.device,
            verbose=False
        )[0]

        panels = self.panel_model.predict(
            source=image,
            conf=0.25,
            imgsz=768,
            retina_masks=True,
            device=self.device,
            verbose=False
        )[0]

        panel_data = []

        if panels.masks is not None:

            masks = panels.masks.data.cpu().numpy()

            if masks.shape[1:] != (H, W):
                raise ValueError("Panel mask dimensions mismatch")

            for box, mask in zip(panels.boxes, masks):

                panel_data.append({
                    "component": panels.names[int(box.cls.item())],
                    "confidence": float(box.conf.item()),
                    "mask": mask
                })

        detections = []

        for box in damage.boxes:

            coords = box.xyxy[0].tolist()

            x1 = max(0, math.floor(coords[0]))
            y1 = max(0, math.floor(coords[1]))
            x2 = min(W, math.ceil(coords[2]))
            y2 = min(H, math.ceil(coords[3]))

            area = (x2 - x1) * (y2 - y1)

            if area <= 0 or x2 <= x1 or y2 <= y1:
                continue

            label = damage.names[int(box.cls.item())]
            confidence = float(box.conf.item())

            allowed = COMPATIBILITY.get(label)

            candidates = []
            flags = []

            if confidence < 0.60:
                flags.append("low_damage_confidence")

            for panel in panel_data:

                overlap = np.count_nonzero(
                    panel["mask"][y1:y2, x1:x2]
                ) / area

                if allowed is not None:
                    if panel["component"] not in allowed:
                        continue

                if panel["confidence"] < 0.50:
                    continue

                if overlap < 0.40:
                    continue

                candidates.append({
                    "component": panel["component"],
                    "panel_confidence": panel["confidence"],
                    "overlap": float(overlap)
                })

            candidates.sort(
                key=lambda p: p["overlap"],
                reverse=True
            )

            best = None

            if not candidates:
                flags.append("no_reliable_component")

            elif (
                len(candidates) > 1
                and candidates[0]["overlap"]
                - candidates[1]["overlap"] < 0.10
            ):
                flags.append("ambiguous_component")

            else:
                best = candidates[0]

            detections.append({
                "attachment_id": attachment_id,
                "label": label,
                "part": best["component"] if best else None,
                "confidence": confidence,

                "bbox": [
                    x1 / W,
                    y1 / H,
                    (x2 - x1) / W,
                    (y2 - y1) / H
                ],

                "model_version": self.version,

                "panel_confidence": (
                    best["panel_confidence"] if best else None
                ),

                "spatial_overlap": (
                    best["overlap"] if best else None
                ),

                "validation_flags": flags,

                "association_status": (
                    "provisional" if best else "unresolved"
                ),

                "requires_review": True
            })

        return detections


def add_vehicle_evidence(run, case, analyzer=None):

    all_detections = []

    for photo in case.attachments:

        meta = photo.metadata

        if meta["category"] != "vehicle_photo":
            continue

        attachment_id = meta["attachment_id"]

        if not photo.sha256_verified:
            run["issues"].append({
                "code": "unverified_vehicle_photo",
                "attachment_id": attachment_id
            })
            continue

        if meta["mime_type"] not in RASTER_TYPES:
            run["issues"].append({
                "code": "unsupported_vehicle_image",
                "attachment_id": attachment_id
            })
            continue

        try:

            if analyzer is None:
                analyzer = VehicleAnalyzer()

            detections = analyzer.analyze(
                photo.data, attachment_id
            )

        except (ImportError, OSError, RuntimeError, ValueError) as error:

            run["issues"].append({
                "code": "vehicle_analysis_failed",
                "attachment_id": attachment_id,
                "detail": type(error).__name__
            })

            continue

        all_detections.extend(detections)

        observation(
            run,
            evidence_id=f"ev-vehicle-analysis-{attachment_id}",
            field="vehicle_analysis",
            value={
                "detections": len(detections),
                "requires_review": True,
                "status": (
                    "possible_damage_detected"
                    if detections else "no_detection"
                )
            },
            source_type="image",
            source_ref=meta["filename"],
            attachment_id=attachment_id,
            summary="Experimental vehicle image analysis",
            method="nova_vehicle_analyzer",
            model_version=analyzer.version
        )

    start = len(run["evidence"])

    add_damage_observations(
        run, case, all_detections
    )

    # Preserve our uncertainty information.
    records = run["evidence"][start:]

    for record, detection in zip(records, all_detections):

        for key in (
            "panel_confidence",
            "spatial_overlap",
            "validation_flags",
            "association_status",
            "requires_review"
        ):
            record["value"][key] = detection[key]

        record["value"]["confidence_type"] = (
            "uncalibrated_model_score"
        )

    validate_run(
        run,
        {p.metadata["attachment_id"] for p in case.attachments}
    )

    return all_detections
