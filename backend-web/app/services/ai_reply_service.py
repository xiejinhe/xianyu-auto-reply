"""
AI回复设置服务

功能：
1. 管理账号的AI回复配置
2. 存储在账号metadata JSON中
3. 支持模型名称、API密钥、折扣设置等
"""
from __future__ import annotations

import json
import re

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from common.services.ai_chat_modes import AI_CHAT_MODES
from common.services.ai_playbook import is_blank_playbook, normalize_playbook
from common.services.ai_provider_service import (
    DEFAULT_AI_BASE_URL,
    DEFAULT_AI_PROVIDER_TYPE,
    chat_with_ai,
    clean_ai_text,
    get_ai_settings_missing_fields,
    normalize_ai_provider_type,
    read_ai_enabled,
)
from common.models.xy_account import XYAccount

TRAINER_SYSTEM_PROMPT = """你是「AI客服训练助手」，帮一位在闲鱼卖演出票的老板，把他说的话整理成客服 AI 的人设。

老板会用大白话讲：AI 该怎么自称、什么语气、回多长、怎么报价、怎么催单、什么不能说。

你要输出两样东西：
1) reply：一句口语化的确认（像同事回话），可以追问一个还缺的关键信息，不要复述全部要求；
2) persona：把【当前已有人设】和老板这轮说的话合并，写成一份能直接给客服 AI 用的角色设定。

persona 写法要求：
- 用第二人称"你"；
- 分条，最多 8 条，每条一行，总共 300 字以内；
- 必须覆盖：身份（卖什么的）、自称、语气、回复长度、报价规则、引导下单、禁止事项；
- 报价规则固定写：价格只能复述系统给出的本场报价，不许改价、不许编造没报的场次；
- 不许编造老板没说过的售后政策、退款承诺、保真承诺。

只输出 JSON，不要代码块、不要多余解释：
{"reply": "...", "persona": "..."}"""


def _parse_trainer_output(raw: str, fallback_persona: str) -> dict:
    """解析训练模型输出；模型不听话时降级，绝不让接口报错。"""
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            reply = str(data.get("reply") or "").strip()
            persona = str(data.get("persona") or "").strip()
            return {
                "reply": reply or "记下了。",
                "persona": persona or fallback_persona,
            }
    except Exception:
        pass
    # 不是 JSON：把整段当回复，人设沿用原来的
    return {"reply": text or "记下了。", "persona": fallback_persona}


DEFAULT_AI_SETTINGS = {
    "ai_enabled": False,
    "provider_type": DEFAULT_AI_PROVIDER_TYPE,
    "model_name": "qwen-plus",
    "api_key": "",
    "base_url": DEFAULT_AI_BASE_URL,
    "max_discount_percent": 10,
    "max_discount_amount": 100,
    "max_bargain_rounds": 3,
    "custom_prompts": "",
    "ai_persona": "",
    "ai_playbook": {},
    "ai_account_notes": "",
    "ai_chat_mode": "quote_guide",
    "ai_time_range_start": "",
    "ai_time_range_end": "",
    "manual_reply_ai_pause_enabled": False,
    "manual_reply_ai_pause_minutes": 10,
}


class AIReplySettingsService:
    """Stores AI reply settings within the XYAccount metadata JSON blob."""

    def __init__(self, session: AsyncSession):
        self.session = session

    def _extract_settings(self, account: XYAccount) -> dict:
        stored = (account.metadata_json or {}).get("ai_reply_settings") or {}
        payload = DEFAULT_AI_SETTINGS.copy()
        payload.update({k: v for k, v in stored.items() if v is not None})
        payload["ai_enabled"] = read_ai_enabled(stored)
        payload["max_discount_percent"] = int(payload.get("max_discount_percent", 10) or 0)
        payload["max_discount_amount"] = int(payload.get("max_discount_amount", 100) or 0)
        payload["max_bargain_rounds"] = int(payload.get("max_bargain_rounds", 3) or 0)
        payload["provider_type"] = normalize_ai_provider_type(
            payload.get("provider_type"),
            payload.get("base_url"),
            payload.get("model_name"),
        )
        payload["model_name"] = clean_ai_text(payload.get("model_name"))
        payload["api_key"] = clean_ai_text(payload.get("api_key"))
        payload["base_url"] = clean_ai_text(payload.get("base_url"))
        payload["custom_prompts"] = payload.get("custom_prompts") or ""
        payload["ai_persona"] = str(payload.get("ai_persona") or "")[:2000]
        raw_playbook = payload.get("ai_playbook")
        payload["ai_playbook"] = (
            {} if is_blank_playbook(raw_playbook) else normalize_playbook(raw_playbook)
        )
        payload["ai_account_notes"] = str(payload.get("ai_account_notes") or "")[:2000]
        mode = str(payload.get("ai_chat_mode") or "quote_guide").strip().lower()
        payload["ai_chat_mode"] = mode if mode in AI_CHAT_MODES else "quote_guide"
        payload["ai_time_range_start"] = payload.get("ai_time_range_start") or ""
        payload["ai_time_range_end"] = payload.get("ai_time_range_end") or ""
        payload["manual_reply_ai_pause_enabled"] = bool(
            payload.get("manual_reply_ai_pause_enabled", False)
        )
        payload["manual_reply_ai_pause_minutes"] = max(
            1, min(1440, int(payload.get("manual_reply_ai_pause_minutes", 10) or 10))
        )
        return payload

    async def get_settings(self, account: XYAccount) -> dict:
        return self._extract_settings(account)

    async def update_settings(self, account: XYAccount, payload: dict) -> dict:
        # 先获取现有设置，然后合并新的设置
        existing = self._extract_settings(account)
        
        # 只更新payload中明确提供的字段
        merged = existing.copy()
        if "ai_enabled" in payload:
            merged["ai_enabled"] = bool(payload.get("ai_enabled"))
        elif "enabled" in payload:
            merged["ai_enabled"] = bool(payload.get("enabled"))
        if "provider_type" in payload:
            merged["provider_type"] = normalize_ai_provider_type(
                payload.get("provider_type"),
                payload.get("base_url") or merged.get("base_url"),
                payload.get("model_name") or merged.get("model_name"),
            )
        if "model_name" in payload:
            merged["model_name"] = clean_ai_text(payload.get("model_name"))
        if "api_key" in payload:
            merged["api_key"] = clean_ai_text(payload.get("api_key"))
        if "base_url" in payload:
            merged["base_url"] = clean_ai_text(payload.get("base_url"))
        if "max_discount_percent" in payload:
            merged["max_discount_percent"] = int(payload.get("max_discount_percent", 10) or 0)
        if "max_discount_amount" in payload:
            merged["max_discount_amount"] = int(payload.get("max_discount_amount", 100) or 0)
        if "max_bargain_rounds" in payload:
            merged["max_bargain_rounds"] = int(payload.get("max_bargain_rounds", 3) or 0)
        if "custom_prompts" in payload:
            merged["custom_prompts"] = payload.get("custom_prompts") or ""
        if "ai_persona" in payload:
            merged["ai_persona"] = str(payload.get("ai_persona") or "")[:2000]
        if "ai_playbook" in payload:
            raw_playbook = payload.get("ai_playbook")
            merged["ai_playbook"] = (
                {} if is_blank_playbook(raw_playbook) else normalize_playbook(raw_playbook)
            )
        if "ai_account_notes" in payload:
            merged["ai_account_notes"] = str(payload.get("ai_account_notes") or "")[:2000]
        if "ai_chat_mode" in payload:
            mode = str(payload.get("ai_chat_mode") or "quote_guide").strip().lower()
            merged["ai_chat_mode"] = mode if mode in AI_CHAT_MODES else "quote_guide"
        if "ai_time_range_start" in payload:
            merged["ai_time_range_start"] = payload.get("ai_time_range_start") or ""
        if "ai_time_range_end" in payload:
            merged["ai_time_range_end"] = payload.get("ai_time_range_end") or ""
        if "manual_reply_ai_pause_enabled" in payload:
            merged["manual_reply_ai_pause_enabled"] = bool(
                payload.get("manual_reply_ai_pause_enabled")
            )
        if "manual_reply_ai_pause_minutes" in payload:
            merged["manual_reply_ai_pause_minutes"] = int(
                payload.get("manual_reply_ai_pause_minutes") or 10
            )
        merged["provider_type"] = normalize_ai_provider_type(
            merged.get("provider_type"),
            merged.get("base_url"),
            merged.get("model_name"),
        )
        if merged.get("ai_enabled"):
            missing_fields = get_ai_settings_missing_fields(merged)
            if missing_fields:
                raise ValueError(f"AI配置未填写完整，请先补全：{'、'.join(missing_fields)}")
        merged["enabled"] = merged["ai_enabled"]
        
        metadata = dict(account.metadata_json or {})
        metadata["ai_reply_settings"] = merged
        stmt = (
            update(XYAccount)
            .where(XYAccount.id == account.id)
            .values(metadata_json=metadata)
        )
        await self.session.execute(stmt)
        await self.session.commit()
        account.metadata_json = metadata
        return merged

    async def list_settings(self, owner_id: int) -> dict[str, dict]:
        stmt = select(XYAccount).where(XYAccount.owner_id == owner_id)
        result = await self.session.execute(stmt)
        accounts = result.scalars().all()
        return {account.account_id: self._extract_settings(account) for account in accounts}

    async def train_persona(
        self,
        account: XYAccount,
        messages: list[dict],
        persona: str,
    ) -> dict:
        """对话式训练：老板说人话，AI 整理成客服人设。

        只返回建议，不落库；老板点「保存」才写进 ai_reply_settings.ai_persona。
        """
        settings = self._extract_settings(account)
        missing = get_ai_settings_missing_fields(settings)
        if missing:
            raise ValueError(f"AI 还没配好，请先补全：{'、'.join(missing)}")

        history = [
            {"role": m.get("role") or "user", "content": str(m.get("content") or "")[:4000]}
            for m in (messages or [])
            if str(m.get("content") or "").strip()
        ]
        if not history:
            raise ValueError("先说一句你希望 AI 怎么回客户")

        current_persona = (persona or settings.get("ai_persona") or "").strip()
        system_prompt = (
            TRAINER_SYSTEM_PROMPT
            + "\n\n【当前已有人设】\n"
            + (current_persona or "（空，这是第一次设定）")
        )
        raw = await chat_with_ai(
            provider_type=settings.get("provider_type"),
            base_url=settings.get("base_url"),
            api_key=settings.get("api_key"),
            model_name=settings.get("model_name"),
            messages=[{"role": "system", "content": system_prompt}, *history[-20:]],
            max_tokens=1200,
            temperature=0.4,
        )
        return _parse_trainer_output(raw, current_persona)

