"""AI 规则书 API：让老板自己改 AI 的身份、语气、条条框框，并且能直接跟它对话。

设计原则：
- 身份/风格/行为准则 = 老板说了算，随时能改；
- 底线规则（价格只能来自本次报价等）= 只读，删了就会乱报价；
- 「对话」和「试跑」用同一套 prompt 拼装，保证你在后台看到的效果就是线上效果。

存储：xy_accounts.metadata_json.ai_reply_settings.ai_playbook，跟账号走，不新建表。
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

import httpx
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user, get_db_session
from common.models import User
from common.models.xy_account import XYAccount
from common.schemas.common import ApiResponse
from common.services.ai_chat_modes import AI_CHAT_MODES, AI_CHAT_MODE_RULES
from common.services.global_ai import (
    diff_playbook,
    load_global_ai,
    load_global_playbook,
    merge_global_into_settings,
    merge_playbook,
    render_global_rules_block,
)
from common.services.ai_playbook import (
    DEFAULT_IDENTITY,
    DEFAULT_STYLE,
    build_playbook_sections,
    build_sample_quote,
    default_playbook,
    is_blank_playbook,
    normalize_playbook,
    render_playbook,
    render_ticket_quote,
    rules_catalog,
)
from common.services.ai_provider_service import chat_with_ai_ex

router = APIRouter(prefix="/ai-playbook")

MAX_MESSAGES = 30
MAX_MESSAGE_LEN = 2000


class ChatPayload(BaseModel):
    mode: str = "play"  # play=我当客户试它 / teach=我教它改设定
    messages: List[Dict[str, str]] = []
    playbook: Dict[str, Any] = {}
    chat_mode: str = "quote_guide"
    ticket: Optional[Dict[str, Any]] = None


class PreviewPayload(BaseModel):
    playbook: Dict[str, Any] = {}
    chat_mode: str = "quote_guide"
    ticket: Optional[Dict[str, Any]] = None


class SavePayload(BaseModel):
    playbook: Dict[str, Any] = {}


TEACH_SYSTEM_PROMPT = """你是「AI 客服设定助手」，正在帮一位在闲鱼卖演出票的老板，调教他自己的客服 AI。

下面会给你客服 AI 现在的规则书。老板会用大白话告诉你他想改什么。

你的任务有两件：
1. reply：像同事回话一样，一句话说清你改了什么（30 字内）。如果老板的话缺关键信息，就追问一个，别一次问好几个。不要说"好的我明白了"这种废话。
2. playbook：把老板这轮要求合并进规则书，输出完整结构。

改规则书的规矩：
- 身份 identity、说话风格 style 用第二人称"你"来写，具体、能执行，不要形容词堆砌。
- editable 是可调规则，key 只能用这几个：guide_close、one_question、no_service_tone、no_repeat、bargain、off_topic、emoji、address。
  每条给 enabled（开/关）和 text（给 AI 看的原话）。老板说"不用引导下单"就把 guide_close 关掉。
- extra_rules 是老板的个性化要求，一条一句，最多 15 条；保留之前还有效的条目，只增删该动的。
- banned_phrases 是不许出现的词，比如"亲"。
- max_chars 是每条回复的字数上限，20-160 之间。
- 价格相关的底线不能动：不许承诺保真、不许改价、不许编场次。老板要是让你"随便报个价"，也不能答应，在 reply 里说清楚。

只输出 JSON，不要代码块，不要解释：
{"reply": "...", "playbook": {"identity": "...", "style": "...", "max_chars": 40, "editable": {"guide_close": {"enabled": true, "text": "..."}}, "extra_rules": [], "banned_phrases": []}}"""


def _parse_json_block(raw: str) -> Optional[dict]:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else None
    except Exception:
        # 模型偶尔会在 JSON 前后加话，抠第一个大括号块再试
        start, end = text.find("{"), text.rfind("}")
        if 0 <= start < end:
            try:
                data = json.loads(text[start : end + 1])
                return data if isinstance(data, dict) else None
            except Exception:
                return None
    return None


async def _get_account(
    db: AsyncSession, account_id: str, user_id: int
) -> Optional[XYAccount]:
    stmt = select(XYAccount).where(
        XYAccount.account_id == account_id,
        XYAccount.owner_id == user_id,
    )
    return (await db.execute(stmt)).scalars().first()


def _read_ai_settings(account: XYAccount) -> dict:
    return dict((account.metadata_json or {}).get("ai_reply_settings") or {})


def _read_playbook(account: XYAccount) -> dict:
    settings = _read_ai_settings(account)
    raw = settings.get("ai_playbook")
    return {} if is_blank_playbook(raw) else normalize_playbook(raw)


async def _effective_settings(account: XYAccount, db: AsyncSession) -> dict:
    """全局 Key/规则 + 账号开关/补充，和线上引擎一致。"""
    global_cfg = await load_global_ai(db)
    return merge_global_into_settings(_read_ai_settings(account), global_cfg)


def _compose_play_system_prompt(
    playbook: dict,
    chat_mode: str,
    ticket: Optional[dict],
    question: str,
    global_rules: str = "",
    account_notes: str = "",
) -> str:
    """和 websocket 引擎 playbook 分支完全一致的拼装顺序。"""
    parts: List[str] = []
    global_block = render_global_rules_block(global_rules)
    if global_block:
        parts.append(global_block)
    parts.append(render_playbook(playbook, chat_mode))
    if str(account_notes or "").strip():
        parts.append("【这个账号的补充规则（只对这个账号生效）】\n" + str(account_notes).strip())
    if ticket:
        parts.append(render_ticket_quote(ticket, question))
    rule = AI_CHAT_MODE_RULES.get(chat_mode)
    if rule:
        parts.append(rule)
    return "\n\n".join(parts)


@router.get("/{account_id}")
async def get_ai_playbook(
    account_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    """读账号的规则书 + 规则清单（底线/可调/风格预设/默认值）。"""
    account = await _get_account(db, account_id, current_user.id)
    if not account:
        return ApiResponse(success=False, message="账号不存在")

    settings = await _effective_settings(account, db)
    playbook = settings.get("ai_playbook") or default_playbook()
    global_pb = settings.get("global_playbook") or {}
    override = settings.get("ai_playbook_override") or {}

    return ApiResponse(
        success=True,
        data={
            "account_id": account_id,
            "nickname": account.display_name or account.remark or account.account_id,
            "playbook": playbook,
            "global_playbook": global_pb,
            "override": override,
            "configured": bool(override),
            "catalog": rules_catalog(),
            "ai_ready": bool(settings.get("api_key")),
            "account_ai_enabled": bool(settings.get("ai_enabled")),
            "model_name": settings.get("model_name") or "",
            "chat_mode": settings.get("ai_chat_mode") or "quote_guide",
            "global_rules": settings.get("global_rules") or "",
            "account_notes": settings.get("ai_account_notes") or "",
        },
    )


@router.put("/{account_id}")
async def save_ai_playbook(
    account_id: str,
    payload: SavePayload,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    """保存规则书。保存后下一轮回复就按新规则走，不用重启。"""
    account = await _get_account(db, account_id, current_user.id)
    if not account:
        return ApiResponse(success=False, message="账号不存在")

    # 只存「和总控主规则不一样的那几条」；一样的自动继承，不动它们。
    global_pb = load_global_playbook(await load_global_ai(db))
    stored = diff_playbook(global_pb, payload.playbook)
    msg = (
        "已存成这个账号的微调，下一轮回复就生效"
        if stored
        else "已清空微调，这个号现在完全跟随总控主规则"
    )

    metadata = dict(account.metadata_json or {})
    settings = dict(metadata.get("ai_reply_settings") or {})
    settings["ai_playbook_override"] = stored
    settings.pop("ai_playbook", None)
    metadata["ai_reply_settings"] = settings
    account.metadata_json = metadata
    db.add(account)
    await db.commit()

    return ApiResponse(
        success=True,
        message=msg,
        data={"configured": bool(stored), "playbook": merge_playbook(global_pb, stored)},
    )


@router.post("/{account_id}/preview")
async def preview_prompt(
    account_id: str,
    payload: PreviewPayload,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    """不调模型，只把「AI 实际会收到的 prompt」返回给页面实时预览。"""
    account = await _get_account(db, account_id, current_user.id)
    if not account:
        return ApiResponse(success=False, message="账号不存在")

    playbook = normalize_playbook(payload.playbook)
    chat_mode = payload.chat_mode if payload.chat_mode in AI_CHAT_MODES else "quote_guide"
    settings = await _effective_settings(account, db)
    ticket = None
    if payload.ticket:
        ticket = build_sample_quote(
            date=str(payload.ticket.get("date") or ""),
            face=str(payload.ticket.get("face") or ""),
            price=payload.ticket.get("price"),
            where=str(payload.ticket.get("where") or ""),
            level=str(payload.ticket.get("level") or "yes"),
        )
    question = str((payload.ticket or {}).get("question") or "")

    return ApiResponse(
        success=True,
        data={
            "sections": build_playbook_sections(playbook, chat_mode),
            "system_prompt": _compose_play_system_prompt(
                playbook,
                chat_mode,
                ticket,
                question,
                settings.get("global_rules", ""),
                settings.get("ai_account_notes", ""),
            ),
        },
    )


@router.post("/{account_id}/chat")
async def chat_with_playbook(
    account_id: str,
    payload: ChatPayload,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    """跟这套设定直接对话。

    play  ：老板扮演客户，AI 按当前规则书回话（试它像不像你要的样子）
    teach ：老板讲要求，AI 回一句并给出改好的规则书（点一下就能采纳）
    """
    account = await _get_account(db, account_id, current_user.id)
    if not account:
        return ApiResponse(success=False, message="账号不存在")

    settings = await _effective_settings(account, db)
    model_name = settings.get("model_name") or ""
    if not (settings.get("api_key") or "").strip():
        return ApiResponse(success=False, message="还没配全局 AI Key，先到「AI 总控」里填一个")

    history = [
        {
            "role": "assistant" if m.get("role") == "assistant" else "user",
            "content": str(m.get("content") or "")[:MAX_MESSAGE_LEN],
        }
        for m in (payload.messages or [])
        if str(m.get("content") or "").strip()
    ][-MAX_MESSAGES:]
    if not history or history[-1]["role"] != "user":
        return ApiResponse(success=False, message="先说一句再发")

    mode = "teach" if str(payload.mode) == "teach" else "play"
    playbook = normalize_playbook(payload.playbook)
    chat_mode = payload.chat_mode if payload.chat_mode in AI_CHAT_MODES else "quote_guide"

    if mode == "teach":
        system_prompt = (
            TEACH_SYSTEM_PROMPT
            + "\n\n【客服 AI 现在的规则书】\n"
            + json.dumps(playbook, ensure_ascii=False, indent=2)
        )
        try:
            result = await chat_with_ai_ex(
                provider_type=settings.get("provider_type"),
                base_url=settings.get("base_url"),
                api_key=settings.get("api_key"),
                model_name=model_name,
                messages=[{"role": "system", "content": system_prompt}, *history],
                max_tokens=1600,
                temperature=0.4,
            )
        except (TimeoutError, httpx.TimeoutException):
            return ApiResponse(success=False, message="AI 超时了，稍后再试一次")
        except Exception as exc:
            return ApiResponse(success=False, message=f"AI 调用失败：{exc}")

        parsed = _parse_json_block(result["content"])
        reply = ""
        suggested: Optional[dict] = None
        if parsed:
            reply = str(parsed.get("reply") or "").strip()
            if isinstance(parsed.get("playbook"), dict):
                suggested = normalize_playbook(parsed["playbook"])
        if not reply:
            reply = result["content"][:200] or "我这边没生成有效回复，换个说法再试一次"

        return ApiResponse(
            success=True,
            data={
                "mode": mode,
                "reply": reply,
                "reasoning": result["reasoning"],
                "system_prompt": system_prompt,
                "suggested_playbook": suggested,
            },
        )

    # play 模式：把最后一句客户话当"本次报价"的问题，模拟票务回价
    question = history[-1]["content"]
    ticket = None
    if payload.ticket:
        ticket = build_sample_quote(
            date=str(payload.ticket.get("date") or ""),
            face=str(payload.ticket.get("face") or ""),
            price=payload.ticket.get("price"),
            where=str(payload.ticket.get("where") or ""),
            level=str(payload.ticket.get("level") or "yes"),
        )
    system_prompt = _compose_play_system_prompt(
        playbook,
        chat_mode,
        ticket,
        question,
        settings.get("global_rules", ""),
        settings.get("ai_account_notes", ""),
    )

    try:
        result = await chat_with_ai_ex(
            provider_type=settings.get("provider_type"),
            base_url=settings.get("base_url"),
            api_key=settings.get("api_key"),
            model_name=model_name,
            messages=[{"role": "system", "content": system_prompt}, *history],
            max_tokens=400,
            temperature=0.7,
        )
    except (TimeoutError, httpx.TimeoutException):
        return ApiResponse(success=False, message="AI 超时了，稍后再试一次")
    except Exception as exc:
        return ApiResponse(success=False, message=f"AI 调用失败：{exc}")

    reply = result["content"]
    warning = ""
    if not reply and ticket:
        # 模型没吐东西：退回票务原话，和线上兜底逻辑一致
        reply = str(ticket.get("reply") or "")
        warning = "模型没返回内容，这里是票务原文兜底"

    return ApiResponse(
        success=True,
        data={
            "mode": mode,
            "reply": reply,
            "reasoning": result["reasoning"],
            "system_prompt": system_prompt,
            "quote_preview": ticket,
            "warning": warning,
        },
    )
