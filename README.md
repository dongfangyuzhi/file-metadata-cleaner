# 文件属性清理

在本机批量清理 Office 文档、PDF 和照片中的作者、公司、拍摄位置等属性。原件保留，副本和处理报告分开存放。免安装版无需安装 Python 或 Office。

**[下载 Windows x64 免安装版 v1.0.0（ZIP，14.6 MB）](https://github.com/dongfangyuzhi/file-metadata-cleaner/releases/download/v1.0.0/FileMetadataCleaner-v1.0.0-windows-x64.zip)**　·　[版本说明](https://github.com/dongfangyuzhi/file-metadata-cleaner/releases/tag/v1.0.0)　·　[使用说明](使用说明.txt)

## 快速上手

1. 下载并校验 ZIP，全部解压后双击 `文件属性清理.exe`。
2. 点击「选择文件」或「选择文件夹」。默认包含子文件夹，可按需取消。
3. 确认输出位置，点击「开始清理」。每次运行都会新建一个以日期和时间命名的结果目录。
4. 点击「打开结果」，查看处理报告，逐项检查「文件副本」中的内容和属性。报告含原文件名，建议仅在本地留存。

## 清理范围

| 支持的格式 | 清理的属性 |
| --- | --- |
| DOCX、DOTX、XLSX、XLTX、PPTX、POTX、PPSX | 全部核心和自定义属性，包括作者、最后保存者、标题和时间，另移除公司、经理和模板名 |
| PDF | 文档信息、标准 XMP 元数据、文件标识和旧的增量保存记录 |
| 静态 JPG、JPEG、JFIF、PNG、WebP | 作者、GPS 位置、拍摄时间、相机信息、XMP、IPTC 和文字注释等 |

检测到常见数字签名、C2PA 内容凭证、加密或部分敏感度标签时，程序会跳过文件。旧版 DOC、XLS、PPT、宏文档、HEIC、RAW 和动图等不受支持。跳过或失败的文件不会进入副本目录。

**发送前请人工复核。** 文件名、正文、可见签字和印章、批注、修订、附件及内嵌图片仍可能包含个人信息。工具不更改 Windows 文件所有权或权限，也无法识别所有专有签章。清理属性可能影响引用属性的文档域及 PDF/A 合规性。

## 校验下载文件

本版本的 EXE **未进行代码签名**，Windows 可能提示发布者未知。请先确认下载来源，再在 ZIP 所在文件夹打开 PowerShell，运行以下命令核对 SHA-256。

```powershell
$expected = 'D11EE7334D2DAC5C3C1E883E08CBE031522D7D612BCABB69BED970077586DDAB'
$actual = (Get-FileHash -LiteralPath '.\FileMetadataCleaner-v1.0.0-windows-x64.zip' -Algorithm SHA256).Hash
$actual -eq $expected
```

返回 `True` 表示文件与此处列出的校验值一致。若返回 `False` 或报错，请先检查文件名及下载来源，暂勿运行。

## 从源码运行

以下命令在 Windows x64、Python 3.12 下测试。先在仓库根目录打开 PowerShell，创建独立环境并安装依赖。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

也可以从命令行处理文件或目录。默认递归处理子文件夹，可加 `--no-recursion` 只处理当前目录。参数 `-o` 指定存放结果的位置。

```powershell
.\.venv\Scripts\python.exe sanitize.py "D:\待处理" -o "D:\复核区"
```

退出码 `0` 表示全部成功，`1` 表示有跳过项，`2` 表示处理失败或运行出错。

## 打包与测试

在同一环境中执行以下命令。打包结果位于 `dist`，测试会使用临时样本检查属性清除、原件保护、签名跳过、Excel 公式和打包程序的批量处理结果。

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller==6.22.2 openpyxl==3.1.5
.\.venv\Scripts\python.exe -m PyInstaller --windowed --onefile --noupx --icon NONE --name 文件属性清理 --hidden-import PIL._webp --exclude-module cryptography --exclude-module Crypto --exclude-module setuptools --exclude-module openpyxl app.py
$env:CLEAN_EXE = (Resolve-Path '.\dist\文件属性清理.exe').Path
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
```

第三方组件的许可信息见 [第三方许可](第三方许可.txt)。
