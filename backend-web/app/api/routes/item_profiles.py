"""商品档案 API：给 AI 看的商品事实与代拍价目表。

档案与抓取的商品数据解耦。一份档案可关联多个 (账号, 商品)，targets 是真相源；
account_id/item_id 保留为 targets[0] 镜像以兼容旧查询。
两类商品：paper（纸质票，查群）/ daipai（代拍，自带价目表）。

权限：系统设置 item_profile.editable_users 是允许编辑的用户ID列表（JSON数组）；
留空 = 所有登录用户可改（当前单人使用），未来开子系统勾选用户即可收紧。
"""
from __future__ import annotations

import csv
import io
import json
from typing import Any, Optional

from fastapi import APIRouter, Depends, UploadFile, File
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user, get_db_session
from common.models import ItemProfile, SystemSetting, User, XYAccount
from common.schemas.common import ApiResponse
from common.services.date_ranges import normalize_show_dates
from common.services.item_profile_service import (
    normalize_face_values, normalize_sessions, normalize_targets,
)
from common.services.quote_route import (
    FIELD_LEGACY_TEMPLATE_ID,
    FIELD_OWNED_TICKET_IDS,
    FIELD_QUOTE_ROUTE,
    FIELD_TICKET_TEMPLATE_ID,
    normalize_quote_route,
)
from common.utils.auth_scope import resolve_owner_scope

router = APIRouter(prefix="/item-profiles")

EDIT_USERS_KEY = "item_profile.editable_users"

# 一行价目表的身份键：同一场次+区域+票面+批次+座位只保留一条（后导入的覆盖价格）
_PRICE_ROW_KEYS = ("session", "area", "face", "round", "seat_type")


def _merge_price_rows(old: Any, incoming: list) -> list:
    """把新导入的价目表行合并进旧表，按身份键去重覆盖，不整表清空。"""
    out: list = []
    index: dict[tuple, int] = {}
    for row in list(old or []) + list(incoming or []):
        if not isinstance(row, dict):
            continue
        key = tuple(str(row.get(k) or "").strip() for k in _PRICE_ROW_KEYS)
        if key in index:
            out[index[key]] = row
        else:
            index[key] = len(out)
            out.append(row)
    return out


def _int_list(value: Any) -> list:
    """把勾选的自有票ID规整为正整数列表（去重、丢弃非法值）。"""
    raw = value
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            raw = [x for x in raw.replace("，", ",").split(",")]
    if not isinstance(raw, list):
        return []
    out = []
    for x in raw:
        try:
            n = int(str(x).strip())
        except (TypeError, ValueError):
            continue
        if n > 0 and n not in out:
            out.append(n)
    return out


def _json_list(value: Any) -> list:
    if isinstance(value, list):
        return value
    if not value:
        return []
    try:
        data = json.loads(str(value))
        return data if isinstance(data, list) else []
    except Exception:
        return []


async def _may_edit(db: AsyncSession, user: User) -> bool:
    """名单为空=所有人可改；否则只有名单内用户（管理员始终可改）。"""
    row = (await db.execute(select(SystemSetting).where(SystemSetting.key == EDIT_USERS_KEY))).scalar_one_or_none()
    allowed = _json_list(row.value if row else "[]")
    if not allowed:
        return True
    if user.id in [int(x) for x in allowed if str(x).isdigit()]:
        return True
    from common.models import UserRole
    return user.role == UserRole.ADMIN


def _data(p: ItemProfile) -> dict:
    targets = normalize_targets(p.targets, p.account_id, p.item_id)
    return {
        "id": p.id,
        "owner_id": p.owner_id,
        "name": p.name or "",
        "targets": targets,
        "account_id": p.account_id,
        "item_id": p.item_id,
        "business_type": p.business_type or "paper",
        "template_id": p.template_id or "",
        FIELD_TICKET_TEMPLATE_ID: getattr(p, FIELD_TICKET_TEMPLATE_ID, "") or "",
        FIELD_QUOTE_ROUTE: normalize_quote_route(getattr(p, FIELD_QUOTE_ROUTE, "auto")),
        FIELD_OWNED_TICKET_IDS: _int_list(getattr(p, FIELD_OWNED_TICKET_IDS, None)),
        "artist": p.artist or "",
        "venue": p.venue or "",
        "show_dates": normalize_show_dates(p.show_dates),
        "show_sessions": normalize_sessions(getattr(p, "show_sessions", None)),
        "face_values": normalize_face_values(p.face_values),
        "seat_notes": p.seat_notes or "",
        "area_notes": p.area_notes or "",
        "extra_notes": p.extra_notes or "",
        "price_table": _json_list(p.price_table),
        "rule_answers": p.rule_answers or {},
        "enabled": bool(p.enabled),
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "updated_at": p.updated_at.isoformat() if p.updated_at else None,
    }


class ParseTitleRequest(BaseModel):
    title: str
    online: bool = True   # 是否查大麦公开搜索补场馆


@router.post("/parse-title")
async def parse_title(body: ParseTitleRequest, current_user: User = Depends(get_current_active_user)):
    """从商品标题解析艺人 / 城市 / 演出日期 / 场馆，供配置页一键带入。
    不写库，只返回建议值；用户可手动改。联网失败也不影响本地解析结果。"""
    from common.services.show_info_parser import parse_show_info
    if not body.title.strip():
        return ApiResponse(success=False, message="标题为空")
    info = await parse_show_info(body.title.strip(), online=body.online)
    return ApiResponse(success=True, data=info)


class ProfileRequest(BaseModel):
    id: Optional[int] = None
    name: str = ""
    # 一份档案关联多个商品；旧客户端只传 account_id/item_id 也能用
    targets: list = []
    account_id: str = ""
    item_id: str = ""
    business_type: str = Field("paper", description="paper纸质票/daipai代拍")
    template_id: str = ""
    ticket_template_id: str = ""
    quote_route: str = Field("auto", description="auto/group_only/owned_only")
    # 可卖的自有票（公共池勾选）；留空数组 = 没勾过，按老逻辑用 item_id 匹配
    owned_ticket_ids: list = []
    artist: str = ""
    venue: str = ""
    show_dates: list | str = []   # 兼容整串粘贴与数组两种入参
    show_sessions: list = []      # 演出场次：[{name, aliases, dates}]
    face_values: list = []
    seat_notes: str = ""
    area_notes: str = ""
    extra_notes: str = ""
    price_table: list = []
    rule_answers: dict = {}
    enabled: bool = True


class PermissionPayload(BaseModel):
    user_ids: list = []


def _normalize_payload(payload: ProfileRequest) -> dict:
    bt = str(payload.business_type).strip().lower()
    if bt not in ("paper", "daipai"):
        bt = "paper"
    data = payload.model_dump()
    data["business_type"] = bt
    # 报价路由：新字段是真相源，老 template_id 继续镜像写一份给旧客户端/旧链路兜底
    data[FIELD_QUOTE_ROUTE] = normalize_quote_route(data.get(FIELD_QUOTE_ROUTE))
    data[FIELD_OWNED_TICKET_IDS] = _int_list(data.get(FIELD_OWNED_TICKET_IDS))
    tid = str(data.get(FIELD_TICKET_TEMPLATE_ID) or "").strip()[:64]
    if not tid:
        tid = str(data.get(FIELD_LEGACY_TEMPLATE_ID) or "").strip()[:64]
    data[FIELD_TICKET_TEMPLATE_ID] = tid
    data[FIELD_LEGACY_TEMPLATE_ID] = tid
    # 多商品关联：targets 是真相源，镜像列取第一个，兼容旧查询
    targets = normalize_targets(data.get("targets"), data.get("account_id", ""), data.get("item_id", ""))
    if not targets:
        raise ValueError("请至少勾选一个商品")
    data["targets"] = targets
    data["account_id"] = targets[0]["account_id"]
    data["item_id"] = targets[0]["item_id"]
    data["name"] = str(data.get("name") or "").strip() or str(data.get("artist") or "").strip()
    # 演出日期：整串粘贴（12-18~21、23~26…）在这里展开成逐日 key；
    # 老数据/老客户端传来的数组走同一个兼容层，解析不出来时原样保留不炸。
    data["show_dates"] = normalize_show_dates(data.get("show_dates"))
    # 演出场次：名称/别名/日期资料库，客户口语靠它翻译成场次名
    data["show_sessions"] = normalize_sessions(data.get("show_sessions"))
    # 票面仍按「12/20,12/24」这类逗号串切（票面不是日期，不展开）
    val = data.get("face_values")
    if isinstance(val, str):
        data["face_values"] = [x.strip() for x in val.replace("，", ",").split(",") if x.strip()]
    # 票面清单：资料库语义，标注每个票面属于内场还是看台
    data["face_values"] = normalize_face_values(data.get("face_values"))
    # 代拍价目表：确保数值字段是数字、范围合法（min<=max）
    # area 是主定价维度（内场/看台/SVIP…），face 是少数按票面定价时的辅助维度，两者都可留空
    table = []
    for row in data.get("price_table") or []:
        if not isinstance(row, dict):
            continue
        try:
            mn = int(float(row.get("min") or 0))
            mx = int(float(row.get("max") or mn))
        except (TypeError, ValueError):
            continue
        if mx < mn:
            mn, mx = mx, mn
        table.append({
            "session": str(row.get("session") or "").strip(),
            "area": str(row.get("area") or "").strip(),
            "face": str(row.get("face") or "").strip(),
            "round": str(row.get("round") or "").strip(),
            "seat_type": str(row.get("seat_type") or "").strip(),
            "min": mn,
            "max": mx,
        })
    data["price_table"] = table
    return data


@router.get("")
async def list_profiles(
    account_id: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    """档案列表，可按账号过滤（多商品档案命中任一 target 即算）。"""
    q = select(ItemProfile).order_by(ItemProfile.id.desc())
    rows = (await db.execute(q)).scalars().all()
    out = []
    for p in rows:
        if account_id and not any(
            t["account_id"] == account_id
            for t in normalize_targets(p.targets, p.account_id, p.item_id)
        ):
            continue
        out.append(_data(p))
    return ApiResponse(success=True, data=out)


@router.get("/permission")
async def get_permission(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    """查询编辑权限名单 + 全部用户，供管理页面勾选。"""
    row = (await db.execute(select(SystemSetting).where(SystemSetting.key == EDIT_USERS_KEY))).scalar_one_or_none()
    allowed = _json_list(row.value if row else "[]")
    users = (await db.execute(select(User).order_by(User.id))).scalars().all()
    return ApiResponse(success=True, data={
        "editable_user_ids": [int(x) for x in allowed if str(x).isdigit()],
        "can_edit": await _may_edit(db, current_user),
        "users": [{"id": u.id, "username": u.username, "role": str(u.role)} for u in users],
    })


@router.put("/permission")
async def set_permission(
    payload: PermissionPayload,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    """设置编辑名单（仅管理员）。"""
    from common.models import UserRole
    if current_user.role != UserRole.ADMIN:
        return ApiResponse(success=False, message="只有管理员能改权限名单")
    ids = [int(x) for x in payload.user_ids if str(x).isdigit()]
    row = (await db.execute(select(SystemSetting).where(SystemSetting.key == EDIT_USERS_KEY))).scalar_one_or_none()
    if row:
        row.value = json.dumps(ids)
    else:
        db.add(SystemSetting(key=EDIT_USERS_KEY, value=json.dumps(ids), description="商品档案编辑用户ID列表"))
    await db.commit()
    return ApiResponse(success=True, message="权限名单已保存")


@router.get("/options")
async def item_options(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    """给配置页用：在售商品选项 + 已建档案绑定的下架商品（仅展示原名，不可新选）。"""
    from common.models import XYCatalogItem
    owner_id, _ = resolve_owner_scope(current_user)

    # 先在 SQL 层排除下架商品，避免 limit(500) 后又被 Python 过滤导致列表不足。
    online_stmt = (
        select(XYCatalogItem, XYAccount)
        .join(XYAccount, XYCatalogItem.account_pk == XYAccount.id)
        .where(XYCatalogItem.is_offline == False)  # noqa: E712 - 明确过滤在售商品
        .order_by(XYCatalogItem.id.desc())
        .limit(500)
    )
    if owner_id is not None:
        online_stmt = online_stmt.where(XYCatalogItem.owner_id == owner_id)
    online_rows = (await db.execute(online_stmt)).all()

    profile_stmt = select(ItemProfile)
    if owner_id is not None:
        profile_stmt = profile_stmt.where(ItemProfile.owner_id == owner_id)
    profiles = (await db.execute(profile_stmt)).scalars().all()
    pmap: dict[tuple[str, str], ItemProfile] = {}
    for p in profiles:
        for t in normalize_targets(p.targets, p.account_id, p.item_id):
            pmap[(t["account_id"], t["item_id"])] = p

    # 已绑定档案的下架商品额外补回，保证编辑档案时仍能看到原商品名。
    bound_item_ids = {item_id for _, item_id in pmap}
    offline_rows = []
    if bound_item_ids:
        offline_stmt = (
            select(XYCatalogItem, XYAccount)
            .join(XYAccount, XYCatalogItem.account_pk == XYAccount.id)
            .where(
                XYCatalogItem.is_offline == True,  # noqa: E712 - 只补已绑定的下架商品
                XYCatalogItem.item_id.in_(list(bound_item_ids)),
            )
            .order_by(XYCatalogItem.id.desc())
        )
        if owner_id is not None:
            offline_stmt = offline_stmt.where(XYCatalogItem.owner_id == owner_id)
        offline_rows = (await db.execute(offline_stmt)).all()

    # 去重后统一按商品主键倒序（与原接口顺序一致）。
    rows_by_id = {item.id: (item, acc) for item, acc in [*online_rows, *offline_rows]}
    rows = sorted(rows_by_id.values(), key=lambda pair: pair[0].id, reverse=True)

    out = []
    for item, acc in rows:
        prof = pmap.get((acc.account_id, item.item_id))
        out.append({
            "account_id": acc.account_id,
            "item_id": item.item_id,
            "title": item.title or "",
            "account_name": acc.display_name or acc.remark or acc.account_id,
            "offline": bool(item.is_offline),
            "profile": _data(prof) if prof else None,
        })
    return ApiResponse(success=True, data=out)


@router.get("/templates")
async def template_options(
    current_user: User = Depends(get_current_active_user),
):
    """从票务系统拉模板列表，供纸质票绑定。"""
    import httpx
    from app.core.config import get_settings as get_ws_settings
    url = get_ws_settings().ticket_bridge_url.rstrip("/") + "/api/templates"
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(url)
            data = resp.json()
        templates = data.get("templates") if isinstance(data, dict) else data
        if not isinstance(templates, list):
            templates = []
        return ApiResponse(success=True, data=[
            {"id": str(t.get("_id") or t.get("id") or ""), "name": t.get("name") or ""}
            for t in templates if isinstance(t, dict)
        ])
    except Exception as e:
        return ApiResponse(success=False, message=f"拉取票务模板失败：{e}")


def _find_by_target(rows: list[ItemProfile], account_id: str, item_id: str) -> Optional[ItemProfile]:
    for p in rows:
        for t in normalize_targets(p.targets, p.account_id, p.item_id):
            if t["account_id"] == account_id and t["item_id"] == item_id:
                return p
    return None


@router.get("/by-id/{profile_id}")
async def get_profile_by_id(
    profile_id: int,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    p = (await db.execute(select(ItemProfile).where(ItemProfile.id == profile_id))).scalars().first()
    return ApiResponse(success=True, data=_data(p) if p else None)


@router.delete("/by-id/{profile_id}")
async def delete_profile_by_id(
    profile_id: int,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    if not await _may_edit(db, current_user):
        return ApiResponse(success=False, message="你没有编辑商品档案的权限")
    p = (await db.execute(select(ItemProfile).where(ItemProfile.id == profile_id))).scalars().first()
    if p:
        await db.delete(p)
        await db.commit()
    return ApiResponse(success=True, message="已删除")


@router.get("/{account_id}/{item_id}")
async def get_profile(
    account_id: str,
    item_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    rows = (await db.execute(select(ItemProfile))).scalars().all()
    p = _find_by_target(rows, account_id, item_id)
    return ApiResponse(success=True, data=_data(p) if p else None)


@router.put("")
async def save_profile(
    payload: ProfileRequest,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    if not await _may_edit(db, current_user):
        return ApiResponse(success=False, message="你没有编辑商品档案的权限")
    try:
        data = _normalize_payload(payload)
    except ValueError as e:
        return ApiResponse(success=False, message=str(e))

    rows = (await db.execute(select(ItemProfile))).scalars().all()
    # 冲突检测：一个商品只能属于一份档案
    wanted = {(t["account_id"], t["item_id"]) for t in data["targets"]}
    for p in rows:
        if payload.id and p.id == payload.id:
            continue
        for t in normalize_targets(p.targets, p.account_id, p.item_id):
            key = (t["account_id"], t["item_id"])
            if key in wanted:
                label = (t["account_id"], t["item_id"])
                return ApiResponse(
                    success=False,
                    message=f"商品 {label[1]}（账号 {label[0]}）已属于档案「{p.name or p.id}」，请先修改那份档案",
                )

    profile_id = int(payload.id) if payload.id else None
    p = next((x for x in rows if x.id == profile_id), None) if profile_id else None
    data.pop("id", None)
    if p:
        for key, value in data.items():
            if key == "owner_id":
                continue
            setattr(p, key, value)
    else:
        p = ItemProfile(owner_id=current_user.id, **data)
        db.add(p)
    await db.commit()
    await db.refresh(p)
    return ApiResponse(
        success=True,
        message=f"商品档案已保存（关联 {len(data['targets'])} 个商品）",
        data=_data(p),
    )


@router.delete("/{account_id}/{item_id}")
async def delete_profile(
    account_id: str,
    item_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    if not await _may_edit(db, current_user):
        return ApiResponse(success=False, message="你没有编辑商品档案的权限")
    rows = (await db.execute(select(ItemProfile))).scalars().all()
    p = _find_by_target(rows, account_id, item_id)
    if p:
        await db.delete(p)
        await db.commit()
    return ApiResponse(success=True, message="已删除")


@router.get("/csv-template")
async def csv_template():
    """下载代拍价目表导入模板。

    area 是主定价维度（内场/看台），face 只有少数按票面定价的演出才填。
    """
    content = (
        "account_id,item_id,session,area,face,round,seat_type,min,max\n"
        "2207900297890,1104839433994,普通场,内场,,一开,单机,150,200\n"
        "2207900297890,1104839433994,普通场,看台,,一开,单机,80,120\n"
        "2207900297890,1104839433994,跨年场,内场,,一开,单机,400,600\n"
        "2207900297890,1104839433994,跨年场,看台,,一开,单机,300,400\n"
        "2207900297890,1104839433994,,,980,一开,三连,300,400\n"
    )
    return PlainTextResponse(
        content="\ufeff" + content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="item_profile_template.csv"'},
    )


@router.post("/batch-csv")
async def batch_import_csv(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    """批量导入代拍价目表。

    CSV 列：account_id,item_id,session,area,face,round,seat_type,min,max
    （session=演出场次，可留空；老模板无此列也能导入）
    area/face 可二选一留空。

    导入按「场次+区域+票面+批次+座位」逐行合并进已有价目表，**不整表覆盖**——
    否则先导入跨年场、再导普通场会把前一个场次的行全冲掉。
    同时把 CSV 里出现的场次名自动补进档案的场次清单。
    """
    if not await _may_edit(db, current_user):
        return ApiResponse(success=False, message="你没有编辑商品档案的权限")
    raw = (await file.read()).decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(raw))
    count = 0
    errors = []
    grouped: dict[tuple[str, str], list] = {}
    sessions_by_target: dict[tuple[str, str], set[str]] = {}
    for idx, row in enumerate(reader, start=2):
        try:
            acc = (row.get("account_id") or "").strip()
            item = (row.get("item_id") or "").strip()
            if not acc or not item:
                raise ValueError("缺 account_id 或 item_id")
            session = (row.get("session") or "").strip()
            grouped.setdefault((acc, item), []).append({
                "session": session,
                "area": (row.get("area") or "").strip(),
                "face": (row.get("face") or "").strip(),
                "round": (row.get("round") or "").strip(),
                "seat_type": (row.get("seat_type") or "").strip(),
                "min": row.get("min") or 0,
                "max": row.get("max") or 0,
            })
            if session:
                sessions_by_target.setdefault((acc, item), set()).add(session)
        except Exception as e:
            errors.append(f"第{idx}行：{e}")
    existing = (await db.execute(select(ItemProfile))).scalars().all()
    for (acc, item), incoming in grouped.items():
        p = _find_by_target(existing, acc, item)
        old = list(getattr(p, "price_table", None) or []) if p else []
        merged = _merge_price_rows(old, incoming)
        sessions = normalize_sessions(getattr(p, "show_sessions", None)) if p else []
        have = {s["name"] for s in sessions}
        for name in sorted(sessions_by_target.get((acc, item), set())):
            if name not in have:
                sessions.append({"name": name, "aliases": [], "dates": []})
                have.add(name)
        if p:
            p.business_type = "daipai"
            p.price_table = merged
            if sessions:
                p.show_sessions = sessions
        else:
            target = [{"account_id": acc, "item_id": item}]
            db.add(ItemProfile(
                owner_id=current_user.id, name=acc, targets=target,
                account_id=acc, item_id=item,
                business_type="daipai", price_table=merged,
                show_sessions=sessions or None,
            ))
        count += 1
    await db.commit()
    return ApiResponse(success=True, message=f"已导入 {count} 个商品", data={"count": count, "errors": errors})
