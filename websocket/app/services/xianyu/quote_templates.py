"""票务报价话术模板（不依赖 AI）。

为什么要有这个模块：
1. 老板不想接 AI 时，也要能「客户问价 -> 查价 -> 自动回复」。
2. 同一条话术反复发，是闲鱼风控最容易抓的特征之一。这里按同一份报价
   轮换多套说法，价格数字全部来自票务系统，模板只换外壳、绝不改数字。
3. 老板可以自己加话术：自定义模板存在账号 metadata 的 quote_templates，
   在后台「话术模板」页面维护，运行时与内置模板混着用。

硬约束（改这个文件的人请务必遵守）：
- 只从票务返回的原文里"抠核心句"（{core}），不自己拼票面/位置/价格。
  票务的 faceValue 是"最佳候选的票面"，不一定是客户问的那个票面；
  自己拼会把 980 的票写成 680，属于报错价，绝对不能发生。
- 不做任何加减乘除，不按"议价"打折。
- level=maybe 必须保留「要确认」，level=no 不能包装成有票。
- 场景补充（连座/单张/砍价…）只加"怎么服务"的话，不引入任何新价格数字。
"""
from __future__ import annotations

import random
from typing import Any, Optional
from common.services.quote_template_catalog import (  # noqa: F401
    BUILTIN_CATALOG,
    LEVELS,
    LEVEL_LABELS,
    SCENES,
    SCENE_LABELS,
)


# 同一会话最近用过的模板，避免连着复读
_last_pick: dict[tuple[str, str], tuple[str, list[int]]] = {}
_MAX_TRACKED = 2000

# ==================== 场景识别 ====================
# 客户问法不一样，回法也该不一样：问连座的说连号，问单张的说单张。
# 只做"话术补充"，不参与算价。
_SCENE_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("multi_seat", (
        "连坐", "连座", "连着", "连号", "挨着", "一起坐", "坐一起",
        "两连", "三连", "四连", "二连", "五连",
    )),
    ("single", ("单张", "就一张", "只要一张", "单人", "单机", "单张票", "一张")),
    ("bargain", ("便宜", "优惠", "少点", "能少", "打折", "最低", "实价", "砍价", "刀")),
    ("delivery", ("怎么取", "出票", "什么时候给", "电子票", "纸质", "发货", "快递", "怎么拿")),
    ("authentic", ("真票", "保真", "真假", "真的吗", "是真的", "正规", "靠不靠谱", "靠谱", "能验", "实名")),
    ("position", ("内场", "看台", "前排", "靠前", "第几排", "哪个区")),
)
_SCENE_ORDER = ("multi_seat", "single", "bargain", "delivery", "authentic", "position")

# 票务 yes 原文固定结构：「有的，{核心}，要的话我帮您留。」
_OPENERS = ("有的亲，", "有的，", "有票，", "还有票，")
_CLOSERS = (
    "，要的话我帮您留。", "，要的话我帮您留",
    "，需要我帮您锁一张吗？", "，需要我帮您锁一张吗",
    "，要几张？", "，给您留一张？", "，现货可发，要吗？",
    # maybe 的确认句也要剥掉，否则会拼出"…可以吗？，我再确认…"这种重复
    "，我确认下落单再回您，可以吗？", "，我确认下落单再回您",
    "，我核一下位置，稍等回您。", "，我先跟票务确认下，马上回您。",
)


def detect_scenes(question: str) -> list[str]:
    """识别客户问法里的场景，返回按优先级排好的场景名。"""
    t = str(question or "")
    if not t:
        return []
    hits = [name for name, kws in _SCENE_RULES if any(k in t for k in kws)]
    return [s for s in _SCENE_ORDER if s in hits]


def _strip_core(raw: str) -> str:
    """把票务原文的客套开头/结尾剥掉，只留核心句（位置、票面、价格原样）。"""
    s = str(raw or "").strip()
    for p in _OPENERS:
        if s.startswith(p):
            s = s[len(p):]
            break
    for suf in _CLOSERS:
        if s.endswith(suf):
            s = s[:-len(suf)]
            break
    return s.strip("，。 　")


def _pick(
    key: str, options: list[str], fingerprint: str, namespace: str = "tpl"
) -> Optional[str]:
    """在 options 里挑一条，避开最近用过的几条，别连着复读。"""
    pool = [(i, s) for i, s in enumerate(options) if s]
    if not pool:
        return None
    last = _last_pick.get((key, namespace))
    recent: list[int] = last[1] if last and last[0] == fingerprint else []
    choices = [p for p in pool if p[0] not in recent] or pool
    idx, text = random.choice(choices)
    recent = (recent + [idx])[-3:]
    if len(_last_pick) > _MAX_TRACKED:
        _last_pick.clear()
    _last_pick[(key, namespace)] = (fingerprint, recent)
    return text


def _custom_items(custom: Any) -> tuple[str, list[dict]]:
    """规整前端传来的自定义模板配置。"""
    if not isinstance(custom, dict):
        return "extend", []
    mode = "replace" if str(custom.get("mode") or "") == "replace" else "extend"
    items = []
    for it in custom.get("items") or []:
        if not isinstance(it, dict):
            continue
        if it.get("enabled") is False:
            continue
        level = str(it.get("level") or "").strip().lower()
        scene = str(it.get("scene") or "general").strip()
        content = str(it.get("content") or "").strip()
        if level in LEVELS and scene in SCENES and content:
            items.append({"level": level, "scene": scene, "content": content})
    return mode, items


def _has_core(text: str) -> bool:
    return "{core}" in str(text or "")


def _pool(level: str, scenes: list[str], custom: Any) -> list[str]:
    """取当前 level 可用的「完整模板」池：自定义优先，内置兜底。

    只有含 {core} 的才算完整模板；不含的（如"连座我帮您挑挨着的"）只能当后缀，
    否则会出现"只回了补充句、价格却没发"的致命问题。
    """
    mode, items = _custom_items(custom)
    builtin_map = BUILTIN_CATALOG.get(level) or {}

    def usable(text: str) -> bool:
        # no 是整句（本来就没有核心句），其余必须有 {core}
        return bool(text) and (level == "no" or _has_core(text))

    pool: list[str] = []
    for scene in list(scenes) + ["general"]:
        for it in items:
            if it["level"] == level and it["scene"] == scene and usable(it["content"]):
                pool.append(it["content"])
        pool.extend(s for s in (builtin_map.get(scene) or ()) if usable(s))
    if not pool:
        pool.extend(s for s in (builtin_map.get("general") or ()) if usable(s))

    if mode == "replace":
        custom_set = {it["content"] for it in items if it["level"] == level and usable(it["content"])}
        custom_only = [s for s in pool if s in custom_set]
        return custom_only or [s for s in (builtin_map.get("general") or ()) if usable(s)]
    # extend：自定义权重高一点（各出现两次），避免被内置淹没
    custom_set = {it["content"] for it in items if it["level"] == level and usable(it["content"])}
    return [s for s in pool if s in custom_set] * 2 + list(pool)


def _tail_pool(level: str, scene: str, custom: Any) -> list[str]:
    """场景后缀池：内置的场景话术 + 自定义里不带 {core} 的场景话术。"""
    out: list[str] = []
    _, items = _custom_items(custom)
    for it in items:
        if (
            it["level"] == level
            and it["scene"] == scene
            and not _has_core(it["content"])
        ):
            out.append(it["content"])
    builtin_map = BUILTIN_CATALOG.get(level) or {}
    out.extend(s for s in (builtin_map.get(scene) or ()) if not _has_core(s))
    return out


def _fill(template: str, core: str, tail: str) -> str:
    """把 {core} 填进模板；有场景后缀时插在核心句后面。"""
    tpl = str(template or "").strip()
    if "{core}" not in tpl:
        return tpl
    pre, post = tpl.split("{core}", 1)
    middle = core.rstrip("，。 　")
    if tail:
        middle = f"{middle}，{tail.strip('，。 　')}"
        if middle.endswith(("？", "?", "！", "!")):
            post = post.lstrip("，, ")
    return f"{pre}{middle}{post}"


def build_template_reply(
    ticket: dict,
    *,
    key: str = "",
    question: str = "",
    custom: Any = None,
) -> str:
    """根据票务结果生成一句对客话术。

    Args:
        ticket: 票务 /api/ask 的返回（含 reply/answer、level）
        key: 轮换去重键，一般用 f"{cookie_id}:{chat_id}"
        question: 客户原话，用于识别连座/单张/砍价等场景，只影响话术外壳
        custom: 账号自定义模板 {mode: extend|replace, items: [{level, scene, content}]}

    Returns:
        可直接发送的文本；无法安全改写时退回票务原文。
    """
    if not isinstance(ticket, dict):
        return ""
    raw = str(ticket.get("reply") or ticket.get("answer") or "").strip()
    if not raw:
        return ""

    level = str(ticket.get("level") or "").strip().lower()
    # 列表/多行：票务在逐场罗列，套模板会丢信息，原样发
    if level == "list" or "\n" in raw:
        return raw

    # near 结构特殊（"您要的X没看到，Y有…"），改写容易丢价格，原样发
    if level == "near":
        return raw

    scenes = detect_scenes(question)
    core = _strip_core(raw)
    fingerprint = f"{level}|{core}"

    # no 没有核心句，直接用整句模板
    if level == "no":
        pool = _pool("no", scenes, custom)
        return _pick(key, pool, fingerprint, namespace="no") or raw

    if not core:
        return raw

    pool = _pool(level, scenes, custom)
    if level == "maybe":
        tpl = _pick(key, pool, fingerprint, namespace="maybe") or raw
        return _fill(tpl, core, "")

    # yes：模板 + 场景后缀（后缀只补服务话术）
    tpl = _pick(key, pool, fingerprint, namespace="yes")
    if not tpl:
        return raw
    # 模板本身已经是"连座/单张"专用句时，不再追加同场景后缀，免得一句话问两遍
    scene_tpl = set()
    for scene in scenes:
        for it in (_custom_items(custom)[1] or []):
            if it["level"] == "yes" and it["scene"] == scene and _has_core(it["content"]):
                scene_tpl.add(it["content"])
        scene_tpl |= {s for s in (BUILTIN_CATALOG.get("yes", {}).get(scene) or ()) if _has_core(s)}
    if tpl in scene_tpl:
        return _fill(tpl, core, "")
    tail = ""
    for scene in scenes:
        options = _tail_pool("yes", scene, custom)
        if options:
            tail = _pick(key, options, fingerprint, namespace=f"tail:{scene}") or ""
            if tail:
                break
    return _fill(tpl, core, tail)
