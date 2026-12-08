"""位置承诺 / 区域披露 / 可配置规则 的回归用例。

跑法：python tests/seat_rules_regression.py
依赖：票务 4000、闲鱼后台 8089、websocket 8090 都在跑。
只读：不写库、不改设置、不给真人发消息。
"""

import asyncio
import json
import os
import re
import sys
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from common.services import rule_config, seat_policy  # noqa: E402

TICKET = "http://127.0.0.1:4000"
XIANYU = "http://127.0.0.1:8089"
TPL_RONG = "a7c3764dac0eb27e7a8d90bd"
TPL_CAI = "fc3958be74439bdc4795a242"
TPL_BYUN = "f41d491b2cf8f7ebe736454e"
ACCOUNT = "2207900297890"

PASS = []
FAIL = []


def check(case_id, ok, detail):
    (PASS if ok else FAIL).append(case_id)
    print(("PASS " if ok else "FAIL ") + case_id + " — " + str(detail)[:300])


def post(url, body, token=None, timeout=60):
    data = json.dumps(body).encode()
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode())
        except Exception:
            return exc.code, {}


def get(url, token=None, timeout=60):
    headers = {}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode())
        except Exception:
            return exc.code, {}


def ask(template_id, question):
    status, body = post(TICKET + "/api/ask", {"templateId": template_id, "question": question})
    return status, body


# ---------- 存量配置 / 兜底配置 的离线回归（不发请求、不写真实库） ----------
class _FakeRecord:
    def __init__(self, value):
        self.value = value


class _FakeResult:
    def __init__(self, value):
        self._value = value

    def scalar_one_or_none(self):
        return self._value


class _FakeSession:
    """只模拟 load_seat_rules 用到的两次 execute + commit。"""

    def __init__(self, payload):
        self.record = _FakeRecord(payload)
        self.calls = 0
        self.commits = 0

    async def execute(self, _statement):
        self.calls += 1
        return _FakeResult(self.record.value if self.calls % 2 else self.record)

    async def commit(self):
        self.commits += 1


class _BrokenSession(_FakeSession):
    async def commit(self):
        self.commits += 1
        raise RuntimeError("模拟迁移写库失败")


def legacy_rules():
    """模拟线上存量配置：area_words 里还留着 VIP/SVIP。"""
    rules = rule_config.default_seat_rules()
    rules["area_words"] = ["区", "内场", "VIP", "SVIP", "vip", "SvIp", "看台"]
    rules["position_words"] = ["位置", "VIP", "几区"]
    return rules


def check_offline_rules():
    legacy = legacy_rules()
    normalized = rule_config.normalize_seat_rules(legacy)
    area = normalized["area_words"]
    check(
        "RULES-8 normalize 剔除遗留 VIP/SVIP",
        not any(str(w).casefold() in ("vip", "svip") for w in area)
        and "区" in area and "看台" in area,
        "area_words=%s" % area,
    )
    check(
        "RULES-9 position_words 不受过滤影响",
        "VIP" in normalized["position_words"],
        "position_words=%s" % normalized["position_words"],
    )
    fallback = seat_policy._fallback_normalize(legacy)
    check(
        "RULES-10 兜底 normalize 同步剔除",
        not any(str(w).casefold() in ("vip", "svip") for w in fallback["area_words"])
        and "VIP" in fallback["position_words"],
        "fallback.area_words=%s fallback.position_words=%s"
        % (fallback["area_words"], fallback["position_words"]),
    )

    ticket = {
        "level": "yes",
        "seat_policy": {"area_disclosure": "on_request", "can_search_position": True},
    }
    reply = "有的，6区，980票面，1400一张，位置随机。"
    ok_vip, reason_vip, _ = seat_policy.check_area_disclosure(
        reply, ticket, "VIP多少钱", normalized
    )
    ok_area, reason_area, _ = seat_policy.check_area_disclosure(
        reply, ticket, "6区还有吗", normalized
    )
    check(
        "RULES-11 问 VIP 不算问区域，区域被拦下",
        (not ok_vip) and "area_disclosure" in reason_vip,
        "allowed=%s reason=%s" % (ok_vip, reason_vip),
    )
    check(
        "RULES-12 问 6区仍能识别区域",
        ok_area and not reason_area,
        "allowed=%s reason=%s" % (ok_area, reason_area),
    )

    payload = json.dumps(legacy, ensure_ascii=False)
    session = _FakeSession(payload)
    loaded = asyncio.run(rule_config.load_seat_rules(session))
    stored = json.loads(session.record.value)
    check(
        "RULES-13 读路径一次性写回干净配置",
        session.commits == 1
        and not any(str(w).casefold() in ("vip", "svip") for w in loaded["area_words"])
        and not any(
            str(w).casefold() in ("vip", "svip") for w in stored.get("area_words") or []
        ),
        "commits=%s stored.area_words=%s" % (session.commits, stored.get("area_words")),
    )
    asyncio.run(rule_config.load_seat_rules(session))
    check(
        "RULES-14 配置已干净后不再重复 commit",
        session.commits == 1,
        "commits=%s" % session.commits,
    )
    broken = _BrokenSession(payload)
    try:
        loaded_broken = asyncio.run(rule_config.load_seat_rules(broken))
        raised = False
    except Exception as exc:
        loaded_broken, raised = {}, exc
    check(
        "RULES-15 迁移异常不外抛，读路径仍容错",
        (not raised)
        and bool(loaded_broken)
        and not any(
            str(w).casefold() in ("vip", "svip")
            for w in (loaded_broken.get("area_words") or [])
        ),
        "raised=%s area_words=%s" % (raised, loaded_broken.get("area_words")),
    )


def _slot_conflict_quote(days, faces):
    """按票务 /api/ask 2026-12 实测字段造的小样本（离线，不发请求）。"""
    return {
        "ok": True,
        "level": "maybe",
        "reply": "您问的日期或票面好像不止一个，我先跟您确认一下：具体是哪天、哪一档？我按您说的那个报准价。",
        "quote": None,
        "intent": {
            "faces": faces, "tiers": [], "showDays": days, "qty": None, "budget": None,
        },
        "stats": {"level": "maybe", "matched": 0, "found": False},
        "knowledge": {"faces": [980, 1280], "days": ["20", "21"]},
        "event": {"facts": {"dates": days, "faces": faces}},
    }


def check_offline_slot_conflict():
    """多日期/多票面冲突：槽位标记 + 硬提示词 + 反问张数兜底闸（纯函数，不发消息）。"""
    root = os.path.join(ROOT, "websocket")
    if root not in sys.path:
        sys.path.insert(0, root)
    from websocket.app.services.xianyu.ai_reply_engine import AIReplyEngine

    engine = AIReplyEngine()

    q1 = "20号980和21号980多少钱"
    q2 = "20号和21号980分别多少钱"
    q3 = "20号980多少钱"
    s1, s2, s3 = (engine.extract_slots(q) for q in (q1, q2, q3))
    check("SLOT-1 多日期槽位打冲突标记", s1["slot_conflict"] == "days" and s1["days"] == [20, 21], str(s1))
    check("SLOT-2 「分别多少钱」同样标记日期冲突", s2["slot_conflict"] == "days", str(s2))
    check("SLOT-3 单日期不误伤", s3["slot_conflict"] == "" and s3["days"] == [20], str(s3))
    check("SLOT-4 多票面单独标记", engine.extract_slots("20号980和1280多少钱")["slot_conflict"] == "faces", "faces")

    quote = _slot_conflict_quote([20, 21], [980])
    rule = engine.build_slot_conflict_rule(quote, s1, None)
    check(
        "SLOT-5 冲突提示词强调不是张数",
        "筛选条件冲突" in rule and "不是购买张数" in rule and "绝不问张数" in rule and "绝不报价" in rule,
        rule.replace("\n", " | ")[:200],
    )
    prompt = engine.compose_system_prompt(
        "price", {}, "", quote, q1, session_slots=s1,
    )
    check("SLOT-6 系统提示词确实带上冲突规则", "筛选条件冲突" in prompt and "不是购买张数" in prompt, "len=%d" % len(prompt))

    single = _slot_conflict_quote([20], [980])
    single["level"] = "yes"
    single["stats"]["level"] = "yes"
    check(
        "SLOT-7 单日期确定报价不加冲突规则",
        not engine.build_slot_conflict_rule(single, s3, None),
        "rule=%s" % engine.build_slot_conflict_rule(single, s3, None),
    )
    check(
        "SLOT-8 开关关掉回旧路径",
        not engine.build_slot_conflict_rule(quote, s1, {"guards": {"slot_conflict_clarify": False}}),
        "guard off",
    )

    old = getattr(engine, "_seat_rules_snapshot", {})
    try:
        bad = "20号和21号980的价我确认下，你要两张是吧？"
        final, passed, reason = engine.guard_ticket_reply(bad, quote, question=q1)
        check("SLOT-9 反问张数被兜底闸拦下", not passed and reason == "slot_conflict_qty_ask" and "哪天" in final,
              "passed=%s reason=%s reply=%s" % (passed, reason, final[:60]))
        engine._seat_rules_snapshot = {"guards": {"slot_conflict_clarify": False}}
        final_off, passed_off, reason_off = engine.guard_ticket_reply(bad, quote, question=q1)
        check("SLOT-10 关掉闸门后不再拦", passed_off and reason_off != "slot_conflict_qty_ask",
              "passed=%s reason=%s" % (passed_off, reason_off))
    finally:
        engine._seat_rules_snapshot = old

    defaults = rule_config.default_seat_rules()["guards"]
    normalized = rule_config.normalize_seat_rules({})["guards"]
    fallback = seat_policy._fallback_normalize({})["guards"]
    check(
        "SLOT-11 新闸门在三处默认均为开",
        defaults.get("slot_conflict_clarify") is True
        and normalized.get("slot_conflict_clarify") is True
        and fallback.get("slot_conflict_clarify") is True,
        "default=%s normalize=%s fallback=%s" % (
            defaults.get("slot_conflict_clarify"),
            normalized.get("slot_conflict_clarify"),
            fallback.get("slot_conflict_clarify"),
        ),
    )


def main():
    login_status, login = post(XIANYU + "/api/v1/auth/login", {"username": "admin", "password": "123456"})
    token = (login or {}).get("token")
    check("RULES-0 登录后台", status_ok(login_status, token), "status=%s token=%s" % (login_status, bool(token)))

    # 0. 存量配置 / 兜底配置离线回归（VIP/SVIP 不是区域词）
    check_offline_rules()
    # 0b. 槽位冲突（多日期/多票面不问张数）离线回归
    check_offline_slot_conflict()

    # 1. 票务：客户不问区域 → 回复不许主动报区域
    status, body = ask(TPL_CAI, "29号1988多少钱")
    reply = str(body.get("reply") or "")
    check("SEAT-1 不问区域不报区域", status == 200 and "6区" not in reply, "reply=" + reply[:120])
    check("SEAT-2 不问区域仍报对价格", (body.get("quote") or {}).get("unit") == 3800, "unit=%s" % (body.get("quote") or {}).get("unit"))

    # 2. 票务：客户问了区域 → 区域可报，价格不变
    status, body = ask(TPL_CAI, "29号1988内场")
    reply = str(body.get("reply") or "")
    check("SEAT-3 问了区域才报区域", status == 200 and "6区" in reply, "reply=" + reply[:120])
    check("SEAT-4 问了区域价格不变", (body.get("quote") or {}).get("unit") == 3800, "unit=%s" % (body.get("quote") or {}).get("unit"))
    policy = body.get("seat_policy") or {}
    check(
        "SEAT-5 同行票策略=按需报区域+可帮找",
        policy.get("area_disclosure") == "on_request"
        and policy.get("can_promise_row") is False
        and policy.get("can_search_position") is True,
        json.dumps(policy, ensure_ascii=False),
    )

    # 3. 代拍：不许出现区域
    status, body = ask(TPL_BYUN, "29号VIP多少钱")
    reply = str(body.get("reply") or "")
    has_area = any(word in reply for word in ("内场", "看台", "区", "SVIP", "VIP"))
    # VIP/SVIP 是票面档位不是位置，这里只要求不出现「X区/内场/看台」
    positional = any(word in reply for word in ("内场", "看台", "区"))
    check("SEAT-6 非确认档位不报位置", not positional, "reply=" + reply[:120])

    # 4. 闲鱼沙盒：正常报价不受影响
    status, body = post(
        XIANYU + "/api/v1/ai-global/preview",
        {"account_id": ACCOUNT, "template_id": TPL_RONG, "message": "20号980多少钱"},
        token,
    )
    data = (body or {}).get("data") or {}
    reply = str(data.get("reply") or "")
    check("SEAT-7 基准报价仍 1400", "1400" in reply or "1,400" in reply, "reply=" + reply[:120])
    check("SEAT-8 基准报价闸门放行", data.get("guarded") is False, "guarded=%s reason=%s" % (data.get("guarded"), data.get("reason")))

    # 5. 闲鱼沙盒：客户追问位置 → 不报价、只反问
    status, body = post(
        XIANYU + "/api/v1/ai-global/preview",
        {"account_id": ACCOUNT, "template_id": TPL_RONG, "message": "能要好点的位置吗"},
        token,
    )
    data = (body or {}).get("data") or {}
    reply = str(data.get("reply") or "")
    check(
        "SEAT-9 追问位置只反问不承诺",
        ("位置" in reply or "区" in reply or "排" in reply) and "1400" not in reply and "1,400" not in reply,
        "reply=" + reply[:160],
    )
    check(
        "SEAT-10 追问位置不许承诺排号",
        not any(word in reply for word in ("固定", "号座", "保证")),
        "reply=" + reply[:160],
    )

    # 5b. 多轮：已经报过 20号980=1400，客户接着问区域 / 说「随机就行」，
    #     价格不许漂（线上实测漂成过 1200：票务把没有票面的问句自己猜了一档）
    hist = [
        {"role": "user", "content": "20号980多少钱"},
        {"role": "assistant", "content": reply},
    ]
    for tag, q, must_quote in (
        ("SEAT-11 问区域不把价格带跑", "是哪个区的啊", False),
        ("SEAT-12 说随机就行价格仍是 1400", "行 随机就行", True),
    ):
        status, body = post(
            XIANYU + "/api/v1/ai-global/preview",
            {
                "account_id": ACCOUNT,
                "template_id": TPL_RONG,
                "message": q,
                "history": hist,
            },
            token,
        )
        data = (body or {}).get("data") or {}
        r = str(data.get("reply") or "")
        quoted = ("1400" in r) or ("1,400" in r)
        broken = ("？，" in r) or ("?," in r)
        check(
            tag,
            (quoted or not must_quote) and "1200" not in r and not broken,
            "reply=" + r[:160],
        )

    # 6. 配置接口：读得到、结构完整
    status, body = get(XIANYU + "/api/v1/seat-rules", token)
    rules = (((body or {}).get("data") or {}).get("rules")) or {}
    sources = rules.get("sources") or {}
    check("RULES-1 配置可读", status == 200 and bool(rules), "status=%s keys=%s" % (status, sorted(rules.keys())[:8]))
    check(
        "RULES-2 三档来源齐全",
        all(k in sources for k in ("owned", "group", "daipai")),
        "sources=%s" % sorted(sources.keys()),
    )
    check(
        "RULES-3 默认值符合业务",
        (sources.get("owned") or {}).get("report_area") == "always"
        and (sources.get("group") or {}).get("report_area") == "on_request"
        and (sources.get("daipai") or {}).get("report_area") == "never",
        json.dumps({k: (v or {}).get("report_area") for k, v in sources.items()}, ensure_ascii=False),
    )
    check("RULES-4 闸门开关齐全", len(rules.get("guards") or {}) >= 5, sorted((rules.get("guards") or {}).keys()))
    check("RULES-5 话术模板齐全", len(rules.get("templates") or {}) >= 5, sorted((rules.get("templates") or {}).keys()))

    # RULES-7：话术开头轮换必须下发（老板在页面能改，不写死在代码里）
    variants = rules.get("variants") or {}
    ok_variants = all(
        isinstance(variants.get(k), list) and len(variants.get(k)) >= 1
        for k in ("quote", "none", "ask")
    )
    check(
        "RULES-7 话术开头变体齐全",
        ok_variants,
        json.dumps(variants, ensure_ascii=False)[:160],
    )

    # 7. 配置未登录不可读（本仓统一用 body.code 表示业务码，HTTP 仍 200）
    status, body = get(XIANYU + "/api/v1/seat-rules")
    code = (body or {}).get("code")
    check(
        "RULES-6 未登录被拒",
        status in (401, 403) or code in (401, 403) or (body or {}).get("success") is False,
        "status=%s code=%s msg=%s" % (status, code, (body or {}).get("message")),
    )

    print("-" * 60)
    print("汇总：PASS=%d FAIL=%d 合计=%d" % (len(PASS), len(FAIL), len(PASS) + len(FAIL)))
    if FAIL:
        print("失败用例：" + ", ".join(FAIL))
        return 1
    return 0


def status_ok(status, token):
    return status == 200 and bool(token)


if __name__ == "__main__":
    sys.exit(main())
