"""大额/多张回复的发前人工确认队列表（幂等建表）。

开关默认关闭；只有老板在 AI 总控打开并设了阈值，命中阈值的自动回复
才会进这张表，等人在后台点「发送」或「放弃」。
"""
from __future__ import annotations

from datetime import datetime

from loguru import logger
from sqlalchemy import text

XY_AI_PENDING_CONFIRM_DDL = {
    "xy_ai_pending_confirm": """
        CREATE TABLE IF NOT EXISTS xy_ai_pending_confirm (
            id BIGINT PRIMARY KEY AUTO_INCREMENT,
            account_id VARCHAR(80) NOT NULL,
            chat_id VARCHAR(80) NOT NULL,
            to_user_id VARCHAR(80) NOT NULL DEFAULT '',
            item_id VARCHAR(80) NOT NULL DEFAULT '',
            reply_text TEXT NOT NULL,
            hit_rule VARCHAR(40) NOT NULL DEFAULT '',
            status VARCHAR(20) NOT NULL DEFAULT 'pending',
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            handled_at DATETIME NULL,
            KEY idx_pending_confirm_status (status, created_at),
            KEY idx_pending_confirm_account (account_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
}


async def ensure_pending_confirm_schema(conn, current_time: datetime | None = None) -> None:
    for table_name, ddl in XY_AI_PENDING_CONFIRM_DDL.items():
        await conn.execute(text(ddl))
        logger.info("发前确认队列表就绪: {}", table_name)
