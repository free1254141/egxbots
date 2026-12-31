"""Offline exact-row, audience, routing and dedup guards for followup opens."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from threading import Barrier, Thread

from api import artoro_native_push, manual_medium_entry_delivery as delivery
from api.manual_medium_intraday import MODE, PROVIDER, VERSION
from api.tests.test_artoro_manual_medium_push import FakeDB, FakeResponse, FREE, PRO, RECEIPT


NOW = datetime(2026, 12, 30, 9, tzinfo=timezone.utc)
PLAN = "ddea772a-d6dc-46c8-985d-9181dcbf9572"
APPROVAL = "22819895-1a4a-4417-b8d3-328800bd081e"
BATCH = "c38e1148-fdaf-4c1f-a94d-9a6b8121a036"
VIP_CHAT = -100925934741
VIP_TOPIC = 47
FREE_CHAT = -100925936747
URL = f"/scanner/backtests?tab=bots&market=egx&followup_id={PLAN}#medium-followups"


def sample():
    observed = NOW - timedelta(minutes=18)
    stamped = NOW - timedelta(minutes=3)
    receipt = {
        "symbol": "QAONE", "exchange": "EGX", "version": VERSION, "source": PROVIDER,
        "update_mode": MODE, "quote_delay_seconds": 900, "execution": "observed_price_not_broker_fill",
        "as_of": observed.isoformat(), "recorded_at": stamped.isoformat(), "price": "16.07",
    }
    source = {
        "kind": "manual", "version": "manual_medium_v1",
        "decision_id": APPROVAL, "approved_at": (observed - timedelta(hours=1)).isoformat(),
        "watch_plan_id": PLAN, "activation_mode": "approved_numeric_intraday_rules",
        "technical_conditions_confirmed": True,
    }
    snapshot = {
        "price_date": "2026-12-30", "entry_price": 16.07, "target_price": 18.24, "stop_loss": 14.79,
        "entry_trigger": 16.03, "entry_ceiling": 16.17, "quote_receipt": receipt,
    }
    row = {
        "id": 172, "batch_id": BATCH, "created_at": (NOW - timedelta(minutes=2)).isoformat(),
        "symbol": "QAONE", "exchange": "EGX", "status": "open", "signal": "BUY",
        "is_public": True, "model_name": "manual_reviewed", "precision": None,
        "risk_adjusted_return": None, "rich_details": {"recommendation_source": source, "entry_snapshot": snapshot},
    }
    claim = {
        "status": "confirmed", "plan_id": PLAN, "batch_id": BATCH, "row_id": "172",
        "quote_receipt": deepcopy(receipt), "proposed": deepcopy(row),
    }
    return row, claim


class Database:
    def __init__(self):
        row, claim = sample()
        self.scans = [row]
        self.checkpoints = {
            delivery.ATTEMPT_KEY + PLAN: {"payload": claim, "computed_at": NOW.isoformat()},
        }
        self.scan_queries = []
        self.app = FakeDB([])
        self.stage = None

    def table(self, name):
        if name in {"market_cache", "user_notifications"}:
            return self.app.table(name)
        return Query(self, name)


class Query:
    def __init__(self, db, table):
        self.db, self.table_name = db, table
        self.operation, self.values = "select", None
        self.filters = {}

    def select(self, *args):
        return self

    def eq(self, field, value):
        self.filters[field] = value
        return self

    def limit(self, rows):
        return self

    def insert(self, values):
        self.operation, self.values = "insert", values
        return self

    def update(self, values):
        self.operation, self.values = "update", values
        return self

    def execute(self):
        if self.table_name == "scan_results":
            self.db.scan_queries.append(self.filters.copy())
            return SimpleNamespace(data=deepcopy(self.db.scans))
        assert self.table_name == "short_swing_checkpoints"
        rows = self.db.checkpoints
        if self.operation == "select":
            key = self.filters["checkpoint_key"]
            if barrier := self.db.stage:
                if key.startswith(delivery._VIP_KEY) and key not in rows:
                    barrier.wait(timeout=4)
            return SimpleNamespace(data=[deepcopy(rows[key])] if key in rows else [])
        key = self.values["checkpoint_key"]
        if self.operation == "insert":
            if key in rows:
                raise ValueError("checkpoint uniqueness")
            rows[key] = deepcopy(self.values)
        elif self.operation == "update":
            if rows[key]["payload"]["_version"] == self.filters["payload->>_version"]:
                rows[key] = deepcopy(self.values)
        return SimpleNamespace(data=[])


class ManualMediumEntryDeliveryTest(TestCase):
    def setUp(self):
        env = patch.dict("os.environ", {"TESTING": "true", "TELEGRAM_RECOMMENDATIONS_READ_ONLY": "false"})
        env.start()
        self.addCleanup(env.stop)
        no_network = patch("socket.socket.connect", side_effect=AssertionError("real traffic blocked"))
        no_network.start()
        self.addCleanup(no_network.stop)
        self.db = Database()
        self.tg, self.push = [], []

    def tg_sender(self, payload):
        self.tg.append(payload)
        return {"ok": True, "result": {"message_id": 123, "chat": {"id": VIP_CHAT}, "message_thread_id": VIP_TOPIC}}

    def push_sender(self, db, kind, key, **kwargs):
        self.push.append((db, kind, key, kwargs))
        return {"status": "completed", "accepted": 1, "failed": 0, "devices": 1, "unconfirmed": 0}

    def dispatch(self, **overrides):
        options = {"now": NOW, "telegram_sender": self.tg_sender, "android_sender": self.push_sender,
                   "vip_target": f"{VIP_CHAT}_{VIP_TOPIC}", "free_target": str(FREE_CHAT)}
        return delivery.dispatch_confirmed_manual_medium_entry(self.db, PLAN, **(options | overrides))

    def test_exact_open_sends_independent_vip_and_android_once(self):
        result = self.dispatch()
        self.assertEqual(result["telegram"]["status"], "sent")
        self.assertEqual(result["android"]["status"], "completed")
        self.assertEqual(self.db.scan_queries, [{
            "id": 172, "batch_id": BATCH, "exchange": "EGX", "status": "open", "signal": "BUY", "is_public": True
        }]*3)
        self.assertEqual(self.tg[0]["chat_id"], VIP_CHAT)
        self.assertEqual(self.tg[0]["message_thread_id"], VIP_TOPIC)
        self.assertIn("فتح صفقة متابعة المدى المتوسط | QAONE", self.tg[0]["text"])
        self.assertIn("16.07", self.tg[0]["text"])
        self.assertIn("https://egxbots.com" + URL.replace("&", "&amp;"), self.tg[0]["text"])
        _, kind, key, push = self.push[0]
        self.assertEqual((kind, key), ("signal", f"medium-followup-entry:{PLAN}"))
        self.assertEqual(push["audience"], "pro")
        self.assertEqual(push["href"], URL)
        self.assertEqual(push["subkind"], "medium_followup_entry")
        self.assertIn("فتح صفقة متابعة", push["title"])
        self.assertNotIn("16.07", push["body"])
        again = self.dispatch()
        self.assertEqual([again[key]["status"] for key in ("telegram", "android")], ["previous_attempt_recorded"]*2)
        self.assertEqual((len(self.tg), len(self.push)), (1, 1))

    def test_production_uuid_exact_lookup_late_replay_and_once_only_channels(self):
        row = self.db.scans[0]
        claim = self.db.checkpoints[delivery.ATTEMPT_KEY + PLAN]["payload"]
        uuid_id = "5aeb75f1-0e9b-441f-af11-cae8a578d4ca"
        row["id"] = claim["row_id"] = uuid_id
        range_only = {"activation_mode": "approved_range_only_v1", "technical_conditions_confirmed": False,
                      "range_confirmed": True, "original_watch_session": "2026-12-29"}
        row["rich_details"]["recommendation_source"].update(range_only)
        claim["proposed"] = deepcopy(row)
        # A delayed worker can recover an earlier confirmed entry but cannot
        # use any different row or resend completed/ambiguous destinations.
        later = NOW + timedelta(hours=2, minutes=5)
        result = self.dispatch(now=later)
        self.assertEqual(result["telegram"]["status"], "sent")
        self.assertEqual(result["android"]["status"], "completed")
        self.assertEqual(self.db.scan_queries, [{
            "id": uuid_id, "batch_id": BATCH, "exchange": "EGX", "status": "open", "signal": "BUY", "is_public": True
        }]*3)
        for key in (delivery._VIP_KEY, delivery._ANDROID_KEY):
            recorded = self.db.checkpoints[key + PLAN]["payload"]
            self.assertEqual(recorded["row_id"], uuid_id)
            self.assertEqual(recorded["status"], "done")
        again = self.dispatch(now=later + timedelta(minutes=5))
        self.assertEqual([again[k]["status"] for k in ("telegram", "android")], ["previous_attempt_recorded"]*2)
        self.assertEqual((len(self.tg), len(self.push)), (1, 1))
        self.assertEqual(self.dispatch(now=NOW + timedelta(hours=3, minutes=1))["status"],
                         "fresh_open_entry_not_confirmed")

    def test_noncanonical_or_wrong_uuid_and_bigint_overflow_never_deliver(self):
        claim = self.db.checkpoints[delivery.ATTEMPT_KEY + PLAN]["payload"]
        for bad in ("5AEB75F1-0E9B-441F-AF11-CAE8A578D4CA",
                    "5aeb75f10e9b441faf11cae8a578d4ca", "{5aeb75f1-0e9b-441f-af11-cae8a578d4ca}",
                    "5aeb75f1-0e9b-441f-af11-cae8a578d4ca,other", "0", "0172", "9223372036854775808"):
            with self.subTest(bad=bad):
                claim["row_id"] = bad
                self.assertEqual(self.dispatch()["status"], "fresh_open_entry_not_confirmed")
                self.assertFalse(self.db.scan_queries)
        claim["row_id"] = "5aeb75f1-0e9b-441f-af11-cae8a578d4ca"
        self.assertEqual(self.dispatch()["status"], "fresh_open_entry_not_confirmed")
        self.assertEqual(len(self.db.scan_queries), 1)
        self.assertFalse(self.tg or self.push)

    def test_never_uses_range_touch_unconfirmed_claim_or_history(self):
        entry = self.db.checkpoints[delivery.ATTEMPT_KEY + PLAN]["payload"]
        bank = deepcopy(entry)
        for mutate in (
            lambda claim: claim.update({"status": "attempt_claimed"}),
            lambda claim: claim.update({"row_id": "73"}),
            lambda claim: claim.update({"plan_id": APPROVAL}),
            lambda claim: claim.pop("quote_receipt"),
            lambda claim: claim["proposed"]["rich_details"]["entry_snapshot"].update({"target_price": 19}),
        ):
            with self.subTest(mutate=mutate):
                entry.clear()
                entry.update(deepcopy(bank))
                mutate(entry)
                self.assertEqual(self.dispatch()["status"], "fresh_open_entry_not_confirmed")
        entry.clear()
        entry.update(bank)
        for clock in (NOW + timedelta(hours=3, minutes=1), NOW + timedelta(days=1), NOW - timedelta(minutes=3)):
            self.assertEqual(self.dispatch(now=clock)["status"], "fresh_open_entry_not_confirmed")
        self.assertFalse(self.tg or self.push)

    def test_row_closed_or_not_public_or_duplicate_rejected(self):
        row = self.db.scans[0]
        for changes in ({"status": "win"}, {"is_public": False}, {"model_name": "EGX"}, {"precision": 0.85}):
            self.db.scans = [{**row, **changes}]
            self.assertEqual(self.dispatch()["status"], "fresh_open_entry_not_confirmed")
        self.db.scans = [row, row]
        self.assertEqual(self.dispatch()["status"], "fresh_open_entry_not_confirmed")
        self.assertFalse(self.tg or self.push)

    def test_closed_between_channel_calls_blocks_second_channel(self):
        def telegram(body):
            receipt = self.tg_sender(body)
            self.db.scans[0]["status"] = "loss"
            return receipt
        result = self.dispatch(telegram_sender=telegram)
        self.assertEqual(result["telegram"]["status"], "sent")
        self.assertEqual(result["android"]["status"], "open_entry_not_reconfirmed_no_send")
        self.assertFalse(self.push)

    def test_transport_exception_never_blocks_other_channel_or_resends(self):
        def uncertain(payload):
            self.tg.append(payload)
            raise TimeoutError
        result = self.dispatch(telegram_sender=uncertain)
        self.assertEqual(result["telegram"]["status"], "delivery_unconfirmed_no_retry")
        self.assertEqual(result["android"]["status"], "completed")
        self.assertEqual(self.dispatch(telegram_sender=uncertain)["telegram"]["status"], "attempt_needs_reconciliation")
        self.assertEqual(len(self.tg), 1)

    def test_vip_response_wrong_destination_not_success(self):
        def wrong_dest(payload):
            self.tg.append(payload)
            return {"ok": True, "result": {"message_id": 123, "chat": {"id": FREE_CHAT}}}
        result = self.dispatch(telegram_sender=wrong_dest)
        self.assertEqual(result["telegram"]["status"], "delivery_unconfirmed_no_retry")
        self.assertEqual(result["android"]["status"], "completed")
        self.assertEqual(self.dispatch(telegram_sender=wrong_dest)["telegram"]["status"], "attempt_needs_reconciliation")
        self.assertEqual(len(self.tg), 1)

    def test_free_group_and_read_only_protected(self):
        result = self.dispatch(vip_target=f"{FREE_CHAT}_{VIP_TOPIC}")
        self.assertEqual(result["telegram"]["status"], "vip_target_unavailable")
        self.assertEqual(result["android"]["status"], "completed")
        with patch.dict("os.environ", {"TELEGRAM_RECOMMENDATIONS_READ_ONLY": "true"}):
            self.assertEqual(self.dispatch()["telegram"]["status"], "delivery_disabled")
        self.assertFalse(self.tg)

    def test_range_only_confirmation_alerts_without_fabricating_technical_result(self):
        row=self.db.scans[0]
        cp=self.db.checkpoints[delivery.ATTEMPT_KEY+PLAN]["payload"]
        range_only={"activation_mode":"approved_range_only_v1","technical_conditions_confirmed":False,
                    "range_confirmed":True,"original_watch_session":"2026-12-29"}
        row["rich_details"]["recommendation_source"].update(range_only)
        cp["proposed"]["rich_details"]["recommendation_source"].update(range_only)
        outcome=self.dispatch()
        self.assertEqual(outcome["telegram"]["status"],"sent")
        self.assertEqual(outcome["android"]["status"],"completed")
        self.assertEqual(len(self.tg),1)
        self.assertEqual(len(self.push),1)

    def test_midday_recovery_can_send_today_but_not_next_session(self):
        result = self.dispatch(now=NOW + timedelta(hours=2))
        self.assertEqual(result["telegram"]["status"], "sent")
        self.assertEqual(result["android"]["status"], "completed")
        self.assertEqual(self.dispatch(now=NOW + timedelta(days=1))["status"], "fresh_open_entry_not_confirmed")

    def test_real_native_dispatch_function_isolated_http_pro_only(self):
        devices = [
            {"id": "pro-device", "user_id": PRO, "token": "P" * 45},
            {"id": "free-device", "user_id": FREE, "token": "F" * 45},
        ]
        with (patch.object(artoro_native_push, "_settings", return_value=("com.egxbots.artoro", None)),
              patch.object(artoro_native_push, "_all_devices", return_value=devices),
              patch.object(artoro_native_push, "_site_followup_pro_user_ids", return_value={PRO}),
              patch.object(artoro_native_push, "_site_followup_billing_enabled", return_value=True),
              patch.object(artoro_native_push, "_access_token", return_value="offline-fixture"),
              patch.object(artoro_native_push.requests, "post", return_value=FakeResponse(200, {"name": RECEIPT})) as post):
            result = self.dispatch(android_sender=artoro_native_push.dispatch_event)
            self.assertEqual(result["android"], {"status": "completed", "accepted": 1, "failed": 0,
                                                 "devices": 1, "unconfirmed": 0})
            post.assert_called_once()
            message = post.call_args.kwargs["json"]["message"]
            self.assertEqual(message["token"], "P"*45)
            self.assertEqual(message["android"]["restricted_package_name"], "com.egxbots.artoro")
            self.assertEqual(message["data"]["href"], URL)
            self.assertEqual(message["data"]["subkind"], "medium_followup_entry")
            self.assertEqual(len(self.db.app.inbox), 1)
            self.assertEqual(self.dispatch(android_sender=artoro_native_push.dispatch_event)["android"]["status"],
                             "previous_attempt_recorded")
            post.assert_called_once()

    def test_native_wrapper_refuses_pilot_and_generic_fan_out(self):
        args = (self.db, "signal", "synthetic",)
        kwargs = {"subkind": "medium_followup_entry", "audience": "pro"}
        with patch.object(artoro_native_push, "_settings", return_value=("com.egxbots.artoro.pilot", None)):
            self.assertEqual(artoro_native_push.dispatch_event(*args, **kwargs,
                source=artoro_native_push.MANUAL_MEDIUM_SOURCE)["status"], "wrong_followup_package")
        with patch.object(artoro_native_push, "_settings", return_value=("com.egxbots.artoro", None)):
            self.assertEqual(artoro_native_push.dispatch_event(*args, **kwargs)["status"],
                             "followup_entitlement_unavailable")
        self.assertFalse(self.db.app.cache or self.db.app.inbox)

    def test_no_real_provider_under_test_mode(self):
        result = self.dispatch(telegram_sender=None, android_sender=None)
        self.assertEqual(result["telegram"]["status"], "test_mock_blocked")
        self.assertEqual(result["android"]["status"], "test_mock_blocked")
        self.assertEqual(len(self.db.checkpoints), 1)

    def test_db_race_never_duplicates(self):
        self.db.stage = Barrier(2)
        tasks = [Thread(target=self.dispatch) for _ in range(2)]
        for runner in tasks:
            runner.start()
        for runner in tasks:
            runner.join(timeout=5)
            self.assertFalse(runner.is_alive())
        self.assertEqual((len(self.tg), len(self.push)), (1, 1))

    def test_fake_android_success_without_receipt_counts_is_not_success(self):
        result = self.dispatch(android_sender=lambda *args, **kwargs: {"status": "completed"})
        self.assertEqual(result["telegram"]["status"], "sent")
        self.assertEqual(result["android"]["status"], "delivery_unconfirmed_no_retry")
        self.assertEqual(self.dispatch()["android"]["status"], "attempt_needs_reconciliation")
        self.assertFalse(self.push)
