"""
票务桥调试接口：给「问价台」页面用。

1. POST /ticket-bridge/ask  手动模拟一次问价（选商品标题 + 客户问题），
   复用 websocket 侧同一套模板识别逻辑，直接调票务系统 /api/ask。
   这里不写任何日志、不真发任何消息——纯粹是"试算"，让你看到会回什么话。
2. GET  /ticket-bridge/logs 读最近被票务桥处理过的消息（含拟回复/真发结果），
   从 xy_auto_reply_message_logs.context_snapshot.ticket_bridge 过滤。

异常都返回结构化错误，页面能直接显示。
"""
from __future__ import annotations

import os
import re
import time
from typing import Any

import httpx
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import deps
from common.models.auto_reply_message_log import XYAutoReplyMessageLog
from common.models.user import User
from common.utils.auth_scope import resolve_owner_scope

router = APIRouter(tags=["票务桥调试"])

# 与 websocket 侧 config.py 同名同义的环境变量（页面只试算不发消息）。
# 必须在进程环境里配置；backend-web 不会自动读 .env。
# 兜底模板默认留空：认不出明星就报错，让老板显式配 TICKET_BRIDGE_TEMPLATE_NAME，
# 不在代码里写死任何明星名。
_TICKET_URL = os.getenv("TICKET_BRIDGE_URL", "http://127.0.0.1:4000").strip().rstrip("/") or "http://127.0.0.1:4000"
try:
    _TICKET_TIMEOUT = float(os.getenv("TICKET_BRIDGE_TIMEOUT", "12.0"))
except (TypeError, ValueError):
    _TICKET_TIMEOUT = 12.0
_FALLBACK_TPL = os.getenv("TICKET_BRIDGE_TEMPLATE_NAME", "").strip()

_CITY_PREFIX = "香港|澳门|深圳|广州|上海|北京|台北|高雄|新加坡|曼谷|吉隆坡|清远|珠海|佛山|东莞"
_STOP_WORDS = {"演唱会", "门票", "现场", "代拍", "出票", "收票", "总价", "价格", "票面", "内场", "看台", "连坐", "单张"}
_tpl_cache: dict[str, Any] = {"list": [], "ts": 0.0}


def _clean_name(name: str) -> str:
    s = re.sub(rf"^(?:{_CITY_PREFIX})", "", (name or "").strip())
    s = re.sub(r"[🛫🈲‼️🔥✈️🚫\s]", "", s)
    s = re.sub(r"(现场群|粉丝群|其他|群)$", "", s)
    return s.strip()


def _keywords_of(tpl: dict[str, Any]) -> list[str]:
    out: list[str] = []
    name = _clean_name(str(tpl.get("name") or ""))
    if len(name) >= 2:
        out.append(name.lower())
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


def _pick_template(question: str, hint: str, templates: list[dict[str, Any]], fallback: str) -> dict[str, Any] | None:
    sources = [(question or "").lower(), (hint or "").lower()]
    best = None
    best_score = 0
    for tpl in templates:
        score = 0
        for kw in _keywords_of(tpl):
            if len(kw) < 2:
                continue
            for idx, text in enumerate(sources):
                if text and kw in text:
                    score += (3 if idx == 0 else 2) * len(kw)
        if score > best_score:
            best_score = score
            best = tpl
    if best is not None:
        return best
    want = (fallback or "").strip()
    for tpl in templates:
        name = str(tpl.get("name") or "").strip()
        if want and name and (name == want or want in name):
            return tpl
    return None


async def _seat_rule_map(session: Any = None) -> dict[str, str]:
    """把「位置与话术规则」页配的三档来源压成票务能懂的 seatRules。

    与 websocket 侧 ticket_price_bridge._seat_rule_map() 同源同口径：
    先从库里刷一次配置（websocket 引擎每条消息也会刷），再读同一份规则，
    让问价台试算和真发链路看到同一份位置配置。
    读不到就返回空 dict，票务用自己的默认值，绝不让问价因为配置坏掉而失败。
    """
    try:
        from common.services.seat_policy import get_seat_rules, refresh_seat_rules

        if session is not None:
            await refresh_seat_rules(session)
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
    except Exception:
        return {}


@router.get("/templates")
async def bridge_templates(
    _current_user: User = Depends(deps.get_current_active_user),
) -> dict:
    """透传票务系统的模板列表（只给页面做下拉选，不改任何数据）。"""
    try:
        async with httpx.AsyncClient() as client:
            r = await client.get(_TICKET_URL + "/api/templates", timeout=_TICKET_TIMEOUT)
            r.raise_for_status()
            j = r.json()
            return {
                "ok": bool(j.get("ok")),
                "templates": [
                    {"_id": str(t.get("_id")), "name": str(t.get("name") or ""), "keyword": t.get("keyword")}
                    for t in (j.get("templates") or [])
                ],
            }
    except Exception as exc:
        return {"ok": False, "templates": [], "error": str(exc)}


class AskIn(BaseModel):
    question: str
    itemTitle: str | None = None
    templateId: str | None = None


@router.post("/ask")
async def simulate_ask(
    body: AskIn,
    _current_user: User = Depends(deps.get_current_active_user),
    session: AsyncSession = Depends(deps.get_db_session),
) -> dict:
    q = (body.question or "").strip()
    if not q:
        return {"success": False, "message": "请输入客户问题", "data": None}
    try:
        async with httpx.AsyncClient() as client:
            # 模板列表 30s 缓存
            now = time.time()
            if not _tpl_cache["list"] or now - _tpl_cache["ts"] >= 30:
                r = await client.get(_TICKET_URL + "/api/templates", timeout=_TICKET_TIMEOUT)
                r.raise_for_status()
                j = r.json()
                if not j.get("ok"):
                    return {"success": False, "message": "票务系统模板读取失败", "data": None}
                _tpl_cache["list"] = j.get("templates") or []
                _tpl_cache["ts"] = now
            templates = _tpl_cache["list"]

            tpl = None
            if body.templateId:
                tpl = next((t for t in templates if str(t.get("_id")) == body.templateId), None)
            if tpl is None:
                tpl = _pick_template(q, body.itemTitle or "", templates, _FALLBACK_TPL)
            if tpl is None:
                return {
                    "success": False,
                    "message": "没认出明星，也没找到兜底模板（请配 TICKET_BRIDGE_TEMPLATE_NAME 或手动选模板）",
                    "data": None,
                }

            # 商品标题只用于选模板；拼进问题会把标题里的年份/价格
            # 当成客户条件（2026 变预算），也会破坏「29号还有票吗」的罗列分支。
            asked = q
            # 位置披露策略：与真发链路共用 get_seat_rules()，
            # 让问价台看到的话术和真正发给客户的一致。
            payload = {"templateId": str(tpl.get("_id")), "question": asked, "limit": 15}
            seat_rules = await _seat_rule_map(session)
            if seat_rules:
                payload["seatRules"] = seat_rules
            r = await client.post(
                _TICKET_URL + "/api/ask",
                json=payload,
                timeout=_TICKET_TIMEOUT,
            )
            r.raise_for_status()
            data = r.json()
            if not data.get("ok"):
                return {"success": False, "message": str(data.get("error") or "票务问价失败"), "data": None}
            data["matchedTemplate"] = tpl.get("name")
            data["templateId"] = tpl.get("_id")
            return {"success": True, "message": "ok", "data": data}
    except Exception as exc:
        return {"success": False, "message": f"调用票务系统失败：{exc}", "data": None}


@router.get("/logs")
async def bridge_logs(
    limit: int = Query(default=30, ge=1, le=100),
    _current_user: User = Depends(deps.get_current_active_user),
    session: AsyncSession = Depends(deps.get_db_session),
) -> dict:
    """读最近被票务桥处理过的消息（试算页不写日志，这里只显示真实链路上产生的记录）。"""
    try:
        owner_id, _ = resolve_owner_scope(_current_user)
        stmt = select(XYAutoReplyMessageLog).order_by(XYAutoReplyMessageLog.id.desc())
        if owner_id is not None:
            stmt = stmt.where(XYAutoReplyMessageLog.owner_id == owner_id)
        rows = (await session.execute(stmt.limit(500))).scalars().all()

        out = []
        for row in rows:
            snap = row.context_snapshot or {}
            tb = snap.get("ticket_bridge") if isinstance(snap, dict) else None
            if not isinstance(tb, dict):
                continue
            out.append({
                "id": row.id,
                "createdAt": row.created_at.isoformat() if row.created_at else None,
                "accountId": row.account_id,
                "question": tb.get("question"),
                "itemHint": tb.get("item_hint"),
                "matchedTemplate": tb.get("matched_template"),
                "answer": tb.get("answer"),
                "level": tb.get("level"),
                "quote": tb.get("quote"),
                "sent": bool(tb.get("sent")),
                "sendMode": tb.get("send_mode"),
                "fromAccount": tb.get("from_account"),
                "toAccount": tb.get("to_account"),
                "decisionReason": row.decision_reason,
            })
            if len(out) >= limit:
                break
        return {"success": True, "message": "ok", "data": out}
    except Exception as exc:
        return {"success": False, "message": str(exc), "data": []}
