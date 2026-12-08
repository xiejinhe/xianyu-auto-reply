"""位置与话术规则配置（页面可配置，不写死在代码里）。

存储：xy_system_settings 的 key `ai.seat_rules`，值是 JSON 对象。
读写方式与 common/services/policy_kb.py 保持一致：
    读：select(SystemSetting.value).where(SystemSetting.key == ...)
    写：select(SystemSetting) 后更新 / 新增，最后 commit
读不到 / JSON 坏掉 / 数据库异常一律回内置默认值，绝不让接口 500。

规则涉及：
- 货源口径（owned 自有现货 / group 团票 / daipai 代拍 / none 无票）：能不能报区域、
  能不能承诺排数和座位号、能不能搜位置、备注
- 区域词表 / 位置问法词表（页面可增删）
- 报价与位置问答话术模板（{face} / {price} / {area} 占位）
- 闸门开关（价格、位置承诺、区域披露、图片价格、编造日期、违禁词、槽位冲突反问）
- 逐档报价（face_breakdown：问句词、价格词、反问/汇总话术、含糊词）
"""
from __future__ import annotations

import json
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from common.models.system_setting import SystemSetting

SEAT_RULES_KEY = "ai.seat_rules"
SEAT_RULES_DESCRIPTION = "位置与话术规则（货源口径/词表/模板/闸门开关），JSON 对象"

# 货源口径顺序，前端按这个顺序展示
SOURCE_KEYS = ("owned", "group", "daipai", "none")
REPORT_AREA_VALUES = ("always", "on_request", "never")
TEMPLATE_KEYS = (
    "group_quote_no_area",
    "group_quote_with_area",
    "daipai_quote",
    "position_ask_searchable",
    "position_ask_locked",
    "seat_rewrite",
)
GUARD_KEYS = (
    "price",
    "seat_promise",
    "area_disclosure",
    "image_price",
    "invented_day",
    "banned_words",
    # 客户问了多个日期/票面（票务 level=maybe）时，强制反问日期/票面、不许问张数。
    # 关掉即回到旧路径：模型自己理解，可能把「20号和21号」听成「两张」。
    "slot_conflict_clarify",
    # 客户问「上一轮那些票面分别是多少钱」时，逐档查价并汇总；关掉回旧路径。
    "face_price_breakdown",
)
# 话术变体骨架：报价 / 没票 / 需要澄清 三类，每类多套开头，同会话轮换
VARIANT_KEYS = ("quote", "none", "ask")

MAX_TEMPLATE_LEN = 2000
MAX_NOTE_LEN = 200
MAX_WORDS = 100
MAX_WORD_LEN = 20
MAX_VARIANT_LEN = 40
MAX_VARIANTS = 8
# 「不带前缀」的写法：页面里老板可以写「无」，接口直接传这些也算空串
NO_PREFIX_TOKENS = ("无", "（无）", "-", "(无)")
# VIP/SVIP 是票面档位（且不是所有明星都有），不是客户问句里的区域词。
# 存量配置的 area_words 里残留过这两个词，读取/保存时一律剔除；其它词表不动。
LEGACY_TIER_WORDS = frozenset({"vip", "svip"})

# 逐档报价：词表 / 文本字段清单（这些是配置，不是写死在代码里的逻辑）
FACE_BREAKDOWN_WORD_KEYS = ("question_keywords", "price_keywords", "vague_words")
FACE_BREAKDOWN_TEXT_KEYS = (
    "ask_day_reply",
    "summary_header",
    "price_line",
    "missing_suffix",
)


def default_seat_rules() -> dict:
    """内置默认规则（每次返回全新对象，避免调用方改到模块级缓存）。"""
    return {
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
            "区",
            "内场",
            "看台",
            "排",
            "座位",
            "位置",
            "靠前",
            "前面",
            "前排",
            "中间",
            "边上",
        ],
        "position_words": [
            "位置",
            "座位",
            "几区",
            "哪个区",
            "前排",
            "靠前",
            "前面",
            "中间",
            "边上",
            "好点",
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
        # 同会话轮换的开头骨架：空串表示不带前缀（直接说正文）。
        # 只换开头，价格/日期/票面/区域/随机说明全部原样保留。
        "variants": {
            "quote": ["有的，", "这个有货，", ""],
            "none": ["这个暂时没有，", "这边暂时没看到，", "说实话，这个暂时没有，"],
            "ask": ["这样，", "跟你说下，", ""],
        },
        # 逐档报价：这些是配置，不写死在代码里。
        # 默认值与改造前的线上行为逐字一致；「加多少」按老板口径 = 问卖价，
        # 所以同时放进问句词和价格词，单独出现也要识别成价格问句。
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


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if value is None or value == "":
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on", "是", "开", "开启"):
        return True
    if text in ("0", "false", "no", "off", "否", "关", "关闭"):
        return False
    return default


def _as_report_area(value: Any, source: str, default: str) -> str:
    """缺字段/空值补该货源默认；显式非法值回落：none → never，其它 → on_request。"""
    if value is None or value == "":
        return default
    text = str(value).strip().lower()
    if text in REPORT_AREA_VALUES:
        return text
    return "never" if source == "none" else "on_request"


def _is_legacy_tier_word(word: Any) -> bool:
    """仅识别完整的 VIP/SVIP（大小写不限）；「超级VIP」这类变体先不动。"""
    return str(word or "").strip().casefold() in LEGACY_TIER_WORDS


def _split_words(value: Any) -> Any:
    """词表原始项：字符串按分隔符拆，其余类型原样返回。"""
    if isinstance(value, str):
        return value.replace("\n", ",").replace("\r", ",").split(",")
    return value


def _has_legacy_tier_words(value: Any) -> bool:
    """原始词表里是否含遗留的 VIP/SVIP（用于判断是否需要一次性迁移）。"""
    items = _split_words(value)
    if not isinstance(items, (list, tuple, set)):
        return False
    return any(
        not isinstance(item, (dict, list, tuple, set, bytes))
        and _is_legacy_tier_word(item)
        for item in items
    )


def _as_words(value: Any, fallback: list[str], drop_legacy_tiers: bool = False) -> list[str]:
    """词表：字符串按分隔符拆、去空、去重、限长；类型不对回落默认。

    drop_legacy_tiers 只给 area_words 用：客户问句里的 VIP/SVIP 是票档不是区域。
    """
    items = _split_words(value)
    if not isinstance(items, (list, tuple, set)):
        return list(fallback)
    out: list[str] = []
    for item in items:
        if isinstance(item, (dict, list, tuple, set, bytes)):
            continue
        word = str(item or "").strip()
        if not word or (drop_legacy_tiers and _is_legacy_tier_word(word)):
            continue
        if word not in out:
            out.append(word[:MAX_WORD_LEN])
        if len(out) >= MAX_WORDS:
            break
    return out


def _as_templates(value: Any) -> dict:
    """模板：缺字段补默认，非法/空串回落默认，长度裁剪到 2000。"""
    fallback = default_seat_rules()["templates"]
    raw = value if isinstance(value, dict) else {}
    out: dict = {}
    for key in TEMPLATE_KEYS:
        text = raw.get(key)
        if not isinstance(text, str) or not text.strip():
            out[key] = fallback[key]
            continue
        out[key] = text.strip()[:MAX_TEMPLATE_LEN]
    return out


def _as_guards(value: Any) -> dict:
    fallback = default_seat_rules()["guards"]
    raw = value if isinstance(value, dict) else {}
    return {key: _as_bool(raw.get(key), fallback[key]) for key in GUARD_KEYS}


def _as_variants(value: Any) -> dict:
    """话术变体骨架：允许空串（代表不带前缀），按套数上限截断，全空回落默认。

    与 _as_words 的区别：这里空串是有意义的一项，不能当垃圾过滤掉。
    """
    fallback = default_seat_rules()["variants"]
    raw = value if isinstance(value, dict) else {}
    out: dict = {}
    for key in VARIANT_KEYS:
        items = raw.get(key)
        if isinstance(items, str):
            items = items.split("\n")
        if not isinstance(items, (list, tuple)):
            out[key] = list(fallback[key])
            continue
        cleaned: list[str] = []
        for item in items:
            if isinstance(item, (dict, list, tuple, set, bytes)):
                continue
            text = str(item if item is not None else "").strip()[:MAX_VARIANT_LEN]
            if text in NO_PREFIX_TOKENS:
                text = ""
            if text not in cleaned:
                cleaned.append(text)
            if len(cleaned) >= MAX_VARIANTS:
                break
        out[key] = cleaned or list(fallback[key])
    return out


def _as_face_breakdown(value: Any) -> dict:
    """逐档报价配置：开关 / 三组问法词 / 四段话术（这些是配置，不写死在代码里）。

    词表按通用词表规则去空去重；文本空串回落默认，保证线上不会因为老板清空
    某个字段就没话说。显式传空数组是有效的（等于关掉对应识别），不被改回默认。
    """
    fallback = default_seat_rules()["face_breakdown"]
    raw = value if isinstance(value, dict) else {}
    out: dict = {"enabled": _as_bool(raw.get("enabled"), fallback["enabled"])}
    for key in FACE_BREAKDOWN_WORD_KEYS:
        out[key] = _as_words(raw.get(key), fallback[key])
    for key in FACE_BREAKDOWN_TEXT_KEYS:
        text = raw.get(key)
        out[key] = (
            text.strip()[:MAX_TEMPLATE_LEN]
            if isinstance(text, str) and text.strip()
            else fallback[key]
        )
    return out


def _as_sources(value: Any) -> dict:
    fallback = default_seat_rules()["sources"]
    raw = value if isinstance(value, dict) else {}
    out: dict = {}
    for key in SOURCE_KEYS:
        item = raw.get(key)
        item = item if isinstance(item, dict) else {}
        base = fallback[key]
        note = item.get("note", base["note"])
        note = note.strip() if isinstance(note, str) else str(note or "")
        out[key] = {
            "report_area": _as_report_area(item.get("report_area"), key, base["report_area"]),
            "promise_row": _as_bool(item.get("promise_row"), base["promise_row"]),
            "promise_seat_no": _as_bool(item.get("promise_seat_no"), base["promise_seat_no"]),
            "search_position": _as_bool(item.get("search_position"), base["search_position"]),
            "note": note[:MAX_NOTE_LEN],
        }
    return out


def _as_version(value: Any) -> int:
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return 1
    return number if number >= 1 else 1


def _parse_json(raw: Any) -> Any:
    if isinstance(raw, (dict, list)):
        return raw
    if isinstance(raw, (bytes, bytearray)):
        try:
            raw = raw.decode("utf-8")
        except (UnicodeDecodeError, ValueError):
            return None
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except (ValueError, TypeError):
            return None
    return None


def normalize_seat_rules(raw: Any) -> dict:
    """容错规整：缺字段补默认、非法值回落、词表去空去重、模板裁剪。

    任何输入都返回完整规则结构，不抛异常；raw 可以是 dict 或 JSON 字符串。
    """
    data = _parse_json(raw)
    if not isinstance(data, dict):
        return default_seat_rules()
    defaults = default_seat_rules()
    return {
        "version": _as_version(data.get("version")),
        "enabled": _as_bool(data.get("enabled"), True),
        "sources": _as_sources(data.get("sources")),
        # 存量配置里的 VIP/SVIP 是票面档位，绝不能当客户问句的区域词
        "area_words": _as_words(
            data.get("area_words"), defaults["area_words"], drop_legacy_tiers=True
        ),
        "position_words": _as_words(data.get("position_words"), defaults["position_words"]),
        "templates": _as_templates(data.get("templates")),
        "guards": _as_guards(data.get("guards")),
        "variants": _as_variants(data.get("variants")),
        "face_breakdown": _as_face_breakdown(data.get("face_breakdown")),
    }


async def _migrate_legacy_tier_words(session: AsyncSession, normalized: dict) -> None:
    """存量 area_words 含 VIP/SVIP 时，把规整后的配置写回一次。

    只在库里确实还是旧值时写，避免每次读都 commit；任何异常都吞掉，
    读路径照常返回规整结果，绝不因为迁移失败影响客户回复。
    """
    try:
        result = await session.execute(
            select(SystemSetting).where(SystemSetting.key == SEAT_RULES_KEY)
        )
        record = result.scalar_one_or_none()
        if record is None:
            return
        current = record.value
        if not isinstance(current, (dict, list)):
            current = _parse_json(current)
        if not isinstance(current, dict) or not _has_legacy_tier_words(
            current.get("area_words")
        ):
            return
        record.value = json.dumps(normalized, ensure_ascii=False)
        await session.commit()
    except Exception:
        return


async def load_seat_rules(session: Optional[AsyncSession] = None) -> dict:
    """读规则；无 session、记录缺失、JSON 坏掉、任何异常都回默认值，绝不抛。"""
    if session is None:
        return default_seat_rules()
    try:
        result = await session.execute(
            select(SystemSetting.value).where(SystemSetting.key == SEAT_RULES_KEY)
        )
        raw = result.scalar_one_or_none()
    except Exception:
        return default_seat_rules()
    if raw is None:
        return default_seat_rules()
    if not isinstance(raw, (dict, list)):
        parsed = _parse_json(raw)
        if parsed is None:
            return default_seat_rules()
        raw = parsed
    legacy = isinstance(raw, dict) and _has_legacy_tier_words(raw.get("area_words"))
    normalized = normalize_seat_rules(raw)
    if legacy:
        # VIP/SVIP 已剔除：顺手写回，让 /seat-rules 页面也看到干净配置
        await _migrate_legacy_tier_words(session, normalized)
    return normalized


async def save_seat_rules(session: AsyncSession, rules: Any) -> dict:
    """normalize 后写库，返回保存后的规则；rules 不是对象时抛 ValueError。"""
    if isinstance(rules, str):
        parsed = _parse_json(rules)
        if parsed is None:
            raise ValueError("rules 不是合法 JSON")
        rules = parsed
    if not isinstance(rules, dict):
        raise ValueError("rules 必须是 JSON 对象")
    normalized = normalize_seat_rules(rules)
    payload = json.dumps(normalized, ensure_ascii=False)
    result = await session.execute(
        select(SystemSetting).where(SystemSetting.key == SEAT_RULES_KEY)
    )
    record = result.scalar_one_or_none()
    if record:
        record.value = payload
    else:
        session.add(
            SystemSetting(
                key=SEAT_RULES_KEY,
                value=payload,
                description=SEAT_RULES_DESCRIPTION,
            )
        )
    await session.commit()
    return normalized
