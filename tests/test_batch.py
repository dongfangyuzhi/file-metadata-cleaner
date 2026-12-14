"""仅对临时目录内生成的文件操作，同时可用于打包后实测。"""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZIP_DEFLATED

from PIL import Image
from pypdf import PdfReader, PdfWriter

import sanitize
from test_office import package


def make_files(folder):
    child = folder / "子文件夹"
    child.mkdir(parents=True)
    tags = Image.Exif()
    tags[274] = 6
    tags[315] = "Secret Photographer"
    for ext in ("png", "jpg", "webp"):
        Image.new("RGB", (38, 22), "#A83914").save(child / f"照片.{ext}", exif=tags)
    for ext in ("docx", "xlsx", "pptx", "signed.docx"):
        parts = package("docx", signature="path") if ext == "signed.docx" else package(ext)
        with ZipFile(folder / ("资料." + ext), "w", ZIP_DEFLATED) as z:
            for name, data in parts.items():
                z.writestr(name, data)
    for encrypted in (True, False):
        writer = PdfWriter()
        writer.add_blank_page(120, 220)
        writer.add_metadata({"/Author": "Secret Writer"})
        if encrypted:
            writer.encrypt("sample-password")
        writer.write(folder / ("加密.pdf" if encrypted else "文件.pdf"))
    (folder / "旧版.doc").write_bytes(b"legacy")
    (folder / "错误.png").write_bytes(b"bad")
    (folder / "不支持.xyz").write_bytes(b"abc")


def snapshot(path):
    return {p.relative_to(path): (p.read_bytes(), p.stat().st_mtime_ns)
            for p in path.rglob("*") if p.is_file()}


class BatchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.input = self.root / "测试 输入"
        self.output = self.root / "交付前复核"
        make_files(self.input)

    def check_outputs(self, folder):
        copies = folder / sanitize.COPIES
        paths = {str(p.relative_to(copies).as_posix()) for p in copies.rglob("*") if p.is_file()}
        self.assertEqual(paths, {"资料.docx", "资料.xlsx", "资料.pptx", "文件.pdf",
                                "子文件夹/照片.png", "子文件夹/照片.jpg", "子文件夹/照片.webp"})
        self.assertEqual(len(list(folder.iterdir())), 2)
        lines = (folder / sanitize.REPORT).read_text(encoding="utf-8-sig")
        self.assertEqual(lines.count("[跳过]"), 5, lines)
        self.assertIn("数字签名", lines)
        self.assertIn("加密", lines)
        self.assertNotIn(str(self.root), lines)
        self.assertNotIn("Secret", lines)
        self.assertNotIn("原始作者", lines)
        self.assertIsNone(PdfReader(copies / "文件.pdf").metadata)
        for ext in ("docx", "xlsx", "pptx"):
            with ZipFile(copies / f"资料.{ext}") as doc:
                self.assertNotIn("原始作者".encode(), doc.read("docProps/core.xml"))
        for file in (copies / "子文件夹").iterdir():
            with Image.open(file) as pic:
                self.assertEqual(dict(pic.getexif()), {274: 6})

    def test_batch(self):
        before = snapshot(self.input)
        result = sanitize.run([self.input], self.output)
        self.assertEqual(snapshot(self.input), before)
        self.assertEqual((result.total, result.done, result.skipped, result.failed), (12, 7, 5, 0))
        self.check_outputs(result.folder)

    def test_nested_output_is_never_rescanned(self):
        result = sanitize.run([self.input])
        again = sanitize.run([self.input])
        self.assertNotEqual(result.folder, again.folder)
        self.assertEqual(result.total, again.total)
        self.check_outputs(again.folder)
        once = sanitize.run([self.input], recursive=False)
        self.assertEqual((once.total, once.done), (9, 4))

    def test_duplicate_paths_and_names(self):
        a = self.input / "文件.pdf"
        b = self.root / "文件.pdf"
        b.write_bytes(a.read_bytes())
        result = sanitize.run([a, a, b], self.output)
        self.assertEqual(result.total, 2)
        names = {p.name for p in (result.folder / sanitize.COPIES).iterdir()}
        self.assertEqual(names, {"文件.pdf", "文件 (2).pdf"})

    def test_cancel(self):
        progress = []
        result = sanitize.run([self.input], self.output, progress=lambda i, *_: progress.append(i),
                              stop=lambda: 2 in progress)
        self.assertEqual(result.count, 2)
        self.assertIn("未处理 10 项", result.summary)

    def test_error_keeps_unverified_output_out(self):
        def broken(src, tmp):
            tmp.write_bytes(b"unfinished")
            raise RuntimeError("private")
        with patch.object(sanitize, "_clean", broken):
            result = sanitize.run([self.input / "文件.pdf"])
        self.assertEqual(result.failed, 1)
        self.assertFalse(list((result.folder / sanitize.COPIES).iterdir()))
        self.assertFalse(list(result.folder.rglob("*.tmp")))
        self.assertNotIn("private", (result.folder / sanitize.REPORT).read_text(encoding="utf-8"))

    @unittest.skipUnless(os.environ.get("CLEAN_EXE"), "可设置 CLEAN_EXE 复测 Windows 成品")
    def test_packaged_application(self):
        before = snapshot(self.input)
        proc = subprocess.run([os.environ["CLEAN_EXE"], "--batch", str(self.input),
                               "-o", str(self.output)], timeout=90, check=False)
        self.assertEqual(snapshot(self.input), before)
        self.assertEqual(len(list(self.output.iterdir())), 1)
        self.check_outputs(next(self.output.iterdir()))
        self.assertEqual(proc.returncode, 1)  # 含跳过项


if __name__ == "__main__":
    unittest.main()
