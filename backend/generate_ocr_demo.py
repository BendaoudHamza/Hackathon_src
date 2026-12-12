"""Generate fictional French declarations, estimates, and a routing image for OCR smoke tests."""

import argparse
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

DECLARATION = [
    "Déclaration de sinistre",
    "Date de l'accident : 17/11/2026",
    "Description : Choc latéral sur le parking A",
    "Montant déclaré : 1 850,00 EUR",
    "Numéro de police : POL-SYN-AUTO-001",
]


def estimate(total: str) -> list[str]:
    subtotal = "1 500,00" if total == "1 850,00" else "1 800,00"
    return [
        "Devis de réparation", "Référence : DEV-2026-17", "Date du devis : 18/11/2026",
        "Travaux : Aile avant gauche", "Réparations : Peinture de la portière",
        f"Total HT : {subtotal} EUR", "TVA : 350,00 EUR", f"Montant total TTC : {total} EUR",
    ]


def document_image(lines: list[str]) -> Image.Image:
    image = Image.new("RGB", (1050, 68 * len(lines) + 60), "white")
    draw = ImageDraw.Draw(image)
    for typeface in ("arial.ttf", "DejaVuSans.ttf"):
        try:
            font = ImageFont.truetype(typeface, size=36)
            break
        except OSError:
            continue
    else:
        font = ImageFont.load_default(size=36)
    for index, line in enumerate(lines):
        draw.text((35, 30 + index * 68), line, fill="black", font=font)
    return image


def searchable_pdf(path: Path, lines: list[str]) -> None:
    writer = PdfWriter()
    page = writer.add_blank_page(width=540, height=650)
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"), NameObject("/Encoding"): NameObject("/WinAnsiEncoding"),
    })
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
    })
    escaped = (line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") for line in lines)
    body = " Tj T*\n".join(f"({line})" for line in escaped)
    contents = DecodedStreamObject()
    contents.set_data(f"BT /F1 16 Tf 22 TL 40 580 Td {body} Tj ET".encode("windows-1252"))
    page[NameObject("/Contents")] = writer._add_object(contents)
    with path.open("wb") as stream:
        writer.write(stream)


def generate(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    document_image(DECLARATION).save(folder / "accident-declaration.png")
    document_image(estimate("1 850,00")).save(folder / "repair-estimate-1850.png")
    document_image(estimate("2 150,00")).save(folder / "repair-estimate-2150.png")
    document_image(["DOCUMENT ILLISIBLE"]).save(folder / "repair-estimate-unreadable.png")
    searchable_pdf(folder / "repair-estimate-text.pdf", estimate("2 150,00"))
    document_image(DECLARATION).save(folder / "accident-declaration-scan.pdf", resolution=144)
    car = Image.new("RGB", (560, 300), "#e8eef8")
    draw = ImageDraw.Draw(car)
    draw.polygon([(65, 185), (120, 172), (170, 118), (350, 118), (418, 172), (484, 182),
                  (504, 227), (60, 227)], fill="#315481")
    draw.ellipse((120, 200, 190, 270), fill="#273646")
    draw.ellipse((390, 200, 460, 270), fill="#273646")
    draw.line([(360, 178), (335, 188), (350, 199), (320, 209)], fill="#f2ba92", width=6)
    car.save(folder / "vehicle-photo.png")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("data/raw/ocr-smoke"))
    args = parser.parse_args()
    generate(args.output)
    print(args.output.resolve())
