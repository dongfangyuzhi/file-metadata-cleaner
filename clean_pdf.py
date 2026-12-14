"""用 pypdf 完整重写 PDF 副本，仅清理文档信息及 XMP。"""

import re
from pathlib import Path
from typing import BinaryIO

from pypdf import PdfReader, PdfWriter
from pypdf.errors import DependencyError, FileNotDecryptedError, PyPdfError
from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject, NullObject, StreamObject


_SIGNED = "PDF 含数字签名或签名标记，重写会影响验签，已跳过"
_LOCKED = "PDF 已加密，已跳过"
_REMAINING = "PDF 副本仍含文档属性或 XMP，未通过复核"
_CREDENTIAL = re.compile(rb"c2pa[:./_]|dcterms:provenance|<ds:Signature\b", re.I)


def _check_history(stream: BinaryIO) -> None:
    # 增量更新可能使旧签名不再从当前目录可达。标准签名的字节范围是明文。
    tail = b""
    while block := stream.read(1024 * 1024):
        window = tail + block
        if re.search(rb"/ByteRange\s*\[\s*\d+", window):
            raise ValueError(_SIGNED)
        tail = window[-128:]
    stream.seek(0)


def _scan(reader: PdfReader, *, verify: bool) -> list[str]:
    """遍历目录可达对象，包含页面和 XObject，跳过已经访问的循环引用。"""
    if reader.is_encrypted:
        raise ValueError(_LOCKED)
    if not verify and "/Info" in reader.trailer:
        info = reader.trailer["/Info"]
        if isinstance(info, DictionaryObject) and any(
                str(k).lower().startswith(("/msip_label_", "/_iplabel_")) for k in info):
            raise ValueError("PDF 含敏感度标签，已跳过")
    if verify and any(key in reader.trailer for key in ("/Info", "/ID", "/Prev")):
        raise ValueError(_REMAINING)

    warnings: dict[str, None] = {}
    stack = [reader.root_object]
    seen = set()
    while stack:
        obj = stack.pop()
        if isinstance(obj, IndirectObject):
            obj = obj.get_object()
            if obj is None or isinstance(obj, IndirectObject):
                raise ValueError("PDF 包含无法解析的对象引用，已跳过")
        if not isinstance(obj, (DictionaryObject, ArrayObject)) or id(obj) in seen:
            continue
        seen.add(id(obj))
        if isinstance(obj, ArrayObject):
            stack.extend(obj)
            continue

        kind = obj["/Type"] if "/Type" in obj else None
        if (
            kind in ("/Sig", "/DocTimeStamp")
            or ("/SigFlags" in obj and isinstance(obj["/SigFlags"], int) and obj["/SigFlags"] & 1)
            or ("/AFRelationship" in obj and str(obj["/AFRelationship"]).lower().startswith("/c2pa"))
            or ("/Subtype" in obj and str(obj["/Subtype"]).lower().startswith("/application/c2pa"))
            or "/ByteRange" in obj
            or "/DocMDP" in obj
            or ("/FT" in obj and obj["/FT"] == "/Sig" and "/V" in obj
                and not isinstance(obj["/V"], NullObject))
        ):
            raise ValueError(_SIGNED)

        if "/Metadata" in obj:
            if verify:
                raise ValueError(_REMAINING)
            # 资源字典可用任意名字。如有同名图像、字体等，不能把它当成 XMP 删除。
            data = obj["/Metadata"]
            if not isinstance(data, NullObject) and (
                not isinstance(data, StreamObject)
                or ("/Type" in data and data["/Type"] != "/Metadata")
                or ("/Subtype" in data and data["/Subtype"] != "/XML")
            ):
                raise ValueError("PDF 中的 Metadata 可能是正文资源，已跳过")
            if isinstance(data, StreamObject):
                xmp = data.get_data().replace(b"\x00", b"")
                if _CREDENTIAL.search(xmp):
                    raise ValueError(_SIGNED)
                if b"msip_label_" in xmp.lower():
                    raise ValueError("PDF 元数据含敏感度标签，已跳过")
            # 先断开引用再克隆，防止另存时写入孤立的旧元数据流。
            del obj["/Metadata"]
        if kind == "/Metadata":
            # 除标准 /Metadata 入口外仍有对象引用此流，直接删除可能破坏正文。
            raise ValueError("PDF 含非标准位置的元数据流，无法安全清理，已跳过")

        if "/Annots" in obj:
            warnings["请复核 PDF 批注、批注作者和链接"] = None
        if "/AcroForm" in obj or "/XFA" in obj:
            warnings["请复核 PDF 表单中的个人信息"] = None
        if "/EmbeddedFiles" in obj or "/EF" in obj or kind == "/EmbeddedFile":
            warnings["PDF 内嵌附件及其文件名未清理"] = None
        if "/PieceInfo" in obj or "/JS" in obj:
            warnings["请复核 PDF 内的应用程序数据或脚本"] = None
        stack.extend(obj.values())
    return list(warnings)


def clean(src: Path, dst: Path, anonymize: bool = False) -> list[str]:
    """保留正文、批注和表单。anonymize 为兼容调用方而保留。"""
    created = False
    try:
        with src.open("rb") as source:
            _check_history(source)
            reader = PdfReader(source, strict=True)
            warnings = _scan(reader, verify=False)
            count = len(reader.pages)
            writer = PdfWriter()
            writer.pdf_header = reader.pdf_header
            # 只复制文档目录，避免复制 /Info、/ID、旧的增量更新和无引用对象。
            writer.clone_reader_document_root(reader)
            with dst.open("xb") as output:
                created = True
                writer.write(output)

        with dst.open("rb") as result:
            check = PdfReader(result, strict=True)
            _scan(check, verify=True)
            if len(check.pages) != count:
                raise ValueError("PDF 副本页数不符，未通过复核")
        created = False
        return warnings
    except (DependencyError, FileNotDecryptedError) as exc:
        raise ValueError(_LOCKED) from exc
    except (PyPdfError, RecursionError, KeyError, IndexError, TypeError) as exc:
        raise ValueError("PDF 结构异常或暂不支持，无法可靠重写，已跳过") from exc
    finally:
        if created:
            dst.unlink(missing_ok=True)
