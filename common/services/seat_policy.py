# -*- coding: utf-8 -*-
"""座位承诺闸：AI 对客回复里出现「具体排位/座位号」承诺时做兜底。

票务 /api/ask 会带 seat_policy::

    {can_promise_area: bool, can_promise_row: bool,
     can_promise_seat_no: bool, note: str}

语义：自有票库存里真有这个位置才能承诺；同行票/群票只能报区域、排位随机；
代拍位置随机，区域也不能承诺。

本模块只做纯文本判定，不依赖任何业务上下文 / 数据库 / 网络，
方便回归脚本直接 import 单测。

约定：
- 只认「排 / 座位号 / 固定位置」这类具体位置承诺，
  单纯区域（6区、内场、看台、VIP）不算违规。
- ticket_quote 里没有 seat_policy（老数据）时保守处理：
  只拦「号座 / 座位号 / 固定座位」这类强承诺，单纯「X排」放行。
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

# 中文数字，用于「第三排」「前十排」这类写法
_CN_NUM = "一二三四五六七八九十两"

# 强承诺：座位号 / 固定座位 / 保证有位置 —— 老数据也要拦
_STRONG_PATTERNS = (
    # 2排5号 / 第三排5号 —— 排位 + 座位号，属于具体位置承诺
    re.compile(
        rf"(?:\d{{1,3}}|[{_CN_NUM}]{{1,3}})\s*排\s*\d{{1,3}}\s*号"
    ),
    # 5号座 / 5号座位 / 12号座
    re.compile(rf"\d{{1,3}}\s*号\s*座"),
    # 5座 / 2排5号座（排除座椅）
    re.compile(rf"\d{{1,3}}\s*座(?!椅)"),
    # 座位号 / 座号
    re.compile(r"座位\s*号|座号"),
    # 固定座位 / 固定座
    re.compile(r"固定\s*座(?:位|号)?"),
    # 保证有位置 / 保证位置 / 确保有位置
    re.compile(r"(?:保证|确保|包)\s*(?:有|能|给)?\s*(?:位置|座位)"),
    # 前排小号 / 小号座位
    re.compile(r"(?:前排)?\s*小号\s*(?:座位|位)?"),
)

# 具体排位：「3排」「第三排」「前3排」「前十排」「3-8排」
_ROW_EXACT = re.compile(
    rf"(?:前\s*|第\s*)?(?:\d{{1,3}}|[{_CN_NUM}]{{1,3}})\s*排(?![队行号长])"
)
_ROW_RANGE = re.compile(
    rf"(?:\d{{1,3}}|[{_CN_NUM}]{{1,3}})\s*[-–—~～至到]\s*"
    rf"(?:\d{{1,3}}|[{_CN_NUM}]{{1,3}})\s*排"
)
_ROW_PATTERNS = (_ROW_RANGE, _ROW_EXACT)

# 安全重写时保留的区域 / 票面位置（只保留区域，不保留排位）
_AREA = re.compile(
    r"(?:内场|外场|看台|包厢|楼座|VIP\s*\d*|vip\s*\d+|\d{1,2}\s*区(?!域)|[A-Za-z]\s*区)"
)

# 安全重写时保留的价格（形如 ¥3800 / ¥3800一张 / 3800元）
_PRICE = re.compile(
    r"[¥￥]\s*\d+(?:\.\d+)?(?:\s*(?:元|块钱|一张|/张|每张))?"
    r"|\d{2,6}\s*(?:元|块钱|一张)"
)


def _truthy(value: Any) -> bool:
    """seat_policy 里的标记既可能是 bool，也可能是 'true'/'1' 这类字符串。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value or "").strip().lower() in ("1", "true", "yes", "y", "是")


def _first_hit(text: str, patterns) -> str:
    """返回最早出现的命中片段；同一位置时按传入顺序优先。"""
    best = ""
    best_pos = len(text) + 1
    for pattern in patterns:
        match = pattern.search(text)
        if match and match.start() < best_pos:
            best = match.group(0)
            best_pos = match.start()
    return best


def _rewrite(text: str) -> str:
    """被拦后的安全话术：保留区域/价格，去掉排位。"""
    price = _first_hit(text, (_PRICE,)).strip()
    area = _first_hit(text, (_AREA,)).strip().replace(" ", "")
    bits = []
    if price:
        bits.append(price)
    if area:
        bits.append(f"区域是{area}")
    bits.append("具体排位随机，以实际出票为准")
    return "，".join(bits) + "。"


def check_seat_promise(
    reply: str, ticket_quote: Optional[Dict[str, Any]]
) -> Tuple[bool, str, str]:
    """判断回复里的具体位置承诺是否允许。

    Args:
        reply: AI 准备发给客户的回复
        ticket_quote: 票务 /api/ask 结果（可带 seat_policy）

    Returns:
        (allowed, reason, rewritten)
        - allowed=True 时 reason 为空、rewritten 为原文
        - allowed=False 时 reason 为 ``seat_promise:<命中片段>``，
          rewritten 为去掉排位的安全话术
    """
    text = (reply or "").strip()
    if not text:
        return True, "", text

    policy: Optional[Dict[str, Any]] = None
    if isinstance(ticket_quote, dict):
        raw = ticket_quote.get("seat_policy")
        if isinstance(raw, dict):
            policy = raw

    strong_hit = _first_hit(text, _STRONG_PATTERNS)
    row_hit = _first_hit(text, _ROW_PATTERNS)
    if not strong_hit and not row_hit:
        return True, "", text

    if policy is not None:
        row_ok = _truthy(policy.get("can_promise_row"))
        # 没给 can_promise_seat_no 时不额外收紧，按 can_promise_row 判
        seat_ok = _truthy(policy.get("can_promise_seat_no", True))
        if strong_hit:
            if row_ok and seat_ok:
                return True, "", text
        elif row_ok:
            return True, "", text
    elif not strong_hit:
        # 老数据没有 seat_policy：只拦强承诺，单纯「X排」放行，避免误伤回归
        return True, "", text

    hit = strong_hit or row_hit
    return False, f"seat_promise:{hit}", _rewrite(text)
