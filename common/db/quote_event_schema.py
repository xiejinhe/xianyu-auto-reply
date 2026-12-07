"""报价事件审计表 xy_quote_events（幂等建表）。

票务 /api/ask 每返回一个 quote_id/event，就在报价回合落一条记录；
写入和 guard 回写都做best-effort，任何数据库异常只记日志，不能阻断回复。
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict

from loguru import logger
from sqlalchemy import text

from common.db.session import async_session_maker

XY_QUOTE_EVENT_DDL = {
    "xy_quote_events": """
        CREATE TABLE IF NOT EXISTS xy_quote_events (
            id BIGINT PRIMARY KEY AUTO_INCREMENT,
            quote_id VARCHAR(64) NOT NULL UNIQUE,
            account_id VARCHAR(80) NOT NULL DEFAULT '',
            chat_id VARCHAR(80) NULL,
            template_id VARCHAR(80) NOT NULL DEFAULT '',
            question TEXT NOT NULL,
            facts JSON NULL,
            level VARCHAR(32) NOT NULL DEFAULT '',
            hit_source VARCHAR(64) NOT NULL DEFAULT '',
            cost_price DECIMAL(10,2) NULL,
            sale_price DECIMAL(10,2) NULL,
            total_price DECIMAL(10,2) NULL,
            qty INT NOT NULL DEFAULT 0,
            markup_rule_id VARCHAR(80) NOT NULL DEFAULT '',
            rule_summary VARCHAR(300) NOT NULL DEFAULT '',
            ai_model VARCHAR(120) NOT NULL DEFAULT '',
            ai_used TINYINT NOT NULL DEFAULT 0,
            guard_result VARCHAR(32) NOT NULL DEFAULT 'pass',
            guard_reason VARCHAR(128) NULL,
            reply_text TEXT NULL,
            order_no VARCHAR(80) NULL,
            ask_at DATETIME NOT NULL,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            KEY idx_quote_events_ask_at (ask_at),
            KEY idx_quote_events_account (account_id, ask_at)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
}


async def ensure_quote_event_schema(conn, current_time: datetime | None = None) -> None:
    for table_name, ddl in XY_QUOTE_EVENT_DDL.items():
        await conn.execute(text(ddl))
        logger.info("报价事件表就绪: {}", table_name)


_INSERT_SQL = """
    INSERT IGNORE INTO xy_quote_events (
        quote_id, account_id, chat_id, template_id, question, facts, level, hit_source,
        cost_price, sale_price, total_price, qty, markup_rule_id, rule_summary,
        ai_model, ai_used, guard_result, guard_reason, reply_text, order_no, ask_at
    ) VALUES (
        :quote_id, :account_id, :chat_id, :template_id, :question, :facts, :level, :hit_source,
        :cost_price, :sale_price, :total_price, :qty, :markup_rule_id, :rule_summary,
        :ai_model, :ai_used, :guard_result, :guard_reason, :reply_text, :order_no, :ask_at
    )
"""


def _as_decimal(value: Any):
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    text_value = str(value or "").strip()
    if text_value:
        try:
            parsed = datetime.fromisoformat(text_value.replace("Z", "+00:00"))
            return parsed.replace(tzinfo=None)
        except ValueError:
            pass
    return datetime.now().replace(microsecond=0)


async def record_quote_event(
    *,
    quote_id: str,
    account_id: str,
    event: Dict[str, Any],
    chat_id: str = "",
    ai_model: str = "",
    ai_used: bool = False,
    reply_text: str = "",
) -> bool:
    """报价回合落一条事件；重复 quote_id 直接忽略，绝不抛错阻断回复。"""
    if not quote_id:
        return False
    facts = event.get("facts") if isinstance(event.get("facts"), dict) else {}
    try:
        facts_json = json.dumps(facts, ensure_ascii=False)
    except (TypeError, ValueError):
        facts_json = "{}"
    params = {
        "quote_id": str(quote_id)[:64],
        "account_id": str(account_id or "")[:80],
        "chat_id": str(chat_id or "")[:80] or None,
        "template_id": str(event.get("template_id") or "")[:80],
        "question": str(event.get("question") or ""),
        "facts": facts_json,
        "level": str(event.get("level") or "")[:32],
        "hit_source": str(event.get("hit_source") or "")[:64],
        "cost_price": _as_decimal(event.get("cost_price")),
        "sale_price": _as_decimal(event.get("sale_price")),
        "total_price": _as_decimal(event.get("total_price")),
        "qty": _as_int(event.get("qty"), 0),
        "markup_rule_id": str(event.get("markup_rule_id") or "")[:80],
        "rule_summary": str(event.get("rule_summary") or "")[:300],
        "ai_model": str(ai_model or "")[:120],
        "ai_used": 1 if ai_used else 0,
        "guard_result": "pass",
        "guard_reason": None,
        "reply_text": str(reply_text or "")[:2000],
        "order_no": None,
        "ask_at": _as_datetime(event.get("ask_at")),
    }
    try:
        async with async_session_maker() as session:
            result = await session.execute(text(_INSERT_SQL), params)
            await session.commit()
        return bool(getattr(result, "rowcount", 0))
    except Exception as exc:
        logger.warning("[报价事件] 落库失败（不影响回复）: {}", exc)
        return False


_UPDATABLE_FIELDS = {
    "ai_model", "ai_used", "reply_text", "guard_result", "guard_reason", "order_no",
}


async def update_quote_event_fields(quote_id: str, **fields: Any) -> None:
    """回写同一条 quote_id 的少量字段；白名单校验，失败只记日志。"""
    if not quote_id:
        return
    sets: dict[str, Any] = {}
    for key, value in fields.items():
        if key not in _UPDATABLE_FIELDS:
            continue
        if key == "guard_reason":
            value = (str(value or "")[:128] or None)
        elif key == "ai_used":
            value = 1 if value else 0
        elif key == "reply_text":
            value = str(value or "")[:2000]
        elif key == "guard_result":
            value = str(value or "pass")[:32]
        else:
            value = str(value or "")[:120]
        sets[key] = value
    if not sets:
        return
    assignments = ", ".join(f"{key}=:{key}" for key in sets)
    try:
        async with async_session_maker() as session:
            await session.execute(
                text(
                    f"UPDATE xy_quote_events SET {assignments} WHERE quote_id=:quote_id"
                ),
                {**sets, "quote_id": str(quote_id)[:64]},
            )
            await session.commit()
    except Exception as exc:
        logger.warning("[报价事件] 回写失败（不影响回复）: {}", exc)


async def update_quote_event_guard(
    quote_id: str,
    guard_result: str,
    guard_reason: str = "",
) -> None:
    """guard 拦截后回写同一条 quote_id；失败只记日志。"""
    await update_quote_event_fields(
        quote_id, guard_result=guard_result, guard_reason=guard_reason
    )
