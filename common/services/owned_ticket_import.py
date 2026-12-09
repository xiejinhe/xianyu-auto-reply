"""自有票表格批量导入解析（纯函数）。

只做「表格 → 行数据」，不写库、不调 AI、不依赖 Windows OCR，服务器/Linux 可直接运行。
支持 .xlsx/.xls（openpyxl）与 .csv（自动识别 UTF-8/GBK），前端只负责上传文件。
"""
from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime
from typing import Any, Dict, List, Tuple

from openpyxl import load_workbook

# 表头别名：先精确匹配，再包含匹配（长别名优先），避免「排」误伤「排数」
_HEADER_ALIASES: Dict[str, Tuple[str, ...]] = {
    "day": ("日期", "day"),
    "face": ("价位", "票面", "face"),
    "section": ("区域", "区段", "section"),
    "row": ("排数", "排", "row"),
    "seat": ("座位", "seat"),
    "qty": ("数量", "qty"),
    "sale": ("售价", "sale"),
    "cost": ("结算价", "成本", "cost"),
}

_PAREN_RE = re.compile(r"[（(][^）)]*[）)]")
_SPACE_RE = re.compile(r"[\s\u3000]+")
_NUM_RE = re.compile(r"\d+(?:\.\d+)?")
_TEXT_OR_DIGIT_RE = re.compile(r"[A-Za-z\u4e00-\u9fff]")


def _text(value: Any) -> str:
    """单元格转文本：整数浮点去掉小数点，日期按 月.日 输出。"""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, datetime):
        return f"{value.month}.{value.day}"
    if isinstance(value, date):
        return f"{value.month}.{value.day}"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _normalize_header(value: Any) -> str:
    """去空格与（括号内容），大小写归一，方便识别中文/英文表头。"""
    text = _PAREN_RE.sub("", _text(value))
    return _SPACE_RE.sub("", text).strip().lower()


def _match_field(header: Any) -> str | None:
    """把一个表头单元格映射到内部字段名，识别不了返回 None。"""
    name = _normalize_header(header)
    if not name:
        return None
    for field, aliases in _HEADER_ALIASES.items():
        if name in aliases:
            return field
    candidates: List[Tuple[int, str]] = []
    for field, aliases in _HEADER_ALIASES.items():
        for alias in aliases:
            if alias in name:
                candidates.append((len(alias), field))
    return max(candidates)[1] if candidates else None


def _find_header(rows: List[Tuple[Any, ...]]) -> Tuple[int, Dict[str, int]]:
    """在前 30 行内找表头；找不到「售价」列直接报错。"""
    for index, row in enumerate(rows[:30]):
        fields: Dict[str, int] = {}
        for col, cell in enumerate(row):
            field = _match_field(cell)
            if field and field not in fields:
                fields[field] = col
        if "sale" in fields:
            return index, fields
    raise ValueError("未找到「售价」列，请检查表头是否包含 日期/价位/区域/排数/座位/数量/售价/结算价")


def _int(value: Any, default: int = 0) -> int:
    """从「2张」「1-2」等文本里取第一个整数。"""
    matched = re.search(r"-?\d+", _text(value).replace(",", ""))
    return int(matched.group()) if matched else default


def _price(value: Any) -> int:
    """价格取数字部分，「¥1,200」→ 1200；空或「已售」→ 0。"""
    matched = _NUM_RE.search(_text(value).replace(",", ""))
    return int(float(matched.group())) if matched else 0


def _face_value(value: Any) -> int:
    """票面取最长的数字段：cat2-1318→1318，优选1788→1788。"""
    nums = re.findall(r"\d+", _text(value).replace(",", ""))
    return int(max(nums, key=lambda n: (len(n), n))) if nums else 0


def _day_num(value: Any) -> int:
    """提取日号：12.18 周五→18，10.16日→16，20号→20。"""
    text = _text(value)
    matched = re.search(r"\d{1,2}\s*[.\-/月]\s*(\d{1,2})\s*日?", text)
    if matched:
        return int(matched.group(1))
    nums = [int(n) for n in re.findall(r"\d+", text)]
    for num in reversed(nums):
        if 1 <= num <= 31:
            return num
    return nums[-1] if nums else 0


def _cell(row: Tuple[Any, ...], col: int) -> Any:
    return row[col] if 0 <= col < len(row) else None


def _parse_rows(rows: List[Tuple[Any, ...]]) -> Tuple[List[Dict[str, Any]], List[str]]:
    """按表头逐行转换；xlsx 合并单元格的日期向下填充。"""
    header_index, fields = _find_header(rows)
    result: List[Dict[str, Any]] = []
    warnings: List[str] = []
    last_day = ""

    for offset, row in enumerate(rows[header_index + 1:], start=1):
        values = {field: _text(_cell(row, col)) for field, col in fields.items()}
        # 空行跳过；合并单元格续行只有日期有值，也算空行
        if not any(v for field, v in values.items() if field != "day"):
            continue
        if values.get("day"):
            last_day = values["day"]
        else:
            values["day"] = last_day

        day = values.get("day", "")
        face_raw = values.get("face", "")
        sale_raw = values.get("sale", "")
        cost_raw = values.get("cost", "")
        sold = "已售" in sale_raw or "已售" in cost_raw
        sale_price = 0 if sold else _price(sale_raw)
        cost_price = 0 if sold else _price(cost_raw)
        seat = values.get("seat", "")
        row_no = header_index + offset + 1

        if not sold and sale_price <= 0:
            warnings.append(f"第 {row_no} 行售价为空或无法识别，已按 0 导入")

        result.append({
            "day": day,
            "day_num": _day_num(day),
            # 价位含字母/中文时，原文写进 tier（如 cat2-1318、优选1788）
            "tier": face_raw if _TEXT_OR_DIGIT_RE.search(face_raw) else "",
            "face_value": _face_value(face_raw),
            "section": values.get("section", ""),
            "row": values.get("row", ""),
            # seat 保留给预览表格；seat_no 是独立字段，不再塞进 note
            "seat": seat,
            "seat_no": seat,
            "qty": _int(values.get("qty", ""), 1),
            "sale_price": sale_price,
            "cost_price": cost_price,
            "status": "sold" if sold else "available",
            "note": "",
        })
    return result, warnings


def _read_csv(content: bytes) -> List[Tuple[Any, ...]]:
    """CSV 自动探测 utf-8-sig / gbk 编码。"""
    text = ""
    for encoding in ("utf-8-sig", "gbk"):
        try:
            text = content.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError("CSV 编码无法识别，仅支持 UTF-8 / GBK")
    return [tuple(row) for row in csv.reader(io.StringIO(text, newline=""))]


def parse_table_file(
    filename: str, content: bytes, account_id: str, template_name: str
) -> dict:
    """解析上传表格；失败返回 {"success": False, "error": "..."}。

    account_id / template_name 为接口透传参数，解析层不写库，故暂不落到行数据。
    """
    _ = (account_id, template_name)
    try:
        if not content:
            raise ValueError("文件为空")
        ext = "." + (filename or "").rsplit(".", 1)[-1].lower()
        if ext in (".xlsx", ".xls"):
            # read_only + data_only：服务器只读解析，合并单元格靠下方逻辑向下填充
            workbook = load_workbook(io.BytesIO(content), data_only=True, read_only=True)
            last_error: ValueError | None = None
            for sheet in workbook.worksheets:
                rows = list(sheet.iter_rows(values_only=True))
                try:
                    rows_data, warnings = _parse_rows(rows)
                    break
                except ValueError as exc:
                    last_error = exc
            else:
                raise last_error or ValueError("未找到可解析的工作表")
            workbook.close()
        elif ext == ".csv":
            rows_data, warnings = _parse_rows(_read_csv(content))
        else:
            raise ValueError("仅支持 .xlsx / .xls / .csv 文件")

        return {"success": True, "rows": rows_data, "warnings": warnings}
    except Exception as exc:
        return {"success": False, "error": str(exc) or "表格解析失败"}
