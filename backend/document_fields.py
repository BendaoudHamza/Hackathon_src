"""Fields extracted from document labels and structured JSON."""

import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from .estimate import CURRENCY, MONEY, SourceLine, currency_from_text, estimate_total, normalize_label, parse_amount

DOCUMENT_CATEGORIES = frozenset({"repair_estimate", "accident_declaration", "policy_document", "supporting_document"})
DESCRIPTION_LABEL = r"(?:circonstances(?: declarees| du sinistre)?|description(?: du sinistre| de l['’]accident)?|observations|circumstances)"

ESTIMATE = (
    ("repair_estimate_reference", r"(?:reference|(?:numero|n[°o])\s*(?:de\s+)?devis|estimate\s*(?:no|number))"),
    ("repair_estimate_date", r"(?:date(?:\s+(?:du|de)\s+devis)?|devis\s+du|estimate date)"),
    ("repair_scope", r"(?:zone|travaux(?:\s+a\s+realiser)?|reparations|description\s+des\s+travaux|repair scope)"),
    ("repair_shop", r"(?:garage|reparateur|atelier|repair shop)"),
    ("estimate_vehicle", r"(?:vehicule|vehicle)"),
    ("estimate_registration", r"(?:immatriculation|plaque|registration)"),
)
ACCIDENT = (
    ("reported_accident_date", r"(?:date\s+(?:de\s+l['’]accident|du\s+sinistre|du\s+constat)|accident date)"),
    # The Latin recognizer can render accented characters as Ø or omit them.
    ("reported_claim_amount", r"(?:montant\s+(?:d[eø]clar[ex]|estime|du\s+sinistre)|estimation\s+des\s+dommages|declared amount|estimated amount)"),
    ("reported_policy_id", r"(?:(?:nume?ro|n[°o])\s*(?:de\s+)?(?:police|contrat)|(?:police|contrat)(?:\s+d['’]assurance)?|policy(?: number| id)?)"),
    ("reported_accident_time", r"(?:heure(?:\s+de\s+l['’]accident)?|accident time)"),
    ("reported_accident_location", r"(?:lieu(?:\s+(?:de\s+l['’]accident|du\s+sinistre))?|accident location)"),
    ("reported_circumstances", DESCRIPTION_LABEL),
    ("report_reference", r"(?:(?:reference|numero|n[°o])\s*(?:du\s+)?(?:constat|rapport)|report number)"),
    ("reported_registration", r"(?:immatriculation(?:\s+[ab])?|plaque|registration)"),
)
POLICY = (
    ("document_policy_id", r"(?:(?:numero|n[°o])\s*(?:de\s+)?(?:police|contrat)|policy number|policy id)"),
    ("document_insured_name", r"(?:assure|souscripteur|insured(?: name)?|policyholder)"),
    ("document_policy_start", r"(?:date d['’]effet|prise d['’]effet|debut de validite|effective from)"),
    ("document_policy_end", r"(?:date d['’]expiration|fin de validite|echeance|effective to|expires)"),
    ("document_policy_coverage", r"(?:garanties(?:\s+souscrites)?|couverture|coverage)"),
    ("document_policy_exclusion", r"(?:exclusions?|exclusion de garantie)"),
    ("document_policy_deductible", r"(?:franchise|deductible)"),
    ("document_policy_vehicle", r"(?:vehicule(?:\s+assure)?|insured vehicle)"),
    ("document_policy_registration", r"(?:immatriculation|plaque|registration)"),
)
RULES = {
    "repair_estimate": ESTIMATE,
    "accident_declaration": ACCIDENT,
    "policy_document": POLICY,
    "supporting_document": ACCIDENT + POLICY,
}
DATE_FIELDS = {"repair_estimate_date", "reported_accident_date", "document_policy_start", "document_policy_end"}
DESCRIPTION_HEADING = re.compile(DESCRIPTION_LABEL + r"\s*:?")
DESCRIPTION_END = re.compile(r"^(?:montant|date|lieu|type|police|vehicule|pieces jointes|signature|document fictif)\b")
QUOTE_REFERENCE = re.compile(
    r"(?:^|[|;])\s*(?:devis\s*(?:n[°ºo.]|num[eé]ro|r[eé]f[eé]rence)|quote\s*(?:ref(?:erence)?|no\.?|#))"
    r"\s*[:#]?\s*([a-z0-9][a-z0-9./-]*)\b", re.IGNORECASE,
)
REPAIR_HEADING = re.compile(r"^(?:travaux prevus|travaux a realiser|designation(?: des travaux)?|repair items)\b")
PRICE_HEADING = re.compile(r"^montant(?:\s+(ht|ttc))?(?:\s*\(.*\))?$")
REPAIR_TABLE_END = re.compile(r"^(?:sous[- ]total|total|tva|taxe|document fictif)\b")
PRICE_CELL = re.compile(MONEY.pattern + r"\s*(?:" + CURRENCY.pattern + r")?", re.IGNORECASE)


@dataclass(frozen=True)
class Field:
    name: str
    value: Any
    source: SourceLine


def _combined_source(lines: list[SourceLine]) -> SourceLine:
    first = lines[0]
    location = dict(first.location)
    ocr_lines = [
        number for item in lines
        for number in item.location.get("ocr_lines", [item.location.get("ocr_line")])
        if number is not None
    ]
    if len(ocr_lines) > 1:
        location.pop("ocr_line", None)
        location["ocr_lines"] = ocr_lines
    if len(lines) > 1 and "line" in first.location and "line" in lines[-1].location:
        location["line_end"] = lines[-1].location["line"]
    boxes = [item.location.get("bbox") for item in lines]
    if all(boxes):
        x = min(box[0] for box in boxes)
        y = min(box[1] for box in boxes)
        right = max(box[0] + box[2] for box in boxes)
        bottom = max(box[1] + box[3] for box in boxes)
        location["bbox"] = [x, y, right - x, bottom - y]
    else:
        location.pop("bbox", None)
    scores = [item.confidence for item in lines if item.confidence is not None]
    return SourceLine("\n".join(item.text for item in lines), location, first.method,
                      min(scores) if len(scores) == len(lines) else None, first.model_version)


def _description_section(lines: list[SourceLine]) -> Field | None:
    for index, heading in enumerate(lines):
        if not DESCRIPTION_HEADING.fullmatch(normalize_label(heading.text).strip()):
            continue
        body = []
        previous = heading
        for line in lines[index + 1:]:
            if line.location.get("page") != heading.location.get("page"):
                break
            if DESCRIPTION_END.match(normalize_label(line.text).strip()):
                break
            last_box, box = previous.location.get("bbox"), line.location.get("bbox")
            if last_box and box and box[1] - (last_box[1] + last_box[3]) > 3 * max(last_box[3], box[3]):
                break
            body.append(line)
            previous = line
        value = " ".join(line.text.strip() for line in body)
        if 0 < len(value) <= 2000:
            return Field("reported_circumstances", value, _combined_source(body))
    return None


def _repair_blocks(lines: list[SourceLine]):
    rows = []
    page = None
    active = False
    basis = None
    for line in lines:
        label = normalize_label(line.text).strip()
        line_page = line.location.get("page")
        heading = REPAIR_HEADING.match(label)
        if heading or (active and (REPAIR_TABLE_END.match(label) or line_page != page)):
            if rows:
                yield rows, basis
            rows, basis, active = [], None, False
        if heading:
            active, page = True, line_page
            label = label[heading.end():].strip(" |\t")
        if not active or not label:
            continue
        price_heading = PRICE_HEADING.fullmatch(label)
        if price_heading:
            basis = {"ht": "before_tax", "ttc": "including_tax"}.get(price_heading[1])
        else:
            rows.append(line)
    if rows:
        yield rows, basis


def _aligned_price(label: SourceLine, price: SourceLine, adjacent: bool) -> bool:
    left, right = label.location.get("bbox"), price.location.get("bbox")
    if left and right:
        overlap = min(left[1] + left[3], right[1] + right[3]) - max(left[1], right[1])
        return right[0] >= left[0] + left[2] and overlap >= 0.6 * min(left[3], right[3])
    return adjacent and label.location.get("line", -2) + 1 == price.location.get("line")


def _inline_price(text: str):
    for match in MONEY.finditer(text):
        start = match.start()
        if start == 0 or not PRICE_CELL.fullmatch(text[start:]):
            continue
        if currency_from_text(text[match.end():]) or re.search(r"[,.]\d{2}$", match[1]):
            return match
    return None


def _repair_items(lines: list[SourceLine]) -> tuple[list[Field], list[str]]:
    fields, issues = [], []
    for rows, basis in _repair_blocks(lines):
        initial_count = len(fields)
        price_cells = {index: match for index, row in enumerate(rows)
                       if (match := PRICE_CELL.fullmatch(row.text.strip()))}
        consumed = set()
        for index, row in enumerate(rows):
            if index in price_cells:
                continue
            text = row.text.strip()
            # A reader can return the whole row or two separate cells at the same height.
            candidates = [cell for cell in price_cells if cell not in consumed
                          and _aligned_price(row, rows[cell], cell == index + 1)]
            cells = [row]
            if len(candidates) > 1:
                issues.append("repair_item_price_ambiguous")
                continue
            if candidates:
                cell = candidates[0]
                match, description, price_text = price_cells[cell], text, rows[cell].text
                consumed.add(cell)
                cells.append(rows[cell])
            else:
                match = _inline_price(text)
                if not match:
                    continue
                description, price_text = text[:match.start()].rstrip(" \t|:"), text[match.start():]
                if description.endswith("-"):
                    issues.append("repair_item_price_unreadable")
                    continue
            if not description or not any(character.isalpha() for character in description):
                continue
            currency = currency_from_text(price_text)
            fields.append(Field("repair_item", {
                "description": description, "amount": parse_amount(match[1]),
                "currency": currency, "price_basis": basis,
            }, _combined_source(cells)))
            if currency is None:
                issues.append("repair_item_currency_unknown")
        if price_cells.keys() - consumed or len(fields) == initial_count:
            issues.append("repair_item_price_unreadable")
    return fields, issues


def _date(value: str) -> str | None:
    normalized = normalize_label(value).strip()
    iso = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", normalized)
    day_first = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", normalized)
    months = "janvier fevrier mars avril mai juin juillet aout septembre octobre novembre decembre".split()
    spelled = re.fullmatch(r"(\d{1,2})(?:er)?\s+([a-z]+)\s+(\d{4})", normalized)
    try:
        if iso:
            year, month, day = map(int, iso.groups())
        elif day_first:
            day, month, year = map(int, day_first.groups())
        elif spelled and spelled[2] in months:
            day, month, year = int(spelled[1]), months.index(spelled[2]) + 1, int(spelled[3])
        else:
            return None
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def extract_document_fields(category: str, lines: list[SourceLine]) -> tuple[list[Field], list[str]]:
    fields = []
    issues = []
    for line in lines:
        normalized = normalize_label(line.text)
        for field, labels in RULES[category]:
            found = re.match(r"^\s*" + labels + r"\s*[:=–-]\s*(.+)$", normalized)
            if not found:
                continue
            # The normalization can change character count. Split the original at its label separator.
            raw = re.split(r"\s*[:=–]\s*|\s+-\s+", line.text, maxsplit=1)
            if len(raw) != 2 or not raw[1].strip():
                continue
            value: Any = raw[1].strip()
            if len(value) > 2000:
                issues.append(f"{field}_unreadable")
                continue
            if field in DATE_FIELDS:
                value = _date(value)
            elif field in {"document_policy_deductible", "reported_claim_amount"}:
                amounts = MONEY.findall(value)
                value = {"amount": parse_amount(amounts[0]), "currency": currency_from_text(value)} if len(amounts) == 1 else None
            if value is None:
                issues.append(f"{field}_unreadable")
            else:
                fields.append(Field(field, value, line))
                if isinstance(value, dict) and value.get("currency") is None:
                    issues.append(f"{field}_currency_unknown")
            break
    if category in {"accident_declaration", "supporting_document"} and not any(
        field.name == "reported_circumstances" for field in fields
    ):
        description = _description_section(lines)
        if description:
            fields.append(description)
    if category == "repair_estimate":
        if not any(field.name == "repair_estimate_reference" for field in fields):
            for line in lines:
                reference = QUOTE_REFERENCE.search(line.text)
                if reference:
                    fields.append(Field("repair_estimate_reference", reference[1], line))
                    break
        items, item_issues = _repair_items(lines)
        fields.extend(items)
        issues.extend(item_issues)
        value, source, issue = estimate_total(lines)
        if issue:
            issues.append(issue)
        if value is not None and source is not None:
            fields.insert(0, Field("repair_estimate_total", value, source))
            if value["currency"] is None:
                issues.append("repair_estimate_currency_unknown")
    if not fields and not issues:
        issues.append("document_fields_unavailable")
    return fields, list(dict.fromkeys(issues))


def extract_structured_fields(category: str, document: dict) -> list[Field]:
    aliases = {
        "repair_estimate": {
            "repair_estimate_total": ("total",), "repair_estimate_reference": ("reference",),
            "repair_estimate_date": ("date",), "repair_scope": ("repair_scope",),
        },
        "accident_declaration": {
            "reported_accident_date": ("incident", "date"),
            "reported_accident_location": ("incident", "location"),
            "reported_circumstances": ("incident", "description"),
            "reported_accident_time": ("incident", "time"),
            "reported_claim_amount": ("estimated_amount_eur",),
            "reported_policy_id": ("policy_id",),
        },
        "policy_document": {
            "document_policy_id": ("policy_id",), "document_policy_start": ("effective_from",),
            "document_policy_end": ("effective_to",), "document_policy_coverage": ("coverage",),
            "document_policy_deductible": ("deductible_eur",), "document_policy_vehicle": ("vehicle",),
            "document_insured_name": ("policyholder",), "document_policy_exclusion": ("exclusions",),
        },
    }
    fields = []
    for field, path in aliases.get(category, {}).items():
        value: Any = document
        for step in path:
            value = value.get(step) if isinstance(value, dict) else None
        if value is None and category == "accident_declaration":
            fallback = {"reported_claim_amount": ("incident", "estimated_amount_eur"),
                        "reported_policy_id": ("policy", "policy_id")}.get(field)
            if fallback and isinstance(document.get(fallback[0]), dict):
                path, value = fallback, document[fallback[0]].get(fallback[1])
        if value is None or value == "":
            continue
        if field in DATE_FIELDS:
            value = _date(value) if isinstance(value, str) else None
        if field == "document_policy_deductible":
            value = {"amount": value, "currency": "EUR"} if type(value) in (int, float) and value >= 0 else None
        elif field in {"repair_estimate_total", "reported_claim_amount"}:
            amount = value.get("amount") if isinstance(value, dict) else value
            currency = (value.get("currency") if isinstance(value, dict)
                        else "EUR" if path[-1].endswith("_eur") else document.get("currency"))
            value = (
                {"amount": amount, "currency": currency.upper() if isinstance(currency, str)
                 and re.fullmatch(r"[A-Za-z]{3}", currency) else None}
                if type(amount) in (int, float) and amount >= 0 else None
            )
        if value is not None:
            fields.append(Field(field, value, SourceLine("", {"json_pointer": "/" + "/".join(path)}, "parsed_document_json")))
    return fields
