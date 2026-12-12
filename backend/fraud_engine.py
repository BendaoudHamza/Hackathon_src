"""Explainable fraud triage based on structured evidence only."""

VERSION = "nova-risk-v2"
HIGH_THRESHOLD = 0.50


def assess_fraud(comparisons, observations, missing):
    groups = {}

    def add(group, label, weight, ids):
        entry = groups.setdefault(group, {
            "weight": 0.0,
            "labels": [],
            "evidence_ids": [],
        })

        entry["weight"] = max(entry["weight"], weight)
        entry["labels"].append(label)
        entry["evidence_ids"].extend(ids)

    for check in comparisons:
        if check["status"] != "inconsistent":
            continue

        label = check["label"]
        ids = check["evidence_ids"]

        if label in (
            "Accident date agreement",
            "Repair estimate chronology",
        ):
            add("temporal", label, 0.50, ids)

        elif "amount agreement" in label.lower():
            a = check.get("raw_left")
            b = check.get("raw_right")

            weight = 0.20

            if isinstance(a, dict) and isinstance(b, dict):
                x = a.get("amount")
                y = b.get("amount")

                if isinstance(x, (int, float)) and isinstance(y, (int, float)):
                    difference = abs(x - y)
                    relative = difference / max(abs(y), 1)

                    if difference > 50 and relative > 0.10:
                        weight = 0.50

            add("financial", label, weight, ids)

        elif label == "Policy identifier agreement":
            add("identity", label, 0.50, ids)

    authenticity = [
        e for e in observations
        if e["field"] == "image_authenticity"
    ]

    for evidence in authenticity:
        value = evidence["value"]

        if not isinstance(value, dict):
            continue

        if value.get("status") == "possible_ai_generated":
            add(
                "authenticity",
                "Possible AI-generated photograph",
                0.20,
                [evidence["evidence_id"]],
            )

        if value.get("exact_duplicate_in_claim"):
            add(
                "duplicate",
                "Repeated photograph within claim",
                0.10,
                [evidence["evidence_id"]],
            )

    score = round(min(
        1.0,
        sum(item["weight"] for item in groups.values())
    ), 2)

    required = {
        "Accident date agreement",
        "Repair amount agreement",
        "Repair estimate chronology",
        "Policy validity",
    }

    available = {
        c["label"] for c in comparisons
        if c["status"] != "ambiguous"
    }

    complete = (
        not missing
        and required.issubset(available)
        and not any(
            c["status"] == "ambiguous"
            for c in comparisons
        )
    )

    photos = {
        e["attachment_id"] for e in observations
        if e["field"] == "vehicle_analysis"
    }

    checked_photos = {
        e["attachment_id"] for e in authenticity
        if isinstance(e["value"], dict)
        and e["value"].get("status") in {
            "low_ai_generation_signal",
            "possible_ai_generated",
        }
    }

    if not photos.issubset(checked_photos):
        complete = False

    level = (
        "high" if score >= HIGH_THRESHOLD
        else "medium" if score > 0
        else "low" if complete
        else "unknown"
    )

    signals = [
        {
            "label": " / ".join(dict.fromkeys(item["labels"]))
                     + f" (+{item['weight']:.2f})",
            "evidence_ids": list(dict.fromkeys(item["evidence_ids"])),
        }
        for item in groups.values()
    ]

    return {
        "score": score,
        "level": level,
        "signals": signals,
        "complete": complete,
        "breakdown": groups,
    }
