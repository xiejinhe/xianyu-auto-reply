"""数据漏斗（基于 xy_quote_events）。

一次询价 → 报出 → 下单，加上 guard 拦截原因、档位/模板/命中来源分布。
只读统计，登录态即可；空表返回全 0 结构，不 500。
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from loguru import logger
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user, get_db_session
from common.models.user import User

router = APIRouter(prefix="/funnel", tags=["数据漏斗"])

DEFAULT_DAYS = 7
MIN_DAYS = 1
MAX_DAYS = 90

KNOWLEDGE_NOTE = (
    "毛利仅按有成本价的报价估算，未扣手续费；报价（quoted）只算 level='yes'，"
    "其他档位（maybe/near/no 等）计入 quoted_other，guard_result='block' 计入 blocked。"
)


def _parse_days(raw: str) -> int:
    value = str(raw or "").strip()
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="days 必须是整数（1~90）"
        )
    return max(MIN_DAYS, min(MAX_DAYS, number))


def _empty_result(start: date, days: int) -> dict[str, Any]:
    today = date.today()
    return {
        "ok": True,
        "range": {"from": start.isoformat(), "to": today.isoformat()},
        "totals": {
            "quotes": 0,
            "quoted_yes": 0,
            "quoted_other": 0,
            "blocked": 0,
            "orders": 0,
            "gross_profit": 0.0,
        },
        "by_level": [],
        "by_template": [],
        "by_day": [
            {"date": (start + timedelta(days=i)).isoformat(), "count": 0, "quoted": 0, "blocked": 0}
            for i in range(days)
        ],
        "by_hit_source": [],
        "block_reasons": [],
        "knowledge_note": KNOWLEDGE_NOTE,
    }


@router.get("/stats")
async def funnel_stats(
    days: str = Query(default=str(DEFAULT_DAYS), description="统计天数，1~90，默认 7"),
    account_id: str | None = Query(default=None, description="闲鱼账号ID，留空=全部"),
    _: User = Depends(get_current_active_user),
    session: AsyncSession = Depends(get_db_session),
):
    days_count = _parse_days(days)
    account = str(account_id or "").strip()
    if len(account) > 80:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="account_id 超过 80 字符"
        )

    today = date.today()
    start = today - timedelta(days=days_count - 1)
    from_at = datetime.combine(start, time.min)
    to_at = datetime.combine(today + timedelta(days=1), time.min)

    where = " WHERE ask_at >= :from_at AND ask_at < :to_at"
    params: dict[str, Any] = {"from_at": from_at, "to_at": to_at}
    if account:
        where += " AND account_id = :account_id"
        params["account_id"] = account

    try:
        totals_row = (
            await session.execute(
                text(
                    "SELECT COUNT(*) AS quotes, "
                    "COALESCE(SUM(CASE WHEN level='yes' THEN 1 ELSE 0 END), 0) AS quoted_yes, "
                    "COALESCE(SUM(CASE WHEN level<>'yes' THEN 1 ELSE 0 END), 0) AS quoted_other, "
                    "COALESCE(SUM(CASE WHEN guard_result='block' THEN 1 ELSE 0 END), 0) AS blocked, "
                    "COALESCE(SUM(CASE WHEN order_no IS NOT NULL AND order_no<>'' THEN 1 ELSE 0 END), 0) AS orders, "
                    "COALESCE(SUM(CASE WHEN level='yes' AND cost_price IS NOT NULL AND sale_price IS NOT NULL "
                    "THEN (sale_price - cost_price) * qty ELSE 0 END), 0) AS gross_profit "
                    f"FROM xy_quote_events{where}"
                ),
                params,
            )
        ).mappings().first()

        by_level_rows = (
            await session.execute(
                text(
                    "SELECT level, COUNT(*) AS count FROM xy_quote_events"
                    f"{where} GROUP BY level ORDER BY count DESC"
                ),
                params,
            )
        ).mappings().all()

        by_template_rows = (
            await session.execute(
                text(
                    "SELECT template_id, COUNT(*) AS count, "
                    "COALESCE(SUM(CASE WHEN level='yes' THEN 1 ELSE 0 END), 0) AS quoted "
                    f"FROM xy_quote_events{where} GROUP BY template_id ORDER BY count DESC"
                ),
                params,
            )
        ).mappings().all()

        by_day_rows = (
            await session.execute(
                text(
                    "SELECT DATE(ask_at) AS day, COUNT(*) AS count, "
                    "COALESCE(SUM(CASE WHEN level='yes' THEN 1 ELSE 0 END), 0) AS quoted, "
                    "COALESCE(SUM(CASE WHEN guard_result='block' THEN 1 ELSE 0 END), 0) AS blocked "
                    f"FROM xy_quote_events{where} GROUP BY DATE(ask_at) ORDER BY day ASC"
                ),
                params,
            )
        ).mappings().all()

        by_hit_source_rows = (
            await session.execute(
                text(
                    "SELECT hit_source, COUNT(*) AS count, "
                    "COALESCE(SUM(CASE WHEN level='yes' THEN 1 ELSE 0 END), 0) AS quoted "
                    f"FROM xy_quote_events{where} GROUP BY hit_source ORDER BY count DESC"
                ),
                params,
            )
        ).mappings().all()

        block_reason_rows = (
            await session.execute(
                text(
                    "SELECT COALESCE(NULLIF(guard_reason, ''), '未记录原因') AS reason, "
                    "COUNT(*) AS count "
                    f"FROM xy_quote_events{where} AND guard_result='block' "
                    "GROUP BY reason ORDER BY count DESC"
                ),
                params,
            )
        ).mappings().all()
    except Exception as exc:  # 空表之外，表还没建也不能 500
        logger.warning("[数据漏斗] 查询失败，返回空结构: {}", exc)
        return _empty_result(start, days_count)

    totals = dict(totals_row or {})
    by_day_map = {
        str(row["day"])[:10]: row for row in by_day_rows if row.get("day") is not None
    }
    by_day = []
    for offset in range(days_count):
        day = (start + timedelta(days=offset)).isoformat()
        row = by_day_map.get(day)
        by_day.append(
            {
                "date": day,
                "count": int(row["count"] or 0) if row else 0,
                "quoted": int(row["quoted"] or 0) if row else 0,
                "blocked": int(row["blocked"] or 0) if row else 0,
            }
        )

    return {
        "ok": True,
        "range": {"from": start.isoformat(), "to": today.isoformat()},
        "totals": {
            "quotes": int(totals.get("quotes") or 0),
            "quoted_yes": int(totals.get("quoted_yes") or 0),
            "quoted_other": int(totals.get("quoted_other") or 0),
            "blocked": int(totals.get("blocked") or 0),
            "orders": int(totals.get("orders") or 0),
            "gross_profit": round(float(totals.get("gross_profit") or 0), 2),
        },
        "by_level": [
            {"level": str(row["level"] or ""), "count": int(row["count"] or 0)}
            for row in by_level_rows
        ],
        "by_template": [
            {
                "template_id": str(row["template_id"] or ""),
                "count": int(row["count"] or 0),
                "quoted": int(row["quoted"] or 0),
            }
            for row in by_template_rows
        ],
        "by_day": by_day,
        "by_hit_source": [
            {
                "hit_source": str(row["hit_source"] or ""),
                "count": int(row["count"] or 0),
                "quoted": int(row["quoted"] or 0),
            }
            for row in by_hit_source_rows
        ],
        "block_reasons": [
            {"reason": str(row["reason"] or "未记录原因"), "count": int(row["count"] or 0)}
            for row in block_reason_rows
        ],
        "knowledge_note": KNOWLEDGE_NOTE,
    }
