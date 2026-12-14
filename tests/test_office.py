"""使用临时生成的 OPC 包测试 Office 清理，所有测试都可以离线运行。"""

import base64
import tempfile
import unittest
import warnings
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

import clean_office

try:
    import openpyxl
except ImportError:
    openpyxl = None


PKG = "http://schemas.openxmlformats.org/package/2006"
OFF = "http://schemas.openxmlformats.org/officeDocument/2006"
REL = OFF + "/relationships"
MIME = "application/vnd.openxmlformats-officedocument."
WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
FORMATS = {
    "docx": ("word/document.xml", "wordprocessingml.document"),
    "dotx": ("word/document.xml", "wordprocessingml.template"),
    "xlsx": ("xl/workbook.xml", "spreadsheetml.sheet"),
    "xltx": ("xl/workbook.xml", "spreadsheetml.template"),
    "pptx": ("ppt/presentation.xml", "presentationml.presentation"),
    "potx": ("ppt/presentation.xml", "presentationml.template"),
    "ppsx": ("ppt/presentation.xml", "presentationml.slideshow"),
}
CORE = f"""<cp:coreProperties xmlns:cp="{PKG}/metadata/core-properties"
    xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/"
    xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
    <dc:creator>原始作者</dc:creator><cp:lastModifiedBy>保存者</cp:lastModifiedBy>
    <dc:title>内部标题</dc:title><dc:subject>项目</dc:subject>
    <dc:description>联系地址</dc:description><cp:keywords>姓名</cp:keywords>
    <cp:revision>7</cp:revision>
    <dcterms:created xsi:type="dcterms:W3CDTF">2018-01-01T12:00:00Z</dcterms:created>
    <dcterms:modified xsi:type="dcterms:W3CDTF">2022-08-09T01:02:03Z</dcterms:modified>
</cp:coreProperties>"""
APP = f"""<Properties xmlns="{OFF}/extended-properties">
    <Template>C:/Users/模板作者/零件.dotx</Template>
    <Manager>部门经理</Manager><Company>原单位</Company><Pages>3</Pages>
</Properties>"""
CUSTOM = f"""<Properties xmlns="{OFF}/custom-properties" xmlns:vt="{OFF}/docPropsVTypes">
    <property fmtid="{{D5CDD505-2E9C-101B-9397-08002B2CF9AE}}" pid="2" name="联系人姓名">
    <vt:lpwstr>个人邮箱@example.org</vt:lpwstr></property>
</Properties>"""


def relationships(*links):
    root = ET.Element("Relationships", xmlns=PKG + "/relationships")
    for index, (rel_type, target) in enumerate(links, start=1):
        ET.SubElement(root, "Relationship", Id=f"rId{index}", Type=rel_type, Target=target)
    return ET.tostring(root, encoding="utf-8")


def package(ext="docx", *, core_path="docProps/core.xml", signature=None, review=None):
    """构造最小包。关系、类型及路径采用真实 Office 的命名。"""
    main, kind = FORMATS[ext]
    files = {core_path: CORE, "docProps/app.xml": APP, "docProps/custom.xml": CUSTOM}
    types = {
        main: MIME + kind + ".main+xml",
        core_path: "application/vnd.openxmlformats-package.core-properties+xml",
        "docProps/app.xml": MIME + "extended-properties+xml",
        "docProps/custom.xml": MIME + "custom-properties+xml",
    }
    links = [
        (REL + "/officeDocument", main),
        (PKG + "/relationships/metadata/core-properties", core_path),
        (REL + "/extended-properties", "docProps/app.xml"),
        (REL + "/custom-properties", "docProps/custom.xml"),
    ]
    if main.startswith("word/"):
        text = "<w:r><w:t>保留正文</w:t></w:r>"
        if review == "revision":
            text = f'<w:ins w:id="1" w:author="修订人">{text}</w:ins>'
        elif review == "comment":
            text += '<w:r><w:commentReference w:id="1"/></w:r>'
            files["word/_rels/document.xml.rels"] = relationships((REL + "/comments", "comments.xml"))
            files["word/comments.xml"] = (
                f'<w:comments xmlns:w="{WORD}"><w:comment w:id="1" w:author="批注人">'
                '<w:p><w:r><w:t>原批注</w:t></w:r></w:p></w:comment></w:comments>'
            )
            types["word/comments.xml"] = MIME + "wordprocessingml.comments+xml"
        files[main] = f'<w:document xmlns:w="{WORD}"><w:body><w:p>{text}</w:p></w:body></w:document>'
    elif main.startswith("xl/"):
        ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
        files[main] = (f'<workbook xmlns="{ns}" xmlns:r="{REL}"><sheets>'
                       '<sheet name="试算" sheetId="1" r:id="rId1"/></sheets></workbook>')
        files["xl/_rels/workbook.xml.rels"] = relationships((REL + "/worksheet", "worksheets/sheet1.xml"))
        files["xl/worksheets/sheet1.xml"] = f'<worksheet xmlns="{ns}"><sheetData/></worksheet>'
        types["xl/worksheets/sheet1.xml"] = MIME + "spreadsheetml.worksheet+xml"
    else:
        files[main] = ('<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
                       '<p:notesSz cx="6858000" cy="9144000"/></p:presentation>')
    if signature == "path":
        files["_xmlsignatures/sig1.xml"] = "<Signature/>"
    elif signature == "relationship":
        links.append((PKG + "/relationships/digital-signature/origin", "proof/origin.sigs"))
        files["proof/origin.sigs"] = b""
    elif signature == "type":
        types["proof/seal.xml"] = "application/vnd.openxmlformats-package.digital-signature-xmlsignature+xml"
        files["proof/seal.xml"] = '<Signature xmlns="http://www.w3.org/2000/09/xmldsig#"/>'
    files["_rels/.rels"] = relationships(*links)
    root = ET.Element("Types", xmlns=PKG + "/content-types")
    ET.SubElement(root, "Default", Extension="rels", ContentType="application/vnd.openxmlformats-package.relationships+xml")
    ET.SubElement(root, "Default", Extension="xml", ContentType="application/xml")
    ET.SubElement(root, "Default", Extension="png", ContentType="image/png")
    for path, mime in types.items():
        ET.SubElement(root, "Override", PartName="/" + path, ContentType=mime)
    files["[Content_Types].xml"] = ET.tostring(root, encoding="utf-8")
    return files


class OfficeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.src = self.folder / "测试 源文件.docx"
        self.dst = self.folder / "清理 副本.tmp"

    def write(self, files, *, duplicate=False):
        with ZipFile(self.src, "w", ZIP_DEFLATED) as archive:
            archive.comment = b"private-archive-comment"
            for name, value in files.items():
                archive.writestr(name, value)
                archive.getinfo(name).comment = b"private-part-comment"
            if duplicate:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", UserWarning)
                    archive.writestr("docProps/core.xml", CORE)

    def skipped(self):
        original = self.src.read_bytes()
        with self.assertRaises(ValueError):
            clean_office.clean(self.src, self.dst)
        self.assertEqual(original, self.src.read_bytes())

    def test_properties_and_payload(self):
        for ext, (main, _) in FORMATS.items():
            with self.subTest(extension=ext):
                self.src = self.src.with_suffix("." + ext)
                self.dst = self.folder / (ext + ".tmp")
                files = package(ext)
                self.write(files)
                original = self.src.read_bytes()
                self.assertIsInstance(clean_office.clean(self.src, self.dst), list)
                self.assertEqual(original, self.src.read_bytes())
                with ZipFile(self.dst) as z:
                    self.assertIsNone(z.testzip())
                    self.assertFalse(z.comment)
                    self.assertFalse(any(p.comment for p in z.infolist()))
                    self.assertEqual(z.read(main), files[main].encode())
                    root = ET.fromstring(z.read("docProps/core.xml"))
                    self.assertEqual("".join(root.itertext()).strip(), "")
                    root = ET.fromstring(z.read("docProps/app.xml"))
                    self.assertEqual(root.findtext("{*}Pages"), "3")
                    for field in ("Company", "Manager", "Template"):
                        self.assertFalse((root.findtext("{*}" + field) or "").strip())
                    self.assertEqual(len(ET.fromstring(z.read("docProps/custom.xml"))), 0)
                    payload = b"".join(z.read(part) for part in z.namelist())
                    for value in ("原始作者", "保存者", "部门经理", "原单位", "模板作者", "联系人姓名", "个人邮箱"):
                        self.assertNotIn(value.encode(), payload)

    def test_review_content_unchanged_with_warning(self):
        for review in ("comment", "revision"):
            with self.subTest(review=review):
                self.dst = self.folder / (review + ".tmp")
                self.write(package(review=review))
                self.assertTrue(clean_office.clean(self.src, self.dst))
                with ZipFile(self.src) as before, ZipFile(self.dst) as after:
                    for name in before.namelist():
                        if name.startswith("word/"):
                            self.assertEqual(before.read(name), after.read(name))

    def test_media_unchanged(self):
        files = package()
        key = "word/media/image1.png"
        files[key] = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        )
        files["word/_rels/document.xml.rels"] = relationships((REL + "/image", "media/image1.png"))
        self.write(files)
        clean_office.clean(self.src, self.dst)
        with ZipFile(self.dst) as z:
            self.assertEqual(files[key], z.read(key))

    def test_nonstandard_property_path(self):
        self.write(package(core_path="parts/props.xml"))
        clean_office.clean(self.src, self.dst)
        with ZipFile(self.dst) as z:
            self.assertEqual(len(ET.fromstring(z.read("parts/props.xml"))), 0)

    def test_labels_and_macros_skipped(self):
        self.write({**package(), "docProps/custom.xml": CUSTOM.replace("联系人姓名", "MSIP_Label_123_Name")})
        self.skipped()
        self.write({**package(), "docMetadata/LabelInfo.xml": "<labelList/>"})
        self.skipped()
        self.write({**package(), "word/vbaProject.bin": b"dummy"})
        self.skipped()

    def test_signature_indicators(self):
        for indicator in ("path", "relationship", "type"):
            with self.subTest(indicator=indicator):
                self.write(package(signature=indicator))
                self.skipped()
        self.write({**package(), "docProps/app.xml":
                    APP.replace("</Properties>", "<DigSig>sample</DigSig></Properties>")})
        self.skipped()

    def test_bad_archives(self):
        self.src.write_bytes(b"invalid zip")
        self.skipped()
        self.src.write_bytes(bytes.fromhex("d0cf11e0a1b11ae1") + bytes(504))
        self.skipped()
        self.write({"document.xml": "<root/>"})
        self.skipped()
        self.write(package(), duplicate=True)
        self.skipped()
        self.write({**package(), "word/../outside.xml": "<root/>"})
        self.skipped()
        self.assertFalse((self.folder / "outside.xml").exists())
        self.write({**package(), "docProps/core.xml": "<broken>"})
        self.skipped()

    def test_encrypted_zip_flag(self):
        self.write(package())
        blob = bytearray(self.src.read_bytes())
        blob[6] |= 1
        blob[blob.index(b"PK\x01\x02") + 8] |= 1
        self.src.write_bytes(blob)
        self.skipped()

    @unittest.skipUnless(openpyxl, "未安装 openpyxl")
    def test_excel_round_trip(self):
        self.src = self.src.with_suffix(".xlsx")
        self.dst = self.dst.with_suffix(".xlsx")
        wb = openpyxl.Workbook()
        wb.properties.creator = "原始作者"
        wb.properties.lastModifiedBy = "保存者"
        wb.active.append([2, 7, "=A1+B1"])
        wb.save(self.src)
        wb.close()
        clean_office.clean(self.src, self.dst)
        wb = openpyxl.load_workbook(self.dst)
        self.addCleanup(wb.close)
        self.assertEqual(tuple(wb.active.values), ((2, 7, "=A1+B1"),))
        self.assertNotEqual(wb.properties.creator, "原始作者")
        self.assertNotEqual(wb.properties.lastModifiedBy, "保存者")


if __name__ == "__main__":
    unittest.main()
