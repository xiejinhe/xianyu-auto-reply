"""自动回复策略：四档开关 + 防风控（随机延迟 / 话术轮换 / 限频 / 安全问卷识别）。

设计原则：
1. 所有配置账号级，优先读 xy_accounts.reply_mode + metadata.risk_control，
   读不到时回退到 websocket/.env，保证老配置不失效。
2. 价格由票务算好后传进来，本模块只负责"要不要发、什么时候发、怎么包装话术"，
   绝不改动价格数字本身（防止 AI/轮换造成编价）。
3. 任何异常都吞掉并返回"安全默认"，绝不影响主回复链路。

四档含义：
    auto        全自动：票务报价优先；非问价消息交给 AI/关键词
    ticket_only 仅模板报价：只回问价，用模板话术（不接 AI 也能跑），其他消息一律不回
    quote_only  只查价：算价记日志，不发送
    off         全关：人工接管，连查价都不做
"""
from __future__ import annotations

import asyncio
import random
import re
import time
from typing import Any, Optional

from loguru import logger
from sqlalchemy import select

from common.db.session import async_session_maker
from common.models.xy_account import XYAccount
from common.db.redis_client import get_redis_client

# 四档档位
MODE_AUTO = "auto"            # 全自动：算价 + 自动回复（AI 优先，AI 关则模板）
MODE_TICKET_ONLY = "ticket_only"  # 仅模板报价：只回问价，模板话术，不接 AI
MODE_QUOTE_ONLY = "quote_only"  # 只查价不回复：算价 + 记日志，不发送
MODE_OFF = "off"              # 全关人工接管：连算价都不做
VALID_MODES = {MODE_AUTO, MODE_TICKET_ONLY, MODE_QUOTE_ONLY, MODE_OFF}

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
    """加载账号的回复档位、防风控参数和自定义话术模板。异常时返回安全默认值。"""
    mode = MODE_AUTO
    risk = dict(DEFAULT_RISK)
    custom_templates: dict[str, Any] = {"mode": "extend", "items": []}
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
                meta = row[1] or {}
                stored = meta.get("risk_control") or {}
                if isinstance(stored, dict):
                    for k in DEFAULT_RISK:
                        if k in stored:
                            risk[k] = stored[k]
                tpl = meta.get("quote_templates")
                if isinstance(tpl, dict):
                    custom_templates = tpl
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

    return {"mode": mode, "risk": risk, "quote_templates": custom_templates}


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


# ==================== 问价意图识别 ====================
# 目的：不是每条消息都值得跑去票务查价。
# 客户问"发货了吗""能便宜吗"时也查价、还回一句报价，既浪费请求又容易答非所问，
# 更像机器人。这里只在"像在问票/问价"时才放行。
_PRICE_WORDS = (
    "多少钱", "价格", "票价", "报价", "怎么卖", "什么价", "几多钱",
    "多少出", "最低多少", "几张", "一张多少", "单价", "总价",
    "优惠", "便宜", "打折", "少点", "能少", "最低",
)
_AVAIL_WORDS = (
    "还有吗", "还有么", "有票吗", "有票么", "有没有票", "余票",
    "还有票", "有吗", "有没有", "还有没有", "没票", "缺票",
)
_TICKET_WORDS = (
    "票", "余票", "内场", "看台", "连坐", "场次", "哪场", "区", "排", "票面",
)
# 售后/订单类：命中且没提价格，一律不当问价，避免抢人工的活
_AFTERSALE_WORDS = (
    "发货", "物流", "快递", "退款", "退货", "地址", "改地址", "发票",
    "订单", "付款", "支付", "验票", "入场", "怎么取票", "电子票", "座位号",
)
_DATE_RE = re.compile(r"\d{1,2}\s*[号日]|\d{1,2}\s*月|\d{1,2}\s*[/.]\s*\d{1,2}")
_FACE_RE = re.compile(r"\d{2,5}\s*(?:票面|面值|档位|档)")

# 明确的购买意向：这些消息即使没提价格，AI 也该接（报价+引导档）
_BUY_WORDS = (
    "怎么拍", "怎么买", "拍下", "拍了", "下单", "要了", "要一张", "留一张",
    "给我留", "帮我留", "还有吗我要", "来一张", "来两张", "发我", "链接",
)


def is_buy_intent(text: str) -> bool:
    """是不是在表达"我要买/怎么买"。"""
    t = str(text or "").strip()
    if not t:
        return False
    return any(w in t for w in _BUY_WORDS)


def is_price_inquiry(text: str) -> bool:
    """粗略判断这条消息是不是在问票/问价。

    宁可漏判（不回，交人工）也不误判（乱查价、答非所问）。
    """
    t = str(text or "").strip()
    if len(t) < 2:
        return False

    has_price = any(w in t for w in _PRICE_WORDS)
    has_avail = any(w in t for w in _AVAIL_WORDS)
    has_ticket = any(w in t for w in _TICKET_WORDS)
    has_date = bool(_DATE_RE.search(t))
    has_face = bool(_FACE_RE.search(t))
    has_aftersale = any(w in t for w in _AFTERSALE_WORDS)

    # 明确问价：价格词优先，哪怕夹着"发货"也认（"含运费多少钱"）
    if has_price:
        return True
    # 纯售后/订单问题，不抢
    if has_aftersale:
        return False
    # 问有没有票
    if has_avail:
        return True
    # "20号980" "29号内场" 这种只给条件、不带问号的，也算问价
    if has_date and (has_ticket or has_face):
        return True
    if has_face:
        return True
    # "内场还有位置吗" 之类
    if has_ticket and any(w in t for w in ("吗", "么", "?", "？", "多少", "几")):
        return True
    return False


# ==================== 同会话重复报价冷却 ====================
# 客户常常"在吗" "20号980" "多少钱" 连发三条，逐条回会变成刷屏。
# 同一条会话、同一份报价（同位置同价）在冷却期内只发一次。
_quote_sent: dict[tuple[str, str], tuple[str, float]] = {}
_MAX_QUOTE_TRACKED = 2000


def should_send_quote(
    cookie_id: str, chat_id: str, fingerprint: str, cooldown_seconds: int = 20
) -> bool:
    """同一会话同一份报价，冷却期内不重复发送。返回 True 表示可以发。"""
    if not chat_id:
        return True
    key = (str(cookie_id or ""), str(chat_id or ""))
    now = time.time()
    last = _quote_sent.get(key)
    if last and last[0] == fingerprint and now - last[1] < max(0, cooldown_seconds):
        return False
    if len(_quote_sent) > _MAX_QUOTE_TRACKED:
        _quote_sent.clear()
    _quote_sent[key] = (fingerprint, now)
    return True
