from io import BytesIO
from pathlib import Path
from collections import Counter
from PIL import Image, ImageOps
from functools import lru_cache

import hashlib
import torch

MODEL_ID = "Tamarillo/ai-image-forensics-guard-tiny"

RASTER_TYPES = {
    "image/jpeg", "image/png", "image/webp"
}


@lru_cache(maxsize=1)
def load_detector():

    from transformers import (
        AutoImageProcessor,
        AutoModelForImageClassification
    )

    processor = AutoImageProcessor.from_pretrained(
        MODEL_ID,
        trust_remote_code=False
    )

    model = AutoModelForImageClassification.from_pretrained(
        MODEL_ID,
        trust_remote_code=False,
        use_safetensors=True
    ).eval()

    return processor, model


def analyze_authenticity(data):

    with Image.open(BytesIO(data)) as original:

        if original.width * original.height > 25000000:
            raise ValueError("Image exceeds pixel limit")

        metadata = {
            "format": original.format,
            "width": original.width,
            "height": original.height,
            "exif_present": bool(original.getexif())
        }

        image = ImageOps.exif_transpose(original)
        image = image.convert("RGB")

    processor, model = load_detector()

    inputs = processor(
        images=image,
        return_tensors="pt"
    )

    with torch.inference_mode():
        logits = model(**inputs).logits[0]
        scores = torch.softmax(logits, dim=-1)

    result = {
        model.config.id2label[i].lower(): float(score)
        for i, score in enumerate(scores)
    }

    ai_score = result["artificial"]

    if ai_score >= 0.80:
        status = "possible_ai_generated"
    elif ai_score <= 0.20:
        status = "low_ai_generation_signal"
    else:
        status = "inconclusive"

    return {
        "ai_score": ai_score,
        "human_score": result["human"],
        "status": status,
        "metadata": metadata,
        "sha256": hashlib.sha256(data).hexdigest(),
        "model": MODEL_ID,
        "revision": getattr(model.config, "_commit_hash", None),
        "score_type": "uncalibrated_model_score",
        "requires_review": True
    }


def add_authenticity_evidence(run, case):

    from .evidence import observation, validate_run

    photos = [
        photo for photo in case.attachments
        if photo.metadata["category"] == "vehicle_photo"
        and photo.sha256_verified
        and photo.metadata["mime_type"] in RASTER_TYPES
    ]

    hashes = Counter(
        hashlib.sha256(photo.data).hexdigest()
        for photo in photos
    )

    for photo in photos:

        meta = photo.metadata
        attachment_id = meta["attachment_id"]

        try:
            result = analyze_authenticity(photo.data)

        except Exception as error:

            run["issues"].append({
                "code": "authenticity_analysis_failed",
                "attachment_id": attachment_id,
                "detail": type(error).__name__
            })

            continue

        result["exact_duplicate_in_claim"] = (
            hashes[result["sha256"]] > 1
        )

        observation(
            run,
            evidence_id=f"ev-authenticity-{attachment_id}",
            field="image_authenticity",
            value=result,
            source_type="image",
            source_ref=meta["filename"],
            attachment_id=attachment_id,
            summary=result["status"].replace("_", " "),
            method="ai_image_classification",
            model_version=MODEL_ID + "@" + (
                result["revision"] or "unknown"
            )
        )

    validate_run(
        run,
        {p.metadata["attachment_id"] for p in case.attachments}
    )
