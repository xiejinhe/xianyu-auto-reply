"""从 .docx 里读纯文本，零第三方依赖。

Word 本质是个 zip，正文在 word/document.xml。按段落取 <w:t>，
表格里的段落也会被遍历到，标题/列表/表格内容都能读出来。
老式 .doc 不是 zip，会明确报错让老板另存为 .docx。
"""
from __future__ import annotations

import io
import zipfile
import xml.etree.ElementTree as ET

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = {"w": W_NS}


def extract_docx_text(data: bytes) -> str:
    if not data:
        return ""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            raw = archive.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError) as exc:
        raise ValueError("这不是有效的 .docx 文件，请在 Word 里另存为 .docx 后再上传") from exc

    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValueError("Word 文档内容读不出来，请另存一份新的 .docx 再试") from exc

    lines: list[str] = []
    for paragraph in root.findall(".//w:p", NS):
        text = "".join(node.text or "" for node in paragraph.findall(".//w:t", NS))
        text = text.replace("\u00a0", " ").strip()
        if text:
            lines.append(text)
    return "\n".join(lines)
