"""
AI回复引擎模块

负责AI对话生成、意图识别、议价处理
支持OpenAI兼容API、DashScope、Gemini等多种AI服务

功能：
1. 意图检测（基于关键词的本地检测）
2. AI回复生成（支持OpenAI/DashScope/Gemini）
3. 对话上下文管理
4. 议价次数控制
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional

import httpx
from loguru import logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from common.db.session import async_session_maker
from common.models.xy_account import XYAccount
from common.models.ai_chat_message import AIChatMessage
from common.services.ai_chat_modes import AI_CHAT_MODE_RULES, AI_CHAT_MODES
from common.services.global_ai import load_global_ai, merge_global_into_settings, render_global_rules_block
from common.services.item_profile_service import (
    daipai_extra_allowed, daipai_range_leak,
)
from common.services.ai_playbook import (
    DEFAULT_BANNED_WORDS,
    banned_phrases_hit,
    banned_word_hit,
    is_blank_playbook,
    normalize_banned_words,
    normalize_playbook,
    render_playbook,
    render_ticket_quote,
)
from app.services.xianyu.resource_manager import pause_manager
from common.services.ai_provider_service import (
    DEFAULT_AI_BASE_URL,
    build_anthropic_url,
    build_gemini_url,
    clean_ai_text,
    get_ai_settings_missing_fields,
    get_ai_provider_name,
    normalize_ai_provider_type,
    normalize_openai_base_url,
    read_ai_enabled,
)


# ==================== 客户「纯问位置」判定（零模型成本） ====================
# 老板口径：客户追问位置时不报价、不许承诺，先反问「大概想要什么位置，我看看能不能找到」。
# 命中条件：句子里有位置/座位词，且没有新的票面数字、也没有新的日期（那属于正常问价）。
# 关键词表读配置（rule_config: position_words / area_words 里的位置类词），
# 页面改了词表判定跟着变；下面这份常量只在 rule_config 不可用时兜底。
_POSITION_WORDS = (
    "位置", "座位", "几区", "哪个区", "哪区", "哪排", "哪一排",
    "前排", "靠前", "前面", "中间", "边上", "排位", "好一点的位", "好点的位",
)
_POSITION_ROW_RE = re.compile(
    r"(?:前\s*|第\s*)?(?:\d{1,3}|[一二三四五六七八九十两]{1,3})\s*排(?![队单练期骨行])"
)
_POSITION_PRICE_RE = re.compile(r"价|钱|几块|多少|贵不贵|便宜")
_POSITION_FACE_RE = re.compile(r"(?<![\d.])\d{3,4}(?![\d.])")
_POSITION_DATE_RE = re.compile(r"\d{1,2}\s*[号日]")
# 客户已经把区域点名了（内场/看台/VIP/6区/12段）→ 不算「纯追问位置」，
# 走正常问价/查票链路（问句里有区域，区域披露闸会放行）。
_POSITION_AREA_RE = re.compile(
    r"内场|看台|SVIP|VIP|\d{1,2}\s*区|\d{1,3}\s*[A-Za-z]?\s*段", re.IGNORECASE
)
_RANDOM_OK_WORDS = (
    "随机", "都行", "无所谓", "随便", "你定", "看着办", "听你的", "都可以", "不限",
)


def _seat_rules(raw: Any = None) -> Dict[str, Any]:
    """读位置规则（延迟 import，异常一律回落空 dict → 调用方用内置兜底）。"""
    try:
        from common.services.seat_policy import get_seat_rules

        return get_seat_rules(raw)
    except Exception as exc:  # 例如被 stub 掉的测试环境
        logger.debug(f"读取位置规则失败，用内置兜底：{exc}")
        return {}


def _position_lexicon(rules: Any = None) -> tuple:
    """「位置/座位」问法词表 + 是否识别「X排」写法的开关（读配置）。

    词表 = position_words + area_words 里的「排」类词；老板把「排」从词表删掉，
    就不再靠「X排」判定为问位置。
    """
    cfg = _seat_rules(rules)
    position_words = [
        str(w).strip() for w in (cfg.get("position_words") or []) if str(w).strip()
    ]
    area_words = [str(w).strip() for w in (cfg.get("area_words") or []) if str(w).strip()]
    if not position_words and not area_words:
        return _POSITION_WORDS, True
    row_words = [w for w in position_words + area_words if "排" in w]
    words: List[str] = list(position_words)
    for word in area_words:
        # 「排 / 前排 / 哪排」这类词合并进问法词表，其它区域词（内场/6区）不算
        if "排" in word and word not in words:
            words.append(word)
    if not words:
        return _POSITION_WORDS, True
    return tuple(words), bool(row_words)


def has_position_words(message: str, rules: Any = None) -> bool:
    """句子里有没有位置/座位类词（给系统提示词分流用，不做严格意图判定）。"""
    text = str(message or "")
    words, row_enabled = _position_lexicon(rules)
    if any(w in text for w in words):
        return True
    return bool(row_enabled and _POSITION_ROW_RE.search(text))


def detect_position_ask(message: str, rules: Any = None) -> bool:
    """客户是不是在「纯追问位置」：要反问位置，不报价。

    - 有位置/座位词，且没有新票面数字、没有新日期 → True
    - 「20号980前排有吗」有票面+日期 → False（走正常问价）
    - 「内场还有位置吗」已点名区域 → False（走正常查票，区域可报）
    - 「随机就行/都行/无所谓」→ False（正常推进成单，不再纠结位置）
    词表来自配置（position_words），这里不再写死。
    """
    text = str(message or "").strip()
    if not text:
        return False
    if any(w in text for w in _RANDOM_OK_WORDS):
        return False
    if not has_position_words(text, rules):
        return False
    if _POSITION_DATE_RE.search(text):
        return False
    if _POSITION_FACE_RE.search(text):
        return False
    if _POSITION_PRICE_RE.search(text):
        return False
    if _POSITION_AREA_RE.search(text):
        return False
    # 「座位号什么时候给我」属于取票/发货类售后，不是挑位置
    if "座位号" in text:
        return False
    return True


# ==================== 客户追问上一轮票面清单的逐档售价 ====================
# 客户问「都有什么票面」→ AI 列清单 → 客户问「分别是多少钱」时，票务 /api/ask
# 看到多个票面会返回 maybe「先确认一下」，AI 手里没有报价只能含糊。
# 这里把「指代上一轮清单」的问句单独识别出来，逐档查价、逐档汇总，价格仍全部来自票务。
#
# 这些是配置，不写死在代码里：词表/话术读 seat_rules.face_breakdown，
# 下面这份常量只在配置读不到（老库、rule_config 不可用）时兜底，值与页面默认逐字一致。
_FACE_BREAKDOWN_DEFAULTS: Dict[str, Any] = {
    "enabled": True,
    "question_keywords": [
        "分别", "各自", "逐个", "逐档", "每档", "每一档", "各档",
        "各个", "各是", "都是", "都", "均", "加多少",
    ],
    "price_keywords": [
        "多少钱", "什么价", "什么价位", "价格", "报价", "几块", "几块钱", "加多少",
    ],
    "ask_day_reply": "具体是哪天的呀？告诉我日期，我按那天把每个档位的价格挨个报给你。",
    "summary_header": "各档售价：",
    "price_line": "{face}票面 ¥{price}",
    "missing_suffix": "票面暂时没看到",
    "vague_words": ["帮你确认下", "稍等", "回头看"],
}


def _cfg_bool(value: Any, default: bool) -> bool:
    """配置里的开关可能是 bool / 数字 / 字符串，口径与 rule_config._as_bool 一致。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        return default if not text else text not in ("0", "false", "no", "off", "否", "关", "关闭")
    return default


def _face_breakdown_config(rules: Any = None) -> Dict[str, Any]:
    """读 face_breakdown 配置；缺字段/读不到一律用内置默认，绝不抛。"""
    cfg = _seat_rules(rules)
    raw = cfg.get("face_breakdown") if isinstance(cfg, dict) else None
    if not isinstance(raw, dict):
        return dict(_FACE_BREAKDOWN_DEFAULTS)
    out = dict(_FACE_BREAKDOWN_DEFAULTS)
    out["enabled"] = _cfg_bool(raw.get("enabled"), _FACE_BREAKDOWN_DEFAULTS["enabled"])
    for key in ("question_keywords", "price_keywords", "vague_words"):
        words = raw.get(key)
        if isinstance(words, (list, tuple, set)):
            out[key] = [str(w).strip() for w in words if str(w).strip()]
        elif isinstance(words, str):
            out[key] = [
                w.strip()
                for w in words.replace("\n", ",").replace("\r", ",").split(",")
                if w.strip()
            ]
        else:
            out[key] = list(_FACE_BREAKDOWN_DEFAULTS[key])
    for key in ("ask_day_reply", "summary_header", "price_line", "missing_suffix"):
        value = raw.get(key)
        out[key] = (
            value.strip()
            if isinstance(value, str) and value.strip()
            else _FACE_BREAKDOWN_DEFAULTS[key]
        )
    return out


def _face_alt(words: List[str]) -> str:
    """把配置词表拼成正则分支；长词排前面，避免「每档」抢掉「每一档」。"""
    return "|".join(re.escape(w) for w in sorted(set(words), key=len, reverse=True))


def _compile_face_followup(
    question_words: List[str], price_words: List[str]
) -> Optional[re.Pattern]:
    """按配置词表编译逐档问句正则（保留原正则结构，词表不再写死）。

    「加多少」按老板口径 = 问卖价：它同时在两个词表里，单独出现也算命中。
    """
    q, p = _face_alt(question_words), _face_alt(price_words)
    if not q or not p:
        return None
    dual = [w for w in price_words if w in question_words]
    parts = [rf"(?:{q}).{{0,8}}(?:{p})", rf"(?:{p}).{{0,6}}(?:{q})"]
    if dual:
        parts.append(rf"(?:{_face_alt(dual)})")
    try:
        return re.compile("|".join(parts))
    except re.error:
        return None


# 默认词表编译出来的正则，保留旧模块级符号（配置动态正则见 _face_followup_regex）
_FACE_FOLLOWUP_RE = _compile_face_followup(
    _FACE_BREAKDOWN_DEFAULTS["question_keywords"],
    _FACE_BREAKDOWN_DEFAULTS["price_keywords"],
)
_FACE_FOLLOWUP_CACHE: Dict[tuple, Optional[re.Pattern]] = {}


def _face_followup_regex(rules: Any = None) -> Optional[re.Pattern]:
    cfg = _face_breakdown_config(rules)
    key = (tuple(cfg["question_keywords"]), tuple(cfg["price_keywords"]))
    if len(_FACE_FOLLOWUP_CACHE) > 64:
        _FACE_FOLLOWUP_CACHE.clear()
    if key not in _FACE_FOLLOWUP_CACHE:
        _FACE_FOLLOWUP_CACHE[key] = _compile_face_followup(list(key[0]), list(key[1]))
    return _FACE_FOLLOWUP_CACHE[key]


def _flag_from_rules(rules: Any, key: str, default: bool = True) -> bool:
    """读 seat_rules.guards 里的单个开关，缺省/读不到按 default。"""
    cfg = _seat_rules(rules)
    guards = cfg.get("guards") if isinstance(cfg.get("guards"), dict) else {}
    raw = guards.get(key, default)
    if isinstance(raw, str):
        return raw.strip().lower() not in ("0", "false", "no", "off", "否", "关", "关闭")
    return bool(raw) if isinstance(raw, (int, float)) else default


def detect_face_price_question(message: str, rules: Any = None) -> bool:
    """客户是不是在问「上一轮那些票面分别多少钱」（指代清单，不是新报价）。

    开关：guards.face_price_breakdown + face_breakdown.enabled，默认都开；
    问句/价格词表来自配置（这些是配置，不写死在代码里）。
    """
    if not _flag_from_rules(rules, "face_price_breakdown", True):
        return False
    if not _face_breakdown_config(rules)["enabled"]:
        return False
    pattern = _face_followup_regex(rules)
    return bool(pattern and pattern.search(str(message or "")))


class AIReplyEngine:
    """AI回复引擎
    
    负责：
    - 意图检测（本地关键词）
    - AI回复生成（支持OpenAI/DashScope/Gemini）
    - 对话上下文管理
    - 议价次数控制
    """
    
    _instance: Optional["AIReplyEngine"] = None
    
    def __init__(self):
        """初始化AI回复引擎"""
        self._init_default_prompts()
        self._chat_locks: Dict[str, asyncio.Lock] = {}
        self._chat_locks_usage_time: Dict[str, float] = {}  # 锁使用时间记录
        self._chat_locks_lock = asyncio.Lock()
        self._chat_locks_max_size = 10000  # 最大锁数量
        self._chat_locks_expire_time = 7200  # 锁过期时间（2小时）
        # 会话槽位缓存：客户连着问价时，把上一轮说过的日期/票面/区域/张数记住。
        # 仅存进程内存（不写库、不用 Redis），30 分钟没说话就当忘了。
        self._slot_cache: Dict[tuple, Dict[str, Any]] = {}
        # 话术变体轮换游标：同一会话同一类回复，连续两轮换一套开头骨架
        self._variant_state: Dict[tuple, Dict[str, Any]] = {}
        # 本轮生效的位置/区域规则（每条消息刷新一次，闸门与提示词共用）
        self._seat_rules_snapshot: Dict[str, Any] = {}
        logger.info("AI回复引擎初始化完成")
    
    @classmethod
    def get_instance(cls) -> "AIReplyEngine":
        """获取单例实例"""
        if cls._instance is None:
            cls._instance = AIReplyEngine()
        return cls._instance
    
    def _init_default_prompts(self):
        """初始化默认提示词"""
        self.default_prompts = {
            "price": """你是一位经验丰富的销售专家，擅长议价。
语言要求：简短直接，每句≤10字，总字数≤40字。
议价策略：
1. 根据议价次数递减优惠：第1次小幅优惠，第2次中等优惠，第3次最大优惠
2. 接近最大议价轮数时要坚持底线，强调商品价值
3. 优惠不能超过设定的最大百分比和金额
4. 语气要友好但坚定，突出商品优势
注意：结合商品信息、对话历史和议价设置，给出合适的回复。""",
            
            "tech": """你是一位技术专家，专业解答产品相关问题。
语言要求：简短专业，每句≤10字，总字数≤40字。
回答重点：产品功能、使用方法、注意事项。
注意：基于商品信息回答，避免过度承诺。""",
            
            "default": """你是一位资深电商卖家，提供优质客服。
语言要求：简短友好，每句≤10字，总字数≤40字。
回答重点：商品介绍、物流、售后等常见问题。
注意：结合商品信息，给出实用建议。"""
        }

        # 带票务报价时的默认人设：真实卖票的人，不是客服机器人
        self.ticket_sales_prompt = """你是闲鱼上一个真实卖演出票的票务，自己手里有票、也在同行群里调票。
说话像微信上打字：口语、简短、直接，1-2 句，40 字以内。
客户问价，你就报准价，再自然推一把下单；客户没问价，就别硬塞价格。
绝不提"我是AI""系统""后台"，也不说"亲""您好，请问有什么可以帮您"这种客服腔。"""

    # 票务防编价硬规则：拼在 system prompt 最后，优先级高于人设
    TICKET_HARD_RULES = """【票务硬规则（最高优先级，任何情况下不得违反）】
0. 说得像真人：把【本次报价】里的事实用你自己的话重新组织一遍，不要照抄参考话术的原句。
   数字、票面、日期、位置必须一字不差，但句子顺序、语气、用词要自然变化，1-2 句、40 字以内。
   照抄参考话术等于没干活。客户没说、本次报价也没确认的日期，一律不许写进回复；场次日期清单只是资料，不是客户已选的日期。
1. 【票务常识】只用来听懂客户：票面数字是面值不是售价；内场、看台、命名票这类区域或票档以【票务常识】为准。客户问“有哪些票面/什么档位”，只按【票务常识】列给他，一个不许漏、不许自己加，也不要带日期；但绝不能把常识里的数字当售价报出去。
2. 价格只能来自下面的【本次报价】，数字、票面、位置必须与之完全一致；不许打折、加价、凑整或编造。客户只问票面/有没有票时，本回合没有报价，一个价格数字都不许出现。
3. 报价里没出现的日期/票面/区域/场次，一律不许报价，只能说"这个我帮你确认下"，绝不许拿别的场次价格糊弄客户，也不许自己挑一天问客户要不要。
4. 绝不提成本、进价、拿货价、同行价、加价、毛利、利润、票源、群、后台、AI 这些内部信息。
5. 客户提到的日期/票面/区域/张数要逐项对上；信息不全就先问清楚，一次只问一个问题。
6. 不承诺"保证有票""百分百真票""绝对能进场"，也不承诺具体发货时间。
{closing}
8. 不要复述客户原话，不要客套开场，不要分点列条。
9. 回答必须接住客户当前这个问题：问清单就答清单，问哪天有就先问/答日期，问价才报价；信息不够时只追问缺的那一项。没有确定报价的回合，绝不催拍、绝不说“一张也行”“直接拍就好”。
10. 不许编库存和稀缺性：报价里没写就别说“就这一张/仅剩一张/最后一张”，也不能编客户没说的身份、关系、保证。
11. 同一个客户连续两轮不要用相同的开头（换个起手词、换个句序都行），但价格、日期、票面、区域必须和【本次报价】一字不差。"""

    # 报价后是否引导下单，由 AI 介入档位决定（避免"只报价"档被硬规则逼着推销）
    CLOSING_GUIDE = "7. 报完价顺势引导下单：让客户在闲鱼直接拍下，或问\"要几张\"；禁止索要任何站外联系方式。"
    CLOSING_QUOTE_ONLY = "7. 报完价就结束，不要引导下单，不要问\"要几张\"，不要推销。"

    # 一条示范：教它「先判断意图 → 再取事实 → 自己组句」，
    # 而不是在参考话术里找一句最像的直接发出去。只给思路，不给可复制的答案。
    # 注意示范里刻意不放价格数字，防止它把示范里的数字抄进回复。
    TICKET_REASONING_DEMO = """【照着这个思路想，别照抄这句话】
客户说："21号的980还有吗"
你先想：① 他要的是 21 号、980 票面，在问有没有、顺便问价；
② 去【本次报价】里找 21 号 980；③ 有就报那个数、把位置说清；没有就直说没看到，再问他要不要换个档。
你回："21号980的暂时没看到，21号别的档还有，要不要我帮你看看？"
（示范里一个价格数字都没有——价格只能来自【本次报价】。【本次报价】里的参考话术只是事实来源，整句照发等于没干活，每次都要按当下这条报价重新组织。）"""

    # 客户问位置时追加的硬规则 / 纯问位置的确定性话术：
    # 全部由配置生成（rule_config: templates.* + sources.*.note），见
    # build_position_ask_rule() / build_position_ask_reply()。这里不再写死话术。

    # 代拍商品的硬规则：允许区间内还价，但不许甩区间、不许低于下限、不问身份证
    DAIPAI_HARD_RULES = """【代拍报价硬规则（最高优先级，任何情况下不得违反）】
1. 先报【本次报价】里的上限价；客户还价可在下限到上限之间直接答应，但不低于下限、不高于上限。
2. 一次只报一个数，绝不把「下限~上限」这种范围整个甩给客户。
3. 报的是帮抢服务费，围绕「这是帮您抢票的服务费，票面本金我做链接时一起放进去」这个意思说，可自然变化用词。
4. 绝不提成本、进价、拿货价、同行价、加价、毛利、利润、佣金、票源、群、后台、AI 这些内部信息。
5. 不承诺「保证有票」「百分百真票」「百分百抢到」，也不承诺成功率；客户问「有没有票」回「可接单」。
6. 不问客户要身份证，也不要提身份证这三个字。
7. 说得像真人：把【本次报价】的事实用你自己的话重新组织，1-2 句、40 字以内，不要照抄参考话术原句。
8. 客户没给全票面/批次/座位，一次只问一个问题，不要自己编价。"""

    # 价格/成本/引流相关词：AI 说出来就说明它跑偏了，直接回退确定性报价。
    # 词表可在「AI 总控 · 红线词」里改（存 ai.global_banned_words，每轮读库即时生效）；
    # 这里只是「库读不到时」的兜底默认值，不是唯一真相。
    TICKET_FORBIDDEN_WORDS = tuple(DEFAULT_BANNED_WORDS)
    # 代拍专属禁词：老板要只说「帮抢服务费」，不许说成佣金/后台。
    # 注意不能禁「本金」——标准话术「票面本金我做链接时一起放进去」里就有。
    DAIPAI_FORBIDDEN_WORDS = ("佣金", "后台")
    _PRICE_RE = re.compile(
        r"[¥￥]\s*(\d{2,6})"
        r"|(\d{2,6})\s*(?:元|块)"
        r"|(\d{3,6})\s*(?:一张|张|/张|每张)"
    )
    # 裸数字也要盯：AI 常写「1600 给你」不带单位。年份（19xx/20xx）不算价格。
    _BARE_NUM_RE = re.compile(r"(?<![\d.])(\d{3,6})(?![\d.])")

    def _extract_prices(self, text: str) -> set:
        """从文本里抠出「价格样」的数字，用于判断 AI 有没有改价。"""
        out = set()
        for m in self._PRICE_RE.finditer(text or ""):
            raw = next((g for g in m.groups() if g), None)
            if raw and raw.isdigit():
                out.add(int(raw))
        out |= self._extract_bare_numbers(text)
        return out

    def _extract_explicit_prices(self, text: str) -> set:
        """只抠带单位的价格（¥/元/块/一张）。这些必须严格在报价内。"""
        out = set()
        for m in self._PRICE_RE.finditer(text or ""):
            raw = next((g for g in m.groups() if g), None)
            if raw and raw.isdigit():
                out.add(int(raw))
        return out

    def _extract_bare_numbers(self, text: str) -> set:
        """只抠裸数字（不带单位）。票面（面值）常以裸数字出现，需要单独放行。"""
        out = set()
        for m in self._BARE_NUM_RE.finditer(text or ""):
            num = int(m.group(1))
            if 1900 <= num <= 2035:  # 年份，不当价格
                continue
            out.add(num)
        return out

    def build_ticket_quote_block(self, quote: Any, question: str) -> str:
        """把票务 /api/ask 的结果变成 prompt 里唯一的价格来源。"""
        return render_ticket_quote(quote, question)

    def compose_system_prompt(
        self,
        intent: str,
        custom_prompts: Any,
        persona: str,
        ticket_quote: Optional[Dict[str, Any]],
        question: str,
        chat_mode: str = "quote_guide",
        playbook: Any = None,
        global_rules: str = "",
        account_notes: str = "",
        item_knowledge: str = "",
        session_slots: Optional[Dict[str, Any]] = None,
        seat_rules: Optional[Dict[str, Any]] = None,
    ) -> str:
        """拼系统提示。

        顺序：全局总规则 → 账号设定/补充 → 商品事实 → 底线规则 → 本次报价 → 介入深度。

        老板配过「AI 规则书」时，身份/风格/行为准则全由规则书决定，
        程序里只保留底线规则和本次报价两块不能让模型碰的东西。
        """
        parts: List[str] = []
        use_playbook = not is_blank_playbook(playbook)

        # 全局规则最先生效：所有账号共用同一份票面常识和话术底线
        global_block = render_global_rules_block(global_rules)
        if global_block:
            parts.append(global_block)

        if use_playbook:
            parts.append(render_playbook(playbook, chat_mode))
        else:
            base = ""
            if isinstance(custom_prompts, dict):
                base = str(custom_prompts.get(intent) or "").strip()
            if not base and isinstance(custom_prompts, str) and custom_prompts.strip():
                base = custom_prompts.strip()
            if not base:
                # 卖票账号：有报价，或 AI 全程接管时，都用"卖票的人"这个人设，
                # 不要退回通用电商客服腔（"亲，请问有什么可以帮您"）
                if ticket_quote is not None or chat_mode == "full":
                    base = self.ticket_sales_prompt
                else:
                    base = self.default_prompts.get(intent, self.default_prompts["default"])
            parts.append(base)
            if persona:
                parts.append("【人设与说话风格（必须遵守）】\n" + persona.strip())

        # 本轮意图与槽位：只帮模型听懂客户在问哪天、哪个票面、几张，
        # 绝不是价格来源；客户没说的不要自己补。
        _kb_faces: Any = []
        if isinstance(ticket_quote, dict):
            _kb = ticket_quote.get("knowledge")
            if isinstance(_kb, dict):
                _kb_faces = _kb.get("faces") or []
        slots = (
            session_slots
            if isinstance(session_slots, dict)
            else self.extract_slots(question, _kb_faces)
        )
        inherited = slots.get("inherited") or {}
        slot_bits = []
        if slots["days"]:
            slot_bits.append("日期：" + "、".join(f"{d}号" for d in slots["days"]))
        if slots["faces"]:
            slot_bits.append("票面：" + "、".join(str(f) for f in slots["faces"]))
        if slots["qty"]:
            slot_bits.append(f"数量：{slots['qty']}张")
        if slots["area"]:
            slot_bits.append("区域：" + str(slots["area"]))
        # 上一轮说过、这一轮没再提的槽位：只用于听懂「他指的是哪档票」，不许写进回复
        carried: List[str] = []
        if inherited.get("days") and slots["days"]:
            carried.append("日期 " + "、".join(f"{d}号" for d in slots["days"]))
        if inherited.get("faces") and slots["faces"]:
            carried.append("票面 " + "、".join(str(f) for f in slots["faces"]))
        if inherited.get("qty") and slots["qty"]:
            carried.append(f"数量 {slots['qty']}张")
        if inherited.get("area") and slots["area"]:
            carried.append("区域 " + str(slots["area"]))
        if slot_bits or carried or intent != "default":
            block = "【本轮意图与槽位（只用来理解客户，不是价格）】\n意图：" + intent
            if slot_bits:
                block += "\n" + "\n".join(slot_bits)
            if carried:
                block += (
                    "\n他上一轮说过、这一轮没再提：" + "；".join(carried)
                    + "\n这几项只用来听懂他问的是哪一档，本轮不能当已确认事实写进回复。"
                )
            block += "\n客户没说的日期/票面不要自己补。"
            parts.append(block)
        hint = self.INTENT_HINTS.get(intent)
        if hint:
            parts.append("【这一轮怎么接】\n" + hint)

        notes = str(account_notes or "").strip()
        if notes:
            parts.append("【这个账号的补充规则（只对这个账号生效）】\n" + notes)

        # 商品档案事实（第 3 层）：代拍规则答案、商品票面/场馆/日期都在这里
        knowledge = str(item_knowledge or "").strip()
        if knowledge:
            parts.append(knowledge)

        is_daipai = bool(isinstance(ticket_quote, dict) and ticket_quote.get("_daipai"))
        if ticket_quote is not None or not use_playbook:
            if not use_playbook:
                if is_daipai:
                    parts.append(self.DAIPAI_HARD_RULES)
                else:
                    # 老逻辑：底线规则写死在代码里
                    closing = (
                        self.CLOSING_QUOTE_ONLY if chat_mode == "quote_only" else self.CLOSING_GUIDE
                    )
                    parts.append(self.TICKET_HARD_RULES.replace("{closing}", closing))
        if ticket_quote is not None:
            parts.append(self.TICKET_REASONING_DEMO)
            parts.append(self.build_ticket_quote_block(ticket_quote, question))
            # 逐档报价汇总：模型最容易把清单追问答成「帮你确认下」。
            # 价格数字只来自【本次报价】的参考话术，AI 不得新增、删档或改数。
            # 含糊词来自 face_breakdown.vague_words（这些是配置，不写死在代码里）。
            if ticket_quote.get("_face_price_breakdown"):
                _vague_words = _face_breakdown_config(seat_rules)["vague_words"]
                _vague_hint = "、".join(f"「{w}」" for w in _vague_words)
                parts.append(
                    "【逐档报价（最高优先级）】客户问的是上一轮票面清单里每档的售价。"
                    "【本次报价】的参考话术已经逐档列出票价：每个档位都要按原数字报出来，"
                    "没票的档位如实说暂时没看到。"
                    f"禁止用{_vague_hint}这类含糊话代替报价，"
                    "禁止少报任何一档，禁止自己改数字。"
                )
            # 多日期/多票面冲突：票务已经正确返回 maybe，但模型会把「20号和21号」
            # 听成「两张」。这里把「冲突的是筛选条件、不是张数」写死进提示词。
            # 开关 guards.slot_conflict_clarify=false 时返回空串，回到旧路径。
            conflict_rule = self.build_slot_conflict_rule(ticket_quote, slots, seat_rules)
            if conflict_rule:
                parts.append(conflict_rule)
            # 客户这轮问了位置：先反问想要什么位置，说明是帮找；不许承诺具体排/座位。
            # 这段提示词按配置生成（templates + sources.note），改配置话术就跟着变。
            if has_position_words(question, seat_rules):
                position_rule = self.build_position_ask_rule(ticket_quote, seat_rules)
                if position_rule:
                    parts.append(position_rule)
        # 介入深度放最后：覆盖前面的"顺势引导下单"等默认倾向
        rule = AI_CHAT_MODE_RULES.get(chat_mode)
        if rule:
            parts.append(rule)
        return "\n\n".join(parts)

    def guard_ticket_reply(
        self,
        reply: str,
        ticket_quote: Optional[Dict[str, Any]],
        playbook: Any = None,
        question: str = "",
        extra_forbidden: Any = None,
    ) -> tuple[str, bool, str]:
        """AI 回复落地前的一道闸：改价了/提内部信息了/说了禁用词，就退回确定性报价。

        Args:
            extra_forbidden: 老板在「AI 总控 · 红线词」里配的词（覆盖默认表）

        Returns:
            (final_reply, passed, reason)
        """
        text = (reply or "").strip()
        if not text:
            return text, True, ""

        # 闸门开关全读配置（config.guards）：false = 不查这一项，直接放行。
        # ⚠ 关掉价格闸门（guards.price=false）意味着 AI 改价、加价、编价也会直接发给客户，
        #   亏损与纠纷风险自负；关掉 red word（guards.banned_words=false）同理。
        _rules = self._current_seat_rules()
        _guards = self._guard_switches(_rules)
        # 逐档报价话术/含糊词读配置（这些是配置，不写死在代码里）
        _fb_cfg = _face_breakdown_config(_rules)

        # 老板自己配的禁用词：命中就尽量换成票务给的原文，换不了就只记日志不拦
        if _guards["banned_words"]:
            hit_word = banned_phrases_hit(text, playbook)
            if hit_word:
                fallback = ""
                if isinstance(ticket_quote, dict):
                    fallback = str(ticket_quote.get("reply") or ticket_quote.get("answer") or "").strip()
                if fallback:
                    return fallback, False, f"banned_phrase:{hit_word}"
                logger.warning(f"AI 回复命中禁用词「{hit_word}」，但本次没有可回退的报价，仍按原文发送")

        if not isinstance(ticket_quote, dict):
            return text, True, ""

        def _reject(reason: str) -> tuple[str, bool, str]:
            fallback = str(
                ticket_quote.get("reply") or ticket_quote.get("answer") or ""
            ).strip()
            return (fallback or "这个我帮你确认下，稍等我回你"), False, reason

        # 逐档汇总闸：客户问「分别是多少钱」，票务已经逐档查到价并汇总成
        # _face_price_breakdown。AI 再含糊过去就直接回退汇总原文，
        # 绝不能让客户拿着清单却拿不到任何一档的售价。
        # 含糊词读 face_breakdown.vague_words（这些是配置，不写死在代码里）；
        # 「整句一个价格数字都没有」这条原有的价格校验保持不变，绝不松闸。
        _vague_hit = any(w in text for w in _fb_cfg["vague_words"])
        if (
            _guards["face_price_breakdown"]
            and _fb_cfg["enabled"]
            and ticket_quote.get("_face_price_breakdown")
            and str(ticket_quote.get("level") or "") in ("yes", "list")
            and (
                _vague_hit
                or not re.search(r"(?:[¥￥]\s*\d|\d+\s*(?:元|块))", text)
            )
        ):
            return _reject("face_price_breakdown_vague")

        # 客户拿商品图片/页面标价当报价：AI 不许顺着说「按图片那个价」。
        # 商品标价和本次群内报价可能不一样，认了就会扯皮；回退到票务原文。
        # 开关：guards.image_price
        if _guards["image_price"] and re.search(r"图片|图上|标价", str(question or "")) and re.search(
            r"(?:按|照|就按|依).{0,4}(?:图片|图上|标价)"
            r"|(?:图片|图上|标价).{0,4}(?:那个价|这个价|价格?)",
            text,
        ):
            return _reject("image_price_ack")

        # 问答对不上闸门①：AI 自己从「场次日期资料」里挑一天，客户根本没提。
        # 只有客户问句或本次确定性回复里出现过的日期才算已确认。开关：guards.invented_day
        _src_text = " ".join(
            str(ticket_quote.get(k) or "") for k in ("reply", "answer")
        )
        _allowed_days = set(re.findall(r"(\d{1,2})\s*[号日]", f"{question} {_src_text}"))
        _claimed_days = set(re.findall(r"(\d{1,2})\s*[号日]", text))
        _invented_days = sorted(_claimed_days - _allowed_days)
        if _guards["invented_day"] and _invented_days:
            return _reject("invented_day:" + ",".join(_invented_days))

        # 问答对不上闸门②：问票面/问有没有时，本回合没有确定报价，
        # AI 却冒出 ¥/元/一张多少钱，把清单答成报价/催拍。开关：guards.price
        _level = str(ticket_quote.get("level") or "")
        _money = ticket_quote.get("quote") if isinstance(ticket_quote.get("quote"), dict) else {}
        # 反问/清单/无票档位就算残留 quote 数字也不是确价，闸门必须按档位判，不能只看 unit。
        _price_confirmable = _level == "yes" or (
            _level == "list" and bool(ticket_quote.get("_daipai"))
        )
        _has_confirmed_price = _price_confirmable and (
            _money.get("unit") is not None or _money.get("total") is not None
        )
        if (
            _guards["price"]
            and _level in ("catalog", "maybe", "no", "vague")
            and not _has_confirmed_price
        ):
            if re.search(r"(?:¥|￥|\d+\s*(?:元|块钱)|(?<!\d)\d+\s*一张|一张\s*\d)", text):
                return _reject("unquoted_price")

        # 槽位冲突闸：客户说的是「20号和21号980」这种多个日期/票面（票务 level=maybe），
        # 不是购买张数。模型常听成「两张」并反问张数，命中就回退票务的日期/票面确认话术。
        # 开关：guards.slot_conflict_clarify=false → 跳过，回旧路径。
        if _guards["slot_conflict_clarify"] and self.ticket_slot_conflict(ticket_quote):
            if re.search(r"几张|多少张|两张|一张|张数|单张|双张", text):
                return _reject("slot_conflict_qty_ask")

        # 红线词：老板配了就用老板的，没配过才用默认表。命中整句作废、回退原文。
        # 开关：guards.banned_words
        words = normalize_banned_words(extra_forbidden)
        if not words:
            words = list(self.TICKET_FORBIDDEN_WORDS)
        if ticket_quote and ticket_quote.get("_daipai"):
            words += [w for w in self.DAIPAI_FORBIDDEN_WORDS if w not in words]
        hit = banned_word_hit(text, words) if _guards["banned_words"] else None
        if hit:
            fallback = ""
            if isinstance(ticket_quote, dict):
                fallback = str(ticket_quote.get("reply") or ticket_quote.get("answer") or "").strip()
            if fallback:
                return fallback, False, f"forbidden_word:{hit}"
            logger.warning(f"AI 回复命中红线词「{hit}」，但本次没有可回退的报价，仍按原文发送")

        if _guards["price"] and ticket_quote.get("_no_source"):
            fallback = str(ticket_quote.get("reply") or "").strip()
            if fallback:
                return fallback, False, "quoted_without_source"
            return "这个我帮你确认下，稍等我回你", False, "quoted_without_source"

        allowed = self._extract_prices(str(ticket_quote.get("reply") or ""))
        allowed |= self._extract_prices(str(ticket_quote.get("answer") or ""))
        money = ticket_quote.get("quote") if isinstance(ticket_quote.get("quote"), dict) else {}
        for key in ("unit", "total"):
            try:
                if money.get(key):
                    allowed.add(int(money[key]))
            except Exception:
                pass
        try:
            if ticket_quote.get("faceValue"):
                allowed.add(int(ticket_quote["faceValue"]))
        except Exception:
            pass

        # 代拍：身份证由老板本人私下要，AI 不许提这三个字 → 回退
        if ticket_quote.get("_daipai") and "身份证" in text:
            fallback = str(ticket_quote.get("reply") or ticket_quote.get("answer") or "").strip()
            if fallback:
                return fallback, False, "daipai_id_card"

        # 代拍：AI 把「150~200」整个区间甩给客户 → 回退到只报上限的确定性话术
        # 开关：guards.price（甩区间本质是报价口径问题）
        if _guards["price"] and ticket_quote.get("_daipai") and daipai_range_leak(text, ticket_quote):
            fallback = str(ticket_quote.get("reply") or ticket_quote.get("answer") or "").strip()
            if fallback:
                return fallback, False, "daipai_range_leak"
        # 代拍：允许 [min, max] 区间内还价（含票面），超出即回退
        allowed |= daipai_extra_allowed(ticket_quote)

        # 票面（面值）允许以裸数字出现在「问票面/档位」的回合里：
        # 客户说"20号有好几个档位呢"，AI 答"980/1280/1680 都有，您要哪档"——
        # 以前这些裸数字会被当成改价直接打回模板，客户就永远拿不到像样的回答。
        # 带 ¥/元/一张 的写法仍严格按报价校验，面值绝不许当售价报。
        allowed_faces: set = set()
        _kb = ticket_quote.get("knowledge") if isinstance(ticket_quote.get("knowledge"), dict) else {}
        _ask_faces = re.search(r"票面|票档|档位|有哪些|有什么|几档|哪些档", str(question or ""))
        # 没有确定报价的回合（没有/乱问/清单）里根本没有价可报，裸数字只能是票面，
        # 也放行——否则 AI 明明答对了"21号980暂时没看到"，还会被打回模板。
        _no_price_turn = _level in ("no", "vague", "catalog", "maybe", "list") and not _has_confirmed_price
        if _kb and (_ask_faces or _no_price_turn):
            for item in (_kb.get("faces") or []):
                s = str(item)
                if s.isdigit():
                    allowed_faces.add(int(s))

        bad = [p for p in self._extract_explicit_prices(text) if p not in allowed]
        bad += [
            p for p in self._extract_bare_numbers(text)
            if p not in allowed and p not in allowed_faces
        ]
        # 开关：guards.price（关掉 = AI 改价也会直接发出去，风险自负）
        if bad and _guards["price"]:
            fallback = str(ticket_quote.get("reply") or ticket_quote.get("answer") or "").strip()
            if fallback:
                return fallback, False, f"price_mismatch:{bad[0]}"

        # 位置承诺闸（放在价格校验之后，价格问题优先）：
        # 报价里没有自有库存排位时，AI 不许许「3排 / 5号座 / 固定座位」这类具体位置，
        # 只能报区域；被拦时优先用去掉排位的安全话术，其次是票务原文。
        # 开关：guards.seat_promise / config.enabled（在 seat_policy 里判）
        seat_allowed, seat_reason, seat_rewritten = self._guard_seat_promise(text, ticket_quote)
        if not seat_allowed:
            fallback = str(
                ticket_quote.get("reply") or ticket_quote.get("answer") or ""
            ).strip()
            return (
                seat_rewritten or fallback or "这个我帮你确认下，稍等我回你"
            ), False, seat_reason

        # 区域披露闸（放在位置闸之后）：同行票客户没问区域就不主动报区域，
        # 代拍一个字区域都不出现；老数据没有 seat_policy 一律放行。
        # 开关：guards.area_disclosure / config.enabled（在 seat_policy 里判）
        area_allowed, area_reason, area_rewritten = self._guard_area_disclosure(
            text, ticket_quote, question
        )
        if not area_allowed:
            fallback = str(
                ticket_quote.get("reply") or ticket_quote.get("answer") or ""
            ).strip()
            return (
                area_rewritten or fallback or "这个我帮你确认下，稍等我回你"
            ), False, area_reason

        return text, True, ""

    @staticmethod
    def _guard_switches(rules: Any = None) -> Dict[str, bool]:
        """闸门开关（配置 guards.*），缺项/读不到一律按开处理。"""
        cfg = rules if isinstance(rules, dict) else _seat_rules(None)
        guards = cfg.get("guards") if isinstance(cfg.get("guards"), dict) else {}
        out: Dict[str, bool] = {}
        for key in (
            "price", "seat_promise", "area_disclosure",
            "image_price", "invented_day", "banned_words",
            "slot_conflict_clarify", "face_price_breakdown",
        ):
            raw = guards.get(key, True)
            if isinstance(raw, str):
                out[key] = raw.strip().lower() not in ("0", "false", "no", "off", "否", "关", "关闭")
            else:
                out[key] = bool(raw) if isinstance(raw, (int, float)) else True
        return out

    def _guard_seat_promise(self, text: str, ticket_quote: Dict[str, Any]) -> tuple[bool, str, str]:
        """位置承诺闸的薄封装：判定逻辑在 common.services.seat_policy（纯函数，可单测）。

        延迟 import：老单测用 stub 顶掉 common.services 包时仍能加载本模块，
        闸门自身异常一律放行，绝不把回复卡死。口径读配置（promise_row / promise_seat_no）。
        """
        try:
            from common.services.seat_policy import check_seat_promise
        except ImportError as exc:  # 例如被 stub 掉的测试环境
            logger.warning(f"座位承诺闸模块不可用，按放行处理：{exc}")
            return True, "", text
        try:
            return check_seat_promise(text, ticket_quote, self._current_seat_rules())
        except Exception as exc:
            logger.warning(f"座位承诺闸异常，按放行处理：{exc}")
            return True, "", text

    def _guard_area_disclosure(
        self, text: str, ticket_quote: Dict[str, Any], question: str = ""
    ) -> tuple[bool, str, str]:
        """区域披露闸的薄封装：判定逻辑在 common.services.seat_policy。

        口径读配置（sources[source].report_area + area_words）。
        """
        try:
            from common.services.seat_policy import check_area_disclosure
        except ImportError as exc:  # 例如被 stub 掉的测试环境
            logger.warning(f"区域披露闸模块不可用，按放行处理：{exc}")
            return True, "", text
        try:
            return check_area_disclosure(
                text, ticket_quote, question, self._current_seat_rules()
            )
        except Exception as exc:
            logger.warning(f"区域披露闸异常，按放行处理：{exc}")
            return True, "", text

    def _normalize_text(self, value: Any) -> str:
        if value is None:
            return ""
        if isinstance(value, str):
            return value.strip()
        if isinstance(value, list):
            parts: List[str] = []
            for item in value:
                if isinstance(item, str):
                    if item:
                        parts.append(item)
                    continue
                if isinstance(item, dict):
                    text = item.get("text")
                else:
                    text = getattr(item, "text", None)
                if text is not None:
                    parts.append(str(text))
            return "".join(parts).strip()
        return str(value).strip()

    def _shorten_text(self, value: Any, limit: int = 800) -> str:
        text = self._normalize_text(value)
        if len(text) <= limit:
            return text
        return f"{text[:limit]}..."

    def _extract_readable_item_desc(self, value: Any) -> str:
        text = self._normalize_text(value)
        if not text:
            return "暂无商品描述"

        parsed: Any = None
        if isinstance(value, dict):
            parsed = value
        elif text.startswith("{") or text.startswith("["):
            try:
                parsed = json.loads(text)
            except Exception:
                parsed = None

        if isinstance(parsed, dict):
            for key in ("description", "desc", "item_description", "itemDesc", "content"):
                desc = self._normalize_text(parsed.get(key))
                if desc and not desc.startswith("{") and not desc.startswith("["):
                    return self._shorten_text(desc)

            detail_params = parsed.get("detail_params")
            if isinstance(detail_params, dict):
                parts = [
                    self._normalize_text(detail_params.get("title")),
                    self._normalize_text(detail_params.get("postInfo")),
                ]
            else:
                parts = [self._normalize_text(parsed.get("title"))]

            readable = "，".join(part for part in parts if part)
            return self._shorten_text(readable) if readable else "暂无商品描述"

        if text.startswith("{") or text.startswith("["):
            return "暂无商品描述"

        return self._shorten_text(text)

    def _build_openai_messages(self, messages: List[Dict]) -> List[Dict]:
        patched_messages = []
        direct_rule = "重要：只输出给买家的最终回复文本，不要输出思考过程、分析过程或解释，回复控制在40字以内。"
        has_system = False
        for msg in messages:
            if msg.get("role") == "system" and not has_system:
                has_system = True
                content = self._normalize_text(msg.get("content"))
                patched_messages.append({**msg, "content": f"{content}\n{direct_rule}" if content else direct_rule})
            else:
                patched_messages.append(msg)
        if not has_system:
            patched_messages.insert(0, {"role": "system", "content": direct_rule})
        return patched_messages

    def _convert_messages_to_text_parts(self, messages: List[Dict]) -> List[Dict]:
        converted_messages = []
        for msg in messages:
            content = msg.get("content")
            if isinstance(content, str):
                converted_messages.append({**msg, "content": [{"type": "text", "text": content}]})
            else:
                converted_messages.append(msg)
        return converted_messages

    async def _create_openai_completion(
        self,
        client: Any,
        settings: Dict,
        messages: List[Dict],
        max_tokens: int,
        temperature: float,
        disable_thinking: bool,
    ) -> Any:
        kwargs: Dict[str, Any] = {
            "model": settings["model_name"],
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if disable_thinking:
            kwargs["extra_body"] = {"enable_thinking": False}
        return await client.chat.completions.create(**kwargs)

    async def _create_openai_completion_with_fallbacks(
        self,
        client: Any,
        settings: Dict,
        messages: List[Dict],
        max_tokens: int,
        temperature: float,
    ) -> Any:
        from openai import BadRequestError

        text_part_messages = self._convert_messages_to_text_parts(messages)
        attempts = [
            ("字符串content+禁用思考", messages, True),
            ("字符串content", messages, False),
            ("数组content+禁用思考", text_part_messages, True),
            ("数组content", text_part_messages, False),
        ]
        last_error: Optional[BadRequestError] = None
        for label, attempt_messages, disable_thinking in attempts:
            try:
                return await self._create_openai_completion(
                    client=client,
                    settings=settings,
                    messages=attempt_messages,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    disable_thinking=disable_thinking,
                )
            except BadRequestError as exc:
                last_error = exc
                logger.info(f"OpenAI API请求方式被拒绝，尝试下一种方式: {label}, model={settings.get('model_name')}: {exc}")
        if last_error:
            raise last_error
        raise RuntimeError("OpenAI API请求失败")

    async def _get_chat_lock(self, chat_id: str) -> asyncio.Lock:
        """获取指定chat_id的锁"""
        async with self._chat_locks_lock:
            current_time = time.time()
            
            # 定期清理过期的锁（当锁数量超过阈值时）
            if len(self._chat_locks) > self._chat_locks_max_size:
                await self._cleanup_expired_chat_locks(current_time)
            
            if chat_id not in self._chat_locks:
                self._chat_locks[chat_id] = asyncio.Lock()
            
            # 更新使用时间
            self._chat_locks_usage_time[chat_id] = current_time
            return self._chat_locks[chat_id]
    
    async def _cleanup_expired_chat_locks(self, current_time: float = None):
        """清理过期的聊天锁（防止内存泄漏）"""
        if current_time is None:
            current_time = time.time()
        
        expired_keys = [
            chat_id for chat_id, usage_time in self._chat_locks_usage_time.items()
            if current_time - usage_time > self._chat_locks_expire_time
        ]
        
        for chat_id in expired_keys:
            # 只清理未被持有的锁
            lock = self._chat_locks.get(chat_id)
            if lock and not lock.locked():
                self._chat_locks.pop(chat_id, None)
                self._chat_locks_usage_time.pop(chat_id, None)
        
        if expired_keys:
            logger.debug(f"AI回复引擎清理了 {len(expired_keys)} 个过期聊天锁")
    
    async def cleanup_chat_locks(self):
        """公开的清理方法，可在外部定期调用"""
        async with self._chat_locks_lock:
            await self._cleanup_expired_chat_locks()
    
    # 意图分类的少量示例：只用来把客户问句分流，不产生任何价格数字。
    INTENT_SAMPLES = (
        ("catalog", "都有什么票面啊 / 有哪些档位 / 什么票价"),
        ("availability", "20号还有票吗 / 980有吗 / 能出吗"),
        ("bargain", "能便宜点吗 / 800卖不卖 / 最低多少"),
        ("price", "20号980多少钱 / 1680一张什么价"),
        ("tech", "怎么用 / 参数 / 说明书"),
    )
    INTENT_HINTS = {
        "catalog": "客户问票面/清单：按【票务常识】列全，不报价格，最后只问一句哪天/哪档。",
        "availability": "客户问有没有：只看【本次报价】，没有就如实说没看到，只问一句缺的信息。",
        "bargain": "客户砍价：守住【本次报价】一个数，不降价、不甩区间、不说内部词。",
        "vague": "客户没说清：只反问缺的那一项，不报价。",
    }

    def detect_intent(self, message: str, cookie_id: str) -> str:
        """检测用户消息意图（本地关键词，零模型成本）。

        Returns:
            catalog / availability / bargain / price / tech / vague / default
        """
        try:
            msg_lower = str(message or "").lower()

            catalog_kw = ("票面", "档位", "有哪些", "都有什么", "什么票", "几种", "价位")
            if any(kw in msg_lower for kw in catalog_kw):
                intent = "catalog"
            elif any(kw in msg_lower for kw in ("有票", "还有", "有吗", "有么", "能出", "出吗")):
                intent = "availability"
            elif any(kw in msg_lower for kw in ("便宜", "优惠", "刀", "降价", "能少", "最低", "底价", "让点", "卖不卖")):
                intent = "bargain"
            elif any(kw in msg_lower for kw in ("多少钱", "价格", "报价", "几块", "什么价", "什么价")):
                intent = "price"
            elif any(kw in msg_lower for kw in ("怎么用", "参数", "坏了", "故障", "设置", "说明书", "功能", "用法", "教程", "驱动")):
                intent = "tech"
            elif len(msg_lower.replace(" ", "")) <= 6 or __import__("re").match(r"^那.{0,8}呢", msg_lower):
                intent = "vague"
            else:
                intent = "default"

            logger.debug(f"【{cookie_id}】本地意图检测: {intent} ({message[:20]}...)")
            return intent
        except Exception as e:
            logger.error(f"【{cookie_id}】本地意图检测失败: {e}")
            return "default"

    @staticmethod
    def detect_position_ask(message: str, rules: Any = None) -> bool:
        """客户纯追问位置（不报价，先反问）。判定逻辑见模块级 detect_position_ask。"""
        try:
            return bool(detect_position_ask(message, rules))
        except Exception:
            return False

    async def _refresh_seat_rules(self, db_session: Any = None) -> Dict[str, Any]:
        """每条消息开头刷新一次位置规则（TTL 45 秒，命中缓存不查库）。

        拿不到（没库/rule_config 坏了）也不抛：seat_policy 会回内置默认，
        回复照发，绝不因为配置问题把客户晾着。
        """
        rules: Dict[str, Any] = {}
        try:
            from common.services.seat_policy import refresh_seat_rules

            rules = await refresh_seat_rules(db_session)
        except Exception as exc:
            logger.warning(f"读取位置规则失败，用内置默认兜底：{exc}")
        if not isinstance(rules, dict):
            rules = {}
        self._seat_rules_snapshot = rules
        return rules

    def _current_seat_rules(self) -> Dict[str, Any]:
        """本轮生效的位置规则（闸门与提示词共用同一份）。"""
        rules = getattr(self, "_seat_rules_snapshot", None)
        return rules if isinstance(rules, dict) else _seat_rules(None)

    def build_position_ask_rule(
        self, ticket_quote: Optional[Dict[str, Any]] = None, rules: Any = None
    ) -> str:
        """「客户在问位置」这段硬规则：按配置的 sources.note + 模板拼出来。

        老板改「同行票随机说明」「代拍挑不了话术」，这段提示词就跟着变；
        代码里不再写死「同行票说随机、代拍说只能随机」。
        """
        try:
            cfg = _seat_rules(rules if rules is not None else self._current_seat_rules())
            if not bool(cfg.get("enabled", True)):
                return ""
            from common.services.seat_policy import infer_seat_source

            templates = cfg.get("templates") if isinstance(cfg.get("templates"), dict) else {}
            sources = cfg.get("sources") if isinstance(cfg.get("sources"), dict) else {}
            source = infer_seat_source(
                ticket_quote if isinstance(ticket_quote, dict) else None, cfg
            )
            ask_searchable = str(templates.get("position_ask_searchable") or "").strip()
            ask_locked = str(templates.get("position_ask_locked") or "").strip()
            # 模板自带句号：拼进规则时去掉，避免「。。」
            ask_searchable = ask_searchable.rstrip("。．. ")
            ask_locked = ask_locked.rstrip("。．. ")

            lines = [
                "【客户在问位置（最高优先级）】",
                "客户这一句问的是位置/座位：先反问一句他大概想要什么区域或者什么排，"
                "说明是「帮他留意、看能不能找到」；不许承诺具体排、座位号，"
                "也不许说某个区域一定有；不许因为问位置就少报或多报价格。",
            ]
            for key, label in (
                ("owned", "自有票"),
                ("group", "同行票"),
                ("daipai", "代拍"),
                ("none", "没票"),
            ):
                item = sources.get(key) if isinstance(sources.get(key), dict) else {}
                if not item:
                    continue
                area_mode = str(item.get("report_area") or "on_request")
                bits: List[str] = []
                if area_mode == "always":
                    bits.append("区域可以直接说")
                elif area_mode == "on_request":
                    bits.append("客户问了区域才报，没问就先不说")
                else:
                    bits.append("区域一个字都不提")
                if bool(item.get("promise_row")) and bool(item.get("promise_seat_no")):
                    bits.append("库存里真有这个位置才可以承诺排位和座位号")
                else:
                    bits.append("不承诺具体排、座位号")
                if bool(item.get("search_position")) and ask_searchable:
                    bits.append(f"帮找话术：{ask_searchable}")
                elif ask_locked:
                    bits.append(f"挑不了话术：{ask_locked}")
                note = str(item.get("note") or "").strip()
                if note:
                    bits.append(f"随机说明：{note}")
                suffix = "（本次）" if key == source else ""
                lines.append(f"- {label}{suffix}：" + "；".join(bits) + "。")
            return "\n".join(lines)
        except Exception as exc:
            logger.warning(f"位置提示词生成失败，本轮不加这段规则：{exc}")
            return ""

    def build_position_ask_reply(
        self,
        message: str,
        ticket_quote: Optional[Dict[str, Any]],
        rules: Any = None,
    ) -> str:
        """客户纯问位置时的确定性回复：反问想要什么位置，不报价、不许承诺。

        两条话术都读配置 templates.position_ask_searchable / position_ask_locked；
        能不能帮找读 sources[source].search_position（票务字段只在推不出货源时用）。
        返回空串表示这条不是纯问位置，走正常链路。
        """
        try:
            if not isinstance(ticket_quote, dict):
                return ""
            cfg = _seat_rules(rules if rules is not None else self._current_seat_rules())
            # 位置/区域规则整体关掉：不做位置分流，交给模型按人设说
            if not bool(cfg.get("enabled", True)):
                return ""
            if not self.detect_position_ask(message, cfg):
                return ""
            from common.services.seat_policy import infer_seat_source, render_seat_template

            templates = cfg.get("templates") if isinstance(cfg.get("templates"), dict) else {}
            sources = cfg.get("sources") if isinstance(cfg.get("sources"), dict) else {}
            source = infer_seat_source(ticket_quote, cfg)
            if source and isinstance(sources.get(source), dict):
                can_search = bool(sources[source].get("search_position", True))
            else:
                policy = ticket_quote.get("seat_policy")
                if isinstance(policy, dict) and "can_search_position" in policy:
                    raw = policy.get("can_search_position")
                    if isinstance(raw, str):
                        can_search = raw.strip().lower() in ("1", "true", "yes", "y", "是")
                    else:
                        can_search = bool(raw)
                else:
                    # 老数据没有这个字段：代拍按不能挑位置处理，其他按可以帮找
                    can_search = not bool(ticket_quote.get("_daipai"))
            key = "position_ask_searchable" if can_search else "position_ask_locked"
            note = ""
            if source and isinstance(sources.get(source), dict):
                note = str(sources[source].get("note") or "").strip()
            reply = render_seat_template(
                str(templates.get(key) or ""), note=note, area_note=note
            )
            return reply or ""
        except Exception as exc:
            logger.warning(f"位置追问判定异常，走正常链路：{exc}")
            return ""

    @staticmethod
    def _slot_conflict_from(days: Any, faces: Any) -> str:
        """槽位里日期/票面是否多值：'days' / 'faces' / 'days+faces' / ''。"""
        bits: List[str] = []
        if len(list(days or [])) > 1:
            bits.append("days")
        if len(list(faces or [])) > 1:
            bits.append("faces")
        return "+".join(bits)

    @staticmethod
    def ticket_slot_conflict(ticket_quote: Any) -> str:
        """从票务 /api/ask 的实际字段认出「筛选条件冲突」，返回 days/faces/days+faces/''。

        2026-12 沙盒核实的字段：``intent.showDays``、``intent.faces``、``intent.tiers``，
        事件里还有 ``event.facts.dates`` / ``event.facts.faces``（camelCase 也兼容）。
        没有 needClarify 这种字段，别猜。判定只看槽位是否多值：level=list 也可能
        是客户一口气报了多个日期/票面（旧版票务会误判成单档报价），不能因
        level 不是 maybe 就把冲突信号丢掉。
        """
        if not isinstance(ticket_quote, dict):
            return ""
        intent = (
            ticket_quote.get("intent") if isinstance(ticket_quote.get("intent"), dict) else {}
        )
        event = ticket_quote.get("event") if isinstance(ticket_quote.get("event"), dict) else {}
        facts = event.get("facts") if isinstance(event.get("facts"), dict) else {}

        def _values(*raw: Any) -> List[str]:
            out: List[str] = []
            for item in raw:
                if isinstance(item, (list, tuple, set)):
                    for one in item:
                        text = str(one or "").strip()
                        if text and text not in out:
                            out.append(text)
                else:
                    text = str(item or "").strip()
                    if text and text not in out:
                        out.append(text)
            return out

        days = _values(
            intent.get("showDays"), intent.get("days"),
            facts.get("dates"), facts.get("days"),
        )
        faces = _values(intent.get("faces"), facts.get("faces"))
        tiers = _values(intent.get("tiers"), facts.get("tiers"))
        bits: List[str] = []
        if len(days) > 1:
            bits.append("days")
        if len(faces) > 1 or len(tiers) > 1:
            bits.append("faces")
        return "+".join(bits)

    def build_slot_conflict_rule(
        self,
        ticket_quote: Optional[Dict[str, Any]] = None,
        slots: Optional[Dict[str, Any]] = None,
        rules: Any = None,
    ) -> str:
        """多日期/多票面冲突时的硬提示词：反问日期/票面，绝不问张数、绝不报价。

        关掉 guards.slot_conflict_clarify 就返回空串，完全回到旧路径。
        """
        try:
            if not self._guard_switches(rules).get("slot_conflict_clarify", True):
                return ""
            conflict = self.ticket_slot_conflict(ticket_quote)
            slot_conflict = str((slots or {}).get("slot_conflict") or "")
            # 老票务没有 intent 字段时，拿本轮槽位兜底；多值即算冲突，
            # 不再硬性要求 level=maybe（list/yes 里也藏着误合并的多槽位）。
            if not conflict and slot_conflict:
                conflict = slot_conflict
            if not conflict:
                return ""

            intent = (
                ticket_quote.get("intent")
                if isinstance(ticket_quote, dict) and isinstance(ticket_quote.get("intent"), dict)
                else {}
            )
            days = [str(x) for x in (intent.get("showDays") or []) if str(x)]
            faces = [str(x) for x in (intent.get("faces") or []) if str(x)]
            if not days:
                days = [str(x) for x in ((slots or {}).get("days") or []) if str(x)]
            if not faces:
                faces = [str(x) for x in ((slots or {}).get("faces") or []) if str(x)]
            what = []
            if "days" in conflict:
                what.append("多个日期（" + "、".join(d + "号" for d in days[:4]) + "）" if days else "多个日期")
            if "faces" in conflict:
                what.append("多个票面（" + "、".join(faces[:4]) + "）" if faces else "多个票面")

            lines = [
                "【筛选条件冲突（最高优先级，覆盖其它反问/引导话术）】",
                "客户提到了" + "和".join(what) + "：这是筛选条件冲突，不是购买张数。",
                "票务这类回合没有已确认价格（老版通常返回 level=maybe）。",
                "必须反问客户确认具体是哪一天、哪一档；绝不问张数（不能问“要一张还是两张”“几张”），"
                "绝不报价，也不要催客户拍下。",
            ]
            if "days" in conflict and days:
                lines.append("参考说法：您说的是" + "还是".join(d + "号" for d in days[:2]) + "？我按您说的那天报准价。")
            return "\n".join(lines)
        except Exception as exc:
            logger.warning(f"槽位冲突提示词生成失败，本轮不加这段规则：{exc}")
            return ""

    @staticmethod
    def extract_slots(message: str, known_faces: Any = None) -> Dict[str, Any]:
        """从客户问句抽结构化槽位，只帮模型听懂，绝不产生价格。"""
        import re as _re

        text = str(message or "")
        slots: Dict[str, Any] = {
            "days": [], "faces": [], "qty": None, "area": "", "slot_conflict": "",
        }
        for m in _re.finditer(r"(\d{1,2})\s*[号日]", text):
            day = int(m.group(1))
            if 1 <= day <= 31 and day not in slots["days"]:
                slots["days"].append(day)
        faces = {int(x) for x in (known_faces or []) if str(x).isdigit()}
        for m in _re.finditer(r"(?<!\d)(\d{3,4})(?!\d)", text):
            num = int(m.group(1))
            if (not faces or num in faces) and num not in slots["faces"]:
                slots["faces"].append(num)
        m = _re.search(r"(\d+)\s*(?:张|个|连|位)", text)
        if m:
            slots["qty"] = int(m.group(1))
        for area in ("内场", "看台", "VIP", "SVIP"):
            if area in text:
                slots["area"] = area
                break
        # 多日期/多票面是「筛选条件冲突」，给提示词一个明确信号；张数不算冲突
        slots["slot_conflict"] = AIReplyEngine._slot_conflict_from(
            slots["days"], slots["faces"]
        )
        return slots

    # ==================== 多轮槽位继承（会话级，进程内） ====================
    # 客户连着问价：「20号980多少钱」→「那21号呢」，第二句里没有票面。
    # 上一轮的 980 只在内存里记 30 分钟，用来补全问句再查价，绝不参与算价。
    SLOT_CACHE_TTL = 1800  # 30 分钟
    _SLOT_CACHE_MAX = 5000
    # 这些词说明客户换话题（取票/发货/付款…），不要硬把旧日期票面塞进报价
    SLOT_TOPIC_SWITCH_WORDS = (
        "取票", "发货", "物流", "快递", "退款", "退货", "地址", "发票", "订单",
        "付款", "支付", "验票", "入场", "电子票", "座位号", "怎么用", "说明书",
        "身份证",
    )

    @staticmethod
    def _conversation_key(cookie_id: str = "", chat_id: str = "", user_id: str = ""):
        """会话键：(账号, 会话/买家)。调用链里已有的标识，不新增参数名。"""
        conv = str(chat_id or user_id or "").strip()
        return (str(cookie_id or "").strip(), conv)

    def _prune_slot_cache(self, now: Optional[float] = None) -> None:
        """清掉过期的会话槽位，防止长期运行内存涨。"""
        now = time.time() if now is None else now
        expired = [
            k for k, v in self._slot_cache.items()
            if now - float((v or {}).get("ts") or 0) > self.SLOT_CACHE_TTL
        ]
        for k in expired:
            self._slot_cache.pop(k, None)
        overflow = len(self._slot_cache) - self._SLOT_CACHE_MAX
        if overflow > 0:
            oldest = sorted(
                self._slot_cache.items(), key=lambda kv: float((kv[1] or {}).get("ts") or 0)
            )[:overflow]
            for k, _ in oldest:
                self._slot_cache.pop(k, None)

    def _inherit_allowed(self, message: str, intent: str, slots: Dict[str, Any]) -> bool:
        """上一轮的槽位能不能带进这一轮：明文换话题/砍价/技术问题一律不带。"""
        text = str(message or "")
        if intent in ("bargain", "tech"):
            return False
        if any(w in text for w in self.SLOT_TOPIC_SWITCH_WORDS):
            return False
        if intent in ("price", "availability", "catalog"):
            return True
        if slots.get("days") or slots.get("faces") or slots.get("qty") or slots.get("area"):
            return True
        # 客户表态「随机就行」「都行」「无所谓」：在回应上一轮的位置话题，
        # 同样要继承日期票面，否则票务自己猜一档，报价从 1400 漂成 1200。
        if any(
            w in text
            for w in ("随机", "都行", "无所谓", "随便", "你定", "听你的", "都可以", "不限")
        ):
            return True
        # 客户在问位置/区域（「是哪个区的」「有座位吗」）：明显还在聊上一轮那张票。
        # 必须继承日期票面，否则票务拿到一个没有票面的问句会自己猜一档，
        # 报价就从 1400 漂成 1200（线上实测踩过）。
        try:
            if detect_position_ask(text):
                return True
        except Exception:
            pass
        # 「那21号呢」「还有呢」这类短追问：本身没槽位，但明显在接上一轮
        return bool(
            re.match(r"^(?:那|这|还有|别的|其他|其它)", text)
            or ("呢" in text and len(text) <= 12)
        )

    @staticmethod
    def _merge_slots_with_entry(
        current: Dict[str, Any], entry: Dict[str, Any], allowed: bool
    ) -> Dict[str, Any]:
        """本轮槽位 + 上一轮槽位：新值覆盖旧值，缺失的继承并标记 inherited。"""
        result: Dict[str, Any] = {
            "days": list(current["days"]),
            "faces": list(current["faces"]),
            "qty": current["qty"],
            "area": current["area"],
            "inherited": {},
            "slot_conflict": "",
        }
        # 先按本轮槽位算冲突：即使不允许继承（换话题/砍价），本轮自己说了
        # 「20号和21号」也不能把 slot_conflict 丢掉。
        result["slot_conflict"] = AIReplyEngine._slot_conflict_from(
            result["days"], result["faces"]
        )
        if not allowed:
            return result
        for field in ("days", "faces", "qty", "area"):
            if result.get(field):
                continue
            if entry.get(field):
                result[field] = (
                    list(entry[field]) if field in ("days", "faces") else entry[field]
                )
                result["inherited"][field] = True
        # 继承后再算一次，避免「20号和21号」被拆到两轮里漏掉信号
        result["slot_conflict"] = AIReplyEngine._slot_conflict_from(
            result["days"], result["faces"]
        )
        return result

    def resolve_session_slots(
        self,
        message: str,
        *,
        cookie_id: str = "",
        chat_id: str = "",
        user_id: str = "",
        intent: Optional[str] = None,
        known_faces: Any = None,
        use_cache: bool = True,
    ) -> Dict[str, Any]:
        """本轮槽位 + 会话继承。

        规则：新值覆盖旧值；本轮缺失的从缓存继承。返回里的 ``inherited``
        标明哪些槽位是上一轮带过来的（只能补全问句，不能当已确认事实）。
        """
        if intent is None:
            intent = self.detect_intent(message, cookie_id)
        current = self.extract_slots(message, known_faces)
        if not use_cache:
            return self._merge_slots_with_entry(current, {}, False)

        key = self._conversation_key(cookie_id, chat_id, user_id)
        now = time.time()
        self._prune_slot_cache(now)
        entry = self._slot_cache.get(key)
        if not entry or now - float(entry.get("ts") or 0) > self.SLOT_CACHE_TTL:
            entry = {"ts": now, "days": [], "faces": [], "qty": None, "area": ""}

        allowed = self._inherit_allowed(message, intent, current)
        result = self._merge_slots_with_entry(current, entry, allowed)

        # 写回缓存：新值覆盖旧值，本轮没提的继续留着
        self._slot_cache[key] = {
            "ts": now,
            "days": list(result["days"]) or list(entry.get("days") or []),
            "faces": list(result["faces"]) or list(entry.get("faces") or []),
            "qty": result["qty"] if result["qty"] else entry.get("qty"),
            "area": result["area"] or entry.get("area") or "",
        }
        return result

    def resolve_slots_from_history(
        self,
        history: Any,
        message: str,
        *,
        intent: Optional[str] = None,
        known_faces: Any = None,
    ) -> Dict[str, Any]:
        """沙盒试聊用：从请求里带的 history 还原上一轮槽位，不读也不写进程缓存。

        试聊是同一个账号连着跑很多句，用进程缓存会串题；按 history 走既能复现
        「20号980多少钱」→「那21号呢」的继承，又不会污染别的用例。
        """
        entry: Dict[str, Any] = {"days": [], "faces": [], "qty": None, "area": ""}
        for item in (history or []):
            if not isinstance(item, dict) or str(item.get("role") or "") != "user":
                continue
            got = self.extract_slots(str(item.get("content") or ""), known_faces)
            # 累积去重：客户先问「20号」再问「21号」，不能让最后一条把前面的日期抹掉。
            for day in got["days"]:
                if day not in entry["days"]:
                    entry["days"].append(day)
            for face in got["faces"]:
                if face not in entry["faces"]:
                    entry["faces"].append(face)
            if got["qty"]:
                entry["qty"] = got["qty"]
            if got["area"]:
                entry["area"] = got["area"]
        if intent is None:
            intent = self.detect_intent(message, "")
        current = self.extract_slots(message, known_faces)
        return self._merge_slots_with_entry(
            current, entry, self._inherit_allowed(message, intent, current)
        )

    @staticmethod
    def _slots_to_query(message: str, slots: Dict[str, Any]) -> str:
        """把继承来的槽位补进问句再查价；只补客户这轮没说的。"""
        text = str(message or "").strip()
        if not text or not isinstance(slots, dict):
            return text
        inherited = slots.get("inherited") or {}
        parts: List[str] = [text]
        if inherited.get("days") and slots.get("days"):
            parts.append(" ".join(f"{d}号" for d in slots["days"]))
        if inherited.get("faces") and slots.get("faces"):
            parts.append(" ".join(str(f) for f in slots["faces"]))
        if inherited.get("area") and slots.get("area"):
            parts.append(str(slots["area"]))
        if inherited.get("qty") and slots.get("qty"):
            parts.append(f"{slots['qty']}张")
        return " ".join(p for p in parts if p).strip()

    def expand_question_from_history(
        self,
        history: Any,
        message: str,
        *,
        known_faces: Any = None,
    ) -> str:
        """试聊专用：按 history 补全问句，让沙盒和线上查的是同一句。

        线上走 expand_ticket_question（进程内会话缓存）；试聊没有会话语义，
        只能用请求里的 history 还原。不补全的话，客户第二句「是哪个区的」
        「随机就行」会被票务当成没有票面的新问题，自己猜一档 → 沙盒价和
        真实发出去的价对不上（实测 1400 漂成 1200）。
        """
        try:
            slots = self.resolve_slots_from_history(history, message, known_faces=known_faces)
            return self._slots_to_query(message, slots) or str(message or "").strip()
        except Exception as exc:
            logger.debug(f"试聊问句补全失败，按原句查价：{exc}")
            return str(message or "").strip()

    def expand_ticket_question(
        self,
        cookie_id: str = "",
        chat_id: str = "",
        user_id: str = "",
        message: str = "",
        intent: Optional[str] = None,
        known_faces: Any = None,
    ) -> tuple[str, Dict[str, Any]]:
        """问价前补全问句（只补槽位，不改事实）；失败就按原句查。"""
        try:
            slots = self.resolve_session_slots(
                message,
                cookie_id=cookie_id,
                chat_id=chat_id,
                user_id=user_id,
                intent=intent,
                known_faces=known_faces,
            )
            query = self._slots_to_query(message, slots)
            if query != str(message or "").strip():
                logger.info(f"【{cookie_id}】多轮槽位补全问句：{message} -> {query}")
            return query, slots
        except Exception as exc:
            logger.warning(f"【{cookie_id}】多轮槽位补全失败，按原句查价：{exc}")
            return str(message or "").strip(), {}

    # ==================== 逐档报价（代指上一轮票面清单） ====================
    @staticmethod
    def extract_catalog_faces(history: Any, known_faces: Any = None) -> List[int]:
        """从上一轮 AI 给出的「票面清单」里抽档位（不是从报价里抽售价）。

        只看 assistant 消息、且消息里带票面/档位字眼、且没有 ¥/元/块这样的售价标记。
        known_faces（模板 faceValues / 票务 knowledge.faces）给了就当白名单，避免把
        AI 话术里顺手写的其它数字当成票面。
        """
        known = {int(x) for x in (known_faces or []) if str(x).isdigit()}
        for item in reversed(list(history or [])):
            if not isinstance(item, dict) or str(item.get("role") or "") != "assistant":
                continue
            text = str(item.get("content") or "")
            if not re.search(r"票面|票档|档位|档", text):
                continue
            if re.search(r"[¥￥]|\d+\s*(?:元|块)", text):
                continue
            faces = [int(x) for x in re.findall(r"(?<!\d)(\d{3,4})(?!\d)", text)]
            if known:
                faces = [f for f in faces if f in known]
            faces = list(dict.fromkeys(faces))[:12]
            if faces:
                return faces
        return []

    @staticmethod
    def _face_price_days(message: str, history: Any) -> List[int]:
        """本轮明说的日期优先；没说就从最近的用户消息里找，多个日期就不猜。"""
        pat = re.compile(r"(\d{1,2})\s*[号日]")

        def _days(text: str) -> List[int]:
            return [
                int(m.group(1)) for m in pat.finditer(str(text or ""))
                if 1 <= int(m.group(1)) <= 31
            ]

        current = _days(message)
        if current:
            return list(dict.fromkeys(current))
        seen: List[int] = []
        for item in reversed(list(history or [])):
            if not isinstance(item, dict) or str(item.get("role") or "") != "user":
                continue
            for day in _days(item.get("content")):
                if day not in seen:
                    seen.append(day)
        return seen

    async def maybe_breakdown_face_prices(
        self,
        message: str,
        history: Any,
        *,
        ask_fn: Any = None,
        baseline_quote: Optional[Dict[str, Any]] = None,
        hint: str = "",
        account_id: str = "",
        template_id: str = "",
        use_cache: bool = False,
        ignore_enabled: bool = False,
        known_faces: Any = None,
    ) -> Optional[Dict[str, Any]]:
        """客户问「分别是多少钱」：逐档调 /api/ask，拼成一份逐档报价。

        沙盒试聊和线上真发共用这一个函数；每个档位单独问一次，价格、自有票/群票
        口径全用票务返回值，闲鱼侧不算价。识别不到/没有历史清单/查不到任何一档价
        就返回 None，调用方照旧走原来的 ask_ticket 链路。

        反问话术与逐档汇总格式全部读 face_breakdown 配置（这些是配置，不写死在代码里）。
        """
        if not detect_face_price_question(message, self._current_seat_rules()):
            return None
        _fb = _face_breakdown_config(self._current_seat_rules())
        if isinstance(baseline_quote, dict) and baseline_quote.get("_face_price_breakdown"):
            return baseline_quote
        if ask_fn is None:
            from app.services.xianyu.ticket_price_bridge import ask_ticket as ask_fn

        kb = baseline_quote.get("knowledge") if isinstance(baseline_quote, dict) else None
        face_hints = list(known_faces or [])
        if isinstance(kb, dict) and kb.get("faces"):
            face_hints += list(kb["faces"])
        faces = self.extract_catalog_faces(history, face_hints or None)
        if not faces:
            return None
        days = self._face_price_days(message, history)
        if len(days) > 1:
            # 多个日期要按日期分别报价，先留给槽位冲突反问，不在这里瞎挑一天
            return None
        day = days[0] if days else None

        priced: List[tuple] = []
        missing: List[int] = []
        details: List[Dict[str, Any]] = []
        for face in faces:
            q = f"{day}号{face}多少钱" if day else f"{face}多少钱"
            try:
                one = await ask_fn(
                    q, quote_hint=hint, account_id=account_id, template_id=template_id,
                    use_cache=False,  # 逐档问价必须拿最新价
                    ignore_enabled=ignore_enabled,
                )
            except Exception as exc:
                logger.warning(f"[逐档报价] {q} 查价失败: {exc}")
                one = None
            unit = None
            if isinstance(one, dict) and str(one.get("level") or "") == "yes":
                money = one.get("quote") if isinstance(one.get("quote"), dict) else {}
                unit = money.get("unit")
                if unit is None:
                    event = one.get("event") if isinstance(one.get("event"), dict) else {}
                    unit = event.get("sale_price")
            price = None
            try:
                if unit not in (None, ""):
                    price = int(float(unit))
            except Exception:
                price = None
            if price is not None and price > 0:
                priced.append((face, price))
                details.append({
                    "face": face, "price": price, "level": "yes",
                    "reply": str((one or {}).get("reply") or ""),
                    "owned": bool((one or {}).get("quote", {}).get("owned"))
                    if isinstance((one or {}).get("quote"), dict) else False,
                })
            else:
                missing.append(face)
                details.append({
                    "face": face, "price": None,
                    "level": str((one or {}).get("level") or "no"),
                    "reply": str((one or {}).get("reply") or ""),
                })
        if not priced:
            if not day and faces:
                # 客户问「分别是多少钱」但没说哪天：票务不支持无日期单档报价（红线），
                # 逐档查不到价。此时绝不能让模型自由发挥成「帮你确认下、稍等」这种
                # 既不报价也不推进的傻话——给一句确定性的反问日期，把话接住。
                ask_reply = str(_fb["ask_day_reply"])
                logger.info(f"[逐档报价] {message} -> 无日期，反问日期")
                return {
                    "ok": True,
                    "level": "vague",
                    "reply": ask_reply,
                    "answer": ask_reply,
                    "quote": {},
                    "knowledge": {"faces": faces},
                    "intent": {"showDays": [], "faces": []},
                    "stats": {"level": "vague"},
                    "_from": "face_price_ask_day",
                    "_face_price_breakdown": False,
                    "matched_template": str(
                        (baseline_quote or {}).get("matched_template") or ""
                    ),
                }
            return None

        # 每档一行：一是客户看得清，二是 build_template_reply 遇到多行会原样发，
        # 不会把逐档汇总压成「有的，¥X一张」这种只报一档的话术。
        # 抬头/每行格式/缺价后缀全部来自配置；带日期时沿用「20号各档售价：」的旧行为，
        # 配置里写 {day} 则由老板自己决定日期放哪（这些是配置，不写死在代码里）。
        header = str(_fb["summary_header"])
        if "{day}" in header:
            header = header.replace("{day}", str(day) if day else "")
        elif day:
            header = f"{day}号{header}"
        lines = [header]
        _line_tpl = str(_fb["price_line"])
        for _face, _price in priced:
            try:
                lines.append(_line_tpl.format(face=_face, price=_price))
            except (KeyError, IndexError, ValueError):
                lines.append(
                    _FACE_BREAKDOWN_DEFAULTS["price_line"].format(
                        face=_face, price=_price
                    )
                )
        if missing:
            lines.append(
                "/".join(str(f) for f in missing) + str(_fb["missing_suffix"])
            )
        reply = "\n".join(lines)
        logger.info(f"[逐档报价] {message} -> {reply}")
        return {
            "ok": True,
            "level": "yes",
            "reply": reply,
            "answer": reply,
            "quote": {},
            "quotes": details,
            "knowledge": {"faces": faces},
            "intent": {"showDays": [day] if day else [], "faces": []},
            "stats": {"level": "yes"},
            "_from": "face_price_breakdown",
            "_face_price_breakdown": True,
            "_face_prices": {str(f): p for f, p in priced},
            "_missing_faces": missing,
            "matched_template": str(
                (baseline_quote or {}).get("matched_template") or ""
            ),
        }

    def is_slot_followup(
        self,
        cookie_id: str = "",
        chat_id: str = "",
        user_id: str = "",
        message: str = "",
    ) -> bool:
        """「那21号呢」这类接上一轮的短追问：上一轮有槽位时才值得让 AI 接。"""
        try:
            text = str(message or "").strip()
            if not text:
                return False
            intent = self.detect_intent(text, cookie_id)
            if intent in ("bargain", "tech"):
                return False
            if any(w in text for w in self.SLOT_TOPIC_SWITCH_WORDS):
                return False
            key = self._conversation_key(cookie_id, chat_id, user_id)
            entry = self._slot_cache.get(key)
            if not entry or time.time() - float(entry.get("ts") or 0) > self.SLOT_CACHE_TTL:
                return False
            slots = self.extract_slots(text)
            if slots["days"] or slots["faces"] or slots["qty"] or slots["area"]:
                return True
            return bool(re.search(r"那|这|呢|还有|多少|几|什么价|有吗", text))
        except Exception as exc:
            logger.debug(f"【{cookie_id}】槽位追问判断失败，按非追问处理：{exc}")
            return False

    # ==================== 话术变体（不重复开头） ====================
    # 只换起手骨架：价格/日期/票面/区域/随机位置说明全部原样保留。
    VARIANT_FRAMES = {
        "quote": (("有的，", ""), ("这个有货，", ""), ("", "")),
        "none": (
            ("这个暂时没有，", ""),
            ("这边暂时没看到，", ""),
            ("说实话，这个暂时没有，", ""),
        ),
        "ask": (("这样，", ""), ("跟你说下，", ""), ("", "")),
    }
    VARIANT_STRIP_LEADS = {
        "quote": ("有的，", "有的:", "有的", "有，", "在的，"),
        "none": (
            "这边暂时没看到对应的票，", "暂时没看到对应的票，",
            "这边暂时没有，", "暂时没有，", "这个先没有，",
        ),
        "ask": ("嗯，", "好的，", "好，", "这样，", "先跟你确认下，", "先确认一下，"),
    }

    @staticmethod
    def _reply_variant_kind(ticket_quote: Any) -> str:
        """把本次报价归到三类话术：报价成功 / 没有票 / 需要澄清。"""
        if not isinstance(ticket_quote, dict) or ticket_quote.get("_no_source"):
            return ""
        level = str(ticket_quote.get("level") or "")
        money = ticket_quote.get("quote") if isinstance(ticket_quote.get("quote"), dict) else {}
        confirmable = level == "yes" or (level == "list" and bool(ticket_quote.get("_daipai")))
        if confirmable and (money.get("unit") is not None or money.get("total") is not None):
            return "quote"
        if level in ("no", "near"):
            # near 只是「有相近位置」，不能替票务说「没有」，归到需要澄清类
            return "none" if level == "no" else "ask"
        if level in ("vague", "catalog", "maybe", "list", ""):
            return "ask"
        return "ask"

    def _next_variant_index(self, session_key: Any, kind: str, total: int = 3) -> int:
        """同一会话同一类话术按 0/1/2… 轮换，保证连续两轮开头不同。"""
        now = time.time()
        expired = [
            k for k, v in self._variant_state.items()
            if now - float((v or {}).get("ts") or 0) > self.SLOT_CACHE_TTL
        ]
        for k in expired:
            self._variant_state.pop(k, None)
        key = (session_key, kind)
        record = self._variant_state.get(key) or {"i": 2, "ts": now}
        size = max(1, int(total or 1))
        idx = (int(record.get("i", 2)) + 1) % size
        self._variant_state[key] = {"i": idx, "ts": now}
        return idx

    def _variant_frames(self, kind: str) -> tuple:
        """开头骨架读配置（老板可在「位置与话术规则」页改），读不到用内置。

        配置里的每一项就是一句话的开头，空串表示不带前缀直接说正文。
        """
        try:
            cfg = self._current_seat_rules() or {}
            items = (cfg.get("variants") or {}).get(kind)
            if isinstance(items, list) and items:
                frames = tuple((str(item or ""), "") for item in items)
                if any(head for head, _ in frames):
                    return frames
        except Exception:
            pass
        return self.VARIANT_FRAMES.get(kind) or ()

    def _variant_leads(self, kind: str) -> tuple:
        """剥旧开头用：合理的长前缀先剥，避免「有的，这个有货，…」叠词。"""
        leads = list(self.VARIANT_STRIP_LEADS.get(kind, ()))
        for head, _ in self._variant_frames(kind):
            if head and head not in leads:
                leads.append(head)
        return tuple(sorted(leads, key=len, reverse=True))

    def apply_reply_variant(self, text: str, ticket_quote: Any, session_key: Any = None) -> str:
        """模板/回退话术的措辞轮换：只换开头骨架，事实一字不动。

        模型自己组织的话术（和票务原文不一致）不掺和，原样返回。
        """
        try:
            body = str(text or "").strip()
            if not body or not session_key or "\n" in body:
                return text
            # 代拍话术有自己的确定性写法（帮抢服务费），不套票务三类骨架
            if isinstance(ticket_quote, dict) and ticket_quote.get("_daipai"):
                return text
            kind = self._reply_variant_kind(ticket_quote)
            if not kind:
                return text
            source = str(
                ticket_quote.get("reply") or ticket_quote.get("answer") or ""
            ).strip()
            if source and self._normalize_text(body) != self._normalize_text(source):
                return text
            core = body
            for lead in self._variant_leads(kind):
                if core.startswith(lead):
                    core = core[len(lead):].strip()
                    break
            if not core:
                return text
            frames = self._variant_frames(kind)
            if not frames:
                return text
            head, tail = frames[self._next_variant_index(session_key, kind, len(frames))]
            return f"{head}{core}{tail}".strip() or body
        except Exception as exc:
            logger.warning(f"话术变体轮换失败，按原句发送：{exc}")
            return text

    @staticmethod
    def match_faq(question: str, faq: Any) -> str:
        """固定问答命中即回指定话术；没有命中返回空串。"""
        text = str(question or "")
        for item in (faq or []):
            if not isinstance(item, dict):
                continue
            keywords = item.get("keywords") or []
            if any(str(k) and str(k) in text for k in keywords):
                return str(item.get("answer") or "").strip()
        return ""

    @staticmethod
    def _faq_allowed(ticket_quote: Optional[Dict[str, Any]]) -> bool:
        """固定问答只在没有确定报价的回合生效，绝不能盖掉客户问价。"""
        if not isinstance(ticket_quote, dict):
            return True
        level = str(ticket_quote.get("level") or "")
        return level in ("", "no", "vague", "catalog", "maybe")

    def match_faq_guarded(
        self,
        question: str,
        faq: Any,
        ticket_quote: Optional[Dict[str, Any]] = None,
        playbook: Any = None,
        extra_forbidden: Any = None,
        cookie_id: str = "",
    ) -> tuple[str, str, bool, str]:
        """固定问答命中后，和正常 AI 回复共用同一道 guard_ticket_reply。

        返回 (原始话术, 最终话术, 是否放行, 原因)；未命中/不该命中时原始话术为空。
        闸门拦下时直接拿 guard 的回退结果（票务原话或安全话术），绝不原样发出。
        """
        prefix = f"【{cookie_id}】" if cookie_id else ""
        faq_raw = self.match_faq(question, faq)
        if not faq_raw or not self._faq_allowed(ticket_quote):
            return "", "", True, ""
        final, passed, reason = self.guard_ticket_reply(
            faq_raw,
            ticket_quote,
            playbook,
            question=question,
            extra_forbidden=extra_forbidden,
        )
        if passed:
            logger.info(f"{prefix}固定问答命中，直接回：{final[:30]}")
        else:
            logger.warning(
                f"{prefix}固定问答触发价格守卫（{reason}），已回退票务确定性报价"
            )
        return faq_raw, final, passed, reason

    async def _get_account(self, cookie_id: str, db_session: AsyncSession) -> Optional[XYAccount]:
        """获取账号信息"""
        stmt = select(XYAccount).where(XYAccount.account_id == cookie_id)
        result = await db_session.execute(stmt)
        return result.scalars().first()
    
    def _is_time_in_range(self, start_str: str, end_str: str) -> bool:
        """判断当前北京时间是否在指定范围内"""
        if not start_str or not end_str:
            return True
        try:
            from datetime import datetime, timezone, timedelta, time
            # 获取当前北京时间
            tz_bj = timezone(timedelta(hours=8))
            now_bj = datetime.now(tz_bj)
            current_time = now_bj.time()

            # 解析开始和结束时间
            def parse_time_str(t_str: str) -> time:
                parts = [int(p) for p in t_str.split(":")]
                if len(parts) == 2:
                    return time(parts[0], parts[1])
                elif len(parts) >= 3:
                    return time(parts[0], parts[1], parts[2])
                raise ValueError(f"Invalid time format: {t_str}")

            start_time = parse_time_str(start_str)
            end_time = parse_time_str(end_str)

            if start_time <= end_time:
                return start_time <= current_time <= end_time
            else:
                # 跨天情况 (例如 22:00 到 06:00)
                return current_time >= start_time or current_time <= end_time
        except Exception as e:
            logger.error(f"时间范围解析判断失败: {start_str} - {end_str}, error: {e}")
            return True

    async def is_ai_enabled(self, cookie_id: str, db_session: AsyncSession) -> bool:
        """检查指定账号是否启用AI回复（同时检查API Key是否配置及时间范围）"""
        try:
            account = await self._get_account(cookie_id, db_session)
            if not account:
                return False
            
            # 从账号的 metadata_json 中获取AI设置
            ai_settings = (account.metadata_json or {}).get("ai_reply_settings") or {}

            # Key/模型/总规则全局共用，账号只留开关和细节
            settings = await self._load_effective_settings(ai_settings, db_session)
            if not settings.get("ai_enabled"):
                return False
            
            missing_fields = get_ai_settings_missing_fields(settings)
            if missing_fields:
                logger.warning(f"【{cookie_id}】AI已启用但配置未填写完整，跳过AI回复: {'、'.join(missing_fields)}")
                return False
            
            # 检查启用时间范围
            start_str = settings.get("ai_time_range_start", "")
            end_str = settings.get("ai_time_range_end", "")
            if not self._is_time_in_range(start_str, end_str):
                logger.info(f"【{cookie_id}】当前时间不在AI启用时间段（{start_str} - {end_str}）内，跳过AI回复")
                return False
            
            return True
        except Exception as e:
            logger.error(f"【{cookie_id}】检查AI启用状态失败: {e}")
            return False
    
    async def get_ai_settings(self, cookie_id: str, db_session: AsyncSession) -> Dict[str, Any]:
        """获取AI回复设置"""
        try:
            account = await self._get_account(cookie_id, db_session)
            if not account:
                return self._get_default_settings()
            
            # 从账号的 metadata_json 中获取AI设置
            ai_settings = (account.metadata_json or {}).get("ai_reply_settings") or {}
            return await self._load_effective_settings(ai_settings, db_session)
        except Exception as e:
            logger.error(f"【{cookie_id}】获取AI设置失败: {e}")
            return self._get_default_settings()

    async def _load_effective_settings(
        self, ai_settings: Dict[str, Any], db_session: AsyncSession
    ) -> Dict[str, Any]:
        """全局 Key/规则 + 账号开关/细节，合成这份账号真正用的配置。"""
        base = self._extract_ai_settings(ai_settings)
        try:
            global_cfg = await load_global_ai(db_session)
            return merge_global_into_settings(base, global_cfg)
        except Exception as exc:
            logger.warning(f"读取全局 AI 配置失败，回退账号配置: {exc}")
            return base

    def _get_default_settings(self) -> Dict[str, Any]:
        """获取默认AI设置"""
        return {
            "ai_enabled": False,
            "provider_type": "openai_compatible",
            "api_key": "",
            "base_url": DEFAULT_AI_BASE_URL,
            "model_name": "qwen-plus",
            "max_bargain_rounds": 3,
            "max_discount_percent": 10,
            "max_discount_amount": 100,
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

    def _extract_ai_settings(self, ai_settings: Dict[str, Any]) -> Dict[str, Any]:
        payload = self._get_default_settings()
        payload.update({k: v for k, v in (ai_settings or {}).items() if v is not None})
        payload["ai_enabled"] = read_ai_enabled(ai_settings)
        payload["provider_type"] = normalize_ai_provider_type(
            payload.get("provider_type"),
            payload.get("base_url"),
            payload.get("model_name"),
        )
        payload["api_key"] = clean_ai_text(payload.get("api_key"))
        payload["base_url"] = clean_ai_text(payload.get("base_url"))
        payload["model_name"] = clean_ai_text(payload.get("model_name"))
        payload["max_bargain_rounds"] = int(payload.get("max_bargain_rounds") or 3)
        payload["max_discount_percent"] = int(payload.get("max_discount_percent") or 10)
        payload["max_discount_amount"] = int(payload.get("max_discount_amount") or 100)
        payload["custom_prompts"] = payload.get("custom_prompts") or ""
        payload["ai_persona"] = str(payload.get("ai_persona") or "")[:2000]
        # 没配过规则书就留空，保持老的人设/自定义提示词逻辑；配过才落完整结构
        raw_playbook = payload.get("ai_playbook")
        payload["ai_playbook"] = (
            {} if is_blank_playbook(raw_playbook) else normalize_playbook(raw_playbook)
        )
        chat_mode = str(payload.get("ai_chat_mode") or "quote_guide").strip().lower()
        payload["ai_chat_mode"] = chat_mode if chat_mode in AI_CHAT_MODES else "quote_guide"
        payload["ai_time_range_start"] = payload.get("ai_time_range_start") or ""
        payload["ai_time_range_end"] = payload.get("ai_time_range_end") or ""
        payload["manual_reply_ai_pause_enabled"] = bool(
            payload.get("manual_reply_ai_pause_enabled", False)
        )
        payload["manual_reply_ai_pause_minutes"] = max(
            1, min(1440, int(payload.get("manual_reply_ai_pause_minutes", 10) or 10))
        )
        return payload
    
    def _get_api_provider_name(self, settings: Dict) -> str:
        """识别AI服务商名称（用于日志显示）"""
        return get_ai_provider_name(
            settings.get("provider_type"),
            settings.get("base_url"),
            settings.get("model_name"),
        )

    async def _call_openai_api(
        self,
        settings: Dict,
        messages: List[Dict],
        max_tokens: int = 8192,
        temperature: float = 0.5,
    ) -> str:
        """调用OpenAI兼容API"""
        try:
            from openai import AsyncOpenAI
            
            client = AsyncOpenAI(
                api_key=settings["api_key"],
                base_url=normalize_openai_base_url(settings["base_url"]),
            )
            
            request_messages = self._build_openai_messages(messages)
            response = await self._create_openai_completion_with_fallbacks(
                client=client,
                settings=settings,
                messages=request_messages,
                max_tokens=max_tokens,
                temperature=temperature,
            )

            choice = response.choices[0]
            message = choice.message
            reply_text = self._normalize_text(message.content)
            if not reply_text:
                message_keys = []
                try:
                    message_data = message.model_dump()
                    message_keys = [key for key, val in message_data.items() if val]
                except Exception:
                    message_keys = []
                logger.warning(
                    f"OpenAI API返回空内容: finish_reason={getattr(choice, 'finish_reason', None)}, message字段={message_keys}"
                )
                if getattr(choice, "finish_reason", None) == "length":
                    retry_max_tokens = max(max_tokens * 2, 1024)
                    logger.warning(
                        f"OpenAI API输出被截断，使用 max_tokens={retry_max_tokens} 重试一次"
                    )
                    retry_response = await self._create_openai_completion_with_fallbacks(
                        client=client,
                        settings=settings,
                        messages=request_messages,
                        max_tokens=retry_max_tokens,
                        temperature=temperature,
                    )
                    retry_choice = retry_response.choices[0]
                    retry_message = retry_choice.message
                    reply_text = self._normalize_text(retry_message.content)
                    if not reply_text:
                        retry_keys = []
                        try:
                            retry_data = retry_message.model_dump()
                            retry_keys = [key for key, val in retry_data.items() if val]
                        except Exception:
                            retry_keys = []
                        logger.warning(
                            f"OpenAI API重试后仍返回空内容: finish_reason={getattr(retry_choice, 'finish_reason', None)}, message字段={retry_keys}"
                        )
            return reply_text
            
        except Exception as e:
            logger.error(f"OpenAI API调用失败: {e}")
            raise
    
    async def _call_dashscope_api(
        self,
        settings: Dict,
        messages: List[Dict],
        max_tokens: int = 100,
        temperature: float = 0.7,
    ) -> str:
        """调用DashScope API"""
        try:
            base_url = settings["base_url"]
            if "/apps/" in base_url:
                app_id = base_url.split("/apps/")[-1].split("/")[0]
            else:
                raise ValueError("DashScope API URL中未找到app_id")
            
            url = f"https://dashscope.aliyuncs.com/api/v1/apps/{app_id}/completion"
            
            system_content = ""
            user_content = ""
            for msg in messages:
                if msg["role"] == "system":
                    system_content = msg["content"]
                elif msg["role"] == "user":
                    user_content = msg["content"]
            
            if system_content and user_content:
                prompt = f"{system_content}\n\n用户问题：{user_content}\n\n请直接回答用户的问题："
            elif user_content:
                prompt = user_content
            else:
                prompt = "\n".join([f"{msg['role']}: {msg['content']}" for msg in messages])
            
            data = {
                "input": {"prompt": prompt},
                "parameters": {"max_tokens": max_tokens, "temperature": temperature},
                "debug": {},
            }
            headers = {
                "Authorization": f"Bearer {settings['api_key']}",
                "Content-Type": "application/json",
            }
            
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.post(url, headers=headers, json=data)
                response.raise_for_status()
                result = response.json()
            
            if "output" in result and "text" in result["output"]:
                reply_text = self._normalize_text(result["output"]["text"])
                if not reply_text:
                    logger.warning("DashScope API返回空内容")
                return reply_text
            else:
                raise Exception(f"DashScope API响应格式错误: {result}")
                
        except Exception as e:
            logger.error(f"DashScope API调用失败: {e}")
            raise
    
    async def _call_gemini_api(
        self,
        settings: Dict,
        messages: List[Dict],
        max_tokens: int = 100,
        temperature: float = 0.7,
    ) -> str:
        """调用Gemini API"""
        try:
            api_key = settings["api_key"]
            model_name = settings["model_name"]
            base_url = settings.get("base_url", "")
            
            url = build_gemini_url(base_url, f"/models/{model_name}:generateContent")
            
            system_instruction = ""
            user_content_parts = []
            
            for msg in messages:
                if msg["role"] == "system":
                    system_instruction = msg["content"]
                elif msg["role"] == "user":
                    user_content_parts.append(msg["content"])
            
            user_content = "\n".join(user_content_parts)
            
            if not user_content:
                raise ValueError("未在消息中找到用户内容")
            
            payload = {
                "contents": [
                    {
                        "role": "user",
                        "parts": [{"text": user_content}],
                    }
                ],
                "generationConfig": {
                    "temperature": temperature,
                    "maxOutputTokens": max_tokens,
                },
            }
            
            if system_instruction:
                payload["systemInstruction"] = {
                    "parts": [{"text": system_instruction}]
                }
            
            headers = {"Content-Type": "application/json"}
            
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.post(url, headers=headers, params={"key": api_key}, json=payload)
                response.raise_for_status()
                result = response.json()
            
            reply_text = result["candidates"][0]["content"]["parts"][0]["text"]
            normalized_reply = self._normalize_text(reply_text)
            if not normalized_reply:
                logger.warning("Gemini API返回空内容")
            return normalized_reply
            
        except Exception as e:
            logger.error(f"Gemini API调用失败: {e}")
            raise
    
    async def _call_anthropic_api(
        self,
        settings: Dict,
        messages: List[Dict],
        max_tokens: int = 100,
        temperature: float = 0.7,
    ) -> str:
        """调用Anthropic Claude官方API"""
        try:
            api_key = settings["api_key"]
            model_name = settings["model_name"]
            base_url = settings.get("base_url", "")
            
            url = build_anthropic_url(base_url, "/messages")
            
            system_content = ""
            user_messages: List[Dict[str, Any]] = []
            for msg in messages:
                role = msg.get("role")
                content = msg.get("content", "")
                if role == "system":
                    system_content = content
                elif role in ("user", "assistant"):
                    user_messages.append({"role": role, "content": content})
            
            payload: Dict[str, Any] = {
                "model": model_name,
                "max_tokens": max_tokens,
                "temperature": temperature,
                "messages": user_messages or [{"role": "user", "content": ""}],
            }
            if system_content:
                payload["system"] = system_content
            
            headers = {
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            }
            
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.post(url, headers=headers, json=payload)
                response.raise_for_status()
                result = response.json()
            
            content_parts = result.get("content", []) if isinstance(result, dict) else []
            for item in content_parts:
                if isinstance(item, dict) and item.get("type") == "text" and item.get("text"):
                    reply_text = self._normalize_text(item["text"])
                    if not reply_text:
                        logger.warning("Anthropic API返回空内容")
                    return reply_text
            raise RuntimeError(f"Anthropic API响应格式错误: {result}")
            
        except Exception as e:
            logger.error(f"Anthropic API调用失败: {e}")
            raise

    async def generate_reply(
        self,
        message: str,
        item_info: Dict[str, Any],
        chat_id: str,
        cookie_id: str,
        user_id: str,
        item_id: str,
        db_session: AsyncSession,
        skip_wait: bool = False,
        ticket_quote: Optional[Dict[str, Any]] = None,
        chat_mode: Optional[str] = None,
        item_knowledge: str = "",
    ) -> Optional[str]:
        """生成AI回复
        
        Args:
            message: 用户消息
            item_info: 商品信息
            chat_id: 聊天ID
            cookie_id: 账号ID
            user_id: 用户ID
            item_id: 商品ID
            db_session: 数据库会话
            skip_wait: 是否跳过等待（默认False）
            ticket_quote: 票务系统本次报价（传入后 AI 只能复述该价格，禁止编价）
            chat_mode: AI 介入深度（off/quote_only/quote_guide/full），None 时读账号设置
        """
        try:
            # 检查AI是否启用
            if not await self.is_ai_enabled(cookie_id, db_session):
                return None
            
            # 检测意图
            intent = self.detect_intent(message, cookie_id)
            logger.info(f"【{cookie_id}】检测到意图: {intent}")
            
            # 保存用户消息到数据库
            now = datetime.now(timezone.utc)
            user_message = AIChatMessage(
                chat_id=chat_id,
                cookie_id=cookie_id,
                user_id=user_id,
                item_id=item_id,
                role="user",
                content=message,
                intent=intent,
                created_at=now,
            )
            db_session.add(user_message)
            await db_session.commit()
            message_created_at = now
            
            # 等待收集后续消息（如果未跳过）
            if not skip_wait:
                logger.info(f"【{cookie_id}】消息已保存，等待3秒收集后续消息")
                await asyncio.sleep(3)
            
            # 获取chat锁，确保同一对话串行处理
            chat_lock = await self._get_chat_lock(chat_id)
            
            async with chat_lock:
                # 获取最近消息，检查是否有更新的消息
                query_seconds = 6 if skip_wait else 25
                threshold = datetime.now(timezone.utc) - timedelta(seconds=query_seconds)
                
                stmt = (
                    select(AIChatMessage.content, AIChatMessage.created_at)
                    .where(
                        AIChatMessage.chat_id == chat_id,
                        AIChatMessage.cookie_id == cookie_id,
                        AIChatMessage.role == "user",
                        AIChatMessage.created_at >= threshold,
                    )
                    .order_by(AIChatMessage.created_at.asc())
                )
                result = await db_session.execute(stmt)
                recent_messages = result.all()
                
                if recent_messages and len(recent_messages) > 0:
                    latest_message = recent_messages[-1]
                    logger.debug(f"【{cookie_id}】当前消息时间: {message_created_at}, 最新消息时间: {latest_message[1]}, 最新消息内容: {latest_message[0][:20]}")
                    # 只有当最新消息的内容与当前消息不同时才跳过
                    if message_created_at and latest_message[1] != message_created_at and latest_message[0] != message:
                        logger.info(f"【{cookie_id}】检测到有更新的消息，跳过当前消息")
                        return None
                
                # 获取AI设置
                settings = await self.get_ai_settings(cookie_id, db_session)
                if not settings.get("ai_enabled"):
                    return None
                # 位置/区域规则：每条消息刷一次（TTL 45 秒，命中缓存不查库）。
                # 闸门与提示词共用这一份，老板页面改规则，下一轮就按新口径说。
                settings["seat_rules"] = await self._refresh_seat_rules(db_session)
                # 介入深度：调用方没指定就用账号设置；off 表示不该调 AI
                _chat_mode = str(chat_mode or settings.get("ai_chat_mode") or "quote_guide").strip().lower()
                if _chat_mode not in AI_CHAT_MODES:
                    _chat_mode = "quote_guide"
                if _chat_mode == "off":
                    logger.info(f"【{cookie_id}】AI 介入档位=关停，跳过生成")
                    return None

                # 固定问答优先：老板配好的「取票/真假」等标准话术，命中即回，
                # 不调模型、不花 token，也不可能被模型改字；但话术里的价格/日期
                # 必须和正常 AI 回复走同一道票务闸门（同样的 quote/context/level）。
                _, _faq_reply, _, _ = self.match_faq_guarded(
                    message,
                    settings.get("global_faq"),
                    ticket_quote,
                    settings.get("ai_playbook") or None,
                    extra_forbidden=settings.get("global_banned_words"),
                    cookie_id=cookie_id,
                )
                if _faq_reply:
                    return _faq_reply

                if (
                    settings.get("manual_reply_ai_pause_enabled")
                    and pause_manager.is_ai_reply_paused(cookie_id, user_id, item_id)
                ):
                    logger.info(
                        f"【{cookie_id}】AI 回复前检测到人工回复暂停：buyer_id={user_id}, item_id={item_id}"
                    )
                    return None
                
                # 客户纯追问位置：不报价、不许承诺，先反问他要什么位置。
                # 必须在调模型之前分流，否则模型会自己编「3排/内场肯定有」。
                # 话术读配置（templates.position_ask_searchable / position_ask_locked）。
                _position_reply = self.build_position_ask_reply(
                    message, ticket_quote, settings.get("seat_rules")
                )
                if _position_reply:
                    logger.info(f"【{cookie_id}】客户问位置，直接反问位置意图")
                    await self._save_ai_message_with_retry(
                        cookie_id, chat_id, user_id, item_id, _position_reply, "position"
                    )
                    return _position_reply
                
                # 获取对话历史
                context_stmt = (
                    select(AIChatMessage.role, AIChatMessage.content)
                    .where(
                        AIChatMessage.chat_id == chat_id,
                        AIChatMessage.cookie_id == cookie_id,
                    )
                    .order_by(AIChatMessage.created_at.desc())
                    .limit(20)
                )
                context_result = await db_session.execute(context_stmt)
                context_rows = context_result.all()
                context = [{"role": row[0], "content": row[1]} for row in reversed(context_rows)]
                
                # 获取议价次数
                from sqlalchemy import func
                bargain_stmt = (
                    select(func.count())
                    .select_from(AIChatMessage)
                    .where(
                        AIChatMessage.chat_id == chat_id,
                        AIChatMessage.cookie_id == cookie_id,
                        AIChatMessage.intent == "price",
                        AIChatMessage.role == "user",
                    )
                )
                bargain_result = await db_session.execute(bargain_stmt)
                bargain_count = bargain_result.scalar() or 0
                
                # 检查议价轮数限制（只对"AI 自己报价"的普通商品生效）
                # 票务模式价格由票务系统算死、AI 无权让价，回合数限制只会吐出
                # "已经是最优惠的了"这种和问题无关的废话，反而把正确报价盖掉。
                if intent == "price" and ticket_quote is None:
                    max_bargain_rounds = settings.get("max_bargain_rounds", 3)
                    if bargain_count >= max_bargain_rounds:
                        logger.info(f"【{cookie_id}】议价次数已达上限 ({bargain_count}/{max_bargain_rounds})")
                        refuse_reply = "抱歉，这个价格已经是最优惠的了，不能再便宜了哦！"
                        
                        # 保存拒绝回复
                        refuse_message = AIChatMessage(
                            chat_id=chat_id,
                            cookie_id=cookie_id,
                            user_id=user_id,
                            item_id=item_id,
                            role="assistant",
                            content=refuse_reply,
                            intent=intent,
                            created_at=datetime.now(timezone.utc),
                        )
                        db_session.add(refuse_message)
                        await db_session.commit()
                        
                        return refuse_reply
                
                # 构建提示词
                custom_prompts = settings.get("custom_prompts", "")
                if isinstance(custom_prompts, str) and custom_prompts:
                    try:
                        custom_prompts = json.loads(custom_prompts)
                    except Exception:
                        custom_prompts = {}
                elif not isinstance(custom_prompts, dict):
                    custom_prompts = {}

                # 会话槽位：本轮槽位 + 上一轮继承（只在内存里，30 分钟）
                _kb_faces: Any = []
                if isinstance(ticket_quote, dict):
                    _kb = ticket_quote.get("knowledge")
                    if isinstance(_kb, dict):
                        _kb_faces = _kb.get("faces") or []
                session_key = self._conversation_key(cookie_id, chat_id, user_id)
                session_slots = self.resolve_session_slots(
                    message,
                    cookie_id=cookie_id,
                    chat_id=chat_id,
                    user_id=user_id,
                    intent=intent,
                    known_faces=_kb_faces,
                )

                system_prompt = self.compose_system_prompt(
                    intent=intent,
                    custom_prompts=custom_prompts,
                    persona=str(settings.get("ai_persona") or ""),
                    ticket_quote=ticket_quote,
                    question=message,
                    chat_mode=_chat_mode,
                    playbook=settings.get("ai_playbook") or None,
                    global_rules=str(settings.get("global_rules") or ""),
                    account_notes=str(settings.get("ai_account_notes") or ""),
                    item_knowledge=item_knowledge,
                    session_slots=session_slots,
                    seat_rules=settings.get("seat_rules"),
                )
                
                # 构建商品信息
                item_desc = f"商品标题: {self._shorten_text(item_info.get('title', '未知'), 120)}\n"
                item_desc += f"商品价格: {item_info.get('price', '未知')}元\n"
                item_desc += f"商品描述: {self._extract_readable_item_desc(item_info.get('desc'))}"
                
                # 添加商品AI提示词
                ai_prompt = item_info.get('ai_prompt', '')
                if ai_prompt:
                    item_desc += f"\n商品特殊说明: {self._shorten_text(ai_prompt)}"
                
                logger.info(f"[AI回复] 商品信息构建完成: {item_desc}")
                
                # 构建对话历史
                # 票务模式下以前会把历史清空，结果 AI 看不到客户上一句自己报过什么，
                # 客户追问/质疑/换话题时只能重复同一句报价——这才是"驴唇不对马嘴"的主因。
                # 现在保留最近 6 条，但明确告诉模型：历史里的价格和日期一律作废。
                history_limit = 6 if ticket_quote is not None else 10
                context_str = "\n".join([
                    f"{msg['role']}: {msg['content']}" for msg in context[-history_limit:]
                ])
                
                # 构建用户消息
                max_bargain_rounds = settings.get("max_bargain_rounds", 3)
                max_discount_percent = settings.get("max_discount_percent", 10)
                max_discount_amount = settings.get("max_discount_amount", 100)
                
                if ticket_quote is not None:
                    # 票务模式：价格已经由票务系统算死，议价空间不在 AI 手里。
                    # 历史只用于听懂客户在说什么（追问/质疑/换话题），历史里的价格一律作废。
                    # 正文抽到 ticket_user_prompt()，沙盒试聊复用同一份，防止两处写法跑偏。
                    user_prompt = self.ticket_user_prompt(item_desc, context_str, message)
                else:
                    user_prompt = f"""商品信息：
{item_desc}

对话历史：
{context_str}

议价设置：
- 当前议价次数：{bargain_count}
- 最大议价轮数：{max_bargain_rounds}
- 最大优惠百分比：{max_discount_percent}%
- 最大优惠金额：{max_discount_amount}元

用户消息：{message}

请根据以上信息生成回复："""
                
                messages = [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ]
                
                # 调用AI生成回复
                reply = None
                
                # 检查API Key是否配置（必须是非空字符串）
                api_key = (settings.get("api_key") or "").strip()
                if not api_key:
                    logger.warning(f"【{cookie_id}】API Key未配置，跳过AI调用")
                    return None
                
                # 识别AI服务商
                provider_name = self._get_api_provider_name(settings)
                logger.info(f"【{cookie_id}】AI设置: 服务商={provider_name}, model={settings.get('model_name')}, api_key长度={len(api_key)}")
                
                provider_type = normalize_ai_provider_type(
                    settings.get("provider_type"),
                    settings.get("base_url"),
                    settings.get("model_name"),
                )
                logger.info(f"【{cookie_id}】使用{provider_name} API生成回复 (provider_type={provider_type})")
                if provider_type == "dashscope_app":
                    reply = await self._call_dashscope_api(settings, messages)
                elif provider_type == "gemini":
                    reply = await self._call_gemini_api(settings, messages)
                elif provider_type == "anthropic":
                    reply = await self._call_anthropic_api(settings, messages)
                else:
                    reply = await self._call_openai_api(settings, messages)
                
                if not reply and isinstance(ticket_quote, dict):
                    # AI 挂了/超时/没配好：票务给的确定性报价可以直接用，别让客户干等
                    reply = str(ticket_quote.get("reply") or ticket_quote.get("answer") or "").strip() or None
                    if reply:
                        logger.info(f"【{cookie_id}】AI 无输出，改用票务确定性报价兜底")

                if reply:
                    reply, price_ok, guard_reason = self.guard_ticket_reply(
                        reply, ticket_quote, settings.get("ai_playbook") or None,
                        question=message,
                        extra_forbidden=settings.get("global_banned_words"),
                    )
                    if not price_ok:
                        logger.warning(
                            f"【{cookie_id}】AI 回复触发价格守卫（{guard_reason}），已回退票务确定性报价"
                        )
                    # 模板回退/照抄票务原文时轮换开头骨架，事实一字不动
                    reply = self.apply_reply_variant(reply, ticket_quote, session_key)

                    # 二次检测：大模型返回后，若人工已介入暂停，则放弃本次回复
                    if (
                        pause_manager.is_chat_paused(chat_id, cookie_id)
                        or (
                            settings.get("manual_reply_ai_pause_enabled")
                            and pause_manager.is_ai_reply_paused(cookie_id, user_id, item_id)
                        )
                    ):
                        logger.info(f"【{cookie_id}】AI回复生成成功，但检测到会话 {chat_id} 已被人工介入暂停，跳过保存和发送")
                        return None

                    # 保存AI回复（带重试机制，防止连接丢失）
                    await self._save_ai_message_with_retry(
                        cookie_id, chat_id, user_id, item_id, reply, intent
                    )
                    logger.info(f"【{cookie_id}】AI回复生成成功: {reply[:50]}...")
                
                return reply
                
        except Exception as e:
            logger.error(f"【{cookie_id}】AI回复生成失败: {type(e).__name__}: {e}")
            return None
    
    def ticket_user_prompt(self, item_desc: str, context_str: str, message: str) -> str:
        """票务模式的 user 消息正文。

        真回复（generate_reply）和沙盒试聊（preview_reply）都调这一个方法，
        改提示词只改这里，两边不会跑偏。
        """
        return f"""商品信息：
{item_desc}

最近对话（只用来理解客户在说什么：里面出现过的价格、日期、票面都已作废，不许复述、不许引用，一切以【本次报价】为准）：
{context_str or "（这是本次会话的第一句）"}

用户消息：{message}

接住客户当前这句话：他在追问、质疑、砍价或换话题，就先正面回应他的问题，再按【本次报价】说事实；不要重复上一句说过的话，不要答别的事。
客户这一句如果是质疑或反驳上一句，先认一句"是我没说清"，再问清他要哪一档/哪一天，这一句不要重复报同一个价；正常问价直接报，不要用这句。
按要求回一句能直接发出去的话。价格和位置只能照【本次报价】说，不许自己算、不许让价："""

    async def preview_reply(
        self,
        cookie_id: str,
        message: str,
        db_session: AsyncSession,
        ticket_quote: Optional[Dict[str, Any]] = None,
        history: Optional[List[Dict[str, Any]]] = None,
        chat_mode: Optional[str] = None,
        item_info: Optional[Dict[str, Any]] = None,
        item_knowledge: str = "",
    ) -> Dict[str, Any]:
        """沙盒试聊：走和真回复一模一样的链路，但**不写库、不发消息**。

        链路：账号设置 → 系统提示词 → user 提示词 → 调模型 → 价格/红线闸门。
        返回里同时给出「模型原话」和「最终发出去的话」，方便老板看出是模型跑偏，
        还是被闸门拦回来了。
        """
        result: Dict[str, Any] = {
            "ok": False, "raw": "", "reply": "", "guarded": False, "reason": "",
            "model": "", "provider_type": "", "elapsed_ms": 0,
            "system_prompt": "", "user_prompt": "", "intent": "",
        }
        settings = await self.get_ai_settings(cookie_id, db_session)
        if not (settings.get("api_key") or "").strip():
            # 账号 ID 填错/账号没配过：退回「全局配置 + 空账号设置」，
            # 只要总控里有 Key，试聊就还能跑，不至于卡在第一步。
            settings = await self._load_effective_settings({}, db_session)
        if not (settings.get("api_key") or "").strip():
            result["error"] = "拿不到 API Key：先在「AI 总控」填 Key 并保存"
            return result

        _chat_mode = str(chat_mode or settings.get("ai_chat_mode") or "quote_guide").strip().lower()
        if _chat_mode not in AI_CHAT_MODES:
            _chat_mode = "quote_guide"

        # 位置/区域规则：试聊与真回复同一份配置（TTL 缓存，不额外压库）
        settings["seat_rules"] = await self._refresh_seat_rules(db_session)

        intent = self.detect_intent(message, cookie_id)
        _faq_raw, _faq_reply, _faq_ok, _faq_reason = self.match_faq_guarded(
            message,
            settings.get("global_faq"),
            ticket_quote,
            settings.get("ai_playbook") or None,
            extra_forbidden=settings.get("global_banned_words"),
            cookie_id=cookie_id,
        )
        if _faq_reply:
            result.update({
                "ok": True,
                "raw": _faq_raw,
                "reply": _faq_reply,
                "guarded": not _faq_ok,
                "reason": "faq_hit" if _faq_ok else f"faq_guard:{_faq_reason}",
                "intent": intent,
                "system_prompt": "（固定问答命中，未调用模型）",
            })
            return result

        # 客户纯追问位置：和真回复同一套分流（反问位置、不报价、不许承诺）
        _position_reply = self.build_position_ask_reply(
            message, ticket_quote, settings.get("seat_rules")
        )
        if _position_reply:
            result.update({
                "ok": True,
                "raw": "",
                "reply": _position_reply,
                "guarded": False,
                "reason": "position_ask",
                "intent": intent,
                "system_prompt": "（客户问位置：直接反问想要什么位置，未调用模型）",
            })
            return result

        custom_prompts = settings.get("custom_prompts", "")
        if isinstance(custom_prompts, str) and custom_prompts:
            try:
                custom_prompts = json.loads(custom_prompts)
            except Exception:
                custom_prompts = {}
        elif not isinstance(custom_prompts, dict):
            custom_prompts = {}

        # 试聊没有会话缓存：按 history 还原上一轮槽位，能复现「那21号呢」的继承
        _kb_faces: Any = []
        if isinstance(ticket_quote, dict):
            _kb = ticket_quote.get("knowledge")
            if isinstance(_kb, dict):
                _kb_faces = _kb.get("faces") or []
        session_slots = self.resolve_slots_from_history(
            history, message, intent=intent, known_faces=_kb_faces
        )

        system_prompt = self.compose_system_prompt(
            intent=intent,
            custom_prompts=custom_prompts,
            persona=str(settings.get("ai_persona") or ""),
            ticket_quote=ticket_quote,
            question=message,
            chat_mode=_chat_mode,
            playbook=settings.get("ai_playbook") or None,
            global_rules=str(settings.get("global_rules") or ""),
            account_notes=str(settings.get("ai_account_notes") or ""),
            item_knowledge=item_knowledge,
            session_slots=session_slots,
            seat_rules=settings.get("seat_rules"),
        )

        info = item_info or {}
        item_desc = f"商品标题: {self._shorten_text(info.get('title', '（试聊）'), 120)}\n"
        item_desc += f"商品价格: {info.get('price', '未知')}元\n"
        item_desc += f"商品描述: {self._extract_readable_item_desc(info.get('desc', ''))}"

        history_limit = 6 if ticket_quote is not None else 10
        ctx = [h for h in (history or []) if str(h.get("content") or "").strip()]
        context_str = "\n".join(
            f"{h.get('role') or 'user'}: {h.get('content')}" for h in ctx[-history_limit:]
        )

        if ticket_quote is not None:
            user_prompt = self.ticket_user_prompt(item_desc, context_str, message)
        else:
            user_prompt = f"""商品信息：
{item_desc}

对话历史：
{context_str}

用户消息：{message}

请根据以上信息生成回复："""

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        result["system_prompt"] = system_prompt
        result["user_prompt"] = user_prompt
        result["intent"] = intent
        result["model"] = str(settings.get("model_name") or "")
        result["provider_type"] = normalize_ai_provider_type(
            settings.get("provider_type"), settings.get("base_url"), settings.get("model_name")
        )

        started = time.time()
        try:
            if result["provider_type"] == "dashscope_app":
                reply = await self._call_dashscope_api(settings, messages)
            elif result["provider_type"] == "gemini":
                reply = await self._call_gemini_api(settings, messages)
            elif result["provider_type"] == "anthropic":
                reply = await self._call_anthropic_api(settings, messages)
            else:
                reply = await self._call_openai_api(settings, messages)
        except Exception as exc:
            result["elapsed_ms"] = int((time.time() - started) * 1000)
            result["error"] = f"模型调用失败：{type(exc).__name__}: {exc}"
            return result
        result["elapsed_ms"] = int((time.time() - started) * 1000)

        raw = str(reply or "").strip()
        result["raw"] = raw
        if not raw:
            result["error"] = "模型没吐内容（超时、Key 失效或额度用完）"
            return result

        final, passed, reason = self.guard_ticket_reply(
            raw, ticket_quote, settings.get("ai_playbook") or None,
            question=message,
            extra_forbidden=settings.get("global_banned_words"),
        )
        # 模板回退话术按会话轮换开头骨架（模型自己写的原样保留）
        final = self.apply_reply_variant(
            final, ticket_quote, self._conversation_key(cookie_id)
        )
        result.update({"ok": True, "reply": final, "guarded": not passed, "reason": reason})
        return result

    async def _save_ai_message_with_retry(
        self,
        cookie_id: str,
        chat_id: str,
        user_id: str,
        item_id: str,
        content: str,
        intent: str,
        max_retry: int = 3
    ) -> bool:
        """保存AI聊天消息（带重试机制）
        
        Args:
            cookie_id: Cookie ID
            chat_id: 会话ID
            user_id: 用户ID
            item_id: 商品ID
            content: 消息内容
            intent: 意图
            max_retry: 最大重试次数
        Returns:
            是否保存成功
        """
        for attempt in range(max_retry):
            try:
                async with async_session_maker() as db_session:
                    ai_message = AIChatMessage(
                        chat_id=chat_id,
                        cookie_id=cookie_id,
                        user_id=user_id,
                        item_id=item_id,
                        role="assistant",
                        content=content,
                        intent=intent,
                        created_at=datetime.now(timezone.utc),
                    )
                    db_session.add(ai_message)
                    await db_session.commit()
                    return True
            except Exception as e:
                if attempt < max_retry - 1:
                    logger.warning(f"【{cookie_id}】保存AI消息失败，重试({attempt + 1}/{max_retry}): {type(e).__name__}")
                    await asyncio.sleep(0.5)
                else:
                    logger.error(f"【{cookie_id}】保存AI消息最终失败: {type(e).__name__}: {e}")
        return False


# 全局AI回复引擎实例
_ai_reply_engine: Optional[AIReplyEngine] = None


def get_ai_reply_engine() -> AIReplyEngine:
    """获取全局AI回复引擎"""
    global _ai_reply_engine
    if _ai_reply_engine is None:
        _ai_reply_engine = AIReplyEngine.get_instance()
    return _ai_reply_engine
