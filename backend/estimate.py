"""Extract a repair estimate's fields while preserving their source locations."""

import json
import os
import re
import shutil
import subprocess
import unicodedata
from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from importlib.metadata import version
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from .claim_reader import EvidenceFile

MAX_PDF_PAGES = 30
MAX_IMAGE_PIXELS = 25_000_000
PDF_SCAN_SCALE = 2.5
DETECTION_MODEL = "PP-OCRv5_mobile_det"
RECOGNITION_MODEL = "latin_PP-OCRv5_mobile_rec"
MODEL = f"{DETECTION_MODEL} + {RECOGNITION_MODEL}"
MONEY = re.compile(r"(?<![\d.,])(\d{1,3}(?:[ .,]\d{3})+(?:[,.]\d{2})?|\d+(?:[,.]\d{2})?)(?![\d.,])")
CURRENCY = re.compile(r"€|\bEUR(?:OS?)?\b|\bMAD\b|\bDH\b|\bUSD\b|\bCAD\b", re.IGNORECASE)


@dataclass(frozen=True)
class SourceLine:
    text: str
    location: dict
    method: str
    confidence: float | None = None
    model_version: str | None = None


def paddle_models_cached() -> bool:
    cache = Path(os.environ.get("PADDLE_PDX_CACHE_HOME") or Path.home() / ".paddlex")
    return all((cache / "official_models" / model / name).is_file()
               for model in (DETECTION_MODEL, RECOGNITION_MODEL)
               for name in ("inference.json", "inference.pdiparams", "inference.yml"))


class PaddleReader:
    def __init__(self):
        if paddle_models_cached():
            os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
        from paddleocr import PaddleOCR

        self.pipeline = PaddleOCR(
            device="cpu", text_detection_model_name=DETECTION_MODEL,
            text_recognition_model_name=RECOGNITION_MODEL,
            use_doc_orientation_classify=False, use_doc_unwarping=False,
            use_textline_orientation=False, enable_mkldnn=False,
        )
        self.version = f"{MODEL} (PaddleOCR {version('paddleocr')})"

    def lines(self, image, *, page: int | None = None) -> list[SourceLine]:
        import numpy as np

        width, height = image.size
        if width * height > MAX_IMAGE_PIXELS:
            raise ValueError("The estimate image exceeds the OCR pixel limit.")
        # Paddle's NumPy input uses BGR. A contiguous array avoids a negative channel stride.
        bgr = np.ascontiguousarray(np.asarray(image.convert("RGB"))[:, :, ::-1])
        lines = []
        for result in self.pipeline.predict(bgr):
            payload = result.json["res"]
            for index, (text, score, bounds) in enumerate(zip(
                payload["rec_texts"], payload["rec_scores"], payload["rec_boxes"], strict=True,
            ), start=1):
                x1, y1, x2, y2 = bounds
                left, top = max(0.0, x1 / width), max(0.0, y1 / height)
                right, bottom = min(1.0, x2 / width), min(1.0, y2 / height)
                location = {"ocr_line": index}
                if 0 <= left < right <= 1 and 0 <= top < bottom <= 1:
                    location["bbox"] = [float(left), float(top), float(right-left), float(bottom-top)]
                if page is not None:
                    location["page"] = page
                lines.append(SourceLine(text, location, "paddleocr", float(score), self.version))
        return _join_paddle_fragments(lines, width, height)


def _join_paddle_fragments(lines: list[SourceLine], width: int, height: int) -> list[SourceLine]:
    """Paddle may return separate rectangles for words on the same printed line."""
    merged: list[SourceLine] = []
    for current in lines:
        previous = merged[-1] if merged else None
        first_box = previous.location.get("bbox") if previous else None
        second_box = current.location.get("bbox")
        if first_box and second_box:
            ax, ay, aw, ah = first_box
            bx, by, bw, bh = second_box
            overlap = min(ay + ah, by + bh) - max(ay, by)
            gap = (bx - (ax + aw)) * width
            text_height = min(ah, bh) * height
            if overlap >= 0.65 * min(ah, bh) and -0.65 * text_height <= gap <= 1.7 * text_height:
                x, y = min(ax, bx), min(ay, by)
                location = dict(previous.location)
                location["bbox"] = [x, y, max(ax + aw, bx + bw) - x, max(ay + ah, by + bh) - y]
                location["ocr_lines"] = previous.location.get("ocr_lines", [previous.location["ocr_line"]]) + [
                    current.location["ocr_line"],
                ]
                scores = [score for score in (previous.confidence, current.confidence) if score is not None]
                right_text = current.text
                fragment, separator, remaining = right_text.partition(" ")
                if (gap < 0 and separator and 1 <= len(fragment) <= 2 and fragment.isalpha()
                        and previous.text.casefold().endswith(fragment.casefold())):
                    right_text = remaining
                merged[-1] = SourceLine(
                    previous.text + " " + right_text, location, previous.method,
                    min(scores) if scores else None, previous.model_version,
                )
                continue
        merged.append(current)
    return merged


class WindowsReader:
    """Use the installed French Windows recognizer, without sending files online."""

    def lines(self, image, *, page: int | None = None) -> list[SourceLine]:
        executable = shutil.which("powershell.exe")
        if not executable:
            raise RuntimeError("Windows OCR requires Windows PowerShell and its French language pack.")
        if image.width * image.height > MAX_IMAGE_PIXELS:
            raise ValueError("The estimate image exceeds the OCR pixel limit.")
        script = Path(__file__).with_name("windows_ocr.ps1").read_text(encoding="utf-8")
        with TemporaryDirectory(prefix="vericlaim-ocr-") as source:
            sample = Path(source) / "scan.png"
            raster = image.convert("RGB")
            raster.thumbnail((2500, 2500))
            raster.save(sample)
            try:
                result = subprocess.run(
                    [executable, "-NoProfile", "-NonInteractive", "-Command", script],
                    env={**os.environ, "VERICLAIM_OCR_IMAGE": str(sample)},
                    capture_output=True, encoding="utf-8", errors="replace", timeout=30, check=False,
                )
            except subprocess.TimeoutExpired as error:
                raise RuntimeError("Windows OCR did not return within 30 seconds.") from error
        if result.returncode:
            raise RuntimeError("Windows OCR failed. Check that the French OCR language is installed.")
        lines = []
        for index, item in enumerate(json.loads(result.stdout), start=1):
            location = {"ocr_line": index, "bbox": item["bbox"]}
            if page is not None:
                location["page"] = page
            lines.append(SourceLine(item["text"], location, "windows_ocr", model_version="Windows.Media.Ocr/fr"))
        return lines


def read_document_lines(attachment: EvidenceFile, get_ocr, *, readers: set[str] | None = None,
                        scan_scale: float = PDF_SCAN_SCALE) -> list[SourceLine]:
    readers = readers if readers is not None else set()
    mime_type = attachment.metadata["mime_type"]
    if mime_type == "text/plain":
        readers.add("direct_text")
        return [
            SourceLine(text, {"line": index}, "direct_text")
            for index, text in enumerate(attachment.data.decode("utf-8-sig").splitlines(), start=1)
            if text.strip()
        ]
    if mime_type == "application/pdf":
        from pypdf import PdfReader
        from pypdf.errors import PyPdfError

        try:
            pdf = PdfReader(BytesIO(attachment.data))
            if pdf.is_encrypted or len(pdf.pages) > MAX_PDF_PAGES:
                raise ValueError("The PDF is encrypted or exceeds the page limit.")
            page_text = [(page.extract_text() or "").splitlines() for page in pdf.pages]
        except PyPdfError as exc:
            raise ValueError("The PDF text layer could not be read.") from exc
        lines = []
        for index, extracted in enumerate(page_text, start=1):
            readable = " ".join(extracted)
            if len(re.findall(r"[^\W_]", readable)) >= 8 and "\ufffd" not in readable:
                readers.add("direct_pdf_text")
                lines.extend(
                    SourceLine(text, {"page": index, "line": number}, "direct_pdf_text")
                    for number, text in enumerate(extracted, start=1)
                    if text.strip()
                )
            else:
                readers.add("ocr")
                import pypdfium2 as pdfium

                try:
                    with closing(pdfium.PdfDocument(attachment.data)) as document, closing(document[index - 1]) as rendered_page:
                        width, height = rendered_page.get_size()
                        if width <= 0 or height <= 0:
                            raise ValueError("The scanned page has invalid dimensions.")
                        scale = min(scan_scale, (MAX_IMAGE_PIXELS / (2 * width * height)) ** 0.5)
                        with closing(rendered_page.render(scale=scale)) as bitmap:
                            lines.extend(get_ocr().lines(bitmap.to_pil(), page=index))
                except pdfium.PdfiumError as exc:
                    raise ValueError("The scanned PDF page could not be rendered.") from exc
        return lines
    if mime_type in {"image/png", "image/jpeg", "image/webp"}:
        readers.add("ocr")
        from PIL import Image

        with Image.open(BytesIO(attachment.data)) as image:
            return get_ocr().lines(image)
    raise ValueError("The document format is unsupported.")


def normalize_label(text: str) -> str:
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", text.casefold())
        if not unicodedata.combining(ch)
    )


def parse_amount(token: str) -> float:
    token = token.replace(" ", "")
    if re.search(r"[,.]\d{2}$", token):
        whole, cents = token[:-3], token[-2:]
        token = re.sub(r"[,.]", "", whole) + "." + cents
    else:
        token = re.sub(r"[,.]", "", token)
    return float(Decimal(token))


def currency_from_text(text: str) -> str | None:
    value = CURRENCY.search(text)
    if value is None:
        return None
    token = value[0].upper()
    return "EUR" if token.startswith("EUR") or token == "€" else "MAD" if token in {"MAD", "DH"} else token


def estimate_total(lines: list[SourceLine]) -> tuple[dict | None, SourceLine | None, str | None]:
    """Choose explicit payable totals before generic totals, retaining uncertainty."""
    ranked = []
    for line in lines:
        text = normalize_label(line.text)
        label = re.search(r"\b(?:total|montant|net a payer|amount due|grand total)\b", text)
        if not label or re.search(r"\b(?:sous.total|subtotal|total\s+h[.\s]*t|tva|taxe)\b", text):
            continue
        tokens = list(MONEY.finditer(text[label.start():]))
        if len(tokens) != 1 or "%" in text:
            continue
        try:
            amount = parse_amount(tokens[0][0])
        except InvalidOperation:
            continue
        rank = 2 if re.search(r"\b(?:t[.\s]*t[.\s]*c|net a payer|amount due|grand total)\b", text) else 1
        ranked.append((rank, {"amount": amount, "currency": currency_from_text(line.text)}, line))
    if not ranked:
        return None, None, "repair_estimate_total_unreadable"
    best = [entry for entry in ranked if entry[0] == max(item[0] for item in ranked)]
    if len({(value["amount"], value["currency"]) for _, value, _ in best}) > 1:
        return None, None, "repair_estimate_total_ambiguous"
    _, value, source = max(best, key=lambda entry: entry[2].confidence or 0)
    return value, source, None
