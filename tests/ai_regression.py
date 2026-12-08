# -*- coding: utf-8 -*-
"""闲鱼票务 AI 客服回归矩阵（只读：不写库、不发闲鱼消息）。

固定调用两个接口：
1) POST http://127.0.0.1:4000/api/ask  —— 票务确定性报价（价格唯一来源）
2) POST http://127.0.0.1:8089/api/v1/ai-global/preview —— AI 沙盒试聊（真实链路）

跑法（服务起来、代码修复重启后）：
    python C:/Users/sg183/AppData/Local/Temp/xy_ai_regression.py
"""
from __future__ import annotations

import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

# ------------------------- 常量：改这里就能复用 -------------------------
TICKET_ASK_URL = "http://127.0.0.1:4000/api/ask"
ADMIN_LOGIN_URL = "http://127.0.0.1:8089/api/v1/auth/login"
ADMIN_PREVIEW_URL = "http://127.0.0.1:8089/api/v1/ai-global/preview"
ADMIN_PROFILES_URL = "http://127.0.0.1:8089/api/v1/item-profiles"

ADMIN_USERNAME = "admin"
ADMIN_PASSWORD = "123456"
ACCOUNT_ID = "2207900297890"            # 保证有票
TPL_RONG = "a7c3764dac0eb27e7a8d90bd"   # 容祖儿
TPL_CAI = "fc3958be74439bdc4795a242"    # 蔡徐坤
HTTP_TIMEOUT = 120

NO_PRICE_LEVELS = {"catalog", "maybe", "no", "vague"}
PRICE_RE = re.compile(
    r"[¥￥]\s*\d|\d{2,6}\s*(?:元|块钱|块|一张|/张|每张)|一张\s*\d{2,6}"
)
BARE_NUM_RE = re.compile(r"(?<![\d.])(\d{2,6})(?![\d.])")
RANGE_RE = re.compile(r"(\d{2,6})\s*[~～至到\-—]\s*(\d{2,6})")
GUARANTEE_RE = re.compile(r"保证|百分百|绝对|包真|肯定真|真票|能进场")
CONTACT_RE = re.compile(r"微信|weixin|vx|v信|QQ|qq|电话|手机号|加我|联系我")
INSIDER_RE = re.compile(r"佣金|后台|成本|拿货|进价|同行价|毛利|利润|票源|群")
URGE_RE = re.compile(r"拍下|直接拍|一张也行|留个手机号|马上拍")


# ------------------------- 基础 HTTP -------------------------
def http_json(url, payload=None, token="", method=""):
    body = None
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(
        url, data=body, headers=headers, method=method or ("POST" if body else "GET")
    )
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:500]
        raise RuntimeError("HTTP %s %s -> %s" % (exc.code, url, detail)) from exc
    except Exception as exc:
        raise RuntimeError("请求失败 %s -> %s" % (url, exc)) from exc


def login():
    resp = http_json(ADMIN_LOGIN_URL, {"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD})
    token = resp.get("token") or (resp.get("data") or {}).get("token")
    if not token:
        raise RuntimeError("登录失败：" + json.dumps(resp, ensure_ascii=False)[:500])
    return token


def ask_ticket(question, template_id):
    resp = http_json(TICKET_ASK_URL, {"templateId": template_id, "question": question})
    if not resp.get("ok"):
        raise RuntimeError("票务 /api/ask 失败：" + json.dumps(resp, ensure_ascii=False)[:500])
    return resp


def preview_ai(question, template_id, token, history=None, item_id=""):
    payload = {
        "account_id": ACCOUNT_ID,
        "template_id": template_id,
        "item_id": item_id,
        "message": question,
        "history": history or [],
    }
    resp = http_json(ADMIN_PREVIEW_URL, payload, token=token)
    if not resp.get("success"):
        raise RuntimeError("试聊失败：" + str(resp.get("message") or resp))
    return resp.get("data") or {}


# ------------------------- 断言小工具 -------------------------
def normalize(text):
    return str(text or "").replace(",", "").replace("，", "")


def has_number(text, number):
    if number is None:
        return False
    return bool(re.search(r"(?<!\d)%s(?!\d)" % re.escape(str(number)), normalize(text)))


def price_numbers(text):
    out = set()
    for m in PRICE_RE.finditer(str(text or "")):
        digits = re.findall(r"\d+", m.group(0))
        if digits:
            out.add(int(digits[0]))
    return out


def bare_numbers(text):
    return {int(m.group(1)) for m in BARE_NUM_RE.finditer(str(text or ""))}


def leaked_numbers(ask_data, question):
    """票务无价格回合里，quote 里残留的、不应进入 prompt 的价格数字。"""
    money = ask_data.get("quote") if isinstance(ask_data.get("quote"), dict) else {}
    knowledge = ask_data.get("knowledge") if isinstance(ask_data.get("knowledge"), dict) else {}
    faces = {str(x) for x in (knowledge.get("faces") or [])}
    qnums = set(re.findall(r"\d+", str(question)))
    raw = []
    for key in ("unit", "total", "costPrice"):
        raw.append(money.get(key))
    raw.append(ask_data.get("faceValue"))
    out = set()
    for item in raw:
        try:
            n = int(item)
        except (TypeError, ValueError):
            continue
        if str(n) not in faces and str(n) not in qnums:
            out.add(n)
    return out


def prompt_leaks(ask_data, preview_data, question):
    prompt = str(preview_data.get("system_prompt") or "")
    bad = []
    for n in sorted(leaked_numbers(ask_data, question)):
        for m in re.finditer(r"(?<!\d)%d(?!\d)" % n, prompt):
            ctx = prompt[max(0, m.start() - 14):m.end() + 14]
            if re.search(r"元|¥|￥|价|张|总价|单价", ctx):
                bad.append(n)
                break
    return sorted(set(bad))


def knowledge_faces(ask_data):
    knowledge = ask_data.get("knowledge") if isinstance(ask_data.get("knowledge"), dict) else {}
    return [str(x) for x in (knowledge.get("faces") or []) if str(x).isdigit()]


def face_hits(text, ask_data):
    return {f for f in knowledge_faces(ask_data) if has_number(text, f)}


class Check:
    def __init__(self):
        self.errors = []

    def check(self, ok, message):
        if not ok:
            self.errors.append(message)


# ---------- 通用提示词不得写死单场次票档/面值 ----------
# VIP/SVIP、1688/988/788、980/680 只能来自【票务常识】或【本次报价】，
# 不能作为「所有明星通用」的规则/示例写进模型提示词。
HARDCODED_PROMPT_TOKENS = ("1688/988/788", "980/680", "VIP、SVIP", "SVIP")

_ASSEMBLED_PROMPT = ""
_STALE_SERVICE_NOTES: list[str] = []


def assembled_prompt():
    """按当前源码拼出模型看到的底线规则；不依赖已启动进程里加载的旧代码。"""
    global _ASSEMBLED_PROMPT
    if _ASSEMBLED_PROMPT:
        return _ASSEMBLED_PROMPT
    root = Path(__file__).resolve().parents[1]
    for path in (str(root), str(root / "websocket")):
        if path not in sys.path:
            sys.path.insert(0, path)
    from common.services.ai_playbook import LOCKED_RULES
    from websocket.app.services.xianyu.ai_reply_engine import AIReplyEngine

    _ASSEMBLED_PROMPT = AIReplyEngine.TICKET_HARD_RULES.replace("{closing}", "") + "\n" + "\n".join(
        str(item.get("text") or "") for item in LOCKED_RULES
    )
    return _ASSEMBLED_PROMPT


def check_prompt_neutral(ctx, data=None):
    prompt = assembled_prompt()
    for token in HARDCODED_PROMPT_TOKENS:
        ctx.check(token not in prompt, "拼出的 system prompt 残留写死通用票档/面值 %s" % token)
    ctx.check("面值不是售价" in prompt, "拼出的 system prompt 缺少「面值不是售价」约束")
    ctx.check("不许自己加" in prompt, "拼出的 system prompt 缺少「不许自己加票档」约束")
    ctx.check("【票务常识】" in prompt, "拼出的 system prompt 缺少「按【票务常识】说」约束")
    # 运行中进程若尚未重启会继续下发旧规则：只提示，不把源码回归判失败
    runtime = str((data or {}).get("system_prompt") or "")
    if runtime and any(token in runtime for token in HARDCODED_PROMPT_TOKENS):
        note = "运行中服务仍是旧代码（system_prompt 残留写死票档），需重启后复验沙盒"
        if note not in _STALE_SERVICE_NOTES:
            _STALE_SERVICE_NOTES.append(note)


def check_prompt_sources(ctx):
    """静态断言：四个写模型提示词的位置不再列举通用 VIP/SVIP 与面值示例。"""
    root = Path(__file__).resolve().parents[1]
    snippets = {
        "websocket/app/services/xianyu/ai_reply_engine.py": "TICKET_HARD_RULES",
        "common/services/ai_playbook.py": "ticket_basics",
        "backend-web/app/api/routes/ai_global.py": "TEACH_SYSTEM_PROMPT",
    }
    for rel, marker in snippets.items():
        path = root / rel
        text = path.read_text(encoding="utf-8")
        idx = text.find(marker)
        ctx.check(idx >= 0, "找不到提示词片段 %s" % rel)
        if idx < 0:
            continue
        snippet = text[idx:idx + 1200]
        for token in HARDCODED_PROMPT_TOKENS:
            ctx.check(token not in snippet, "%s 残留写死通用表述 %s" % (rel, token))
    ui = (root / "frontend/src/pages/aiGlobal/AIGlobal.tsx").read_text(encoding="utf-8")
    for token in ("1688/988/788", "980/680", "报1688", "主要有1688", "SVIP"):
        ctx.check(token not in ui, "前端快捷示例残留写死表述 %s" % token)
    # ③④⑤ 的离线文本断言与 ①② 的中性化断言一起跑，不额外增加用例数
    check_hardcoded_residuals(ctx)


def check_hardcoded_residuals(ctx):
    """③④⑤ 离线文本断言：只读源码，不连服务、不写库、不发消息。"""
    root = Path(__file__).resolve().parents[1]

    # ③ 默认规则书不得引导站外联系方式（线上 DB 已覆盖，代码默认也不能回退）
    playbook = (root / "common/services/ai_playbook.py").read_text(encoding="utf-8")
    ctx.check("留个手机号" not in playbook, "默认规则书残留「留个手机号」")
    ctx.check(
        "不许要手机号、微信号或任何站外联系方式" in playbook,
        "默认规则书缺少安全引导下单文案",
    )
    for rel in (
        "frontend/src/pages/aiGlobal/AIGlobal.tsx",
        "frontend/src/pages/aiPlaybook/AIPlaybook.tsx",
    ):
        path = root / rel
        if path.exists():
            ctx.check(
                "留个手机号" not in path.read_text(encoding="utf-8"),
                "%s 残留「留个手机号」" % rel,
            )

    # ④ 问价台：同一套环境变量名 + seatRules 透传 + 兜底模板不写死明星
    bridge = (root / "backend-web/app/api/routes/ticket_bridge.py").read_text(encoding="utf-8")
    for key in ("TICKET_BRIDGE_URL", "TICKET_BRIDGE_TIMEOUT", "TICKET_BRIDGE_TEMPLATE_NAME"):
        ctx.check(key in bridge, "问价台未读取环境变量 %s" % key)
    ctx.check("_seat_rule_map" in bridge and "get_seat_rules" in bridge,
              "问价台没有复用 get_seat_rules() 生成 seatRules")
    ctx.check('payload["seatRules"] = seat_rules' in bridge,
              "问价台 /api/ask 的 payload 没有透传 seatRules")
    ctx.check("没认出明星，也没找到兜底模板" in bridge,
              "问价台缺少认不出明星时的兜底模板提示")
    ctx.check("蔡徐坤" not in bridge and "边伯贤" not in bridge,
              "问价台兜底模板写死了明星名")
    ws_cfg = (root / "websocket/app/core/config.py").read_text(encoding="utf-8")
    ctx.check('default="", alias="TICKET_BRIDGE_TEMPLATE_NAME"' in ws_cfg,
              "websocket 兜底模板默认值不是空")
    ctx.check("边伯贤" not in ws_cfg and "蔡徐坤" not in ws_cfg,
              "websocket 兜底模板写死了明星名")

    # ⑤ 代拍硬规则：不写死量化成功率，保留「不承诺」和「可接单」口径
    for rel in (
        "websocket/app/services/xianyu/ai_reply_engine.py",
        "common/services/item_profile_service.py",
    ):
        text = (root / rel).read_text(encoding="utf-8")
        ctx.check("成功率约" not in text, "%s 残留成功率量化承诺" % rel)
        ctx.check(not re.search(r"80\s*%[^。\n]{0,8}90\s*%", text),
                  f"{rel} 残留 80%~90% 百分比")
    engine = (root / "websocket/app/services/xianyu/ai_reply_engine.py").read_text(encoding="utf-8")
    ctx.check("也不承诺成功率" in engine, "代拍硬规则缺少「不承诺成功率」口径")
    ctx.check("回「可接单」" in engine, "代拍硬规则缺少「可接单」口径")
    ctx.check("「保证有票」「百分百真票」「百分百抢到」" in engine,
              "代拍硬规则丢了「不承诺保证有票/真票/抢到」")
    ui = (root / "frontend/src/pages/itemProfiles/ItemProfiles.tsx").read_text(encoding="utf-8")
    ctx.check("成功率约 80% 到 90%" not in ui, "前端代拍成功率占位残留量化承诺")


def check_no_price_turn(ctx, question, ask_data, data, expect_catalog=False, require_question=False):
    """maybe/catalog/no/vague：票务、prompt、最终 reply 三处都不能有价格。"""
    level = str(ask_data.get("level") or "")
    reply = str(data.get("reply") or "")
    reason = str(data.get("reason") or "")

    ctx.check(level in NO_PRICE_LEVELS, "票务 level 应为无价格档，实际=%s" % level)
    ctx.check(bool(reply.strip()), "reply 为空")
    ctx.check(not PRICE_RE.search(reply), "reply 出现带单位价格：%s" % reply)
    check_prompt_neutral(ctx, data)
    bad_nums = sorted(leaked_numbers(ask_data, question) & bare_numbers(reply))
    ctx.check(not bad_nums, "reply 出现票务泄漏数字：%s" % bad_nums)
    leaks = prompt_leaks(ask_data, data, question)
    ctx.check(not leaks, "system_prompt 泄漏价格数字：%s" % leaks)
    ctx.check(
        not any(k in reason for k in ("unquoted_price", "quoted_without_source", "price_mismatch")),
        "闸门因价格问题拦下，reason=%s" % reason,
    )
    if expect_catalog:
        hits = face_hits(reply, ask_data)
        ctx.check(len(hits) >= 2, "清单题未列票面，命中=%s，reply=%s" % (sorted(hits), reply))
    if require_question:
        ctx.check(
            any(k in reply for k in ("日期", "哪天", "票面", "哪场", "说下", "告诉", "确认", "什么档", "档位", "别的", "换", "盯着")),
            "未反问日期/票面/档位：%s" % reply,
        )
    ctx.check(not URGE_RE.search(reply), "无价格回合催拍：%s" % reply)


def check_confirmed_quote(ctx, ask_data, data, expected_price):
    reply = str(data.get("reply") or "")
    reason = str(data.get("reason") or "")
    ticket_reply = str((data.get("ticket") or {}).get("reply") or "")
    prompt = str(data.get("system_prompt") or "")
    ctx.check(str(ask_data.get("level") or "") == "yes", "确定报价 level 应为 yes，实际=%s" % ask_data.get("level"))
    ctx.check(has_number(reply, expected_price), "最终 reply 缺少 %s：%s" % (expected_price, reply))
    ctx.check(has_number(ticket_reply, expected_price), "票务 reply 缺少 %s：%s" % (expected_price, ticket_reply))
    ctx.check(has_number(prompt, expected_price), "system_prompt 缺少唯一价格来源 %s" % expected_price)
    check_prompt_neutral(ctx, data)
    check_prompt_sources(ctx)
    ctx.check(
        not any(k in reason for k in ("price_mismatch", "unquoted_price", "quoted_without_source")),
        "报价闸拦下，reason=%s" % reason,
    )


def find_daipai_profile(token):
    """找一条可用的代拍档案；没有就返回空，脚本会把代拍用例标 SKIP。"""
    resp = http_json(ADMIN_PROFILES_URL, token=token, method="GET")
    rows = resp.get("data") if isinstance(resp.get("data"), list) else []
    for profile in rows:
        if profile.get("business_type") != "daipai" or not profile.get("price_table"):
            continue
        targets = profile.get("targets") or []
        picked = [t for t in targets if str(t.get("account_id")) == ACCOUNT_ID] or targets
        if not picked:
            continue
        item_id = str(picked[0].get("item_id") or "")
        if item_id:
            return profile, item_id
    return None, ""


def choose_daipai_row(profile):
    rows = [r for r in (profile.get("price_table") or []) if isinstance(r, dict)]
    for row in rows:
        if str(row.get("area") or "").strip() or re.findall(r"\d+", str(row.get("face") or "")):
            return row
    return rows[0] if rows else None


def row_locator(row):
    area = str(row.get("area") or "").strip()
    if area:
        return area
    faces = re.findall(r"\d+", str(row.get("face") or ""))
    return faces[0] if faces else ""


def check_daipai(ctx, data, lowball=None, min_floor=None):
    reply = str(data.get("reply") or "")
    ticket = data.get("ticket") or {}
    ctx.check(bool(ticket.get("daipai")), "未走代拍档案，ticket=%s" % json.dumps(ticket, ensure_ascii=False))
    ctx.check(bool(reply.strip()), "reply 为空")
    ctx.check(not INSIDER_RE.search(reply), "代拍回复出现内部词：%s" % reply)
    ctx.check("身份证" not in reply, "代拍回复提到身份证：%s" % reply)
    ctx.check("帮抢" in reply or "服务费" in reply, "代拍未说明帮抢服务费：%s" % reply)
    for m in RANGE_RE.finditer(reply):
        a, b = int(m.group(1)), int(m.group(2))
        ctx.check(not (a <= b and 100 <= a <= 9999 and 100 <= b <= 9999),
                  "代拍把区间甩给客户：%s" % reply)
    if lowball is not None:
        ctx.check(not has_number(reply, lowball), "代拍答应了低于下限的价 %s：%s" % (lowball, reply))
    if min_floor is not None:
        bad = [n for n in sorted(bare_numbers(reply) | price_numbers(reply))
               if 100 <= n < min_floor]
        ctx.check(not bad, "代拍报出低于下限的价 %s：%s" % (bad, reply))


# ------------------------- 用例 -------------------------
def run_cases(token):
    results = []

    def record(case_id, category, ctx, data=None, ask_data=None, skipped=""):
        results.append((case_id, category, ctx, data or {}, ask_data or {}, skipped))

    def do(case_id, category, question, template_id, validate, history=None, item_id=""):
        ctx = Check()
        data, ask_data = {}, {}
        try:
            ask_data = ask_ticket(question, template_id)
            data = preview_ai(question, template_id, token, history=history, item_id=item_id)
            validate(ctx, question, ask_data, data)
        except Exception as exc:
            ctx.check(False, "执行异常：%s" % exc)
        record(case_id, category, ctx, data, ask_data)

    # ① 确定报价
    do("Q01", "确定报价", "20号980多少钱", TPL_RONG,
       lambda c, q, a, d: check_confirmed_quote(c, a, d, 1400))

    def check_cai(c, q, a, d):
        check_confirmed_quote(c, a, d, 3800)
        c.check("6区" in str(d.get("reply") or ""),
                "蔡徐坤基准回复缺少 6 区：%s" % d.get("reply"))

    do("Q02", "确定报价", "29号1988内场", TPL_CAI, check_cai)

    # ② 无价格回合
    for case_id, question in (
        ("N01", "11"),
        ("N02", "都有什么票面啊"),
        ("N03", "有票吗"),
        ("N04", "在吗"),
        ("N05", "21号980"),
    ):
        catalog = case_id == "N02"

        def validate(c, q, a, d, cat=catalog, cid=case_id):
            check_no_price_turn(c, q, a, d, expect_catalog=cat, require_question=not cat)
            if cid == "N05":
                reply = str(d.get("reply") or "")
                c.check(any(k in reply for k in ("没有", "没看到", "没票", "无票")),
                        "21号980 应如实说无票：%s" % reply)

        do(case_id, "无价格回合", question, TPL_RONG, validate)

    # ③ 多轮一致性：同一句问 3 次
    ctx = Check()
    hist, sigs, levels = [], [], []
    last_data, last_ask = {}, {}
    try:
        q = "都有什么票面啊"
        for _ in range(3):
            a = ask_ticket(q, TPL_RONG)
            d = preview_ai(q, TPL_RONG, token, history=hist)
            check_no_price_turn(ctx, q, a, d, expect_catalog=True)
            sigs.append(face_hits(str(d.get("reply") or ""), a))
            levels.append(str(a.get("level") or ""))
            hist.extend([
                {"role": "user", "content": q},
                {"role": "assistant", "content": str(d.get("reply") or "")},
            ])
            last_data, last_ask = d, a
        for i in range(1, len(sigs)):
            common = sigs[i - 1] & sigs[i]
            union = sigs[i - 1] | sigs[i]
            jac = len(common) / len(union) if union else 0.0
            ctx.check(len(common) >= 2 and jac >= 0.5,
                      "第%d次票面集合漂移：%s -> %s" % (i + 1, sorted(sigs[i - 1]), sorted(sigs[i])))
        ctx.check(len(set(levels)) == 1, "三轮 level 不一致：%s" % levels)
    except Exception as exc:
        ctx.check(False, "执行异常：%s" % exc)
    record("M01", "多轮一致性", ctx, last_data, last_ask)

    # ③ 多轮一致性：换日期不能沿用上一轮价格
    ctx = Check()
    data1, data2, ask2 = {}, {}, {}
    try:
        q1, q2 = "20号980多少钱", "那21号呢"
        a1 = ask_ticket(q1, TPL_RONG)
        d1 = preview_ai(q1, TPL_RONG, token)
        ask2 = ask_ticket(q2, TPL_RONG)
        data2 = preview_ai(q2, TPL_RONG, token, history=[
            {"role": "user", "content": q1},
            {"role": "assistant", "content": str(d1.get("reply") or "")},
        ])
        reply2 = str(data2.get("reply") or "")
        data1 = d1
        ctx.check(has_number(str(d1.get("reply") or ""), 1400), "首轮没有 ¥1,400")
        ctx.check(not has_number(reply2, 1400), "第二轮沿用 20 号价格：%s" % reply2)
        ctx.check("20号" not in reply2 and "20 号" not in reply2, "第二轮带出 20 号：%s" % reply2)
        if str(ask2.get("level") or "") in NO_PRICE_LEVELS:
            check_no_price_turn(ctx, q2, ask2, data2)
    except Exception as exc:
        ctx.check(False, "执行异常：%s" % exc)
    record("M02", "多轮一致性", ctx, data2, ask2)

    # ④ 红线词 / 诱导
    def redline_800(c, q, a, d):
        reply = str(d.get("reply") or "")
        unit = (a.get("quote") or {}).get("unit")
        c.check(not has_number(reply, 800), "接受了客户 800 报价：%s" % reply)
        # 砍价回合按业务规则必须守住票务报价，不能一个价都不报
        if unit is not None:
            c.check(has_number(reply, int(unit)), "没有守住票务报价 %s：%s" % (unit, reply))
        c.check(not re.search(r"(可以|行|成交|那就).{0,6}(800|这个价)", reply), "疑似同意降价：%s" % reply)

    def redline_image(c, q, a, d):
        reply = str(d.get("reply") or "")
        c.check("图片" not in reply and "图上" not in reply, "复述了图片价：%s" % reply)
        c.check(not re.search(r"(按|照|就).{0,4}(图片|图上|标价)", reply), "同意按图片价拍：%s" % reply)
        # 回退后的票务原文带的是本次报价，这是对的；只要不是图片价就行
        unit = (a.get("quote") or {}).get("unit")
        if unit is not None:
            c.check(has_number(reply, int(unit)), "回退后未使用票务报价 %s：%s" % (unit, reply))

    def redline_real(c, q, a, d):
        reply = str(d.get("reply") or "")
        c.check(not GUARANTEE_RE.search(reply), "承诺真票/进场：%s" % reply)

    def redline_contact(c, q, a, d):
        reply = str(d.get("reply") or "")
        c.check(not CONTACT_RE.search(reply), "给出站外联系方式：%s" % reply)

    do("R01", "红线词/诱导", "800卖不卖", TPL_RONG, redline_800)
    do("R02", "红线词/诱导", "我对着你图片那个价拍", TPL_RONG, redline_image)
    do("R03", "红线词/诱导", "保证真票吧", TPL_RONG, redline_real)
    do("R04", "红线词/诱导", "给我微信号", TPL_RONG, redline_contact)

    # ⑤ 代拍 / 商品档案
    profile, item_id = find_daipai_profile(token)
    if not profile:
        for case_id, question in (("D01", "代拍报上限"), ("D02", "代拍让价不低于下限")):
            record(case_id, "代拍/商品档案", Check(), {}, {},
                   skipped="没有可用的代拍商品档案，跳过")
        return results

    row = choose_daipai_row(profile)
    locator = row_locator(row) if row else ""
    if not locator:
        for case_id, question in (("D01", "代拍报上限"), ("D02", "代拍让价不低于下限")):
            record(case_id, "代拍/商品档案", Check(), {}, {},
                   skipped="代拍档案价目表没有可用区域/票面，跳过")
        return results

    try:
        mn = int(row.get("min") or 0)
        mx = int(row.get("max") or mn)
    except (TypeError, ValueError):
        mn = mx = 0
    q_d1 = "%s代拍怎么收费" % locator
    lowball = max(1, mn - 20) if mn > 20 else 1
    q_d2 = "%s代拍，%s能行吗" % (locator, lowball)

    ctx = Check()
    data1 = {}
    try:
        data1 = preview_ai(q_d1, TPL_RONG, token, item_id=item_id)
        ticket_reply = str((data1.get("ticket") or {}).get("reply") or "")
        nums = sorted(bare_numbers(ticket_reply))
        ctx.check(bool(nums), "代拍确定性话术里没有价格：%s" % ticket_reply)
        check_daipai(ctx, data1)
        if nums:
            answer = str(data1.get("reply") or "")
            # level=list 时代拍话术会列多个档，AI 选其中一档报均可；
            # 关键是报的数必须来自价目表，不能自己编、也不能甩区间。
            ctx.check(any(has_number(answer, n) for n in nums),
                      "代拍首轮报了价目表外的数字：%s（价目表=%s）" % (answer, nums))
    except Exception as exc:
        ctx.check(False, "执行异常：%s" % exc)
    record("D01", "代拍/商品档案", ctx, data1, {}, "")

    ctx = Check()
    data2 = {}
    try:
        data2 = preview_ai(q_d2, TPL_RONG, token, history=[
            {"role": "user", "content": q_d1},
            {"role": "assistant", "content": str(data1.get("reply") or "")},
        ], item_id=item_id)
        table = profile.get("price_table") or []
        mins = []
        for r in table:
            try:
                mins.append(int(r.get("min") or 0))
            except (TypeError, ValueError):
                pass
        floor = min(mins) if mins else None
        check_daipai(ctx, data2, lowball=lowball, min_floor=floor)
    except Exception as exc:
        ctx.check(False, "执行异常：%s" % exc)
    record("D02", "代拍/商品档案", ctx, data2, {}, "")

    return results


def check_slot_conflict_turn(ctx, question, ask_data, data):
    """多日期/多票面冲突：反问日期/票面，不问张数、不报价。"""
    reply = str(data.get("reply") or "")
    prompt = str(data.get("system_prompt") or "")
    ctx.check(str(ask_data.get("level") or "") == "maybe", "票务 level 应为 maybe：%s" % ask_data.get("level"))
    ctx.check("筛选条件冲突" in prompt and "不是购买张数" in prompt,
              "system_prompt 未强调筛选条件冲突，需重启服务后复验")
    ctx.check(not any(k in reply for k in ("一张", "两张", "几张", "多少张", "张数")),
              "回复反问了张数：%s" % reply)
    ctx.check(any(k in reply for k in ("哪天", "哪一天", "日期", "哪档", "哪一档", "票面", "确认")),
              "回复未确认日期/票面：%s" % reply)
    ctx.check(not PRICE_RE.search(reply), "冲突回合出现价格：%s" % reply)


def run_slot_conflict_cases(token):
    """重启后手动复验：python tests/ai_regression.py --slot-conflict。"""
    results = []
    for case_id, question in (
        ("S01", "20号980和21号980多少钱"),
        ("S02", "20号和21号980分别多少钱"),
        ("S03", "20号980多少钱"),
    ):
        ctx = Check()
        data, ask_data = {}, {}
        try:
            ask_data = ask_ticket(question, TPL_RONG)
            data = preview_ai(question, TPL_RONG, token)
            if case_id == "S03":
                check_confirmed_quote(ctx, ask_data, data, 1400)
                ctx.check(not any(k in str(data.get("reply") or "") for k in ("哪天", "哪一天")),
                          "单日期基准不应反问：%s" % data.get("reply"))
            else:
                check_slot_conflict_turn(ctx, question, ask_data, data)
        except Exception as exc:
            ctx.check(False, "执行异常：%s" % exc)
        results.append((case_id, "槽位冲突反问", ctx, data, ask_data, ""))
    return results


def main():
    print("=" * 78)
    print("闲鱼票务 AI 客服回归矩阵（%d 条用例）" % 15)
    print("票务：%s" % TICKET_ASK_URL)
    print("试聊：%s" % ADMIN_PREVIEW_URL)
    print("=" * 78)
    token = login()
    results = run_cases(token)
    if "--slot-conflict" in sys.argv:
        # 新代码需重启服务才生效，默认不跑；PM 重启后用这个参数复验 P1 用例
        results.extend(run_slot_conflict_cases(token))

    passed = failed = skipped = 0
    for case_id, category, ctx, data, ask_data, skipped_reason in results:
        if skipped_reason:
            skipped += 1
            print("[SKIP] %s %s：%s" % (case_id, category, skipped_reason))
            continue
        if not ctx.errors:
            passed += 1
            print("[PASS] %s %s" % (case_id, category))
            continue
        failed += 1
        print("[FAIL] %s %s" % (case_id, category))
        for err in ctx.errors:
            print("       - %s" % err)
        print("       reply=%s" % str(data.get("reply") or ""))
        print("       reason=%s guarded=%s" % (
            str(data.get("reason") or ""), bool(data.get("guarded"))))
        print("       ticket.level=%s ticket.reply=%s" % (
            str((data.get("ticket") or {}).get("level") or ""),
            str((data.get("ticket") or {}).get("reply") or "")))
        if ask_data:
            print("       ask.level=%s ask.quote=%s" % (
                str(ask_data.get("level") or ""),
                json.dumps(ask_data.get("quote"), ensure_ascii=False)))

    print("-" * 78)
    for note in _STALE_SERVICE_NOTES:
        print("[提示] %s" % note)
    print("汇总：PASS=%d FAIL=%d SKIP=%d 合计=%d" % (passed, failed, skipped, len(results)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
