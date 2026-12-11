"""商品档案：给 AI 看的商品事实与代拍价目表。

与 xy_catalog_items 解耦：商品数据从闲鱼抓取会被覆盖，档案是本系统自己维护的，
不会被同步任务改写。

**一份档案可关联多个 (账号, 商品)**：targets 是唯一真相源，存
[{"account_id": "...", "item_id": "..."}, ...]。account_id/item_id 保留为
targets[0] 的镜像，用于兼容旧查询与展示。比如「汪苏泷代拍」填一份价目表，
勾选两个账号上的两个商品即可，两处报价完全一致。

分纸质票/代拍两类：
- 纸质票：绑定票务模板，价格走微信群实时行情（现有 /api/ask 链路）。
- 代拍：不查群，价格来自 price_table（按票面 × 开票批次 × 座位类型的价目表）。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Index, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from common.db.base_class import Base

# 业务类型
TYPE_PAPER = "paper"
TYPE_DAIPAI = "daipai"


class ItemProfile(Base):
    """商品档案表"""

    __tablename__ = "xy_item_profiles"
    __table_args__ = (
        Index("idx_item_profile_owner", "owner_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True, comment="主键ID")
    owner_id: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, index=True, comment="归属用户ID")
    # 档案名称（如「汪苏泷代拍」），一份档案可勾选多个商品共用
    name: Mapped[str] = mapped_column(String(120), default="", comment="档案名称")
    # 关联的多商品清单：唯一真相源 [{account_id, item_id}, ...]
    targets: Mapped[list | None] = mapped_column(JSON, comment="关联的账号商品列表")
    # 下面两列是 targets[0] 的镜像，保留兼容旧查询/展示
    account_id: Mapped[str] = mapped_column(String(80), nullable=False, default="", comment="首个关联商品账号ID")
    item_id: Mapped[str] = mapped_column(String(80), nullable=False, default="", comment="首个关联商品ID")

    business_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default=TYPE_PAPER, comment="业务类型：paper纸质票/daipai代拍"
    )

    # 纸质票：绑定票务模板ID；为空则回退标题关键词猜。代拍类型不需要。
    template_id: Mapped[str] = mapped_column(String(80), default="", comment="兼容旧字段：绑定的票务模板ID")
    # 报价路由：ticket_template_id 是新真相源（显式绑定模板，不再靠标题猜），
    # template_id 保留给旧数据/旧客户端兜底。owned_only 不绑模板、不查群。
    ticket_template_id: Mapped[str] = mapped_column(
        String(64), default="", comment="显式绑定的票务模板ID"
    )
    quote_route: Mapped[str] = mapped_column(
        String(20), default="auto", comment="报价路由：auto/group_only/owned_only"
    )
    # 可卖的自有票ID列表（勾选）。自有票是公共池、不绑账号，
    # 「哪个商品能卖哪几张」只记在档案这一侧，避免一张票一张票绑账号。
    owned_ticket_ids: Mapped[list | None] = mapped_column(JSON, comment="可卖的自有票ID列表")

    # 通用事实（给 AI 的「是什么」）
    artist: Mapped[str] = mapped_column(String(120), default="", comment="艺人/演出名")
    venue: Mapped[str] = mapped_column(String(160), default="", comment="场馆")
    show_dates: Mapped[list | None] = mapped_column(JSON, comment="演出日期列表")
    # 演出场次清单（代拍用）：[{name, aliases, dates}]，如「跨年场 / 普通场」。
    # 与开票批次 round（一开/二开/三开）是两个正交维度，别混用。
    show_sessions: Mapped[list | None] = mapped_column(
        JSON, comment="演出场次清单 [{name,aliases,dates}]（代拍分场次定价）"
    )
    face_values: Mapped[list | None] = mapped_column(JSON, comment="票面清单（含 VIP/SVIP 票档）")
    seat_notes: Mapped[str] = mapped_column(Text, default="", comment="单机/连座/三连/四连等基础解释")
    area_notes: Mapped[str] = mapped_column(Text, default="", comment="区域/座次说明")
    extra_notes: Mapped[str] = mapped_column(Text, default="", comment="其它补充事实")

    # 代拍价目表：[{face, round, seat_type, min, max}]
    price_table: Mapped[list | None] = mapped_column(JSON, comment="代拍价目表")
    # 代拍规则答案：退票规则/成功率/报价性质口径
    rule_answers: Mapped[dict | None] = mapped_column(JSON, comment="代拍规则答案")

    enabled: Mapped[bool] = mapped_column(default=True, comment="是否启用")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.now, comment="创建时间")
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=datetime.now, onupdate=datetime.now, comment="更新时间"
    )
