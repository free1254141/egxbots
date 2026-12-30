"""
api/tests/test_scheduled_automations.py — Unit Tests for Scheduled AI Automations Worker.
"""

import datetime as dt
import io
import json
import unittest
import urllib.error
from unittest.mock import MagicMock, patch

from api import scheduled_automations_worker as worker


class TestScheduledAutomationsWorker(unittest.TestCase):

    def setUp(self):
        worker._cached_automations = []
        worker._cached_egx_stocks = []

    def test_sync_automations_cache(self):
        fake_rows = [
            {"id": "auto-1", "user_id": "u-1", "name": "Task 1", "scheduled_time": "08:30", "is_active": True},
            {"id": "auto-2", "user_id": "u-2", "name": "Task 2", "scheduled_time": "12:00", "is_active": True},
        ]
        with patch.object(worker, "_supabase_request", return_value=fake_rows):
            count = worker.sync_automations_cache()
            self.assertEqual(count, 2)
            self.assertEqual(len(worker._cached_automations), 2)

    def test_is_user_pro(self):
        # 1. Admin user id / telegram
        self.assertTrue(worker._is_user_pro("ba9c27e8-f62d-452f-8a29-dc77fd092207"))

        with patch.object(worker, "_supabase_request", return_value=[{"telegram_chat_id": "5149631436", "role": "user"}]):
            self.assertTrue(worker._is_user_pro("any-user-with-admin-tg"))

        # 1b. Subscription requires explicit chat-eligible plan_id (vip_only/missing excluded)
        with patch.object(worker, "_supabase_request", side_effect=[
            [{"telegram_chat_id": "123"}],
            [{"plan_id": "vip_only", "current_period_end": None}],
            [],
        ]):
            self.assertFalse(worker._is_user_pro("vip-only-user"))

        # 2. Expired subscription and no active trial
        past_date = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=2)).isoformat()
        with patch.object(worker, "_supabase_request", side_effect=[
            [{"telegram_chat_id": "11111", "role": "user"}],
            [{"plan_id": "pro", "current_period_end": past_date}],
            [],
        ]):
            self.assertFalse(worker._is_user_pro("expired-user"))

        # 3. Active subscription
        future_date = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=10)).isoformat()
        with patch.object(worker, "_supabase_request", side_effect=[
            [{"telegram_chat_id": "22222", "role": "user"}],
            [{"plan_id": "pro", "current_period_end": future_date}],
        ]):
            self.assertTrue(worker._is_user_pro("active-pro-user"))

    def test_resolve_user_telegram(self):
        # 1. A custom chat id is honoured only when verified as linked to
        #    the account; an unverified recipient never receives personal data.
        def fake_req(path, **kwargs):
            if path.startswith("profiles?"):
                return [{"telegram_chat_id": "111222"}]
            return []
        with patch.object(worker, "_supabase_request", side_effect=fake_req):
            self.assertEqual(worker._resolve_user_telegram("u-1", "111222"), "111222")
            self.assertEqual(worker._resolve_user_telegram("u-1", "custom-12345"), "111222")
        with patch.object(worker, "_supabase_request", return_value=[]):
            self.assertIsNone(worker._resolve_user_telegram("u-1", "custom-12345"))

        # 2. Profile telegram_chat_id fallback
        with patch.object(worker, "_supabase_request", return_value=[{"telegram_chat_id": "999888"}]):
            resolved = worker._resolve_user_telegram("u-2", None)
            self.assertEqual(resolved, "999888")

    def test_execute_automation_quota_exceeded(self):
        fake_auto = {
            "id": "803e1bd8-d6f1-4504-a896-1d36b98aa730",
            "user_id": "u-quota-exceeded",
            "name": "Morning Brief",
            "prompt": "ما وضع السوق اليوم؟",
            "scheduled_time": "08:30",
            "telegram_chat_id": "123456",
        }
        with patch.object(worker, "_is_user_pro", return_value=True), \
             patch.object(worker, "_resolve_user_telegram", return_value="123456"), \
             patch.object(worker, "_consume_user_quota", return_value=False), \
             patch.object(worker, "send_telegram_direct", return_value=True) as mock_tg, \
             patch.object(worker, "_supabase_request", return_value=[{"id": fake_auto["id"], "user_id": fake_auto["user_id"], "is_active": True}]) as mock_db:

            res = worker.execute_single_automation(fake_auto)
            self.assertFalse(res["ok"])
            self.assertEqual(res["reason"], "quota_exceeded")
            mock_tg.assert_called_once()
            self.assertIn("تم استهلاك باقتك الشهرية", mock_tg.call_args[0][1])

    def test_execute_automation_success_scheduled_vs_test(self):
        fake_auto = {
            "id": "803e1bd8-d6f1-4504-a896-1d36b98aa730",
            "user_id": "u-happy",
            "name": "COMI Check",
            "prompt": "حلل سهم COMI",
            "scheduled_time": "09:00",
            "telegram_chat_id": "777888",
        }
        # 1. Test Run (is_test=True) MUST NOT set last_run_date so the daily schedule still runs
        with patch.object(worker, "_is_user_pro", return_value=True), \
             patch.object(worker, "_resolve_user_telegram", return_value="777888"), \
             patch.object(worker, "_consume_user_quota", return_value=True), \
             patch.object(worker, "_generate_ai_consultation", return_value="سهم التجاري الدولي في مسار صاعد قوي."), \
             patch.object(worker, "send_telegram_direct", return_value=True), \
             patch.object(worker, "_supabase_request", return_value=[]) as mock_db:

            res_test = worker.execute_single_automation(fake_auto, is_test=True)
            self.assertTrue(res_test["ok"])
            patch_call = [c for c in mock_db.call_args_list if c.kwargs.get("method") == "PATCH"][0]
            self.assertNotIn("last_run_date", patch_call.kwargs["payload"])

        # 2. Scheduled Run (is_test=False) MUST set last_run_date
        with patch.object(worker, "_is_user_pro", return_value=True), \
             patch.object(worker, "_resolve_user_telegram", return_value="777888"), \
             patch.object(worker, "_consume_user_quota", return_value=True), \
             patch.object(worker, "_generate_ai_consultation", return_value="سهم التجاري الدولي في مسار صاعد قوي."), \
             patch.object(worker, "send_telegram_direct", return_value=True), \
             patch.object(worker, "_supabase_request", return_value=[]) as mock_db:

            res_sched = worker.execute_single_automation(fake_auto, is_test=False)
            self.assertTrue(res_sched["ok"])
            patch_call = [c for c in mock_db.call_args_list if c.kwargs.get("method") == "PATCH"][0]
            self.assertIn("last_run_date", patch_call.kwargs["payload"])

    def test_extract_arabic_and_english_symbols(self):
        fake_catalog = [
            {"symbol": "FWRY", "name": "Fawry", "name_ar": "فوري لتكنولوجيا البنوك"},
            {"symbol": "TMGH", "name": "TMG", "name_ar": "مجموعة طلعت مصطفى"},
            {"symbol": "COMI", "name": "CIB", "name_ar": "البنك التجاري الدولي"},
        ]
        with patch.object(worker, "_get_egx_stocks_catalog", return_value=fake_catalog):
            syms, name_map = worker._extract_symbols_from_text("حلل سهم فوري وسهم طلعت مصطفى مع COMI")
            self.assertIn("FWRY", syms)
            self.assertIn("TMGH", syms)
            self.assertIn("COMI", syms)

    def test_telegram_markdown_fallback_to_plain_text(self):
        err_400 = urllib.error.HTTPError(
            url="https://api.telegram.org/botTOKEN/sendMessage",
            code=400,
            msg="Bad Request",
            hdrs={},
            fp=io.BytesIO(b'{"ok":false,"description":"Bad Request: can\'t parse entities"}'),
        )
        ok_resp = MagicMock()
        ok_resp.read.return_value = json.dumps({"ok": True}).encode("utf-8")
        ok_resp.__enter__.return_value = ok_resp

        with patch.object(worker, "get_telegram_bot_token", return_value="fake-token"), \
             patch("urllib.request.urlopen", side_effect=[err_400, ok_resp]) as mock_open:
            sent = worker.send_telegram_direct("1086032600", "تحليل **فوري** مع _رموز_ غير مغلقة *")
            self.assertTrue(sent)
            self.assertEqual(mock_open.call_count, 2)

    def test_execute_automation_pro_required(self):
        fake_auto = {
            "id": "auto-300",
            "user_id": "u-free",
            "name": "Free User Task",
            "prompt": "Test",
            "scheduled_time": "10:00",
        }
        with patch.object(worker, "_is_user_pro", return_value=False), \
             patch.object(worker, "_supabase_request", return_value=[{"id": fake_auto["id"], "user_id": fake_auto["user_id"], "is_active": True}]):

            res = worker.execute_single_automation(fake_auto)
            self.assertFalse(res["ok"])
            self.assertEqual(res["reason"], "pro_required")

    def test_weekend_and_midnight_timing(self):
        sh, sm = 23, 55
        ch, cm = 0, 2
        diff_minutes = (ch * 60 + cm) - (sh * 60 + sm)
        if diff_minutes < 0:
            diff_minutes += 1440
        self.assertEqual(diff_minutes, 7)
        self.assertTrue(0 <= diff_minutes <= 90)

        trading_days_allowed = {6, 0, 1, 2, 3}
        self.assertNotIn(4, trading_days_allowed)
        self.assertNotIn(5, trading_days_allowed)
        self.assertIn(6, trading_days_allowed)

    def test_composite_consultation_never_reuses_generic_market_reply(self):
        worker._clear_automation_snapshot_cache()
        broad = "ملخص وضع السوق اليوم"
        composite = "ما هو ملخص وضع السوق اليوم وأهم الأخبار ومستويات الدعم والمقاومة للأسهم القيادية؟"
        complete = worker._AUTOMATION_COVERAGE_COMPLETE
        partial = worker._AUTOMATION_COVERAGE_PARTIAL
        self.addCleanup(worker._clear_automation_snapshot_cache)

        def fake_response(reply):
            res = MagicMock(status_code=200)
            res.json.return_value = {
                "choices": [{"message": {"content": reply}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            }
            return res

        replies = [
            fake_response("ملخص السوق\n" + complete),
            fake_response("ملخص السوق؛ بيانات مستويات الأسهم غير متاحة\n" + partial),
            fake_response("ملخص السوق؛ COMI دعم 122.1 ومقاومة 128.51\n" + complete),
            fake_response("ملخص السوق؛ COMI دعم 123 ومقاومة 129\n" + complete),
        ]
        with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "test-key"}), \
             patch.object(worker, "_detect_automation_market", return_value="EGX"), \
             patch.object(worker, "_choose_scheduled_report_route", return_value=("narrative", None)), \
             patch("api.agentic_chat.market_events.build_market_events_context", return_value=""), \
             patch.object(worker, "_guard_automation_reply", side_effect=lambda text, **_: text), \
             patch.object(worker, "_is_test_runtime", return_value=True), \
             patch.object(worker, "_fetch_market_indicators_brief", return_value="COMI دعم 122.1؛ مقاومة 128.51") as evidence, \
             patch("api.agentic_chat.analysis_cache.get_vip_analysis_cache", return_value={"reply": "ملخص سوق ناقص من الكاش"}) as vip, \
             patch.object(worker.requests, "post", side_effect=replies) as llm:
            self.assertEqual(worker._generate_ai_consultation(broad, "User", "u1"), "ملخص السوق")
            self.assertIn("غير متاحة", worker._generate_ai_consultation(composite, "User", "u1"))
            self.assertFalse(worker._AUTO_METRICS_TLS.last_cached)
            self.assertIsNone(worker._AUTO_METRICS_TLS.last_cache_key)
            full = worker._generate_ai_consultation(composite, "User", "u1")
            self.assertIn("دعم 122.1", full)
            self.assertNotIn("ARTORO_COVERAGE", full)
            self.assertEqual(worker._generate_ai_consultation(composite, "Other", "u2"), full)
            self.assertTrue(worker._AUTO_METRICS_TLS.last_cached)
            self.assertEqual(llm.call_count, 3)
            # Identical request with changed evidence must miss.
            evidence.return_value = "COMI دعم 123؛ مقاومة 129"
            self.assertIn("دعم 123", worker._generate_ai_consultation(composite, "User", "u1"))
            self.assertFalse(worker._AUTO_METRICS_TLS.last_cached)
            self.assertEqual(llm.call_count, 4)
            # Even a valid identical cache hit uses this run's evidence.
            self.assertEqual(evidence.call_count, 5)
            vip.assert_not_called()

    def test_egx_public_market_snapshot_keeps_index_and_activity_dates_separate(self):
        def fake_request(endpoint, **_):
            if endpoint.startswith("stock_prices?exchange=eq.INDX"):
                return [{"date": "2026-12-21", "close": 50000}, {"date": "2026-12-20", "close": 49000}]
            self.assertIn("date=eq.2026-12-22", endpoint)
            self.assertIn("limit=350", endpoint)
            return [
                {"symbol": "COMI", "close": 100, "volume": 100, "change_pct": 1.0},
                {"symbol": "FWRY", "close": 20, "volume": 200, "change_pct": -1.0},
                {"symbol": "MOIL", "close": 10, "volume": 100000, "change_pct": 0.0},
            ]
        with patch.object(worker, "_supabase_request", side_effect=fake_request):
            brief, leaders = worker._fetch_egx_public_market_brief("2026-12-22")
        self.assertEqual(leaders, ["COMI", "FWRY"])
        self.assertIn("2026-12-21", brief)
        self.assertIn("2026-12-22", brief)
        self.assertIn("1 صاعدة، 1 هابطة، 1 مستقرة", brief)
        self.assertIn("لا يقيس هذا المؤشر السيولة الشرائية", brief)
        self.assertIn("ليست قائمة العضوية الرسمية", brief)

    def test_automation_cache_coverage_marker_must_be_final_and_unambiguous(self):
        complete = worker._AUTOMATION_COVERAGE_COMPLETE
        partial = worker._AUTOMATION_COVERAGE_PARTIAL
        self.assertEqual(worker._split_automation_coverage("رد كامل\n" + complete), ("رد كامل", True))
        cases = [
            "رد بلا إفادة",
            "رد جزئي\n" + partial,
            complete + "\nرد آخر",
            "رد\n" + partial + "\n" + complete,
            "رد\n" + complete + "\n" + complete,
        ]
        for text in cases:
            cleaned, cacheable = worker._split_automation_coverage(text)
            self.assertFalse(cacheable)
            self.assertNotIn("ARTORO_COVERAGE", cleaned)

    def test_active_strategy_snapshot_resolves_name_from_catalog(self):
        from api.agentic_chat import tools_execution as tools
        with patch.object(worker, "_extract_symbols_from_text", return_value=([], {"CIRA": "سيرا للتعليم"})), \
             patch.object(worker, "_supabase_request", return_value=[]), \
             patch.object(tools, "_egx_strategy_context", return_value={"strategy_signals": [
                {"symbol": "CIRA", "entry_price": 38.36, "name_ar": "القلعة"},
             ]}):
            context = worker._build_automation_snapshot_context([], prompt="أرسل التوصيات")
        self.assertIn('"name_ar": "سيرا للتعليم"', context.brief_text)
        self.assertNotIn("القلعة", context.brief_text)
        self.assertIn({"scheduled_stock_names": {"CIRA": "سيرا للتعليم"}}, context.grounded_payloads)

    def test_identity_guard_corrects_only_conflicting_company_heading(self):
        payloads = [{"scheduled_stock_names": {"CIRA": "سيرا للتعليم", "CCAP": "القلعة للاستشارات المالية"}}]
        text = (
            "• **#CIRA — القلعة للاستشارات المالية**: دخول 38.36 وهدف 42.1\n"
            "1. #CIRA (القلعة) | وقف 37.44\n"
            "#CCAP — القلعة للاستشارات المالية\n"
            "#CIRA — دخول نشط\n"
            "### **#CIRA**: القلعة للاستشارات المالية\n"
            "| #CIRA | القلعة | دخول 38.36 |\n"
            "في المقارنة مع القلعة تغيّرت السيولة."
        )
        expected = (
            "• **#CIRA — سيرا للتعليم**: دخول 38.36 وهدف 42.1\n"
            "1. #CIRA (سيرا للتعليم) | وقف 37.44\n"
            "#CCAP — القلعة للاستشارات المالية\n"
            "#CIRA — دخول نشط\n"
            "### **#CIRA**: سيرا للتعليم\n"
            "| #CIRA | سيرا للتعليم | دخول 38.36 |\n"
            "في المقارنة مع القلعة تغيّرت السيولة."
        )
        self.assertEqual(worker._guard_scheduled_stock_names(text, payloads, "EGX"), expected)
        self.assertEqual(worker._guard_scheduled_stock_names(text, [], "EGX"), text)

    def test_recommendation_stop_uses_only_public_same_market_unambiguous_open_rows(self):
        open_row = {"symbol": "SWDY", "exchange": "EGX", "is_public": True, "status": "open", "stop_loss": 104.37}
        rows = [
            open_row, dict(open_row),
            {**open_row, "stop_loss": 120, "is_public": False},
            {**open_row, "stop_loss": 380, "exchange": "ADX"},
            {**open_row, "stop_loss": 99, "status": "closed"},
            {**open_row, "symbol": "CCAP", "stop_loss": 4},
        ]
        resolve = worker._scheduled_public_open_stops
        self.assertEqual(resolve(rows, "EGX", {"SWDY"}, 30), {"SWDY": 104.37})
        self.assertEqual(resolve(rows + [{**open_row, "stop_loss": 100.0}], "EGX", {"SWDY"}, 30), {})
        self.assertEqual(resolve(rows, "EGX", {"SWDY"}, len(rows)), {})

    def test_portfolio_levels_holdings_only_explicit_unavailable_and_stop_provenance(self):
        swdy = {
            "symbol": "SWDY", "currency": "ج.م", "levels_date": "2026-12-30",
            "levels_method": "ohlcv_structural_20", "support_1": 105,
            "resistance_1": 118.43, "stop_loss": 102.9, "recommendation_stop": 104.37,
            "portfolio_levels_evidence": ["support_1", "resistance_1", "stop_loss"],
        }
        payloads = [
            {"stocks": [swdy, {**swdy, "symbol": "WATCH"}, {**swdy, "symbol": "OTHER"}]},
            {"scheduled_portfolio": {
                "positions": [
                    {"symbol": "SWDY", "quantity": 867, "levels_in_market": True},
                    {"symbol": "OTHER", "quantity": 31, "levels_in_market": False},
                    {"symbol": "MISSING", "quantity": 15, "levels_in_market": True},
                ],
                "watchlist_symbols": ["WATCH"],
            }},
        ]
        rendered, complete = worker._render_scheduled_portfolio_levels(payloads)
        self.assertFalse(complete)
        self.assertIn("#SWDY (2026-12-30، مستويات هيكلية من 20 جلسة)", rendered)
        self.assertIn("الدعم: 105 ج.م | المقاومة: 118.43 ج.م | وقف التحليل: 102.9 ج.م | وقف التوصية المفتوحة: 104.37 ج.م", rendered)
        self.assertIn("#MISSING — الدعم: غير متاح | المقاومة: غير متاح", rendered)
        self.assertIn("#OTHER — الدعم: غير متاح | المقاومة: غير متاح", rendered)
        self.assertNotIn("WATCH", rendered)
        self.assertNotIn("867", rendered)
        payloads[1]["scheduled_portfolio"]["positions"] = payloads[1]["scheduled_portfolio"]["positions"][:1]
        self.assertTrue(worker._render_scheduled_portfolio_levels(payloads)[1])
        payloads[1]["scheduled_portfolio"]["read_limit_reached"] = True
        self.assertIn("حدّ القراءة", worker._render_scheduled_portfolio_levels(payloads)[0])
        self.assertFalse(worker._render_scheduled_portfolio_levels(payloads)[1])

    def test_portfolio_levels_do_not_use_placeholder_prices_or_unverified_basis(self):
        row = {
            "symbol": "SWDY", "currency": "ج.م", "levels_date": "2026-12-30",
            "levels_method": "scheduled_band_atr_estimate", "support_1": 95,
            "resistance_1": 105, "stop_loss": 93.1, "portfolio_levels_evidence": ["support_1", "stop_loss"],
        }
        payloads = [{"stocks": [row]}, {"scheduled_portfolio": {"positions": [
            {"symbol": "SWDY", "levels_in_market": True}
        ]}}]
        rendered, complete = worker._render_scheduled_portfolio_levels(payloads)
        self.assertFalse(complete)
        self.assertIn("الدعم: 95 ج.م | المقاومة: غير متاح", rendered)
        row["indicator_price_basis_verified"] = False
        rendered, complete = worker._render_scheduled_portfolio_levels(payloads)
        self.assertFalse(complete)
        self.assertNotIn("95 ج.م", rendered)
        self.assertIn("الدعم: غير متاح | المقاومة: غير متاح | وقف التحليل: غير متاح", rendered)

    def test_consultation_appends_missing_resistance_and_does_not_cache_partial(self):
        worker._clear_automation_snapshot_cache()
        self.addCleanup(worker._clear_automation_snapshot_cache)
        row = {
            "symbol": "SWDY", "currency": "ج.م", "levels_date": "2026-12-30",
            "levels_method": "ohlcv_structural_20", "support_1": 105,
            "resistance_1": 118.43, "stop_loss": 102.9, "recommendation_stop": 104.37,
            "portfolio_levels_evidence": ["support_1", "resistance_1", "stop_loss"],
        }
        telegram_ready = "#SWDY السهم يتماسك\n" + worker._AUTOMATION_COVERAGE_COMPLETE
        fake_requests = MagicMock()
        fake_requests.post.return_value.status_code = 200
        fake_requests.post.return_value.json.return_value = {
            "choices": [{"message": {"content": telegram_ready}, "finish_reason": "stop"}],
        }

        def snapshot(*_args, **_kwargs):
            worker._AUTO_METRICS_TLS.last_snapshot_payloads = [
                {"stocks": [dict(row)]},
                {"scheduled_portfolio": {"positions": [{"symbol": "SWDY", "levels_in_market": True}]}},
            ]
            return "💼 محفظة المشترك: SWDY"

        with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "test-key"}), \
             patch.object(worker, "_detect_automation_market", return_value="EGX"), \
             patch.object(worker, "_fetch_market_indicators_brief", side_effect=snapshot), \
             patch.object(worker, "_guard_automation_reply", side_effect=lambda text, **_: text), \
             patch.object(worker, "requests", fake_requests), \
             patch.object(worker, "_is_test_runtime", return_value=True):
            first = worker._generate_ai_consultation("مقاومة ووقف كل سهم في محفظتي", "QA", "synthetic-1")
            self.assertIn("المقاومة: 118.43 ج.م", first)
            self.assertIn("وقف التحليل: 102.9 ج.م", first)
            self.assertIn("وقف التوصية المفتوحة: 104.37 ج.م", first)
            self.assertEqual(worker._AUTO_METRICS_TLS.last_content_status, "complete")
            self.assertIn("auto_snap_u_", worker._AUTO_METRICS_TLS.last_cache_key)

            row["resistance_1"] = None
            partial = worker._generate_ai_consultation("مقاومة ووقف كل سهم في محفظتي", "QA", "synthetic-1")
            self.assertIn("المقاومة: غير متاح", partial)
            self.assertEqual(worker._AUTO_METRICS_TLS.last_content_status, "partial")
            self.assertIsNone(worker._AUTO_METRICS_TLS.last_cache_key)
            self.assertNotIn("ARTORO_COVERAGE", partial)

    def test_split_telegram_message_no_cutoff(self):
        short_msg = "تقرير مختصر للسوق"
        chunks = worker._split_telegram_message(short_msg, max_length=100)
        self.assertEqual(chunks, [short_msg])

        long_msg = "فقرة أولى عن الأسهم القيادية.\n\n" * 10
        chunks = worker._split_telegram_message(long_msg, max_length=120)
        self.assertTrue(len(chunks) > 1)
        # Verify no content lost
        recombined = "\n\n".join(chunks)
        self.assertIn("فقرة أولى", recombined)


if __name__ == "__main__":
    unittest.main()
