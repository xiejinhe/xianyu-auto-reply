"""自有票库存：老板手上的现货，优先于微信群行情报给客户。

数据主库在闲鱼（本系统），与微信数据解耦：即便不接票务/微信行情，
卖票、库存管理、卖出自动扣减照常可用。问价时把库存带给票务算价。
"""
from __future__ import annotations

from sqlalchemy import BigInteger, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from common.db.base_class import Base, TimestampMixin


class OwnedTicket(TimestampMixin, Base):
    """自有票（库存）

    **公共池语义**：库存不属于某个闲鱼账号。多个账号只卖这几张票时，
    只需在「商品档案」里勾选，不需要一张票一张票地绑账号。
    account_id 留空 = 公共池（老数据仍可按账号区分，只做展示/兼容，不参与匹配）。
    """

    __tablename__ = "xy_owned_tickets"
    __table_args__ = (
        Index("idx_owned_ticket_account", "account_id"),
        Index("idx_owned_ticket_item", "item_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True, comment="主键ID")
    account_id: Mapped[str] = mapped_column(
        String(80), nullable=True, default="", comment="所属闲鱼账号ID（空=公共池，所有账号可用）"
    )
    owner_id: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, comment="归属用户ID")

    template_name: Mapped[str] = mapped_column(
        String(120), nullable=False, default="", comment="备注名（选填，如 容祖儿；不再参与匹配）"
    )
    day: Mapped[str] = mapped_column(String(40), default="", comment="演出日期（如 20号 / 11.28）")
    day_num: Mapped[int] = mapped_column(Integer, default=0, comment="日期数字（20）")
    tier: Mapped[str] = mapped_column(String(80), default="", comment="票档（如 980票面 / VIP）")
    face_value: Mapped[int] = mapped_column(Integer, default=0, comment="票面值（数字）")
    section: Mapped[str] = mapped_column(String(80), default="", comment="区域（如 内场 / 3区）")
    row: Mapped[str] = mapped_column(String(80), default="", comment="排位（如 3排 / 前5排）")
    seat_no: Mapped[str] = mapped_column(String(80), default="", comment="座位号（如 88 / A排12座）")

    cost_price: Mapped[int] = mapped_column(Integer, default=0, comment="拿货价")
    sale_price: Mapped[int] = mapped_column(Integer, default=0, comment="对客售价（优先报这个价）")
    qty: Mapped[int] = mapped_column(Integer, default=1, comment="库存张数")
    status: Mapped[str] = mapped_column(String(20), default="available", comment="状态：available/sold")
    item_id: Mapped[str] = mapped_column(String(80), default="", comment="关联闲鱼商品ID（卖出匹配用）")
    note: Mapped[str] = mapped_column(String(255), default="", comment="备注")
