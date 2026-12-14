"""静态照片脱敏。只重组容器，不重新压缩像素，输出前复核图像和方向。"""
from __future__ import annotations

import hashlib
import io
import re
import struct
import warnings
import zlib
from pathlib import Path

from PIL import Image


_LIMIT = 128 * 1024 * 1024
_SIGNED = "检测到数字签名或内容凭证标记（C2PA、JUMBF 等），保留原件。"
_MULTI = "动态图、多图或含附加媒体的照片不支持安全清理。"
_BROKEN = "照片结构异常，无法可靠清理。"
_CREDENTIAL = re.compile(rb'c2pa|jumbf|dcterms:provenance|<ds:Signature\b', re.I)
_NEXT_MARKER = re.compile(rb'\xff[^\x00\xff\xd0-\xd7]')


def _check_marker(data: bytes) -> None:
    if _CREDENTIAL.search(data):
        raise ValueError(_SIGNED)


def _jpeg_segment(tag: int, data: bytes) -> bytes:
    return b"\xff" + bytes([tag]) + struct.pack(">H", len(data) + 2) + data


def _jpeg(raw: bytes, exif: bytes) -> bytearray:
    # 渐进 JPEG 的扫描段之间也可能存在 APP 或 COM，不能在第一个 SOS 处停止检查。
    if not raw.startswith(b"\xff\xd8"):
        raise ValueError(_BROKEN)
    out = bytearray(raw[:2])
    pos = 2
    while pos < len(raw):
        if raw[pos] != 0xFF:
            raise ValueError(_BROKEN)
        while pos < len(raw) and raw[pos] == 0xFF:
            pos += 1
        if pos == len(raw):
            raise ValueError(_BROKEN)
        tag = raw[pos]
        pos += 1
        if tag == 0xD9:
            if raw[pos:].strip(b"\0\r\n\t "):
                raise ValueError(_MULTI)
            out += b"\xff\xd9"
            return out
        if tag == 0xEB:  # APP11 可承载 JUMBF 签名
            raise ValueError(_SIGNED)
        size = int.from_bytes(raw[pos:pos+2], "big")
        if size < 2 or pos + size > len(raw):
            raise ValueError(_BROKEN)
        block = raw[pos+2:pos+size]
        pos += size
        if exif and tag != 0xE0:
            out += _jpeg_segment(0xE1, exif)
            exif = b""
        if 0xE0 <= tag <= 0xEF or tag == 0xFE:
            _check_marker(block)
            if tag == 0xE2 and block.startswith(b"MPF\0"):
                raise ValueError(_MULTI)
            if tag == 0xE0 and block.startswith(b"JFIF\0") and len(block) >= 14:
                # 保留 JFIF 的像素密度，清掉缩略图和对应宽高。
                out += _jpeg_segment(tag, block[:12] + b"\0\0")
            elif tag == 0xE2 and block.startswith(b"ICC_PROFILE\0"):
                out += _jpeg_segment(tag, block)
            elif tag == 0xEE and block.startswith(b"Adobe") and len(block) >= 12:
                out += _jpeg_segment(tag, block[:12])
            continue
        if tag not in (0xC0, 0xC1, 0xC2, 0xC4, 0xDA, 0xDB, 0xDD):
            raise ValueError("此 JPEG 编码暂不支持。")
        out += _jpeg_segment(tag, block)
        if tag == 0xDA:
            # 跳过转义的 FF 00、填充字节和重启标记，原样保留熵编码数据。
            marker = _NEXT_MARKER.search(raw, pos)
            if not marker:
                raise ValueError(_BROKEN)
            out += memoryview(raw)[pos:marker.start()]
            pos = marker.start()
    raise ValueError(_BROKEN)


_PNG_KEEP = {
    b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"cHRM", b"gAMA", b"iCCP",
    b"sBIT", b"sRGB", b"bKGD", b"pHYs", b"cICP", b"mDCV", b"cLLI",
}


def _png(raw: bytes, exif: bytes) -> bytearray:
    out = bytearray(raw[:8])
    pos = 8
    while pos + 12 <= len(raw):
        size, kind = struct.unpack_from(">I4s", raw, pos)
        end = pos + size + 12
        if end > len(raw):
            raise ValueError(_BROKEN)
        if kind in (b"caBX", b"dSIG"):
            raise ValueError(_SIGNED)
        if kind in (b"acTL", b"fcTL", b"fdAT"):
            raise ValueError(_MULTI)
        if zlib.crc32(memoryview(raw)[pos+4:end-4]) != int.from_bytes(raw[end-4:end], "big"):
            raise ValueError("PNG 数据校验失败。")
        if kind in _PNG_KEEP:
            out += memoryview(raw)[pos:end]
        elif not kind[0] & 32:
            raise ValueError("PNG 含无法识别的关键数据块。")
        else:
            _check_marker(raw[pos+8:end-4])
        if kind == b"IHDR" and exif:
            payload = b"eXIf" + exif[6:]  # PNG 和 WebP 使用 TIFF 数据，不带 JPEG 前缀。
            out += struct.pack(">I", len(payload) - 4) + payload + struct.pack(">I", zlib.crc32(payload))
        if kind == b"IEND":
            if end != len(raw):
                raise ValueError(_MULTI)
            return out
        pos = end
    raise ValueError(_BROKEN)


def _webp(raw: bytes, exif: bytes) -> bytearray:
    if int.from_bytes(raw[4:8], "little") + 8 != len(raw):
        raise ValueError(_BROKEN)
    out = bytearray(raw[:12])
    pos = 12
    while pos + 8 <= len(raw):
        kind, size = struct.unpack_from("<4sI", raw, pos)
        end = pos + 8 + size
        if end + (size & 1) > len(raw):
            raise ValueError(_BROKEN)
        if kind in (b"C2PA", b"JUMB"):
            raise ValueError(_SIGNED)
        if kind in (b"ANIM", b"ANMF"):
            raise ValueError(_MULTI)
        if kind == b"VP8X":
            if size != 10:
                raise ValueError(_BROKEN)
            flags = raw[pos+8]
            if flags & 2:
                raise ValueError(_MULTI)
            # 清掉 XMP、EXIF 标记，仅在需要保留方向时重新标记 EXIF。
            out += raw[pos:pos+8] + bytes([(flags & ~12) | (8 if exif else 0)]) + raw[pos+9:end]
        elif kind in (b"VP8 ", b"VP8L", b"ICCP", b"ALPH"):
            out += memoryview(raw)[pos:end]
            if size & 1:
                out += b"\0"
        else:
            _check_marker(raw[pos+8:end])
        pos = end + (size & 1)
    if pos != len(raw):
        raise ValueError(_BROKEN)
    if exif:
        out += struct.pack("<4sI", b"EXIF", len(exif) - 6) + exif[6:]
        if len(exif) & 1:
            out += b"\0"
    struct.pack_into("<I", out, 4, len(out) - 8)
    return out


def _inspect(data: bytes | bytearray, *, cleaned: bool) -> tuple:
    with Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as im:
        if getattr(im, "is_animated", False):
            raise ValueError(_MULTI)
        im.load()
        for value in im.info.values():
            if isinstance(value, str):
                _check_marker(value.encode())
        tags = im.getexif()
        orientation = tags.get(274, 1)
        if 274 not in tags and im.info.get("xmp"):
            match = re.search(rb"""tiff:Orientation\s*(?:=\s*['"]|>)\s*([1-8])""", im.info["xmp"])
            if match:
                orientation = int(match[1])
        if not isinstance(orientation, int) or not 1 <= orientation <= 8:
            raise ValueError("照片方向信息异常。")
        if cleaned and (
            set(tags) - {274} or getattr(im, "text", None)
            or {"xmp", "comment", "photoshop", "flashpix"} & im.info.keys()
        ):
            raise ValueError("图片仍有待清理的属性。")
        digest = hashlib.sha256()
        for y in range(0, im.height, 128):
            digest.update(im.crop((0, y, im.width, min(y + 128, im.height))).tobytes())
        return (im.format, orientation, im.info.get("icc_profile"), im.size, im.mode,
                im.getpalette(), im.info.get("transparency"), digest.digest())


def clean(src: Path, dst: Path, anonymize: bool = False) -> list[str]:
    """写入尚不存在的副本，保留必要的色彩、方向、透明度和压缩图像数据。"""
    if src.stat().st_size > _LIMIT:
        raise ValueError("照片超过 128 MiB，跳过以避免占用过多内存。")
    raw = src.read_bytes()
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            before = _inspect(raw, cleaned=False)
            fmt, orientation, icc = before[:3]
            exif = Image.Exif()
            if orientation != 1:
                exif[274] = orientation
            output = {"JPEG": _jpeg, "PNG": _png, "WEBP": _webp}[fmt](
                raw, exif.tobytes() if exif else b""
            )
            del raw
            if _inspect(output, cleaned=True) != before:
                raise ValueError("照片的像素、色彩或显示方向复核失败。")
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ValueError("照片像素过大，跳过以避免占用过多内存。") from exc
    except (OSError, SyntaxError, KeyError, TypeError, IndexError, struct.error) as exc:
        raise ValueError(_BROKEN) from exc
    with dst.open("xb") as handle:
        handle.write(output)
    return ["保留了 ICC 色彩配置文件，其中可能有自定义作者或设备描述。"] if icc else []
