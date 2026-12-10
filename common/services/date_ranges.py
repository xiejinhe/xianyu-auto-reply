"""演出日期串展开（纯函数，无副作用、不依赖任何服务）。

把商品档案模板里手填的日期文本摊成稳定、可筛选的日期 key：
- 范围符：~ ～ - － — 至 到
- 列举符：、 , ， / 空格
- 支持 YYYY-MM-DD~DD / DD~DD（继承最近显式年月）/ DD / MM-DD~DD / YYYY.MM.DD
- 跨月、跨年按日历逐日展开；没有显式年份时用闰年基准步进，输出仍不带年份
- 显式非法日（2026-11-31、2 月 30 日）丢弃；范围尾超月长夹到月末
- 时间（20:15）与区号（220-222区）不当日期

输出格式沿用票务侧约定：有年份 -> YYYY.M.D，有月 -> M.D，只有日号 -> D。
本模块与票务仓代码无关，规则按约定实现，方便两侧独立演进。
"""
from __future__ import annotations

import calendar
import json
import re
from datetime import date
from typing import Any, Iterable, Optional

# 锚点：可选四位年份 + 月 + 日；末尾负向断言挡掉「1-10排 / 220-222区」这类区间号
_ANCHOR = re.compile(
    r"(?:(?P<y>\d{4})\s*[年\-/.]\s*)?"
    r"(?P<mo>\d{1,2})\s*[月\-/.]\s*(?P<d>\d{1,2})\s*[号日]?"
    r"(?![\d排区段座行层张连])"
)
# 带「号/日」后缀的裸日号：29号 / 21日（号后紧跟票面是常见写法，不否决）
_BARE_DAY = re.compile(r"(\d{1,2})\s*[号日]")
# 「18/19/20/22号」：整段只带一个后缀
_SLASH_LIST = re.compile(r"(\d{1,2}(?:\s*[/、]\s*\d{1,2}){1,})\s*[号日](?!\d)")
_RANGE_LINK = re.compile(r"[ \t]*[~～\-－—至到][ \t]*")
_LIST_LINK = re.compile(r"[ \t]*[、,，/][ \t]*|[ \t]+")
_DOT_NEXT = re.compile(r"[ \t]*\.[ \t]*(\d{1,2})(?!\d)")
_BARE_NUMBER = re.compile(r"(\d{1,2})(?!\d)")
_PURE_DAY = re.compile(r"\d{1,2}")
_SYNTHETIC_YEAR = 2000   # 无年份跨月步进用的闰年基准
_MAX_STEPS = 40000       # 防御性上限，异常范围不会把内存打爆


def _days_in_month(y: Optional[int], mo: int) -> int:
    if not 1 <= mo <= 12:
        return 0
    if mo != 2:
        return calendar.monthrange(2000, mo)[1]
    return 29 if y is None else calendar.monthrange(y, mo)[1]


def _valid_date(y: Optional[int], mo: Optional[int], d: int) -> bool:
    if not 1 <= d <= 31:
        return False
    if mo is None:
        return True
    return 1 <= mo <= 12 and d <= _days_in_month(y, mo)


def _key_of(y: Optional[int], mo: Optional[int], d: int) -> str:
    if y is not None:
        return f"{y}.{mo}.{d}"
    if mo is not None:
        return f"{mo}.{d}"
    return str(d)


def _sort_key(tup: tuple[Optional[int], Optional[int], int]) -> tuple[int, int, int]:
    y, mo, d = tup
    return (y if y is not None else -1, mo if mo is not None else -1, d)


class _Scanner:
    def __init__(self, src: str) -> None:
        self.src = src
        self.records: dict[tuple[Optional[int], Optional[int], int], str] = {}
        self.ctx_y: Optional[int] = None
        self.ctx_mo: Optional[int] = None
        self.last: Optional[tuple[Optional[int], Optional[int], int]] = None

    def add(self, y: Optional[int], mo: Optional[int], d: int, keep_year: bool = True) -> None:
        if not _valid_date(y, mo, d):
            return
        if not keep_year:
            y = None
        tup = (y, mo, d)
        self.records.setdefault(tup, _key_of(y, mo, d))

    def remember(self, value: tuple[Optional[int], Optional[int], int]) -> None:
        self.last = value

    def _read_anchor(self, p: int) -> Optional[dict[str, Any]]:
        m = _ANCHOR.match(self.src, p)
        if not m:
            return None
        mo, d = int(m.group("mo")), int(m.group("d"))
        has_year = bool(m.group("y"))
        y = int(m.group("y")) if has_year else self.ctx_y
        if not has_year and self.ctx_mo is not None and mo < self.ctx_mo and y is not None:
            y += 1  # 月号递减视为次年（2026-12-31~01-02 -> 2027-01-02）
        # 显式写出的月日非法就整段丢弃，不让后面的数字降级成别的日期
        if not _valid_date(y, mo, d):
            return {"end": m.end(), "invalid": True}
        return {"end": m.end(), "y": y, "mo": mo, "d": d, "has_month": True, "has_year": has_year}

    @staticmethod
    def _read_bare_day(src: str, p: int) -> Optional[dict[str, Any]]:
        m = _BARE_DAY.match(src, p)
        if not m:
            return None
        return {"end": m.end(), "d": int(m.group(1)), "has_month": False}

    @staticmethod
    def _read_bare_number(src: str, p: int) -> Optional[dict[str, Any]]:
        m = _BARE_NUMBER.match(src, p)
        if not m:
            return None
        return {"end": m.end(), "d": int(m.group(1)), "has_month": False}

    def _resolve(self, tok: dict[str, Any]) -> Optional[tuple[Optional[int], Optional[int], int, int]]:
        d = tok["d"]
        if tok.get("has_month"):
            y, mo = tok["y"], tok["mo"]
            self.ctx_y, self.ctx_mo = y, mo
            return (y, mo, d, tok["end"])
        # 裸日/范围尾继承最近上下文；没有月时保持老式纯日号 key
        y = self.last[0] if self.last else self.ctx_y
        mo = self.last[1] if self.last else self.ctx_mo
        if mo is None:
            return (None, None, d, tok["end"]) if _valid_date(None, None, d) else None
        max_day = _days_in_month(y, mo)
        if max_day and d > max_day:
            d = max_day  # 11-30~31 -> 只到 11.30
        if not _valid_date(y, mo, d):
            return None
        return (y, mo, d, tok["end"])

    def add_one(self, value: tuple[Optional[int], Optional[int], int, int]) -> None:
        y, mo, d, _ = value
        self.add(y, mo, d)
        self.remember((y, mo, d))

    def add_range(self, start: tuple[Optional[int], Optional[int], int],
                  end: tuple[Optional[int], Optional[int], int]) -> None:
        sy, sm, sd = start
        ey, em, ed = end
        if sm is None or em is None:
            self.add_one((ey, em, ed, 0))
            return
        start_year = sy if sy is not None else _SYNTHETIC_YEAR
        end_year = ey if ey is not None else _SYNTHETIC_YEAR
        # 只有尾端确实排在起点之前才进位下一年；避免 12-30~01-02 膨胀成 11 个月
        if (end_year, em, ed) < (start_year, sm, sd):
            if ey is not None and sy is not None:
                return  # 两端都写了年份却倒序：无效范围，直接丢弃
            end_year += 1
        lo = date(start_year, sm, sd).toordinal()
        hi = date(end_year, em, ed).toordinal()
        if hi < lo:
            return
        keep_year = sy is not None or ey is not None
        for n, cursor in enumerate(range(lo, min(hi, lo + _MAX_STEPS) + 1)):
            cur = date.fromordinal(cursor)
            self.add(cur.year if keep_year else None, cur.month, cur.day, keep_year=keep_year)
            if n >= _MAX_STEPS:
                break
        self.remember(end)

    def parse_operand(self, p: int, kind: str) -> Optional[int]:
        tok = self._read_anchor(p)
        if not tok:
            tok = self._read_bare_day(self.src, p) or self._read_bare_number(self.src, p)
        if not tok:
            return None
        if tok.get("invalid"):
            return tok["end"]
        resolved = self._resolve(tok)
        if not resolved:
            return tok["end"]
        if kind == "range" and self.last:
            self.add_range(self.last, resolved[:3])
        else:
            self.add_one(resolved)
        return resolved[3]

    def consume_tail(self, start: int) -> int:
        p = start
        for _ in range(500):
            rest = self.src[p:]
            r = _RANGE_LINK.match(rest)
            if r:
                end = self.parse_operand(p + r.end(), "range")
                if end is None:
                    break
                p = end
                continue
            l = _LIST_LINK.match(rest)
            if l:
                end = self.parse_operand(p + l.end(), "list")
                if end is None:
                    break
                p = end
                continue
            dot = _DOT_NEXT.match(rest)
            if dot and self.last and self.last[1] is not None:
                y, mo = self.last[0], self.last[1]
                d = min(int(dot.group(1)), _days_in_month(y, mo) or 31)
                if _valid_date(y, mo, d):
                    self.add_one((y, mo, d, 0))
                    p += dot.end()
                    continue
            break
        return p

    def run(self) -> list[str]:
        pos = 0
        while pos < len(self.src):
            slash = _SLASH_LIST.match(self.src, pos)
            if slash:
                for part in re.split(r"[/、]", slash.group(1)):
                    part = part.strip()
                    if part.isdigit():
                        resolved = self._resolve({"d": int(part), "has_month": False, "end": 0})
                        if resolved:
                            self.add_one(resolved)
                pos = slash.end()
                continue
            anchor = self._read_anchor(pos)
            if anchor:
                if not anchor.get("invalid"):
                    resolved = self._resolve(anchor)
                    if resolved:
                        self.add_one(resolved)
                        pos = self.consume_tail(resolved[3])
                        continue
                pos = anchor["end"]
                continue
            bare = self._read_bare_day(self.src, pos)
            if bare:
                resolved = self._resolve(bare)
                if resolved:
                    # 裸日号只 add 不 remember，避免「29号、20号」互相继承
                    self.add(*resolved[:3])
                    pos = self.consume_tail(resolved[3])
                    continue
            pos += 1
        return [self.records[tup] for tup in sorted(self.records, key=_sort_key)]


def expand_date_ranges(value: Any) -> list[str]:
    """把日期串 / 日期串数组展开成规范化 key 列表（去重、排序、丢弃非法）。

    纯函数：不改入参、不访问 DB / 网络。数组按顿号拼接后统一扫描，
    这样「2026-12-18~21」「23~26」两个元素也能继承同一年月上下文。
    """
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        text = "、".join(str(x).strip() for x in value if str(x or "").strip())
    else:
        text = str(value).strip()
    if not text:
        return []
    # 纯日号输入（如 "28"）：老档案里就是日号，不当成时间/区号的一部分
    if _PURE_DAY.fullmatch(text):
        d = int(text)
        return [str(d)] if 1 <= d <= 31 else []
    return _Scanner(text).run()


def normalize_show_dates(value: Any) -> list[str]:
    """档案字段兼容层：优先展开；完全解析不出时保留老数据原样，不炸页面。"""
    if value is None:
        return []
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return []
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = None
        if isinstance(parsed, list):
            return normalize_show_dates(parsed)
        return expand_date_ranges(raw) or [raw]
    if isinstance(value, (list, tuple, set)):
        expanded = expand_date_ranges(value)
        if expanded:
            return expanded
        return [str(x).strip() for x in value if str(x or "").strip()]
    return []


__all__ = ["expand_date_ranges", "normalize_show_dates"]
