"""Offline contract tests for actual HF trial and checkout request handlers."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import telegram_pro_invites as invites
from api.routers import offload_user as routes


class Query:
    def select(self, *_args): return self
    def eq(self, *_args): return self
    def neq(self, *_args): return self
    def in_(self, *_args): return self
    def gt(self, *_args): return self
    def limit(self, *_args): return self
    def delete(self): return self
    def execute(self): return SimpleNamespace(data=[])


class RPCContractTests(TestCase):
    def setUp(self):
        app=FastAPI()
        app.include_router(routes.router)
        self.client=TestClient(app, raise_server_exceptions=False)
        self.viewer=patch.object(routes,"resolve_verified_viewer",return_value={
            "authenticated":True,"user_id":"fixture","email":"qa@example.invalid",
        })
        self.viewer.start()
        self.addCleanup(self.viewer.stop)

    def _call(self,result):
        fake=SimpleNamespace(
            table=lambda _name: Query(),
            rpc=Mock(return_value=SimpleNamespace(
                execute=lambda:SimpleNamespace(data=result),
            )),
        )
        with (
            patch.object(routes,"get_primary_supabase",return_value=fake),
            patch.object(routes,"_log_trial_event") as event,
            patch.object(invites,"ensure_pro_invite",return_value={}) as invite,
            patch.object(invites,"send_pro_welcome_to_user_telegram") as welcome,
        ):
            response=self.client.post("/api/subscription/trial",json={})
        return response, event, invite, welcome

    def test_trial_rejects_non_contract_rpc_responses_without_activation_side_effects(self):
        for malformed in ([{"success":False}], "unavailable", {"success":"false"}, {}, None,
                          {"success":True}, {"success":True,"expires_at":"invalid"},
                          {"success":True,"expires_at":"2000-01-01T00:00:00Z"}):
            with self.subTest(result=malformed):
                response,event,invite,welcome=self._call(malformed)
                self.assertEqual(response.status_code,503)
                self.assertEqual(response.json()["ok"],False)
                self.assertIn("no-store",response.headers["cache-control"])
                invite.assert_not_called()
                welcome.assert_not_called()
                self.assertTrue(all(call.args[2] != "trial_started"
                                    for call in event.call_args_list))

    def test_ambiguous_result_evicts_only_the_requesting_account(self):
        from api.routers.offload import _QUOTA_CACHE
        for cache in (routes._VIEWER_PLAN_CACHE, _QUOTA_CACHE):
            for owner in ("fixture", "fixture-neighbor"):
                cache.set(owner, {"is_trial": False})
                self.addCleanup(cache.delete, owner)
        response, _, _, _ = self._call(None)
        self.assertEqual(response.status_code, 503)
        for cache in (routes._VIEWER_PLAN_CACHE, _QUOTA_CACHE):
            self.assertFalse(cache.get("fixture")[0])
            self.assertTrue(cache.get("fixture-neighbor")[0])

    def test_trial_explicit_rejection_remains_400(self):
        response,event,invite,welcome=self._call({"success":False,"error":"TRIAL_ALREADY_USED"})
        self.assertEqual(response.status_code,400)
        self.assertEqual(response.json()["error"],"TRIAL_ALREADY_USED")
        invite.assert_not_called()
        welcome.assert_not_called()

    def test_trial_valid_verified_result_remains_200(self):
        expiry=(datetime.now(timezone.utc)+timedelta(days=3)).isoformat()
        response,event,invite,welcome=self._call({"success":True,"expires_at":expiry})
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json()["expires_at"],expiry)
        invite.assert_called_once_with("fixture",expiry)
        welcome.assert_not_called()

    def test_checkout_normalizes_local_and_international_arabic_digits(self):
        for value in ("٠١٠١٢٣٤٥٦٧٨", "۰۱۰۱۲۳۴۵۶۷۸", "٠٠٢٠ ١٠١٢٣٤٥٦٧٨", "+20-10١٢٣٤٥٦٧٨"):
            with self.subTest(value=value):
                self.assertEqual(routes._normalize_checkout_mobile(value), "01012345678")
        self.assertEqual(routes._normalize_checkout_mobile("+٩٦٦٥٠١٢٣٤٥٦٧"), "+966501234567")

    def test_malformed_request_json_returns_private_400(self):
        for path in ("/api/subscription/trial","/api/payment/easykash/create"):
            with self.subTest(path=path), patch.object(routes,"get_primary_supabase",return_value=Mock()), patch.object(routes,"is_payments_enabled",return_value=True):
                result=self.client.post(path,content="{",headers={"content-type":"application/json"})
                self.assertEqual(result.status_code,400)
                self.assertIn("no-store",result.headers["cache-control"])

    def test_trial_store_read_failure_fails_closed_with_private_503(self):
        bad=SimpleNamespace(table=Mock(side_effect=RuntimeError("internal synthetic unavailable")),rpc=Mock())
        with patch.object(routes,"get_primary_supabase",return_value=bad):
            result=self.client.post("/api/subscription/trial",json={})
        self.assertEqual(result.status_code,503)
        self.assertIn("no-store",result.headers["cache-control"])
        self.assertNotIn("internal synthetic unavailable",result.text)
        bad.rpc.assert_not_called()

    def test_trial_ip_guard_read_failure_is_not_treated_as_eligible(self):
        seen=[]
        def query(name):
            seen.append(name)
            if name=="trial_abuse_guards":
                raise RuntimeError("synthetic IP guard read error")
            return Query()
        bad=SimpleNamespace(table=query,rpc=Mock())
        with patch.object(routes,"get_primary_supabase",return_value=bad):
            for method in ("GET","POST"):
                seen.clear()
                result=self.client.request(method,"/api/subscription/trial",json={})
                self.assertIn("trial_abuse_guards",seen)
                self.assertEqual(result.status_code,503)
                self.assertIn("no-store",result.headers["cache-control"])
        bad.rpc.assert_not_called()
