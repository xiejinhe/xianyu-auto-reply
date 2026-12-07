"""报价事件审计查询（登录态）。

对应 websocket 报价回合写入的 xy_quote_events；支持账号、日期范围、档位过滤和分页。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import deps
from common.models.user import User

router = APIRouter(tags=["报价事件"])


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d")
    except ValueError:
        return None


def _parse_facts(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (ValueError, TypeError):
            return {}
    return value if value is not None else {}


def _serialize(row: Any) -> dict[str, Any]:
    item = dict(row._mapping)
    item["facts"] = _parse_facts(item.get("facts"))
    for key in ("ask_at", "created_at"):
        if item.get(key) is not None and not isinstance(item[key], str):
            item[key] = item[key].isoformat(sep=" ")
    for key in ("cost_price", "sale_price", "total_price"):
        if item.get(key) is not None:
            item[key] = float(item[key])
    item["ai_used"] = bool(item.get("ai_used"))
    return item


@router.get("/quote-events")
async def list_quote_events(
    account_id: str | None = Query(default=None, description="闲鱼账号ID"),
    start_date: str | None = Query(default=None, description="开始日期 YYYY-MM-DD（含）"),
    end_date: str | None = Query(default=None, description="结束日期 YYYY-MM-DD（含）"),
    level: str | None = Query(default=None, description="报价档位，如 yes/no/list"),
    page: int = Query(default=1, ge=1, description="页码"),
    page_size: int = Query(default=20, ge=1, le=100, description="每页数量"),
    _: User = Depends(deps.get_current_active_user),
    session: AsyncSession = Depends(deps.get_db_session),
) -> dict:
    conditions: list[str] = []
    params: dict[str, Any] = {}

    if account_id:
        conditions.append("account_id = :account_id")
        params["account_id"] = account_id.strip()
    if level:
        conditions.append("level = :level")
        params["level"] = level.strip()
    start = _parse_date(start_date)
    if start is not None:
        conditions.append("ask_at >= :start_at")
        params["start_at"] = start
    end = _parse_date(end_date)
    if end is not None:
        conditions.append("ask_at < :end_at")
        params["end_at"] = end + timedelta(days=1)

    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    offset = (page - 1) * page_size
    total = await session.execute(
        text(f"SELECT COUNT(*) FROM xy_quote_events{where}"), params
    )
    total_count = int(total.scalar() or 0)

    rows = await session.execute(
        text(
            "SELECT quote_id, account_id, chat_id, template_id, question, facts, level, "
            "hit_source, cost_price, sale_price, total_price, qty, markup_rule_id, "
            "rule_summary, ai_model, ai_used, guard_result, guard_reason, reply_text, "
            "order_no, ask_at, created_at "
            f"FROM xy_quote_events{where} "
            "ORDER BY ask_at DESC, id DESC LIMIT :limit OFFSET :offset"
        ),
        {**params, "limit": page_size, "offset": offset},
    )
    items = [_serialize(row) for row in rows]
    return {
        "success": True,
        "message": "查询成功",
        "data": items,
        "total": total_count,
        "page": page,
        "page_size": page_size,
        "total_pages": (total_count + page_size - 1) // page_size if total_count else 0,
    }
