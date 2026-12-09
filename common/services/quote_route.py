"""报价路由：代拍 / 自有票 / 群票三种票源的集中规则。

老板拍板口径：
- 代拍：档案自带价目表，不查票务、不查自有票（由 item_profile_service 处理）。
- 自有票：**公共池，不绑账号**。档案 `owned_ticket_ids` 勾了哪几张就能报哪几张，
  直接报 sale_price；没勾过的老档案回落到按 item_id 匹配（兼容）。
- 群票：按档案绑定的票务模板查群。

优先级：**自有票命中 > 群票 > 没有**。

quote_route 取值集中在本文件，线上自动回复与沙盒试聊共用 resolve_quote_route，
避免两边各写一套优先级/字段名。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from loguru import logger
from sqlalchemy import select

ROUTE_AUTO = "auto"           # 自有票优先，没命中再查群
ROUTE_GROUP_ONLY = "group_only"  # 只查群（可绑模板，不读自有票）
ROUTE_OWNED_ONLY = "owned_only"  # 只查自有票（不绑模板、不查群）
ROUTE_DAIPAI = "daipai"       # 代拍：自带价目表，不进本路由的查价链
ROUTE_LEGACY = "legacy"       # 未配档案：完全走老逻辑
ROUTE_CHOICES = (ROUTE_AUTO, ROUTE_GROUP_ONLY, ROUTE_OWNED_ONLY)

FIELD_TICKET_TEMPLATE_ID = "ticket_template_id"
FIELD_LEGACY_TEMPLATE_ID = "template_id"
FIELD_QUOTE_ROUTE = "quote_route"
FIELD_OWNED_TICKET_IDS = "owned_ticket_ids"

_FACE_RE = re.compile(r"(?<!\d)(\d{3,4})(?!\d)")
_DAY_RE = re.compile(r"(\d{1,2})\s*[号日]")
_AREA_WORDS = ("SVIP", "VIP", "内场", "看台")


def normalize_quote_route(value: Any) -> str:
    """非法值一律回退 auto，老档案没这个字段也按 auto 处理。"""
    route = str(value or "").strip().lower()
    return route if route in ROUTE_CHOICES else ROUTE_AUTO


def resolve_template_id(profile: Any, explicit_template_id: str = "") -> str:
    """档案显式绑定优先；兼容老字段 template_id；最后才用调用方传入的模板。"""
    for getter in (
        lambda: getattr(profile, FIELD_TICKET_TEMPLATE_ID, ""),
        lambda: getattr(profile, FIELD_LEGACY_TEMPLATE_ID, ""),
    ):
        try:
            value = str(getter() or "").strip()
        except Exception:
            value = ""
        if value:
            return value[:64]
    return str(explicit_template_id or "").strip()[:64]


def _owned_row(row: Any) -> Dict[str, Any]:
    return {
        "id": row.id,
        "day": row.day or "",
        "day_num": row.day_num or 0,
        "tier": row.tier or "",
        "face_value": row.face_value or 0,
        "section": row.section or "",
        "row": row.row or "",
        "seat_no": getattr(row, "seat_no", "") or "",
        "cost_price": row.cost_price or 0,
        "sale_price": row.sale_price or 0,
        "qty": row.qty or 0,
        "status": row.status or "available",
        "item_id": row.item_id or "",
    }


async def load_owned_tickets(
    account_id: str,
    item_id: str = "",
    owned_ticket_ids: Optional[List[Any]] = None,
) -> List[Dict[str, Any]]:
    """读自有票库存。

    自有票是**公共池**，不归某个账号所有：老板有好几个号只卖这几张票。
    取票两条路，勾选优先：

    1. `owned_ticket_ids`（商品档案里勾选的票）：按 ID 精确取，这是新主路径。
       一张票只要被哪个商品档案勾上，那个商品就能报它，不关心是哪个账号在卖。
    2. 没勾过（老档案 / 老数据）：按 `item_id` 取，兼容升级前的行为。
       账号条件放宽为「公共池 OR 本账号」，老数据照样能用。
    3. 两条都没有 → 空，回落群票。

    想彻底不卖自有票的，把档案 `quote_route` 设成 group_only 即可。
    """
    ids: List[int] = []
    for raw in (owned_ticket_ids or []):
        try:
            n = int(str(raw).strip())
        except (TypeError, ValueError):
            continue
        if n > 0:
            ids.append(n)

    if not ids and not item_id:
        return []
    try:
        from sqlalchemy import or_

        from common.db.session import async_session_maker
        from common.models import OwnedTicket

        cond = [
            # 只有 available 能报价；sold / removed 都不报
            OwnedTicket.status == "available",
            OwnedTicket.qty > 0,
        ]
        if ids:
            cond.append(OwnedTicket.id.in_(ids))
        else:
            # 账号条件放宽：空串/NULL = 公共池，任何账号都能报；老数据仍按自己的账号走
            if account_id:
                cond.append(or_(
                    OwnedTicket.account_id == str(account_id),
                    OwnedTicket.account_id == "",
                    OwnedTicket.account_id.is_(None),
                ))
            cond.append(OwnedTicket.item_id == str(item_id))

        async with async_session_maker() as session:
            rows = (await session.execute(
                select(OwnedTicket).where(*cond).order_by(OwnedTicket.id)
            )).scalars().all()
        return [_owned_row(r) for r in rows]
    except Exception as exc:  # 自有票读失败不能影响群票兜底
        logger.warning(f"[报价路由] 读自有票失败，改走群票: {exc}")
        return []


def match_owned_tickets(rows: List[Dict[str, Any]], question: str) -> List[Dict[str, Any]]:
    """按客户问题过滤自有票：日期 / 票面 / 区域或票档，没说就全部可报。"""
    q = str(question or "")
    day_match = _DAY_RE.search(q)
    day = int(day_match.group(1)) if day_match else None
    faces = {int(x) for x in _FACE_RE.findall(q)}
    areas = [a for a in _AREA_WORDS if a.lower() in q.lower()]

    out: List[Dict[str, Any]] = []
    for row in rows:
        if int(row.get("sale_price") or 0) <= 0:
            continue
        if day is not None:
            row_day = int(row.get("day_num") or 0)
            if row_day and row_day != day and str(day) not in str(row.get("day") or ""):
                continue
        if faces:
            row_face = int(row.get("face_value") or 0)
            tier_faces = {int(x) for x in _FACE_RE.findall(str(row.get("tier") or ""))}
            if row_face not in faces and not (tier_faces & faces):
                continue
        if areas:
            label = f"{row.get('section') or ''} {row.get('tier') or ''}".lower()
            if not any(a.lower() in label for a in areas):
                continue
        out.append(row)
    return out


async def resolve_quote_route(
    profile: Any,
    account_id: str,
    item_id: str,
    question: str,
    explicit_template_id: str = "",
) -> Dict[str, Any]:
    """按档案算出本次走哪条票源链。

    返回 {route, template_id, owned_tickets, skip_owned}：
    - route: auto / group_only / owned_only / daipai / legacy
    - template_id: 群票模板（owned_only 为空）
    - owned_tickets: 已按 question 命中的自有票（没有则空列表）
    - skip_owned: 调 ask_ticket 时是否跳过它内部按模板名读库存（路由侧已处理）
    """
    if profile is None:
        return {
            "route": ROUTE_LEGACY,
            "template_id": str(explicit_template_id or "").strip()[:64],
            "owned_tickets": [],
            "skip_owned": False,
        }
    if str(getattr(profile, "business_type", "") or "paper") == "daipai":
        return {
            "route": ROUTE_DAIPAI,
            "template_id": "",
            "owned_tickets": [],
            "skip_owned": True,
        }

    route = normalize_quote_route(getattr(profile, FIELD_QUOTE_ROUTE, ROUTE_AUTO))
    template_id = resolve_template_id(profile, explicit_template_id)

    if route == ROUTE_GROUP_ONLY:
        return {
            "route": route,
            "template_id": template_id,
            "owned_tickets": [],
            "skip_owned": True,
        }

    rows = await load_owned_tickets(
        account_id, item_id, getattr(profile, FIELD_OWNED_TICKET_IDS, None)
    )
    matched = match_owned_tickets(rows, question)
    if route == ROUTE_OWNED_ONLY:
        return {
            "route": route,
            "template_id": "",
            "owned_tickets": matched,
            "skip_owned": True,
        }
    # auto：自有票命中就不查群；没命中才用模板查群
    return {
        "route": route,
        "template_id": template_id,
        "owned_tickets": matched,
        "skip_owned": True,
    }


def _owned_label(row: Dict[str, Any]) -> str:
    parts = []
    if row.get("day"):
        parts.append(str(row["day"]))
    if row.get("face_value"):
        parts.append(f"{row['face_value']}票面")
    elif row.get("tier"):
        parts.append(str(row["tier"]))
    if row.get("section"):
        parts.append(str(row["section"]))
    # 自有票座位号是硬承诺，必须进对客话术（同行群票才不报座位）。
    if row.get("row"):
        parts.append(str(row["row"]).rstrip("排") + "排")
    if row.get("seat_no"):
        parts.append(str(row["seat_no"]) + "座")
    return " ".join(parts)


def build_owned_ticket(rows: List[Dict[str, Any]], question: str = "") -> Optional[Dict[str, Any]]:
    """把自有票直接拼成票务桥同款报价结构：sale_price 就是唯一对客价。

    不调 /api/ask，所以 owned_only 在票务桥关闭时也能报价。
    多行命中时参考话术逐行列价，AI 只复述其中与问题对应的那一行。
    """
    usable = [r for r in (rows or []) if int(r.get("sale_price") or 0) > 0]
    if not usable:
        return None
    prices = [int(r["sale_price"]) for r in usable]
    parts = [f"{_owned_label(r)} {int(r['sale_price'])}元" for r in usable]
    reply = "、".join(parts)
    first = usable[0]
    unit = prices[0]
    return {
        "ok": True,
        "level": "yes",
        "reply": reply,
        "answer": reply,
        "quote": {
            "unit": unit,
            "total": unit * max(1, int(first.get("qty") or 1)),
            "qty": max(1, int(first.get("qty") or 1)),
            "min": min(prices),
            "max": max(prices),
        },
        "faceValue": int(first.get("face_value") or 0) or None,
        "where": str(first.get("section") or ""),
        "matched_template": "",
        "_from": "owned_ticket",
        "_quote_route_source": "owned",
    }
