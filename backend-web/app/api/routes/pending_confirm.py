"""大额/多张回复的发前人工确认队列。

默认关闭；只有老板在 AI 总控打开开关并设阈值，命中阈值的自动回复才会
进队列，等这里点「发送」才真发到闲鱼，点「放弃」就丢弃。
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_admin_user, get_db_session
from common.models.user import User
from common.schemas.common import ApiResponse

router = APIRouter(prefix="/pending-confirm")


@router.get("")
async def list_pending(
    _: User = Depends(get_current_admin_user),
    session: AsyncSession = Depends(get_db_session),
):
    rows = await session.execute(
        text(
            "SELECT id, account_id, chat_id, to_user_id, item_id, reply_text, hit_rule, status, created_at "
            "FROM xy_ai_pending_confirm WHERE status='pending' "
            "ORDER BY created_at DESC LIMIT 100"
        )
    )
    return ApiResponse(success=True, data=[dict(r._mapping) for r in rows])


@router.post("/{row_id}/approve")
async def approve_pending(
    row_id: int,
    _: User = Depends(get_current_admin_user),
    session: AsyncSession = Depends(get_db_session),
):
    # 先取内容；真正的并发抢占由下面带状态条件的 UPDATE 保证
    row = await session.execute(
        text("SELECT * FROM xy_ai_pending_confirm WHERE id=:id AND status='pending'"),
        {"id": row_id},
    )
    item = row.mappings().first()
    if not item:
        return ApiResponse(success=False, message="这条确认已处理或不存在")

    # CAS：仅当仍为 pending 才能占住该记录，避免重复点击/并发重复真发
    claim = await session.execute(
        text(
            "UPDATE xy_ai_pending_confirm "
            "SET status='approved', handled_at=:now "
            "WHERE id=:id AND status='pending'"
        ),
        {"now": datetime.now().replace(microsecond=0), "id": row_id},
    )
    if claim.rowcount != 1:
        return ApiResponse(success=False, message="这条确认已处理或不存在")
    # 先提交占用再发送，确保并发请求看到的一定是 approved
    await session.commit()

    from app.services.websocket_client import websocket_client

    result = await websocket_client.send_message(
        account_id=item["account_id"],
        chat_id=item["chat_id"],
        content=item["reply_text"],
        message_type="text",
        to_user_id=item["to_user_id"],
    )
    send_data = result.get("data") or {}
    if not (result.get("success") and send_data.get("send_status") != "failed"):
        # 发送失败恢复 pending，保留重试机会（与原有行为一致）
        await session.execute(
            text(
                "UPDATE xy_ai_pending_confirm "
                "SET status='pending', handled_at=NULL "
                "WHERE id=:id AND status='approved'"
            ),
            {"id": row_id},
        )
        await session.commit()
        return ApiResponse(
            success=False,
            message=f"发送失败：{send_data.get('send_fail_reason') or result.get('message') or '未知'}",
        )

    return ApiResponse(success=True, message="已发送到闲鱼")


@router.post("/{row_id}/reject")
async def reject_pending(
    row_id: int,
    _: User = Depends(get_current_admin_user),
    session: AsyncSession = Depends(get_db_session),
):
    result = await session.execute(
        text("UPDATE xy_ai_pending_confirm SET status='rejected', handled_at=:now WHERE id=:id AND status='pending'"),
        {"now": datetime.now().replace(microsecond=0), "id": row_id},
    )
    if result.rowcount != 1:
        return ApiResponse(success=False, message="这条确认已处理或不存在")
    await session.commit()
    return ApiResponse(success=True, message="已放弃这条回复")
