"""
票务问价桥（练习模式）：闲鱼客户问价 -> 票务系统 /api/ask -> 拿到对客报价。

设计原则：
1. 闲鱼侧不配任何 AI Key，算价/润色全在票务系统做。
2. 默认 DRY RUN：只把「本来要回的话」写进消息日志 + 控制台，不真的发给客户。
3. 模板自动识别：拿「客户问题 + 闲鱼商品标题」去票务系统匹配模板（蔡徐坤/容祖儿/边伯贤…）。
   客户只说「1788 多少钱」时，靠商品标题里的明星名判断查哪场；
   TICKET_BRIDGE_TEMPLATE_NAME 作为兜底（匹配不到时用）。
4. 任何异常都吞掉，绝不影响原有自动回复链路。

配置写在 websocket/.env（pydantic 从 .env 读，业务代码必须走 get_settings()）：
    TICKET_BRIDGE_ENABLED=true
    TICKET_BRIDGE_DRY_RUN=true
    TICKET_BRIDGE_URL=http://127.0.0.1:4000
    TICKET_BRIDGE_TEMPLATE_NAME=蔡徐坤      # 兜底模板
    TICKET_BRIDGE_TIMEOUT=12
"""
from __future__ import annotations

import asyncio
import re
import time
from datetime import datetime
from typing import Any, Optional

import httpx
from loguru import logger

from app.core.config import get_settings

# 模板列表轻量缓存：30 秒拉一次，避免每条消息都请求
_tpl_cache: dict[str, Any] = {"list": [], "ts": 0.0}
_tpl_lock = asyncio.Lock()

# 问价结果缓存：同一条消息会先被票务桥查一次、再被 AI 查一次，缓存 45 秒省一次请求
_ask_cache: dict[tuple[str, str, str, bool], tuple[float, dict[str, Any]]] = {}
_ASK_CACHE_TTL = 45.0

# 城市/演出常用前缀，匹配明星名时剥掉，避免「香港容祖儿」只认「容祖儿」
_CITY_PREFIX = "香港|澳门|深圳|广州|上海|北京|台北|高雄|新加坡|曼谷|吉隆坡|清远|珠海|佛山|东莞"
# 人名/团名以外的干扰词，不能当明星关键词
_STOP_WORDS = {"演唱会", "门票", "现场", "代拍", "出票", "收票", "总价", "价格", "票面", "内场", "看台", "连坐", "单张"}


def _normalize_quote_event(data: dict[str, Any], question: str, template_id: str) -> None:
    """把 /api/ask 新增的 quote_id/event 规整到结果顶层，供审计表落库。

    票务字段可能用 camelCase 或放在嵌套 data 里，这里做宽松兜底；
    缺 event 时用本回合已有信息拼一个最小事件，保证审计链路不因老版本接口断开。
    """
    nested = data.get("data") if isinstance(data.get("data"), dict) else {}
    qid = data.get("quote_id") or nested.get("quote_id") or ""
    event = data.get("event") if isinstance(data.get("event"), dict) else None
    if event is None and isinstance(nested.get("event"), dict):
        event = nested["event"]
    if not qid and isinstance(event, dict):
        qid = event.get("quote_id") or ""

    if not isinstance(event, dict):
        event = {}
    money = data.get("quote") if isinstance(data.get("quote"), dict) else {}
    facts = event.get("facts") if isinstance(event.get("facts"), dict) else {}
    event = {
        "template_id": str(event.get("template_id") or template_id or ""),
        "question": str(event.get("question") or question or ""),
        "facts": facts,
        "level": str(event.get("level") or data.get("level") or ""),
        "hit_source": str(event.get("hit_source") or data.get("hitSource") or ""),
        "cost_price": event.get("cost_price", data.get("costPrice")),
        "sale_price": event.get("sale_price", data.get("salePrice", money.get("unit"))),
        "qty": event.get("qty", data.get("qty") or money.get("qty") or 0),
        "total_price": event.get("total_price", data.get("totalPrice", money.get("total"))),
        "markup_rule_id": str(event.get("markup_rule_id") or data.get("markupRuleId") or ""),
        "rule_summary": str(event.get("rule_summary") or data.get("ruleSummary") or ""),
        "ask_at": event.get("ask_at") or data.get("askAt") or datetime.now().replace(microsecond=0),
    }
    data["quote_id"] = str(qid or "")
    data["event"] = event


def _clean_name(name: str) -> str:
    s = re.sub(rf"^(?:{_CITY_PREFIX})", "", (name or "").strip())
    s = re.sub(r"[🛫🈲‼️🔥✈️🚫\s]", "", s)
    s = re.sub(r"(现场群|粉丝群|其他|群)$", "", s)
    return s.strip()


def _keywords_of(tpl: dict[str, Any]) -> list[str]:
    """模板名 + 手填 keyword，都当作可匹配的明星关键词。"""
    out: list[str] = []
    name = _clean_name(str(tpl.get("name") or ""))
    if len(name) >= 2:
        out.append(name.lower())
    # 「香港蔡徐坤」剥城市后取中文主体，取前 2/3 字（群里常简称）
    cn = re.sub(r"[a-z]", "", name, flags=re.I)
    if len(cn) >= 2:
        out.append(cn.lower())
        if len(cn) > 2:
            out.append(cn[:2].lower())
            if len(cn) > 3:
                out.append(cn[:3].lower())
    for w in re.findall(r"[a-zA-Z]{3,}", name):
        out.append(w.lower())
    for kw in re.split(r"[\s,，、/|;；]+", str(tpl.get("keyword") or "")):
        kw = kw.strip().lower()
        if len(kw) >= 2 and kw not in _STOP_WORDS:
            out.append(kw)
    return sorted(set(out), key=len, reverse=True)


async def _load_templates(client: httpx.AsyncClient, cfg) -> list[dict[str, Any]]:
    """拉模板列表，30 秒缓存一次。"""
    now = time.time()
    if _tpl_cache["list"] and now - _tpl_cache["ts"] < 30:
        return _tpl_cache["list"]
    resp = await client.get(
        cfg.ticket_bridge_url.rstrip("/") + "/api/templates",
        timeout=cfg.ticket_bridge_timeout,
    )
    resp.raise_for_status()
    data = resp.json()
    if not data.get("ok"):
        raise RuntimeError("票务系统 /api/templates 返回失败")
    tpls = data.get("templates") or []
    _tpl_cache["list"] = tpls
    _tpl_cache["ts"] = now
    return tpls


def _pick_template(question: str, hint: str, templates: list[dict[str, Any]], fallback: str) -> Optional[dict[str, Any]]:
    """
    从「客户问题 + 商品标题」里认明星，选对应模板。
    只认长度>=2 的关键词，且优先长词（「蔡徐坤」胜过「坤」）；
    问题本身优先级高于商品标题（客户明说「容祖儿 20 号」就以问题为准）。
    """
    sources = [(question or "").lower(), (hint or "").lower()]
    best: Optional[dict[str, Any]] = None
    best_score = 0
    for tpl in templates:
        score = 0
        for kw in _keywords_of(tpl):
            if len(kw) < 2:
                continue
            for idx, text in enumerate(sources):
                if text and kw in text:
                    # 问题里命中权重更高；关键词越长越可信
                    score += (3 if idx == 0 else 2) * len(kw)
        if score > best_score:
            best_score = score
            best = tpl

    if best is not None:
        return best

    # 没匹配到明星，退回配置里的兜底模板
    want = (fallback or "").strip()
    for tpl in templates:
        name = str(tpl.get("name") or "").strip()
        if want and name and (name == want or want in name):
            return tpl
    return None


def _seat_rule_map() -> dict[str, str]:
    """把配置里三档来源的区域策略压成 {owned/group/daipai: always|on_request|never}。

    配置读取失败就返回空 dict（票务那边会用自己的默认值），绝不让问价因为配置坏掉而失败。
    """
    try:
        from common.services.seat_policy import get_seat_rules

        cfg = get_seat_rules(None) or {}
        sources = cfg.get("sources") if isinstance(cfg, dict) else None
        if not isinstance(sources, dict):
            return {}
        out: dict[str, str] = {}
        for key in ("owned", "group", "daipai"):
            value = (sources.get(key) or {}).get("report_area")
            if value in ("always", "on_request", "never"):
                out[key] = value
        return out
    except Exception as exc:  # noqa: BLE001 - 配置坏了不影响报价
        logger.debug(f"[票务桥] 读取位置策略失败，改用票务默认: {exc}")
        return {}


async def _load_owned_tickets(account_id: str, template_name: str) -> list[dict[str, Any]]:
    """读闲鱼自有票库存（按账号 + 模板名），用于问价时带给票务优先报。"""
    if not account_id or not template_name:
        return []
    try:
        from common.db.session import async_session_maker
        from common.models import OwnedTicket
        from sqlalchemy import select
        async with async_session_maker() as s:
            rows = (await s.execute(
                select(OwnedTicket).where(
                    OwnedTicket.account_id == account_id,
                    OwnedTicket.template_name == template_name,
                    # 只有 available 能报价；removed / sold 都不带库存
                    OwnedTicket.status == "available",
                    OwnedTicket.qty > 0,
                )
            )).scalars().all()
        return [{
            "id": r.id, "day": r.day, "day_num": r.day_num, "tier": r.tier,
            "face_value": r.face_value, "section": r.section, "row": r.row,
            "seat_no": getattr(r, "seat_no", "") or "",
            "cost_price": r.cost_price, "sale_price": r.sale_price,
            "qty": r.qty, "status": r.status, "item_id": r.item_id,
        } for r in rows]
    except Exception as e:
        logger.warning(f"[票务桥] 读自有票库存失败（不影响问价）: {e}")
        return []


async def ask_ticket(
    question: str,
    *,
    quote_hint: str = "",
    account_id: str = "",
    template_id: str = "",
    use_cache: bool = True,
    ignore_enabled: bool = False,
    skip_owned: bool = False,
) -> Optional[dict[str, Any]]:
    """问票务系统拿报价。返回 /api/ask 的完整结果，失败返回 None。

    quote_hint: 闲鱼商品标题（含明星名），用来判断查哪个模板的价。
    account_id: 闲鱼账号ID，用于读该号的自有票库存带给票务优先报。
    template_id: 直接指定模板，跳过「按明星名猜模板」。
    use_cache: 沙盒试聊要关掉缓存，否则改完价 45 秒内还看到旧价。
    ignore_enabled: 沙盒试聊用——票务桥没开也要能问价。
    skip_owned: 报价路由已按商品精确查过自有票时置 True，避免这里再按模板名重复带库存。
    """
    cfg = get_settings()
    if not cfg.ticket_bridge_enabled and not ignore_enabled:
        return None

    q = (question or "").strip()
    if not q:
        return None

    # 缓存键必须带上模板/路由：同一账号不同商品绑不同模板、或自有票路由切换时，
    # 同一句问价不能拿到另一条链的旧结果。
    cache_key = (str(account_id or ""), q, str(template_id or ""), bool(skip_owned))
    if use_cache:
        cached = _ask_cache.get(cache_key)
        if cached and time.time() - cached[0] < _ASK_CACHE_TTL:
            return dict(cached[1])

    # 练习阶段：两个测试号互发时可能只发“1111”这种短句，也照样问一遍，
    # 好让老板在日志里看到桥的完整链路。
    try:
        async with httpx.AsyncClient() as client:
            if template_id:
                # 指定了模板也去列表里认一下名字：自有票是按模板名读的
                async with _tpl_lock:
                    templates = await _load_templates(client, cfg)
                tpl = next(
                    (t for t in (templates or []) if str(t.get("_id")) == str(template_id)),
                    None,
                ) or {"_id": str(template_id), "name": ""}
            else:
                async with _tpl_lock:
                    templates = await _load_templates(client, cfg)
                if not templates:
                    logger.warning("[票务桥] 票务系统还没有任何模板")
                    return None

                tpl = _pick_template(q, quote_hint, templates, cfg.ticket_bridge_template_name)
                if not tpl:
                    logger.warning(
                        f"[票务桥] 从“{q} / {quote_hint}”没认出明星，"
                        f"兜底模板“{cfg.ticket_bridge_template_name}”也没找到"
                    )
                    return None
            tpl_id = str(tpl.get("_id") or "")
            tpl_name = str(tpl.get("name") or "")

            # 商品标题只用来选模板，不能再拼进问题：
            # 标题里的「2026」「2388」会被 /api/ask 当成客户预算/票面，
            # 还会让「29号还有票吗」因为多了数字而不再走罗列分支。
            asked = q

            # 自有票库存：闲鱼是主库，问价时带过去，让票务优先报自有票的 salePrice。
            # 档案配了报价路由时，路由层已按 item_id 精确查过；这里不再按模板名重复带。
            owned = [] if skip_owned else await _load_owned_tickets(account_id, tpl_name)
            payload = {"templateId": tpl_id, "question": asked, "limit": 15}
            # 位置披露策略：老板在「位置与话术规则」页配的三档，随请求带给票务，
            # 让票务生成兜底文案时也用同一份配置（配置只在一处，不两边各写一份）。
            seat_rules = _seat_rule_map()
            if seat_rules:
                payload["seatRules"] = seat_rules
            if owned:
                payload["ownedTickets"] = owned
                logger.info(f"[票务桥] 带上 {len(owned)} 张自有票问价（模板={tpl_name}）")

            url = cfg.ticket_bridge_url.rstrip("/") + "/api/ask"
            resp = await client.post(
                url,
                json=payload,
                timeout=cfg.ticket_bridge_timeout,
            )
            resp.raise_for_status()
            data = resp.json()
            if not data.get("ok"):
                logger.warning(f"[票务桥] 票务问价失败: {data.get('error')}")
                return None
            data["matched_template"] = tpl_name
            # 规整报价事件（新增 quote_id/event 契约；老接口缺字段时用本回合信息兜底）
            _normalize_quote_event(data, asked, tpl_id)
            # 写缓存（只用对客字段，内部成本不落缓存外传）
            if use_cache:
                if len(_ask_cache) > 500:
                    _ask_cache.clear()
                _ask_cache[cache_key] = (time.time(), dict(data))
            return data
    except Exception as e:
        logger.warning(f"[票务桥] 调用票务系统失败（不影响原有自动回复）: {e}")
        return None
