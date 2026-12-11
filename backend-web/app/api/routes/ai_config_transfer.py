"""AI 配置导出 / 导入。

用途：本地把 AI 配置调好后导出成一个 JSON 文件，部署到服务器再导入，
配置原样恢复，不用重新配一遍。

只搬「AI 相关配置」：
- xy_system_settings 里所有 ai.* 键（全局 Key/规则书/红线词/FAQ/位置规则/政策库…）
- 每个账号的 AI 设置（metadata.ai_reply_settings、reply_mode、quote_templates）

不搬：Cookie、登录密码、keyword 自动回复、商品/订单、库存、日志。
导出文件含 API Key 明文，属敏感文件，接口仅管理员可用。

这是全新文件，不改任何老接口的逻辑。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict

from fastapi import APIRouter, Depends, UploadFile, File
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import deps
from common.models.system_setting import SystemSetting
from common.models.user import User
from common.models.xy_account import XYAccount
from common.schemas.common import ApiResponse
from common.services.system_setting_bridge import set_global_ai_values

router = APIRouter(prefix="/ai-config-transfer")

EXPORT_VERSION = "1.0"
# 导出文件里不出现的设置键前缀（这里全部都是 ai.*，保留常量便于以后扩展）
_SETTING_PREFIX = "ai."


def _json_dumps(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


def _is_ai_setting(key: str) -> bool:
    return str(key or "").startswith(_SETTING_PREFIX)


@router.get("/export")
async def export_ai_config(
    current_user: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    """把全部 AI 配置打成一个 JSON 文件下载。仅管理员。"""
    # 1) 全局设置：所有 ai.* 键
    result = await session.execute(
        select(SystemSetting.key, SystemSetting.value, SystemSetting.description)
    )
    settings: Dict[str, Dict[str, str]] = {}
    for key, value, description in result.all():
        if _is_ai_setting(key):
            settings[str(key)] = {
                "value": str(value or ""),
                "description": str(description or ""),
            }

    # 2) 账号 AI 配置：metadata.ai_reply_settings / reply_mode / quote_templates
    accounts_result = await session.execute(
        select(XYAccount.id, XYAccount.metadata_json, XYAccount.reply_mode)
    )
    accounts = []
    for acc_id, metadata, reply_mode in accounts_result.all():
        meta = metadata if isinstance(metadata, dict) else {}
        ai_settings = meta.get("ai_reply_settings") if isinstance(meta, dict) else None
        quote_templates = meta.get("quote_templates") if isinstance(meta, dict) else None
        if not ai_settings and not quote_templates and not reply_mode:
            continue
        accounts.append(
            {
                "id": str(acc_id),
                "reply_mode": reply_mode or "",
                "ai_reply_settings": ai_settings,
                "quote_templates": quote_templates,
            }
        )

    payload = {
        "format": "xianyu-ai-config",
        "version": EXPORT_VERSION,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "settings": settings,
        "accounts": accounts,
    }
    content = _json_dumps(payload)
    filename = "ai-config-{}.json".format(datetime.now().strftime("%Y%m%d-%H%M%S"))
    return Response(
        content=content.encode("utf-8"),
        media_type="application/json; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="{}"'.format(filename),
            "X-Config-Version": EXPORT_VERSION,
        },
    )


class ImportResult(BaseModel):
    settings_count: int = 0
    accounts_count: int = 0


@router.post("/import")
async def import_ai_config(
    file: UploadFile = File(...),
    current_user: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    """从导出的 JSON 文件恢复 AI 配置。仅管理员。

    覆盖写回：ai.* 设置整批 upsert；账号 AI 配置按 id 逐个合并 metadata 并 upsert。
    不做破坏性删除——文件里没有的配置保持现状。
    """
    raw = await file.read()
    try:
        payload = json.loads(raw.decode("utf-8"))
    except Exception:
        return ApiResponse(success=False, message="文件不是有效的 JSON，导入取消")

    if not isinstance(payload, dict) or payload.get("format") != "xianyu-ai-config":
        return ApiResponse(success=False, message="这不是本系统导出的 AI 配置文件，导入取消")

    version = str(payload.get("version") or "")
    if version and version != EXPORT_VERSION:
        return ApiResponse(
            success=False,
            message="配置文件版本 {} 与当前 {} 不一致，导入取消".format(version, EXPORT_VERSION),
        )

    # 1) 全局设置：只写白名单里的 ai.* 键（set_global_ai_values 会再过滤一次）
    settings = payload.get("settings") or {}
    setting_values: Dict[str, str] = {}
    if isinstance(settings, dict):
        for key, item in settings.items():
            if not _is_ai_setting(key):
                continue
            value = item.get("value") if isinstance(item, dict) else item
            if value is not None:
                setting_values[str(key)] = str(value)
    # 先清掉不在本次导入里的旧 ai.* 键吗？不删——避免误删服务器上新加的配置。
    if setting_values:
        await set_global_ai_values(session, setting_values)

    # 2) 账号 AI 配置：按 id 合并 metadata（只覆盖 ai_reply_settings / quote_templates）
    accounts = payload.get("accounts") or []
    accounts_count = 0
    if isinstance(accounts, list):
        for item in accounts:
            if not isinstance(item, dict):
                continue
            acc_id = str(item.get("id") or "")
            if not acc_id:
                continue
            row = await session.execute(
                select(XYAccount).where(XYAccount.id == acc_id)
            )
            account = row.scalar_one_or_none()
            if not account:
                continue
            meta = account.metadata_json if isinstance(account.metadata_json, dict) else {}
            new_meta = dict(meta)
            if item.get("ai_reply_settings") is not None:
                new_meta["ai_reply_settings"] = item["ai_reply_settings"]
            if item.get("quote_templates") is not None:
                new_meta["quote_templates"] = item["quote_templates"]
            account.metadata_json = new_meta
            if item.get("reply_mode"):
                account.reply_mode = item["reply_mode"]
            accounts_count += 1
        await session.commit()

    return ApiResponse(
        success=True,
        message="导入完成：{} 项全局设置、{} 个账号配置已恢复".format(
            len(setting_values), accounts_count
        ),
        data=ImportResult(
            settings_count=len(setting_values), accounts_count=accounts_count
        ).model_dump(),
    )
