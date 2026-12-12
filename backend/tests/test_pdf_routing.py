import unittest
from io import BytesIO

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, NumberObject

from backend.claim_reader import EvidenceFile, route_evidence


def pdf_bytes(*text_layers: bool) -> bytes:
    writer = PdfWriter()
    for has_text in text_layers:
        page = writer.add_blank_page(width=80, height=80)
        contents = DecodedStreamObject()
        if has_text:
            font = DictionaryObject({
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            })
            page[NameObject("/Resources")] = DictionaryObject({
                NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
            })
            contents.set_data(b"BT /F1 10 Tf 5 20 Td (Devis de reparation) Tj ET")
        else:
            image = DecodedStreamObject()
            image.update({
                NameObject("/Type"): NameObject("/XObject"),
                NameObject("/Subtype"): NameObject("/Image"),
                NameObject("/Width"): NumberObject(1),
                NameObject("/Height"): NumberObject(1),
                NameObject("/BitsPerComponent"): NumberObject(8),
                NameObject("/ColorSpace"): NameObject("/DeviceGray"),
            })
            image.set_data(b"\x80")
            page[NameObject("/Resources")] = DictionaryObject({
                NameObject("/XObject"): DictionaryObject({NameObject("/Scan"): writer._add_object(image)}),
            })
            contents.set_data(b"q 40 0 0 40 10 10 cm /Scan Do Q")
        page[NameObject("/Contents")] = writer._add_object(contents)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


class PdfRoutingTest(unittest.TestCase):
    def test_pdf_contract_and_scan_go_to_different_processors(self):
        metadata = {"category": "policy_document", "mime_type": "application/pdf"}
        self.assertEqual(
            route_evidence(EvidenceFile(metadata, pdf_bytes(True), True)), {"route": "direct_text"},
        )
        self.assertEqual(
            route_evidence(EvidenceFile(metadata, pdf_bytes(False), True)), {"route": "ocr"},
        )
        self.assertEqual(
            route_evidence(EvidenceFile(metadata, pdf_bytes(True, False), True)),
            {"route": "direct_text_and_ocr", "text_pages": [1], "ocr_pages": [2]},
        )
