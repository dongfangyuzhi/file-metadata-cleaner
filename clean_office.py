"""直接重建 Open XML 包，不调用 Office，也不执行宏或刷新链接。"""

from __future__ import annotations

import shutil
import zipfile
from pathlib import Path
from urllib.parse import unquote
from xml.dom import minidom
from xml.etree import ElementTree as ET


MAIN = {
    ".docx": "word/document.xml", ".dotx": "word/document.xml",
    ".xlsx": "xl/workbook.xml", ".xltx": "xl/workbook.xml",
    ".pptx": "ppt/presentation.xml", ".potx": "ppt/presentation.xml",
    ".ppsx": "ppt/presentation.xml",
}
_PROPS = {
    "core-properties": "core", "extended-properties": "app",
    "custom-properties": "custom",
}
_APP_FIELDS = {"company", "manager", "template"}
_SIGNATURE = ("digital-signature", "digitalsignature", "vbaprojectsignature",
              "_xmlsignatures", "xmlsignature", "xmldsig", "signatureorigin")
_MIB = 1024 * 1024


def _key(name: str) -> str:
    return unquote(name, errors="strict").casefold()


def _xml(data: bytes):
    if b"<!doctype" in data.replace(b"\x00", b"").lower():
        raise ValueError("XML 中有 DTD 声明，已跳过")
    try:
        return ET.fromstring(data)
    except (ET.ParseError, LookupError) as exc:
        raise ValueError("Office 内部 XML 无法解析") from exc


def _small(z: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    if info.file_size > 16 * _MIB:
        raise ValueError("属性或关系清单过大，无法安全处理")
    return z.read(info)


def _inspect(z: zipfile.ZipFile, main: str):
    """从类型声明、包关系以及约定路径交叉识别属性和签名。"""
    parts = {}
    props = {}
    warnings = []
    total = 0
    for info in z.infolist():
        key = _key(info.filename)
        if any(token in key for token in _SIGNATURE):
            raise ValueError("检测到 Office 数字签名或签名部件")
        if info.flag_bits & 1:
            raise ValueError("Office 文件已加密")
        if (not key or key.startswith("/") or "\\" in key or ":" in key
                or any(p in ("", ".", "..") for p in key.rstrip("/").split("/"))):
            raise ValueError("Office 包含异常内部路径")
        if key in parts:
            raise ValueError("Office 包含重名部件")
        total += info.file_size
        if total > 2 * 1024 * _MIB or len(parts) >= 50000:
            raise ValueError("Office 展开后超过 2 GiB 或部件过多")
        parts[key] = info

    if "[content_types].xml" not in parts or "_rels/.rels" not in parts:
        raise ValueError("Office 包缺少类型或关系清单")

    def register(path: str, kind: str):
        name = _key(path).removeprefix("/").removeprefix("./")
        if name not in parts or name == main or props.get(name, kind) != kind:
            raise ValueError("Office 属性位置异常或缺失")
        props[name] = kind

    for kind in _PROPS.values():
        name = f"docprops/{kind}.xml"
        if name in parts:
            register(name, kind)

    main_targets = []
    external = False
    for key, info in parts.items():
        types = key == "[content_types].xml"
        if not types and not key.endswith(".rels"):
            continue
        root = _xml(_small(z, info))
        if root.tag.split("}")[-1] != ("Types" if types else "Relationships"):
            raise ValueError("Office 类型或关系清单异常")
        for node in root:
            typ = _key(node.get("ContentType" if types else "Type", ""))
            target = node.get("PartName" if types else "Target", "")
            if any(t in typ for t in _SIGNATURE):
                raise ValueError("检测到 Office 数字签名声明")
            if typ.endswith("/classificationlabels") or "classificationlabels+xml" in typ:
                raise ValueError("检测到文档敏感度标签，已保留原件")
            is_external = node.get("TargetMode", "").lower() == "external"
            external |= is_external
            if key == "_rels/.rels" and typ.endswith("/officedocument"):
                main_targets.append(_key(target).removeprefix("/").removeprefix("./"))
            for suffix, kind in _PROPS.items():
                if typ.endswith(("/" + suffix, "." + suffix + "+xml")):
                    if is_external or not target or key not in ("_rels/.rels", "[content_types].xml"):
                        raise ValueError("Office 属性指向外部或未支持的位置")
                    register(target, kind)
    if main not in parts or main_targets != [main]:
        raise ValueError("Office 主文档与扩展名不符或文件不完整")
    if any(n.endswith("vbaproject.bin") for n in parts):
        raise ValueError("检测到宏项目，无法可靠排除宏签名")
    if any("labelinfo.xml" in n for n in parts):
        raise ValueError("检测到敏感度标签部件，已跳过")
    if any("comment" in n or "person" in n or "people" in n or "/revisions/" in n
           for n in parts):
        warnings.append("含批注、人员或修订部件，姓名可能保留")
    if any("/media/" in n or "/embeddings/" in n or n.startswith("docprops/thumbnail")
           for n in parts):
        warnings.append("内嵌图片、附件或缩略图未清理")
    if external or any(n.startswith("customxml/") or "/externallinks/" in n for n in parts):
        warnings.append("请检查外部链接、路径或自定义 XML")
    if main.startswith("word/"):
        warnings.append("请检查修订作者、批注和文档域")
    elif main.startswith("ppt/"):
        warnings.append("请检查演讲者备注和隐藏幻灯片")
    elif main.startswith("xl/"):
        warnings.append("请检查隐藏表、批注、数据连接及工作簿内的保存路径")
    return parts, props, warnings


def _scrub(data: bytes, kind: str, warnings: list[str]):
    root = _xml(data)
    expected = "coreProperties" if kind == "core" else "Properties"
    if root.tag.split("}")[-1] != expected:
        raise ValueError("Office 属性部件的类型异常")
    if any(node.tag.split("}")[-1].casefold() in ("digsig", "signature") for node in root.iter()):
        raise ValueError("检测到 Office 属性中的数字签名标记")
    if kind != "app":
        if kind == "custom":
            if any(p.get("name", "").casefold().startswith(("msip_label_", "_iplabel_"))
                   for p in root):
                raise ValueError("自定义属性含敏感度标签，已跳过")
            if len(root):
                warnings.append("已清空自定义属性，请复核引用这些属性的域")
        # 新建空根元素，不遗留属性值、注释、作者或修订日期。
        return ET.tostring(ET.Element(root.tag), encoding="utf-8", xml_declaration=True)

    # 原样保留扩展属性中其余统计信息、部件标题和命名空间前缀。
    with minidom.parseString(data) as doc:
        for elem in list(doc.getElementsByTagName("*")):
            if elem.localName.casefold() in _APP_FIELDS:
                elem.parentNode.removeChild(elem)
        return doc.toxml(encoding="utf-8")


def _verify(dst, parts, props):
    with zipfile.ZipFile(dst) as out:
        if out.testzip() is not None or len(out.infolist()) != len(parts):
            raise ValueError("Office 副本完整性校验失败")
        for name, old in parts.items():
            new = out.getinfo(old.filename)
            if name not in props:
                if new.CRC != old.CRC or new.file_size != old.file_size:
                    raise ValueError("Office 非属性部件发生了变化")
                continue
            root = _xml(out.read(new))
            if props[name] == "app":
                if any(n.tag.split("}")[-1].casefold() in _APP_FIELDS for n in root.iter()):
                    raise ValueError("Office 公司或经理等属性仍存在")
            elif len(root) or root.attrib or (root.text or "").strip():
                raise ValueError("Office 属性清理结果未通过复核")


def clean(src: Path, dst: Path, anonymize: bool = False) -> list[str]:
    """只重写属性部件。调用端负责发布副本及清除未通过校验的临时文件。"""
    main = MAIN.get(src.suffix.lower())
    if not main:
        raise ValueError("暂不支持该 Office 格式")
    with src.open("rb") as f:
        if f.read(8) == bytes.fromhex("D0CF11E0A1B11AE1"):
            raise ValueError("文件已加密或为旧版 Office 二进制格式")
    try:
        with zipfile.ZipFile(src) as z:
            parts, props, warnings = _inspect(z, main)
            changed = {n: _scrub(_small(z, parts[n]), kind, warnings)
                       for n, kind in props.items()}
            with zipfile.ZipFile(dst, "x", compression=zipfile.ZIP_DEFLATED) as out:
                for key, info in parts.items():
                    # 不继承 ZIP 作者注释、文件时间或扩展字段内的系统标识。
                    new = zipfile.ZipInfo(info.filename)
                    new.compress_type = zipfile.ZIP_DEFLATED
                    if key in changed:
                        out.writestr(new, changed[key])
                    else:
                        with z.open(info) as a, out.open(new, "w") as b:
                            shutil.copyfileobj(a, b, 1024 * 1024)
        _verify(dst, parts, props)
        return warnings
    except (zipfile.BadZipFile, NotImplementedError, UnicodeError) as exc:
        raise ValueError("无法解读 Office 压缩包，格式异常或文件损坏") from exc
