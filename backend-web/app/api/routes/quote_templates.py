"""报价话术模板管理 API。

模板存在闲鱼账号的 metadata.quote_templates，不落独立表：
数量少（几十条）、跟账号走、改完立即生效，不需要迁移。

运行时（websocket）读同一份配置，选模板时价格仍然只用票务给的核心句。
"""
from __future__ import annotations

import re
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user, get_db_session
from common.models import User
from common.models.xy_account import XYAccount
from common.schemas.common import ApiResponse
from common.services.quote_template_catalog import (
    BUILTIN_CATALOG,
    LEVELS,
    LEVEL_LABELS,
    SCENES,
    SCENE_LABELS,
)

router = APIRouter(prefix="/quote-templates")

MAX_ITEMS = 200
MAX_CONTENT_LEN = 200
# 只允许 {core} 一个占位符，防止有人写 {price} 让系统自己拼价格
_ALLOWED_PLACEHOLDER = "{core}"
_PLACEHOLDER_RE = re.compile(r"\{[^{}]*\}")
# 内部信息词：模板里出现就不许保存，避免把成本说给客户
_FORBIDDEN_WORDS = ("成本", "进价", "拿货价", "同行价", "加价", "毛利", "利润", "票源")
# no 档模板里不许出现价格样数字
_PRICE_LIKE_RE = re.compile(r"[¥￥]\s*\d|\d+\s*(?:元|块|一张)")


class TemplateItem(BaseModel):
    level: str = "yes"
    scene: str = "general"
    content: str = ""
    enabled: bool = True


class TemplateConfig(BaseModel):
    mode: str = Field("extend", description="extend=内置+我的 / replace=只用我的")
    items: list[TemplateItem] = []


def _validate(config: TemplateConfig) -> Optional[str]:
    """校验模板配置，返回错误信息（None 表示通过）。"""
    if config.mode not in ("extend", "replace"):
        return "模式只能是 extend（内置+我的）或 replace（只用我的）"
    if len(config.items) > MAX_ITEMS:
        return f"最多 {MAX_ITEMS} 条模板"

    for idx, it in enumerate(config.items, 1):
        level = str(it.level or "").strip().lower()
        scene = str(it.scene or "general").strip()
        content = str(it.content or "").strip()
        if level not in LEVELS:
            return f"第 {idx} 条：档位不合法（只能是 {', '.join(LEVELS)}）"
        if level == "near":
            return f"第 {idx} 条：「只有相近位置」是票务原文直发，不支持自定义模板"
        if scene not in SCENES:
            return f"第 {idx} 条：场景不合法（只能是 {', '.join(SCENES)}）"
        if not content:
            return f"第 {idx} 条：内容不能为空"
        if len(content) > MAX_CONTENT_LEN:
            return f"第 {idx} 条：内容超过 {MAX_CONTENT_LEN} 字"
        for bad in _FORBIDDEN_WORDS:
            if bad in content:
                return f"第 {idx} 条：不能出现内部信息词「{bad}」"
        placeholders = set(_PLACEHOLDER_RE.findall(content))
        if placeholders - {_ALLOWED_PLACEHOLDER}:
            return f"第 {idx} 条：只支持 {{core}} 占位符，不支持 {'、'.join(sorted(placeholders - {_ALLOWED_PLACEHOLDER}))}"
        if level in ("yes", "maybe"):
            # yes 的场景模板可以写成"补充句"（不带 {core}，接在报价后面说连座/单张）。
            # 其余情况必须带 {core}，否则这句发出去就没有价格。
            is_yes_tail = level == "yes" and scene != "general" and _ALLOWED_PLACEHOLDER not in content
            if _ALLOWED_PLACEHOLDER not in content and not is_yes_tail:
                return f"第 {idx} 条：有票/待确认模板必须包含 {{core}}，否则报价会丢"
        if level == "no":
            if _PRICE_LIKE_RE.search(content):
                return f"第 {idx} 条：没票模板里不能出现价格"
    return None


def _builtin_payload() -> dict:
    return {
        level: {
            scene: list(items)
            for scene, items in (BUILTIN_CATALOG.get(level) or {}).items()
        }
        for level in LEVELS
    }


def _read_config(account: XYAccount) -> dict:
    meta = account.metadata_json or {}
    raw = meta.get("quote_templates") or {}
    mode = "replace" if str(raw.get("mode") or "") == "replace" else "extend"
    items = []
    for it in raw.get("items") or []:
        if not isinstance(it, dict):
            continue
        items.append({
            "level": str(it.get("level") or "yes"),
            "scene": str(it.get("scene") or "general"),
            "content": str(it.get("content") or ""),
            "enabled": it.get("enabled", True) is not False,
        })
    return {"mode": mode, "items": items}


@router.get("/{account_id}")
async def get_quote_templates(
    account_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    """读取账号的话术模板配置 + 内置模板清单（供页面展示/参考）。"""
    account = (
        await db.execute(
            select(XYAccount).where(
                XYAccount.account_id == account_id,
                XYAccount.owner_id == current_user.id,
            )
        )
    ).scalars().first()
    if not account:
        return ApiResponse(success=False, message="账号不存在")

    cfg = _read_config(account)
    return ApiResponse(
        success=True,
        data={
            **cfg,
            "builtin": _builtin_payload(),
            "levels": [{"value": lv, "label": LEVEL_LABELS[lv]} for lv in LEVELS],
            "scenes": [{"value": sc, "label": SCENE_LABELS[sc]} for sc in SCENES],
            "max_items": MAX_ITEMS,
            "max_content_len": MAX_CONTENT_LEN,
        },
    )


@router.put("/{account_id}")
async def save_quote_templates(
    account_id: str,
    config: TemplateConfig,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    """保存账号的话术模板配置。"""
    err = _validate(config)
    if err:
        return ApiResponse(success=False, message=err)

    account = (
        await db.execute(
            select(XYAccount).where(
                XYAccount.account_id == account_id,
                XYAccount.owner_id == current_user.id,
            )
        )
    ).scalars().first()
    if not account:
        return ApiResponse(success=False, message="账号不存在")

    items = [
        {
            "level": str(it.level or "").strip().lower(),
            "scene": str(it.scene or "general").strip(),
            "content": str(it.content or "").strip(),
            "enabled": it.enabled is not False,
        }
        for it in config.items
    ]
    meta = dict(account.metadata_json or {})
    meta["quote_templates"] = {"mode": config.mode, "items": items}
    account.metadata_json = meta
    db.add(account)
    await db.commit()

    return ApiResponse(
        success=True,
        message=f"已保存 {len(items)} 条自定义模板",
        data={"mode": config.mode, "count": len(items)},
    )
