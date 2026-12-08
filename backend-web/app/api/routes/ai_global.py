"""AI 总控：全局 Key、全局总规则、Word 上传、全局调教。

改这里 = 所有账号一起生效。账号自己只留开关、介入档位、补充规则和时间段。
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, Optional

import httpx
from fastapi import APIRouter, Depends, File, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import deps
from common.models.user import User
from common.models.xy_account import XYAccount
from common.schemas.common import ApiResponse
from common.services.ai_playbook import (
    DEFAULT_BANNED_WORDS,
    normalize_banned_words,
    normalize_playbook,
    rules_catalog,
)
from common.services.ai_provider_service import chat_with_ai_ex, fetch_ai_model_list
from common.services.docx_text import extract_docx_text
from common.services.global_ai import (
    GLOBAL_AI_BANNED_WORDS,
    GLOBAL_AI_BASE_URL,
    GLOBAL_AI_CASES,
    GLOBAL_AI_CONFIRM_ENABLED,
    GLOBAL_AI_CONFIRM_MIN_QTY,
    GLOBAL_AI_CONFIRM_MIN_TOTAL,
    GLOBAL_AI_ENABLED,
    GLOBAL_AI_FAQ,
    GLOBAL_AI_KEY,
    GLOBAL_AI_MODEL,
    GLOBAL_AI_PLAYBOOK,
    GLOBAL_AI_PROVIDER,
    GLOBAL_AI_RULES,
    GLOBAL_AI_RULES_FILE,
    load_global_ai,
    load_global_cases,
    load_global_faq,
    load_global_playbook,
    mask_key,
    normalize_cases,
    normalize_faq,
)
from common.services.system_setting_bridge import set_global_ai_values

router = APIRouter(prefix="/ai-global")

TEACH_SYSTEM_PROMPT = """你是「全局客服规则助手」，帮一位卖演出票的老板维护一份所有闲鱼账号共用的客服规则。
老板用大白话提要求，你输出一份完整的新规则正文。

规矩：
1. 只输出规则正文，纯文本分点写，不要 JSON、不要代码块、不要解释。
2. 身份和说话方式用第二人称"你"来写，具体可执行。
3. 票面数字是面值不是售价；内场、看台、命名票这类区域或票档以【票务常识】为准，只按常识列，一个不许漏、不许自己加，也绝不拿面值当售价。
4. 不许写"保证有票""百分百真票"这类承诺；不许让客服自己编价、改价、拿面值当售价。
5. 不提成本、拿货价、加价、群、后台、AI 这些内部信息。
6. 只改老板这轮提到的部分，其余内容原样保留；没听清就追问一句，别自己瞎猜。
7. 全文控制在 1500 字以内，别写成说明书。"""


class SavePayload(BaseModel):
    enabled: bool = True
    provider_type: str = "deepseek"
    base_url: str = ""
    model_name: str = ""
    api_key: str = ""
    rules: str = ""
    playbook: Dict[str, Any] = {}
    # 不传（None）= 不改红线词；传了才覆盖，避免老前端一点保存就把词表清空
    banned_words: Optional[list[str]] = None
    # 固定问答：不传就不覆盖
    faq: Optional[list[dict]] = None
    # 沙盒收集回来的回归用例：不传就不覆盖
    cases: Optional[list[dict]] = None
    confirm_high_value: Optional[bool] = None
    confirm_min_qty: Optional[int] = None
    confirm_min_total: Optional[int] = None


class ChatPayload(BaseModel):
    rules: str = ""
    messages: list[Dict[str, str]] = []


class PreviewPayload(BaseModel):
    """沙盒试聊：一句客户消息，跑完整链路，不发消息。"""

    account_id: str
    message: str
    template_id: str = ""
    item_id: str = ""
    history: list[Dict[str, str]] = []
    chat_mode: str = ""


def _parse_teach_result(raw: str) -> Dict[str, str]:
    """兼容模型直接吐正文和吐 JSON 两种写法。"""
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    data: Optional[dict] = None
    try:
        candidate = json.loads(text)
        data = candidate if isinstance(candidate, dict) else None
    except Exception:
        start, end = text.find("{"), text.rfind("}")
        if 0 <= start < end:
            try:
                candidate = json.loads(text[start : end + 1])
                data = candidate if isinstance(candidate, dict) else None
            except Exception:
                data = None
    if data and isinstance(data.get("rules"), str) and data["rules"].strip():
        return {
            "reply": str(data.get("reply") or "规则已更新，保存后所有账号一起生效。").strip(),
            "rules": data["rules"].strip(),
        }
    return {"reply": "规则已写好，确认后保存即可全账号生效。", "rules": text}


@router.get("")
async def get_global_ai(
    current_user: User = Depends(deps.get_current_active_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    cfg = await load_global_ai(session)
    return ApiResponse(
        success=True,
        data={
            "enabled": str(cfg.get(GLOBAL_AI_ENABLED, "true")).lower() != "false",
            "provider_type": cfg.get(GLOBAL_AI_PROVIDER, ""),
            "base_url": cfg.get(GLOBAL_AI_BASE_URL, ""),
            "model_name": cfg.get(GLOBAL_AI_MODEL, ""),
            "api_key_masked": mask_key(cfg.get(GLOBAL_AI_KEY, "")),
            "has_api_key": bool(cfg.get(GLOBAL_AI_KEY, "").strip()),
            "rules": cfg.get(GLOBAL_AI_RULES, ""),
            "rules_filename": cfg.get(GLOBAL_AI_RULES_FILE, ""),
            "playbook": load_global_playbook(cfg),
            "banned_words": normalize_banned_words(cfg.get(GLOBAL_AI_BANNED_WORDS)),
            "faq": load_global_faq(cfg),
            "cases": load_global_cases(cfg),
            "confirm_high_value": str(cfg.get(GLOBAL_AI_CONFIRM_ENABLED, "false")).lower() in ("true", "1", "yes", "on"),
            "confirm_min_qty": cfg.get(GLOBAL_AI_CONFIRM_MIN_QTY, "5"),
            "confirm_min_total": cfg.get(GLOBAL_AI_CONFIRM_MIN_TOTAL, "5000"),
            "default_banned_words": list(DEFAULT_BANNED_WORDS),
            "catalog": rules_catalog(),
        },
    )


@router.put("")
async def save_global_ai(
    payload: SavePayload,
    current_user: User = Depends(deps.get_current_active_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    values: Dict[str, str] = {
        GLOBAL_AI_ENABLED: "true" if payload.enabled else "false",
        GLOBAL_AI_PROVIDER: (payload.provider_type or "deepseek").strip(),
        GLOBAL_AI_BASE_URL: (payload.base_url or "").strip(),
        GLOBAL_AI_MODEL: (payload.model_name or "").strip(),
        GLOBAL_AI_RULES: (payload.rules or "").strip()[:20000],
        GLOBAL_AI_PLAYBOOK: json.dumps(
            normalize_playbook(payload.playbook), ensure_ascii=False
        ),
    }
    # Key 留空 = 不修改，避免掩码写回去
    if payload.api_key.strip():
        values[GLOBAL_AI_KEY] = payload.api_key.strip()
    if payload.banned_words is not None:
        words = normalize_banned_words(payload.banned_words)
        values[GLOBAL_AI_BANNED_WORDS] = ",".join(words)
    if payload.faq is not None:
        values[GLOBAL_AI_FAQ] = json.dumps(normalize_faq(payload.faq), ensure_ascii=False)
    if payload.cases is not None:
        values[GLOBAL_AI_CASES] = json.dumps(normalize_cases(payload.cases), ensure_ascii=False)
    if payload.confirm_high_value is not None:
        values[GLOBAL_AI_CONFIRM_ENABLED] = "true" if payload.confirm_high_value else "false"
    if payload.confirm_min_qty is not None:
        values[GLOBAL_AI_CONFIRM_MIN_QTY] = str(int(payload.confirm_min_qty))
    if payload.confirm_min_total is not None:
        values[GLOBAL_AI_CONFIRM_MIN_TOTAL] = str(int(payload.confirm_min_total))
    await set_global_ai_values(session, values)
    return ApiResponse(success=True, message="全局配置已保存，所有账号下一轮就生效")


@router.post("/sync-to-all")
async def sync_playbook_to_all_accounts(
    _: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    """一键清空所有账号的规则书微调，全部改为跟随总控。

    每个账号单独提交：一个写失败不影响其它账号。
    老账号只有 ai_playbook 时，_override_of 会回退读它，所以必须显式写入
    ai_playbook_override: {} 并移除旧字段，才会真正跟随总控。
    """
    accounts = (await session.execute(select(XYAccount))).scalars().all()
    changed: list[dict[str, Any]] = []
    unchanged: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []

    for account in accounts:
        info = {
            "id": account.account_id,
            "name": str(account.display_name or account.remark or ""),
        }
        settings = dict((account.metadata_json or {}).get("ai_reply_settings") or {})
        has_override_key = "ai_playbook_override" in settings
        override = settings.get("ai_playbook_override")
        legacy = settings.get("ai_playbook")

        # 已经显式存了空 override、也没有老字段 = 本来就在跟随总控，不算改动
        if has_override_key and not override and not legacy:
            unchanged.append(info)
            continue

        metadata = dict(account.metadata_json or {})
        settings["ai_playbook_override"] = {}
        settings.pop("ai_playbook", None)
        metadata["ai_reply_settings"] = settings
        account.metadata_json = metadata
        try:
            session.add(account)
            await session.commit()
        except Exception as exc:
            await session.rollback()
            failed.append({**info, "error": str(exc)[:300]})
            continue
        changed.append(info)

    followed = len(changed) + len(unchanged)
    return ApiResponse(
        success=True,
        message=(
            f"已同步 {followed} 个账号（本次修改 {len(changed)} 个，失败 {len(failed)} 个）"
        ),
        data={
            "total": len(accounts),
            "followed": followed,
            "changed_count": len(changed),
            "unchanged_count": len(unchanged),
            "failed_count": len(failed),
            "accounts": changed + unchanged,
            "changed_accounts": changed,
            "failed": failed,
        },
    )


@router.post("/upload-rules")
async def upload_rules(
    file: UploadFile = File(...),
    current_user: User = Depends(deps.get_current_active_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    name = str(file.filename or "")
    if not name.lower().endswith(".docx"):
        return ApiResponse(success=False, message="请上传 .docx 格式的 Word 文档")
    data = await file.read()
    if len(data) > 5 * 1024 * 1024:
        return ApiResponse(success=False, message="文档太大了，请控制在 5MB 以内")
    try:
        text = extract_docx_text(data)
    except ValueError as exc:
        return ApiResponse(success=False, message=str(exc))
    if not text.strip():
        return ApiResponse(success=False, message="这份 Word 里没读到文字，换个文档试试")

    await set_global_ai_values(
        session,
        {GLOBAL_AI_RULES: text[:20000], GLOBAL_AI_RULES_FILE: name},
    )
    return ApiResponse(
        success=True,
        message=f"已读取《{name}》并重设全局规则，所有账号一起生效",
        data={"rules": text, "filename": name},
    )


@router.post("/chat")
async def chat_global_rules(
    payload: ChatPayload,
    current_user: User = Depends(deps.get_current_active_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    cfg = await load_global_ai(session)
    api_key = cfg.get(GLOBAL_AI_KEY, "").strip()
    if not api_key:
        return ApiResponse(success=False, message="还没配全局 AI Key，先到上面填一个")
    history = [
        {
            "role": "assistant" if m.get("role") == "assistant" else "user",
            "content": str(m.get("content") or "")[:2000],
        }
        for m in (payload.messages or [])
        if str(m.get("content") or "").strip()
    ][-30:]
    if not history or history[-1]["role"] != "user":
        return ApiResponse(success=False, message="先说一句再发")

    system_prompt = (
        TEACH_SYSTEM_PROMPT
        + "\n\n【现在的全局规则】\n"
        + (payload.rules or cfg.get(GLOBAL_AI_RULES) or "（还没有规则）")
    )
    try:
        result = await chat_with_ai_ex(
            provider_type=cfg.get(GLOBAL_AI_PROVIDER),
            base_url=cfg.get(GLOBAL_AI_BASE_URL),
            api_key=api_key,
            model_name=cfg.get(GLOBAL_AI_MODEL),
            messages=[{"role": "system", "content": system_prompt}, *history],
            max_tokens=2500,
            temperature=0.4,
        )
    except (TimeoutError, httpx.TimeoutException):
        return ApiResponse(success=False, message="AI 超时了，稍后再试一次")
    except Exception as exc:
        return ApiResponse(success=False, message=f"AI 调用失败：{exc}")

    parsed = _parse_teach_result(result["content"])
    return ApiResponse(
        success=True,
        data={
            "reply": parsed["reply"],
            "rules": parsed["rules"],
            "system_prompt": system_prompt,
        },
    )


@router.post("/preview")
async def preview_ai_reply(
    payload: PreviewPayload,
    current_user: User = Depends(deps.get_current_active_user),
):
    """沙盒试聊：转发给 WebSocket 进程跑真实 AI 链路，结果不发送、不落库。"""
    from app.services.websocket_client import WebSocketServiceClient

    client = WebSocketServiceClient()
    url = f"{client.base_url}/internal/ai/preview"
    try:
        # 一次试聊要花一次模型钱，失败不许自动重试
        data = await client.http_client.post(
            url, json=payload.model_dump(), timeout=90, max_retries=1
        )
    except Exception as exc:
        return ApiResponse(success=False, message=f"试聊请求失败：{exc}")

    if not isinstance(data, dict):
        return ApiResponse(success=False, message="试聊返回格式不对")
    if not data.get("success"):
        detail = (data.get("data") or {}).get("error") or data.get("detail") or "试聊失败"
        return ApiResponse(success=False, message=str(detail))
    return ApiResponse(success=True, data=data.get("data") or {})


@router.post("/models")
async def list_global_models(
    current_user: User = Depends(deps.get_current_active_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    cfg = await load_global_ai(session)
    api_key = cfg.get(GLOBAL_AI_KEY, "").strip()
    if not api_key:
        return ApiResponse(success=False, message="还没配全局 AI Key")
    try:
        models = await fetch_ai_model_list(
            cfg.get(GLOBAL_AI_PROVIDER),
            cfg.get(GLOBAL_AI_BASE_URL),
            api_key,
        )
    except Exception as exc:
        return ApiResponse(success=False, message=f"拉取模型失败：{exc}")
    return ApiResponse(success=True, data=models)
