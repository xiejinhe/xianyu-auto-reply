"""非确认档位（maybe/catalog/vague/no）不得把残留 quote 当成确定报价。

只覆盖 render_ticket_quote 与 guard_ticket_reply 的纯逻辑；用 unittest + sys.modules
stub 顶掉当前环境未安装的第三方依赖，不引入任何新依赖。
"""
from __future__ import annotations

import importlib.util
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLAYBOOK_FILE = ROOT / "common" / "services" / "ai_playbook.py"
ENGINE_FILE = ROOT / "websocket" / "app" / "services" / "xianyu" / "ai_reply_engine.py"


def _load_source(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _install_stubs() -> None:
    def new_module(name: str, **attrs):
        mod = types.ModuleType(name)
        for key, value in attrs.items():
            setattr(mod, key, value)
        sys.modules[name] = mod
        return mod

    class _Logger:
        def __getattr__(self, _name):
            return lambda *a, **k: None

    for pkg in ("common", "common.db", "common.models", "common.services",
                "app", "app.services", "app.services.xianyu"):
        new_module(pkg).__path__ = []  # 让 stub 包可被 from ... import 子模块

    new_module("httpx")
    new_module("loguru", logger=_Logger())
    sa = new_module("sqlalchemy", select=lambda *a, **k: None)
    sa_async = new_module("sqlalchemy.ext.asyncio", AsyncSession=object)
    sa.ext = types.SimpleNamespace(asyncio=sa_async)
    new_module("common.db.session", async_session_maker=lambda: None)
    new_module("common.models.xy_account", XYAccount=object)
    new_module("common.models.ai_chat_message", AIChatMessage=object)
    new_module("common.services.ai_chat_modes", AI_CHAT_MODE_RULES={}, AI_CHAT_MODES={})
    new_module(
        "common.services.global_ai",
        load_global_ai=lambda *a, **k: {},
        merge_global_into_settings=lambda *a, **k: {},
        render_global_rules_block=lambda *a, **k: "",
    )
    new_module(
        "common.services.item_profile_service",
        daipai_extra_allowed=lambda q: set(),
        daipai_range_leak=lambda t, q: False,
    )
    new_module(
        "common.services.ai_provider_service",
        DEFAULT_AI_BASE_URL="",
        build_anthropic_url=lambda *a, **k: "",
        build_gemini_url=lambda *a, **k: "",
        clean_ai_text=lambda s: s,
        get_ai_settings_missing_fields=lambda *a, **k: [],
        get_ai_provider_name=lambda *a, **k: "",
        normalize_ai_provider_type=lambda s: s,
        normalize_openai_base_url=lambda s: s,
        read_ai_enabled=lambda: False,
    )
    new_module("app.services.xianyu.resource_manager", pause_manager=object())


_install_stubs()
playbook = _load_source("common.services.ai_playbook", PLAYBOOK_FILE)
engine_mod = _load_source("tests._test_ai_reply_engine", ENGINE_FILE)
render_ticket_quote = playbook.render_ticket_quote
AIReplyEngine = engine_mod.AIReplyEngine


class RenderTicketQuoteTest(unittest.TestCase):
    def _maybe_quote(self, level="maybe"):
        return {
            "level": level,
            "reply": "您是问哪一场、哪天的票呀？跟我说下日期和票面，我这边给您报个准价。",
            "quote": {"unit": 1200, "total": 1200, "qty": 1},
            "faceValue": 680,
            "where": "内场",
        }

    def test_maybe_does_not_emit_price_facts(self):
        block = render_ticket_quote(self._maybe_quote(), "11")
        self.assertIn("可报性：maybe", block)
        self.assertIn("本回合没有确定报价，禁止报任何价格", block)
        self.assertIn("您是问哪一场", block)  # 参考话术仍保留
        for fact in ("对客单价：1200 元/张", "票面：680 元", "位置：内场", "本次数量：1 张"):
            self.assertNotIn(fact, block)

    def test_catalog_vague_no_also_have_no_price(self):
        for level in ("catalog", "vague", "no"):
            with self.subTest(level=level):
                block = render_ticket_quote(self._maybe_quote(level), "都有什么票面啊")
                self.assertIn("本回合没有确定报价，禁止报任何价格", block)
                self.assertNotIn("对客单价：1200 元/张", block)
                self.assertNotIn("票面：680 元", block)

    def test_yes_still_emits_price_facts(self):
        quote = self._maybe_quote("yes")
        quote["faceValue"] = 980
        block = render_ticket_quote(quote, "20号980")
        self.assertIn("对客单价：1200 元/张", block)
        self.assertIn("票面：980 元", block)
        self.assertIn("位置：内场", block)
        self.assertNotIn("本回合没有确定报价", block)

    def test_daipai_list_still_emits_price_facts(self):
        quote = {
            "level": "list", "_daipai": True,
            "_daipai_min": 150, "_daipai_max": 200,
            "quote": {"unit": 200}, "reply": "帮抢服务费200",
        }
        block = render_ticket_quote(quote, "代拍")
        self.assertIn("对客单价：200 元/张", block)
        self.assertIn("先报 200", block)

    def test_face_value_not_in_asked_faces_is_dropped(self):
        quote = self._maybe_quote("yes")
        quote["intent"] = {"faces": [980]}  # 客户明确说 980，best 却来自整张价目表 680
        quote["faceValue"] = 680
        block = render_ticket_quote(quote, "20号980")
        self.assertNotIn("票面：680 元", block)
        self.assertIn("对客单价：1200 元/张", block)


class GuardTicketReplyTest(unittest.TestCase):
    def setUp(self):
        self.engine = AIReplyEngine()

    def test_maybe_with_stale_quote_rejects_price(self):
        quote = {
            "level": "maybe",
            "quote": {"unit": 1200, "total": 1200, "qty": 1},
            "reply": "您是问哪一场、哪天的票呀？跟我说下日期和票面，我这边给您报个准价。",
        }
        final, passed, reason = self.engine.guard_ticket_reply("1200一张，直接拍", quote, question="11")
        self.assertFalse(passed)
        self.assertEqual(reason, "unquoted_price")
        self.assertEqual(final, quote["reply"])

    def test_yes_with_confirmed_quote_allows_price(self):
        quote = {"level": "yes", "quote": {"unit": 1200}, "reply": "1200一张"}
        final, passed, _reason = self.engine.guard_ticket_reply("1200一张，直接拍", quote, question="20号")
        self.assertTrue(passed)
        self.assertEqual(final, "1200一张，直接拍")

    def test_closing_guide_has_no_offsite_contact(self):
        self.assertNotIn("手机号", AIReplyEngine.CLOSING_GUIDE)
        self.assertIn("闲鱼", AIReplyEngine.CLOSING_GUIDE)


if __name__ == "__main__":
    unittest.main(verbosity=2)
