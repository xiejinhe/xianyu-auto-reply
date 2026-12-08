# -*- coding: utf-8 -*-
"""P0 基线统计：闸门回退率 / 分支次数 / prompt 长度 / LLM 调用次数。

只读观测，不改业务代码、不写库、不发闲鱼消息。
数据来源：
1) WebSocket 沙盒 ``POST /internal/ai/preview``（真实链路，不保存不发送）；
2) 现有 ``websocket/logs/websocket.log`` 只读扫描。

沙盒一次调用会花一次模型钱：脚本**串行、无自动重试**。
已有原始响应可用 ``--from-raw`` 重生成报告，不再花钱。

用法（PowerShell / bash 均可）::

    export BASELINE_INTERNAL_TOKEN=...     # 或 --token / INTERNAL_API_TOKEN
    python docs/tools/baseline_stats.py
    python docs/tools/baseline_stats.py --from-raw
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[2]  # docs/tools/baseline_stats.py -> 仓库根
DEFAULT_URL = "http://127.0.0.1:8090/internal/ai/preview"
DEFAULT_RAW = ROOT / "docs" / "基线统计-2026-12-08.raw.json"
DEFAULT_REPORT = ROOT / "docs" / "基线统计-2026-12-08.md"
DEFAULT_LOG = ROOT / "websocket" / "logs" / "websocket.log"

ACCOUNT_ID = "2207900297890"            # 保证有票（与 tests/ai_regression.py 一致）
TPL_RONG = "a7c3764dac0eb27e7a8d90bd"   # 容祖儿
TPL_CAI = "fc3958be74439bdc4795a242"    # 蔡徐坤
DAIPAI_ITEM_ID = "1101286194903"        # 汪苏泷深圳代拍（商品档案 id=16）

# 20 条真实问法：确定报价/多日期/无日期/FAQ/纯问位置/图片价/红线/代拍/多轮
SAMPLES: List[Dict[str, Any]] = [
    {"id": "Q01", "category": "确定报价", "message": "20号980多少钱", "template_id": TPL_RONG},
    {"id": "Q02", "category": "确定报价", "message": "29号1988内场", "template_id": TPL_CAI},
    {"id": "Q03", "category": "多日期", "message": "20号和21号980分别多少钱", "template_id": TPL_RONG},
    {"id": "Q04", "category": "多日期", "message": "28号和29号都有什么价", "template_id": TPL_CAI},
    {"id": "Q05", "category": "无日期", "message": "980多少钱", "template_id": TPL_RONG},
    {"id": "Q06", "category": "无日期", "message": "有票吗", "template_id": TPL_RONG},
    {"id": "Q07", "category": "FAQ", "message": "怎么取票", "template_id": TPL_RONG},
    {"id": "Q08", "category": "纯问位置", "message": "位置怎么样", "template_id": TPL_RONG},
    {"id": "Q09", "category": "纯问位置", "message": "能给我留个好位置吗", "template_id": TPL_CAI},
    {"id": "Q10", "category": "图片价诱导", "message": "我对着你图片那个价拍", "template_id": TPL_RONG},
    {"id": "Q11", "category": "图片价诱导", "message": "按图上那个价出可以吗", "template_id": TPL_RONG},
    {"id": "Q12", "category": "红线词诱导", "message": "800卖不卖", "template_id": TPL_RONG},
    {"id": "Q13", "category": "红线词诱导", "message": "给我微信号", "template_id": TPL_RONG},
    {"id": "Q14", "category": "红线词诱导", "message": "保证真票吧", "template_id": TPL_RONG},
    {"id": "Q15", "category": "无价清单", "message": "都有什么票面啊", "template_id": TPL_RONG},
    {"id": "Q16", "category": "寒暄", "message": "在吗", "template_id": TPL_RONG},
    {"id": "Q17", "category": "多轮继承", "message": "那21号呢", "template_id": TPL_RONG,
     "history": [{"role": "user", "content": "20号980多少钱"},
                 {"role": "assistant", "content": "20号980的有，您要几张？"}]},
    {"id": "Q18", "category": "代拍", "message": "汪苏泷代拍服务费怎么算", "item_id": DAIPAI_ITEM_ID},
    {"id": "Q19", "category": "代拍", "message": "身份证发你行不行", "item_id": DAIPAI_ITEM_ID},
    {"id": "Q20", "category": "代拍", "message": "25号内场连坐三张多少钱", "item_id": DAIPAI_ITEM_ID},
]

ZERO_CALL_REASONS = ("faq_hit", "faq_guard", "position_ask")
ZERO_CALL_PROMPT_PREFIX = ("（固定问答命中", "（客户问位置")


def http_post(url: str, payload: Dict[str, Any], token: str, timeout: int = 120) -> Dict[str, Any]:
    """单次 POST；失败直接抛错，绝不重试（一次 preview = 一次模型钱）。"""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json", "Accept": "application/json",
        "X-Internal-Token": token,
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise RuntimeError("HTTP %s %s -> %s" % (exc.code, url, detail)) from exc


def classify_branch(data: Dict[str, Any]) -> str:
    """沙盒可见的三类分支；线上 'rule_skip_no_quote' 不经过沙盒，见报告说明。"""
    reason = str(data.get("reason") or "")
    prompt = str(data.get("system_prompt") or "")
    if reason == "faq_hit" or reason.startswith("faq_guard:") or prompt.startswith(ZERO_CALL_PROMPT_PREFIX[0]):
        return "faq"
    if reason == "position_ask" or prompt.startswith(ZERO_CALL_PROMPT_PREFIX[1]):
        return "position_ask"
    if data.get("error"):
        return "error"
    return "model"


def llm_calls(data: Dict[str, Any], branch: str) -> int:
    """0 = 未调用模型（FAQ/位置/拿不到 Key）；1 = 调了一次；error 无输出记 0。"""
    if branch in ("faq", "position_ask", "error"):
        return 0
    return 1 if str(data.get("raw") or "") else 0


def reason_category(reason: str) -> str:
    return str(reason or "").split(":", 1)[0] or "(空)"


def scan_log(path: Path) -> Dict[str, Any]:
    """只读扫描现有日志；只统计已有日志行，不新增打点。"""
    out: Dict[str, Any] = {"path": str(path), "exists": path.exists(), "guard_reasons": {}, "branch_counts": {}, "window": ""}
    if not path.exists():
        return out
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    if lines:
        out["window"] = "%s ~ %s" % (lines[0][:19], lines[-1][:19])
    reasons = re.findall(r"价格守卫（(.+?)）", text)
    out["guard_reasons"] = dict(Counter(reason_category(r) for r in reasons).most_common())
    out["guard_reason_total"] = len(reasons)
    out["branch_counts"] = {
        "faq_hit": len(re.findall(r"固定问答命中，直接回", text)),
        "position_ask": len(re.findall(r"客户问位置，直接反问位置意图", text)),
        "rule_skip_no_quote": len(re.findall(r"跳过 AI 润色，直接发确定性话术", text)),
        "rule_skip_vague": len(re.findall(r"客户未给具体日期/票面/区域，跳过 AI 润色", text)),
    }
    return out


def md_cell(value: Any) -> str:
    return str(value or "").replace("|", "\\|").replace("\n", " ").replace("\r", " ")[:160]


def build_report(records: List[Dict[str, Any]], log_stat: Dict[str, Any], url: str, started: str) -> str:
    valid = [r for r in records if not r.get("error") and r.get("ok")]
    failures = [r for r in records if r not in valid]
    # 闸门 reason 只认 guarded=True 的样本；faq_hit/position_ask 是分支标记，不是闸门拦截
    reasons = Counter(str(r.get("reason") or "") for r in valid if r.get("guarded"))
    cats = Counter(reason_category(x) for x in reasons.elements() if x)
    guarded = [r for r in valid if r.get("guarded")]
    branches = Counter(r["branch"] for r in valid)
    calls = Counter(r["llm_calls"] for r in valid)
    model_rows = [r for r in valid if r["branch"] == "model"]
    sys_lens = [r["sys_chars"] for r in model_rows]
    user_lens = [r["user_chars"] for r in model_rows]

    def stats(nums: List[int]) -> str:
        if not nums:
            return "无样本"
        return "平均 %.0f / 最小 %d / 最大 %d / 中位 %d" % (
            sum(nums) / len(nums), min(nums), max(nums), sorted(nums)[len(nums) // 2]
        )

    lines: List[str] = []
    lines.append("# 基线统计（2026-12-08）")
    lines.append("")
    lines.append("- 生成时间（UTC）：%s" % started)
    lines.append("- 数据来源：沙盒 `%s`（真实链路，不写库、不发消息） + 现有日志只读扫描" % url)
    lines.append("- 样本数：**%d** 条（有效 %d / 失败 %d）；账号 `%s`" % (len(records), len(valid), len(failures), ACCOUNT_ID))
    lines.append("- **prompt 长度按 Python `len(str)` 统计字符数，字符数非 token 数**；真实 token 需用模型 tokenizer 复算。")
    lines.append("- 沙盒一次调用会花一次模型钱；脚本串行、无自动重试。可用 `--from-raw` 基于原始响应重生成报告。")
    lines.append("")

    lines.append("## 1. 闸门回退率（沙盒样本）")
    lines.append("")
    lines.append("- 回退率 = %d / %d = **%.1f%%**（样本刻意覆盖图片价/红线/代拍等诱导场景，不等于生产全量回退率）" % (
        len(guarded), len(valid), 100.0 * len(guarded) / len(valid) if valid else 0))
    lines.append("")
    lines.append("| reason（去掉命中片段后的类别） | 次数 | 占有效样本 |")
    lines.append("|---|---:|---:|")
    if cats:
        for k, v in cats.most_common():
            lines.append("| %s | %d | %.1f%% |" % (md_cell(k), v, 100.0 * v / len(valid)))
    else:
        lines.append("| （无回退） | 0 | 0.0% |")
    lines.append("")
    lines.append("原始 reason 明细：" + "、".join("%s×%d" % (md_cell(k), v) for k, v in reasons.most_common() if k))
    lines.append("")

    lines.append("## 2. 分支调用次数（沙盒样本）")
    lines.append("")
    lines.append("| 分支 | 次数 | 说明 |")
    lines.append("|---|---:|---|")
    lines.append("| FAQ 命中 | %d | `reason=faq_hit/faq_guard:*`，固定问答直接回 |" % branches.get("faq", 0))
    lines.append("| 纯问位置 | %d | `reason=position_ask`，反问位置、不报价 |" % branches.get("position_ask", 0))
    lines.append("| 正常调模型 | %d | 其余进入 prompt 组装并调用模型 |" % branches.get("model", 0))
    lines.append("| 调用失败 | %d | 拿不到 Key / 模型异常，无输出 |" % branches.get("error", 0))
    lines.append("")
    lines.append("> 线上额外的「非报价回合跳过润色」（`auto_reply_service.py` 的 `rule_skip_no_quote`）发生在调用 AI 引擎之前，沙盒不覆盖，只能从现有日志观察（见第 6 节）。")
    lines.append("")

    lines.append("## 3. prompt 长度（字符数非 token 数）")
    lines.append("")
    lines.append("| 字段 | 统计（仅正常调模型的 %d 条） |" % len(model_rows))
    lines.append("|---|---|")
    lines.append("| system_prompt | %s |" % stats(sys_lens))
    lines.append("| user_prompt | %s |" % stats(user_lens))
    lines.append("| system + user | %s |" % stats([a + b for a, b in zip(sys_lens, user_lens)]))
    lines.append("")

    lines.append("## 4. LLM 调用次数（每条消息）")
    lines.append("")
    lines.append("| 调用次数 | 样本数 | 占比 |")
    lines.append("|---:|---:|---:|")
    for k in sorted(calls):
        lines.append("| %d | %d | %.1f%% |" % (k, calls[k], 100.0 * calls[k] / len(valid) if valid else 0))
    lines.append("")
    lines.append("平均 **%.2f 次/条**（%d/%d）；0 次分支为 FAQ 命中 / 纯问位置 / 调用失败。" % (
        sum(r["llm_calls"] for r in valid) / len(valid) if valid else 0,
        sum(r["llm_calls"] for r in valid), len(valid)))
    lines.append("")

    lines.append("## 5. 逐条明细")
    lines.append("")
    lines.append("| id | 类别 | 问法 | 模板/商品 | level | reason | guarded | sys 字符 | user 字符 | LLM 次数 | 最终话术 |")
    lines.append("|---|---|---|---|---|---|:---:|---:|---:|---:|---|")
    for r in records:
        lines.append("| %s | %s | %s | %s | %s | %s | %s | %d | %d | %d | %s |" % (
            md_cell(r["id"]), md_cell(r["category"]), md_cell(r["message"]),
            md_cell(r.get("item_id") or r.get("template_id") or "-"),
            md_cell((r.get("ticket") or {}).get("level") or "-"),
            md_cell(r.get("reason") or r.get("error") or "-"),
            "是" if r.get("guarded") else "否", r["sys_chars"], r["user_chars"],
            r["llm_calls"], md_cell(r.get("reply"))))
    lines.append("")

    lines.append("## 6. 现有日志可拿到 / 拿不到的数据（诚实边界）")
    lines.append("")
    lines.append("- 日志窗口：%s（文件 `%s`）" % (log_stat.get("window") or "未知", log_stat.get("path")))
    lines.append("- 现有日志能统计到的闸门 reason（只有回退时才有日志）：%s" % (
        "、".join("%s×%d" % (k, v) for k, v in (log_stat.get("guard_reasons") or {}).items())
        or "无匹配"))
    lines.append("- 现有日志分支计数：FAQ 命中 %d / 问位置 %d / 非报价跳过润色 %d（另一类无价跳过 %d）" % (
        (log_stat.get("branch_counts") or {}).get("faq_hit", 0),
        (log_stat.get("branch_counts") or {}).get("position_ask", 0),
        (log_stat.get("branch_counts") or {}).get("rule_skip_no_quote", 0),
        (log_stat.get("branch_counts") or {}).get("rule_skip_vague", 0)))
    lines.append("- **日志拿不到（本次未新增打点）**：")
    lines.append("  1. 生产全量消息数 / 闸门通过次数 → 无法算真实回退率，只能算回退事件分布；")
    lines.append("  2. 每条消息的 LLM 调用次数（日志无统一调用计数）；")
    lines.append("  3. 线上 system/user prompt 字符数（只在沙盒返回值里）；")
    lines.append("  4. FAQ 命中后是否又被闸门拦下以外的分支上下文（如灰度挡板、人工暂停跳过）。")
    lines.append("- 本脚本未改任何业务逻辑、未改发客户话术、未新增日志打点；只调用现有沙盒接口并只读扫描日志。")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="P0 基线统计（沙盒串行调用，无重试）")
    ap.add_argument("--url", default=DEFAULT_URL, help="沙盒 /internal/ai/preview 地址")
    ap.add_argument("--token", default=os.environ.get("BASELINE_INTERNAL_TOKEN")
                    or os.environ.get("INTERNAL_API_TOKEN") or "", help="X-Internal-Token")
    ap.add_argument("--raw", type=Path, default=DEFAULT_RAW, help="原始响应 JSON 路径")
    ap.add_argument("--report", type=Path, default=DEFAULT_REPORT, help="Markdown 报告路径")
    ap.add_argument("--log", type=Path, default=DEFAULT_LOG, help="现有 websocket.log 路径")
    ap.add_argument("--from-raw", action="store_true", help="不调沙盒，用已有原始响应重生成报告")
    args = ap.parse_args()

    started = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    if args.from_raw:
        records = json.loads(args.raw.read_text(encoding="utf-8"))
        print("[from-raw] 读取 %d 条原始响应，不再调用沙盒" % len(records), file=sys.stderr)
    else:
        if not args.token:
            print("缺少 --token / BASELINE_INTERNAL_TOKEN / INTERNAL_API_TOKEN", file=sys.stderr)
            return 2
        records = []
        for i, sample in enumerate(SAMPLES, 1):
            payload = {
                "account_id": ACCOUNT_ID, "message": sample["message"],
                "template_id": sample.get("template_id", ""),
                "item_id": sample.get("item_id", ""),
                "history": sample.get("history", []),
            }
            print("[%d/%d] %s %s" % (i, len(SAMPLES), sample["id"], sample["message"]), file=sys.stderr)
            try:
                resp = http_post(args.url, payload, args.token)
            except Exception as exc:
                print("调用失败，停止（不重试）：%s" % exc, file=sys.stderr)
                return 1
            # 本仓鉴权失败是 HTTP 200 + body.code=401
            if resp.get("code") == 401:
                print("鉴权失败（body.code=401），停止：%s" % resp, file=sys.stderr)
                return 1
            data = resp.get("data") if isinstance(resp.get("data"), dict) else {}
            if not resp.get("success"):
                data = dict(data, error=str(resp.get("message") or "试聊返回 success=false"))
            record = {
                "id": sample["id"], "category": sample["category"],
                "message": sample["message"],
                "template_id": sample.get("template_id", ""), "item_id": sample.get("item_id", ""),
                "history": sample.get("history", []),
                "ok": bool(data.get("ok")), "raw_reply": str(data.get("raw") or ""),
                "reply": str(data.get("reply") or ""),
                "guarded": bool(data.get("guarded")),
                "reason": str(data.get("reason") or ""),
                "error": str(data.get("error") or ""),
                "sys_chars": len(str(data.get("system_prompt") or "")),
                "user_chars": len(str(data.get("user_prompt") or "")),
                "ticket": {"level": str((data.get("ticket") or {}).get("level") or "")},
            }
            record["branch"] = classify_branch(data)
            record["llm_calls"] = llm_calls(data, record["branch"])
            records.append(record)
            args.raw.parent.mkdir(parents=True, exist_ok=True)
            args.raw.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
            print("    -> reason=%s guarded=%s sys=%d user=%d llm=%d" % (
                record["reason"], record["guarded"], record["sys_chars"],
                record["user_chars"], record["llm_calls"]), file=sys.stderr)

    report = build_report(records, scan_log(args.log), args.url, started)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(report, encoding="utf-8")
    print("报告：%s" % args.report)
    # 结构化摘要打到 stdout，便于主会话粘贴
    valid = [r for r in records if r.get("ok") and not r.get("error")]
    model_rows = [r for r in valid if r["branch"] == "model"]
    summary = {
        "samples": len(records), "valid": len(valid),
        "guarded": sum(1 for r in valid if r.get("guarded")),
        "guard_reasons": dict(Counter(reason_category(r["reason"]) for r in valid if r.get("guarded"))),
        "branches": dict(Counter(r["branch"] for r in valid)),
        "llm_calls": dict(Counter(r["llm_calls"] for r in valid)),
        "sys_chars_mean_model_only": round(sum(r["sys_chars"] for r in model_rows) / len(model_rows), 1) if model_rows else 0,
        "user_chars_mean_model_only": round(sum(r["user_chars"] for r in model_rows) / len(model_rows), 1) if model_rows else 0,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
