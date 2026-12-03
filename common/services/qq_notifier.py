"""QQ 主动通知（OneBot 11 兼容）。

对接 NapCat / go-cqhttp 的 HTTP API，用来给老板推消息：
    - 买家已付款：订单号、商品、买家，提醒去发货
    - 后台手动测试：随便发一句，先确认机器人通不通

配置（写在对应服务的 .env，默认全关）：
    QQ_NOTIFY_ENABLED=true
    QQ_NOTIFY_API_URL=http://127.0.0.1:3000
    QQ_NOTIFY_TOKEN=
    QQ_NOTIFY_USER_ID=你的QQ号
    QQ_NOTIFY_GROUP_ID=       # 留空=发私聊；填了=发群聊
    QQ_NOTIFY_TIMEOUT=5

发消息失败只记日志、返回失败原因，绝不抛异常影响闲鱼主流程。
"""
from __future__ import annotations

from typing import Any, Optional, Tuple

import httpx
from loguru import logger

from common.core.config import get_settings


async def send_qq_message(
    message: str,
    *,
    user_id: Optional[str] = None,
    group_id: Optional[str] = None,
) -> Tuple[bool, str]:
    """发一条 QQ 消息。返回 (是否成功, 说明)。没配好就直接跳过。"""
    cfg = get_settings()
    if not getattr(cfg, "qq_notify_enabled", False):
        return False, "QQ 通知未开启"

    text = str(message or "").strip()
    if not text:
        return False, "消息内容为空"

    uid = str(user_id or getattr(cfg, "qq_notify_user_id", "") or "").strip()
    gid = str(group_id or getattr(cfg, "qq_notify_group_id", "") or "").strip()
    if not uid and not gid:
        return False, "没配 QQ 目标（QQ_NOTIFY_USER_ID / QQ_NOTIFY_GROUP_ID）"

    base = str(getattr(cfg, "qq_notify_api_url", "") or "").rstrip("/")
    if not base:
        return False, "没配 QQ_NOTIFY_API_URL"

    if gid:
        url = base + "/send_group_msg"
        payload: dict[str, Any] = {"group_id": gid, "message": text, "auto_escape": False}
        target = "群 " + gid
    else:
        url = base + "/send_private_msg"
        payload = {"user_id": uid, "message": text, "auto_escape": False}
        target = "QQ " + uid

    headers: dict[str, str] = {"Content-Type": "application/json"}
    token = str(getattr(cfg, "qq_notify_token", "") or "").strip()
    if token:
        headers["Authorization"] = "Bearer " + token

    try:
        async with httpx.AsyncClient(timeout=float(getattr(cfg, "qq_notify_timeout", 5.0))) as client:
            resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
        if isinstance(data, dict) and int(data.get("retcode", -1)) == 0:
            logger.info(f"[QQ通知] 已发往{target}: {text[:40]}")
            return True, "已发送"
        return False, str(data.get("message") or data.get("wording") or data or "发送失败")
    except Exception as exc:
        logger.warning(f"[QQ通知] 发往{target}失败（不影响主流程）: {exc}")
        return False, str(exc)


async def notify_order_paid(
    order_no: str,
    *,
    account_id: str = "",
    buyer_id: str = "",
    item_id: str = "",
) -> Tuple[bool, str]:
    """买家已付款：告诉老板去发货。"""
    lines = [
        "【闲鱼成交】",
        "订单 " + str(order_no or "未知") + " 已付款，等你发货。",
    ]
    if item_id:
        lines.append("商品：" + str(item_id))
    if buyer_id:
        lines.append("买家：" + str(buyer_id))
    if account_id:
        lines.append("账号：" + str(account_id))
    return await send_qq_message("\n".join(lines))
