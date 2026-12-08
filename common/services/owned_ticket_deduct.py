"""卖出扣减自有票库存：闲鱼订单事件触发，一单扣一次（幂等）。

按 account_id + item_id 找匹配的自有票（available 且 qty>0），qty-1；
扣到 0 置 sold。幂等靠 xy_orders 的唯一键 (account_id, order_no)：
同一订单号只扣一次，扣减记录写进订单的 metadata 字段。
"""
from __future__ import annotations

from loguru import logger
from sqlalchemy import select

from common.db.session import async_session_maker
from common.models import OwnedTicket, XYOrder


async def deduct_for_order(account_id: str, order_no: str, item_id: str) -> bool:
    """订单卖出后扣减一张自有票库存。返回是否扣减成功。"""
    if not account_id or not order_no or not item_id:
        return False
    try:
        # 幂等：Redis SETNX，按账号+订单号，24小时内同订单只扣一次。
        # 不依赖订单表记录是否存在（订单落库可能晚于扣减钩子）。
        try:
            from common.db.redis_client import get_redis_client
            redis = await get_redis_client()
            idem_key = f"owned:deduct:{account_id}:{order_no}"
            locked = await redis.set(idem_key, "1", nx=True, ex=86400)
            if not locked:
                logger.info(f"【{account_id}】订单 {order_no} 已扣过自有票（Redis幂等），跳过")
                return False
        except Exception as re:
            logger.warning(f"【{account_id}】扣减幂等Redis异常，继续扣减: {re}")

        async with async_session_maker() as s:
            # 订单表记录（若有）也打标记，双保险
            order = (await s.execute(
                select(XYOrder).where(
                    XYOrder.account_id == account_id,
                    XYOrder.order_no == order_no,
                )
            )).scalars().first()
            if order and (order.metadata_json or {}).get("owned_ticket_deducted"):
                logger.info(f"【{account_id}】订单 {order_no} 订单表已标记扣过，跳过")
                return False

            # 找匹配的自有票：优先用商品档案勾选的那几张（公共池），
            # 档案没勾过才回落到「票上填了 item_id」的老逻辑。
            from sqlalchemy import or_

            try:
                from common.services.item_profile_service import load_item_profile
                prof = await load_item_profile(s, account_id, item_id)
            except Exception:
                prof = None
            picked_ids: list[int] = []
            for raw in (getattr(prof, "owned_ticket_ids", None) or []):
                try:
                    n = int(str(raw).strip())
                except (TypeError, ValueError):
                    continue
                if n > 0:
                    picked_ids.append(n)

            cond = [
                OwnedTicket.item_id == item_id,
                OwnedTicket.status == "available",
                OwnedTicket.qty > 0,
            ]
            if picked_ids:
                cond[0] = OwnedTicket.id.in_(picked_ids)
            else:
                # 自有票是公共池（account_id 为空=所有账号共用），账号条件放宽：
                # 本账号的票 OR 公共池的票，都算这个商品卖掉的。
                cond.append(or_(
                    OwnedTicket.account_id == account_id,
                    OwnedTicket.account_id == "",
                    OwnedTicket.account_id.is_(None),
                ))

            t = (await s.execute(
                select(OwnedTicket).where(*cond)
                .order_by(OwnedTicket.day_num.asc(), OwnedTicket.id.asc()).limit(1)
            )).scalars().first()
            if not t:
                logger.info(f"【{account_id}】商品 {item_id} 没有匹配的自有票，跳过扣减")
                # 没票可扣，释放幂等锁，避免以后补了库存却扣不了
                try:
                    await redis.delete(f"owned:deduct:{account_id}:{order_no}")
                except Exception:
                    pass
                return False

            t.qty = max(0, (t.qty or 0) - 1)
            if t.qty <= 0:
                t.status = "sold"
            s.add(t)

            # 记录已扣，防重复
            if order:
                md = dict(order.metadata_json or {})
                md["owned_ticket_deducted"] = {"ticket_id": t.id, "item_id": item_id}
                order.metadata_json = md
                s.add(order)
            await s.commit()
            logger.info(
                f"【{account_id}】订单 {order_no} 卖出，自有票 #{t.id} 扣减1张，"
                f"剩余 {t.qty} 张（{t.template_name} {t.day} {t.tier}）"
            )
            return True
    except Exception as e:
        logger.warning(f"【{account_id}】自有票扣减失败（不影响订单）: {e}")
        return False
