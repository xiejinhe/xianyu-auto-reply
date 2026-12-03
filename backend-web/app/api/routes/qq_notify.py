"""QQ 通知调试接口：先测机器人通不通，再看成交时会自动推什么。

不存任何消息、不改订单状态，只调 common.services.qq_notifier 发一条 QQ 消息。
目标是给老板自己发（QQ_NOTIFY_USER_ID），所以不接客户输入。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.api import deps
from common.core.config import get_settings
from common.models.user import User
from common.services.qq_notifier import send_qq_message

router = APIRouter(tags=["QQ通知"])


class QQSin(BaseModel):
    message: str
    userId: str | None = None
    groupId: str | None = None


@router.get("/status")
async def qq_status(
    _current_user: User = Depends(deps.get_current_active_user),
) -> dict:
    cfg = get_settings()
    return {
        "success": True,
        "message": "ok",
        "data": {
            "enabled": bool(getattr(cfg, "qq_notify_enabled", False)),
            "apiUrl": str(getattr(cfg, "qq_notify_api_url", "") or ""),
            "userId": str(getattr(cfg, "qq_notify_user_id", "") or ""),
            "groupId": str(getattr(cfg, "qq_notify_group_id", "") or ""),
            "hasToken": bool(str(getattr(cfg, "qq_notify_token", "") or "").strip()),
        },
    }


@router.post("/send")
async def qq_send(
    body: QQSin,
    _current_user: User = Depends(deps.get_current_active_user),
) -> dict:
    ok, reason = await send_qq_message(
        body.message,
        user_id=body.userId,
        group_id=body.groupId,
    )
    return {"success": ok, "message": reason, "data": None}
