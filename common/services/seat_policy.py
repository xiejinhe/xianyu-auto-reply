# -*- coding: utf-8 -*-
"""座位承诺闸 + 区域披露闸（规则全部读配置，不在代码里写死）。

配置由 common/services/rule_config.py 提供（存 xy_system_settings 的 `ai.seat_rules`）：

    {enabled, sources.{owned|group|daipai|none}.{report_area, promise_row,
     promise_seat_no, search_position, note}, area_words, position_words,
     templates.{group_quote_no_area, group_quote_with_area, daipai_quote,
                position_ask_searchable, position_ask_locked, seat_rewrite},
     guards.{price, seat_promise, area_disclosure, image_price, invented_day,
             banned_words, slot_conflict_clarify, face_price_breakdown},
     face_breakdown.{enabled, question_keywords, price_keywords, ask_day_reply,
                     summary_header, price_line, missing_suffix, vague_words}}

本模块只做两件事：
1. 轻量读取配置（get_seat_rules / refresh_seat_rules）：延迟 import rule_config，
   进程内缓存 TTL 45 秒，配置里读不到 / JSON 坏 / 模块 import 失败 / 抛异常
   一律回落内置默认（自有票 always、同行票 on_request、代拍 never），绝不阻塞回复。
2. 纯文本判定（check_seat_promise / check_area_disclosure），不依赖业务上下文、
   数据库或网络，方便回归脚本直接 import 单测。

货源口径（票务 /api/ask 的 seat_policy 与本配置冲突时，以配置为准）：
- owned  自有现货：区域随便报，库存里真有排位才能承诺排/座位号；
- group  同行/群票：只能报区域（不主动报，客户问了才报），排位随机；
- daipai 代拍：位置随机，区域也不提；
- none   无票：同上，什么都不承诺。
票务的 seat_policy 字段（can_promise_area / can_promise_row / area_disclosure …）
只在「配置里推不出货源」时用来推断 source，不再直接决定能不能说。

ticket_quote 里完全没有 seat_policy（老数据）时沿用老口径：
只拦「号座 / 座位号 / 固定座位」这类强承诺，单纯「X排」放行，绝不误伤历史话术。
"""

from __future__ import annotations

import copy
import re
import time
from typing import Any, Dict, List, Optional, Tuple

# 中文数字，用于「第三排」「前十排」这类写法
_CN_NUM = "一二三四五六七八九十两"

# 与 rule_config 同步：VIP/SVIP 是票面档位，不是客户问句里的区域词。
# 只清 area_words，position_words 与其它词表不受影响。
_LEGACY_TIER_WORDS = frozenset({"vip", "svip"})

SOURCE_KEYS = ("owned", "group", "daipai", "none")
REPORT_AREA_VALUES = ("always", "on_request", "never")
GUARD_KEYS = (
    "price",
    "seat_promise",
    "area_disclosure",
    "image_price",
    "invented_day",
    "banned_words",
    "slot_conflict_clarify",
    "face_price_breakdown",
)
TEMPLATE_KEYS = (
    "group_quote_no_area",
    "group_quote_with_area",
    "daipai_quote",
    "position_ask_searchable",
    "position_ask_locked",
    "seat_rewrite",
)
# 逐档报价字段（与 rule_config.py 同步；这些是配置，不写死在代码里）
FACE_BREAKDOWN_WORD_KEYS = ("question_keywords", "price_keywords", "vague_words")
FACE_BREAKDOWN_TEXT_KEYS = (
    "ask_day_reply",
    "summary_header",
    "price_line",
    "missing_suffix",
)

# 缓存 TTL：30-60 秒，避免每条客户消息都去查一次库
RULES_TTL_SECONDS = 15.0


# ==================== 内置默认（rule_config 不可用时的兜底） ====================
# 与 rule_config.default_seat_rules() 同构、同值。只作兜底，不是唯一真相：
# 老板在页面上改的规则存库，由 rule_config 提供。
_FALLBACK_RULES: Dict[str, Any] = {
    "version": 1,
    "enabled": True,
    "sources": {
        "owned": {
            "report_area": "always",
            "promise_row": True,
            "promise_seat_no": True,
            "search_position": True,
            "note": "",
        },
        "group": {
            "report_area": "on_request",
            "promise_row": False,
            "promise_seat_no": False,
            "search_position": True,
            "note": "位置随机，以实际出票为准",
        },
        "daipai": {
            "report_area": "never",
            "promise_row": False,
            "promise_seat_no": False,
            "search_position": False,
            "note": "位置随机安排，按票面档位出票",
        },
        "none": {
            "report_area": "never",
            "promise_row": False,
            "promise_seat_no": False,
            "search_position": False,
            "note": "",
        },
    },
    "area_words": [
        "区", "内场", "看台", "排", "座位", "位置",
        "靠前", "前面", "前排", "中间", "边上",
    ],
    "position_words": [
        "位置", "座位", "几区", "哪个区", "前排", "靠前", "前面", "中间", "边上", "好点",
    ],
    "templates": {
        "group_quote_no_area": "有的，{face}票面，{price}一张，位置随机，要的话我帮您留。",
        "group_quote_with_area": (
            "有的，{area}，{face}票面，{price}一张，位置随机，以实际出票为准，要的话我帮您留。"
        ),
        "daipai_quote": "{face}票面，{price}一张，位置随机安排。",
        "position_ask_searchable": (
            "位置可以帮您留意，您大概想要什么区域或者什么排？我看看能不能找到。"
        ),
        "position_ask_locked": "这个只能随机出票，位置挑不了，出票后看实际分到的。",
        "seat_rewrite": "位置随机，以实际出票为准。",
    },
    "guards": {
        "price": True,
        "seat_promise": True,
        "area_disclosure": True,
        "image_price": True,
        "invented_day": True,
        "banned_words": True,
        "slot_conflict_clarify": True,
        "face_price_breakdown": True,
    },
    # 逐档报价兜底：与 rule_config.default_seat_rules() 同值，仅 rule_config 不可用时用。
    "face_breakdown": {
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
    },
}

# 进程内缓存：{"rules": dict|None, "ts": float}
_RULES_CACHE: Dict[str, Any] = {"rules": None, "ts": 0.0}


def _rule_config_module():
    """延迟 import rule_config：模块不存在/加载抛错时返回 None（回落内置默认）。"""
    try:
        from common.services import rule_config  # type: ignore
        return rule_config
    except Exception:
        return None


def _truthy(value: Any) -> bool:
    """配置/票务字段里的标记既可能是 bool，也可能是 'true'/'1' 这类字符串。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value or "").strip().lower() in ("1", "true", "yes", "y", "on", "是", "开")


def _as_report_area(value: Any, source: str) -> str:
    text = str(value or "").strip().lower()
    if text in REPORT_AREA_VALUES:
        return text
    return "never" if source == "none" else "on_request"


def _as_words(value: Any, fallback: List[str], drop_legacy_tiers: bool = False) -> List[str]:
    if isinstance(value, str):
        value = value.replace("\n", ",").replace("\r", ",").split(",")
    if not isinstance(value, (list, tuple, set)):
        return list(fallback)
    out: List[str] = []
    for item in value:
        if isinstance(item, (dict, list, tuple, set, bytes)):
            continue
        word = str(item or "").strip()
        if not word or (drop_legacy_tiers and word.casefold() in _LEGACY_TIER_WORDS):
            continue
        if word not in out:
            out.append(word[:20])
        if len(out) >= 100:
            break
    return out


def _fallback_normalize(raw: Any) -> Dict[str, Any]:
    """rule_config 不可用时的最小规整：缺字段补默认、非法值回落。"""
    base = copy.deepcopy(_FALLBACK_RULES)
    if not isinstance(raw, dict):
        return base
    out = copy.deepcopy(base)
    out["enabled"] = _truthy(raw.get("enabled", base["enabled"]))
    sources: Dict[str, Any] = {}
    raw_sources = raw.get("sources") if isinstance(raw.get("sources"), dict) else {}
    for key in SOURCE_KEYS:
        item = raw_sources.get(key) if isinstance(raw_sources.get(key), dict) else {}
        default = base["sources"][key]
        note = item.get("note", default["note"])
        sources[key] = {
            "report_area": _as_report_area(item.get("report_area"), key),
            "promise_row": _truthy(item.get("promise_row", default["promise_row"])),
            "promise_seat_no": _truthy(
                item.get("promise_seat_no", default["promise_seat_no"])
            ),
            "search_position": _truthy(
                item.get("search_position", default["search_position"])
            ),
            "note": (note if isinstance(note, str) else str(note or ""))[:200],
        }
    out["sources"] = sources
    # 与 rule_config.normalize_seat_rules 保持一致：只清 area_words 里的遗留票档
    out["area_words"] = _as_words(
        raw.get("area_words"), base["area_words"], drop_legacy_tiers=True
    )
    out["position_words"] = _as_words(raw.get("position_words"), base["position_words"])
    templates = raw.get("templates") if isinstance(raw.get("templates"), dict) else {}
    out["templates"] = {
        key: (
            templates[key].strip()[:2000]
            if isinstance(templates.get(key), str) and templates[key].strip()
            else base["templates"][key]
        )
        for key in TEMPLATE_KEYS
    }
    guards = raw.get("guards") if isinstance(raw.get("guards"), dict) else {}
    out["guards"] = {
        key: _truthy(guards.get(key, base["guards"][key])) for key in GUARD_KEYS
    }
    # 逐档报价兜底规整：与 rule_config._as_face_breakdown 同口径。
    raw_fb = raw.get("face_breakdown") if isinstance(raw.get("face_breakdown"), dict) else {}
    fb_base = base["face_breakdown"]
    face_breakdown: Dict[str, Any] = {
        "enabled": _truthy(raw_fb.get("enabled", fb_base["enabled"]))
    }
    for key in FACE_BREAKDOWN_WORD_KEYS:
        face_breakdown[key] = _as_words(raw_fb.get(key), fb_base[key])
    for key in FACE_BREAKDOWN_TEXT_KEYS:
        value = raw_fb.get(key)
        face_breakdown[key] = (
            value.strip()[:2000]
            if isinstance(value, str) and value.strip()
            else fb_base[key]
        )
    out["face_breakdown"] = face_breakdown
    return out


def _normalize_rules(raw: Any) -> Dict[str, Any]:
    module = _rule_config_module()
    if module is not None:
        try:
            normalized = module.normalize_seat_rules(raw)
            if isinstance(normalized, dict):
                return normalized
        except Exception:
            pass
    return _fallback_normalize(raw)


def _default_rules() -> Dict[str, Any]:
    module = _rule_config_module()
    if module is not None:
        try:
            rules = module.default_seat_rules()
            if isinstance(rules, dict):
                return rules
        except Exception:
            pass
    return copy.deepcopy(_FALLBACK_RULES)


def _remember(rules: Dict[str, Any]) -> Dict[str, Any]:
    _RULES_CACHE["rules"] = rules
    _RULES_CACHE["ts"] = time.time()
    return rules


def _cache_state() -> Tuple[Optional[Dict[str, Any]], bool]:
    """返回 (上次成功读到的规则, 是否还在 TTL 内)。"""
    rules = _RULES_CACHE.get("rules")
    if not isinstance(rules, dict):
        return None, False
    age = time.time() - float(_RULES_CACHE.get("ts") or 0.0)
    return rules, age <= RULES_TTL_SECONDS


def _rules_from(settings: Any) -> Any:
    """调用方（引擎）已经把规则塞进来了吗？

    兼容两种写法：settings={"seat_rules": {...}} 或 直接传规则对象本身。
    """
    if not isinstance(settings, dict):
        return None
    if "seat_rules" in settings:
        raw = settings.get("seat_rules")
        if isinstance(raw, (dict, str, bytes, bytearray, list)):
            return raw
    if any(
        key in settings
        for key in ("sources", "templates", "guards", "area_words", "face_breakdown")
    ):
        return settings
    return None


def get_seat_rules(settings: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """轻量读取入口（同步、绝不抛异常）。

    优先级：
    1. 调用方塞进来的规则（settings["seat_rules"] 或直接是规则对象）；
    2. 进程内缓存（TTL 45 秒，避免每条消息查库；过期后保留上次成功值，
       由 refresh_seat_rules() 负责刷新，绝不因为过期就退回默认口径）；
    3. 内置默认（配置丢失/损坏/rule_config import 失败时的唯一兜底）。
    """
    raw = _rules_from(settings)
    if raw is not None:
        # 调用方塞进来的规则直接用；不写缓存（否则 TTL 永远不过期，页面改了不生效）
        try:
            return _normalize_rules(raw)
        except Exception:
            pass
    cached, _fresh = _cache_state()
    if cached is not None:
        return cached
    return _remember(_default_rules())


async def refresh_seat_rules(session: Any = None) -> Dict[str, Any]:
    """（引擎每条消息开头调一次）读库刷新缓存；TTL 内直接返回缓存，不查库。

    没有 session、rule_config 不可用、读库抛错 → 保留上次成功值，没有就回默认。
    """
    cached, fresh = _cache_state()
    if fresh and cached is not None:
        return cached
    module = _rule_config_module()
    if module is None:
        return cached if cached is not None else _remember(_default_rules())
    if session is None:
        # 没有库连接：别把已有配置冲掉
        if cached is not None:
            return cached
        try:
            return _remember(_normalize_rules(module.default_seat_rules()))
        except Exception:
            return _remember(_default_rules())
    try:
        rules = await module.load_seat_rules(session)
    except Exception:
        return cached if cached is not None else _remember(_default_rules())
    try:
        return _remember(_normalize_rules(rules))
    except Exception:
        return _remember(_default_rules())


def clear_seat_rules_cache() -> None:
    """配置保存后想立刻生效时用（进程内缓存清空，下一条消息重新读库）。"""
    _RULES_CACHE["rules"] = None
    _RULES_CACHE["ts"] = 0.0


def _guards(cfg: Dict[str, Any]) -> Dict[str, bool]:
    guards = cfg.get("guards") if isinstance(cfg.get("guards"), dict) else {}
    return {key: _truthy(guards.get(key, True)) for key in GUARD_KEYS}


def _sources(cfg: Dict[str, Any]) -> Dict[str, Any]:
    sources = cfg.get("sources") if isinstance(cfg.get("sources"), dict) else {}
    out: Dict[str, Any] = {}
    for key in SOURCE_KEYS:
        item = sources.get(key) if isinstance(sources.get(key), dict) else {}
        default = _FALLBACK_RULES["sources"][key]
        out[key] = {
            "report_area": _as_report_area(item.get("report_area"), key),
            "promise_row": _truthy(item.get("promise_row", default["promise_row"])),
            "promise_seat_no": _truthy(
                item.get("promise_seat_no", default["promise_seat_no"])
            ),
            "search_position": _truthy(
                item.get("search_position", default["search_position"])
            ),
            "note": str(item.get("note") or default["note"] or ""),
        }
    return out


def _templates(cfg: Dict[str, Any]) -> Dict[str, str]:
    templates = cfg.get("templates") if isinstance(cfg.get("templates"), dict) else {}
    return {
        key: (
            str(templates.get(key) or "").strip()
            or _FALLBACK_RULES["templates"][key]
        )
        for key in TEMPLATE_KEYS
    }


def _rules_enabled(cfg: Dict[str, Any]) -> bool:
    return _truthy(cfg.get("enabled", True))


# ==================== 模板渲染（占位符容错） ====================
class _SafeValues(dict):
    def __missing__(self, key: str) -> str:  # 未提供的占位符 → 空串
        return ""


def render_seat_template(template: str, **values: Any) -> str:
    """按配置模板出话术。

    - 占位符缺值（{area_note} 之类）→ 替换为空串，不留花括号；
    - 模板本身没有占位符 → 原样使用（老板就是要说这一句）；
    - 模板写坏了（大括号不配对）→ 原样返回，绝不因为配置就把回复搞挂。
    """
    text = str(template or "")
    if not text:
        return ""
    payload = _SafeValues(
        {key: ("" if value is None else str(value)) for key, value in values.items()}
    )
    try:
        out = text.format_map(payload)
    except Exception:
        out = text
    out = re.sub(r"[，,]{2,}", "，", out)
    out = re.sub(r"[，,、]\s*([。！？!])", r"\1", out)
    out = re.sub(r"[（(]\s*[）)]", "", out)
    out = re.sub(r"\s{2,}", " ", out)
    return out.strip(" ，,、；;：:")


# ==================== 货源推断（票务字段只用来推 source） ====================
def infer_seat_source(
    ticket_quote: Optional[Dict[str, Any]], rules: Optional[Dict[str, Any]] = None
) -> str:
    """推断这份报价属于哪类货源：owned / group / daipai / none / ""（推不出）。

    只看「票务给的标签」，不看配置；配置决定这类货源能不能说（以配置为准）。
    """
    if not isinstance(ticket_quote, dict):
        return ""
    policy = ticket_quote.get("seat_policy")
    policy = policy if isinstance(policy, dict) else {}

    # 1) 票务/档案显式给了货源：直接用
    for key in ("source", "goods_source", "ticket_source", "origin"):
        for holder in (policy, ticket_quote):
            val = str(holder.get(key) or "").strip().lower()
            if val in SOURCE_KEYS:
                return val

    # 2) 代拍标记：最明确
    if _truthy(ticket_quote.get("_daipai")):
        return "daipai"

    if not policy:
        return ""

    # 3) 老 seat_policy 的布尔字段（仅用于推断，不直接决定行为）
    if _truthy(policy.get("promise_row")) or _truthy(policy.get("promise_seat_no")):
        return "owned"
    if _truthy(policy.get("can_promise_row")) or _truthy(policy.get("can_promise_seat_no")):
        return "owned"
    mode = str(policy.get("area_disclosure") or "").strip().lower()
    if mode == "always":
        return "owned"
    if mode == "on_request":
        return "group"
    if mode == "never":
        return "daipai"
    if _truthy(policy.get("can_promise_area")):
        return "group"
    # 全 false 又没有货源标签：推不出，走老口径（保守拦强承诺、放行区域）
    return ""


def seat_source_config(
    ticket_quote: Optional[Dict[str, Any]], rules: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """这份报价生效的货源口径（source + 四项开关 + note）。"""
    cfg = get_seat_rules(rules)
    source = infer_seat_source(ticket_quote, cfg)
    sources = _sources(cfg)
    key = source or ""
    item = sources.get(key) if key else None
    if item is None:
        # 推不出货源：单排位一律不许承诺，区域交给票务老字段（见 check_area_disclosure）
        item = {
            "report_area": "always",
            "promise_row": False,
            "promise_seat_no": False,
            "search_position": not bool(
                isinstance(ticket_quote, dict) and ticket_quote.get("_daipai")
            ),
            "note": "",
        }
    return {"source": key, **item}


# ==================== 位置承诺闸 ====================
# 位置类词：词表 = area_words + position_words，只取「排 / 座 / 号 / 固定」这类
# 具体位置词。老板把「排」从词表里删掉，就不再识别排位承诺（配置即开关）。
_POSITION_MARKERS = ("排", "座", "号", "固定")

_PATTERN_CACHE: Dict[Tuple[str, ...], Tuple[Tuple[re.Pattern, ...], Tuple[re.Pattern, ...]]] = {}

# 安全重写时保留的区域 / 票面位置（只保留区域，不保留排位）
_AREA = re.compile(
    r"(?:内场|外场|看台|包厢|楼座|VIP\s*\d*|vip\s*\d+|\d{1,2}\s*区(?!域)|[A-Za-z]\s*区)"
)

# 安全重写时保留的价格（形如 ¥3800 / ¥3800一张 / 3800元）
_PRICE = re.compile(
    r"[¥￥]\s*\d+(?:[,.]\d+)?(?:\s*(?:元|块钱|一张|/张|每张))?"
    r"|\d{2,6}\s*(?:元|块钱|一张)"
)


def _position_lexicon(cfg: Dict[str, Any]) -> List[str]:
    """area_words + position_words 里的位置类词（排 / 座位 / 号座 / 固定）。"""
    raw = list(cfg.get("area_words") or []) + list(cfg.get("position_words") or [])
    out: List[str] = []
    for word in raw:
        text = str(word or "").strip()
        if not text or text in out:
            continue
        if any(marker in text for marker in _POSITION_MARKERS):
            out.append(text)
    return out


def _commitment_patterns(
    cfg: Dict[str, Any],
) -> Tuple[Tuple[re.Pattern, ...], Tuple[re.Pattern, ...]]:
    """按配置词表编译「强承诺 + 排位」两套识别正则（结果按词表缓存）。"""
    words = _position_lexicon(cfg)
    key = tuple(words)
    cached = _PATTERN_CACHE.get(key)
    if cached is not None:
        return cached

    row_words = [w for w in words if "排" in w]
    seat_words = [w for w in words if ("座" in w or "号" in w or "固定" in w)]
    strong: List[re.Pattern] = []
    row: List[re.Pattern] = []

    if row_words:
        # 3-8排 / 3～8排
        row.append(
            re.compile(
                rf"(?:\d{{1,3}}|[{_CN_NUM}]{{1,3}})\s*[-–—~～至到]\s*"
                rf"(?:\d{{1,3}}|[{_CN_NUM}]{{1,3}})\s*排"
            )
        )
        # 2排 / 第三排 / 前3排 / 前十排（排除排队/排行/排号/排长）
        row.append(
            re.compile(
                rf"(?:前\s*|第\s*)?(?:\d{{1,3}}|[{_CN_NUM}]{{1,3}})\s*排(?![队行号长])"
            )
        )

    if seat_words:
        # 2排5号：排位 + 座位号，属于具体位置承诺
        if row_words:
            strong.append(
                re.compile(rf"(?:\d{{1,3}}|[{_CN_NUM}]{{1,3}})\s*排\s*\d{{1,3}}\s*号")
            )
        strong.append(re.compile(r"\d{1,3}\s*号\s*座"))       # 5号座 / 5号座位
        strong.append(re.compile(r"\d{1,3}\s*座(?!椅)"))       # 5座（排除座椅）
        strong.append(re.compile(r"座位\s*号|座号"))           # 座位号 / 座号
        # 固定座位 / 固定座
        if any("固定" in w for w in words) or any("座位" in w for w in words):
            strong.append(re.compile(r"固定\s*座(?:位|号)?"))
        # 保证有位置 / 确保位置
        if any("位置" in w or "座位" in w for w in words):
            strong.append(re.compile(r"(?:保证|确保|包)\s*(?:有|能|给)?\s*(?:位置|座位)"))
        # 前排小号座位
        if any("小号" in w for w in words) or row_words:
            strong.append(re.compile(r"(?:前排)?\s*小号\s*(?:座位|位)?"))

    result = (tuple(strong), tuple(row))
    _PATTERN_CACHE[key] = result
    return result


def _first_hit(text: str, patterns) -> str:
    """返回最早出现的命中片段；同一位置时按传入顺序优先。"""
    best = ""
    best_pos = len(text) + 1
    for pattern in patterns:
        match = pattern.search(text)
        if match and match.start() < best_pos:
            best = match.group(0)
            best_pos = match.start()
    return best


def _seat_rewrite(text: str, cfg: Dict[str, Any], source: str, hit: str = "") -> str:
    """被拦后的安全话术：优先用配置模板；模板会丢价格时改成「原文减去排位」。

    老板可在「位置与话术规则」页改 templates.seat_rewrite。模板里若没写
    {price}，整句替换会把报价数字一起丢掉——这时退回外科手术式改写：
    只删掉命中的排位片段，价格、票面、区域、日期原样保留，再补一句随机说明。
    """
    price = _first_hit(text, (_PRICE,)).strip()
    area = _first_hit(text, (_AREA,)).strip().replace(" ", "")
    note = ""
    if source:
        note = str(_sources(cfg)[source].get("note") or "").strip()
    note = note or "具体排位随机，以实际出票为准"
    template = str(_templates(cfg).get("seat_rewrite") or "").strip()
    rewritten = (
        render_seat_template(
            template,
            price=price,
            area=area,
            note=note,
            area_note=note,
            face="",
            date="",
        )
        if template
        else ""
    )

    price_digits = re.sub(r"\D", "", price)
    loses_price = bool(price_digits) and price_digits not in re.sub(r"\D", "", rewritten or "")
    if not rewritten or loses_price:
        # 外科手术：只摘掉违规的排位/座位片段，其余原样保留
        clean = text
        if hit:
            clean = clean.replace(hit, "")
        clean = re.sub(r"[，,]{2,}", "，", clean).strip(" ，,。")
        if price_digits and price_digits not in re.sub(r"\D", "", clean):
            clean = _append_clause(clean, price) if clean else price
        if note and note[:4] not in clean and "随机" not in clean:
            clean = _append_clause(clean, note) if clean else note
        clean = re.sub(r"[，,]{2,}", "，", clean).strip(" ，,")
        rewritten = clean
    if rewritten and rewritten[-1] not in "。！？!":
        rewritten += "。"
    return rewritten


def check_seat_promise(
    reply: str,
    ticket_quote: Optional[Dict[str, Any]],
    rules: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, str, str]:
    """判断回复里的具体位置承诺是否允许（读配置，不看写死常量）。

    Args:
        reply: AI 准备发给客户的回复
        ticket_quote: 票务 /api/ask 结果（可带 seat_policy）
        rules: 引擎塞进来的配置（可选；None 时读进程缓存/内置默认）

    Returns:
        (allowed, reason, rewritten)
        - allowed=True 时 reason 为空、rewritten 为原文
        - allowed=False 时 reason 为 ``seat_promise:<命中片段>``，
          rewritten 为按 templates.seat_rewrite 生成的安全话术
    """
    text = (reply or "").strip()
    if not text:
        return True, "", text

    cfg = get_seat_rules(rules)
    guards = _guards(cfg)
    # enabled=false → 位置/区域两类闸门整体跳过；seat_promise=false → 只跳过位置闸
    if not _rules_enabled(cfg) or not guards["seat_promise"]:
        return True, "", text

    strong_patterns, row_patterns = _commitment_patterns(cfg)
    strong_hit = _first_hit(text, strong_patterns)
    row_hit = _first_hit(text, row_patterns)
    if not strong_hit and not row_hit:
        return True, "", text

    policy = None
    if isinstance(ticket_quote, dict):
        raw = ticket_quote.get("seat_policy")
        if isinstance(raw, dict):
            policy = raw

    source = infer_seat_source(ticket_quote, cfg)
    if source:
        source_cfg = _sources(cfg)[source]
        allow_row = bool(source_cfg["promise_row"])
        allow_seat_no = bool(source_cfg["promise_seat_no"])
    elif policy is not None:
        # 票务给了 seat_policy 但推不出货源（含空 {}）：保守处理，排位/座位号不承诺
        allow_row = False
        allow_seat_no = False
    else:
        # 老数据（没有 seat_policy）：只拦强承诺，单纯「X排」放行，避免误伤
        allow_row = True
        allow_seat_no = False

    if strong_hit:
        if allow_row and allow_seat_no:
            return True, "", text
    elif allow_row:
        return True, "", text

    hit = strong_hit or row_hit
    return False, f"seat_promise:{hit}", _seat_rewrite(text, cfg, source, hit=hit)


# ==================== 区域不主动披露（同行票 / 代拍） ====================
# 老板口径：同行票只说「SVIP 随机」「VIP 随机」；客户再追问，就问他大概想要什么位置，
# 看能不能找到；客户说随机就行，就随便拿一张。所以同行票默认 on_request
# （客户问了才报），代拍 never（一个字区域都不提）。这三档全在配置里。

# 回复里的区域表达：6区 / 12A段 / 内场 / 看台 / 3排
# VIP / SVIP 是票面档位，不是区域 —— 剥离区域时不能把票面一起删掉。
# （这是「回复里什么算区域」的形态识别，与配置的 area_words（客户问句用词）分开）
_AREA_PATTERNS = (
    re.compile(r"\d{1,2}\s*区(?!域)"),
    re.compile(r"\d{1,3}\s*[A-Za-z]?\s*段"),
    re.compile(r"内场|看台"),
    re.compile(rf"(?:前\s*|第\s*)?(?:\d{{1,3}}|[{_CN_NUM}]{{1,3}})\s*排(?![队行号长])"),
)

# 客户说「随机就行」——不再纠结位置，正常推进成单
_RANDOM_OK = (
    "随机", "都行", "无所谓", "随便", "你定", "看着办", "听你的", "都可以", "不限",
)

_RANDOM_NOTE = "位置随机，以实际出票为准"

_QUESTION_PROBE_CACHE: Dict[Tuple[str, ...], Optional[re.Pattern]] = {}

# 价格片段：¥3800 / 3800一张 / 3800元（不带单位的票面不在这里）
_PRICE_STRICT = re.compile(r"[¥￥]\s*\d+(?:[,.，]\d+)?(?:\s*(?:元|块钱|一张|/张|每张))?")
_PRICE_FRAGMENT = re.compile(
    r"(?<!\d)\d{2,6}(?:[,.，]\d{3})?\s*(?:元|块钱|一张|/张|每张)"
)


def _question_probe(cfg: Dict[str, Any]) -> Optional[re.Pattern]:
    """客户问句命中词：直接来自配置 area_words（老板增删即时生效）。"""
    words = tuple(str(w).strip() for w in (cfg.get("area_words") or []) if str(w).strip())
    if not words:
        return None
    if words in _QUESTION_PROBE_CACHE:
        return _QUESTION_PROBE_CACHE[words]
    parts: List[str] = []
    for word in words:
        escaped = re.escape(word)
        if "排" in word:
            # 「排」类词别把「排队/排骨/排练」当成问位置
            escaped = escaped.replace("排", "排(?![队单练期骨行])")
        parts.append(escaped)
    try:
        probe = re.compile("|".join(parts), re.IGNORECASE)
    except Exception:
        probe = None
    _QUESTION_PROBE_CACHE[words] = probe
    return probe


def _area_hits(text: str):
    """回复里所有区域片段，按出现位置排序，互相重叠的只留最早那个。"""
    spans = []
    for pattern in _AREA_PATTERNS:
        for match in pattern.finditer(text):
            start, end = match.span()
            if any(s <= start < e for s, e in spans):
                continue
            spans.append((start, end))
    spans.sort()
    return [(s, e, text[s:e].replace(" ", "")) for s, e in spans]


def _strip_area_tokens(text: str, spans) -> str:
    """删掉区域词和它两侧多余的分隔符，不留「， ，」/「位置分 、」。"""
    out = text
    for start, end, _ in sorted(spans, reverse=True):
        out = out[:start] + out[end:]
    out = re.sub(r"([，,、；;：:])\s*(?=[，,、；;：:])", "", out)
    out = re.sub(r"\s*([，,、；;：:])\s*", "，", out)
    out = re.sub(r"([，,、；;：:]){2,}", "，", out)
    # 区域删空后留下的残句：「位置分 、。」「位置、。」之类一并清掉
    out = re.sub(r"(?:位置|区域|场次)\s*分\s*[、，,]?\s*", "", out)
    out = re.sub(r"(?:位置|区域)\s*[、，,]?\s*(?=[。！？!]|$)", "", out)
    out = re.sub(r"[、，,]\s*(?=[。！？!])", "", out)
    out = out.replace("，。", "。").replace("，、", "，")
    out = out.strip(" ，,、；;：:。.")
    out = re.sub(r"^[的为在]", "", out)
    return out.strip()


def _first_price(text: str) -> str:
    match = _PRICE_STRICT.search(text or "") or _PRICE_FRAGMENT.search(text or "")
    if not match:
        return ""
    digits = re.sub(r"[^\d]", "", match.group(0))
    return digits


_SENTENCE_END = "。！？!?"


def _append_clause(text: str, extra: str) -> str:
    """把一句话接到正文后面。

    正文已经收句（问号/句号/感叹号）就另起一句，绝不拼出
    「你要哪一档？，位置随机安排」这种断句（线上实测出现过）。
    """
    clean = str(text or "").strip(" ，,")
    tail = str(extra or "").strip()
    if not clean:
        return tail
    if not tail:
        return clean
    if clean[-1] in _SENTENCE_END:
        return clean + tail
    return clean + "，" + tail


def _rewrite_area(text: str, spans, cfg: Optional[Dict[str, Any]] = None) -> str:
    """被拦后的安全话术：去掉区域，保留票面/价格/日期/随机说明（不新增任何数字）。

    随机说明的措辞取配置 sources.<source>.note（没有就用内置默认）。
    """
    clean = _strip_area_tokens(text, spans)

    price = _first_price(text)
    if price:
        # 价格数字原样保留，统一写成「¥X 一张」，避免「3800一张」被误读成票面
        frag = _PRICE_STRICT.search(clean) or _PRICE_FRAGMENT.search(clean)
        if frag:
            clean = clean[: frag.start()] + f"¥{price} 一张" + clean[frag.end():]
        elif not re.search(rf"(?<!\d){price}(?!\d)", clean):
            clean = _append_clause(clean, f"¥{price} 一张") if clean else f"¥{price} 一张"

    note = _RANDOM_NOTE
    if isinstance(cfg, dict):
        note = str(cfg.get("_source_note") or "").strip() or _RANDOM_NOTE

    if "以实际出票为准" in clean:
        pass
    elif "位置随机" in clean or "随机" in clean:
        clean = _append_clause(clean, "以实际出票为准") if clean else note
    else:
        clean = _append_clause(clean, note) if clean else note

    clean = re.sub(r"[，,]{2,}", "，", clean).strip(" ，,")
    # 剥掉区域后容易留下「…的，¥3800」这种悬空的「的」：只清理跟在标点后的那种，
    # 「有的，」这类正常口语不能动。
    clean = re.sub(r"(^|[，,、])\s*的\s*(?=[，,、。！？!]|$)", r"\1", clean)
    clean = re.sub(r"[，,]{2,}", "，", clean).strip(" ，,")
    # 剥掉区域后容易留下「…，和。」这种残句：把悬空的连词一并清掉
    clean = re.sub(r"[，,、]\s*(?:和|及|跟|与)\s*[。！？!]?$", "", clean).strip(" ，,")
    if clean and clean[-1] not in "。！？!":
        clean += "。"
    return clean


def check_area_disclosure(
    reply: str,
    ticket_quote: Optional[Dict[str, Any]],
    question: str = "",
    rules: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, str, str]:
    """判断回复里的「区域」能不能说（同行票不主动报区域，代拍一个字都不提）。

    口径全读配置：sources[source].report_area = always / on_request / never；
    「客户是不是先问了区域」用配置的 area_words 判断。

    Args:
        reply: AI 准备发给客户的回复
        ticket_quote: 票务 /api/ask 结果（可带 seat_policy）
        question: 客户这一句原话（判断他有没有先问区域/位置）
        rules: 引擎塞进来的配置（可选）

    Returns:
        (allowed, reason, rewritten)
        - allowed=True 时 reason 为空、rewritten 为原文
        - allowed=False 时 reason 为 ``area_disclosure:<区域片段>``
        - ticket_quote 没有 seat_policy（老数据）→ 一律放行
    """
    text = (reply or "").strip()
    if not text:
        return True, "", text

    cfg = get_seat_rules(rules)
    guards = _guards(cfg)
    # enabled=false → 跳过；area_disclosure=false → 区域想说什么说什么（老板自己认）
    if not _rules_enabled(cfg) or not guards["area_disclosure"]:
        return True, "", text

    # 只有「这一回合真的在报某一条票」时才管区域披露。
    # 清单/常识回合（catalog）说「位置分内场、看台」是在介绍场次，不是承诺某个位置；
    # 没有票/反问回合更没有位置可承诺。硬剥会把句式剥坏（「…680，和。」）。
    level = str((ticket_quote or {}).get("level") or "").strip().lower() if isinstance(ticket_quote, dict) else ""
    if level and level not in ("yes", "list"):
        return True, "", text

    policy = None
    if isinstance(ticket_quote, dict):
        raw = ticket_quote.get("seat_policy")
        if isinstance(raw, dict):
            policy = raw

    source = infer_seat_source(ticket_quote, cfg)
    if source:
        mode = _sources(cfg)[source]["report_area"]
        note = _sources(cfg)[source]["note"]
    elif policy is not None:
        # 推不出货源：尊重票务自己声明的区域口径；没声明就按 always（老口径放行）
        mode = str(policy.get("area_disclosure") or "always").strip().lower()
        if mode not in REPORT_AREA_VALUES:
            mode = "always"
        note = str(policy.get("note") or "") or _RANDOM_NOTE
    else:
        # 老数据：票务还没下发 seat_policy，放行，绝不误伤历史话术
        return True, "", text

    if mode == "always":
        return True, "", text

    spans = _area_hits(text)
    if not spans:
        return True, "", text

    if mode == "on_request":
        asked = str(question or "")
        if any(w in asked for w in _RANDOM_OK):
            # 客户已说「随机就行」：不再纠结位置，区域也不必报
            return False, f"area_disclosure:{spans[0][2]}", _rewrite_area(
                text, spans, {**cfg, "_source_note": note}
            )
        probe = _question_probe(cfg)
        if probe is not None and probe.search(asked):
            # 客户先问了区域/位置：可以报
            return True, "", text

    return False, f"area_disclosure:{spans[0][2]}", _rewrite_area(
        text, spans, {**cfg, "_source_note": note}
    )
