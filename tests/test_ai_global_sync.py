"""AI 总控「同步到所有账号」接口测试（不连真实数据库、不发消息）。

跑法：
    python tests/test_ai_global_sync.py

只对 8089 的路由函数做进程内 ASGI 调用：
- 用假 session 模拟 xy_accounts 的行与逐账号 commit；
- 用 dependency_overrides 模拟管理员 / 普通用户；
- 鉴权错误走项目自己的 HTTPException → HTTP 200 + body.code 包装。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "backend-web")]

from app.api import deps  # noqa: E402
from app.api.routes.ai_global import router  # noqa: E402
from common.models.user import UserRole  # noqa: E402
from common.services.ai_playbook import normalize_playbook  # noqa: E402
from common.services.global_ai import _override_of, merge_playbook  # noqa: E402

URL = "/api/v1/ai-global/sync-to-all"
GLOBAL_PLAYBOOK = normalize_playbook(
    {
        "identity": "总控身份：你是票务卖家",
        "style": "总控风格：说人话",
        "max_chars": 40,
        "extra_rules": ["总控专属补充"],
    }
)


class FakeAccount:
    def __init__(self, account_id: str, metadata_json: dict | None, name: str = ""):
        self.id = int(account_id)
        self.account_id = account_id
        self.display_name = name
        self.remark = ""
        self.metadata_json = metadata_json


class FakeResult:
    def __init__(self, rows: list[FakeAccount]):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)


class FakeSession:
    def __init__(self, rows: list[FakeAccount], fail_account_id: str = ""):
        self.rows = rows
        self.fail_account_id = fail_account_id
        self.committed: list[str] = []
        self.rollbacks = 0
        self._pending: FakeAccount | None = None

    async def execute(self, _stmt):
        return FakeResult(self.rows)

    def add(self, account: FakeAccount):
        self._pending = account

    async def commit(self):
        assert self._pending is not None
        pending = self._pending
        if pending.account_id == self.fail_account_id:
            raise RuntimeError("模拟数据库写入失败")
        self.committed.append(pending.account_id)

    async def rollback(self):
        self.rollbacks += 1


def make_app(session: FakeSession, user: object | None = "admin") -> FastAPI:
    """user='admin' / 'member' / None（None = 不发 token）"""
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")

    @app.exception_handler(HTTPException)
    async def http_exception_handler(_request: Request, exc: HTTPException):
        return JSONResponse(
            status_code=200,
            content={
                "success": False,
                "code": exc.status_code,
                "message": str(exc.detail),
                "data": None,
            },
        )

    async def fake_db():
        yield session

    app.dependency_overrides[deps.get_db_session] = fake_db
    if user != "admin" and user != "member":
        # None = 保留真实依赖，缺 token 应被 oauth2_scheme 拦下
        pass
    else:
        role = UserRole.ADMIN if user == "admin" else UserRole.MEMBER

        async def fake_user():
            return SimpleNamespace(role=role, status="ACTIVE")

        app.dependency_overrides[deps.get_current_user] = fake_user
    return app


def settings_of(account: FakeAccount) -> dict:
    return dict((account.metadata_json or {}).get("ai_reply_settings") or {})


class SyncToAllTests(unittest.IsolatedAsyncioTestCase):
    async def test_sync_clears_override_legacy_and_keeps_global_only(self):
        accounts = [
            FakeAccount("1001", {"ai_reply_settings": {"ai_playbook_override": {"identity": "个性"}}}, "一号"),
            FakeAccount("1002", {"ai_reply_settings": {"ai_playbook": {"style": "旧风格"}}}, "二号"),
            FakeAccount("1003", {"ai_reply_settings": {"ai_playbook_override": {}}}, "三号"),
        ]
        session = FakeSession(accounts)
        app = make_app(session)

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(URL, json={})

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["success"], body)
        data = body["data"]
        self.assertEqual(data["total"], 3)
        self.assertEqual(data["followed"], 3)
        self.assertEqual(data["changed_count"], 2)
        self.assertEqual(data["unchanged_count"], 1)
        self.assertEqual(data["failed_count"], 0)
        self.assertEqual(len(data["accounts"]), 3)
        self.assertEqual(session.committed, ["1001", "1002"])

        for account in accounts:
            settings = settings_of(account)
            self.assertEqual(settings.get("ai_playbook_override"), {}, account.account_id)
            self.assertNotIn("ai_playbook", settings, account.account_id)
            merged = merge_playbook(GLOBAL_PLAYBOOK, _override_of(settings))
            self.assertEqual(merged, normalize_playbook(GLOBAL_PLAYBOOK), account.account_id)

    async def test_one_account_failure_does_not_rollback_others(self):
        accounts = [
            FakeAccount("2001", {"ai_reply_settings": {"ai_playbook_override": {"style": "A"}}}),
            FakeAccount("2002", {"ai_reply_settings": {"ai_playbook_override": {"style": "B"}}}),
            FakeAccount("2003", {"ai_reply_settings": {"ai_playbook_override": {"style": "C"}}}),
        ]
        session = FakeSession(accounts, fail_account_id="2002")
        app = make_app(session)

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(URL, json={})

        body = resp.json()
        self.assertTrue(body["success"], body)
        data = body["data"]
        self.assertEqual(data["changed_count"], 2)
        self.assertEqual(data["failed_count"], 1)
        self.assertEqual(data["followed"], 2)
        self.assertEqual(session.rollbacks, 1)
        self.assertEqual(session.committed, ["2001", "2003"])
        self.assertEqual([f["id"] for f in data["failed"]], ["2002"])
        for account in (accounts[0], accounts[2]):
            self.assertEqual(settings_of(account)["ai_playbook_override"], {})

    async def test_requires_admin(self):
        session = FakeSession([])

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=make_app(session, user=None)), base_url="http://test"
        ) as client:
            no_token = (await client.post(URL, json={})).json()
        self.assertFalse(no_token["success"])
        self.assertEqual(no_token["code"], 401)

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=make_app(session, user="member")), base_url="http://test"
        ) as client:
            not_admin = (await client.post(URL, json={})).json()
        self.assertFalse(not_admin["success"])
        self.assertEqual(not_admin["code"], 403)


if __name__ == "__main__":
    unittest.main(verbosity=2)
