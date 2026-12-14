"""在工具目录运行 python -m unittest discover -s tests -p test_pdf.py。"""

import tempfile
import unittest
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.annotations import Text
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    NameObject as Name,
    TextStringObject as String,
)

from clean_pdf import clean


class PdfTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.src = Path(temp.name) / "内部 文件.pdf"
        self.dst = Path(temp.name) / "副本.tmp"
        self.writer = PdfWriter()
        self.writer.pdf_header = "%PDF-1.7"
        self.page = self.writer.add_blank_page(200, 200)
        self.writer.add_metadata({"/Author": "PrivateCreator", "/Company": "PrivateFirm"})

    def write(self):
        with self.src.open("wb") as output:
            self.writer.write(output)

    def test_doc_page_and_old_metadata(self):
        self.writer.generate_file_identifiers()
        self.writer.add_blank_page(220, 240)
        self.writer.add_outline_item("Chapter", 1)
        for obj in (self.writer.root_object, self.page):
            xmp = DecodedStreamObject()
            xmp[Name("/Type")] = Name("/Metadata")
            xmp[Name("/Subtype")] = Name("/XML")
            xmp.set_data(b"<x:xmpmeta>PrivateXMP</x:xmpmeta>")
            obj[Name("/Metadata")] = self.writer._add_object(xmp)
        drawing = DecodedStreamObject()
        drawing.set_data(b"0 0 10 10 re S")
        self.page[Name("/Contents")] = self.writer._add_object(drawing)
        self.write()
        newer = PdfWriter(self.src, incremental=True)
        newer.add_metadata({"/Author": "PrivateReplacement"})
        with self.src.open("wb") as output:
            newer.write(output)
        original = self.src.read_bytes()
        self.assertIn(b"PrivateCreator", original)
        self.assertIn(b"PrivateReplacement", original)
        self.assertIn(b"PrivateXMP", original)
        self.assertEqual(clean(self.src, self.dst), [])
        self.assertEqual(self.src.read_bytes(), original)
        self.assertNotIn(b"Private", self.dst.read_bytes())
        result = PdfReader(self.dst, strict=True)
        self.assertIsNone(result.metadata)
        self.assertNotIn("/ID", result.trailer)
        self.assertNotIn("/Prev", result.trailer)
        self.assertEqual(result.pdf_header, "%PDF-1.7")
        self.assertEqual(len(result.pages), 2)
        self.assertEqual(result.pages[0].get_contents().get_data(), drawing.get_data())
        self.assertEqual(result.outline[0].title, "Chapter")

    def test_comments_forms_attachments_remain(self):
        note = self.writer.add_annotation(0, Text(rect=(5, 5, 20, 20), text="Review"))
        note[Name("/T")] = String("Reviewer")
        self.writer.add_attachment("keep.dat", b"Attached")
        field = DictionaryObject({
            Name("/FT"): Name("/Tx"), Name("/T"): String("Name"), Name("/V"): String("Jane")
        })
        self.writer.root_object[Name("/AcroForm")] = DictionaryObject({
            Name("/Fields"): ArrayObject([self.writer._add_object(field)])
        })
        self.write()
        warnings = "".join(clean(self.src, self.dst))
        for feature in ("批注", "表单", "附件"):
            self.assertIn(feature, warnings)
        result = PdfReader(self.dst)
        self.assertEqual(result.pages[0].annotations[0].get_object()["/T"], "Reviewer")
        self.assertEqual(result.get_fields()["Name"]["/V"], "Jane")
        self.assertEqual(result.attachments["keep.dat"], [b"Attached"])

    def test_signed_field(self):
        field = DictionaryObject({
            Name("/FT"): Name("/Sig"), Name("/V"): DictionaryObject({
                Name("/Contents"): String("Certificate")
            })
        })
        self.writer.root_object[Name("/AcroForm")] = DictionaryObject({
            Name("/Fields"): ArrayObject([self.writer._add_object(field)])
        })
        self.write()
        with self.assertRaisesRegex(ValueError, "签名"):
            clean(self.src, self.dst)
        self.assertFalse(self.dst.exists())

    def test_signature_in_old_revision(self):
        self.write()
        with self.src.open("ab") as stream:
            stream.write(b"\n% /ByteRange [0 100 150 200]\n")
        with self.assertRaisesRegex(ValueError, "签名"):
            clean(self.src, self.dst)
        self.assertFalse(self.dst.exists())

    def test_encrypted_even_with_empty_password(self):
        self.writer.encrypt("", owner_password="owner")
        self.write()
        with self.assertRaisesRegex(ValueError, "加密"):
            clean(self.src, self.dst)
        self.assertFalse(self.dst.exists())

    def test_credentials_in_xmp(self):
        xmp = DecodedStreamObject()
        xmp[Name("/Type")] = Name("/Metadata")
        xmp.set_data(b"<dcterms:provenance>https://example.invalid/proof</dcterms:provenance>")
        self.writer.root_object[Name("/Metadata")] = self.writer._add_object(xmp)
        self.write()
        with self.assertRaisesRegex(ValueError, "签名"):
            clean(self.src, self.dst)
        self.assertFalse(self.dst.exists())

    def test_label_preserved(self):
        self.writer.add_metadata({"/MSIP_Label_Test_Name": "sample"})
        self.write()
        with self.assertRaisesRegex(ValueError, "敏感度"):
            clean(self.src, self.dst)
        self.assertFalse(self.dst.exists())

    def test_existing_destination_untouched(self):
        self.write()
        self.dst.write_bytes(b"Existing")
        with self.assertRaises(FileExistsError):
            clean(self.src, self.dst)
        self.assertEqual(self.dst.read_bytes(), b"Existing")

    def test_metadata_as_resource_name(self):
        form = DecodedStreamObject()
        form[Name("/Type")] = Name("/XObject")
        form[Name("/Subtype")] = Name("/Form")
        form.set_data(b"0 0 50 50 re S")
        self.page[Name("/Resources")] = DictionaryObject({
            Name("/XObject"): DictionaryObject({Name("/Metadata"): self.writer._add_object(form)})
        })
        self.write()
        with self.assertRaisesRegex(ValueError, "正文资源"):
            clean(self.src, self.dst)
        self.assertFalse(self.dst.exists())

    def test_invalid_pdf(self):
        self.src.write_bytes(b"not a pdf")
        with self.assertRaises(ValueError):
            clean(self.src, self.dst)
        self.assertFalse(self.dst.exists())
