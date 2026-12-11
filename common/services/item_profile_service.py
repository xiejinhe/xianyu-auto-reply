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


def normalize_sessions(value: Any) -> List[Dict[str, Any]]:
    """演出场次资料库：[{name, aliases, dates}]。

    与开票批次 round 正交：场次=跨年场/普通场，批次=一开/二开/三开。
    aliases（别名）和 dates（日期）只用来把客户口语翻译成场次名，不参与定价。
    老档案没有该字段时返回 []，行为与改造前完全一致。
    """
    raw = value if isinstance(value, list) else []
    out: List[Dict[str, Any]] = []
    seen = set()
    for row in raw:
        if isinstance(row, dict):
            name = str(row.get("name") or row.get("session") or "").strip()
            aliases = [str(x).strip() for x in (row.get("aliases") or []) if str(x or "").strip()]
            dates = [str(x).strip() for x in (row.get("dates") or []) if str(x or "").strip()]
        else:
            name = str(row or "").strip()
            aliases, dates = [], []
        if not name or name in seen:
            continue
        seen.add(name)
        out.append({"name": name, "aliases": aliases, "dates": dates})
    return out


_CN_DIGITS = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
_DATE_RE = re.compile(
    r"(\d{1,2}|[一二两三四五六七八九十]{1,3})\s*[月\-/\.]\s*"
    r"(\d{1,2}|[一二两三四五六七八九十]{1,3})\s*[日号]?"
)


def _cn_to_int(token: str) -> Optional[int]:
    """把「十二」「三十一」「12」都转成 int，失败返回 None。"""
    t = str(token or "").strip()
    if not t:
        return None
    if t.isdigit():
        return int(t)
    if "十" in t:
        a, _, b = t.partition("十")
        tens = _CN_DIGITS.get(a, 1) if a else 1
        ones = _CN_DIGITS.get(b, 0) if b else 0
        return tens * 10 + ones
    if len(t) == 1:
        return _CN_DIGITS.get(t)
    return None


def date_keys(text: Any) -> set:
    """从文本里抽出所有 (月, 日) 组合，兼容 12-31 / 12月31号 / 一月一号 / 12.31。

    只用于把客户口语里的日期翻译成场次名，不参与定价；没有配场次日期的档案
    完全不走这条路，老行为不变。
    """
    s = str(text or "")
    # 剥掉完整年份前缀（2027-01-02 / 2027年1月2号），否则「27-01」会被误当年月
    s = re.sub(r"(?<!\d)\d{4}\s*[年\-/\.]\s*", "", s)
    keys = set()
    for m in _DATE_RE.finditer(s):
        mo, da = _cn_to_int(m.group(1)), _cn_to_int(m.group(2))
        if mo is not None and da is not None and 1 <= mo <= 12 and 1 <= da <= 31:
            keys.add((mo, da))
    return keys


def session_token_map(sessions: Any) -> Dict[str, str]:
    """把场次名/别名 → 标准场次名；日期单独走 date_keys，不做字符串匹配。"""
    mapping: Dict[str, str] = {}
    for s in normalize_sessions(sessions):
        name = s["name"]
        for token in [name] + s["aliases"]:
            t = str(token or "").strip()
            if t:
                mapping[t] = name
    return mapping


def session_date_map(sessions: Any) -> Dict[tuple[int, int], str]:
    """把场次配置的日期（12-31 / 1月1号…）→ 标准场次名。"""
    mapping: Dict[tuple[int, int], str] = {}
    for s in normalize_sessions(sessions):
        for d in s["dates"]:
            for key in date_keys(d):
                mapping[key] = s["name"]
    return mapping


def parse_session(question: str, sessions: Any) -> str:
    """识别客户问的是哪个演出场次。命中优先级：场次名/别名 > 日期。

    都没命中返回空串——调用方据此决定是反问还是按单一场次兜底。
    """
    tokens = session_token_map(sessions)
    if tokens:
        q = str(question or "")
        # 长词优先：「跨年演唱会」先于「跨年」，避免短别名抢占
        for token in sorted(tokens, key=len, reverse=True):
            if token and token in q:
                return tokens[token]
    dmap = session_date_map(sessions)
    if dmap:
        for key in sorted(date_keys(question)):
            if key in dmap:
                return dmap[key]
    return ""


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
        "show_sessions": normalize_sessions(getattr(p, "show_sessions", None)),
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
    if d["show_sessions"]:
        names = "、".join(s["name"] for s in d["show_sessions"])
        lines.append(f"演出场次（不同场次价格不同）：{names}")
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
        if d["show_sessions"]:
            names = "、".join(s["name"] for s in d["show_sessions"])
            lines.append(f"7. 这个商品分场次（{names}），不同场次价格不同：客户说清是哪场就报哪场的价格；"
                         "客户没说场次时先反问「您问的是哪一场」，没确认之前不许自己挑一场报价。")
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


def _session_buckets(table: List[Dict[str, Any]], sessions: List[Dict[str, Any]]) -> dict:
    """按场次把价目表分组。老行没有 session 字段 → 归到空串桶。

    兼容：档案只配了一个场次、但价目表行都没打场次标签时，把整表归到那一场，
    避免老数据升级后突然全问不出来。多个场次存在时空串桶保留，触发反问。
    """
    buckets: Dict[str, List[Dict[str, Any]]] = {}
    for r in table:
        s = str(r.get("session") or "").strip()
        buckets.setdefault(s, []).append(r)
    tagged = [k for k in buckets if k]
    if not tagged and len(sessions) == 1:
        only = sessions[0]["name"]
        buckets[only] = buckets.pop("")
    return buckets


def _clarify_session_ticket(names: List[str]) -> Dict[str, Any]:
    """客户没说场次、档案又有多个场次时：只反问、不报价。

    价格闸门会把没有确定报价回合里的价格数字打回，所以这里 reply 里
    绝不写任何价格数字，只列场次名让客户选。
    """
    name_text = "、".join(n for n in names if n) or "普通场、跨年场"
    reply = f"您问的是哪一场呀？这边有{name_text}，不同场次价格不一样，您说哪场我给您报个准价。"
    return {
        "reply": reply,
        "answer": reply,
        "level": "clarify",
        "quote": {},
        "_daipai": True,
        "_daipai_clarify": True,
        "_from": "item_profile_daipai_clarify",
    }


def build_daipai_ticket(p: Optional[ItemProfile], question: str) -> Optional[Dict[str, Any]]:
    """从代拍价目表匹配客户问题，生成一张「虚拟票务报价」。

    返回 None 表示价目表里没有对应项——此时不查群、不编价，让 AI 反问清楚。
    分场次时：客户点名场次（名称/别名/日期）只在该场次内匹配；点名的场次没价
    → 返回 None；客户没说场次但有多场 → 返回 level=clarify 反问，绝不猜价。
    """
    if not is_daipai(p):
        return None
    d = profile_to_dict(p)
    table = [r for r in (d["price_table"] or []) if isinstance(r, dict)]
    if not table:
        return None
    sessions = d["show_sessions"]
    buckets = _session_buckets(table, sessions)
    asked = parse_session(question, sessions) if sessions else ""

    if asked:
        # 客户点名了场次：只在该场次内选价，绝不回落到别的场次（差一节就是几百块）
        table = buckets.get(asked, [])
        if not table:
            return None
    elif len(buckets) > 1:
        # 多场次且客户没说清 → 反问，不猜、不报任何价格
        return _clarify_session_ticket([k for k in buckets if k])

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
            session = str(r.get("session") or "").strip()
            core = "".join(str(r.get(k) or "") for k in ("area", "face", "round", "seat_type"))
            label = f"{session}{core}" if session else core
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
    session = str(r.get("session") or "").strip()
    core = "".join(str(r.get(k) or "") for k in ("area", "face", "round", "seat_type"))
    label = f"{session}{core}" if session else core
    reply = f"{label}帮抢 {mx}" if label else f"帮抢 {mx}"
    face_nums = [int(x) for x in re.findall(r"\d+", str(r.get("face") or ""))]
    return {
        "reply": reply,
        "answer": reply,
        "level": "yes",
        "quote": {"unit": mx, "total": mx, "min": mn, "max": mx},
        "faceValue": face_nums[0] if face_nums else 0,
        "where": str(r.get("area") or ""),
        "session": session,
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
