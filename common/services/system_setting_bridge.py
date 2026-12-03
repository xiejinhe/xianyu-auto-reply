"""全局 AI 配置写入通道。

通用系统设置接口禁止写敏感键（含全局 AI Key），所以专用路由走这里直接 upsert。
只允许写 global_ai.py 里声明过的键，别的地方别拿它绕权限。
"""
from __future__ import annotations

from typing import Dict

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from common.models.system_setting import SystemSetting
from common.services.global_ai import GLOBAL_AI_DEFAULT_SETTINGS, GLOBAL_AI_SETTING_KEYS


async def set_global_ai_values(session: AsyncSession, values: Dict[str, str]) -> None:
    allowed = {key: str(value or "") for key, value in values.items() if key in GLOBAL_AI_SETTING_KEYS}
    if not allowed:
        return

    result = await session.execute(
        select(SystemSetting).where(SystemSetting.key.in_(tuple(allowed.keys())))
    )
    existing = {record.key: record for record in result.scalars().all()}

    for key, value in allowed.items():
        record = existing.get(key)
        if record:
            record.value = value
        else:
            session.add(
                SystemSetting(
                    key=key,
                    value=value,
                    description=GLOBAL_AI_DEFAULT_SETTINGS.get(key, (key, ""))[1],
                )
            )
    await session.commit()
