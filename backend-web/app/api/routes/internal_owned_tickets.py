"""票务系统内部自有票读写接口（票务侧不落副本）。

数据唯一真相源仍是闲鱼本系统的 xy_owned_tickets：
- 读：GET /api/v1/internal/owned-tickets（支持账号/模板包含匹配/状态/ID 列表/限量）
- 写：PUT /api/v1/internal/owned-tickets/{id}、DELETE /api/v1/internal/owned-tickets/{id}
- 不提供 POST：新增票仍在闲鱼自己的自有票管理页完成。

鉴权只走服务间共享令牌 X-Internal-Token，不依赖登录用户 / JWT。
所有写操作记审计日志（operator、reason、字段 before/after）。
"""
from __future__ import annotations

import json
from typing import Any, Dict, Optional, Set

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status as http_status
from loguru import logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db_session
from app.core.config import get_settings
from common.models import ItemProfile, OwnedTicket
from common.utils.internal_auth import INTERNAL_AUTH_HEADER, require_valid_internal_token

# 注意：api_router 在 _bootstrap.py 统一挂到 /api/v1，
# 所以这里的 prefix 只写 /internal/owned-tickets，对外即 /api/v1/internal/owned-tickets。
router = APIRouter(prefix="/internal/owned-tickets", tags=["内部接口-自有票"])

# 复用闲鱼自有票自己的序列化函数，保证字段完全一致（本文件不改 owned_tickets.py）
from .owned_tickets import _data as owned_ticket_data  # noqa: E402

UPDATABLE_FIELDS = ("status", "sale_price", "qty", "note", "seat_no")
ALLOWED_BODY_FIELDS = {"status", "sale_price", "qty", "note", "seat_no", "operator", "reason"}
ALLOWED_STATUS = ("available", "sold", "removed")
FORBIDDEN_FIELDS = {
    "id", "owner_id", "account_id", "day", "tier",
    "face_value", "section", "row", "item_id",
}


def _require_internal_auth(x_internal_token: Optional[str]) -> None:
    require_valid_internal_token(x_internal_token, get_settings().internal_api_token)


def _audit(action: str, ticket_id: int, operator: str, reason: str,
           before: Dict[str, Any], after: Dict[str, Any]) -> None:
    logger.info(
        "[内部自有票] {} id={} operator={} reason={} before={} after={}".format(
            action,
            ticket_id,
            operator or "",
            reason or "",
            json.dumps(before, ensure_ascii=False, default=str),
            json.dumps(after, ensure_ascii=False, default=str),
        )
    )


def _snapshot(t: OwnedTicket) -> Dict[str, Any]:
    return {key: getattr(t, key, None) for key in UPDATABLE_FIELDS}


async def _find_ticket(db: AsyncSession, ticket_id: int) -> OwnedTicket:
    t = (await db.execute(
        select(OwnedTicket).where(OwnedTicket.id == ticket_id)
    )).scalar_one_or_none()
    if not t:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail="这张自有票不存在",
        )
    return t


async def _attach_artist(db: AsyncSession, rows: list[OwnedTicket]) -> list[dict]:
    """有 template_name 就用它；否则从商品档案按 item_id 找 artist，找不到留空。"""
    data = [owned_ticket_data(t) for t in rows]
    missing_item_ids: Set[str] = {
        d["item_id"] for d in data
        if not d["template_name"] and d["item_id"]
    }
    artist_by_item: Dict[str, str] = {}
    if missing_item_ids:
        profiles = (await db.execute(
            select(ItemProfile.item_id, ItemProfile.artist).where(
                ItemProfile.item_id.in_(missing_item_ids)
            )
        )).all()
        for item_id, artist in profiles:
            artist_by_item[str(item_id)] = str(artist or "")

    for d in data:
        if d["template_name"]:
            d["artist"] = d["template_name"]
        else:
            d["artist"] = artist_by_item.get(d["item_id"], "")
    return data


@router.get("")
async def internal_list_owned_tickets(
    account_id: Optional[str] = None,
    template_name: Optional[str] = None,
    status: str = "available",
    ids: Optional[str] = None,
    limit: int = 200,
    x_internal_token: Optional[str] = Header(default=None, alias=INTERNAL_AUTH_HEADER),
    db: AsyncSession = Depends(get_db_session),
):
    """票务侧读自有票库存；默认只读 available，status=all 表示不过滤。"""
    _require_internal_auth(x_internal_token)

    wanted_ids: Optional[list[int]] = None
    if ids is not None and str(ids).strip():
        wanted_ids = []
        for part in str(ids).split(","):
            part = part.strip()
            if part.isdigit() and int(part) > 0:
                wanted_ids.append(int(part))
        if not wanted_ids:
            return {"success": True, "data": []}

    q = select(OwnedTicket)
    if account_id:
        q = q.where(OwnedTicket.account_id == account_id)
    if template_name:
        q = q.where(OwnedTicket.template_name.contains(template_name, autoescape=True))
    if wanted_ids is not None:
        q = q.where(OwnedTicket.id.in_(wanted_ids))
    if status and str(status).lower() != "all":
        q = q.where(OwnedTicket.status == status)

    q = q.order_by(OwnedTicket.id.desc()).limit(max(1, min(int(limit), 500)))
    rows = (await db.execute(q)).scalars().all()
    return {"success": True, "data": await _attach_artist(db, rows)}


async def _parse_update_body(request: Request) -> Dict[str, Any]:
    """严格白名单校验：未知字段直接 400，避免库存关键字段被票务侧改写。"""
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="请求体不是合法 JSON")
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")

    unknown = set(body) - ALLOWED_BODY_FIELDS
    if unknown:
        raise HTTPException(
            status_code=400,
            detail="禁止修改字段: " + ", ".join(sorted(unknown)),
        )
    # 显式提醒：这些字段即使换个写法也不允许改
    if unknown & FORBIDDEN_FIELDS:
        raise HTTPException(status_code=400, detail="该字段禁止修改")

    cleaned: Dict[str, Any] = {}
    if "status" in body:
        value = body["status"]
        if value not in ALLOWED_STATUS:
            raise HTTPException(status_code=400, detail="status 只能是 available/sold/removed")
        cleaned["status"] = value
    for key in ("sale_price", "qty"):
        if key in body:
            value = body[key]
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise HTTPException(status_code=400, detail=f"{key} 必须是不小于 0 的整数")
            cleaned[key] = value
    for key in ("note", "seat_no", "operator", "reason"):
        if key in body:
            value = body[key]
            if not isinstance(value, str):
                raise HTTPException(status_code=400, detail=f"{key} 必须是字符串")
            cleaned[key] = value

    if cleaned.get("status") in ("sold", "removed"):
        cleaned["qty"] = 0  # 卖掉/移除的票不允许还挂着库存
    return cleaned


@router.put("/{ticket_id}")
async def internal_update_owned_ticket(
    ticket_id: int,
    request: Request,
    x_internal_token: Optional[str] = Header(default=None, alias=INTERNAL_AUTH_HEADER),
    db: AsyncSession = Depends(get_db_session),
):
    """票务侧更新自有票；只接受白名单字段，操作留审计日志。"""
    _require_internal_auth(x_internal_token)
    payload = await _parse_update_body(request)

    t = await _find_ticket(db, ticket_id)
    before = _snapshot(t)
    for key in UPDATABLE_FIELDS:
        if key in payload:
            setattr(t, key, payload[key])
    await db.commit()
    await db.refresh(t)
    after = _snapshot(t)

    _audit(
        "PUT", ticket_id, payload.get("operator", ""), payload.get("reason", ""),
        before, after,
    )
    return {"success": True, "data": (await _attach_artist(db, [t]))[0]}


@router.delete("/{ticket_id}")
async def internal_delete_owned_ticket(
    ticket_id: int,
    operator: str = Query(default="", description="操作方标识"),
    reason: str = Query(default="", description="操作原因"),
    x_internal_token: Optional[str] = Header(default=None, alias=INTERNAL_AUTH_HEADER),
    db: AsyncSession = Depends(get_db_session),
):
    """软删除：置 status=removed、qty=0，不物理删除。"""
    _require_internal_auth(x_internal_token)

    t = await _find_ticket(db, ticket_id)
    before = _snapshot(t)
    t.status = "removed"
    t.qty = 0
    await db.commit()
    await db.refresh(t)
    after = _snapshot(t)

    _audit("DELETE", ticket_id, operator, reason, before, after)
    return {"success": True, "data": (await _attach_artist(db, [t]))[0]}
