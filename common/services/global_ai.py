"""全局 AI 配置：Key、模型和总规则只存一份，所有账号共用。

存 xy_system_settings 表。账号侧只保留：AI 总开关、介入档位、
本账号补充规则、回复时间段。账号老配置里的 Key 只在全局没配时兜底，
避免升级后老账号突然不能用。
"""
from __future__ import annotations

from typing import Any, Dict, List

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from common.models.system_setting import SystemSetting

GLOBAL_AI_KEY = "ai.global_api_key"
GLOBAL_AI_PROVIDER = "ai.global_provider_type"
GLOBAL_AI_BASE_URL = "ai.global_base_url"
GLOBAL_AI_MODEL = "ai.global_model_name"
GLOBAL_AI_RULES = "ai.global_rules"
GLOBAL_AI_RULES_FILE = "ai.global_rules_filename"
GLOBAL_AI_ENABLED = "ai.global_enabled"

GLOBAL_AI_SETTING_KEYS: tuple[str, ...] = (
    GLOBAL_AI_KEY,
    GLOBAL_AI_PROVIDER,
    GLOBAL_AI_BASE_URL,
    GLOBAL_AI_MODEL,
    GLOBAL_AI_RULES,
    GLOBAL_AI_RULES_FILE,
    GLOBAL_AI_ENABLED,
)

GLOBAL_AI_DEFAULT_SETTINGS: Dict[str, tuple[str, str]] = {
    GLOBAL_AI_ENABLED: ("true", "是否启用全局 AI 配置（一个 Key、一份规则给所有账号用）"),
    GLOBAL_AI_PROVIDER: ("deepseek", "全局 AI 服务商"),
    GLOBAL_AI_BASE_URL: ("https://api.deepseek.com/v1", "全局 AI 接口地址（OpenAI 兼容）"),
    GLOBAL_AI_MODEL: ("deepseek-chat", "全局 AI 模型名"),
    GLOBAL_AI_KEY: ("", "全局 AI Key（只走专用接口读写，不在系统设置列表里显示）"),
    GLOBAL_AI_RULES: ("", "全局 AI 总规则：票面常识、话术底线等，所有账号共用"),
    GLOBAL_AI_RULES_FILE: ("", "全局规则来源文件名（上传 Word 后自动记录）"),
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


def render_global_rules_block(text: str) -> str:
    """把老板写的总规则拼成 prompt 区块；空规则不拼。"""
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
    """全局 Key/模型优先；全局没配时回退账号自己的老配置。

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
    return merged


def effective_rule_lines(settings: Dict[str, Any]) -> List[str]:
    """给前端展示：当前账号实际会吃到哪几层规则。"""
    lines: List[str] = []
    if settings.get("global_rules"):
        lines.append("全局规则（共用）")
    if settings.get("ai_playbook"):
        lines.append("账号规则书")
    if settings.get("ai_account_notes"):
        lines.append("本账号补充规则")
    return lines
