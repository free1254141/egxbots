import os
from unittest.mock import MagicMock, patch

import api.daily_report_dispatch as daily_report_dispatch


def test_multipart_telegram_send_uses_relay_first_for_all_parts():
    split_marker = "🎯 <b>سادساً: رادار الإجماع الخوارزمي"
    long_head = ("• <b>COMI</b>: كوبون 1.00 ج.م\n" * 120).strip()
    long_tail = ("• <b>HRHO</b>: إشارة توافق خوارزمي\n" * 30).strip()
    html = f"{long_head}\n{split_marker}</b>\n{long_tail}"
    assert len(long_head) < 4000 < len(html)

    calls = []

    def fake_post(url, json=None, timeout=None, allow_redirects=None):
        calls.append((url, json))
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {"ok": True, "result": {"message_id": 100 + len(calls)}}
        return resp

    with patch.dict(
        os.environ,
        {
            "ARTORO_AI_BOT": "bot-secret",
            "TELEGRAM_RELAY_URL": "https://relay.example.test/functions/v1/telegram-relay",
        },
        clear=False,
    ), patch("api.daily_report_dispatch.requests.post", side_effect=fake_post):
        ok, msg_id = daily_report_dispatch._telegram_send(
            "-1003906516349",
            html,
            [[{"text": "btn", "url": "https://egxbots.com"}]],
        )

    assert ok is True
    assert msg_id == 102
    assert len(calls) == 2
    assert calls[0][0].startswith("https://relay.example.test/")
    assert calls[1][0].startswith("https://relay.example.test/")
    assert "reply_markup" not in calls[0][1]
    assert "reply_markup" in calls[1][1]
    assert calls[1][1]["text"].startswith(split_marker)


def test_multipart_telegram_send_aborts_part2_if_part1_fails():
    split_marker = "🎯 <b>سادساً: رادار الإجماع الخوارزمي"
    long_head = ("• <b>COMI</b>: سطر طويل نسبياً للاختبار\n" * 160).strip()
    html = f"{long_head}\n{split_marker}</b>\n• <b>HRHO</b>"
    called_texts = []

    def always_fail(url, json=None, timeout=None, allow_redirects=None):
        called_texts.append(json["text"][:30])
        resp = MagicMock()
        resp.status_code = 403
        resp.json.return_value = {"ok": False, "description": "relay blocked"}
        return resp

    with patch.dict(
        os.environ,
        {
            "ARTORO_AI_BOT": "bot-secret",
            "TELEGRAM_RELAY_URL": "https://relay.example.test/functions/v1/telegram-relay",
        },
        clear=False,
    ), patch("api.daily_report_dispatch.requests.post", side_effect=always_fail), patch(
        "api.daily_report_dispatch.time.sleep", return_value=None
    ):
        ok, msg_id = daily_report_dispatch._telegram_send("-1003906516349", html, [])

    assert ok is False
    # Telegram's error text is surfaced in the result, not swallowed.
    assert msg_id["error"] == "relay blocked"
    assert all(not t.startswith(split_marker[:10]) for t in called_texts)


def test_split_telegram_html_without_marker_splits_cleanly_on_newlines():
    line = "• <b>TEST</b> (شركة تجريبية): بيانات <code>2026-11-22</code>\n"
    text = (line * 95).strip()
    assert len(text) > 4000
    chunks = daily_report_dispatch._split_telegram_html(text, "NON_EXISTENT", max_len=4000)
    assert len(chunks) >= 2
    assert all(len(c) <= 4000 for c in chunks)
    assert all(c.endswith("</code>") for c in chunks)


def test_dynamic_html_fields_are_escaped():
    s = {
        "disclosures": [
            {
                "symbol": "A&B",
                "disclosure_type": "material_event",
                "title": "صفقة استحواذ <10% & زيادة رأس المال",
            }
        ],
        "dividends": [
            {
                "symbol": "C<D",
                "name_ar": "شركة س & ص",
                "amount": 1.25,
                "currency_ar": "ج.م",
                "yield_pct": 5.5,
                "ex_date": "2026-11-25",
                "pay_date": "2026-11-29",
                "verdict_ar": "🟢 ممتاز & قوي <15x",
                "pe_ratio": 10.0,
                "roe_pct": 20.0,
                "fund_score": 80,
            }
        ],
    }
    disc_out = daily_report_dispatch._disclosures_lines(s)
    div_out = daily_report_dispatch._dividends_lines(s)
    assert "A&amp;B" in disc_out and "&lt;10% &amp; زيادة" in disc_out
    assert "C&lt;D" in div_out and "شركة س &amp; ص" in div_out and "&amp; قوي &lt;15x" in div_out


def test_run_daily_report_dispatch_reports_partial_failure():
    fake_client = MagicMock()
    today = daily_report_dispatch._cairo_today()
    perf = {"asOf": today, "review": {"unusual": []}}
    traps = {"asOf": today, "bearTraps": [{"symbol": "HRHO"}], "bullTraps": []}

    with patch.object(daily_report_dispatch, "_load_snapshots", return_value=(perf, traps)), patch.object(
        daily_report_dispatch, "_load_disclosures", return_value=[]
    ), patch.object(daily_report_dispatch, "_load_upcoming_dividends_with_financials", return_value=[]), patch.object(
        daily_report_dispatch, "build_vip_html", return_value="VIP"
    ), patch.object(
        daily_report_dispatch, "build_free_telegram_html", return_value="FREE"
    ), patch.object(
        daily_report_dispatch, "_delivery_marker", return_value=None
    ), patch.object(
        daily_report_dispatch, "_mark_done"
    ) as mock_mark, patch.object(
        daily_report_dispatch,
        "_telegram_send",
        side_effect=[(False, None), (True, 3639)],
    ), patch.dict(
        os.environ, {"DAILY_PROMO_EMAILS_ENABLED": "0"}, clear=False
    ):
        res = daily_report_dispatch.run_daily_report_dispatch(fake_client, dry_run=False)

    assert res["status"] == "partial_failure"
    assert res["failed_channels"] == ["vip_telegram"]
    assert res["channels"]["vip_telegram"] == {"ok": False, "info": None}
    assert res["channels"]["free_telegram"] == {"ok": True, "info": 3639}
    mock_mark.assert_called_once_with(fake_client, "free_telegram", today, {"info": 3639})


def _consensus_fixture(disclosure, *, corroborated=False):
    from types import SimpleNamespace

    from jobs import send_vip_telegram_daily_report as report

    # Patch every DB table access; the formatter never sends a message.
    db = MagicMock()
    query = MagicMock()
    for method in ("select", "eq", "order", "limit", "in_"):
        getattr(query, method).return_value = query
    query.execute.return_value = SimpleNamespace(data=[])
    db.table.return_value = query
    trap = {"symbol": "SWDY", "keyLevel": 107.0, "conviction": 88.0}
    unusual = [{"symbol": "SWDY", "relativeVolume": 2.0, "intradayHighPct": 1.5}]
    with patch.object(report, "supabase", db), patch.object(report.requests, "post") as send:
        rows = disclosure if isinstance(disclosure, list) else [disclosure]
        html = report.build_consensus_section("2026-12-16", [trap] if corroborated else [], unusual, rows)
    send.assert_not_called()
    return html


def _grounded_swdy(*, action="sell", verified=True, transaction_status="executed", sentiment="bullish"):
    return {
        "id": "11111111-1111-4111-8111-111111111111",
        "symbol": "SWDY",
        "title": "إفصاح السويدي إليكتريك",
        "action_type": action,
        "shares_count": 53_483_893,
        "sentiment": sentiment,
        "source_url": "https://apigateway.adx.ae/adx/cdn/1.0/content/download/6334704",
        "metadata": {
            "grounded_disclosure": {
                "status": "verified" if verified else "needs_review",
                "transaction_status": transaction_status,
            }
        },
    }


def test_swdy_verified_sell_does_not_promote_candidate_and_is_displayed_as_context():
    sale = _grounded_swdy()
    assert _consensus_fixture(sale) == ""
    headlines = _grounded_swdy(action="buy", verified=False)
    html = _consensus_fixture([headlines, sale], corroborated=True)
    assert "توافق أدوات المنصة (2 أدوات)" in html
    assert "⚠️ <b>سياق الإفصاحات:</b> بيع منفّذ (53,483,893 سهم)" in html
    assert "✅ رادار الإفصاحات" not in html
    daily = daily_report_dispatch._disclosures_lines({"disclosures": [sale]})
    assert "بيع منفّذ (53,483,893 سهم)" in daily
    assert f'href="https://egxbots.com/api/disclosures/pdf/{sale["id"]}"' in daily
    assert sale["source_url"] not in daily


def test_only_verified_non_neutral_executed_buy_adds_positive_disclosure_vote():
    for disclosure in (
        _grounded_swdy(action="buy", verified=False),
        _grounded_swdy(action="buy", transaction_status="proposed"),
        _grounded_swdy(action="buy", sentiment="neutral"),
        _grounded_swdy(action="buy", sentiment=None),
        _grounded_swdy(action="general"),
    ):
        assert _consensus_fixture(disclosure) == ""
        assert "✅ رادار الإفصاحات" not in _consensus_fixture(disclosure, corroborated=True)

    buy = _grounded_swdy(action="buy")
    assert "✅ رادار الإفصاحات — شراء منفّذ" in _consensus_fixture(buy)


def test_unverified_disclosure_does_not_render_legacy_amount_or_unsafe_link():
    row = _grounded_swdy(verified=False)
    row["source_url"] = 'javascript:alert("x")'
    html = daily_report_dispatch._disclosures_lines({"disclosures": [row]})
    assert "غير متحقق منه" in html
    assert "53,483,893" not in html
    assert "javascript:" not in html


def test_grounded_report_gate_is_opt_in_for_legacy_rows(monkeypatch):
    legacy = _grounded_swdy(sentiment="bearish")
    legacy.pop("metadata")
    monkeypatch.delenv("EGX_GROUNDED_DISCLOSURES_REPORT", raising=False)
    assert "✅ رادار الإفصاحات — بيع داخلي (53,483,893 سهم)" in _consensus_fixture(legacy)
    assert "🔴" in daily_report_dispatch.disclosure_report_lines([legacy])
    assert "إفصاح غير متحقق" not in daily_report_dispatch.disclosure_report_lines([legacy])

    monkeypatch.setenv("EGX_GROUNDED_DISCLOSURES_REPORT", "off")
    assert "✅ رادار الإفصاحات — بيع داخلي" in _consensus_fixture(legacy)
    monkeypatch.setenv("EGX_GROUNDED_DISCLOSURES_REPORT", "verified")
    assert _consensus_fixture(legacy) == ""
    assert "إفصاح غير متحقق" in daily_report_dispatch.disclosure_report_lines([legacy])


def test_grounded_report_accepts_only_official_source_not_just_https():
    item = _grounded_swdy(action="buy")
    item["metadata"]["grounded_disclosure"]["source_url"] = "https://random.example/filing.pdf"
    assert _consensus_fixture(item) == ""
    assert "غير متحقق منه" in daily_report_dispatch.disclosure_report_lines([item])
    assert "href=\"https://random.example/filing.pdf\"" not in daily_report_dispatch.disclosure_report_lines([item])

    official = _grounded_swdy()["source_url"]
    item["source_url"], item["metadata"]["grounded_disclosure"]["source_url"] = "https://news.example/story", official
    report = daily_report_dispatch.disclosure_report_lines([item])
    assert f'href="https://egxbots.com/api/disclosures/pdf/{item["id"]}"' in report
    assert official not in report
    assert "news.example" not in report



def test_standalone_disclosure_section_renders_all_rows_returned_by_loader(monkeypatch):
    from types import SimpleNamespace

    from jobs import send_vip_telegram_daily_report as standalone

    class EmptyCache:
        def __getattr__(self, _name):
            return lambda *args, **kwargs: self

        def execute(self):
            return SimpleNamespace(data=[])

    monkeypatch.delenv("EGX_GROUNDED_DISCLOSURES_REPORT", raising=False)
    monkeypatch.setattr(standalone, "_init_supabase", lambda: None)
    monkeypatch.setattr(standalone, "supabase", EmptyCache())
    monkeypatch.setattr(standalone, "build_consensus_section", lambda *args: "")
    rows = [dict(symbol=f"ROW_{i}", action_type="sell") for i in range(6)]
    monkeypatch.setattr(standalone, "load_recent_disclosures", lambda **kwargs: rows)
    report = standalone.build_vip_report_html()
    assert all(f"<b>{row['symbol']}</b>" in report for row in rows)


def _assert_balanced_telegram_html(chunk, max_len):
    import re

    assert len(chunk) <= max_len
    assert not re.search(r"<[^>]*$", chunk), f"chunk ends inside a tag: {chunk[-40:]!r}"
    stack = []
    for match in re.finditer(r"</?([A-Za-z][A-Za-z0-9-]*)(?:\s[^<>]*)?/?>", chunk):
        raw, name = match.group(0), match.group(1).lower()
        if raw.startswith("</"):
            assert stack and stack[-1] == name, f"unmatched </{name}> in {chunk[:80]!r}"
            stack.pop()
        elif not raw.endswith("/>"):
            stack.append(name)
    assert not stack, f"unclosed tags {stack} in {chunk[:80]!r}"


def test_split_long_blockquote_crossing_limit_stays_balanced():
    lines = "\n".join(
        f"سطر {i} <b>COMI</b> كوبون <code>2026-12-{i % 28 + 1:02d}</code> <i>ملحوظة مهمة</i>"
        for i in range(200)
    )
    html = (
        "👑 <b>تقرير VIP</b>\n"
        f"<blockquote>{lines}</blockquote>\n"
        'خاتمة <a href="https://egxbots.com/pricing">رابط الباقات</a>'
    )
    chunks = daily_report_dispatch._split_telegram_html(html, "NON_EXISTENT", max_len=1000)
    assert len(chunks) > 2
    for chunk in chunks:
        _assert_balanced_telegram_html(chunk, 1000)
    # The blockquote is closed at each cut and re-opened in the next part.
    assert chunks[0].endswith("</blockquote>")
    assert chunks[1].startswith("<blockquote>")
    joined_plain = daily_report_dispatch._strip_telegram_html("\n".join(chunks))
    for i in range(200):
        assert f"سطر {i} " in joined_plain


def test_split_single_huge_line_inside_nested_tags_stays_balanced():
    html = "<blockquote><b>" + ("كلمة " * 3000) + "</b></blockquote>"
    chunks = daily_report_dispatch._split_telegram_html(html, "NON_EXISTENT", max_len=4000)
    assert len(chunks) >= 2
    for chunk in chunks:
        _assert_balanced_telegram_html(chunk, 4000)
    assert chunks[0].endswith("</b></blockquote>")
    assert chunks[1].startswith("<blockquote><b>")


def test_split_marker_inside_open_blockquote_stays_balanced():
    marker = "🎯 <b>سادساً: رادار الإجماع الخوارزمي"
    html = "<blockquote>" + ("أ " * 2500) + f"\n{marker}</b>\n" + ("ب " * 2500) + "</blockquote>"
    chunks = daily_report_dispatch._split_telegram_html(html, marker, max_len=4000)
    assert len(chunks) >= 2
    for chunk in chunks:
        _assert_balanced_telegram_html(chunk, 4000)


def test_telegram_parse_error_falls_back_once_to_plain_text_without_retry():
    calls = []

    def fake_post(url, json=None, timeout=None, allow_redirects=None):
        calls.append((url, dict(json)))
        resp = MagicMock()
        if len(calls) == 1:
            resp.status_code = 400
            resp.json.return_value = {
                "ok": False,
                "error_code": 400,
                "description": "Bad Request: can't parse entities: Unsupported start tag",
            }
        else:
            resp.status_code = 200
            resp.json.return_value = {"ok": True, "result": {"message_id": 777}}
        return resp

    with patch.dict(
        os.environ,
        {
            "ARTORO_AI_BOT": "bot-secret",
            "TELEGRAM_RELAY_URL": "https://relay.example.test/functions/v1/telegram-relay",
        },
        clear=False,
    ), patch("api.daily_report_dispatch.requests.post", side_effect=fake_post), patch(
        "api.daily_report_dispatch.time.sleep", return_value=None
    ):
        ok, info = daily_report_dispatch._telegram_send(
            "-1003906516349",
            "<blockquote>تقرير <b>VIP</b> &amp; إفصاحات</blockquote>",
            [[{"text": "btn", "url": "https://egxbots.com"}]],
        )

    assert ok is True
    assert info == 777
    # Exactly one HTML attempt (no retry of the same rejected text on the
    # second base) plus exactly one plain-text fallback.
    assert len(calls) == 2
    assert calls[0][1]["parse_mode"] == "HTML"
    assert "parse_mode" not in calls[1][1]
    assert "<" not in calls[1][1]["text"] and ">" not in calls[1][1]["text"]
    assert "تقرير VIP & إفصاحات" in calls[1][1]["text"]
    assert "reply_markup" in calls[1][1]


def test_telegram_parse_error_and_plain_failure_surface_telegram_error_text():
    descriptions = [
        "Bad Request: can't parse entities: Unclosed start tag",
        "Bad Request: chat not found",
    ]
    calls = []

    def fake_post(url, json=None, timeout=None, allow_redirects=None):
        calls.append(dict(json))
        resp = MagicMock()
        resp.status_code = 400
        resp.json.return_value = {
            "ok": False,
            "error_code": 400,
            "description": descriptions[len(calls) - 1],
        }
        return resp

    with patch.dict(
        os.environ,
        {"ARTORO_AI_BOT": "bot-secret", "TELEGRAM_RELAY_URL": "https://api.telegram.org"},
        clear=False,
    ), patch("api.daily_report_dispatch.requests.post", side_effect=fake_post), patch(
        "api.daily_report_dispatch.time.sleep", return_value=None
    ):
        ok, info = daily_report_dispatch._telegram_send(
            "-1003906516349", "<blockquote>تقرير VIP</blockquote>", []
        )

    assert ok is False
    assert len(calls) == 2  # HTML once + plain once, no same-text retries
    assert info["error"] == "Bad Request: chat not found"
    assert info["parse_error"] == descriptions[0]
    assert info["error_code"] == 400


def test_telegram_non_parse_400_is_not_retried_and_error_is_surfaced():
    calls = []

    def fake_post(url, json=None, timeout=None, allow_redirects=None):
        calls.append(dict(json))
        resp = MagicMock()
        resp.status_code = 400
        resp.json.return_value = {
            "ok": False,
            "error_code": 400,
            "description": "Bad Request: chat not found",
        }
        return resp

    with patch.dict(
        os.environ,
        {
            "ARTORO_AI_BOT": "bot-secret",
            "TELEGRAM_RELAY_URL": "https://relay.example.test/functions/v1/telegram-relay",
        },
        clear=False,
    ), patch("api.daily_report_dispatch.requests.post", side_effect=fake_post), patch(
        "api.daily_report_dispatch.time.sleep", return_value=None
    ):
        ok, info = daily_report_dispatch._telegram_send("-1003906516349", "<b>تقرير</b>", [])

    assert ok is False
    assert len(calls) == 1
    assert info["error"] == "Bad Request: chat not found"


def _response(status, data):
    response = MagicMock(status_code=status)
    response.json.return_value = data
    return response


def test_rate_limit_is_not_replayed_on_another_base():
    reply = _response(429, {"ok": False, "error_code": 429, "parameters": {"retry_after": 32}})
    with patch.object(daily_report_dispatch.requests, "post", return_value=reply) as post:
        accepted, _, error = daily_report_dispatch._post_telegram_payload(
            "fake", ["https://relay.example.test", "https://telegram.example.test"], {}, "rate-limited"
        )
    assert accepted is False
    assert error["retry_after"] == 32
    assert not error["delivery_uncertain"]
    assert post.call_count == 1


def test_non_authoritative_success_receipts_remain_unconfirmed_and_stop():
    fixtures = [
        _response(200, {"ok": True, "relay": "telegram"}),
        _response(200, {"ok": True, "result": {"message_id": True}}),
        _response(502, {"ok": False, "error": "upstream timeout"}),
        daily_report_dispatch.requests.exceptions.ReadTimeout(),
    ]
    for fixture in fixtures:
        with patch.object(daily_report_dispatch.requests, "post", side_effect=[fixture]) as post:
            accepted, msg_id, error = daily_report_dispatch._post_telegram_payload(
                "fake", ["https://relay.example.test", "https://telegram.example.test"], {}, "ambiguous"
            )
        assert accepted is False and msg_id is None and error["delivery_uncertain"]
        assert post.call_count == 1


def test_connect_timeout_can_fallback_because_no_delivery_was_attempted():
    reply = _response(200, {"ok": True, "result": {"message_id": 123}})
    with patch.object(daily_report_dispatch.requests, "post", side_effect=[
        daily_report_dispatch.requests.exceptions.ConnectTimeout(), reply,
    ]) as post:
        result = daily_report_dispatch._post_telegram_payload(
            "fake", ["https://relay.example.test", "https://telegram.example.test"], {}, "connect-timeout"
        )
    assert result == (True, 123, None)
    assert len(post.call_args_list) == 2
    assert all(call.kwargs["allow_redirects"] is False for call in post.call_args_list)


def test_partial_vip_delivery_holds_same_day_replay_without_blocking_free():
    from datetime import date, timedelta
    from types import SimpleNamespace

    today = daily_report_dispatch._cairo_today()
    following_day = (date.fromisoformat(today) + timedelta(days=1)).isoformat()
    perf = {"asOf": today, "review": {"unusual": []}}
    traps = {"asOf": today, "bearTraps": [{"symbol": "HRHO"}], "bullTraps": []}
    reports = {"VIP": "<b>" + "تقرير طويل " * 900 + "</b>", "FREE": "<b>ملخص</b>"}
    # Marker persistence uses the real query/upsert code against an in-memory DB.
    markers = {}

    class FakeDB:
        def table(self, name):
            assert name == "bot_states"
            return self

        def select(self, *args):
            return self

        def eq(self, _column, value):
            self.marker = value
            return self

        def limit(self, _n):
            return self

        def upsert(self, row, **kwargs):
            self.marker = row["bot_id"]
            markers[self.marker] = row["state"]
            return self

        def execute(self):
            state = markers.get(self.marker)
            return SimpleNamespace(data=[{"state": state}] if state else [])

    responses = [
        _response(200, {"ok": True, "result": {"message_id": 101}}),
        _response(502, {"ok": False, "error": "uncertain relay state"}),
        _response(200, {"ok": True, "result": {"message_id": 102}}),
        _response(200, {"ok": True, "result": {"message_id": 201}}),
        _response(200, {"ok": True, "result": {"message_id": 202}}),
        _response(200, {"ok": True, "result": {"message_id": 203}}),
        _response(200, {"ok": True, "result": {"message_id": 204}}),
    ]
    with patch.object(daily_report_dispatch, "_load_snapshots", return_value=(perf, traps)), patch.object(
        daily_report_dispatch, "_load_disclosures", return_value=[]
    ), patch.object(daily_report_dispatch, "_load_upcoming_dividends_with_financials", return_value=[]), patch.object(
        daily_report_dispatch, "build_vip_html", return_value=reports["VIP"]
    ), patch.object(daily_report_dispatch, "build_free_telegram_html", return_value=reports["FREE"]), patch.dict(
        os.environ, {"ARTORO_AI_BOT": "fake", "DAILY_PROMO_EMAILS_ENABLED": "0"},
    ), patch.dict(
        "sys.modules", {"api.artoro_native_push": SimpleNamespace(notify_daily_report=lambda *a, **k: {"status": "disabled"})}
    ), patch.object(daily_report_dispatch.requests, "post", side_effect=responses) as post:
        first = daily_report_dispatch.run_daily_report_dispatch(FakeDB())
        again = daily_report_dispatch.run_daily_report_dispatch(FakeDB())
        assert post.call_count == 3
        perf["asOf"] = traps["asOf"] = following_day
        with patch.object(daily_report_dispatch, "_cairo_today", return_value=following_day):
            tomorrow = daily_report_dispatch.run_daily_report_dispatch(FakeDB())
    vip_info = first["channels"]["vip_telegram"]["info"]
    assert first["status"] == again["status"] == "partial_failure"
    assert vip_info["accepted_message_ids"] == [101] and vip_info["delivery_uncertain"]
    assert first["channels"]["free_telegram"]["info"] == 102
    assert again["channels"]["vip_telegram"]["status"] == "delivery_review_required"
    assert again["channels"]["free_telegram"] == "already_sent"
    assert tomorrow["status"] == "completed" and tomorrow["channels"]["vip_telegram"]["ok"]
    assert post.call_count == 7
