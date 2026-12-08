"""自有票库存 API：老板手上现货，优先于微信群行情报给客户。

库存放闲鱼本系统，与微信数据解耦。问价时 websocket 从本接口取库存，
连同问题一起发给票务 /api/ask 算价；卖出时由订单事件调 /sold 扣减。
"""
from __future__ import annotations

import re
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user, get_db_session
from common.models import OwnedTicket, User
from common.schemas.common import ApiResponse

router = APIRouter(prefix="/owned-tickets")


def _num(v, default=0) -> int:
    try:
        n = int(float(v))
        return n if n > 0 else default
    except (TypeError, ValueError):
        return default


def _day_num(day: str) -> int:
    m = re.findall(r"\d+", str(day or ""))
    return int(m[-1][-2:]) if m else 0


def _data(t: OwnedTicket) -> dict:
    return {
        "id": t.id,
        "account_id": t.account_id or "",
        "template_name": t.template_name or "",
        "day": t.day or "",
        "day_num": t.day_num or 0,
        "tier": t.tier or "",
        "face_value": t.face_value or 0,
        "section": t.section or "",
        "row": t.row or "",
        "cost_price": t.cost_price or 0,
        "sale_price": t.sale_price or 0,
        "qty": t.qty or 0,
        "status": t.status or "available",
        "item_id": t.item_id or "",
        "note": t.note or "",
        "created_at": t.created_at.isoformat() if t.created_at else None,
    }


class OwnedTicketRequest(BaseModel):
    # 自有票是公共池：账号和模板都可以不填，留空 = 所有账号共用
    account_id: str = Field("", max_length=80, description="所属闲鱼账号ID（可空=公共池）")
    template_name: str = Field("", max_length=120, description="备注名（选填，如 容祖儿）")
    day: str = ""
    tier: str = ""
    face_value: int = 0
    section: str = ""
    row: str = ""
    cost_price: int = 0
    sale_price: int = Field(0, ge=0, description="对客售价")
    qty: int = Field(1, ge=0, description="库存张数")
    status: str = "available"
    item_id: str = ""
    note: str = ""


class DeductRequest(BaseModel):
    item_id: str = Field(min_length=1, description="卖出的闲鱼商品ID")
    qty: int = Field(1, ge=1, description="扣减张数")


@router.get("")
async def list_owned_tickets(
    account_id: Optional[str] = None,
    ids: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    """自有票列表。

    account_id: 按账号过滤（老数据用，公共池的票 account_id 为空，不会命中）
    ids: 逗号分隔的票ID，商品档案页勾选回显用
    """
    q = select(OwnedTicket).where(OwnedTicket.owner_id == current_user.id)
    if account_id:
        q = q.where(OwnedTicket.account_id == account_id)
    if ids:
        wanted = [int(x) for x in str(ids).split(",") if x.strip().isdigit()]
        if not wanted:
            return ApiResponse(success=True, data=[])
        q = q.where(OwnedTicket.id.in_(wanted))
    q = q.order_by(OwnedTicket.id.desc())
    rows = (await db.execute(q)).scalars().all()
    return ApiResponse(success=True, data=[_data(t) for t in rows])


@router.post("")
async def create_owned_ticket(
    req: OwnedTicketRequest,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    """新增一张/一批自有票"""
    if req.sale_price <= 0:
        return ApiResponse(success=False, message="对客售价必填")
    t = OwnedTicket(
        owner_id=current_user.id,
        account_id=(req.account_id or "").strip(),
        template_name=(req.template_name or "").strip(),
        day=(req.day or "").strip(),
        day_num=_day_num(req.day),
        tier=(req.tier or "").strip(),
        face_value=_num(req.face_value),
        section=(req.section or "").strip(),
        row=(req.row or "").strip(),
        cost_price=_num(req.cost_price),
        sale_price=_num(req.sale_price),
        qty=max(1, _num(req.qty, 1)),
        status="sold" if req.status == "sold" else "available",
        item_id=(req.item_id or "").strip(),
        note=(req.note or "").strip(),
    )
    db.add(t)
    await db.commit()
    await db.refresh(t)
    return ApiResponse(success=True, message="自有票已添加", data=_data(t))


@router.put("/{ticket_id}")
async def update_owned_ticket(
    ticket_id: int,
    req: OwnedTicketRequest,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    """更新自有票"""
    t = (await db.execute(
        select(OwnedTicket).where(OwnedTicket.id == ticket_id, OwnedTicket.owner_id == current_user.id)
    )).scalar_one_or_none()
    if not t:
        return ApiResponse(success=False, message="这张票不存在")
    for k, v in {
        "account_id": (req.account_id or "").strip(), "template_name": (req.template_name or "").strip(),
        "day": (req.day or "").strip(), "tier": (req.tier or "").strip(),
        "section": (req.section or "").strip(), "row": (req.row or "").strip(),
        "item_id": (req.item_id or "").strip(), "note": (req.note or "").strip(),
        "face_value": _num(req.face_value), "cost_price": _num(req.cost_price),
        "sale_price": _num(req.sale_price), "qty": max(0, _num(req.qty)),
        "status": "sold" if req.status == "sold" else "available",
    }.items():
        setattr(t, k, v)
    t.day_num = _day_num(req.day)
    await db.commit()
    return ApiResponse(success=True, message="已更新", data=_data(t))


@router.delete("/{ticket_id}")
async def delete_owned_ticket(
    ticket_id: int,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    t = (await db.execute(
        select(OwnedTicket).where(OwnedTicket.id == ticket_id, OwnedTicket.owner_id == current_user.id)
    )).scalar_one_or_none()
    if not t:
        return ApiResponse(success=False, message="这张票不存在")
    await db.delete(t)
    await db.commit()
    return ApiResponse(success=True, message="已删除")


@router.post("/{ticket_id}/restock")
async def restock_owned_ticket(
    ticket_id: int,
    qty: int = 1,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    """恢复库存（卖出扣减后想补回）"""
    t = (await db.execute(
        select(OwnedTicket).where(OwnedTicket.id == ticket_id, OwnedTicket.owner_id == current_user.id)
    )).scalar_one_or_none()
    if not t:
        return ApiResponse(success=False, message="这张票不存在")
    t.qty = (t.qty or 0) + max(0, qty)
    if t.qty > 0:
        t.status = "available"
    await db.commit()
    return ApiResponse(success=True, message="已补货", data=_data(t))
