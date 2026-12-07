"""ticket-ask-v1 接口契约守约测试（闲鱼仓侧）。

零依赖：只用标准库 urllib / json / unittest，不 import 业务代码、不写库、不发消息。
直接调票务 4000 的 /api/ask（这正是闲鱼票务桥 ask_ticket() 读到的原始结果），
并在能发现账号时再走 8089 沙盒或 8090 /internal/ai/preview，检查闲鱼侧透传的
data.ticket 是否保留 quote_id / event。

跑法：
    python tests/test_api_contract.py
环境变量（可选）：
    TICKET_BASE_URL  默认 http://127.0.0.1:4000
    BACKEND_BASE_URL 默认 http://127.0.0.1:8089
    WS_BASE_URL      默认 http://127.0.0.1:8090
    CONTRACT_TOKEN   8089 登录 token；有它才走 8089 沙盒（否则走 8090）
    CONTRACT_INTERNAL_TOKEN 8090 的 X-Internal-Token（/internal 接口需要）
    CONTRACT_ACCOUNT_ID 指定沙盒账号；不给则从 8090 连接统计里发现

★ 契约变更时怎么更新 ★
1) 先升 docs/接口契约-ticket-ask-v1.md 的版本号并写明变更；
2) 同步改本文件的 REQUIRED_TOP / QUOTE_FIELDS / EVENT_FIELDS / FACT_FIELDS 与断言；
3) 同步改 wx-cli-ticket/tests/contract.mjs；
4) 两边全绿才算完成。只改服务端不改测试视为破坏契约。
"""
from __future__ import annotations

import json
import os
import re
import unittest
import urllib.error
import urllib.request
from datetime import datetime
from typing import Any

TICKET_BASE = os.environ.get("TICKET_BASE_URL", "http://127.0.0.1:4000").rstrip("/")
BACKEND_BASE = os.environ.get("BACKEND_BASE_URL", "http://127.0.0.1:8089").rstrip("/")
WS_BASE = os.environ.get("WS_BASE_URL", "http://127.0.0.1:8090").rstrip("/")
CONTRACT_VERSION = "ticket-ask-v1"
TIMEOUT = 15

KNOWN_IDS = {
    "容祖儿": "a7c3764dac0eb27e7a8d90bd",
    "蔡徐坤": "fc3958be74439bdc4795a242",
    "边伯贤": "f41d491b2cf8f7ebe736454e",
}

# ---- 契约常量：改字段必须先升契约版本 ----
REQUIRED_TOP = ("ok", "level", "quote", "reply", "quote_id", "event", "stats")
QUOTE_FIELDS = ("cost", "unit", "qty", "total", "costTotal", "profit", "marginPct")
EVENT_FIELDS = (
    "template_id", "question", "facts", "level", "hit_source", "cost_price",
    "sale_price", "qty", "total_price", "markup_rule_id", "rule_summary", "ask_at",
)
FACT_FIELDS = ("dates", "faces", "sections", "qty", "budget", "artists")
QUOTE_ID_RE = re.compile(r"^q_[0-9a-fA-F]{32}$")
# 与契约文档一致：reply 里出现 ¥ / 元 / 一张多少钱 即视为带价。票面数字不算价。
PRICE_MARK_RE = re.compile(r"[¥￥]|元|一张多少钱")


def http_json(method: str, url: str, body: dict[str, Any] | None = None,
              token: str = "", internal_token: str = "") -> dict[str, Any]:
    """只用 urllib 发一个 JSON 请求；网络错误也返回 dict，便于断言打印原因。"""
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    if internal_token:
        headers["X-Internal-Token"] = internal_token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = {"error": raw[:200]}
        parsed["_http_status"] = exc.code
        return parsed
    except Exception as exc:  # URLError / timeout / 非法 JSON
        return {"_error": f"{type(exc).__name__}: {exc}"}


def is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def near(a: Any, b: Any) -> bool:
    return is_num(a) and is_num(b) and abs(a - b) < 0.01


def parseable_date(v: Any) -> bool:
    if not isinstance(v, str):
        return False
    try:
        datetime.fromisoformat(v.replace("Z", "+00:00"))
        return True
    except ValueError:
        return False


def top_errors(d: Any) -> list[str]:
    errs: list[str] = []
    if not isinstance(d, dict):
        return ["响应不是 object"]
    for k in REQUIRED_TOP:
        if k not in d:
            errs.append(f"缺少顶层字段 {k}")
    if not isinstance(d.get("ok"), bool):
        errs.append(f"ok 非 boolean: {d.get('ok')!r}")
    if not isinstance(d.get("level"), str):
        errs.append(f"level 非 string: {d.get('level')!r}")
    if d.get("quote") is not None and not isinstance(d.get("quote"), dict):
        errs.append(f"quote 非 object|null: {d.get('quote')!r}")
    if not isinstance(d.get("reply"), str):
        errs.append(f"reply 非 string: {d.get('reply')!r}")
    qid = d.get("quote_id")
    if not isinstance(qid, str) or not QUOTE_ID_RE.match(qid):
        errs.append(f"quote_id 不符合 q_<32hex>: {qid!r}")
    if not isinstance(d.get("event"), dict):
        errs.append(f"event 非 object: {d.get('event')!r}")
    if not isinstance(d.get("stats"), dict):
        errs.append(f"stats 非 object: {d.get('stats')!r}")
    return errs


def event_errors(d: dict[str, Any], quote: dict[str, Any] | None = None) -> list[str]:
    """校验 event；quote 给了就顺带校验 yes 档位的交叉一致性。"""
    errs: list[str] = []
    e = d.get("event")
    if not isinstance(e, dict):
        return ["event 缺失或非 object"]
    for k in EVENT_FIELDS:
        if k not in e:
            errs.append(f"event 缺少 {k}")
    for k in ("template_id", "question", "level", "hit_source",
              "markup_rule_id", "rule_summary", "ask_at"):
        if k in e and not isinstance(e[k], str):
            errs.append(f"event.{k} 非 string: {e[k]!r}")
    if "ask_at" in e and not parseable_date(e["ask_at"]):
        errs.append(f"event.ask_at 不是可解析时间: {e['ask_at']!r}")
    f = e.get("facts")
    if not isinstance(f, dict):
        errs.append("event.facts 非 object")
    else:
        for k in FACT_FIELDS:
            if k not in f:
                errs.append(f"event.facts 缺少 {k}")
        for k in ("dates", "faces", "sections", "artists"):
            if k in f and not isinstance(f[k], list):
                errs.append(f"event.facts.{k} 非 array: {f[k]!r}")
        for k in ("qty", "budget"):
            if k in f and f[k] is not None and not is_num(f[k]):
                errs.append(f"event.facts.{k} 非 number|null: {f[k]!r}")
    for k in ("cost_price", "sale_price", "total_price"):
        if k in e and e[k] is not None and not is_num(e[k]):
            errs.append(f"event.{k} 非 number|null: {e[k]!r}")
    if "qty" in e and (not is_num(e["qty"]) or e["qty"] < 1):
        errs.append(f"event.qty 非正整数: {e['qty']!r}")
    if "level" in e and isinstance(d.get("level"), str) and e["level"] != d["level"]:
        errs.append(f"event.level({e['level']!r}) != level({d.get('level')!r})")
    if d.get("level") == "yes" and isinstance(quote, dict):
        for a, b in (("cost_price", "cost"), ("sale_price", "unit"),
                     ("qty", "qty"), ("total_price", "total")):
            if not near(e.get(a), quote.get(b)):
                errs.append(f"event.{a}({e.get(a)!r}) != quote.{b}({quote.get(b)!r})")
    return errs


def quote_errors(d: dict[str, Any]) -> list[str]:
    errs: list[str] = []
    q = d.get("quote")
    if not isinstance(q, dict):
        return ["quote 缺失或非 object"]
    for k in QUOTE_FIELDS:
        if k not in q:
            errs.append(f"quote 缺少 {k}")
    for k in QUOTE_FIELDS:
        if k in q and not is_num(q[k]):
            errs.append(f"quote.{k} 非 number: {q[k]!r}")
    if not near(q.get("total"), (q.get("unit") or 0) * (q.get("qty") or 0)):
        errs.append("quote.total != unit*qty")
    if not near(q.get("costTotal"), (q.get("cost") or 0) * (q.get("qty") or 0)):
        errs.append("quote.costTotal != cost*qty")
    if not near(q.get("profit"), (q.get("total") or 0) - (q.get("costTotal") or 0)):
        errs.append("quote.profit != total-costTotal")
    return errs


def ask_ticket(template_id: str, question: str) -> dict[str, Any]:
    return http_json("POST", TICKET_BASE + "/api/ask",
                     {"templateId": template_id, "question": question, "limit": 15})


def find_template_id(case: unittest.TestCase) -> str:
    r = http_json("GET", TICKET_BASE + "/api/templates")
    case.assertTrue(isinstance(r, dict) and r.get("ok") is True,
                    f"/api/templates 不可用: {r!r}")
    tpls = r.get("templates")
    case.assertTrue(isinstance(tpls, list) and len(tpls) > 0, "票务系统没有模板")
    for t in tpls:
        if isinstance(t, dict) and "容祖儿" in str(t.get("name") or ""):
            return str(t["_id"])
    return KNOWN_IDS["容祖儿"]


class TicketAskContractTest(unittest.TestCase):
    """直接校验票务 /api/ask：闲鱼票务桥读到的就是这份结果。"""

    def test_templates_contract(self):
        r = http_json("GET", TICKET_BASE + "/api/templates")
        self.assertTrue(isinstance(r, dict) and r.get("ok") is True, f"响应异常: {r!r}")
        tpls = r.get("templates")
        self.assertIsInstance(tpls, list, f"templates 非 array: {tpls!r}")
        for t in tpls:
            self.assertIsInstance(t, dict)
            self.assertIsInstance(t.get("_id"), str, f"模板缺 _id: {t!r}")
            self.assertIsInstance(t.get("name"), str, f"模板缺 name: {t!r}")

    def test_ask_top_level_and_quote_id(self):
        d = ask_ticket(find_template_id(self), "20号980多少钱")
        errs = top_errors(d)
        self.assertEqual(errs, [], f"顶层契约不符: {errs}; 响应={json.dumps(d, ensure_ascii=False)[:400]}")
        self.assertIs(d.get("ok"), True)

    def test_yes_quote_baseline(self):
        d = ask_ticket(find_template_id(self), "20号980多少钱")
        self.assertEqual(top_errors(d), [],
                         f"顶层契约不符: {json.dumps(d, ensure_ascii=False)[:600]}")
        self.assertEqual(d.get("level"), "yes", f"基准问句应确认报价: {d.get('level')!r}")
        errs = quote_errors(d)
        self.assertEqual(errs, [], f"quote 契约不符: {errs}; quote={d.get('quote')!r}")
        self.assertTrue(near(d["quote"].get("unit"), 1400),
                        f"基准报价 unit 期望 1400，实际 {d['quote'].get('unit')!r}")

    def test_event_fields(self):
        d = ask_ticket(find_template_id(self), "20号980多少钱")
        self.assertEqual(top_errors(d), [],
                         f"顶层契约不符: {json.dumps(d, ensure_ascii=False)[:600]}")
        self.assertEqual(d.get("level"), "yes")
        errs = event_errors(d, d.get("quote"))
        self.assertEqual(errs, [], f"event 契约不符: {errs}; event={json.dumps(d.get('event'), ensure_ascii=False)[:500]}")

    def test_non_confirm_keeps_contract_fields(self):
        d = ask_ticket(find_template_id(self), "21号980")
        errs = top_errors(d)
        self.assertEqual(errs, [], f"非确认档位顶层契约不符: {errs}; 响应={json.dumps(d, ensure_ascii=False)[:400]}")
        self.assertNotEqual(d.get("level"), "yes", f"非确认用例却得到 yes: {d.get('level')!r}")
        self.assertIsNone(d.get("quote"), f"非确认档位 quote 必须为 null: {d.get('quote')!r}")
        self.assertFalse(PRICE_MARK_RE.search(d.get("reply") or ""),
                         f"非确认档位 reply 带价: {d.get('reply')!r}")
        self.assertEqual(event_errors(d), [], f"非确认档位 event 不符: {d.get('event')!r}")

    def test_xianyu_preview_preserves_quote_id_event(self):
        """闲鱼侧沙盒/预览的 data.ticket 必须带上 quote_id 和 event。

        有 CONTRACT_TOKEN 走 8089 /api/v1/ai-global/preview；
        否则走 8090 /internal/ai/preview。找不到账号时跳过（不算通过）。
        """
        token = os.environ.get("CONTRACT_TOKEN", "").strip()
        internal_token = os.environ.get("CONTRACT_INTERNAL_TOKEN", "").strip()
        account_id = os.environ.get("CONTRACT_ACCOUNT_ID", "").strip()
        if not account_id:
            stats = http_json("GET", WS_BASE + "/internal/accounts/connection-stats",
                              internal_token=internal_token)
            ids = (stats.get("data") or {}).get("connected_account_ids") or []
            if isinstance(ids, list) and ids:
                account_id = str(ids[0])
        if not account_id:
            self.skipTest("没有可用闲鱼账号：设置 CONTRACT_ACCOUNT_ID 或先启动 8090 账号连接")

        payload = {
            "account_id": account_id,
            "message": "20号980多少钱",
            "template_id": find_template_id(self),
            "item_id": "",
            "history": [],
            "chat_mode": "quote_only",
        }
        if token:
            outer = http_json("POST", BACKEND_BASE + "/api/v1/ai-global/preview", payload, token=token)
            # 8089: ApiResponse{success,data:{...,ticket}}，只包一层
            data = outer.get("data") if isinstance(outer, dict) else None
            source = "8089 /api/v1/ai-global/preview"
            self.assertIs(outer.get("success"), True, f"{source} 调用失败: {outer!r}")
        else:
            outer = http_json("POST", WS_BASE + "/internal/ai/preview", payload,
                              internal_token=internal_token)
            data = outer.get("data") if isinstance(outer, dict) else None
            source = "8090 /internal/ai/preview"
            self.assertIs(outer.get("success"), True, f"{source} 调用失败: {outer!r}")

        self.assertIsInstance(data, dict, f"{source} data 非 object: {outer!r}")
        ticket = data.get("ticket")
        self.assertIsInstance(ticket, dict, f"{source} 未返回 data.ticket: {outer!r}")
        qid = ticket.get("quote_id")
        self.assertIsInstance(qid, str, f"{source} data.ticket.quote_id 缺失（闲鱼侧把契约字段丢掉了）")
        self.assertRegex(qid, QUOTE_ID_RE, f"{source} data.ticket.quote_id 格式不符: {qid!r}")
        self.assertIsInstance(ticket.get("event"), dict,
                              f"{source} data.ticket.event 缺失（闲鱼侧把契约字段丢掉了）")
        errs = event_errors(ticket)
        self.assertEqual(errs, [], f"{source} data.ticket.event 契约不符: {errs}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
