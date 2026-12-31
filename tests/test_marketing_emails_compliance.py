"""Offline compliance & pricing-split verification tests for all promotional/lifecycle emails."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from html import unescape
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import api.daily_report_dispatch as daily_report_dispatch
import api.marketing_lifecycle as ml
import jobs.send_failed_payment_recovery as failed_recovery
import jobs.send_founders_emails as founders_emails
import jobs.send_founders_final_48h_emails as final_48h
import jobs.send_new_signups_welcome as new_signups

REPO_ROOT = Path(__file__).resolve().parents[1]

BANNED_COPY_TERMS = (
    "انستاباي",
    "إنستاباي",
    "instapay",
    "01024359100",
    "200 ج.م",
    "استشارة شهرياً",
    "استشارة شهريا",
    "المستشار المالي",
    "المستشار الذكي",
    "الصفقات القصيرة",
    "صفقات وتوصيات",
    "قناة التوصيات",
    "مربحة",
)


def _assert_clean_copy(text: str) -> None:
    # "1,200 ج.م" is the fixed 12-month Founders 100 rate and shares digits with banned "200 ج.م"
    lowered = text.replace("1,200 ج.م", "1200 EGP").lower()
    for term in BANNED_COPY_TERMS:
        assert term.lower() not in lowered, f"Forbidden term {term!r} found in email copy"


class _FakeTableQuery:
    def __init__(self, rows_provider):
        self._rows_provider = rows_provider
        self._filters = {}
        self._in_filters = {}

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, col, val):
        self._filters[col] = val
        return self

    def in_(self, col, vals):
        self._in_filters[col] = set(vals)
        return self

    def gte(self, *_args, **_kwargs):
        return self

    def gt(self, *_args, **_kwargs):
        return self

    def lte(self, *_args, **_kwargs):
        return self

    def lt(self, *_args, **_kwargs):
        return self

    def order(self, *_args, **_kwargs):
        return self

    def limit(self, *_args, **_kwargs):
        return self

    def maybe_single(self):
        self._single = True
        return self

    def insert(self, _row):
        return self

    def update(self, _fields):
        return self

    def execute(self):
        data = self._rows_provider(self._filters, self._in_filters)
        if getattr(self, "_single", False):
            return SimpleNamespace(data=data[0] if isinstance(data, list) and data else (data or {}))
        return SimpleNamespace(data=data)


class _FakeMarketingDB:
    def __init__(self, *, orders=None, active_subs=None, trials=None, profile=None):
        self.orders = orders or []
        self.active_subs = active_subs or []
        self.trials = trials or []
        self.profile = profile or {"display_name": "عميل تجريبي"}

    def table(self, name: str):
        if name == "local_payment_orders":
            return _FakeTableQuery(lambda _f, _in: self.orders)
        if name == "subscriptions":
            def _sub_rows(filters, in_filters):
                uid = filters.get("user_id")
                allowed_plans = in_filters.get("plan_id")
                return [
                    s for s in self.active_subs
                    if (uid is None or s.get("user_id") == uid)
                    and (allowed_plans is None or s.get("plan_id") in allowed_plans)
                ]
            return _FakeTableQuery(_sub_rows)
        if name == "subscription_trials":
            return _FakeTableQuery(lambda _f, _in: self.trials)
        if name == "profiles":
            return _FakeTableQuery(lambda _f, _in: [self.profile])
        return _FakeTableQuery(lambda _f, _in: [])


def test_tiers_summary_html_regular_and_founders():
    regular = ml._build_tiers_summary_html(135, None)
    for snippet in ("100 ج.م", "135 ج.م", "675 ج.م", "1,215 ج.م", "25%", "EasyKash", "3D Secure"):
        assert snippet in regular
    _assert_clean_copy(regular)

    founder_50 = ml._build_tiers_summary_html(50, 50)
    for snippet in ("50 ج.م/شهر", "300 ج.م", "600 ج.م", "135 ج.م", "سعر ثابت بدون خصم مدة إضافي", "EasyKash"):
        assert snippet in founder_50
    _assert_clean_copy(founder_50)

    founder_100 = ml._build_tiers_summary_html(100, 100)
    for snippet in ("100 ج.م/شهر", "600 ج.م", "1,200 ج.م", "135 ج.م", "سعر ثابت بدون خصم مدة إضافي", "EasyKash"):
        assert snippet in founder_100
    _assert_clean_copy(founder_100)


def test_abandoned_checkout_tailored_and_skips_active_split_tiers():
    fake_db = _FakeMarketingDB(
        orders=[
            {"id": "ord-chat", "user_id": "u-chat", "plan_id": "chat_only"},
            {"id": "ord-vip", "user_id": "u-vip", "plan_id": "vip_only"},
            {"id": "ord-pro", "user_id": "u-pro", "plan_id": "pro"},
            {"id": "ord-skip", "user_id": "u-paid-chat", "plan_id": "pro"},
        ],
        active_subs=[
            {"id": "sub-1", "user_id": "u-paid-chat", "plan_id": "chat_only", "status": "active"},
        ],
    )
    sent = []

    def fake_send(email, subject, html, out=None):
        sent.append((email, subject, html))
        return True

    def fake_offer(uid):
        return (50, 50, "2027-01-15") if uid == "u-pro" else (135, None, None)

    with (
        patch.object(ml, "supabase", fake_db),
        patch.object(ml, "has_recent_message", return_value=False),
        patch.object(ml, "is_user_unsubscribed", return_value=False),
        patch.object(ml, "get_user_email", side_effect=lambda uid: f"{uid}@example.com"),
        patch.object(ml, "_resolve_user_pro_offer", side_effect=fake_offer),
        patch.object(ml, "send_resend_email", side_effect=fake_send),
        patch.object(ml, "record_marketing_message"),
    ):
        count = ml.process_abandoned_checkouts()

    assert count == 3
    sent_by_email = {e: (s, h) for e, s, h in sent}
    assert "u-paid-chat@example.com" not in sent_by_email

    chat_subj, chat_html = sent_by_email["u-chat@example.com"]
    assert "100 ج.م" in chat_subj
    assert "plan%3Dchat_only" in chat_html or "plan=chat_only" in chat_html
    assert "EasyKash" in chat_html
    _assert_clean_copy(chat_subj + chat_html)

    vip_subj, vip_html = sent_by_email["u-vip@example.com"]
    assert "100 ج.م" in vip_subj
    assert "plan%3Dvip_only" in vip_html or "plan=vip_only" in vip_html
    assert "EasyKash" in vip_html
    _assert_clean_copy(vip_subj + vip_html)

    pro_subj, pro_html = sent_by_email["u-pro@example.com"]
    assert "50 ج.م" in pro_subj
    assert "2027-01-15" in pro_html
    assert "300 ج.م" in pro_html and "600 ج.م" in pro_html
    _assert_clean_copy(pro_subj + pro_html)


def test_trial_lifecycle_emails_use_verified_actions_for_each_stage():
    fake_db = _FakeMarketingDB()
    sent = []
    now = datetime(2026, 11, 21, 12, tzinfo=timezone.utc)

    def fake_send(email, subject, html, out=None):
        sent.append((subject, html))
        return True

    with (
        patch.object(ml, "supabase", fake_db),
        patch.object(ml, "RESEND_API_KEY", "test-only-resend-key"),
        patch.object(ml, "datetime", wraps=datetime) as clock,
        patch.object(ml, "get_daily_sent_count", return_value=0),
        patch.object(ml, "is_user_unsubscribed", return_value=False),
        patch.object(ml, "get_user_email", return_value="trial@example.com"),
        patch.object(ml, "_trial_used_chat") as used_chat,
        patch.object(ml, "send_resend_email", side_effect=fake_send),
    ):
        clock.now.return_value = now
        for process, elapsed_hours, chatted in (
            (ml.process_trial_welcome, 1, False),
            (ml.process_trial_day1, 28, False),
            (ml.process_trial_day2, 40, True),
            (ml.process_trial_expiring, 60, False),
            (ml.process_trial_expiring, 60, True),
        ):
            start = now - timedelta(hours=elapsed_hours)
            # Production subscription_trials.user_id is a UUID; keyset scans validate it.
            fake_db.trials = [{"user_id": "11111111-1111-4111-8111-111111111111", "started_at": start.isoformat(),
                               "expires_at": (start + timedelta(days=3)).isoformat()}]
            used_chat.return_value = chatted
            assert process() == 1
        assert ml.process_trial_day2() == 0

    assert len(sent) == 5
    welcome, day1, day2, unused, used = [unescape(html) for _, html in sent]
    assert "to=%2Fchat%3Ffrom%3Dtrial_welcome%26prompt%3D" in welcome
    assert "to=%2Fchat%3Ffrom%3Dtrial_day1%26prompt%3D" in day1
    assert "to=%2Fprofile%3Ffrom%3Dtrial_day2%23portfolio" in day2
    assert "to=%2Fchat%3Ffrom%3Dtrial_expiring%26prompt%3D" in unused
    assert "c=trial_expiring%3Apricing" in unused
    assert "to=%2Fpricing%3Fplan%3Dchat_only%26months%3D1%26from%3Dtrial_expiring" in used
    assert "EasyKash" in used
    for subj, html in sent:
        _assert_clean_copy(subj + html)


def test_failed_payment_recovery_is_easykash_only_and_compliant():
    sent_emails = []
    sent_tg = []

    def fake_email(email, subject, html_body, out=None):
        sent_emails.append((subject, html_body))
        return True

    class _FakeResp:
        status_code = 200

        @staticmethod
        def json():
            return {"ok": True}

    def fake_tg_post(url, json=None, timeout=10):
        sent_tg.append(json["text"])
        return _FakeResp()

    with (
        patch.object(failed_recovery, "is_user_unsubscribed", return_value=False),
        patch.object(failed_recovery, "_resolve_user_pro_offer", return_value=(135, None, None)),
        patch.object(failed_recovery, "send_resend_email", side_effect=fake_email),
        patch.object(failed_recovery, "record_marketing_message") as mock_rec,
        patch.dict("os.environ", {"ARTORO_AI_BOT": "123:abc"}, clear=False),
        patch.object(failed_recovery.requests, "post", side_effect=fake_tg_post),
    ):
        assert failed_recovery.send_failed_payment_email("u1", "u1@example.com", "أحمد") is True
        assert failed_recovery.send_failed_payment_telegram(999, "أحمد") is True

    assert len(sent_emails) == 1
    assert len(sent_tg) == 1
    subj, html = sent_emails[0]
    for payload in (subj + html, sent_tg[0]):
        assert "EasyKash" in payload
        assert "3D Secure" in payload
        assert "100 ج.م" in payload and "135 ج.م" in payload
        _assert_clean_copy(payload)
    assert mock_rec.call_args.kwargs["metadata"]["campaign"] == "failed_payment_support_easykash"


def test_daily_report_dispatch_promo_copy():
    with patch("api.payment_common.current_pro_offer_copy", return_value=(135, False)):
        offer = daily_report_dispatch._offer_html()
        html = daily_report_dispatch.build_email_html(
            {
                "as_of": "2026-11-19",
                "top": {},
                "movers": [],
                "total": 0,
                "winners": 0,
                "bear": [],
                "bull": [],
                "unusual_stat": {},
                "springs_stat": {},
                "upthrusts_stat": {},
                "disclosures": [],
            },
            "https://egxbots.com/unsub",
            "https://egxbots.com",
        )
    for text in (offer, html):
        assert "100 ج.م" in text and "135 ج.م" in text
        assert "EasyKash" in text
        _assert_clean_copy(text)


def test_founders_and_signup_email_jobs_respect_50_100_135_matrix():
    captured = []

    def fake_send(email, subject, html, out=None):
        captured.append((subject, html))
        return True

    with (
        patch.object(founders_emails, "is_user_unsubscribed", return_value=False),
        patch.object(founders_emails, "has_recent_message", return_value=False),
        patch.object(founders_emails, "_safe_pro_price", return_value=135),
        patch.object(founders_emails, "send_resend_email", side_effect=fake_send),
        patch.object(founders_emails, "record_marketing_message"),
    ):
        with (
            patch.object(founders_emails, "is_user_eligible_for_50_egp_renewal", return_value=True),
            patch.object(founders_emails, "is_user_eligible_for_100_egp_renewal", return_value=False),
        ):
            assert founders_emails.send_renewal_reminder_email("u50", "u50@x.com", "أحمد", 2, "2026-11-25")
            assert founders_emails.send_expired_reactivation_email("u50", "u50@x.com", "أحمد", "2026-11-18")

        with (
            patch.object(founders_emails, "is_user_eligible_for_50_egp_renewal", return_value=False),
            patch.object(founders_emails, "is_user_eligible_for_100_egp_renewal", return_value=True),
        ):
            assert founders_emails.send_renewal_reminder_email("u100", "u100@x.com", "محمد", 2, "2026-11-25")

        with (
            patch.object(founders_emails, "is_user_eligible_for_50_egp_renewal", return_value=False),
            patch.object(founders_emails, "is_user_eligible_for_100_egp_renewal", return_value=False),
        ):
            assert founders_emails.send_renewal_reminder_email("u_chat", "c@x.com", "كريم", 2, "2026-11-25", plan_id="chat_only")
            assert founders_emails.send_renewal_reminder_email("u_vip", "v@x.com", "سارة", 2, "2026-11-25", plan_id="vip_only")
            assert founders_emails.send_founders_offer_email("u_free", "f@x.com", "طارق")

    with (
        patch.object(final_48h, "is_user_unsubscribed", return_value=False),
        patch.object(final_48h, "has_recent_message", return_value=False),
        patch.object(final_48h, "send_resend_email", side_effect=fake_send),
        patch.object(final_48h, "record_marketing_message"),
    ):
        assert final_48h.send_founders_final_48h_email("u48", "u48@x.com", "نادر", 12, True)

    with patch.object(new_signups, "_resolve_user_pro_offer", return_value=(135, None, None)):
        subj, html = new_signups.build_email("u_new", "new@x.com", "زياد")
        captured.append((subj, html))

    assert "50 ج.م" in captured[0][1] and "300 ج.م" in captured[0][1] and "600 ج.م" in captured[0][1]
    assert "50 ج.م" in captured[1][0] and "300 ج.م" in captured[1][1] and "600 ج.م" in captured[1][1]
    assert "100 ج.م" in captured[2][1] and "600 ج.م" in captured[2][1] and "1,200 ج.م" in captured[2][1]
    assert "الشات الذكي" in captured[3][0] and "100 ج.م" in captured[3][1]
    assert "تليجرام VIP" in captured[4][0] and "100 ج.م" in captured[4][1]
    for subj, html in captured:
        _assert_clean_copy(subj + html)


def test_static_campaign_dispatch_scripts_are_compliant():
    for rel_path in (
        "scripts/dispatch_winback_trial_campaign.py",
        "scripts/dispatch_filtered_founders_email.py",
        "jobs/send_high_intent_winback_campaign.py",
    ):
        text = (REPO_ROOT / rel_path).read_text(encoding="utf-8")
        _assert_clean_copy(text)
        assert "100 ج.م" in text
        assert "135 ج.م" in text
        assert "EasyKash" in text
        assert "FRA" in text


def test_personalized_trial_expiring_fast_nudge_portfolio_teaser_and_winback():
    import jobs.send_high_intent_winback_campaign as winback_job

    fake_db = _FakeMarketingDB(
        orders=[{"id": "ord-1", "user_id": "u-pending", "plan_id": "pro", "amount_egp": 150}],
        trials=[{"user_id": "u-trial", "started_at": "2026-11-29T00:00:00Z", "expires_at": "2026-12-02T23:00:00Z"}],
    )
    sent_items = []

    def fake_send(email, subject, html, out=None):
        if out is not None:
            out["provider_message_id"] = f"resend-{len(sent_items)}"
        sent_items.append((email, subject, html))
        return True

    sample_hl = {
        "chat_count": 12,
        "image_count": 2,
        "portfolio_positions": [{"symbol": "NIPH", "quantity": 100, "entry_price": 300.0, "status_price": 277.11}],
        "total_value": 27711.0,
        "top_pos_sym": "NIPH",
        "top_pos_weight_pct": 100.0,
        "top_symbols": ["NIPH", "COMI"],
        "snapshots": [
            {"symbol": "NIPH", "close": 277.11, "change_pct": -1.0, "rsi_14": 35.7, "above_ema50": False},
            {"symbol": "COMI", "close": 105.0, "change_pct": 1.2, "rsi_14": 54.0, "above_ema50": True},
        ],
    }

    with (
        patch.object(ml, "supabase", fake_db),
        patch.object(ml, "RESEND_API_KEY", "test-only-resend-key"),
        patch.object(ml, "datetime", wraps=datetime) as clock,
        patch.object(ml, "has_recent_message", return_value=False),
        patch.object(ml, "is_user_unsubscribed", return_value=False),
        patch.object(ml, "get_daily_sent_count", return_value=5),
        patch.object(ml, "get_user_email", side_effect=lambda uid: f"{uid}@example.com"),
        patch.object(ml, "_resolve_user_pro_offer", return_value=(135, None, None)),
        patch.object(ml, "_fetch_user_journey_highlights", return_value=sample_hl),
        patch.object(ml, "send_resend_email", side_effect=fake_send),
        patch.object(ml, "record_marketing_message"),
    ):
        clock.now.return_value = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)
        assert ml.process_trial_expiring() == 1
        assert ml.process_fast_checkout_nudge_15m() == 1

    # Portfolio teaser test with positions mock table
    pos_db = _FakeMarketingDB(
        orders=[],
        active_subs=[],
        trials=[],
    )
    orig_table = pos_db.table

    def _pos_table(name: str):
        if name == "positions":
            return _FakeTableQuery(lambda _f, _in: [{"user_id": "u-pos", "symbol": "NIPH", "quantity": 100, "entry_price": 300.0, "status_price": 277.11}])
        return orig_table(name)

    pos_db.table = _pos_table
    with (
        patch.object(ml, "supabase", pos_db),
        patch.object(ml, "has_recent_message", return_value=False),
        patch.object(ml, "is_user_unsubscribed", return_value=False),
        patch.object(ml, "get_daily_sent_count", return_value=5),
        patch.object(ml, "get_user_email", return_value="u-pos@example.com"),
        patch.object(ml, "_resolve_user_pro_offer", return_value=(135, None, None)),
        patch.object(ml, "_fetch_user_journey_highlights", return_value=sample_hl),
        patch.object(ml, "send_resend_email", side_effect=fake_send),
        patch.object(ml, "record_marketing_message"),
    ):
        assert ml.process_portfolio_risk_teaser(max_users=5) == 1

    assert len(sent_items) == 3
    assert "NIPH" not in sent_items[0][1]
    assert "to=%2Fchat%3Ffrom%3Dtrial_expiring%26prompt%3D" in sent_items[0][2]
    assert "EasyKash" in sent_items[1][2] and "3D Secure" in sent_items[1][2]
    assert "NIPH" in sent_items[2][1] and "100.0%" in sent_items[2][2]

    for _e, s, h in sent_items:
        _assert_clean_copy(s + h)

    # All 3 high-intent winback campaign cohorts must pass compliance & Founder 50/100/135 checks
    for cohort, p_price, f_tier in (
        ("churned_pro", 50, 50),
        ("churned_pro", 100, 100),
        ("portfolio_or_vision", 135, None),
        ("power_chat", 135, None),
    ):
        subj, body_html, tg_html = winback_job.build_winback_email_copy(
            cohort=cohort,
            uid="u-test",
            user_email="u@example.com",
            display_name="عميل تجريبي",
            pro_price=p_price,
            founder_tier=f_tier,
            highlights=sample_hl,
            message_id="00000000-0000-0000-0000-000000000001",
        )
        assert f"{p_price} ج.م" in (subj + body_html)
        _assert_clean_copy(subj + body_html + tg_html)


def test_highlights_filters_unverified_chat_words_and_fast_nudge_tg_idempotency():
    # Unverified English words like WHAT/HELLO must be dropped when absent from stock_technical_indicators
    hl_db = _FakeMarketingDB()
    orig_table = hl_db.table

    def _hl_table(name: str):
        if name == "ai_chat_messages":
            return _FakeTableQuery(lambda _f, _in: [{"content": "WHAT is COMI price HELLO", "image_url": None}])
        if name == "stock_technical_indicators":
            return _FakeTableQuery(lambda _f, _in: [{"symbol": "COMI", "close": 102.5, "change_pct": 1.1, "rsi_14": 53.0, "ema_50": 98.0, "date": "2026-12-02"}])
        return orig_table(name)

    hl_db.table = _hl_table
    with patch.object(ml, "supabase", hl_db):
        hl = ml._fetch_user_journey_highlights("u-words")

    assert hl["top_symbols"] == ["COMI"]
    assert "WHAT" not in hl["top_symbols"] and "HELLO" not in hl["top_symbols"]

    # If Telegram nudge succeeds but Resend email returns False, telegram delivery must still be recorded
    nudge_db = _FakeMarketingDB(
        orders=[{"id": "ord-tg", "user_id": "u-tg", "plan_id": "pro", "amount_egp": 150}],
        profile={"display_name": "Tester", "telegram_chat_id": "123456"},
    )
    recorded = []

    with (
        patch.object(ml, "supabase", nudge_db),
        patch.object(ml, "has_recent_message", return_value=False),
        patch.object(ml, "is_user_unsubscribed", return_value=False),
        patch.object(ml, "get_daily_sent_count", return_value=0),
        patch.object(ml, "get_user_email", return_value="u-tg@example.com"),
        patch.object(ml, "_resolve_user_pro_offer", return_value=(135, None, None)),
        patch.object(ml, "_send_telegram_onboarding_nudge", return_value=True),
        patch.object(ml, "send_resend_email", return_value=False),
        patch.object(ml, "record_marketing_message", side_effect=lambda *args, **kwargs: recorded.append((args, kwargs))),
    ):
        assert ml.process_fast_checkout_nudge_15m() == 1

    assert len(recorded) == 1
    assert recorded[0][1].get("channel") == "telegram"
