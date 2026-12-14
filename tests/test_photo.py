import io
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

from PIL import Image, ImageCms, PngImagePlugin

from clean_photo import clean


def picture(fmt, mode="RGB", **options):
    picture = Image.new(mode, (33, 20), "orange")
    picture.paste("blue", (0, 0, 15, 10))
    buf = io.BytesIO()
    picture.save(buf, fmt, **options)
    return buf.getvalue()


def png_block(kind, value):
    return struct.pack(">I", len(value)) + kind + value + struct.pack(">I", zlib.crc32(kind + value))


class PhotoTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def check_photo(self, raw, name, expected=None):
        source = self.root / name
        output = self.root / (name + ".tmp")
        source.write_bytes(raw)
        warnings = clean(source, output)
        self.assertEqual(source.read_bytes(), raw)
        self.assertNotIn(b"Alice", output.read_bytes())
        with Image.open(source) as before, Image.open(output) as after:
            self.assertEqual(before.tobytes(), after.tobytes())
            self.assertEqual(before.info.get("icc_profile"), after.info.get("icc_profile"))
            self.assertEqual(dict(after.getexif()), expected or {})
            self.assertFalse(getattr(after, "text", None))
            for item in ("xmp", "comment", "photoshop"):
                self.assertNotIn(item, after.info)
        return warnings

    def check_skip(self, raw, name, pattern):
        source, output = self.root / name, self.root / "副本.tmp"
        source.write_bytes(raw)
        with self.assertRaisesRegex(ValueError, pattern):
            clean(source, output)
        self.assertFalse(output.exists())
        self.assertEqual(source.read_bytes(), raw)

    def test_author_gps_xmp_orientation_color(self):
        tags = Image.Exif()
        tags[274] = 6
        tags[315] = "Alice"
        tags[34853] = {1: "N", 2: (31.0, 0.0, 15.0), 3: "E", 4: (121.0, 0.0, 33.0)}
        text = PngImagePlugin.PngInfo()
        text.add_text("Author", "Alice", zip=True)
        text.add_itxt("XML:com.adobe.xmp", "<Author>Alice</Author>")
        icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        for fmt in ("JPEG", "PNG", "WEBP"):
            with self.subTest(fmt=fmt):
                raw = picture(fmt, "RGB" if fmt == "JPEG" else "RGBA", exif=tags,
                              xmp=b"<Author>Alice</Author>", icc_profile=icc,
                              progressive=True, pnginfo=text, comment=b"Alice")
                with Image.open(io.BytesIO(raw)) as image:
                    self.assertTrue(image.getexif().get_ifd(34853))
                warnings = self.check_photo(raw, "图片." + fmt.lower(), {274: 6})
                self.assertIn("ICC", warnings[0])

    def test_progressive_jpeg_iptc_and_late_comment(self):
        raw = picture("JPEG", progressive=True)
        info = b"Photoshop 3.0\0Alice"
        raw = raw[:2] + b"\xff\xed" + struct.pack(">H", len(info) + 2) + info + raw[2:]
        end = raw.rfind(b"\xff\xda")
        raw = raw[:end] + b"\xff\xfe\x00\x07Alice" + raw[end:]
        self.check_photo(raw, "渐进.jpg")

    def test_no_unneeded_exif(self):
        tags = Image.Exif()
        tags[315] = "Alice"
        for fmt in ("JPEG", "PNG", "WEBP"):
            with self.subTest(fmt=fmt):
                name = "没有方向." + fmt
                self.check_photo(picture(fmt, exif=tags), name)
                with Image.open(self.root / (name + ".tmp")) as result:
                    self.assertNotIn("exif", result.info)

    def test_signature_markers_are_skipped(self):
        jpg = picture("JPEG")
        self.check_skip(jpg[:2] + b"\xff\xeb\x00\x06JP00" + jpg[2:], "签名.jpg", "数字签名")
        png = picture("PNG")
        for kind in (b"caBX", b"dSIG"):
            self.check_skip(png[:33] + png_block(kind, b"test") + png[33:], "签名.png", "数字签名")
        webp = picture("WEBP") + b"C2PA\x04\0\0\0test"
        webp = b"RIFF" + struct.pack("<I", len(webp) - 8) + webp[8:]
        self.check_skip(webp, "签名.webp", "数字签名")
        text = PngImagePlugin.PngInfo()
        text.add_itxt("XML:com.adobe.xmp", "<dcterms:provenance>url</dcterms:provenance>", zip=True)
        self.check_skip(picture("PNG", pnginfo=text), "凭证.png", "数字签名")

    def test_animation_and_trailers_are_skipped(self):
        frame = Image.new("RGB", (33, 20), "green")
        for fmt in ("PNG", "WEBP"):
            self.check_skip(picture(fmt, save_all=True, append_images=[frame]), "动画." + fmt, "动态")
        self.check_skip(picture("JPEG") + b"video", "动态照片.jpg", "附加媒体")
        self.check_skip(picture("PNG")[:-1], "截断.png", "异常")

    def test_existing_destination_safe(self):
        source = self.root / "原件.jpg"
        data = picture("JPEG", comment=b"Alice")
        source.write_bytes(data)
        with self.assertRaises(FileExistsError):
            clean(source, source)
        self.assertEqual(data, source.read_bytes())


if __name__ == "__main__":
    unittest.main()
