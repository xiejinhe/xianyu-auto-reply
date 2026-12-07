"""位置与话术规则接口（/api/v1/seat-rules）。

老板要求「规则不要写死在代码里，要能在页面上配置」：
- GET  /seat-rules        登录态读规则（读不到落内置默认，不会 500）
- POST /seat-rules/save   管理员保存（body {rules:{...}}，非法 body 400）
- POST /seat-rules/reset  管理员恢复默认（写回默认值并返回）

存储见 common/services/rule_config.py（xy_system_settings 的 ai.seat_rules）。
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user, get_current_admin_user, get_db_session
from common.models.user import User
from common.schemas.common import ApiResponse
from common.services.rule_config import (
    default_seat_rules,
    load_seat_rules,
    save_seat_rules,
)

router = APIRouter(prefix="/seat-rules", tags=["位置与话术规则"])


class SavePayload(BaseModel):
    # 放宽类型，非法 body 由路由统一转 400，而不是 pydantic 的 422
    rules: Any = None


def _error(status_code: int, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"success": False, "code": status_code, "message": message, "data": None},
    )


@router.get("")
async def get_seat_rules(
    _: User = Depends(get_current_active_user),
    session: AsyncSession = Depends(get_db_session),
):
    try:
        rules = await load_seat_rules(session)
    except Exception as exc:  # 兜底：读库异常也不让接口裸抛
        return _error(500, f"读取位置与话术规则失败: {exc}")
    return ApiResponse(success=True, message="查询成功", data={"rules": rules})


@router.post("/save")
async def save_seat_rules_route(
    payload: SavePayload,
    _: User = Depends(get_current_admin_user),
    session: AsyncSession = Depends(get_db_session),
):
    try:
        rules = payload.rules
        if isinstance(rules, str):
            try:
                rules = json.loads(rules)
            except (ValueError, TypeError) as exc:
                return _error(400, f"rules 不是合法 JSON: {exc}")
        if not isinstance(rules, dict):
            return _error(400, "rules 必须是 JSON 对象")
        saved = await save_seat_rules(session, rules)
    except ValueError as exc:
        return _error(400, str(exc))
    except Exception as exc:
        return _error(500, f"保存位置与话术规则失败: {exc}")
    return ApiResponse(success=True, message="规则已保存", data={"rules": saved})


@router.post("/reset")
async def reset_seat_rules_route(
    _: User = Depends(get_current_admin_user),
    session: AsyncSession = Depends(get_db_session),
):
    try:
        saved = await save_seat_rules(session, default_seat_rules())
    except Exception as exc:
        return _error(500, f"恢复默认规则失败: {exc}")
    return ApiResponse(success=True, message="已恢复默认规则", data={"rules": saved})
