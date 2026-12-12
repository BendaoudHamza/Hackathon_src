from pathlib import Path
import json

ROOT = Path(__file__).resolve().parents[1]

source = ROOT / "outputs/vision/fusion/fusion_evidence.json"

data = json.loads(source.read_text())

COMPATIBILITY = {
    "shattered_glass": {
        "windshield",
        "back-windshield",
        "front-window",
        "back-window"
    },
    "broken_lamp": {
        "headlight",
        "tail-light"
    },
    "flat_tire": {
        "front-wheel",
        "back-wheel"
    }
}

MIN_DAMAGE_CONF = 0.60
MIN_PANEL_CONF = 0.50
MIN_OVERLAP = 0.40
MIN_MARGIN = 0.10

for image in data:

    print("\nImage:", image["image"])

    for finding in image["findings"]:

        damage = finding["damage_type"]
        confidence = finding["damage_confidence"]

        flags = []

        if confidence < MIN_DAMAGE_CONF:
            flags.append("low_damage_confidence")

        allowed = COMPATIBILITY.get(damage)

        valid = []

        for candidate in finding["panel_candidates"]:

            if allowed is not None:
                if candidate["component"] not in allowed:
                    continue

            if candidate["panel_confidence"] < MIN_PANEL_CONF:
                continue

            if candidate["overlap"] < MIN_OVERLAP:
                continue

            valid.append(candidate)

        valid.sort(
            key=lambda x: x["overlap"],
            reverse=True
        )

        finding["original_component"] = finding["component"]

        finding["component"] = None
        finding["association_status"] = "unresolved"
        finding["validated_overlap"] = None
        finding["panel_confidence"] = None

        if valid:

            best = valid[0]

            ambiguous = (
                len(valid) > 1
                and best["overlap"] - valid[1]["overlap"] < MIN_MARGIN
            )

            if ambiguous:
                flags.append("ambiguous_component")
            else:
                finding["component"] = best["component"]
                finding["validated_overlap"] = best["overlap"]
                finding["panel_confidence"] = best["panel_confidence"]
                finding["association_status"] = "provisional"

        else:
            flags.append("no_reliable_component")

        finding["validation_flags"] = flags

        # Experimental evidence is not automatically approved.
        finding["requires_review"] = True

        print(
            damage,
            "->",
            finding["component"],
            "| Confidence:", confidence,
            "| Flags:", flags
        )

    image["human_review_required"] = True

output = source.parent / "fusion_evidence_v2.json"

output.write_text(json.dumps(data, indent=4))

print("\nValidated evidence saved:", output)
