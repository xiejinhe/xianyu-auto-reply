"""AI 规则书：把写死在程序里的身份、语气、条条框框，变成老板能改的东西。

分三层，越往下越硬：

1. 身份 + 风格 + 字数：随便改。
2. 可调规则（引导下单、客服腔、砍价、表情……）：可以关、可以改文字。
3. 底线规则（价格只能来自本次报价、不许编场次、不许提成本、不许打包票）：
   只读。这几条一旦被删，AI 就会自己编价格，赔的是真金白银，所以锁死。

没有规则书的老账号，引擎仍走原来的硬编码人设，行为不变。
"""
from __future__ import annotations

import types
from contextvars import ContextVar
from typing import Any, Dict, List, Optional

MAX_IDENTITY = 1200
MAX_STYLE = 600
MAX_EXTRA_RULES = 30
MAX_EXTRA_RULE_LEN = 200
MAX_BANNED = 50
MAX_BANNED_LEN = 12
MIN_CHARS = 20
MAX_CHARS = 160

# 红线词默认值：开箱就能拦，但全部可在「AI 总控」里改。
# 闲鱼规则常变，所以不锁死——只留一份默认值，后台有「恢复默认」按钮。
DEFAULT_BANNED_WORDS: List[str] = [
    # 成本与内部信息
    "成本", "进价", "拿货价", "同行价", "加价", "毛利", "利润", "内部价", "票源",
    # 报价里没确认过的稀缺话术
    "就这一张", "就剩一张", "只剩一张", "仅剩一张", "最后一张",
    # 站外引流红线
    "微信", "微信号", "加微信", "留个微信", "手机", "手机号", "电话",
    "QQ", "qq", "支付宝", "银行卡", "转账", "红包", "二维码", "身份证",
    # 承诺类：说了等于给自己挖坑
    "保证有票", "百分百", "保真", "包退包换",
]

MAX_GLOBAL_BANNED = 200
MAX_GLOBAL_BANNED_LEN = 20


def normalize_banned_words(raw: Any, limit: int = MAX_GLOBAL_BANNED) -> List[str]:
    """把「逗号/顿号/换行分隔的文本」或列表，统一成干净的去重词表。"""
    if raw is None:
        return []
    items: List[str] = []
    if isinstance(raw, str):
        text = raw.replace("\r", "\n")
        for sep in ("，", "、", "；", ";", "\n"):
            text = text.replace(sep, ",")
        items = text.split(",")
    elif isinstance(raw, (list, tuple, set)):
        items = [str(chunk) for chunk in raw]
    else:
        items = [str(raw)]

    seen = set()
    out: List[str] = []
    for item in items:
        word = str(item or "").strip()
        if not word or len(word) > MAX_GLOBAL_BANNED_LEN or word in seen:
            continue
        seen.add(word)
        out.append(word)
        if len(out) >= limit:
            break
    return out


def banned_word_hit(text: str, words: Any) -> Optional[str]:
    """正文里命中任一红线词就返回那个词；没命中返回 None。"""
    body = str(text or "")
    if not body:
        return None
    for word in normalize_banned_words(words):
        if word in body:
            return word
    return None

DEFAULT_IDENTITY = (
    "你是闲鱼上一个真实卖演出票的票务，自己手里有票、也在同行群里调票。"
)

DEFAULT_STYLE = "说话像微信上打字：口语、简短、直接，不用书面语，不端着。"

# 底线规则：只读。UI 上打锁，不给开关。
LOCKED_RULES: List[Dict[str, str]] = [
    {
        "key": "price_source",
        "text": "价格只能来自【本次报价】：数字、票面、位置必须完全一致，不许打折、加价、凑整或编造。",
    },
    {
        "key": "no_invent",
        "text": "报价里没出现的日期、票面、区域、场次，一律不许报价，只能说“这个我帮你确认下”，绝不拿别的场次糊弄。",
    },
    {
        "key": "no_internal",
        "text": "绝不提成本、进价、拿货价、同行价、加价、毛利、利润、票源、群、后台、AI 这些内部信息。",
    },
    {
        "key": "no_promise",
        "text": "不承诺“保证有票”“百分百真票”“绝对能进场”，也不承诺具体发货时间。",
    },
    {
        "key": "ticket_basics",
        "text": "票面数字是面值不是售价；内场、看台、命名票这类区域或票档以【票务常识】为准。问“有哪些票面”只按【票务常识】说，一个不许漏、不许自己加，但绝不拿常识里的数字当报价。",
    },
]

# 可调规则：能关、能改文案。text 是给 AI 看的原话，label 是给人看的名字。
EDITABLE_RULES: List[Dict[str, Any]] = [
    {
        "key": "guide_close",
        "label": "报完价引导下单",
        "default": True,
        "text": "报完价顺势推一句：让客户在闲鱼直接拍下、要几张就拍几张；不许要手机号、微信号或任何站外联系方式。",
    },
    {
        "key": "one_question",
        "label": "一次只问一个问题",
        "default": True,
        "text": "信息不全就先问清楚，一次只问一个问题，不连着盘问。",
    },
    {
        "key": "no_service_tone",
        "label": "不用客服腔",
        "default": True,
        "text": "不说“亲”“您好”“请问有什么可以帮您”这类客服腔。",
    },
    {
        "key": "no_repeat",
        "label": "不复述、不分点",
        "default": True,
        "text": "不复述客户原话，不分点列条，不客套开场。",
    },
    {
        "key": "bargain",
        "label": "砍价不松口",
        "default": True,
        "text": "客户砍价就说已经是这个价、少不了，或“我去问下能不能再让点”，绝不自己降价。",
    },
    {
        "key": "off_topic",
        "label": "没把握就说确认下",
        "default": True,
        "text": "问到取票、物流、真假、座位图这类没把握的，只回“我帮你确认下”，不展开承诺。",
    },
    {
        "key": "emoji",
        "label": "允许带 1 个表情",
        "default": False,
        "text": "最多带一个表情，别堆表情。",
    },
    {
        "key": "address",
        "label": "可以对客户带称呼",
        "default": False,
        "text": "可以叫客户“哥”“姐”，不用“亲”“宝”“小主”。",
    },
]

EDITABLE_MAP = {item["key"]: item for item in EDITABLE_RULES}

# 风格预设：不是模板引擎，只是让老板一键起步，改完仍是自由文本。
STYLE_PRESETS: List[Dict[str, str]] = [
    {
        "label": "微信口语",
        "text": "说话像微信上打字：口语、简短、直接，不用书面语，不端着。",
    },
    {
        "label": "干脆利落",
        "text": "说话干脆，能一句说完不说两句，不寒暄、不铺垫，直接给结论。",
    },
    {
        "label": "热情一点",
        "text": "语气热络一点，像熟人帮忙找票，可以带点语气词，但不腻、不刷屏。",
    },
    {
        "label": "稳重专业",
        "text": "语气稳，像个做了很多年的老票务，不夸张、不吆喝，把信息说准。",
    },
]


def default_playbook() -> Dict[str, Any]:
    """全新规则书（账号没配过时用这个，不落库也能直接渲染）。"""
    return {
        "identity": DEFAULT_IDENTITY,
        "style": DEFAULT_STYLE,
        "max_chars": 40,
        "editable": {
            item["key"]: {"enabled": bool(item["default"]), "text": item["text"]}
            for item in EDITABLE_RULES
        },
        "extra_rules": [],
        "banned_phrases": [],
    }


def _clip(value: Any, limit: int) -> str:
    text = str(value or "").strip()
    return text[:limit]


def normalize_playbook(raw: Any) -> Dict[str, Any]:
    """把前端/数据库里的散装数据洗成固定结构，脏数据一律降级不报错。"""
    base = default_playbook()
    if not isinstance(raw, dict):
        return base

    identity = _clip(raw.get("identity"), MAX_IDENTITY)
    style = _clip(raw.get("style"), MAX_STYLE)
    base["identity"] = identity or DEFAULT_IDENTITY
    base["style"] = style or DEFAULT_STYLE

    try:
        chars = int(raw.get("max_chars") or 40)
    except Exception:
        chars = 40
    base["max_chars"] = max(MIN_CHARS, min(MAX_CHARS, chars))

    editable_raw = raw.get("editable")
    if isinstance(editable_raw, dict):
        for key, item in editable_raw.items():
            if key not in EDITABLE_MAP or not isinstance(item, dict):
                continue
            default_text = EDITABLE_MAP[key]["text"]
            text = _clip(item.get("text"), MAX_EXTRA_RULE_LEN) or default_text
            base["editable"][key] = {
                "enabled": bool(item.get("enabled", EDITABLE_MAP[key]["default"])),
                "text": text,
            }
    elif isinstance(editable_raw, list):
        # 兼容前端只传启用列表：["guide_close", "bargain"]
        enabled_keys = {str(k) for k in editable_raw}
        for key, item in base["editable"].items():
            item["enabled"] = key in enabled_keys

    extra = raw.get("extra_rules")
    if isinstance(extra, list):
        cleaned: List[str] = []
        for item in extra:
            text = _clip(item, MAX_EXTRA_RULE_LEN)
            if text:
                cleaned.append(text)
            if len(cleaned) >= MAX_EXTRA_RULES:
                break
        base["extra_rules"] = cleaned
    elif isinstance(extra, str):
        base["extra_rules"] = [
            _clip(line.strip(" -·\t"), MAX_EXTRA_RULE_LEN)
            for line in extra.splitlines()
            if line.strip()
        ][:MAX_EXTRA_RULES]

    banned = raw.get("banned_phrases")
    if isinstance(banned, list):
        cleaned_words: List[str] = []
        for item in banned:
            word = _clip(item, MAX_BANNED_LEN)
            if word and word not in cleaned_words:
                cleaned_words.append(word)
            if len(cleaned_words) >= MAX_BANNED:
                break
        base["banned_phrases"] = cleaned_words
    elif isinstance(banned, str):
        parts = [p.strip() for p in banned.replace("，", ",").replace("、", ",").split(",")]
        base["banned_phrases"] = [p for p in parts if p][:MAX_BANNED]

    return base


def is_blank_playbook(raw: Any) -> bool:
    """判断账号是否真的配过规则书（没配过就走老逻辑）。"""
    if not isinstance(raw, dict):
        return True
    for key in ("identity", "style"):
        if str(raw.get(key) or "").strip():
            return False
    if raw.get("extra_rules") or raw.get("banned_phrases"):
        return False
    if isinstance(raw.get("editable"), (dict, list)) and raw.get("editable"):
        return False
    return True


def build_playbook_sections(
    playbook: Any, chat_mode: str = "quote_guide"
) -> List[Dict[str, Any]]:
    """把规则书拆成分段文本，给后端拼 prompt、给前端做「它收到了什么」的展示。"""
    pb = normalize_playbook(playbook)
    mode = str(chat_mode or "quote_guide").strip().lower()
    quote_only = mode == "quote_only"

    sections: List[Dict[str, Any]] = []

    identity_lines = [pb["identity"]]
    if pb["style"]:
        identity_lines.append(pb["style"])
    identity_lines.append(f"每句话控制在 {pb['max_chars']} 字以内，1-2 句说完。")
    sections.append(
        {
            "key": "identity",
            "title": "它是谁 / 怎么说话",
            "text": "\n".join(identity_lines),
            "locked": False,
        }
    )

    sections.append(
        {
            "key": "locked",
            "title": "底线规则（锁死，不能改）",
            "text": "\n".join(
                f"{idx}. {item['text']}" for idx, item in enumerate(LOCKED_RULES, 1)
            ),
            "locked": True,
        }
    )

    rule_lines: List[str] = []
    for item in EDITABLE_RULES:
        state = pb["editable"].get(item["key"]) or {}
        if not state.get("enabled"):
            continue
        if item["key"] == "guide_close" and quote_only:
            # 只报价档位不引导下单，开关打开也不生效
            continue
        rule_lines.append(f"- {state.get('text') or item['text']}")
    if quote_only:
        rule_lines.append("- 这一档只报价：报完就结束，不引导下单，不问“要几张”，不推销。")
    if rule_lines:
        sections.append(
            {
                "key": "rules",
                "title": "行为准则（你改过的）",
                "text": "\n".join(rule_lines),
                "locked": False,
            }
        )

    if pb["extra_rules"]:
        sections.append(
            {
                "key": "extra",
                "title": "老板额外交代",
                "text": "\n".join(f"- {rule}" for rule in pb["extra_rules"]),
                "locked": False,
            }
        )

    if pb["banned_phrases"]:
        sections.append(
            {
                "key": "banned",
                "title": "这些词不许出现",
                "text": "、".join(pb["banned_phrases"]),
                "locked": False,
            }
        )

    return sections


def render_playbook(playbook: Any, chat_mode: str = "quote_guide") -> str:
    """拼成一段能直接塞进 system prompt 的文本。"""
    blocks: List[str] = []
    for section in build_playbook_sections(playbook, chat_mode):
        if section["key"] == "identity":
            blocks.append(section["text"])
        else:
            blocks.append(f"【{section['title']}】\n{section['text']}")
    return "\n\n".join(blocks)


def rules_catalog() -> Dict[str, Any]:
    """给前端 / 后端预览用的规则清单。"""
    return {
        "locked": LOCKED_RULES,
        "editable": [
            {
                "key": item["key"],
                "label": item["label"],
                "text": item["text"],
                "default": item["default"],
            }
            for item in EDITABLE_RULES
        ],
        "style_presets": STYLE_PRESETS,
        "limits": {
            "max_identity": MAX_IDENTITY,
            "max_style": MAX_STYLE,
            "max_extra_rules": MAX_EXTRA_RULES,
            "max_extra_rule_len": MAX_EXTRA_RULE_LEN,
            "max_banned": MAX_BANNED,
            "max_banned_len": MAX_BANNED_LEN,
            "min_chars": MIN_CHARS,
            "max_chars": MAX_CHARS,
        },
        "defaults": {
            "identity": DEFAULT_IDENTITY,
            "style": DEFAULT_STYLE,
            "max_chars": 40,
        },
    }


def banned_phrases_hit(text: str, playbook: Any) -> Optional[str]:
    """检查回复里有没有老板禁用的词，命中就返回那个词。"""
    pb = normalize_playbook(playbook)
    content = str(text or "")
    for word in pb["banned_phrases"]:
        if word and word in content:
            return word
    return None


# 报价事件审计：把当前报价回合的 quote_id 放进 ContextVar，guard_ticket_reply
# 拦截时由 note_quote_guard_block 记下原因，调用方随后回写 xy_quote_events。
# 只影响绑了上下文的报价回合，普通 AI 调用完全无感。
_quote_guard_ctx: ContextVar[Optional[Dict[str, str]]] = ContextVar(
    "xy_quote_guard_ctx", default=None
)


def bind_quote_guard(quote_id: str):
    return _quote_guard_ctx.set({"quote_id": str(quote_id or ""), "reason": ""})


def unbind_quote_guard(token) -> None:
    try:
        _quote_guard_ctx.reset(token)
    except (ValueError, RuntimeError):
        pass


def note_quote_guard_block(reason: str) -> None:
    """guard_ticket_reply 拦截时记录原因（无绑定上下文时是 no-op）。"""
    ctx = _quote_guard_ctx.get()
    if ctx is not None and ctx.get("quote_id"):
        ctx["reason"] = str(reason or "")[:128]


def consume_quote_guard_block() -> tuple[str, str]:
    """取出并清空当前回合的 guard 结果，返回 (quote_id, reason)。"""
    ctx = _quote_guard_ctx.get()
    if ctx is None:
        return "", ""
    quote_id = ctx.get("quote_id", "")
    reason = ctx.get("reason", "")
    ctx["reason"] = ""
    return quote_id, reason


def install_quote_guard_hook(engine: Any) -> None:
    """在 AI 引擎实例上透明挂 guard 审计钩子（幂等）。

    只包装实例方法，不改 ai_reply_engine.py：原函数的参数、返回值、行为全部保留，
    仅在 guard 拦截时把原因写进当前报价回合的 ContextVar。未绑定上下文时无副作用。
    """
    original = getattr(engine, "guard_ticket_reply", None)
    if original is None or getattr(original, "_xy_quote_audit", False):
        return

    def wrapped(reply, ticket_quote, playbook=None, question="", extra_forbidden=None):
        final, passed, reason = original(
            reply, ticket_quote, playbook,
            question=question, extra_forbidden=extra_forbidden,
        )
        if not passed:
            note_quote_guard_block(reason)
        return final, passed, reason

    wrapped._xy_quote_audit = True
    engine.guard_ticket_reply = types.MethodType(wrapped, engine)


def render_ticket_quote(quote: Any, question: str = "") -> str:
    """把票务 /api/ask 的结果变成 prompt 里唯一的价格来源。

    websocket 引擎和后台试跑共用这一段，避免两边报价口径不一致。
    """
    if not isinstance(quote, dict) or quote.get("_no_source"):
        return (
            "【本次报价】\n"
            "（没有查到可出票源）禁止报任何价格、禁止编造场次和库存。"
            "客户问价也只能说类似“这个我帮你确认下，稍等我回你”。"
        )

    reply = str(quote.get("reply") or quote.get("answer") or "").strip()
    level = str(quote.get("level") or "")
    money = quote.get("quote") if isinstance(quote.get("quote"), dict) else {}
    # 只有确定能报的档位才输出价格事实：yes，或代拍的 list。
    # maybe/catalog/vague/no/near 只是反问/清单/推荐，quote 里就算残留数字也不是确价。
    is_daipai = bool(quote.get("_daipai"))
    price_confirmable = level == "yes" or (level == "list" and is_daipai)

    lines = [f"客户问题：{question}"] if question else []
    if reply:
        # 只把现成话术当「参考说法」，不当标准答案。之前写的是"可复述，不许改意思"，
        # 模型就直接照抄，导致「走 AI 和没走 AI 回复一模一样」。
        # 现在明确要求：用你自己的话说，只有数字/票面/位置不能变。
        lines.append(f"参考话术（仅供理解，别照抄，用你自己的口吻重写）：{reply}")
    lines.append(f"可报性：{level or 'unknown'}")
    if price_confirmable:
        if money:
            unit = money.get("unit")
            total = money.get("total")
            qty = money.get("qty")
            if unit is not None:
                lines.append(f"对客单价：{unit} 元/张")
            if qty:
                lines.append(f"本次数量：{qty} 张" + (f"，总价：{total} 元" if total else ""))
        # 代拍：明确写出可还价区间，避免 AI 把「对客单价」当死数或不知道下限
        if is_daipai:
            mn, mx = quote.get("_daipai_min"), quote.get("_daipai_max")
            if mn is not None and mx is not None:
                lines.append(f"先报 {mx}，客户还价可让到 {mn}，但不低于 {mn}；一次只报一个数。")
        face_value = quote.get("faceValue")
        # 客户明确报了票面时，best 可能来自整张价目表给出别的票面价（「20号980」写出 680），
        # 这种对不上客户票面的数字绝不能当事实写进 prompt。
        intent = quote.get("intent") if isinstance(quote.get("intent"), dict) else {}
        asked_faces = [str(x) for x in (intent.get("faces") or [])]
        if face_value and (not asked_faces or str(face_value) in asked_faces):
            lines.append(f"票面：{face_value} 元")
        if quote.get("where"):
            lines.append(f"位置：{quote['where']}")

    knowledge = quote.get("knowledge") if isinstance(quote, dict) else None
    kb_lines: List[str] = []
    if isinstance(knowledge, dict):
        faces = [str(x) for x in (knowledge.get("faces") or []) if str(x).isdigit()]
        areas = [str(x) for x in (knowledge.get("areas") or []) if str(x)]
        tiers = [str(x) for x in (knowledge.get("tiers") or []) if str(x)]
        days = [str(x) for x in (knowledge.get("days") or []) if str(x).isdigit()]
        if faces:
            kb_lines.append("票面（面值，不是售价）：" + "、".join(faces))
        if areas:
            kb_lines.append("区域/位置类型：" + "、".join(areas))
        if tiers:
            kb_lines.append("文字票档：" + "、".join(tiers))
        if days:
            kb_lines.append("场次日期：" + "、".join(d + "号" for d in days))
        if kb_lines:
            kb_lines.append(
                "客户问“有哪些票面/什么档位”时按这份常识回答；"
                "但这份常识不是报价，绝不能把里面的数字当售价报给客户。"
            )
            kb_lines.append(
                "场次日期清单只是演出资料，不代表客户已经定了哪天；"
                "客户没说日期时，不许自己从这份清单里挑一天写进回复。"
            )

    if level == "no":
        lines.append("结论=没有：如实说没看到这个票，可以帮客户盯着，绝不许报任何价格。")
    elif level in ("maybe", "near"):
        lines.append(
            "结论=不确定或只能推荐相近位置：必须保留“我确认下/要不要”的不确定语气，"
            "不能拍胸口保证就是这个位置这个价。"
        )
    elif price_confirmable:
        if is_daipai:
            lines.append("结论=可接单：可以按上面的帮抢价回复，但不承诺百分百抢到。")
        else:
            lines.append("结论=确定有：可以直接报这个价，并引导客户拍下。")

    if price_confirmable:
        lines.append(
            "只有本回合【本次报价】里确认过的日期/票面/位置才算事实；"
            "上面的场次日期清单只是背景资料，不许替客户挑一天报。"
        )
    else:
        lines.append(
            "本回合没有确定报价，禁止报任何价格：只能回答清单、反问或如实说没有；"
            "禁止出现 ¥、元、块钱、一张多少钱这类价格说法，也不要催客户直接拍下。"
            "客户没说的日期不许自己挑，结尾只追问日期或票面。"
        )

    quote_block = "【本次报价（唯一价格来源）】\n" + "\n".join(lines)
    if kb_lines:
        return "【票务常识（帮你听懂客户，不是报价）】\n" + "\n".join(kb_lines) + "\n\n" + quote_block
    return quote_block


def build_sample_quote(
    date: str = "",
    face: str = "",
    price: Any = None,
    where: str = "",
    level: str = "yes",
) -> Dict[str, Any]:
    """后台试跑用的模拟报价：老板填日期/票面/价格/位置，拼成票务那套结构。"""
    date = _clip(date, 40)
    face = _clip(face, 20)
    where = _clip(where, 60)
    lv = str(level or "yes").strip().lower()
    if lv not in ("yes", "maybe", "near", "no"):
        lv = "yes"

    try:
        price_num = int(float(price)) if price not in (None, "") else 0
    except Exception:
        price_num = 0

    if lv == "no":
        return {
            "reply": f"{date} {face}的没看到有票".strip(),
            "level": "no",
            "quote": {},
            "faceValue": int(face) if str(face).isdigit() else None,
            "where": where,
        }

    head = " ".join(p for p in (date, f"{face}的" if face else "") if p).strip()
    bits = [head] if head else []
    if price_num:
        bits.append(f"{price_num}一张")
    if where:
        bits.append(where)
    reply = "，".join(bits) or "有票"
    if lv in ("maybe", "near"):
        reply = f"{reply}，这个我得再跟你确认下"

    return {
        "reply": reply,
        "level": lv,
        "quote": {"unit": price_num, "qty": 1, "total": price_num} if price_num else {},
        "faceValue": int(face) if str(face).isdigit() else None,
        "where": where,
    }
