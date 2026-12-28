import os
import unittest
import urllib.error
from unittest import mock

from api import cache_invalidation as ci


def step(name, status):
    return {"step": name, "status": status}


# Any of these being present in the environment would make the module talk to a
# real deployment. Tests must never trigger production cache invalidation.
_ENV_KEYS = ("REVALIDATE_URL", "WEB_ORIGIN", "REVALIDATE_SECRET", "ADMIN_SECRET_KEY")


class SelectCacheTagsTests(unittest.TestCase):
    def setUp(self):
        ci.reset_revalidation_cooldown()

    def test_independent_news_invalidation_does_not_require_prices(self):
        with mock.patch.dict(os.environ, {key: "" for key in _ENV_KEYS}):
            with mock.patch("api.cache_invalidation._revalidate_endpoint", return_value=None) as endpoint:
                result = ci.invalidate_cache_tags([ci.TAG_NEWS])
        endpoint.assert_called_once()
        self.assertTrue(result["skipped"])

    def test_unknown_explicit_tag_never_calls_origin(self):
        with mock.patch("urllib.request.urlopen") as origin:
            result = ci.invalidate_cache_tags(["private-data"])
        origin.assert_not_called()
        self.assertTrue(result["skipped"])

    def test_no_tags_when_price_sync_failed(self):
        steps = [
            step("sync_prices", "failed"),
            step("calculate_indicators", "success"),
            step("news_sentiment", "success"),
        ]
        self.assertEqual(ci.select_cache_tags(steps), [])

    def test_market_tag_requires_prices_and_indicators(self):
        steps = [step("sync_prices", "success"), step("calculate_indicators", "success")]
        self.assertIn(ci.TAG_MARKET, ci.select_cache_tags(steps))

    def test_market_tag_withheld_when_indicators_failed(self):
        steps = [step("sync_prices", "success"), step("calculate_indicators", "failed")]
        self.assertNotIn(ci.TAG_MARKET, ci.select_cache_tags(steps))

    def test_news_tag_only_when_news_step_succeeded(self):
        steps = [step("sync_prices", "success")]
        self.assertNotIn(ci.TAG_NEWS, ci.select_cache_tags(steps))
        steps.append(step("news_sentiment", "success"))
        self.assertIn(ci.TAG_NEWS, ci.select_cache_tags(steps))

    def test_recommendations_tag_uses_any_generator_step(self):
        steps = [step("sync_prices", "success"), step("generate_recommendations", "success")]
        self.assertIn(ci.TAG_RECOMMENDATIONS, ci.select_cache_tags(steps))
        steps = [step("sync_prices", "success"), step("evaluate_recommendations", "success")]
        self.assertIn(ci.TAG_RECOMMENDATIONS, ci.select_cache_tags(steps))

    def test_symbols_tag_requires_inventory_step(self):
        steps = [step("sync_prices", "success"), step("sync_inventory", "skipped")]
        self.assertNotIn(ci.TAG_SYMBOLS, ci.select_cache_tags(steps))
        steps.append(step("sync_inventory", "success"))
        self.assertIn(ci.TAG_SYMBOLS, ci.select_cache_tags(steps))

    def test_skipped_stages_do_not_invalidate_unrelated_data(self):
        steps = [step("sync_prices", "success"), step("calculate_indicators", "success")]
        steps.extend(step(name, "skipped") for name in (
            "news_sentiment", "egx_disclosures", "generate_recommendations", "short_swings_daily"
        ))
        self.assertEqual(ci.select_cache_tags(steps), [ci.TAG_MARKET])

    def test_latest_status_wins_for_repeated_steps(self):
        steps = [
            step("sync_prices", "started"),
            step("sync_prices", "success"),
            step("calculate_indicators", "success"),
        ]
        self.assertIn(ci.TAG_MARKET, ci.select_cache_tags(steps))

    def test_failed_retry_after_success_blocks_market(self):
        steps = [
            step("sync_prices", "success"),
            step("sync_prices", "failed"),
            step("calculate_indicators", "success"),
        ]
        self.assertEqual(ci.select_cache_tags(steps), [])

    def test_no_steps_yields_no_tags(self):
        self.assertEqual(ci.select_cache_tags([]), [])

    def test_invalidation_skips_without_secret(self):
        steps = [step("sync_prices", "success"), step("calculate_indicators", "success")]
        with mock.patch.dict(os.environ, {key: "" for key in _ENV_KEYS}):
            with mock.patch("urllib.request.urlopen") as urlopen:
                result = ci.invalidate_daily_cache(steps)
        urlopen.assert_not_called()
        self.assertTrue(result["skipped"])
        self.assertEqual(result["invalidated"], [])

    def test_invalidation_posts_selected_tags_with_bearer_secret(self):
        steps = [
            step("sync_prices", "success"),
            step("calculate_indicators", "success"),
            step("news_sentiment", "success"),
        ]
        captured = {}

        class FakeResponse:
            status = 200

            def read(self):
                return b'{"ok":true}'

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_urlopen(request, timeout=None):
            captured["url"] = request.full_url
            captured["auth"] = request.get_header("Authorization")
            captured["admin_key"] = request.get_header("X-admin-key")
            captured["body"] = request.data
            return FakeResponse()

        with mock.patch.dict(
            os.environ,
            {"REVALIDATE_URL": "https://example.test/api/revalidate", "REVALIDATE_SECRET": "s3cret"},
        ):
            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                result = ci.invalidate_daily_cache(steps)

        self.assertFalse(result["skipped"])
        self.assertEqual(captured["url"], "https://example.test/api/revalidate")
        self.assertEqual(captured["auth"], "Bearer s3cret")
        # Same secret as x-admin-key so the Vercel Firewall bypass rule can
        # match path + header past Bot Protection (route still checks Bearer).
        self.assertEqual(captured["admin_key"], "s3cret")
        self.assertIn(ci.TAG_MARKET, result["invalidated"])
        self.assertIn(ci.TAG_NEWS, result["invalidated"])
        self.assertNotIn(ci.TAG_SYMBOLS, result["invalidated"])

    def test_endpoint_rejection_does_not_fan_out(self):
        for code in (401, 403, 429):
            with self.subTest(code=code), mock.patch.dict(os.environ, {
                "REVALIDATE_URL": "https://example.test/api/revalidate", "REVALIDATE_SECRET": "test"
            }), mock.patch.object(ci, "invalidate_local_hf_caches", return_value=[]), mock.patch.object(
                ci, "_post_revalidate", return_value=(None, f"HTTP {code}")
            ) as post:
                result = ci.invalidate_cache_tags([ci.TAG_MARKET, ci.TAG_NEWS], force=True)
                post.assert_called_once()
                self.assertEqual(result["invalidated"], [])
                self.assertEqual(result["error"], f"HTTP {code}")

    def test_invalidation_falls_back_per_tag_after_batch_500(self):
        steps = [
            step("sync_prices", "success"),
            step("calculate_indicators", "success"),
            step("news_sentiment", "success"),
        ]
        seen = []

        class OkResp:
            status = 200
            def read(self): return b'{"ok":true}'
            def __enter__(self): return self
            def __exit__(self, *args): return False

        def fake_urlopen(request, timeout=None):
            import json as _json
            body = _json.loads(request.data.decode("utf-8"))
            tags = body["tags"]
            seen.append(tags)
            if len(tags) > 1 or tags == [ci.TAG_MARKET]:
                import io
                raise urllib.error.HTTPError(request.full_url, 500, "Server Error", {}, io.BytesIO(b'{"error":"fail"}'))
            return OkResp()

        with mock.patch.dict(os.environ, {"REVALIDATE_URL": "https://example.test/api/revalidate", "REVALIDATE_SECRET": "s3cret"}):
            with mock.patch("time.sleep", return_value=None):
                with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                    result = ci.invalidate_daily_cache(steps)

        self.assertIn(ci.TAG_NEWS, result["invalidated"])
        self.assertNotIn(ci.TAG_MARKET, result["invalidated"])
        self.assertIn("daily-market-data:HTTP 500", result["error"])
        self.assertTrue(any(len(t) == 1 for t in seen))

    def test_invalidation_debounces_repeated_calls_within_cooldown(self):
        steps = [step("sync_prices", "success"), step("calculate_indicators", "success")]
        calls = []

        class OkResp:
            status = 200
            def read(self): return b'{"ok":true}'
            def __enter__(self): return self
            def __exit__(self, *args): return False

        def fake_urlopen(request, timeout=None):
            calls.append(request.data)
            return OkResp()

        with mock.patch.dict(
            os.environ,
            {
                "REVALIDATE_URL": "https://example.test/api/revalidate",
                "REVALIDATE_SECRET": "s3cret",
                "REVALIDATE_COOLDOWN_SECONDS": "120",
            },
        ):
            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                first = ci.invalidate_daily_cache(steps)
                second = ci.invalidate_daily_cache(steps)
                forced = ci.invalidate_daily_cache(steps, force=True)

        self.assertFalse(first["skipped"])
        self.assertTrue(second["skipped"])
        self.assertEqual(second.get("reason"), "cooldown")
        self.assertFalse(forced["skipped"])
        self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
