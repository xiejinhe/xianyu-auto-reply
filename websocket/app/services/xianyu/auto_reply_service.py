"""
自动回复服务

功能:
1. 关键词匹配回复(支持商品ID优先、图片和站外联系方式类型)
2. AI回复
3. 默认回复(支持只回复一次)
4. 暂停状态检查
5. 变量替换
6. 消息过滤(跳过自动回复、跳过消息通知)

完全复刻原始XianyuAutoAsync.py中的自动回复逻辑
"""
from __future__ import annotations

import asyncio
import os
import time
import traceback
from typing import Optional, List, Dict, Any
from contextvars import ContextVar

from sqlalchemy import select, text, exists
from sqlalchemy.ext.asyncio import AsyncSession
from loguru import logger

from common.models.xy_account import XYAccount
from common.models.xy_keyword_rule import XYKeywordRule
from common.models.xy_catalog_item import XYCatalogItem
from common.models.default_reply import DefaultReply, DefaultReplyRecord
from common.models.auto_reply_message_log import XYAutoReplyMessageLog
from common.models.user_setting import UserSetting
from common.models.xy_order import XYOrder
from common.db.session import async_session_maker
from common.db.quote_event_schema import (
    record_quote_event,
    update_quote_event_fields,
    update_quote_event_guard,
)
from common.services.ai_playbook import (
    bind_quote_guard,
    consume_quote_guard_block,
    install_quote_guard_hook,
    unbind_quote_guard,
)
from common.db.redis_client import distributed_lock
from common.utils.default_reply_api import call_reply_api
from common.utils.managed_account_ids import is_managed_account
from common.utils.notification_template import render_notification_template
from common.services.remote_location_message_api import (
    RemoteLocationMessageError,
    fetch_remote_location_message,
)
from common.utils.default_reply_location import validate_external_contact_fields

from app.services.xianyu.resource_manager import pause_manager
from app.services.xianyu.auto_reply_log_service import AutoReplyLogService
from app.services.xianyu.ticket_price_bridge import ask_ticket

# 机器人自己刚发出去的话。闲鱼会把自己发的消息再推一份回来（self message），
# 如果不认出来，就会被当成"老板人工介入"，反过来把自动回复暂停掉——
# 也就是说自动回一句之后 10 分钟内自己把自己锁死。这里靠"发出去时登记、
# 回流时比对"解决。（只存在于本进程，服务重启后自然清空，无副作用。）
_self_echo: dict[tuple[str, str], list[tuple[str, float]]] = {}
_SELF_ECHO_TTL = 180.0
_SELF_ECHO_MAX = 20


class AutoReplyService:
    """自动回复服务
    
    按优先级处理:
    1. 检查系统消息(跳过不需要回复的系统消息)
    2. 检查消息过滤(跳过自动回复)
    3. 检查暂停状态
    4. 检查消息等待时间(去重)
        5. 关键词匹配(支持商品ID优先、图片和站外联系方式类型)
    6. AI回复
    7. 默认回复(支持只回复一次)
    """
    
    # 需要跳过自动回复的系统消息列表（参照旧框架message_handler_core.py）
    # 这些消息不需要自动回复
    # 注意：评价消息需要单独处理自动评价，不在此处跳过
    SYSTEM_MESSAGES_TO_SKIP = [
        '[我已拍下，待付款]',
        '[你关闭了订单，钱款已原路退返]',
        '[不想宝贝被砍价?设置不砍价回复  ]',
        'AI正在帮你回复消息，不错过每笔订单',
        '发来一条消息',
        '发来一条新消息',
        '卖家人不错？送Ta闲鱼小红花',
        '你人真不错，送你闲鱼小红花',
        '[你已确认收货，交易成功]',
        '[买家确认收货，交易成功]',  # 确认收货消息由评价请求统一触发，此处跳过自动回复
        '买家已确认收货，交易成功',
        '[你已发货]',
        '已发货',
        '[注意！小心假客服骗钱！]',
        '「我将「退货退款」修改为「退款」」',
        '订单已签收',
        '有蚂蚁森林能量可领',
        # 评价相关消息（评价请求消息需要单独处理自动评价）
        # '快给ta一个评价吧~' 需要单独处理，不在此处跳过
        # '快给ta一个评价吧～' 需要单独处理，不在此处跳过
        '[我完成了评价]',
        '我完成了评价',
        # 退款相关消息
        '[退款成功，钱款已原路退返]',
        '[买家申请退款]',
        '[卖家同意退款]',
        # 系统提示消息
        '温馨提醒：商品信息近期有过变更',
        '查看商品详情',
    ]
    
    # 自动发货触发关键词（参照旧框架utils.py）
    # 这些消息应该触发自动发货，而不是自动回复
    AUTO_DELIVERY_KEYWORDS = [
        '[我已付款，等待你发货]',
        '[已付款，待发货]',
        '我已付款，等待你发货',
        '[记得及时发货]',
        # 上门自提订单的付款提醒（自提单不会出现"等待你发货"文案），同样需要触发发货
        '[我已付款，请添加自提信息]',
        '我已付款，请添加自提信息',
    ]

    # Same-scope keyword priority. Item-specific rules are still evaluated
    # before common rules by get_keyword_reply().
    KEYWORD_REPLY_TYPE_PRIORITY = {
        "image": 30,
        "external_contact": 20,
        "text": 10,
    }
    
    def __init__(self, cookie_id: str, xianyu_instance):
        """
        初始化自动回复服务
        
        Args:
            cookie_id: 账号标识
            xianyu_instance: XianyuAsync实例(用于发送消息)
        """
        self.cookie_id = cookie_id
        self.xianyu_instance = xianyu_instance
        self.auto_reply_log_service = AutoReplyLogService(cookie_id)
        self._account: Optional[XYAccount] = None
        # 消息过滤关键词缓存
        self._filter_keywords_cache: Dict[str, List[str]] = {}
        self._filter_cache_time: Dict[str, float] = {}  # 每个缓存键的时间
        self._filter_cache_ttl: float = 60  # 缓存有效期(秒)
        self._filter_cache_max_size: int = 1000  # 最大缓存条数
        
        # 消息去重(参照旧框架reply_scheduler.py)
        # 使用 chat_id + send_message 作为去重键，同一会话的同一消息内容在等待时间内不重复回复
        import asyncio
        self._processed_messages: Dict[str, float] = {}  # (chat_id + send_message) -> 最后回复时间
        self._processed_messages_lock = asyncio.Lock()
        self._processed_messages_max_size = 10000
        self._reply_trace_var: ContextVar[Optional[Dict[str, Any]]] = ContextVar(
            f"auto_reply_trace_{cookie_id}",
            default=None,
        )
    
    async def _get_account(self, session: AsyncSession) -> Optional[XYAccount]:
        """获取账号信息(带缓存)"""
        if self._account is None:
            stmt = select(XYAccount).where(XYAccount.account_id == self.cookie_id)
            result = await session.execute(stmt)
            self._account = result.scalars().first()
        return self._account
    
    def _build_auto_reply_log_payload(self, parsed_message: Dict[str, Any]) -> Dict[str, Any]:
        """构建自动回复日志基础数据"""
        send_message = parsed_message.get("send_message", "")
        chat_id = parsed_message.get("chat_id", "")
        return {
            "source_message_id": self._extract_source_message_id(parsed_message.get("raw_message")),
            "sender_user_id": parsed_message.get("send_user_id", ""),
            "sender_user_name": parsed_message.get("send_user_name", ""),
            "source_message": send_message,
            "chat_id": chat_id,
            "item_id": parsed_message.get("item_id") or None,
            "msg_time": parsed_message.get("msg_time"),
            "raw_message_json": parsed_message.get("raw_message"),
            "process_status": "processing",
            "decision_reason": "processing",
            "reply_strategy": "none",
            "reply_mode": "none",
            "default_reply_once": False,
            "reply_segments": [],
            "context_snapshot": {
                "dedup_key": f"{chat_id}_{send_message}" if chat_id or send_message else None,
            },
        }
    
    def _extract_source_message_id(self, raw_message: Any) -> Optional[str]:
        """提取源消息ID"""
        if not isinstance(raw_message, dict):
            return None
        message_handler = getattr(self.xianyu_instance, "message_handler", None)
        if not message_handler or not hasattr(message_handler, "extract_message_id"):
            return None
        try:
            return message_handler.extract_message_id(raw_message)
        except Exception:
            return None
    
    def _merge_log_context(self, log_payload: Dict[str, Any], **kwargs) -> None:
        """合并日志上下文快照"""
        context_snapshot = log_payload.setdefault("context_snapshot", {})
        for key, value in kwargs.items():
            if value is not None:
                context_snapshot[key] = value
    
    def _build_text_reply_segments(self, text: str) -> List[Dict[str, Any]]:
        """构建文本回复分段"""
        if not text:
            return []
        if "######" in text:
            messages = [msg.strip() for msg in text.split("######") if msg.strip()]
        else:
            messages = [text]
        return [
            {"mode": "text", "content": msg, "index": index + 1}
            for index, msg in enumerate(messages)
        ]
    
    def _parse_image_reply_command(self, reply: str) -> tuple[Optional[str], Optional[str], str]:
        """解析图片发送指令"""
        content = reply.replace("__IMAGE_SEND__", "", 1)
        if content.startswith("|"):
            content = content[1:]
        parts = content.split("|", 1)
        update_type: Optional[str] = None
        update_key: Optional[str] = None
        if len(parts) >= 2:
            type_part = parts[0]
            image_url = parts[1]
            if type_part.startswith("KW:"):
                update_type = "KW"
                update_key = type_part[3:]
            elif type_part.startswith("DR:"):
                update_type = "DR"
                update_key = type_part[3:] or None
            else:
                update_type = "KW" if type_part else None
                update_key = type_part if type_part else None
        else:
            image_url = parts[0] if parts else content
        return update_type, update_key, image_url
    
    def _build_empty_send_result(self, mode: str, content: str) -> Dict[str, Any]:
        """构建空发送结果兜底值"""
        result: Dict[str, Any] = {
            "success": False,
            "mode": mode,
            "error_message": "发送结果为空",
        }
        if mode == "image":
            result["image_url"] = content
        else:
            result["content"] = content
        return result
    
    def _is_send_results_success(self, send_results: List[Dict[str, Any]]) -> bool:
        """判断发送结果是否全部成功"""
        return bool(send_results) and all(bool(result.get("success")) for result in send_results)
    
    def _get_send_error_message(self, send_results: List[Dict[str, Any]]) -> Optional[str]:
        """提取发送失败原因"""
        if not send_results:
            return "发送结果为空"
        errors = [
            str(result.get("error_message") or "发送失败")
            for result in send_results
            if not result.get("success")
        ]
        if not errors:
            return None
        return "；".join(errors[:3])
    
    async def _record_auto_reply_log(self, log_payload: Dict[str, Any]) -> int | None:
        """写入自动回复日志，返回日志主键ID（供异步回写发送状态）"""
        return await self.auto_reply_log_service.record_message(log_payload)

    async def _record_manual_reply_ai_paused_log(
        self, log_payload: Dict[str, Any], remaining_seconds: int, pause_minutes: int
    ) -> None:
        """记录人工回复暂停 AI 的消息日志，不影响后续默认回复。"""
        pause_end_time = time.strftime(
            "%Y-%m-%d %H:%M:%S",
            time.localtime(time.time() + remaining_seconds),
        )
        context_snapshot = dict(log_payload.get("context_snapshot") or {})
        context_snapshot.update({
            "manual_reply_ai_pause_remaining_seconds": remaining_seconds,
            "manual_reply_ai_pause_ends_at": pause_end_time,
            "manual_reply_ai_pause_buyer_id": log_payload.get("sender_user_id"),
            "manual_reply_ai_pause_item_id": log_payload.get("item_id") or "",
        })
        paused_log_payload = {
            **log_payload,
            "process_status": "skipped",
            "decision_reason": "manual_reply_ai_paused",
            "reply_strategy": "ai",
            "reply_mode": "none",
            "matched_rule_type": "ai",
            "reply_text": None,
            "reply_image_url": None,
            "reply_segments": [],
            "send_status": "paused",
            "send_fail_reason": (
                f"暂停ai回复{pause_minutes}分钟，预计恢复时间：{pause_end_time}"
            ),
            "send_result_json": None,
            "context_snapshot": context_snapshot,
        }
        await self._record_auto_reply_log(paused_log_payload)
    
    # ==================== 消息去重功能(参照旧框架reply_scheduler.py) ====================
    
    async def _load_message_expire_time(self) -> int:
        """实时从数据库加载消息等待时间配置

        每次调用都重新查库，保证账号管理中修改消息等待时间后实时生效，无需重启账号。
        """
        try:
            async with async_session_maker() as session:
                stmt = select(XYAccount.message_expire_time).where(
                    XYAccount.account_id == self.cookie_id
                )
                result = await session.execute(stmt)
                expire_time = result.scalar_one_or_none()
                if expire_time is not None and expire_time >= 0:
                    return expire_time
                return 3600
        except Exception as e:
            logger.warning(f"【{self.cookie_id}】加载消息等待时间配置失败: {e}，使用默认值3600秒")
            return 3600
    
    async def _load_reply_delay(self) -> int:
        """实时从数据库加载自动回复延迟时间配置(秒)，0表示立即回复
        
        每次发送前都重新查库，保证账号管理中修改延迟时间后实时生效，无需重启账号。
        """
        try:
            async with async_session_maker() as session:
                stmt = select(XYAccount.reply_delay_seconds).where(
                    XYAccount.account_id == self.cookie_id
                )
                result = await session.execute(stmt)
                delay = result.scalar_one_or_none()
                if delay is not None and delay > 0:
                    return delay
                return 0
        except Exception as e:
            logger.warning(f"【{self.cookie_id}】加载自动回复延迟配置失败: {e}，使用默认值0秒")
            return 0
    
    async def _check_chat_processed(self, chat_id: str, send_message: str) -> bool:
        """检查该会话的该消息是否在等待时间内已处理过(参照旧框架)
        
        Args:
            chat_id: 会话ID
            send_message: 消息内容
            
        Returns:
            True表示已处理过(应跳过),False表示可以处理
        """
        message_expire_time = await self._load_message_expire_time()
        
        # 如果配置为0，表示不限制
        if message_expire_time <= 0:
            return False
        
        # 使用 chat_id + send_message 作为去重键（参照旧框架）
        dedup_key = f"{chat_id}_{send_message}"
        
        async with self._processed_messages_lock:
            current_time = time.time()
            
            if dedup_key in self._processed_messages:
                last_process_time = self._processed_messages[dedup_key]
                time_elapsed = current_time - last_process_time
                
                if time_elapsed < message_expire_time:
                    remaining_time = int(message_expire_time - time_elapsed)
                    logger.warning(f"【{self.cookie_id}】消息 '{send_message[:30]}...' 已处理过，距离可重复回复还需 {remaining_time} 秒")
                    return True
                else:
                    logger.info(f"【{self.cookie_id}】消息 '{send_message[:30]}...' 已超过 {int(time_elapsed)} 秒，允许重新回复")
            
            return False
    
    async def _mark_chat_processed(self, chat_id: str, send_message: str) -> None:
        """标记该会话的该消息已处理(参照旧框架)
        
        Args:
            chat_id: 会话ID
            send_message: 消息内容
        """
        message_expire_time = await self._load_message_expire_time()
        
        # 使用 chat_id + send_message 作为去重键（参照旧框架）
        dedup_key = f"{chat_id}_{send_message}"
        
        async with self._processed_messages_lock:
            current_time = time.time()
            self._processed_messages[dedup_key] = current_time
            
            # 清理过期记录
            if len(self._processed_messages) > self._processed_messages_max_size:
                expired_keys = [
                    key for key, timestamp in self._processed_messages.items()
                    if current_time - timestamp > message_expire_time
                ]
                
                for key in expired_keys:
                    del self._processed_messages[key]
                
                if expired_keys:
                    logger.info(f"【{self.cookie_id}】清理了 {len(expired_keys)} 个过期消息记录")
                
                # 如果清理后仍然过大，删除最旧的一半
                if len(self._processed_messages) > self._processed_messages_max_size:
                    sorted_keys = sorted(self._processed_messages.items(), key=lambda x: x[1])
                    remove_count = len(sorted_keys) // 2
                    for key, _ in sorted_keys[:remove_count]:
                        del self._processed_messages[key]
                    logger.info(f"【{self.cookie_id}】消息去重字典过大，已清理 {remove_count} 个最旧记录")
    
    # ==================== 系统消息检查功能（参照旧框架message_handler_core.py） ====================
    
    async def _unmark_chat_processed(self, chat_id: str, send_message: str) -> None:
        """发送失败时撤销本次临时去重标记，允许后续消息重试。"""
        dedup_key = f"{chat_id}_{send_message}"
        async with self._processed_messages_lock:
            self._processed_messages.pop(dedup_key, None)

    def is_system_message_to_skip(self, send_message: str) -> bool:
        """检查是否为需要跳过自动回复的系统消息
        
        参照旧框架message_handler_core.py的is_system_message_to_skip方法
        
        Args:
            send_message: 消息内容
            
        Returns:
            True表示应该跳过自动回复,False表示正常处理
        """
        # 精确匹配
        if send_message in self.SYSTEM_MESSAGES_TO_SKIP:
            logger.info(f"【{self.cookie_id}】系统消息不处理自动回复(精确匹配): {send_message}")
            return True
        
        # 包含匹配（处理消息内容可能有细微差异的情况）
        # 只检查系统消息是否包含在用户消息中，不反向检查
        for skip_msg in self.SYSTEM_MESSAGES_TO_SKIP:
            if skip_msg in send_message:
                logger.info(f"【{self.cookie_id}】系统消息不处理自动回复(包含匹配): {send_message}")
                return True
        
        return False
    
    def is_auto_delivery_trigger(self, send_message: str) -> bool:
        """检查是否为自动发货触发消息
        
        参照旧框架utils.py的is_auto_delivery_trigger方法
        这些消息应该触发自动发货流程，而不是自动回复
        
        Args:
            send_message: 消息内容
            
        Returns:
            True表示是自动发货触发消息,False表示不是
        """
        for keyword in self.AUTO_DELIVERY_KEYWORDS:
            if keyword in send_message:
                logger.info(f"【{self.cookie_id}】检测到自动发货触发消息: {send_message}")
                return True
        return False
    
    def is_rate_request_message(self, send_message: str) -> bool:
        """检查是否为评价请求消息
        
        参照旧框架message_handler_core.py的is_rate_request_message方法
        这些消息应该触发自动评价流程
        
        Args:
            send_message: 消息内容
            
        Returns:
            True表示是评价请求消息,False表示不是
        """
        rate_keywords = ['快给ta一个评价吧~', '快给ta一个评价吧～']
        return send_message in rate_keywords
    
    def is_confirm_receipt_message(self, send_message: str) -> bool:
        """检查是否为确认收货消息
        
        这些消息应该触发确认收货回复流程
        注意：必须在评价消息检查之后调用，因为确认收货后会紧接着收到评价请求消息
        
        Args:
            send_message: 消息内容
            
        Returns:
            True表示是确认收货消息,False表示不是
        """
        confirm_receipt_keywords = [
            '[买家确认收货，交易成功]',
            '买家已确认收货，交易成功',
        ]
        for keyword in confirm_receipt_keywords:
            if keyword in send_message:
                return True
        return False
    
    # ==================== 消息过滤功能 ====================
    
    async def get_filter_keywords(self, filter_type: str = 'skip_reply') -> List[str]:
        """获取消息过滤关键词列表
        
        Args:
            filter_type: 过滤类型 'skip_reply'(跳过自动回复) 或 'skip_notify'(跳过消息通知)
            
        Returns:
            关键词列表
        """
        current_time = time.time()
        
        # 检查缓存是否有效
        cache_key = f"{self.cookie_id}_{filter_type}"
        cache_time = self._filter_cache_time.get(cache_key, 0)
        if (cache_key in self._filter_keywords_cache and 
            current_time - cache_time < self._filter_cache_ttl):
            return self._filter_keywords_cache.get(cache_key, [])
        
        # 从数据库查询
        try:
            async with async_session_maker() as session:
                logger.debug(f"【{self.cookie_id}】查询消息过滤关键词: account_id={self.cookie_id}, filter_type={filter_type}")
                result = await session.execute(
                    text("""
                        SELECT keyword FROM xy_message_filters 
                        WHERE account_id = :account_id 
                        AND filter_type = :filter_type 
                        AND enabled = 1
                    """),
                    {"account_id": self.cookie_id, "filter_type": filter_type}
                )
                rows = result.fetchall()
                keywords = [row.keyword for row in rows]
                
                # 清理过期缓存（当缓存过大时）
                if len(self._filter_keywords_cache) > self._filter_cache_max_size:
                    expired_keys = [
                        k for k, t in self._filter_cache_time.items()
                        if current_time - t > self._filter_cache_ttl
                    ]
                    for k in expired_keys:
                        self._filter_keywords_cache.pop(k, None)
                        self._filter_cache_time.pop(k, None)
                    if expired_keys:
                        logger.debug(f"【{self.cookie_id}】清理了 {len(expired_keys)} 个过期过滤关键词缓存")
                
                # 更新缓存
                self._filter_keywords_cache[cache_key] = keywords
                self._filter_cache_time[cache_key] = current_time
                
                logger.debug(f"【{self.cookie_id}】查询到{filter_type}过滤关键词: {keywords}")
                
                return keywords
        except Exception as e:
            logger.error(f"【{self.cookie_id}】获取消息过滤关键词失败: {e}")
            logger.error(traceback.format_exc())
            return []
    
    def should_skip_reply(self, message: str, filter_keywords: List[str]) -> bool:
        """检查消息是否应该跳过自动回复
        
        Args:
            message: 消息内容
            filter_keywords: 过滤关键词列表
            
        Returns:
            True表示应该跳过,False表示正常处理
        """
        if not filter_keywords or not message:
            return False
        
        message_lower = message.lower()
        for keyword in filter_keywords:
            if keyword.lower() in message_lower:
                logger.info(f"【{self.cookie_id}】消息匹配过滤关键词 '{keyword}'，跳过自动回复")
                return True
        
        return False
    
    def should_skip_notify(self, message: str, filter_keywords: List[str]) -> bool:
        """检查消息是否应该跳过消息通知
        
        Args:
            message: 消息内容
            filter_keywords: 过滤关键词列表
            
        Returns:
            True表示应该跳过,False表示正常处理
        """
        if not filter_keywords or not message:
            return False
        
        message_lower = message.lower()
        for keyword in filter_keywords:
            if keyword.lower() in message_lower:
                logger.info(f"【{self.cookie_id}】消息匹配过滤关键词 '{keyword}'，跳过消息通知")
                return True
        
        return False
    
    @staticmethod
    def _bridge_allow_set(raw: Optional[str]) -> set:
        """把逗号分隔的账号ID配置洗成集合。"""
        return {
            part.strip()
            for part in str(raw or "").split(",")
            if part and part.strip()
        }

    @staticmethod
    def _quote_event_of(ticket: Any) -> tuple[str, Dict[str, Any]]:
        """从票务桥结果里取 (quote_id, event)；非票务报价返回空。"""
        if not isinstance(ticket, dict):
            return "", {}
        quote_id = str(ticket.get("quote_id") or "")
        event = ticket.get("event")
        return quote_id, event if isinstance(event, dict) else {}

    async def _record_quote_event_for_turn(
        self,
        ticket: Any,
        chat_id: Optional[str],
        *,
        reply_text: str = "",
        ai_model: str = "",
        ai_used: bool = False,
    ) -> None:
        """报价回合落库；重复 quote_id 由 INSERT IGNORE 吞掉，失败只记日志。"""
        try:
            quote_id, event = self._quote_event_of(ticket)
            if not quote_id or not event:
                return
            await record_quote_event(
                quote_id=quote_id,
                account_id=str(self.cookie_id or ""),
                event=event,
                chat_id=str(chat_id or ""),
                reply_text=reply_text,
                ai_model=ai_model,
                ai_used=ai_used,
            )
        except Exception as e:
            logger.warning(f"【{self.cookie_id}】报价事件落库失败（不影响回复）: {e}")

    async def _flush_quote_guard(self) -> None:
        """把本回合 guard 拦截结果回写到同一条 quote_id（无上下文则 no-op）。"""
        try:
            quote_id, reason = consume_quote_guard_block()
            if quote_id and reason:
                await update_quote_event_guard(quote_id, "block", reason)
        except Exception as e:
            logger.warning(f"【{self.cookie_id}】报价事件 guard 回写失败（不影响回复）: {e}")

    async def _polish_ticket_reply_with_ai(
        self,
        message: str,
        answer: str,
        ticket: Dict[str, Any],
        item_id: Optional[str],
        chat_id: str,
        send_user_id: str,
    ) -> tuple[str, str]:
        """把票务算好的确定性报价交给 AI 润色成顺口的话术。

        价格闸门在 ai_reply_engine 里是锁死的（AI 只能复述报价里的数字，
        改价会被 guard_ticket_reply 拦下并回退原文），所以润色不会把价格说错。
        AI 没开 / 没配 Key / 超时 / 被人工介入暂停 —— 任何一种情况都退回票务原文，
        绝不因为润色失败而不回复。

        Returns:
            (最终话术, 走法)  走法: 'ai' | 'rule'
        """
        try:
            from app.services.xianyu.ai_reply_engine import get_ai_reply_engine
            from app.core.config import get_settings as _get_ws_settings

            cfg = _get_ws_settings()
            if not getattr(cfg, "ticket_bridge_ai_polish", True):
                return answer, "rule"
            # AI 灰度挡板：真实客户不润色，直接发票务模板原文
            if not self._auto_reply_peer_allowed(send_user_id):
                logger.debug(f"【{self.cookie_id}】AI 灰度挡板：发件人 {send_user_id} 不在放行名单，润色跳过用原文")
                return answer, "rule"

            # 省 token：清单/反问/没有/罗列这类回合本身没有确定报价，
            # 模板话术已经是确定性答案，AI 只会加噪音、还白花钱，直接发原文。
            _level = str(ticket.get("level") or "")
            _money = ticket.get("quote") if isinstance(ticket.get("quote"), dict) else {}
            _has_price = _money.get("unit") is not None or _money.get("total") is not None
            if _level in ("catalog", "list", "maybe", "no", "vague") and not _has_price:
                logger.info(
                    f"【{self.cookie_id}】非报价回合(level={_level})跳过 AI 润色，直接发确定性话术（省 token）"
                )
                return answer, "rule_skip_no_quote"
            # 客户信息不全时不跳过 AI：以前这里直接发模板，结果客户问"能推荐一下票么"
            # 会收到一句硬邦邦的"¥1,200 一张，您要几张？"，既不接话也不追问。
            # 现在 AI 拿得到最近几轮对话，让它先接住客户的问法、再按报价说事实；
            # 价格闸门仍然锁死，AI 说错数字会回退票务原文，不会报错价。

            # self_message 分支进来前已把会话 pause（当成"人工介入"），而 AI 引擎
            # 生成后有二次检测：发现 pause 就放弃回复。这里临时摘掉暂停标记，
            # 润色完再放回去，让 AI 能正常出话术；不改变原有暂停语义。
            pause_key = (self.cookie_id, chat_id)
            saved_pause = pause_manager.paused_chats.pop(pause_key, None)
            try:
                async with async_session_maker() as s:
                    engine = get_ai_reply_engine()
                    install_quote_guard_hook(engine)
                    if not await engine.is_ai_enabled(self.cookie_id, s):
                        logger.info(f"【{self.cookie_id}】票务桥润色：AI 未启用，用确定报价")
                        return answer, "rule"

                    item_info = {"title": "票务查价", "price": 0, "desc": "", "ai_prompt": ""}
                    if item_id:
                        try:
                            acct = await self._get_account(s)
                            if acct:
                                it = (await s.execute(
                                    select(XYCatalogItem).where(
                                        XYCatalogItem.account_pk == acct.id,
                                        XYCatalogItem.item_id == item_id,
                                    )
                                )).scalars().first()
                                if it:
                                    md = it.metadata_json or {}
                                    item_info = {
                                        "title": it.title or "票务查价",
                                        "price": 0,
                                        "desc": md.get("detail", "") or md.get("description", "") or "",
                                        "ai_prompt": it.ai_prompt or "",
                                    }
                        except Exception:
                            pass

                    quote = {
                        "reply": answer,
                        "answer": answer,
                        "level": ticket.get("level"),
                        "quote": ticket.get("quote"),
                        "quotes": ticket.get("quotes"),
                        "matched_template": ticket.get("matched_template"),
                        # 票档常识必须一起带给 AI：以前只给报价，客户问"有哪些档位"
                        # AI 手里没有清单，只能复述同一个价。这就是"驴唇不对马嘴"的一半。
                        "knowledge": ticket.get("knowledge"),
                        "where": ticket.get("where"),
                        "_from": "bridge_polish",
                    }
                    # 代拍分区间信息带过去，润色时同样锁价、允许区间内还价
                    for k in (
                        "_daipai", "_daipai_min", "_daipai_max", "_daipai_allowed", "faceValue",
                    ):
                        if k in ticket:
                            quote[k] = ticket[k]

                    # 商品档案知识（代拍规则答案等）也注入润色
                    polish_knowledge = ""
                    try:
                        from common.services.item_profile_service import (
                            load_item_profile, render_item_knowledge,
                        )
                        prof = await load_item_profile(s, self.cookie_id, item_id or "")
                        polish_knowledge = render_item_knowledge(prof)
                    except Exception:
                        pass

                    _quote_id, _ = self._quote_event_of(ticket)
                    _guard_token = bind_quote_guard(_quote_id) if _quote_id else None
                    try:
                        polished = await engine.generate_reply(
                            message=message,
                            item_info=item_info,
                            chat_id=chat_id,
                            cookie_id=self.cookie_id,
                            user_id=send_user_id,
                            item_id=item_id or "",
                            db_session=s,
                            skip_wait=True,
                            ticket_quote=quote,
                            item_knowledge=polish_knowledge,
                        )
                    finally:
                        if _guard_token is not None:
                            await self._flush_quote_guard()
                            unbind_quote_guard(_guard_token)
                    if polished and polished.strip():
                        text = polished.strip()
                        if text == str(answer or "").strip():
                            # 真调了模型但一字未改 = 这次 AI 白花钱，标记出来便于排查
                            logger.info(
                                f"【{self.cookie_id}】票务桥润色：AI 输出与模板原文完全一致（空转），本次按原文发送"
                            )
                            return text, "ai_noop"
                        logger.info(
                            f"【{self.cookie_id}】票务桥润色：AI({ticket.get('matched_template')}) -> “{text[:60]}”"
                        )
                        return text, "ai"
                    logger.info(f"【{self.cookie_id}】票务桥润色：AI 无输出，用确定报价")
                    return answer, "rule"
            finally:
                if saved_pause is not None:
                    pause_manager.paused_chats[pause_key] = saved_pause
        except Exception as e:
            logger.warning(f"【{self.cookie_id}】票务桥 AI 润色失败（已回退确定报价）: {e}")
            return answer, "rule"

    async def _try_ticket_bridge_dry_run(
        self,
        message: str,
        item_id: Optional[str],
        log_payload: Dict[str, Any],
        *,
        websocket=None,
        chat_id: Optional[str] = None,
        send_user_id: Optional[str] = None,
        is_inbound: bool = True,
    ) -> bool:
        """票务问价桥：问票务系统拿报价，按账号档位决定发不发。

        真发范围：
        - 真实客户：档位 auto / ticket_only 就真发（TICKET_BRIDGE_DRY_RUN 仍是总闸）。
        - 托管测试号（白名单）：只对白名单方向真发，避免两个号来回对答。

        is_inbound=False 用于"自己/托管号发消息"的分支：那里不做人工接管判断，
        否则刚设置的暂停会把自己这边的白名单测试也拦住。

        Returns:
            True 表示真的发出去了（调用方可据此收尾），否则 False。
        """
        try:
            from app.core.config import get_settings as _get_ws_settings
            from app.services.xianyu.reply_policy import (
                load_policy, MODE_AUTO, MODE_OFF, MODE_QUOTE_ONLY, MODE_TICKET_ONLY,
                check_rate_limit, apply_random_delay, rotate_answer, is_risk_message,
                is_price_inquiry, should_send_quote,
            )
            cfg = _get_ws_settings()
            if not cfg.ticket_bridge_enabled:
                return False

            sender = str(send_user_id or "").strip()
            receiver = str(self.cookie_id or "").strip()
            allow_from = self._bridge_allow_set(cfg.ticket_bridge_send_allow_from)
            allow_to = self._bridge_allow_set(cfg.ticket_bridge_send_allow_to)
            # 白名单里的发件人 = 另一个托管测试号（樱花飞舞 <-> 保证有票）
            is_test_peer = bool(sender and sender in allow_from)

            # —— 档位（账号级）——
            # off：全关人工接管，连价都不查，直接交回主流程（主流程也受档位约束，见 handle_chat_message）
            policy = await load_policy(self.cookie_id)
            mode = policy["mode"]
            if mode == MODE_OFF:
                log_payload["decision_reason"] = "reply_mode_off"
                logger.info(f"【{self.cookie_id}】档位=全关人工接管，跳过票务查价")
                return False

            # —— 人工接管优先：老板刚在这个会话说过话，机器一律闭嘴 ——
            # 只对"买家来信"判断。自己/托管号发消息的分支里暂停是刚设置的，
            # 那里再判会把白名单测试也拦掉。
            if is_inbound and chat_id and pause_manager.is_chat_paused(chat_id, self.cookie_id):
                remaining = pause_manager.get_remaining_pause_time(chat_id, self.cookie_id)
                log_payload["process_status"] = "skipped"
                log_payload["decision_reason"] = "human_takeover"
                log_payload.setdefault("context_snapshot", {})["pause_remaining_seconds"] = remaining
                logger.info(
                    f"【{self.cookie_id}】会话 {chat_id} 已由人工接管，剩余 {remaining}s，"
                    f"跳过票务查价（避免和人工抢话）"
                )
                return False

            # —— 只在"像问票/问价"时才查价 ——
            # 客户问发货、改地址、验票这些，不该触发报价；交给主流程或人工。
            if is_inbound and not is_test_peer and not is_price_inquiry(message):
                log_payload.setdefault("context_snapshot", {})["ticket_bridge"] = {
                    "question": message, "skipped": "not_price_inquiry",
                }
                if mode == MODE_TICKET_ONLY and log_payload.get("decision_reason") in (None, "", "processing"):
                    log_payload["process_status"] = "skipped"
                    log_payload["decision_reason"] = "ticket_only_non_inquiry"
                logger.debug(f"【{self.cookie_id}】不像问价，跳过票务查价: {message[:30]}")
                return False

            # 托管号之间的非白名单方向直接跳过（比如保证有票自动回复的报价，
            # 又被樱花飞舞当成问价），避免把报价消息再查一次价、污染问价台记录。
            if sender and is_managed_account(sender) and sender not in allow_from:
                return False

            item_hint = ""
            if item_id:
                try:
                    async with async_session_maker() as s:
                        acct = await self._get_account(s)
                        rows = (
                            await s.execute(
                                select(XYCatalogItem).where(
                                    XYCatalogItem.item_id == item_id
                                )
                            )
                        ).scalars().all()
                        # 两个托管号互发测试时，商品挂在发消息那个号名下，
                        # 而当前账号是收消息的号；只按当前账号查会丢掉商品标题，
                        # 明星模板就只能靠问句兜底。优先当前账号，其次任一同 id 商品。
                        it = None
                        if acct:
                            it = next((r for r in rows if r.account_pk == acct.id), None)
                        if it is None and rows:
                            it = rows[0]
                        if it:
                            item_hint = it.title or ""
                except Exception:
                    pass

            # 代拍商品：不查群、不查票务，价目表直接出价（含话术轮换/风控，走同一条发送链）
            from common.services.item_profile_service import (
                load_item_profile, build_daipai_ticket,
            )
            from common.services.quote_route import (
                ROUTE_LEGACY, ROUTE_OWNED_ONLY, build_owned_ticket, resolve_quote_route,
            )
            prof = None
            daipai_ticket = None
            route_info = {
                "route": ROUTE_LEGACY, "template_id": "", "owned_tickets": [], "skip_owned": False,
            }
            try:
                async with async_session_maker() as ps:
                    prof = await load_item_profile(ps, receiver, item_id or "")
                    if prof and prof.business_type == "daipai":
                        daipai_ticket = build_daipai_ticket(prof, message)
                        if daipai_ticket is None:
                            log_payload["decision_reason"] = "daipai_no_match"
                            log_payload.setdefault("context_snapshot", {})["ticket_bridge"] = {
                                "question": message, "skipped": "daipai_no_match",
                            }
                            logger.info(f"【{self.cookie_id}】代拍价目表无对应项，不发价")
                            return False
                    elif prof:
                        # 纸质票：模板用档案显式绑定，票源按 quote_route 决定
                        route_info = await resolve_quote_route(
                            prof, receiver, item_id or "", message
                        )
            except Exception as _e:
                logger.warning(f"【{self.cookie_id}】读商品档案失败，回退票务查价: {_e}")

            if prof is not None:
                log_payload.setdefault("context_snapshot", {})["quote_route"] = {
                    "route": route_info["route"],
                    "template_id": route_info["template_id"],
                    "owned_hits": len(route_info["owned_tickets"]),
                }

            ticket = daipai_ticket
            if ticket is None:
                if route_info["owned_tickets"]:
                    ticket = build_owned_ticket(route_info["owned_tickets"], message)
                    if ticket:
                        log_payload["decision_reason"] = "owned_ticket_hit"
                        logger.info(
                            f"【{self.cookie_id}】自有票命中（{route_info['route']}），"
                            f"直接报 sale_price: {ticket.get('reply')}"
                        )
                if ticket is None and route_info["route"] == ROUTE_OWNED_ONLY:
                    log_payload["decision_reason"] = "owned_only_no_match"
                    logger.info(f"【{self.cookie_id}】仅自有票且没有命中，不查群、不发价")
                    return False
                if ticket is None:
                    async def _ask_for_route(q: str, **kw):
                        kw["template_id"] = route_info["template_id"]
                        kw["skip_owned"] = route_info["skip_owned"]
                        return await ask_ticket(q, **kw)

                    ticket = await _ask_for_route(
                        message, quote_hint=item_hint, account_id=receiver
                    )
                    # 「分别是多少钱」：票务看到多个票面只会回 maybe，AI 手里没价。
                    # 从上一轮 AI 列的票面清单逐档查价，线上真发与沙盒共用引擎里同一函数。
                    try:
                        from app.services.xianyu.ai_reply_engine import (
                            detect_face_price_question, get_ai_reply_engine,
                        )
                        if ticket and detect_face_price_question(message):
                            from common.models.ai_chat_message import AIChatMessage
                            async with async_session_maker() as hs:
                                rows = (await hs.execute(
                                    select(AIChatMessage.role, AIChatMessage.content)
                                    .where(
                                        AIChatMessage.chat_id == chat_id,
                                        AIChatMessage.cookie_id == receiver,
                                    )
                                    .order_by(AIChatMessage.created_at.desc())
                                    .limit(12)
                                )).all()
                            history = [
                                {"role": r[0], "content": r[1]} for r in reversed(rows)
                            ]
                            breakdown = await get_ai_reply_engine().maybe_breakdown_face_prices(
                                message, history, ask_fn=_ask_for_route, baseline_quote=ticket,
                                hint=item_hint, account_id=receiver, use_cache=False,
                            )
                            if breakdown:
                                ticket = breakdown
                    except Exception as _be:
                        logger.debug(f"【{receiver}】逐档报价汇总跳过，沿用票务原结果: {_be}")
            if not ticket:
                return False
            answer = str(ticket.get("answer") or ticket.get("reply") or "").strip()
            if not answer:
                return False

            # 报价事件落库：拿到 /api/ask 的 quote_id/event 就记一条审计记录。
            # 独立 best-effort，失败只记日志，绝不影响下面的报价/发送。
            await self._record_quote_event_for_turn(
                ticket, chat_id, reply_text=answer, ai_model=str(ticket.get("model") or "")
            )

            # 真发条件：
            # - 真实客户：档位 auto / ticket_only 就发；
            # - 托管测试号：仍只走白名单方向，避免两个号来回自动对答。
            is_managed_sender = bool(sender) and is_managed_account(sender)
            if is_managed_sender:
                can_real_send = bool(
                    sender != receiver and sender in allow_from and receiver in allow_to
                )
            else:
                can_real_send = bool(sender and sender != receiver)
            real_send = bool(
                websocket is not None
                and chat_id
                and can_real_send
                and mode in (MODE_AUTO, MODE_TICKET_ONLY)
                and not cfg.ticket_bridge_dry_run
            )

            # auto 档 + AI 真的可用：问价交给 AI 去说（它拿的是同一份票务报价，
            # 且有防编价闸门），桥这边只算价不发。否则模板会先抢答，AI 根本轮不上。
            # 想让模板直接发、不让 AI 插手，把档位切到「只自动报价」即可。
            # AI 灰度挡板：真实客户在挡板期不让位给 AI，桥自己发模板；只有白名单测试号走 AI
            if (
                real_send and mode == MODE_AUTO and not is_managed_sender
                and self._auto_reply_peer_allowed(sender)
                and await self._ai_will_handle(message)
            ):
                real_send = False
                log_payload["decision_reason"] = "deferred_to_ai"
                log_payload.setdefault("context_snapshot", {})["ticket_bridge_deferred"] = "ai_enabled"
                logger.info(f"【{self.cookie_id}】AI 会接这条消息（灰度放行），报价交给 AI 回复，模板不抢发")

            # —— 防风控：安全问卷 / 风控卡片命中即停 ——
            if is_risk_message(message):
                log_payload["decision_reason"] = "risk_questionnaire_detected"
                logger.warning(f"【{self.cookie_id}】检测到安全问卷/风控文案，停止自动回复: {message[:40]}")
                log_payload.setdefault("context_snapshot", {})["ticket_bridge"] = {
                    "question": message, "answer": answer, "blocked_by": "risk_questionnaire",
                }
                return False

            # —— 档位=只查价不回复：算完价记日志，不发送 ——
            if mode == MODE_QUOTE_ONLY:
                log_payload["decision_reason"] = "quote_only"
                logger.info(f"【{self.cookie_id}】档位=只查价不回复，已算价“{answer}”但不发送")
                log_payload.setdefault("context_snapshot", {})["ticket_bridge"] = {
                    "question": message, "item_hint": item_hint,
                    "matched_template": ticket.get("matched_template"), "answer": answer,
                    "level": ticket.get("level"), "quote": ticket.get("quote"),
                    "sent": False, "send_mode": "quote_only",
                }
                return False

            sent = False
            send_results = None
            final_answer = answer  # 默认原文；真发时经话术轮换后覆盖
            if real_send:
                # —— 同会话重复报价冷却：客户连发三条，不连报三次同一个价 ——
                _q = ticket.get("quote") if isinstance(ticket.get("quote"), dict) else {}
                _fp = "|".join(str(x or "") for x in (
                    ticket.get("level"), ticket.get("where"),
                    ticket.get("faceValue"), _q.get("unit"), _q.get("total"),
                ))
                if not should_send_quote(self.cookie_id, chat_id or "", _fp, 20):
                    log_payload["process_status"] = "skipped"
                    log_payload["decision_reason"] = "duplicate_quote_cooldown"
                    log_payload.setdefault("context_snapshot", {})["ticket_bridge"] = {
                        "question": message, "answer": answer, "blocked_by": "duplicate_cooldown",
                    }
                    logger.info(f"【{self.cookie_id}】20 秒内已报过同一份报价，跳过重复发送")
                    return False

                # —— 防风控：限频（发送前）——
                if not await check_rate_limit(self.cookie_id, policy["risk"].get("rate_per_min", 20)):
                    log_payload["decision_reason"] = "rate_limited"
                    log_payload.setdefault("context_snapshot", {})["ticket_bridge"] = {
                        "question": message, "answer": answer, "blocked_by": "rate_limit",
                    }
                    return False

                # —— 防风控：随机延迟（必须在发送前）——
                waited = await apply_random_delay(self.cookie_id, policy["risk"])
                # 延迟期间若被人工介入暂停，放弃发送
                if pause_manager.is_chat_paused(chat_id, self.cookie_id):
                    log_payload["decision_reason"] = "risk_delay_chat_paused"
                    logger.info(f"【{self.cookie_id}】防风控延迟结束，会话已被人工介入，放弃发送")
                    return False

                # —— 话术轮换：优先用模板多套说法（价格只用票务给的数字）——
                # 结构化的走模板；罗列/表格类模板会原样返回，再用首尾轮换兜一层。
                final_answer = answer
                if policy["risk"].get("rotate_enabled", True):
                    try:
                        from app.services.xianyu.quote_templates import build_template_reply
                        final_answer = build_template_reply(
                            ticket,
                            key=f"{self.cookie_id}:{chat_id or sender}",
                            question=message,
                            custom=policy.get("quote_templates"),
                        ) or rotate_answer(answer, policy["risk"], salt=sender)
                    except Exception as _e:
                        logger.debug(f"【{self.cookie_id}】模板话术生成失败，回退原文: {_e}")
                        final_answer = rotate_answer(answer, policy["risk"], salt=sender)
                log_payload.setdefault("context_snapshot", {})["risk_control"] = {
                    "delay_seconds": waited,
                    "rate_per_min": policy["risk"].get("rate_per_min"),
                    "rotated": final_answer != answer,
                }

                # —— AI 润色：把票务算死的报价交给 AI 说成人话 ——
                # 价格闸门在引擎里锁死（AI 改价会被 guard_ticket_reply 拦回原文），
                # 所以润色只改说法不改价。AI 没开/超时/失败一律回退模板，不影响发出。
                # 真实客户走 auto 档时上面已让位给 AI 主流程，这里只会在
                # ticket_only 档或测试号互发时命中——正是之前"AI 没生效"的场景。
                polish_mode = "rule"
                final_answer, polish_mode = await self._polish_ticket_reply_with_ai(
                    message, final_answer, ticket, item_id, chat_id, sender
                )
                # 回写最终话术与是否走了 AI（best-effort）
                _quote_id, _ = self._quote_event_of(ticket)
                if _quote_id and polish_mode in ("ai", "ai_noop"):
                    try:
                        await update_quote_event_fields(
                            _quote_id, ai_used=True, reply_text=final_answer
                        )
                    except Exception as _ue:
                        logger.warning(f"【{self.cookie_id}】报价事件 AI 标记回写失败: {_ue}")
                log_payload.setdefault("context_snapshot", {})["ticket_bridge_polish"] = polish_mode
                log_payload["reply_strategy"] = (
                    "ai" if polish_mode == "ai"
                    else "ai_noop" if polish_mode == "ai_noop"
                    else "rule"
                )

                send_results = await self._send_text_with_separator(
                    websocket=websocket,
                    chat_id=chat_id,
                    send_user_id=sender,
                    text=final_answer,
                )
                sent = bool(send_results) and all(
                    bool(r.get("success")) for r in send_results
                )
                if send_results and send_results[0].get("mode") == "pending_confirm":
                    log_payload["decision_reason"] = "pending_confirm"
                log_payload["process_status"] = "success" if sent else "failed"
                log_payload["decision_reason"] = (
                    "ticket_bridge_sent" if sent else "ticket_bridge_send_failed"
                )
                log_payload["reply_text"] = final_answer
                log_payload["send_result_json"] = send_results
                logger.info(
                    f"【{receiver}】[票务桥-真发] 收到“{sender}”问价“{message}” -> "
                    f"已回“{final_answer}” (模板={ticket.get('matched_template')}, "
                    f"level={ticket.get('level')}, 成功={sent})"
                )
            else:
                logger.info(
                    f"【{receiver}】[票务桥-练习] 问价“{message}” -> 拟回复“{answer}” "
                    f"(模板={ticket.get('matched_template')}, level={ticket.get('level')}, "
                    f"model={ticket.get('model')}, 未发送)"
                )
                if log_payload.get("decision_reason") in (None, "", "processing"):
                    log_payload["decision_reason"] = "ticket_bridge_dry_run"

            log_payload.setdefault("context_snapshot", {})["ticket_bridge"] = {
                "question": message,
                "item_hint": item_hint,
                "matched_template": ticket.get("matched_template"),
                "answer": final_answer,
                "raw_answer": answer,
                "level": ticket.get("level"),
                "model": ticket.get("model"),
                "quote_id": ticket.get("quote_id"),
                "event": ticket.get("event"),
                "quote": ticket.get("quote"),
                "quotes": ticket.get("quotes"),
                "knowledge": ticket.get("knowledge"),
                "face_breakdown": bool(ticket.get("_face_price_breakdown")),
                "face_prices": ticket.get("_face_prices"),
                "where": ticket.get("where"),
                "sent": sent,
                "send_mode": "real" if real_send else "dry_run",
                "from_account": sender,
                "to_account": receiver,
            }
            return sent
        except Exception as e:
            logger.warning(f"【{self.cookie_id}】票务桥执行失败（不影响原有回复）: {e}")
            return False

    # ==================== 消息处理入口 ====================

    async def handle_chat_message(self, parsed_message: Dict[str, Any], websocket) -> None:
        """处理聊天消息(主入口)
        
        流程:
        1. 检查是否是自己发出的消息(手动发出则暂停自动回复)
        2. 检查是否是系统消息(跳过不需要回复的系统消息)
        3. 检查是否是自动发货触发消息(这些消息由自动发货处理，不进行自动回复)
        4. 检查商品是否属于当前账号(不属于则跳过自动回复)
        5. 检查消息等待时间(去重)
        6. 检查消息过滤(跳过自动回复)
        7. 获取自动回复内容
        8. 发送回复消息
        9. 发送消息通知(如果未被过滤)
        
        Args:
            parsed_message: 解析后的消息数据
            websocket: WebSocket连接
        """
        log_payload = self._build_auto_reply_log_payload(parsed_message)
        reply_trace_token = self._reply_trace_var.set(log_payload)
        try:
            send_user_id = parsed_message.get("send_user_id", "")
            send_user_name = parsed_message.get("send_user_name", "")
            send_message = parsed_message.get("send_message", "")
            chat_id = parsed_message.get("chat_id", "")
            item_id = parsed_message.get("item_id", "")
            msg_time = parsed_message.get("msg_time", "")
            
            # 1. 检查是否是自己发出的消息（手动发出）
            # 使用myid + 托管账号集合判断（参照旧框架，2026-10-20 扩展）：
            # cid 跨账号共享时，别的托管账号发的消息本账号也收得到，
            # 只比 myid 会漏判，导致本账号再自动回复一轮（买家收到双份回复）
            myid = getattr(self.xianyu_instance, 'myid', self.cookie_id)
            self._merge_log_context(log_payload, myid=myid)
            _sender_id = str(send_user_id or "").strip()
            # 只有"本账号自己发的"才算自己。别的托管号发来的消息不能算——
            # 之前的写法把"对方是托管号"也当成自己发的，结果两个测试号互发时，
            # 收消息的一方先把自己暂停 10 分钟，延迟结束就放弃发送，永远测不通。
            _is_self_message = _sender_id == myid
            # 别的托管号发来的（跨号回声 / 测试号互发）：既不是自己，也不是真买家。
            # 不暂停、不走关键词和 AI，但让票务桥看一眼（白名单方向会真发）。
            _is_managed_peer = (
                _sender_id not in ("", "unknown")
                and _sender_id != myid
                and is_managed_account(_sender_id)
            )
            if _is_self_message:
                # 先认回声：这条是机器人自己刚发出去的话被闲鱼推回来，
                # 不能当"人工介入"，否则每自动回一句就把自己暂停 10 分钟。
                if self._is_self_echo(chat_id, send_message):
                    log_payload["process_status"] = "skipped"
                    log_payload["decision_reason"] = "self_echo"
                    return
                # 手动发出消息。启用 AI 专用暂停时，额外按"买家+商品"精确暂停 AI；
                # 但无论是否启用，都要暂停整会话的自动回复（含票务模板报价），
                # 否则老板刚回完一句，模板机器人还会接着报一次价，等于跟人抢话。
                log_payload["process_status"] = "skipped"
                log_payload["decision_reason"] = "self_message"
                await self._pause_ai_reply_after_manual_message(
                    chat_id, item_id, log_payload
                )
                pause_manager.pause_chat(chat_id, self.cookie_id)
                return

            if _is_managed_peer:
                log_payload["process_status"] = "skipped"
                log_payload["decision_reason"] = "managed_peer"
                # 只放行配置里的"测试方向"（如 樱花飞舞 -> 保证有票）。
                # 其它托管号消息当作跨号回声，直接丢弃，避免把 A 发给客户的
                # 内容又拿去查一次价、再发给 A。
                try:
                    from app.core.config import get_settings as _gs
                    _allow_from = {
                        p.strip()
                        for p in str(_gs().ticket_bridge_send_allow_from or "").split(",")
                        if p.strip()
                    }
                except Exception:
                    _allow_from = set()
                if _sender_id in _allow_from:
                    await self._try_ticket_bridge_dry_run(
                        send_message, item_id, log_payload,
                        websocket=websocket, chat_id=chat_id, send_user_id=send_user_id,
                        is_inbound=False,
                    )
                return

            # ===== 人工接管灰度挡板（AI_TEST_PEERS_ONLY=true，默认）=====
            # 测试期：只有白名单测试号方向（樱花飞舞 -> 保证有票）才走自动回复/AI；
            # 真实客户一律静默——不查价、不模板、不 AI、不关键词、不默认回复，
            # 只发一条通知让老板在闲鱼/QQ 看到有人来消息，由人工回复。
            # 调通后把 AI_TEST_PEERS_ONLY 设 false，这段即整体跳过，恢复全量自动回复。
            if not self._auto_reply_peer_allowed(_sender_id):
                log_payload["process_status"] = "skipped"
                log_payload["decision_reason"] = "gray_gate_human_only"
                log_payload.setdefault("context_snapshot", {})["gray_gate"] = "real_customer_human_only"
                logger.info(
                    f"【{self.cookie_id}】人工接管灰度挡板：真实客户 {_sender_id} 的消息不自动回复，"
                    f"仅通知人工处理: {send_message[:30]}"
                )
                # 只发消息通知（和主流程末尾同一套过滤），让老板知道要人工回
                try:
                    _skip_kw = await self.get_filter_keywords('skip_notify')
                    if not self.should_skip_notify(send_message, _skip_kw):
                        await self._send_notification(
                            send_user_name=send_user_name,
                            send_user_id=send_user_id,
                            send_message=send_message,
                            chat_id=chat_id,
                            item_id=item_id,
                            msg_time=msg_time,
                        )
                except Exception as _ne:
                    logger.warning(f"【{self.cookie_id}】灰度挡板通知发送失败（不影响静默）: {_ne}")
                return

            # —— 三档开关（账号级）：在票务桥之前判断，控制整条自动回复链路 ——
            # off=全关人工接管：任何自动回复都不发（含关键词/AI/默认），系统消息通知不受影响。
            # quote_only=只查价不回复：票务桥会算价记日志，之后主流程一律不再发。
            from app.services.xianyu.reply_policy import load_policy as _load_policy
            _policy = await _load_policy(self.cookie_id)
            _mode = _policy["mode"]
            if _mode == "off":
                log_payload["process_status"] = "skipped"
                log_payload["decision_reason"] = "reply_mode_off"
                logger.info(f"【{self.cookie_id}】档位=全关(人工接管)，跳过所有自动回复")
                return

            # 票务问价桥：真实客户问价，档位 auto/ticket_only 时算价并真发；
            # 其余档位只记日志。放在系统消息判断之前。
            # 真发成功后直接收尾，避免主流程再走关键词/AI 自动回复造成双发。
            if await self._try_ticket_bridge_dry_run(
                send_message, item_id, log_payload,
                websocket=websocket, chat_id=chat_id, send_user_id=send_user_id,
            ):
                return

            # quote_only 档：票务桥已算价记日志，主流程不再发任何回复
            if _mode == "quote_only":
                log_payload["process_status"] = "skipped"
                log_payload["decision_reason"] = "quote_only"
                logger.info(f"【{self.cookie_id}】档位=只查价不回复，主流程跳过自动回复")
                return

            # ticket_only 档：只做模板报价。票务桥没发（不是问价 / 没查到价 /
            # 人工已接管 / 冷却中）就一律闭嘴，不再走关键词、AI、默认回复。
            if _mode == "ticket_only":
                log_payload["process_status"] = "skipped"
                log_payload["decision_reason"] = log_payload.get("decision_reason") or "ticket_only_skip"
                logger.info(
                    f"【{self.cookie_id}】档位=仅模板报价，非问价或未生成报价，不发送其他回复"
                )
                return

            # 2. 检查是否是系统消息（参照旧框架message_handler_core.py）
            # 这些系统消息不需要自动回复
            if self.is_system_message_to_skip(send_message):
                logger.info(f"【{self.cookie_id}】系统消息跳过自动回复: {send_message}")
                log_payload["process_status"] = "skipped"
                log_payload["decision_reason"] = "system_message"
                # 系统消息仍然需要发送通知
                skip_notify_keywords = await self.get_filter_keywords('skip_notify')
                should_skip_notification = self.should_skip_notify(send_message, skip_notify_keywords)
                if not should_skip_notification:
                    await self._send_notification(
                        send_user_name=send_user_name,
                        send_user_id=send_user_id,
                        send_message=send_message,
                        chat_id=chat_id,
                        item_id=item_id,
                        msg_time=msg_time,
                    )
                return
            
            # 3. 检查是否是自动发货触发消息（参照旧框架）
            # 这些消息应该由自动发货流程处理，不进行自动回复
            if self.is_auto_delivery_trigger(send_message):
                logger.info(f"【{self.cookie_id}】自动发货触发消息，跳过自动回复: {send_message}")
                log_payload["process_status"] = "skipped"
                log_payload["decision_reason"] = "auto_delivery_trigger"
                # 自动发货消息仍然需要发送通知
                skip_notify_keywords = await self.get_filter_keywords('skip_notify')
                should_skip_notification = self.should_skip_notify(send_message, skip_notify_keywords)
                if not should_skip_notification:
                    await self._send_notification(
                        send_user_name=send_user_name,
                        send_user_id=send_user_id,
                        send_message=send_message,
                        chat_id=chat_id,
                        item_id=item_id,
                        msg_time=msg_time,
                    )
                return
            
            # 4. 检查商品是否属于当前账号
            # 只有商品ID存在时才检查归属，商品ID不存在则继续执行原有逻辑
            if item_id:
                from app.services.xianyu.rate_service import check_item_belongs_to_account
                belongs_to_account = await check_item_belongs_to_account(self.cookie_id, item_id)
                self._merge_log_context(log_payload, belongs_to_account=belongs_to_account)
                if not belongs_to_account:
                    logger.info(f"【{self.cookie_id}】商品 {item_id} 不属于当前账号，跳过自动回复")
                    log_payload["process_status"] = "skipped"
                    log_payload["decision_reason"] = "item_not_belong"
                    # 商品不属于当前账号，仍然发送通知
                    skip_notify_keywords = await self.get_filter_keywords('skip_notify')
                    should_skip_notification = self.should_skip_notify(send_message, skip_notify_keywords)
                    if not should_skip_notification:
                        await self._send_notification(
                            send_user_name=send_user_name,
                            send_user_id=send_user_id,
                            send_message=send_message,
                            chat_id=chat_id,
                            item_id=item_id,
                            msg_time=msg_time,
                        )
                    return
            # 商品ID不存在时继续执行原有逻辑

            # 保存买家和商品上下文。人工回复消息只会携带卖家自己的 ID，
            # 需复用此前买家消息中的 buyer_id，才能按买家+商品精确暂停 AI。
            # 仅记录已排除系统消息且已通过商品归属校验的真实买家消息。
            pause_manager.remember_buyer_context(
                chat_id, self.cookie_id, send_user_id, item_id
            )
            
            # 5. 检查消息等待时间(去重，参照旧框架reply_scheduler.py)
            # 同一会话的同一消息内容在等待时间内不重复回复
            if await self._check_chat_processed(chat_id, send_message):
                logger.info(f"【{self.cookie_id}】消息 '{send_message[:30]}...' 在等待时间内已处理过，跳过自动回复")
                log_payload["process_status"] = "skipped"
                log_payload["decision_reason"] = "duplicate_message"
                return
            
            # 6. 检查消息过滤(跳过自动回复)
            skip_reply_keywords = await self.get_filter_keywords('skip_reply')
            logger.debug(f"【{self.cookie_id}】消息过滤关键词: {skip_reply_keywords}")
            should_skip = self.should_skip_reply(send_message, skip_reply_keywords)
            self._merge_log_context(
                log_payload,
                skip_reply_keywords=skip_reply_keywords,
                should_skip_reply=should_skip,
            )
            logger.debug(f"【{self.cookie_id}】消息过滤结果: should_skip={should_skip}, message={send_message[:30]}")
            
            # 7. 获取并发送自动回复
            send_results: List[Dict[str, Any]] = []
            if not should_skip:
                # 清除之前的待发送文本
                log_payload.pop("pending_text_reply", None)
                
                reply = await self.get_reply(
                    send_user_name=send_user_name,
                    send_user_id=send_user_id,
                    send_message=send_message,
                    chat_id=chat_id,
                    item_id=item_id,
                    msg_time=msg_time,
                )
                
                if reply:
                    # 标记该消息已处理(在发送回复前标记，参照旧框架)
                    await self._mark_chat_processed(chat_id, send_message)
                    
                    # 自动回复延迟：按账号配置在发送前等待指定秒数
                    reply_delay = await self._load_reply_delay()
                    if reply_delay > 0:
                        logger.info(f"【{self.cookie_id}】自动回复延迟 {reply_delay} 秒后发送")
                        await asyncio.sleep(reply_delay)
                    
                    # 延迟结束后再次检测是否被人工介入暂停
                    if pause_manager.is_chat_paused(chat_id, self.cookie_id):
                        logger.info(f"【{self.cookie_id}】自动回复延迟结束，但检测到会话 {chat_id} 已被人工介入暂停，放弃发送回复")
                        log_payload["process_status"] = "skipped"
                        if isinstance(reply, dict) and reply.get("_reply_mode") == "external_contact":
                            await self._unmark_chat_processed(chat_id, send_message)
                        log_payload["decision_reason"] = "chat_paused_after_delay"
                        return
                    
                    # 检查是否是图片发送指令
                    # 格式：__IMAGE_SEND__|类型标识|image_url
                    # 类型标识：KW:keyword（关键词）、DR:item_id（默认回复）、空（不需要更新）
                    if isinstance(reply, dict) and reply.get("_reply_mode") == "external_contact":
                        try:
                            external_result = await self.xianyu_instance.send_raw_message(
                                websocket=websocket,
                                message=reply.get("message"),
                            )
                        except Exception as send_exc:  # noqa: BLE001
                            external_result = {
                                "success": False,
                                "mode": "external_contact",
                                "error_message": str(send_exc),
                            }
                        send_results.append(
                            external_result
                            or self._build_empty_send_result("external_contact", "remote_location_message")
                        )
                        if not external_result or not external_result.get("success"):
                            await self._unmark_chat_processed(chat_id, send_message)
                        if (
                            external_result
                            and external_result.get("success")
                            and reply.get("reply_once")
                            and chat_id
                        ):
                            try:
                                async with async_session_maker() as record_session:
                                    await self._record_user_replied(
                                        record_session,
                                        self.cookie_id,
                                        chat_id,
                                        reply.get("settings_item_id"),
                                    )
                                logger.info(
                                    f"【{self.cookie_id}】记录站外联系方式默认回复: "
                                    f"chat_id={chat_id}, item_id={reply.get('settings_item_id')}"
                                )
                            except Exception as record_exc:  # noqa: BLE001
                                logger.warning(
                                    f"【{self.cookie_id}】记录站外联系方式 reply_once 失败: {record_exc}"
                                )
                    elif reply.startswith("__IMAGE_SEND__"):
                        # 解析图片发送指令：去掉前缀后格式为 |类型标识|image_url
                        content = reply.replace("__IMAGE_SEND__", "")
                        # 去掉开头的 | 后分割
                        if content.startswith("|"):
                            content = content[1:]
                        parts = content.split("|", 1)
                        
                        update_type = None  # 更新类型：KW/DR/None
                        update_key = None   # 更新键：keyword或item_id
                        
                        if len(parts) >= 2:
                            type_part = parts[0]
                            image_url = parts[1]
                            
                            if type_part.startswith("KW:"):
                                # 关键词图片
                                update_type = "KW"
                                update_key = type_part[3:]  # 去掉 "KW:" 前缀
                            elif type_part.startswith("DR:"):
                                # 默认回复图片
                                update_type = "DR"
                                update_key = type_part[3:] or None  # 去掉 "DR:" 前缀，空字符串转None
                            else:
                                # 兼容旧格式（直接是keyword）
                                update_type = "KW" if type_part else None
                                update_key = type_part if type_part else None
                        else:
                            # 兼容旧格式（只有image_url）
                            image_url = parts[0] if parts else content
                        
                        # 根据类型传递不同参数
                        if update_type == "KW":
                            image_result = await self.xianyu_instance.send_image_msg(
                                websocket=websocket,
                                chat_id=chat_id,
                                send_user_id=send_user_id,
                                image_url=image_url,
                                keyword=update_key,  # 传递关键词用于更新
                            )
                        elif update_type == "DR":
                            image_result = await self.xianyu_instance.send_image_msg(
                                websocket=websocket,
                                chat_id=chat_id,
                                send_user_id=send_user_id,
                                image_url=image_url,
                                default_reply_item_id=update_key,  # 传递默认回复item_id用于更新
                            )
                        else:
                            image_result = await self.xianyu_instance.send_image_msg(
                                websocket=websocket,
                                chat_id=chat_id,
                                send_user_id=send_user_id,
                                image_url=image_url,
                            )
                        send_results.append(image_result or self._build_empty_send_result("image", image_url))
                        logger.info(f"【{self.cookie_id}】发送图片回复: {image_url}")
                        
                        # 如果有待发送的文本，继续发送（支持分隔符拆分）
                        pending_text_reply = log_payload.pop("pending_text_reply", None)
                        if pending_text_reply:
                            send_results.extend(
                                await self._send_text_with_separator(
                                    websocket=websocket,
                                    chat_id=chat_id,
                                    send_user_id=send_user_id,
                                    text=pending_text_reply,
                                )
                            )
                    else:
                        # 普通文本消息，支持分隔符拆分
                        send_results = await self._send_text_with_separator(
                            websocket=websocket,
                            chat_id=chat_id,
                            send_user_id=send_user_id,
                            text=reply,
                        )
            
            else:
                log_payload["process_status"] = "skipped"
                log_payload["decision_reason"] = "skip_reply_filter"
            
            if send_results:
                log_payload["send_result_json"] = send_results
                failed_results = [result for result in send_results if not result.get("success", False)]
                if not failed_results:
                    log_payload["process_status"] = "success"
                    log_payload["decision_reason"] = "reply_sent"
                    # 消息已发出 WebSocket，但是否被服务端接收需异步等待响应确认，
                    # 先置为 unknown，由后台任务在拿到响应后回写 success/failed
                    log_payload["send_status"] = "unknown"
                    # 收集本次发出消息的 (future, mid)，供异步检测发送结果
                    log_payload["_pending_send_waiters"] = [
                        (result.get("send_future"), result.get("mid"))
                        for result in send_results
                        if result.get("send_future") is not None
                    ]
                else:
                    log_payload["process_status"] = "failed"
                    log_payload["decision_reason"] = "send_failed"
                    # 发送层（WebSocket 发送）就失败，直接判定发送失败
                    log_payload["send_status"] = "failed"
                    error_messages = [
                        str(result.get("error_message") or "").strip()
                        for result in failed_results
                        if result.get("error_message")
                    ]
                    if error_messages:
                        log_payload["error_message"] = "；".join(error_messages)
                        log_payload["send_fail_reason"] = "；".join(error_messages)
            elif not should_skip and log_payload.get("process_status") == "processing":
                log_payload["process_status"] = "skipped"
                log_payload["decision_reason"] = "no_rule_matched"
            
            # 7. 发送消息通知(检查是否需要跳过)
            skip_notify_keywords = await self.get_filter_keywords('skip_notify')
            should_skip_notification = self.should_skip_notify(send_message, skip_notify_keywords)
            self._merge_log_context(
                log_payload,
                skip_notify_keywords=skip_notify_keywords,
                should_skip_notification=should_skip_notification,
            )
            
            if not should_skip_notification:
                await self._send_notification(
                    send_user_name=send_user_name,
                    send_user_id=send_user_id,
                    send_message=send_message,
                    chat_id=chat_id,
                    item_id=item_id,
                    msg_time=msg_time,
                )
            
        except Exception as e:
            logger.error(f"【{self.cookie_id}】处理聊天消息失败: {e}")
            log_payload["process_status"] = "failed"
            log_payload["decision_reason"] = "failed"
            log_payload["error_message"] = str(e)
        finally:
            try:
                # 取出待检测的发送 (future, mid)（临时键，不写入数据库）
                pending_send_waiters = log_payload.pop("_pending_send_waiters", None)
                ai_pause_log_recorded = log_payload.pop("_manual_reply_ai_pause_log_recorded", False)
                # AI 暂停后没有其他规则实际回复时，AI 暂停日志已单独写入，无需重复记录“未匹配规则”。
                should_skip_final_log = (
                    ai_pause_log_recorded
                    and log_payload.get("decision_reason") == "no_rule_matched"
                    and not pending_send_waiters
                )
                log_id = None if should_skip_final_log else await self._record_auto_reply_log(log_payload)
                # 若消息已发出且日志写入成功，起后台任务异步等待发送结果并回写状态
                if log_id and pending_send_waiters:
                    self._spawn_send_status_writeback(log_id, pending_send_waiters)
            finally:
                self._reply_trace_var.reset(reply_trace_token)

    def _spawn_send_status_writeback(self, log_id: int, waiters: list) -> None:
        """起后台任务：异步等待发送结果并回写日志的发送状态

        不阻塞自动回复主流程。优先用实例的任务追踪器创建任务，
        不可用时回退到 asyncio.create_task。

        Args:
            log_id: 日志主键ID
            waiters: 本次发出消息的 (send_future, mid) 列表
        """
        try:
            coro = self._writeback_send_status(log_id, waiters)
            tracker = getattr(self.xianyu_instance, "_create_tracked_task", None)
            if callable(tracker):
                tracker(coro)
            else:
                import asyncio
                asyncio.create_task(coro)
        except Exception as e:
            logger.warning(f"【{self.cookie_id}】启动发送状态回写任务失败 log_id={log_id}: {e}")

    async def _writeback_send_status(self, log_id: int, waiters: list) -> None:
        """等待各发送响应，按结果回写日志发送状态

        - 任一消息被服务端拦截（返回 reason）→ send_status=failed，记录失败原因
        - 全部无拦截响应（含正常发送、超时）→ send_status=success

        Args:
            log_id: 日志主键ID
            waiters: 本次发出消息的 (send_future, mid) 列表
        """
        try:
            wait_fn = getattr(self.xianyu_instance, "wait_send_reject_reason", None)
            if not callable(wait_fn):
                return
            reasons: List[str] = []
            for send_future, mid in waiters:
                reason = await wait_fn(send_future, mid)
                if reason:
                    reasons.append(reason)
            if reasons:
                await self.auto_reply_log_service.safe_update_send_status(
                    log_id, "failed", "；".join(reasons)
                )
                logger.warning(
                    f"【{self.cookie_id}】自动回复发送被拦截 log_id={log_id}: {'；'.join(reasons)}"
                )
            else:
                await self.auto_reply_log_service.safe_update_send_status(log_id, "success", None)
        except Exception as e:
            logger.warning(f"【{self.cookie_id}】回写发送状态异常 log_id={log_id}: {e}")

    # ==================== 机器人回声识别 ====================

    async def _is_ai_enabled_here(self) -> bool:
        """当前账号此刻 AI 是否真的可用（开关 + Key 齐全 + 在时间段内）。"""
        try:
            from app.services.xianyu.ai_reply_engine import get_ai_reply_engine
            async with async_session_maker() as s:
                return await get_ai_reply_engine().is_ai_enabled(self.cookie_id, s)
        except Exception as e:
            logger.debug(f"【{self.cookie_id}】AI 启用状态查询失败，按未启用处理: {e}")
            return False

    def _auto_reply_peer_allowed(self, sender_id: str) -> bool:
        """AI 灰度挡板：这条消息的发件人现在能不能用 AI。

        挡板开启（AI_TEST_PEERS_ONLY=true，默认）：
          只有白名单测试号方向（allow_from -> allow_to，樱花飞舞 -> 保证有票）放行进 AI；
          真实客户一律 False，走规则/模板。
        挡板关闭：所有人都能用 AI（调通后把配置设 false 即可，不用改代码）。
        """
        try:
            from app.core.config import get_settings as _gs
            cfg = _gs()
            if not getattr(cfg, "ai_test_peers_only", True):
                return True
            allow_from = self._bridge_allow_set(cfg.ticket_bridge_send_allow_from)
            allow_to = self._bridge_allow_set(cfg.ticket_bridge_send_allow_to)
            receiver = str(self.cookie_id or "").strip()
            return bool(sender_id and sender_id in allow_from and receiver in allow_to)
        except Exception as e:
            logger.debug(f"【{self.cookie_id}】AI 灰度挡板读取失败，按不放行处理: {e}")
            return False

    async def _ai_will_handle(self, message: str) -> bool:
        """这条消息 AI 是否真的会接。

        决定票务桥要不要"让位给 AI"：只有 AI 确实会回，桥才不抢发；
        否则（AI 关停 / 只报价档但客户没问价）桥必须自己发模板，不能两边都不回。
        """
        try:
            from app.services.xianyu.ai_reply_engine import get_ai_reply_engine
            from app.services.xianyu.reply_policy import is_price_inquiry, is_buy_intent
            async with async_session_maker() as s:
                engine = get_ai_reply_engine()
                if not await engine.is_ai_enabled(self.cookie_id, s):
                    return False
                settings = await engine.get_ai_settings(self.cookie_id, s)
            mode = str(settings.get("ai_chat_mode") or "quote_guide").strip().lower()
            if mode == "off":
                return False
            if mode == "full":
                return True
            # 只报价 / 报价+引导：只在问价或明确要买时开口
            return (
                is_price_inquiry(message)
                or is_buy_intent(message)
                # 客户纯追问位置 AI 也会接（反问位置），桥别抢发模板
                or engine.detect_position_ask(message)
            )
        except Exception as e:
            logger.debug(f"【{self.cookie_id}】AI 介入判断失败，按不介入处理: {e}")
            return False

    def _mark_self_echo(self, chat_id: str, text: str) -> None:
        """登记"这条是我自己机器人发出去的"，供 self message 回流时比对。"""
        t = str(text or "").strip()
        if not chat_id or not t:
            return
        key = (self.cookie_id, str(chat_id))
        bucket = _self_echo.setdefault(key, [])
        bucket.append((t, time.time()))
        if len(bucket) > _SELF_ECHO_MAX:
            del bucket[:-_SELF_ECHO_MAX]
        if len(_self_echo) > 2000:
            _self_echo.clear()

    def _is_self_echo(self, chat_id: str, text: str) -> bool:
        """这条 self message 是不是机器人自己刚发的？是就别当人工介入。"""
        key = (self.cookie_id, str(chat_id))
        bucket = _self_echo.get(key)
        if not bucket:
            return False
        t = str(text or "").strip()
        now = time.time()
        alive = [(s, ts) for s, ts in bucket if now - ts <= _SELF_ECHO_TTL]
        if alive:
            _self_echo[key] = alive
        else:
            _self_echo.pop(key, None)
        return any(s == t for s, _ in alive)

    async def _hold_for_confirmation(
        self, text: str, chat_id: str, send_user_id: str, item_id: str = ""
    ) -> bool:
        """大额/多张回复先入人工确认队列，返回 True 表示本次不要真发。

        开关默认关闭；只有老板在 AI 总控打开并设了阈值才生效。
        这里只解析回复文本里的数字，不改报价、不改闸门。
        """
        try:
            import re
            from sqlalchemy import text as sa_text
            from common.services.global_ai import (
                GLOBAL_AI_CONFIRM_ENABLED,
                GLOBAL_AI_CONFIRM_MIN_QTY,
                GLOBAL_AI_CONFIRM_MIN_TOTAL,
                load_global_ai,
            )

            async with async_session_maker() as s:
                cfg = await load_global_ai(s)
                enabled = str(cfg.get(GLOBAL_AI_CONFIRM_ENABLED, "false")).strip().lower() in (
                    "true", "1", "yes", "on"
                )
                if not enabled:
                    return False
                min_qty = int(float(cfg.get(GLOBAL_AI_CONFIRM_MIN_QTY) or 5))
                min_total = int(float(cfg.get(GLOBAL_AI_CONFIRM_MIN_TOTAL) or 5000))
                qty_match = re.search(r"(\d+)\s*(?:张|个|连)", text or "")
                qty = int(qty_match.group(1)) if qty_match else 0
                nums = [int(x) for x in re.findall(r"(?<!\d)(\d{3,6})(?!\d)", text or "")]
                hit = ""
                if qty >= min_qty > 0:
                    hit = f"qty>={min_qty}"
                elif any(n >= min_total > 0 for n in nums):
                    hit = f"total>={min_total}"
                if not hit:
                    return False
                await s.execute(
                    sa_text(
                        "INSERT INTO xy_ai_pending_confirm "
                        "(account_id, chat_id, to_user_id, item_id, reply_text, hit_rule, status) "
                        "VALUES (:account_id, :chat_id, :to_user_id, :item_id, :reply_text, :hit_rule, 'pending')"
                    ),
                    {
                        "account_id": str(self.cookie_id or ""),
                        "chat_id": str(chat_id or ""),
                        "to_user_id": str(send_user_id or ""),
                        "item_id": str(item_id or ""),
                        "reply_text": str(text or "")[:1000],
                        "hit_rule": hit,
                    },
                )
                await s.commit()
            logger.info(f"【{self.cookie_id}】{hit} 命中人工确认，回复已入队，暂不发送")
            return True
        except Exception as exc:
            logger.warning(f"【{self.cookie_id}】人工确认入队失败，按原逻辑发送: {exc}")
            return False

    async def _send_text_with_separator(
        self,
        websocket,
        chat_id: str,
        send_user_id: str,
        text: str,
    ) -> List[Dict[str, Any]]:
        """发送文本消息，支持 ###### 分隔符拆分为多条消息（参照旧框架）
        
        Args:
            websocket: WebSocket连接
            chat_id: 会话ID
            send_user_id: 接收者用户ID
            text: 消息内容
        """
        import asyncio
        send_results: List[Dict[str, Any]] = []

        if await self._hold_for_confirmation(text, chat_id, send_user_id):
            return [{"success": False, "mode": "pending_confirm", "error_message": "等待人工确认"}]

        # 检查是否包含分隔符
        if '######' in text:
            messages = [msg.strip() for msg in text.split('######') if msg.strip()]
            logger.info(f"【{self.cookie_id}】检测到分隔符，拆分为 {len(messages)} 条消息")
             
            for i, msg in enumerate(messages):
                result = await self.xianyu_instance.send_msg(
                    websocket=websocket,
                    chat_id=chat_id,
                    send_user_id=send_user_id,
                    content=msg,
                )
                send_results.append(result or self._build_empty_send_result("text", msg))
                if not result or result.get("success"):
                    self._mark_self_echo(chat_id, msg)
                logger.info(f"【{self.cookie_id}】发送文本回复 {i+1}/{len(messages)}: {msg[:50]}...")
                 
                # 多条消息之间添加短暂延迟
                if i < len(messages) - 1:
                    await asyncio.sleep(0.5)
        else:
            # 单条消息直接发送
            result = await self.xianyu_instance.send_msg(
                websocket=websocket,
                chat_id=chat_id,
                send_user_id=send_user_id,
                content=text,
            )
            send_results.append(result or self._build_empty_send_result("text", text))
            if not result or result.get("success"):
                self._mark_self_echo(chat_id, text)
            logger.info(f"【{self.cookie_id}】发送文本回复: {text[:50]}...")

        return send_results

    async def _send_notification(
        self,
        send_user_name: str,
        send_user_id: str,
        send_message: str,
        chat_id: str,
        item_id: str,
        msg_time: str,
    ) -> None:
        """发送消息通知
        
        Args:
            send_user_name: 发送者用户名
            send_user_id: 发送者用户ID
            send_message: 消息内容
            chat_id: 会话ID
            item_id: 商品ID
            msg_time: 消息时间
        """
        try:
            from common.db.compat import db_manager
            
            # 获取账号的通知配置(使用get_account_notifications方法)
            notifications = db_manager.get_account_notifications(self.cookie_id)
            if not notifications:
                logger.debug(f"【{self.cookie_id}】未配置消息通知，跳过通知发送")
                return
            
            # 获取账号备注
            remark = ""
            try:
                account_details = db_manager.get_cookie_details(self.cookie_id)
                if account_details:
                    remark = account_details.get("remark") or ""
            except Exception as e:
                logger.warning(f"获取账号详情失败: {e}")

            # 构建通知内容
            account_desc = f"{self.cookie_id}({remark})" if remark else self.cookie_id
            notification_content = f"【闲鱼消息】\n"
            notification_content += f"闲鱼账号: {account_desc}\n"
            notification_content += f"发送者: {send_user_name}\n"
            notification_content += f"消息: {send_message}\n"
            if item_id:
                notification_content += f"商品ID: {item_id}\n"
            notification_content += f"时间: {msg_time}"
            template_context = {
                "account": account_desc,
                "account_id": self.cookie_id,
                "account_remark": remark or "未知",
                "buyer_nick": send_user_name or "未知",
                "buyer_id": send_user_id or "未知",
                "message": send_message or "",
                "item_id": item_id or "未知",
                "chat_id": chat_id or "未知",
                "time": msg_time or time.strftime('%Y-%m-%d %H:%M:%S'),
            }
            
            # 发送通知到各渠道
            for notification in notifications:
                try:
                    # 检查通知是否启用
                    if not notification.get('enabled', True):
                        continue
                    
                    channel_type = notification.get('channel_type', '')
                    channel_config = notification.get('channel_config', {}) or {}
                    
                    # 使用公共通知工具函数
                    from common.utils.notification_utils import (
                        parse_notification_config,
                        send_dingtalk_notification,
                        send_feishu_notification,
                        send_bark_notification,
                        send_email_notification,
                        send_webhook_notification,
                        send_wechat_notification,
                        send_telegram_notification,
                        send_pushplus_notification
                    )
                    
                    config_data = parse_notification_config(channel_config)
                    channel_message = render_notification_template(
                        config_data,
                        "chat",
                        template_context,
                        notification_content,
                    )
                    
                    if channel_type in ('dingtalk', 'ding_talk'):
                        await send_dingtalk_notification(config_data, channel_message)
                    elif channel_type in ('feishu', 'lark'):
                        await send_feishu_notification(config_data, channel_message)
                    elif channel_type == 'bark':
                        await send_bark_notification(config_data, channel_message)
                    elif channel_type == 'email':
                        await send_email_notification(config_data, channel_message)
                    elif channel_type == 'webhook':
                        await send_webhook_notification(config_data, channel_message)
                    elif channel_type in ('wechat', 'wechat_work'):
                        await send_wechat_notification(config_data, channel_message)
                    elif channel_type == 'telegram':
                        await send_telegram_notification(config_data, channel_message)
                    elif channel_type == 'pushplus':
                        await send_pushplus_notification(config_data, channel_message)
                    else:
                        logger.warning(f"【{self.cookie_id}】不支持的通知渠道类型: {channel_type}")
                        
                except Exception as e:
                    logger.error(f"【{self.cookie_id}】发送{channel_type}通知失败: {e}")
                    
        except Exception as e:
            logger.error(f"【{self.cookie_id}】发送消息通知失败: {e}")
    
    # ==================== 自动回复核心逻辑 ====================
    
    async def get_reply(
        self,
        send_user_name: str,
        send_user_id: str,
        send_message: str,
        chat_id: str,
        item_id: Optional[str] = None,
        msg_time: str = "",
    ) -> Optional[Any]:
        """获取自动回复(主入口)
        
        按优先级: 商品级关键词 > 通用关键词；同一范围内图片 > 站外联系方式 > 文本；
        未命中关键词后再依次尝试 AI 和默认回复
        
        Args:
            send_user_name: 发送者用户名
            send_user_id: 发送者用户ID
            send_message: 发送的消息内容
            chat_id: 会话ID
            item_id: 商品ID(可选)
            msg_time: 消息时间
            
        Returns:
            回复内容,None表示不回复
        """
        reply_trace = self._reply_trace_var.get()
        try:
            if pause_manager.is_chat_paused(chat_id, self.cookie_id):
                remaining = pause_manager.get_remaining_pause_time(chat_id, self.cookie_id)
                logger.info(f"【{self.cookie_id}】chat_id {chat_id} 自动回复暂停中,剩余 {remaining} 秒")
                if reply_trace is not None:
                    reply_trace["process_status"] = "skipped"
                    reply_trace["decision_reason"] = "chat_paused"
                    reply_trace.setdefault("context_snapshot", {})["pause_remaining_seconds"] = remaining
                return None
            
            async with async_session_maker() as session:
                keyword_reply = await self.get_keyword_reply(
                    session, send_user_name, send_user_id, send_message, item_id, chat_id
                )
                if keyword_reply:
                    if keyword_reply == "EMPTY_REPLY":
                        if reply_trace is not None:
                            reply_trace["process_status"] = "skipped"
                            reply_trace["decision_reason"] = "empty_reply"
                        return None
                    return keyword_reply
                
                ai_reply = await self.get_ai_reply(
                    session, send_user_name, send_user_id, send_message, item_id, chat_id
                )
                if ai_reply:
                    return ai_reply
                
                default_reply = await self.get_default_reply(
                    session, send_user_name, send_user_id, send_message, chat_id, item_id, msg_time
                )
                if default_reply:
                    if default_reply == "EMPTY_REPLY":
                        if reply_trace is not None:
                            reply_trace["process_status"] = "skipped"
                            reply_trace["decision_reason"] = "empty_reply"
                        return None
                    return default_reply
            
            if reply_trace is not None:
                reply_trace["process_status"] = "skipped"
                reply_trace["decision_reason"] = "no_rule_matched"
            return None
            
        except Exception as e:
            logger.error(f"【{self.cookie_id}】获取自动回复失败: {e}")
            if reply_trace is not None:
                reply_trace["process_status"] = "failed"
                reply_trace["decision_reason"] = "failed"
                reply_trace["error_message"] = str(e)
            return None
    
    async def get_keyword_reply(
        self,
        session: AsyncSession,
        send_user_name: str,
        send_user_id: str,
        send_message: str,
        item_id: Optional[str] = None,
        chat_id: str = "",
    ) -> Optional[Any]:
        """获取关键词匹配回复
        
        支持:
        - 商品ID优先匹配
        - 图片、站外联系方式类型关键词
        - 变量替换
        
        Args:
            session: 数据库会话
            send_user_name: 发送者用户名
            send_user_id: 发送者用户ID
            send_message: 发送的消息内容
            item_id: 商品ID(可选)
            
        Returns:
            回复内容,None表示无匹配,"EMPTY_REPLY"表示匹配但回复为空
        """
        reply_trace = self._reply_trace_var.get()
        try:
            account = await self._get_account(session)
            if not account:
                return None
            
            keywords = await self._list_keywords(session, account)
            if not keywords:
                logger.debug(f"账号 {self.cookie_id} 没有配置关键词")
                return None
            
            msg_lower = send_message.casefold()
            # The database order is only a storage order. Sort matching rules
            # explicitly so overlapping triggers do not depend on keyword text
            # or database collation.
            keywords = self._sort_keywords_for_message(keywords, msg_lower)
            
            if item_id:
                for kw in keywords:
                    keyword = kw.get("keyword", "")
                    keyword_lines = [line.strip() for line in keyword.splitlines() if line.strip()]
                    reply = kw.get("reply", "")
                    kw_item_id = kw.get("item_id", "")
                    kw_type = kw.get("type", "text")
                    image_url = kw.get("image_url", "")
                    matched_keyword = max(
                        (line for line in keyword_lines if line.casefold() in msg_lower),
                        key=len,
                        default="",
                    )
                    
                    if str(kw_item_id) == str(item_id) and matched_keyword:
                        logger.info(f"商品ID关键词匹配成功: 商品{item_id} '{matched_keyword}' (类型: {kw_type})")
                        if reply_trace is not None:
                            reply_trace["reply_strategy"] = "keyword"
                            reply_trace["matched_keyword"] = matched_keyword
                            reply_trace["matched_rule_type"] = "keyword_item"
                            reply_trace.setdefault("context_snapshot", {})["matched_item_title"] = kw.get("item_title") or None
                        
                        if kw_type == "image" and image_url:
                            image_reply = await self._handle_image_keyword(matched_keyword, image_url)
                            if reply_trace is not None:
                                if image_reply.startswith("__IMAGE_SEND__"):
                                    reply_trace["reply_mode"] = "image"
                                    reply_trace["reply_image_url"] = image_url
                                    reply_trace["reply_segments"] = [{"mode": "image", "content": image_url, "index": 1}]
                                else:
                                    reply_trace["reply_mode"] = "text"
                                    reply_trace["reply_text"] = image_reply
                                    reply_trace["reply_segments"] = self._build_text_reply_segments(image_reply)
                            return image_reply

                        if kw_type == "external_contact":
                            external_reply = await self._do_external_contact_default_reply(
                                session=session,
                                settings=kw,
                                settings_item_id=None,
                                chat_id=chat_id,
                                send_user_id=send_user_id,
                                reply_trace=reply_trace,
                            )
                            if external_reply:
                                if reply_trace is not None:
                                    reply_trace["matched_rule_type"] = "keyword_item_external_contact"
                                return external_reply
                            return "EMPTY_REPLY"
                        
                        if not reply or not reply.strip():
                            logger.info(f"商品ID关键词 '{matched_keyword}' 回复内容为空,不进行回复")
                            return "EMPTY_REPLY"
                        
                        try:
                            formatted = reply.format(
                                send_user_name=send_user_name,
                                send_user_id=send_user_id,
                                send_message=send_message,
                                item_id=item_id or "",
                            )
                            logger.info(f"商品ID文本关键词回复: {formatted}")
                            if reply_trace is not None:
                                reply_trace["reply_mode"] = "text"
                                reply_trace["reply_text"] = formatted
                                reply_trace["reply_segments"] = self._build_text_reply_segments(formatted)
                            return formatted
                        except Exception as e:
                            logger.error(f"关键词回复变量替换失败: {e}")
                            if reply_trace is not None:
                                reply_trace["reply_mode"] = "text"
                                reply_trace["reply_text"] = reply
                                reply_trace["reply_segments"] = self._build_text_reply_segments(reply)
                                reply_trace.setdefault("context_snapshot", {})["keyword_format_error"] = str(e)
                            return reply
            
            for kw in keywords:
                keyword = kw.get("keyword", "")
                keyword_lines = [line.strip() for line in keyword.splitlines() if line.strip()]
                reply = kw.get("reply", "")
                kw_item_id = kw.get("item_id", "")
                kw_type = kw.get("type", "text")
                image_url = kw.get("image_url", "")
                matched_keyword = max(
                    (line for line in keyword_lines if line.casefold() in msg_lower),
                    key=len,
                    default="",
                )

                if not kw_item_id and matched_keyword:
                    logger.info(f"通用关键词匹配成功: '{matched_keyword}' (类型: {kw_type})")
                    if reply_trace is not None:
                        reply_trace["reply_strategy"] = "keyword"
                        reply_trace["matched_keyword"] = matched_keyword
                        reply_trace["matched_rule_type"] = "keyword_common"

                    if kw_type == "image" and image_url:
                        image_reply = await self._handle_image_keyword(matched_keyword, image_url)
                        if reply_trace is not None:
                            if image_reply.startswith("__IMAGE_SEND__"):
                                reply_trace["reply_mode"] = "image"
                                reply_trace["reply_image_url"] = image_url
                                reply_trace["reply_segments"] = [{"mode": "image", "content": image_url, "index": 1}]
                            else:
                                reply_trace["reply_mode"] = "text"
                                reply_trace["reply_text"] = image_reply
                                reply_trace["reply_segments"] = self._build_text_reply_segments(image_reply)
                        return image_reply

                    if kw_type == "external_contact":
                        external_reply = await self._do_external_contact_default_reply(
                            session=session,
                            settings=kw,
                            settings_item_id=None,
                            chat_id=chat_id,
                            send_user_id=send_user_id,
                            reply_trace=reply_trace,
                        )
                        if external_reply:
                            if reply_trace is not None:
                                reply_trace["matched_rule_type"] = "keyword_common_external_contact"
                            return external_reply
                        return "EMPTY_REPLY"

                    if not reply or not reply.strip():
                        logger.info(f"通用关键词 '{matched_keyword}' 回复内容为空,不进行回复")
                        return "EMPTY_REPLY"

                    try:
                        formatted = reply.format(
                            send_user_name=send_user_name,
                            send_user_id=send_user_id,
                            send_message=send_message,
                            item_id=item_id or "",
                        )
                        logger.info(f"通用文本关键词回复: {formatted}")
                        if reply_trace is not None:
                            reply_trace["reply_mode"] = "text"
                            reply_trace["reply_text"] = formatted
                            reply_trace["reply_segments"] = self._build_text_reply_segments(formatted)
                        return formatted
                    except Exception as e:
                        logger.error(f"关键词回复变量替换失败: {e}")
                        if reply_trace is not None:
                            reply_trace["reply_mode"] = "text"
                            reply_trace["reply_text"] = reply
                            reply_trace["reply_segments"] = self._build_text_reply_segments(reply)
                            reply_trace.setdefault("context_snapshot", {})["keyword_format_error"] = str(e)
                        return reply

            logger.debug(f"未找到匹配的关键词: {send_message[:30]}...")
            return None

        except Exception as e:
            logger.error(f"【{self.cookie_id}】获取关键词回复失败: {e}")
            return None

    async def _list_keywords(self, session: AsyncSession, account: XYAccount) -> list[dict]:
        """获取关键词列表（参照旧框架，添加is_active条件）"""
        stmt = (
            select(XYKeywordRule, XYCatalogItem.title)
            .outerjoin(
                XYCatalogItem,
                (XYCatalogItem.account_pk == XYKeywordRule.account_pk)
                & (XYCatalogItem.item_id == XYKeywordRule.item_id),
            )
            .where(
                XYKeywordRule.account_pk == account.id,
                XYKeywordRule.is_active == True,  # 参照旧框架，只查询启用的关键词
            )
            .order_by(XYKeywordRule.keyword, XYKeywordRule.item_id)
        )
        rows = await session.execute(stmt)
        keywords: list[dict] = []
        for rule, item_title in rows.all():
            rule_type = (rule.reply_type or "text").lower()
            keywords.append(
                {
                    "keyword": rule.keyword,
                    "reply": rule.reply_content or "",
                    "item_id": rule.item_id or "",
                    "type": rule_type,
                    "image_url": rule.image_url or "",
                    "item_title": item_title or "",
                    "location_name": rule.location_name or "",
                    "location_longitude": rule.location_longitude or "",
                    "location_latitude": rule.location_latitude or "",
                    "location_title": rule.location_title or "",
                    "location_subtitle": rule.location_subtitle or "",
                }
            )
        return keywords

    @classmethod
    def _sort_keywords_for_message(cls, keywords: list[dict], message_folded: str) -> list[dict]:
        """Sort rules by explicit reply priority for one incoming message.

        Item-specific rules remain ahead of common rules because
        ``get_keyword_reply`` evaluates those scopes in separate loops. Within
        either scope, images win over external-contact replies, which win over
        text. A longer matching line is more specific and wins within the same
        reply type. The original list index is the deterministic final tie
        breaker.
        """
        ranked: list[tuple[int, int, int, dict]] = []
        for index, keyword_rule in enumerate(keywords):
            lines = [
                line.strip()
                for line in str(keyword_rule.get("keyword") or "").splitlines()
                if line.strip()
            ]
            matching_lengths = [
                len(line)
                for line in lines
                if line.casefold() in message_folded
            ]
            match_length = max(matching_lengths, default=0)
            reply_type = str(keyword_rule.get("type") or "text").casefold()
            type_priority = cls.KEYWORD_REPLY_TYPE_PRIORITY.get(reply_type, 10)
            ranked.append((
                -type_priority if match_length else 0,
                -match_length if match_length else 0,
                index,
                keyword_rule,
            ))
        ranked.sort(key=lambda entry: (entry[0], entry[1], entry[2]))
        return [entry[3] for entry in ranked]
    
    async def _handle_image_keyword(self, keyword: str, image_url: str) -> str:
        """处理图片类型关键词
        
        Args:
            keyword: 关键词
            image_url: 图片URL
            
        Returns:
            图片发送指令（格式：__IMAGE_SEND__|KW:keyword|image_url）或错误提示
        """
        try:
            if self._is_cdn_url(image_url):
                logger.info(f"使用已有的CDN图片链接: {image_url}")
                # CDN链接不需要更新
                return f"__IMAGE_SEND__||{image_url}"
            
            elif image_url.startswith("/static/uploads/") or image_url.startswith("static/uploads/"):
                # 使用STATIC_DIR环境变量（Docker共享卷），本地回退到backend-web/static
                from pathlib import Path
                _static_env = os.environ.get("STATIC_DIR", "")
                if _static_env:
                    static_root = Path(_static_env)
                    if not static_root.is_absolute():
                        static_root = Path.cwd() / static_root
                else:
                    static_root = Path(__file__).resolve().parent.parent.parent.parent.parent / "backend-web" / "static"
                # 转换URL路径为本地文件路径
                relative_path = image_url.lstrip('/').replace('static/', '', 1)
                local_path = str(static_root / relative_path)
                if os.path.exists(local_path):
                    logger.info(f"准备上传本地图片到闲鱼CDN: {local_path}")
                    # 本地图片需要上传，传递KW:keyword用于后续更新
                    return f"__IMAGE_SEND__|KW:{keyword}|{image_url}"
                else:
                    logger.error(f"本地图片文件不存在: {local_path}")
                    return "抱歉,图片文件不存在。"
            else:
                logger.info(f"使用外部图片链接: {image_url}")
                # 外部链接不需要更新
                return f"__IMAGE_SEND__||{image_url}"
                
        except Exception as e:
            logger.error(f"处理图片关键词失败: {e}")
            return f"抱歉,图片发送失败: {e}"
    
    def _is_cdn_url(self, url: str) -> bool:
        """检查是否是闲鱼CDN链接"""
        if not url:
            return False
        cdn_domains = [
            "gw.alicdn.com", "img.alicdn.com", "cloud.goofish.com",
            "goofish.com", "taobaocdn.com", "tbcdn.cn", "aliimg.com",
        ]
        url_lower = url.lower()
        return any(domain in url_lower for domain in cdn_domains)
    
    async def _do_api_default_reply(
        self,
        session: AsyncSession,
        send_message: str,
        api_url: str,
        api_timeout,
        settings: dict,
        settings_item_id: Optional[str],
        chat_id: str,
        send_user_id: str,
        send_user_name: str,
        item_id: Optional[str],
        msg_time: str,
        reply_trace: Optional[dict],
    ) -> Optional[str]:
        """调用外部 API 获取默认回复内容并处理结果。

        由 get_default_reply 在持有会话级去重锁（或降级无锁）时调用：
        - 调用失败/超时/无有效内容：返回 None，不回复，且不记录 reply_once（便于下次重试）；
        - 调用成功：按需记录 reply_once，返回回复文本（下游按 ###### 分段发送）。
        """
        api_reply = await call_reply_api(
            account_id=self.cookie_id,
            message=send_message,
            api_url=api_url,
            timeout=api_timeout,
            chat_id=chat_id,
            item_id=item_id or "",
            send_user_id=send_user_id,
            send_user_name=send_user_name,
            msg_time=msg_time,
        )

        # 失败/无有效内容：不回复（不记录 reply_once，便于下次重试）
        if not api_reply or not api_reply.strip():
            logger.info(f"【{self.cookie_id}】默认回复API未返回有效内容,不进行回复")
            if reply_trace is not None:
                reply_trace["process_status"] = "skipped"
                reply_trace["decision_reason"] = "no_rule_matched"
                reply_trace.setdefault("context_snapshot", {})["default_reply_api_url"] = api_url
            return None

        # 调用成功后再记录 reply_once
        if settings.get("reply_once", False) and chat_id:
            await self._record_user_replied(session, self.cookie_id, chat_id, settings_item_id)
            logger.info(f"【{self.cookie_id}】记录默认回复(API): chat_id={chat_id}, item_id={settings_item_id}")

        logger.info(f"【{self.cookie_id}】使用API默认回复: {api_reply[:50]}")
        if reply_trace is not None:
            reply_trace["reply_mode"] = "text"
            reply_trace["reply_text"] = api_reply
            reply_trace["reply_segments"] = self._build_text_reply_segments(api_reply)
            reply_trace.setdefault("context_snapshot", {})["default_reply_api_url"] = api_url
        return api_reply

    async def _get_location_chat_settings(self, session: AsyncSession) -> dict[str, str]:
        """读取当前账号所属用户的远程位置聊天配置。"""
        account = await self._get_account(session)
        owner_id = getattr(account, "owner_id", None) or getattr(self.xianyu_instance, "user_id", None)
        if owner_id is None:
            return {}
        stmt = select(UserSetting.key, UserSetting.value).where(
            UserSetting.user_id == owner_id,
            UserSetting.key.in_(("location_chat.remote_url", "location_chat.remote_secret_key")),
        )
        result = await session.execute(stmt)
        return {str(key): str(value or "") for key, value in result.all()}

    async def _do_external_contact_default_reply(
        self,
        session: AsyncSession,
        settings: dict,
        settings_item_id: Optional[str],
        chat_id: str,
        send_user_id: str,
        reply_trace: Optional[dict],
    ) -> Optional[dict]:
        """通过远程接口获取完整位置 LWP 报文，不在本地生成报文。"""
        location_settings = await self._get_location_chat_settings(session)
        remote_url = location_settings.get("location_chat.remote_url", "").strip()
        remote_secret_key = location_settings.get("location_chat.remote_secret_key", "").strip()
        location_name = str(settings.get("location_name") or "").strip()
        longitude = str(settings.get("location_longitude") or "").strip()
        latitude = str(settings.get("location_latitude") or "").strip()
        title = str(settings.get("location_title") or "").strip()
        subtitle = str(settings.get("location_subtitle") or "").strip()
        sender_user_id = str(getattr(self.xianyu_instance, "myid", self.cookie_id) or "").strip()

        if not chat_id or not send_user_id or not sender_user_id:
            error = "位置消息缺少会话或用户标识"
            logger.warning(f"【{self.cookie_id}】{error}")
            if reply_trace is not None:
                reply_trace["process_status"] = "skipped"
                reply_trace["decision_reason"] = "external_contact_config_invalid"
                reply_trace.setdefault("context_snapshot", {})["external_contact_error"] = error
            return None

        validation_error = validate_external_contact_fields(
            remote_url=remote_url,
            location_name=location_name,
            longitude=longitude,
            latitude=latitude,
            title=title,
            subtitle=subtitle,
        )
        if validation_error:
            logger.warning(f"【{self.cookie_id}】站外联系方式默认回复配置无效: {validation_error}")
            if reply_trace is not None:
                reply_trace["process_status"] = "skipped"
                reply_trace["decision_reason"] = "external_contact_config_invalid"
                reply_trace.setdefault("context_snapshot", {})["external_contact_error"] = validation_error
            return None
        if not remote_secret_key:
            error = "个人设置中未配置位置聊天秘钥"
            logger.warning(f"【{self.cookie_id}】{error}")
            if reply_trace is not None:
                reply_trace["process_status"] = "skipped"
                reply_trace["decision_reason"] = "external_contact_config_invalid"
                reply_trace.setdefault("context_snapshot", {})["external_contact_error"] = error
            return None

        try:
            result = await fetch_remote_location_message(
                url=remote_url,
                secret_key=remote_secret_key,
                chat_id=chat_id,
                send_user_id=send_user_id,
                sender_user_id=sender_user_id,
                longitude=longitude,
                latitude=latitude,
                title=title,
                subtitle=subtitle,
            )
        except RemoteLocationMessageError as exc:
            logger.warning(f"【{self.cookie_id}】获取站外联系方式位置报文失败: {exc}")
            if reply_trace is not None:
                reply_trace["process_status"] = "skipped"
                reply_trace["decision_reason"] = "external_contact_remote_failed"
                reply_trace.setdefault("context_snapshot", {})["external_contact_error"] = str(exc)
            return None
        except Exception as exc:  # noqa: BLE001
            logger.exception(f"【{self.cookie_id}】获取站外联系方式位置报文异常")
            if reply_trace is not None:
                reply_trace["process_status"] = "failed"
                reply_trace["decision_reason"] = "external_contact_remote_failed"
                reply_trace.setdefault("context_snapshot", {})["external_contact_error"] = str(exc)
            return None

        message = result.get("message") if isinstance(result, dict) else None
        if not isinstance(message, dict):
            logger.warning(f"【{self.cookie_id}】远程位置接口未返回有效 data.message")
            return None
        if reply_trace is not None:
            reply_trace["reply_mode"] = "external_contact"
            reply_trace["reply_segments"] = [{"mode": "external_contact", "content": title}]
            reply_trace.setdefault("context_snapshot", {})["external_contact_remote_url"] = remote_url
        return {
            "_reply_mode": "external_contact",
            "message": message,
            "reply_once": bool(settings.get("reply_once", False)),
            "settings_item_id": settings_item_id,
        }

    async def get_default_reply(
        self,
        session: AsyncSession,
        send_user_name: str,
        send_user_id: str,
        send_message: str,
        chat_id: str,
        item_id: Optional[str] = None,
        msg_time: str = "",
    ) -> Optional[Any]:
        """获取默认回复
        
        支持:
        - 只回复一次功能
        - 变量替换
        - 图片回复(先发图片再发文本)
        
        Args:
            session: 数据库会话
            send_user_name: 发送者用户名
            send_user_id: 发送者用户ID
            send_message: 发送的消息内容
            chat_id: 会话ID
            item_id: 商品ID(可选)
            msg_time: 消息时间
            
        Returns:
            回复内容,None表示不回复,"EMPTY_REPLY"表示回复为空
        """
        reply_trace = self._reply_trace_var.get()
        try:
            settings = await self._get_default_reply_settings(session, self.cookie_id, item_id)
            
            if not settings or not settings.get("enabled", False):
                logger.debug(f"账号 {self.cookie_id} 未启用默认回复")
                return None

            settings_item_id = settings.get("item_id")
            default_scope = "item" if settings_item_id else "account"
            if reply_trace is not None:
                reply_trace["reply_strategy"] = "default"
                reply_trace["matched_rule_type"] = f"default_{default_scope}"
                reply_trace["default_reply_scope"] = default_scope
                reply_trace["default_reply_once"] = bool(settings.get("reply_once", False))
                reply_trace.setdefault("context_snapshot", {})["default_reply_setting_item_id"] = settings_item_id

            if settings.get("reply_once", False) and chat_id:
                has_replied = await self._check_user_replied(session, self.cookie_id, chat_id, settings_item_id)
                if has_replied:
                    logger.info(f"【{self.cookie_id}】chat_id {chat_id} 已使用过默认回复,跳过(只回复一次)")
                    if reply_trace is not None:
                        reply_trace["process_status"] = "skipped"
                        reply_trace["decision_reason"] = "default_reply_once"
                    return None

            reply_type = settings.get("reply_type", "text") or "text"
            reply_content = settings.get("reply_content", "")
            reply_image = settings.get("reply_image", "")

            if reply_type == "external_contact":
                return await self._do_external_contact_default_reply(
                    session=session,
                    settings=settings,
                    settings_item_id=settings_item_id,
                    chat_id=chat_id,
                    send_user_id=send_user_id,
                    reply_trace=reply_trace,
                )

            # API 类型：调用外部接口获取回复内容，失败则不回复
            if reply_type == "api":
                api_url = settings.get("api_url", "")
                api_timeout = settings.get("api_timeout", 80)
                if not api_url or not api_url.strip():
                    logger.info(f"【{self.cookie_id}】默认回复API地址为空,不进行回复")
                    return "EMPTY_REPLY"

                # 无会话标识时不加锁，避免把不同会话的消息全局串行化
                if not chat_id:
                    return await self._do_api_default_reply(
                        session=session,
                        send_message=send_message,
                        api_url=api_url,
                        api_timeout=api_timeout,
                        settings=settings,
                        settings_item_id=settings_item_id,
                        chat_id=chat_id,
                        send_user_id=send_user_id,
                        send_user_name=send_user_name,
                        item_id=item_id,
                        msg_time=msg_time,
                        reply_trace=reply_trace,
                    )

                # 会话级串行（阻塞等待而非丢弃）：外部接口最长可等待 api_timeout 秒，
                # 期间买家在同一会话连发的多条消息若并发触发调用，会并发猛打外部接口，
                # 且 reply_once 场景下可能重复回复。故对同一 chat_id 的 API 调用串行化——
                # 后到的消息排队等前一条调用完成后再执行自己的调用，从而：
                #   1) 不漏回复：每条消息都会被依次应答（不同问题各自得到回复）；
                #   2) reply_once 正确：持锁后重新核对是否已回复，已回复才跳过；
                #   3) 不并发猛打外部接口。
                # Redis 不可用或等待超时时降级为无锁直接调用，保证可用性、绝不漏回复。
                api_lock_name = f"default_reply_api:{self.cookie_id}:{chat_id}"
                # 锁自动过期时间覆盖整个外部调用窗口，防止持锁者崩溃后死锁；
                # 但排队等待上限收敛到较小值（最多 15 秒），避免上游 DB session 与消息
                # 处理被长时间（最长 api_timeout 秒）挂起，拖垮连接池。等待超时即降级直接
                # 调用——绝大多数并发只是毫秒级排队，极少触发降级。
                lock_expire = int(api_timeout or 80) + 10
                lock_wait_timeout = min(int(api_timeout or 80), 15)
                try:
                    async with distributed_lock(
                        api_lock_name, expire=lock_expire, blocking=True, timeout=lock_wait_timeout
                    ) as api_lock:
                        if not api_lock.is_locked:
                            # 等待超时仍未拿到锁：降级直接调用，避免漏回复
                            logger.warning(
                                f"【{self.cookie_id}】chat_id {chat_id} 等待API默认回复会话锁超时，"
                                f"降级直接调用"
                            )
                            return await self._do_api_default_reply(
                                session=session,
                                send_message=send_message,
                                api_url=api_url,
                                api_timeout=api_timeout,
                                settings=settings,
                                settings_item_id=settings_item_id,
                                chat_id=chat_id,
                                send_user_id=send_user_id,
                                send_user_name=send_user_name,
                                item_id=item_id,
                                msg_time=msg_time,
                                reply_trace=reply_trace,
                            )
                        # 持锁后重新核对 reply_once：前一条同会话消息可能刚已回复并记录
                        if settings.get("reply_once", False):
                            if await self._check_user_replied(
                                session, self.cookie_id, chat_id, settings_item_id
                            ):
                                logger.info(
                                    f"【{self.cookie_id}】chat_id {chat_id} 已使用过默认回复,"
                                    f"跳过(只回复一次)"
                                )
                                if reply_trace is not None:
                                    reply_trace["process_status"] = "skipped"
                                    reply_trace["decision_reason"] = "default_reply_once"
                                return None
                        return await self._do_api_default_reply(
                            session=session,
                            send_message=send_message,
                            api_url=api_url,
                            api_timeout=api_timeout,
                            settings=settings,
                            settings_item_id=settings_item_id,
                            chat_id=chat_id,
                            send_user_id=send_user_id,
                            send_user_name=send_user_name,
                            item_id=item_id,
                            msg_time=msg_time,
                            reply_trace=reply_trace,
                        )
                except Exception as lock_exc:
                    # Redis 异常等情况降级为无锁直接调用，不阻断正常回复
                    logger.warning(
                        f"【{self.cookie_id}】API默认回复获取会话锁异常，降级无锁执行: {lock_exc}"
                    )
                    return await self._do_api_default_reply(
                        session=session,
                        send_message=send_message,
                        api_url=api_url,
                        api_timeout=api_timeout,
                        settings=settings,
                        settings_item_id=settings_item_id,
                        chat_id=chat_id,
                        send_user_id=send_user_id,
                        send_user_name=send_user_name,
                        item_id=item_id,
                        msg_time=msg_time,
                        reply_trace=reply_trace,
                    )

            if reply_image and reply_image.strip():
                logger.info(f"【{self.cookie_id}】默认回复包含图片: {reply_image}")
                pending_text_reply = None
                if reply_content and reply_content.strip():
                    try:
                        pending_text_reply = reply_content.format(
                            send_user_name=send_user_name,
                            send_user_id=send_user_id,
                            send_message=send_message,
                            item_id=item_id or "",
                        )
                    except Exception as e:
                        pending_text_reply = reply_content
                        if reply_trace is not None:
                            reply_trace.setdefault("context_snapshot", {})["default_reply_format_error"] = str(e)

                if settings.get("reply_once", False) and chat_id:
                    await self._record_user_replied(session, self.cookie_id, chat_id, settings_item_id)
                    logger.info(f"【{self.cookie_id}】记录默认回复: chat_id={chat_id}, item_id={settings_item_id}")

                if reply_trace is not None:
                    reply_trace["reply_mode"] = "text_image" if pending_text_reply else "image"
                    reply_trace["reply_image_url"] = reply_image.strip()
                    if pending_text_reply:
                        reply_trace["reply_text"] = pending_text_reply
                        reply_trace["pending_text_reply"] = pending_text_reply
                        reply_trace["reply_segments"] = [{"mode": "image", "content": reply_image.strip(), "index": 1}] + self._build_text_reply_segments(pending_text_reply)
                    else:
                        reply_trace["reply_segments"] = [{"mode": "image", "content": reply_image.strip(), "index": 1}]

                if self._is_cdn_url(reply_image.strip()):
                    return f"__IMAGE_SEND__||{reply_image.strip()}"

                dr_item_id = settings_item_id or ""
                return f"__IMAGE_SEND__|DR:{dr_item_id}|{reply_image.strip()}"

            if not reply_content or not reply_content.strip():
                logger.info(f"账号 {self.cookie_id} 默认回复内容为空,不进行回复")
                return "EMPTY_REPLY"

            try:
                formatted = reply_content.format(
                    send_user_name=send_user_name,
                    send_user_id=send_user_id,
                    send_message=send_message,
                    item_id=item_id or "",
                )

                if settings.get("reply_once", False) and chat_id:
                    await self._record_user_replied(session, self.cookie_id, chat_id, settings_item_id)
                    logger.info(f"【{self.cookie_id}】记录默认回复: chat_id={chat_id}, item_id={settings_item_id}")

                logger.info(f"【{self.cookie_id}】使用默认回复: {formatted}")
                if reply_trace is not None:
                    reply_trace["reply_mode"] = "text"
                    reply_trace["reply_text"] = formatted
                    reply_trace["reply_segments"] = self._build_text_reply_segments(formatted)
                return formatted

            except Exception as e:
                logger.error(f"默认回复变量替换失败: {e}")
                if reply_trace is not None:
                    reply_trace["reply_mode"] = "text"
                    reply_trace["reply_text"] = reply_content
                    reply_trace["reply_segments"] = self._build_text_reply_segments(reply_content)
                    reply_trace.setdefault("context_snapshot", {})["default_reply_format_error"] = str(e)
                return reply_content

        except Exception as e:
            logger.error(f"【{self.cookie_id}】获取默认回复失败: {e}")
            return None

    async def _get_default_reply_settings(self, session: AsyncSession, account_id: str, item_id: Optional[str] = None) -> Optional[dict]:
        """获取默认回复设置
        
        优先级：商品级别 > 账号级别
        
        Args:
            session: 数据库会话
            account_id: 账号ID
            item_id: 商品ID(可选)
            
        Returns:
            默认回复设置字典
        """
        # 1. 先查商品级别的默认回复
        if item_id:
            stmt = select(DefaultReply).where(
                DefaultReply.account_id == account_id,
                DefaultReply.item_id == item_id
            )
            result = await session.execute(stmt)
            reply = result.scalars().first()
            if reply and reply.enabled:
                logger.info(f"【{account_id}】使用商品级别默认回复，item_id={item_id}")
                return {
                    "enabled": reply.enabled,
                    "reply_type": getattr(reply, "reply_type", "text") or "text",
                    "reply_content": reply.reply_content or "",
                    "reply_image": reply.reply_image or "",
                    "api_url": getattr(reply, "api_url", "") or "",
                    "api_timeout": getattr(reply, "api_timeout", 80) or 80,
                    "location_name": getattr(reply, "location_name", "") or "",
                    "location_longitude": getattr(reply, "location_longitude", "") or "",
                    "location_latitude": getattr(reply, "location_latitude", "") or "",
                    "location_title": getattr(reply, "location_title", "") or "",
                    "location_subtitle": getattr(reply, "location_subtitle", "") or "",
                    "reply_once": reply.reply_once,
                    "item_id": item_id,
                }
        
        # 2. 再查账号级别的默认回复
        stmt = select(DefaultReply).where(
            DefaultReply.account_id == account_id,
            DefaultReply.item_id.is_(None)
        )
        result = await session.execute(stmt)
        reply = result.scalars().first()
        if not reply:
            return None
        logger.info(f"【{account_id}】使用账号级别默认回复")
        return {
            "enabled": reply.enabled,
            "reply_type": getattr(reply, "reply_type", "text") or "text",
            "reply_content": reply.reply_content or "",
            "reply_image": reply.reply_image or "",
            "api_url": getattr(reply, "api_url", "") or "",
            "api_timeout": getattr(reply, "api_timeout", 80) or 80,
            "location_name": getattr(reply, "location_name", "") or "",
            "location_longitude": getattr(reply, "location_longitude", "") or "",
            "location_latitude": getattr(reply, "location_latitude", "") or "",
            "location_title": getattr(reply, "location_title", "") or "",
            "location_subtitle": getattr(reply, "location_subtitle", "") or "",
            "reply_once": reply.reply_once,
            "item_id": None,
        }
    
    async def _check_user_replied(self, session: AsyncSession, account_id: str, user_id: str, item_id: Optional[str] = None) -> bool:
        """检查是否已回复过该用户
        
        Args:
            session: 数据库会话
            account_id: 账号ID
            user_id: 用户ID(chat_id)
            item_id: 商品ID(可选)
        """
        if item_id:
            stmt = select(DefaultReplyRecord).where(
                DefaultReplyRecord.account_id == account_id,
                DefaultReplyRecord.item_id == item_id,
                DefaultReplyRecord.user_id == user_id,
            )
        else:
            stmt = select(DefaultReplyRecord).where(
                DefaultReplyRecord.account_id == account_id,
                DefaultReplyRecord.item_id.is_(None),
                DefaultReplyRecord.user_id == user_id,
            )
        result = await session.execute(stmt)
        return result.scalars().first() is not None
     
    async def _record_user_replied(self, session: AsyncSession, account_id: str, user_id: str, item_id: Optional[str] = None) -> None:
        """记录已回复用户
         
        Args:
            session: 数据库会话
            account_id: 账号ID
            user_id: 用户ID(chat_id)
            item_id: 商品ID(可选)
        """
        record = DefaultReplyRecord(account_id=account_id, item_id=item_id, user_id=user_id)
        session.add(record)
        await session.commit()

    async def get_ai_reply(
        self,
        session: AsyncSession,
        send_user_name: str,
        send_user_id: str,
        send_message: str,
        item_id: Optional[str],
        chat_id: str,
    ) -> Optional[str]:
        """获取AI回复
        
        Args:
            session: 数据库会话
            send_user_name: 发送者用户名
            send_user_id: 发送者用户ID
            send_message: 发送的消息内容
            item_id: 商品ID(可选)
            chat_id: 会话ID
            
        Returns:
            AI回复内容,None表示不使用AI回复
        """
        reply_trace = self._reply_trace_var.get()
        try:
            from app.services.xianyu.ai_reply_engine import get_ai_reply_engine

            # AI 灰度挡板：测试号互发期，真实客户一律不进 AI 主流程，走默认回复/模板。
            # 白名单测试号消息在 handle_chat_message 的 _is_managed_peer 分支已提前 return，
            # 不会走到这里；这里拦下的就是真实客户。
            if not self._auto_reply_peer_allowed(send_user_id):
                logger.debug(
                    f"【{self.cookie_id}】AI 灰度挡板：发件人 {send_user_id} 不在放行名单，"
                    f"跳过 AI 主流程，交给默认回复"
                )
                if reply_trace is not None:
                    reply_trace.setdefault("context_snapshot", {})["ai_gray_gate"] = "blocked_real_customer"
                return None

            account = await self._get_account(session)
            if not account:
                return None
            
            # 【新增】检查是否开启"已下单用户禁止AI回复"开关
            if account.ai_reply_block_ordered_users:
                # 检查该买家是否在订单表中有订单记录
                has_orders = await self._check_user_has_orders(session, send_user_id)
                if has_orders:
                    logger.info(f"【{self.cookie_id}】用户 {send_user_id} 已下单，跳过AI回复（ai_reply_block_ordered_users=True）")
                    if reply_trace is not None:
                        reply_trace.setdefault("context_snapshot", {})["ai_blocked_reason"] = "ordered_user"
                        reply_trace.setdefault("context_snapshot", {})["buyer_has_orders"] = True
                    return None  # 返回None，流程会自动进入默认回复判断
            
            ai_engine = get_ai_reply_engine()
            install_quote_guard_hook(ai_engine)
            if not await ai_engine.is_ai_enabled(self.cookie_id, session):
                logger.debug(f"【{self.cookie_id}】AI回复未启用")
                return None

            ai_settings = await ai_engine.get_ai_settings(self.cookie_id, session)
            # —— AI 介入深度：决定这条消息 AI 到底该不该开口 ——
            ai_chat_mode = str(ai_settings.get("ai_chat_mode") or "quote_guide").strip().lower()
            if ai_chat_mode not in ("off", "quote_only", "quote_guide", "full"):
                ai_chat_mode = "quote_guide"
            if ai_chat_mode == "off":
                logger.info(f"【{self.cookie_id}】AI 介入档位=关停，交给模板/关键词")
                if reply_trace is not None:
                    reply_trace.setdefault("context_snapshot", {})["ai_skipped"] = "chat_mode_off"
                return None
            if ai_chat_mode != "full":
                from app.services.xianyu.reply_policy import is_price_inquiry, is_buy_intent
                # 「那21号呢」这种接上一轮问价的短追问，本身没有问价词，
                # 但上一轮有槽位时也算有效问价，否则 AI 根本接不住多轮问价。
                _slot_followup = ai_engine.is_slot_followup(
                    self.cookie_id, chat_id, send_user_id, send_message
                )
                if not (
                    is_price_inquiry(send_message)
                    or is_buy_intent(send_message)
                    or _slot_followup
                    or ai_engine.detect_position_ask(send_message)
                ):
                    logger.info(
                        f"【{self.cookie_id}】AI 介入档位={ai_chat_mode}，非问价消息不接: {send_message[:24]}"
                    )
                    if reply_trace is not None:
                        reply_trace.setdefault("context_snapshot", {})["ai_skipped"] = "chat_mode_scope"
                    return None
            if reply_trace is not None:
                reply_trace.setdefault("context_snapshot", {})["ai_chat_mode"] = ai_chat_mode
            if ai_settings.get("manual_reply_ai_pause_enabled"):
                pause_minutes = int(ai_settings.get("manual_reply_ai_pause_minutes", 10) or 10)
                remaining = pause_manager.get_remaining_ai_pause_time(
                    self.cookie_id, send_user_id, item_id or ""
                )
                if remaining:
                    logger.info(
                        f"【{self.cookie_id}】买家 {send_user_id} 商品 {item_id} 正在人工回复 AI 暂停期，"
                        f"剩余 {remaining} 秒"
                    )
                    if reply_trace is not None:
                        await self._record_manual_reply_ai_paused_log(
                            reply_trace, remaining, pause_minutes
                        )
                        # 若未命中默认回复，最终日志已由上方的 AI 暂停记录覆盖，避免再写一条“未匹配规则”。
                        reply_trace["_manual_reply_ai_pause_log_recorded"] = True
                    return None
            ai_provider_name = ai_engine._get_api_provider_name(ai_settings)
            if reply_trace is not None:
                reply_trace["ai_model_name"] = ai_settings.get("model_name")
                reply_trace["ai_provider_name"] = ai_provider_name
            
            item_info = {}
            if item_id:
                stmt = select(XYCatalogItem).where(
                    XYCatalogItem.account_pk == account.id,
                    XYCatalogItem.item_id == item_id
                )
                result = await session.execute(stmt)
                item = result.scalars().first()
                
                if item:
                    price_str = item.price or "0"
                    try:
                        price_clean = ''.join(c for c in price_str if c.isdigit() or c == '.')
                        price = float(price_clean) if price_clean else 0
                    except Exception:
                        price = 0
                    
                    metadata = item.metadata_json or {}
                    desc = metadata.get("detail", "") or metadata.get("description", "") or ""
                    item_info = {
                        "title": item.title or "未知商品",
                        "price": price,
                        "desc": desc or "暂无商品描述",
                        "ai_prompt": item.ai_prompt or "",
                    }
                else:
                    logger.warning(f"【{self.cookie_id}】未找到商品信息: item_id={item_id}")
                    item_info = {
                        "title": "商品信息获取失败",
                        "price": 0,
                        "desc": "暂无商品描述",
                        "ai_prompt": "",
                    }
            else:
                item_info = {
                    "title": "未知商品",
                    "price": 0,
                    "desc": "暂无商品描述",
                    "ai_prompt": "",
                }

            if reply_trace is not None:
                reply_trace.setdefault("context_snapshot", {})["ai_item_info"] = item_info

            # —— 商品档案：第 3 层知识 + 代拍分流 ——
            from common.services.item_profile_service import (
                load_item_profile, render_item_knowledge, build_daipai_ticket,
            )
            from common.services.quote_route import (
                ROUTE_LEGACY, ROUTE_OWNED_ONLY, build_owned_ticket, resolve_quote_route,
            )
            item_profile = await load_item_profile(session, self.cookie_id, item_id or "")
            item_knowledge = render_item_knowledge(item_profile)
            daipai_ticket = build_daipai_ticket(item_profile, send_message) if item_profile else None
            if daipai_ticket is not None:
                logger.info(
                    f"【{self.cookie_id}】代拍商品走自带价目表（不查群）: {daipai_ticket.get('reply')}"
                )
                if reply_trace is not None:
                    reply_trace.setdefault("context_snapshot", {})["item_profile_daipai"] = daipai_ticket.get("reply")

            route_info = {
                "route": ROUTE_LEGACY, "template_id": "", "owned_tickets": [], "skip_owned": False,
            }
            if item_profile is not None and item_profile.business_type != "daipai":
                route_info = await resolve_quote_route(
                    item_profile, self.cookie_id, item_id or "", send_message
                )
                if reply_trace is not None:
                    reply_trace.setdefault("context_snapshot", {})["quote_route"] = {
                        "route": route_info["route"],
                        "template_id": route_info["template_id"],
                        "owned_hits": len(route_info["owned_tickets"]),
                    }

            # —— 票务报价注入 ——
            # 客户问价时，价格必须由票务系统算，AI 只负责说人话。
            # 代拍商品例外：价格来自档案价目表，不查票务系统。
            # 自有票命中例外：直接报 xy_owned_tickets.sale_price，不查群。
            # 优先复用同一条消息里票务桥已经查到的结果（避免重复请求），没有就现查。
            ticket_quote: Optional[Dict[str, Any]] = None
            try:
                from app.core.config import get_settings as _get_ws_settings
                if daipai_ticket is not None:
                    ticket_quote = daipai_ticket
                elif item_profile is not None and item_profile.business_type == "daipai":
                    # 代拍商品但价目表没命中：不查群、不编价，让 AI 反问清楚
                    ticket_quote = {"_no_source": True, "_from": "daipai_no_match"}
                    logger.info(f"【{self.cookie_id}】代拍价目表无对应项，AI 反问不编价")
                elif route_info["owned_tickets"]:
                    ticket_quote = build_owned_ticket(route_info["owned_tickets"], send_message)
                    if ticket_quote:
                        logger.info(
                            f"【{self.cookie_id}】AI 用自有票报价（{route_info['route']}）: "
                            f"{ticket_quote.get('reply')}"
                        )
                elif route_info["route"] == ROUTE_OWNED_ONLY:
                    ticket_quote = {"_no_source": True, "_from": "owned_only_no_match"}
                    logger.info(f"【{self.cookie_id}】仅自有票且没有命中，AI 禁止报价")
                elif _get_ws_settings().ticket_bridge_enabled:
                    async def _ask_for_route(q: str, **kw):
                        kw["template_id"] = route_info["template_id"]
                        kw["skip_owned"] = route_info["skip_owned"]
                        return await ask_ticket(q, **kw)

                    snapshot = {}
                    if reply_trace is not None:
                        snapshot = (reply_trace.get("context_snapshot") or {}).get("ticket_bridge") or {}
                    if snapshot.get("answer") or snapshot.get("raw_answer"):
                        ticket_quote = {
                            "reply": snapshot.get("raw_answer") or snapshot.get("answer"),
                            "answer": snapshot.get("answer"),
                            "level": snapshot.get("level"),
                            "quote": snapshot.get("quote"),
                            "quotes": snapshot.get("quotes"),
                            "knowledge": snapshot.get("knowledge"),
                            "where": snapshot.get("where"),
                            "matched_template": snapshot.get("matched_template"),
                            "_face_price_breakdown": bool(
                                snapshot.get("face_breakdown")
                            ),
                            "_face_prices": snapshot.get("face_prices") or {},
                            "_from": "bridge_cache",
                        }
                        # 复用桥结果时把报价事件一并带过来（幂等落库 / guard 回写）
                        if snapshot.get("quote_id"):
                            ticket_quote["quote_id"] = snapshot["quote_id"]
                            ticket_quote["event"] = snapshot.get("event")
                        logger.info(
                            f"【{self.cookie_id}】AI 复用票务桥报价: {ticket_quote.get('reply')}"
                        )
                    else:
                        hint = str(item_info.get("title") or "")
                        # 多轮槽位补全：客户追问「那21号呢」时，把上一轮说过的
                        # 票面/区域/日期补进问句再查价（价格仍只由票务返回）。
                        ask_question, _turn_slots = ai_engine.expand_ticket_question(
                            self.cookie_id, chat_id, send_user_id, send_message
                        )
                        ticket_quote = await _ask_for_route(
                            ask_question, quote_hint=hint, account_id=self.cookie_id
                        )
                        if ticket_quote:
                            ticket_quote["_from"] = "ai_prefetch"
                            if ask_question != send_message:
                                ticket_quote["_slot_query"] = ask_question
                            logger.info(
                                f"【{self.cookie_id}】AI 现查票务报价: level={ticket_quote.get('level')}, "
                                f"reply={str(ticket_quote.get('reply'))[:60]}"
                            )
                        else:
                            # 票务没查到：明确告诉 AI「没有价格来源」，禁止它自己编
                            ticket_quote = {"_no_source": True, "_from": "ai_prefetch"}
                            logger.info(f"【{self.cookie_id}】票务无匹配报价，AI 进入禁止报价模式")
                    # 桥阶段没拿到历史清单（例如会话刚恢复）时，AI 阶段再兜一次：
                    # 客户问「分别是多少钱」必须逐档查价，不能拿 maybe 让模型含糊。
                    if ticket_quote and not ticket_quote.get("_face_price_breakdown"):
                        try:
                            from app.services.xianyu.ai_reply_engine import (
                                detect_face_price_question,
                            )
                            if detect_face_price_question(send_message):
                                from common.models.ai_chat_message import AIChatMessage
                                async with async_session_maker() as hs:
                                    rows = (await hs.execute(
                                        select(AIChatMessage.role, AIChatMessage.content)
                                        .where(
                                            AIChatMessage.chat_id == chat_id,
                                            AIChatMessage.cookie_id == self.cookie_id,
                                        )
                                        .order_by(AIChatMessage.created_at.desc())
                                        .limit(12)
                                    )).all()
                                hist = [
                                    {"role": r[0], "content": r[1]}
                                    for r in reversed(rows)
                                ]
                                breakdown = await ai_engine.maybe_breakdown_face_prices(
                                    send_message, hist, ask_fn=_ask_for_route,
                                    baseline_quote=ticket_quote,
                                    hint=str(item_info.get("title") or ""),
                                    account_id=self.cookie_id, use_cache=False,
                                )
                                if breakdown:
                                    ticket_quote = breakdown
                        except Exception as _be:
                            logger.debug(
                                f"【{self.cookie_id}】AI 阶段逐档报价跳过，沿用原报价: {_be}"
                            )
                    if reply_trace is not None:
                        reply_trace.setdefault("context_snapshot", {})["ai_ticket_quote"] = {
                            "source": ticket_quote.get("_from"),
                            "level": ticket_quote.get("level"),
                            "reply": ticket_quote.get("reply"),
                            "no_source": bool(ticket_quote.get("_no_source")),
                            "slot_query": ticket_quote.get("_slot_query") or "",
                        }
            except Exception as e:
                logger.warning(f"【{self.cookie_id}】AI 取票务报价失败（AI 将禁止报价）: {e}")
                ticket_quote = {"_no_source": True, "_from": "error"}

            # AI 主流程可能现查报价（桥未命中时），这里补一次幂等落库
            _ai_quote_id, _ = self._quote_event_of(ticket_quote)
            if _ai_quote_id:
                await self._record_quote_event_for_turn(
                    ticket_quote, chat_id, reply_text="",
                    ai_model=str(ai_settings.get("model_name") or ""), ai_used=True,
                )
            _guard_token = bind_quote_guard(_ai_quote_id) if _ai_quote_id else None
            try:
                reply = await ai_engine.generate_reply(
                    message=send_message,
                    item_info=item_info,
                    chat_id=chat_id,
                    cookie_id=self.cookie_id,
                    user_id=send_user_id,
                    item_id=item_id or "",
                    db_session=session,
                    skip_wait=True,
                    ticket_quote=ticket_quote,
                    chat_mode=ai_chat_mode,
                    item_knowledge=item_knowledge,
                )
            finally:
                if _guard_token is not None:
                    await self._flush_quote_guard()
                    unbind_quote_guard(_guard_token)

            if reply:
                logger.info(f"【{self.cookie_id}】AI回复生成成功: {reply[:50]}...")
                if _ai_quote_id:
                    try:
                        await update_quote_event_fields(
                            _ai_quote_id,
                            ai_model=str(ai_settings.get("model_name") or ""),
                            ai_used=True,
                            reply_text=reply,
                        )
                    except Exception as _ue:
                        logger.warning(f"【{self.cookie_id}】报价事件 AI 主流程回写失败: {_ue}")
                if reply_trace is not None:
                    reply_trace["reply_strategy"] = "ai"
                    reply_trace["matched_rule_type"] = "ai"
                    reply_trace["reply_mode"] = "text"
                    reply_trace["reply_text"] = reply
                    reply_trace["reply_segments"] = self._build_text_reply_segments(reply)
                return reply

            logger.debug(f"【{self.cookie_id}】AI回复生成失败或返回空")
            return None
            
        except Exception as e:
            logger.error(f"【{self.cookie_id}】获取AI回复失败: {e}")
            return None

    async def _pause_ai_reply_after_manual_message(
        self, chat_id: str, item_id: str, log_payload: Dict[str, Any]
    ) -> bool:
        """人工回复后，按账号、买家和商品维度暂停 AI 回复。

        暂停上下文优先取内存中最近一次买家消息；内存缺失（服务重启、卖家主动
        发起会话等）时，从自动回复日志表按会话反查最近一条真实买家消息兜底。

        Args:
            chat_id: 会话ID
            item_id: 本次人工消息携带的商品ID（可能为空）
            log_payload: 当前消息日志载体，用于写入暂停上下文快照
        Returns:
            True 表示已成功设置 AI 暂停；False 表示未开启开关或无法定位买家上下文，
            此时调用方应回退到原有的整会话暂停逻辑。
        """
        try:
            from app.services.xianyu.ai_reply_engine import get_ai_reply_engine

            async with async_session_maker() as session:
                settings = await get_ai_reply_engine().get_ai_settings(
                    self.cookie_id, session
                )

            if not settings.get("manual_reply_ai_pause_enabled"):
                return False

            pause_minutes = int(settings.get("manual_reply_ai_pause_minutes", 10) or 10)
            # 1. 优先使用内存中最近一次买家消息上下文
            paused_context = pause_manager.pause_ai_reply_for_manual_message(
                chat_id, self.cookie_id, item_id, pause_minutes
            )
            # 2. 内存未命中时，从日志表反查最近一条买家消息兜底
            if not paused_context:
                fallback = await self._lookup_buyer_context_from_db(chat_id, item_id)
                if fallback:
                    buyer_id, fallback_item_id = fallback
                    paused_context = pause_manager.pause_ai_reply(
                        self.cookie_id, buyer_id, fallback_item_id, pause_minutes
                    )

            if not paused_context:
                logger.info(
                    f"【{self.cookie_id}】人工回复 AI 暂停未生效：会话 {chat_id} 无可用买家上下文，"
                    f"回退为整会话暂停"
                )
                return False

            buyer_id, paused_item_id = paused_context
            log_payload.setdefault("context_snapshot", {}).update({
                "manual_reply_ai_pause_minutes": pause_minutes,
                "manual_reply_ai_pause_buyer_id": buyer_id,
                "manual_reply_ai_pause_item_id": paused_item_id,
            })
            return True
        except Exception as e:
            logger.warning(f"【{self.cookie_id}】设置人工回复 AI 暂停失败: {e}")
            return False

    async def _lookup_buyer_context_from_db(
        self, chat_id: str
    ) -> tuple[str, str]:
        """从自动回复日志表兜底反查会话最近一次的真实买家上下文。

        用于内存上下文缺失（服务重启、卖家主动发起会话等）时，
        仍能按买家+商品维度精确暂停 AI。

        Args:
            chat_id: 会话ID
        Returns:
            (buyer_id, item_id)；查不到时返回 ("", "")
        """
        normalized_chat_id = str(chat_id or "").strip()
        if not normalized_chat_id:
            return "", ""
        try:
            myid = getattr(self.xianyu_instance, "myid", self.cookie_id)
            async with async_session_maker() as session:
                # 取该账号该会话中，最近一条由买家（非卖家自己）发来的消息
                stmt = (
                    select(
                        XYAutoReplyMessageLog.sender_user_id,
                        XYAutoReplyMessageLog.item_id,
                    )
                    .where(
                        XYAutoReplyMessageLog.account_id == self.cookie_id,
                        XYAutoReplyMessageLog.chat_id == normalized_chat_id,
                        XYAutoReplyMessageLog.sender_user_id != myid,
                    )
                    .order_by(XYAutoReplyMessageLog.created_at.desc())
                    .limit(1)
                )
                result = await session.execute(stmt)
                row = result.first()
            if not row:
                return "", ""
            buyer_id = str(row[0] or "").strip()
            item_id = str(row[1] or "").strip()
            return buyer_id, item_id
        except Exception as e:
            logger.warning(f"【{self.cookie_id}】从数据库反查买家上下文失败: {e}")
            return "", ""

    async def _check_user_has_orders(self, session: AsyncSession, buyer_user_id: str) -> bool:
        """检查指定买家在当前账号下是否有订单记录
        
        Args:
            session: 数据库会话
            buyer_user_id: 买家用户ID
            
        Returns:
            True表示有订单，False表示无订单
        """
        try:
            # 防御性检查：买家ID为空时直接返回False
            if not buyer_user_id or not buyer_user_id.strip():
                logger.info(f"【{self.cookie_id}】买家ID为空，跳过订单检查")
                return False
            
            # 检查订单表中是否存在该买家的订单记录
            # 使用 account_id 字段匹配卖家账号（对应订单表的 seller_account_id）
            # 注意：account_id 和 buyer_id 都可能为 None，需要显式排除
            stmt = select(exists().where(
                XYOrder.account_id == self.cookie_id,
                XYOrder.buyer_id == buyer_user_id,
                XYOrder.account_id.isnot(None),  # 显式排除 account_id 为空的记录
                XYOrder.buyer_id.isnot(None),    # 显式排除 buyer_id 为空的记录
            ))
            result = await session.execute(stmt)
            has_orders = result.scalar()
            
            logger.info(f"【{self.cookie_id}】检查买家 {buyer_user_id} 订单记录: {has_orders}")
            return bool(has_orders)
            
        except Exception as e:
            logger.error(f"【{self.cookie_id}】检查买家订单记录失败: {e}")
            logger.error(traceback.format_exc())
            # 出错时返回False，不影响正常流程
            return False
