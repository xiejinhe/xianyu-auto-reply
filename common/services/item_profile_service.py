"""商品档案服务：给 AI 的商品事实 + 代拍价目表报价。

代拍商品不查微信群、不查票务 /api/ask，价格完全来自老板在「商品档案」里
录的价目表（票面 × 开票批次 × 座位类型 → 价格区间）。

报价策略：先报上限；客户还价可在 [min, max] 内直接答应；不低于下限、
不把整个区间甩给客户。价格闸门据此放行区间内数字、拦截甩区间和破下限。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from common.models import ItemProfile

# 开票批次 / 座位类型关键词
_ROUND_WORDS = {"一开": "一开", "首开": "一开", "二开": "二开", "二轮": "二开", "三开": "三开", "三轮": "三开"}
_SEAT_WORDS = {
    "单机": "单机", "单张": "单机", "一张": "单机", "散票": "单机",
    "二连": "二连", "两连": "二连", "双连": "二连",
    "三连": "三连", "三连座": "三连", "三连坐": "三连",
    "四连": "四连", "四连座": "四连", "四连坐": "四连",
}
_NUM_RE = re.compile(r"(?<!\d)(\d{3,4})(?!\d)")
# 甩区间：150~200 / 150-200 / 150到200（两端都是价格样数字）
_RANGE_RE = re.compile(r"(\d{2,6})\s*[-~～—至到]\s*(\d{2,6})")


def normalize_targets(value: Any, fallback_account: str = "", fallback_item: str = "") -> List[Dict[str, str]]:
    """把 targets 规整成 [{account_id, item_id}, ...]，去重保序。

    旧档案没有 targets 时，用 account_id/item_id 镜像兜底。
    """
    raw = value if isinstance(value, list) else []
    if not raw and fallback_account and fallback_item:
        raw = [{"account_id": fallback_account, "item_id": fallback_item}]
    out: List[Dict[str, str]] = []
    seen = set()
    for row in raw:
        if not isinstance(row, dict):
            continue
        acc = str(row.get("account_id") or "").strip()
        item = str(row.get("item_id") or "").strip()
        if not acc or not item or (acc, item) in seen:
            continue
        seen.add((acc, item))
        out.append({"account_id": acc, "item_id": item})
    return out


async def load_item_profile(
    session: AsyncSession, account_id: str, item_id: str
) -> Optional[ItemProfile]:
    """按 (账号, 商品) 反查启用中的档案。

    一份档案可关联多商品：优先从 targets 命中；旧档案 targets 为空时
    回退到 account_id/item_id 镜像列。没配或禁用返回 None。
    """
    if not account_id or not item_id:
        return None
    try:
        rows = (await session.execute(
            select(ItemProfile).where(ItemProfile.enabled.is_(True))
        )).scalars().all()
        acc, item = str(account_id), str(item_id)
        for p in rows:
            targets = normalize_targets(p.targets, p.account_id, p.item_id)
            if any(t["account_id"] == acc and t["item_id"] == item for t in targets):
                return p
        return None
    except Exception:
        return None


def profile_to_dict(p: Optional[ItemProfile]) -> Optional[Dict[str, Any]]:
    if not p:
        return None
    return {
        "id": p.id,
        "name": p.name or "",
        "targets": normalize_targets(p.targets, p.account_id, p.item_id),
        "business_type": p.business_type or "paper",
        "template_id": p.template_id or "",
        "artist": p.artist or "",
        "venue": p.venue or "",
        "show_dates": p.show_dates or [],
        "face_values": p.face_values or [],
        "seat_notes": p.seat_notes or "",
        "area_notes": p.area_notes or "",
        "extra_notes": p.extra_notes or "",
        "price_table": p.price_table or [],
        "rule_answers": p.rule_answers or {},
    }


def is_daipai(p: Optional[ItemProfile]) -> bool:
    return bool(p and (p.business_type or "paper") == "daipai")


def render_item_knowledge(p: Optional[ItemProfile]) -> str:
    """把档案事实渲染成给 AI 的 prompt 区块。"""
    if not p:
        return ""
    d = profile_to_dict(p)
    lines: List[str] = ["【这个商品的事实（只用来理解客户，不是售价）】"]
    if d["artist"]:
        lines.append(f"艺人或演出：{d['artist']}")
    if d["venue"]:
        lines.append(f"场馆：{d['venue']}")
    if d["show_dates"]:
        lines.append("演出日期：" + "、".join(str(x) for x in d["show_dates"]))
    if d["face_values"]:
        vals = []
        for f in d["face_values"]:
            vals.append(str(f.get("label") or f.get("value")) if isinstance(f, dict) else str(f))
        lines.append("票面与票档：" + "、".join(vals))
    if d["seat_notes"]:
        lines.append("座位说明：" + d["seat_notes"])
    if d["area_notes"]:
        lines.append("区域说明：" + d["area_notes"])
    if d["extra_notes"]:
        lines.append("补充：" + d["extra_notes"])
    if not lines[1:]:
        return ""

    if d["business_type"] == "daipai":
        rules = d["rule_answers"] or {}
        rule_lines = [str(v).strip() for v in rules.values() if str(v or "").strip()]
        if rule_lines:
            lines.append("")
            lines.append("【这个商品的代拍规则答案（照这个口径说）】")
            lines.extend("- " + x for x in rule_lines)
        lines.append("")
        lines.append("【代拍报价要求（最高优先级）】")
        lines.append("1. 先报【本次报价】里的上限价；客户还价可在下限到上限之间直接答应，但不低于下限。")
        lines.append("2. 一次只报一个数，绝不把范围整个甩给客户。")
        lines.append("3. 报的是帮抢服务费，围绕「这是帮您抢票的服务费，票面本金我做链接时一起放进去」这个意思说。")
        lines.append("4. 不承诺百分百抢到；成功率约 80%~90%。客户问「有没有票」回「可接单」。")
        lines.append("5. 不问客户要身份证，也不要提身份证这三个字。")
    return "\n".join(lines)


def _parse_question(question: str) -> tuple[str, str, List[int]]:
    """从客户问题里抽出 批次 / 座位类型 / 票面数字。"""
    q = str(question or "")
    rnd = ""
    for word, canonical in _ROUND_WORDS.items():
        if word in q:
            rnd = canonical
            break
    seat = ""
    for word, canonical in _SEAT_WORDS.items():
        if word in q:
            seat = canonical
            break
    faces = [int(x) for x in _NUM_RE.findall(q) if 100 <= int(x) <= 9999]
    return rnd, seat, faces


def _row_score(row: Dict[str, Any], rnd: str, seat: str, faces: List[int]) -> int:
    score = 0
    row_round = str(row.get("round") or "").strip()
    row_seat = str(row.get("seat_type") or "").strip()
    row_face = str(row.get("face") or "").strip()
    if rnd and row_round == rnd:
        score += 4
    if seat and row_seat == seat:
        score += 4
    face_nums = [int(x) for x in re.findall(r"\d+", row_face)]
    if faces and any(f in faces for f in face_nums):
        score += 3
    # 客户没说清时，单行商品也能唯一命中
    if not rnd and not seat and not faces:
        score = 1
    return score


def build_daipai_ticket(p: Optional[ItemProfile], question: str) -> Optional[Dict[str, Any]]:
    """从代拍价目表匹配客户问题，生成一张「虚拟票务报价」。

    返回 None 表示价目表里没有对应项——此时不查群、不编价，让 AI 反问清楚。
    """
    if not is_daipai(p):
        return None
    d = profile_to_dict(p)
    table = [r for r in (d["price_table"] or []) if isinstance(r, dict)]
    if not table:
        return None
    rnd, seat, faces = _parse_question(question)
    scored = [(_row_score(r, rnd, seat, faces), r) for r in table]
    scored = [(s, r) for s, r in scored if s > 0]
    if not scored:
        return None
    scored.sort(key=lambda x: -x[0])
    best_score = scored[0][0]
    best = [r for s, r in scored if s == best_score]

    # 多个并列命中（如客户只说了「一开」但有多个票面）→ 生成清单让 AI 罗列，不报单一价
    if len(best) > 1:
        parts = []
        for r in best:
            parts.append(
                f"{r.get('face') or ''}{r.get('round') or ''}{r.get('seat_type') or ''}"
                f"帮抢 {int(r.get('max') or 0)}"
            )
        reply = "、".join(parts)
        allowed = set()
        for r in best:
            mn, mx = int(r.get("min") or 0), int(r.get("max") or 0)
            allowed.update(range(min(mn, mx), max(mn, mx) + 1))
        return {
            "reply": reply,
            "answer": reply,
            "level": "list",
            "quote": {"unit": max(int(r.get("max") or 0) for r in best), "min": min(int(r.get("min") or 0) for r in best), "max": max(int(r.get("max") or 0) for r in best)},
            "_daipai": True,
            "_daipai_allowed": sorted(allowed),
            "_from": "item_profile_daipai",
        }

    r = best[0]
    mn = int(r.get("min") or 0)
    mx = int(r.get("max") or mn)
    if mn > mx:
        mn, mx = mx, mn
    label = "".join(str(r.get(k) or "") for k in ("face", "round", "seat_type"))
    reply = f"{label}帮抢 {mx}" if label else f"帮抢 {mx}"
    face_nums = [int(x) for x in re.findall(r"\d+", str(r.get("face") or ""))]
    return {
        "reply": reply,
        "answer": reply,
        "level": "yes",
        "quote": {"unit": mx, "total": mx, "min": mn, "max": mx},
        "faceValue": face_nums[0] if face_nums else 0,
        "where": "",
        "_daipai": True,
        "_daipai_min": mn,
        "_daipai_max": mx,
        "_from": "item_profile_daipai",
    }


def daipai_extra_allowed(ticket: Dict[str, Any]) -> set:
    """代拍票：闸门允许 [min, max] 区间内的所有整数，含票面。"""
    if not ticket.get("_daipai"):
        return set()
    extra = set()
    if ticket.get("_daipai_allowed"):
        return {int(x) for x in ticket["_daipai_allowed"]}
    mn = ticket.get("_daipai_min")
    mx = ticket.get("_daipai_max")
    if mn is None or mx is None:
        m = ticket.get("quote") if isinstance(ticket.get("quote"), dict) else {}
        mn, mx = m.get("min"), m.get("max")
    try:
        if mn is not None and mx is not None:
            extra.update(range(int(mn), int(mx) + 1))
    except (TypeError, ValueError):
        pass
    return extra


def daipai_range_leak(text: str, ticket: Dict[str, Any]) -> bool:
    """检测 AI 是否把「150~200」整个区间甩给客户（两端都落在价目区间内）。"""
    if not ticket.get("_daipai"):
        return False
    m = ticket.get("quote") if isinstance(ticket.get("quote"), dict) else {}
    mn = ticket.get("_daipai_min", m.get("min"))
    mx = ticket.get("_daipai_max", m.get("max"))
    for hit in _RANGE_RE.finditer(str(text or "")):
        try:
            a, b = int(hit.group(1)), int(hit.group(2))
        except (TypeError, ValueError):
            continue
        lo, hi = min(a, b), max(a, b)
        if mn is not None and mx is not None and lo >= int(mn) and hi <= int(mx):
            return True
    return False
