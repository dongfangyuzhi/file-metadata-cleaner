r"""本地文件属性清理。CLI 例子：python sanitize.py "D:\资料" -o "D:\复核" """
from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable, Iterator

import clean_office


PHOTOS = {".jpg", ".jpeg", ".jfif", ".png", ".webp"}
SUPPORTED = set(clean_office.MAIN) | PHOTOS | {".pdf"}
LEGACY = {".doc", ".dot", ".xls", ".xlt", ".ppt", ".pps", ".pot"}
MACROS = {".docm", ".dotm", ".xlsm", ".xltm", ".xlsb", ".pptm", ".ppsm", ".potm"}
PREFIX = "脱敏结果_"
COPIES = "文件副本"
REPORT = "处理报告（仅供本地复核）.txt"
REMINDER = ("只清理适用的文件属性。请人工检查文件名、正文、签字盖章、批注、修订、"
            "隐藏内容、附件和内嵌图片。报告含文件名，请留在本地。")


@dataclass(frozen=True)
class Job:
    source: Path
    relative: Path
    skip: str = ""


@dataclass
class Result:
    folder: Path
    total: int
    done: int = 0
    skipped: int = 0
    failed: int = 0

    @property
    def count(self):
        return self.done + self.skipped + self.failed

    @property
    def summary(self):
        left = self.total - self.count
        return (f"已生成 {self.done} 份副本　跳过 {self.skipped} 项　失败 {self.failed} 项"
                + (f"　未处理 {left} 项" if left else ""))


def _reject_link(path: Path) -> bool:
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def _walk(source: Path, relative: Path, recursive: bool, stop) -> Iterator[Job]:
    if stop():
        return
    try:
        if _reject_link(source):
            yield Job(source, relative, "跳过符号链接或目录联接")
        elif source.is_dir():
            if source.name.startswith(PREFIX) and (source / REPORT).is_file():
                return
            for item in sorted(source.iterdir(), key=lambda p: p.name.casefold()):
                if stop():
                    return
                if not recursive and item.is_dir():
                    continue
                yield from _walk(item, relative / item.name, recursive, stop)
        elif not source.is_file():
            yield Job(source, relative, "文件不存在或不可访问")
        elif source.name.startswith(("~$", ".~lock.")):
            yield Job(source, relative, "跳过临时文件")
        else:
            yield Job(source, relative)
    except OSError:
        yield Job(source, relative, "无法读取此位置，请检查权限")


def discover(sources: list[Path], recursive=True, stop=lambda: False) -> Iterator[Job]:
    seen = set()
    for src in sources:
        start = Path() if len(sources) == 1 and src.is_dir() else Path(src.name)
        for job in _walk(src, start, recursive, stop):
            if job.source not in seen:
                seen.add(job.source)
                yield job


def default_base(first: Path) -> Path:
    return first if first.is_dir() and not _reject_link(first) else first.parent


def _new_result_folder(parent: Path) -> Path:
    parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    for num in range(1, 10001):
        path = parent / (PREFIX + stamp + (f"_{num}" if num > 1 else ""))
        try:
            path.mkdir()
            return path
        except FileExistsError:
            continue
    raise OSError("无法创建独立的结果目录")


def _clean(src: Path, tmp: Path) -> list[str]:
    ext = src.suffix.lower()
    if ext in clean_office.MAIN:
        return clean_office.clean(src, tmp)
    if ext == ".pdf":
        import clean_pdf
        if src.stat().st_size > 512 * 1024 * 1024:
            raise ValueError("PDF 超过 512 MiB，已跳过")
        return clean_pdf.clean(src, tmp)
    if ext in PHOTOS:
        import clean_photo
        return clean_photo.clean(src, tmp)
    if ext in LEGACY:
        raise ValueError("不支持旧版 Office 二进制格式")
    if ext in MACROS:
        raise ValueError("不处理可含宏的 Office 格式或二进制工作簿")
    raise ValueError("不支持这种格式")


def _publish(tmp: Path, target: Path) -> Path:
    # 结果文件只在校验通过后才出现。重名时追加序号，绝不替换已有文件。
    target.parent.mkdir(exist_ok=True, parents=True)
    for i in range(1, 10001):
        dst = target if i == 1 else target.with_name(f"{target.stem} ({i}){target.suffix}")
        try:
            if os.name == "nt":
                tmp.rename(dst)  # Windows rename 遇到已有目标时抛 FileExistsError
            else:
                os.link(tmp, dst)
            return dst
        except FileExistsError:
            continue
    raise OSError("重名文件过多")


def _one(job: Job, temp: Path, copies: Path) -> tuple[str, str]:
    if job.skip:
        return "跳过", job.skip
    try:
        src = job.source
        before = src.stat()
        notes = _clean(src, temp)
        after = src.stat()
        if (before.st_size, before.st_mtime_ns, before.st_ino) != (
                after.st_size, after.st_mtime_ns, after.st_ino):
            raise ValueError("处理期间原文件发生变化，请关闭文件后重试")
        actual = _publish(temp, copies / job.relative).relative_to(copies)
        if actual != job.relative:
            notes.insert(0, f"重名，副本另存为 {actual}")
        return "已生成", "；".join(notes) or "属性复核通过"
    except ValueError as exc:
        message = str(exc)
        # 不把解析库可能输出的原始字段值或文件片段写进日志。
        if not re.match(r"^[\u4e00-\u9fff]|^(Office|PDF|PNG|JPEG|XML|WebP|ZIP) ", message):
            message = "文件内容异常，无法可靠处理"
        return "跳过", message
    except ImportError as exc:
        return "失败", f"缺少运行依赖 {exc.name}，请检查安装环境"
    except PermissionError:
        return "失败", "无法读取原件或写入副本，请检查权限和文件占用"
    except OSError as exc:
        return "失败", f"读写错误（{exc.errno}），请检查文件、路径和剩余空间"
    except Exception as exc:
        return "失败", f"处理或验证异常（{type(exc).__name__}），未生成副本"
    finally:
        temp.unlink(missing_ok=True)


def run(sources: Iterable[Path], output: Path | None = None, *, recursive: bool = True,
        progress: Callable[[int, int, str, str], None] = lambda *args: None,
        stop: Callable[[], bool] = lambda: False) -> Result:
    paths = [Path(os.path.abspath(p)) for p in sources]
    if not paths:
        raise ValueError("请先选择文件或文件夹")
    base = Path(output).absolute() if output else default_base(paths[0])
    jobs = list(discover(paths, recursive, stop))
    if stop():
        raise ValueError("已停止扫描，未生成副本")
    if not jobs:
        raise ValueError("没有找到文件，请检查选择范围")
    folder = _new_result_folder(base)
    result = Result(folder, len(jobs))
    copies = folder / COPIES
    copies.mkdir()
    with (folder / REPORT).open("x", encoding="utf-8-sig", errors="replace") as report:
        print("文件属性清理报告", datetime.now().strftime("%Y-%m-%d %H:%M:%S"), file=report)
        print(REMINDER, "\n已跳过和失败的项目均未放入副本目录。\n", file=report, flush=True)
        with tempfile.TemporaryDirectory(prefix=".pending-", dir=folder) as staging:
            for job in jobs:
                if stop():
                    break
                label = str(job.relative) if job.relative != Path() else job.source.name
                label = re.sub(r"[\x00-\x1f\u202a-\u202e\u2066-\u2069]", " ", label)
                progress(result.count, result.total, label, "")
                status, reason = _one(job, Path(staging) / "pending.tmp", copies)
                if status == "已生成":
                    result.done += 1
                elif status == "跳过":
                    result.skipped += 1
                else:
                    result.failed += 1
                entry = f"[{status}] {label}　{reason}"
                print(entry, file=report, flush=True)
                progress(result.count, result.total, label, entry)
        print("\n" + result.summary, file=report)
    return result


def cli() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure") and not stream.isatty():
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="本地清理 Office、PDF 和照片的属性，保留原件。")
    parser.add_argument("paths", nargs="+", type=Path, help="一个或多个文件或文件夹")
    parser.add_argument("-o", "--output", type=Path, help="存放新结果目录的位置")
    parser.add_argument("--no-recursion", action="store_true", help="不进入子文件夹")
    args = parser.parse_args()
    try:
        res = run(args.paths, args.output, recursive=not args.no_recursion,
                  progress=lambda i, n, s, line: print(line) if line else None)
    except (ValueError, OSError) as exc:
        print(f"未完成　{exc}", file=sys.stderr)
        return 2
    print(res.summary, res.folder, REMINDER, sep="\n")
    return 2 if res.failed else (1 if res.skipped else 0)


if __name__ == "__main__":
    raise SystemExit(cli())
