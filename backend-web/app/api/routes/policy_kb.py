"""政策知识库接口（/api/v1/policy-kb）。

只服务条款类问答：取票、改期、退票、实名、位置随机、发票、儿童票。
价格不走这里的语义检索，必须走票务精确查库；命中价格意图的问题 match 返回空。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user, get_current_admin_user, get_db_session
from common.models.user import User
from common.schemas.common import ApiResponse
from common.services.policy_kb import (
    DEFAULT_TOP_K,
    load_policy_kb,
    match_policy,
    save_policy_kb,
)

router = APIRouter(prefix="/policy-kb", tags=["政策知识库"])


class SavePayload(BaseModel):
    items: list[dict[str, Any]] | None = None


class MatchPayload(BaseModel):
    question: str = ""
    top_k: int = DEFAULT_TOP_K


@router.get("")
async def list_policy_kb(
    _: User = Depends(get_current_active_user),
    session: AsyncSession = Depends(get_db_session),
):
    items = await load_policy_kb(session)
    return ApiResponse(
        success=True, message="查询成功", data={"items": items, "count": len(items)}
    )


@router.post("/save")
async def save_policy_kb_route(
    payload: SavePayload,
    _: User = Depends(get_current_admin_user),
    session: AsyncSession = Depends(get_db_session),
):
    try:
        result = await save_policy_kb(session, payload.items)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    return ApiResponse(
        success=True,
        message=f"已保存 {result['count']} 条条款",
        data={"items": result["items"], "count": result["count"]},
    )


@router.post("/match")
async def match_policy_route(
    payload: MatchPayload,
    _: User = Depends(get_current_active_user),
    session: AsyncSession = Depends(get_db_session),
):
    question = str(payload.question or "").strip()
    if not question:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="question 不能为空"
        )
    if len(question) > 500:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="question 超过 500 字"
        )
    top_k = payload.top_k
    if not isinstance(top_k, int) or top_k < 1 or top_k > 10:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="top_k 需在 1~10 之间"
        )

    items = await load_policy_kb(session)
    matches = match_policy(question, items=items, top_k=top_k)
    return ApiResponse(
        success=True,
        message="命中 %d 条" % len(matches),
        data={"question": question, "matches": matches, "count": len(matches)},
    )
