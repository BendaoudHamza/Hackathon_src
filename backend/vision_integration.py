
from functools import lru_cache

from .vehicle_analyzer import VehicleAnalyzer, add_vehicle_evidence
from .image_authenticity import add_authenticity_evidence
from .evidence import validate_run


@lru_cache(maxsize=1)
def get_vehicle_analyzer():
    return VehicleAnalyzer()


def analyze_vehicle_photos(run, case):

    photos = {
        p.metadata["attachment_id"]: p
        for p in case.attachments
        if p.metadata["category"] == "vehicle_photo"
    }

    if photos:
        print("[VISION] Analyzing vehicle photographs...", flush=True)

        try:
            analyzer = get_vehicle_analyzer()
            add_vehicle_evidence(run, case, analyzer)
        except (ImportError, OSError, RuntimeError, ValueError) as error:
            run["issues"].append({
                "code": "vehicle_analysis_failed",
                "attachment_id": None,
                "detail": type(error).__name__
            })

        print("[VISION] Checking image authenticity...", flush=True)
        add_authenticity_evidence(run, case)

    for route in run.get("document_routes", []):

        if route["business_category"] != "vehicle_photo":
            continue

        aid = route["attachment_id"]

        fields = {
            item["field"]
            for item in run["evidence"]
            if item["attachment_id"] == aid
        }

        readers = []

        if "vehicle_analysis" in fields:
            readers.append("vehicle_damage_detector")

        if "image_authenticity" in fields:
            readers.append("ai_image_classification")

        route["readers"] = readers

        route["sha256_verified"] = bool(
            aid in photos and photos[aid].sha256_verified
        )

        route["status"] = (
            "extracted" if len(readers) == 2
            else "partial" if readers
            else "needs_review"
        )

    validate_run(
        run,
        {p.metadata["attachment_id"] for p in case.attachments}
    )

    print("[VISION] Analysis finished.", flush=True)

    return run
