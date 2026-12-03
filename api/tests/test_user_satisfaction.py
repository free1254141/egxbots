"""Offline unit tests for Layers 1, 2 & 3 user satisfaction and frustration detection."""

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

os.environ.setdefault("TESTING", "true")


def test_detect_implicit_frustration_patterns():
    from api.user_satisfaction import detect_implicit_frustration

    assert detect_implicit_frustration("ياعم اقعد هو انت بتفيدني بحاجه") == "user_frustration_or_dispute"
    assert detect_implicit_frustration("ايوه فورى اغلاق 18 مش زى منت كاتب راجع قواعدالبيانات") == "user_frustration_or_dispute"
    assert detect_implicit_frustration("راجع قواعد البيانات السعر غلط") == "user_frustration_or_dispute"

    # Empty portfolio dead-end right after screenshot history
    hist = [{"role": "user", "content": "📷 صورة مرفقة للتحليل"}, {"role": "assistant", "content": "تحليل محفظتك — 11 سهماً"}]
    assert detect_implicit_frustration("سجل المحفظه", "📭 محفظتك فاضية حالياً — صفر مراكز", history=hist) == "empty_portfolio_dead_end_after_screenshot"

    # Normal stock questions must NOT false-positive
    assert detect_implicit_frustration("حلل سهم COMI والمستويات") is None
    assert detect_implicit_frustration("قارن بين ARCC و MPCI") is None
    assert detect_implicit_frustration("سجل المحفظه", "📭 محفظتك فاضية حالياً", history=[]) is None


def test_build_vip_chat_keyboard_feedback_buttons():
    from api.telegram_vip_chat import build_vip_chat_keyboard

    kb_plain = build_vip_chat_keyboard(is_private=True)
    assert kb_plain["inline_keyboard"][0][0]["callback_data"] == "vip_ask_free"

    kb_fb = build_vip_chat_keyboard(is_private=True, feedback_ref="abc1234567")
    first_row = kb_fb["inline_keyboard"][0]
    assert [b["callback_data"] for b in first_row] == ["vip_fb_up:abc1234567", "vip_fb_dn:abc1234567"]
    assert all(len(b["callback_data"]) <= 64 for row in kb_fb["inline_keyboard"] for b in row if "callback_data" in b)


def test_telegram_feedback_and_nps_callbacks(monkeypatch):
    import api.telegram_vip_chat as tg_vip
    import api.user_satisfaction as usat

    sent_msgs = []
    cb_answers = []
    recorded = []
    reason_updates = []
    nps_comments = []

    monkeypatch.setattr(tg_vip, "answer_vip_callback", lambda _t, cid, txt="", show_alert=False: cb_answers.append((cid, txt, show_alert)) or True)
    monkeypatch.setattr(tg_vip, "send_vip_message", lambda **kw: sent_msgs.append(kw) or 999)
    monkeypatch.setattr(usat, "record_chat_feedback", lambda ftype, **kw: recorded.append((ftype, kw)) or "row-1")
    monkeypatch.setattr(usat, "update_feedback_reason", lambda **kw: reason_updates.append(kw) or True)
    monkeypatch.setattr(usat, "record_nps_comment", lambda **kw: nps_comments.append(kw) or True)

    # 1. Thumbs up
    assert tg_vip.handle_vip_chat_update({
        "callback_query": {
            "id": "cb-up-1",
            "data": "vip_fb_up:ref999",
            "from": {"id": 111222, "first_name": "Sameh"},
            "message": {"chat": {"id": 111222, "type": "private"}},
        }
    }, "bot-tok") is True
    assert recorded[-1][0] == "csat" and recorded[-1][1]["rating"] == 1

    # 2. Thumbs down -> shows 3 reason buttons
    assert tg_vip.handle_vip_chat_update({
        "callback_query": {
            "id": "cb-dn-1",
            "data": "vip_fb_dn:ref999",
            "from": {"id": 111222, "first_name": "Sameh"},
            "message": {"chat": {"id": 111222, "type": "private"}},
        }
    }, "bot-tok") is True
    assert recorded[-1][1]["rating"] == -1
    assert len(sent_msgs[-1]["reply_markup"]["inline_keyboard"]) == 2
    assert sent_msgs[-1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "vip_fbr:price:ref999"

    # 3. Reason button
    assert tg_vip.handle_vip_chat_update({
        "callback_query": {
            "id": "cb-fbr-1",
            "data": "vip_fbr:price:ref999",
            "from": {"id": 111222, "first_name": "Sameh"},
            "message": {"chat": {"id": 111222, "type": "private"}},
        }
    }, "bot-tok") is True
    assert reason_updates[-1]["feedback_ref"] == "ref999"
    assert "السعر" in reason_updates[-1]["reason"]

    # 4. Low NPS (2/5) -> prompts for comment & saves next message WITHOUT hitting AI quota
    assert tg_vip.handle_vip_chat_update({
        "callback_query": {
            "id": "cb-nps-1",
            "data": "vip_nps:2",
            "from": {"id": 111222, "first_name": "Sameh"},
            "message": {"chat": {"id": 111222, "type": "private"}},
        }
    }, "bot-tok") is True
    assert recorded[-1][0] == "nps" and recorded[-1][1]["rating"] == 2

    # Next text message from user is captured as NPS comment without calling call_web_vip_chat_api
    monkeypatch.setattr(tg_vip, "call_web_vip_chat_api", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("must not call chat API on nps comment")))
    assert tg_vip.handle_vip_chat_update({
        "message": {
            "message_id": 5001,
            "chat": {"id": 111222, "type": "private"},
            "from": {"id": 111222, "first_name": "Sameh"},
            "text": "أرقام المحفظة مكنتش متسجلة تلقائي",
        }
    }, "bot-tok") is True
    assert len(nps_comments) == 1
    assert nps_comments[0]["nps_score"] == 2
    assert "أرقام المحفظة" in nps_comments[0]["comment_text"]


def test_process_pro_micro_nps_respects_cooldown(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace
    import api.user_satisfaction as usat
    import api.marketing_lifecycle as ml

    now = datetime.now(timezone.utc)
    subs = [
        {"user_id": "u-eligible", "plan_id": "pro", "status": "active", "created_at": (now - timedelta(days=10)).isoformat(), "current_period_end": (now + timedelta(days=20)).isoformat()},
        {"user_id": "u-cooled", "plan_id": "pro", "status": "active", "created_at": (now - timedelta(days=12)).isoformat(), "current_period_end": (now + timedelta(days=18)).isoformat()},
        {"user_id": "u-too-new", "plan_id": "pro", "status": "active", "created_at": (now - timedelta(days=2)).isoformat(), "current_period_end": (now + timedelta(days=28)).isoformat()},
    ]

    class _TblStub:
        def __init__(self, tbl):
            self.tbl = tbl
            self._uid = None
        def select(self, *_a): return self
        def eq(self, col, val):
            if col == "id" or col == "user_id":
                self._uid = val
            return self
        def in_(self, *_a): return self
        def order(self, *_a, **_kw): return self
        def limit(self, *_a): return self
        def execute(self):
            if self.tbl == "subscriptions":
                return SimpleNamespace(data=subs)
            if self.tbl == "profiles":
                return SimpleNamespace(data=[{"telegram_chat_id": "998877", "display_name": "Tester"}])
            return SimpleNamespace(data=[])

    class _SbStub:
        def table(self, tbl):
            return _TblStub(tbl)

    sent_nps = []
    logged_mk = []
    monkeypatch.setattr(usat, "_get_sb", lambda: _SbStub())
    monkeypatch.setattr(ml, "has_recent_message", lambda uid, mtype, cooldown_days=30: uid == "u-cooled")
    monkeypatch.setattr(ml, "get_user_email", lambda uid: f"{uid}@example.com")
    monkeypatch.setattr(ml, "is_user_unsubscribed", lambda uid, em: False)
    monkeypatch.setattr(ml, "record_marketing_message", lambda **kw: logged_mk.append(kw))
    monkeypatch.setattr(usat, "_send_telegram_bot_message", lambda cid, txt, reply_markup=None: sent_nps.append((cid, txt, reply_markup)) or True)

    count = usat.process_pro_micro_nps(max_per_run=10)
    assert count == 1
    assert len(sent_nps) == 1
    assert sent_nps[0][2]["inline_keyboard"][0][0]["callback_data"] == "vip_nps:1"
    assert sent_nps[0][2]["inline_keyboard"][0][4]["callback_data"] == "vip_nps:5"
    assert logged_mk[0]["user_id"] == "u-eligible"
    assert logged_mk[0]["message_type"] == "pro_micro_nps"


def test_admin_satisfaction_alert_uses_support_bot_token_never_artoro(monkeypatch):
    import io
    import json
    from unittest.mock import patch
    import api.user_satisfaction as usat
    import api.support_chat as support_chat

    monkeypatch.setattr(usat, "_is_pytest", lambda: False)
    monkeypatch.setattr(usat, "_get_sb", lambda: None)
    monkeypatch.setattr(support_chat, "load_admin_chat_id", lambda: 5149631436)
    monkeypatch.setenv("ARTORO_AI_BOT", "artoro-user-tok")

    captured = []

    class _FakeResp:
        def __init__(self, data: bytes):
            self._bio = io.BytesIO(data)
        def read(self):
            return self._bio.read()
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False

    def _fake_urlopen(req, timeout=10):
        captured.append((req.full_url, json.loads(req.data.decode("utf-8"))))
        return _FakeResp(b'{"ok": true, "result": {"message_id": 1}}')

    # 1. With SUPPORT_BOT_TOKEN set -> must route through Support bot token, never ARTORO_AI_BOT
    monkeypatch.setenv("SUPPORT_BOT_TOKEN", "sup-secret-tok")
    usat._RECENT_ADMIN_ALERTS.clear()
    with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
        ok = usat.send_admin_satisfaction_alert("low_nps", user_name="Test User", rating=3)

    assert ok is True
    assert len(captured) == 1
    assert "/botsup-secret-tok/sendMessage" in captured[0][0]
    assert "artoro-user-tok" not in captured[0][0]
    assert captured[0][1]["chat_id"] == 5149631436

    # 2. When SUPPORT_BOT_TOKEN is missing -> fail closed (False), never fallback to ARTORO_AI_BOT
    monkeypatch.delenv("SUPPORT_BOT_TOKEN", raising=False)
    usat._RECENT_ADMIN_ALERTS.clear()
    with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
        ok_no_tok = usat.send_admin_satisfaction_alert("low_nps", user_name="Test User", rating=2)

    assert ok_no_tok is False
    assert len(captured) == 1


def test_process_pro_micro_nps_skips_admin_account(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace
    import api.user_satisfaction as usat
    import api.marketing_lifecycle as ml
    import api.support_chat as support_chat

    now = datetime.now(timezone.utc)
    subs = [
        {"user_id": "u-admin-email", "plan_id": "pro", "status": "active", "created_at": (now - timedelta(days=15)).isoformat(), "current_period_end": (now + timedelta(days=15)).isoformat()},
        {"user_id": "u-admin-tg", "plan_id": "pro", "status": "active", "created_at": (now - timedelta(days=15)).isoformat(), "current_period_end": (now + timedelta(days=15)).isoformat()},
        {"user_id": "u-regular", "plan_id": "pro", "status": "active", "created_at": (now - timedelta(days=15)).isoformat(), "current_period_end": (now + timedelta(days=15)).isoformat()},
    ]

    class _TblStub:
        def __init__(self, tbl):
            self.tbl = tbl
            self._uid = None
        def select(self, *_a): return self
        def eq(self, col, val):
            if col in ("id", "user_id", "linked_user_id"):
                self._uid = val
            return self
        def in_(self, *_a): return self
        def order(self, *_a, **_kw): return self
        def limit(self, *_a): return self
        def execute(self):
            if self.tbl == "subscriptions":
                return SimpleNamespace(data=subs)
            if self.tbl == "profiles":
                if self._uid == "u-admin-email":
                    return SimpleNamespace(data=[{"telegram_chat_id": "111222333", "display_name": "Admin"}])
                if self._uid == "u-admin-tg":
                    return SimpleNamespace(data=[{"telegram_chat_id": "5149631436", "display_name": "Owner"}])
                return SimpleNamespace(data=[{"telegram_chat_id": "777888999", "display_name": "Regular"}])
            return SimpleNamespace(data=[])

    class _SbStub:
        def table(self, tbl):
            return _TblStub(tbl)

    sent_nps = []
    monkeypatch.setattr(usat, "_get_sb", lambda: _SbStub())
    monkeypatch.setattr(support_chat, "load_admin_chat_id", lambda: 5149631436)
    monkeypatch.setattr(ml, "has_recent_message", lambda *_a, **_kw: False)
    monkeypatch.setattr(ml, "get_user_email", lambda uid: "weeessd57@gmail.com" if uid == "u-admin-email" else f"{uid}@example.com")
    monkeypatch.setattr(ml, "is_user_unsubscribed", lambda *_a, **_kw: False)
    monkeypatch.setattr(ml, "record_marketing_message", lambda **_kw: None)
    monkeypatch.setattr(usat, "_send_telegram_bot_message", lambda cid, txt, reply_markup=None: sent_nps.append(cid) or True)

    count = usat.process_pro_micro_nps(max_per_run=10)
    assert count == 1
    assert sent_nps == ["777888999"]


def test_user_satisfaction_auto_link_dedup_and_suppression(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace
    import api.user_satisfaction as usat
    import api.marketing_lifecycle as ml
    import api.support_chat as support_chat

    now = datetime.now(timezone.utc)
    subs = [
        {"user_id": "u-neg-fb", "plan_id": "pro", "status": "active", "created_at": (now - timedelta(days=20)).isoformat(), "current_period_end": (now + timedelta(days=10)).isoformat()},
        {"user_id": "u-sup-7d", "plan_id": "pro", "status": "active", "created_at": (now - timedelta(days=20)).isoformat(), "current_period_end": (now + timedelta(days=10)).isoformat()},
        {"user_id": "u-happy", "plan_id": "pro", "status": "active", "created_at": (now - timedelta(days=20)).isoformat(), "current_period_end": (now + timedelta(days=10)).isoformat()},
    ]
    ops = []

    class _Tbl:
        def __init__(self, tbl):
            self.tbl = tbl
            self._eqs = {}
            self._op = None
            self._payload = None
        def select(self, *_a): return self
        def eq(self, col, val):
            self._eqs[col] = val
            return self
        def gte(self, *_a): return self
        def in_(self, *_a): return self
        def order(self, *_a, **_kw): return self
        def limit(self, *_a): return self
        def insert(self, payload):
            self._op = "insert"
            self._payload = payload
            return self
        def update(self, payload):
            self._op = "update"
            self._payload = payload
            return self
        def execute(self):
            if self._op in ("insert", "update"):
                ops.append((self.tbl, self._op, self._payload, dict(self._eqs)))
                return SimpleNamespace(data=[{"id": "fb-updated-1"}])
            if self.tbl == "profiles":
                if self._eqs.get("telegram_chat_id") == "555111":
                    return SimpleNamespace(data=[{"id": "u-linked-from-tg"}])
                return SimpleNamespace(data=[{"telegram_chat_id": "888222", "display_name": "Happy"}])
            if self.tbl == "subscriptions":
                return SimpleNamespace(data=subs)
            if self.tbl == "chat_feedback":
                if self._eqs.get("feedback_ref") == "web_ref_dup":
                    return SimpleNamespace(data=[{"id": "fb-existing-web"}])
                return SimpleNamespace(data=[{"user_id": "u-neg-fb", "telegram_user_id": None, "feedback_type": "nps", "rating": 1}])
            if self.tbl == "support_messages":
                return SimpleNamespace(data=[{"user_id": "u-sup-7d"}])
            return SimpleNamespace(data=[])

    class _Sb:
        def table(self, tbl):
            return _Tbl(tbl)

    monkeypatch.setattr(usat, "_get_sb", lambda: _Sb())
    monkeypatch.setattr(usat, "send_admin_satisfaction_alert", lambda *_a, **_kw: False)

    # 1. Auto-resolves user_id from telegram_user_id & updates duplicate feedback_ref cleanly
    rid = usat.record_chat_feedback(
        feedback_type="nps",
        rating=5,
        telegram_user_id=555111,
        feedback_ref="web_ref_dup",
        comment="ممتاز جدا",
    )
    assert rid == "fb-existing-web"
    assert ops[-1][1] == "update"
    assert ops[-1][2]["user_id"] == "u-linked-from-tg"
    assert ops[-1][2]["rating"] == 5

    # 2. Micro-NPS skips both u-neg-fb (recent rating<=3) and u-sup-7d (recent support message)
    sent_nps = []
    monkeypatch.setattr(support_chat, "load_admin_chat_id", lambda: 5149631436)
    monkeypatch.setattr(ml, "has_recent_message", lambda *_a, **_kw: False)
    monkeypatch.setattr(ml, "get_user_email", lambda uid: f"{uid}@example.com")
    monkeypatch.setattr(ml, "is_user_unsubscribed", lambda *_a, **_kw: False)
    monkeypatch.setattr(ml, "record_marketing_message", lambda **_kw: None)
    monkeypatch.setattr(usat, "_send_telegram_bot_message", lambda cid, txt, reply_markup=None: sent_nps.append(cid) or True)

    assert usat.process_pro_micro_nps(max_per_run=10) == 1
    assert sent_nps == ["888222"]


def test_crash_day_rating_guard_and_canonical_fixes():
    from api.agentic_chat.tools_execution import _compute_stock_verdict
    from api.egx_canonical_names import CANONICAL_EGX_STOCK_NAMES
    from api.stock_aliases import ARABIC_STOCK_MAPPINGS

    # HBCO crashing -9.98% despite above EMAs must NEVER return bullish green badge
    rating = _compute_stock_verdict(
        close=9.83,
        change_pct=-9.98,
        rsi=52.0,
        macd_hist=0.1,
        ema_50=9.1,
        ema_200=8.2,
        acc_score=60.0,
    )
    assert "🟢 إيجابي / اتجاه صاعد" not in rating
    assert "حذر" in rating or "سلبي" in rating

    assert CANONICAL_EGX_STOCK_NAMES["HBCO"]["name_ar"] == "هيبكو للاستثمارات التجارية والتنمية العقارية"
    assert CANONICAL_EGX_STOCK_NAMES["DAPH"]["name_ar"] == "التعمير والاستشارات الهندسية - تعمير"
    assert CANONICAL_EGX_STOCK_NAMES["DEIN"]["name_ar"] == "الدلتا للتأمين"
    assert ARABIC_STOCK_MAPPINGS["المصرية السعودية للاستثمار"] == "SEIG"
    assert ARABIC_STOCK_MAPPINGS["هيبكو"] == "HBCO"


def test_post_web_chat_feedback_endpoint(monkeypatch):
    import importlib
    from fastapi.testclient import TestClient
    import api.main as main_mod
    import api.user_satisfaction as usat

    chat_router_mod = importlib.import_module("api.agentic_chat.router")
    monkeypatch.setattr(chat_router_mod, "_init_supabase", lambda: None)
    monkeypatch.setattr(chat_router_mod, "get_authenticated_user", lambda _req: {"id": "web-user-1", "email": "u@test.com", "user_metadata": {"full_name": "Tester"}})
    captured = []
    monkeypatch.setattr(usat, "record_chat_feedback", lambda **kw: captured.append(kw) or "fb-web-1")

    client = TestClient(main_mod.app)
    resp = client.post(
        "/api/ai-chat/feedback",
        json={"rating": 4, "feedback_type": "nps", "session_id": "sess-1", "feedback_ref": "web_abc", "comment": "كويس"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["id"] == "fb-web-1"
    assert captured[-1]["user_id"] == "web-user-1"
    assert captured[-1]["channel"] == "web_chat"
    assert captured[-1]["rating"] == 4

    bad = client.post("/api/ai-chat/feedback", json={"rating": 9, "feedback_type": "nps"})
    assert bad.status_code == 400


def test_unlisted_funds_frustration_patterns_and_prompt_guards(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    import api.user_satisfaction as usat
    from api.stock_aliases import ARABIC_STOCK_MAPPINGS
    import api.agentic_chat.tools_execution as te
    from api.agentic_chat.prompts import AGENTIC_SYSTEM_PROMPT

    # 1. Frustration patterns catch Thndr/unlisted-fund dispute phrasing
    assert (
        usat.detect_implicit_frustration(
            "يعم كلاود دا مش سهم ف كلاود لحظي و فيه شهري اي المتوافق فيهم ؟؟"
        )
        == "user_frustration_or_dispute"
    )
    assert usat.detect_implicit_frustration("انت فاهم غلط يا عم") == "user_frustration_or_dispute"
    assert usat.detect_implicit_frustration("انت بتألف ليه") == "user_frustration_or_dispute"

    # 2. Unlisted open-ended mutual funds removed from ARABIC_STOCK_MAPPINGS
    assert "صندوق ازيموت" not in ARABIC_STOCK_MAPPINGS
    assert "azst" not in ARABIC_STOCK_MAPPINGS
    assert "صندوق بلتون" not in ARABIC_STOCK_MAPPINGS

    # 3. get_sharia_cleanser returns status='not_found' and is_sharia_compliant=None (never False) for unlisted symbols
    class _EmptyTbl:
        def select(self, *_a): return self
        def eq(self, *_a): return self
        def in_(self, *_a): return self
        def order(self, *_a, **_kw): return self
        def limit(self, *_a): return self
        def execute(self): return SimpleNamespace(data=[])

    class _EmptySb:
        def from_(self, *_a): return _EmptyTbl()
        def table(self, *_a): return _EmptyTbl()

    monkeypatch.setattr(te, "_get_sb", lambda: _EmptySb())
    res = asyncio.run(te.execute_get_sharia_cleanser("AZST"))
    assert res["status"] == "not_found"
    assert res["is_sharia_compliant"] is None
    assert "غير مدرج" in res["verdict_ar"]

    # 4. System prompt includes unlisted Thndr Clouds / CIRF guard and portfolio cash check guard
    assert "ثاندر كلاودز" in AGENTIC_SYSTEM_PROMPT
    assert "CIRF" in AGENTIC_SYSTEM_PROMPT
    assert "احسب تكلفة الصفقة" in AGENTIC_SYSTEM_PROMPT


def test_portfolio_rotation_guardrails_sharia_leaks_and_prompt():
    from api.agentic_chat.output_guard import verify_and_guard_reply
    from api.agentic_chat.prompts import AGENTIC_SYSTEM_PROMPT

    # 1. Catches COMI claimed as Sharia bank even when another stock on the same line says غير متوافقة
    bad_reply = (
        "HDBK وPOUL غير متوافقة — لو بتلتزم بالشريعة، استبدل HDBK بـ **COMI** أو **ADIB** (بنوك متوافقة).\n"
        "الأداة رجعت `close: null` للصندوق، حدّث الرصيد عبر `set_cash`/`add_cash`، ومكسب محفظتك -X% حالياً."
    )
    res = verify_and_guard_reply(bad_reply, tool_payloads=[])
    assert "false_sharia_bank_claim:COMI" in res["warnings"]
    assert res["block_cache"] is True
    assert "ADIB" in res["reply"] and "FAIT" in res["reply"] and "SAUD" in res["reply"]
    assert "close: null" not in res["reply"]
    assert "set_cash" not in res["reply"]
    assert "add_cash" not in res["reply"]
    assert "-X%" not in res["reply"]
    assert "placeholder_token_leaked" in res["warnings"]
    assert "tool_name_leaked:set_cash" in res["warnings"]
    assert "tool_name_leaked:add_cash" in res["warnings"]
    assert "internal_field_leaked" in res["warnings"]

    # 2. Does NOT trigger false Sharia alarm when COMI is properly described as non-compliant
    good_reply = "البنك التجاري الدولي (COMI) بنك تقليدي غير متوافق مع الشريعة؛ البديل المتوافق هو ADIB أو FAIT أو SAUD."
    res_good = verify_and_guard_reply(good_reply, tool_payloads=[])
    assert "false_sharia_bank_claim:COMI" not in res_good["warnings"]

    # 2b. Fixes SAUD misnamed as البنك السعودي الفرنسي in EGX, NEVER touching Saudi 1050 in TASI
    res_saud = verify_and_guard_reply("SAUD — البنك السعودي الفرنسي (مصر)", tool_payloads=[], market="EGX")
    assert "بنك البركة مصر" in res_saud["reply"]
    assert "السعودي الفرنسي" not in res_saud["reply"]
    assert "canonical_bank_name_fixed:SAUD" in res_saud["warnings"]

    res_tasi_1050 = verify_and_guard_reply("البنك السعودي الفرنسي (1050) — تداول السعودية", tool_payloads=[], market="TASI")
    assert "البنك السعودي الفرنسي (1050)" in res_tasi_1050["reply"]
    assert "canonical_bank_name_fixed:SAUD" not in res_tasi_1050["warnings"]

    # 3. Prompt carries rotation header reconciliation, cash_after non-double-count, and EPPK liquidity rule
    assert "cash_after" in AGENTIC_SYSTEM_PROMPT
    assert "tradeSummary" in AGENTIC_SYSTEM_PROMPT
    assert "EPPK" in AGENTIC_SYSTEM_PROMPT
    assert "FAIT" in AGENTIC_SYSTEM_PROMPT and "SAUD" in AGENTIC_SYSTEM_PROMPT and "بنك البركة مصر" in AGENTIC_SYSTEM_PROMPT
    assert "use_my_portfolio=False" in AGENTIC_SYSTEM_PROMPT


def test_eod_bluechip_liquidity_not_capped_and_portfolio_disclaimer_enforced():
    from api.agentic_chat.tools_execution import _assess_stock_liquidity
    from api.agentic_chat.output_guard import verify_and_guard_reply

    # EOD (post-close) COMI-scale turnover (125.9M EGP >= 5M) with low r_vol=0.25 must stay liquid
    hist_comi_eod = [{"date": "2026-12-02", "volume": 1_000_000, "close": 125.90} for _ in range(10)]
    liq_comi = _assess_stock_liquidity(hist_comi_eod, {"r_vol": 0.25, "date": "2026-12-02"}, 125.90, "EGX")
    assert liq_comi["is_illiquid"] is False
    assert liq_comi["is_thin_liquidity"] is False

    # Genuine thin-turnover small cap (600k EGP < 1.5M) must still be flagged thin
    hist_small = [{"date": "2026-12-02", "volume": 60_000, "close": 10.0} for _ in range(10)]
    liq_small = _assess_stock_liquidity(hist_small, {"r_vol": 0.25, "date": "2026-12-02"}, 10.0, "EGX")
    assert liq_small["is_thin_liquidity"] is True

    # Guardrail translates sharia_only + thin liquidity and enforces FRA disclaimer on trade/portfolio payloads
    res = verify_and_guard_reply(
        "سهم MPCO ذو سيولة ضعيفة (thin liquidity) — قل لي لأعيد التوزيع بـ `sharia_only`.",
        tool_payloads=[{"trade_summary": {"action": "sell", "symbol": "HDBK"}}],
        market="EGX",
    )
    assert "thin liquidity" not in res["reply"].lower()
    assert "(سيولة محدودة)" in res["reply"]
    assert "sharia_only" not in res["reply"]
    assert "فلتر التوافق الشرعي فقط" in res["reply"]
    assert "ليست توصية استثمارية" in res["reply"]




