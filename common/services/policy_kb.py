"""政策知识库（轻量条款检索，不引入向量库）。

只负责「政策条款类」问答：取票、改期、退票、实名、位置随机、发票、儿童票。
价格一律走精确查库（票务 /api/ask + 加价规则），这里刻意不做价格语义匹配，
问题里出现价格意图时直接返回空数组，避免 AI 拿条款编价格。

存储：xy_system_settings 的 key `ai.policy_kb`，值是 JSON 数组：
    [{id, category, keywords: [...], answer, priority, enabled, confidence}]
读不到 / JSON 坏掉一律回默认条款，绝不让接口 500。
纯 Python 关键词加权 + 字符重叠度打分，不装任何依赖。
"""
from __future__ import annotations

import json
import re
import uuid
from typing import Any, Iterable, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from common.models.system_setting import SystemSetting

POLICY_KB_KEY = "ai.policy_kb"
POLICY_KB_DESCRIPTION = "政策条款知识库（取票/改期/退票/实名/位置/发票/儿童票），JSON 数组"

MAX_ITEMS = 100
MAX_ANSWER_LEN = 200
MAX_KEYWORDS = 20
MIN_MATCH_SCORE = 1.0
DEFAULT_TOP_K = 3

# 价格意图词：命中就走精确报价，条款检索不参与，避免瞎编价格
PRICE_INTENT_WORDS = (
    "多少钱", "价格", "报价", "票价", "什么价", "几块钱", "便宜", "优惠",
    "折扣", "加价", "面值", "总价", "付款", "拍下多少",
)


def default_policy_kb() -> list[dict[str, Any]]:
    """7 条默认条款：短、口语、20-60 字，绝不写具体价格。"""
    return [
        {
            "id": "policy-pickup",
            "category": "取票方式",
            "keywords": ["取票", "怎么取", "哪里取", "取票方式", "电子票", "纸质票", "出票"],
            "answer": "出票后按订单页提示取票，电子票一般扫码或凭短信进场，具体方式以出票通知为准。",
            "priority": 8,
            "enabled": True,
            "confidence": 1.0,
        },
        {
            "id": "policy-reschedule",
            "category": "改期",
            "keywords": ["改期", "改时间", "换个时间", "换场", "延期", "改签", "能改吗"],
            "answer": "能否改期以出票方为准，能改就按对方规则处理；不确定的我不随口承诺，先帮你确认。",
            "priority": 8,
            "enabled": True,
            "confidence": 1.0,
        },
        {
            "id": "policy-refund",
            "category": "退票",
            "keywords": ["退票", "退款", "不想要了", "退掉", "能退", "退不了"],
            "answer": "退票要看场次和出票方规则，能不能退、怎么退以对方为准，我先帮你问清楚再答复。",
            "priority": 8,
            "enabled": True,
            "confidence": 1.0,
        },
        {
            "id": "policy-realname",
            "category": "实名/身份证",
            "keywords": ["实名", "身份证", "证件", "实名制", "实名认证", "要证件吗"],
            "answer": "实名票要提供观演人身份证信息，进场凭身份证核验，信息只用于出票，不会外传。",
            "priority": 7,
            "enabled": True,
            "confidence": 1.0,
        },
        {
            "id": "policy-seat-random",
            "category": "位置随机",
            "keywords": ["位置", "座位", "排位", "随机", "几排", "坐哪", "连座"],
            "answer": "座位排位随机，以实际出票为准；有连座或指定区域需求可以提前说，尽量安排但不保证。",
            "priority": 7,
            "enabled": True,
            "confidence": 1.0,
        },
        {
            "id": "policy-invoice",
            "category": "发票",
            "keywords": ["发票", "开票", "报销", "发票抬头", "税号"],
            "answer": "可以开发票，出票后把抬头和税号发我，按出票方流程开具，电子发票发到你留的邮箱。",
            "priority": 6,
            "enabled": True,
            "confidence": 1.0,
        },
        {
            "id": "policy-children",
            "category": "儿童票",
            "keywords": ["儿童", "小孩", "孩子", "儿童票", "几岁", "身高", "带娃"],
            "answer": "儿童票一般按身高或年龄认定，具体标准以场馆和出票方为准；带小孩观演请提前说明。",
            "priority": 6,
            "enabled": True,
            "confidence": 1.0,
        },
    ]


def _as_bool(value: Any, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    if value is None or value == "":
        return default
    return str(value).strip().lower() in ("1", "true", "yes", "on", "是")


def _as_priority(value: Any) -> int:
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return 5
    return max(1, min(10, number))


def _as_confidence(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 1.0
    return max(0.0, min(1.0, round(number, 2)))


def _as_keywords(value: Any) -> list[str]:
    if isinstance(value, str):
        value = re.split(r"[,，、\s]+", value)
    if not isinstance(value, Iterable) or isinstance(value, (dict, bytes)):
        return []
    out: list[str] = []
    for item in value:
        keyword = str(item or "").strip()
        if keyword and keyword not in out:
            out.append(keyword[:20])
    return out[:MAX_KEYWORDS]


def normalize_items(raw: Any) -> list[dict[str, Any]]:
    """规整条款；非法条目直接丢弃（不抛错，读取路径要能兜底）。"""
    if isinstance(raw, str):
        raw = parse_json(raw)
    if not isinstance(raw, list):
        return []

    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_answers: set[str] = set()
    for index, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            continue
        answer = str(item.get("answer") or "").strip()
        keywords = _as_keywords(item.get("keywords") or item.get("keyword") or [])
        if not answer or not keywords:
            continue
        category = str(item.get("category") or "").strip() or "其他"
        item_id = str(item.get("id") or "").strip() or f"policy-{index}"
        # id / 答案文本去重：同 id 保留第一条，避免前端回传重复项
        if item_id in seen_ids:
            continue
        answer_key = re.sub(r"\s+", "", answer)
        if answer_key in seen_answers:
            continue
        seen_ids.add(item_id)
        seen_answers.add(answer_key)
        out.append(
            {
                "id": item_id[:64],
                "category": category[:40],
                "keywords": keywords,
                "answer": answer[:MAX_ANSWER_LEN],
                "priority": _as_priority(item.get("priority")),
                "enabled": _as_bool(item.get("enabled")),
                "confidence": _as_confidence(item.get("confidence")),
            }
        )
        if len(out) >= MAX_ITEMS:
            break
    return out


def parse_json(text: str) -> Any:
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return None


def enabled_items(items: Optional[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    return [item for item in (items or []) if item.get("enabled", True)]


async def load_policy_kb(session: Optional[AsyncSession] = None) -> list[dict[str, Any]]:
    """读条款；无 session、记录缺失、JSON 坏掉、条目全非法都回默认条款。"""
    if session is None:
        return default_policy_kb()
    try:
        result = await session.execute(
            select(SystemSetting.value).where(SystemSetting.key == POLICY_KB_KEY)
        )
        raw = result.scalar_one_or_none()
    except Exception:
        return default_policy_kb()
    items = normalize_items(raw)
    return items or default_policy_kb()


def _question_chars(question: str) -> set[str]:
    return {char for char in question if char.isalnum()}


def _is_price_question(question: str) -> bool:
    return any(word in question for word in PRICE_INTENT_WORDS)


def match_policy(
    question: str,
    items: Optional[list[dict[str, Any]]] = None,
    top_k: int = DEFAULT_TOP_K,
) -> list[dict[str, Any]]:
    """关键词加权打分：命中关键词个数 × priority + 字符重叠度。

    纯关键词门槛：一个关键词都没命中不返回（宁可空，不许瞎编）。
    价格类问题直接返回空数组，价格必须走精确查库。
    """
    text = str(question or "").strip().lower()
    if not text or _is_price_question(text):
        return []

    candidates = enabled_items(items if items is not None else default_policy_kb())
    question_chars = _question_chars(text)
    scored: list[dict[str, Any]] = []
    for item in candidates:
        keywords = [str(k).strip().lower() for k in item.get("keywords") or [] if str(k).strip()]
        hits = sum(1 for keyword in keywords if keyword in text)
        if hits <= 0:
            continue
        priority = _as_priority(item.get("priority"))
        answer_chars = _question_chars(str(item.get("answer") or "").lower())
        overlap = 0.0
        if question_chars and answer_chars:
            overlap = len(question_chars & answer_chars) / len(question_chars)
        score = round(hits * priority + 2.0 * overlap, 3)
        if score < MIN_MATCH_SCORE:
            continue
        scored.append(
            {
                "id": str(item.get("id") or ""),
                "category": str(item.get("category") or ""),
                "answer": str(item.get("answer") or ""),
                "score": score,
            }
        )

    scored.sort(key=lambda row: row["score"], reverse=True)
    limit = max(1, min(10, int(top_k or DEFAULT_TOP_K)))
    return scored[:limit]


def validate_items(raw: Any) -> list[dict[str, Any]]:
    """保存前校验；不合格抛 ValueError（路由转 400）。"""
    if not isinstance(raw, list):
        raise ValueError("items 必须是数组")
    if len(raw) > MAX_ITEMS:
        raise ValueError(f"最多 {MAX_ITEMS} 条条款")
    if not raw:
        raise ValueError("至少保留 1 条条款；不想用某条就把它 enabled 设为 false")
    normalized = normalize_items(raw)
    if len(normalized) != len(raw):
        raise ValueError(
            "存在不合法或重复条款：answer 不能为空、keywords 必须是非空数组、answer 不能重复"
        )
    return normalized


async def save_policy_kb(
    session: AsyncSession, items: Any
) -> dict[str, Any]:
    """校验并保存到 xy_system_settings；返回 {items, count}。"""
    normalized = validate_items(items)
    # id 缺失的条目在 normalize 时按序号补齐（policy-1、policy-2…），这里换成随机 id
    used_ids = {item["id"] for item in normalized}
    for item in normalized:
        if item["id"].startswith("policy-") and item["id"][7:].isdigit():
            generated = f"policy-{uuid.uuid4().hex[:8]}"
            while generated in used_ids:
                generated = f"policy-{uuid.uuid4().hex[:8]}"
            item["id"] = generated
            used_ids.add(generated)

    payload = json.dumps(normalized, ensure_ascii=False)
    result = await session.execute(
        select(SystemSetting).where(SystemSetting.key == POLICY_KB_KEY)
    )
    record = result.scalar_one_or_none()
    if record:
        record.value = payload
    else:
        session.add(
            SystemSetting(
                key=POLICY_KB_KEY,
                value=payload,
                description=POLICY_KB_DESCRIPTION,
            )
        )
    await session.commit()
    return {"items": normalized, "count": len(normalized)}
