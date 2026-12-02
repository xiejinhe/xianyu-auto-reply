"""自动回复策略：三档开关 + 防风控（随机延迟 / 话术轮换 / 限频 / 安全问卷识别）。

设计原则：
1. 所有配置账号级，优先读 xy_accounts.reply_mode + metadata.risk_control，
   读不到时回退到 websocket/.env，保证老配置不失效。
2. 价格由票务算好后传进来，本模块只负责"要不要发、什么时候发、怎么包装话术"，
   绝不改动价格数字本身（防止 AI/轮换造成编价）。
3. 任何异常都吞掉并返回"安全默认"，绝不影响主回复链路。
"""
from __future__ import annotations

import asyncio
import random
import time
from typing import Any, Optional

from loguru import logger
from sqlalchemy import select

from common.db.session import async_session_maker
from common.models.xy_account import XYAccount
from common.db.redis_client import get_redis_client

# 三档档位
MODE_AUTO = "auto"            # 全自动：算价 + 真发
MODE_QUOTE_ONLY = "quote_only"  # 只查价不回复：算价 + 记日志，不发送
MODE_OFF = "off"              # 全关人工接管：连算价都不做
VALID_MODES = {MODE_AUTO, MODE_QUOTE_ONLY, MODE_OFF}

# metadata.risk_control 默认配置
DEFAULT_RISK = {
    "delay_min": 3,          # 随机延迟下限（秒）
    "delay_max": 15,         # 随机延迟上限（秒）
    "rate_per_min": 20,      # 每账号每分钟最多发几条
    "rotate_enabled": True,  # 话术轮换开关
}

# 话术轮换：只替换票务原文的"客套开头/结尾"，中间的价格与票面信息一字不动。
# 票务原文结构固定为「有的，{核心}，要的话我帮您留。」；列表类原文不匹配，原样返回。
OPENERS = ["有的", "有票的", "现货有的", "亲，有的", "有的亲"]
CLOSERS = ["要的话我帮您留", "需要我给您留一张", "要我帮您锁一张吗", "要的话先帮您留着", "需要我帮您留"]

# 闲鱼风控卡片 / 安全问卷的常见文案片段（命中即停自动回复）
RISK_SIGNALS = [
    "安全问卷", "安全验证", "进行安全", "答题", "回答问题",
    "账户异常", "账号异常", "操作频繁", " verific", "验证身份",
    "引流", "欺诈", "违规", "风险提示", "被限制", "无法发送消息",
]


async def load_policy(cookie_id: str) -> dict[str, Any]:
    """加载账号的回复档位与防风控参数。异常时返回安全默认值。"""
    mode = MODE_AUTO
    risk = dict(DEFAULT_RISK)
    try:
        async with async_session_maker() as session:
            row = (
                await session.execute(
                    select(XYAccount.reply_mode, XYAccount.metadata_json).where(
                        XYAccount.account_id == cookie_id
                    )
                )
            ).first()
            if row:
                if row[0] in VALID_MODES:
                    mode = row[0]
                stored = (row[1] or {}).get("risk_control") or {}
                if isinstance(stored, dict):
                    for k in DEFAULT_RISK:
                        if k in stored:
                            risk[k] = stored[k]
    except Exception as e:
        logger.warning(f"【{cookie_id}】加载回复策略失败，使用默认值: {e}")

    # 环境变量兜底：delay_min/max 未配置时允许用 .env 覆盖（兼容老配置）
    try:
        from app.core.config import get_settings
        cfg = get_settings()
        if not risk.get("delay_min"):
            risk["delay_min"] = getattr(cfg, "risk_delay_min", DEFAULT_RISK["delay_min"])
        if not risk.get("delay_max"):
            risk["delay_max"] = getattr(cfg, "risk_delay_max", DEFAULT_RISK["delay_max"])
    except Exception:
        pass

    # 归一化：延迟范围限幅，避免误填超大值把回复卡死
    try:
        dmin = max(0, min(120, int(risk.get("delay_min", 3))))
        dmax = max(0, min(120, int(risk.get("delay_max", 15))))
        if dmax < dmin:
            dmin, dmax = dmax, dmin
        risk["delay_min"], risk["delay_max"] = dmin, dmax
        risk["rate_per_min"] = max(0, min(600, int(risk.get("rate_per_min", 20))))
        risk["rotate_enabled"] = bool(risk.get("rotate_enabled", True))
    except Exception:
        risk = dict(DEFAULT_RISK)

    return {"mode": mode, "risk": risk}


def is_risk_message(text: str) -> bool:
    """判断是否是闲鱼风控卡片 / 安全问卷文案。"""
    t = str(text or "").lower()
    if not t:
        return False
    return any(sig.lower() in t for sig in RISK_SIGNALS)


async def check_rate_limit(cookie_id: str, rate_per_min: int) -> bool:
    """限频：返回 True 表示允许发送，False 表示本分钟已超上限。"""
    if rate_per_min <= 0:
        return True  # 0 = 不限制
    try:
        redis = await get_redis_client()
        key = f"reply:rate:{cookie_id}:{int(time.time() // 60)}"
        n = await redis.incr(key)
        if n == 1:
            await redis.expire(key, 70)
        if n > rate_per_min:
            logger.warning(f"【{cookie_id}】触发限频：本分钟已发 {n-1} 条，上限 {rate_per_min}")
            return False
        return True
    except Exception as e:
        logger.warning(f"【{cookie_id}】限频检查失败，放行: {e}")
        return True


async def apply_random_delay(cookie_id: str, risk: dict[str, Any]) -> int:
    """发送前随机延迟，返回实际等待秒数。"""
    dmin = int(risk.get("delay_min", 3))
    dmax = int(risk.get("delay_max", 15))
    if dmax <= 0:
        return 0
    wait = random.randint(dmin, dmax)
    if wait > 0:
        logger.info(f"【{cookie_id}】防风控随机延迟 {wait}s（{dmin}-{dmax}）")
        await asyncio.sleep(wait)
    return wait


def rotate_answer(answer: str, risk: dict[str, Any], salt: Optional[str] = None) -> str:
    """话术轮换：只替换票务原文的客套开头/结尾，中间价格信息一字不动。

    票务原文结构：「有的，{核心}，要的话我帮您留。」
    只换「有的」和「要的话我帮您留」，核心（票面/价格/排位）原样保留。
    列表类原文（含换行、无此结构）不处理，原样返回。
    """
    if not risk.get("rotate_enabled", True):
        return answer
    body = str(answer or "").strip()
    if not body or "\n" in body:
        return answer
    # 匹配「有的，{核心}，要的话我帮您留。」结构
    marker = "，要的话我帮您留"
    if not body.startswith("有的，") or marker not in body:
        return answer
    core = body[len("有的，"):body.index(marker)]
    opener = random.choice(OPENERS)
    closer = random.choice(CLOSERS)
    tail = "？" if closer.endswith("吗") else "。"
    return f"{opener}，{core}，{closer}{tail}"
