"""全局 AI 配置：Key、模型、主规则书只存一份，所有账号共用。

存 xy_system_settings 表。账号侧只保留：AI 总开关、介入档位、
本账号微调（和主规则不一样的那几条）、补充规则、回复时间段。
账号老配置里的 Key / 整本规则书只在全局没配时兜底，避免升级后老账号突然不能用。
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from common.models.system_setting import SystemSetting
from common.services.ai_playbook import (
    DEFAULT_BANNED_WORDS,
    default_playbook,
    is_blank_playbook,
    normalize_banned_words,
    normalize_playbook,
)

GLOBAL_AI_KEY = "ai.global_api_key"
GLOBAL_AI_PROVIDER = "ai.global_provider_type"
GLOBAL_AI_BASE_URL = "ai.global_base_url"
GLOBAL_AI_MODEL = "ai.global_model_name"
GLOBAL_AI_RULES = "ai.global_rules"
GLOBAL_AI_RULES_FILE = "ai.global_rules_filename"
GLOBAL_AI_ENABLED = "ai.global_enabled"
GLOBAL_AI_PLAYBOOK = "ai.global_playbook"
GLOBAL_AI_BANNED_WORDS = "ai.global_banned_words"
GLOBAL_AI_FAQ = "ai.global_faq"
GLOBAL_AI_CASES = "ai.global_regression_cases"
GLOBAL_AI_CONFIRM_ENABLED = "ai.global_confirm_high_value"
GLOBAL_AI_CONFIRM_MIN_QTY = "ai.global_confirm_min_qty"
GLOBAL_AI_CONFIRM_MIN_TOTAL = "ai.global_confirm_min_total"

GLOBAL_AI_SETTING_KEYS: tuple[str, ...] = (
    GLOBAL_AI_KEY,
    GLOBAL_AI_PROVIDER,
    GLOBAL_AI_BASE_URL,
    GLOBAL_AI_MODEL,
    GLOBAL_AI_RULES,
    GLOBAL_AI_RULES_FILE,
    GLOBAL_AI_ENABLED,
    GLOBAL_AI_PLAYBOOK,
    GLOBAL_AI_BANNED_WORDS,
    GLOBAL_AI_FAQ,
    GLOBAL_AI_CASES,
    GLOBAL_AI_CONFIRM_ENABLED,
    GLOBAL_AI_CONFIRM_MIN_QTY,
    GLOBAL_AI_CONFIRM_MIN_TOTAL,
)

GLOBAL_AI_DEFAULT_SETTINGS: Dict[str, tuple[str, str]] = {
    GLOBAL_AI_ENABLED: ("true", "是否启用全局 AI 配置（一个 Key、一份规则给所有账号用）"),
    GLOBAL_AI_PROVIDER: ("deepseek", "全局 AI 服务商"),
    GLOBAL_AI_BASE_URL: ("https://api.deepseek.com/v1", "全局 AI 接口地址（OpenAI 兼容）"),
    GLOBAL_AI_MODEL: ("deepseek-chat", "全局 AI 模型名"),
    GLOBAL_AI_KEY: ("", "全局 AI Key（只走专用接口读写，不在系统设置列表里显示）"),
    GLOBAL_AI_RULES: ("", "全局补充说明：票面常识、话术底线等自由文本，所有账号共用"),
    GLOBAL_AI_RULES_FILE: ("", "全局规则来源文件名（上传 Word 后自动记录）"),
    GLOBAL_AI_PLAYBOOK: ("", "全局主规则书 JSON（身份、语气、行为准则），所有账号共用"),
    GLOBAL_AI_BANNED_WORDS: (
        ",".join(DEFAULT_BANNED_WORDS),
        "全局红线词：AI 回复里出现就整句作废、回退票务原文（可在 AI 总控里改）",
    ),
    GLOBAL_AI_FAQ: ("[]", "固定问答：命中关键词直接回指定话术，不调模型（取票/真假等）"),
    GLOBAL_AI_CASES: ("[]", "从沙盒试聊收集回来的回归用例"),
    GLOBAL_AI_CONFIRM_ENABLED: ("false", "大额/多张回复发前人工确认开关（默认关）"),
    GLOBAL_AI_CONFIRM_MIN_QTY: ("5", "触发人工确认的最小张数"),
    GLOBAL_AI_CONFIRM_MIN_TOTAL: ("5000", "触发人工确认的最小总价"),
}


def default_global_ai() -> Dict[str, str]:
    return {key: value for key, (value, _) in GLOBAL_AI_DEFAULT_SETTINGS.items()}


async def load_global_ai(session: AsyncSession) -> Dict[str, str]:
    """从系统设置表读全局 AI 配置，缺的键用默认值补齐。"""
    result = await session.execute(
        select(SystemSetting.key, SystemSetting.value).where(
            SystemSetting.key.in_(GLOBAL_AI_SETTING_KEYS)
        )
    )
    data = default_global_ai()
    data.update({str(key): str(value or "") for key, value in result.all()})
    return data


def mask_key(key: str) -> str:
    key = str(key or "")
    if not key:
        return ""
    if len(key) <= 8:
        return key[:2] + "****"
    return key[:6] + "****" + key[-4:]


def load_global_playbook(global_settings: Dict[str, Any]) -> Dict[str, Any]:
    """把全局主规则书 JSON 读成结构；没配过就返回空字典。"""
    raw = (global_settings or {}).get(GLOBAL_AI_PLAYBOOK)
    if isinstance(raw, dict):
        return normalize_playbook(raw) if raw else {}
    text = str(raw or "").strip()
    if not text:
        return {}
    try:
        data = json.loads(text)
    except Exception:
        return {}
    return normalize_playbook(data) if isinstance(data, dict) else {}


def _override_of(account_settings: Dict[str, Any]) -> Any:
    """账号微调；没存过微调的老账号把整本旧规则书当微调，行为不变。"""
    if "ai_playbook_override" in (account_settings or {}):
        return account_settings.get("ai_playbook_override")
    return (account_settings or {}).get("ai_playbook")


def merge_playbook(global_pb: Any, override: Any) -> Dict[str, Any]:
    """全局主规则书 + 账号微调 = 这个号真正用的规则书。

    override 里没写的字段一律继承全局；写了的才覆盖。
    """
    base = normalize_playbook(global_pb) if not is_blank_playbook(global_pb) else default_playbook()
    ov = override if isinstance(override, dict) else {}
    if not ov:
        return base

    merged: Dict[str, Any] = dict(base)
    for key in ("identity", "style"):
        value = str(ov.get(key) or "").strip()
        if value:
            merged[key] = value
    if ov.get("max_chars") not in (None, ""):
        merged["max_chars"] = ov.get("max_chars")

    if isinstance(ov.get("editable"), dict):
        editable = dict(base["editable"])
        for key, item in ov["editable"].items():
            if key in editable and isinstance(item, dict):
                editable[key] = item
        merged["editable"] = editable

    for key in ("extra_rules", "banned_phrases"):
        if key in ov:
            merged[key] = ov.get(key) or []

    return normalize_playbook(merged)


def diff_playbook(global_pb: Any, candidate: Any) -> Dict[str, Any]:
    """从编辑后的完整规则书里挑出和主规则不一样的部分，只存这些。"""
    base = merge_playbook(global_pb, {})
    curr = normalize_playbook(candidate)
    out: Dict[str, Any] = {}
    if curr["identity"] != base["identity"]:
        out["identity"] = curr["identity"]
    if curr["style"] != base["style"]:
        out["style"] = curr["style"]
    if curr["max_chars"] != base["max_chars"]:
        out["max_chars"] = curr["max_chars"]

    editable: Dict[str, Any] = {}
    for key, item in curr["editable"].items():
        if item != base["editable"].get(key):
            editable[key] = item
    if editable:
        out["editable"] = editable

    for key in ("extra_rules", "banned_phrases"):
        if curr[key] != base[key]:
            out[key] = curr[key]
    return out


def normalize_faq(value: Any) -> List[Dict[str, Any]]:
    """规整固定问答表：[{keywords:[...], answer:"..."}]，非法条目丢弃。"""
    raw = value
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            return []
    if not isinstance(raw, list):
        return []
    out: List[Dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        keywords = item.get("keywords") or item.get("keyword") or []
        if isinstance(keywords, str):
            keywords = [k.strip() for k in re.split(r"[,，、\n]", keywords) if k.strip()]
        keywords = [str(k).strip() for k in keywords if str(k).strip()]
        answer = str(item.get("answer") or "").strip()
        if keywords and answer:
            out.append({"keywords": keywords, "answer": answer[:200]})
    return out[:50]


def load_global_faq(global_settings: Dict[str, Any]) -> List[Dict[str, Any]]:
    return normalize_faq((global_settings or {}).get(GLOBAL_AI_FAQ))


def normalize_cases(value: Any) -> List[Dict[str, Any]]:
    raw = value
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            return []
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)][:200]


def load_global_cases(global_settings: Dict[str, Any]) -> List[Dict[str, Any]]:
    return normalize_cases((global_settings or {}).get(GLOBAL_AI_CASES))


def render_global_rules_block(text: str) -> str:
    """把老板写的全局补充说明拼成 prompt 区块；空规则不拼。"""
    content = str(text or "").strip()
    if not content:
        return ""
    return (
        "【全局规则（所有账号共用，老板在 Word 或设置页里写的，优先级高于默认人设）】\n"
        + content
    )


def merge_global_into_settings(
    account_settings: Dict[str, Any], global_settings: Dict[str, str]
) -> Dict[str, Any]:
    """全局 Key/模型/主规则书优先；全局没配时回退账号自己的老配置。

    返回新字典，不改传入对象。
    """
    merged: Dict[str, Any] = dict(account_settings or {})
    if not global_settings:
        return merged

    enabled = str(global_settings.get(GLOBAL_AI_ENABLED, "true")).strip().lower()
    if enabled in ("false", "0", "no", "off"):
        return merged

    for target, source in (
        ("provider_type", GLOBAL_AI_PROVIDER),
        ("base_url", GLOBAL_AI_BASE_URL),
        ("model_name", GLOBAL_AI_MODEL),
        ("api_key", GLOBAL_AI_KEY),
    ):
        value = str(global_settings.get(source) or "").strip()
        if value:
            merged[target] = value

    rules = str(global_settings.get(GLOBAL_AI_RULES) or "").strip()
    if rules:
        merged["global_rules"] = rules
    filename = str(global_settings.get(GLOBAL_AI_RULES_FILE) or "").strip()
    if filename:
        merged["global_rules_filename"] = filename

    global_pb = load_global_playbook(global_settings)
    merged["global_playbook"] = global_pb
    merged["global_banned_words"] = normalize_banned_words(
        global_settings.get(GLOBAL_AI_BANNED_WORDS)
    )
    merged["global_faq"] = load_global_faq(global_settings)
    merged["confirm_high_value"] = str(
        global_settings.get(GLOBAL_AI_CONFIRM_ENABLED, "false") or "false"
    ).strip().lower() in ("true", "1", "yes", "on")
    for target, key in (
        ("confirm_min_qty", GLOBAL_AI_CONFIRM_MIN_QTY),
        ("confirm_min_total", GLOBAL_AI_CONFIRM_MIN_TOTAL),
    ):
        try:
            merged[target] = int(float(global_settings.get(key) or 0))
        except (TypeError, ValueError):
            merged[target] = 0
    if global_pb or not (account_settings or {}).get("ai_playbook"):
        merged["ai_playbook"] = merge_playbook(global_pb, _override_of(account_settings))
    return merged


def effective_rule_lines(settings: Dict[str, Any]) -> List[str]:
    """给前端展示：当前账号实际会吃到哪几层规则。"""
    lines: List[str] = []
    if settings.get("global_playbook") or settings.get("global_rules"):
        lines.append("总控主规则（共用）")
    if settings.get("ai_playbook_override"):
        lines.append("本账号微调")
    elif settings.get("ai_playbook"):
        lines.append("本账号旧规则书")
    if settings.get("ai_account_notes"):
        lines.append("本账号补充规则")
    return lines
