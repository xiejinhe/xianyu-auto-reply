"""商品档案服务：给 AI 的商品事实 + 代拍价目表报价。

代拍商品不查微信群、不查票务 /api/ask，价格完全来自老板在「商品档案」里
录的价目表。

定价维度**以区域为主、票面为辅**：绝大多数演出按「内场 / 看台」定价
（少数特殊如徐良内场比看台便宜），但少数演出按票面分档，所以两个维度都留着。
票面清单（face_values）是**资料库**：标注每个票面属于内场还是看台，
作用是让 AI 听懂客户说的「980」到底指哪片区域。

报价策略：先报上限；客户还价可在 [min, max] 内直接答应；不低于下限、
不把整个区间甩给客户。价格闸门据此放行区间内数字、拦截甩区间和破下限。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from common.models import ItemProfile

# 开票批次 / 座位类型 / 区域关键词
_ROUND_WORDS = {"一开": "一开", "首开": "一开", "二开": "二开", "二轮": "二开", "三开": "三开", "三轮": "三开"}
_AREA_WORDS = {
    "内场": "内场", "内区": "内场", "场地": "内场", "坑位": "内场", "站坑": "内场",
    "看台": "看台", "台上": "看台", "看台区": "看台",
    "svip": "SVIP", "vip": "VIP",
}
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


def normalize_face_values(value: Any) -> List[Dict[str, str]]:
    """把票面清单规整成 [{value, area}, ...]。

    兼容三种历史写法：
    - [980, 1680]                 纯数字
    - ["980", "1680"]             数字字符串
    - [{"value": "980", "area": "看台"}]  新格式（带区域标注）

    area 是资料库语义：标注这个票面属于内场还是看台，让 AI 听懂客户说的数字。
    """
    raw = value if isinstance(value, list) else []
    out: List[Dict[str, str]] = []
    seen = set()
    for row in raw:
        if isinstance(row, dict):
            val = str(row.get("value") or row.get("face") or "").strip()
            area = str(row.get("area") or "").strip()
        else:
            val = str(row or "").strip()
            area = ""
        if not val:
            continue
        key = (val, area)
        if key in seen:
            continue
        seen.add(key)
        out.append({"value": val, "area": area})
    return out


def face_area_map(face_values: Any) -> Dict[int, str]:
    """票面数字 → 区域。价目表和客户问题靠它把「980」和「看台」对上。"""
    mapping: Dict[int, str] = {}
    for f in normalize_face_values(face_values):
        nums = re.findall(r"\d+", f["value"])
        if nums and f["area"]:
            mapping[int(nums[0])] = f["area"]
    return mapping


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
        "ticket_template_id": getattr(p, "ticket_template_id", "") or "",
        "quote_route": getattr(p, "quote_route", "auto") or "auto",
        "artist": p.artist or "",
        "venue": p.venue or "",
        "show_dates": p.show_dates or [],
        "face_values": normalize_face_values(p.face_values),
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
            nums = re.findall(r"\d+", f["value"])
            label = nums[0] if nums else f["value"]
            vals.append(f"{label}({f['area']})" if f["area"] else str(label))
        lines.append("票面与票档（资料库，用来判断客户说的数字属于哪片区域）：" + "、".join(vals))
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
        lines.append("4. 不承诺百分百抢到，也不承诺成功率；客户问「有没有票」回「可接单」。")
        lines.append("5. 不问客户要身份证，也不要提身份证这三个字。")
        lines.append("6. 客户只说了票面数字（如「980」）没说区域时，用上面的票面资料库判断它属于内场还是看台，再报对应价。")
    return "\n".join(lines)


def _parse_question(question: str) -> tuple[str, str, str, List[int]]:
    """从客户问题里抽出 区域 / 批次 / 座位类型 / 票面数字。"""
    q = str(question or "")
    low = q.lower()
    area = ""
    # 长词优先，避免「看台区」被「看台」抢先但结果一样，这里主要是让 SVIP/VIP 不被覆盖
    for word in sorted(_AREA_WORDS, key=len, reverse=True):
        if word in low:
            area = _AREA_WORDS[word]
            break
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
    return area, rnd, seat, faces


def _row_score(
    row: Dict[str, Any],
    area: str,
    rnd: str,
    seat: str,
    faces: List[int],
    famap: Dict[int, str],
) -> int:
    """给价目表行打分；返回 0 表示这行不满足客户要求，直接淘汰。

    区域 / 票面是**双向互推**的：
    - 行填了 area → 按 area 匹配；行只填了 face → 用票面资料库反查它属于哪个区域
    - 客户说 980 → 用资料库反查成看台；客户说内场 → 该区域内所有票面都算命中
    """
    row_area = str(row.get("area") or "").strip()
    row_round = str(row.get("round") or "").strip()
    row_seat = str(row.get("seat_type") or "").strip()
    row_face_nums = [int(x) for x in re.findall(r"\d+", str(row.get("face") or ""))]

    # 这行覆盖的区域
    row_areas = set()
    if row_area:
        row_areas.add(row_area)
    for n in row_face_nums:
        if famap.get(n):
            row_areas.add(famap[n])
    # 这行覆盖的票面
    row_faces = set(row_face_nums)
    if not row_faces and row_area:
        row_faces = {n for n, a in famap.items() if a == row_area}

    score = 0
    if area:
        # 客户明确说了区域：这行必须能确认落在该区域，否则不报（宁可反问也不报错区域价）
        if area not in row_areas:
            return 0
        score += 5
    if faces:
        if not row_faces or not (set(faces) & row_faces):
            return 0
        score += 5
    if rnd:
        if row_round and row_round != rnd:
            return 0
        if row_round == rnd:
            score += 4
    if seat:
        if row_seat and row_seat != seat:
            return 0
        if row_seat == seat:
            score += 4
    # 客户什么都没说清时，任意可用行都能当兜底
    if not area and not rnd and not seat and not faces:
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
    famap = face_area_map(d["face_values"])
    area, rnd, seat, raw_faces = _parse_question(question)

    # 只把「认得出的票面」当票面意图：客户随口说的价格/张数不会被误当票面
    known_faces = set(famap)
    for r in table:
        known_faces.update(int(x) for x in re.findall(r"\d+", str(r.get("face") or "")))
    faces = [f for f in raw_faces if f in known_faces]
    # 客户只说了票面，用资料库反推出区域，便于命中只填了 area 的行
    if not area and faces:
        for f in faces:
            if famap.get(f):
                area = famap[f]
                break

    scored = [(_row_score(r, area, rnd, seat, faces, famap), r) for r in table]
    scored = [(s, r) for s, r in scored if s > 0]
    if not scored:
        return None
    scored.sort(key=lambda x: -x[0])
    best_score = scored[0][0]
    best = [r for s, r in scored if s == best_score]

    # 多个并列命中（如客户只说了「一开」但有多个区域/票面）→ 生成清单让 AI 罗列，不报单一价
    if len(best) > 1:
        parts = []
        for r in best:
            label = "".join(str(r.get(k) or "") for k in ("area", "face", "round", "seat_type"))
            parts.append(f"{label}帮抢 {int(r.get('max') or 0)}")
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
    label = "".join(str(r.get(k) or "") for k in ("area", "face", "round", "seat_type"))
    reply = f"{label}帮抢 {mx}" if label else f"帮抢 {mx}"
    face_nums = [int(x) for x in re.findall(r"\d+", str(r.get("face") or ""))]
    return {
        "reply": reply,
        "answer": reply,
        "level": "yes",
        "quote": {"unit": mx, "total": mx, "min": mn, "max": mx},
        "faceValue": face_nums[0] if face_nums else 0,
        "where": str(r.get("area") or ""),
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
